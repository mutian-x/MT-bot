# -*- coding: utf-8 -*-
"""装备与战力：武器 / 盔甲 / 饰品

槽位：武器 ×2、盔甲 ×1（整套出售）、饰品 ×3
存档结构：
    user["装备"]   = {"武器": {"木剑·凡品": 2}, "盔甲": {...}, "饰品": {...}}
    user["已装备"] = {"武器": ["木剑·凡品"], "盔甲": [...], "饰品": [...]}

从 bot.py 拆分出来的插件；导入即自动注册指令。
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
from plugins.equip_data import (
    EQUIPMENT, QUALITIES, QUALITY_MULT,
    QUALITY_TAG, QUALITY_ORDER, SLOT_LIMITS, TYPE_ICON,
    QUALITY_ALIAS, normalize_quality,
    BASE_POWER, BASE_HP, HP_PER_LEVEL, BASE_CRIT, BASE_CRIT_DMG, CRIT_CAP,
    STRENGTHEN_MAX, STRENGTHEN_BASE, STRENGTHEN_RATIO,
    BREAKTHROUGH_MAX, BREAKTHROUGH_STEP, MYTHIC_STRENGTHEN_BONUS, REFORGE_POOL,
    UPGRADE_CHANCE, EFFECTS,
    item_stats, base_price, strengthen_cost, upgrade_cost, next_quality,
)
from plugins.cultivation_data import realm_stats, realm_multiplier
from plugins.shop_data import STONE_DUAL_PRICE

_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t

SEP = "·"
PLUS_SEP = "+"
SPIRIT_CAP = 999          # 器灵装备的强化上限（展示为「无上限」，实际由造价自然封顶）
CRIT_DMG_SOFT_CAP = 300   # 暴伤软上限（%）：超过这个数的部分不再等额收益
CRIT_DMG_SOFT_RATE = 0.5  # 超出部分按 50% 折算，避免「堆暴伤滚雪球」
# 兼容旧引用：名称 -> 攻击力
WEAPONS = {n: d[1] for n, d in EQUIPMENT.items() if d[0] == "武器"}

import re as _re

_PLUS_RE = _re.compile(r"^(%s)\+(\d+)$"
                       % "|".join(list(QUALITIES) + list(QUALITY_ALIAS)))


# ============ 键与存档 ============
def item_key(name, quality, plus=0):
    """键格式：木剑·凡品 / 木剑·灵品+3（旧品质名自动转成新名）"""
    quality = normalize_quality(quality)
    if plus:
        return f"{name}{SEP}{quality}{PLUS_SEP}{int(plus)}"
    return f"{name}{SEP}{quality}"


def split_key(key):
    """返回 (名称, 品质, 强化等级)；老存档里的旧品质名会转成新名"""
    if SEP in key:
        head, _, tail = key.rpartition(SEP)
        m = _PLUS_RE.match(tail)
        if m:
            return head, normalize_quality(m.group(1)), int(m.group(2))
        if tail in QUALITIES or tail in QUALITY_ALIAS:
            return head, normalize_quality(tail), 0
    return key, QUALITIES[0], 0


def key_name(key):
    return split_key(key)[0]


def key_quality(key):
    return split_key(key)[1]


def key_plus(key):
    return split_key(key)[2]


def ensure_equip(user):
    """补全装备字段（老存档兼容），返回是否改动过"""
    changed = False
    bag = user.get("装备")
    if not isinstance(bag, dict):
        bag = {}
        user["装备"] = bag
        changed = True
    for slot in SLOT_LIMITS:
        if not isinstance(bag.get(slot), dict):
            bag[slot] = {}
            changed = True
    eq = user.get("已装备")
    if not isinstance(eq, dict):
        eq = {}
        user["已装备"] = eq
        changed = True
    for slot, limit in SLOT_LIMITS.items():
        v = eq.get(slot)
        if not isinstance(v, list):
            eq[slot] = []
            changed = True
        else:
            cut = [str(x) for x in v if isinstance(x, str)][:limit]
            if cut != v:
                eq[slot] = cut
                changed = True
    for key, default in (("当前血量", 0), ("今日死亡", False), ("今日复活", False),
                         ("今日付费复活次数", 0)):
        if key not in user:
            user[key] = default
            changed = True
    return changed


def migrate_equipment():
    """把旧的 user["武器"] 数量表 / user["装备武器"] 转成新结构，判定为凡品品质"""
    changed = False
    for users in list(user_data.values()):
        if not isinstance(users, dict):
            continue
        for u in list(users.values()):
            if not isinstance(u, dict):
                continue
            if ensure_equip(u):
                changed = True
            old = u.get("武器")
            if isinstance(old, dict) and old:
                wbag = u["装备"]["武器"]
                for nm, cnt in list(old.items()):
                    try:
                        cnt = int(cnt)
                    except (TypeError, ValueError):
                        continue
                    if cnt <= 0 or nm not in EQUIPMENT:
                        continue
                    k = item_key(nm, "凡品")
                    wbag[k] = int(wbag.get(k, 0)) + cnt
                u["武器"] = {}
                changed = True
            old_eq = u.get("装备武器") or ""
            if old_eq and not u["已装备"]["武器"]:
                u["已装备"]["武器"] = [item_key(old_eq, "凡品")]
                changed = True
            if old_eq:
                u["装备武器"] = ""
                changed = True
    if changed:
        save_data(user_data)


def own_count(user, slot, key):
    return int(user.get("装备", {}).get(slot, {}).get(key, 0) or 0)


def owned_keys(user, slot):
    bag = user.get("装备", {}).get(slot, {})
    return [(k, int(c)) for k, c in bag.items() if int(c) > 0]


def equipped_keys(user, slot):
    v = user.get("已装备", {}).get(slot)
    return list(v) if isinstance(v, list) else []


def add_equipment(user, name, quality="凡品", num=1, plus=0):
    ensure_equip(user)
    slot = EQUIPMENT[name][0]
    k = item_key(name, quality, plus)
    bag = user["装备"][slot]
    bag[k] = int(bag.get(k, 0)) + num


def remove_equipment(user, slot, key, num=1):
    bag = user.get("装备", {}).get(slot, {})
    left = int(bag.get(key, 0)) - num
    if left > 0:
        bag[key] = left
    else:
        bag.pop(key, None)
        clear_extras(user, slot, key)      # 数量清零时同步清掉突破/洗练数据
    eq = user.get("已装备", {}).get(slot, [])
    while eq.count(key) > int(bag.get(key, 0)):
        eq.remove(key)


# ============ 突破 / 洗练（每件装备的附加数据） ============
BT_LEVEL_MIN = 10       # 达到 10 级才能用突破石
REFORGE_LEVEL_MIN = 8   # 达到 8 级才能用洗练石
REVIVE_COST = 2         # 复活基础价（钻石），每次翻倍：2/4/8/16…
COPPER_PER_GOLD = 100   # 铜币强化/升品换算：100 铜币 = 1 金币


def revive_used(user):
    """今日已复活次数（兼容旧的布尔字段）"""
    used = int(user.get("今日付费复活次数", 0) or 0)
    if not used and user.get("今日付费复活"):
        used = 1
    return used


def revive_cost(user):
    """本次复活价格：2 钻石起，每复活一次翻倍"""
    return REVIVE_COST * (2 ** revive_used(user))


def _coin_amount(cost, currency):
    """把金币成本换算成指定币种的金额"""
    return int(cost) * COPPER_PER_GOLD if currency == "铜币" else int(cost)


def _coin_name(currency):
    return "铜币" if currency == "铜币" else "金币"


def _try_pay(user, gold_cost, currency):
    """支付费用；混合=先花金币，不够再按 100铜=1金 用铜币补

    返回 (是否成功, 支付说明, 金币花费, 铜币花费)
    """
    cost = max(0, int(gold_cost))
    if currency == "金币":
        have = int(user.get("金币", 0))
        if have < cost:
            return False, "", 0, 0
        user["金币"] = have - cost
        return True, f"{cost} 金币", cost, 0
    if currency == "铜币":
        need = cost * COPPER_PER_GOLD
        have = int(user.get("铜币", 0))
        if have < need:
            return False, "", 0, 0
        user["铜币"] = have - need
        return True, f"{need} 铜币", 0, need
    gold = int(user.get("金币", 0))
    if gold >= cost:
        user["金币"] = gold - cost
        return True, f"{cost} 金币", cost, 0
    need_copper = (cost - gold) * COPPER_PER_GOLD
    copper = int(user.get("铜币", 0))
    if copper < need_copper:
        return False, "", 0, 0
    user["金币"] = 0
    user["铜币"] = copper - need_copper
    parts = []
    if gold:
        parts.append(f"{gold} 金币")
    parts.append(f"{need_copper} 铜币")
    return True, " + ".join(parts), gold, need_copper


def _paid_text(gold, copper):
    parts = []
    if gold:
        parts.append(f"{gold} 金币")
    if copper:
        parts.append(f"{copper} 铜币")
    return " + ".join(parts) if parts else "0"


def _strengthen_price(user, name, q, plus):
    """强化费用（强化折扣增益生效时 -25%）"""
    cost = strengthen_cost(name, q, plus)
    if buff_active(user, "强化折扣"):
        cost = max(1, int(cost * 0.75))
    return cost


def _upgrade_rate(user, q):
    """升品成功率（升品好运增益 +12%）"""
    rate = UPGRADE_CHANCE.get(q, 0.5)
    if buff_active(user, "升品好运"):
        rate = min(1.0, rate + 0.12)
    return rate


from plugins.weapon_text import *  # noqa: F401,F403  事件话术已拆分
from plugins.weapon_text import (  # noqa: F401  下划线名不会被 * 导出
    _QUIPS_STRENGTHEN, _QUIPS_UPGRADE_OK, _QUIPS_UPGRADE_FAIL,
    _QUIPS_BREAK, _QUIPS_REFORGE, _QUIPS_DECOMPOSE,
)

def _quip(pool):
    return random.choice(pool)


def _extra_map(user, field, slot):
    """user[field][slot] 的字典，缺失自动补全"""
    d = user.get(field)
    if not isinstance(d, dict):
        d = {}
        user[field] = d
    m = d.get(slot)
    if not isinstance(m, dict):
        m = {}
        d[slot] = m
    return m


def _enchant_map(user):
    """装备蕴养记录：{槽位: 装备key}，缺失自动补全（结构不同于 _extra_map）"""
    d = user.get("装备蕴养")
    if not isinstance(d, dict):
        d = {}
        user["装备蕴养"] = d
    return d


def bt_level(user, slot, key):
    """该装备已突破几次（0 或 1）

    突破记录按「名称·品质+强化」键存储，强化换键时应随迁。
    但旧存档/个别路径可能把记录卡在旧的强化键上，导致新键查不到。
    这里在精确键查不到时，兜底查同名同品质（任意强化等级）的突破记录。
    """
    m = _extra_map(user, "装备突破", slot)
    try:
        v = int(m.get(key, 0) or 0)
    except (TypeError, ValueError):
        v = 0
    if v > 0:
        return max(0, min(BREAKTHROUGH_MAX, v))
    # 兜底：同名同品质、其它强化等级上的突破记录
    name, q, _ = split_key(key)
    best = 0
    for k, val in m.items():
        kn, kq, _ = split_key(k)
        if kn == name and kq == q:
            try:
                best = max(best, int(val or 0))
            except (TypeError, ValueError):
                pass
    return max(0, min(BREAKTHROUGH_MAX, best))


def spirit_bound(user, slot, key):
    """这件装备是否是「当前生效中的器灵」（穿着、且该槽的器灵就是它）"""
    return bool(_spirit_of(user, slot)) and key in equipped_keys(user, slot)


def _base_cap(user, slot, key):
    """非灵器状态下的强化上限：+20（突破 +5、仙品再 +5）"""
    _, q, _ = split_key(key)
    cap = STRENGTHEN_MAX + bt_level(user, slot, key) * BREAKTHROUGH_STEP
    if q == QUALITIES[-1]:
        cap += MYTHIC_STRENGTHEN_BONUS
    return cap


def cap_of(user, slot, key):
    """该装备当前的强化上限（当前灵器无上限；被换下的灵器定格在当前等级）"""
    _, _, plus = split_key(key)
    # 只有「当前穿着的那件」才是生效中的器灵，同槽其它同款不再吃无上限
    if spirit_bound(user, slot, key):
        return SPIRIT_CAP
    cap = _base_cap(user, slot, key)
    if plus > cap:
        # 只可能来自器灵期的强化，换下后定格：上限锁在当前等级
        return plus
    return cap


def revert_spirit_plus(user, slot, key):
    """换灵器 / 取消蕴养：旧灵器强化统一退回 +20

    只有当前蕴养的那件能突破上限，否则玩家可以反复换着蕴养，
    把所有装备都顶到无限强化。返回 (原强化, 现强化)。
    """
    if not key:
        return 0, 0
    name, q, plus = split_key(key)
    if plus <= SPIRIT_REQUIRE_PLUS:
        return plus, plus
    _transform_key(user, slot, key, item_key(name, q, SPIRIT_REQUIRE_PLUS))
    return plus, SPIRIT_REQUIRE_PLUS


def cap_text(cap):
    """强化上限的展示文案（器灵显示「无上限」）"""
    return "无上限" if cap >= SPIRIT_CAP else f"+{cap}"


def is_mythic(key):
    """是否仙品品质（不可分解）"""
    return split_key(key)[1] == QUALITIES[-1]


def reforge_of(user, slot, key):
    """该装备的洗练词条 {词条: 名, 数值: n}，没有返回 {}"""
    v = _extra_map(user, "装备洗练", slot).get(key)
    if not (isinstance(v, dict) and v.get("词条")):
        return {}
    if v["词条"] == "爆伤":        # 旧存档错别字兼容
        v["词条"] = "暴伤"
    return v


def clear_extras(user, slot, key):
    _extra_map(user, "装备突破", slot).pop(key, None)
    _extra_map(user, "装备洗练", slot).pop(key, None)


def move_extras(user, slot, old_key, new_key):
    """强化/升品换了键，突破、洗练和蕴养数据跟着走"""
    if old_key == new_key:
        return
    m1 = _extra_map(user, "装备突破", slot)
    if old_key in m1:
        m1[new_key] = m1.pop(old_key)
    m2 = _extra_map(user, "装备洗练", slot)
    if old_key in m2:
        m2[new_key] = m2.pop(old_key)
    ench = _enchant_map(user)
    if ench.get(slot) == old_key:
        ench[slot] = new_key


# 旧接口兼容
def weapon_count(user, name, q=None):
    if q:
        return own_count(user, "武器", item_key(name, q))
    return sum(c for k, c in owned_keys(user, "武器") if split_key(k)[0] == name)


def add_weapon(user, name, num=1, quality="凡品"):
    add_equipment(user, name, quality, num)


# ============ 数值 ============
# 玩家基础速度：初始 10，每升 1 级 +1
BASE_SPEED = 10
SPEED_PER_LEVEL = 1


def equip_stats(user):
    ensure_equip(user)
    total = {"攻击": 0, "防御": 0, "暴击": BASE_CRIT, "生命": 0, "暴伤": BASE_CRIT_DMG,
             "速度": BASE_SPEED, "穿透": 0, "五行精通": 0.0}
    lv = level_of(user)
    # 基础速度：初始 10 + 每级 +1
    total["速度"] = BASE_SPEED + SPEED_PER_LEVEL * (lv - 1)
    for slot in SLOT_LIMITS:
        stat_of = {}
        for k in equipped_keys(user, slot):
            name, q, plus = split_key(k)
            stat_of[k] = stat_of.get(k, 0) + 1
            if stat_of[k] > own_count(user, slot, k):
                continue      # 理论不会发生，防御坏档
            s = item_stats(name, q, plus)
            for field in ("攻击", "防御", "暴击", "生命", "暴伤", "速度", "穿透"):
                total[field] += s.get(field, 0)
            rf = reforge_of(user, slot, k)     # 洗练词条
            if rf and rf.get("词条") in total:
                total[rf["词条"]] += int(rf.get("数值", 0))
    # 修仙境界加成
    cs = realm_stats(user.get("境界", 0))
    for field in ("攻击", "防御", "暴击", "生命", "暴伤", "穿透"):
        total[field] += cs.get(field, 0)
    # 天赋加成
    talent = user.get("天赋")
    if isinstance(talent, dict):
        from plugins.talent import TALENT_RATES
        total["生命"] += int(talent.get("生命", 0) or 0) * TALENT_RATES["生命"]
        total["攻击"] += int(talent.get("攻击", 0) or 0) * TALENT_RATES["攻击"]
        total["防御"] += int(talent.get("防御", 0) or 0) * TALENT_RATES["防御"]
        total["暴击"] += int(talent.get("暴击", 0) or 0) * TALENT_RATES["暴击"]
        total["暴伤"] += int(talent.get("暴伤", 0) or 0) * TALENT_RATES["暴伤"]
        total["速度"] += int(talent.get("速度", 0) or 0) * TALENT_RATES["速度"]
        total["穿透"] += int(talent.get("穿透", 0) or 0) * TALENT_RATES["穿透"]
        # 五行精通：每点 +0.05，6 点满（上限 3 → 克制 +0.3 / 被克 -0.3）
        from plugins.talent import ELEMENT_MASTERY_STEP, ELEMENT_MASTERY_MAX_POINTS
        m_points = min(ELEMENT_MASTERY_MAX_POINTS,
                       int(talent.get("五行精通", 0) or 0))
        total["五行精通"] = round(m_points * ELEMENT_MASTERY_STEP, 4)
    # 灵宠提供的速度 / 穿透（攻防生等仍只在 PVE 结算，不写入这里）
    pet = user.get("灵宠")
    if isinstance(pet, dict):
        from plugins.pet_data import pet_stats_of
        ps = pet_stats_of(pet)
        total["速度"] += int(ps.get("速度", 0) or 0)
        total["穿透"] += int(ps.get("穿透", 0) or 0)
    # 境界乘区：攻/防/血整体放大（大乘 ×3，渡劫每重再 ×1.3）
    # 速度/穿透/五行精通不受境界乘区影响（基础属性）
    rmul = realm_multiplier(user.get("境界", 0))
    if rmul > 1.0:
        for field in ("攻击", "防御", "生命"):
            total[field] = int(total[field] * rmul)
    # 装备蕴养：单独用 extra_map "装备蕴养" 记录哪个槽位的哪件装备被蕴养
    # 器灵觉醒：该件装备提供的基础属性 ×1.5，并附带一条器灵词条
    enchanted = _enchant_map(user)
    if isinstance(enchanted, dict):
        for slot, en_key in enchanted.items():
            for k in equipped_keys(user, slot):
                if k == en_key:
                    name, q, plus = split_key(k)
                    s = item_stats(name, q, plus)
                    sp = _spirit_of(user, slot)
                    for field in ("攻击", "防御", "生命"):
                        bonus = int(s.get(field, 0) * 0.5)
                        if bonus > 0:
                            total[field] += bonus
                    word = sp.get("词条")
                    amount = sp.get("数值") or 0
                    if word == "暴击":
                        total["暴击"] += int(amount)
                    elif word == "穿透":
                        total["穿透"] += int(amount)
    if buff_active(user, "暴击提升"):
        total["暴击"] += 15
    # 暴击率上限 50%；溢出部分不浪费，每 1% 折算 2% 暴伤
    if total["暴击"] > CRIT_CAP:
        total["暴伤"] += int((total["暴击"] - CRIT_CAP) * 2)
        total["暴击"] = CRIT_CAP   # 暴击率上限 50%
    # 修仙大境界 buff（user["修仙属性"]）：乘区 + 固定值，叠加而非覆盖
    attrs = user.get("修仙属性")
    if isinstance(attrs, dict) and attrs:
        for field in ("攻击", "防御"):
            pct = float(attrs.get(f"{field}%", 0.0) or 0.0)
            if pct != 0.0:
                total[field] = int(total[field] * (1 + pct))
        flat_atk = int(attrs.get("攻加成", 0) or 0)
        flat_def = int(attrs.get("防加成", 0) or 0)
        total["攻击"] += flat_atk
        total["防御"] += flat_def
    # 食补（吃作物彩蛋）：永久属性加成，单次 1%~5%，累计不封顶
    food = user.get("食补")
    if isinstance(food, dict) and food:
        for field in ("攻击", "防御", "生命", "速度", "穿透", "暴伤"):
            pct = float(food.get(field, 0) or 0)
            if pct > 0:
                total[field] = int(total[field] * (1 + pct) + 0.5)
    # 速度兜底：重兵器/重甲可能把速度扣成负数，最终最低按 0 计算
    if total["速度"] < 0:
        total["速度"] = 0
    return total


def equip_effects(user):
    """已装备饰品的特殊效果合计"""
    ensure_equip(user)
    eff = {"减伤": 0.0, "反伤": 0.0, "吸血": 0.0, "复活": 0,
           "增伤": 0.0, "回血": 0.0, "闪避": 0.0}
    for k in equipped_keys(user, "饰品"):
        name = split_key(k)[0]
        e = EFFECTS.get(name)
        if not e:
            continue
        for key, val in e.items():
            if key in eff:
                eff[key] += val
    # 器灵词条：吸血 / 反伤 按槽位叠加（须该槽蕴养的装备仍穿着）
    enchanted = _enchant_map(user)
    for slot, sp in _spirit_map(user).items():
        if not isinstance(sp, dict):
            continue
        key = enchanted.get(slot)
        if not key or key not in equipped_keys(user, slot):
            continue
        word, amount = sp.get("词条"), sp.get("数值") or 0
        if word in ("吸血", "反伤"):
            eff[word] += float(amount)
    eff["减伤"] = min(0.8, eff["减伤"])
    eff["反伤"] = min(1.0, eff["反伤"])
    eff["吸血"] = min(0.8, eff["吸血"])
    eff["增伤"] = min(0.6, eff["增伤"])
    eff["回血"] = min(0.10, eff["回血"])
    eff["闪避"] = min(0.35, eff["闪避"])
    return eff


def crit_dmg_mult(cd_pct):
    """暴击倍率（含暴伤软上限）

    暴伤 ≤ 300% 全额生效，超出部分只按 50% 折算——否则攻击越高暴伤越值钱，
    两者互相放大，后期一刀一个 BOSS。

    Args:
        cd_pct: 面板暴伤百分比（100 表示基础 2 倍伤害）。

    Returns:
        暴击时的伤害倍率，如暴伤 400 → 3.5 倍。
    """
    cd = max(0.0, float(cd_pct or 0))
    if cd > CRIT_DMG_SOFT_CAP:
        cd = CRIT_DMG_SOFT_CAP + (cd - CRIT_DMG_SOFT_CAP) * CRIT_DMG_SOFT_RATE
    return 1 + cd / 100


def speed_power_weight(spd):
    """速度折算成战力的权重（分段递减，和概率封顶对齐）

    速度的概率收益（先手/闪避/连击）在差值 170 左右就全封顶了，
    战力不能继续线性给分，否则堆速度就能刷战力榜。

    Args:
        spd: 面板速度值。

    Returns:
        折算后的战力分数。
    """
    s = max(0, int(spd or 0))
    if s <= 60:
        return s * 3.0
    if s <= 120:
        return 60 * 3.0 + (s - 60) * 1.5
    return 60 * 3.0 + 60 * 1.5 + (s - 120) * 0.5


def power(user):
    """战力 ≈ 期望每回合输出（含暴击期望）+ 速度收益 + 防御/生命少量折算

    原来按面板攻击直接加，暴伤流会被严重低估；改成期望 DPS 后战力与实际战斗表现更接近。
    速度单独折算：先手 / 闪避 / 连击在 `speed.py` 里按差值给概率，
    每 10 点速度大约等价于 30 点战力（约 4%），超过 60 点后收益递减。
    """
    s = equip_stats(user)
    crit = min(CRIT_CAP, s["暴击"]) / 100
    cd = crit_dmg_mult(s["暴伤"])
    bonus_cd = max(0, cd - 1.0)
    dps = s["攻击"] * (1 + crit * bonus_cd)
    return int(BASE_POWER + dps + speed_power_weight(s.get("速度"))
               + s["防御"] * 0.4 + s["生命"] * 0.10)


weapon_power = power


def level_of(user):
    try:
        return calc_level(int(user.get("经验", 0) or 0))[0]
    except Exception:
        return 1


def hp_max(user):
    mx = BASE_HP + HP_PER_LEVEL * (level_of(user) - 1) + equip_stats(user)["生命"]
    # 修仙大境界 buff：血% 乘区 + 血加成 固定值
    attrs = user.get("修仙属性")
    if isinstance(attrs, dict) and attrs:
        hp_pct = float(attrs.get("血%", 0.0) or 0.0)
        hp_flat = int(attrs.get("血加成", 0) or 0)
        if hp_pct != 0.0:
            mx = int(mx * (1 + hp_pct))
        mx += hp_flat
    return mx


def hp_now(user):
    hp = user.get("当前血量")
    if not isinstance(hp, (int, float)) or hp <= 0:
        return 0 if user.get("今日死亡") else hp_max(user)
    return max(0, min(int(hp), hp_max(user)))


def hp_set(user, value):
    user["当前血量"] = max(0, int(value))


def is_dead_today(user):
    return bool(user.get("今日死亡"))


def _stat_text(name, quality, plus=0):
    s = item_stats(name, quality, plus)
    parts = []
    if s["攻击"]:
        parts.append(f"攻击+{s['攻击']}")
    if s["防御"]:
        parts.append(f"防御+{s['防御']}")
    if s["暴击"]:
        parts.append(f"暴击+{s['暴击']}%")
    if s["生命"]:
        parts.append(f"生命+{s['生命']}")
    spd = s.get("速度", 0)
    if spd > 0:
        parts.append(f"速度+{spd}")
    elif spd < 0:
        parts.append(f"速度{spd}")
    if s.get("穿透"):
        parts.append(f"穿透+{s['穿透']}")
    e = EFFECTS.get(name) or {}
    if e.get("复活"):
        parts.append("特效:死亡复活1次")
    if e.get("减伤"):
        parts.append(f"特效:减伤{int(e['减伤'] * 100)}%")
    if e.get("反伤"):
        parts.append(f"特效:反伤{int(e['反伤'] * 100)}%")
    if e.get("吸血"):
        parts.append(f"特效:吸血{int(e['吸血'] * 100)}%")
    return "　".join(parts)


def _enchant_key_of(user, key):
    """该装备是否正被蕴养（返回槽位，否则空串）"""
    if not user:
        return ""
    ench = _enchant_map(user)
    for slot, en_key in ench.items():
        if en_key == key:
            return slot
    return ""


def _key_label(key, user=None):
    name, q, plus = split_key(key)
    label = f"{name}（{QUALITY_TAG.get(q, q)}）"
    if plus:
        label += f"+{plus}"
    if _enchant_key_of(user, key):
        label += "【器灵】"
    return label


# ============ 指令 ============
@zc_command("装备", "我的装备", "装备面板", "武器", "我的武器", "武器铺", "武器商店", "装备战力")
async def equip_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    s = equip_stats(user)
    lines = [qq_t("我的装备"),
             f"⚔️ 战力：{power(user)}",
             f"❤️ 血量：{hp_now(user)}/{hp_max(user)}",
             f"🗡️ 攻击 {s['攻击']}　🛡️ 防御 {s['防御']}",
             f"💥 暴击 {s['暴击']}%　💢 暴伤 {s['暴伤']}%　❤️ 生命 {s['生命']}",
             f"💨 速度 {s['速度']}　🔪 穿透 {s['穿透']}",
             ""]
    for slot, limit in SLOT_LIMITS.items():
        eq = equipped_keys(user, slot)
        txt = "、".join(_key_label(k, user) for k in eq) if eq else "空"
        lines.append(f"{TYPE_ICON.get(slot, '·')} {slot} {len(eq)}/{limit}")
        lines.append(f"  {txt}")

    eff = equip_effects(user)
    parts = []
    if eff["复活"]:
        parts.append(f"死亡复活 {eff['复活']} 次/日")
    if eff["减伤"]:
        parts.append(f"减伤 {int(eff['减伤'] * 100)}%")
    if eff["反伤"]:
        parts.append(f"反伤 {int(eff['反伤'] * 100)}%")
    if eff["吸血"]:
        parts.append(f"吸血 {int(eff['吸血'] * 100)}%")
    if parts:
        lines.append("")
        lines.append("✨ 饰品特效：")
        lines.extend(f"  {p}" for p in parts)

    lines.append("")
    lines.append("精魄：" + str(int(user.get('装备精魄', 0))))
    lines.append("🎒 装备背包")
    bag_view = []
    for slot in SLOT_LIMITS:
        eq = equipped_keys(user, slot)
        for k, c in owned_keys(user, slot):
            free = c - eq.count(k)
            if free > 0:
                bag_view.append((slot, k, free))
    if bag_view:
        for slot, k, remain in bag_view[:15]:
            name, q, plus = split_key(k)
            extra = ""
            bt = bt_level(user, slot, k)
            if bt:
                extra += f"｜突破+{bt * BREAKTHROUGH_STEP}"
            if q == QUALITIES[-1]:
                extra += "｜仙品上限+5"
            rf = reforge_of(user, slot, k)
            if rf:
                unit = "%" if rf.get("词条") in ("暴击", "暴伤") else ""
                extra += f"｜词条 {rf['词条']}+{rf['数值']}{unit}"
            lines.append(f"  {TYPE_ICON.get(slot, '·')} {_key_label(k, user)} ×{remain}"
                         f"　{_stat_text(name, q, plus)}{extra}")
        if len(bag_view) > 15:
            lines.append(f"  …还有 {len(bag_view) - 15} 类装备，发【一键分解凡品】清理")
    else:
        lines.append("  暂无未装备的装备，发【商店】")

    lines.append("")
    lines.append(qq_f())
    lines.append("💡使用说明:")
    lines.append("装备 <名> / 卸下 <名>")
    lines.append("强化 <名> / 升品 <名> / 突破 <名> / 洗练 <名>")
    lines.append("铜币强化 <名> / 铜币升品 <名>（金币不够时，100铜=1金）")
    lines.append("查看 <名>｜分解 <名> [数量]｜一键分解 [品质]")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n" + "\n".join(lines)}}]


@zz_command(r"^(?:查看装备|装备详情|查看)\s*(\S+)$")
async def inspect_equipment(ctx):
    """查看某件装备：自己有就列自己的（含品质/强化/突破/洗练/是否已装备），没有就列默认属性"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    word = ctx.match.group(1).strip()

    # 作物 / 灵宠：同一套「查看 X」入口
    from plugins.farm import (CROPS as FARM_CROPS, TREES as FARM_TREES,
                              crop_info_segs, tree_info_segs)
    if word in FARM_CROPS:
        return crop_info_segs(user_key, word)
    if word in FARM_TREES:
        return tree_info_segs(user_key, word)
    from plugins.pet import pet_info_segs
    _pet_segs = await pet_info_segs(user_key, user, word)
    if _pet_segs:
        return _pet_segs

    target = word if word in EQUIPMENT else None
    if not target:
        cands = [n for n in EQUIPMENT if n.startswith(word)]
        if len(cands) == 1:
            target = cands[0]
    if not target:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n没有叫【{word}】的装备、灵宠或作物\n"
                    "💡 发【商店】看常驻装备，发【装备】看自己的背包")}}]

    d = EQUIPMENT[target]
    slot = d[0]
    desc = d[7] if len(d) > 7 else ""
    price, cur = d[5], d[6]
    eff = EFFECTS.get(target) or {}

    lines = [qq_t("装备详情"),
             "",
             f"{TYPE_ICON.get(slot, '·')} {target}（{slot}）"]
    if desc:
        lines.append(f"📖 {desc}")
    if eff:
        fx = []
        if eff.get("复活"):
            fx.append(f"死亡复活{eff['复活']}次/天")
        if eff.get("减伤"):
            fx.append(f"减伤{int(eff['减伤'] * 100)}%")
        if eff.get("反伤"):
            fx.append(f"反伤{int(eff['反伤'] * 100)}%")
        if eff.get("吸血"):
            fx.append(f"吸血{int(eff['吸血'] * 100)}%")
        if fx:
            lines.append("✨ 特效：" + "、".join(fx))
    lines.append(f"💰 原价：{price} {cur}")

    mine = [(k, c) for k, c in owned_keys(user, slot)
            if split_key(k)[0] == target]
    if not mine:
        st = item_stats(target, QUALITIES[0], 0)
        lines += ["",
                  "🔒 你还没有这件装备（下面是默认属性：凡品 +0）",
                  f"  🗡️ 攻击 {st['攻击']}　🛡️ 防御 {st['防御']}",
                  f"  💥 暴击 {st['暴击']}%　💢 暴伤 {st['暴伤']}%　❤️ 生命 {st['生命']}",
                  "",
                  "💡 可在【商店】常驻/今日特供、宝箱、交易市场获得"]
    else:
        on_body = set(equipped_keys(user, slot))
        lines.append("")
        lines.append(f"📦 你有 {sum(c for _, c in mine)} 件：")
        for k, c in mine:
            name, q, plus = split_key(k)
            st = item_stats(name, q, plus)
            if k in on_body:
                mark = "✅ 已装备" if c <= 1 else f"✅ 已装备 1/{c}"
            else:
                mark = "▫️ 未装备"
            lines.append("")
            lines.append(f"{_key_label(k, user)} ×{c}　{mark}")
            lines.append(f"  🗡️ 攻击 {st['攻击']}　🛡️ 防御 {st['防御']}")
            lines.append(f"  💥 暴击 {st['暴击']}%　💢 暴伤 {st['暴伤']}%　❤️ 生命 {st['生命']}")
            if st.get("速度") or st.get("穿透"):
                lines.append(f"  💨 速度 {st.get('速度', 0)}　🔪 穿透 {st.get('穿透', 0)}")
            cap = cap_of(user, slot, k)
            bt = bt_level(user, slot, k)
            extra = f"　突破 +{bt}" if bt else ""
            lines.append(f"  🔨 强化 +{plus}/{cap_text(cap)}{extra}")
            rf = reforge_of(user, slot, k)
            if rf:
                unit = "%" if rf.get("词条") in ("暴击", "暴伤") else ""
                lines.append(f"  🔮 词条：{rf['词条']}+{rf['数值']}{unit}")
            if _enchant_key_of(user, k):
                sp = _spirit_of(user, slot)
                word = sp.get("词条")
                if word:
                    unit = ENCHANT_SPIRIT_UNIT.get(word, "")
                    spirit = f"｜器灵词条 {word}+{sp.get('数值')}{unit}"
                else:
                    spirit = ""
                lines.append(f"  🔮 器灵：该装备属性 ×1.5，强化无上限{spirit}")

    lines.append("")
    lines.append(qq_f())
    lines.append(f"💡 装备 {target} / 强化 {target} / 分解 {target}")
    lines.append("💡 强化/升品默认先花金币，不够自动用铜币（100铜=1金）")
    lines.append("💡 金币强化 / 金币升品：只用金币；铜币强化 / 铜币升品：只用铜币")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n" + "\n".join(lines)}}]


