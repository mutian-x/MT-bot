# -*- coding: utf-8 -*-
"""修仙数据表：境界 / 破境需求 / 属性加成

纯数据模块，不 import bot，避免循环引用。
境界用整数下标：0=凡体，1~9=炼气一~九层，10=筑基，11=金丹，12=元婴，
13=化神，14=虚神，15=炼虚，16=合体，17=大乘，18=渡劫一重，之后无限。
"""

REALM_NAMES = (
    ["凡体"]
    + [f"炼气{c}层" for c in "一二三四五六七八九"]
    + ["筑基", "金丹", "元婴", "化神", "虚神", "炼虚", "合体", "大乘"]
    + ["渡劫一重"]
)

CULTIVATION_LEVEL_MIN = 10     # 10 级才能从凡体吃开脉丹入炼气一层

# 丹药轮换表（特惠商店每天固定 1 格，按日期轮换）
# 炼气内部不再消耗丹药，只在跨大境界时需要
PILLS = ["开脉丹", "筑基丹", "结金丹", "结婴丹",
         "化神丹", "虚神丹", "炼虚丹", "合体丹", "大乘丹", "渡劫丹",
         "固元丹", "凝气丹", "护脉丹"]

# 丹药售价（钻石）：特惠商店与破境面板共用这一份
PILL_PRICE = {"开脉丹": 2, "筑基丹": 8, "结金丹": 12,
              "结婴丹": 15, "化神丹": 18, "虚神丹": 22, "炼虚丹": 26,
              "合体丹": 30, "大乘丹": 35, "渡劫丹": 40,
              "固元丹": 5, "凝气丹": 6, "护脉丹": 8}

# 辅助丹（全部自动消耗，玩家不需要手动吃）
#   固元丹：小境界缺「本境界主丹」时自动顶替
#   凝气丹：破境时自动吃一颗，本次成功率 +15%
#   护脉丹：破境失败时自动吃一颗，保住灵气不清空
AUTO_PILLS = ("固元丹", "凝气丹", "护脉丹")
PILL_SUB = "固元丹"
PILL_RATE_BONUS = 15



# 境界乘区：叠加在固定加成之上，让后期修仙真正有质变
REALM_MULT_STEP = 0.015      # 炼气每层 +1.5%
REALM_MULT_MAJOR = 1.15      # 筑基起每个大境界 ×1.15
REALM_MULT_TRIB = 1.30       # 渡劫每重 ×1.30


def realm_multiplier(realm):
    """境界对攻击/防御/生命的乘区倍率

    炼气 1~9 层线性小步进；筑基~大乘每境 ×1.15；渡劫每重 ×1.30。
    例：筑基 ×1.15、大乘 ×3.06、渡劫五重 ×11.4、渡劫十重 ×42。
    """
    r = max(0, int(realm))
    if r <= 0:
        return 1.0
    if r <= 9:
        return 1.0 + REALM_MULT_STEP * r
    m = REALM_MULT_MAJOR ** min(8, r - 9)   # 筑基(r10)=1.15 … 大乘(r17)=1.15^8
    if r >= 18:
        m *= REALM_MULT_TRIB ** (r - 17)
    return m


def realm_name(realm):
    r = max(0, int(realm))
    if r < len(REALM_NAMES):
        return REALM_NAMES[r]
    return f"渡劫·{r - 17}重"   # 18 之后：19→渡劫·2重、20→渡劫·3重……


# ============ 小境界（前期 / 中期 / 后期） ============
# 筑基及以后每个大境界拆三段：0 前期、1 中期、2 后期；
# 三次破境走完后，「后期 → 下一大境界」才算大境界突破。
STAGE_NAMES = ("前期", "中期", "后期")
SMALL_QI_RATE = 0.60       # 小境界只收 60% 灵气


def stage_of(user):
    """取玩家当前小境界下标（0 前 / 1 中 / 2 后）"""
    try:
        return max(0, min(2, int(user.get("境界小阶", 0) or 0)))
    except (TypeError, ValueError):
        return 0


def is_stage_realm(realm):
    """筑基及以后才有小境界；炼气一到九层本身就是小步"""
    return int(realm) >= 10


