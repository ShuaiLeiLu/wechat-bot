"""AstrBot plugin for account-level WeChat private-chat binding to Sub2API."""

from __future__ import annotations

from astrbot.api import AstrBotConfig, logger, star
from astrbot.api.event import AstrMessageEvent, MessageChain, filter

from .client import Sub2APIBindClient, Sub2APIError


def _fmt_usd(value: float | int | None) -> str:
    try:
        return f"${float(value or 0):.2f}"
    except (TypeError, ValueError):
        return "$0.00"


def _fmt_tokens(value: int | float | None) -> str:
    n = int(value or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)


def _format_window(label: str, win: dict | None) -> str | None:
    if not isinstance(win, dict) or not win.get("limit_usd"):
        return None
    used = _fmt_usd(win.get("used_usd"))
    limit = _fmt_usd(win.get("limit_usd"))
    pct = float(win.get("percentage") or 0)
    return f"{label} {used}/{limit} ({pct:.0f}%)"


def _format_summary(summary: dict) -> str:
    lines = [
        "【Sub2API 账户概览】",
        f"账号：{summary.get('email') or summary.get('email_masked') or '-'}",
        f"状态：{'正常' if summary.get('status') == 'active' else (summary.get('status') or '-')}",
        f"账户余额：{_fmt_usd(summary.get('balance'))}",
    ]

    subs = summary.get("subscriptions") or []
    if subs:
        lines.append("")
        lines.append("【活跃订阅】")
        for sub in subs[:5]:
            name = sub.get("group_name") or "订阅套餐"
            days = sub.get("expires_in_days")
            day_str = (
                f"（剩余 {days} 天）" if isinstance(days, int) and days >= 0 else ""
            )
            windows = [
                part
                for part in (
                    _format_window("日", sub.get("daily")),
                    _format_window("周", sub.get("weekly")),
                    _format_window("月", sub.get("monthly")),
                )
                if part
            ]
            detail = " | ".join(windows) if windows else "无额度上限"
            lines.append(f"• {name}{day_str}：{detail}")

    usage = summary.get("usage")
    if isinstance(usage, dict):
        lines.append("")
        lines.append("【用量统计】")
        lines.append(
            f"今日：{int(usage.get('today_requests') or 0)} 次 · "
            f"{_fmt_tokens(usage.get('today_tokens'))} tokens · "
            f"消耗 {_fmt_usd(usage.get('today_actual_cost'))}"
        )
        lines.append(
            f"累计：{int(usage.get('total_requests') or 0)} 次 · "
            f"{_fmt_tokens(usage.get('total_tokens'))} tokens · "
            f"消耗 {_fmt_usd(usage.get('total_actual_cost'))}"
        )

    active_keys = int(summary.get("active_api_keys") or 0)
    total_keys = int(summary.get("total_api_keys") or 0)
    if total_keys > 0:
        lines.append(
            f"API Key：{active_keys} 启用 / 共 {total_keys} 个（发送 /我的Key 查看）"
        )

    return "\n".join(lines)


def _format_keys(keys: list[dict]) -> str:
    if not keys:
        return "当前账户下还没有创建 API Key，请前往网页端控制台创建。"
    lines = ["【我的 API Key】"]
    for idx, key in enumerate(keys[:15], 1):
        name = key.get("name") or f"Key #{key.get('id')}"
        masked = key.get("key_masked") or "****"
        group = key.get("group_name") or "默认分组"
        status = (
            "启用" if key.get("status") == "active" else (key.get("status") or "停用")
        )
        quota = float(key.get("quota") or 0)
        used = float(key.get("quota_used") or 0)
        quota_str = f" · 额度 {_fmt_usd(used)}/{_fmt_usd(quota)}" if quota > 0 else ""
        lines.append(f"{idx}. {name} ({masked}) [{group} · {status}{quota_str}]")
    if len(keys) > 15:
        lines.append(f"仅展示前 15 个，共 {len(keys)} 个 Key。")
    return "\n".join(lines)


