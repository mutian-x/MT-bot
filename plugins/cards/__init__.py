# -*- coding: utf-8 -*-
"""卡片工厂：000123 侧排版 + 出图，插件只转发。

用法（发消息前）：

    segs = await materialize(segs)

凡是 image 段 data 里带着已知卡片 key 的，会被替换成
``{"type": "image", "data": {"file": "file:///..."}}``；
渲染失败就丢掉那张图（文字照发），并记一条 warning。
"""

import asyncio
import logging
import os

from . import cards_render as R

# 让卡片日志走 000123 的 mtbot logger，渲染失败能进 bot.log（否则悄悄丢图）
R.logger = logging.getLogger("mtbot.cards")

# 卡片 key -> 渲染函数（键名沿用旧协议，000123 各处不用改）
CARD_RENDERERS = {
    "rank_card": R._render_rank_dispatch,
    "cert_card": R._render_cert_card,
    "realm_card": R._render_realm_card,
    "report_card": R._render_report_card,
    "receipt_card": R._render_receipt_card,
    "farm_card": R._render_farm_card,
    "harvest_card": R._render_harvest_card,
    "price_card": R._render_price_card,
    "sale_card": R._render_farm_sale_card,
    "talent_card": R._render_talent_card,
    "fish_card": R._render_fish_catch_card,
    "fish_drop": R._render_fish_drop_card,
    "lucky_card": R._render_lucky_card,
    "list_card": R._render_list_card,
    "battle_card": R._render_battle_card,
    "boss_clear": R._render_boss_clear_card,
    "world_kill": R._render_world_kill_card,
    "boss_spawn": R._render_boss_spawn_card,
    "pet": R._render_pet_card,
    "pet_pair": R._render_pet_pair_card,
    "pets": R._render_pet_gallery,
    "pvp_card": R._render_pvp_card,
    "promo_card": R._render_promo_card,
    "season_card": R._render_season_card,
}

KNOWN_KEYS = tuple(CARD_RENDERERS) + ("boss", "sign_card", "text_card")

# 这些卡旁边必须留文字（战斗日志 / 伤害榜 / 降临说明 / 灵宠面板），其余卡一律「只发图，文字只兜底」
TEXT_KEEP_KEYS = frozenset({
    "boss", "boss_clear", "battle_card", "world_kill", "boss_spawn",
    "pet", "pet_pair", "pets", "pvp_card", "season_card",
    # 钓鱼：图只展示主渔获，明细（其他收获/饵/剩余竿数）必须留文字
    "fish_card", "fish_drop",
})


def _render_one(key, payload, src, data=None):
    """按 key 选渲染器；boss/sign_card 还要看立绘比例挑版式"""
    data = data or {}
    if key == "boss":
        aspect = R._art_aspect(src)
        # 竖长图：整图当背景铺满，文字压在底部
        if aspect >= 1.55:
            return R._render_boss_detail_poster(payload, src)
        # 宽图/方图走上图下文；极宽横幅走 6:4（左图右字，立绘铺满左半）
        wide = aspect >= 0.95
        return (R._render_boss_detail_stack if wide else R._render_boss_detail_wide)(payload, src)
    if key == "sign_card":
        tall = R._art_aspect(src) >= 1.3
        if tall:
            return R._render_sign_card_tall(payload, src)
        return R._render_sign_card(payload)
    if key == "pets":
        return R._render_pet_gallery(payload, str(data.get("标题") or data.get("title") or ""))
    if key == "pet":
        return R._render_pet_card(payload, src)
    return CARD_RENDERERS[key](payload)


def _materialize_sync(segments):
    out = []
    rendered = []
    for seg in segments:
        if not isinstance(seg, dict) or seg.get("type") != "image":
            out.append(seg)
            continue
        data = seg.get("data") or {}
        key = next((k for k in KNOWN_KEYS if isinstance(data.get(k), (dict, list))), None)
        if not key:
            out.append(seg)
            continue
        payload = data[key]
        src = str(data.get("file") or data.get("url") or "")
        if not src and isinstance(payload, dict):
            # 签到/部分卡把背景图放在 payload 里，没有顶层 file
            src = str(payload.get("背景") or payload.get("file") or "")
        if src.startswith("file:///"):
            src = src[8:]
        try:
            if key == "text_card":
                pages = R._render_text_card_pages(
                    str(payload.get("title") or "使用说明"),
                    str(payload.get("body") or ""),
                )
                for page in pages:
                    out.append({"type": "image", "data": {
                        "file": "file:///" + page.replace(os.sep, "/")}})
                continue
            path = _render_one(key, payload, src, data)
            out.append({"type": "image", "data": {
                "file": "file:///" + str(path).replace(os.sep, "/")}})
            rendered.append(key)
        except Exception as e:  # noqa: BLE001 渲染失败就退回文字
            R.logger.warning(f"[卡片] {key} 渲染失败：{type(e).__name__}: {e}")
    # 图片优先：图上去了就把同一条消息里的文字丢掉（战斗日志这类例外）
    if rendered and not (set(rendered) & TEXT_KEEP_KEYS):
        out = [s for s in out if not (isinstance(s, dict) and s.get("type") == "text")]
    return out


async def materialize(segments):
    """把卡片数据换成渲染好的图片（CPU 重活丢线程池）"""
    if not segments:
        return segments
    has_card = any(
        isinstance(s, dict) and s.get("type") == "image"
        and any(k in (s.get("data") or {}) for k in KNOWN_KEYS)
        for s in segments
    )
    if not has_card:
        return segments
    return await asyncio.to_thread(_materialize_sync, segments)
