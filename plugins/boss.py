# -*- coding: utf-8 -*-
"""世界 BOSS（连环刷新）

- 血量：第 1 只固定 5000 保底（一阶 60% / 二阶 40% 随机），不参考人数与战力
- 击杀结算时 75% 概率刷出下一只：血/防/反击伤害至少 ×2，反击率 +10%（上限 90%）
  全员出手次数重置，直到某次结算没刷出为止；次日 0 点重置回第 1 只
- 出手会挨反击：第 1 只 45% 概率被打，其中 12% 是大暴击
- 玩家 100 血起，每级 +30 血（外加装备生命），死亡当天不能打 BOSS / PVP
- 死亡不再掉落铜币，改为提示复活价格（2 钻石起、每次翻倍）与还魂丹救助
- 尾刀击杀有额外奖励
从 bot.py 拆分出来的插件；导入即自动注册指令。
"""
import asyncio

import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
from bot import _split_elems  # 下划线函数不会被 import * 带进来
from plugins.apis import get_boss_image
from plugins.weapon import BASE_SPEED, crit_dmg_mult as weapon_crit_mult
from plugins.weapon import revive_cost

_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t


async def _boss_image_seg(boss):
    """异步获取 BOSS 配图消息段（世界事件取降临者的图，网络请求放线程，失败返回 None）"""
    src = boss
    if boss.get("降临者"):
        src = dict(boss, 名称=boss["降临者"])
    try:
        path = await asyncio.to_thread(get_boss_image, src)
    except Exception:
        path = None
    if not path:
        return None
    name = str(src.get("名称") or "")
    base = boss_base_name(name)
    tier = int(src.get("等级") or boss_tier(name) or 0)
    special = BOSS_SPECIAL.get(base) or {}
    counter = src.get("反击伤害")
    counter_str = f"{counter[0]}~{counter[1]}" if isinstance(counter, list) and len(counter) >= 2 else ""
    seq = int(src.get("序号") or 1)
    seq_text = "召唤 BOSS" if (src.get("召唤") or seq < 1) else f"今日第 {seq} 只"
    mask = boss_stat_mask(name, tier)
    return {"type": "image", "data": {
        "file": "file:///" + str(path).replace("\\", "/"),
        # 详情卡数据：插件侧渲染成图鉴，战斗日志留在文字里
        "boss": {
            "名称": name,
            "类型": "世界 BOSS",
            "层级": f"{seq_text} · {tier}阶 {BOSS_TIER_LABEL.get(tier, '')}".strip(),
            "五行": str(src.get("五行") or "普通"),
            "等级": tier,
            "血量": ("???" if "血量" in mask
                     else int(src.get("剩余", src.get("总血量", 0)) or 0)),
            "防御": "???" if "防御" in mask else int(src.get("防御") or 0),
            "速度": "???" if "速度" in mask else int(src.get("速度") or 0),
            "反击率": f"{int(float(src.get('反击率') or 0) * 100)}%",
            "反击伤害": "???" if "攻击" in mask else counter_str,
            "词条": str(src.get("词条") or ""),
            "词条说明": str(src.get("词条说明") or ""),
            "警告": str(special.get("警告") or ""),
            "提示": str(special.get("提示") or ""),
            "台词": boss_dialogue(base, "攻击"),
            "页脚": (f"世界 BOSS · {seq_text} · 已阵亡，明天 0 点刷新"
                     if int(src.get("剩余") or 0) <= 0
                     else f"世界 BOSS · {seq_text} · 剩余 {int(src.get('剩余') or 0):,}"),
            "已阵亡": int(src.get("剩余") or 0) <= 0,
        },
    }}

from plugins.boss_data import *  # noqa: F401,F403  数据表已拆分到 boss_data

def boss_tags(name):
    """BOSS 的适配标签集合（未知 BOSS 返回空集，只会吃通用词条）"""
    return BOSS_TAGS.get(name, set())


# ============ 超阶 / 超限 BOSS 专属台词 ============
# 按人设写：遭遇 / 攻击（打不动） / 逃跑成功 / 代价撤离 / 击杀玩家
BOSS_DIALOGUE = {
    "一拳超人·埼玉": {
        "遭遇": "「你也有兴趣做英雄吗？」他拎着一袋超市特价菜，语气像在问今天天气。",
        "攻击": "你全力一拳砸在他身上，他低头看了看：「哦，你打啊。」",
        "逃跑成功": "他没有追，只是看了眼超市传单：「啊，走了吗？那我先去买菜了，今天特价。」",
        "代价撤离": "你从冲击波的余韵里爬出来，他有点不好意思：「诶？你没事吧？我是不是用力过猛了……」",
        "击杀": "他挠挠头，语气满是歉意：「抱歉，我没收住力。」",
    },
    "瑞克·桑切斯(克隆体)": {
        "遭遇": "「你能来到这里我并不吃惊。滚吧，我没心情和你玩。」他打了个酒嗝，连眼睛都没睁开。",
        "攻击": "「打我有用吗？蠢货。」他甚至懒得抬手。",
        "逃跑成功": "「对，快滚。我还有个实验要做。」他转身拉开了一扇传送门。",
        "代价撤离": "「走可以，账先记着。」——你后背莫名其妙多了一道血口。",
        "击杀": "「看吧，我说过让你滚的。」这是他留给你最后一句废话。",
    },
    "基里连科和基鲁列克": {
        "遭遇": "基里连科沉默地盯着你，然后抬起脚，指了指自己的鞋。基鲁列克在旁边郑重地点头。",
        "攻击": "你一拳打过去，基里连科纹丝不动，只是把鞋面擦得更亮了。",
        "逃跑成功": "身后传来一句低沉的「你看见我的鞋了吗？」，你没敢回头。",
        "代价撤离": "你还没跑远，一只皮鞋精准命中后背。",
        "击杀": "他面无表情地看了你很久，然后低下头……继续找他的鞋。",
    },
    "基里连科和机械列克和普京": {
        "遭遇": "牢房里普京在唱《喀秋莎》，机械列克在自检，基里连科在找鞋——没人注意你，但「场景机制」已经启动了。",
        "攻击": "你刚抬手，铁门、吊灯、履带依次启动，你被这套场景机制连续撞了三下。",
        "逃跑成功": "你趁他们忙着修机械列克，踩着《喀秋莎》的节拍溜了出去。",
        "代价撤离": "你逃到门口时被一只鞋砸中后脑勺，基里连科终于抬头看了你一眼。",
        "击杀": "场景机制结束，你被撕成了碎片",
    },
    "一拳超人·埼玉(认真一拳)": {
        "遭遇": "他第一次认真地看向你：「那就一拳。」",
        "攻击": "认真一拳。你连过程都没看见，只看见了结果。",
        "逃跑成功": "他似乎觉得没必要追：「跑得挺快。」",
        "击杀": "认真系列·认真一拳。这一拳过后，整个城市都安静了。",
    },
    "瑞克·桑切斯(主C-137)": {
        "遭遇": "「你能来到这里我并不吃惊。但我现在心情很差——滚吧。」",
        "攻击": "他慢悠悠掏出传送枪：「我警告过你了。」",
        "逃跑成功": "「滚吧，别让我再看见你。」他连头都没抬。",
        "击杀": "「看，这就是浪费我时间的结果。」",
    },
    "全王": {
        "遭遇": "全王歪着头看你，伸出两根手指：「你要和我玩吗？」",
        "攻击": "你以为在攻击，他以为在玩。然后他玩腻了。",
        "逃跑成功": "他忽然被别的东西吸引了注意力，你趁机悄悄退出了他的视野。",
        "击杀": "「不好玩。」他抬起了手，你所在的宇宙就此抹去。",
    },
}

# 逃跑成功率（只按人设定，不给玩家看）：
# 好人 / 心软 / 不把玩家当回事 → 高；中立 → 中；凶恶 / 认真 / 心情差 → 低
BOSS_ESCAPE_RATE = {
    "一拳超人·埼玉": 0.90,
    "基里连科和机械列克和普京": 0.70,
    "基里连科和基鲁列克": 0.60,
    "瑞克·桑切斯(克隆体)": 0.55,
    "全王": 0.45,
    "一拳超人·埼玉(认真一拳)": 0.25,
    "瑞克·桑切斯(主C-137)": 0.20,
}


def boss_dialogue(name, kind):
    """BOSS 专属台词；没配置的返回空串"""
    cfg = BOSS_DIALOGUE.get(name)
    if not cfg:
        return ""
    return cfg.get(kind, "")


def boss_escape_rate(name, tier, default=None):
    """按人设取逃跑成功率；没配置的按层级默认值（7 阶高于 8 阶）"""
    rate = BOSS_ESCAPE_RATE.get(name)
    if rate is not None:
        return rate
    if default is not None:
        return default
    return 0.40 if int(tier or 7) >= 8 else 0.65



def boss_base_name(name):
    """去掉词条前缀：'狂暴-九尾妖狐' → '九尾妖狐'"""
    name = str(name or "")
    if name in BOSS_TIER_OF:
        return name
    if "-" in name:
        base = name.split("-", 1)[1]
        if base in BOSS_TIER_OF:
            return base
    return name


def boss_tier(name):
    """BOSS 名称 → 强度层级（1~8），未知名称按 2 处理（支持词条前缀）"""
    return BOSS_TIER_OF.get(boss_base_name(name), 2)


def boss_tier_cfg(tier):
    return BOSS_TIER_CFG.get(int(tier or 2), BOSS_TIER_CFG[2])


def boss_is_special(name):
    """是否是带特殊机制的超阶 BOSS（支持词条前缀）"""
    return boss_base_name(name) in BOSS_SPECIAL


def boss_fixed_elem(name):
    """BOSS 固定五行（有原作属性的返回固定五行，否则返回 None 表示随机）"""
    return BOSS_FIXED_ELEM.get(boss_base_name(name))


def pick_boss_in_tier(rnd, tier, names=None):
    """在某阶的 BOSS 名单里抽一只，先结算该阶的概率 BOSS。

    Args:
        rnd: 随机源（random 或 Random 实例）。
        tier: BOSS 阶级。
        names: 可抽取名单，默认该阶全部 BOSS。

    Returns:
        抽中的 BOSS 名称。
    """
    names = names if names is not None else (BOSS_BY_TIER.get(tier) or [])
    featured = [(n, p) for n, p in BOSS_TIER_FEATURED.get(int(tier or 0), ())
                if n in names]
    for name, chance in featured:
        if rnd.random() < chance:
            return name
    if featured:
        # 未命中概率 BOSS 时，只在其余 BOSS 里等概率抽，避免概率被叠高
        rest = [n for n in names if n not in {n0 for n0, _ in featured}]
        if rest:
            return rnd.choice(rest)
    return rnd.choice(names)


def pick_boss_name(rnd, min_tier=1, max_tier=6, allow_special=False):
    """按层级权重抽一只 BOSS，可限定层级区间

    世界 BOSS 的机制只走普通数值，所以默认排除带特殊机制的 BOSS
    （否则面板写着「一拳超人」，打起来却只是一只普通血牛）。
    """
    tiers = [t for t in sorted(BOSS_TIER_CFG) if min_tier <= t <= max_tier]
    if not tiers:
        tiers = [2]
    weights = [BOSS_TIER_WEIGHT[t] for t in tiers]
    tier = rnd.choices(tiers, weights=weights, k=1)[0]
    names = BOSS_BY_TIER[tier]
    if not allow_special:
        safe = [n for n in names if not boss_is_special(n)]
        if safe:
            names = safe
    return pick_boss_in_tier(rnd, tier, names)


def _world_affix(rnd, name, chance, allow_heavy=True):
    """每日 / 召唤 BOSS 的词条：1~6 阶可带适配词条（不会出现 7/8 阶）

    allow_heavy=False 时排除「血量暴涨」类词条（召唤 BOSS 出手次数有限，
    血量翻 7~10 倍基本打不死）。
    """
    if rnd.random() >= chance:
        return None, None
    try:
        from plugins.dungeon import DUNGEON_AFFIXES, _affix_candidates
    except Exception:
        return None, None
    def _usable(cfg):
        if not any(k in cfg for k in ("血量", "攻击", "防御")):
            return False
        return allow_heavy or float(cfg.get("血量", 1) or 1) <= 2
    fit = [a for a in (_affix_candidates(name) or [])
           if _usable(DUNGEON_AFFIXES.get(a, {}))]
    pool = fit if (fit and rnd.random() < 0.75) else [
        a for a, c in DUNGEON_AFFIXES.items() if _usable(c)]
    if not pool:
        return None, None
    affix = rnd.choice(pool)
    return affix, DUNGEON_AFFIXES.get(affix, {})