@zc_command("强化装备", "装备强化", "强化面板", "升品装备", "升品面板")
async def strengthen_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    lines = [qq_t("装备强化"),
             f"💰 金币：{int(user.get('金币', 0))}",
             f"🪙 铜币：{int(user.get('铜币', 0))}",
             f"⚔️ 战力：{power(user)}"]
    buff_lines = []
    if buff_active(user, "强化折扣"):
        buff_lines.append("强化费用-25%")
    if buff_active(user, "升品好运"):
        buff_lines.append("升品成功率+12%")
    if buff_lines:
        lines.append("✨ 今日增益：" + "、".join(buff_lines))
    any_item = False
    for slot in SLOT_LIMITS:
        items = owned_keys(user, slot)
        if not items:
            continue
        any_item = True
        lines.append(f"\n{TYPE_ICON.get(slot, '·')} {slot}：")
        for k, c in items:
            name, q, plus = split_key(k)
            cap = cap_of(user, slot, k)
            if plus >= cap:
                s_txt = f"已满级 {cap_text(cap)}"
            else:
                s_txt = f"{_strengthen_price(user, name, q, plus)}金币 → +{plus + 1}"
            nq = next_quality(q)
            if nq:
                up_txt = (f"{upgrade_cost(name, q)}金币 → {nq}"
                          f"（{int(_upgrade_rate(user, q) * 100)}%）")
            else:
                up_txt = "已是仙品（满品质）"
            lines.append(f"  {_key_label(k)}×{c}")
            lines.append(f"    强化：{s_txt}")
            lines.append(f"    升品：{up_txt}")
    if not any_item:
        lines.append("\n  暂无装备，去【商店】看看")
    lines.append("")
    lines.append(qq_f())
    lines.append("💡使用说明:")
    lines.append("强化 <名> / 升品 <名>（默认花金币，强化必成、升品失败只亏币）")
    lines.append("一键强化 <名> / 一键升品 <名>：自动点到没钱（升品只到玄品）")
    lines.append("铜币强化 <名> / 铜币升品 <名>：金币不够时用铜币")
    lines.append("传承 <旧装备> <新装备> ")
    lines.append("仙品装备不可分解，只能出售")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n" + "\n".join(lines)}}]


