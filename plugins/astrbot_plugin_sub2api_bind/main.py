"""AstrBot plugin for account-level WeChat private-chat binding to Sub2API."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from astrbot.api import AstrBotConfig, logger, star
from astrbot.api.event import AstrMessageEvent, MessageChain, filter
from astrbot.api.star import StarTools

from .client import Sub2APIBindClient, Sub2APIError


def _fmt_usd(value: float | int | None) -> str:
    try:
        return f"${float(value or 0):.2f}"
    except (TypeError, ValueError):
        return "$0.00"


def _fmt_cny_fen(amount_fen: int) -> str:
    return f"¥{int(amount_fen) / 100:.2f}"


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
        self._alert_task: asyncio.Task | None = None
        self._state_path_override: Path | None = None

    async def initialize(self) -> None:
        if self._alert_task is None or self._alert_task.done():
            self._alert_task = asyncio.create_task(self._low_balance_loop())

    async def terminate(self) -> None:
        if self._alert_task and not self._alert_task.done():
            self._alert_task.cancel()
            try:
                await self._alert_task
            except asyncio.CancelledError:
                pass
        self._alert_task = None

    def _alert_state_path(self) -> Path:
        if self._state_path_override is not None:
            return self._state_path_override
        data_dir = StarTools.get_data_dir("astrbot_plugin_sub2api_bind")
        data_dir.mkdir(parents=True, exist_ok=True)
        return data_dir / "low_balance_notified.json"

    def _load_notified_state(self) -> dict[str, dict]:
        path = self._alert_state_path()
        if not path.exists():
            return {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return {str(k): v for k, v in raw.items() if isinstance(v, dict)}
        except (OSError, json.JSONDecodeError, ValueError):
            logger.warning("Failed to read low-balance alert state; starting clean")
        return {}

    def _save_notified_state(self, state: dict[str, dict]) -> None:
        path = self._alert_state_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(path)

    def _clear_notified_wxid(self, wxid: str) -> None:
        state = self._load_notified_state()
        if wxid in state:
            state.pop(wxid, None)
            self._save_notified_state(state)

    def _get_wechat_platform(self):
        pm = getattr(self.context, "platform_manager", None)
        if pm is None or not hasattr(pm, "get_insts"):
            return None
        for inst in pm.get_insts():
            meta = inst.meta() if hasattr(inst, "meta") else None
            if (
                meta is not None
                and getattr(meta, "name", "") == "wechatpadpro"
                and hasattr(inst, "send_private")
                and getattr(inst, "_self_id", "")
            ):
                return inst
        return None

    async def _low_balance_loop(self) -> None:
        # Wait briefly so WeChatPadPro finishes connecting and syncing contacts.
        await asyncio.sleep(20)
        while True:
            try:
                await self._check_low_balances_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(
                    "Low-balance check iteration failed (%s): %s",
                    type(exc).__name__,
                    exc,
                )
            try:
                interval_min = int(
                    self.config.get("low_balance_check_interval_minutes") or 5
                )
            except (TypeError, ValueError):
                interval_min = 5
            await asyncio.sleep(max(60, interval_min * 60))

    async def _check_low_balances_once(self) -> int:
        if not self.config.get("enable_low_balance_alert", True):
            return 0
        try:
            threshold = float(self.config.get("low_balance_threshold_usd") or 20.0)
        except (TypeError, ValueError):
            threshold = 20.0
        if threshold <= 0:
            return 0

        client = self._client()
        if not client.is_configured():
            return 0
        platform = self._get_wechat_platform()
        if platform is None:
            return 0

        items = await client.list_bound_balances()
        state = self._load_notified_state()
        dirty = False

        active_wxids = {
            str(item.get("wxid") or "").strip()
            for item in items
            if isinstance(item, dict) and item.get("wxid")
        }
        for stale in list(state):
            if stale not in active_wxids:
                state.pop(stale, None)
                dirty = True

        sent_count = 0
        for item in items:
            if not isinstance(item, dict):
                continue
            wxid = str(item.get("wxid") or "").strip()
            if not wxid or item.get("status") != "active":
                continue
            try:
                balance = float(item.get("balance") or 0.0)
            except (TypeError, ValueError):
                continue

            if balance >= threshold:
                if wxid in state:
                    state.pop(wxid, None)
                    dirty = True
                continue

            if wxid in state:
                continue

            email = str(item.get("email") or "-")
            msg = (
                "⚠️ Sub2API 余额不足提醒\n"
                f"账号：{email}\n"
                f"当前余额：{_fmt_usd(balance)}（已低于 {_fmt_usd(threshold)} 提醒阈值）\n"
                "可直接私聊我微信转账、发红包或发送 /兑换 <卡密> 快速充值。"
            )
            try:
                await platform.send_private(wxid, MessageChain().message(msg))
            except Exception as exc:
                logger.warning("Failed to send low-balance alert to %s: %s", wxid, exc)
                continue

            state[wxid] = {
                "notified_at": int(time.time()),
                "balance": round(balance, 4),
                "threshold": threshold,
            }
            self._save_notified_state(state)
            dirty = False
            sent_count += 1

        if dirty:
            self._save_notified_state(state)
        return sent_count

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
        if self.config.get("enable_wechat_recharge", True):
            try:
                rate = float(self.config.get("recharge_usd_per_cny") or 1.0)
            except (TypeError, ValueError):
                rate = 1.0
            lines.append(
                f"私聊转账 / 发红包  自动收款并充值余额（1 元 = {_fmt_usd(rate)}）"
            )
        lines.append("/解绑  解除当前微信与 Sub2API 账户的绑定")
        return "\n".join(lines)

    @filter.event_message_type(filter.EventMessageType.PRIVATE_MESSAGE, priority=100)
    async def handle_payment(self, event: AstrMessageEvent):
        """Auto-collect private transfers and red packets for bound Sub2API accounts."""
        payment = event.get_extra("wechat_payment")
        if not isinstance(payment, dict):
            return
        event.stop_event()

        if not event.is_private_chat():
            return
        if not self.config.get("enable_wechat_recharge", True):
            return

        source_type = str(payment.get("source_type") or "").strip()
        if source_type == "transfer":
            if not self.config.get("enable_transfer_recharge", True):
                return
            label = "转账"
        elif source_type == "red_packet":
            if not self.config.get("enable_red_packet_recharge", True):
                return
            label = "红包"
        else:
            return

        context_id = str(payment.get("context_id") or "").strip()
        if not context_id:
            return

        try:
            rate = float(self.config.get("recharge_usd_per_cny") or 1.0)
        except (TypeError, ValueError):
            rate = 0.0
        if rate <= 0:
            logger.error(
                "Invalid recharge_usd_per_cny config; refusing to collect %s",
                source_type,
            )
            return

        wxid = event.get_sender_id()
        client = self._client()

        # Pre-check binding BEFORE collecting transfer or opening red packet so
        # funds from unbound/inactive users are never accepted.
        try:
            summary = await client.get_summary(wxid)
        except Sub2APIError as exc:
            if exc.status == 404 or exc.code == "WECHAT_NOT_BOUND":
                await event.send(
                    MessageChain().message(
                        f"⚠️ 您尚未绑定 Sub2API 账户，本次{label}未领取（将自动退回）。\n"
                        "请先发送 /绑定 完成绑定后再私聊转账或发红包充值。"
                    )
                )
                return
            logger.warning(
                "Pre-check binding failed before %s (%s)",
                source_type,
                exc.code or exc.status,
            )
            await event.send(
                MessageChain().message(
                    f"⚠️ 暂时无法校验您的 Sub2API 绑定状态，本次{label}未领取，请稍后重试。"
                )
            )
            return
        except Exception as exc:
            logger.warning(
                "Pre-check binding error before %s (%s)",
                source_type,
                type(exc).__name__,
            )
            await event.send(
                MessageChain().message(
                    f"⚠️ 暂时无法校验您的 Sub2API 绑定状态，本次{label}未领取，请稍后重试。"
                )
            )
            return

        if not summary.get("bound"):
            await event.send(
                MessageChain().message(
                    f"⚠️ 您尚未绑定 Sub2API 账户，本次{label}未领取（将自动退回）。\n"
                    "请先发送 /绑定 完成绑定后再私聊转账或发红包充值。"
                )
            )
            return
        if summary.get("status") != "active":
            await event.send(
                MessageChain().message(
                    f"⚠️ 您绑定的 Sub2API 账户当前状态异常（{summary.get('status') or '不可用'}），"
                    f"本次{label}未领取，请联系管理员处理。"
                )
            )
            return

        platform = getattr(event, "platform", None)
        try:
            if source_type == "transfer":
                collected = await platform.collect_transfer(
                    context_id,
                    fallback_feedesc=str(payment.get("feedesc") or ""),
                )
                ref = (
                    str(collected.get("external_ref") or "").strip()
                    or str(payment.get("transaction_id") or "").strip()
                    or str(payment.get("transfer_id") or "").strip()
                    or str(payment.get("message_id") or "").strip()
                    or context_id
                )
                idempotency_key = f"wechat:transfer:{ref}"
            else:
                collected = await platform.open_red_packet(context_id)
                ref = (
                    str(collected.get("external_ref") or "").strip()
                    or str(payment.get("pay_msg_id") or "").strip()
                    or str(payment.get("send_id") or "").strip()
                    or str(payment.get("message_id") or "").strip()
                    or context_id
                )
                idempotency_key = f"wechat:red_packet:{ref}"
        except Exception as exc:
            logger.warning(
                "WeChat %s collection failed for %s: %s",
                source_type,
                wxid,
                exc,
            )
            await event.send(
                MessageChain().message(
                    f"⚠️ {label}领取失败，本次未入账，请稍后重试或重新发起。"
                )
            )
            return

        amount_fen = int(collected.get("amount_fen") or 0)
        if amount_fen <= 0:
            logger.error(
                "Collected %s for %s returned invalid amount_fen=%s (ref=%s)",
                source_type,
                wxid,
                amount_fen,
                ref,
            )
            await event.send(
                MessageChain().message(
                    f"⚠️ {label}金额解析异常，请联系管理员核对凭证号：{idempotency_key}"
                )
            )
            return

        res = None
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                res = await client.recharge(
                    wxid,
                    idempotency_key=idempotency_key,
                    source_type=source_type,
                    amount_fen=amount_fen,
                    rate_usd_per_cny=rate,
                    external_ref=ref,
                    notes=f"微信私聊{label}自动充值 {_fmt_cny_fen(amount_fen)} (ref: {ref})",
                )
                last_exc = None
                break
            except Sub2APIError as exc:
                last_exc = exc
                retryable = (
                    exc.code in ("TIMEOUT", "NETWORK_ERROR") or exc.status >= 500
                )
                if not retryable or attempt == 2:
                    break
                await asyncio.sleep(0.5 * (attempt + 1))
            except Exception as exc:
                last_exc = exc
                if attempt == 2:
                    break
                await asyncio.sleep(0.5 * (attempt + 1))

        if last_exc is not None or not isinstance(res, dict):
            logger.error(
                "CRITICAL: WeChat %s collected (%s fen) for %s but Sub2API credit failed (key=%s): %s",
                source_type,
                amount_fen,
                wxid,
                idempotency_key,
                last_exc,
            )
            await event.send(
                MessageChain().message(
                    f"⚠️ 已收到您的{label}（{_fmt_cny_fen(amount_fen)}），但写入 Sub2API 余额时出现异常。\n"
                    f"请勿重复{label}，请将以下凭证号发送给管理员补单：\n"
                    f"凭证号：{idempotency_key}"
                )
            )
            return

        email = (
            res.get("email")
            or summary.get("email")
            or summary.get("email_masked")
            or "-"
        )
        credit_usd = res.get("credit_usd")
        if credit_usd is None:
            credit_usd = res.get("credited_usd")
        new_balance = res.get("new_balance")
        try:
            threshold = float(self.config.get("low_balance_threshold_usd") or 20.0)
            if new_balance is not None and float(new_balance) >= threshold:
                self._clear_notified_wxid(wxid)
        except (TypeError, ValueError, OSError):
            pass
        await event.send(
            MessageChain().message(
                f"✅ 微信{label}充值成功！\n"
                f"账号：{email}\n"
                f"实收金额：{_fmt_cny_fen(amount_fen)}\n"
                f"折算入账：+{_fmt_usd(credit_usd)}\n"
                f"当前余额：{_fmt_usd(new_balance)}\n"
                f"单号：{ref}"
            )
        )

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
        try:
            self._clear_notified_wxid(wxid)
        except OSError:
            pass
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
