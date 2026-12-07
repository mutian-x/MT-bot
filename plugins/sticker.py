# -*- coding: utf-8 -*-
"""随机收藏表情 / 新人进群欢迎表情

表情素材放在 data/biao 目录（可再分子目录当分类），支持 jpg / png / gif / webp / bmp。
"""
import os
import random
import time

import bot  # noqa: F401  共享 group_config / 权限函数
from bot import *  # noqa: F401,F403


# ============ 随机收藏表情 ============
_BIAO_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "biao"
)
_BIAO_EXTS = (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp")


def _biao_files(category=""):
    """列出 data/biao 下的表情文件；category 给分类名（子目录）时只看该分类"""
    root = os.path.join(_BIAO_DIR, category) if category else _BIAO_DIR
    files = []
    try:
        for dirpath, _dirs, names in os.walk(root):
            for name in names:
                if name.lower().endswith(_BIAO_EXTS):
                    files.append(os.path.join(dirpath, name))
    except Exception:
        return []
    return files


def biao_categories():
    """data/biao 下现有的分类名（子目录）"""
    try:
        return sorted(
            d for d in os.listdir(_BIAO_DIR)
            if os.path.isdir(os.path.join(_BIAO_DIR, d))
        )
    except Exception:
        return []


def _random_biao_file(category=""):
    """从 data/biao 随机取一个表情文件（支持 gif/webp 动图；自动进子目录）"""
    files = _biao_files(category)
    return random.choice(files) if files else None


# 情绪 -> 表情分类（找不到该分类时自动退回全体随机）
EMOTION_CATEGORY = {
    "开心": ("笑", "滑稽", "卖萌"),
    "无语": ("无语", "装傻"),
    "生气": ("生气",),
    "害羞": ("卖萌", "夸赞"),
    "惊讶": ("惊讶", "疑问"),
    "委屈": ("哭", "着急"),
    "得意": ("得意", "OK"),
    "疑惑": ("疑问", "思考"),
}


def random_face_path(emotion=""):
    """按情绪挑一张表情；情绪没配到就用任意一张"""
    for cat in EMOTION_CATEGORY.get(emotion, ()):
        path = _random_biao_file(cat)
        if path:
            return path
    return _random_biao_file()


async def random_custom_face(ctx, emotion=""):
    """从 data/biao 随机取一张表情，返回 image 段或 None"""
    path = random_face_path(emotion)
    if not path:
        bot.logger.info("[表情] data/biao 为空或不存在，跳过发表情")
        return None
    bot.logger.info(f"[表情] 使用本地表情文件：{os.path.relpath(path, _BIAO_DIR)}")
    return {"type": "image", "data": {"file": path}}


# ============ 新人进群欢迎表情 ============
# 概率 + 同群冷却，避免多人群涌入时刷屏
WELCOME_FACE_RATE = 0.65
WELCOME_FACE_COOLDOWN = 8
_welcome_face_at = {}


async def send_welcome_face(ws, group_key, chance=None):
    """新人进群时发一张「欢迎新人」表情；概率、冷却、失败都不抛异常"""
    try:
        gk = str(group_key)
        now = time.time()
        if now - _welcome_face_at.get(gk, 0) < WELCOME_FACE_COOLDOWN:
            return False
        rate = WELCOME_FACE_RATE if chance is None else chance
        if random.random() >= rate:
            return False
        path = _random_biao_file("欢迎新人") or _random_biao_file("卖萌")
        if not path:
            return False
        _welcome_face_at[gk] = now
        ok = await send_with_delay(ws, {
            "action": "send_group_msg",
            "params": {"group_id": int(group_key) if str(group_key).isdigit() else group_key,
                       "message": [{"type": "image",
                                    "data": {"file": path}}]}
        })
        bot.logger.info(f"[表情] 欢迎新人表情：{os.path.basename(path)}")
        return bool(ok)
    except Exception as e:
        bot.logger.info(f"[表情] 欢迎表情发送失败：{type(e).__name__}: {e}")
        return False


async def send_random_face(ctx):
    """@机器人 时额外发一张：从 data/biao 随机取一张图片/动图"""
    try:
        seg = await random_custom_face(ctx)
        if not seg:
            return
        ok_sent = await send_with_delay(ctx.ws, {
            "action": "send_group_msg",
            "params": {"group_id": ctx.group_id, "message": [seg]}
        })
        if not ok_sent:
            bot.logger.info("[表情] 发送失败：连接已断开")
    except Exception as e:
        bot.logger.info(f"[表情] 发送失败：{type(e).__name__}: {e}")