def _apply_world_affix(boss, affix, cfg):
    """把词条数值套到 BOSS 身上（世界 BOSS 只走血量/防御/攻击倍率）"""
    if not affix or boss.get("_词条已应用"):
        # 已应用过就不能再乘一遍（重复调用会让血量指数膨胀）
        return boss
    def _amp(v):
        """词条增益加强：只放大 >1 的倍率，减益（<1）保持不变

        词条标了「不放大」的（破防型 / 血牛型）原样保留，避免 0.4 被压成 0.1、
        7 倍血被放大到 10 倍血。
        """
        try:
            v = float(v)
        except (TypeError, ValueError):
            v = 1.0
        if cfg.get("不放大") or v <= 1:
            return v
        return 1 + (v - 1) * AFFIX_BONUS_SCALE

    hp_mult = _amp(cfg.get("血量", 1))
    atk_mult = _amp(cfg.get("攻击", 1))
    def_mult = _amp(cfg.get("防御", 1))
    boss["名称"] = f"{affix}-{boss['名称']}"
    boss["词条"] = affix
    effects = []
    if hp_mult != 1:
        effects.append(f"血量 ×{hp_mult:g}")
    if atk_mult != 1:
        effects.append(f"攻击 ×{atk_mult:g}")
    if def_mult <= 0:
        effects.append("防御归零")
    elif def_mult != 1:
        effects.append(f"防御 ×{def_mult:g}")
    cut = float(cfg.get("玩家伤害降低") or 0)
    if cut:
        boss["承伤减免"] = cut
        effects.append(f"受到伤害 -{int(cut * 100)}%")
    boss["词条说明"] = "、".join(effects) or "气场更强了"
    boss["总血量"] = max(1, int(boss["总血量"] * hp_mult))
    boss["剩余"] = boss["总血量"]
    if def_mult <= 0:
        boss["防御"] = 0
        boss["_防御归零"] = True
    else:
        boss["防御"] = max(1, int(boss["防御"] * def_mult))
    if "反击伤害" in boss:
        boss["反击伤害"] = [max(1, int(x * atk_mult)) for x in boss["反击伤害"]]
    if "反击大暴击" in boss:
        boss["反击大暴击"] = [max(1, int(x * atk_mult)) for x in boss["反击大暴击"]]
    boss["_词条已应用"] = True
    return boss


def _strip_boss_affix(boss):
    """旧规则下第 1/2 只 BOSS 可能带词条：去掉词条并回滚对应倍率"""
    affix = boss.get("词条")
    if not affix:
        return boss
    try:
        from plugins.dungeon import DUNGEON_AFFIXES
        cfg = DUNGEON_AFFIXES.get(affix) or {}
    except Exception:
        cfg = {}

    def _mult(key):
        try:
            v = float(cfg.get(key, 1) or 1)
            return v if v > 0 else 1.0
        except (TypeError, ValueError):
            return 1.0

    hp_mult, atk_mult, def_mult = _mult("血量"), _mult("攻击"), _mult("防御")
    if hp_mult > 1 and boss.get("总血量"):
        boss["总血量"] = max(1, int(int(boss["总血量"]) / hp_mult))
        boss["剩余"] = min(int(boss.get("剩余") or boss["总血量"]), boss["总血量"])
    if def_mult > 1 and boss.get("防御"):
        boss["防御"] = max(1, int(int(boss["防御"]) / def_mult))
    if atk_mult > 1:
        for key in ("反击伤害", "反击大暴击"):
            if isinstance(boss.get(key), list):
                boss[key] = [max(1, int(int(x) / atk_mult)) for x in boss[key]]
    name = str(boss.get("名称") or "")
    if name.startswith(f"{affix}-"):
        boss["名称"] = name[len(affix) + 1:]
    boss.pop("词条", None)
    boss.pop("词条说明", None)
    return boss


# 特殊 BOSS 的「独特性」：以该阶参考属性为基准做乘数调整，不再硬设绝对数值。
# 每种原型只描述「相对同阶平均」的偏移，所以低阶不会打不动、高阶也不会掉队。
BOSS_ARCHETYPES = {
    "均衡": {"血量": 1.00, "攻击": 1.00, "防御": 1.00, "速度": 1.00, "反击": 1.00},
    "血包": {"血量": 2.60, "攻击": 0.70, "防御": 1.20, "速度": 0.85, "反击": 0.90},
    "狂战": {"血量": 0.70, "攻击": 2.00, "防御": 0.75, "速度": 1.10, "反击": 1.30},
    "壁垒": {"血量": 1.50, "攻击": 0.75, "防御": 3.20, "速度": 0.70, "反击": 0.90},
    "疾风": {"血量": 0.75, "攻击": 1.20, "防御": 0.70, "速度": 3.40, "反击": 1.00},
    "死士": {"血量": 0.50, "攻击": 3.00, "防御": 0.55, "速度": 1.60, "反击": 1.40},
    "反噬": {"血量": 1.50, "攻击": 1.05, "防御": 1.30, "速度": 0.90, "反击": 2.40},
    "巨兽": {"血量": 4.60, "攻击": 1.00, "防御": 1.60, "速度": 0.55, "反击": 1.00},
    "幻影": {"血量": 0.50, "攻击": 0.90, "防御": 4.00, "速度": 4.60, "反击": 0.80},
}

# 有独特性的 BOSS（约占 1~6 阶的一半，7/8 阶另有锁血/秒杀机制）
BOSS_ARCHETYPE_OF = {
    # 1 阶
    "克苏鲁之眼": "壁垒", "白骨精": "疾风", "玉兔精": "疾风", "红孩儿": "狂战",
    "蝎子精": "反噬", "金角大王": "血包", "银角大王": "血包", "铁扇公主": "疾风",
    # 2 阶
    "猪鲨": "血包", "世纪之花": "血包", "机械骷髅王": "壁垒", "僵王博士": "壁垒",
    "灵感大王": "疾风", "蜚兽": "疾风", "毕方": "狂战", "英招": "狂战",
    "黄风大圣": "疾风", "深海海王类": "巨兽", "熔岩蜥王": "狂战", "白骨精(夜行)": "疾风",
    # 3 阶
    "九头蛇许德拉": "巨兽", "冰霜巨人尤弥尔": "巨兽", "深渊领主": "壁垒",
    "饕餮凶影": "血包", "穷奇": "狂战", "灭尽龙": "狂战", "美杜莎": "反噬",
    "阿努比斯": "反噬", "利维坦": "巨兽", "贝希摩斯": "巨兽", "蜈蚣长老": "疾风",
    # 4 阶
    "牛魔王": "血包", "梅路艾姆": "壁垒", "无限": "幻影", "哪吒三太子": "狂战",
    "无惨": "反噬", "基里连科(暴怒)": "狂战", "基里连科": "死士",
    "九尾妖狐": "疾风", "巴哈姆特": "巨兽", "赤犬元帅": "狂战", "萨博": "疾风",
    "吉良吉影": "反噬", "炭治郎(觉醒)": "狂战", "鎏金圣龙": "壁垒",
    # 5 阶
    "宇智波斑": "死士", "百兽凯多": "巨兽", "漂泊六道佩恩": "疾风", "巫妖王": "反噬",
    "齐天大圣(残影)": "狂战", "六耳猕猴(真身)": "疾风", "金翅大鹏雕": "疾风",
    "九灵元圣": "巨兽", "烛九阴": "血包", "相柳": "反噬", "共工残念": "狂战",
    "蚩尤战魂": "狂战", "刑天残躯": "狂战", "二郎显圣真君": "死士",
    "奥丁": "壁垒", "宙斯": "死士", "波塞冬": "血包",
    # 6 阶
    "波罗斯": "死士", "饿狼(星空)": "狂战", "月亮领主": "壁垒", "魔人布欧": "血包",
}


def boss_archetype(name):
    """该 BOSS 的独特性原型（没有则返回 None，表示按同阶平均）"""
    return BOSS_ARCHETYPE_OF.get(boss_base_name(str(name or "")))



def boss_stat_mask(name, tier):
    """需要显示为 ??? 的属性集合：8 阶全 ???；7 阶除克隆体外全 ???；克隆体仅攻击 ???"""
    base = boss_base_name(str(name or ""))
    try:
        tier = int(tier or 0)
    except (TypeError, ValueError):
        tier = 0
    if tier >= 8:
        return {"血量", "攻击", "防御", "速度"}
    if tier == 7:
        if base == "瑞克·桑切斯(克隆体)":
            return {"攻击"}
        return {"血量", "攻击", "防御", "速度"}
    return set()


def _apply_boss_archetype(boss):
    """按「同阶参考属性 × 原型乘数」调整属性，保留原型差异但不脱离该阶量级。

    血量/防御/攻击/速度/反击全部用乘数，不写死绝对值 —— 这样同一只 BOSS
    在低阶只是「更肉/更快一点」，到了高阶也不会突然变成打不动的数值墙。
    """
    arch = boss_archetype(boss.get("名称"))
    if not arch:
        return boss
    if boss.get("原型"):
        # 已经套过乘数：get_boss() 每次都会走 stat_floor，重复乘会把血量/防御
        # 指数放大（曾经出现过 1e13 血量的铁壁 BOSS）
        return boss
    m = BOSS_ARCHETYPES.get(arch) or BOSS_ARCHETYPES["均衡"]

    hp = max(1, int(boss.get("总血量") or 1))
    left = int(boss.get("剩余") or 0)
    new_hp = max(30, int(hp * m["血量"]))
    boss["总血量"] = new_hp
    boss["剩余"] = new_hp if left >= hp else max(1, int(left * m["血量"]))

    if boss.get("攻击力"):
        boss["攻击力"] = max(1, int(int(boss["攻击力"]) * m["攻击"]))
    for key in ("反击伤害", "反击大暴击"):
        pair = boss.get(key)
        if isinstance(pair, list) and len(pair) >= 2:
            lo = max(1, int(pair[0] * m["反击"]))
            hi = max(lo, int(pair[-1] * m["反击"]))
            boss[key] = [lo, hi]
    if boss.get("防御"):
        boss["防御"] = max(1, int(int(boss["防御"]) * m["防御"]))
    if boss.get("速度"):
        boss["速度"] = max(1, int(int(boss["速度"]) * m["速度"]))
    boss["原型"] = arch
    return boss