class Main(star.Star):
    """WeChat private-chat binding and account management plugin for Sub2API."""

    def __init__(self, context: star.Context, config: AstrBotConfig):
        super().__init__(context)
        self.config = config

    def _client(self) -> Sub2APIBindClient:
        return Sub2APIBindClient(
            base_url=str(self.config.get("sub2api_api_url") or "http://sub2api:8080"),
            admin_api_key=str(self.config.get("admin_api_key") or ""),
            timeout_seconds=int(self.config.get("timeout_seconds") or 15),
        )

    def _public_url(self) -> str:
        return str(
            self.config.get("sub2api_public_url") or "https://zhisuanapi.cn"
        ).rstrip("/")

    @filter.regex(
        r"^/?(?:(?:绑定|绑定账号|绑定账户|解绑|解绑账号|解绑账户|账号|我的账号|查账号|查询账号|查询账户|查询余额|账户|我的账户|余额|查余额|我的Key|我的key|密钥|兑换|账号帮助|账户帮助|sub2api)(?:\s|$)|查询\s*$)"
    )
    async def handle_command(self, event: AstrMessageEvent):
        """Handle Sub2API account binding and query commands without forwarding to LLM."""
        event.stop_event()
        raw = event.get_message_str().strip().lstrip("/")
        parts = raw.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("账号帮助", "账户帮助", "sub2api"):
            await event.send(MessageChain().message(self._help_text()))
            return

        if not event.is_private_chat():
            if cmd == "兑换":
                msg = "⚠️ 为保护您的卡密安全，请立刻撤回刚才的消息，并私聊我发送 /兑换 卡密。"
            else:
                msg = "为保护您的账户隐私，请私聊我发送该指令（发送 /账号帮助 查看用法）。"
            await event.send(MessageChain().message(msg))
            return

        wxid = event.get_sender_id()
        sender_name = event.get_sender_name() or ""
        client = self._client()

        try:
            if cmd in ("绑定", "绑定账号", "绑定账户"):
                reply = await self._cmd_bind(client, wxid, sender_name)
            elif cmd in ("解绑", "解绑账号", "解绑账户"):
                reply = await self._cmd_unbind(client, wxid)
            elif cmd in (
                "账号",
                "我的账号",
                "查账号",
                "查询",
                "查询账号",
                "查询账户",
                "查询余额",
                "账户",
                "我的账户",
                "余额",
                "查余额",
            ):
                reply = await self._cmd_summary(client, wxid)
            elif cmd in ("我的key", "密钥"):
                reply = await self._cmd_keys(client, wxid)
            elif cmd == "兑换":
                reply = await self._cmd_redeem(client, wxid, arg)
            else:
                reply = self._help_text()
        except Sub2APIError as exc:
            logger.warning(
                "Sub2API command %s failed (%s)", cmd, exc.code or exc.status
            )
            if exc.status == 404 or exc.code == "WECHAT_NOT_BOUND":
                reply = "您尚未绑定 Sub2API 账户，请先发送 /绑定 完成绑定。"
            else:
                reply = f"操作失败：{exc.message}"
        except Exception as exc:
            logger.warning("Sub2API command %s error (%s)", cmd, type(exc).__name__)
            reply = "服务暂时异常，请稍后再试。"

        await event.send(MessageChain().message(reply))

    def _help_text(self) -> str:
        lines = [
            "【Sub2API 账户助手（仅限私聊）】",
            "/绑定  获取专属链接与 8 位绑定码，在网页登录确认即可绑定",
            "/账号 或 /查询 或 /余额  查看余额、活跃订阅、今日与累计用量",
            "/我的Key  查看已创建的 API Key（脱敏显示）",
        ]
        if self.config.get("enable_redeem", True):
            lines.append("/兑换 <卡密>  直接兑换卡密到已绑定账户")
        lines.append("/解绑  解除当前微信与 Sub2API 账户的绑定")
        return "\n".join(lines)

    async def _cmd_bind(
        self, client: Sub2APIBindClient, wxid: str, sender_name: str
    ) -> str:
        data = await client.create_bind_code(wxid, sender_name)
        if data.get("already_bound"):
            email = data.get("bound_email") or "已绑定账户"
            return (
                f"您的微信已绑定 Sub2API 账户（{email}）。\n"
                "发送 /账户 查看余额与用量；如需更换账号，请先发送 /解绑。"
            )
        code = data.get("code") or ""
        bind_path = data.get("bind_path") or f"/bind-wechat?code={code}"
        bind_url = data.get("bind_url") or f"{self._public_url()}{bind_path}"
        minutes = max(1, int(data.get("expires_in") or 300) // 60)
        return (
            "请在浏览器中打开以下链接并登录确认绑定：\n"
            f"{bind_url}\n\n"
            f"一次性绑定码：{code}\n"
            f"有效期：{minutes} 分钟（确认后请发 /账户 查看绑定结果）"
        )

    async def _cmd_unbind(self, client: Sub2APIBindClient, wxid: str) -> str:
        removed = await client.unbind(wxid)
        if not removed:
            return "当前微信尚未绑定任何 Sub2API 账户。"
        return "已解除当前微信与 Sub2API 账户的绑定。如需重新绑定，请发送 /绑定。"

    async def _cmd_summary(self, client: Sub2APIBindClient, wxid: str) -> str:
        summary = await client.get_summary(wxid)
        if not summary.get("bound"):
            return "您尚未绑定 Sub2API 账户，请先发送 /绑定 获取确认链接。"
        return _format_summary(summary)

    async def _cmd_keys(self, client: Sub2APIBindClient, wxid: str) -> str:
        keys = await client.list_keys(wxid)
        return _format_keys(keys)

    async def _cmd_redeem(self, client: Sub2APIBindClient, wxid: str, code: str) -> str:
        if not self.config.get("enable_redeem", True):
            return "管理员未开启微信私聊兑换功能，请前往网页端兑换。"
        if not code:
            return "用法：/兑换 <卡密>"
        res = await client.redeem(wxid, code)
        info = res.get("redeem") if isinstance(res.get("redeem"), dict) else {}
        r_type = info.get("type") or ""
        value = info.get("value")
        new_balance = res.get("new_balance")
        detail = (
            f"类型：{r_type}，面额：{_fmt_usd(value)}"
            if r_type == "balance"
            else "兑换已生效"
        )
        return f"✅ 卡密兑换成功！\n{detail}\n当前账户余额：{_fmt_usd(new_balance)}"