def _resolve_owned_key(user, slot, arg, allow_fuzzy=True):
    """把用户输入解析成背包里的键：支持 名称 / 名称·品质 / 名称·品质+N"""
    arg = arg.strip()
    if own_count(user, slot, arg) > 0:
        return arg                      # 完整键直接命中
    name, qhint, phint = split_key(arg) if (SEP in arg or PLUS_SEP in arg) else (arg, None, 0)
    cands = [k for k, c in owned_keys(user, slot) if split_key(k)[0] == name and c > 0]
    if qhint:
        filtered = [k for k in cands if split_key(k)[1] == qhint]
        if filtered:
            cands = filtered
        elif not allow_fuzzy:
            return None
    if phint:
        filtered = [k for k in cands if split_key(k)[2] == phint]
        if filtered:
            cands = filtered
    if not cands:
        return None
    equipped = equipped_keys(user, slot)
    eq_hits = [k for k in cands if k in equipped]
    pool = eq_hits or cands
    pool.sort(key=lambda k: (split_key(k)[2],
                             QUALITIES.index(split_key(k)[1]) if split_key(k)[1] in QUALITIES else -1),
              reverse=True)
    return pool[0]


@zz_command(r"^装备\s*(\S+)$")
async def equip_item(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    arg = ctx.match.group(1).strip()
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    base_name, given_q = (arg.rpartition(SEP)[0], arg.rpartition(SEP)[2]) if SEP in arg else (arg, "")
    if base_name not in EQUIPMENT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有【{base_name}】这件装备"}}]
    slot = EQUIPMENT[base_name][0]
    key = _resolve_owned_key(user, slot, arg)
    if not key:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n你还没有【{arg}】\n请发【商店】去今日特惠看看")}}]

    eq = user["已装备"][slot]
    used = eq.count(key)
    if used >= own_count(user, slot, key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n【{base_name}】已经装在身上了")}}]
    if len(eq) >= SLOT_LIMITS[slot]:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n{slot}槽已满（{len(eq)}/{SLOT_LIMITS[slot]}）\n"
                    f"先发【卸下{base_name}】再换")}}]

    eq.append(key)
    bump_newbie_task(user, "装备")
    save_data(user_data)
    name, q, plus = split_key(key)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 已装备：{_key_label(key, user)}\n"
                f"{_stat_text(name, q, plus)}\n"
                f"当前战力：{power(user)}\n"
                f"血量：{hp_now(user)}/{hp_max(user)}")}}]