def _apply_boss_stat_floor(boss):
    """BOSS 攻击力 ≥ 总血量 20%，防御 3%~20% 血量（常规 10% 左右）

    复合五行 BOSS（如「火+木」）额外获得 12% 血量，作为「更易被克制」的补偿。
    """
    if len(_split_elems(boss.get("五行"))) > 1 and not boss.get("_双五行加成"):
        # 只在首次施加一次，否则每次 get_boss 都会再乘 1.12（同样是指数膨胀来源）
        old_hp = max(1, int(boss.get("总血量") or 0))
        new_hp = int(old_hp * BOSS_DUAL_HP_MULT)
        boss["总血量"] = new_hp
        boss["_双五行加成"] = True
        if int(boss.get("剩余") or 0) >= old_hp:
            boss["剩余"] = new_hp
    hp = max(1, int(boss.get("总血量") or 0))
    atk_floor = max(1, (hp + 4) // 5)
    def_floor = max(1, int(hp * 0.03 + 0.5))
    counter = boss.get("反击伤害") or [0, 0]
    try:
        c_low, c_high = int(counter[0]), int(counter[-1])
    except (TypeError, ValueError):
        c_low = c_high = 0
    atk = max(int(boss.get("攻击力") or 0), c_high, atk_floor)
    boss["攻击力"] = atk
    if c_high < atk:
        ratio = (atk / c_high) if c_high > 0 else 1.0
        c_low = max(1, int(c_low * ratio))
        c_high = atk
    boss["反击伤害"] = [min(c_low, c_high), c_high]
    big = boss.get("反击大暴击") or [0, 0]
    try:
        b_low, b_high = int(big[0]), int(big[-1])
    except (TypeError, ValueError):
        b_low = b_high = 0
    boss["反击大暴击"] = [max(b_low, int(atk * 1.5)), max(b_high, int(atk * 2.0))]
    boss["防御"] = max(int(boss.get("防御") or 0), def_floor)
    _apply_boss_archetype(boss)
    # 防御按最终血量收敛：常规 10% 左右，硬上限 20%（原型/词条乘数不得突破）
    hp = max(1, int(boss.get("总血量") or 0))
    def_cap = max(1, int(hp * BOSS_DEF_RATIO_CAP))
    boss["防御"] = min(max(int(boss.get("防御") or 0), def_floor), def_cap)
    # 词条「防御归零」：不能被上面的防御保底又抬回来
    if boss.get("_防御归零"):
        boss["防御"] = 0
    return boss


BOSS_HP_PER_AVG_POWER = 5       # 召唤/事件 BOSS 仍按平均战力放大
BOSS_HP_MIN = 5000              # 每日第 1 只 BOSS 的固定血量保底（与人数/战力无关）
BOSS_DAILY_ATTACKS = 5
BOSS_VIP_EXTRA = 2                      # VIP 每天额外出手
BOSS_SVIP_EXTRA = 4                     # SVIP 每天额外出手
BOSS_EXTRA_MAX = 5                      # 兼容旧字段（不再作为购买上限）
BOSS_EXTRA_PRICES = (100, 200, 400, 600, 1000)  # 旧版单次价格（保留兼容）
BOSS_EXTRA_BATCH = 5                    # 一次购买固定 +5 次出手
BOSS_EXTRA_BASE = 100                   # 第一组价格，之后每组翻倍


def extra_price(purchases: int) -> int:
    """计算下一组额外出手的售价（每买一组翻倍）。

    Args:
        purchases: 已经买过的组数。

    Returns:
        这一组需要的金币。
    """
    return BOSS_EXTRA_BASE * (2 ** max(0, purchases))
BOSS_COUNTER_CHANCE = 0.45      # 被打反击的概率
BOSS_BIG_CRIT_CHANCE = 0.12     # 反击里大暴击的概率
BOSS_TAIL_REWARD = {"金币": 500}
BOSS_FIRST_HIT_REWARD = {"钻石": 1}
BOSS_TAIL_TOKEN = 2              # 尾刀额外灵宠令（不随阶数放大）
BOSS_FIRST_HIT_TOKEN = 1         # 首刀额外灵宠令（不随阶数放大）
BOSS_JOIN_COIN = 100
BOSS_JOIN_EXP = 50
BOSS_STONE_DROP = 0.08          # 每次攻击掉 1 下品灵石的概率

# ============ 召唤 BOSS ============
SUMMON_LINGSHI_COST = 5         # 召唤消耗：5 中品灵石
SUMMON_DIAMOND_COST = 5         # 召唤消耗：5 钻石
SUMMON_OFFERING_COST = 1        # 召唤消耗：1 份供品（种地「制作」产物，5 份作物换 1 份）
SUMMON_HP_MIN = 3000            # 召唤 BOSS 血量硬保底
SUMMON_COUNTER = 0.90           # 召唤 BOSS 反击率 90%
SUMMON_ATK_MULT = 2.0           # 召唤 BOSS 反击伤害放大
SUMMON_REFUND_LINGSHI = 3       # 击杀后返还召唤者：中品灵石（成本 5 的 60%）
SUMMON_REFUND_DIAMOND = 3       # 击杀后返还召唤者：钻石（成本 5 的 60%）


def _rank_diamond(i):
    """排名钻石：前 5 名 8/7/6/5/4 递减，第 6 名起给 1 钻参与奖"""
    return (8 - i) if i < 5 else 1


# 特殊 BOSS（世界事件 / 召唤 BOSS）统一奖励表：铜币经验固定，前 5 名给灵石/宝箱/灵宠令
SPECIAL_COIN = 200
SPECIAL_EXP = 30
SPECIAL_STONE = (8, 6, 4, 2, 1)
SPECIAL_CHEST = (1, 1, 1, 0, 0)
SPECIAL_TOKEN = (2, 1, 1, 0, 0)


def _special_rewards(i):
    """世界事件 / 召唤 BOSS 的排名奖励（第 i 名，0 起）"""
    rw = {"铜币": SPECIAL_COIN, "经验": SPECIAL_EXP, "钻石": 1}
    if i < len(SPECIAL_STONE):
        rw["下品灵石"] = SPECIAL_STONE[i]
        if SPECIAL_CHEST[i]:
            rw["宝箱"] = SPECIAL_CHEST[i]
        if SPECIAL_TOKEN[i]:
            rw["灵宠令"] = SPECIAL_TOKEN[i]
    return rw


# 连锁结算话术
BOSS_CHAIN_SPAWN_TEXTS = [
    "当你们击杀完【{old}】时，另一只【{new}】看见了你们，怒吼着冲了过来！",
    "【{old}】倒下的轰鸣还未散去，远处传来更可怕的咆哮——【{new}】被惊动了！",
    "血腥味引来了更强大的存在：【{new}】循着战斗的气息逼近！",
    "【{old}】咽气前发出最后的哀嚎，荒野深处，【{new}】睁开了眼睛……",
    "你们还没来得及庆祝，大地震裂，【{new}】破土而出！",
    "天空骤然暗了下来，【{new}】的阴影笼罩了战场——它为【{old}】复仇而来！",
    "你们刚摆好庆功的姿势，【{new}】就来了——今天这班是加定了。",
    "【{old}】的遗言还没凉透，【{new}】已经接过了接力棒，还顺便加了个倍。",
]
BOSS_CHAIN_END_TEXTS = [
    "你们杀完【{old}】后看向周围，空空荡荡，什么也没有……今日的狩猎到此结束。",
    "【{old}】倒下了。四野寂静，再没有巨兽敢靠近这片土地。",
    "烟尘散去，你们等了许久——没有新的 BOSS 出现，今天可以收工了。",
    "【{old}】的尸骸旁，风吹过空旷的荒野。余下的巨兽都选择了蛰伏。",
    "最后一刻，你们仿佛听见远方有动静——但什么也没有来。今日 BOSS 已全部清空。",
    "【{old}】倒下后，荒野安静得可疑。看来今天是真的下班了。",
    "你们原地等了 3 秒，没有下一只。今日 KPI 完成，收工。",
]
BOSS_REFLECT_CAP = 0.5          # 反伤上限 50%
# 连环 BOSS：击杀结算时 75% 概率刷出下一只（提高连打体验）
BOSS_CHAIN_CHANCE = 0.75        # 每次结算刷下一只的概率
BOSS_CHAIN_MULT = 2.0           # 血量/反击伤害至少 ×2
BOSS_CHAIN_COUNTER_STEP = 0.10  # 每只反击率 +10%
BOSS_CHAIN_COUNTER_CAP = 0.90   # 反击率上限

# ============ 全局强度调整 ============
BOSS_STAT_BOOST = 1.7           # 反击伤害 / 速度加成（血量已回调，不再乘）
BOSS_STAT_BOOST_TIER1 = 1.5     # 1 阶只 +50%
EVENT_STAT_BOOST = 1.15         # 世界事件的反击 / 速度加成（血量已回调）
AFFIX_BONUS_SCALE = 1.5         # 词条增益倍率加强（只放大 >1 的部分）


def boss_stat_boost(tier):
    """按阶数取基础属性加成系数（1 阶 ×1.5，其余 ×1.7）"""
    try:
        t = int(tier)
    except (TypeError, ValueError):
        t = 1
    return BOSS_STAT_BOOST_TIER1 if t <= 1 else BOSS_STAT_BOOST
BOSS_DUAL_HP_MULT = 1.12        # 复合五行 BOSS 的血量补偿（更容易被克制，所以更肉）
# BOSS 防御：收敛到 45~110，避免同阶两只防御差 5 倍
BOSS_DEF_ROLLS = ((0.50, 45, 65), (0.80, 65, 90), (1.00, 90, 110))
BOSS_HP_SANE_CAP = 20_000_000  # 血量超过这个数说明存档被重复乘数撑爆了，重建当天 BOSS


def _roll_boss_defense(rnd):
    roll = rnd.random()
    for edge, low, high in BOSS_DEF_ROLLS:
        if roll < edge:
            return rnd.randint(low, high)
    return rnd.randint(120, 150)


def _weekly_avg_power(group_key):
    """本周一至今至少签到过 1 次的玩家的平均战力；无人签到返回 0"""
    week_start = week_start_str()
    powers = []
    for u in user_data.get(group_key, {}).values():
        sign_day = u.get("签到时间") or ""
        if sign_day and sign_day >= week_start:
            try:
                p = int(weapon_power(u))
                if p > 0:
                    powers.append(p)
            except Exception:
                continue
    if not powers:
        return 0
    return sum(powers) // len(powers)


# BOSS 防御按血量比例生成：常规 10% 左右，硬上限 20%
BOSS_DEF_RATIO = 0.10
BOSS_DEF_RATIO_CAP = 0.20
BOSS_DEF_RATIO_MIN = 0.03
BOSS_STAT_VERSION = 2   # 2：血量回调到加强前、防御按血量比例


def _boss_defense_from_hp(hp, rnd, center=BOSS_DEF_RATIO):
    """按血量比例生成防御：以 center 为中心 ±20% 浮动，常规约 10%，封顶 20%"""
    ratio = center * rnd.uniform(0.8, 1.2)
    ratio = max(BOSS_DEF_RATIO_MIN, min(BOSS_DEF_RATIO_CAP, ratio))
    return max(1, int(int(hp) * ratio))


def _migrate_boss_stats(boss, rnd):
    """把上一版（血量 ×1.5/×1.7）的 BOSS 血量回调，并按血量比例重算防御。

    只执行一次（迁移后写入「数值版本」）；剩余血量按原进度等比缩放。
    """
    if not isinstance(boss, dict) or boss.get("数值版本") == BOSS_STAT_VERSION:
        return boss
    hp = max(1, int(boss.get("总血量") or 0))
    left = int(boss.get("剩余") if boss.get("剩余") is not None else hp)
    factor = EVENT_STAT_BOOST if boss.get("开始") else boss_stat_boost(
        int(boss.get("等级") or 1))
    new_hp = max(1, int(hp / factor))
    ratio = min(1.0, max(0.0, left / hp))
    boss["总血量"] = new_hp
    boss["剩余"] = max(0, min(new_hp, int(new_hp * ratio)))
    boss["防御"] = _boss_defense_from_hp(new_hp, rnd)
    boss["数值版本"] = BOSS_STAT_VERSION
    return boss


def _roll_boss_speed(tier, rnd):
    """按阶数生成 BOSS 速度：基础范围 + 0~10 随机加成"""
    cfg = boss_tier_cfg(tier)
    base = cfg.get("速度基础", (5, 15))
    low, high = int(base[0]), int(base[1])
    return rnd.randint(low, high) + rnd.randint(0, 10)


def _new_boss(group_key, rnd):
    """当天第 1 只 BOSS：固定 1 阶、固定 5000 血保底、不带任何词条

    不再参考签到人数、活跃人数或玩家战力，避免「一天比一天肉」。
    """
    tier = 1
    names = [n for n in BOSS_BY_TIER.get(tier, []) if not boss_is_special(n)]
    if not names:
        names = BOSS_BY_TIER.get(tier) or [BOSS_BY_TIER[2][0]]
    name = pick_boss_in_tier(rnd, tier, names)
    cfg = boss_tier_cfg(tier)
    b = boss_stat_boost(tier)
    hp = max(int(BOSS_HP_MIN), int(cfg["血量保底"])) + rnd.randint(10, 200)
    low, high = int(5 * cfg["反击倍率"] * b), int(15 * cfg["反击倍率"] * b)
    big_low, big_high = int(25 * cfg["反击倍率"] * b), int(45 * cfg["反击倍率"] * b)
    boss = {
        "日期": today_str(),
        "序号": 1,
        "名称": name,
        "等级": tier,
        "五行": boss_fixed_elem(name) or rand_element(rnd),
        "总血量": hp,
        "防御": _boss_defense_from_hp(hp, rnd),
        "速度": int(_roll_boss_speed(tier, rnd) * b),
        "反击率": cfg["反击率"],
        "反击伤害": [low, high],
        "反击大暴击": [big_low, big_high],
        "剩余": hp,
        "出手": {},
        "伤害": {},
        "击杀": False,
        "已结算": False,
        "尾刀": "",
        "hitter": "",
        "数值版本": BOSS_STAT_VERSION,
    }
    affix, affix_cfg = None, None
    return _apply_boss_stat_floor(_apply_world_affix(boss, affix, affix_cfg))


def _cap_boss_attack(boss, cap_ratio=0.40):
    """BOSS 攻击封顶：攻击力不超过总血量的 40%

    原型乘数在每次连环都会再乘一遍，反击伤害曾被滚成「攻击 > 血量」的怪物，
    一两层就能秒人；这里把它锁回合理区间。
    """
    hp = max(1, int(boss.get("总血量") or 0))
    cap = max(1, int(hp * cap_ratio))
    atk = int(boss.get("攻击力") or 0)
    if atk <= cap:
        return boss
    ratio = cap / atk
    boss["攻击力"] = cap
    for key in ("反击伤害", "反击大暴击"):
        pair = boss.get(key)
        if isinstance(pair, list) and len(pair) >= 2:
            lo = max(1, int(pair[0] * ratio))
            hi = max(lo, int(pair[-1] * ratio))
            boss[key] = [lo, hi]
    return boss


def _spawn_next_boss(group_key, prev):
    """连环 BOSS：血量/反击伤害至少 ×2，反击率 +10%（上限 90%），全员出手重置

    防御按血量比例重算（常规 10% 左右、上限 20%）；层级不低于上一只，
    避免出现「上一只六耳猕猴分身，下一只却是白骨精」的掉档。
    """
    seq = int(prev.get("序号", 1)) + 1
    rnd = random.Random(f"boss-{group_key}-{today_str()}-{seq}")
    prev_tier = int(prev.get("等级") or boss_tier(prev.get("名称")))
    name = pick_boss_name(rnd, prev_tier, min(prev_tier + 1, 6))
    tier = boss_tier(name)
    cfg = boss_tier_cfg(tier)
    b = boss_stat_boost(tier)
    hp = max(int(prev["总血量"] * BOSS_CHAIN_MULT), int(cfg["血量保底"])) + rnd.randint(10, 200)
    counter = max(cfg["反击率"],
                  min(BOSS_CHAIN_COUNTER_CAP,
                      float(prev.get("反击率", BOSS_COUNTER_CHANCE)) + BOSS_CHAIN_COUNTER_STEP))
    low, high = prev.get("反击伤害", [5, 15])
    big_low, big_high = prev.get("反击大暴击", [25, 45])
    base_low, base_high = int(5 * cfg["反击倍率"] * b), int(15 * cfg["反击倍率"] * b)
    base_big_low, base_big_high = int(25 * cfg["反击倍率"] * b), int(45 * cfg["反击倍率"] * b)
    boss = {
        "日期": today_str(),
        "序号": seq,
        "名称": name,
        "等级": tier,
        "五行": boss_fixed_elem(name) or rand_element(rnd),
        "总血量": hp,
        "防御": _boss_defense_from_hp(
            hp, rnd, center=min(0.18, BOSS_DEF_RATIO + 0.01 * (seq - 2))),
        "速度": max(int(_roll_boss_speed(tier, rnd) * b),
                   int(prev.get("速度", 0) * 1.0)),   # 连环 BOSS 速度不低于上一只
        "反击率": counter,
        "反击伤害": [max(int(low * BOSS_CHAIN_MULT), base_low),
                 max(int(high * BOSS_CHAIN_MULT), base_high)],
        "反击大暴击": [max(int(big_low * BOSS_CHAIN_MULT), base_big_low),
                  max(int(big_high * BOSS_CHAIN_MULT), base_big_high)],
        "剩余": hp,
        "出手": {},
        "伤害": {},
        "击杀": False,
        "已结算": False,
        "尾刀": "",
        "hitter": "",
        "数值版本": BOSS_STAT_VERSION,
    }
    affix, affix_cfg = None, None
    if seq >= 3:
        affix, affix_cfg = _world_affix(rnd, name, 0.55)
    boss = _apply_boss_stat_floor(_apply_world_affix(boss, affix, affix_cfg))
    # 连环本身已经 ×2，原型乘数不能再叠一遍，否则两三层就滚成天文数字
    hp_cap = max(int(cfg["血量保底"]),
                 int(int(prev.get("总血量") or 0) * BOSS_CHAIN_MULT * 1.6))
    if boss["总血量"] > hp_cap:
        boss["总血量"] = hp_cap
        boss["剩余"] = min(int(boss.get("剩余") or hp_cap), hp_cap)
    # 血量上限收紧后重新收敛防御，避免防御/血量比例突破 20%
    def_cap = max(1, int(boss["总血量"] * BOSS_DEF_RATIO_CAP))
    if boss["防御"] > def_cap:
        boss["防御"] = def_cap
    return _cap_boss_attack(boss)


def _refund_uncalled_summon(group_key, boss):
    """跨天时，若昨天的召唤 BOSS 没被打死，把召唤成本退给召唤者"""
    if not isinstance(boss, dict) or not boss.get("召唤") or boss.get("击杀"):
        return
    who = str(boss.get("召唤者") or "")
    if not who:
        return
    init_user(group_key, who)
    u = user_data[group_key][who]
    if boss.get("召唤方式") == "钻石":
        u["钻石"] = int(u.get("钻石", 0) or 0) + SUMMON_DIAMOND_COST
        what = f"钻石 ×{SUMMON_DIAMOND_COST}"
    elif boss.get("召唤方式") == "供品":
        u["供品"] = int(u.get("供品", 0) or 0) + SUMMON_OFFERING_COST
        what = f"供品 ×{SUMMON_OFFERING_COST}"
    else:
        u["中品灵石"] = int(u.get("中品灵石", 0) or 0) + SUMMON_LINGSHI_COST
        what = f"中品灵石 ×{SUMMON_LINGSHI_COST}"
    save_data(user_data)
    logger.info(f"[世界BOSS] 群 {group_key} 昨日召唤 BOSS 未击杀，已退还 {who} {what}")


def get_boss(group_key):
    """取当天 BOSS，跨天自动刷新；支持连环 BOSS（击杀后 75% 刷下一只）"""
    cfg = group_config[group_key]
    today = today_str()
    boss = cfg.get("boss")
    if not isinstance(boss, dict) or boss.get("日期") != today:
        _refund_uncalled_summon(group_key, boss)
        rnd = random.Random(f"boss-{group_key}-{today}")
        boss = _new_boss(group_key, rnd)
        cfg["boss"] = boss
        save_group(group_config)
    # 兼容旧 boss 结构
    boss.setdefault("已结算", False)
    boss.setdefault("序号", 1)
    boss.setdefault("等级", boss_tier(boss.get("名称")))
    # 旧存档迁移：之前召唤 BOSS 的序号是字符串 "召唤"，改成整数 -1
    if isinstance(boss.get("序号"), str):
        if boss["序号"] == "召唤":
            boss["序号"] = -1
            boss.setdefault("召唤", True)
            save_group(group_config)
        else:
            try:
                boss["序号"] = int(boss["序号"])
            except ValueError:
                boss["序号"] = 1
                save_group(group_config)
    # 修复历史 bug：原型乘数被重复施加，血量会被指数放大到 1e13 这种量级
    if int(boss.get("总血量") or 0) > BOSS_HP_SANE_CAP:
        logger.warning(f"[世界BOSS] 群 {group_key} 血量异常（{boss.get('总血量')}），重建当天 BOSS")
        boss = _new_boss(group_key, random.Random(f"boss-{group_key}-{today}"))
        cfg["boss"] = boss
        save_group(group_config)
    boss.setdefault("反击率", BOSS_COUNTER_CHANCE)
    boss.setdefault("反击伤害", [5, 15])
    boss.setdefault("反击大暴击", [25, 45])
    # 数值版本迁移：旧版血量（×1.5/×1.7）回调 + 防御按血量比例重算
    if boss.get("数值版本") != BOSS_STAT_VERSION:
        _migrate_boss_stats(boss, random.Random(f"mig-{group_key}-{today}"))
        save_group(group_config)
    # 旧存档迁移：补速度字段
    if "速度" not in boss:
        tier = int(boss.get("等级") or boss_tier(boss.get("名称")) or 1)
        boss["速度"] = _roll_boss_speed(
            tier, random.Random(f"boss-speed-{group_key}-{today}-{tier}"))
        save_group(group_config)
    if "防御" not in boss:
        boss["防御"] = _roll_boss_defense(
            random.Random(f"boss-def-{group_key}-{today}"))
        save_group(group_config)
    if "五行" not in boss:
        # 旧存档升级：补一个五行，用当天日期当种子保持稳定
        boss["五行"] = rand_element(random.Random(f"boss-elem-{group_key}-{today}"))
        save_group(group_config)
    # 修正历史随机出来的违和五行（如树人被刷成水系）
    fixed_elem = boss_fixed_elem(boss.get("名称"))
    if fixed_elem and boss.get("五行") != fixed_elem:
        boss["五行"] = fixed_elem
        save_group(group_config)
    # 新规则迁移：第 1 只固定 1 阶且无词条，第 2 只无词条
    seq = int(boss.get("序号") or 1)
    untouched = int(boss.get("剩余", 0) or 0) >= int(boss.get("总血量", 0) or 0)
    if seq == 1:
        if untouched and (int(boss.get("等级") or 0) != 1 or boss.get("词条")):
            boss = _new_boss(group_key, random.Random(f"boss-{group_key}-{today}"))
            cfg["boss"] = boss
            save_group(group_config)
        elif boss.get("词条"):
            boss = _apply_boss_stat_floor(_strip_boss_affix(boss))
            cfg["boss"] = boss
            save_group(group_config)
    elif seq == 2 and boss.get("词条"):
        boss = _apply_boss_stat_floor(_strip_boss_affix(boss))
        cfg["boss"] = boss
        save_group(group_config)
    return _apply_boss_stat_floor(boss)


def _boss_rank(boss):
    return sorted(boss.get("伤害", {}).items(), key=lambda kv: kv[1], reverse=True)


def _daily_total_rank(group_key):
    """今日总伤害榜：跨所有 BOSS（含已击杀）累计，按 user['今日BOSS伤害'] 排名

    跨天处理：遍历所有用户先 ensure_daily_reset，没人打 BOSS 时查询本身也能触发清零。
    """
    rows = []
    group = user_data.get(group_key, {})
    for qq, u in group.items():
        if not isinstance(u, dict):
            continue
        ensure_daily_reset(u)   # 查询即触发跨天清零，保证榜单日期正确
        dmg = int(u.get("今日BOSS伤害", 0) or 0)
        if dmg > 0:
            rows.append((qq, dmg))
    return sorted(rows, key=lambda kv: kv[1], reverse=True)


def _nick_of(group_key, qq):
    try:
        user = user_data[group_key][str(qq)]
    except KeyError:
        return str(qq)
    from plugins.achievements import titled_name
    return titled_name(group_key, qq, user.get("昵称") or str(qq))


def _get_luck(user):
    """读取玩家今日运气值；没看运势或跨天则为 0（好运增益 +10）"""
    if user.get("今日运势日期") != today_str():
        return luck_bonus(user)
    fortune = user.get("今日运势")
    if not isinstance(fortune, dict):
        return luck_bonus(user)
    try:
        return int(fortune.get("运气值", 0)) + luck_bonus(user)
    except (TypeError, ValueError):
        return luck_bonus(user)


def _vip_attack_bonus(user):
    """VIP / SVIP 每日额外出手次数"""
    if user.get("SVIP") == "永久":
        return BOSS_SVIP_EXTRA
    if user.get("VIP") == "永久":
        return BOSS_VIP_EXTRA
    return 0


def attack_limit(user):
    """今日可用出手次数 = 基础 5 次 + VIP/SVIP 加成 + 额外购买"""
    return (BOSS_DAILY_ATTACKS + _vip_attack_bonus(user)
            + int(user.get("今日额外出手", 0) or 0))


@zc_command("世界boss", "世界BOSS", "查看boss", "boss")
async def boss_info(ctx):
    group_key = str(ctx.group_id)
    boss = get_boss(group_key)

    seq = int(boss.get("序号", 1))
    is_summon = bool(boss.get("召唤"))
    if is_summon:
        if boss["击杀"]:
            status = "已击败🎉 召唤仪式完成"
        else:
            status = "存活（召唤 BOSS）"
        seq_title = "👹 召唤 BOSS"
    else:
        if boss["击杀"]:
            status = f"已击败🎉 今日共清空 {seq} 只"
        else:
            status = f"存活（已击败 {seq - 1} 只）"
        seq_title = f"第 {seq} 只"
    tier = int(boss.get("等级") or boss_tier(boss.get("名称")))
    tier_str = f"【{tier}阶·{BOSS_TIER_LABEL.get(tier, '未知')}】"
    boss_elem = boss.get("五行", "普通")
    boss_elem_str = f"【{element_label(boss_elem)}属性】" if boss_elem != "普通" else ""
    # 今日总伤害榜（跨所有 BOSS 累计，含已击杀的）
    total_ranks = _daily_total_rank(group_key)
    total_text = ""
    for i, (qq, dmg) in enumerate(total_ranks[:5], 1):
        total_text += f"{i}. {_nick_of(group_key, qq)}：{dmg}\n"
    if not total_text:
        total_text = "今天还没有人出手\n"
    segs = [{"type": "text", "data": {"text": (
                qq_t("世界巨怪") + "\n"
                f"📅 {boss['日期']}\n{seq_title}\n{tier_str}{boss['名称']} {boss_elem_str}（{status}）\n"
                f"❤️ 血量：{boss['剩余']}/{boss['总血量']}\n"
                f"⚔️ 攻击：{boss.get('攻击力', max(boss.get('反击伤害') or [0]))}"
                f"｜🛡️ 防御：{boss.get('防御', 0)}"
                f"｜💨 速度：{boss.get('速度', 0)}"
                f"｜💢 反击率：{int(float(boss.get('反击率', BOSS_COUNTER_CHANCE)) * 100)}%"
                + (f"\n🧬 词条：{boss['词条']}"
                   + (f"（{boss['词条说明']}）" if boss.get("词条说明") else "")
                   if boss.get("词条") else "")
                + f"\n\n🏆 今日总伤害榜：\n{total_text}")}}]
    img = await _boss_image_seg(boss)
    if img:
        segs.append(img)
    # 今日 BOSS 全清后，提示召唤入口
    summon_tip = ""
    if boss.get("击杀"):
        _cfg = group_config.setdefault(group_key, {})
        if _cfg.get("今日召唤日期") != today_str():
            summon_tip = (f"\n👹 今日 BOSS 已全清：发【召唤BOSS】可花 中品灵石×{SUMMON_LINGSHI_COST}"
                          f" 或 钻石×{SUMMON_DIAMOND_COST} 召唤强化 BOSS\n")
    segs.append({"type": "text", "data": {"text": (
                qq_f()
                + "💡 发【攻击boss】出手\n"
                + "💡 击杀按伤害排名发奖\n"
                + summon_tip)}})
    return segs


@zc_command("攻击boss", "攻击BOSS", "打boss", "打BOSS")
async def boss_attack(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    # 自动识别当前目标：优先打进行中的世界事件，否则打日常 BOSS
    ev = _event_state(group_key)
    is_event = _event_active(ev)
    if is_event:
        target = ev
        limit = EVENT_ATTACKS
        used = int(ev.get("出手", {}).get(user_key, 0) or 0)
    else:
        target = get_boss(group_key)
        used = target.get("出手", {}).get(user_key, 0)
        limit = attack_limit(user)
        if target.get("击杀"):
            if target.get("召唤"):
                tip = "\n召唤 BOSS 已击败，明天 0 点刷新"
            else:
                tip = f"\n今日 {int(target.get('序号', 1))} 只 BOSS 已全部清空，明天 0 点刷新"
                _cfg = group_config.setdefault(group_key, {})
                if _cfg.get("今日召唤日期") != today_str():
                    tip += (f"\n\n👹 还想继续？发【召唤BOSS】可花 中品灵石×{SUMMON_LINGSHI_COST}"
                            f" 或 钻石×{SUMMON_DIAMOND_COST} 召唤一只强化 BOSS")
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": tip}}]

    if is_dead_today(user):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n💀 你今天已经阵亡了，不能再打 BOSS 或 PVP\n"
                    f"💡 发【复活】花 {revive_cost(user)} 钻石立刻满血复活（每次翻倍）\n"
                    "也可以让有还魂丹的人【复活@你】，或等明天 0 点自动复活")}}]
    if hp_now(user) <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n🩸 你当前血量为 0/{hp_max(user)}，状态虚弱无法出手\n"
                    "先去找回回血方式，或等明天 0 点自动恢复")}}]
    if used >= limit:
        if is_event:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n本场【{target.get('名称', '世界事件')}】你已出手 {limit} 次"
                        "\n等下一场或换个目标")}}]
        extra = int(user.get("今日额外出手", 0) or 0)
        groups = int(user.get("今日额外出手组", 0) or 0)
        tip = (f"💡 发【购买出手】一次 +{BOSS_EXTRA_BATCH} 次"
               f"（第 {groups + 1} 组 {extra_price(groups):,} 金币，每组翻倍，无上限）"
               f"　当前已额外 {extra} 次")
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n今天已经出手 {limit} 次了\n{tip}\n或明天再来")}}]
    if is_event and int(target.get("剩余", 0) or 0) <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n这场事件已经被结算了，发【世界事件】查看新状态"}}]

    s = equip_stats(user)
    eff = equip_effects(user)
    # —— 灵宠 PVE 加成（不写入 equip_stats，PVP 不吃）——
    from plugins.pet import pet_pve_bonus
    from plugins.pet_data import ACTIVE_TRIGGER_RATE
    pet_b = pet_pve_bonus(user)
    ps = pet_b["stats"]
    for _k in ("攻击", "防御", "生命", "暴击", "暴伤", "速度", "穿透"):
        s[_k] += int(ps.get(_k, 0))
    if pet_b["element_match"]:
        for _k in ("攻击", "防御", "生命", "暴击", "暴伤"):
            s[_k] = int(s[_k] * 1.05)
    pet_passive = pet_b["passive"]
    pet_active = pet_b["active"]
    pet_revived = bool(user.get("_boss_pet_revived"))
    # 反伤上限钳制到 50%
    if eff["反伤"] > BOSS_REFLECT_CAP:
        eff["反伤"] = BOSS_REFLECT_CAP
    atk = s["攻击"]
    dmg = atk + random.randint(1, max(2, atk // 5))
    # 目标防御减免伤害，至少造成 1 点
    target_def = int(target.get("防御", 0))
    # —— 灵宠被动「破甲」：无视目标部分防御 ——
    if pet_passive and pet_passive[0] == "破甲":
        target_def = int(target_def * (1 - pet_passive[1]))
    if target_def > 0:
        dmg = max(1, dmg - target_def)
    # 伤害加成增益：BOSS 伤害 +20%
    if buff_active(user, "伤害加成"):
        dmg = max(1, int(dmg * 1.2))

    # 运势加成：伤害 ±luck/200（±20 时 ±10%），暴击率 ±luck/4（±20 时 ±5%）
    luck = _get_luck(user)
    if luck != 0:
        dmg = max(1, int(dmg * (1 + luck / 200)))
    crit_chance = min(CRIT_CAP, s["暴击"] + luck / 4)   # 暴击率上限 50%
    crit = random.random() * 100 < crit_chance
    if crit:
        dmg = int(dmg * weapon_crit_mult(s["暴伤"]))      # 暴伤 100% = 2 倍，300% 以上减半

    # ---- 五行克制：克制 ×1.3，被克 ×0.7（玩家精通会让克制更强 / 被克更弱）----
    player_elem = user.get("五行属性", "") or ""
    target_elem = target.get("五行", "普通")
    elem_mult = element_mult(player_elem, target_elem, s.get("五行精通", 0.0))
    if elem_mult != 1.0:
        dmg = max(1, int(dmg * elem_mult))
        elem_tip = (f"（克制伤害 ×{elem_mult:g}）" if elem_mult > 1
                    else f"（被克 ×{elem_mult:g}）")
    else:
        elem_tip = ""

    # ---- 饰品「破军符」：造成伤害提升 ----
    if eff["增伤"] > 0:
        dmg = max(1, int(dmg * (1 + eff["增伤"])))

    # ---- 词条「卸甲 / 裂甲 / 无甲」：防御换来的承伤减免 ----
    boss_cut = float(target.get("承伤减免") or 0)
    if boss_cut > 0:
        dmg = max(1, int(dmg * (1 - boss_cut)))

    # —— 灵宠主动技能：攻击时 40% 发动 ——
    fx_text = ""          # 必须先初始化：未触发主动技能时也要能拼接战报
    pet_act_red = 0.0
    pet_true_dmg = 0      # 灵宠追击真伤：不参与连击分段，也不会被 BOSS 闪避吞掉
    if pet_active and random.random() < ACTIVE_TRIGGER_RATE:
        from plugins.pet_data import active_values
        a_effect, alv, a_mult, a_disp = pet_active
        choice = a_effect
        if a_effect == "混沌":
            choice = random.choice(["烈焰弹", "回春", "岩甲", "金刃", "水幕"])
        v = active_values(choice, alv, a_mult)
        tag = a_disp if a_effect != "混沌" else f"{a_disp}·{choice}"
        if choice == "烈焰弹":
            ed = max(1, int(atk * v["伤害"]))
            pet_true_dmg += ed
            fx_text += f"\n🔥 灵宠【{tag}】追加 {ed} 伤害"
        elif choice == "回春":
            hl = max(1, int(hp_max(user) * v["回血"]))
            hp_set(user, min(hp_max(user), hp_now(user) + hl))
            fx_text += f"\n🌿 灵宠【{tag}】回复 {hl} 生命"
        elif choice == "岩甲":
            pet_act_red = v["减伤"]
            fx_text += f"\n⛰️ 灵宠【{tag}】本回合减伤 {int(pet_act_red * 100)}%"
        elif choice == "金刃":
            # 破防：按目标防御追加真实伤害；本次暴击时同样吃暴伤倍率
            ed = max(1, int(int(target.get("防御", 0)) * v["破防"]))
            if crit:
                ed = max(1, int(ed * weapon_crit_mult(s["暴伤"])))
            pet_true_dmg += ed
            fx_text += (f"\n⚔️ 灵宠【{tag}】破防追击 {ed} 点真实伤害"
                        + ("（暴击加成）" if crit else ""))
        else:  # 水幕
            hl = max(1, int(hp_max(user) * v["回血"]))
            hp_set(user, min(hp_max(user), hp_now(user) + hl))
            pet_act_red = v["减伤"]
            fx_text += (f"\n💧 灵宠【{tag}】回复 {hl} 生命并减伤 "
                        f"{int(pet_act_red * 100)}%")
    # —— 灵宠被动「燃烧/中毒」：追加持续伤害（独立真伤，不进连击分段）——
    if pet_passive and pet_passive[0] in ("燃烧", "中毒"):
        dot = max(1, int(atk * pet_passive[1]))
        pet_true_dmg += dot
        fx_text += f"\n☠️ 灵宠【{pet_passive[0]}】追加 {dot} 伤害"

    # ---- 吸血：造成伤害的一部分转化为生命 ----
    if eff["吸血"] > 0 and hp_now(user) > 0:
        before = hp_now(user)
        hp_set(user, min(hp_max(user), before + max(1, int(dmg * eff["吸血"]))))
        gained = hp_now(user) - before
        if gained > 0:
            fx_text += f"\n🩸 吸血獠牙回复 {gained} 点生命"
    # —— 灵宠被动「吸血」：额外吸血 ——
    if pet_passive and pet_passive[0] == "吸血" and hp_now(user) > 0:
        before = hp_now(user)
        hp_set(user, min(hp_max(user), before + max(1, int(dmg * pet_passive[1]))))
        gained = hp_now(user) - before
        if gained > 0:
            fx_text += f"\n🩸 灵宠【吸血】回复 {gained} 点生命"

    # ---- 固定穿透：加在主伤害尾段，不被暴击/五行/增伤影响 ----
    pierce = int(s.get("穿透", 0) or 0)
    if pierce > 0:
        fx_text += f"\n🗡️ 穿透无视防御 +{pierce} 真伤"

    # ---- 速度连击：33% 概率触发多段，每段伤害递减 ----
    boss_speed = int(target.get("速度", 0) or 0)
    player_speed = int(s.get("速度", BASE_SPEED) or BASE_SPEED)
    # 速度比越高，可能的最大连击段数越多（1.5× → 2段、2.0× → 3段、以此类推，封顶 6 段）
    speed_ratio = (player_speed / max(1, boss_speed)) if boss_speed > 0 else 999
    max_segments = 1
    if speed_ratio >= 3.0:
        max_segments = 6
    elif speed_ratio >= 2.5:
        max_segments = 5
    elif speed_ratio >= 2.0:
        max_segments = 4
    elif speed_ratio >= 1.5:
        max_segments = 3
    # 每多一段都是 33% 独立概率
    segments = 1
    for _seg in range(1, max_segments):
        if random.random() < 0.33:
            segments += 1
    # 递减系数：第 2 段 60%、第 3 段 30%、后面 15%
    decimals = [1.0, 0.6, 0.3, 0.15, 0.1, 0.05]
    segment_dmgs = []
    for seg_i in range(segments):
        coef = decimals[min(seg_i, len(decimals) - 1)]
        seg_dmg = max(1, int(dmg * coef)) + pierce
        segment_dmgs.append(seg_dmg)
    total_dmg = sum(segment_dmgs) + pet_true_dmg
    # 连击提示
    if segments >= 2:
        combo_hits = "、".join(str(d) for d in segment_dmgs)
        fx_text += f"\n💨 速度 {player_speed}×{boss_speed}，连击 {segments} 段（{combo_hits}）"

    # ---- 速度闪避：BOSS 速度压制你时，有机会闪开这一击（世界 BOSS 不抢先手）----
    from plugins.speed import edges as _speed_edges

    _b_first, _b_dodge, _b_combo = _speed_edges(boss_speed, player_speed, allow_first=False)
    if _b_dodge > 0 and random.random() < _b_dodge:
        # 灵宠追击是真伤，BOSS 闪避只能躲开你本人的攻击
        total_dmg = pet_true_dmg
        fx_text += (f"\n🌫️ 【{event_label(target) if target.get('降临者') else target['名称']}】"
                    f"速度 {boss_speed} 压制你的 {player_speed}，闪开了这一击"
                    + (f"，但灵宠追击仍造成 {pet_true_dmg} 点真实伤害" if pet_true_dmg else ""))

    target["出手"][user_key] = used + 1
    target["伤害"][user_key] = target["伤害"].get(user_key, 0) + total_dmg
    if is_event:
        target["剩余"] = max(0, int(target.get("剩余", 0) or 0) - total_dmg)
    else:
        user["今日BOSS伤害"] = int(user.get("今日BOSS伤害", 0) or 0) + total_dmg
        if not target.get("hitter"):
            target["hitter"] = user_key
        target["剩余"] = max(0, target["剩余"] - total_dmg)

    # ---- 灵石掉落：每次攻击 8% 掉 1 下品灵石（修仙材料）----
    if random.random() < BOSS_STONE_DROP:
        user["下品灵石"] = int(user.get("下品灵石", 0)) + 1
        fx_text += "\n🪨 掉落下品灵石 ×1（修仙破境材料）"

    # ---- 反击：日常 BOSS 与世界事件 BOSS 都会反击 ----
    counter_text = ""
    death_text = ""
    counter_chance = float(target.get("反击率", BOSS_COUNTER_CHANCE))
    # 速度闪避率：速度比越高，BOSS 反击越容易被躲开（封顶 50%）
    # 装备闪避和速度闪避叠加后再判定
    speed_dodge_rate = max(0.0, min(0.5, (speed_ratio - 1.0) * 0.25)) if boss_speed > 0 else 0.0
    total_dodge = min(1.0, float(eff.get("闪避", 0.0) or 0.0) + speed_dodge_rate)
    boss_elem = target.get("五行", "普通")
    if target.get("剩余", 0) > 0 and random.random() < counter_chance:
        big = random.random() < BOSS_BIG_CRIT_CHANCE
        c_low, c_high = target.get("反击伤害", [5, 15])
        b_low, b_high = target.get("反击大暴击", [25, 45])
        raw = random.randint(b_low, b_high) if big else random.randint(c_low, c_high)
        taken = max(1, raw - s["防御"] // 2)
        # BOSS 侧没有五行精通，传 0.0
        counter_mult = element_mult(boss_elem, player_elem, 0.0)
        if counter_mult != 1.0:
            taken = max(1, int(taken * counter_mult))
        if eff["减伤"] > 0:
            taken = max(1, int(round(taken * (1 - eff["减伤"]))))
        pet_red = 0.0
        if pet_passive and pet_passive[0] in ("减伤", "护盾"):
            pet_red = max(pet_red, pet_passive[1])
        if pet_act_red > 0:
            pet_red = min(0.8, pet_red + pet_act_red)
        if pet_red > 0:
            taken = max(1, int(round(taken * (1 - pet_red))))
        buff_red = 0.25 if buff_active(user, "减伤护体") else 0.0
        if buff_red > 0:
            taken = max(1, int(round(taken * (1 - buff_red))))
        dodged = random.random() < total_dodge if total_dodge > 0 else False
        if dodged:
            taken = 0
        else:
            # 伤害上限：普通 BOSS 单次反击打掉的血量不超过上限的 12%（约等于「一般 10% 左右」），
            # 标记「爆发」的特殊 BOSS（末日/世界事件）不受此限制，允许超过 25%
            if not target.get("爆发"):
                _cap = max(1, int(hp_max(user) * 0.12))
                if pet_red > 0:
                    # 减伤同样压低单次承伤上限，否则高伤 BOSS 下减伤会被封顶吃掉、看起来没效果
                    _cap = max(1, int(_cap * (1 - pet_red)))
                if buff_red > 0:
                    _cap = max(1, int(_cap * (1 - buff_red)))
                taken = min(taken, _cap)
        left = max(0, hp_now(user) - taken)
        hp_set(user, left)
        boss_show = event_label(target) if target.get("降临者") else str(target["名称"])
        counter_text = (f"\n💢 {boss_show} 反击{'（大暴击！）' if big else ''}，"
                        f"你受到 {taken} 点伤害，血量 {left}/{hp_max(user)}")
        # ---- 速度连击：BOSS 比你快时，反击有机会追加一段 ----
        if _b_combo > 0 and left > 0 and random.random() < _b_combo:
            extra_taken = max(1, int(taken * 0.6))
            left2 = max(0, left - extra_taken)
            hp_set(user, left2)
            counter_text += (f"\n💨 【{boss_show}】速度优势追击，追加 {extra_taken} 点伤害，"
                             f"血量 {left2}/{hp_max(user)}")
            taken += extra_taken
            left = left2
        if dodged:
            # 区分是速度闪避还是装备闪避（两者叠加时按高者报）
            if speed_dodge_rate > float(eff.get("闪避", 0.0) or 0.0):
                dodge_label = f"速度 {player_speed}×{boss_speed} 优势，完美闪避"
            else:
                dodge_label = "闪避生效"
            counter_text += f"\n💨 {dodge_label}，你闪开了这次反击"
        elif eff["减伤"] > 0 or pet_red > 0 or buff_red > 0:
            _tips = []
            if eff["减伤"] > 0:
                _tips.append(f"护盾减伤 {int(eff['减伤'] * 100)}%")
            if buff_red > 0:
                _tips.append(f"增益减伤 {int(buff_red * 100)}%")
            if pet_red > 0:
                _tips.append(f"灵宠减伤 {int(pet_red * 100)}%")
            counter_text += "（" + "、".join(_tips) + "）"
        if left > 0 and eff["回血"] > 0:
            heal = max(1, int(hp_max(user) * eff["回血"]))
            hp_set(user, min(hp_max(user), hp_now(user) + heal))
            counter_text += f"\n🌿 回春玉佩回复 {heal} 点生命"
        if left > 0 and pet_passive and pet_passive[0] == "回血":
            heal = max(1, int(hp_max(user) * pet_passive[1]))
            hp_set(user, min(hp_max(user), hp_now(user) + heal))
            counter_text += f"\n🌿 灵宠回复 {heal} 点生命"
        # 玩家这一下已经死了就不再结算反伤，否则会出现「死后反伤补刀」的漏洞
        if eff["反伤"] > 0 and taken > 0 and left > 0:
            reflect = max(1, int(taken * eff["反伤"]))
            target["剩余"] = max(0, target["剩余"] - reflect)
            target["伤害"][user_key] = target["伤害"].get(user_key, 0) + reflect
            if not is_event:
                user["今日BOSS伤害"] = int(user.get("今日BOSS伤害", 0) or 0) + reflect
            counter_text += f"\n🔮 咒印戒指反弹 {reflect} 点伤害"
        if pet_passive and pet_passive[0] == "反伤" and taken > 0 and left > 0:
            reflect2 = max(1, int(taken * pet_passive[1]))
            target["剩余"] = max(0, target["剩余"] - reflect2)
            target["伤害"][user_key] = target["伤害"].get(user_key, 0) + reflect2
            if not is_event:
                user["今日BOSS伤害"] = int(user.get("今日BOSS伤害", 0) or 0) + reflect2
            counter_text += f"\n⚔️ 灵宠反弹 {reflect2} 点伤害"
        if left <= 0:
            if (pet_passive and pet_passive[0] == "复活" and not pet_revived):
                pet_revived = True
                user["_boss_pet_revived"] = True
                hp_set(user, max(1, int(hp_max(user) * pet_passive[1])))
                counter_text += f"\n✨ 灵宠【复活】生效！你以 {hp_now(user)}/{hp_max(user)} 血量站起"
            elif eff["复活"] and not user.get("今日复活"):
                user["今日复活"] = True
                hp_set(user, max(1, hp_max(user) * 30 // 100))
                counter_text += (f"\n✨ 复活护符生效！你以 {hp_now(user)}/{hp_max(user)} 的血量站了起来"
                                 "（今日已用）")
            else:
                pills = int(user.get("还魂丹", 0) or 0)
                if pills > 0:
                    user["还魂丹"] = pills - 1
                    hp_set(user, hp_max(user))
                    counter_text += (f"\n🩸 还魂丹自动生效，你满血站起"
                                     f"（{hp_now(user)}/{hp_max(user)}，剩 {pills - 1} 颗）")
                else:
                    user["今日死亡"] = True
                    boss_quips = [
                        "\n💀 你被一巴掌拍在地上，抠都抠不下来！",
                        "\n💀 BOSS 看了一眼自己的爪子，有点意外：这么软？",
                        "\n💀 你倒下的姿势很帅，可惜只有 BOSS 看见。",
                        "\n💀 你还没看清它出的是什么招，血条已经空了。",
                        "\n💀 它甚至没开技能，你就躺平了。",
                        "\n💀 BOSS：就这？我还没认真呢。",
                        "\n💀 你试图反击，它觉得你在挠痒痒。",
                        "\n💀 它只是轻轻一挥，你就体验到了死亡。",
                        "\n💀 你以为自己能打？它以为你是送外卖的。",
                        "\n💀 这不是战斗，这是单方面按在地上摩擦。",
                    ]
                    death_text = random.choice(boss_quips)
                    cost = revive_cost(user)
                    death_text += (f"\n今天还能复活：发【复活】花 {cost} 钻石满血复活"
                                   "（每复活一次翻倍）\n"
                                   "也可以让有还魂丹的人【复活@你】")

    try_complete_task(user, "游戏", "铜币", 50)
    if is_event:
        task_msg = ""
    else:
        newbie_msg = bump_newbie_task(user, "世界BOSS")
        task_msg = newbie_msg or ""
    # 灵宠真正参战后 60% 涨 1 点亲密
    from plugins.pet import pet_bond_roll
    pet_bond_roll(user, "出战")
    save_data(user_data)
    save_group(group_config)

    crit_text = "💢 暴击！" if crit else ""
    target_name = event_label(target) if is_event else target.get("名称", "目标")

    # === 目标被击败分支 ===
    if is_event:
        if int(target.get("剩余", 0) or 0) <= 0 and not target.get("已结算"):
            ranks_ev = sorted((target.get("伤害") or {}).items(),
                              key=lambda kv: kv[1], reverse=True)
            my_rank, my_total, my_rw = 0, 0, ""
            for i, (qq, total) in enumerate(ranks_ev):
                if str(qq) == str(user_key):
                    my_rank, my_total = i + 1, total
                    rw = _special_rewards(i)
                    my_rw = "，".join(f"{k} {v}" for k, v in rw.items())
            text = _settle_event(group_key, target, killed_by=user_key)
            segs_ev = [{"type": "at", "data": {"qq": user_key}},
                       {"type": "text", "data": {"text": (
                           f"\n{crit_text}你对【{target_name}】造成 {total_dmg} 点伤害！{elem_tip}"
                           f"{fx_text}{counter_text}{death_text}\n\n{text}")}}]
            try:
                bg = str(get_boss_image(target) or "")
            except Exception:
                bg = ""
            segs_ev.append({"type": "image", "data": {"world_kill": {
                "名称": target_name,
                "序号": 0,
                "阶": 0,
                "阶名": "世界事件",
                "尾刀": _nick_of(group_key, user_key),
                "首杀": "",
                "参与": len(ranks_ev),
                "总伤害": sum(int(t) for _, t in ranks_ev),
                "榜首": [(str(_nick_of(group_key, qq)), int(t)) for qq, t in ranks_ev[:3]],
                "我的排名": my_rank,
                "我的伤害": my_total,
                "我的奖励": my_rw,
                "我的加成": "",
                "新王": None,
                "结尾": "世界事件已结束，等待下一场",
                "背景": bg,
            }}})
            return segs_ev
        left = int(target.get("剩余", 0) or 0)
        total = int(target.get("总血量", 0) or 0)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n{crit_text}你对【{target_name}】造成 {total_dmg} 点伤害！{elem_tip}{fx_text}{counter_text}{death_text}\n"
                    f"❤️ 剩余 {left}/{total}\n"
                    f"本场剩余出手：{limit - used - 1} 次")}}]

    # 日常 BOSS 分支
    if target["剩余"] <= 0 and not target["击杀"] and not target.get("已结算"):
        target["击杀"] = True
        target["已结算"] = True
        target["尾刀"] = user_key
        # 先把「已结算」落到磁盘，再发奖励：中途崩溃最多丢奖励，不会二次结算
        save_group(group_config)
        hit_first = target.get("hitter", "")
        ranks = _boss_rank(target)
        seq = int(target.get("序号", 1))
        tier = int(target.get("等级") or boss_tier(target.get("名称")))
        tier_mult = max(1, 1 + (tier - 1) // 2)
        mult = (seq if seq > 0 else 1) * tier_mult

        reward_lines = []
        my_rank, my_total, my_rw_text, my_bonus = 0, 0, "", ""
        for i, (qq, total) in enumerate(ranks):
            init_user(group_key, qq)
            u = user_data[group_key][qq]
            bump_ach(u, "BOSS击杀")
            if i == 0:
                bump_ach(u, "BOSS第一")
            if target.get("召唤"):
                # 召唤 BOSS 与世界事件同一套奖励表
                rw = _special_rewards(i)
            else:
                rw = {"铜币": BOSS_JOIN_COIN * mult, "经验": BOSS_JOIN_EXP * mult}
                rw["下品灵石"] = {0: 10, 1: 7, 2: 5, 3: 3}.get(i, 2) * mult
                if i <= 2 and random.random() < 0.5:
                    rw["中品灵石"] = random.randint(1, min(3, mult))
                rw["钻石"] = _rank_diamond(i)
            bonus_parts = []
            if str(qq) == str(hit_first):
                scaled = {cur: (amt if cur == "钻石" else amt * tier_mult)
                          for cur, amt in BOSS_FIRST_HIT_REWARD.items()}
                for cur, amt in scaled.items():
                    rw[cur] = rw.get(cur, 0) + amt
                rw["灵宠令"] = rw.get("灵宠令", 0) + BOSS_FIRST_HIT_TOKEN
                bonus_parts.append("首杀+" + "、".join(
                    [f"{amt}{cur}" for cur, amt in scaled.items()]
                    + [f"{BOSS_FIRST_HIT_TOKEN}灵宠令"]))
            if str(qq) == str(user_key):
                scaled = {cur: amt * tier_mult for cur, amt in BOSS_TAIL_REWARD.items()}
                for cur, amt in scaled.items():
                    rw[cur] = rw.get(cur, 0) + amt
                rw["灵宠令"] = rw.get("灵宠令", 0) + BOSS_TAIL_TOKEN
                bonus_parts.append("尾刀+" + "、".join(
                    [f"{amt}{cur}" for cur, amt in scaled.items()]
                    + [f"{BOSS_TAIL_TOKEN}灵宠令"]))
            if target.get("召唤") and str(qq) == str(target.get("召唤者") or ""):
                # 召唤补偿：不论名次都返还部分召唤成本，避免「开一场却连首尾刀都没拿到」
                if target.get("召唤方式") == "钻石":
                    rw["钻石"] = rw.get("钻石", 0) + SUMMON_REFUND_DIAMOND
                    refund_text = f"{SUMMON_REFUND_DIAMOND}钻石"
                elif target.get("召唤方式") == "供品":
                    rw["中品灵石"] = rw.get("中品灵石", 0) + SUMMON_REFUND_LINGSHI
                    refund_text = f"{SUMMON_REFUND_LINGSHI}中品灵石（供品折算）"
                else:
                    rw["中品灵石"] = rw.get("中品灵石", 0) + SUMMON_REFUND_LINGSHI
                    refund_text = f"{SUMMON_REFUND_LINGSHI}中品灵石"
                bonus_parts.append(f"召唤补偿+{refund_text}")
            for cur, amt in rw.items():
                u[cur] = u.get(cur, 0) + amt
            rw_text = "，".join(f"{amt}{cur}" for cur, amt in rw.items())
            bonus_str = f"｜加成：{'；'.join(bonus_parts)}" if bonus_parts else ""
            marks = []
            if i == 0:
                marks.append("榜首")
            if str(qq) == str(hit_first):
                marks.append("首杀")
            if str(qq) == str(user_key):
                marks.append("尾刀")
            mark_str = f"（{'｜'.join(marks)}）" if marks else ""
            reward_lines.append(
                f"第{i+1}名 {_nick_of(group_key, qq)}（{total}伤害）{mark_str}：{rw_text}{bonus_str}")
            if str(qq) == str(user_key):
                my_rank, my_total, my_rw_text, my_bonus = i + 1, total, rw_text, bonus_str

        next_card = None
        chain_text = ""
        if not target.get("禁止连环") and random.random() < BOSS_CHAIN_CHANCE:
            nxt = _spawn_next_boss(group_key, target)
            group_config[group_key]["boss"] = nxt
            flavor = random.choice(BOSS_CHAIN_SPAWN_TEXTS).format(
                old=target["名称"], new=nxt["名称"])
            chain_text = (
                f"\n\n⚠️ {flavor}\n"
                f"❤️ 血量 {nxt['总血量']}｜🛡️ 防御 {nxt['防御']}"
                f"｜💢 反击率 {int(nxt['反击率'] * 100)}%\n"
                f"全员出手次数已重置，继续战斗吧！")
            try:
                next_card = {
                    "名称": nxt["名称"],
                    "血量": int(nxt["剩余"]),
                    "防御": int(nxt["防御"]),
                    "反击率": int(nxt["反击率"] * 100),
                    "台词": boss_dialogue(boss_base_name(nxt["名称"]), "攻击"),
                    "背景": str(get_boss_image(nxt) or ""),
                }
            except Exception:
                next_card = None
        else:
            flavor = random.choice(BOSS_CHAIN_END_TEXTS).format(old=target["名称"])
            if target.get("召唤"):
                chain_text = (f"\n\n🕊️ {flavor}\n"
                              f"召唤仪式结束，明天 0 点刷新\n"
                              "💡 还想继续挑战？发【召唤BOSS】举行召唤仪式（每群每日限 1 次）")
            else:
                chain_text = (f"\n\n🕊️ {flavor}\n"
                              f"今日共击败 {seq} 只 BOSS，明天 0 点刷新\n"
                              "💡 还想继续挑战？发【召唤BOSS】举行召唤仪式（每群每日限 1 次）")

        save_group(group_config)
        save_data(user_data)
        task_text = f"\n{task_msg}" if task_msg else ""
        segs = [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n{crit_text}你对【{target_name}】造成 {total_dmg} 点伤害！{elem_tip}{fx_text}{counter_text}{death_text}")}}]
        segs.append({"type": "text", "data": {"text": (
                    f"\n🎉 第 {seq} 只 BOSS【{target_name}】被你补刀击败了！\n"
                    f"🏆 首杀：{_nick_of(group_key, hit_first) if hit_first else '无'}\n\n"
                    f"🏅 伤害排名奖励：\n" + "\n".join(reward_lines) + task_text + chain_text)}})
        segs.append({"type": "image", "data": {"world_kill": {
            "名称": target_name,
            "序号": seq,
            "阶": tier,
            "阶名": BOSS_TIER_LABEL[tier],
            "尾刀": _nick_of(group_key, user_key),
            "首杀": _nick_of(group_key, hit_first) if hit_first else "",
            "参与": len(ranks),
            "总伤害": sum(int(t) for _, t in ranks),
            "榜首": [(str(_nick_of(group_key, qq)), int(t)) for qq, t in ranks[:3]],
            "我的排名": my_rank,
            "我的伤害": my_total,
            "我的奖励": my_rw_text,
            "我的加成": my_bonus,
            "新王": next_card,
            "结尾": "" if next_card else flavor,
            "背景": str(get_boss_image(target) or ""),
        }}})
        return segs

    # 日常 BOSS 存活中
    task_text = f"\n{task_msg}" if task_msg else ""
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n{crit_text}你对【{target_name}】造成 {total_dmg} 点伤害！{elem_tip}{fx_text}{counter_text}{death_text}\n"
                f"剩余血量 {target['剩余']} / {target['总血量']}\n"
                f"今日剩余出手：{limit - used - 1} 次{task_text}")}}]


