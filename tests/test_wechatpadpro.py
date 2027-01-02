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
async def test_contact_pagination_and_unresolved_room(tmp_path):
    pad = WeChatPadPro({"id": "pad", "pad_private": "all"}, {}, asyncio.Queue())
    pad._groups_cache_path_override = tmp_path / "groups_cache.json"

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


def test_private_transfer_and_red_packet_intake_and_group_isolation():
    queue = asyncio.Queue()
    pad = WeChatPadPro(
        {"id": "pad", "pad_groups": ["123@chatroom"], "pad_private": "all"},
        {},
        queue,
    )
    pad._self_id = "wxid_bot"
    pad._contacts = {"wxid_alice"}
    now = int(time.time())

    transfer_row = {
        "conversation_id": "wxid_alice",
        "sender_id": "wxid_alice",
        "recipient_id": "wxid_bot",
        "direction": "incoming",
        "is_group": False,
        "type": 49,
        "kind": "app",
        "new_msg_id": "9001",
        "created_at": now,
        "xml_fields": {
            "paysubtype": "1",
            "feedesc": "￥12.50",
            "transferid": "tf_1",
            "transcationid": "tx_1",
        },
        "app": {
            "category": "payment_notice",
            "description": "向你转账12.50元",
            "transfer": {
                "collect_ready": True,
                "collect_context": {"context_id": "9001"},
            },
        },
    }
    red_packet_row = {
        "conversation_id": "wxid_alice",
        "sender_id": "wxid_alice",
        "recipient_id": "wxid_bot",
        "direction": "incoming",
        "is_group": False,
        "type": 49,
        "kind": "app",
        "new_msg_id": "9002",
        "created_at": now,
        "app": {
            "category": "red_packet_notice",
            "title": "恭喜发财",
            "red_packet": {
                "receive_ready": True,
                "sendid": "send_99",
                "paymsgid": "pay_99",
                "receive_context": {"context_id": "9002"},
            },
        },
    }

    # Must drop: group red packet, group transfer, receipt card (paysubtype=3),
    # already-collected description, outgoing, stranger.
    pad._accept(
        red_packet_row
        | {"is_group": True, "conversation_id": "123@chatroom", "new_msg_id": "9101"}
    )
    pad._accept(
        transfer_row
        | {"is_group": True, "conversation_id": "123@chatroom", "new_msg_id": "9102"}
    )
    pad._accept(
        transfer_row
        | {
            "new_msg_id": "9103",
            "xml_fields": {"paysubtype": "3", "feedesc": "￥12.50"},
        }
    )
    pad._accept(
        transfer_row
        | {
            "new_msg_id": "9104",
            "app": transfer_row["app"] | {"description": "已收款￥12.50"},
        }
    )
    pad._accept(transfer_row | {"direction": "outgoing", "new_msg_id": "9105"})
    pad._accept(
        transfer_row
        | {
            "sender_id": "wxid_stranger",
            "conversation_id": "wxid_stranger",
            "new_msg_id": "9106",
        }
    )
    assert queue.empty()

    # Valid private transfer + duplicate suppression
    pad._accept(transfer_row)
    pad._accept(transfer_row)
    ev1 = queue.get_nowait()
    assert ev1.is_private_chat()
    assert ev1.is_wake is True
    assert ev1.is_at_or_wake_command is False
    assert ev1.get_extra("wechat_payment") == {
        "source_type": "transfer",
        "context_id": "9001",
        "message_id": "9001",
        "feedesc": "￥12.50",
        "transfer_id": "tf_1",
        "transaction_id": "tx_1",
        "memo": "",
        "description": "向你转账12.50元",
    }

    # Valid private red packet
    pad._accept(red_packet_row)
    ev2 = queue.get_nowait()
    assert queue.empty()
    assert ev2.is_wake is True
    assert ev2.is_at_or_wake_command is False
    assert ev2.get_extra("wechat_payment")["source_type"] == "red_packet"
    assert ev2.get_extra("wechat_payment")["context_id"] == "9002"
    assert ev2.get_extra("wechat_payment")["send_id"] == "send_99"


