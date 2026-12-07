# -*- coding: utf-8 -*-
"""收藏卡系统

- 五个系列：洪荒遗宝 / 上古神兽 / 十二生肖 / 十二星座 / 十大名剑
- 获取：开宝箱 10%/箱（受今日运势影响）、抽奖 5%/次
- 抽到的卡不会重复；集齐的系列从卡池剔除；全部集齐后触发掉卡改为金币补偿
- 集齐一系列：立即发系列奖励，并解锁可佩戴的成就称号
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
from plugins.collection_data import (
    COLLECT_SERIES, CHEST_CARD_CHANCE, LOTTERY_CARD_CHANCE,
    COLLECT_DONE_COMPENSATE,
)

_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t


def _cards(user):
    """返回 {系列: {卡名: 数量}}"""
    c = user.get("收藏卡")
    if not isinstance(c, dict):
        c = {}
        user["收藏卡"] = c
    return c


def _get_luck(user):
    """读取玩家今日运气值；没看运势或跨天则为 0"""
    if user.get("今日运势日期") != today_str():
        return 0
    fortune = user.get("今日运势")
    if not isinstance(fortune, dict):
        return 0
    try:
        return int(fortune.get("运气值", 0))
    except (TypeError, ValueError):
        return 0


def series_progress(user, series):
    """返回 (已集齐种数, 总种数, 是否已齐)"""
    info = COLLECT_SERIES[series]
    owned = _cards(user).get(series) or {}
    got = sum(1 for c in info["cards"] if int(owned.get(c, 0)) > 0)
    total = len(info["cards"])
    return got, total, got >= total


def total_cards(user):
    """玩家手中的收藏卡总数（按张计）"""
    return sum(int(n) for s in _cards(user).values() for n in s.values())


def grant_card(user):
    """随机发一张未拥有的收藏卡（已集齐的系列不参与抽取）。

    优先从完成度低的系列抽取：每张未集齐系列按剩余缺口加权，
    缺口越大 → 被抽中的概率越高，防止玩家某一个系列一直集不齐。

    返回播报文本；全部系列都已集齐时返回 None（由调用方补偿货币）。
    """
    cards_by_series = {}       # {series: [card, ...]}  未拥有的卡
    weights_by_series = {}    # {series: weight}       系列权重（剩余缺口 ×5 + 保底 1）
    for series, info in COLLECT_SERIES.items():
        owned = _cards(user).get(series) or {}
        missing = [c for c in info["cards"] if int(owned.get(c, 0)) <= 0]
        if not missing:
            continue
        cards_by_series[series] = missing
        weights_by_series[series] = max(1, len(missing) * 5)
    if not cards_by_series:
        return None

    # 加权随机选系列（缺口越大权重越高）
    series_list = list(cards_by_series.keys())
    weights = [weights_by_series[s] for s in series_list]
    total = sum(weights)
    r = random.random() * total
    pick_series = None
    acc = 0
    for s, w in zip(series_list, weights):
        acc += w
        if r <= acc:
            pick_series = s
            break
    if pick_series is None:
        pick_series = series_list[-1]

    card = random.choice(cards_by_series[pick_series])
    _cards(user).setdefault(pick_series, {})[card] = 1

    got, total, done_now = series_progress(user, pick_series)
    text = f"\n🃏 获得收藏卡【{card}】（{pick_series} {got}/{total}）"
    if done_now:
        info = COLLECT_SERIES[pick_series]
        rw = []
        for k, v in info["reward"].items():
            user[k] = int(user.get(k, 0)) + v
            rw.append(f"{v}{k}")
        text += (f"\n\n🎉🎉 集齐【{pick_series}】全部 {total} 张！"
                 f"\n🎁 系列奖励：{'＋'.join(rw)}"
                 f"\n🏅 解锁称号【{info['title']}】"
                 f"（发【佩戴成就 {info['title']}】可戴上，排行榜里显示）")
    return text


def _compensate(user):
    """全部系列集齐后再触发掉卡：补偿金币"""
    gold = random.randint(*COLLECT_DONE_COMPENSATE)
    user["金币"] = int(user.get("金币", 0)) + gold
    return f"\n✨ 收藏卡已全部集齐，本次转化为 {gold} 金币"


def chest_card_drop(user):
    """开宝箱时的收藏卡判定：基础 10%，受今日运势影响（±20 运 → ×0.5~×1.5）"""
    luck = _get_luck(user)
    chance = CHEST_CARD_CHANCE * (1 + luck / 40)
    chance = max(0.01, min(0.5, chance))
    if random.random() >= chance:
        return ""
    text = grant_card(user)
    return text if text is not None else _compensate(user)


def lottery_card_drop(user):
    """抽奖时的收藏卡判定：固定 5%"""
    if random.random() >= LOTTERY_CARD_CHANCE:
        return ""
    text = grant_card(user)
    return text if text is not None else _compensate(user)


# ============ 收集面板 ============
@zc_command("收集", "收藏", "收集卡片", "收藏卡", "收藏卡牌", "收藏卡片")
async def collection_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    total_have = total_cards(user)
    total_all = sum(len(i["cards"]) for i in COLLECT_SERIES.values())
    done_count = sum(1 for s in COLLECT_SERIES if series_progress(user, s)[2])

    lines = [
        qq_t("收藏卡"),
        "",
        f"♡ 昵称：{ctx.nickname}",
        f"🃏 收藏卡总数：{total_have} 张"
        f"（全系列 {total_all} 张，已集齐 {done_count}/{len(COLLECT_SERIES)} 个系列）",
        "",
    ]
    for series, info in COLLECT_SERIES.items():
        got, total, done = series_progress(user, series)
        mark = "🏅" if done else "🃏"
        owned = _cards(user).get(series) or {}
        have_cards = [c for c in info["cards"] if int(owned.get(c, 0)) > 0]
        lines.append(f"{mark} {series}（{got}/{total}）")
        if have_cards:
            lines.append("　" + " ".join(have_cards))
        if done:
            lines.append(f"　✅ 已集齐，称号【{info['title']}】")
        lines.append("")
    lines.append("💡 收藏卡只有开宝箱和抽奖能出")
    lines.append("💡 卡不会重复；集齐的系列不再出；全齐后转化为金币")
    return [{"type": "text", "data": {"text": "\n".join(lines)}}]