@zz_command(r"(?i)^(?:攻击|打)\s*boss$")
async def boss_attack_spaced(ctx):
    """兼容「攻击 BOSS」「打 BOSS」这种中间带空格的写法。"""
    return await boss_attack(ctx)


@zz_command(r"^(?:购买出手|买出手|额外出手)\s*(\d+)?$")
async def buy_boss_attack(ctx):
    """花金币买当天额外的 BOSS 出手次数（第6/7/8次：100/200/400金币）"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_daily_reset(user)

    want = max(1, min(int(ctx.match.group(1) or 1), 20))   # 参数＝买几组，每组 +5 次
    groups = int(user.get("今日额外出手组", 0) or 0)
    bought = 0
    cost = 0
    while bought < want:
        price = extra_price(groups)
        if int(user.get("金币", 0)) - cost < price:
            break
        cost += price
        groups += 1
        bought += 1

    if bought == 0:
        text = (f"\n❌ 金币不足\n"
                f"第 {groups + 1} 组（+{BOSS_EXTRA_BATCH} 次）需要 {extra_price(groups):,} 金币，"
                f"你只有 {user.get('金币', 0):,} 金币")
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": text}}]

    gained = bought * BOSS_EXTRA_BATCH
    user["金币"] = int(user.get("金币", 0)) - cost
    user["今日额外出手"] = int(user.get("今日额外出手", 0) or 0) + gained
    user["今日额外出手组"] = groups
    save_data(user_data)

    left_price = f"下一组 {extra_price(groups):,} 金币（+{BOSS_EXTRA_BATCH} 次）"
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 购买成功：额外出手 +{gained} 次（{bought} 组）\n"
                f"花费：{cost:,} 金币　剩余：{user['金币']:,} 金币\n"
                f"今天出手上限：{attack_limit(user)} 次\n"
                f"{left_price}")}}]


@zc_command("boss排行", "BOSS排行", "世界boss排行", "BOSS榜", "boss榜", "伤害榜")
async def boss_rank(ctx):
    group_key = str(ctx.group_id)
    ranks = _daily_total_rank(group_key)
    if not ranks:
        return [{"type": "text", "data": {"text": "\n今天还没有人对 BOSS 出手"}}]
    lines = [(_nick_of(group_key, qq), f"{dmg} 伤害") for qq, dmg in ranks]
    return rank_card(
        "BOSS之榜",
        lines,
        subtitle=f"今日总伤害 · 共 {len(ranks)} 人上榜",
        style="dark",
    )


# ============ 世界事件（限时 30 分钟，管理员开启） ============
EVENT_DURATION = 30 * 60
EVENT_ATTACKS = 5
EVENT_HP_MIN = 3000
EVENT_HP_MULT = 6
EVENT_COUNTER_MIN = 0.50      # 世界事件 BOSS 反击率下限 50%
EVENT_AFFIX_CHANCE = 0.60     # 世界事件带词条的概率（血量暴涨类不会出现，见 _world_affix）

# 世界事件名字池（天劫降临风格，和日常 BOSS 名字做区别）
EVENT_NAMES = [
    "天劫降临", "血月当空", "邪祟入侵", "妖兽暴走", "魔王附体",
    "幽冥裂隙", "焚天烈焰", "蚀骨寒霜", "万鬼朝宗", "星辰坠落",
    "天崩地裂", "洪荒复苏", "九幽冥河", "混沌之怒", "末日审判",
    "逆命之劫", "灭世风暴", "轮回之眼", "原罪之渊", "虚空咆哮",
]

# 灾象 → 降临者（灾象本身没有实体，血条挂在降临的怪物身上；降临者取自 BOSS 池，有专属配图）
EVENT_AVATARS = {
    "天劫降临": "雷鸣巨鹰",
    "血月当空": "暗影狼王",
    "邪祟入侵": "白骨精",
    "妖兽暴走": "蜚兽",
    "魔王附体": "深渊领主",
    "幽冥裂隙": "巫妖王",
    "焚天烈焰": "熔岩蜥王",
    "蚀骨寒霜": "霜甲巨兽",
    "万鬼朝宗": "刑天残躯",
    "星辰坠落": "月亮领主",
    "天崩地裂": "熔岩巨人",
    "洪荒复苏": "祖龙虚影",
    "九幽冥河": "相柳",
    "混沌之怒": "混沌魔神",
    "末日审判": "奥丁",
    "逆命之劫": "蚩尤战魂",
    "灭世风暴": "利维坦",
    "轮回之眼": "六耳猕猴(真身)",
    "原罪之渊": "饕餮凶影",
    "虚空咆哮": "虚空之眼",
}


def event_label(ev):
    """世界事件的展示名：灾象·降临者"""
    name = str(ev.get("名称") or "世界事件")
    avatar = str(ev.get("降临者") or "")
    return f"{name}·{avatar}" if avatar else name


def _event_state(group_key):
    cfg = group_config.setdefault(group_key, {})
    ev = cfg.get("世界事件")
    if not isinstance(ev, dict):
        ev = {}
        cfg["世界事件"] = ev
    # 兼容旧存档：早期事件没有「降临者」字段，按灾象补齐
    if ev.get("名称") and not ev.get("降临者"):
        _av = EVENT_AVATARS.get(ev.get("名称"))
        if _av:
            ev["降临者"] = _av
    # 数值版本迁移：事件 BOSS 血量同样回调
    if ev.get("名称") and ev.get("数值版本") != BOSS_STAT_VERSION:
        _migrate_boss_stats(
            ev, random.Random(f"mig-event-{group_key}-{ev.get('名称')}"))
    return ev


def _event_active(ev):
    return (isinstance(ev, dict) and not ev.get("已结算")
            and int(ev.get("剩余", 0) or 0) > 0
            and _t.time() < float(ev.get("结束", 0) or 0))


def _spawn_event(group_key):
    rnd = random.Random(f"event-{group_key}-{int(_t.time())}")
    name = rnd.choice(EVENT_NAMES)
    avatar = EVENT_AVATARS.get(name, "")
    tier = rnd.randint(2, 5)
    cfg = boss_tier_cfg(tier)
    eb = EVENT_STAT_BOOST
    hp = max(int(EVENT_HP_MIN * cfg["血量倍率"]),
             int(_weekly_avg_power(group_key) * EVENT_HP_MULT)) + rnd.randint(50, 300)
    # 反击率不低于 50%，攻击（反击伤害）与速度都按 BOSS 阶数生成
    counter = max(EVENT_COUNTER_MIN, float(cfg["反击率"]))
    low, high = int(5 * cfg["反击倍率"] * eb), int(15 * cfg["反击倍率"] * eb)
    b_low, b_high = int(25 * cfg["反击倍率"] * eb), int(45 * cfg["反击倍率"] * eb)
    # 世界事件反击伤害保底：不低于 BOSS 总血量的 5%（大暴击 8% 起）
    floor = max(1, int(hp * 0.05))
    low, high = max(low, floor), max(high, int(floor * 1.6))
    b_low, b_high = max(b_low, int(floor * 1.6)), max(b_high, int(floor * 2.4))
    return _apply_world_affix({
        "名称": name,
        "降临者": avatar,
        "等级": tier,
        # 灾象本身无属性，跟着降临者走（血月→暗影狼王→普通，焚天烈焰→熔岩蜥王→火）
        "五行": boss_fixed_elem(EVENT_AVATARS.get(name, "")) or rand_element(rnd, ELEMENT_EVENT_RATE),
        "防御": _boss_defense_from_hp(hp, rnd),
        "速度": int(_roll_boss_speed(tier, rnd) * eb),
        "反击率": counter,
        "反击伤害": [low, high],
        "反击大暴击": [b_low, b_high],
        "总血量": hp,
        "剩余": hp,
        "开始": _t.time(),
        "结束": _t.time() + EVENT_DURATION,
        "出手": {},
        "伤害": {},
        "已结算": False,
        "数值版本": BOSS_STAT_VERSION,
    }, *_world_affix(rnd, avatar or name, EVENT_AFFIX_CHANCE,
                     allow_heavy=False))


@zc_command("世界事件", "世界事件面板", "事件中心")
async def world_event_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    ev = _event_state(group_key)
    active = _event_active(ev)
    lines = [qq_t("世界事件"),
             f"♡ 昵称：{ctx.nickname}", ""]
    if not ev:
        lines.append("🌋 当前没有进行中的世界事件")
        lines.append("💡 主人/群管理发【世界事件 开】开启一场讨伐")
    elif ev.get("已结算"):
        lines.append(f"⏰ 上一场【{event_label(ev)}】已结束")
    elif active:
        left = max(0, int(float(ev["结束"]) - _t.time()))
        lines.append(f"🌋 灾象：{ev['名称']}")
        lines.append(f"👹 降临者：{ev.get('降临者') or '未知'}　❤️ {ev['剩余']}/{ev['总血量']}")
        _cd = ev.get("反击伤害") or [0, 0]
        lines.append(f"⚔️ 攻击：{_cd[0]}~{_cd[1]}｜🛡️ 防御：{ev.get('防御', 0)}"
                     f"｜💨 速度：{ev.get('速度', 0)}"
                     f"｜💢 反击率：{int(float(ev.get('反击率') or 0) * 100)}%")
        if ev.get("词条"):
            lines.append(f"🧬 词条：{ev['词条']}"
                         + (f"（{ev['词条说明']}）" if ev.get("词条说明") else ""))
        lines.append(f"⏳ 还剩 {left // 60} 分 {left % 60} 秒")
        ranks = sorted(ev.get("伤害", {}).items(), key=lambda kv: kv[1], reverse=True)
        if ranks:
            lines.append("")
            lines.append("🏅 伤害榜：")
            for i, (qq, dmg) in enumerate(ranks[:5], 1):
                lines.append(f"  {i}. {_nick_of(group_key, qq)}：{dmg}")
        used = int(ev["出手"].get(user_key, 0) or 0)
        lines.append(f"")
        lines.append(f"⚔️ 你的出手：{used}/{EVENT_ATTACKS}")
    else:
        lines.append("事件已到时间，正在等待结算")
    lines += [
        "",
        "♪ " + qq_e("滑稽") + "玩法说明",
        "  · 主人/群管理发【世界事件 开】，开启 30 分钟讨伐",
        "  · 全员发【攻击BOSS】出手，每场最多 5 次",
        "  · 血量归零或时间到即结算",
        "  · 参战者都有铜币+经验，前5额外拿宝箱+下品灵石",
        "",
        qq_f(),
        "💡 主人/群管理：世界事件 开 / 关",
        "💡 全员：攻击BOSS（每场5次）",
    ]
    if active:
        idx = next((i for i, s in enumerate(lines) if s.startswith("👹 降临者：")), None)
        img = await _boss_image_seg(ev) if idx is not None else None
        if img:
            return [{"type": "text", "data": {"text": "\n".join(lines[:idx + 1])}},
                    img,
                    {"type": "text", "data": {"text": "\n".join(lines[idx + 1:])}}]
    return [{"type": "text", "data": {"text": "\n".join(lines)}}]


@zz_command(r"^世界事件\s*(开|关|关闭)$")
async def world_event_open(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config.setdefault(group_key, {})
    if not (is_super(cfg, user_key) or is_qq_admin(ctx)):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n只有主人/群主/管理员能开启世界事件"}}]
    ev = _event_state(group_key)
    if ctx.match.group(1) != "开":
        if _event_active(ev):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n事件已经开始，无法取消，等它结算吧"}}]
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n当前没有进行中的世界事件"}}]
    if _event_active(ev):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n上一场世界事件还没结束"}}]

    new_ev = _spawn_event(group_key)
    group_config[group_key]["世界事件"] = new_ev
    save_group(group_config)
    segs = [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🌋 世界事件开启！灾象【{new_ev['名称']}】\n"
                f"👹 降临者：{new_ev.get('降临者') or '未知'}\n"
                f"❤️ 血量 {new_ev['总血量']}\n"
                f"⏳ 持续 {EVENT_DURATION // 60} 分钟")}}]
    img = await _boss_image_seg(new_ev)
    if img:
        segs.append(img)
    segs.append({"type": "text", "data": {"text": "\n发【攻击BOSS】参战，每场 5 次"}})
    return segs


def _settle_event(group_key, ev, killed_by=None):
    """结算：参战者基础奖励 + 伤害榜前 5 额外宝箱/灵石，返回播报文案"""
    ranks = sorted(ev.get("伤害", {}).items(), key=lambda kv: kv[1], reverse=True)
    lines = [f"🌋 世界事件【{event_label(ev)}】结算", ""]
    if killed_by:
        lines.append(f"🎉 已被 {_nick_of(group_key, killed_by)} 讨伐！")
    else:
        lines.append("⏰ 时间到，讨伐结束")
    if not ranks:
        ev["已结算"] = True
        save_group(group_config)
        return "\n".join(lines + ["无人参战，事件草草收场"])

    # 先落盘「已结算」，再发奖励：中途异常最多丢奖励，不会重复结算
    ev["已结算"] = True
    save_group(group_config)

    for i, (qq, dmg) in enumerate(ranks):
        init_user(group_key, qq)
        u = user_data[group_key][qq]
        rw = _special_rewards(i)
        parts = []
        for cur, amt in rw.items():
            u[cur] = int(u.get(cur, 0) or 0) + int(amt)
            parts.append(f"{cur}+{amt}")
        lines.append(f"  {i + 1}. {_nick_of(group_key, qq)}（{dmg}伤害）"
                     f"　{'　'.join(parts)}")
    save_data(user_data)
    save_group(group_config)
    return "\n".join(lines)


async def world_event_tick():
    """chime 每 20 秒调用：时间到的世界事件自动结算并播报"""
    if bot.active_ws is None:
        return
    for gk in list(group_config.keys()):
        cfg = group_config[gk]
        ev = cfg.get("世界事件") if isinstance(cfg, dict) else None
        if not isinstance(ev, dict) or ev.get("已结算"):
            continue
        if int(ev.get("剩余", 0) or 0) > 0 and _t.time() < float(ev.get("结束", 0) or 0):
            continue
        # 关机群仍然结算数据但不发群消息
        ranks_ev = sorted((ev.get("伤害") or {}).items(), key=lambda kv: kv[1], reverse=True)
        timeout_msg = _settle_event(gk, ev)
        if not group_online(gk):
            continue
        try:
            try:
                bg = str(get_boss_image(ev) or "")
            except Exception:
                bg = ""
            segs = [{"type": "text", "data": {"text": timeout_msg}}]
            segs.append({"type": "image", "data": {"world_kill": {
                "名称": event_label(ev),
                "序号": 0,
                "阶": 0,
                "阶名": "世界事件",
                "结果": "失败",
                "尾刀": "",
                "首杀": "",
                "参与": len(ranks_ev),
                "总伤害": sum(int(t) for _, t in ranks_ev),
                "榜首": [(str(_nick_of(gk, qq)), int(t)) for qq, t in ranks_ev[:3]],
                "我的排名": 0,
                "我的伤害": 0,
                "我的奖励": "",
                "我的加成": "",
                "新王": None,
                "结尾": "时间到，降临者还在——下次记得叫上人",
                "背景": bg,
            }}})
            await bot.send_with_delay(bot.active_ws, {
                "action": "send_group_msg",
                "params": {"group_id": int(gk), "message": segs},
            })
            await asyncio.sleep(0.3)
        except Exception as e:
            logger.warning(f"[世界事件] 群 {gk} 播报失败：{type(e).__name__}: {e}")


# ============ 召唤 BOSS ============
def _summon_boss(group_key, rnd, kind="灵石"):
    """生成一只召唤 BOSS：血量 3000 起、反击率 90%、反击伤害放大、禁止连环"""
    name = pick_boss_name(rnd, 1, 6)
    tier = boss_tier(name)
    cfg = boss_tier_cfg(tier)
    b = boss_stat_boost(tier)
    base_hp = max(int(SUMMON_HP_MIN * cfg["血量倍率"]),
                  int(_weekly_avg_power(group_key) * BOSS_HP_PER_AVG_POWER + 800))
    hp = base_hp + rnd.randint(10, 300)
    low, high = int(5 * SUMMON_ATK_MULT * cfg["反击倍率"] * b), int(15 * SUMMON_ATK_MULT * cfg["反击倍率"] * b)
    b_low, b_high = int(25 * SUMMON_ATK_MULT * cfg["反击倍率"] * b), int(45 * SUMMON_ATK_MULT * cfg["反击倍率"] * b)
    boss = {
        "日期": today_str(),
        "序号": -1,  # 召唤 BOSS 用 -1 标记，面板会按 "召唤 BOSS" 显示
        "名称": name,
        "等级": tier,
        "五行": boss_fixed_elem(name) or rand_element(rnd, ELEMENT_SUMMON_RATE),
        "总血量": hp,
        "防御": _boss_defense_from_hp(hp, rnd, center=0.12),
        "速度": int(_roll_boss_speed(tier, rnd) * b),
        "反击率": SUMMON_COUNTER,
        "反击伤害": [low, high],
        "反击大暴击": [b_low, b_high],
        "剩余": hp,
        "出手": {},
        "伤害": {},
        "击杀": False,
        "已结算": False,
        "尾刀": "",
        "hitter": "",
        "召唤": True,
        "召唤方式": kind,
        "禁止连环": True,
        "数值版本": BOSS_STAT_VERSION,
    }
    affix, affix_cfg = _world_affix(rnd, name, 1.0, allow_heavy=False)
    return _cap_boss_attack(_apply_boss_stat_floor(_apply_world_affix(boss, affix, affix_cfg)))


def _summon_reset_if_new_day(cfg):
    """跨天清空今日召唤标记"""
    sd = cfg.get("今日召唤日期")
    if sd and sd != today_str():
        cfg["今日召唤日期"] = None


def _summon_spawn(group_key, cfg, kind, user_key):
    """资源已扣除后，刷出一只召唤 BOSS 并覆盖 cfg['boss']"""
    rnd = random.Random(f"summon-{group_key}-{today_str()}-{user_key}")
    boss = _summon_boss(group_key, rnd, kind)
    boss["召唤者"] = str(user_key)
    cfg["boss"] = boss
    cfg["今日召唤日期"] = today_str()
    save_group(group_config)
    save_data(user_data)
    return boss


@zz_command(r"(?i)^召唤\s*boss(?:\s*(\S+))?$")
async def summon_boss(ctx):
    """召唤 BOSS：今日 BOSS 全清且不再刷新后，任何人可花 5 中品灵石 / 5 钻石召唤"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config.setdefault(group_key, {})
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    _summon_reset_if_new_day(cfg)

    # 1. 必须今日 BOSS 已全部击败且不再刷新
    boss = cfg.get("boss")
    if not (isinstance(boss, dict) and boss.get("击杀")):
        if isinstance(boss, dict):
            tip = f"\n今日 BOSS 还没打完：{boss.get('名称')}（剩 {boss.get('剩余')}）"
        else:
            tip = "\n今日还没有 BOSS，等整点刷新后再来看"
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    tip + "\n召唤需要等今日 BOSS 全部击败且不再刷新\n"
                    "💡 发【打BOSS】查看/继续挑战")}}]

    # 2. 今日已召唤过
    if cfg.get("今日召唤日期") == today_str():
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n今天已经召唤过一只 BOSS 了，明天再来"}}]

    kind = ctx.match.group(1)

    # 不带参数 -> 查看召唤入口
    if kind not in ("灵石", "钻石", "供品"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n" + qq_t("召唤BOSS仪式") + "\n\n"
                    "今日 BOSS 已全部清空，可召唤一只强化 BOSS 继续挑战\n"
                    f"🔮 【召唤BOSS 灵石】消耗：中品灵石 ×{SUMMON_LINGSHI_COST}\n"
                    f"🔮 【召唤BOSS 钻石】消耗：钻石 ×{SUMMON_DIAMOND_COST}\n"
                    f"🔮 【召唤BOSS 供品】消耗：供品 ×{SUMMON_OFFERING_COST}"
                    "（种地「制作 供品」：5 份作物换 1 份）\n\n"
                    "📌 任何人均可召唤，每日每群限 1 次\n"
                    f"📌 击杀后返还召唤者 {SUMMON_REFUND_LINGSHI} 中品灵石 / "
                    f"{SUMMON_REFUND_DIAMOND} 钻石；当天没打死则次日全额退还\n"
                    f"⚠️ 召唤 BOSS 血量 {SUMMON_HP_MIN}+、反击率 90%、反击伤害 ×{SUMMON_ATK_MULT}"
                )}}]

    # 3. 扣费
    if kind == "灵石":
        have = int(user.get("中品灵石", 0) or 0)
        if have < SUMMON_LINGSHI_COST:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n中品灵石不够，需要 {SUMMON_LINGSHI_COST}，你只有 {have}")}}]
        user["中品灵石"] = have - SUMMON_LINGSHI_COST
        pay_text = f"中品灵石 ×{SUMMON_LINGSHI_COST}"
    elif kind == "供品":
        have = int(user.get("供品", 0) or 0)
        if have < SUMMON_OFFERING_COST:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n供品不够，需要 {SUMMON_OFFERING_COST}，你只有 {have}\n"
                        "💡 发【制作 供品】：5 份作物换 1 份供品")}}]
        user["供品"] = have - SUMMON_OFFERING_COST
        pay_text = f"供品 ×{SUMMON_OFFERING_COST}"
    else:
        have = int(user.get("钻石", 0) or 0)
        if have < SUMMON_DIAMOND_COST:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n钻石不够，需要 {SUMMON_DIAMOND_COST}，你只有 {have}")}}]
        user["钻石"] = have - SUMMON_DIAMOND_COST
        pay_text = f"钻石 ×{SUMMON_DIAMOND_COST}"
    save_data(user_data)

    # 4. 刷出召唤 BOSS
    s_boss = _summon_spawn(group_key, cfg, kind, user_key)
    try:
        art = await asyncio.to_thread(get_boss_image, s_boss) or ""
    except Exception:
        art = ""
    counter = s_boss.get("反击伤害") or [0, 0]
    spawn = {
        "名称": s_boss["名称"],
        "类型": f"召唤 BOSS · {kind}召唤",
        "层级": f"第 {s_boss['等级']} 阶 · {s_boss.get('五行') or '无'}属性",
        "属性": [
            ("速度", f"{int(s_boss.get('速度') or 0)}"),
            ("血量", f"{int(s_boss['剩余']):,}"),
            ("防御", f"{int(s_boss['防御']):,}"),
            ("反击率", f"{int(s_boss['反击率'] * 100)}%"),
            ("反击伤害", f"{counter[0]}~{counter[1]}"),
        ],
        "词条": s_boss.get("词条") or "",
        "词条说明": str(s_boss.get("词条说明") or ""),
        "补充": "召唤 BOSS 不会连环刷新，每日每群限召唤 1 次",
        "台词": boss_dialogue(boss_base_name(s_boss["名称"]), "攻击"),
        "背景": str(art),
        "提示": "发【打BOSS】出手",
    }
    head = (f"👹 召唤 BOSS 仪式完成！\n"
            f"🔮 召唤者：{ctx.nickname}\n"
            f"💸 消耗：{pay_text}\n"
            f"⚔️ {s_boss['名称']} 出现了！\n"
            f"❤️ 血量：{int(s_boss['总血量']):,}（反击率 90%，反击伤害 ×{SUMMON_ATK_MULT}）\n")
    return [{"type": "text", "data": {"text": "\n" + head.rstrip()}},
            {"type": "image", "data": {"boss_spawn": spawn}}]
