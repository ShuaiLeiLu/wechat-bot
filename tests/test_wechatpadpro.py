"""Protocol and group isolation regressions."""

import asyncio
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import AsyncMock

import pytest

from astrbot.api.event import MessageChain
from astrbot.api.message_components import At
from astrbot.builtin_stars.pad_games.main import _points
from astrbot.core.platform.sources.wechatpadpro.adapter import WeChatPadPro
from astrbot.core.utils.metrics import Metric


def test_structured_mention_survives_group_alias_and_deduplicates():
    queue = asyncio.Queue()
    pad = WeChatPadPro({"id": "pad", "pad_groups": ["123@chatroom"]}, {}, queue)
    pad._self_id = "wxid_bot"
    row = {
        "conversation_id": "123@chatroom",
        "sender_id": "wxid_a",
        "type": 1,
        "direction": "incoming",
        "is_group": True,
        "content": "@群 里 的 别名\u2005/签到",
        "created_at": int(time.time()),
        "new_msg_id": "1234567890123456789",
        "message_context": {"mentioned_user_ids": ["wxid_bot"]},
    }
    for diff in [
        {"sender_id": "wxid_bot"},
        {"direction": "outgoing"},
        {"conversation_id": "x@chatroom"},
        {"created_at": 1},
        {"message_context": {"mentioned_user_ids": ["someone_else"]}},
        {"message_context": {}},
        {"type": 10000},
        {"is_group": False},
    ]:
        pad._accept(row | diff)
    assert queue.empty()
    pad._accept(row)
    pad._accept(row)
    event = queue.get_nowait()
    assert queue.empty()
    assert event.get_message_str() == "/签到"
    assert event.get_group_id() == "123@chatroom"
    assert event.get_sender_id() == "wxid_a"
    assert isinstance(event.get_messages()[0], At)
    assert event.get_messages()[0].qq == "wxid_bot"


@pytest.mark.asyncio
async def test_empty_allowlist_denies_inbound_and_outbound():
    queue = asyncio.Queue()
    pad = WeChatPadPro({"id": "pad", "pad_groups": []}, {}, queue)
    pad._self_id = "wxid_bot"
    pad._accept(
        {
            "conversation_id": "123@chatroom",
            "is_group": True,
            "sender_id": "wxid_a",
            "type": 1,
            "direction": "incoming",
            "content": "/签到",
            "new_msg_id": "7",
            "created_at": int(time.time()),
        }
    )
    assert queue.empty()
    with pytest.raises(ValueError, match="not enabled"):
        await pad.send_group("123@chatroom", MessageChain().message("test"))


def test_parallel_checkins_credit_once_per_group_and_day(tmp_path):
    path = tmp_path / "scores.db"
    with ThreadPoolExecutor(4) as pool:
        results = list(
            pool.map(
                lambda _: _points(path, "group", "a", "2026-12-29", True), range(4)
            )
        )
    assert sum("签到成功" in r for r in results) == 1
    assert _points(path, "other", "a", "2026-12-29", False) == "本群累计 0 分。"
    assert _points(path, "group", "a", "2026-12-30", True).endswith("累计 20 分。")


@pytest.mark.asyncio
async def test_private_chat_accepts_only_contacts_and_isolates_reply_target(
    monkeypatch,
):
    monkeypatch.setattr(Metric, "upload", AsyncMock())
    queue = asyncio.Queue()
    pad = WeChatPadPro(
        {
            "id": "pad",
            "pad_private": "all",
            "pad_model": "chat/test",
            "pad_prompt": "Speak briefly",
        },
        {},
        queue,
    )
    pad._self_id = "wxid_bot"
    pad._contacts = {"wxid_a", "wxid_b", "gh_company", "filehelper", "wxid_bot"}
    row = {
        "sender_id": "wxid_a",
        "conversation_id": "wxid_a",
        "recipient_id": "wxid_bot",
        "direction": "incoming",
        "type": 1,
        "is_group": False,
        "content": "hello",
        "new_msg_id": "12",
        "created_at": int(time.time()),
    }
    for sender in ["gh_company", "filehelper", "wxid_bot", "stranger"]:
        pad._accept(row | {"sender_id": sender, "conversation_id": sender})
    pad._accept(row | {"conversation_id": "wxid_b"})
    pad._accept(row | {"recipient_id": "wxid_b"})
    pad._accept(row | {"direction": "outgoing"})
    assert queue.empty()
    pad._accept(row)
    event = queue.get_nowait()
    assert event.is_private_chat() and event.get_session_id() == "wxid_a"
    assert event.get_extra("selected_provider") == "chat/test"
    assert event.get_extra("pad_prompt") == "Speak briefly"
    sent = []

    async def capture(path, payload):
        sent.append((path, payload["ToWxid"]))

    pad._request = capture
    await event.send(MessageChain().message("ok"))
    assert sent == [("Msg/SendTxt", "wxid_a")]
    pad.policy.pad_private = "selected"
    pad.policy.pad_friends = ["wxid_b"]
    assert not pad._private_allowed("wxid_a") and pad._private_allowed("wxid_b")
    pad.policy.pad_private = "off"
    assert not pad._private_allowed("wxid_b")