@zz_command(r"^卸下\s*(\S+)$")
async def unequip_item(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    arg = ctx.match.group(1).strip()
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    base_name, want_q, want_plus = split_key(arg) if (SEP in arg or PLUS_SEP in arg) else (arg, "", 0)
    base_name = base_name.strip()
    if base_name not in EQUIPMENT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有【{base_name}】这件装备"}}]
    slot = EQUIPMENT[base_name][0]
    eq = user["已装备"][slot]
    if want_q and want_q not in QUALITIES:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n没有「{want_q}」这个品质\n可选：{'、'.join(QUALITIES)}")}}]
    hit = []
    for k in eq:
        kn, kq, kp = split_key(k)
        if kn != base_name:
            continue
        if want_q and kq != want_q:
            continue
        if want_plus and kp != want_plus:
            continue
        hit.append(k)
    if not hit:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你没有装备【{base_name}】"}}]
    for k in hit:
        eq.remove(k)
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n已卸下【{base_name}】×{len(hit)}\n"
                f"当前战力：{power(user)}\n"
                f"血量：{hp_now(user)}/{hp_max(user)}")}}]


def _transform_key(user, slot, old_key, new_key, num=1):
    """把 num 件 old_key 变成 new_key（背包数量与已装备同步）"""
    bag = user["装备"][slot]
    left = int(bag.get(old_key, 0)) - num
    if left > 0:
        bag[old_key] = left
    else:
        bag.pop(old_key, None)
    bag[new_key] = int(bag.get(new_key, 0)) + num
    eq = user["已装备"][slot]
    for _ in range(num):
        if old_key in eq:
            eq[eq.index(old_key)] = new_key
    move_extras(user, slot, old_key, new_key)


@zz_command(r"^强化\s*(\S+)$")
async def strengthen_item(ctx):
    return await _strengthen_item_core(ctx, "混合")


@zz_command(r"^金币强化\s*(\S+)$")
async def strengthen_item_gold(ctx):
    return await _strengthen_item_core(ctx, "金币")


@zz_command(r"^(?:铜币强化|铜强化)\s*(\S+)$")
async def strengthen_item_copper(ctx):
    return await _strengthen_item_core(ctx, "铜币")


async def _strengthen_item_core(ctx, currency):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    arg = ctx.match.group(1).strip()
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    name_hint, _, _ = split_key(arg) if (SEP in arg or PLUS_SEP in arg) else (arg, "", 0)
    if name_hint not in EQUIPMENT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有【{name_hint}】这件装备"}}]
    slot = EQUIPMENT[name_hint][0]
    key = _resolve_owned_key(user, slot, arg)
    if not key:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你还没有【{arg}】"}}]
    name, q, plus = split_key(key)
    cap = cap_of(user, slot, key)
    if plus >= cap:
        hint = ("（可发【突破 装备名】提高上限）"
                if bt_level(user, slot, key) < BREAKTHROUGH_MAX
                else "（已突破到最高上限）")
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n【{_key_label(key)}】已经 +{cap} 满级了{hint}")}}]
    cost = _strengthen_price(user, name, q, plus)
    ok, pay_text, _, _ = _try_pay(user, cost, currency)
    if not ok:
        if currency == "混合":
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n强化【{_key_label(key)}】需要 {cost} 金币\n"
                        f"你只有 {int(user.get('金币', 0))} 金币 + "
                        f"{int(user.get('铜币', 0))} 铜币（100铜=1金）")}}]
        field = _coin_name(currency)
        amount = _coin_amount(cost, currency)
        have = int(user.get(field, 0))
        extra = (f"\n💡 金币不够可发【铜币强化 {name}】（100铜=1金）"
                 if currency == "金币" else "")
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n强化【{_key_label(key)}】需要 {amount} {field}\n"
                    f"你只有 {have}，还差 {amount - have}{extra}")}}]
    new_key = item_key(name, q, plus + 1)
    _transform_key(user, slot, key, new_key)
    newbie_msg = bot.bump_newbie_task(user, "强化")
    save_data(user_data)
    newbie_text = f"\n{newbie_msg}" if newbie_msg else ""
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 强化成功：{_key_label(key)} → {_key_label(new_key)}\n"
                f"花费 {pay_text}\n"
                f"{_quip(_QUIPS_STRENGTHEN)}\n"
                f"{_stat_text(name, q, plus + 1)}\n"
                f"当前战力：{power(user)}\n"
                f"血量：{hp_now(user)}/{hp_max(user)}" + newbie_text)}}]


