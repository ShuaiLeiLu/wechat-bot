"""Native messaging for the WeChatPadPro message.v2 feed."""

import asyncio
import base64
import json
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from pathlib import Path

import aiohttp

from astrbot import logger
from astrbot.api.event import AstrMessageEvent, MessageChain
from astrbot.api.message_components import At, Image, Plain
from astrbot.api.platform import (
    AstrBotMessage,
    Group,
    MessageMember,
    MessageSession,
    MessageType,
    Platform,
    PlatformMetadata,
    register_platform_adapter,
)
from astrbot.core.platform.platform import PlatformStatus
from astrbot.core.utils.astrbot_path import get_astrbot_data_path

from .holidays import SHANGHAI_TZ, build_holiday_greeting, holidays_for_date
from .policy import ACTIVITIES, PadSettings, matches_invite_keyword


def _is_confirmed_text_receipt(result: dict) -> bool:
    """Accept WeChatPadPro TEXT_DELIVERY_UNCERTAIN when WeChat confirmed delivery.

    WeChat echoes only the lower 32 bits of ClientMsgid while WeChatPadPro sends
    a 64-bit microsecond ID, producing Code=-8 even though BaseResponse.ret==0,
    List[0].Ret==0, and List[0].NewMsgId>0.
    """
    if result.get("CodeValue") != "TEXT_DELIVERY_UNCERTAIN":
        return False
    data = result.get("Data")
    if not isinstance(data, dict):
        return False
    base = data.get("BaseResponse")
    items = data.get("List")
    if (
        not isinstance(base, dict)
        or base.get("ret") != 0
        or not isinstance(items, list)
        or len(items) != 1
        or not isinstance(items[0], dict)
    ):
        return False
    item = items[0]
    new_msg_id = item.get("NewMsgId")
    return item.get("Ret") == 0 and isinstance(new_msg_id, int) and new_msg_id > 0


_CNY_AMOUNT_RE = re.compile(r"(?:[¥￥]\s*)?(\d+(?:\.\d{1,2})?)\s*元?")


def _groups_cache_path(override: Path | None = None) -> Path:
    if override is not None:
        return override
    return Path(get_astrbot_data_path()) / "wechatpadpro_groups_cache.json"


def load_cached_groups(bot_id: str, *, cache_path: Path | None = None) -> dict | None:
    """Return the persisted group list cache for ``bot_id``, or ``None`` if absent."""
    path = _groups_cache_path(cache_path)
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    entry = data.get(bot_id)
    if not isinstance(entry, dict) or not isinstance(entry.get("groups"), list):
        return None
    updated_at = entry.get("updated_at")
    return {
        "groups": entry["groups"],
        "complete": bool(entry.get("complete", True)),
        "updated_at": int(updated_at) if isinstance(updated_at, (int, float)) else None,
    }


