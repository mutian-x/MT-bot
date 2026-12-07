# -*- coding: utf-8 -*-
"""副本 · 无尽天梯

每日 1 次机会，消耗 1 钻石进入传送门。
每层 15 行动点，每步掷出 2~4 条路线（魔物 / 探索 / 休息 / 路人 / 陷阱 / 秘宝 / 捷径 / 奇遇 / 神秘门 / 祭坛 / 赌坊），
50% 概率必有一条「休息」（回复 20% 血量）。
用满 9 点起 60% 遇本层 BOSS，未遇则顺延（每多 1 点 +15%）；
行动点耗尽却仍未遇到 BOSS → 体力耗尽，本次副本失败。
BOSS 血量 500 起，分段增长（1~10 层 ×1.55、11~30 ×1.30、31~60 ×1.12、61~100 ×1.08、100+ ×1.05）；
小怪 = 30%，精英 = 70%。
层内奖励暂存，通关本层后一次性发放；阵亡 / 撤退时未通关层奖励清零。
遇 BOSS 三选一：攻击 / 逃跑 / 等死（成功率不公开，按 BOSS 人设定）。
# 通关后只能选【下一层】或【撤退】，留本层重刷已移除
最高通关层数永久继承，次日从下一层继续；【副本天梯】展示排名。
副本内指令不带「副本」前缀：前进 / 侦察 / 攻击 / 逃跑 / 等死 / 帮助他 / 无视 / 打开 / 潜行 / 开门 / 下一层 / 撤退 / 献祭灵宠 / 放弃
"""
import asyncio
import re
import time

import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
from plugins.weapon import (
    equip_stats, equip_effects, hp_max, hp_now, hp_set, level_of, add_equipment, power,
    EQUIPMENT, QUALITIES, QUALITY_TAG, CRIT_CAP,
    crit_dmg_mult as weapon_crit_mult,
)
from plugins.shop_data import CHEST_BY_NAME
from plugins.boss import (
    BOSS_SPECIAL, BOSS_ARCHETYPES, boss_archetype, boss_tags,
    boss_tier, boss_is_special, boss_fixed_elem, BOSS_TIER_LABEL,
    boss_dialogue, boss_escape_rate,
    boss_stat_mask, pick_boss_in_tier,
)
from plugins.boss import BOSS_TIER_OF as BOSS_BY_TIER_FLAT
from plugins.apis import get_boss_image

_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t

DUNGEON_DAILY_LIMIT = 2  # 每天可进入副本的次数
DUNGEON_VIP_EXTRA = 1    # VIP 每天额外进入次数
DUNGEON_SVIP_EXTRA = 2   # SVIP 每天额外进入次数


def dungeon_daily_limit(user):
    """当天的副本进入上限：基础 2 次，VIP +1，SVIP +2"""
    if user.get("SVIP") == "永久":
        return DUNGEON_DAILY_LIMIT + DUNGEON_SVIP_EXTRA
    if user.get("VIP") == "永久":
        return DUNGEON_DAILY_LIMIT + DUNGEON_VIP_EXTRA
    return DUNGEON_DAILY_LIMIT
DUNGEON_ACTIONS = 12            # 每层行动点
DUNGEON_BOSS_START = 9          # 用到第 9 点起开始判定 BOSS
DUNGEON_BOSS_CHANCE = 0.60      # 第 9 点遇 BOSS 概率
DUNGEON_BOSS_CHANCE_STEP = 0.15 # 每多用 1 点 +15%（第 12 点必遇）
DUNGEON_HP_BASE = 500           # 第 1 层 BOSS 血量
# 分段成长：前期陡、后期缓，配合境界乘区让 60~100 层成为可达目标
DUNGEON_HP_GROW = 1.55          # 1~10 层
DUNGEON_HP_GROW_2 = 1.30        # 11~30 层
DUNGEON_HP_GROW_3 = 1.12        # 31~60 层
DUNGEON_HP_GROW_4 = 1.08        # 61~100 层
DUNGEON_HP_GROW_5 = 1.05        # 100 层以后
DUNGEON_MAX_ROUNDS = 120        # 单场战斗回合上限（超过判力竭）
DUNGEON_NEWBIE_LEVEL = 5        # 低于该等级视为新手，全程有保护
DUNGEON_BOSS_ESCAPE = 0.02      # 普通 BOSS 战逃跑成功率
DUNGEON_BOSS_ESCAPE_SPECIAL = 0.90  # 特殊 BOSS 战逃跑成功率（Tier 6 及以下）
DUNGEON_BOSS_ESCAPE_HIT = 1.5   # 逃跑失败时承受的伤害倍数
DUNGEON_SPECIAL_SECOND_KILL = 0.10   # 特殊 BOSS 逃跑失败时直接秒杀的概率
DUNGEON_ESCAPE_KEEP_RATIO = 0.60     # 逃跑成功带走的暂存保留比例（剩余的被夺）

# 超阶 / 超限 BOSS：血量无限，无法击杀，只能逃跑
DUNGEON_T7_ESCAPE = 0.65             # 7 阶逃跑成功率（最高）
DUNGEON_T7_PRICE_CHANCE = 0.35       # 7 阶逃跑时触发「代价撤离」的概率
DUNGEON_T7_PRICE_HIT = (0.45, 0.80)  # 代价撤离挨的那一下（按血上限比例）
DUNGEON_T7_KEEP_RATIO = 0.60         # 7 阶逃跑成功能带走的暂存比例
DUNGEON_T8_ESCAPE = 0.40             # 8 阶逃跑成功率（更低）
DUNGEON_T8_INSTAKILL = 0.25          # 8 阶：无论做什么选择，先判定直接抹除
DUNGEON_T8_KEEP_RATIO = 0.40         # 8 阶逃跑成功能带走的暂存比例
DUNGEON_ESCAPE_RATE = {"小怪": 0.70, "精英": 0.40, "BOSS": DUNGEON_BOSS_ESCAPE}
DUNGEON_TRUE_DMG_START = 20              # 第 20 层起怪物开始带真伤（忽略防御+减伤）
DUNGEON_TRUE_DMG_PER_LAYER = 0.03        # 每层真伤占比 +3%（层-20）
DUNGEON_TRUE_DMG_CAP = 0.60              # 真伤占比上限：不超过总伤害的 60%
DUNGEON_OPPRESS_START = 50               # 第 50 层起每走一步受"深渊之力压制"
DUNGEON_OPPRESS_DMG = 1                  # 每步固定扣血（不可被任何效果减免，类似真伤）

# 副本 BOSS 层级：1-60 层每 10 层固定一档（只有名字变，数值仍按原来的层数公式）
#   1-10 凡俗 / 11-20 一方 / 21-30 霸主 / 31-40 神话 / 41-50 天道 / 51-60 超脱
#   61-80 固定超脱 + 词条；80 层起 7/8 阶随机出现，其余为 1-6 阶词条变种
DUNGEON_SUPER_START = 80          # 超阶 BOSS 从第 80 层开始出现
DUNGEON_T7_RATE_BASE = 0.18       # 80 层时 7 阶概率 18%
DUNGEON_T7_RATE_STEP = 0.004      # 每多 1 层 +0.4%
DUNGEON_T7_RATE_CAP = 0.40        # 7 阶概率上限 40%
DUNGEON_T8_RATE_BASE = 0.03       # 80 层时 8 阶概率 3%
DUNGEON_T8_RATE_STEP = 0.002      # 每多 1 层 +0.2%
DUNGEON_T8_RATE_CAP = 0.15        # 8 阶概率上限 15%

# 词条 BOSS：60 层起概率出现，层数越高概率越大
DUNGEON_AFFIX_START = 60
DUNGEON_AFFIX_BASE = 0.35
DUNGEON_AFFIX_STEP = 0.01
DUNGEON_AFFIX_CAP = 0.65

# 词条：名字前缀 + 属性修正 + 战斗行为
# 带「适配」的词条只会出现在标签匹配的 BOSS 身上；不带适配的是通用词条
from plugins.dungeon_data import *  # noqa: F401,F403  数据表已拆分到 dungeon_data
from plugins.dungeon_data import (  # noqa: F401  下划线名不会被 * 导出
    _ROUTE_WEIGHTS, _ROUTE_POOLS,
    _FIGHT_MEET_FOREST, _FIGHT_MEET_CAVE, _FIGHT_MEET_RUIN,
    _FIGHT_WIN_BASIC, _FIGHT_WIN_ELEM_BOSS,
)


def _win_flavor(kind, name, elem):
    """BOSS 有五行属性时优先出元素专属话术，否则走普通池"""
    if kind == "BOSS" and elem in _FIGHT_WIN_ELEM_BOSS:
        return random.choice(_FIGHT_WIN_ELEM_BOSS[elem]).format(name=name)
    return random.choice(FIGHT_WIN_LINES.get(kind, FIGHT_WIN_LINES["小怪"])).format(name=name)


# ============ 状态 ============
def _rec(user):
    d = user.get("副本")
    if not isinstance(d, dict):
        d = {}
        user["副本"] = d
    d.setdefault("最高层", 0)
    d.setdefault("日期", "")
    d.setdefault("达成", 0)
    d.setdefault("进行中", None)
    return d


def _fresh_rec(user):
    """跨天清理：昨天没打完的进度作废，今天可以重新进"""
    rec = _rec(user)
    if rec.get("日期") != today_str():
        rec["日期"] = today_str()
        rec["进行中"] = None
        rec["今日进入次数"] = 0
    return rec


# 副本中禁止的战力相关「动作」（面板/榜单等只读入口不拦）
_DUNGEON_BLOCKED_ZC = {
    # 装备动作
    "卸下武器", "卸下所有武器", "卸下装备", "卸下全部", "全部卸下",
    "取消蕴养", "移除蕴养",
    # 修仙动作（【修仙】【境界】等查看面板不拦）
    "破境", "渡劫", "突破境界",
    # 灵宠动作（【灵宠】【灵宠池】等只读面板不拦）
    "灵宠出售", "出售现有灵宠", "灵宠出售当前",
    "取消灵宠出售", "取消出售灵宠", "灵宠放生", "放生灵宠",
    "确认放生", "确认灵宠放生",
    "灵宠升级", "升级灵宠", "灵宠突破", "突破灵宠",
    "抽灵宠", "灵宠单抽", "灵宠十连", "十连灵宠",
    # 天赋
    "重置天赋",
    # 世界 BOSS / 世界事件（攻击、开启等行动拦；榜单与面板不拦）
    "攻击boss", "攻击BOSS", "打boss", "打BOSS",
    "世界事件",
    # 抽奖 / 增益购买 / 额外出手
    "抽奖", "购买增益", "购买出手", "买出手", "额外出手",
    "召唤BOSS", "召唤boss",
}

# 副本中禁止的操作（zz 指令前缀，命中即拦截）
_DUNGEON_BLOCKED_PREFIXES = (
    "装备 ", "卸下", "强化", "升品", "突破", "洗练", "重铸",
    "分解", "拆解", "蕴养", "精魄兑换", "传承", "强化传承",
    "合成灵石", "灵石合成",
    "灵宠出战", "灵宠放生", "放生灵宠", "灵宠出售", "出售现有灵宠", "灵宠定价",
    "取消灵宠出售", "确认放生", "灵宠升级", "升级灵宠",
    "灵宠突破", "突破灵宠", "购买",
    "加点", "重置天赋", "加天赋", "天赋加点",
    "购买出手", "买出手", "额外出手", "召唤", "召唤BOSS", "召唤boss",
    "购买增益", "买增益",
    "世界事件 ",
    "播种", "收获", "买种子", "开垦", "拔除",
    "食用", "吃", "卖作物", "买肥料", "施肥",
    "交售", "挂售", "偷菜", "购买市场", "出售",
)
# 只读面板放行：灵田/农场/作物背包/百草灵田/作物商店/作物行情

# 前缀漏网写法：金币/铜币/一键 强化升品、无空格装备
_DUNGEON_BLOCKED_REGEX = (
    re.compile(r"^装备(?!详情|面板|战力|我的)\s*\S+$"),          # 装备<物品>，放行只读面板
    re.compile(r"^(?:金币|铜币|铜)?(?:一键)?(?:强化|升品)(?:满|到底)?"),
)


def dungeon_blocked_reply(user, command, clean_text):
    """若玩家正在副本中且尝试战力相关操作，返回拦截提示；否则 None"""
    if user is None:
        return None
    rec = _fresh_rec(user)
    if not rec.get("进行中"):
        return None
    hit = command in _DUNGEON_BLOCKED_ZC
    if not hit:
        hit = any(clean_text.startswith(p) for p in _DUNGEON_BLOCKED_PREFIXES)
    if not hit:
        hit = any(rx.search(clean_text) for rx in _DUNGEON_BLOCKED_REGEX)
    if not hit:
        return None
    return ("⚠️ 你正在副本中，为保证战力结算公平，副本内不能进行【{}】\n"
            "💡 请先【撤退】或通关本层离开副本后再操作").format(command)


def _new_run(user, layer):
    mx = hp_max(user)
    acts = DUNGEON_ACTIONS + (3 if buff_active(user, "副本补给") else 0)
    return {
        "层": layer, "步": 1, "行动点": acts, "行动点上限": acts, "已用": 0,
        "血量": mx, "血上限": mx,
        "待选": False, "战斗": None, "路人": None, "路线": [],
        "暂存": {"铜币": 0, "经验": 0, "金币": 0, "钻石": 0,
                 "下品灵石": 0, "中品灵石": 0, "上品灵石": 0,
                 "宝箱": {}, "装备": []},
    }


# ============ 数值 ============
def _layer_boss_hp(layer):
    """副本 BOSS 血量：分段增长（1-10 陡、之后逐步放缓）"""
    layer = max(1, int(layer))
    if layer <= 10:
        return int(DUNGEON_HP_BASE * (DUNGEON_HP_GROW ** (layer - 1)))
    hp = DUNGEON_HP_BASE * (DUNGEON_HP_GROW ** 9)
    if layer <= 30:
        return int(hp * (DUNGEON_HP_GROW_2 ** (layer - 10)))
    hp *= DUNGEON_HP_GROW_2 ** 20
    if layer <= 60:
        return int(hp * (DUNGEON_HP_GROW_3 ** (layer - 30)))
    hp *= DUNGEON_HP_GROW_3 ** 30
    if layer <= 100:
        return int(hp * (DUNGEON_HP_GROW_4 ** (layer - 60)))
    hp *= DUNGEON_HP_GROW_4 ** 40
    return int(hp * (DUNGEON_HP_GROW_5 ** (layer - 100)))


def _boss_atk_ratio(layer):
    """BOSS 攻击占当层血量的比例：层数越高越克制，避免高层一刀秒人"""
    if layer <= 10:
        return 0.012
    if layer <= 30:
        return 0.004
    if layer <= 60:
        return 0.0015
    if layer <= 100:
        return 0.0012
    return 0.0010


def _roll_chest(layer):
    """按层数概率决定宝箱品质，返回 (品质名, 数量)

    每 10 层才解锁下一档宝箱：
      1-10   只有普通
      11-20  解锁精致
      21-30  解锁传说
      31+    解锁神话
    解锁后概率随层数缓慢提升，避免低层出顶级装备。
    """
    chance_fine = min(0.35, 0.10 + 0.01 * (layer - 10)) if layer >= 11 else 0.0
    chance_leg = min(0.25, 0.06 + 0.01 * (layer - 20)) if layer >= 21 else 0.0
    chance_myth = min(0.15, 0.03 + 0.01 * (layer - 30)) if layer >= 31 else 0.0
    r = random.random()
    if r < chance_myth:
        return "神话宝箱", 1
    if r < chance_myth + chance_leg:
        return "传说宝箱", 1
    if r < chance_myth + chance_leg + chance_fine:
        return "精致宝箱", 1
    n = 2 if layer >= 11 and random.random() < 0.30 else 1
    return "普通宝箱", n


def _roll_equip_quality(layer):
    if layer <= 2:
        probs = (0.80, 0.18, 0.02)
    elif layer <= 5:
        probs = (0.60, 0.33, 0.07)
    elif layer <= 10:
        probs = (0.35, 0.50, 0.15)
    else:
        probs = (0.15, 0.50, 0.35)
    r, acc = random.random(), 0.0
    for q, p in zip(QUALITIES, probs):
        acc += p
        if r < acc:
            return q
    return QUALITIES[0]


def _equip_pool(layer):
    """按层数限制可掉落的装备档次，避免 1 层就爆盘古幡"""
    if layer <= 10:
        cap = 15
    elif layer <= 20:
        cap = 30
    elif layer <= 30:
        cap = 60
    elif layer <= 40:
        cap = 120
    elif layer <= 50:
        cap = 250
    elif layer <= 60:
        cap = 450
    elif layer <= 80:
        cap = 800
    else:
        cap = 10 ** 9
    pool = [n for n, d in EQUIPMENT.items()
            if d[6] != "钻石" or int(d[5]) <= cap]
    return pool or ["木剑"]


def _pending_brief(p):
    parts = []
    for k in ("铜币", "经验", "金币", "钻石", "下品灵石", "中品灵石", "上品灵石"):
        v = int(p.get(k, 0) or 0)
        if v:
            parts.append(f"{k}+{fmt_num(v)}")
    for field, n in (p.get("宝箱") or {}).items():
        if n:
            parts.append(f"{_chest_label(field)}×{fmt_num(n)}")
    for name, q in (p.get("装备") or []):
        parts.append(f"{name}·{QUALITY_TAG.get(q, q)}")
    return "、".join(parts) if parts else "无"


def _chest_label(field):
    for c in CHEST_BY_NAME.values():
        if c["field"] == field:
            return c["name"]
    return field


def _grant(user, p):
    """把暂存奖励真正发放到账户"""
    for k in ("铜币", "经验", "金币", "钻石", "下品灵石", "中品灵石", "上品灵石"):
        v = int(p.get(k, 0) or 0)
        if v:
            user[k] = int(user.get(k, 0) or 0) + v
    for field, n in (p.get("宝箱") or {}).items():
        n = int(n or 0)
        if n > 0:
            user[field] = int(user.get(field, 0) or 0) + n
    for name, q in (p.get("装备") or []):
        add_equipment(user, name, q, 1)