def realm_label(realm, stage=0):
    """带小境界的显示名：筑基前期 / 金丹后期；炼气段保持原名"""
    r = int(realm)
    if is_stage_realm(r):
        return realm_name(r) + STAGE_NAMES[max(0, min(2, int(stage)))]
    return realm_name(r)


def stage_stats(realm, stage):
    """把小境界算进属性：前期=本级，中期/后期按到下一大境界线性插值 1/3、2/3"""
    r = int(realm)
    s = max(0, min(2, int(stage)))
    base = realm_stats(r)
    if not is_stage_realm(r) or s == 0:
        return base
    nxt = realm_stats(r + 1)
    return {k: int(base[k] + (nxt[k] - base[k]) * s / 3.0) for k in base}


def stage_gain_stats(realm, stage, to_realm, to_stage):
    """从（realm, stage）到（to_realm, to_stage）的本次增量"""
    before = stage_stats(realm, stage)
    after = stage_stats(to_realm, to_stage)
    return {k: after[k] - before.get(k, 0) for k in after}


def qi_need(realm):
    """从 realm 破境到 realm+1 需要的灵气

    炼气内部（二层~九层）靠大量灵气硬堆；跨大境界门槛更高。
    """
    t = max(0, int(realm)) + 1
    if t <= 1:
        return 100
    if t <= 9:
        return 150 + 40 * (t - 1)      # 炼气二层 190 … 九层 470
    if t == 10:
        return 800                      # 筑基
    return 800 + 250 * (t - 10)         # 金丹起每境 +250


def pill_need(realm):
    """破境到 realm+1 需要的 (丹药, 钻石价)

    只有跨大境界才要丹药；炼气内部（一层→九层）返回 (None, 0)。
    """
    t = max(0, int(realm)) + 1
    if 2 <= t <= 9:
        return None, 0
    if t == 1:
        pill = "开脉丹"
    elif t == 10:
        pill = "筑基丹"
    elif t == 11:
        pill = "结金丹"
    elif t == 12:
        pill = "结婴丹"
    elif t == 13:
        pill = "化神丹"
    elif t == 14:
        pill = "虚神丹"
    elif t == 15:
        pill = "炼虚丹"
    elif t == 16:
        pill = "合体丹"
    elif t == 17:
        pill = "大乘丹"
    else:
        pill = "渡劫丹"
    return pill, PILL_PRICE[pill]


def stone_need(realm):
    """破境到 realm+1 需要的 (灵石名, 数量)；凡体入炼气不需要灵石，越到后面越肝

    小境界（炼气内部 / 筑基起的前中后）走 :func:`small_stone_need`。
    """
    t = max(0, int(realm)) + 1
    if t <= 1:
        return None, 0
    if t <= 9:
        return "下品灵石", 10 + 5 * (t - 2)   # 炼气二层~九层：10,15…45
    if t == 10:
        return "中品灵石", 5                  # 筑基：5 中品
    if t == 11:
        return "中品灵石", 10                 # 金丹：10 中品
    return "上品灵石", 2 * (t - 11)           # 元婴 2，之后每境 +2


# 筑基起小境界的灵石折扣：前→中 30%、中→后 60%（大境界突破仍按全额）
SMALL_STONE_RATE = (0.30, 0.60)


def small_stone_need(realm, stage):
    """小境界破境的灵石消耗

    炼气二~九层直接用下品灵石价目；筑基起按「进入本大境界」的灵石打折，
    返回 (灵石名, 数量)，不需要时返回 (None, 0)。
    """
    r = max(0, int(realm))
    if r < 10:
        return stone_need(r)
    name, cnt = stone_need(r - 1)
    if not name or cnt <= 0:
        return None, 0
    ratio = SMALL_STONE_RATE[0 if int(stage) <= 0 else 1]
    return name, max(1, int(cnt * ratio + 0.999))


STONE_SYNTH_RATIO = 100                       # 100 下品→1 中品；100 中品→1 上品
STONE_SYNTH = {"中品灵石": "下品灵石", "上品灵石": "中品灵石"}


def success_rate(realm):
    """破境成功率（%）：到筑基为止必成；金丹 80%，每境 -12%，最低 45%
    （金丹80 / 元婴68 / 化神56 / 虚神起45）"""
    t = max(0, int(realm)) + 1
    if t <= 10:
        return 100
    return max(45, 80 - 12 * (t - 11))


