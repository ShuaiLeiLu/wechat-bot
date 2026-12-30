"""Native messaging for the WeChatPadPro message.v2 feed."""

import asyncio
import json
import re
import time
from collections import OrderedDict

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

from .policy import ACTIVITIES, PadSettings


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

    async def _request(self, path: str, payload: dict | None = None) -> dict:
        if not self._client:
            raise RuntimeError("WeChatPadPro is offline")
        async with self._client.request(
            "GET" if payload is None else "POST",
            self.config["pad_url"].rstrip("/") + "/api/" + path,
            json=payload,
            allow_redirects=False,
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
        return {
            "groups": list(entries.values()),
            "complete": bool(data.get("complete")),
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

    async def _send(self, target: str, message: MessageChain) -> None:
        async with self._send_lock:
            text, mentions = [], []

            async def flush():
                if text:
                    await self._request(
                        "Msg/SendTxt",
                        {
                            "Type": 1,
                            "Content": "".join(text),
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
            or row.get("type") != 1
            or row.get("kind", "text") != "text"
        ):
            return
        is_group = row.get("is_group")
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
                    and row.get("type") == 1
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
        if self._client:
            await self._client.close()
        self.status = PlatformStatus.STOPPED