@pytest.mark.asyncio
async def test_contact_pagination_and_unresolved_room():
    pad = WeChatPadPro({"id": "pad", "pad_private": "all"}, {}, asyncio.Queue())

    async def responses(path, body=None):
        if path.startswith("Group/"):
            return {
                "GroupList": ["a@chatroom", "b@chatroom"],
                "group_details": [
                    {
                        "id": "a@chatroom",
                        "name": "Room",
                        "hydrated": True,
                        "member_count": 3,
                        "owner_id": "secret",
                    }
                ],
            }
        if body["currentWxcontactSeq"] == 0:
            return {
                "CountinueFlag": 1,
                "CurrentWxcontactSeq": 3,
                "ContactUsernameList": ["a", "gh_aa"],
            }
        return {"CountinueFlag": 0, "ContactUsernameList": ["b", "a@chatroom"]}

    pad._request = responses
    await pad._load_contacts()
    assert pad._contacts == {"a", "b"}
    groups = (await pad.list_groups())["groups"]
    assert len(groups) == 2 and groups[1]["id"] == "b@chatroom"
    assert "owner_id" not in groups[0] and groups[0]["count"] == 3


@pytest.mark.parametrize(
    ("mode", "content", "mention", "accept"),
    [
        ("mention", "/签到", False, False),
        ("mention", "/签到", True, True),
        ("commands", "/签到", False, True),
        ("commands", "chat", True, False),
        ("mention_commands", "chat", False, False),
        ("all", "chat", False, True),
        ("all", "/斗图", False, False),
        ("mention_commands", "/斗图", True, False),
    ],
)
def test_reply_modes_and_activity_switches(mode, content, mention, accept):
    queue = asyncio.Queue()
    pad = WeChatPadPro(
        {
            "id": "pad",
            "pad_groups": ["a@chatroom"],
            "pad_reply": mode,
            "pad_meme": False,
        },
        {},
        queue,
    )
    pad._self_id = "bot"
    pad._accept(
        {
            "conversation_id": "a@chatroom",
            "sender_id": "user",
            "is_group": True,
            "type": 1,
            "direction": "incoming",
            "content": content,
            "created_at": int(time.time()),
            "new_msg_id": "23",
            "message_context": {"mentioned_user_ids": ["bot"] if mention else []},
        }
    )
    assert (not queue.empty()) == accept
    if accept and mode == "all":
        assert queue.get_nowait().is_wake


def test_model_tuning_is_keyed_by_explicit_provider_and_validates_window():
    from pydantic import ValidationError

    from astrbot.core.platform.sources.wechatpadpro.policy import PadSettings

    key = "remote/deepseek-v41"
    cfg = {
        "id": "pad",
        "pad_model": key,
        "pad_groups": ["r@chatroom"],
        "pad_tuning": {key: {"thinking": True, "effort": "max", "context": 128000}},
    }
    queue = asyncio.Queue()
    pad = WeChatPadPro(cfg, {}, queue)
    pad._self_id = "bot"
    pad._accept(
        {
            "conversation_id": "r@chatroom",
            "sender_id": "member",
            "is_group": True,
            "type": 1,
            "direction": "incoming",
            "content": "/help",
            "created_at": int(time.time()),
            "new_msg_id": "7",
        }
    )
    event = queue.get_nowait()
    assert event.get_extra("chat_thinking") == {key: (True, "max")}
    assert event.get_extra("chat_context_limits") == {key: 128000}
    for invalid in [0, -1, 1.5, True, 1048577]:
        with pytest.raises(ValidationError):
            PadSettings.from_bot({"pad_tuning": {key: {"context": invalid}}})


def test_confirmed_text_delivery_uncertain_receipt_accepted():
    from astrbot.core.platform.sources.wechatpadpro.adapter import (
        _is_confirmed_text_receipt,
    )

    confirmed = {
        "Code": -8,
        "Success": False,
        "CodeValue": "TEXT_DELIVERY_UNCERTAIN",
        "Data": {
            "BaseResponse": {"ret": 0},
            "Count": 1,
            "List": [
                {"Ret": 0, "ClientMsgid": 2597707966, "NewMsgId": 1999844435075319857}
            ],
        },
    }
    assert _is_confirmed_text_receipt(confirmed) is True
    assert _is_confirmed_text_receipt({"Code": -8, "CodeValue": "OTHER"}) is False
    assert (
        _is_confirmed_text_receipt(
            {
                "Code": -8,
                "CodeValue": "TEXT_DELIVERY_UNCERTAIN",
                "Data": {
                    "BaseResponse": {"ret": 0},
                    "List": [{"Ret": 0, "NewMsgId": 0}],
                },
            }
        )
        is False
    )