# ============ 大境界突破三选一 & 渡劫 ============

# 判定：当前境界是这些时，下一次破境是大境界（弹三选一+渡劫双路线）
# 炼气 1~8 → 小境界，走原来的简单流程
# 炼气九层(9) → 筑基(10)  大境界
# 筑基(10) → 金丹(11)      大境界
# 以此类推...
MAJOR_REALM_THRESHOLDS = {9, 10, 11, 12, 13, 14, 15, 16, 17}

# 稳扎稳打灵石消耗公式：按境界递增
# 筑基(10) → 10中品
# 金丹(11) → 50中品
# 元婴(12) → 5中品 + 5上品
# 化神(13) → 15上品
# 虚神(14) → 25上品
# 炼虚(15) → 40上品
# 合体(16) → 60上品
# 大乘(17) → 90上品
# 渡劫(18+) → 每重 +30上品
def safe_break_cost(realm):
    """稳扎稳打路线的灵石消耗：返回 [(灵石类型, 数量), ...]，总价值大致是雷劫丹药的 5 倍"""
    t = max(0, int(realm)) + 1   # 目标境界
    if t <= 9:
        return []               # 小境界不弹渡劫
    if t == 10:
        return [("中品灵石", 10)]
    if t == 11:
        return [("中品灵石", 50)]
    if t == 12:
        return [("中品灵石", 5), ("上品灵石", 5)]
    if t == 13:
        return [("上品灵石", 15)]
    if t == 14:
        return [("上品灵石", 25)]
    if t == 15:
        return [("上品灵石", 40)]
    if t == 16:
        return [("上品灵石", 60)]
    if t == 17:
        return [("上品灵石", 90)]
    # 渡劫期（t ≥ 18）：每重递增
    return [("上品灵石", 90 + 30 * (t - 17))]


# 三选一 buff 配置：分三类选项池，每次突破随机各抽 1 个
#   A 类：有代价但高收益（攻↑ / 血↓ 或 攻防互换）
#   B 类：无代价低收益（防御 / 血量 / 攻击小幅提升）
#   C 类：直接获取天赋点 或 某属性随机永久加若干
# 每个选项是 (标题, 描述, buff_dict)；buff_dict 写入 user["修仙属性"]，由
# equip_stats / hp_max / talent_available 读取并叠加应用
# buff 支持的键：攻% / 防% / 血% / 天赋点 / 攻加成 / 防加成 / 血加成
import random as _rnd

_MAJOR_A_SAFE = [
    ("武道争锋", "攻击力 +20%，但血量上限 -30%",
     {"攻%": 0.20, "血%": -0.30}),
    ("孤注一掷", "攻击力 +15%，但防御 -10%",
     {"攻%": 0.15, "防%": -0.10}),
    ("血气焚天", "攻击力 +12%、血量 +80，但血量上限 -20%",
     {"攻%": 0.12, "血%": -0.20, "血加成": 80}),
]
_MAJOR_B_SAFE = [
    ("根基稳固", "防御 +10%", {"防%": 0.10}),
    ("气血绵长", "血量上限 +15%", {"血%": 0.15}),
    ("锋锐之体", "攻击力 +8%", {"攻%": 0.08}),
    ("坚韧之躯", "防御 +6%、血量上限 +6%", {"防%": 0.06, "血%": 0.06}),
]
_MAJOR_C_SAFE = [
    ("灵智觉醒", "额外天赋点 +5", {"天赋点": 5}),
    ("天赐神力", "永久攻击力 +30", {"攻加成": 30}),
    ("地脉护佑", "永久防御 +15、血量 +120", {"防加成": 15, "血加成": 120}),
    ("长生之血", "永久血量 +250", {"血加成": 250}),
]