def _prune_stash(p, ratio):
    """按保留比例（0~1）随机裁掉一部分暂存，返回裁后的副本；原 p 不变"""
    out = {}
    for k in ("铜币", "经验", "金币", "钻石", "下品灵石", "中品灵石", "上品灵石"):
        v = int(p.get(k, 0) or 0)
        if v > 0:
            # 数值型：打 ratio 折扣，但随机浮动 ±20%
            r = ratio + random.uniform(-0.20, 0.20)
            vv = max(0, int(v * max(0.1, min(1.0, r))))
            if vv > 0:
                out[k] = vv
    out_boxes = {}
    for field, n in (p.get("宝箱") or {}).items():
        n = int(n or 0)
        if n > 0:
            # 宝箱：每箱保留概率 ratio
            keep = sum(1 for _ in range(n) if random.random() < ratio)
            if keep > 0:
                out_boxes[field] = keep
    if out_boxes:
        out["宝箱"] = out_boxes
    out_equip = []
    for name, q in (p.get("装备") or []):
        if random.random() < ratio:
            out_equip.append((name, q))
    if out_equip:
        out["装备"] = out_equip
    return out


def _diff_stash(orig, kept):
    """orig 和 kept 的差集（被夺走的部分）"""
    out = {}
    for k in ("铜币", "经验", "金币", "钻石", "下品灵石", "中品灵石", "上品灵石"):
        ov = int(orig.get(k, 0) or 0)
        kv = int(kept.get(k, 0) or 0)
        if ov - kv > 0:
            out[k] = ov - kv
    out_boxes = {}
    for field, n in (orig.get("宝箱") or {}).items():
        n = int(n or 0)
        kn = int((kept.get("宝箱") or {}).get(field, 0) or 0)
        if n - kn > 0:
            out_boxes[field] = n - kn
    if out_boxes:
        out["宝箱"] = out_boxes
    orig_e = list(orig.get("装备") or [])
    kept_e = list(kept.get("装备") or [])
    # 按件数差（简化处理）
    lost_cnt = len(orig_e) - len(kept_e)
    if lost_cnt > 0:
        out["装备"] = orig_e[:lost_cnt]
    return out


# ============ 路线与事件 ============
def _make_route(kind, layer):
    """按路线类型造一条路线"""
    if kind == "魔物":
        if random.random() < min(0.40, 0.10 + layer * 0.02):
            return {"类型": "魔物", "名称": DUNGEON_ELITE_PREFIX + random.choice(DUNGEON_MOBS),
                    "精英": True}
        return {"类型": "魔物", "名称": random.choice(DUNGEON_MOBS), "精英": False}
    return {"类型": kind, "名称": random.choice(_ROUTE_POOLS[kind])}


def _make_routes(d, layer):
    """每步掷 2~4 条（平均 3 条）不同类型的路线，至少留一条非战斗路线"""
    kinds = [k for k, _ in _ROUTE_WEIGHTS]
    weights = [w for _, w in _ROUTE_WEIGHTS]
    count = random.choice([2, 3, 3, 4])
    picked = []
    for _ in range(count):
        for _attempt in range(6):
            kind = random.choices(kinds, weights)[0]
            # 同类只保留一条（魔物可以多只）
            if kind == "魔物" or kind not in picked:
                picked.append(kind)
                break
    if not any(k in ("休息", "探索", "秘宝") for k in picked):
        picked[random.randrange(len(picked))] = random.choice(["休息", "探索"])
    routes = [_make_route(k, layer) for k in picked]
    # 一半概率保证本次至少有一处休息点（替换而不是追加，保证步数分布不变）
    if routes and random.random() < 0.50 and not any(r["类型"] == "休息" for r in routes):
        routes[random.randrange(len(routes))] = _make_route("休息", layer)
    # 捡到钥匙后的第 2~3 步，大概率刷出一扇锁门
    key_step = d.get("钥匙步")
    if d.get("钥匙") and key_step and routes:
        gap = int(d.get("步", 0)) - int(key_step)
        if gap in (2, 3) and not any(r["类型"] == "锁门" for r in routes):
            if random.random() < (0.75 if gap == 2 else 0.85):
                routes[random.randrange(len(routes))] = _make_route("锁门", layer)
    d["路线"] = routes
    d["路人"] = None
    d["已侦察步"] = None


def _finish_step(user, d, layer, cost=1):
    """本步事件结束：扣行动点；用满 9 点起判定 BOSS。
    行动点耗尽仍未遇到 BOSS → 体力耗尽，本次副本失败。
    第 50 层起每步受深渊压制扣 1 血，返回压制话术（无压制时返回 ""）"""
    d["已用"] = int(d.get("已用", 0)) + cost
    d["行动点"] = max(0, int(d.get("行动点", d.get("行动点上限", DUNGEON_ACTIONS))) - cost)
    oppress_tip = ""
    if layer >= DUNGEON_OPPRESS_START and d.get("血量", 0) > 0:
        d["血量"] = max(0, int(d.get("血量", 0)) - DUNGEON_OPPRESS_DMG)
        oppress_tip = random.choice(OPPRESS_FLAVOR)
    if d["已用"] >= DUNGEON_BOSS_START:
        chance = min(1.0, DUNGEON_BOSS_CHANCE
                     + DUNGEON_BOSS_CHANCE_STEP * (d["已用"] - DUNGEON_BOSS_START))
        if random.random() < chance:
            _spawn_fight(d, layer, "BOSS")
            return oppress_tip
    if d["行动点"] <= 0:
        # 体力耗尽仍未遇到 BOSS：本次副本失败
        d["结束文案"] = _fail(user, d, "体力耗尽，还没见到本层 BOSS 就倒在了半路上")
        return oppress_tip
    d["步"] += 1
    _make_routes(d, layer)
    return oppress_tip


def _dungeon_boss_tier(layer):
    """按层数决定本层 BOSS 的强度层级（只影响名字与称号，数值仍按层数公式）"""
    if layer <= 10:
        return 1
    if layer <= 20:
        return 2
    if layer <= 30:
        return 3
    if layer <= 40:
        return 4
    if layer <= 50:
        return 5
    if layer <= 60:
        return 6
    if layer < DUNGEON_SUPER_START:
        return 6
    # 80 层起：8 阶最多 15%，7 阶最多 40%，其余为 1~6 阶的词条变种
    step = layer - DUNGEON_SUPER_START
    p8 = min(DUNGEON_T8_RATE_CAP, DUNGEON_T8_RATE_BASE + DUNGEON_T8_RATE_STEP * step)
    p7 = min(DUNGEON_T7_RATE_CAP, DUNGEON_T7_RATE_BASE + DUNGEON_T7_RATE_STEP * step)
    r = random.random()
    if r < p8:
        return 8
    if r < p8 + p7:
        return 7
    return random.randint(1, 6)


_DUNGEON_BOSS_SPEED_BASES = [
    (5, 15), (15, 25), (25, 35), (35, 50),
    (50, 70), (70, 95), (95, 130), (130, 180),
]


def _dungeon_boss_speed(tier):
    lo, hi = _DUNGEON_BOSS_SPEED_BASES[min(max(tier, 1) - 1, 7)]
    return random.randint(lo, hi) + random.randint(0, 10)


def _affix_candidates(name):
    """该 BOSS 能吃的专属词条（按标签适配）"""
    tags = boss_tags(name or "")
    if not tags:
        return []
    return [a for a, cfg in DUNGEON_AFFIXES.items()
            if cfg.get("适配") and (cfg["适配"] & tags)]


def _dungeon_boss_affix(layer, name=None, force=False):
    """给 BOSS 选词条：优先适配专属词条，没有合适的才用通用词条

    force=True 表示高层必带词条（1~6 阶变种）
    """
    fit = _affix_candidates(name)
    if force:
        if fit and random.random() < 0.75:
            return random.choice(fit)
        return random.choice(fit or list(DUNGEON_AFFIXES))
    if layer < DUNGEON_AFFIX_START:
        return None
    chance = min(DUNGEON_AFFIX_CAP,
                 DUNGEON_AFFIX_BASE + DUNGEON_AFFIX_STEP * (layer - DUNGEON_AFFIX_START))
    if random.random() < chance:
        if fit and random.random() < 0.70:
            return random.choice(fit)
        return random.choice(list(DUNGEON_AFFIXES))
    return None


def _spawn_fight(d, layer, kind):
    mult_hp = {"小怪": 0.30, "精英": 0.70, "BOSS": 1.0}[kind]
    mult_atk = {"小怪": 0.70, "精英": 0.90, "BOSS": 1.0}[kind]
    mult_def = {"小怪": 0.6, "精英": 0.8, "BOSS": 1.0}[kind]
    special_cfg = None
    tier = None
    affix = None
    if kind == "BOSS":
        tier = _dungeon_boss_tier(layer)
        name = pick_boss_in_tier(random, tier)
        base_name = name
        if tier >= 7:
            # 超阶 / 超限：血量无限（8 阶攻击也无限），不再叠词条
            special_cfg = None
        else:
            special_cfg = BOSS_SPECIAL.get(name) if boss_is_special(name) else None
            # 普通层特殊 BOSS 不叠词条（机制已经够狠了）；
            # 80 层起一律是 1~6 阶词条变种，特殊 BOSS 也不例外
            if not special_cfg or layer >= DUNGEON_SUPER_START:
                affix = _dungeon_boss_affix(
                    layer, name, force=layer >= DUNGEON_SUPER_START)
    elif kind == "精英":
        name = "精英·" + random.choice(DUNGEON_MOBS)
        base_name = name
    else:
        name = random.choice(DUNGEON_MOBS)
        base_name = name
    # 数值永远按层数公式算，层级只换名字
    base_hp = _layer_boss_hp(layer) * mult_hp
    hp = max(30, int(base_hp * random.uniform(0.95, 1.05)))
    base_center = max(12, int(base_hp * _boss_atk_ratio(layer)))
    center = max(3, int(base_center * mult_atk))
    lo = max(1, int(center * 0.8))
    hi = max(lo + 1, int(center * 1.2))
    elem_rate = 0.35 if kind == "BOSS" else (0.25 if kind == "精英" else 0.15)
    elem = (boss_fixed_elem(name) or rand_element(element_rate=elem_rate)) if kind == "BOSS" \
        else rand_element(element_rate=elem_rate)
    defense = int(layer * 2.5 * mult_def)
    # 词条属性修正（在原有层数数值上放大）
    if affix:
        a = DUNGEON_AFFIXES[affix]
        hp = max(30, int(hp * a.get("血量", 1.0)))
        center = max(3, int(center * a.get("攻击", 1.0)))
        defense = int(defense * a.get("防御", 1.0))
        lo, hi = max(1, int(center * 0.8)), max(lo + 1, int(center * 1.2))
        prefix = affix
        if a.get("编号"):
            # 克隆试验体：随机数字 + 字母编号，每只都是不同批次
            code = "".join(random.choice("0123456789ABCDEFGHJKLMNPQRSTUVWXYZ")
                           for _ in range(4))
            prefix = f"{affix}-{code}"
        name = f"{prefix}-{name}"
    # 怪物速度：BOSS 按阶位取，精英/小怪按层派生并低于同阶 BOSS
    if kind == "BOSS":
        mob_speed = _dungeon_boss_speed(tier)
    else:
        base_speed = _dungeon_boss_speed(_dungeon_boss_tier(layer))
        mob_speed = max(3, int(base_speed * (0.75 if kind == "精英" else 0.45)))
    # 独特性：以该阶参考属性为基准做乘数调整（不再硬设绝对值）
    arch = boss_archetype(base_name) if kind == "BOSS" else None
    if arch:
        m = BOSS_ARCHETYPES.get(arch) or BOSS_ARCHETYPES["均衡"]
        hp = max(30, int(hp * m["血量"]))
        lo = max(1, int(lo * m["攻击"]))
        hi = max(lo + 1, int(hi * m["攻击"]))
        defense = max(1, int(defense * m["防御"]))
        mob_speed = max(1, int(mob_speed * m["速度"]))
    if kind == "BOSS":
        # 防御硬上限：血量的 20%（副本防御本就远低于此，这里兜底防止词条/原型叠爆）
        defense = min(defense, max(1, int(hp * 0.20)))
        # 攻击封顶：不超过自身血量的 40%
        atk_cap = max(1, int(hp * 0.40))
        hi = min(hi, atk_cap)
        lo = min(lo, hi)
    # 词条「剥壳 / 血胎 / 血海」：防御归零（原型乘数与防御上限都不能把它抬回来）
    if affix and float(DUNGEON_AFFIXES[affix].get("防御", 1)) <= 0:
        defense = 0
    mob = {
        "名称": name, "原名": base_name, "类型": kind, "五行": elem,
        "血量": hp, "总血量": hp,
        "攻低": lo, "攻高": hi,
        "防": defense, "层": layer, "速度": mob_speed,
    }
    if arch:
        mob["原型"] = arch
    if affix:
        mob["词条"] = affix
        mob["词条回合"] = 0
    if special_cfg:
        mob["特殊"] = True
        mob["特殊配置"] = special_cfg
        mob["锁血过"] = False
        mob["复活过"] = False
        mob["秒杀过"] = False
    if tier is not None:
        # 阶数显示用 BOSS 自身定位（无惨就是 4 阶），不跟着副本层数虚标
        mob["等级"] = boss_tier(base_name) if base_name in BOSS_BY_TIER_FLAT else tier
    if tier is not None and tier >= 7:
        # 7 阶起血量无限：正面战斗永远打不死；8 阶连攻击都是无限
        mob["无限血"] = True
        if tier >= 8:
            mob["无限攻"] = True
    d["战斗"] = mob
    d["路线"] = []


def _true_dmg_rate(layer):
    """该层怪物的真伤占比（从总伤害中切出一部分，完全忽略玩家防御和减伤）"""
    if layer < DUNGEON_TRUE_DMG_START:
        return 0.0
    return min(DUNGEON_TRUE_DMG_CAP,
               (layer - DUNGEON_TRUE_DMG_START + 1) * DUNGEON_TRUE_DMG_PER_LAYER)


def _tier8_erase(user, d, mob):
    """超限 BOSS：做出任何选择前，都可能被直接抹除；返回失败文案或 None"""
    if int(mob.get("等级") or 0) < 8:
        return None
    if random.random() >= DUNGEON_T8_INSTAKILL:
        return None
    d["血量"] = 0
    name = mob.get("原名") or mob["名称"]
    line = boss_dialogue(name, "击杀")
    return (f"💀 你刚做出决定，【{mob['名称']}】的目光已经落了下来——\n"
            + (f"💬 {line}\n" if line else "")
            + "你连选择的动作都没做完，就从这条时间线上消失了。\n"
            + _fail(user, d, "被超限 BOSS 直接抹除"))


def _fight_unwinnable(user, d, mob):
    """7/8 阶 BOSS：属性深不可测，任何攻击行为都会被直接抹杀（无确认、无概率）"""
    name = mob["名称"]
    base = mob.get("原名") or name
    tier = int(mob.get("等级") or 7)
    kill_line = boss_dialogue(base, "击杀")
    mask = boss_stat_mask(name, tier)
    # 克隆体血量/防御显示真实低数值；其余 7 阶与 8 阶全部 ???
    if "血量" in mask:
        hp_txt = "???"
    elif base == "瑞克·桑切斯(克隆体)":
        hp_txt = fmt_num(mob.get("总血量") or 0)
    else:
        hp_txt = "???"
    atk_txt = "???" if "攻击" in mask else fmt_num(mob["攻高"])
    def_txt = "???" if "防御" in mask else fmt_num(mob["防"])
    head = (f"⚔️ 【{name}】（{mob['类型']}）\n"
            f"  血量 {hp_txt} · 攻 {atk_txt} · 防 {def_txt}\n")
    d["血量"] = 0
    return head + (f"  💬 {kill_line}\n" if kill_line else "") + (
        f"  💀 你刚抬起手，【{name}】的目光扫过——"
        "你的存在被直接从这条时间线上抹掉了。\n"
        + _fail(user, d, "挑衅超阶存在，被直接抹杀", last_words=kill_line))