@pytest.mark.asyncio
async def test_collect_transfer_and_open_red_packet_parsing():
    import base64
    import json

    pad = WeChatPadPro({"id": "pad", "pad_private": "all"}, {}, asyncio.Queue())
    pad._self_id = "wxid_bot"

    encoded = base64.b64encode(
        json.dumps({"retcode": "0", "fee": "1580", "transaction_id": "tx_abc"}).encode()
    ).decode()
    pad._request = AsyncMock(
        return_value={"BaseResponse": {"ret": 0}, "retText": {"buffer": encoded}}
    )
    res = await pad.collect_transfer("ctx_1", fallback_feedesc="￥99.00")
    assert res["amount_fen"] == 1580
    assert res["external_ref"] == "tx_abc"

    # Fallback to XML fee text only when TenPay confirms receipt without echoing fee
    pad._request = AsyncMock(
        return_value={
            "BaseResponse": {"ret": 0},
            "reqText": {"buffer": '{"retcode":"0","trans_id":"tf_77"}'},
        }
    )
    res2 = await pad.collect_transfer("ctx_2", fallback_feedesc="￥20.50")
    assert res2["amount_fen"] == 2050
    assert res2["external_ref"] == "tf_77"

    # Non-zero retcode must fail even if fallback_feedesc is present
    pad._request = AsyncMock(
        return_value={"reqText": {"buffer": '{"retcode":"268492","retmsg":"expired"}'}}
    )
    with pytest.raises(RuntimeError, match="expired"):
        await pad.collect_transfer("ctx_3", fallback_feedesc="￥20.50")

    # Red packet happy path + zero-amount rejection
    pad._request = AsyncMock(
        return_value={
            "retcode": 0,
            "amount": 888,
            "receiveId": "recv_1",
            "sendId": "send_1",
        }
    )
    rp = await pad.open_red_packet("ctx_rp1")
    assert rp["amount_fen"] == 888
    assert rp["external_ref"] == "recv_1"

    pad._request = AsyncMock(
        return_value={"retcode": 0, "amount": 0, "statusMess": "已领完"}
    )
    with pytest.raises(RuntimeError, match="已领完"):
        await pad.open_red_packet("ctx_rp2")


def test_auto_accept_and_invite_policy_validation_and_keyword_matching():
    from pydantic import ValidationError

    from astrbot.core.platform.sources.wechatpadpro.policy import (
        PadSettings,
        matches_invite_keyword,
    )

    settings = PadSettings.from_bot(
        {
            "pad_auto_accept_friend": True,
            "pad_auto_accept_delay": 3,
            "pad_invite_enabled": True,
            "pad_invite_group": "58203710927@chatroom",
            "pad_invite_keywords": [" 售后 ", "群", "售后", ""],
            "pad_invite_reply": "欢迎进群",
        }
    )
    assert settings.pad_auto_accept_friend is True
    assert settings.pad_auto_accept_delay == 3
    assert settings.pad_invite_keywords == ["售后", "群"]

    with pytest.raises(ValidationError):
        PadSettings.from_bot({"pad_invite_group": "not_a_group"})
    with pytest.raises(ValidationError):
        PadSettings.from_bot({"pad_auto_accept_delay": 99})

    kws = ["售后", "群", "进群"]
    assert matches_invite_keyword("售后", kws) is True
    assert matches_invite_keyword("/售后", kws) is True
    assert matches_invite_keyword("拉我进售后群", kws) is True
    assert matches_invite_keyword("群", kws) is True
    assert matches_invite_keyword("拉我进群", kws) is True
    assert matches_invite_keyword("/绑定", kws) is False
    assert (
        matches_invite_keyword(
            "今天路过人民广场发现人群非常热闹大家都在拍照打卡", kws
        )
        is False
    )