def save_cached_groups(
    bot_id: str,
    groups: list[dict],
    complete: bool,
    *,
    updated_at: int | None = None,
    cache_path: Path | None = None,
) -> int:
    """Persist the fetched group list for ``bot_id`` so page opens skip remote calls."""
    ts = int(time.time()) if updated_at is None else int(updated_at)
    path = _groups_cache_path(cache_path)
    existing: dict = {}
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                existing = raw
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            existing = {}
    existing[bot_id] = {
        "groups": groups,
        "complete": bool(complete),
        "updated_at": ts,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return ts


def _parse_cny_fen(text: str) -> int:
    """Parse a CNY yuan amount string such as '￥12.34' into positive fen."""
    if not isinstance(text, str):
        return 0
    match = _CNY_AMOUNT_RE.search(text.strip())
    if not match:
        return 0
    try:
        yuan = Decimal(match.group(1))
    except InvalidOperation:
        return 0
    if yuan <= 0:
        return 0
    return int((yuan * 100).to_integral_value(rounding=ROUND_HALF_UP))


def _decode_tenpay_buffer(value: object) -> dict:
    """Decode a WeChat TenPay JSON or base64-encoded JSON buffer."""
    if isinstance(value, dict):
        return value
    if not isinstance(value, str):
        return {}
    raw = value.strip()
    if not raw:
        return {}
    for candidate in (raw,):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except (json.JSONDecodeError, TypeError):
            pass
    try:
        decoded = base64.b64decode(raw).decode("utf-8", errors="strict")
        parsed = json.loads(decoded)
        if isinstance(parsed, dict):
            return parsed
    except (ValueError, UnicodeDecodeError, json.JSONDecodeError, TypeError):
        pass
    return {}


def _extract_private_payment(row: dict, mid: str) -> dict | None:
    """Extract an incoming private transfer or red-packet payload from message.v2."""
    if (
        row.get("type") != 49
        or row.get("kind") != "app"
        or row.get("is_group") is not False
    ):
        return None
    app = row.get("app")
    if not isinstance(app, dict):
        return None
    category = app.get("category")
    xml_fields = row.get("xml_fields")
    if not isinstance(xml_fields, dict):
        xml_fields = {}

    if category == "payment_notice":
        transfer = app.get("transfer")
        if not isinstance(transfer, dict) or transfer.get("collect_ready") is not True:
            return None
        ctx = transfer.get("collect_context")
        context_id = (
            str(ctx.get("context_id") or "").strip() if isinstance(ctx, dict) else ""
        )
        if not context_id:
            return None
        paysubtype = str(xml_fields.get("paysubtype") or "").strip()
        if paysubtype and paysubtype != "1":
            return None
        desc = str(app.get("description") or "").strip()
        if desc.startswith(("已收", "已退")):
            return None
        feedesc = str(xml_fields.get("feedesc") or desc).strip()
        return {
            "source_type": "transfer",
            "context_id": context_id,
            "message_id": mid,
            "feedesc": feedesc,
            "transfer_id": str(xml_fields.get("transferid") or "").strip(),
            "transaction_id": str(
                xml_fields.get("transcationid") or xml_fields.get("transactionid") or ""
            ).strip(),
            "memo": str(xml_fields.get("pay_memo") or "").strip(),
            "description": desc,
        }

    if category == "red_packet_notice":
        red_packet = app.get("red_packet")
        if (
            not isinstance(red_packet, dict)
            or red_packet.get("receive_ready") is not True
        ):
            return None
        ctx = red_packet.get("receive_context")
        context_id = (
            str(ctx.get("context_id") or "").strip() if isinstance(ctx, dict) else ""
        )
        if not context_id:
            return None
        return {
            "source_type": "red_packet",
            "context_id": context_id,
            "message_id": mid,
            "send_id": str(
                red_packet.get("sendid") or red_packet.get("send_id") or ""
            ).strip(),
            "pay_msg_id": str(
                red_packet.get("paymsgid") or red_packet.get("pay_msg_id") or ""
            ).strip(),
            "title": str(app.get("title") or "").strip(),
            "description": str(app.get("description") or "").strip(),
        }

    return None


class PadEvent(AstrMessageEvent):
    def __init__(self, message: AstrBotMessage, platform: "WeChatPadPro"):
        super().__init__(
            message.message_str, message, platform.meta(), message.session_id
        )
        self.platform = platform
        settings = platform.policy
        if settings.pad_model:
            self.set_extra("selected_provider", settings.pad_model)
            if tuning := settings.pad_tuning.get(settings.pad_model):
                self.set_extra(
                    "chat_context_limits", {settings.pad_model: tuning.context}
                )
                if tuning.thinking is not None:
                    self.set_extra(
                        "chat_thinking",
                        {settings.pad_model: (tuning.thinking, tuning.effort)},
                    )
        self.set_extra("pad_persona", settings.pad_persona)
        self.set_extra("pad_prompt", settings.pad_prompt)
        self.set_extra("pad_settings", settings)
        if (
            message.group
            and settings.pad_reply == "all"
            and not message.message_str.startswith("/")
        ):
            self.is_wake = True
            self.is_at_or_wake_command = True

    async def send(self, message: MessageChain) -> None:
        # A per-member conversation ID must never become a WeChat destination.
        if self.is_private_chat():
            await self.platform.send_private(self.get_sender_id(), message)
        else:
            await self.platform.send_group(self.get_group_id(), message)
        await super().send(message)


@register_platform_adapter(
    "wechatpadpro", "WeChatPadPro", support_streaming_message=False
)
class WeChatPadPro(Platform):
    def __init__(self, config: dict, settings: dict, event_queue: asyncio.Queue):
        super().__init__(config, event_queue)
        self.policy = PadSettings.from_bot(config)
        self._metadata = PlatformMetadata(
            "wechatpadpro",
            "WeChatPadPro",
            config["id"],
            support_streaming_message=False,
        )
        self._client: aiohttp.ClientSession | None = None
        self._stop = asyncio.Event()
        self._seen: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._self_id = ""
        self._since = int(time.time())
        self._send_lock = asyncio.Lock()
        self._contacts: set[str] = set()
        self._loaded_contacts = 0.0
        self._invite_cooldown: dict[str, float] = {}
        self._bg_tasks: set[asyncio.Task] = set()
        self._holiday_task: asyncio.Task | None = None
        self._holiday_state_path_override: Path | None = None
        self._groups_cache_path_override: Path | None = None
        self._holiday_generator: Callable[..., Awaitable[str | None]] | None = None

    def meta(self) -> PlatformMetadata:
        return self._metadata

    def _allowed(self, group: str) -> bool:
        groups = self.config.get("pad_groups")
        return (
            isinstance(groups, list)
            and isinstance(group, str)
            and group.endswith("@chatroom")
            and group in groups
        )

    async def _request(
        self,
        path: str,
        payload: dict | None = None,
        *,
        timeout: float | None = None,
    ) -> dict:
        if not self._client:
            raise RuntimeError("WeChatPadPro is offline")
        kwargs: dict = {"json": payload, "allow_redirects": False}
        if timeout is not None:
            kwargs["timeout"] = aiohttp.ClientTimeout(total=timeout)
        async with self._client.request(
            "GET" if payload is None else "POST",
            self.config["pad_url"].rstrip("/") + "/api/" + path,
            **kwargs,
        ) as response:
            response.raise_for_status()
            result = await response.json(content_type=None)
            if result.get("Success") is not True or result.get("Code") != 0:
                if path == "Msg/SendTxt" and _is_confirmed_text_receipt(result):
                    logger.debug(
                        "WeChatPadPro %s returned Code=%s with confirmed NewMsgId; treating as delivered",
                        path,
                        result.get("Code"),
                    )
                    return result.get("Data") or {}
                raise RuntimeError(f"WeChatPadPro {path} failed ({result.get('Code')})")
            return result.get("Data") or {}

    async def send_group(self, group: str, message: MessageChain) -> None:
        """Send only to explicitly enabled groups, preserving segment order."""
        if not self._allowed(group):
            raise ValueError("Group is not enabled")
        await self._send(group, message)

    async def list_groups(self, force: bool = False) -> dict:
        """Return the gateway catalogue without forwarding raw contact details."""
        data = await self._request(
            "Group/GroupList?force=1" if force else "Group/GroupList"
        )
        entries = {}
        for row in data.get("group_details") or data.get("items") or []:
            group = row.get("id")
            if not isinstance(group, str) or not group.endswith("@chatroom"):
                continue
            name = row.get("name") or ""
            label = row.get("display_name") or ""
            entries[group] = {
                "id": group,
                "name": name,
                "alias": label if label not in (group, name) else "",
                "count": row.get("member_count") if row.get("hydrated") else None,
            }
        for group in data.get("GroupList") or data.get("groups") or []:
            if isinstance(group, str) and group.endswith("@chatroom"):
                entries.setdefault(
                    group, {"id": group, "name": "", "alias": "", "count": None}
                )
        groups = list(entries.values())
        complete = bool(data.get("complete"))
        updated_at = int(time.time())
        bot_id = str(self.config.get("id") or "")
        if bot_id:
            try:
                updated_at = save_cached_groups(
                    bot_id,
                    groups,
                    complete,
                    updated_at=updated_at,
                    cache_path=self._groups_cache_path_override,
                )
            except OSError:
                logger.warning("Failed to persist WeChat group list cache")
        return {
            "groups": groups,
            "complete": complete,
            "updated_at": updated_at,
        }

    async def _load_contacts(self) -> None:
        # A partial page must not replace the last complete contact set.
        contacts = set()
        seq = (0, 0)
        while True:
            data = await self._request(
                "Friend/GetContractList",
                {"currentWxcontactSeq": seq[0], "currentChatRoomContactSeq": seq[1]},
            )
            contacts.update(
                name
                for name in data.get("ContactUsernameList", [])
                if isinstance(name, str)
                and "@" not in name
                and not name.startswith("gh_")
            )
            if not data.get("CountinueFlag"):
                self._contacts = contacts
                self._loaded_contacts = time.monotonic()
                logger.info("WeChat contacts synchronized")
                return
            next_seq = (
                data.get("CurrentWxcontactSeq", 0),
                data.get("CurrentChatRoomContactSeq", 0),
            )
            if next_seq <= seq:
                raise RuntimeError("WeChat contact pagination stalled")
            seq = next_seq

    def _private_allowed(self, user: str) -> bool:
        if (
            not user
            or user == self._self_id
            or "@" in user
            or user.startswith("gh_")
            or user
            in {
                "filehelper",
                "fmessage",
                "medianote",
                "floatbottle",
                "qqmail",
                "qmessage",
                "tmessage",
                "weibo",
                "notification_messages",
                "brandsessionholder",
                "officialaccounts",
                "notifymessage",
                "wxpay",
                "message_notify",
                "weixinreminder",
                "mphelper",
                "helper_entry",
                "feedsapp",
                "qqsync",
                "qqfriend",
                "masssendapp",
                "voip",
                "voipapp",
                "blogapp",
                "appbrandcustomerservicemsg",
                "weapp",
                "weixin",
                "newsapp",
                "sysmsg",
                "weixinsrc",
                "weixinteam",
                "wxid_",
            }
        ):
            return False
        return user in self._contacts and (
            self.policy.pad_private == "all"
            or (
                self.policy.pad_private == "selected"
                and user in self.policy.pad_friends
            )
        )

    async def send_private(self, user: str, message: MessageChain) -> None:
        """Reply only to direct messages permitted by the private policy."""
        if not self._private_allowed(user):
            raise ValueError("Private chat is not enabled")
        await self._send(user, message)

    async def sync_auto_accept_friend(self) -> None:
        """Push the configured friend auto-accept policy to WeChatPadPro."""
        enabled = bool(self.policy.pad_auto_accept_friend)
        delay = max(0, int(self.policy.pad_auto_accept_delay))
        await self._request(
            "Friend/AutoAccept",
            {
                "enabled": enabled,
                "scenes": [],
                "delay_seconds": delay,
                "process_pending": enabled,
            },
        )
        logger.info(
            "WeChat friend auto-accept synchronized (enabled=%s, delay=%ds)",
            enabled,
            delay,
        )

    async def invite_to_group(self, user: str, group: str) -> str:
        """Add or invite a WeChat friend into a target group.

        Tries direct member addition first (groups <= 40 members) and falls
        back to sending a group invite link when direct addition is rejected
        or WeChat reports invite verification is required.

        Args:
            user: Friend wxid to add/invite.
            group: Target group ID ending in ``@chatroom``.

        Returns:
            ``"added"`` if directly added, or ``"invited"`` if an invite card was sent.
        """
        if not group or not group.endswith("@chatroom"):
            raise ValueError("Invalid target group ID")
        payload = {"ChatRoomName": group, "ToWxids": user}
        need_invite = False
        try:
            data = await self._request("Group/AddChatRoomMember", payload)
            members = data.get("MemberList") if isinstance(data, dict) else None
            if isinstance(members, list):
                for item in members:
                    if isinstance(item, dict) and item.get("MemberStatus") == 4:
                        need_invite = True
                        break
        except RuntimeError:
            need_invite = True

        if not need_invite:
            return "added"

        await self._request("Group/InviteChatRoomMember", payload)
        return "invited"

    async def _handle_auto_invite(self, sender: str) -> None:
        group = self.policy.pad_invite_group
        if not group:
            return
        now = time.monotonic()
        last = self._invite_cooldown.get(sender, 0.0)
        if now - last < 15.0:
            return
        self._invite_cooldown[sender] = now
        try:
            mode = await self.invite_to_group(sender, group)
            custom_reply = self.policy.pad_invite_reply.strip()
            if custom_reply:
                text = custom_reply
            elif mode == "invited":
                text = "已向您发送入群邀请，请点击卡片确认加入～"
            else:
                text = "已拉您进群，请注意查收群消息～"
            await self.send_private(sender, MessageChain().message(text))
        except Exception as exc:
            logger.warning(
                "WeChat auto-invite failed for %s -> %s: %s",
                sender,
                group,
                exc,
            )
            try:
                await self.send_private(
                    sender,
                    MessageChain().message(
                        "暂时无法拉您进群，请稍后重试或联系管理员～"
                    ),
                )
            except Exception:
                pass

    def _holiday_state_path(self) -> Path:
        if self._holiday_state_path_override is not None:
            return self._holiday_state_path_override
        return Path(get_astrbot_data_path()) / "wechatpadpro_holiday_sent.json"

    def _load_holiday_sent(self) -> dict[str, int]:
        path = self._holiday_state_path()
        if not path.exists():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    str(k): int(v)
                    for k, v in data.items()
                    if isinstance(v, (int, float))
                }
        except (OSError, json.JSONDecodeError, ValueError, TypeError):
            logger.warning("Failed to load WeChat holiday greeting state")
        return {}

    def _save_holiday_sent(self, state: dict[str, int]) -> None:
        cutoff = int(time.time()) - 60 * 86400
        pruned = {k: v for k, v in state.items() if v >= cutoff}
        path = self._holiday_state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(pruned, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(path)

    async def _dispatch_holiday_greetings(self, now: datetime | None = None) -> int:
        """Send midnight holiday greetings once per holiday and group."""
        if not self.policy.pad_holiday_enabled:
            return 0
        current = now or datetime.now(SHANGHAI_TZ)
        # Only send during the 00:00-00:09 Asia/Shanghai window so daytime
        # restarts never resend, while brief midnight reconnects still recover.
        if current.hour != 0 or current.minute >= 10:
            return 0
        if not self._self_id or self.status != PlatformStatus.RUNNING:
            return 0
        targets = self.policy.pad_holiday_groups or self.policy.pad_groups
        if not targets:
            return 0
        matches = holidays_for_date(current.date())
        if not matches:
            return 0
        fallback = build_holiday_greeting(
            current.date(),
            "" if self.policy.pad_holiday_ai else self.policy.pad_holiday_template,
        )
        if not fallback:
            return 0
        holiday_key, fallback_text = fallback
        combined_name = "、".join(item.name for item in matches)
        bot_id = str(self.config.get("id") or "pad")
        date_str = current.date().isoformat()
        sent_map = self._load_holiday_sent()
        cached_groups = load_cached_groups(
            bot_id, cache_path=self._groups_cache_path_override
        )
        group_names = {
            str(g.get("id")): str(g.get("name") or "").strip()
            for g in (cached_groups.get("groups") if cached_groups else [])
            if isinstance(g, dict) and g.get("id")
        }
        previous_greetings: list[str] = []
        sent_count = 0

        for idx, group in enumerate(targets):
            if not isinstance(group, str) or not group.endswith("@chatroom"):
                continue
            record_key = f"{bot_id}:{date_str}:{holiday_key}:{group}"
            if record_key in sent_map:
                continue
            greeting_text = fallback_text
            if self.policy.pad_holiday_ai and self._holiday_generator is not None:
                try:
                    generated = await self._holiday_generator(
                        holiday_name=combined_name,
                        holiday_key=holiday_key,
                        year=current.date().year,
                        group_name=group_names.get(group, ""),
                        group_index=idx,
                        previous_greetings=list(previous_greetings),
                        style_hint=self.policy.pad_holiday_template.strip(),
                        provider_id=self.policy.pad_model,
                    )
                    if isinstance(generated, str) and generated.strip():
                        greeting_text = generated.strip()
                except Exception as exc:
                    logger.warning(
                        "AI holiday greeting generation failed for %s (%s); using fallback",
                        group,
                        type(exc).__name__,
                    )
            try:
                await self._send(group, MessageChain().message(greeting_text))
                sent_map[record_key] = int(time.time())
                self._save_holiday_sent(sent_map)
                previous_greetings.append(greeting_text)
                sent_count += 1
                logger.info(
                    "Sent %s holiday greeting to WeChat group %s",
                    holiday_key,
                    group,
                )
            except Exception as exc:
                logger.warning(
                    "Failed to send %s holiday greeting to %s: %s",
                    holiday_key,
                    group,
                    exc,
                )
            if len(targets) > 1:
                await asyncio.sleep(1.0)
        return sent_count

    async def _holiday_scheduler_loop(self) -> None:
        while not self._stop.is_set():
            now = datetime.now(SHANGHAI_TZ)
            try:
                await self._dispatch_holiday_greetings(now)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "WeChat holiday scheduler tick failed (%s): %s",
                    type(exc).__name__,
                    exc,
                )
            now = datetime.now(SHANGHAI_TZ)
            if now.hour == 0 and now.minute < 10:
                sleep_seconds = 15.0
            else:
                next_midnight = (now + timedelta(days=1)).replace(
                    hour=0, minute=0, second=1, microsecond=0
                )
                delta = (next_midnight - now).total_seconds()
                sleep_seconds = min(30.0, max(1.0, delta))
            try:
                await asyncio.wait_for(self._stop.wait(), sleep_seconds)
            except TimeoutError:
                pass

    async def collect_transfer(
        self, context_id: str, fallback_feedesc: str = ""
    ) -> dict:
        """Accept an incoming private WeChat transfer via WeChatPadPro.

        Args:
            context_id: Realtime transfer context ID from message.v2.
            fallback_feedesc: Optional fee text from the transfer XML used only
                after TenPay confirms receipt without echoing ``fee``.

        Returns:
            Dict with ``amount_fen`` (int > 0), ``external_ref`` (str), and ``raw``.

        Raises:
            RuntimeError: If WeChat rejects the collection or amount cannot be verified.
        """
        data = await self._request("TenPay/Collectmoney", {"contextId": context_id})
        if not isinstance(data, dict):
            raise RuntimeError("Invalid TenPay/Collectmoney response")
        base = data.get("BaseResponse")
        if isinstance(base, dict) and base.get("ret") not in (None, 0):
            raise RuntimeError(
                f"Transfer collect rejected (BaseResponse.ret={base.get('ret')})"
            )
        cgi_ret = data.get("cgiRet")
        if cgi_ret not in (None, 0):
            raise RuntimeError(f"Transfer collect rejected (cgiRet={cgi_ret})")

        inner: dict = {}
        for key in ("retText", "RetText", "reqText", "ReqText"):
            container = data.get(key)
            if isinstance(container, dict):
                decoded = _decode_tenpay_buffer(
                    container.get("buffer") or container.get("Buffer")
                )
                if decoded:
                    inner = decoded
                    break
        if not inner:
            inner = data

        retcode = inner.get("retcode")
        if retcode not in (None, 0, "0", ""):
            retmsg = str(inner.get("retmsg") or retcode)
            raise RuntimeError(f"Transfer collect rejected: {retmsg}")

        amount_fen = 0
        for field in ("fee", "total_fee", "amount"):
            raw_val = inner.get(field)
            if raw_val not in (None, ""):
                try:
                    parsed = int(str(raw_val).strip())
                except ValueError:
                    parsed = 0
                if parsed > 0:
                    amount_fen = parsed
                    break
        if amount_fen <= 0 and fallback_feedesc:
            amount_fen = _parse_cny_fen(fallback_feedesc)
        if amount_fen <= 0:
            raise RuntimeError("Transfer collected but amount could not be determined")

        external_ref = str(
            inner.get("transaction_id")
            or inner.get("trans_id")
            or inner.get("transfer_id")
            or ""
        ).strip()
        return {"amount_fen": amount_fen, "external_ref": external_ref, "raw": inner}

    async def open_red_packet(self, context_id: str) -> dict:
        """Open an incoming private WeChat red packet via WeChatPadPro.

        Args:
            context_id: Realtime red-packet context ID from message.v2.

        Returns:
            Dict with ``amount_fen`` (int > 0), ``external_ref`` (str), and ``raw``.

        Raises:
            RuntimeError: If WeChat rejects opening or returns zero received amount.
        """
        data = await self._request("TenPay/OpenHongBao", {"contextId": context_id})
        if not isinstance(data, dict):
            raise RuntimeError("Invalid TenPay/OpenHongBao response")
        retcode = data.get("retcode")
        if retcode not in (None, 0, "0"):
            retmsg = str(data.get("retmsg") or retcode)
            raise RuntimeError(f"Red packet open rejected: {retmsg}")

        amount_fen = 0
        raw_amount = data.get("amount")
        if raw_amount not in (None, ""):
            try:
                amount_fen = int(raw_amount)
            except (TypeError, ValueError):
                amount_fen = 0
        if amount_fen <= 0:
            records = data.get("record")
            if isinstance(records, list):
                for rec in records:
                    if not isinstance(rec, dict):
                        continue
                    user = rec.get("userName") or rec.get("userName_")
                    if self._self_id and user == self._self_id:
                        try:
                            amount_fen = int(rec.get("receiveAmount") or 0)
                        except (TypeError, ValueError):
                            amount_fen = 0
                        if amount_fen > 0:
                            break
        if amount_fen <= 0:
            status_msg = str(
                data.get("statusMess") or data.get("retmsg") or "zero amount"
            )
            raise RuntimeError(f"Red packet yielded no funds: {status_msg}")

        external_ref = str(data.get("receiveId") or data.get("sendId") or "").strip()
        return {"amount_fen": amount_fen, "external_ref": external_ref, "raw": data}

    async def _send(self, target: str, message: MessageChain) -> None:
        async with self._send_lock:
            text, mentions = [], []

            async def flush():
                content = "".join(text)
                if content.strip() or mentions:
                    await self._request(
                        "Msg/SendTxt",
                        {
                            "Type": 1,
                            "Content": content,
                            "ToWxid": target,
                            "At": ",".join(mentions),
                        },
                    )
                text.clear()
                mentions.clear()

            for item in message.chain:
                if isinstance(item, Plain):
                    text.append(item.text)
                elif isinstance(item, At) and str(item.qq) != "all":
                    mentions.append(str(item.qq))
                    text.append(f"@{item.name or item.qq}\u2005")
                elif isinstance(item, Image):
                    await flush()
                    await self._request(
                        "Msg/UploadImg",
                        {"Base64": await item.convert_to_base64(), "ToWxid": target},
                        timeout=90,
                    )
            await flush()

    async def send_by_session(
        self, session: MessageSession, message_chain: MessageChain
    ) -> None:
        if session.message_type == MessageType.FRIEND_MESSAGE:
            await self.send_private(session.session_id, message_chain)
            return
        if session.message_type != MessageType.GROUP_MESSAGE:
            raise ValueError("Expected a group session")
        await self.send_group(session.session_id, message_chain)

    def create_event(self, message: AstrBotMessage) -> PadEvent:
        return PadEvent(message, self)

    def _accept(self, row: dict) -> None:
        target, sender = row.get("conversation_id"), row.get("sender_id")
        if (
            row.get("direction") != "incoming"
            or not isinstance(sender, str)
            or not sender
            or not self._self_id
            or sender == self._self_id
        ):
            return
        msg_type = row.get("type")
        is_group = row.get("is_group")
        if msg_type == 49:
            if (
                is_group is not False
                or target != sender
                or row.get("recipient_id") != self._self_id
                or not self._private_allowed(sender)
            ):
                return
            timestamp = int(row.get("created_at", 0))
            mid = str(row.get("new_msg_id") or row.get("id") or "")
            key = (target, mid)
            if (
                not mid
                or mid == "0"
                or key in self._seen
                or timestamp < max(self._since, time.time() - 120)
            ):
                return
            payment = _extract_private_payment(row, mid)
            if not payment:
                return
            msg = AstrBotMessage()
            msg.type = MessageType.FRIEND_MESSAGE
            msg.self_id, msg.message_id, msg.timestamp = self._self_id, mid, timestamp
            msg.group = None
            msg.session_id = target
            msg.sender = MessageMember(sender, row.get("sender_name") or sender)
            msg.message_str = ""
            msg.message = []
            msg.raw_message = row
            event = self.create_event(msg)
            event.set_extra("wechat_payment", payment)
            # Mark awake without setting is_at_or_wake_command so payment cards
            # reach plugin handlers without ever falling through to LLM chat.
            event.is_wake = True
            self.commit_event(event)
            self._seen[key] = None
            if len(self._seen) > 4096:
                self._seen.popitem(last=False)
            return
        if msg_type != 1 or row.get("kind", "text") != "text":
            return
        if is_group is True:
            if not self._allowed(target) or sender == target:
                return
        elif (
            is_group is not False
            or target != sender
            or row.get("recipient_id") != self._self_id
            or not self._private_allowed(sender)
        ):
            return
        timestamp = int(row.get("created_at", 0))
        mid = str(row.get("new_msg_id") or row.get("id") or "")
        key = (target, mid)
        if (
            not mid
            or mid == "0"
            or key in self._seen
            or timestamp < max(self._since, time.time() - 120)
        ):
            return
        content = row.get("content")
        if not isinstance(content, str):
            return
        content = content.strip()
        # Never infer a mention from a nickname. A same-name member may be the target.
        context = (
            row.get("message_context")
            or (row.get("go_fields") or {}).get("MsgSource")
            or {}
        )
        ids = context.get("mentioned_user_ids", []) if isinstance(context, dict) else []
        if not isinstance(ids, list) or (ids and self._self_id not in ids):
            return
        mentioned = self._self_id in ids
        if mentioned and ids[0] == self._self_id:
            content = re.sub(
                r"^@(?:[^\u2005\n]{1,80}\u2005|\S+\s+)", "", content, count=1
            ).strip()
        if not content:
            return
        command = content.split(maxsplit=1)[0].removeprefix("/")
        activity = ACTIVITIES.get(command)
        if is_group:
            policy = self.policy.pad_reply
            if policy == "mention" and not mentioned:
                return
            if policy == "commands" and not (content.startswith("/") and activity):
                return
            if (
                policy == "mention_commands"
                and not mentioned
                and not content.startswith("/")
            ):
                return
        if (
            activity
            and activity != "menu"
            and not getattr(self.policy, "pad_" + activity)
        ):
            return
        if (
            not is_group
            and self.policy.pad_invite_enabled
            and self.policy.pad_invite_group
            and matches_invite_keyword(content, self.policy.pad_invite_keywords)
        ):
            self._seen[key] = None
            if len(self._seen) > 4096:
                self._seen.popitem(last=False)
            task = asyncio.create_task(self._handle_auto_invite(sender))
            self._bg_tasks.add(task)
            task.add_done_callback(self._bg_tasks.discard)
            return
        msg = AstrBotMessage()
        msg.type = MessageType.GROUP_MESSAGE if is_group else MessageType.FRIEND_MESSAGE
        msg.self_id, msg.message_id, msg.timestamp = self._self_id, mid, timestamp
        msg.group = Group(group_id=target) if is_group else None
        msg.session_id = target
        msg.sender = MessageMember(sender, row.get("sender_name") or sender)
        msg.message_str = content
        msg.message = [At(qq=self._self_id)] if mentioned else []
        msg.message.append(Plain(content))
        msg.raw_message = row
        self.commit_event(self.create_event(msg))
        self._seen[key] = None
        if len(self._seen) > 4096:
            self._seen.popitem(last=False)

    async def _receive(self, frame: aiohttp.WSMessage) -> None:
        try:
            packet = frame.json()
        except (json.JSONDecodeError, UnicodeError, TypeError):
            logger.warning("Ignoring invalid WeChatPadPro frame")
            return
        event = packet.get("Data") if isinstance(packet, dict) else None
        if not isinstance(event, dict) or event.get("type") != "sync_message":
            return
        batch = event.get("data")
        if not isinstance(batch, dict) or batch.get("schema") != "wechatpad.message.v2":
            return
        rows = batch.get("messages")
        if not isinstance(rows, list):
            return
        for row in rows:
            if not isinstance(row, dict):
                continue
            try:
                if (
                    self.policy.pad_private != "off"
                    and row.get("is_group") is False
                    and row.get("direction") == "incoming"
                    and row.get("recipient_id") == self._self_id
                    and row.get("type") in (1, 49)
                ):
                    age = time.monotonic() - self._loaded_contacts
                    if (
                        not self._loaded_contacts
                        or age > 600
                        or (age > 60 and row.get("sender_id") not in self._contacts)
                    ):
                        await self._load_contacts()
                self._accept(row)
            except (aiohttp.ClientError, TimeoutError, RuntimeError):
                logger.warning(
                    "Unable to verify WeChat contacts; skipping private message"
                )
            except (ValueError, TypeError, AttributeError, OverflowError):
                logger.warning("Ignoring invalid WeChatPadPro message")

    async def run(self) -> None:
        delay = 2
        token = self.config.get("pad_token", "").strip()
        if not token:
            self.record_error("Missing WeChatPadPro access token")
            return
        async with aiohttp.ClientSession(
            headers={"X-Access-Token": token}, timeout=aiohttp.ClientTimeout(total=25)
        ) as client:
            self._client = client
            if self._holiday_task is None or self._holiday_task.done():
                self._holiday_task = asyncio.create_task(self._holiday_scheduler_loop())
            while not self._stop.is_set():
                try:
                    profile = await self._request("User/GetOnlineInfo")
                    if not profile.get("online") or not profile.get("wxid"):
                        raise RuntimeError("WeChat account is offline")
                    if profile["wxid"] != self._self_id:
                        self._contacts.clear()
                        self._loaded_contacts = 0.0
                    self._self_id = profile["wxid"]
                    async with client.ws_connect(
                        self.config["pad_ws"],
                        heartbeat=25,
                        max_msg_size=16 * 1024 * 1024,
                    ) as ws:
                        self.clear_errors()
                        self.status = PlatformStatus.RUNNING
                        logger.info(
                            "WeChatPadPro connected, %d enabled groups",
                            len(self.config.get("pad_groups", [])),
                        )
                        try:
                            await self.sync_auto_accept_friend()
                        except (
                            aiohttp.ClientError,
                            TimeoutError,
                            RuntimeError,
                            ValueError,
                            TypeError,
                            AttributeError,
                        ) as exc:
                            logger.warning(
                                "Unable to synchronize WeChat friend auto-accept (%s)",
                                type(exc).__name__,
                            )
                        if (
                            self.policy.pad_private != "off"
                            and not self._loaded_contacts
                        ):
                            try:
                                await self._load_contacts()
                            except (
                                aiohttp.ClientError,
                                TimeoutError,
                                RuntimeError,
                                ValueError,
                                TypeError,
                                AttributeError,
                            ):
                                logger.warning(
                                    "WeChat contact sync deferred until first private message"
                                )
                        async for frame in ws:
                            if frame.type not in (
                                aiohttp.WSMsgType.TEXT,
                                aiohttp.WSMsgType.BINARY,
                            ):
                                break
                            delay = 2
                            await self._receive(frame)
                    if not self._stop.is_set():
                        raise ConnectionError("Socket closed")
                except (
                    aiohttp.ClientError,
                    TimeoutError,
                    OSError,
                    ValueError,
                    RuntimeError,
                    AttributeError,
                ) as exc:
                    if self._stop.is_set():
                        break
                    error = f"WeChatPadPro unavailable ({type(exc).__name__})"
                    if self.status != PlatformStatus.ERROR:
                        self.record_error(error)
                    logger.warning("%s, retrying in %ds", error, delay)
                    try:
                        await asyncio.wait_for(self._stop.wait(), delay)
                    except TimeoutError:
                        delay = min(60, delay * 2)

    async def terminate(self) -> None:
        self._stop.set()
        if self._holiday_task and not self._holiday_task.done():
            self._holiday_task.cancel()
        self._holiday_task = None
        for task in list(self._bg_tasks):
            task.cancel()
        self._bg_tasks.clear()
        if self._client:
            await self._client.close()
        self.status = PlatformStatus.STOPPED