@zz_command(r"^(?:一键强化|强化满|强化到底)\s*(\S+)$")
async def strengthen_all(ctx):
    return await _strengthen_all_core(ctx, "混合")


@zz_command(r"^金币一键强化\s*(\S+)$")
async def strengthen_all_gold(ctx):
    return await _strengthen_all_core(ctx, "金币")


@zz_command(r"^(?:铜币一键强化|铜一键强化)\s*(\S+)$")
async def strengthen_all_copper(ctx):
    return await _strengthen_all_core(ctx, "铜币")


async def _strengthen_all_core(ctx, currency):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    arg = ctx.match.group(1).strip()
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    name_hint, _, _ = split_key(arg) if (SEP in arg or PLUS_SEP in arg) else (arg, "", 0)
    if name_hint not in EQUIPMENT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有【{name_hint}】这件装备"}}]
    slot = EQUIPMENT[name_hint][0]
    key = _resolve_owned_key(user, slot, arg)
    if not key:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你还没有【{arg}】"}}]
    name, q, plus = split_key(key)
    cap = cap_of(user, slot, key)
    if plus >= cap:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n【{_key_label(key)}】已经 +{cap} 满级了\n"
                    f"💡 发【突破 {name}】可以提高上限")}}]

    start = plus
    total_gold = 0
    total_copper = 0
    next_cost = _strengthen_price(user, name, q, plus)
    while plus < cap:
        cost = _strengthen_price(user, name, q, plus)
        ok, _, gg, cc = _try_pay(user, cost, currency)
        if not ok:
            next_cost = cost
            break
        total_gold += gg
        total_copper += cc
        plus += 1

    if plus == start:
        if currency == "混合":
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n强化【{_key_label(key)}】需要 {next_cost} 金币\n"
                        f"你只有 {int(user.get('金币', 0))} 金币 + "
                        f"{int(user.get('铜币', 0))} 铜币（100铜=1金）")}}]
        field = _coin_name(currency)
        amount = _coin_amount(next_cost, currency)
        have = int(user.get(field, 0))
        extra = (f"\n💡 金币不够可发【铜币一键强化 {name}】（100铜=1金）"
                 if currency == "金币" else "")
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n强化【{_key_label(key)}】需要 {amount} {field}\n"
                    f"你只有 {have}，还差 {amount - have}{extra}")}}]

    new_key = item_key(name, q, plus)
    _transform_key(user, slot, key, new_key)
    save_data(user_data)
    lines = [f"\n✅ 一键强化完成：{_key_label(key)} → {_key_label(new_key)}"]
    if plus < cap:
        lines[0] = f"\n⚡ 金币/铜币不足，强化停在 {_key_label(new_key)}"
    lines.append(f"共强化 {plus - start} 级，花费 {_paid_text(total_gold, total_copper)}")
    lines.append(f"剩余：金币 {int(user.get('金币', 0))}　铜币 {int(user.get('铜币', 0))}")
    if plus < cap:
        lines.append(f"下一次强化需要 {next_cost} 金币")
    lines.append(_quip(_QUIPS_STRENGTHEN))
    lines.append(_stat_text(name, q, plus))
    lines.append(f"当前战力：{power(user)}")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}}]


@zz_command(r"^升品\s*(\S+)$")
async def upgrade_item(ctx):
    return await _upgrade_item_core(ctx, "金币")


@zz_command(r"^金币升品\s*(\S+)$")
async def upgrade_item_gold(ctx):
    return await _upgrade_item_core(ctx, "金币")


@zz_command(r"^(?:铜币升品|铜升品)\s*(\S+)$")
async def upgrade_item_copper(ctx):
    return await _upgrade_item_core(ctx, "铜币")


async def _upgrade_item_core(ctx, currency):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    arg = ctx.match.group(1).strip()
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    name_hint, _, _ = split_key(arg) if (SEP in arg or PLUS_SEP in arg) else (arg, "", 0)
    if name_hint not in EQUIPMENT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有【{name_hint}】这件装备"}}]
    slot = EQUIPMENT[name_hint][0]
    key = _resolve_owned_key(user, slot, arg)
    if not key:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你还没有【{arg}】"}}]
    name, q, plus = split_key(key)
    nq = next_quality(q)
    if not nq:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n【{_key_label(key)}】已经是仙品，升无可升")}}]
    cost = upgrade_cost(name, q) or 0
    rate = _upgrade_rate(user, q)
    field = _coin_name(currency)
    amount = _coin_amount(cost, currency)
    have = int(user.get(field, 0))
    if have < amount:
        extra = (f"\n💡 金币不够可发【铜币升品 {name}】（100铜=1金）"
                 if currency == "金币" else "")
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n升品【{_key_label(key)}】需要 {amount} {field}\n"
                    f"你只有 {have}，还差 {amount - have}{extra}")}}]
    user[field] = have - amount
    if random.random() < rate:
        new_key = item_key(name, nq, plus)
        _transform_key(user, slot, key, new_key)
        save_data(user_data)
        mythic_note = ("\n🔴 仙品品质达成！该装备强化上限 +5（突破后最高 +20）"
                       if nq == QUALITIES[-1] else "")
        nq2 = next_quality(nq)
        if nq2:
            ncost = _coin_amount(upgrade_cost(name, nq) or 0, currency)
            nrate = _upgrade_rate(user, nq)
            next_line = (f"\n➡️ 下一档：{nq2}（成功率 {int(nrate * 100)}%，"
                         f"需要 {ncost} {field}）")
        else:
            next_line = "\n➡️ 已是最高品质，升无可升"
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n🎉 升品成功：{_key_label(key)} → {_key_label(new_key)}\n"
                    f"花费 {amount} {field}（成功率 {int(rate * 100)}%）\n"
                    f"{_quip(_QUIPS_UPGRADE_OK)}\n"
                    f"{_stat_text(name, nq, plus)}\n"
                    f"当前战力：{power(user)}{next_line}{mythic_note}")}}]
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n💥 升品失败：{_key_label(key)} 没有损坏，还是原品质\n"
                f"这次花掉的 {amount} {field}打水漂了（成功率 {int(rate * 100)}%）\n"
                f"{_quip(_QUIPS_UPGRADE_FAIL)}\n"
                f"攒够钱可以再发一次")}}]


@zz_command(r"^(?:一键升品|升品满|升品到底)\s*(\S+)$")
async def upgrade_all(ctx):
    return await _upgrade_all_core(ctx, "金币")


@zz_command(r"^金币一键升品\s*(\S+)$")
async def upgrade_all_gold(ctx):
    return await _upgrade_all_core(ctx, "金币")


@zz_command(r"^(?:铜币一键升品|铜一键升品)\s*(\S+)$")
async def upgrade_all_copper(ctx):
    return await _upgrade_all_core(ctx, "铜币")


async def _upgrade_all_core(ctx, currency):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    arg = ctx.match.group(1).strip()
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    name_hint, _, _ = split_key(arg) if (SEP in arg or PLUS_SEP in arg) else (arg, "", 0)
    if name_hint not in EQUIPMENT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有【{name_hint}】这件装备"}}]
    slot = EQUIPMENT[name_hint][0]
    key = _resolve_owned_key(user, slot, arg)
    if not key:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你还没有【{arg}】"}}]
    name, q, plus = split_key(key)
    if not next_quality(q):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n【{_key_label(key)}】已经是仙品，升无可升")}}]
    if q == QUALITIES[-2]:
        rate = _upgrade_rate(user, q)
        cost = upgrade_cost(name, q) or 0
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n【{_key_label(key)}】已经是玄品\n"
                    f"一键升品只自动到玄品，仙品要单独冲\n"
                    f"💡 发【升品 {name}】：每次 {cost} 金币，成功率 {int(rate * 100)}%")}}]

    field = _coin_name(currency)
    amount = _coin_amount(upgrade_cost(name, q) or 0, currency)
    if int(user.get(field, 0)) < amount:
        have = int(user.get(field, 0))
        extra = (f"\n💡 金币不够可发【铜币一键升品 {name}】（100铜=1金）"
                 if currency == "金币" else "")
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n升品【{_key_label(key)}】每次需要 {amount} {field}\n"
                    f"你只有 {have}，还差 {amount - have}{extra}")}}]

    start_q = q
    details = []
    total_attempts = 0
    total_spent = 0
    while True:
        nq = next_quality(q)
        if not nq or nq == QUALITIES[-1]:
            # 仙品必须手动单次升品，一键升品不自动冲
            break
        cost = _coin_amount(upgrade_cost(name, q) or 0, currency)
        rate = _upgrade_rate(user, q)
        tier_attempts = 0
        tier_spent = 0
        ok = False
        while int(user.get(field, 0)) >= cost:
            user[field] = int(user[field]) - cost
            tier_spent += cost
            tier_attempts += 1
            if random.random() < rate:
                ok = True
                break
        total_attempts += tier_attempts
        total_spent += tier_spent
        details.append((q, nq, tier_attempts, tier_spent, ok))
        if not ok:
            break
        q = nq

    if q != start_q:
        new_key = item_key(name, q, plus)
        _transform_key(user, slot, key, new_key)
    save_data(user_data)

    old_label = _key_label(key)
    new_label = _key_label(item_key(name, q, plus))
    detail_lines = []
    for fq, tq, n, s, ok in details:
        if n == 0:
            detail_lines.append(f"· {fq}→{tq}：{field}不足，未尝试")
        elif ok:
            detail_lines.append(f"· {fq}→{tq}：{n} 次成功，花费 {s} {field}")
        else:
            detail_lines.append(f"· {fq}→{tq}：{n} 次失败，花费 {s} {field}")

    if q != start_q:
        head = f"\n⚡ 一键升品完成：{old_label} → {new_label}"
    else:
        head = f"\n💥 一键升品失败：{old_label} 品质未变"

    lines = [head]
    lines.extend(detail_lines)
    lines.append(f"共尝试 {total_attempts} 次，花费 {total_spent} {field}")
    lines.append(f"剩余{field}：{int(user.get(field, 0))}")
    lines.append(_quip(_QUIPS_UPGRADE_OK if q != start_q else _QUIPS_UPGRADE_FAIL))
    lines.append(_stat_text(name, q, plus))
    lines.append(f"当前战力：{power(user)}")
    if q == QUALITIES[-2]:
        nxt = upgrade_cost(name, q) or 0
        lines.append(f"💡 一键升品只自动到玄品；仙品请发【升品 {name}】单独冲"
                     f"（每次 {nxt} 金币，成功率 {int(_upgrade_rate(user, q) * 100)}%）")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}}]