@pytest.mark.asyncio
async def test_private_keyword_auto_invite_with_large_group_fallback_and_auto_accept():
    queue = asyncio.Queue()
    pad = WeChatPadPro(
        {
            "id": "pad",
            "pad_groups": ["123@chatroom"],
            "pad_private": "all",
            "pad_auto_accept_friend": True,
            "pad_auto_accept_delay": 2,
            "pad_invite_enabled": True,
            "pad_invite_group": "58203710927@chatroom",
            "pad_invite_keywords": ["售后", "群"],
        },
        {},
        queue,
    )
    pad._self_id = "wxid_bot"
    pad._contacts = {"wxid_alice"}

    calls: list[tuple[str, dict]] = []

    async def fake_request(path, payload=None):
        calls.append((path, payload))
        if path == "Group/AddChatRoomMember":
            raise RuntimeError("WeChatPadPro Group/AddChatRoomMember failed (-2028)")
        return {}

    pad._request = fake_request

    await pad.sync_auto_accept_friend()
    assert calls[-1] == (
        "Friend/AutoAccept",
        {
            "enabled": True,
            "scenes": [],
            "delay_seconds": 2,
            "process_pending": True,
        },
    )

    # Group message containing keyword must NOT trigger auto-invite
    pad._accept(
        {
            "conversation_id": "123@chatroom",
            "sender_id": "wxid_alice",
            "direction": "incoming",
            "is_group": True,
            "type": 1,
            "content": "售后",
            "new_msg_id": "7001",
            "created_at": int(time.time()),
            "message_context": {"mentioned_user_ids": ["wxid_bot"]},
        }
    )
    assert not queue.empty()
    queue.get_nowait()

    # Private message containing keyword triggers invite + fallback + private confirmation, NOT LLM queue
    pad._accept(
        {
            "conversation_id": "wxid_alice",
            "sender_id": "wxid_alice",
            "recipient_id": "wxid_bot",
            "direction": "incoming",
            "is_group": False,
            "type": 1,
            "content": "售后",
            "new_msg_id": "7002",
            "created_at": int(time.time()),
        }
    )
    assert queue.empty()
    await asyncio.gather(*list(pad._bg_tasks))

    paths = [p for p, _ in calls]
    assert "Group/AddChatRoomMember" in paths
    assert "Group/InviteChatRoomMember" in paths
    send_calls = [payload for p, payload in calls if p == "Msg/SendTxt"]
    assert len(send_calls) == 1
    assert send_calls[0]["ToWxid"] == "wxid_alice"
    assert "入群邀请" in send_calls[0]["Content"]


@pytest.mark.asyncio
async def test_upload_image_uses_extended_timeout_and_skips_blank_trailing_text():
    from contextlib import asynccontextmanager

    import aiohttp

    from astrbot.api.message_components import Image, Plain

    pad = WeChatPadPro(
        {"id": "pad", "pad_url": "http://pad.local", "pad_groups": ["123@chatroom"]},
        {},
        asyncio.Queue(),
    )
    calls = []

    class FakeClient:
        @asynccontextmanager
        async def request(self, method, url, **kwargs):
            calls.append((method, url, kwargs))

            class FakeResp:
                def raise_for_status(self):
                    pass

                async def json(self, content_type=None):
                    return {"Success": True, "Code": 0, "Data": {}}

            yield FakeResp()

    pad._client = FakeClient()
    chain = MessageChain(chain=[Image.fromBase64("AAAA"), Plain(" ")])
    await pad.send_group("123@chatroom", chain)

    assert len(calls) == 1
    method, url, kwargs = calls[0]
    assert method == "POST"
    assert url == "http://pad.local/api/Msg/UploadImg"
    assert kwargs["json"] == {"Base64": "AAAA", "ToWxid": "123@chatroom"}
    assert kwargs["timeout"] == aiohttp.ClientTimeout(total=90)


