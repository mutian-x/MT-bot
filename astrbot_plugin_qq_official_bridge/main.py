# -*- coding: utf-8 -*-
"""让 QQ机器人 在 AstrBot 的 QQ 官方机器人上继续运行。

链路：

    QQ 用户 → QQ 官方机器人 → AstrBot(qq_official 适配器)
                                   │  本插件把群消息翻译成 OneBot v11 事件
                                   ▼
                          ws://127.0.0.1:8080 (QQ机器人)
                                   │  OneBot API 调用（send_group_msg 等）
                                   ▼
                          本插件翻译成 QQ 官方 v2 接口并回传结果

QQ机器人 的代码不需要改动：它仍然是一个 WebSocket 服务端，按 OneBot v11 收发。
官方接口只提供 openid（字符串），而 QQ机器人 大量使用 int(group_id)/int(user_id)，
因此这里把 openid 映射成稳定的十进制 ID（持久化到 id_map.json），回发时再映射回 openid。
"""

from __future__ import annotations

import asyncio
import json
import math
import os
import random
import re
import tempfile
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import websockets
from botpy.http import Route

from astrbot.api import logger
from astrbot.api.event import filter
from astrbot.api.platform import MessageType
from astrbot.api.star import Context, Star, StarTools, register

# 虚拟 ID 段位：群 1e8+、成员 2e8+、机器人固定、消息 1e9+
GROUP_ID_BASE = 100000000
USER_ID_BASE = 200000000
BOT_ID = 300000001
MSG_ID_BASE = 1000000000
# 文本里内联的 @ 标记（官方群消息里非机器人被 @ 时保持原样）
_INLINE_AT_RE = re.compile(
    r'<@!?([A-Za-z0-9_\-]+)>|<qqbot-at-user\s+id="([^"]+)"\s*/>'
)
_AT_MARKUP_RE = re.compile(r'<qqbot-at-user id="[^"]+" />|<qqbot-at-everyone />')
_QQ_SYMBOL_RE = re.compile(r"<\$[^>]*>")


def _is_permission_denied(err: Exception) -> bool:
    """应用未开通白名单接口时官方返回 11253。"""
    text = str(err)
    return "11253" in text or "无接口访问权限" in text

_CQ_ESCAPE = str.maketrans({"&": "&amp;", "[": "&#91;", "]": "&#93;", ",": "&#44;"})
_CQ_UNESCAPE = {"&amp;": "&", "&#91;": "[", "&#93;": "]", "&#44;": ","}
_CQ_PATTERN = re.compile(r"\[CQ:([A-Za-z0-9_.-]+)((?:,[^\]]*)?)\]")


def _cq_escape(value) -> str:
    return str(value).translate(_CQ_ESCAPE)


def _cq_unescape(value: str) -> str:
    for key, raw in _CQ_UNESCAPE.items():
        value = value.replace(key, raw)
    return value


def segments_to_cq(segments: list) -> str:
    """消息段数组 → CQ 码字符串（QQ机器人 按 raw_message 解析指令）。"""
    parts = []
    for seg in segments:
        if not isinstance(seg, dict):
            continue
        seg_type = seg.get("type") or ""
        data = seg.get("data") or {}
        if seg_type == "text":
            parts.append(_cq_escape(data.get("text", "")))
            continue
        params = "".join(
            f",{k}={_cq_escape(v)}"
            for k, v in data.items()
            if isinstance(v, (str, int, float))
        )
        parts.append(f"[CQ:{seg_type}{params}]")
    return "".join(parts)


def text_to_segments(message) -> list:
    """send_group_msg 的 message 参数可能是字符串（含 CQ 码），也可能是段数组。"""
    if isinstance(message, list):
        return [seg for seg in message if isinstance(seg, dict)]
    return cq_to_segments(str(message or ""))


def cq_to_segments(raw: str) -> list:
    segments = []
    pos = 0
    for match in _CQ_PATTERN.finditer(raw):
        if match.start() > pos:
            segments.append({"type": "text", "data": {"text": raw[pos:match.start()]}})
        data = {}
        for pair in match.group(2).lstrip(",").split(","):
            if not pair:
                continue
            key, _, value = pair.partition("=")
            data[key] = value
        segments.append({"type": match.group(1), "data": data})
        pos = match.end()
    if pos < len(raw):
        segments.append({"type": "text", "data": {"text": raw[pos:]}})
    return segments


def _normalize_source(source: str) -> str:
    if source.startswith("file:///"):
        return source[8:]
    if source.startswith("file://"):
        return source[7:]
    return source


# 图文卡片：在本地把图片和文字画成一张图，不依赖图床，也不受网络环境影响
PLUGIN_BUILD = "2026-11-27-r3"  # 插件构建指纹，启动日志里会打印

# 彩色 emoji 字体：雅黑里没有 emoji 字形，混排时会变成方框
# 黑白符号字体：✭ ❀ ✿ 这类装饰字符雅黑没有，Segoe UI Symbol 有
# 取一个几乎所有字体都没有的私用区字符，用来识别 .notdef 方框
# 按字号缓存 (主字体, pick)，避免每张卡都重新加载字体文件

# QQ机器人 的 8 个音色沿用旧客户端 TTS 的角色名；只有 Edge TTS 能按
# 角色名换音色，别的 TTS（MiniMax 等）直接用各自配好的音色












































def _boss_stat_pairs(info: dict) -> list:
    """按顺序取 BOSS 的展示属性，缺的跳过。"""
    pairs = []
    for label, key in (("五行", "五行"), ("速度", "速度"), ("血量", "血量"),
                       ("攻击", "攻击"), ("防御", "防御"), ("反击率", "反击率"),
                       ("反击伤害", "反击伤害"), ("词条", "词条")):
        value = info.get(key)
        if value not in (None, ""):
            pairs.append((label, str(value)))
    return pairs


















































_FARM_TONE = {
    "ripe": (86, 160, 96),
    "grow": (96, 120, 190),
    "tree": (198, 158, 74),
    "empty": (176, 172, 164),
    "withered": (150, 116, 108),
}
_FARM_LABEL = {"ripe": "可收获", "grow": "生长中", "tree": "果树",
               "empty": "空地", "withered": "枯萎"}



















async def _forward_plain(bridge, client, params: dict) -> dict:
    """最小转发：@/文字走文本，图片走富媒体，语音走音频接口。"""
    group_openid = bridge.ids.group_openid(params.get("group_id"))
    if not group_openid:
        return bridge._fail("未知的群")
    segments = params.get("message") or []
    if isinstance(segments, str):
        segments = [{"type": "text", "data": {"text": segments}}]
    text = bridge._render_segments(segments)
    last_id = ""
    if text:
        sent = await bridge._send_group_text(client, group_openid, text)
        last_id = (sent.get("data") or {}).get("message_id") or ""
    for seg in segments:
        if not isinstance(seg, dict) or seg.get("type") not in ("image", "record"):
            continue
        data = seg.get("data") or {}
        source = str(data.get("file") or data.get("url") or "")
        if source.startswith("file:///"):
            source = source[8:]
        if not source:
            continue
        if seg.get("type") == "image":
            mid = await bridge._send_group_image(client, group_openid, source)
        else:
            mid = await bridge._send_group_record(client, group_openid, source)
        last_id = last_id or (mid or "")
    if not last_id:
        return bridge._ok({"message_id": ""})
    return bridge._ok({"message_id": last_id})