@zz_command(r"^(?:突破装备|突破)\s*(\S+?)(?:\s+(\d+))?$")
async def breakthrough_item(ctx):
    """消耗 1 颗突破石，强化上限直接 +5（每件装备只能突破 1 次）"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    arg = ctx.match.group(1).strip()
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    lv = level_of(user)
    if lv < BT_LEVEL_MIN:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n💠 突破需要 {BT_LEVEL_MIN} 级\n"
                    f"你当前 {lv} 级，先把等级练上来吧")}}]

    name_hint, _, _ = split_key(arg) if (SEP in arg or PLUS_SEP in arg) else (arg, "", 0)
    if name_hint not in EQUIPMENT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有【{name_hint}】这件装备"}}]
    slot = EQUIPMENT[name_hint][0]
    key = _resolve_owned_key(user, slot, arg)
    if not key:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你还没有【{arg}】"}}]

    bt = bt_level(user, slot, key)
    if bt >= BREAKTHROUGH_MAX:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n【{_key_label(key)}】已经突破过了\n"
                    f"强化上限 {cap_text(cap_of(user, slot, key))}（每件只能突破 1 次）")}}]

    if int(user.get("突破石", 0)) < 1:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n突破【{_key_label(key)}】需要 1 颗突破石\n"
                    f"你只有 {int(user.get('突破石', 0))} 颗\n"
                    "获取：精魄兑换 突破石（6000铜币+10精魄）\n"
                    "或 购买 突破石（1000金币）")}}]

    user["突破石"] = int(user["突破石"]) - 1
    _extra_map(user, "装备突破", slot)[key] = bt + 1
    save_data(user_data)
    mythic_bonus = MYTHIC_STRENGTHEN_BONUS if split_key(key)[1] == QUALITIES[-1] else 0
    old_cap = STRENGTHEN_MAX + bt * BREAKTHROUGH_STEP + mythic_bonus
    new_cap = old_cap + BREAKTHROUGH_STEP
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n💠 突破成功：{_key_label(key)}\n"
                f"强化上限：+{old_cap} → +{new_cap}（一次 +{BREAKTHROUGH_STEP}）\n"
                f"{_quip(_QUIPS_BREAK)}\n"
                f"消耗突破石 1 颗，剩余 {user['突破石']} 颗")}}]


@zz_command(r"^(?:洗练|重铸)\s*(\S+)$")
async def reforge_item(ctx):
    """消耗洗练石，重掷单件装备的附加词条"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    arg = ctx.match.group(1).strip()
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    lv = level_of(user)
    if lv < REFORGE_LEVEL_MIN:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n🔮 洗练需要 {REFORGE_LEVEL_MIN} 级\n"
                    f"你当前 {lv} 级，先把等级练上来吧")}}]

    name_hint, _, _ = split_key(arg) if (SEP in arg or PLUS_SEP in arg) else (arg, "", 0)
    if name_hint not in EQUIPMENT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有【{name_hint}】这件装备"}}]
    slot = EQUIPMENT[name_hint][0]
    key = _resolve_owned_key(user, slot, arg)
    if not key:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你还没有【{arg}】"}}]

    if int(user.get("洗练石", 0)) < 1:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n没有洗练石了\n"
                    "获取：精魄兑换 洗练石（2500铜币+5精魄）\n"
                    "或 购买 洗练石（300金币）")}}]

    old = reforge_of(user, slot, key)
    field, lo, hi = random.choice(REFORGE_POOL)
    is_last = split_key(key)[1] == QUALITIES[-1]
    if is_last:      # 仙品词条数值 ×1.5
        lo = (lo * 3 + 1) // 2
        hi = (hi * 3 + 1) // 2
    value = random.randint(lo, hi)
    user["洗练石"] = int(user["洗练石"]) - 1
    _extra_map(user, "装备洗练", slot)[key] = {"词条": field, "数值": value}
    save_data(user_data)

    old_text = (f"{old['词条']}+{old['数值']}" if old else "无")
    unit = "%" if field in ("暴击", "暴伤") else ""
    last_note = "（🔴 仙品词条数值 ×1.5）" if is_last else ""
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🔮 洗练完成：{_key_label(key)}\n"
                f"词条：{old_text} → {field}+{value}{unit}{last_note}\n"
                f"{_quip(_QUIPS_REFORGE)}\n"
                f"剩余洗练石：{user['洗练石']} 颗\n"
                f"当前战力：{power(user)}")}}]


def _clear_slots(user, slots):
    n = 0
    for slot in slots:
        eq = user["已装备"][slot]
        n += len(eq)
        eq.clear()
    return n


@zc_command("卸下武器", "卸下所有武器")
async def unequip_all_weapons(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)
    if not user["已装备"]["武器"]:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你现在本来就是赤手空拳"}}]
    n = _clear_slots(user, ["武器"])
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n已卸下 {n} 件武器，当前战力：{power(user)}")}}]


@zc_command("卸下装备", "卸下全部", "全部卸下")
async def unequip_all(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)
    slots = list(SLOT_LIMITS)
    n = _clear_slots(user, slots)
    if not n:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你身上什么都没穿"}}]
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n已卸下全部 {n} 件装备，当前战力：{power(user)}")}}]


# ============ 装备蕴养 ============
ENCHANT_COST_DIAMOND = 50       # 换蕴养装备花费
ENCHANT_UNLOCK_REALM = 11       # 金丹（境 11）才能蕴养
SPIRIT_REQUIRE_PLUS = 20        # 只有仙品 +20 的装备才能蕴养（退出蕴养也统一退回 +20）
# —— 器灵觉醒：装备属性 ×1.5、强化解锁无上限，并随机获得一条器灵词条 ——
# 旧存档的「攻/防/血路线」已废弃，指令里出现时只做忽略（ENCHANT_ROUTE_INPUT）
ENCHANT_ROUTE_INPUT = {"攻": "攻击", "攻击": "攻击", "防": "防御",
                       "防御": "防御", "血": "生命", "生命": "生命"}
ENCHANT_SPIRITS = {"吸血": 0.10, "反伤": 0.12, "暴击": 8, "穿透": 40}
ENCHANT_SPIRIT_UNIT = {"吸血": "%", "反伤": "%", "暴击": "%", "穿透": ""}


def _spirit_map(user):
    """器灵数据：{槽位: {"词条", "数值"}}"""
    d = user.get("器灵")
    if not isinstance(d, dict):
        d = {}
        user["器灵"] = d
    return d


def _spirit_of(user, slot):
    sp = _spirit_map(user).get(slot)
    return sp if isinstance(sp, dict) else {}


@zz_command(r"^蕴养\s*([武器盔甲饰品]+)?\s*(.+)?$")
async def enchant_equip(ctx):
    """器灵觉醒：指定一件已穿装备，属性 ×1.5、强化解锁无上限，并随机获得器灵词条

    规则：
    - 境界 ≥ 金丹（境 11）才能觉醒，且只有【仙品 +20】的装备能蕴养
    - 一位玩家同时只能觉醒一件装备（同时只能有一个器灵）
    - 该件装备提供的基础属性（攻/防/生命）×1.5
    - 随机附带一条器灵词条：吸血/反伤/暴击/穿透
    - 已有器灵时，花 50 钻石可换新（旧灵器强化统一退回 +20）
    - 灵器同时只有一个，只有当前蕴养的那件能突破 +20 上限
    - 器灵数据在洗练/强化/卸下后都保留（跟装备 key 绑定，强化升品会跟着迁移）
    """
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    realm = int(user.get("境界", 0) or 0)
    if realm < ENCHANT_UNLOCK_REALM:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n❌ 蕴养需达到金丹（境 {ENCHANT_UNLOCK_REALM}）才能"
                    f"\n💡 发【修仙】查看当前境界")}}]

    slot_arg = (ctx.match.group(1) or "").strip()
    name_arg = (ctx.match.group(2) or "").strip()

    # 兼容旧写法「蕴养 武器 攻」：路线已取消，末尾的攻/防/血直接忽略
    if name_arg:
        parts = name_arg.split()
        if parts and parts[-1] in ENCHANT_ROUTE_INPUT:
            name_arg = " ".join(parts[:-1]).strip()

    # 确定槽位
    slot_map = {"武器": "武器", "盔甲": "盔甲", "饰品": "饰品"}
    if slot_arg in slot_map:
        slot = slot_map[slot_arg]
    elif slot_arg in ("", None):
        # 没指定槽位 → 让玩家指定，或者自动选第一个带装备的槽？这里强制指定，避免误操作
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n❌ 请指定槽位，格式：【蕴养 武器】或【蕴养 武器 玄铁剑】"
                    "\n💡 只能蕴养【武器/盔甲/饰品】中一件已穿装备")}}]
    else:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n❌ 槽位「{slot_arg}」不存在，只能是：武器/盔甲/饰品")}}]

    equipped = equipped_keys(user, slot)
    if not equipped:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n❌ 你没穿{slot}"}}]

    # 确定要蕴养哪件：没指定名字 → 选槽里第一件；指定名字 → 匹配
    target_key = None
    if not name_arg:
        target_key = equipped[0]
    else:
        for k in equipped:
            if name_arg in k.split("·")[0]:
                target_key = k
                break
        if not target_key:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n❌ {slot} 里没找到「{name_arg}」"
                        f"\n当前穿着：{', '.join(k.split('·')[0] for k in equipped)}")}}]

    # 蕴养条件：必须是仙品 +20 的装备
    _, _t_q, _t_plus = split_key(target_key)
    if _t_q != QUALITIES[-1] or _t_plus < SPIRIT_REQUIRE_PLUS:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n❌ 只有【仙品 +{SPIRIT_REQUIRE_PLUS}】的装备才能蕴养"
                    f"\n当前选中：{_key_label(target_key)}（{_t_q} +{_t_plus}）"
                    "\n💡 先升品到仙品，再强化 / 突破把等级顶到 +20")}}]

    # 检查是否已有蕴养（全局只能有一个，跟槽位、是否穿着无关）
    enchanted = _enchant_map(user)
    old_slot = next(iter(enchanted), None)
    old_key = enchanted.get(old_slot) if old_slot else None

    if old_slot == slot and old_key == target_key:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n❌ 这件已经是你的灵器了"}}]

    revert_note = ""
    if old_slot:
        # 已有蕴养，花 50 钻换新的
        diamond = int(user.get("钻石", 0) or 0)
        if diamond < ENCHANT_COST_DIAMOND:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n❌ 你已有蕴养装备（{old_slot}槽）"
                        f"\n换新需 {ENCHANT_COST_DIAMOND} 钻石，当前 {diamond}"
                        f"\n💡 花钻换新后，旧灵器强化会退回 +{SPIRIT_REQUIRE_PLUS}")}}]
        user["钻石"] = diamond - ENCHANT_COST_DIAMOND
        # 旧灵器退回 +20（防止换着蕴养刷满所有装备）
        was, now = revert_spirit_plus(user, old_slot, old_key)
        if was != now:
            revert_note = (f"\n♻️ 旧灵器【{_key_label(old_key)}】强化 {was} → {now}"
                           f"（退回 +{SPIRIT_REQUIRE_PLUS}，超出部分作废）")
        enchanted.pop(old_slot, None)
        _spirit_map(user).pop(old_slot, None)

    # 器灵觉醒：该件装备属性 ×1.5、强化上限解锁，并随机附带一条器灵词条
    word = random.choice(list(ENCHANT_SPIRITS))
    amount = ENCHANT_SPIRITS[word]
    enchanted[slot] = target_key
    _spirit_map(user)[slot] = {"词条": word, "数值": amount}
    name, q, _ = split_key(target_key)
    unit = ENCHANT_SPIRIT_UNIT.get(word, "")
    save_data(user_data)

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✨ 器灵觉醒成功！"
                f"\n觉醒装备：{slot}【{name}·{q}】"
                f"\n🔮 器灵加成：该装备属性 ×1.5，强化上限已解锁（无上限）"
                f"\n🎲 器灵词条：{word}+{amount}{unit}"
                + (f"\n消耗：钻石 {ENCHANT_COST_DIAMOND}" if old_slot else "")
                + revert_note
                + f"\n当前战力：{power(user)}")}}]