def test_holiday_calendar_solar_and_lunar_accuracy():
    from datetime import date

    from astrbot.core.platform.sources.wechatpadpro.holidays import (
        build_holiday_greeting,
        holidays_for_date,
        upcoming_holidays,
    )

    assert [h.name for h in holidays_for_date(date(2027, 1, 1))] == ["元旦"]
    assert [h.name for h in holidays_for_date(date(2027, 2, 5))] == ["除夕"]
    assert [h.name for h in holidays_for_date(date(2027, 2, 6))] == ["春节"]
    assert [h.name for h in holidays_for_date(date(2027, 2, 20))] == ["元宵节"]
    assert [h.name for h in holidays_for_date(date(2027, 4, 5))] == ["清明节"]
    assert [h.name for h in holidays_for_date(date(2027, 6, 9))] == ["端午节"]
    assert [h.name for h in holidays_for_date(date(2027, 9, 15))] == ["中秋节"]
    # Leap-month year (2028 has leap 5th month) still resolves post-leap holidays accurately
    assert [h.name for h in holidays_for_date(date(2028, 8, 26))] == ["七夕节"]
    assert [h.name for h in holidays_for_date(date(2028, 10, 3))] == ["中秋节"]
    assert holidays_for_date(date(2027, 1, 2)) == []

    # Qingming default greeting should never say "快乐"
    qm = build_holiday_greeting(date(2027, 4, 5))
    assert qm is not None and "快乐" not in qm[1]

    # Custom template supports {holiday} and {year}
    custom = build_holiday_greeting(
        date(2027, 1, 1), template="祝大家 {year} {holiday}大吉！"
    )
    assert custom == ("new_year", "祝大家 2027 元旦大吉！")

    upcoming = upcoming_holidays(date(2026, 12, 31), limit=3)
    assert upcoming == [
        {"date": "2027-01-01", "name": "元旦"},
        {"date": "2027-02-05", "name": "除夕"},
        {"date": "2027-02-06", "name": "春节"},
    ]


@pytest.mark.asyncio
async def test_midnight_holiday_dispatch_window_idempotency_and_targets(tmp_path):
    from datetime import datetime

    from astrbot.core.platform.platform import PlatformStatus
    from astrbot.core.platform.sources.wechatpadpro.holidays import SHANGHAI_TZ

    pad = WeChatPadPro(
        {
            "id": "pad",
            "pad_groups": ["111@chatroom", "222@chatroom"],
            "pad_holiday_enabled": True,
            "pad_holiday_groups": [],
            "pad_holiday_template": "",
        },
        {},
        asyncio.Queue(),
    )
    pad._self_id = "wxid_bot"
    pad.status = PlatformStatus.RUNNING
    pad._holiday_state_path_override = tmp_path / "holiday_sent.json"

    sent: list[tuple[str, str]] = []

    async def fake_request(path, payload=None):
        if path == "Msg/SendTxt":
            sent.append((payload["ToWxid"], payload["Content"]))
        return {}

    pad._request = fake_request

    # Outside midnight window (00:15 or 23:59) -> must not send
    assert (
        await pad._dispatch_holiday_greetings(
            datetime(2027, 1, 1, 0, 15, 0, tzinfo=SHANGHAI_TZ)
        )
        == 0
    )
    assert (
        await pad._dispatch_holiday_greetings(
            datetime(2026, 12, 31, 23, 59, 59, tzinfo=SHANGHAI_TZ)
        )
        == 0
    )
    assert sent == []

    # At 2027-01-01 00:00:01 -> sends once to each enabled group
    midnight = datetime(2027, 1, 1, 0, 0, 1, tzinfo=SHANGHAI_TZ)
    assert await pad._dispatch_holiday_greetings(midnight) == 2
    assert [g for g, _ in sent] == ["111@chatroom", "222@chatroom"]
    assert "2027 元旦快乐" in sent[0][1]

    # Second tick inside 00:00-00:09 (or after restart) -> idempotent, sends 0
    assert await pad._dispatch_holiday_greetings(midnight) == 0
    assert len(sent) == 2

    # Explicit pad_holiday_groups overrides pad_groups (fixed template when AI is off)
    pad.policy.pad_holiday_ai = False
    pad.policy.pad_holiday_groups = ["999@chatroom"]
    pad.policy.pad_holiday_template = "🎉 {year} {holiday}好！"
    spring = datetime(2027, 2, 6, 0, 0, 2, tzinfo=SHANGHAI_TZ)
    assert await pad._dispatch_holiday_greetings(spring) == 1
    assert sent[-1] == ("999@chatroom", "🎉 2027 春节好！")


