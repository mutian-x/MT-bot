# -*- coding: utf-8 -*-
"""五行属性系统

- 10 级解锁选属性；未选时为"无"
- 五选一：金 / 木 / 水 / 火 / 土（普通不属于可选范围）
- 重选花费 50 钻石，立即生效（伤害结算不滞后）
- 相克链：火→金→木→土→水→火；克制 ×1.3，被克 ×0.7
- 普通属性（BOSS 未带 / 玩家未选）不参与克制
"""
import bot  # noqa: F401
from bot import *  # noqa: F401,F403
from plugins.weapon import level_of

@zz_command(r"^(?:选择|选)\s*五行\s*([金木水火土])$")
async def elem_select(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    lv = level_of(user)
    if lv < ELEMENT_SELECT_LEVEL:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n你的等级还不够哦~\n需要 Lv.{ELEMENT_SELECT_LEVEL} 才能解锁五行属性\n"
                    f"当前：Lv.{lv}"
                )}}]
    target = ctx.match.group(1)
    cur = user.get("五行属性", "") or ""
    if cur == target:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你已经是 {element_label(target)} 属性了~"}}]
    user["五行属性"] = target
    save_data(user_data)
    mult_hint = ""
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 五行属性已选定：{element_label(target)}\n"
                f"{mult_hint}"
                f"💡 克制 ×1.3，被克 ×0.7，普通属性不参与克制"
            )}}]


@zz_command(r"^重选\s*五行\s*([金木水火土])$")
async def elem_reroll(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    lv = level_of(user)
    if lv < ELEMENT_SELECT_LEVEL:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你的等级还不够哦~（需 Lv.{ELEMENT_SELECT_LEVEL}）"}}]
    cur = user.get("五行属性", "") or ""
    if not cur:
        # 第一次选不要花钱，用选择五行
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你还没选过五行，直接用【选择五行 X】即可~"}}]
    target = ctx.match.group(1)
    if cur == target:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你已经是 {element_label(target)} 属性了，无需重选"}}]
    if int(user.get("钻石", 0) or 0) < ELEMENT_REROLL_COST:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n钻石不足哦~\n重选五行需要 {ELEMENT_REROLL_COST} 钻，你现在有 {user.get('钻石', 0)} 钻"}}]
    user["钻石"] = int(user.get("钻石", 0) or 0) - ELEMENT_REROLL_COST
    user["五行属性"] = target
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 五行重选成功！花费 {ELEMENT_REROLL_COST} 钻\n"
                f"⚪→ {element_label(target)} 属性"
            )}}]
