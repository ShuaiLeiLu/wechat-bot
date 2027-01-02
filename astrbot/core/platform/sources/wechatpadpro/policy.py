"""Shared WeChat reply settings and activity command mapping."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

ACTIVITIES = {
    "签到": "points",
    "积分": "points",
    "运势": "fortune",
    "今日运势": "fortune",
    "斗图": "meme",
    "海龟汤": "soup",
    "开始海龟汤": "soup",
    "海龟汤提问": "soup",
    "公布答案": "soup",
    "结束海龟汤": "soup",
    "群娱乐": "menu",
    "娱乐菜单": "menu",
}


class ModelTuning(BaseModel):
    """Overrides for one explicitly selected chat model on one WeChat bot."""

    model_config = ConfigDict(extra="forbid", strict=True)
    thinking: bool | None = None
    effort: Literal["low", "high", "max"] = "high"
    context: int = Field(ge=1, le=1_048_576)


def model_options(config: dict) -> dict:
    """Expose only editable fields, never provider credentials or arbitrary headers."""
    extra = config.get("custom_extra_body") or {}
    model = str(config.get("model", "")).lower()
    supports_thinking = (
        model.startswith("deepseek") and config.get("type") == "openai_chat_completion"
    )
    mode = extra.get("thinking")
    enabled = (
        mode.get("type") != "disabled"
        if isinstance(mode, dict)
        else extra.get("reasoning_effort") != "none"
    )
    effort = extra.get("reasoning_effort", "high")
    context = config.get("max_context_tokens") or 0
    # The connected v41 gateway advertises max_model_len=1048576.
    limit = 1_048_576 if model == "deepseek-v41" else context or 1_048_576
    return {
        "thinking": enabled if supports_thinking else None,
        "effort": effort if effort in ("low", "high", "max") else "high",
        "context": context,
        "limit": limit,
    }


class PadSettings(BaseModel):
    """Editable fields only. Transport addresses and credentials stay on the server."""

    model_config = ConfigDict(extra="forbid", strict=True)
    pad_groups: list[str] = Field(default_factory=list)
    pad_reply: Literal["mention_commands", "mention", "commands", "all"] = (
        "mention_commands"
    )
    pad_private: Literal["off", "selected", "all"] = "off"
    pad_friends: list[str] = Field(default_factory=list)
    pad_model: str = ""
    pad_tuning: dict[str, ModelTuning] = Field(default_factory=dict)
    pad_persona: str = ""
    pad_prompt: str = Field(default="", max_length=8000)
    pad_points: bool = True
    pad_fortune: bool = True
    pad_meme: bool = True
    pad_soup: bool = True
    pad_auto_accept_friend: bool = False
    pad_auto_accept_delay: int = Field(default=2, ge=0, le=60)
    pad_invite_enabled: bool = False
    pad_invite_group: str = ""
    pad_invite_keywords: list[str] = Field(
        default_factory=lambda: ["售后", "群", "进群", "拉群", "加群"]
    )
    pad_invite_reply: str = Field(default="", max_length=500)
    pad_holiday_enabled: bool = False
    pad_holiday_ai: bool = True
    pad_holiday_groups: list[str] = Field(default_factory=list)
    pad_holiday_template: str = Field(default="", max_length=1000)

    @field_validator("pad_groups", "pad_friends", "pad_holiday_groups")
    @classmethod
    def validate_ids(cls, values, info):
        groups = info.field_name in ("pad_groups", "pad_holiday_groups")
        for value in values:
            if (
                not value
                or len(value) > 160
                or any(c.isspace() or c in ":!" for c in value)
                or (not value.endswith("@chatroom") if groups else "@" in value)
            ):
                raise ValueError("Invalid WeChat ID")
        return list(dict.fromkeys(values))

    @field_validator("pad_invite_group")
    @classmethod
    def validate_invite_group(cls, value: str) -> str:
        value = value.strip()
        if not value:
            return ""
        if (
            len(value) > 160
            or any(c.isspace() or c in ":!" for c in value)
            or not value.endswith("@chatroom")
        ):
            raise ValueError("Invalid invite target group ID")
        return value

    @field_validator("pad_invite_keywords")
    @classmethod
    def validate_invite_keywords(cls, values: list[str]) -> list[str]:
        cleaned: list[str] = []
        for raw in values:
            if not isinstance(raw, str):
                raise ValueError("Invite keyword must be a string")
            kw = raw.strip()
            if not kw:
                continue
            if len(kw) > 40:
                raise ValueError("Invite keyword is too long")
            if kw not in cleaned:
                cleaned.append(kw)
        if len(cleaned) > 30:
            raise ValueError("Too many invite keywords")
        return cleaned

    @classmethod
    def from_bot(cls, bot: dict):
        """Read only native management fields from a platform configuration."""
        return cls.model_validate(
            {key: bot[key] for key in cls.model_fields if key in bot}
        )


def matches_invite_keyword(text: str, keywords: list[str]) -> bool:
    """Return True if a private message matches any configured auto-invite keyword."""
    cleaned = text.strip().lstrip("/").strip().lower()
    if not cleaned:
        return False
    for raw in keywords:
        kw = raw.strip().lstrip("/").strip().lower()
        if not kw:
            continue
        if len(kw) >= 2:
            if kw in cleaned:
                return True
        elif cleaned == kw or (len(cleaned) <= 12 and kw in cleaned):
            return True
    return False