@pytest.mark.asyncio
async def test_ai_holiday_greeting_generates_distinct_per_group_and_falls_back(
    tmp_path,
):
    from datetime import datetime

    from astrbot.core.platform.platform import PlatformStatus
    from astrbot.core.platform.sources.wechatpadpro.adapter import save_cached_groups
    from astrbot.core.platform.sources.wechatpadpro.holidays import SHANGHAI_TZ

    cache_file = tmp_path / "groups.json"
    save_cached_groups(
        "pad",
        [
            {"id": "111@chatroom", "name": "智算", "alias": "", "count": 74},
            {"id": "222@chatroom", "name": "薅秃全球", "alias": "", "count": 311},
        ],
        True,
        cache_path=cache_file,
    )

    pad = WeChatPadPro(
        {
            "id": "pad",
            "pad_model": "deepseek-chat/deepseek-v41",
            "pad_groups": ["111@chatroom", "222@chatroom"],
            "pad_holiday_enabled": True,
            "pad_holiday_ai": True,
            "pad_holiday_template": "轻松有趣一点",
        },
        {},
        asyncio.Queue(),
    )
    pad._self_id = "wxid_bot"
    pad.status = PlatformStatus.RUNNING
    pad._holiday_state_path_override = tmp_path / "holiday_sent.json"
    pad._groups_cache_path_override = cache_file

    gen_calls: list[dict] = []

    async def fake_generator(**kwargs):
        gen_calls.append(kwargs)
        if kwargs["group_index"] == 0:
            return "🧧 智算群的新年第一缕好运已送达，祝大家代码一遍过、灵感不停电！"
        raise RuntimeError("transient LLM error")

    pad._holiday_generator = fake_generator
    sent: list[tuple[str, str]] = []

    async def fake_request(path, payload=None):
        if path == "Msg/SendTxt":
            sent.append((payload["ToWxid"], payload["Content"]))
        return {}

    pad._request = fake_request

    midnight = datetime(2027, 2, 6, 0, 0, 1, tzinfo=SHANGHAI_TZ)
    assert await pad._dispatch_holiday_greetings(midnight) == 2

    # First group got the AI-generated greeting; second group saw previous_greetings
    # and gracefully fell back to built-in greeting when LLM raised an error.
    assert gen_calls[0]["group_name"] == "智算"
    assert gen_calls[0]["previous_greetings"] == []
    assert gen_calls[0]["style_hint"] == "轻松有趣一点"
    assert gen_calls[1]["group_name"] == "薅秃全球"
    assert gen_calls[1]["previous_greetings"] == [
        "🧧 智算群的新年第一缕好运已送达，祝大家代码一遍过、灵感不停电！"
    ]
    assert sent[0] == (
        "111@chatroom",
        "🧧 智算群的新年第一缕好运已送达，祝大家代码一遍过、灵感不停电！",
    )
    assert sent[1][0] == "222@chatroom" and "2027 春节快乐" in sent[1][1]


@pytest.mark.asyncio
async def test_group_list_persists_cache_for_manual_refresh_only(tmp_path):
    from astrbot.core.platform.sources.wechatpadpro.adapter import (
        load_cached_groups,
    )

    cache_file = tmp_path / "groups_cache.json"
    assert load_cached_groups("pad", cache_path=cache_file) is None

    pad = WeChatPadPro({"id": "pad"}, {}, asyncio.Queue())
    pad._groups_cache_path_override = cache_file
    pad._request = AsyncMock(
        return_value={
            "complete": True,
            "group_details": [
                {
                    "id": "58203710927@chatroom",
                    "name": "智算",
                    "hydrated": True,
                    "member_count": 74,
                }
            ],
        }
    )

    refreshed = await pad.list_groups(force=True)
    assert refreshed["groups"] == [
        {"id": "58203710927@chatroom", "name": "智算", "alias": "", "count": 74}
    ]
    assert isinstance(refreshed["updated_at"], int) and refreshed["updated_at"] > 0

    cached = load_cached_groups("pad", cache_path=cache_file)
    assert cached == refreshed