class IdStore:
    """openid ↔ 十进制 ID 的持久映射，保证重启后 QQ机器人 的存档键不变。"""

    def __init__(self, path: str):
        self.path = path
        self.groups: dict[str, int] = {}
        self.users: dict[str, int] = {}
        self._group_next = GROUP_ID_BASE
        self._user_next = USER_ID_BASE
        self._dirty = False
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.groups = {str(k): int(v) for k, v in (data.get("groups") or {}).items()}
            self.users = {str(k): int(v) for k, v in (data.get("users") or {}).items()}
        except FileNotFoundError:
            return
        except Exception as e:
            logger.warning(f"[QQ机器人] 读取 id_map.json 失败，将重新生成：{e}")
            return
        if self.groups:
            self._group_next = max(self.groups.values()) + 1
        if self.users:
            # 机器人自己绑在 BOT_ID，不能拿它推下一个用户号，否则新用户会跑进 3000000xx 段
            known = [v for v in self.users.values() if v != BOT_ID]
            self._user_next = max(known) + 1 if known else USER_ID_BASE
            if self._user_next >= BOT_ID:
                self._user_next = USER_ID_BASE

    def _save(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        try:
            tmp = f"{self.path}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(
                    {"groups": self.groups, "users": self.users},
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
            os.replace(tmp, self.path)
        except Exception as e:
            logger.warning(f"[QQ机器人] 保存 id_map.json 失败：{e}")

    def group_id(self, openid: str) -> int:
        openid = str(openid)
        value = self.groups.get(openid)
        if value is None:
            value = self._group_next
            self._group_next += 1
            self.groups[openid] = value
            self._dirty = True
            self._save()
        return value

    def group_openid(self, gid) -> str:
        try:
            gid = int(gid)
        except (TypeError, ValueError):
            return ""
        for openid, value in self.groups.items():
            if value == gid:
                return openid
        return ""

    def user_id(self, openid: str) -> int:
        openid = str(openid)
        value = self.users.get(openid)
        if value is None:
            # 新用户必须落在 USER_ID_BASE 段里，跳过已用过的号和机器人自己占的 BOT_ID
            value = max(self._user_next, USER_ID_BASE)
            used = set(self.users.values())
            while value in used or value == BOT_ID:
                value += 1
            self._user_next = value + 1
            self.users[openid] = value
            self._dirty = True
            self._save()
        return value

    def user_openid(self, uid) -> str:
        try:
            uid = int(uid)
        except (TypeError, ValueError):
            return ""
        if uid == BOT_ID:
            return ""
        for openid, value in self.users.items():
            if value == uid:
                return openid
        return ""

    def bind_user(self, openid: str, uid: int) -> None:
        openid = str(openid)
        if not openid or self.users.get(openid) == uid:
            return
        self.users[openid] = uid
        self._dirty = True
        self._save()


@register(
    "astrbot_plugin_qq_official_bridge",
    "local",
    "把 QQ 官方机器人的群消息桥接给 QQ机器人，并把 OneBot 调用转成官方接口",
    "v1.0.0",
    "",
)
class OfficialBotBridge(Star):
    def __init__(self, context: Context, config=None):
        super().__init__(context)
        self.conf = config or {}
        self.ids: IdStore | None = None

        self._queue: asyncio.Queue = asyncio.Queue(maxsize=500)
        self._client_task: asyncio.Task | None = None
        self._ws = None
        self._tasks: set[asyncio.Task] = set()
        self._stopping = False
        self._patched: list = []

        self._bot_openid = ""
        self._last_group_msg: dict[str, tuple[str, float]] = {}
        self._last_private_msg: dict[str, tuple[str, float]] = {}
        self._dedupe: dict[str, float] = {}

        self._nick_cache: dict[str, str] = {}
        self._role_cache: dict[tuple[str, str], str] = {}
        self._group_cache: dict[str, dict] = {}
        self._member_api_blocked = False
        self._steward_seen: dict[tuple[str, int], float] = {}

        self._msg_index: dict[str, int] = {}
        self._msg_reverse: dict[int, tuple[str, str]] = {}
        self._msg_cache: dict[int, dict] = {}
        self._msg_next = MSG_ID_BASE

        self.data_dir = ""
        self._aliases: dict[str, dict] = {"by_openid": {}, "by_nickname": {}}
        self._members: dict[str, dict] = {}
        self._members_saved_at = 0.0

    # ---------------- 生命周期 ----------------
    async def initialize(self):
        # 启动时打一行版本指纹，方便确认加载的到底是哪一份插件代码
        feats = []
        logger.info(
            f"[QQ机器人] 插件已加载 build={PLUGIN_BUILD} 纯转发模式（卡片由 QQ机器人 渲染）"
            f"image_card={self.conf.get('image_card', True)} 文件={__file__}"
        )
        try:
            from PIL import Image as _PILImage  # noqa: F401
            logger.info("[QQ机器人] Pillow 可用，卡片渲染功能正常")
        except Exception as e:
            logger.error(f"[QQ机器人] Pillow 不可用，所有卡片会退回文字：{type(e).__name__}: {e}")
        try:
            data_dir = StarTools.get_data_dir("astrbot_plugin_qq_official_bridge")
        except Exception as e:
            logger.warning(f"[QQ机器人] 无法创建插件数据目录，改用当前目录：{e}")
            data_dir = os.getcwd()
        self.ids = IdStore(os.path.join(str(data_dir), "id_map.json"))
        self.data_dir = str(data_dir)
        self._load_aliases()
        self._attach_platform()
        self._client_task = asyncio.create_task(self._client_loop())

    async def terminate(self):
        self._stopping = True
        self._detach_platform()
        if self._client_task:
            self._client_task.cancel()
            self._client_task = None
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None

    @filter.on_platform_loaded()
    async def _on_platform_loaded(self):
        self._attach_platform()

    # ---------------- 平台挂载 ----------------
    def _attach_platform(self):
        manager = getattr(self.context, "platform_manager", None)
        if manager is None:
            return
        for inst in manager.get_insts():
            try:
                if inst.meta().name != "qq_official":
                    continue
            except Exception:
                continue
            if getattr(inst, "_qqbot_patched", False):
                continue
            original = inst.commit_event

            def wrapper(event, _original=original):
                task = asyncio.create_task(self._on_platform_event(event))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
                if self.conf.get("forward_to_astrbot", False):
                    _original(event)

            inst.commit_event = wrapper
            inst._qqbot_patched = True
            inst._qqbot_original_commit = original
            self._patched.append(inst)
            logger.info("[QQ机器人] 已挂载到 qq_official 平台，群消息将转发给本地机器人")

    def _detach_platform(self):
        for inst in self._patched:
            try:
                inst.commit_event = inst._qqbot_original_commit
                delattr(inst, "_qqbot_patched")
            except Exception:
                pass
        self._patched.clear()

    def _get_client(self):
        manager = getattr(self.context, "platform_manager", None)
        if manager is None:
            return None
        for inst in manager.get_insts():
            try:
                if inst.meta().name != "qq_official":
                    continue
            except Exception:
                continue
            client = getattr(inst, "client", None)
            if client is not None:
                return client
        return None

    # ---------------- 官方事件 → OneBot 事件 ----------------
    async def _on_platform_event(self, event):
        try:
            await self._translate_event(event)
        except Exception as e:
            logger.warning(f"[QQ机器人] 转发事件失败：{type(e).__name__}: {e}")

    async def _maybe_steward_welcome(
        self, group_openid: str, gid: int, abm, raw_data: dict, sender_name: str
    ) -> bool:
        """Q群管家 的入群欢迎消息 → 合成 group_increase，让 QQ机器人 间接欢迎新人。

        官方不提供成员入群事件，但群管家的欢迎消息是普通群消息，能收到。
        只认发送者昵称/正文里带「管家」且含欢迎关键词的消息，避免误伤普通群员。
        """
        text = ""
        for comp in list(abm.message or []):
            if type(comp).__name__ == "Plain":
                text += getattr(comp, "text", "") or ""

        openids: list[str] = []
        for m in raw_data.get("mentions") or []:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("id") or "")
            if not mid or m.get("is_you") or mid == self._bot_openid:
                continue
            openids.append(mid)
        for m in _INLINE_AT_RE.finditer(text):
            mid = m.group(1) or m.group(2) or ""
            if mid and mid != self._bot_openid and mid != "qq_official":
                openids.append(mid)

        is_steward = "管家" in (sender_name or "") or "管家" in text
        if not is_steward and any(oid not in self.ids.users for oid in openids):
            # 官方不返回发送者昵称时，用群管家的固定句式 +「没出现过的新 openid」兜底
            is_steward = bool(re.search(r"(欢迎|Welcome)[^\n]{0,40}(加入|进群|入群)", text))
        if not is_steward:
            return False
        if not any(k in text for k in ("欢迎", "加入", "进群", "入群")):
            return False

        now = time.time()
        for openid in dict.fromkeys(openids):
            uid = self.ids.user_id(openid)
            key = (group_openid, uid)
            if now - self._steward_seen.get(key, 0) < 600:
                continue
            self._steward_seen[key] = now
            name = await self._member_name(group_openid, openid, "")
            self._remember_member(openid, uid, name)
            self._enqueue({
                "post_type": "notice",
                "notice_type": "group_increase",
                "sub_type": "approve",
                "time": int(now),
                "self_id": BOT_ID,
                "group_id": gid,
                "user_id": uid,
                "operator_id": BOT_ID,
                "nickname": name,
            })
            logger.info(f"[QQ机器人] 群管家提示新人入群：{name} → {uid}")
        if len(self._steward_seen) > 500:
            self._steward_seen = {
                k: v for k, v in self._steward_seen.items() if now - v < 600
            }
        return True

    async def _translate_private_event(self, abm):
        """把 QQ 官方 C2C 私聊消息转成 OneBot v11 私聊事件。"""
        member_openid = str(abm.sender.user_id or "")
        if not member_openid:
            return
        official_mid = str(abm.message_id or "")
        now = time.time()
        if official_mid:
            if now - self._dedupe.get(official_mid, 0) < 60:
                return
            self._dedupe[official_mid] = now
            if len(self._dedupe) > 800:
                for key in [k for k, v in self._dedupe.items() if now - v > 60]:
                    self._dedupe.pop(key, None)

        fallback_name = str(getattr(abm.sender, "nickname", "") or "")
        uid = self._resolve_uid(member_openid, fallback_name)
        nickname = fallback_name or f"私聊{str(uid)[-4:]}"
        self._remember_member(member_openid, uid, nickname)
        segments = self._build_segments(abm)
        raw_cq = segments_to_cq(segments)
        if official_mid:
            self._last_private_msg[member_openid] = (official_mid, now)

        payload = {
            "post_type": "message",
            "message_type": "private",
            "sub_type": "friend",
            "time": int(now),
            "self_id": BOT_ID,
            "user_id": uid,
            "message_id": self._synthetic_msg_id(official_mid) if official_mid else 0,
            "message": segments,
            "raw_message": raw_cq,
            "font": 0,
            "sender": {"user_id": uid, "nickname": nickname},
        }
        self._enqueue(payload)
        logger.info(f"[QQ机器人] 私聊 {nickname}({uid}) → {raw_cq[:80]}")

    async def _translate_event(self, event):
        abm = getattr(event, "message_obj", None)
        if abm is None:
            return
        if abm.type == MessageType.FRIEND_MESSAGE:
            await self._translate_private_event(abm)
            return
        if abm.type != MessageType.GROUP_MESSAGE:
            return
        raw = abm.raw_message
        group_openid = str(getattr(raw, "group_openid", "") or "")
        if not group_openid:
            return  # 频道消息，QQ机器人 不处理

        official_mid = str(abm.message_id or "")
        if official_mid:
            now = time.time()
            if now - self._dedupe.get(official_mid, 0) < 60:
                return
            self._dedupe[official_mid] = now
            if len(self._dedupe) > 800:
                for key in [k for k, v in self._dedupe.items() if now - v > 60]:
                    self._dedupe.pop(key, None)

        raw_data = getattr(raw, "raw_data", None)
        if not isinstance(raw_data, dict):
            raw_data = {}
        for mention in raw_data.get("mentions") or []:
            if isinstance(mention, dict) and mention.get("is_you") and mention.get("id"):
                self._bot_openid = str(mention["id"])
                self.ids.bind_user(self._bot_openid, BOT_ID)
                break
        if not self._bot_openid:
            self_id = str(getattr(abm, "self_id", "") or "")
            if self_id and self_id != "qq_official":
                self._bot_openid = self_id
                self.ids.bind_user(self_id, BOT_ID)
            elif self_id == "qq_official":
                # At 段里的占位符，固定映射到机器人自身的虚拟 ID
                self.ids.bind_user("qq_official", BOT_ID)

        member_openid = str(abm.sender.user_id or "")
        if not member_openid:
            return
        gid = self.ids.group_id(group_openid)
        fallback_name = str(getattr(abm.sender, "nickname", "") or "")
        nickname = await self._member_name(group_openid, member_openid, fallback_name)
        if self.conf.get("steward_detect", True) and await self._maybe_steward_welcome(
            group_openid, gid, abm, raw_data, nickname
        ):
            return
        uid = self._resolve_uid(
            member_openid,
            nickname if not nickname.startswith("群友") else fallback_name,
        )
        self._remember_member(member_openid, uid, nickname)
        # 官方接口拿不到真实群身份（11253），只能靠配置：默认按普通群员处理，
        # 只有显式列在 sender_role_admins 里的 openid/虚拟 ID 才当管理员
        role = self._role_cache.get((group_openid, member_openid))
        if not role:
            if self._is_admin_sender(member_openid, uid):
                role = "admin"
            else:
                role = str(self.conf.get("sender_role") or "member")

        segments = self._build_segments(abm)
        raw_cq = segments_to_cq(segments)
        now_ts = int(time.time())

        if official_mid:
            self._last_group_msg[group_openid] = (official_mid, time.time())
            self._remember_message(
                official_mid, group_openid, gid, uid, nickname, raw_cq, segments
            )

        payload = {
            "post_type": "message",
            "message_type": "group",
            "sub_type": "normal",
            "time": now_ts,
            "self_id": BOT_ID,
            "group_id": gid,
            "user_id": uid,
            "message_id": self._synthetic_msg_id(official_mid) if official_mid else 0,
            "message": segments,
            "raw_message": raw_cq,
            "font": 0,
            "sender": {
                "user_id": uid,
                "nickname": nickname,
                "card": "",
                "role": role,
            },
        }
        self._enqueue(payload)
        logger.info(
            f"[QQ机器人] 群 {gid}({nickname}) → {raw_cq[:80]}"
        )

    def _build_segments(self, abm) -> list:
        segments: list = []
        for comp in list(abm.message or []):
            name = type(comp).__name__
            if name == "Plain":
                text = getattr(comp, "text", "") or ""
                if not text:
                    continue
                last = 0
                for m in _INLINE_AT_RE.finditer(text):
                    if m.start() > last:
                        segments.append(
                            {"type": "text", "data": {"text": text[last : m.start()]}}
                        )
                    openid = m.group(1) or m.group(2) or ""
                    if openid == "qq_official" or (
                        self._bot_openid and openid == self._bot_openid
                    ):
                        segments.append({"type": "at", "data": {"qq": str(BOT_ID)}})
                    elif openid:
                        segments.append(
                            {"type": "at", "data": {"qq": str(self.ids.user_id(openid))}}
                        )
                    last = m.end()
                if last < len(text):
                    segments.append(
                        {"type": "text", "data": {"text": text[last:]}}
                    )
            elif name == "At":
                qq = str(getattr(comp, "qq", "") or "")
                if not qq:
                    continue
                if qq in ("all", "everyone"):
                    segments.append({"type": "at", "data": {"qq": "all"}})
                elif qq == "qq_official" or (
                    self._bot_openid and qq == self._bot_openid
                ):
                    # 旧版群 @ 事件没有 mentions，adapter 用 "qq_official" 占位
                    segments.append({"type": "at", "data": {"qq": str(BOT_ID)}})
                else:
                    segments.append({"type": "at", "data": {"qq": str(self.ids.user_id(qq))}})
            elif name in ("Image", "Record", "Video", "File"):
                url = str(getattr(comp, "url", None) or getattr(comp, "file", None) or "")
                segments.append({"type": name.lower(), "data": {"file": url, "url": url}})
        return segments

    def _enqueue(self, payload: dict):
        if self._ws is None:
            return
        try:
            self._queue.put_nowait(json.dumps(payload, ensure_ascii=False))
        except asyncio.QueueFull:
            logger.warning("[QQ机器人] 事件队列已满，丢弃一条事件")

    # ---------------- 消息 ID 映射 ----------------
    def _synthetic_msg_id(self, official_id: str) -> int:
        if not official_id:
            return 0
        value = self._msg_index.get(official_id)
        if value is None:
            value = self._msg_next
            self._msg_next += 1
            self._msg_index[official_id] = value
            if len(self._msg_index) > 3000:
                oldest = next(iter(self._msg_index))
                self._msg_index.pop(oldest, None)
        return value

    def _remember_message(
        self,
        official_id: str,
        group_openid: str,
        gid: int,
        uid: int,
        nickname: str,
        raw_cq: str,
        segments: list,
    ):
        sid = self._synthetic_msg_id(official_id)
        self._msg_reverse[sid] = (official_id, group_openid)
        self._msg_cache[sid] = {
            "message_id": sid,
            "group_id": gid,
            "user_id": uid,
            "message": segments,
            "raw_message": raw_cq,
            "sender": {"user_id": uid, "nickname": nickname, "card": "", "role": "member"},
            "time": int(time.time()),
        }
        if len(self._msg_cache) > 3000:
            oldest = next(iter(self._msg_cache))
            self._msg_cache.pop(oldest, None)

    def _remember_outgoing(self, official_id: str, group_openid: str) -> int:
        sid = self._synthetic_msg_id(official_id)
        self._msg_reverse[sid] = (official_id, group_openid)
        return sid

    def _official_message(self, message_id) -> tuple[str, str]:
        try:
            sid = int(message_id)
        except (TypeError, ValueError):
            return "", ""
        return self._msg_reverse.get(sid, ("", ""))

    # ---------------- 成员昵称 / 身份 ----------------
    async def _member_name(
        self, group_openid: str, member_openid: str, fallback: str = ""
    ) -> str:
        if not member_openid:
            return "群友"
        if member_openid == self._bot_openid:
            return str(self.conf.get("bot_nickname") or "小穆")
        cached = self._nick_cache.get(member_openid)
        if cached:
            return cached
        nickname = fallback
        if self.conf.get("enable_member_lookup", True) and not self._member_api_blocked:
            client = self._get_client()
            if client is not None:
                try:
                    data = await asyncio.wait_for(
                        client.api._http.request(
                            Route(
                                "GET",
                                "/v2/groups/{group_openid}/members/{member_openid}",
                                group_openid=group_openid,
                                member_openid=member_openid,
                            )
                        ),
                        timeout=3,
                    )
                    if isinstance(data, dict):
                        username = str(data.get("username") or "")
                        if username:
                            nickname = username
                        role = str(data.get("member_role") or "member")
                        self._role_cache[(group_openid, member_openid)] = role
                except Exception as e:
                    if _is_permission_denied(e):
                        self._member_api_blocked = True
                        logger.info(
                            "[QQ机器人] 应用没有「获取群成员信息」权限(11253)，之后改用 QQ 昵称，不再重复请求"
                        )
                    else:
                        logger.debug(
                            f"[QQ机器人] 查询成员信息失败：{type(e).__name__}: {e}"
                        )
        if not nickname:
            nickname = f"群友{str(self.ids.user_id(member_openid))[-4:]}"
        self._nick_cache[member_openid] = nickname
        return nickname

    # ---------------- 旧存档迁移（openid → 旧 QQ 号） ----------------
    def _aliases_path(self) -> str:
        return os.path.join(self.data_dir, "user_aliases.json")

    def _members_path(self) -> str:
        return os.path.join(self.data_dir, "members.json")

    def _load_aliases(self) -> None:
        """user_aliases.json 支持 by_openid（精确）和 by_nickname（昵称配对）。"""
        try:
            with open(self._aliases_path(), "r", encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return
        except Exception as e:
            logger.warning(f"[QQ机器人] 读取 user_aliases.json 失败：{e}")
            return
        for key in ("by_openid", "by_nickname"):
            section = data.get(key)
            if isinstance(section, dict):
                try:
                    self._aliases[key] = {str(k): int(v) for k, v in section.items()}
                except (TypeError, ValueError):
                    logger.warning(f"[QQ机器人] user_aliases.json 的 {key} 有非法值，已忽略")

    def _save_aliases(self) -> None:
        try:
            with open(self._aliases_path(), "w", encoding="utf-8") as f:
                json.dump(self._aliases, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.warning(f"[QQ机器人] 保存 user_aliases.json 失败：{e}")

    def _resolve_uid(self, openid: str, nickname: str) -> int:
        """优先用旧 QQ 号，实现旧存档无缝续用；否则分配新的虚拟 ID。"""
        uid = self._aliases["by_openid"].get(openid)
        if uid is None and nickname:
            uid = self._aliases["by_nickname"].get(nickname)
            if uid is not None:
                self._aliases["by_openid"][openid] = int(uid)
                self._save_aliases()
                logger.info(f"[QQ机器人] 昵称配对成功：{nickname} → 旧QQ {uid}")
        if uid is not None:
            self.ids.bind_user(openid, int(uid))
            return int(uid)
        return self.ids.user_id(openid)

    def _is_admin_sender(self, openid: str, uid: int) -> bool:
        """配置里列出的 openid 或虚拟 ID 才算群管理员（官方拿不到真实身份）。"""
        admins = {str(x).strip() for x in (self.conf.get("sender_role_admins") or [])}
        return bool(admins) and (openid in admins or str(uid) in admins)

    def _remember_member(self, openid: str, uid: int, nickname: str) -> None:
        """把 openid / 虚拟ID / 昵称 记到 members.json，方便手动配对。"""
        item = {"uid": uid, "nickname": nickname, "last_seen": int(time.time())}
        if self._members.get(openid) == item:
            return
        self._members[openid] = item
        if time.time() - self._members_saved_at < 5:
            return
        self._members_saved_at = time.time()
        try:
            with open(self._members_path(), "w", encoding="utf-8") as f:
                json.dump(self._members, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _mask_virtual(self, text: str) -> str:
        """文本里的虚拟群号/QQ号换成可读内容，避免把 100000000 / 200000000 发给用户。"""
        if not text:
            return text
        # 先把 @ 标记挖出来，避免映射里的数字碰巧命中 openid
        holders: list[str] = []

        def _stash(m):
            holders.append(m.group(0))
            return f"\x00{len(holders) - 1}\x00"

        text = re.sub(
            r'<qqbot-at-user id="[^"]+" />|<qqbot-at-everyone />', _stash, text
        )
        for openid, uid in list(self.ids.users.items()):
            try:
                uid_i = int(uid)
            except (TypeError, ValueError):
                continue
            if not (USER_ID_BASE <= uid_i < BOT_ID):
                continue
            uid_s = str(uid_i)
            if re.search(rf"(?<!\d){uid_s}(?!\d)", text):
                name = self._nick_cache.get(openid) or ""
                repl = f"@{name}" if name else ""
                text = re.sub(rf"(?<!\d){uid_s}(?!\d)", lambda _m: repl, text)
        for gid in list(self.ids.groups.values()):
            gid_s = str(gid)
            if re.search(rf"(?<!\d){gid_s}(?!\d)", text):
                text = re.sub(rf"(?<!\d){gid_s}(?!\d)", "本群", text)
        for idx, mark in enumerate(holders):
            text = text.replace(f"\x00{idx}\x00", mark)
        return text

    # ---------------- QQ机器人 侧 WebSocket ----------------
    async def _client_loop(self):
        url = str(self.conf.get("bot_ws_url") or "ws://127.0.0.1:8080")
        interval = max(1, int(self.conf.get("reconnect_seconds") or 5))
        warned = False
        while not self._stopping:
            try:
                async with websockets.connect(
                    url, max_size=None, ping_interval=20, ping_timeout=20
                ) as ws:
                    self._ws = ws
                    warned = False
                    logger.info(f"[QQ机器人] 已连接本地机器人：{url}")
                    reader = asyncio.create_task(self._reader_loop(ws))
                    writer = asyncio.create_task(self._writer_loop(ws))
                    done, pending = await asyncio.wait(
                        {reader, writer}, return_when=asyncio.FIRST_COMPLETED
                    )
                    for task in pending:
                        task.cancel()
                    for task in done:
                        error = task.exception()
                        if error:
                            raise error
            except asyncio.CancelledError:
                raise
            except Exception as e:
                if not warned:
                    logger.warning(f"[QQ机器人] 未连接本地机器人（{url}）：{e}")
                    warned = True
            finally:
                self._ws = None
                while not self._queue.empty():
                    self._queue.get_nowait()
            if not self._stopping:
                await asyncio.sleep(interval)

    async def _writer_loop(self, ws):
        while True:
            payload = await self._queue.get()
            await ws.send(payload)

    async def _reader_loop(self, ws):
        semaphore = asyncio.Semaphore(8)

        async def run(frame):
            async with semaphore:
                await self._handle_frame(ws, frame)

        async for raw in ws:
            try:
                data = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                continue
            if not isinstance(data, dict) or data.get("post_type"):
                continue
            if not data.get("action"):
                continue
            task = asyncio.create_task(run(data))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _handle_frame(self, ws, data: dict):
        result = await self._call_action(data.get("action"), data.get("params") or {})
        echo = data.get("echo")
        if echo is None:
            return
        result["echo"] = echo
        try:
            await ws.send(json.dumps(result, ensure_ascii=False))
        except Exception:
            pass

    # ---------------- OneBot 调用 → 官方接口 ----------------
    @staticmethod
    def _ok(data=None) -> dict:
        return {"status": "ok", "retcode": 0, "data": data}

    @staticmethod
    def _fail(wording: str, retcode: int = -1) -> dict:
        return {"status": "failed", "retcode": retcode, "data": None, "wording": wording}

    _ADMIN_ACTIONS = ("set_group_ban", "set_group_kick", "delete_msg")

    async def _call_action(self, action: str, params: dict) -> dict:
        try:
            if action in self._UNSUPPORTED:
                return self._fail(self._UNSUPPORTED[action])
            handler = getattr(self, f"_action_{action}", None)
            if handler is None:
                return self._fail(f"官方机器人不支持该操作：{action}")
            client = self._get_client()
            if client is None:
                return self._fail("QQ 官方机器人平台未就绪")
            result = await handler(client, params)
            if action in self._ADMIN_ACTIONS:
                logger.info(
                    f"[QQ机器人] {action} {params} → {result.get('status')} "
                    f"{result.get('wording') or ''}"
                )
            return result
        except Exception as e:
            logger.warning(f"[QQ机器人] API {action} 失败：{type(e).__name__}: {e}")
            return self._fail(f"{type(e).__name__}: {e}")

    _UNSUPPORTED = {
        "set_group_card": "官方机器人不支持修改群名片",
        "set_group_special_title": "官方机器人不支持设置群头衔（QQ机器人 的称号只在机器人内显示）",
        "set_group_admin": "官方机器人不支持设置/取消管理员",
        "set_group_whole_ban": "官方机器人不支持全员禁言",
        "set_group_name": "官方机器人不支持修改群名称",
        "set_group_desc": "官方机器人不支持修改群简介",
        "send_like": "官方机器人不支持点赞",
        "send_poke": "官方机器人不支持戳一戳",
        "group_poke": "官方机器人不支持戳一戳",
        "send_group_poke": "官方机器人不支持戳一戳",
        "set_msg_emoji_like": "官方机器人不支持表情回应",
        "fetch_custom_face": "官方机器人不支持读取收藏表情",
        "send_group_forward_msg": "官方机器人不支持合并转发",
        "send_group_notice": "官方机器人不支持群公告",
        "get_group_list": "官方机器人不支持拉取群列表",
        "set_group_leave": "官方机器人不支持主动退群",
        "get_friend_list": "官方机器人不支持好友列表",
        "get_stranger_info": "官方机器人不支持查询陌生人信息",
    }

    async def _action_get_login_info(self, client, params: dict) -> dict:
        return self._ok(
            {"user_id": BOT_ID, "nickname": str(self.conf.get("bot_nickname") or "小穆")}
        )

    # ---- 发消息 ----
    async def _action_send_group_msg(self, client, params: dict) -> dict:
        """把 QQ机器人 的消息原样转发（文本 + 图片 + 语音），不在这里出图。"""
        return await _forward_plain(self, client, params)

    async def _action_send_private_msg(self, client, params: dict) -> dict:
        from astrbot.core.platform.sources.qqofficial.qqofficial_message_event import (
            QQOfficialMessageEvent,
        )

        openid = self.ids.user_openid(params.get("user_id"))
        if not openid:
            return self._fail("未知的用户，官方机器人只能用单聊 openid 发私聊")
        segments = text_to_segments(params.get("message"))
        texts, images, records = [], [], []
        for seg in segments:
            seg_type = seg.get("type") or ""
            data = seg.get("data") if isinstance(seg.get("data"), dict) else {}
            if seg_type == "text":
                texts.append(str(data.get("text") or ""))
            elif seg_type == "image":
                source = _normalize_source(str(data.get("file") or data.get("url") or ""))
                if source:
                    images.append(source)
            elif seg_type == "record":
                source = _normalize_source(str(data.get("file") or data.get("url") or ""))
                if source:
                    records.append(source)
        text = "".join(texts)
        if not text.strip() and not images and not records:
            return self._fail("消息内容为空")

        last = ""
        if text.strip():
            passive_id = self._take_private_msg_id(openid)
            for index, part in enumerate(self._split_text(text)):
                payload = {
                    "openid": openid,
                    "msg_type": 0,
                    "content": part,
                    "msg_seq": random.randint(1, 10000),
                }
                if index == 0 and passive_id:
                    payload["msg_id"] = passive_id
                ret = await client.api.post_c2c_message(**payload)
                if isinstance(ret, dict) and ret.get("id"):
                    last = str(ret["id"])
        for source in images:
            try:
                media_id = await self._send_private_media(
                    client, openid, source,
                    QQOfficialMessageEvent.IMAGE_FILE_TYPE,
                )
                last = media_id or last
            except Exception as e:
                logger.warning(f"[QQ机器人] 私聊图片发送失败（{source}）：{type(e).__name__}: {e}")
        for source in records:
            try:
                media_id = await self._send_private_media(
                    client, openid, source,
                    QQOfficialMessageEvent.VOICE_FILE_TYPE,
                )
                last = media_id or last
            except Exception as e:
                logger.warning(f"[QQ机器人] 私聊语音发送失败（{source}）：{type(e).__name__}: {e}")
        return self._ok({"message_id": last})

    def _take_private_msg_id(self, openid: str) -> str:
        """取一次最近的私聊消息 ID 用于被动回复；取完即删，避免多条回复重复引用。"""
        item = self._last_private_msg.pop(openid, None)
        if not item:
            return ""
        msg_id, ts = item
        window = float(self.conf.get("reply_window_seconds") or 240)
        if time.time() - ts > window:
            return ""
        return msg_id

    async def _send_private_media(
        self, client, openid: str, source: str, file_type: int
    ) -> str:
        from astrbot.core.platform.sources.qqofficial.qqofficial_message_event import (
            QQOfficialMessageEvent,
        )

        source = _normalize_source(source)
        helper = SimpleNamespace(bot=client)
        media = await QQOfficialMessageEvent.upload_group_and_c2c_media(
            helper,  # type: ignore[arg-type]
            source,
            file_type,
            openid=openid,
        )
        payload = {
            "openid": openid,
            "msg_type": 7,
            "media": media,
            "msg_seq": random.randint(1, 10000),
        }
        msg_id = self._take_private_msg_id(openid)
        if msg_id:
            payload["msg_id"] = msg_id
        ret = await client.api.post_c2c_message(**payload)
        if isinstance(ret, dict) and ret.get("id"):
            return str(ret["id"])
        return ""

    async def _fake_at(self, text: str, group_openid: str) -> str:
        """有小表情时放弃真 @：把 at 标记换成纯文本「@昵称」，整条走纯文本保留符号"""
        everyone = "<qqbot-at-everyone" in text
        openids = re.findall(r'<qqbot-at-user id="([^"]+)" />', text)
        body = _AT_MARKUP_RE.sub("", text).strip()
        if everyone:
            return ("@全体成员\n" + body).strip()
        names: list[str] = []
        for openid in openids:
            if openid == "qq_official" or openid == self._bot_openid:
                name = str(self.conf.get("bot_nickname") or "小穆")
            else:
                name = await self._member_name(group_openid, openid, "")
            if name and name not in names:
                names.append(name)
        return ("".join(f"@{n}\n" for n in names) + body).strip()

    async def _send_group_text(self, client, group_openid: str, text: str) -> dict:
        parts = self._split_text(text)
        if not parts:
            return self._fail("消息内容为空")
        last_id = ""
        for part in parts:
            has_at = "<qqbot-at-user" in part or "<qqbot-at-everyone" in part
            # 系统面板（以标题/页脚装饰开头）和长消息：纯文本，保留小表情、不带 @
            # 签到固定走「@ + 文字」，即使内容较长也保留 @
            is_panel = (
                "｡◕‿◕｡" in part or "✿・.・✭" in part or len(part) > 200
            ) and "签到成功" not in part
            has_emoji = bool(_QQ_SYMBOL_RE.search(part))
            if has_at and has_emoji:
                # 小表情优先：官方 markdown 会吞 <$...>，所以改成假 @ + 纯文本，一条发完
                content = await self._fake_at(part, group_openid)
                payload = {
                    "group_openid": group_openid,
                    "msg_type": 0,
                    "content": content,
                    "msg_seq": random.randint(1, 10000),
                }
            elif has_at and not is_panel:
                content = part
                payload = {
                    "group_openid": group_openid,
                    "msg_type": 2,
                    "markdown": {"content": content},
                    "msg_seq": random.randint(1, 10000),
                }
            else:
                content = _AT_MARKUP_RE.sub("", part).strip()
                payload = {
                    "group_openid": group_openid,
                    "msg_type": 0,
                    "content": content,
                    "msg_seq": random.randint(1, 10000),
                }
            content = self._mask_virtual(content)
            if payload["msg_type"] == 2:
                payload["markdown"] = {"content": content}
            else:
                payload["content"] = content
            msg_id = self._passive_msg_id(group_openid)
            if content:
                if msg_id:
                    payload["msg_id"] = msg_id
                ret = await client.api.post_group_message(**payload)
                logger.info(
                    f"[QQ机器人] 发送群消息（{'被动' if msg_id else '主动'}，"
                    f"{'markdown' if payload['msg_type'] == 2 else '文本'}）：{content[:40]}"
                )
                if isinstance(ret, dict) and ret.get("id"):
                    last_id = str(ret["id"])
                    self._remember_outgoing(last_id, group_openid)
        return self._ok({"message_id": last_id})

    async def _upload_media(self, client, group_openid: str, source: str, file_type: int):
        from astrbot.core.platform.sources.qqofficial.qqofficial_message_event import (
            QQOfficialMessageEvent,
        )

        source = _normalize_source(source)
        helper = SimpleNamespace(bot=client)
        # 带上扩展名：QQ 服务端只有拿到文件名才认得出真实的图片格式，
        # 否则 base64 裸数据会被当成静态图片处理，gif 动图就只剩第一帧。
        try:
            file_name = os.path.basename(str(source).split("?")[0].rstrip("/")) or None
        except Exception:
            file_name = None
        if file_name and "." not in file_name:
            file_name = None
        return await QQOfficialMessageEvent.upload_group_and_c2c_media(
            helper,  # type: ignore[arg-type]
            source,
            file_type,
            file_name=file_name,
            group_openid=group_openid,
        )

    async def _send_group_media(
        self, client, group_openid: str, source: str, file_type: int
    ) -> str:
        media = await self._upload_media(client, group_openid, source, file_type)
        payload = {
            "group_openid": group_openid,
            "msg_type": 7,
            "media": media,
            "msg_seq": random.randint(1, 10000),
        }
        msg_id = self._passive_msg_id(group_openid)
        if msg_id:
            payload["msg_id"] = msg_id
        ret = await client.api.post_group_message(**payload)
        if isinstance(ret, dict) and ret.get("id"):
            send_id = str(ret["id"])
            self._remember_outgoing(send_id, group_openid)
            logger.info(f"[QQ机器人] 发送群富媒体（类型 {file_type}）成功")
            return send_id
        return ""

    async def _send_group_image(self, client, group_openid: str, source: str) -> str:
        from astrbot.core.platform.sources.qqofficial.qqofficial_message_event import (
            QQOfficialMessageEvent,
        )

        return await self._send_group_media(
            client, group_openid, source, QQOfficialMessageEvent.IMAGE_FILE_TYPE
        )

    async def _send_group_record(self, client, group_openid: str, source: str) -> str:
        """把 record 段当语音富媒体发出去（音乐/唱歌/语音都用这条路）。"""
        from astrbot.core.platform.sources.qqofficial.qqofficial_message_event import (
            QQOfficialMessageEvent,
        )

        return await self._send_group_media(
            client, group_openid, source, QQOfficialMessageEvent.VOICE_FILE_TYPE
        )

    def _at_label(self, openid: str) -> str:
        """把 at 段的 openid 换成人能看懂的名字，画进卡片时当假 @ 用。

        Args:
            openid: 官方机器人体系下的用户 openid。

        Returns:
            形如「@群友9527」的称呼，完全查不到时退回「@」。
        """
        nickname = self._nick_cache.get(openid)
        if nickname:
            return f"@{nickname}"
        uid = self.ids.user_id(openid)
        return f"@群友{str(uid)[-4:]}" if uid else "@"

    async def _compose_image_card(self, text: str, images: list[str]) -> str:
        """把文字和图片合成为一张长图（图片在上、文字在下），返回临时文件路径。

        Args:
            text: QQ机器人 渲染好的文本，可能含官方 @ 标记与小表情代码。
            images: 图片地址列表，取前 3 张本地文件。

        Returns:
            合成图片的绝对路径；无可用图片或渲染失败时返回空串。
        """
        sources = [src for src in images[:3] if src and os.path.exists(src)]
        if not sources:
            return ""
        # 卡片里发不出真正的 @，把 at 标记换成「@昵称」，群里还能看出 @ 的是谁
        text = re.sub(
            r'<qqbot-at-user\s+id="([^"]*)"\s*/?>',
            lambda m: self._at_label(m.group(1)),
            text,
        )
        try:
            return await asyncio.to_thread(_render_image_card, text, sources)
        except Exception as e:
            logger.warning(f"[QQ机器人] 图文合成失败：{type(e).__name__}: {e}")
            return ""

    # 世界BOSS 击杀结算卡：QQ机器人 在 image 段里挂 world_kill（击杀战报 + 新王登基）

    async def _action_send_group_ai_record(self, client, params: dict) -> dict:
        """官方机器人发语音：合成音频后走富媒体上传。"""
        group_openid = self.ids.group_openid(params.get("group_id"))
        text = str(params.get("text") or "").strip()
        if not group_openid or not text:
            return self._fail("未知的群或语音文本为空")
        try:
            provider = await self.context.get_using_tts_provider_async()
        except Exception as e:
            return self._fail(f"TTS 提供商不可用：{type(e).__name__}: {e}")
        if provider is None:
            return self._fail(
                "未配置 TTS 语音提供商，请在 AstrBot「模型」页添加文本转语音(TTS)服务"
            )
        # QQ机器人 直接传 TTS 音色名（zh-CN-xxxNeural / fish 的 32 位 reference_id）。
        # 只有 Edge / FishAudio 支持按名字临时换音色，换成了 MiniMax 之类就照它自己配的音色来。
        provider_cls = provider.__class__.__name__.lower()
        is_edge = "edge" in provider_cls
        is_fish = "fish" in provider_cls
        wanted = str(params.get("character") or "").strip()
        # 同一套角色名可能配了多家的音色：edge 用 zh-CN-xxx，fish 用 32 位 id
        edge_wanted = str(params.get("character_edge") or "").strip()
        if is_edge and wanted.startswith("zh-"):
            voice = wanted
        elif is_edge and edge_wanted.startswith("zh-"):
            voice = edge_wanted
        else:
            voice = str(getattr(provider, "voice", "") or "zh-CN-XiaoxiaoNeural")
        audio_path = ""
        temp_audio = False
        if is_fish and wanted:
            # FishAudio 按 reference_id 选音色：临时替换，合成完立刻还原，
            # 这样 8 个角色可以轮流用，又不影响其他功能的默认音色。
            audio_path = await self._synthesize_fish_voice(provider, text, wanted)
            if audio_path:
                temp_audio = True
        if is_edge and not audio_path:
            # AstrBot 的 EdgeTTS 提供商会把 mp3 转成 wav，这要求机器上装了 ffmpeg；
            # 没装就会 WinError 2。这里直接找 edge_tts 合成 mp3（QQ 语音收 mp3），先绕开转换。
            try:
                audio_path = await self._synthesize_edge_voice(text, voice)
                temp_audio = True
            except Exception as e:
                logger.warning(
                    f"[QQ机器人] edge-tts 直接合成失败，改用 AstrBot 提供商：{type(e).__name__}: {e}"
                )
        if not audio_path:
            previous = getattr(provider, "voice", None)
            swapped = bool(
                is_edge
                and voice.startswith("zh-")
                and isinstance(previous, str)
                and previous != voice
            )
            if swapped:
                provider.voice = voice
            try:
                audio_path = await provider.get_audio(text)
            except Exception as e:
                if not swapped:
                    return self._fail(f"语音合成失败：{type(e).__name__}: {e}")
                # 音色不可用时退回提供商自己配的音色再试一次
                provider.voice = previous
                try:
                    audio_path = await provider.get_audio(text)
                except Exception:
                    return self._fail(f"语音合成失败：{type(e).__name__}: {e}")
            finally:
                if swapped:
                    provider.voice = previous
        if not audio_path:
            return self._fail("TTS 没有返回音频文件")
        from astrbot.core.platform.sources.qqofficial.qqofficial_message_event import (
            QQOfficialMessageEvent,
        )

        try:
            send_id = await self._send_group_media(
                client,
                group_openid,
                str(audio_path),
                QQOfficialMessageEvent.VOICE_FILE_TYPE,
            )
        finally:
            if temp_audio:
                try:
                    os.remove(audio_path)
                except OSError:
                    pass
        return self._ok({"message_id": send_id})

    @staticmethod
    async def _synthesize_edge_voice(text: str, voice: str) -> str:
        """直接用 edge-tts 合成 mp3，返回临时文件路径。

        AstrBot 自带的 EdgeTTS 提供商会把音频转成 wav，这一步要 ffmpeg；没装就会失败，
        所以这里先自己合成 mp3（QQ 语音消息接受 mp3），失败再交给提供商。
        """
        import edge_tts

        path = os.path.join(
            tempfile.gettempdir(),
            f"qqbot_tts_{int(time.time() * 1000)}_{random.randrange(100000)}.mp3",
        )
        await edge_tts.Communicate(text, voice).save(path)
        if not os.path.exists(path) or os.path.getsize(path) <= 0:
            raise RuntimeError("edge-tts 没有返回音频")
        return path

    async def _synthesize_fish_voice(self, provider, text: str, wanted: str) -> str:
        """FishAudio 按角色换音色合成，返回 mp3 路径（失败返回空串，交给上层兜底）。

        wanted 可以是 32 位 reference_id，也可以是中文音色名（会去社区库搜一次并缓存）。
        """
        ref = wanted if re.fullmatch(r"[a-fA-F0-9]{32}", wanted) else ""
        if not ref:
            cache = getattr(self, "_fish_ref_cache", None)
            if cache is None:
                cache = {}
                self._fish_ref_cache = cache
            ref = cache.get(wanted, "")
            if not ref:
                try:
                    ref = await provider._get_reference_id_by_character(wanted) or ""
                except Exception as e:
                    logger.warning(
                        f"[QQ机器人] fish 音色「{wanted}」解析失败：{type(e).__name__}: {e}")
                    ref = ""
                if ref:
                    cache[wanted] = ref
        if not ref:
            logger.warning(f"[QQ机器人] fish 音色「{wanted}」没找到，改用默认音色")
            return ""
        previous = getattr(provider, "reference_id", "")
        provider.reference_id = ref
        try:
            path = await provider.get_audio(text)
        except Exception as e:
            logger.warning(f"[QQ机器人] fish 合成失败：{type(e).__name__}: {e}")
            return ""
        finally:
            provider.reference_id = previous
        if not path or not os.path.exists(path) or os.path.getsize(path) <= 0:
            return ""
        # fish 返回 wav，QQ 语音用 mp3 更稳；没装 lameenc 就原样上传
        return await asyncio.to_thread(self._wav_to_mp3, str(path))

    @staticmethod
    def _wav_to_mp3(path: str) -> str:
        """把 wav 转成 mp3（纯 Python，不依赖 ffmpeg）。失败就原样返回。"""
        if not path.lower().endswith(".wav"):
            return path
        try:
            import wave

            import lameenc
        except Exception:
            return path
        try:
            with wave.open(path, "rb") as wf:
                channels = wf.getnchannels()
                rate = wf.getframerate()
                width = wf.getsampwidth()
                frames = wf.readframes(wf.getnframes())
            if width != 2:
                return path                       # 只处理 16bit PCM
            enc = lameenc.Encoder()
            enc.set_bit_rate(64)
            enc.set_in_sample_rate(rate)
            enc.set_channels(channels)
            enc.set_quality(2)
            data = enc.encode(frames) + enc.flush()
            out = os.path.splitext(path)[0] + ".mp3"
            with open(out, "wb") as f:
                f.write(data)
            try:
                os.remove(path)
            except OSError:
                pass
            return out
        except Exception as e:
            logger.warning(f"[QQ机器人] wav→mp3 失败，直接传 wav：{type(e).__name__}: {e}")
            return path

    @staticmethod
    def _card_payload(segments: list, key: str):
        """Return the first card payload stored under ``key`` in image segments.

        Args:
            segments: OneBot style message segments.
            key: Card key such as ``rank_card``.

        Returns:
            The payload dict, or ``None`` when absent.
        """
        for seg in segments:
            if seg.get("type") != "image":
                continue
            data = seg.get("data") or {}
            if isinstance(data.get(key), dict):
                return data[key]
        return None

    def _passive_msg_id(self, group_openid: str) -> str:
        item = self._last_group_msg.get(group_openid)
        if not item:
            return ""
        msg_id, ts = item
        window = float(self.conf.get("reply_window_seconds") or 240)
        if time.time() - ts > window:
            return ""
        return msg_id

    @staticmethod
    def _split_text(text: str, limit: int = 1800) -> list:
        text = (text or "").strip()
        if not text:
            return []
        if len(text) <= limit:
            return [text]
        parts, buf = [], ""
        for line in text.splitlines(keepends=True):
            while len(line) > limit:
                if buf:
                    parts.append(buf)
                    buf = ""
                parts.append(line[:limit])
                line = line[limit:]
            if len(buf) + len(line) > limit:
                parts.append(buf)
                buf = ""
            buf += line
        if buf:
            parts.append(buf)
        return parts

    def _render_segments(self, segments: list) -> str:
        """把 QQ机器人 的消息段转成官方文本（图片单独走富媒体，不在这里处理）。"""
        bufs = []
        for seg in segments:
            seg_type = seg.get("type") or ""
            data = seg.get("data")
            if not isinstance(data, dict):
                data = {}
            if seg_type == "text":
                bufs.append(_cq_to_official(str(data.get("text") or ""), self.ids))
            elif seg_type == "at":
                qq = str(data.get("qq") or "")
                if qq == "all":
                    bufs.append("<qqbot-at-everyone />")
                    continue
                openid = self.ids.user_openid(qq)
                if openid:
                    bufs.append(f'<qqbot-at-user id="{openid}" />')
            elif seg_type == "face":
                bufs.append("")
            elif seg_type in ("image", "record", "video", "file"):
                bufs.append("")
        text = _cq_unescape("".join(bufs)).strip()
        # 只有 @ 标记、没有正文时视为空，避免单独发一条「@你」
        if not _AT_MARKUP_RE.sub("", text).strip():
            return ""
        return text

    # ---- 群管 ----
    async def _action_set_group_ban(self, client, params: dict) -> dict:
        group_openid = self.ids.group_openid(params.get("group_id"))
        member_openid = self.ids.user_openid(params.get("user_id"))
        if not group_openid or not member_openid:
            return self._fail("未知的群或用户")
        try:
            duration = int(params.get("duration") or 0)
        except (TypeError, ValueError):
            duration = 0
        if duration > 0:
            duration = min(duration, 30 * 24 * 3600)
            expire_at = datetime.now().astimezone() + timedelta(seconds=duration)
            # QQ 客户端按整分展示禁言到期时间，截断会少最多 59 秒；
            # 这里向上取整到下一分钟，保证实际禁言不短于要求的时长
            if expire_at.second or expire_at.microsecond:
                expire_at = expire_at.replace(second=0, microsecond=0) + timedelta(
                    minutes=1
                )
            expire = expire_at.isoformat()
            member = {
                "op": "add",
                "member_openid": member_openid,
                "mute_expire_at": expire,
            }
        else:
            member = {"op": "del", "member_openid": member_openid, "mute_expire_at": ""}
        await client.api._http.request(
            Route(
                "POST",
                "/v2/groups/{group_openid}/restrict_chat_setting",
                group_openid=group_openid,
            ),
            json={"members": [member]},
        )
        return self._ok(None)

    async def _action_set_group_kick(self, client, params: dict) -> dict:
        group_openid = self.ids.group_openid(params.get("group_id"))
        member_openid = self.ids.user_openid(params.get("user_id"))
        if not group_openid or not member_openid:
            return self._fail("未知的群或用户")
        data = await client.api._http.request(
            Route(
                "POST",
                "/v2/groups/{group_openid}/batch_remove_members",
                group_openid=group_openid,
            ),
            json={
                "member_openids": [member_openid],
                "add_to_member_blacklist": bool(params.get("reject_add_request")),
            },
        )
        if isinstance(data, dict) and data.get("remove_members_result") == "success":
            return self._ok(None)
        return self._fail(f"移除成员失败：{data}")

    async def _action_delete_msg(self, client, params: dict) -> dict:
        official_id, group_openid = self._official_message(params.get("message_id"))
        if not official_id or not group_openid:
            return self._fail("消息不存在或已过期")
        await client.api._http.request(
            Route(
                "DELETE",
                "/v2/groups/{group_openid}/messages/{message_id}",
                group_openid=group_openid,
                message_id=official_id,
            )
        )
        return self._ok(None)

    async def _action_get_msg(self, client, params: dict) -> dict:
        try:
            sid = int(params.get("message_id"))
        except (TypeError, ValueError):
            return self._fail("消息不存在")
        cached = self._msg_cache.get(sid)
        if not cached:
            return self._fail("消息不存在或已过期")
        return self._ok(cached)

    # ---- 查询 ----
    async def _action_get_group_info(self, client, params: dict) -> dict:
        group_openid = self.ids.group_openid(params.get("group_id"))
        if not group_openid:
            return self._fail("未知的群")
        data = await self._group_info(client, group_openid)
        if not data:
            return self._fail("获取群信息失败（官方接口可能未开通）")
        return self._ok(
            {
                "group_id": self.ids.group_id(group_openid),
                "group_name": data.get("group_name") or "",
                "group_memo": data.get("group_finger_memo") or "",
                "member_count": data.get("group_member_num") or 0,
                "max_member_count": data.get("group_member_num") or 0,
            }
        )

    async def _group_info(self, client, group_openid: str) -> dict:
        cached = self._group_cache.get(group_openid)
        if cached:
            return cached
        try:
            data = await asyncio.wait_for(
                client.api._http.request(
                    Route(
                        "GET",
                        "/v2/groups/{group_openid}/info",
                        group_openid=group_openid,
                    )
                ),
                timeout=5,
            )
        except Exception as e:
            logger.debug(f"[QQ机器人] 获取群信息失败：{type(e).__name__}: {e}")
            return {}
        if isinstance(data, dict):
            self._group_cache[group_openid] = data
            return data
        return {}

    async def _action_get_group_member_info(self, client, params: dict) -> dict:
        group_openid = self.ids.group_openid(params.get("group_id"))
        if not group_openid:
            return self._fail("未知的群")
        try:
            uid = int(params.get("user_id"))
        except (TypeError, ValueError):
            return self._fail("未知的用户")
        if uid == BOT_ID:
            state = await self._bot_state(client, group_openid)
            return self._ok(
                {
                    "group_id": self.ids.group_id(group_openid),
                    "user_id": BOT_ID,
                    "nickname": str(self.conf.get("bot_nickname") or "小穆"),
                    "card": "",
                    "role": state.get("member_role") or "admin",
                }
            )
        member_openid = self.ids.user_openid(uid)
        if not member_openid:
            return self._fail("未知的用户")
        nickname = await self._member_name(group_openid, member_openid)
        role = self._role_cache.get((group_openid, member_openid))
        if not role:
            # 官方拿不到真实群身份；配置里指定的管理员在这里也要认，
            # 否则「以下犯上」检查会把白名单管理员当成普通群员
            role = "admin" if self._is_admin_sender(member_openid, uid) else "member"
        return self._ok(
            {
                "group_id": self.ids.group_id(group_openid),
                "user_id": uid,
                "nickname": nickname,
                "card": "",
                "role": role,
            }
        )

    async def _bot_state(self, client, group_openid: str) -> dict:
        try:
            data = await asyncio.wait_for(
                client.api._http.request(
                    Route(
                        "GET",
                        "/v2/groups/{group_openid}/bot_state",
                        group_openid=group_openid,
                    )
                ),
                timeout=5,
            )
        except Exception as e:
            logger.debug(f"[QQ机器人] 获取机器人群内状态失败：{type(e).__name__}: {e}")
            return {}
        return data if isinstance(data, dict) else {}

    async def _action_get_group_member_list(self, client, params: dict) -> dict:
        group_openid = self.ids.group_openid(params.get("group_id"))
        if not group_openid:
            return self._fail("未知的群")
        if self._member_api_blocked:
            return self._fail("官方接口不支持获取群成员列表（应用无权限）")
        try:
            data = await asyncio.wait_for(
                client.api._http.request(
                    Route(
                        "GET",
                        "/v2/groups/{group_openid}/members",
                        group_openid=group_openid,
                    )
                ),
                timeout=5,
            )
        except Exception as e:
            if _is_permission_denied(e):
                self._member_api_blocked = True
            return self._fail(f"官方接口不支持获取群成员列表：{type(e).__name__}: {e}")
        members = data.get("members") if isinstance(data, dict) else None
        if not isinstance(members, list):
            return self._fail("官方接口不支持获取群成员列表")
        result = []
        for item in members:
            if not isinstance(item, dict):
                continue
            openid = str(item.get("member_openid") or "")
            if not openid:
                continue
            nickname = str(item.get("username") or "") or f"群友{openid[-4:]}"
            self._nick_cache[openid] = nickname
            role = str(item.get("member_role") or "member")
            self._role_cache[(group_openid, openid)] = role
            result.append(
                {
                    "group_id": self.ids.group_id(group_openid),
                    "user_id": self.ids.user_id(openid),
                    "nickname": nickname,
                    "card": "",
                    "role": role,
                }
            )
        return self._ok(result)


def _cq_to_official(text: str, ids: IdStore) -> str:
    """文本里夹带的 CQ 码 → 官方 @ 标记；不支持的 CQ 码直接丢弃。"""

    def repl(match):
        seg_type = match.group(1)
        data = {}
        for pair in match.group(2).lstrip(",").split(","):
            if not pair:
                continue
            key, _, value = pair.partition("=")
            data[key] = value
        if seg_type == "at":
            qq = str(data.get("qq") or "")
            if qq == "all":
                return "<qqbot-at-everyone />"
            openid = ids.user_openid(qq)
            return f'<qqbot-at-user id="{openid}" />' if openid else ""
        return ""

    return _CQ_PATTERN.sub(repl, text or "")