def _fight(user, d, cont=False):
    """自动结算一整场战斗，返回发言文本（含特殊 BOSS 锁血/复活/秒杀机制）

    cont=True 表示复活/锁血后的续战：不重新播放“BOSS 登场”，避免看起来像换了只满血 BOSS。
    """
    s = equip_stats(user)
    from plugins.speed import edges as _speed_edges
    eff = equip_effects(user)
    # —— 灵宠 PVE 加成（不写入 equip_stats，PVP 不吃）——
    from plugins.pet import pet_pve_bonus
    from plugins.pet_data import ACTIVE_TRIGGER_RATE
    pet_b = pet_pve_bonus(user)
    ps = pet_b["stats"]
    for _k in ("攻击", "防御", "生命", "暴击", "暴伤", "速度", "穿透"):
        s[_k] += int(ps.get(_k, 0))
    if pet_b["element_match"]:
        # 五行匹配：攻/防/生/暴/暴伤 +5%
        for _k in ("攻击", "防御", "生命", "暴击", "暴伤"):
            s[_k] = int(s[_k] * 1.05)
    pet_passive = pet_b["passive"]          # (name, val) or None
    pet_active = pet_b["active"]            # (name, level) or None
    pet_revived = False                     # 复活被动每场一次

    # —— 献祭灵宠 buff（临时，本层内有效；进入下一层时清除）——
    sacrifice_buff = d.get("献祭buff") or {}
    mob = d["战斗"]
    if mob.get("无限血"):
        return _fight_unwinnable(user, d, mob)
    if sacrifice_buff:
        # 按稀有度给予的属性倍率：直接放大对应属性（攻/防/爆伤/速度/穿透）
        for _stat, _key in (("攻击", "攻击倍率"), ("防御", "防御倍率"),
                            ("暴伤", "爆伤倍率"), ("速度", "速度倍率"),
                            ("穿透", "穿透倍率")):
            _mult = float(sacrifice_buff.get(_key, 0) or 0)
            if _mult > 1.0:
                s[_stat] = int(s[_stat] * _mult)
    start_hp = mob["血量"]                  # 战斗开始时的怪物血量（用于头部展示，避免显示战后残血）
    max_hp = d["血上限"]
    hp = d["血量"]
    lv = level_of(user)
    protected = lv < DUNGEON_NEWBIE_LEVEL        # 新手保护：5 级以下全程有效
    atk = (s["攻击"] + 10 + lv * 2) if protected else max(1, s["攻击"])
    # 携带位灵宠：给副本输出一点加成（稀有度 + 亲密，最多 +12%）
    from plugins.pet import PET_BOND_LAZY, pet_bond, pet_carry_bonus, pet_hit_mult
    carry_bonus = pet_carry_bonus(user)
    if carry_bonus > 0:
        atk = int(atk * (1 + carry_bonus))
    crit_chance = min(CRIT_CAP, s["暴击"])
    p_elem = user.get("五行属性", "") or ""
    m_elem = mob.get("五行", "普通")
    p2m_mult = element_mult(p_elem, m_elem, s.get("五行精通", 0.0))
    m2p_mult = element_mult(m_elem, p_elem, 0.0)   # BOSS 侧无精通，传 0.0
    pierce = int(s.get("穿透", 0) or 0)            # 固定穿透真伤
    true_rate = _true_dmg_rate(d.get("层", 1))
    special_cfg = mob.get("特殊配置") if mob.get("特殊") else None
    affix_cfg = DUNGEON_AFFIXES.get(mob.get("词条")) if mob.get("词条") else None
    heal_mult = 1.0 - (affix_cfg.get("禁疗", 0) if affix_cfg else 0)

    def _heal(v):
        """玩家治疗量（受词条「禁疗者」影响）"""
        return max(0, int(v * heal_mult))

    if affix_cfg and affix_cfg.get("真伤"):
        true_rate = min(0.90, true_rate + affix_cfg["真伤"])
    # —— 献祭速度加成：速度高于怪物时提升闪避反击的概率（封顶 50%）——
    speed_dodge = 0.0
    if sacrifice_buff:
        _mob_speed = int(mob.get("速度") or 0)
        if _mob_speed > 0:
            _ratio = s["速度"] / _mob_speed
            speed_dodge = max(0.0, min(0.5, (_ratio - 1.0) * 0.25))
    logs, rounds, dealt, taken_total = [], 0, 0, 0
    while mob["血量"] > 0 and hp > 0 and rounds < DUNGEON_MAX_ROUNDS:
        rounds += 1
        # —— 词条「狂暴」：每 5 回合攻击 +10% ——
        if affix_cfg and affix_cfg.get("狂暴步长") and rounds % 5 == 0:
            step = affix_cfg["狂暴步长"]
            mob["攻低"] = int(mob["攻低"] * (1 + step))
            mob["攻高"] = int(mob["攻高"] * (1 + step))
            mob["词条回合"] = rounds
        # —— 词条：成长 / 超频 / 定时回血 / 低血狂暴 / 平行宇宙阶段 ——
        if affix_cfg:
            grow = affix_cfg.get("成长")
            if grow and rounds % grow["N"] == 0:
                mob["攻低"] = max(1, int(mob["攻低"] * grow["攻击"]))
                mob["攻高"] = max(1, int(mob["攻高"] * grow["攻击"]))
            oc = affix_cfg.get("超频")
            if oc and rounds % oc["N"] == 0:
                mob["攻低"] = max(1, int(mob["攻低"] * oc["攻击"]))
                mob["攻高"] = max(1, int(mob["攻高"] * oc["攻击"]))
                self_cost = max(1, int(mob["总血量"] * oc["自损"]))
                mob["血量"] = max(0, mob["血量"] - self_cost)
                if rounds <= 3:
                    logs.append(f"  ⚡ 超频过载：它烧掉自身 {fmt_num(self_cost)} 点血量换取攻击")
            timed_heal = affix_cfg.get("每N回血")
            if timed_heal and rounds % timed_heal["N"] == 0 and mob["血量"] > 0:
                mh = max(1, int(mob["总血量"] * timed_heal["比例"]))
                mob["血量"] = min(mob["总血量"], mob["血量"] + mh)
            rage = affix_cfg.get("低血狂暴")
            if (rage and not mob.get("低血狂暴过")
                    and mob["血量"] <= mob["总血量"] * rage["阈值"]):
                mob["攻低"] = max(1, int(mob["攻低"] * rage["攻击"]))
                mob["攻高"] = max(1, int(mob["攻高"] * rage["攻击"]))
                mob["低血狂暴过"] = True
                logs.append(f"  🩸 【{mob['名称']}】进入狂暴状态，攻击大幅提升")
            phase = affix_cfg.get("阶段")
            if (phase and not mob.get("阶段过")
                    and mob["血量"] <= mob["总血量"] * phase["阈值"]):
                mob["攻低"] = max(1, int(mob["攻低"] * phase["攻击"]))
                mob["攻高"] = max(1, int(mob["攻高"] * phase["攻击"]))
                mob["防"] = int(mob["防"] * phase["防御"])
                mob["阶段过"] = True
                logs.append(f"  🌌 【{mob['名称']}】切换到了另一个平行宇宙的形态")
        dmg = atk + random.randint(1, max(2, atk // 5))
        # —— 速度：先手 / 闪避 / 连击（两个方向分别算，谁快谁占便宜）——
        _p_first, _p_dodge, _p_combo = _speed_edges(s.get("速度", 0),
                                                    int(mob.get("速度") or 0))
        _m_first, _m_dodge, _m_combo = _speed_edges(int(mob.get("速度") or 0),
                                                    s.get("速度", 0))
        if rounds == 1 and _m_first > 0 and random.random() < _m_first:
            dmg = 0
            logs.append(f"  🏃 【{mob['名称']}】速度压制，抢先出手——这一回合你没打出去")
        # —— 灵宠被动「破甲」：无视敌人部分防御 ——
        mob_def = mob["防"]
        if pet_passive and pet_passive[0] == "破甲":
            mob_def = int(mob_def * (1 - pet_passive[1]))
        if mob_def > 0:
            dmg = max(1, dmg - mob_def)
        crit = random.random() * 100 < crit_chance
        if crit:
            dmg = int(dmg * weapon_crit_mult(s["暴伤"]))
        if p2m_mult != 1.0:
            dmg = max(1, int(dmg * p2m_mult))
        if eff["增伤"] > 0:
            dmg = max(1, int(dmg * (1 + eff["增伤"])))
        # —— 词条：减伤 / 共生 / 闪避 ——
        if affix_cfg:
            cut = affix_cfg.get("玩家伤害降低") or 0
            sym = affix_cfg.get("共生")
            if sym and mob["血量"] <= mob["总血量"] * sym["阈值"]:
                cut = max(cut, sym["减伤"])
            if cut:
                dmg = max(1, int(dmg * (1 - cut)))
            if affix_cfg.get("闪避") and random.random() < affix_cfg["闪避"]:
                dmg = 0
                if rounds <= 3:
                    logs.append(f"  🌫️ 你的攻击穿过残影，被【{mob['名称']}】闪开了")
        # —— 速度闪避：怪物比你快时，普通攻击也会被躲开 ——
        if dmg > 0 and _m_dodge > 0 and random.random() < _m_dodge:
            dmg = 0
            if rounds <= 3:
                logs.append(f"  🌫️ 【{mob['名称']}】身法太快，你的攻击落空了")
        mob["血量"] = max(0, mob["血量"] - dmg)
        # —— 固定穿透：加在主伤害尾段，不被暴击/五行/增伤影响 ——
        if pierce > 0:
            mob["血量"] = max(0, mob["血量"] - pierce)
            dealt += pierce
            if rounds <= 3:
                logs.append(f"  🗡️ 穿透无视防御 +{pierce} 真伤")
        dealt += dmg
        # —— 速度连击：你比怪物快时，有机会追击一次 ——
        if _p_combo > 0 and dmg > 0 and mob["血量"] > 0 and random.random() < _p_combo:
            extra = max(1, int(dmg * 0.6))
            mob["血量"] = max(0, mob["血量"] - extra)
            dealt += extra
            if rounds <= 3:
                logs.append(f"  💨 速度优势追击，追加 {fmt_num(extra)} 点伤害")
        # —— 出战灵宠追击：亲密越高，补刀越狠（攻击的 15%~30%）——
        if mob["血量"] > 0:
            _pet = user.get("灵宠")
            if isinstance(_pet, dict) and pet_bond(_pet) >= PET_BOND_LAZY:
                bond_hit = max(1, int(atk * pet_hit_mult(_pet)))
                mob["血量"] = max(0, mob["血量"] - bond_hit)
                dealt += bond_hit
                if rounds <= 3:
                    logs.append(f"  🐾 【{_pet.get('名称')}】趁势补了一口，"
                                f"{fmt_num(bond_hit)} 点伤害")
        # —— 灵宠主动技能：玩家攻击时 40% 发动，每回合最多一次 ——
        active_extra = ""
        pet_act_red = 0.0      # 每回合重置，未触发时不能沿用上一回合的值
        if pet_active and random.random() < ACTIVE_TRIGGER_RATE:
            from plugins.pet_data import active_values
            a_effect, alv, a_mult, a_disp = pet_active
            choice = a_effect
            if a_effect == "混沌":
                choice = random.choice(["烈焰弹", "回春", "岩甲", "金刃", "水幕"])
            v = active_values(choice, alv, a_mult)
            tag = a_disp if a_effect != "混沌" else f"🌀{a_disp}·{choice}"
            if choice == "烈焰弹":
                ed = max(1, int(atk * v["伤害"]))
                mob["血量"] = max(0, mob["血量"] - ed)
                dealt += ed
                active_extra = f"🔥{tag}+{fmt_num(ed)}"
            elif choice == "回春":
                hl = _heal(max(1, int(max_hp * v["回血"])))
                hp = min(max_hp, hp + hl)
                active_extra = f"🌿{tag}+{fmt_num(hl)}"
            elif choice == "岩甲":
                # 本回合减伤，标记到 taken 计算前
                pet_act_red = v["减伤"]
                active_extra = f"⛰️{tag}"
            elif choice == "金刃":
                # 破防：按敌人防御造成额外真实伤害；本次暴击同样吃暴伤倍率
                ed = max(1, int(mob["防"] * v["破防"]))
                if crit:
                    ed = max(1, int(ed * weapon_crit_mult(s["暴伤"])))
                mob["血量"] = max(0, mob["血量"] - ed)
                dealt += ed
                active_extra = f"⚔️{tag}+{fmt_num(ed)}"
            else:  # 水幕
                hl = _heal(max(1, int(max_hp * v["回血"])))
                hp = min(max_hp, hp + hl)
                pet_act_red = v["减伤"]
                active_extra = f"💧{tag}+{fmt_num(hl)}"
        else:
            pet_act_red = 0.0
        # —— 词条「荆棘」：你打它多少，就反弹多少真伤给你 ——
        if affix_cfg and affix_cfg.get("反伤") and hp > 0 and dmg > 0:
            thorn = max(1, int(dmg * affix_cfg["反伤"]))
            hp = max(0, hp - thorn)
            taken_total += thorn
            if rounds <= 3:
                logs.append(f"  🌵 荆棘反噬：你被反弹 {fmt_num(thorn)} 点真伤")
        # —— 特殊 BOSS 锁血：血量到 1 时锁一次（回满 99%）——
        if (special_cfg and special_cfg.get("锁血")
                and not mob.get("锁血过") and mob["血量"] <= 0):
            mob["血量"] = max(1, int(mob["总血量"] * 0.99))
            mob["锁血过"] = True
            logs.append(
                f"  ⚠️ 【{mob['名称']}】血量锁在 1 点——"
                f"它睁开了眼睛，血量瞬间回到 {fmt_num(mob['血量'])}！"
                f"（这是它的锁血机制，下一次需要战力是它的 2 倍才能真正击杀）")
        if eff["吸血"] > 0 and dmg > 0:
            hp = min(max_hp, hp + _heal(max(1, int(dmg * eff["吸血"]))))
        # —— 灵宠被动「吸血」：额外吸血 ——
        if pet_passive and pet_passive[0] == "吸血" and dmg > 0:
            hp = min(max_hp, hp + _heal(max(1, int(dmg * pet_passive[1]))))
        # —— 灵宠被动「燃烧/中毒」：每回合对敌人造成持续伤害 ——
        if pet_passive and pet_passive[0] in ("燃烧", "中毒") and mob["血量"] > 0:
            dot = max(1, int(atk * pet_passive[1]))
            mob["血量"] = max(0, mob["血量"] - dot)
            dealt += dot
        # —— 特殊 BOSS 秒杀率：攻击玩家前，判定一次秒杀（无视防御和减伤）——
        instakilled = False
        dodged = False
        true_taken = 0
        if (special_cfg and special_cfg.get("秒杀率", 0) > 0
                and not mob.get("秒杀过")
                and random.random() < special_cfg["秒杀率"]):
            hp = 0
            mob["秒杀过"] = True
            taken = max_hp  # 直接秒杀，伤害算满血
            taken_total += taken
            instakilled = True
            logs.append(f"  💀 {random.choice([
                '【{name}】看了你一眼，你感觉自己已经死了……',
                '【{name}】没动手，你自己先躺下了。',
                '【{name}】轻轻一笑，你发现血条直接空了。',
                '你还没看清【{name}】出的是什么招，血条已经见底。',
                '【{name}】：我还没用力，你就倒下了。',
                '你试图闪避，【{name}】：闪得掉算我输。',
                '死亡来得比你想的还突然——甚至连疼都没感觉到。',
                '【{name}】的眼神比拳头还致命，你当场失去意识。',
                '你还在数它有几根毛，【{name}】已经数完你有几条命了。',
            ]).format(name=mob['名称'])}（秒杀：{fmt_num(hp)}→0，无视所有防御）")
        else:
            _dodge_rate = min(1.0, float(eff["闪避"] or 0) + speed_dodge + _p_dodge)
            if _dodge_rate > 0 and random.random() < _dodge_rate:
                dodged = True
                taken = 0
                if rounds <= 3:
                    if speed_dodge > float(eff["闪避"] or 0):
                        logs.append("  💨 献祭带来的速度优势，你抢先闪开了这次反击")
                    else:
                        logs.append("  💨 幻影铃生效，你闪开了这次反击")
            else:
                raw_taken = max(0, random.randint(mob["攻低"], mob["攻高"]))
                true_taken = int(raw_taken * true_rate)
                normal_base = raw_taken - true_taken
                normal_taken = max(0, normal_base - s["防御"] // 2)
                if m2p_mult != 1.0:
                    normal_taken = max(0, int(normal_taken * m2p_mult))
                    true_taken = max(0, int(true_taken * m2p_mult))
                if eff["减伤"] > 0:
                    normal_taken = max(0, int(normal_taken * (1 - eff["减伤"])))
                # —— 灵宠被动「减伤/护盾」与主动「岩甲/水幕」减伤 ——
                pet_red = 0.0
                if pet_passive and pet_passive[0] in ("减伤", "护盾"):
                    pet_red = max(pet_red, pet_passive[1])
                if pet_act_red > 0:
                    pet_red = min(0.8, pet_red + pet_act_red)
                if pet_red > 0:
                    normal_taken = max(0, int(normal_taken * (1 - pet_red)))
                # —— 词条「铁壁」：额外固定减伤 ——
                if affix_cfg and affix_cfg.get("减伤"):
                    normal_taken = max(0, int(normal_taken * (1 - affix_cfg["减伤"])))
                taken = normal_taken + true_taken
                hp = max(0, hp - taken)
                taken_total += taken
                # —— 速度连击：怪物比你快时，反击有机会追加一段 ——
                if _m_combo > 0 and hp > 0 and random.random() < _m_combo:
                    extra_taken = max(1, int(taken * 0.6))
                    hp = max(0, hp - extra_taken)
                    taken += extra_taken
                    taken_total += extra_taken
                    if rounds <= 3:
                        logs.append(f"  💨 【{mob['名称']}】速度优势追击，"
                                    f"追加 {fmt_num(extra_taken)} 点伤害")
                # —— 词条「嗜血」：BOSS 把造成的伤害吸回自身 ——
                if affix_cfg and affix_cfg.get("吸血") and mob["血量"] > 0:
                    suck = max(1, int(taken * affix_cfg["吸血"]))
                    mob["血量"] = min(mob["总血量"], mob["血量"] + suck)
        # —— 词条：异端审判 / 瘟疫 / 噬魂 / 残响 ——
        if affix_cfg and not instakilled and hp > 0:
            judge = affix_cfg.get("审判")
            if judge and rounds % judge["N"] == 0:
                jd = max(1, int(max_hp * judge["真伤"]))
                hp = max(0, hp - jd)
                taken_total += jd
                if rounds <= 3:
                    logs.append(f"  ⚖️ 异端审判落下，你受到 {fmt_num(jd)} 点真伤")
            plague = affix_cfg.get("疫病")
            if plague:
                pd = max(1, int(max_hp * plague))
                hp = max(0, hp - pd)
                taken_total += pd
            soul = affix_cfg.get("噬魂")
            if soul and mob["血量"] > 0:
                sd = max(1, int(max_hp * soul))
                hp = max(0, hp - sd)
                taken_total += sd
                mob["血量"] = min(mob["总血量"], mob["血量"] + sd)
            echo = affix_cfg.get("残响")
            if echo and rounds % echo["N"] == 0 and taken > 0:
                ed = max(1, int(taken * echo["倍率"]))
                hp = max(0, hp - ed)
                taken_total += ed
                if rounds <= 3:
                    logs.append(f"  🔁 残响回荡，你又承受了 {fmt_num(ed)} 点伤害")
        # 反伤（秒杀跳过反伤；玩家这一回合已经倒下也不结算，避免死后反伤补刀）
        if eff["反伤"] > 0 and not instakilled and not dodged and hp > 0:
            refl = max(1, int(max(0, taken) * eff["反伤"]))
            mob["血量"] = max(0, mob["血量"] - refl)
            dealt += refl
        # —— 灵宠被动「反伤」：额外反弹 ——
        if pet_passive and pet_passive[0] == "反伤" and not instakilled and not dodged and hp > 0:
            refl2 = max(1, int(max(0, taken) * pet_passive[1]))
            mob["血量"] = max(0, mob["血量"] - refl2)
            dealt += refl2
        if protected and hp > 0 and not instakilled:
            hp = min(max_hp, hp + _heal(max(1, int(max_hp * 0.05))))
        # —— 饰品「回春玉佩」：每回合回复最大生命 ——
        if eff["回血"] > 0 and hp > 0:
            hp = min(max_hp, hp + _heal(max(1, int(max_hp * eff["回血"]))))
        # —— 灵宠被动「回血」：每回合回复最大生命 ——
        if pet_passive and pet_passive[0] == "回血" and hp > 0:
            hp = min(max_hp, hp + _heal(max(1, int(max_hp * pet_passive[1]))))
        # —— 灵宠被动「复活」：死亡时以一定血量复活（每场一次）——
        if (pet_passive and pet_passive[0] == "复活"
                and not pet_revived and hp <= 0 and not instakilled):
            hp = max(1, int(max_hp * pet_passive[1]))
            pet_revived = True
            if rounds <= 3:
                logs.append(f"  ✨ 灵宠复活生效，你以 {fmt_num(hp)} 血量站了起来！")
        # —— 词条「再生」：回复本回合受到伤害的 50%，上限最大血量 10% ——
        if affix_cfg and affix_cfg.get("回血") and mob["血量"] > 0:
            cap = int(mob["总血量"] * affix_cfg.get("回血上限", 1.0))
            heal = min(cap, max(1, int(dmg * affix_cfg["回血"])))
            mob["血量"] = min(mob["总血量"], mob["血量"] + heal)
        tip_true = f"{fmt_num(true_taken)}真伤" if not instakilled and true_taken > 0 else ""
        tip_elem = ("（克制伤害）" if p2m_mult > 1
                    else "（被克）" if p2m_mult < 1 else "")
        if rounds <= 3:
            logs.append(f"  回合{rounds}：你造成 {fmt_num(dmg)}{tip_elem}"
                        f"{'（暴击）' if crit else ''}，怪物还手 {fmt_num(taken)} 点"
                        f"{'（含' + tip_true + '）' if tip_true else ''}")
    d["血量"] = hp

    # —— 词条「克隆试验体」：首次被击杀后从培养皿里分裂复活 ——
    if (mob["血量"] <= 0 and affix_cfg and affix_cfg.get("复活")
            and not mob.get("词条复活过")):
        mob["词条复活过"] = True
        mob["血量"] = max(1, int(mob["总血量"] * affix_cfg["复活"]))
        logs.append(f"  🧬 【{mob['名称']}】的残骸开始增殖，培养皿里又爬出了新的个体！")
        d["血量"] = hp
        return _fight(user, d, cont=True)

    # —— 特殊 BOSS 击杀后：无限复活 / 两倍战力检查 ——
    if mob["血量"] <= 0 and special_cfg:
        # 无限复活：击杀后立刻 50% 血量回来
        if special_cfg.get("无限复活") and not mob.get("复活过"):
            mob["血量"] = max(1, int(mob["总血量"] * 0.50))
            mob["复活过"] = True
            logs.append(
                f"  💀 你以为它死了？【{mob['名称']}】哈哈一笑，"
                f"从传送门里又跳出来一个！血量回到 {fmt_num(mob['血量'])}。"
                f"你杀死的只是克隆体。")
            # 递归继续战斗，直到复活过为止
            d["血量"] = hp
            return _fight(user, d)
        # 锁血已用过：检查玩家战力是否是 BOSS 的 2 倍以上
        if special_cfg.get("锁血") and mob.get("锁血过"):
            player_pw = int(power(user))
            boss_pw = (mob["总血量"] // 2 + mob["防"]
                       + (mob["攻低"] + mob["攻高"]) // 2)
            if player_pw < boss_pw * 2:
                mob["血量"] = max(1, int(mob["总血量"] * 0.10))
                logs.append(
                    f"  💪 【{mob['名称']}】露出不屑的表情：你还不够格。"
                    f"要真正击杀它，需要战力 ≥ {fmt_num(boss_pw * 2)}"
                    f"（你现在 {fmt_num(player_pw)}）。它的血量回到 10%。")
                d["血量"] = hp
                return _fight(user, d, cont=True)
            else:
                logs.append(
                    f"  ⚡ 你的战力 {fmt_num(player_pw)} 已经是 BOSS 战力"
                    f"（{fmt_num(boss_pw)}）的 2 倍以上，真正把它打死了！")

    meet = random.choice(FIGHT_MEET_LINES)
    summary = (f"  共 {rounds} 回合：你造成 {fmt_num(dealt)} 点伤害，"
               f"怪物还手 {fmt_num(taken_total)} 点")
    if taken_total <= 0:
        summary = (f"  共 {rounds} 回合：你造成 {fmt_num(dealt)} 点伤害；"
                   "怪物每回合都还手，但全被你挡下（0 点伤害）")
    if cont:
        head_open = f"⚔️ 你重新站稳，与【{mob['名称']}】继续战斗！\n"
    else:
        head_open = meet.format(name=mob["名称"]) + f"（{mob['类型']}）\n"
    head = (head_open
            + f"  剩余血量 {fmt_num(start_hp)}/{fmt_num(mob['总血量'])}"
            f" · 攻 {fmt_num(mob['攻低'])}~{fmt_num(mob['攻高'])}"
            f" · 防 {fmt_num(mob['防'])}\n"
            + ("  🛡️ 新手保护（5 级以下）：基础攻击加成 + 每回合回血 5%\n" if protected else "")
            + "\n".join(logs) + "\n" + summary)

    if hp <= 0:
        if eff["复活"] and not user.get("今日复活"):
            user["今日复活"] = True
            d["血量"] = max_hp
            return head + (f"\n✨ 复活护符生效！你以 {fmt_num(d['血量'])}/{fmt_num(max_hp)} 的血量站了起来（今日已用）"
                           f"\n👹 BOSS 剩余血量：{fmt_num(mob['血量'])}/{fmt_num(mob['总血量'])}（没有回满）\n"
                           + _fight(user, d, cont=True))
        reason = "力竭倒下" if rounds >= DUNGEON_MAX_ROUNDS else "战死"
        return head + "\n" + _fail(user, d, reason)
    if mob["血量"] <= 0:
        d["战报"] = {"回合": rounds, "承受": taken_total, "输出": dealt}
        return head + "\n" + _fight_win(user, d)
    # 还在打：力竭
    return head + "\n" + _fail(user, d, "力竭倒下")


def _fight_win(user, d):
    mob = d["战斗"]
    p = d["暂存"]
    flavor = _win_flavor(mob["类型"], mob["名称"], mob.get("五行", "普通"))
    flavor = "✅ " + flavor

    # 成就埋点：BOSS 通关累计 / 元素大师（只有玩家克制 BOSS 才算，被克不算）
    if mob["类型"] == "BOSS":
        bump_ach(user, "副本通关次数", 1)
        p_elem = user.get("五行属性", "") or ""
        m_elem = mob.get("五行", "普通")
        if element_mult(p_elem, m_elem) > 1.0:
            bump_ach(user, "副本克制通关", 1)
    if mob["类型"] == "BOSS":
        d["战斗"] = None
        return flavor + "\n" + _clear_layer(user, d, mob)
    msg = [flavor]
    if mob.get("宝箱怪"):
        # 宝箱怪：按小怪强度，但掉落更肥
        c = _route_coin(d["层"], 0.10)
        e = int(_route_coin(d["层"], 0.08))
        p["铜币"] += c
        p["经验"] += e
        s = random.randint(1, 4)
        p["下品灵石"] += s
        msg.append(f"🎁 它肚子里全是吞进去的宝贝：铜币 +{fmt_num(c)}｜"
                   f"经验 +{fmt_num(e)}｜下品灵石 ×{s}（暂存）")
        d["战斗"] = None
        tip = _finish_step(user, d, d["层"])
        return "\n".join(msg) + ("\n" + tip if tip else "")
    if mob["类型"] == "小怪":
        c = int(30 * (1.2 ** (d["层"] - 1)))
        e = 20
    else:
        c = int(90 * (1.25 ** (d["层"] - 1)))
        e = 60
        if random.random() < 0.30:
            s = random.randint(1, 2)
            p["下品灵石"] += s
            msg.append(f"🪨 顺手摸走他身上的下品灵石 ×{s}")
    p["铜币"] += c
    p["经验"] += e
    msg.append(f"🪙 铜币 +{fmt_num(c)}｜经验 +{fmt_num(e)}（暂存，通关本层后发放）")
    d["战斗"] = None
    tip = _finish_step(user, d, d["层"])
    return "\n".join(msg) + ("\n" + tip if tip else "")


_DEFEAT_SCENES = [
    "火把灭在最后一刻，黑暗里只剩你急促的呼吸。",
    "你听见自己的心跳，也听见它越来越近的脚步声。",
    "石壁上的影子先倒下，然后才轮到你。",
    "血从指缝里滴到地砖上，声音大得刺耳。",
    "你后退半步，脚跟已经抵住了冰冷的墙。",
    "空气里全是铁锈味，你分不清是谁的血。",
]
_DEFEAT_TIPS = [
    "下次先把武器强化到 +5，再来会体面很多。",
    "血线低于三成时，撤退比硬撑划算。",
    "带两瓶回血药，比多穿一件装备更实在。",
    "打不过就绕路，天梯不是只有一条道。",
    "词条会削你的强项，先看词条再决定打不打。",
    "连刷之前先看一眼自己的血上限。",
]
_RETREAT_SCENES = [
    "你把火把插回墙上，回头看了一眼还没走完的通道。",
    "门在身后合上，风从缝里钻出来，吹散了汗味。",
    "背包比进来时沉，你掂了掂，觉得这趟还行。",
    "楼梯向上延伸，光从上面漏下来。",
    "你把最后一枚铜币塞进内袋，转身离开。",
]
_RETREAT_TIPS = [
    "撤退不掉落，暂存清空，记得先看一眼够不够本。",
    "本层没走完就走，是最稳的止损方式。",
    "下一次进来，是从下一层开始，不亏。",
    "见好就收，是这本天梯里最贵的经验。",
]
_ESCAPE_SCENES = [
    "碎石从头顶砸下来，你连滚带爬地冲出裂缝。",
    "身后的吼声被石壁挡住，变成了闷闷的回响。",
    "你摔在出口的碎石上，喘得像只破风箱。",
    "它没追出来——只是站在原地，看着你跑。",
    "衣角被撕掉一块，你顾不上捡。",
]
_ESCAPE_TIPS = [
    "逃生只带走背包里的，身上的装备不会掉。",
    "从 BOSS 手里跑掉不算通关，但也不算白来。",
    "下次可以试试在它抬手之前就撤。",
    "命留住，层数还能再刷。",
]


def _flavor(kind):
    """按结算类型抽一段场景描写与一条建议。"""
    pools = {
        "defeat": (_DEFEAT_SCENES, _DEFEAT_TIPS),
        "retreat": (_RETREAT_SCENES, _RETREAT_TIPS),
        "escape": (_ESCAPE_SCENES, _ESCAPE_TIPS),
    }
    scenes, tips = pools.get(kind, (_DEFEAT_SCENES, _DEFEAT_TIPS))
    return random.choice(scenes), random.choice(tips)


def _fail(user, d, reason, last_words=""):
    """副本死亡结算。如果玩家有灵宠且是战斗类死亡，先挂等待献祭状态，
    不立即结算，让玩家自己选献祭还是放弃。其他情况（体力耗尽/陷阱）直接结算。

    last_words：BOSS 的临别台词（7/8 阶 BOSS 击杀玩家时会留一句），
    会写进结算图，避免「图片优先」时把这句话吃掉。
    """
    if last_words:
        d["死亡台词"] = last_words
    # 仅战斗类死亡才允许献祭：体力耗尽 / 陷阱（连环杀阵）属于非战斗死亡，直接结算
    non_combat = "体力耗尽" in reason or "连环杀阵" in reason
    is_combat_death = (not non_combat) and any(
        k in reason for k in ("BOSS", "力竭", "战死", "抹除", "拍死", "击杀", "秒杀", "伤重"))
    pet = user.get("灵宠")
    if is_combat_death and isinstance(pet, dict) and pet:
        # 有灵宠 + 战斗类死亡 → 挂等待献祭，不结算
        d["等待献祭"] = True
        d["死亡原因"] = reason
        rarity = pet.get("稀有度", "S")
        lv = pet.get("等级", 1)
        active = pet.get("主动", "")
        return (f"💀 你倒下了……\n"
                f"💎 你身上有一只灵宠【{pet.get('名称', '无名')}·{rarity}·Lv.{lv}】"
                f"\n"
                f"💡 回复【献祭灵宠】让它永久消失，你满血复活并获得临时buff\n"
                f"💡 回复【放弃】让本次副本正常结束")

    # 直接结算（没有灵宠 / 体力耗尽 / 陷阱等非战斗死亡）
    return _do_fail(user, d, reason)


def _do_fail(user, d, reason):
    rec = _rec(user)
    lost = _pending_brief(d["暂存"])
    layer = d["层"]
    # 按失败原因挑不同风格的安慰语
    if "行动点" in reason or "体力" in reason:
        quip_pool = [
            "腿都走断了还没找到BOSS，下次记得带干粮。",
            "体力耗尽，你瘫在地上，副本的风替你收了尸。",
            "走到一半累得趴下，怪物在远处对你招手。",
            "副本提示：没有体力的冒险者，不是好面包。",
            "日行百里而不中返，此副本之过也。",
        ]
    elif "陷阱" in reason:
        quip_pool = [
            "你对陷阱的熟悉程度，取决于你踩过多少个。",
            "副本里的地砖不是地砖，是命运的选择题。",
            "砰！——这是你最后听到的声音。",
            "机关师表示：我没见过这么配合的实验体。",
            "地上有个按钮，你按了一下，然后就没有然后了。",
        ]
    else:  # 被 BOSS / 怪物击败
        quip_pool = [
            "一巴掌把你拍到墙上，抠都抠不下来。",
            "BOSS 看了一眼自己的爪子，有点意外：这么软？",
            "你倒下的姿势很帅，可惜没人看见。",
            "没关系，失败是成功他爹，明天再来。",
            "副本提示：下次可以试试先变强再来。",
            "这一趟就当是来旅游的，风景不错，命没了。",
            "白给了，但不亏，至少知道了自己几斤几两。",
            "它甚至没用全力，你就躺平了。",
            "BOSS：就这？我还没开技能呢。",
            "你试图反击，BOSS 觉得你在给它挠痒痒。",
            "一个回合，你没了；副本里还回荡着你的惨叫。",
            "它只是轻轻一挥，你就体验到了死亡。",
            "你以为自己能打？BOSS 以为你是送外卖的。",
            "这不是战斗，这是单方面的按在地上摩擦。",
            "BOSS 打完还帮你把眼睛合上了：好人啊。",
            "你倒下后它还放了个大招：多余，但尊重。",
            "副本里回荡着 BOSS 的叹息：就这水平也敢来？",
            "你掏出了武器，BOSS 掏出了另一只手。",
            "它只是想让你知道，什么叫差距。",
            "你输了，但输得很有节奏感——一二三，就没了。",
        ]
    quip = random.choice(quip_pool)
    scene, tip = _flavor("defeat")
    # 100% 掉落：铜币丢失 10%
    copper_now = int(user.get("铜币", 0) or 0)
    copper_lost = int(copper_now * 0.10)
    copper_lost = min(copper_lost, copper_now)   # 不会扣成负
    copper_left = copper_now - copper_lost
    if copper_lost > 0:
        user["铜币"] = copper_left
        copper_msg = (f"\n💸 【死亡掉落】口袋里掉出了 {fmt_num(copper_lost)} 铜币！"
                      f"\n（铜币丢失 10%，消失在副本里了…）")
    else:
        copper_msg = "\n💸 身上一枚铜币都没掉，穷也是一种保护"
    rec["进行中"] = None
    save_data(user_data)
    used = int(rec.get("今日进入次数", 0) or 0)
    dl = dungeon_daily_limit(user)
    remain = max(0, dl - used)
    if remain > 0:
        retry = f"🎫 今天还可进入 {remain}/{dl} 次（明天 0 点次数刷新）"
    else:
        retry = f"🚪 今天 {dl} 次机会已用完（明天 0 点次数刷新）"
    d["结算图"] = {
        "kind": "defeat",
        "结果": "阵亡",
        "层": layer,
        "原因": reason,
        "最高层": int(rec["最高层"] or 0),
        "丢失": lost,
        "铜币掉落": copper_lost,
        "剩余次数": f"{remain}/{dl}",
        "场景": scene,
        "提示": tip,
        "吐槽": quip,
        "台词": d.get("死亡台词") or "",
    }
    return (f"💀 第 {layer} 层：{reason}，本次副本结束\n"
            f"⚠️ 未通关层的暂存奖励已清空：{lost}"
            f"{copper_msg}\n"
            f"🍵 {quip}\n"
            f"🏅 最高通关记录：第 {rec['最高层']} 层\n"
            f"{retry}")


_GRADE_STEPS = ((96, "SSS"), (90, "SS"), (82, "S"), (72, "A"), (60, "B"), (45, "C"))


def _layer_grade(d, mob, layer, new_record):
    """给单层通关打分（生存 55 + 效率 25 + 击破 12 + 纪录 8）。

    Args:
        d: 副本进度字典（血量/血上限/战报）。
        mob: 本层怪物。
        layer: 当前层数。
        new_record: 是否刷新最高层。

    Returns:
        dict：等级/分数/明细。
    """
    hp = max(0, int(d.get("血量") or 0))
    max_hp = max(1, int(d.get("血上限") or 1))
    report = d.get("战报") or {}
    rounds = int(report.get("回合") or 0)
    survive = 55.0 * min(1.0, hp / max_hp)
    expect = max(6, 4 + layer // 3)
    rate = min(1.0, expect / rounds) if rounds > 0 else 1.0
    speed = 25.0 * rate
    kind = str(mob.get("类型") or "")
    break_pt = {"BOSS": 12.0, "精英": 9.0}.get(kind, 6.0)
    rec_pt = 8.0 if new_record else 0.0
    score = int(round(min(100.0, survive + speed + break_pt + rec_pt)))
    grade = "D"
    for line, name in _GRADE_STEPS:
        if score >= line:
            grade = name
            break
    details = [
        ("生存", f"{hp}/{max_hp}"),
        ("回合", str(rounds) if rounds else "-"),
        ("击破", kind or "小怪"),
        ("纪录", "新纪录" if new_record else "持平"),
    ]
    return {"等级": grade, "分数": score, "明细": details}


def _clear_layer(user, d, mob=None):
    """BOSS 战胜利：结算整层奖励并发放，顺带准备结算海报数据。

    钻石奖励规则（**只给首次通关新层**）：
      SSS → 3 钻 / SS → 2 钻 / S → 1 钻 / A/B/C → 不给
    """
    rec = _rec(user)
    layer = d["层"]
    p = d["暂存"]
    copper = int(300 * (1.35 ** (layer - 1)))
    exp = int(120 * (1.28 ** (layer - 1)))
    p["铜币"] += copper
    p["经验"] += exp

    extra_lines = [f"  · 🪙 铜币 +{fmt_num(copper)}", f"  · 📊 经验 +{fmt_num(exp)}"]
    # 下品灵石
    if random.random() < min(0.85, 0.40 + 0.02 * layer):
        n = random.randint(1, 3 + layer // 3)
        p["下品灵石"] += n
        extra_lines.append(f"  · 🪨 下品灵石 ×{n}")
    # 中品灵石（5 层起）
    if layer >= 5 and random.random() < 0.30:
        n = random.randint(1, 2)
        p["中品灵石"] += n
        extra_lines.append(f"  · 🪨 中品灵石 ×{n}")
    # 宝箱（层数越高越容易出高品质，普通宝箱始终可能掉）
    if random.random() < min(0.80, 0.40 + 0.01 * layer):
        chest, cnt = _roll_chest(layer)
        field = CHEST_BY_NAME[chest]["field"]
        p["宝箱"][field] = p["宝箱"].get(field, 0) + cnt
        extra_lines.append(f"  · {CHEST_BY_NAME[chest]['icon']} {chest} ×{cnt}")
    # 金币（10 层起）
    if layer >= 10:
        n = int(20 * (1.2 ** (layer - 10)))
        p["金币"] += n
        extra_lines.append(f"  · 💰 金币 +{fmt_num(n)}")
    # 随机装备 ×1（打完 BOSS 才掉）
    eq_name = random.choice(_equip_pool(layer))
    eq_q = _roll_equip_quality(layer)
    p["装备"].append((eq_name, eq_q))
    extra_lines.append(f"  · ⚔️ {eq_name}·{QUALITY_TAG.get(eq_q, eq_q)}")

    old_best = int(rec["最高层"] or 0)
    is_first_clear = layer > old_best
    grade = _layer_grade(d, mob, layer, is_first_clear) if mob is not None else None

    # 首次通关新层 + 评级够 → 额外钻石（钻石完全由评分决定，没有固定层钻石）
    diamond_bonus = 0
    if is_first_clear and grade is not None:
        diamond_bonus = {"SSS": 3, "SS": 2, "S": 1}.get(grade["等级"], 0)
        if diamond_bonus > 0:
            p["钻石"] += diamond_bonus
            extra_lines.append(f"  · 💎 首次通关奖励（{grade['等级']}）+{diamond_bonus} 钻石")

    total_text = _pending_brief(p)
    _grant(user, p)
    p.update({"铜币": 0, "经验": 0, "金币": 0, "钻石": 0, "下品灵石": 0,
              "中品灵石": 0, "上品灵石": 0, "宝箱": {}, "装备": []})
    if is_first_clear:
        rec["最高层"] = layer
        rec["达成"] = int(time.time())
    newbie_msg = bump_newbie_task(user, "副本")
    d["待选"] = True
    d["本层已清"] = True
    d["本层BOSS"] = str((mob or {}).get("名称") or "")
    save_data(user_data)

    newbie_text = f"\n{newbie_msg}" if newbie_msg else ""

    # 结算海报：只在成功击杀 BOSS 时出图，用该 BOSS 立绘当背景
    if mob is not None:
        try:
            art = get_boss_image(mob)
        except Exception:
            art = None
        d["结算图"] = {
            "kind": "boss_clear",
            "结果": "通关",
            "名称": str(mob.get("名称") or ""),
            "类型": str(mob.get("类型") or ""),
            "阶": int(mob.get("等级") or 0),
            "层": layer,
            "最高层": max(layer, old_best),
            "新纪录": is_first_clear,
            "评级": grade,
            "铜币": copper,
            "经验": exp,
            "生命": int(d["血量"]),
            "血上限": int(d["血上限"]),
            "掉落": [ln.strip().lstrip("·").strip() for ln in extra_lines[2:]],
            "背景": str(art) if art else "",
        }
        diamond_hint = f"　💎 首次通关 {diamond_bonus} 钻" if diamond_bonus > 0 else ""
        return (f"🎉 第 {layer} 层通关！【{mob.get('名称')}】倒下了\n"
                f"📦 收获：{total_text}\n"
                f"🏅 评级：{grade['等级']}（{grade['分数']} 分）{diamond_hint}\n\n"
                "接下来去哪？\n"
                "  · 【下一层】继续深入（更强，也更肥）\n"
                "  · 【撤退】带着奖励安全离开"
                "\n💡 装备掉多了？发【一键分解】清理背包" + newbie_text)
    return (f"🎉 第 {layer} 层通关！本层奖励已到账\n"
            f"📦 到账：{total_text}\n"
            + "\n".join(extra_lines) +
            "\n\n接下来去哪？\n"
            "  · 【下一层】继续深入（更强，也更肥）\n"
            "  · 【撤退】带着奖励安全离开"
            + newbie_text)


# ============ 面板 ============
_ROUTE_ICONS = {"魔物": "⚔️", "探索": "📦", "休息": "🛌", "路人": "🧙",
                "陷阱": "🕳️", "秘宝": "💎", "捷径": "🌀", "奇遇": "❓", "门": "🚪",
                "祭坛": "🩸", "赌坊": "🎲", "箱子": "🎁", "熟睡": "😴",
                "钥匙": "🗝️", "锁门": "🔒"}
_ROUTE_COSTS = {"秘宝": "消耗2点", "捷径": "消耗2点", "奇遇": "消耗3点", "门": "消耗2点",
                "锁门": "消耗2点", "祭坛": "献祭12%血", "赌坊": "押10%血"}
# 危险度：给玩家一个「大概要掉多少血」的直觉
_ROUTE_DANGER = {"魔物": "🔴", "陷阱": "🔴", "秘宝": "🟠", "赌坊": "🟠",
                 "箱子": "🟡", "熟睡": "🟠", "锁门": "🟠", "祭坛": "🟡",
                 "门": "🟠", "探索": "🟢", "奇遇": "🟢", "休息": "🟢",
                 "捷径": "🟡", "路人": "🟡", "钥匙": "🟢"}
# 各条路线能拿到的收益（占本层通关收益的比例），侦察后展示
_ROUTE_SHARE = {"探索": 0.03, "奇遇": 0.05, "捷径": 0.06, "祭坛": 0.08,
                "赌坊": 0.12, "秘宝": 0.20, "箱子": 0.10, "熟睡": 0.25, "锁门": 0.30}
_ROUTE_SCOUT_TIPS = {
    "箱子": "可能是普通箱，也可能是宝箱怪（打赢额外掉灵石）",
    "熟睡": "旁边有高级物资；潜行有几率惊醒它",
    "锁门": "需要钥匙才开得动，门后多半是好东西",
    "秘宝": "有禁制，层数越高反噬越狠",
    "祭坛": "献祭血量换资源，偶尔反噬",
    "赌坊": "押血赌一把，输赢都掉血",
    "魔物": "精英比小怪强不少（40% 概率是精英）",
    "钥匙": "捡了它，后面 2~3 步内有锁门",
    "捷径": "可能直接把你送到 BOSS 面前",
}


def _route_lines(d):
    lines = []
    scouted = d.get("已侦察步") == d.get("步")
    for i, r in enumerate(d.get("路线") or [], 1):
        kind = r["类型"]
        mark = _ROUTE_ICONS.get(kind, "·")
        danger = _ROUTE_DANGER.get(kind, "")
        extra = "（精英）" if r.get("精英") else ""
        cost = f"｜{_ROUTE_COSTS[kind]}" if kind in _ROUTE_COSTS else ""
        line = f"  {i}. {mark} {r['名称']}{extra}｜{danger}{cost}"
        if scouted and kind in _ROUTE_SHARE:
            line += f"｜≈通层收益 {int(_ROUTE_SHARE[kind] * 100)}%"
        lines.append(line)
        if scouted and kind in _ROUTE_SCOUT_TIPS:
            lines.append(f"      {_ROUTE_SCOUT_TIPS[kind]}")
    return lines


def _panel(user, d, rec, extra=""):
    # 本步结束时副本已终止（如体力耗尽）：直接显示结束文案，不再渲染面板
    if rec.get("进行中") is None:
        return d.get("结束文案") or "本次副本已结束"
    p = d["暂存"]
    mx = d["血上限"]
    hp = d["血量"]
    nick = user.get("昵称") or "无名修士"
    user_elem = user.get("五行属性", "") or ""
    if user_elem:
        elem_show = element_label(user_elem)
    elif level_of(user) < ELEMENT_SELECT_LEVEL:
        elem_show = f"⚪未解锁（Lv.{ELEMENT_SELECT_LEVEL} 可选）"
    else:
        elem_show = "⚪普通（无属性）"
    lines = [
        qq_t("无尽天梯"),
        f"👤 {nick}｜Lv.{level_of(user)}｜战力 {fmt_num(power(user))}",
        f"🎨 五行：{elem_show}",
        f"🎯 第 {d['层']} 层 · 第 {d['步']} 步",
        f"⚡ 行动点：{d.get('行动点', DUNGEON_ACTIONS)}/{d.get('行动点上限', DUNGEON_ACTIONS)}"
        f"（已用 {d.get('已用', 0)}）",
        f"❤️ 血量：{fmt_num(hp)}/{fmt_num(mx)}",
        f"📦 暂存奖励：{_pending_brief(p)}",
    ]
    if extra:
        lines += ["", extra]
    if d.get("战斗"):
        m = d["战斗"]
        m_elem = m.get("五行", "普通")
        elem_str = f"｜{element_label(m_elem)}属性" if m_elem != "普通" else ""
        special_cfg = m.get("特殊配置") if m.get("特殊") else None
        lines += ["", f"⚔️ 正在战斗：{m['名称']}（{m['类型']}）{elem_str}"]
        if m.get("等级"):
            tier_label = BOSS_TIER_LABEL.get(int(m["等级"]), "")
            lines[-1] += f"｜【{m['等级']}阶·{tier_label}】"
        if m.get("无限血"):
            mask = boss_stat_mask(m["名称"], int(m.get("等级") or 7))
            if "血量" in mask:
                hp_show = "???"
            elif (m.get("原名") or m["名称"]) == "瑞克·桑切斯(克隆体)":
                hp_show = f"{fmt_num(m['血量'])}/{fmt_num(m['总血量'])}"
            else:
                hp_show = "???"
            atk_show = "???" if "攻击" in mask else fmt_num(m["攻高"])
            lines.append(f"  怪物血量 {hp_show}｜攻击 {atk_show}")
        else:
            lines.append(f"  怪物血量 {fmt_num(m['血量'])}/{fmt_num(m['总血量'])}")
        affix = m.get("词条")
        if affix and affix in DUNGEON_AFFIXES:
            lines.append(f"🧬 词条：{affix}")
        if special_cfg:
            lines += ["", special_cfg.get("警告", ""),
                      f"  {special_cfg.get('提示', '')}"]
        if m.get("无限血"):
            base = m.get("原名") or m["名称"]
            if not m.get("台词已出"):
                line = boss_dialogue(base, "遭遇")
                if line:
                    lines.append(f"💬 {line}")
                m["台词已出"] = True
            if m.get("无限攻"):
                lines.append("💡 【攻击】直接被抹杀｜【逃跑】（成败看它心情）"
                             "｜【等死】")
            else:
                lines.append("💡 【攻击】直接被抹杀｜【逃跑】（成败看它心情，"
                             "逃出可带走部分战利品）｜【等死】")
        elif m["类型"] == "BOSS":
            if m.get("特殊"):
                lines.append(
                    "💡 【攻击】死战（需战力 ≥ BOSS 2 倍才可能真击杀）"
                    "｜【逃跑】（成功率因人而异）｜【等死】")
            else:
                lines.append("💡 【攻击】死战｜【逃跑】（成功率因人而异）｜【等死】")
        else:
            lines.append("💡 【攻击】迎战｜【逃跑】（失败被迫交战）")
    elif d.get("路人"):
        who = d["路人"].get("名称") or "受伤的修士"
        lines += ["", f"🧙 前方有个{who}向你伸出手……",
                  "💡 【帮助他】｜【无视】"]
    elif d.get("待选箱"):
        lines += ["", f"🎁 你面前是一个{d['待选箱']['名称']}，箱缝里透着微光……",
                  "💡 【打开】｜【无视】"]
    elif d.get("待选睡"):
        m = d["待选睡"]
        lines += ["", f"😴 一只{m['名称']}睡着了，旁边放着一份{m['物资']}……",
                  "💡 【潜行】偷走物资（有几率惊醒）｜【攻击】正面开打｜【无视】"]
    elif d.get("待选门"):
        m = d["待选门"]
        key_txt = "你手里有钥匙" if int(d.get("钥匙", 0)) > 0 else "你手里没有钥匙"
        lines += ["", f"🔒 前方是{m['名称']}（{key_txt}）……",
                  "💡 【开门】（消耗 1 把钥匙）｜【无视】"]
    elif d.get("待选"):
        lines += ["", "✅ 本层已通关，接下来去哪？",
                  "💡 【下一层】｜【撤退】"]
    else:
        lines += ["", "🚪 前方路线（发【前进 序号】）："]
        lines += _route_lines(d)
        if not d.get("已侦察步"):
            lines += ["  💡 想看清每条路能拿多少、有什么坑：发【侦察】（耗 1 行动点）"]
        if (d["层"] >= DUNGEON_SUPER_START
                and int(d.get("已用", 0)) >= DUNGEON_BOSS_START - 2):
            lines += ["", "👁️ 预警：一股远超你的气息正在靠近——本层可能出现无法击杀的存在，"
                          "遇到后请立刻【逃跑】"]
    lines += ["", qq_f()]
    return "\n".join(lines)


def _reply(user_key, text, card=None):
    """文本回复；带结算图时追加一个 image 段（插件侧渲染成海报）。"""
    segs = [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n" + text}}]
    if card:
        segs.append({"type": "image", "data": {"battle_card": card}})
    return segs


def _fail_reply(user_key, user, d, reason):
    """失败回复：文字 + 战败结算单。"""
    text = _fail(user, d, reason)
    return _reply(user_key, text, d.pop("结算图", None))


async def _fight_reply(user_key, text, mob, card=None):
    """战斗结果回复：BOSS 发战斗日志 + 图鉴/结算海报，阵亡等失败发战败结算单。"""
    segs = [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n" + text}}]
    kind = str((card or {}).get("kind") or "")
    img_path = None
    if str(mob.get("类型") or "") == "BOSS":
        try:
            img_path = await asyncio.to_thread(get_boss_image, mob)
        except Exception:
            img_path = None
    # 击杀成功：发结算海报（立绘 + 层数 + 评级 + 收获），不再重复发图鉴
    if kind == "boss_clear":
        art = ("file:///" + str(img_path).replace("\\", "/")) if img_path else ""
        segs.append({"type": "image", "data": {
            "boss_clear": {**card, "背景": art},
        }})
        return segs
    if card:
        segs.append({"type": "image", "data": {"battle_card": card}})
        return segs
    if not img_path:
        return segs
    affix = str(mob.get("词条") or "")
    special = mob.get("特殊配置") or {}
    layer = int(mob.get("层") or 0)
    tier = int(mob.get("等级") or 0)
    mask = boss_stat_mask(str(mob.get("名称") or ""), tier)
    segs.append({"type": "image", "data": {
        "file": "file:///" + str(img_path).replace("\\", "/"),
        # 详情卡数据：插件侧渲染成图鉴，战斗日志留在上面的文字里
        "boss": {
            "名称": str(mob.get("名称") or ""),
            "类型": "副本 BOSS",
            "视图": "battle",
            "层级": f"第 {layer} 层 · {tier} 阶" if layer else f"{tier} 阶",
            "五行": str(mob.get("五行") or ""),
            "等级": tier,
            "血量": "???" if "血量" in mask else int(mob.get("总血量") or 0),
            "攻击": "???" if "攻击" in mask else f"{int(mob.get('攻低') or 0)}~{int(mob.get('攻高') or 0)}",
            "防御": "???" if "防御" in mask else int(mob.get("防") or 0),
            "速度": "???" if "速度" in mask else int(mob.get("速度") or 0),
            "词条": affix,
            "词条说明": "",
            "原型": str(mob.get("原型") or ""),
            "警告": str(special.get("警告") or ""),
            "提示": str(special.get("提示") or ""),
            "台词": boss_dialogue(str(mob.get("原名") or ""), "攻击"),
            "页脚": f"副本第 {layer} 层" if layer else "",
        },
    }})
    return segs


async def _panel_reply(user_key, user, d, rec, body, tip=""):
    """渲染副本面板；若当前处于战斗，在怪物名行后插入配图。"""
    text = _panel(user, d, rec, body + ("\n" + tip if tip else ""))
    card = d.pop("结算图", None)
    mob = d.get("战斗")
    if mob:
        return await _fight_reply(user_key, text, mob, card)
    return _reply(user_key, text, card)


# ============ 指令 ============
@zc_command("副本", "副本传送门")
async def dungeon_portal(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    rec = _fresh_rec(user)

    d = rec.get("进行中")
    if d:
        return _reply(user_key, _panel(user, d, rec))
    used = int(rec.get("今日进入次数", 0) or 0)
    dl = dungeon_daily_limit(user)
    remain = max(0, dl - used)
    if remain == 0:
        return _reply(user_key,
                      f"🚪 今天 {dl} 次机会已用完，明天 0 点刷新\n"
                      f"🏅 最高通关：第 {rec['最高层']} 层")
    return _reply(user_key, (
        qq_t("无尽天梯").lstrip("\n") + "\n"
        f"🎫 今日剩余 {remain}/{dl} 次免费进入\n"
        f"🏅 你的最高通关：第 {rec['最高层']} 层\n"
        f"📍 进入后将从第 {rec['最高层'] + 1} 层开始\n\n"
        "♪ 玩法\n"
        "  · 每层 15 行动点，每步 2~4 条路线任选\n"
        "  · 怪物 100% 还手，每回合都会对你造成伤害\n"
        "  · 5 级以下新手保护（基础攻击加成+每回合回血）\n"
        "  · BOSS 分 8 阶：凡俗→一方→霸主→神话→天道→超脱→超阶→超限\n"
        "  · 60 层起 BOSS 可能会带词条\n"
        "  · 行动点耗光仍未遇到 BOSS → 体力耗尽，本次副本失败\n"
        "  · 回血药在副本内无效（只对世界BOSS生效），副本内只能靠休息等正常手段回血\n"
        "  · 奖励在本层通关后一次性发放，中途阵亡全丢\n"
        "  · 通关后可【下一层】/【撤退】\n"
        + qq_f() +
        "💡 发【进入副本】进入\n"
        "🏆 发【副本天梯】查看本群排名"))


@zc_command("进入副本", "进副本", "副本进入")
async def dungeon_enter(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    rec = _fresh_rec(user)

    if rec.get("进行中"):
        tip = ("本层已通关，请回复【下一层】或【撤退】"
               if rec["进行中"].get("待选") else "你已经在副本里了")
        return _reply(user_key, _panel(user, rec["进行中"], rec, tip))
    used = int(rec.get("今日进入次数", 0) or 0)
    dl = dungeon_daily_limit(user)
    if used >= dl:
        return _reply(user_key,
                      f"🚪 今天 {dl} 次机会已用完，明天 0 点刷新\n"
                      f"🏅 最高通关：第 {rec['最高层']} 层")

    layer = int(rec["最高层"] or 0) + 1
    d = _new_run(user, layer)
    rec["日期"] = today_str()
    rec["今日进入次数"] = used + 1
    rec["进行中"] = d
    _make_routes(d, layer)
    # 带灵宠进副本：出战/携带各算一次“灵宠出力”，60% 亲密 +1
    from plugins.pet import pet_bond_roll
    pet_bond_roll(user, "出战")
    pet_bond_roll(user, "携带")
    save_data(user_data)
    return _reply(user_key, _panel(user, d, rec, "🌀 已进入无尽天梯传送门"))


@zz_command(r"^前进\s*(\d+)?$")
async def dungeon_advance(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    rec = _fresh_rec(user)
    d = rec.get("进行中")
    if not d:
        return None
    hint = _blocking_sacrifice(user, d)
    if hint:
        return _reply(user_key, hint)
    if d.get("战斗"):
        return _reply(user_key, "战斗还没结束！\n💡 【攻击】继续｜【逃跑】脱离")
    if d.get("路人"):
        return _reply(user_key, "先决定要不要帮助这位路人\n💡 【帮助他】｜【无视】")
    if d.get("待选箱"):
        return _reply(user_key, "先决定这个箱子开不开\n💡 【打开】｜【无视】")
    if d.get("待选睡"):
        return _reply(user_key, "先决定怎么处理这只熟睡的怪物\n"
                                "💡 【潜行】偷物资｜【攻击】正面开打｜【无视】")
    if d.get("待选门"):
        return _reply(user_key, "先决定这扇锁门怎么处理\n💡 【开门】｜【无视】")
    if d.get("待选"):
        return _reply(user_key, "本层已通关\n💡 【下一层】｜【撤退】")

    routes = d.get("路线") or []
    idx = int(ctx.match.group(1) or 0)
    if len(routes) == 1 and idx == 0:
        idx = 1
    if idx < 1 or idx > len(routes):
        return _reply(user_key, f"请选择 1~{len(routes)} 号路线\n" + "\n".join(_route_lines(d)))

    r = routes[idx - 1]
    layer = d["层"]
    kind = r["类型"]
    # 有些路线要多花行动点：点数不够直接拒绝，避免「先发奖励再判体力耗尽」
    need = {"秘宝": 2, "捷径": 2, "门": 2, "锁门": 2, "奇遇": 3}.get(kind, 1)
    if int(d.get("行动点", 0)) < need:
        return await _panel_reply(
            user_key, user, d, rec,
            f"⚠️ 行动点不够：走【{r['名称']}】要 {need} 点，你只剩 {int(d.get('行动点', 0))} 点\n"
            "换一条便宜的路，或者【撤退】带着奖励离开")
    if kind == "箱子":
        d["待选箱"] = {"层": layer, "名称": r["名称"]}
        d["路线"] = []
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec,
                                   f"🎁 你看见一个{r['名称']}，箱缝里透出微光……")

    if kind == "熟睡":
        loot = random.choice(DUNGEON_SLEEP_LOOT)
        d["待选睡"] = {"层": layer, "名称": r["名称"], "物资": loot}
        d["路线"] = []
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec,
                                   f"😴 一只{r['名称']}正睡得沉，旁边摆着一份{loot}……")

    if kind == "钥匙":
        d["路线"] = []
        if random.random() < 0.90:
            d["钥匙"] = int(d.get("钥匙", 0)) + 1
            d["钥匙步"] = int(d.get("步", 0))
            got = (f"🗝️ 你在{r['名称']}旁捡到一把{r['名称']}，收进怀里"
                   f"（钥匙 ×{d['钥匙']}）\n"
                   "💡 接下来 2~3 步内可能遇到需要钥匙的锁门；换层后钥匙会作废")
        else:
            got = f"🗝️ 你捡起{r['名称']}，一捏就碎成了铁锈末——是假的"
        tip = _finish_step(user, d, layer)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec, got, tip)

    if kind == "锁门":
        if int(d.get("钥匙", 0)) <= 0:
            d["路线"] = []
            tip = _finish_step(user, d, layer, cost=2)
            save_data(user_data)
            return await _panel_reply(
                user_key, user, d, rec,
                f"🔒 你走到{r['名称']}前，锁扣纹丝不动——需要一把钥匙才能打开"
                "\n（白跑一趟，消耗 2 行动点）",
                tip)
        d["待选门"] = {"层": layer, "名称": r["名称"]}
        d["路线"] = []
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec,
                                   f"🔒 你面前是{r['名称']}，锁眼和你怀里的钥匙很像……")

    if kind == "魔物":
        _spawn_fight(d, layer, "精英" if r.get("精英") else "小怪")
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec,
                                   f"你顺着小路走进【{r['名称']}】的地盘，四周忽然安静下来……")

    if kind == "探索":
        got = _explore(d, layer, r["名称"])
        tip = _finish_step(user, d, layer)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec, got, tip)

    if kind == "休息":
        healed = min(d["血上限"], d["血量"] + max(1, d["血上限"] // 5))
        gained = healed - d["血量"]
        d["血量"] = healed
        tip = _finish_step(user, d, layer)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec,
                                   f"🛌 在【{r['名称']}】休整，回复 {fmt_num(gained)} 点血量", tip)

    if kind == "陷阱":
        got = _trap(user, d, layer, r["名称"])
        if _fresh_rec(user).get("进行中") is None:
            return _reply(user_key, got)
        tip = _finish_step(user, d, layer)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec, got, tip)

    if kind == "秘宝":
        got = _treasure(d, layer, r["名称"])
        tip = _finish_step(user, d, layer, cost=2)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec, got + "\n（消耗 2 行动点）", tip)

    if kind == "捷径":
        got, boss_now = _shortcut(d, layer, r["名称"])
        if boss_now:
            _spawn_fight(d, layer, "BOSS")
            tip = ""
        else:
            tip = _finish_step(user, d, layer, cost=2)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec, got + "\n（消耗 2 行动点）", tip)

    if kind == "奇遇":
        got = _wonder(user, d, layer, r["名称"])
        tip = _finish_step(user, d, layer, cost=3)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec, got + "\n（消耗 3 行动点）", tip)

    if kind == "门":
        got, extra_steps = _mystery_door(user, d, layer, r["名称"])
        if _fresh_rec(user).get("进行中") is None:
            return _reply(user_key, got)
        tip = _finish_step(user, d, layer, cost=2)
        # 「被门送出去 n 步」：额外推进，并重刷路线
        if extra_steps and not d.get("战斗") and not d.get("待选"):
            d["步"] += extra_steps
            _make_routes(d, layer)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec, got + "\n（消耗 2 行动点）", tip)

    if kind == "祭坛":
        got = _altar(d, layer, r["名称"])
        if _fresh_rec(user).get("进行中") is None:
            return _reply(user_key, got)
        tip = _finish_step(user, d, layer)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec, got, tip)

    if kind == "赌坊":
        got = _gamble(d, layer, r["名称"])
        if _fresh_rec(user).get("进行中") is None:
            return _reply(user_key, got)
        tip = _finish_step(user, d, layer)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec, got, tip)

    # 路人求助
    d["路人"] = {"好人": random.random() < 0.70, "层": layer, "名称": r["名称"]}
    d["路线"] = []
    save_data(user_data)
    return _reply(user_key, _panel(user, d, rec,
                                   f"🧙 路边遇到一位{r['名称']}，他捂着伤口向你伸手……"))