@zc_command("取消蕴养", "移除蕴养")
async def cancel_enchant(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    enchanted = _enchant_map(user)
    if not enchanted:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你没有蕴养的装备"}}]
    slot = next(iter(enchanted))
    key = enchanted.get(slot)
    was, now = revert_spirit_plus(user, slot, key)
    enchanted.pop(slot, None)
    _spirit_map(user).pop(slot, None)
    save_data(user_data)
    note = (f"\n♻️ 强化 {was} → {now}（退回 +{SPIRIT_REQUIRE_PLUS}，超出部分作废）"
            if was != now else "")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n已取消 {slot} 槽蕴养标签{note}"
                f"\n战力：{power(user)}")}}]


# ============ 装备分解（铜币+装备精魄） ============
DECOMPOSE_BASE_RATE = 0.70         # 基础价回收比例
DECOMPOSE_STRENGTHEN_RATE = 0.50   # 强化投入回收比例
ESSENCE_PER_QUALITY = {"凡品": 1, "灵品": 2, "玄品": 4}   # 分解获得的装备精魄（仙品不可分解）
_CUR_TO_COPPER = {"铜币": 1, "金币": 100, "钻石": 10000}


def _decompose_reward(name, quality, plus):
    """单件分解奖励：铜币 = 基础价×品质×70% + 强化投入×50%，另给精魄"""
    base_amt, base_cur = base_price(name)
    base = base_amt * QUALITY_MULT.get(quality, 1.0) * _CUR_TO_COPPER.get(base_cur, 1)
    invested = sum(strengthen_cost(name, quality, k)
                   for k in range(max(0, int(plus)))) * 100
    copper = max(1, int(base * DECOMPOSE_BASE_RATE
                        + invested * DECOMPOSE_STRENGTHEN_RATE))
    return copper, ESSENCE_PER_QUALITY.get(quality, 1)


def _decompose_copper(name, quality, plus):
    """兼容旧调用：只取铜币部分"""
    return _decompose_reward(name, quality, plus)[0]


def _decompose_candidates(user, base_name, exact_key=None):
    """可分解的键（排除装备中的、仙品品质不可分解），按 强化/品质 从低到高"""
    slot = EQUIPMENT[base_name][0]
    eq = equipped_keys(user, slot)
    out = []
    for k, c in owned_keys(user, slot):
        if split_key(k)[0] != base_name:
            continue
        if split_key(k)[1] == QUALITIES[-1]:
            continue
        if exact_key and k != exact_key:
            continue
        free = c - eq.count(k)
        if free > 0:
            out.append((k, free))
    out.sort(key=lambda t: (split_key(t[0])[2],
                            QUALITY_ORDER.index(split_key(t[0])[1])
                            if split_key(t[0])[1] in QUALITY_ORDER else -1))
    return slot, out


@zz_command(r"^(?:分解|拆解)\s*(\S+)(?:\s+(\S+))?$")
async def decompose_equip(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    arg = ctx.match.group(1).strip()
    # 数量支持 全部/一半，写成数字就按数字（上限 99）
    num = parse_amount(ctx.match.group(2) or "1")

    if SEP in arg or PLUS_SEP in arg:
        base_name, q_in, p_in = split_key(arg)
        exact_key = item_key(base_name, q_in or QUALITIES[0], p_in or 0)
    else:
        base_name, exact_key = arg, None
    if base_name not in EQUIPMENT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有【{base_name}】这件装备"}}]

    if exact_key and split_key(exact_key)[1] == QUALITIES[-1]:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n🔴【{_key_label(exact_key)}】是仙品品质，无法分解\n"
                    "不想要的话只能出售（挂市场卖给其他玩家）\n"
                    "💡 发【出售 装备名】上架市场")}}]

    slot, cands = _decompose_candidates(user, base_name, exact_key)
    if not cands:
        has_mythic = any(split_key(k)[1] == QUALITIES[-1]
                         for k, _ in owned_keys(user, slot)
                         if split_key(k)[0] == base_name)
        hint = ("（仙品品质装备不可分解，只能出售）" if has_mythic
                else "（装备中的要先卸下）")
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n你没有可分解的【{arg}】{hint}")}}]

    if num == -1:
        num = max(1, len(cands))
    elif num == -2:
        num = max(1, len(cands) // 2)
    num = max(1, min(num, 99))
    left = num
    total = 0
    essence = 0
    lines = []
    cleared = []
    for k, free in cands:
        if left <= 0:
            break
        take = min(left, free)
        name, q, plus = split_key(k)
        unit, per = _decompose_reward(name, q, plus)
        bt = bt_level(user, slot, k)
        rf = reforge_of(user, slot, k)
        remove_equipment(user, slot, k, take)
        total += unit * take
        essence += per * take
        lines.append(f"  · {k} ×{take} → {unit * take} 铜币 + {per * take} 精魄（{unit}铜币/{per}精魄 每件）")
        if bt or rf:
            cleared.append(k)
        left -= take

    user["铜币"] = int(user.get("铜币", 0)) + total
    user["装备精魄"] = int(user.get("装备精魄", 0)) + essence
    save_data(user_data)

    tail = ""
    if left > 0:
        tail += f"\n⚠️ 可分解的只有 {num - left} 件，剩余的仍在装备中或没有库存"
    if cleared:
        tail += ("\n⚠️ " + "、".join(cleared)
                 + " 的突破/洗练数据已随分解清除，不返还")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n💥 分解完成！\n"
                + "\n".join(lines) +
                f"\n共获得 {total} 铜币 + {essence} 装备精魄"
                f"\n{_quip(_QUIPS_DECOMPOSE)}"
                f"\n当前铜币：{user['铜币']}　精魄：{user['装备精魄']}"
                "\n发【精魄兑换 突破石】用铜币+精魄换材料"
                f"{tail}")}}]


# ============ 一键分解 / 精魄兑换 ============


def _parse_quality_arg(arg):
    """解析一键分解的品质参数，返回 (品质列表, 展示名) 或 (None, 原文)"""
    arg = (arg or "").strip()
    if not arg or arg == "默认":
        return [QUALITIES[0]], QUALITIES[0]
    if arg in ("全部", "所有", "全部品质"):
        return list(QUALITIES), "全部"
    parts = [p for p in _re.split(r"[+＋、,，/]", arg) if p]
    out = []
    for p in parts:
        p = normalize_quality(p)
        if p in ("全部", "所有"):
            return list(QUALITIES), "全部"
        if p not in QUALITIES:
            return None, arg
        if p not in out:
            out.append(p)
    return (out or [QUALITIES[0]]), "+".join(out)


