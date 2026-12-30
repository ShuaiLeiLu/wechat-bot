"""Unit tests for the Sub2API WeChat private-chat binding plugin."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

PLUGIN_DIR = (
    Path(__file__).resolve().parents[1] / "plugins" / "astrbot_plugin_sub2api_bind"
)


def _load_plugin_module():
    pkg_name = "astrbot_plugin_sub2api_bind_testpkg"
    if pkg_name not in sys.modules:
        pkg_spec = importlib.util.spec_from_loader(
            pkg_name, loader=None, is_package=True
        )
        pkg_mod = importlib.util.module_from_spec(pkg_spec)
        pkg_mod.__path__ = [str(PLUGIN_DIR)]
        sys.modules[pkg_name] = pkg_mod

        client_spec = importlib.util.spec_from_file_location(
            f"{pkg_name}.client", PLUGIN_DIR / "client.py"
        )
        client_mod = importlib.util.module_from_spec(client_spec)
        sys.modules[f"{pkg_name}.client"] = client_mod
        client_spec.loader.exec_module(client_mod)

        main_spec = importlib.util.spec_from_file_location(
            f"{pkg_name}.main", PLUGIN_DIR / "main.py"
        )
        main_mod = importlib.util.module_from_spec(main_spec)
        sys.modules[f"{pkg_name}.main"] = main_mod
        main_spec.loader.exec_module(main_mod)
    return sys.modules[f"{pkg_name}.main"]


class FakeEvent:
    def __init__(
        self,
        text: str,
        *,
        private: bool,
        sender: str = "wxid_alice",
        extras: dict | None = None,
        platform=None,
    ):
        self._text = text
        self._private = private
        self._sender = sender
        self._extras = dict(extras or {})
        self.platform = platform
        self.stopped = False
        self.sent: list[str] = []

    def stop_event(self):
        self.stopped = True

    def get_extra(self, key: str, default=None):
        return self._extras.get(key, default)

    def get_message_str(self) -> str:
        return self._text

    def is_private_chat(self) -> bool:
        return self._private

    def get_sender_id(self) -> str:
        return self._sender

    def get_sender_name(self) -> str:
        return "Alice"

    async def send(self, chain):
        self.sent.append("".join(getattr(c, "text", "") for c in chain.chain))


@pytest.mark.asyncio
async def test_group_chat_blocks_sensitive_commands_and_redeem():
    mod = _load_plugin_module()
    plugin = mod.Main(
        SimpleNamespace(),
        {
            "sub2api_api_url": "http://sub2api:8080",
            "sub2api_public_url": "https://zhisuanapi.cn",
            "admin_api_key": "adm_test",
            "enable_redeem": True,
        },
    )

    ev_bind = FakeEvent("/绑定", private=False)
    await plugin.handle_command(ev_bind)
    assert ev_bind.stopped
    assert "私聊" in ev_bind.sent[0]

    ev_redeem = FakeEvent("/兑换 SECRET-CODE", private=False)
    await plugin.handle_command(ev_redeem)
    assert ev_redeem.stopped
    assert "撤回" in ev_redeem.sent[0]
    assert "SECRET-CODE" not in ev_redeem.sent[0]


@pytest.mark.asyncio
async def test_private_bind_summary_and_redeem_formatting(monkeypatch):
    mod = _load_plugin_module()
    plugin = mod.Main(
        SimpleNamespace(),
        {
            "sub2api_api_url": "http://sub2api:8080",
            "sub2api_public_url": "https://zhisuanapi.cn",
            "admin_api_key": "adm_test",
            "enable_redeem": True,
        },
    )

    fake_client = SimpleNamespace(
        create_bind_code=AsyncMock(
            return_value={
                "already_bound": False,
                "code": "ABCD2345",
                "expires_in": 300,
                "bind_path": "/bind-wechat?code=ABCD2345",
                "bind_url": "",
            }
        ),
        get_summary=AsyncMock(
            return_value={
                "bound": True,
                "email": "alice@example.com",
                "email_masked": "al***e@example.com",
                "status": "active",
                "balance": 12.5,
                "active_api_keys": 2,
                "total_api_keys": 3,
                "subscriptions": [
                    {
                        "group_name": "Pro",
                        "expires_in_days": 14,
                        "daily": {
                            "used_usd": 1.2,
                            "limit_usd": 10.0,
                            "percentage": 12.0,
                        },
                    }
                ],
                "usage": {
                    "today_requests": 8,
                    "today_tokens": 12500,
                    "today_actual_cost": 0.35,
                    "total_requests": 100,
                    "total_tokens": 2_500_000,
                    "total_actual_cost": 9.8,
                },
            }
        ),
        redeem=AsyncMock(
            return_value={
                "redeem": {"type": "balance", "value": 20.0},
                "new_balance": 32.5,
            }
        ),
    )
    monkeypatch.setattr(plugin, "_client", lambda: fake_client)

    ev_bind = FakeEvent("/绑定", private=True)
    await plugin.handle_command(ev_bind)
    assert "https://zhisuanapi.cn/bind-wechat?code=ABCD2345" in ev_bind.sent[0]
    assert "ABCD2345" in ev_bind.sent[0]

    for cmd_text in ("/余额", "/账号", "/查询", "账号", "查询"):
        ev_summary = FakeEvent(cmd_text, private=True)
        await plugin.handle_command(ev_summary)
        assert "alice@example.com" in ev_summary.sent[0]
        assert "$12.50" in ev_summary.sent[0]
        assert "Pro（剩余 14 天）" in ev_summary.sent[0]
        assert "12.5K tokens" in ev_summary.sent[0]
        assert "2.50M tokens" in ev_summary.sent[0]

    ev_redeem = FakeEvent("/兑换 CARD-123", private=True)
    await plugin.handle_command(ev_redeem)
    assert "$20.00" in ev_redeem.sent[0]
    assert "$32.50" in ev_redeem.sent[0]


@pytest.mark.asyncio
async def test_payment_unbound_or_inactive_refuses_without_collecting(monkeypatch):
    mod = _load_plugin_module()
    client_mod = sys.modules["astrbot_plugin_sub2api_bind_testpkg.client"]
    plugin = mod.Main(
        SimpleNamespace(),
        {
            "sub2api_api_url": "http://sub2api:8080",
            "sub2api_public_url": "https://zhisuanapi.cn",
            "admin_api_key": "adm_test",
            "enable_wechat_recharge": True,
            "recharge_usd_per_cny": 1.0,
        },
    )
    platform = SimpleNamespace(
        collect_transfer=AsyncMock(),
        open_red_packet=AsyncMock(),
    )
    payment = {
        "source_type": "transfer",
        "context_id": "ctx_unbound",
        "message_id": "ctx_unbound",
        "feedesc": "￥10.00",
    }

    # Case 1: 404 WECHAT_NOT_BOUND
    fake_client = SimpleNamespace(
        get_summary=AsyncMock(
            side_effect=client_mod.Sub2APIError(404, "not bound", "WECHAT_NOT_BOUND")
        ),
        recharge=AsyncMock(),
    )
    monkeypatch.setattr(plugin, "_client", lambda: fake_client)

    ev = FakeEvent(
        "", private=True, extras={"wechat_payment": payment}, platform=platform
    )
    await plugin.handle_payment(ev)
    assert ev.stopped is True
    assert platform.collect_transfer.await_count == 0
    assert fake_client.recharge.await_count == 0
    assert "/绑定" in ev.sent[0]
    assert "未领取" in ev.sent[0]

    # Case 2: bound but disabled account
    fake_client.get_summary = AsyncMock(
        return_value={"bound": True, "status": "disabled", "email": "alice@example.com"}
    )
    ev2 = FakeEvent(
        "",
        private=True,
        extras={
            "wechat_payment": {
                "source_type": "red_packet",
                "context_id": "ctx_rp",
                "message_id": "ctx_rp",
            }
        },
        platform=platform,
    )
    await plugin.handle_payment(ev2)
    assert ev2.stopped is True
    assert platform.open_red_packet.await_count == 0
    assert "未领取" in ev2.sent[0]


@pytest.mark.asyncio
async def test_private_transfer_and_red_packet_recharge_happy_path_and_retry(
    monkeypatch,
):
    mod = _load_plugin_module()
    client_mod = sys.modules["astrbot_plugin_sub2api_bind_testpkg.client"]
    plugin = mod.Main(
        SimpleNamespace(),
        {
            "sub2api_api_url": "http://sub2api:8080",
            "sub2api_public_url": "https://zhisuanapi.cn",
            "admin_api_key": "adm_test",
            "enable_wechat_recharge": True,
            "recharge_usd_per_cny": 1.0,
        },
    )

    # Normal text message must NOT be stopped by handle_payment
    ev_normal = FakeEvent("你好", private=True)
    await plugin.handle_payment(ev_normal)
    assert ev_normal.stopped is False
    assert ev_normal.sent == []

    # Transfer: transient timeout on first recharge attempt retries and succeeds
    platform = SimpleNamespace(
        collect_transfer=AsyncMock(
            return_value={"amount_fen": 1250, "external_ref": "tx_9001"}
        ),
        open_red_packet=AsyncMock(
            return_value={"amount_fen": 500, "external_ref": "recv_88"}
        ),
    )
    fake_client = SimpleNamespace(
        get_summary=AsyncMock(
            return_value={
                "bound": True,
                "status": "active",
                "email": "alice@example.com",
            }
        ),
        recharge=AsyncMock(
            side_effect=[
                client_mod.Sub2APIError(504, "timeout", "TIMEOUT"),
                {
                    "email": "alice@example.com",
                    "credit_usd": 12.5,
                    "new_balance": 22.5,
                    "already_credited": False,
                },
            ]
        ),
    )
    monkeypatch.setattr(plugin, "_client", lambda: fake_client)

    ev_tf = FakeEvent(
        "",
        private=True,
        extras={
            "wechat_payment": {
                "source_type": "transfer",
                "context_id": "ctx_1",
                "message_id": "ctx_1",
                "feedesc": "￥12.50",
            }
        },
        platform=platform,
    )
    await plugin.handle_payment(ev_tf)
    assert ev_tf.stopped is True
    assert platform.collect_transfer.await_count == 1
    assert fake_client.recharge.await_count == 2
    assert fake_client.recharge.await_args.kwargs["idempotency_key"] == (
        "wechat:transfer:tx_9001"
    )
    assert "alice@example.com" in ev_tf.sent[0]
    assert "¥12.50" in ev_tf.sent[0]
    assert "+$12.50" in ev_tf.sent[0]
    assert "$22.50" in ev_tf.sent[0]

    # Red packet with custom rate
    plugin.config["recharge_usd_per_cny"] = 0.5
    fake_client.recharge = AsyncMock(
        return_value={
            "email": "alice@example.com",
            "credit_usd": 2.5,
            "new_balance": 25.0,
            "already_credited": False,
        }
    )
    ev_rp = FakeEvent(
        "",
        private=True,
        extras={
            "wechat_payment": {
                "source_type": "red_packet",
                "context_id": "ctx_rp",
                "message_id": "ctx_rp",
            }
        },
        platform=platform,
    )
    await plugin.handle_payment(ev_rp)
    assert ev_rp.stopped is True
    assert platform.open_red_packet.await_count == 1
    assert fake_client.recharge.await_args.kwargs["idempotency_key"] == (
        "wechat:red_packet:recv_88"
    )
    assert fake_client.recharge.await_args.kwargs["rate_usd_per_cny"] == 0.5
    assert "¥5.00" in ev_rp.sent[0]
    assert "+$2.50" in ev_rp.sent[0]


@pytest.mark.asyncio
async def test_low_balance_alert_notifies_once_and_resets_after_topup(
    monkeypatch, tmp_path
):
    mod = _load_plugin_module()
    sent_alerts: list[tuple[str, str]] = []

    class FakePlatform:
        _self_id = "wxid_bot"

        def meta(self):
            return SimpleNamespace(name="wechatpadpro")

        async def send_private(self, wxid: str, chain):
            sent_alerts.append(
                (wxid, "".join(getattr(c, "text", "") for c in chain.chain))
            )

    ctx = SimpleNamespace(
        platform_manager=SimpleNamespace(get_insts=lambda: [FakePlatform()])
    )
    plugin = mod.Main(
        ctx,
        {
            "sub2api_api_url": "http://sub2api:8080",
            "sub2api_public_url": "https://zhisuanapi.cn",
            "admin_api_key": "adm_test",
            "enable_low_balance_alert": True,
            "low_balance_threshold_usd": 20.0,
        },
    )
    plugin._state_path_override = tmp_path / "low_balance_notified.json"

    balances = [
        {
            "wxid": "wxid_alice",
            "email": "alice@example.com",
            "balance": 8.61,
            "status": "active",
        },
        {
            "wxid": "wxid_bob",
            "email": "bob@example.com",
            "balance": 25.0,
            "status": "active",
        },
        {
            "wxid": "wxid_disabled",
            "email": "dis@example.com",
            "balance": 1.0,
            "status": "disabled",
        },
    ]
    fake_client = SimpleNamespace(
        is_configured=lambda: True,
        list_bound_balances=AsyncMock(side_effect=lambda: balances),
    )
    monkeypatch.setattr(plugin, "_client", lambda: fake_client)

    # 1st check: alice < $20 gets notified once; bob >= $20 and disabled skipped.
    assert await plugin._check_low_balances_once() == 1
    assert len(sent_alerts) == 1
    assert sent_alerts[0][0] == "wxid_alice"
    assert "alice@example.com" in sent_alerts[0][1]
    assert "$8.61" in sent_alerts[0][1]
    assert "$20.00" in sent_alerts[0][1]

    # 2nd check while still < $20: MUST NOT push again!
    balances[0]["balance"] = 5.0
    assert await plugin._check_low_balances_once() == 0
    assert len(sent_alerts) == 1

    # Top-up above $20 resets state; next drop below $20 notifies once again.
    balances[0]["balance"] = 20.0
    assert await plugin._check_low_balances_once() == 0
    balances[0]["balance"] = 19.99
    assert await plugin._check_low_balances_once() == 1
    assert len(sent_alerts) == 2
    assert "$19.99" in sent_alerts[1][1]