def _clear_coin(layer):
    """本层通关的基准铜币，其余路线的收益都按它取比例（与 _clear_layer 保持一致）"""
    return 300 * (1.35 ** (layer - 1))


def _route_coin(layer, share, jitter=0.25):
    """按占通关收益的比例给一条路线的铜币，带浮动"""
    base = _clear_coin(layer) * share
    return max(1, int(base * (1 + random.uniform(-jitter, jitter))))


def _route_gold(layer, share, jitter=0.25):
    """同上，但以金币结算（1 金币 = 100 铜币）"""
    return max(1, _route_coin(layer, share, jitter) // 100)


def _explore(d, layer, name):
    p = d["暂存"]
    roll = random.random()
    if roll < 0.45:
        n = _route_coin(layer, 0.03)
        p["铜币"] += n
        return random.choice([
            f"📦 你在【{name}】的碎石堆里翻出一小袋铜币 +{fmt_num(n)}（暂存）",
            f"📦 【{name}】的角落里塞着铜币 +{fmt_num(n)}，被你一眼瞧见（暂存）",
            f"📦 你随手扒开【{name}】，铜币 +{fmt_num(n)} 叮叮当当滚了出来（暂存）",
        ])
    if roll < 0.65:
        n = random.randint(1, 3)
        p["下品灵石"] += n
        return random.choice([
            f"📦 你在【{name}】摸到温润的下品灵石 ×{n}（暂存）",
            f"📦 【{name}】深处散着灵光，凑近一看是下品灵石 ×{n}（暂存）",
        ])
    if roll < 0.80:
        n = _route_coin(layer, 0.024, jitter=0.15)
        p["经验"] += n
        return random.choice([
            f"📦 你在【{name}】静坐片刻，心中若有所悟，经验 +{fmt_num(n)}（暂存）",
            f"📦 【{name}】的残壁上刻着几行字，你读懂了，经验 +{fmt_num(n)}（暂存）",
        ])
    if roll < 0.90:
        n = _route_gold(layer, 0.03)
        p["金币"] += n
        return random.choice([
            f"📦 【{name}】里居然藏着金币 +{fmt_num(n)}（暂存）",
            f"📦 你翻遍【{name}】，在夹层里找到金币 +{fmt_num(n)}（暂存）",
        ])
    healed = min(d["血上限"], d["血量"] + max(1, d["血上限"] // 10))
    gained = healed - d["血量"]
    d["血量"] = healed
    return f"🛌 【{name}】里有股清凉气息，你舒了口气，回复 {fmt_num(gained)} 点血量"


def _trap(user, d, layer, name):
    """陷阱：5% 概率直接清空血量（阵亡），其余按轻重两档扣血"""
    roll = random.random()
    if roll < 0.05:
        d["血量"] = 0
        return _fail(user, d, f"踩进【{name}】的连环杀阵，当场殒命")
    if roll < 0.30:
        # 轻伤档：固定 1~3 点，高层也不会疼到要死
        lost = random.randint(1, 3)
        d["血量"] = max(1, d["血量"] - lost)
        return random.choice([
            f"🕳️ 【{name}】的机关轻轻擦过你，只损失 {lost} 点血量",
            f"🕳️ 你踩到【{name}】的松动石块，踉跄了一下，损失 {lost} 点血量",
            f"🕳️ 【{name}】里一只小毒虫蹦出来咬了你一口，损失 {lost} 点血量",
        ])
    rate = 0.35 if roll < 0.70 else 0.15
    lost = max(1, int(d["血量"] * rate))
    d["血量"] = max(1, d["血量"] - lost)
    return random.choice([
        f"🕳️ 【{name}】的地面突然塌陷，你摔得灰头土脸，损失 {fmt_num(lost)} 点血量",
        f"🕳️ 你刚踏进【{name}】，暗藏的毒刺就扎了过来，损失 {fmt_num(lost)} 点血量",
        f"🕳️ 【{name}】里机关声一响，你连滚带爬躲开大半，还是损失 {fmt_num(lost)} 点血量",
    ])


def _treasure(d, layer, name):
    """秘宝：高消耗高回报，禁制反噬随层数变狠（40% 起，每 10 层 +5%，最高 75%）"""
    p = d["暂存"]
    risk = min(0.75, 0.40 + 0.05 * (layer // 10))
    if random.random() < 0.30:
        lost = max(1, int(d["血量"] * risk))
        d["血量"] = max(1, d["血量"] - lost)
        return random.choice([
            f"💎 【{name}】的守护禁制突然亮起，你被弹飞，损失 {fmt_num(lost)} 点血量，宝藏重新封死",
            f"💎 你伸手去拿【{name}】的宝物，禁制反噬，损失 {fmt_num(lost)} 点血量",
        ])
    gains = []
    n = _route_coin(layer, 0.20)
    p["铜币"] += n
    gains.append(f"铜币+{fmt_num(n)}")
    n2 = random.randint(3, 8) + layer // 3
    p["下品灵石"] += n2
    gains.append(f"下品灵石×{n2}")
    if random.random() < 0.4:
        g = _route_gold(layer, 0.20)
        p["金币"] += g
        gains.append(f"金币+{fmt_num(g)}")
    if layer >= 7 and random.random() < 0.5:
        chest, cnt = _roll_chest(layer)
        field = CHEST_BY_NAME[chest]["field"]
        p["宝箱"][field] = p["宝箱"].get(field, 0) + cnt
        gains.append(f"{chest}×{cnt}")
    return random.choice([
        f"💎 你在【{name}】满载而归：{'、'.join(gains)}（暂存）",
        f"💎 【{name}】的宝箱没上锁，你抱起一堆东西就走：{'、'.join(gains)}（暂存）",
    ])


def _shortcut(d, layer, name):
    """捷径：可能提前遇到 BOSS，也可能掉进陷阱"""
    roll = random.random()
    if roll < 0.25:
        return f"🌀 【{name}】突然启动，轰的一声把你往前送——BOSS 的气息扑面而来！", True
    if roll < 0.55:
        lost = max(1, int(d["血量"] * 0.20))
        d["血量"] = max(1, d["血量"] - lost)
        return random.choice([
            f"🌀 【{name}】是个塌陷通道，你一路磕碰，损失 {fmt_num(lost)} 点血量",
            f"🌀 你钻进【{name}】，通道半途崩了，你被碎石砸中，损失 {fmt_num(lost)} 点血量",
        ]), False
    p = d["暂存"]
    n = _route_coin(layer, 0.06, jitter=0.2)
    p["经验"] += n
    return random.choice([
        f"🌀 你抄近路穿过【{name}】，脚下轻快了不少，经验 +{fmt_num(n)}（暂存）",
        f"🌀 【{name}】直通深处，省了一大段路，经验 +{fmt_num(n)}（暂存）",
    ]), False


def _wonder(user, d, layer, name):
    """奇遇：温泉 / 神秘商人 / 命运轮盘"""
    p = d["暂存"]
    roll = random.random()
    if roll < 0.30:
        gained = d["血上限"] - d["血量"]
        d["血量"] = d["血上限"]
        return f"❓ 【{name}】是一汪温泉，回满血量（+{fmt_num(gained)}）"
    if roll < 0.60:
        cost = int(50 * (1.30 ** (layer - 1)))
        if int(user.get("金币", 0)) >= cost:
            user["金币"] = int(user["金币"]) - cost
            eq_name = random.choice(_equip_pool(layer + 2))
            eq_q = _roll_equip_quality(layer + 2)
            p["装备"].append((eq_name, eq_q))
            return (f"❓ 神秘商人收下 {fmt_num(cost)} 金币，交给你 "
                    f"{eq_name}·{QUALITY_TAG.get(eq_q, eq_q)}（通关后发放）")
        return "❓ 神秘商人摊开手掌索要金币，你囊中羞涩，他摇头离开"
    if roll < 0.80:
        n = _route_gold(layer, 0.05)
        p["金币"] += n
        return f"❓ 命运轮盘转出财运，金币 +{fmt_num(n)}（暂存）"
    lost = max(1, int(d["血量"] * 0.50))
    d["血量"] = max(1, d["血量"] - lost)
    return f"❓ 命运轮盘转出厄运，损失 {fmt_num(lost)} 点血量"


def _altar(d, layer, name):
    """祭坛：献祭 12% 血上限换资源，小概率反噬"""
    p = d["暂存"]
    cost = max(1, int(d["血上限"] * 0.12))
    if d["血量"] <= cost:
        return f"🩸 【{name}】要的是鲜血，你看一眼自己的伤，绕开了"
    d["血量"] -= cost
    roll = random.random()
    if roll < 0.55:
        n = _route_coin(layer, 0.08)
        p["铜币"] += n
        return (f"🩸 你在【{name}】前划开手掌，血珠落进石槽，"
                f"铜币 +{fmt_num(n)}（暂存，献祭 {fmt_num(cost)} 血）")
    if roll < 0.85:
        n = random.randint(2, 5)
        p["下品灵石"] += n
        return (f"🩸 【{name}】吞下鲜血，吐出下品灵石 ×{n}"
                f"（暂存，献祭 {fmt_num(cost)} 血）")
    lost = max(1, int(d["血上限"] * 0.10))
    d["血量"] = max(1, d["血量"] - lost)
    return (f"🩸 【{name}】的雕像睁开了眼，反噬又抽走 {fmt_num(lost)} 血"
            f"（共献祭 {fmt_num(cost + lost)} 血）")


def _gamble(d, layer, name):
    """赌坊：押 10% 血上限赌一场，输了再罚一笔"""
    stake = max(1, int(d["血上限"] * 0.10))
    if d["血量"] <= stake:
        return f"🎲 【{name}】的赌局要押 {fmt_num(stake)} 血，你伤得太重，转身走开"
    d["血量"] -= stake
    if random.random() < 0.48:
        n = _route_coin(layer, 0.12)
        d["暂存"]["铜币"] += n
        return (f"🎲 你在【{name}】押上 {fmt_num(stake)} 血，赢了！"
                f"铜币 +{fmt_num(n)}（暂存）")
    lost = max(1, int(d["血上限"] * 0.06))
    d["血量"] = max(1, d["血量"] - lost)
    return f"🎲 【{name}】的庄家笑着收走血注，又罚你 {fmt_num(lost)} 血"


def _mystery_door(user, d, layer, name):
    """神秘门：结果完全随机（加血 / 掉血 / 被抢暂存 / 送出去若干步 / 回行动点）"""
    roll = random.random()
    if roll < 0.22:
        gained = max(1, int(d["血上限"] * random.uniform(0.25, 0.45)))
        before = d["血量"]
        d["血量"] = min(d["血上限"], d["血量"] + gained)
        real = d["血量"] - before
        return random.choice([
            f"🚪 推开【{name}】，门后石台上一枚温润灵丹，服下后血量 +{fmt_num(real)}",
            f"🚪 【{name}】后藏着一汪灵泉，你捧水饮下，血量 +{fmt_num(real)}",
        ]), 0
    if roll < 0.47:
        lost = max(1, int(d["血上限"] * random.uniform(0.20, 0.35)))
        d["血量"] = max(1, d["血量"] - lost)
        return random.choice([
            f"🚪 【{name}】后是一片血色雾气，你被侵蚀，血量 -{fmt_num(lost)}",
            f"🚪 你踏进【{name}】，门后机关射出飞针，血量 -{fmt_num(lost)}",
        ]), 0
    if roll < 0.68:
        p = d["暂存"]
        parts = []
        for k in ("铜币", "金币", "经验"):
            v = int(p.get(k, 0) or 0)
            if v > 0:
                take = int(v * random.uniform(0.30, 0.60))
                p[k] = v - take
                parts.append(f"{k} -{fmt_num(take)}")
        if parts:
            return f"🚪 【{name}】里伸出一只枯手，抢走了部分暂存奖励：{'、'.join(parts)}", 0
        return f"🚪 【{name}】后空无一物，枯手摸索半天什么也没摸到（穷也是一种保护）", 0
    if roll < 0.90:
        n = random.randint(2, 4)
        return random.choice([
            f"🚪 【{name}】的尽头是一道传送符文，光一闪，你被直接送向前方 {n} 步",
            f"🚪 你穿过【{name}】，脚下忽然悬空，再站稳时已到了 {n} 步之外",
        ]), n
    d["行动点"] = min(d.get("行动点上限", DUNGEON_ACTIONS),
                      int(d.get("行动点", 0) or 0) + 3)
    return random.choice([
        f"🚪 【{name}】后是一间静室，你静坐片刻，行动点恢复 3 点",
        f"🚪 门后香火未灭，你歇了半炷香，行动点恢复 3 点",
    ]), 0


@zc_command("喝汤", "喝热汤")
async def dungeon_soup(ctx):
    """热汤：副本专用补给（种地「制作 热汤」），回 25% 血量，不消耗行动点"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    d = _fresh_rec(user).get("进行中")
    if not d:
        return _reply(user_key, "🍲 你现在不在副本里\n💡 热汤是副本专用补给")
    if int(user.get("热汤", 0) or 0) <= 0:
        return _reply(user_key, "🍲 你没有热汤了\n💡 灵田厨房：打包食材 → 制作 热汤")
    mx = max(1, int(d.get("血上限") or hp_max(user)))
    now = max(0, int(d.get("血量", 0)))
    if now >= mx:
        return _reply(user_key, f"🍲 血量已满（{fmt_num(now)}/{fmt_num(mx)}），先留着吧")
    user["热汤"] = int(user["热汤"]) - 1
    healed = max(1, int(round(mx * 0.25)))
    d["血量"] = min(mx, now + healed)
    save_data(user_data)
    return _reply(user_key,
                  f"🍲 你喝下一碗热汤，身上暖过来：{fmt_num(now)} → {fmt_num(d['血量'])}"
                  f"（剩 {user['热汤']} 份）")


@zc_command("回血", "回复血量")
async def dungeon_heal(ctx):
    """回血药：只对世界BOSS/身上的生命值生效，副本内禁止使用"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    d = _fresh_rec(user).get("进行中")
    if d:
        return _reply(user_key,
                      "🩹 副本里不能用回血药\n"
                      "💡 回血药只对世界BOSS / 身上的生命值生效\n"
                      "💡 副本内只能靠【休息】等正常手段回血")

    if int(user.get("回血药", 0) or 0) <= 0:
        return _reply(user_key, "🩹 你身上没有回血药\n💡 商店/每日特供可购买（SVIP 最方便）")

    mx = hp_max(user)
    now = hp_now(user)
    if now >= mx:
        return _reply(user_key, f"🩹 生命值已满（{fmt_num(now)}/{fmt_num(mx)}），不必浪费一瓶")
    user["回血药"] = int(user["回血药"]) - 1
    healed = max(1, int(mx * 0.30))
    hp_set(user, min(mx, now + healed))
    save_data(user_data)
    return _reply(user_key, f"🩹 你灌下一瓶回血药，生命值 {fmt_num(now)} → {fmt_num(hp_now(user))}"
                            f"（剩余 {user['回血药']} 瓶）")


@zc_command("帮助他")
async def dungeon_help(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    d = (_fresh_rec(user).get("进行中"))
    if not d or not d.get("路人"):
        return None
    hint = _blocking_sacrifice(user, d)
    if hint:
        return _reply(user_key, hint)
    info = d["路人"]
    layer = d["层"]
    who = info.get("名称") or "修士"
    d["路人"] = None
    if info.get("好人"):
        p = d["暂存"]
        kind = random.random()
        if kind < 0.4:
            n = int(random.randint(30, 70) * (1.15 ** (layer - 1)))
            p["铜币"] += n
            got = random.choice([
                f"那{who}连声道谢，塞给你铜币 +{fmt_num(n)}",
                f"他缓过来后摸出一把铜币 +{fmt_num(n)} 递过来",
            ])
        elif kind < 0.75:
            n = random.randint(1, 3)
            p["下品灵石"] += n
            got = f"他感激地送上下品灵石 ×{n}"
        else:
            n = int(random.randint(30, 80) * (1.1 ** (layer - 1)))
            p["金币"] += n
            got = random.choice([
                f"他掏出一把金币 +{fmt_num(n)} 当谢礼",
                f"他郑重地递来金币 +{fmt_num(n)}，说救命之恩记下了",
            ])
        tip = _finish_step(user, d, layer)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, _rec(user),
                                   f"🧙 原来他是个好人！{got}（暂存）", tip)

    taken = max(1, int(d["血上限"] * random.uniform(0.15, 0.30)))
    d["血量"] = max(0, d["血量"] - taken)
    if d["血量"] <= 0:
        return _fail_reply(user_key, user, d, "被假装求助的歹徒偷袭，倒在血泊里")
    tip = _finish_step(user, d, layer)
    save_data(user_data)
    return await _panel_reply(user_key, user, d, _rec(user),
                               random.choice([
                                   f"🗡️ 他根本不是受伤的路人！趁你弯腰时捅了一刀，损失 {fmt_num(taken)} 点血量",
                                   f"🗡️ 你刚伸手去扶，{who}反手一刀，损失 {fmt_num(taken)} 点血量",
                               ]), tip)


@zc_command("无视")
async def dungeon_ignore(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    d = (_fresh_rec(user).get("进行中"))
    if not d:
        return None
    hint = _blocking_sacrifice(user, d)
    if hint:
        return _reply(user_key, hint)
    # 新路线的「无视」分支
    if d.get("待选箱"):
        d["待选箱"] = None
        tip = _finish_step(user, d, d["层"])
        save_data(user_data)
        return await _panel_reply(user_key, user, d, _rec(user),
                                   "🎁 你多看了那箱子一眼，还是绕开了——"
                                   "毕竟被咬过的修士都劝别人别手欠", tip)
    if d.get("待选睡"):
        d["待选睡"] = None
        tip = _finish_step(user, d, d["层"])
        save_data(user_data)
        return await _panel_reply(user_key, user, d, _rec(user),
                                   "😴 你屏住呼吸从它身边绕过去，连灰都没带起一粒", tip)
    if d.get("待选门"):
        d["待选门"] = None
        tip = _finish_step(user, d, d["层"], cost=2)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, _rec(user),
                                   "🔒 你摸了摸那扇门，还是收回了手——门后是什么，谁知道呢"
                                   "\n（消耗 2 行动点）", tip)
    if not d.get("路人"):
        return None
    d["路人"] = None
    tip = _finish_step(user, d, d["层"])
    save_data(user_data)
    return await _panel_reply(user_key, user, d, _rec(user),
                               random.choice([
                                   "🧙 你摆摆手绕过他，继续赶路",
                                   "🧙 你假装没看见，加快脚步走开了",
                               ]), tip)


@zc_command("侦察")
async def dungeon_scout(ctx):
    """花 1 行动点看清这一步每条路线的收益比例与坑。"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    rec = _fresh_rec(user)
    d = rec.get("进行中")
    if not d:
        return None
    hint = _blocking_sacrifice(user, d)
    if hint:
        return _reply(user_key, hint)
    if not d.get("路线"):
        return _reply(user_key, "现在没什么可侦察的\n💡 先处理眼前的事")
    if d.get("已侦察步") == d.get("步"):
        return _reply(user_key, "这一步已经看清过了\n💡 直接【前进 序号】")
    if int(d.get("行动点", 0)) < 1:
        return _reply(user_key, "行动点不够侦察了\n💡 【前进 序号】挑一条便宜的路，或【撤退】")
    d["已侦察步"] = d["步"]
    d["行动点"] = max(0, int(d.get("行动点", 0)) - 1)
    save_data(user_data)
    return await _panel_reply(user_key, user, d, rec,
                               "🔍 你顺着石壁慢慢摸过去，把前路看了个大概（消耗 1 行动点）")


@zc_command("打开")
async def dungeon_open_box(ctx):
    """奇怪的箱子：一半是普通箱，一半会被宝箱怪咬住。"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    rec = _fresh_rec(user)
    d = rec.get("进行中")
    if not d:
        return None
    hint = _blocking_sacrifice(user, d)
    if hint:
        return _reply(user_key, hint)
    box = d.get("待选箱")
    if not box:
        return _reply(user_key, "这里没有能打开的箱子")
    d["待选箱"] = None
    layer = int(box.get("层") or d["层"])
    p = d["暂存"]
    if random.random() < 0.50:
        n = _route_coin(layer, 0.10)
        p["铜币"] += n
        extra = ""
        if random.random() < 0.40:
            s = random.randint(1, 3)
            p["下品灵石"] += s
            extra = f"｜下品灵石 ×{s}"
        tip = _finish_step(user, d, layer)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec,
                                   f"🎁 箱子里码着一叠铜币 +{fmt_num(n)}{extra}（暂存）", tip)
    _spawn_fight(d, layer, "小怪")
    if d.get("战斗"):
        d["战斗"]["名称"] = "宝箱怪"
        d["战斗"]["宝箱怪"] = True
        d["战斗"]["总血量"] = int(d["战斗"]["总血量"] * 1.15)
        d["战斗"]["血量"] = d["战斗"]["总血量"]
    save_data(user_data)
    return await _panel_reply(
        user_key, user, d, rec,
        f"🦷 你刚把手伸进【{box.get('名称')}】，箱盖猛地弹开——"
        "里面不是铜币，是一只宝箱怪，它咬住了你的袖子！")


@zc_command("潜行")
async def dungeon_sneak(ctx):
    """熟睡的精英怪：偷走旁边的高级物资，有几率惊醒它。"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    rec = _fresh_rec(user)
    d = rec.get("进行中")
    if not d:
        return None
    hint = _blocking_sacrifice(user, d)
    if hint:
        return _reply(user_key, hint)
    sp = d.get("待选睡")
    if not sp:
        return _reply(user_key, "这里没有睡着的怪物可偷")
    layer = int(sp.get("层") or d["层"])
    loot = sp.get("物资") or "宝箱"
    p = d["暂存"]
    if random.random() < 0.65:
        d["待选睡"] = None
        if loot == "宝箱":
            chest, cnt = _roll_chest(layer)
            field = CHEST_BY_NAME[chest]["field"]
            p["宝箱"][field] = p["宝箱"].get(field, 0) + cnt
            got = f"🤫 你屏住呼吸把{chest} ×{cnt} 摸走了（暂存）"
        elif loot == "灵宠令":
            n = random.randint(1, 2)
            p.setdefault("灵宠令", 0)
            p["灵宠令"] += n
            got = f"🤫 你摸走灵宠令 ×{n}（暂存）"
        elif loot == "金币":
            n = _route_gold(layer, 0.25)
            p["金币"] += n
            got = f"🤫 你摸走金币 +{fmt_num(n)}（暂存）"
        elif loot == "钻石":
            n = 1
            p.setdefault("钻石", 0)
            p["钻石"] += n
            got = f"🤫 你摸走钻石 ×{n}（暂存）"
        else:
            n = random.randint(5, 10) + layer // 5
            p["下品灵石"] += n
            got = f"🤫 你摸走一捧下品灵石 ×{n}（暂存）"
        tip = _finish_step(user, d, layer)
        save_data(user_data)
        return await _panel_reply(user_key, user, d, rec,
                                   f"{got}\n那只{sp.get('名称')}翻了个身，还好没醒", tip)
    d["待选睡"] = None
    _spawn_fight(d, layer, "精英")
    save_data(user_data)
    return await _panel_reply(
        user_key, user, d, rec,
        f"💥 你踩到了地上的碎石，{sp.get('名称')}睁开了眼——它比看上去更凶！")


@zc_command("开门")
async def dungeon_open_locked(ctx):
    """被锁的门：消耗 1 把钥匙，门后大概率是厚礼，小概率是精英怪。"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    rec = _fresh_rec(user)
    d = rec.get("进行中")
    if not d:
        return None
    hint = _blocking_sacrifice(user, d)
    if hint:
        return _reply(user_key, hint)
    door = d.get("待选门")
    if not door:
        return _reply(user_key, "这里没有锁着的门")
    if int(d.get("钥匙", 0)) <= 0:
        return _reply(user_key, "你手里没有钥匙，这扇门打不开\n💡 【无视】绕过去（钥匙换层就作废，本层没用掉就白捡了）")
    layer = int(door.get("层") or d["层"])
    d["待选门"] = None
    d["钥匙"] = max(0, int(d.get("钥匙", 1)) - 1)
    roll = random.random()
    if roll < 0.15:
        tip = _finish_step(user, d, layer, cost=2)
        save_data(user_data)
        return await _panel_reply(
            user_key, user, d, rec,
            f"🔒 你把钥匙插进【{door.get('名称')}】的锁眼，转了半圈就卡住了——"
            "这把钥匙开不了这扇门，钥匙也断在了里面", tip)
    if roll < 0.35:
        _spawn_fight(d, layer, "精英")
        save_data(user_data)
        return await _panel_reply(
            user_key, user, d, rec,
            f"🔒 门开了，里面没有宝物，只有一只等着你的精英怪守着门后！")
    p = d["暂存"]
    n = _route_coin(layer, 0.30)
    p["铜币"] += n
    parts = [f"铜币+{fmt_num(n)}"]
    s = random.randint(5, 12) + layer // 4
    p["下品灵石"] += s
    parts.append(f"下品灵石×{s}")
    if random.random() < 0.50:
        g = _route_gold(layer, 0.20)
        p["金币"] += g
        parts.append(f"金币+{fmt_num(g)}")
    if layer >= 5 and random.random() < 0.45:
        chest, cnt = _roll_chest(layer)
        field = CHEST_BY_NAME[chest]["field"]
        p["宝箱"][field] = p["宝箱"].get(field, 0) + cnt
        parts.append(f"{chest}×{cnt}")
    tip = _finish_step(user, d, layer, cost=2)
    save_data(user_data)
    return await _panel_reply(
        user_key, user, d, rec,
        f"🔓 锁应声而开，门后堆着的东西比你预想的多：{'、'.join(parts)}（暂存）", tip)


@zc_command("攻击")
async def dungeon_attack(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    d = (_fresh_rec(user).get("进行中"))
    if not d:
        return None
    hint = _blocking_sacrifice(user, d)
    if hint:
        return _reply(user_key, hint)
    if not d.get("战斗"):
        info = d.get("路人")
        if info:
            # 隐藏指令：攻击路人 —— 70% 现出原形（大概率精英），30% 真的是普通人逃走
            d["路人"] = None
            who = info.get("名称") or "修士"
            layer = d["层"]
            if random.random() < 0.70:
                kind = "精英" if random.random() < 0.80 else "小怪"
                _spawn_fight(d, layer, kind)
                mob = d["战斗"]
                mob_name, mob_kind = mob["名称"], mob["类型"]
                text = _fight(user, d)
                head = (f"🗡️ 你冷不防出手！那{who}惨叫一声撕下人皮——"
                        f"竟是一头【{mob_name}】（{mob_kind}）！\n")
                save_data(user_data)
                # 现出原形的怪被击杀后，可能直接生成了本层 BOSS，用新 mob 发图
                reply_mob = d.get("战斗") or mob
                if _fresh_rec(user).get("进行中"):
                    return await _fight_reply(user_key, _panel(user, d, _rec(user), head + text),
                                              reply_mob, d.get("结算图"))
                return await _fight_reply(user_key, head + text, reply_mob, d.get("结算图"))
            tip = _finish_step(user, d, layer)
            save_data(user_data)
            body = f"🗡️ 你一拳挥过去，{who}连滚带爬地逃走了……原来他真是个普通人"
            if _fresh_rec(user).get("进行中"):
                return await _panel_reply(user_key, user, d, _rec(user), body, tip)
            return _reply(user_key, body + ("\n" + tip if tip else ""))
        return _reply(user_key, "当前没有战斗\n💡 【前进 序号】继续探索")
    mob = d["战斗"]
    erase = _tier8_erase(user, d, mob)
    if erase:
        save_data(user_data)
        return _reply(user_key, erase)
    text = _fight(user, d)
    save_data(user_data)
    card = d.pop("结算图", None)
    # 击杀小怪/精英后，_finish_step 可能直接生成了本层 BOSS 并写入 d["战斗"]，
    # 必须用新 mob 回复，否则不会发出 BOSS 详细图
    reply_mob = d.get("战斗") or mob
    if _fresh_rec(user).get("进行中"):
        return await _fight_reply(user_key, _panel(user, d, _rec(user), text), reply_mob, card)
    return await _fight_reply(user_key, text, reply_mob, card)


@zc_command("等死")
async def dungeon_give_up(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    d = (_fresh_rec(user).get("进行中"))
    hint = _blocking_sacrifice(user, d) if d else None
    if hint:
        return _reply(user_key, hint)
    if not d or not d.get("战斗"):
        return None
    mob = d["战斗"]
    erase = _tier8_erase(user, d, mob)
    if erase:
        save_data(user_data)
        return _reply(user_key, erase)
    d["血量"] = 0
    d["战斗"] = None
    return _fail_reply(user_key, user, d, "放弃挣扎，被当场打死")


def _escape_keep(user_key, user, d, mob, ratio, tag, prefix):
    """从无法战胜的 BOSS 手里逃出：按比例带走暂存，副本结束"""
    rec = _rec(user)
    kept_p = _prune_stash(d["暂存"], ratio)
    kept_brief = _pending_brief(kept_p)
    _grant(user, kept_p)
    lost_p = _diff_stash(d["暂存"], kept_p)
    lost_brief = _pending_brief(lost_p)
    rec["进行中"] = None
    save_data(user_data)
    lines = [
        prefix,
        f"🌀 本次副本结束，第 {d['层']} 层没打完（从{tag} BOSS 手里逃生不算通关）",
        f"📦 带走：{kept_brief if kept_brief else '无'}",
    ]
    if lost_brief:
        lines.append(f"💨 没拿稳的：{lost_brief}")
    lines.append(f"🏅 最高通关记录：第 {rec['最高层']} 层")
    scene, tip = _flavor("escape")
    quip = "打不过就跑，不丢人。"
    d["结算图"] = {
        "kind": "escape",
        "结果": "逃生成功",
        "层": int(d["层"]),
        "最高层": int(rec["最高层"] or 0),
        "带走": kept_brief,
        "丢失": lost_brief,
        "标签": tag,
        "场景": scene,
        "提示": tip,
        "吐槽": quip,
    }
    return _reply(user_key, "\n".join(lines), d.pop("结算图", None))


async def _escape_tier7(user_key, user, d, mob):
    """超阶 BOSS：逃跑成功率最高（按人设），但可能触发「代价撤离」"""
    name = mob["名称"]
    base = mob.get("原名") or name
    rate = boss_escape_rate(base, 7, default=DUNGEON_T7_ESCAPE)
    ok_line = boss_dialogue(base, "逃跑成功")
    price_line = boss_dialogue(base, "代价撤离")
    kill_line = boss_dialogue(base, "击杀")
    if random.random() >= rate:
        raw = max(1, int(d["血上限"] * random.uniform(0.60, 1.00)))
        d["血量"] = max(0, d["血量"] - raw)
        if d["血量"] <= 0:
            return _reply(user_key,
                          f"❌ 逃跑失败！【{name}】只是抬了抬手，"
                          f"{fmt_num(raw)} 点伤害把你拍在地上\n"
                          + (f"💬 {kill_line}\n" if kill_line else "")
                          + _fail(user, d, "逃跑失败，被超阶 BOSS 拍死"),
                          d.pop("结算图", None))
        save_data(user_data)
        return await _fight_reply(
            user_key,
            _panel(user, d, _rec(user),
                   f"❌ 逃跑失败！【{name}】追上来随手一挥，"
                   f"你损失 {fmt_num(raw)} 点血量\n"
                   "它依旧站在原地，血量没有一丝变化——只能继续【逃跑】或【等死】"),
            mob)
    if random.random() < DUNGEON_T7_PRICE_CHANCE:
        hit = max(1, int(d["血上限"] * random.uniform(*DUNGEON_T7_PRICE_HIT)))
        d["血量"] = max(0, d["血量"] - hit)
        if d["血量"] <= 0:
            return _reply(user_key,
                          (f"💥 代价撤离！{price_line}\n" if price_line
                           else "💥 代价撤离！你确实逃了出去，但余波追上了你。\n")
                          + f"你损失 {fmt_num(hit)} 点血量……\n"
                          + (f"💬 {kill_line}\n" if kill_line else "")
                          + _fail(user, d, "代价撤离伤重不治"),
                          d.pop("结算图", None))
        return _escape_keep(
            user_key, user, d, mob, DUNGEON_T7_KEEP_RATIO, "超阶",
            (f"💥 代价撤离！{price_line}\n" if price_line
             else f"💥 代价撤离！【{name}】的余波击中了你，")
            + f"损失 {fmt_num(hit)} 点血量，但你活着逃了出来")
    return _escape_keep(
        user_key, user, d, mob, DUNGEON_T7_KEEP_RATIO, "超阶",
        f"🏃 {ok_line}" if ok_line
        else f"🏃 你屏住呼吸，从【{name}】的视线边缘一点点挪了出去……")


async def _escape_tier8(user_key, user, d, mob):
    """超限 BOSS：逃跑率更低（按人设），且做出选择时可能被直接抹除"""
    name = mob["名称"]
    base = mob.get("原名") or name
    rate = boss_escape_rate(base, 8, default=DUNGEON_T8_ESCAPE)
    ok_line = boss_dialogue(base, "逃跑成功")
    kill_line = boss_dialogue(base, "击杀")
    if random.random() < DUNGEON_T8_INSTAKILL:
        d["血量"] = 0
        return _reply(user_key,
                      f"💀 你刚转过身，【{name}】的目光已经落在你身上——\n"
                      + (f"💬 {kill_line}\n" if kill_line else "")
                      + _fail(user, d, "被超限 BOSS 直接抹除"),
                      d.pop("结算图", None))
    if random.random() >= rate:
        d["血量"] = 0
        return _reply(user_key,
                      f"❌ 你拼尽全力向外冲，【{name}】却只是看了一眼——\n"
                      + (f"💬 {kill_line}\n" if kill_line else "")
                      + _fail(user, d, "逃跑失败，被超限 BOSS 抹杀"),
                      d.pop("结算图", None))
    return _escape_keep(
        user_key, user, d, mob, DUNGEON_T8_KEEP_RATIO, "超限",
        f"🏃 {ok_line}" if ok_line
        else f"🏃 你几乎是爬着逃出了【{name}】的领域……")


@zc_command("逃跑")
async def dungeon_escape(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    d = (_fresh_rec(user).get("进行中"))
    hint = _blocking_sacrifice(user, d) if d else None
    if hint:
        return _reply(user_key, hint)
    if not d or not d.get("战斗"):
        return None
    mob = d["战斗"]
    tier = int(mob.get("等级") or 0)
    if tier >= 8:
        return await _escape_tier8(user_key, user, d, mob)
    if tier >= 7:
        return await _escape_tier7(user_key, user, d, mob)
    is_special = bool(mob.get("特殊"))
    if is_special and mob["类型"] == "BOSS":
        # 特殊 BOSS 逃跑：成功率按人设（未配置的沿用 90%）
        base = mob.get("原名") or mob["名称"]
        rate = boss_escape_rate(base, 6, default=DUNGEON_BOSS_ESCAPE_SPECIAL)
        ok_line = boss_dialogue(base, "逃跑成功")
        kill_line = boss_dialogue(base, "击杀")
        if random.random() >= rate:
            # 秒杀分支
            d["血量"] = 0
            save_data(user_data)
            return _reply(user_key, (
                "❌ 你转身想跑——【{0}】只是轻轻抬手，"
                "你感觉整个人都被碾碎了……（秒杀，无视所有防御）\n".format(mob["名称"])
                + (f"💬 {kill_line}\n" if kill_line else "")
                + _fail(user, d, "被超阶 BOSS 秒杀")))
        # 成功分支：带部分暂存，副本结束不算通关
        rec = _rec(user)
        kept_p = _prune_stash(d["暂存"], DUNGEON_ESCAPE_KEEP_RATIO)
        kept_brief = _pending_brief(kept_p)
        _grant(user, kept_p)
        # 剩下的被夺走了
        lost_p = _diff_stash(d["暂存"], kept_p)
        lost_brief = _pending_brief(lost_p)
        rec["进行中"] = None
        save_data(user_data)
        lines = [
            f"🏃 {ok_line}" if ok_line
            else f"🏃 【{mob['名称']}】不屑地挥了挥手，你趁机钻进了它的影子里……",
            f"🌀 本次副本结束，第 {d['层']} 层没打完（逃跑不算通关），",
            f"📦 带走：{kept_brief if kept_brief else '无'}",
        ]
        if lost_brief:
            lines.append(f"💨 被夺走：{lost_brief}（超阶 BOSS 的威压让你没拿稳）")
        lines.append(f"🏅 最高通关记录：第 {rec['最高层']} 层")
        return _reply(user_key, "\n".join(lines))
    # —— 非特殊 BOSS 的逃跑逻辑（保持原样）——
    rate = DUNGEON_ESCAPE_RATE.get(mob["类型"], 0.40)
    if random.random() < rate:
        if mob["类型"] == "BOSS":
            # 从 BOSS 手里脱身：离开副本，但本层暂存奖励带走（不含通关保底）
            rec = _rec(user)
            kept = _pending_brief(d["暂存"])
            _grant(user, d["暂存"])
            rec["进行中"] = None
            save_data(user_data)
            return _reply(user_key, (
                f"🏃 你抓住 BOSS 换气的间隙，从它的阴影里钻了出去……\n"
                f"🌀 本次副本结束，第 {d['层']} 层没打完，但身上的东西你都带走了\n"
                f"📦 带走：{kept}\n"
                f"🏅 最高通关记录：第 {rec['最高层']} 层\n"
                "😮‍💨 江湖规矩：打不过就跑，这叫战略性转移。"))
        d["战斗"] = None
        tip = _finish_step(user, d, d["层"])
        save_data(user_data)
        return await _panel_reply(user_key, user, d, _rec(user),
                                   random.choice([
                                       f"🏃 你甩开【{mob['名称']}】跑出老远，本步没有获得奖励",
                                       f"🏃 你连滚带爬钻进灌木丛，把【{mob['名称']}】甩掉了，本步没有获得奖励",
                                       f"🏃 你一句「下次一定」就把【{mob['名称']}】甩开了，本步没有获得奖励",
                                       f"🏃 三十六计走为上，【{mob['名称']}】在原地看傻了，本步没有获得奖励",
                                   ]), tip)
    if mob["类型"] == "BOSS":
        # 逃跑失败：硬吃 BOSS 150% 伤害，仍留在战斗中
        raw = random.randint(mob["攻低"], mob["攻高"])
        taken = max(0, int(raw * DUNGEON_BOSS_ESCAPE_HIT))
        d["血量"] = max(0, d["血量"] - taken)
        if d["血量"] <= 0:
            return _reply(user_key, f"❌ 逃跑失败！【{mob['名称']}】一爪拍下 {fmt_num(taken)} 点伤害\n"
                                    + _fail(user, d, "逃跑路上被 BOSS 一掌拍死"),
                                    d.pop("结算图", None))
        save_data(user_data)
        return await _fight_reply(user_key, _panel(user, d, _rec(user),
                                       f"❌ 逃跑失败！【{mob['名称']}】追上来狠狠一击，"
                                       f"你被拍得气血翻涌，损失 {fmt_num(taken)} 点血量（150% 伤害）\n"
                                       "它站在你面前，仿佛在说：你跑啊。\n"
                                       "你还在它面前，跑不掉了——只能【攻击】或【等死】"), mob)
    if mob.get("宝箱怪"):
        # 宝箱怪只是贪吃，甩开它就行：掉一点血，这步结束
        lost = max(1, int(d["血上限"] * 0.03))
        d["血量"] = max(1, d["血量"] - lost)
        d["战斗"] = None
        tip = _finish_step(user, d, d["层"])
        save_data(user_data)
        return await _panel_reply(
            user_key, user, d, _rec(user),
            f"🏃 你猛地抽回袖子，宝箱怪咬掉你一层皮——损失 {fmt_num(lost)} 点血量，"
            "你顺势退开，它抱着箱子滚回了角落", tip)
    # 普通怪逃跑失败：先吃一击，然后被迫交战
    s = equip_stats(user)
    raw = random.randint(mob["攻低"], mob["攻高"])
    taken = max(0, raw - s["防御"] // 2)
    d["血量"] = max(0, d["血量"] - taken)
    if d["血量"] <= 0:
        return _fail_reply(user_key, user, d, "逃跑路上被追上，丢了性命")
    text = (f"❌ 逃跑失败！【{mob['名称']}】从背后给你一下，{fmt_num(taken)} 点伤害\n"
            f"「偷袭！不讲武德！」你只能硬着头皮转身迎敌——\n" + _fight(user, d))
    save_data(user_data)
    return await _fight_reply(user_key, text, mob, d.pop("结算图", None))


@zc_command("下一层")
async def dungeon_next(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    rec = _fresh_rec(user)
    d = rec.get("进行中")
    hint = _blocking_sacrifice(user, d) if d else None
    if hint:
        return _reply(user_key, hint)
    if not d or not d.get("待选"):
        return None
    d["层"] += 1
    d["步"] = 1
    d["行动点"] = d.get("行动点上限", DUNGEON_ACTIONS)
    d["已用"] = 0
    d["待选"] = False
    d["战斗"] = None
    d["路人"] = None
    # 献祭临时加成只在本层有效：踏入下一层立刻清除
    d.pop("献祭buff", None)
    # 钥匙也只在捡到它的那一层有用：换层即作废
    d.pop("钥匙", None)
    d.pop("钥匙步", None)
    _make_routes(d, d["层"])
    save_data(user_data)
    return _reply(user_key, _panel(user, d, rec, f"⬇️ 你踏入第 {d['层']} 层，空气里的灵气更浓了"))


# ============ 灵宠献祭 ============

# 献祭可加成的属性按稀有度累加：C 只回血；B 起逐级叠加
_SACRIFICE_STAT_TIERS = {
    "C": (),
    "B": ("攻击",),
    "A": ("攻击", "防御"),
    "S": ("攻击", "防御", "暴伤"),
    "SS": ("攻击", "防御", "暴伤", "速度"),
    "SSS": ("攻击", "防御", "暴伤", "速度", "穿透"),
}


def _sacrifice_pet_buff(pet, layer):
    """灵宠献祭后的临时加成。

    - C：只回满副本内血量，无属性加成
    - B：额外临时攻击
    - A：B + 临时防御
    - S：A + 大量爆伤
    - SS：S + 大量速度
    - SSS：SS + 穿透伤害

    加成倍率由灵宠等级决定：倍率 = 等级 / 10，50 级 ×5、满级 100 级 ×10（封顶 10 倍）。
    """
    from plugins.pet_data import PET_MAX_LEVEL
    rarity = str(pet.get("稀有度") or "C").upper().rstrip("+")
    lv = max(1, min(int(pet.get("等级", 1) or 1), PET_MAX_LEVEL))
    mult = round(min(10.0, lv / 10.0), 2)
    stats = _SACRIFICE_STAT_TIERS.get(rarity, ())
    return {
        "稀有度": rarity,
        "等级": lv,
        "倍率": mult,
        "加成属性": list(stats),
        "攻击倍率": mult if "攻击" in stats else 0.0,
        "防御倍率": mult if "防御" in stats else 0.0,
        "爆伤倍率": mult if "暴伤" in stats else 0.0,
        "速度倍率": mult if "速度" in stats else 0.0,
        "穿透倍率": mult if "穿透" in stats else 0.0,
    }


@zc_command("献祭灵宠", "献祭")
async def dungeon_sacrifice(ctx):
    """副本阵亡后，玩家主动选献祭灵宠满血复活"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    rec = _fresh_rec(user)
    d = rec.get("进行中")
    if not d or not d.get("等待献祭"):
        return None

    pet = user.get("灵宠")
    if not isinstance(pet, dict) or not pet:
        # 灵宠没了？可能是在等待期间灵宠被卖/送了
        d.pop("等待献祭", None)
        d.pop("死亡原因", None)
        return _reply(user_key, "❌ 你已经没有灵宠可以献祭了\n💡 回复【放弃】正常结束副本")

    # 永久删除灵宠
    pet_name = pet.get("名称", "无名")
    pet_rarity = pet.get("稀有度", "S")
    pet_lv = pet.get("等级", 1)
    user.pop("灵宠", None)

    # 计算 buff
    buff = _sacrifice_pet_buff(pet, int(d.get("层") or 1))

    # 献祭只回满副本内血量，不动玩家真实血量
    mx = hp_max(user)
    d["血上限"] = mx
    d["血量"] = mx

    # 把 buff 挂到副本字典上，后续战斗结算里读取；通关进入下一层时清除
    d["献祭buff"] = buff
    d.pop("等待献祭", None)
    d.pop("死亡原因", None)
    save_data(user_data)

    if buff["加成属性"] and buff["倍率"] > 1.0:
        buff_line = ("💪 临时加成：" + "、".join(
            f"{stat}×{buff['倍率']:g}" for stat in buff["加成属性"]) + "\n")
    else:
        buff_line = "💪 该灵宠只提供回血，没有额外的属性加成\n"
    return _reply(user_key, (
        f"💀 你献祭了【{pet_name}·{pet_rarity}·Lv.{pet_lv}】，"
        f"它的光芒没入你的身体……\n"
        f"✨ 副本内血量已回满！\n"
        f"{buff_line}"
        f"⏳ 临时加成只在本层有效，击杀本层 BOSS 进入下一层后自动消失\n"
        f"💡 继续战斗：【攻击】/【逃跑】/【等死】"))


@zc_command("放弃")
async def dungeon_give_up(ctx):
    """副本阵亡后，玩家选放弃 → 正常失败结算"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    rec = _fresh_rec(user)
    d = rec.get("进行中")
    if not d or not d.get("等待献祭"):
        return None

    reason = d.pop("死亡原因", "力竭倒下")
    d.pop("等待献祭", None)
    save_data(user_data)
    return _reply(user_key, _do_fail(user, d, reason))


# 拦截：等待献祭期间，除了【献祭灵宠】【放弃】，拒绝其他副本内指令
# 在每个副本指令最前面调用这个
def _blocking_sacrifice(user, d, hint="💀 你正等待灵宠献祭，回复【献祭灵宠】或【放弃】"):
    if d and d.get("等待献祭"):
        return hint
    return None


@zc_command("撤退")
async def dungeon_retreat(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    rec = _fresh_rec(user)
    d = rec.get("进行中")
    if not d:
        return None
    hint = _blocking_sacrifice(user, d)
    if hint:
        return _reply(user_key, hint)
    rec["进行中"] = None
    save_data(user_data)
    used = int(rec.get("今日进入次数", 0) or 0)
    dl = dungeon_daily_limit(user)
    remain = max(0, dl - used)
    if remain > 0:
        retry = f"🎫 今天还可进入 {remain}/{dl} 次（明天 0 点次数刷新）"
    else:
        retry = f"🚪 今天 {dl} 次机会已用完（明天 0 点次数刷新）"
    scene, tip = _flavor("retreat")
    quip = "见好就收，活着比什么都强。"
    if d.get("本层已清"):
        boss_name = str(d.get("本层BOSS") or "").strip()
        state = f"本层已通关（{boss_name} 已被击杀）" if boss_name else "本层已通关"
        note = "本层奖励已到账，走的步数不再扣行动点"
    else:
        state = "未通关，暂存已清空"
        note = f"本层走了 {int(d.get('已用', 0))} 步，未遇 BOSS，暂存已清空"
    d["结算图"] = {
        "kind": "retreat",
        "结果": "安全撤退",
        "层": int(d["层"]),
        "最高层": int(rec["最高层"] or 0),
        "剩余次数": f"{remain}/{dl}",
        "本层状态": state,
        "备注": note,
        "场景": scene,
        "提示": tip,
        "吐槽": quip,
    }
    return _reply(user_key, (
        f"🚪 你从第 {d['层']} 层撤退了\n"
        f"📦 已通关层的奖励已到账；"
        + ("本层奖励也已结算" if d.get("本层已清") else "本层未通关的暂存已清空")
        + "\n"
        f"🏅 最高通关：第 {rec['最高层']} 层\n"
        f"{retry}"), d.pop("结算图", None))


def _ladder_name(group_key, qq, user):
    """天梯展示名，带上佩戴的成就称号"""
    from plugins.achievements import titled_name
    return titled_name(group_key, qq, user.get("昵称") or qq)


@zc_command("副本榜", "副本天梯", "副本排行", "天梯榜")
async def dungeon_ladder(ctx):
    group_key = str(ctx.group_id)
    users = user_data.get(group_key, {})
    rows = []
    for qq, u in users.items():
        rec = u.get("副本")
        if not isinstance(rec, dict):
            continue
        lv = int(rec.get("最高层", 0) or 0)
        if lv > 0:
            rows.append((lv, int(rec.get("达成", 0) or 0),
                         _ladder_name(group_key, qq, u)))
    if not rows:
        return _reply(str(ctx.user_id),
                      "本群还没有人登上副本天梯\n💡 发【进入副本】成为第一个")
    rows.sort(key=lambda t: (-t[0], t[1]))
    out = []
    for lv, ts, nick in rows:
        date_str = datetime.fromtimestamp(ts).strftime("%m-%d") if ts else "--"
        out.append((nick, f"第 {lv} 层 · {date_str}"))
    return rank_card(
        "副本之榜",
        out,
        subtitle=f"最高通关层数 · 共 {len(rows)} 人上榜",
        style="dark",
    )
