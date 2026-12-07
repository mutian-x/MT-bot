# -*- coding: utf-8 -*-
"""天赋系统：升级获得属性点，自由分配到生命/攻击/防御/暴击/暴伤

- 天赋点数 = 玩家等级（1 级开局就有 1 点，老玩家按等级自动补发）
- 1 点 = 10 生命 / 3 攻击 / 3 防御 / 1% 暴击率 / 10% 暴击伤害
- 暴击率全局限 50%（equip_stats 统一封顶）
- 加错了发【重置天赋】花 5 钻石洗全部重新分配
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
from plugins.equip_data import CRIT_CAP
from plugins.weapon import level_of, equip_stats, power

TALENT_RESET_COST = 5  # 洗点花费（钻石）

# 每点天赋换算的属性值
TALENT_RATES = {
    "生命": 14,
    "攻击": 5,
    "防御": 4,
    "暴击": 2,
    "暴伤": 4,
    "速度": 1,      # 每点 +1 速度（初始速度 10 + 每级 +1）
    "穿透": 3,      # 每点 +3 固定真伤（加在伤害公式尾段，不被暴击/五行影响）
    "五行精通": 1,   # 每点 +0.05 精通值，6 点满（克制 1.3→1.6，被克 0.7→0.4）
}

# 五行精通每点对应的克制/被克系数变化
ELEMENT_MASTERY_STEP = 0.05     # 每点精通 +0.05 精通值
ELEMENT_MASTERY_MAX_POINTS = 6  # 最多 6 点（精通值 0.30 → 克制 +0.30 / 被克 -0.30）
ELEMENT_MASTERY_COUNTER_BOOST = 0.10   # 精通每 +1 点 → 克制倍率 +0.10（从 1.3 起）
ELEMENT_MASTERY_RESIST_REDUCE = 0.10   # 精通每 +1 点 → 被克倍率 -0.10（从 0.7 起）

TALENT_ALIAS = {
    "血量": "生命", "hp": "生命", "血": "生命",
    "攻": "攻击", "物攻": "攻击",
    "防": "防御",
    "暴击率": "暴击", "爆击": "暴击",
    "暴伤": "暴伤", "爆伤": "暴伤", "暴击伤害": "暴伤",
    "速度": "速度", "攻速": "速度", "敏捷": "速度",
    "穿透": "穿透", "破甲": "穿透", "真伤": "穿透",
    "精通": "五行精通", "五行精通": "五行精通", "五行精通值": "五行精通",
}


def _talent_dict(user):
    """确保 user['天赋'] 是 dict 并补齐 5 个键"""
    t = user.get("天赋")
    if not isinstance(t, dict):
        t = {}
        user["天赋"] = t
    for k in TALENT_RATES:
        t.setdefault(k, 0)
    return t


def talent_available(user):
    """可用天赋点 = 当前等级 - 已分配点数 + 修仙大境界额外天赋点"""
    used = sum(int(v) for v in _talent_dict(user).values())
    available = max(0, level_of(user) - used)
    attrs = user.get("修仙属性")
    if isinstance(attrs, dict):
        available += int(attrs.get("天赋点", 0) or 0)
    return available


@zz_command(r"^(?:加点|加天赋|天赋加点)\s*(\S+?)(?:\s*(\d+))?$")
async def talent_add(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    raw = ctx.match.group(1) or ""
    num = int(ctx.match.group(2) or 1)
    field = TALENT_ALIAS.get(raw, raw if raw in TALENT_RATES else None)
    if not field:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n没有【{raw}】这个属性\n"
                    "可加点：生命 / 攻击 / 防御 / 暴击 / 暴伤\n"
                    "　　　　速度 / 穿透 / 五行精通\n"
                    "💡 加点 攻击 3")}}]
    if num < 1:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n加点数量至少为 1"}}]

    avail = talent_available(user)
    if avail < num:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n可用天赋点不足：需要 {num} 点，当前剩 {avail} 点\n"
                    "升级可获得更多天赋点")}}]

    # 暴击率上限校验：加了会超出 CRIT_CAP 的部分不让加
    t = _talent_dict(user)
    if field == "暴击":
        cur_crit = equip_stats(user)["暴击"]
        room = max(0, CRIT_CAP - cur_crit)
        if room <= 0:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n暴击率已达上限 {CRIT_CAP}%，不能再加暴击\n"
                        "可以考虑加攻击或暴伤")}}]
        if num > room:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n暴击率离上限只剩 {room}% 空间（当前 {cur_crit}%/{CRIT_CAP}%）\n"
                        f"暴击最多再加 {room} 点")}}]

    # 五行精通：必须先选五行；最多 6 点
    if field == "五行精通":
        if not (user.get("五行属性") or ""):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        "\n还没选五行，不能加五行精通\n"
                        f"💡 先发【选择五行 金/木/水/火/土】（{ELEMENT_SELECT_LEVEL} 级解锁）")}}]
        cur_mastery = int(t.get("五行精通", 0) or 0)
        room = max(0, ELEMENT_MASTERY_MAX_POINTS - cur_mastery)
        if room <= 0:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n五行精通已满 {ELEMENT_MASTERY_MAX_POINTS} 点，不能再加")}}]
        if num > room:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n五行精通最多再加 {room} 点"
                        f"（当前 {cur_mastery}/{ELEMENT_MASTERY_MAX_POINTS}）")}}]

    t[field] = int(t.get(field, 0) or 0) + num
    save_data(user_data)
    rate = TALENT_RATES[field]
    unit = "%" if field in ("暴击", "暴伤") else ""
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 加点成功：{field} +{num} 点（{field} +{num * rate}{unit}）\n"
                f"当前 {field} 天赋：{t[field]} 点（共 +{t[field] * rate}{unit}）\n"
                f"剩余天赋点：{talent_available(user)}\n"
                f"💡 发【天赋】查看全部，加错发【重置天赋】")}}]


@zc_command("重置天赋", "洗点", "洗天赋")
async def talent_reset(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    t = _talent_dict(user)
    total = sum(int(v) for v in t.values())
    if total <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你还没有分配过天赋点"}}]
    if int(user.get("钻石", 0) or 0) < TALENT_RESET_COST:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n重置天赋需要 {TALENT_RESET_COST} 钻石，"
                    f"你只有 {int(user.get('钻石', 0) or 0)}")}}]

    user["钻石"] = int(user.get("钻石", 0) or 0) - TALENT_RESET_COST
    for k in TALENT_RATES:
        t[k] = 0
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🔄 天赋已重置（花费 {TALENT_RESET_COST} 钻石）\n"
                f"返还 {total} 点，当前可用天赋点：{talent_available(user)}\n"
                "💡 发【加点 属性 数量】重新分配")}}]


# ============ 五行天赋（合并面板：天赋/五行/加点入口统一到这里） ============
@zc_command("五行天赋", "五行加点", "元素天赋",
            "天赋", "天赋系统", "属性点", "天赋点",
            "五行", "五行属性", "属性面板", "属性", "加点", "战力")
async def element_talent_panel(ctx):
    """五行属性 + 天赋加点 合并面板，展示天赋点如何影响五行精通与克制倍率"""
    from bot import element_label, ELEMENT_COUNTER_MULT, ELEMENT_WEAK_MULT
    from bot import ELEMENT_SELECT_LEVEL, ELEMENT_REROLL_COST
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    lv = level_of(user)
    cur_elem = user.get("五行属性", "") or ""
    if cur_elem:
        elem_label = element_label(cur_elem)
    elif lv < ELEMENT_SELECT_LEVEL:
        elem_label = f"⚪未解锁（Lv.{ELEMENT_SELECT_LEVEL} 可选）"
    else:
        elem_label = "⚪普通（无属性）"

    t = _talent_dict(user)
    avail = talent_available(user)
    mastery_points = min(ELEMENT_MASTERY_MAX_POINTS,
                         int(t.get("五行精通", 0) or 0))
    mastery_value = round(mastery_points * ELEMENT_MASTERY_STEP, 4)
    counter_mult = round(ELEMENT_COUNTER_MULT + mastery_value, 3)
    weak_mult = round(ELEMENT_WEAK_MULT - mastery_value, 3)

    lines = [
        qq_t("五行天赋"),
        f"♡ 昵称：{ctx.nickname}　Lv.{lv}",
        "",
        "♪ " + qq_e("四叶草") + "五行属性",
        f"  当前：{elem_label}",
        f"  相克：火→金→木→土→水→火",
        f"  克制 ×{counter_mult}（基础 {ELEMENT_COUNTER_MULT}）",
        f"  被克 ×{weak_mult}（基础 {ELEMENT_WEAK_MULT}）",
        "",
        "♪ " + qq_e("变色钻石") + "天赋点数",
        f"  ✨ 可用：{avail}　已分配：{sum(int(v) for v in t.values())}",
        f"  五行精通：{mastery_points}/{ELEMENT_MASTERY_MAX_POINTS} 点"
        f"（精通值 {mastery_value}）",
        "",
        "♪ " + qq_e("顶") + "全部天赋一览",
    ]
    for k, rate in TALENT_RATES.items():
        n = int(t.get(k, 0) or 0)
        if not n:
            lines.append(f"  {k}：0 点")
            continue
        gained = n * rate
        if k in ("暴击", "暴伤"):
            suffix = f"+{gained}%"
        elif k == "五行精通":
            suffix = (f"→ 克制 +{round(gained * ELEMENT_MASTERY_STEP, 2)}"
                      f" / 被克 -{round(gained * ELEMENT_MASTERY_STEP, 2)}")
        else:
            suffix = f"+{gained}"
        lines.append(f"  {k}：{n} 点（{suffix}）")
    lines += [
        "",
        "♪ " + qq_e("坏坏熊") + "每点天赋可兑换",
        f"  生命 +{TALENT_RATES['生命']}｜攻击 +{TALENT_RATES['攻击']}"
        f"｜防御 +{TALENT_RATES['防御']}",
        f"  暴击率 +{TALENT_RATES['暴击']}%｜暴击伤害 +{TALENT_RATES['暴伤']}%",
        f"  速度 +{TALENT_RATES['速度']}｜穿透 +{TALENT_RATES['穿透']}（固定真伤）",
        f"  五行精通 +{ELEMENT_MASTERY_STEP}"
        f"（最多 {ELEMENT_MASTERY_MAX_POINTS} 点，需先选五行）",
        f"  （暴击率全局上限 {CRIT_CAP}%，溢出按 1%=2% 暴伤折算）",
        "  （暴伤超过 300% 的部分只按一半生效，堆到 300% 就够用）",
        "",
        qq_f().strip(),
        "",
        "💡 加点 攻击 3",
        f"💡 天赋加错花 {TALENT_RESET_COST} 钻全洗：重置天赋",
        f"💡 选择五行 火（{ELEMENT_SELECT_LEVEL} 级解锁）",
        f"💡 重选属性花 {ELEMENT_REROLL_COST} 钻：重选五行 水",
    ]
    # —— 雷达卡：六维「属性强度」按归一化后的占比画六边形 ——
    # 不用战力贡献：暴伤是乘算，会把 500% 暴伤算成半个图，穿透再高也只有几个点。
    from plugins.weapon import hp_max as _hp_max
    stats = equip_stats(user)
    atk = int(stats.get("攻击") or 0)
    hp = int(_hp_max(user) or 0)
    df = int(stats.get("防御") or 0)
    cd = int(stats.get("暴伤") or 0)
    spd = int(stats.get("速度") or 0)
    pen = int(stats.get("穿透") or 0)
    # 每项除以「常见上限」再比占比，数值大小和强弱更符合直觉
    axis_def = (
        ("攻击", atk, atk / 3000.0),
        ("生命", hp, hp / 12000.0),
        ("防御", df, df / 800.0),
        ("暴伤", cd, cd / 600.0),
        ("速度", spd, spd / 700.0),
        ("穿透", pen, pen / 900.0),
    )
    total_w = sum(max(0.0, c) for _, _, c in axis_def) or 1
    axes = []
    for name, value, contrib in axis_def:
        share = max(0.0, contrib) / total_w
        pct = share * 100
        # 很小的占比别显示成 0%：留一位小数，让人看得出「有，只是少」
        text = f"{pct:.1f}%" if pct < 1 else f"{pct:.0f}%"
        pts = int(t.get(name, 0) or 0)
        # 加点数并到「属性值」那行（如 30（+6）），占比保持纯百分比，汇总行才放得下
        shown = f"{value:,}（+{pts}）" if pts else f"{value:,}"
        axes.append({"名": name,
                     "值": shown,
                     "占比": text,
                     "加点": pts,
                     "比例": min(1.0, 0.18 + share * 2.4)})
    card = {
        "昵称": ctx.nickname,
        "等级": lv,
        "可用点": avail,
        "战力": power(user),
        "五行": cur_elem[:1] if cur_elem else "",
        "精通": mastery_points,
        "精通上限": ELEMENT_MASTERY_MAX_POINTS,
        "轴": axes,
        "页脚": "· 加点 攻击 3 ｜ 重置天赋 ｜ 选择五行 火 ·",
    }
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n" + "\n".join(lines)}},
            {"type": "image", "data": {"talent_card": card}}]