_MAJOR_A_TRIB = [
    ("逆命之体", "攻击力 +30%，但血量上限 -20%",
     {"攻%": 0.30, "血%": -0.20}),
    ("天劫战魂", "攻击力 +22%，但防御 -12%",
     {"攻%": 0.22, "防%": -0.12}),
    ("灭世之焰", "攻击力 +18%、血量 +150，但血量上限 -15%",
     {"攻%": 0.18, "血%": -0.15, "血加成": 150}),
]
_MAJOR_B_TRIB = [
    ("不破金身", "防御 +15%", {"防%": 0.15}),
    ("雷海之躯", "血量上限 +22%", {"血%": 0.22}),
    ("雷霆之锋", "攻击力 +12%", {"攻%": 0.12}),
    ("不灭法身", "防御 +10%、血量上限 +10%", {"防%": 0.10, "血%": 0.10}),
]
_MAJOR_C_TRIB = [
    ("天启之灵", "额外天赋点 +8", {"天赋点": 8}),
    ("雷神之赐", "永久攻击力 +60", {"攻加成": 60}),
    ("天劫淬体", "永久防御 +30、血量 +250", {"防加成": 30, "血加成": 250}),
    ("万古不灭", "永久血量 +500", {"血加成": 500}),
]


def roll_major_choices(is_safe):
    """从 A/B/C 三类池中各随机抽 1 个，返回 3 个 (标题, 描述, buff) 列表"""
    if is_safe:
        a, b, c = _MAJOR_A_SAFE, _MAJOR_B_SAFE, _MAJOR_C_SAFE
    else:
        a, b, c = _MAJOR_A_TRIB, _MAJOR_B_TRIB, _MAJOR_C_TRIB
    return [_rnd.choice(a), _rnd.choice(b), _rnd.choice(c)]


# 兼容旧引用（不再用于展示，仅作兜底）
MAJOR_CHOICES_SAFE = [_MAJOR_A_SAFE[0], _MAJOR_B_SAFE[0], _MAJOR_C_SAFE[0]]
MAJOR_CHOICES_TRIB = [_MAJOR_A_TRIB[0], _MAJOR_B_TRIB[0], _MAJOR_C_TRIB[0]]

# 逆天雷劫成功后额外奖励：永久基础属性加成（不进三选一，直接给）
def trib_bonus_stats(target_realm):
    """雷劫成功后额外给的永久属性点：境界越高越多"""
    t = max(0, int(target_realm))
    bonus = max(2, t - 8)   # 筑基 +2 / 金丹 +3 / 元婴 +4 ... 至少 2
    return {
        "攻加成": bonus,       # 直接加攻击力基础值
        "防加成": bonus // 2,
        "血加成": bonus * 5,
    }


def realm_stats(realm):
    """境界 realm 的累计属性加成（随境界递增）

    炼气期小步打磨；筑基起每个大境界都是质变级提升：
    筑基约 +232 攻 / +1290 血，大乘约 +2052 攻 / +10265 血（未含境界乘区）。
    攻击 / 防御 / 生命 还会再乘 realm_multiplier（大境界乘区），实际收益更高。
    穿透是固定真伤，不受 BOSS 防御减免，让纯修仙也有稳定的输出手段。
    """
    r = max(0, int(realm))
    atk = df = hp = pen = crit = critdmg = 0
    for i in range(1, r + 1):
        if i <= 9:                 # 炼气一层 ~ 九层：稳步打磨
            atk += 3 + i
            df += 2 + i // 2
            hp += 10 + 3 * i
            critdmg += 2
        else:                      # 筑基起：每层跨一个大台阶
            k = i - 9              # 筑基=1、金丹=2、元婴=3……
            atk += 45 + 25 * k
            df += 20 + 9 * k
            hp += 200 + 90 * k
            pen += 25 + 15 * k     # 境界穿透：无视 BOSS 防御的固定真伤
            critdmg += 5 + k
            crit += 1
        if i % 3 == 0:
            crit += 1
    # 大境界质变：筑基起每多一境，额外一大笔固定加成
    major = max(0, r - 9)
    atk += 90 * major
    df += 40 * major
    hp += 650 * major
    pen += 40 * major
    crit += 2 * major
    return {"攻击": atk, "防御": df, "暴击": crit, "生命": hp, "暴伤": critdmg,
            "穿透": pen}


def realm_gain_stats(from_realm, to_realm):
    """从 from_realm 突破到 to_realm 时「本次」新增的属性（增量，不是累计总和）"""
    before = realm_stats(from_realm)
    after = realm_stats(to_realm)
    return {k: after[k] - before.get(k, 0) for k in after}