@zz_command(r"^一键分解(?:\s+(\S+))?$")
async def onekey_decompose(ctx):
    """只分解未装备的装备；跳过带突破/洗练的，避免误删打造品"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    qualities, label = _parse_quality_arg(ctx.match.group(1))
    if qualities is None:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n没有「{label}」这个品质\n"
                    "可选：一键分解 / 一键分解 灵品 / 一键分解 凡品+灵品 / 一键分解 全部\n"
                    "🔴 仙品品质装备不可分解，只能出售")}}]

    mythic_note = False
    if QUALITIES[-1] in qualities:
        qualities = [q for q in qualities if q != QUALITIES[-1]]
        mythic_note = True
    if not qualities:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n🔴 仙品品质装备不可分解，只能出售\n"
                    "💡 发【出售 装备名】上架市场")}}]

    count = copper = essence = 0
    by_quality = {q: 0 for q in qualities}
    skipped = 0
    for slot in SLOT_LIMITS:
        eq = equipped_keys(user, slot)
        for k, c in list(owned_keys(user, slot)):
            name, q, plus = split_key(k)
            if q not in qualities:
                continue
            free = c - eq.count(k)
            if free <= 0:
                continue
            if bt_level(user, slot, k) or reforge_of(user, slot, k) or _enchant_key_of(user, k):
                skipped += free
                continue
            unit, per = _decompose_reward(name, q, plus)
            remove_equipment(user, slot, k, free)
            count += free
            copper += unit * free
            essence += per * free
            by_quality[q] += free

    if count == 0:
        tail = f"\n另有 {skipped} 件带突破/洗练的装备被跳过" if skipped else ""
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n🧹 没有可分解的【{label}】未装备装备{tail}")}}]

    user["铜币"] = int(user.get("铜币", 0)) + copper
    user["装备精魄"] = int(user.get("装备精魄", 0)) + essence
    save_data(user_data)

    lines = [f"\n🧹 一键分解完成（{label}）",
             f"共分解 {count} 件：" + "　".join(
                 f"{q}×{n}" for q, n in by_quality.items() if n),
             f"获得 {copper} 铜币 + {essence} 装备精魄",
             f"当前铜币：{user['铜币']}　精魄：{user['装备精魄']}",
             _quip(_QUIPS_DECOMPOSE)]
    if skipped:
        lines.append(f"⚠️ 跳过 {skipped} 件带突破/洗练的装备（需单独【分解 名字】）")
    else:
        lines.append("💡 精魄可发【精魄兑换 突破石/洗练石】（铜币+精魄）")
    if mythic_note:
        lines.append("🔴 仙品品质装备不可分解，已自动跳过（只能出售）")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}}]


@zz_command(r"^(?:精魄兑换|兑换精魄)\s*(\S+)(?:\s+(\d+))?$")
async def exchange_essence(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    name = ctx.match.group(1).strip()
    num = max(1, min(int(ctx.match.group(2) or 1), 99))
    if name not in STONE_DUAL_PRICE:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n可兑换：突破石 / 洗练石（铜币+精魄）\n"
                    "例：精魄兑换 突破石 1")}}]
    copper_per, essence_per = STONE_DUAL_PRICE[name]
    copper_cost = copper_per * num
    essence_cost = essence_per * num
    have_c = int(user.get("铜币", 0))
    have_e = int(user.get("装备精魄", 0))
    if have_c < copper_cost or have_e < essence_cost:
        missing = []
        if have_c < copper_cost:
            missing.append(f"铜币 {copper_cost}（你有 {have_c}）")
        if have_e < essence_cost:
            missing.append(f"精魄 {essence_cost}（你有 {have_e}）")
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n兑换 {name}×{num} 需要 {copper_cost}铜币+{essence_cost}精魄\n"
                    "还差：" + "，".join(missing) +
                    "\n（精魄来自分解装备；金币购买走【购买 突破石】）")}}]

    user["铜币"] = have_c - copper_cost
    user["装备精魄"] = have_e - essence_cost
    user[name] = int(user.get(name, 0)) + num
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 兑换成功：{name}×{num}\n"
                f"消耗 {copper_cost} 铜币 + {essence_cost} 精魄\n"
                f"剩余：铜币 {user['铜币']}　精魄 {user['装备精魄']}\n"
                f"当前{name}：{user[name]}")}}]


# ============ 复活（钻石 / 还魂丹） ============
@zc_command("复活", "金币复活", "花钱复活", "复活队友")
async def revive_with_gold(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    # 复活目标：默认自己；【复活@某人】可救同群其他人（需消耗自己的还魂丹）
    target_key = str(get_at_qq(ctx) or user_key)
    if target_key != user_key:
        init_user(group_key, target_key)
        target = user_data[group_key][target_key]
        if not is_dead_today(target):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n对方没阵亡（{hp_now(target)}/{hp_max(target)}），不用救")}}]
        if int(user.get("还魂丹", 0) or 0) <= 0:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n救人需要 1 颗还魂丹，你现在有 0 颗\n"
                        "特惠商店有卖（2 钻石一份 5~10 颗）")}}]
        user["还魂丹"] = int(user["还魂丹"]) - 1
        target["今日死亡"] = False
        hp_set(target, hp_max(target))
        save_data(user_data)
        return [{"type": "at", "data": {"qq": target_key}},
                {"type": "text", "data": {"text": (
                    f"\n✨ {user.get('名字') or user.get('昵称') or '有人'} 用一颗还魂丹把你救了回来\n"
                    f"血量已恢复：{hp_now(target)}/{hp_max(target)}\n"
                    f"（救人者剩余还魂丹 {user['还魂丹']} 颗）")}}]

    if not is_dead_today(user):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n你还没阵亡，现在血量 {hp_now(user)}/{hp_max(user)}，不用复活")}}]

    used = revive_used(user)
    cards = int(user.get("还魂丹", 0) or 0)
    if cards > 0:
        user["还魂丹"] = cards - 1
        user["今日死亡"] = False
        hp_set(user, hp_max(user))
        save_data(user_data)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n🩸 消耗 1 颗还魂丹，满血复活\n"
                    f"血量：{hp_now(user)}/{hp_max(user)}\n"
                    f"剩余还魂丹：{user['还魂丹']} 颗\n"
                    "今天可以继续打 BOSS 了")}}]

    cost = revive_cost(user)
    if int(user.get("钻石", 0)) < cost:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n钻石不足：本次复活需要 {cost} 钻石（第 {used + 1} 次，每次翻倍）\n"
                    f"你只有 {int(user.get('钻石', 0))} 钻石\n"
                    "也可以让有还魂丹的人【复活@你】")}}]

    user["钻石"] = int(user["钻石"]) - cost
    user["今日死亡"] = False
    user["今日付费复活"] = True
    user["今日付费复活次数"] = used + 1
    hp_set(user, hp_max(user))
    save_data(user_data)

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✨ 复活成功，花费 {cost} 钻石\n"
                f"血量已恢复：{hp_now(user)}/{hp_max(user)}\n"
                f"剩余钻石：{int(user['钻石'])}\n"
                f"下次复活需要 {revive_cost(user)} 钻石\n"
                "今天可以继续打 BOSS / PVP 了")}}]


# ============ 回血药 ============
@zz_command(r"^(?:回血|回复血量|回复血|回血药|使用回血药)$")
async def heal_with_potion(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    if is_dead_today(user):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n你今天已经阵亡，回血药救不了\n"
                    f"💡 发【复活】可花 {revive_cost(user)} 钻石立刻满血复活（每次翻倍）")}}]

    max_hp = hp_max(user)
    cur_hp = hp_now(user)
    if cur_hp >= max_hp:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你的血量已经满了（{cur_hp}/{max_hp}），不用喝药"}}]

    count = int(user.get("回血药", 0) or 0)
    if count <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你没有回血药\n今日特供有售（70金币/瓶）"}}]

    gain = max(1, int(max_hp * 0.3))
    after = min(max_hp, cur_hp + gain)
    user["回血药"] = count - 1
    hp_set(user, after)
    save_data(user_data)

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🩹 喝下1瓶回血药，回复 {after - cur_hp} 血（30%血量上限）\n"
                f"当前血量：{after}/{max_hp}\n"
                f"剩余回血药：{user['回血药']} 瓶")}}]


# 旧存档迁移（user["武器"] / user["装备武器"] → 新结构，品质统一判定为凡品）
def _remap_quality_key(key):
    """把键里的旧品质名换成新名（木剑·优秀+3 → 木剑·灵品+3）"""
    if not isinstance(key, str) or SEP not in key:
        return key
    head, _, tail = key.rpartition(SEP)
    m = _PLUS_RE.match(tail)
    if m:
        old = m.group(1)
        return item_key(head, old, int(m.group(2))) if old in QUALITY_ALIAS else key
    if tail in QUALITY_ALIAS:
        return item_key(head, tail)
    return key


def migrate_quality_names():
    """老存档里的装备键 / 已装备 / 突破 / 洗练记录统一改成新品质名"""
    changed = False
    for users in list(user_data.values()):
        if not isinstance(users, dict):
            continue
        for u in users.values():
            if not isinstance(u, dict):
                continue
            bag_all = u.get("装备")
            if isinstance(bag_all, dict):
                for slot in SLOT_LIMITS:
                    bag = bag_all.get(slot)
                    if not isinstance(bag, dict):
                        continue
                    for k in list(bag):
                        nk = _remap_quality_key(k)
                        if nk != k:
                            bag[nk] = int(bag.get(nk, 0) or 0) + int(bag.pop(k) or 0)
                            changed = True
            eq_all = u.get("已装备")
            if isinstance(eq_all, dict):
                for slot in SLOT_LIMITS:
                    eq = eq_all.get(slot)
                    if isinstance(eq, list):
                        new_eq = [_remap_quality_key(k) for k in eq]
                        if new_eq != eq:
                            eq_all[slot] = new_eq
                            changed = True
            for field in ("装备突破", "装备洗练"):
                d = u.get(field)
                if not isinstance(d, dict):
                    continue
                for m in d.values():
                    if not isinstance(m, dict):
                        continue
                    for k in list(m):
                        nk = _remap_quality_key(k)
                        if nk != k:
                            m[nk] = m.pop(k)
                            changed = True
    if changed:
        save_data(user_data)


migrate_equipment()
migrate_quality_names()


# ============ 强化传承（换装继承，金币消耗） ============
TRANSFER_RATE = 0.35   # 传承只收「目标强化等级总花费」的 35%


def _strengthen_total(plus, name="", quality=""):
    """从 +0 一路强化到 +plus 的累计金币（按目标装备原价计算）"""
    return sum(strengthen_cost(name, quality, k) for k in range(max(0, int(plus))))


@zz_command(r"^(?:强化传承|传承)\s*(\S+)\s+(\S+)$")
async def inherit_strengthen(ctx):
    """把旧装备的强化等级转到新装备 +0 上，旧装备被消耗"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_equip(user)

    old_arg = ctx.match.group(1).strip()
    new_arg = ctx.match.group(2).strip()
    old_name = split_key(old_arg)[0] if (SEP in old_arg or PLUS_SEP in old_arg) else old_arg
    if SEP in new_arg:
        new_name, new_quality = split_key(new_arg)[:2]
        new_quality = new_quality or "凡品"
    else:
        new_name, new_quality = new_arg, "凡品"
    if old_name not in EQUIPMENT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有【{old_name}】这件装备"}}]
    if new_name not in EQUIPMENT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有【{new_name}】这件装备"}}]

    old_slot = EQUIPMENT[old_name][0]
    new_slot = EQUIPMENT[new_name][0]
    if old_slot != new_slot:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n只能传承给同一部位的装备"}}]

    old_key = _resolve_owned_key(user, old_slot, old_arg, allow_fuzzy=False)
    if not old_key:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你没有【{old_arg}】"}}]
    if old_key in equipped_keys(user, old_slot):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n【{old_key}】正在装备中，请先卸下再传承")}}]
    if split_key(old_key)[1] == QUALITIES[-1]:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n🔴 仙品品质装备不能被传承消耗\n"
                    "不想要的话只能出售（挂市场）")}}]

    old_plus = split_key(old_key)[2]
    if old_plus <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n【{old_key}】没有强化等级，不用传承"}}]

    new_key = item_key(new_name, new_quality, 0)
    if own_count(user, new_slot, new_key) <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n你背包里没有 +0 的【{item_key(new_name, new_quality)}】\n"
                    "传承只能给同一部位、未强化的 +0 装备")}}]

    cap = cap_of(user, new_slot, new_key)
    if old_plus > cap:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n【{new_key}】强化上限只有 {cap_text(cap)}\n"
                    f"先突破它（发【突破 {new_name}】）再传承")}}]

    cost = max(1, int(_strengthen_total(old_plus, new_name, new_quality) * TRANSFER_RATE))
    if int(user.get("金币", 0)) < cost:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n❌ 金币不足：传承 {old_key} → {new_key} 需要 {cost} 金币\n"
                    f"你只有 {int(user.get('金币', 0))} 金币")}}]

    user["金币"] = int(user["金币"]) - cost
    remove_equipment(user, old_slot, old_key, 1)
    _transform_key(user, new_slot, new_key,
                   item_key(new_name, new_quality, old_plus), 1)
    # 蕴养标签跟着装备走（旧装备被消耗，标签转到传承出的新装备上）
    ench = _enchant_map(user)
    if ench.get(old_slot) == old_key:
        ench[new_slot] = item_key(new_name, new_quality, old_plus)
        spirits = _spirit_map(user)
        if old_slot in spirits:
            spirits[new_slot] = spirits.pop(old_slot)
    save_data(user_data)

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✨ 传承成功：+{old_plus} → {new_name}（{new_quality}）\n"
                f"花费：{cost} 金币　剩余：{user['金币']} 金币\n"
                f"旧装备【{old_key}】已被消耗\n"
                f"当前战力：{power(user)}")}}]
