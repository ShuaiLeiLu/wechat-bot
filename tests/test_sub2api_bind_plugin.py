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
    def __init__(self, text: str, *, private: bool, sender: str = "wxid_alice"):
        self._text = text
        self._private = private
        self._sender = sender
        self.stopped = False
        self.sent: list[str] = []

    def stop_event(self):
        self.stopped = True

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
