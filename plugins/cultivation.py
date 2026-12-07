# -*- coding: utf-8 -*-
"""修仙系统（钻石消耗大头）

- 凡体 → 炼气一层：10 级 + 开脉丹（特惠商店 2 钻）
- 破境消耗：灵气（每日/每周任务）+ 灵石（打 BOSS）；丹药只在大境界突破时需要
- 筑基前必成；金丹起成功率 90%，每境 -3%，最低 50%
- 失败随机损失当前 30%~80% 灵气，灵石和丹药保留
- 属性加成随境界递增，已并入 equip_stats
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
import time as _time
from plugins.cultivation_data import (
    CULTIVATION_LEVEL_MIN, realm_name, qi_need,
    pill_need, stone_need, small_stone_need, success_rate, realm_gain_stats,
    realm_multiplier,
    STONE_SYNTH, STONE_SYNTH_RATIO,
    MAJOR_REALM_THRESHOLDS, safe_break_cost,
    MAJOR_CHOICES_SAFE, trib_bonus_stats,
    roll_major_choices,
    stage_of, is_stage_realm, realm_label, stage_stats, stage_gain_stats,
    SMALL_QI_RATE, STAGE_NAMES,
    PILL_SUB, PILL_RATE_BONUS, PILL_PRICE,
)
from plugins.weapon import power, level_of

_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t


def _fmt_req(user, r):
    """组装下一次破境的需求行（与小境界/大境界的真实消耗保持一致）"""
    lines = []
    stage = stage_of(user)
    is_major = (is_stage_realm(r) and stage >= 2) or \
               (not is_stage_realm(r) and r in MAJOR_REALM_THRESHOLDS)
    need_qi = qi_need(r)
    if not is_major:
        need_qi = int(need_qi * SMALL_QI_RATE)
    have_qi = int(user.get("灵气", 0))
    mark = "✅" if have_qi >= need_qi else "❎"
    lines.append(f"{mark} 灵气 {have_qi}/{need_qi}")

    stone, cnt = stone_need(r)
    if not is_major:
        stone, cnt = small_stone_need(r, stage)   # 小境界也收灵石（按小境界档位打折）
    if stone:
        have_st = int(user.get(stone, 0))
        mark = "✅" if have_st >= cnt else "❎"
        lines.append(f"{mark} {stone} {have_st}/{cnt}")

    if not is_major:
        if is_stage_realm(r):
            pill, price = pill_need(r - 1)   # 小境界吃本大境界的丹
        elif r == 0:
            pill, price = pill_need(0)        # 凡体→炼气一层仍要开脉丹
        else:
            pill, price = None, 0
    else:
        pill, price = pill_need(r)
    if pill:
        have_pill = int(user.get(pill, 0))
        mark = "✅" if have_pill >= 1 else "❎"
        extra = ""
        if not is_major and have_pill < 1 and int(user.get(PILL_SUB, 0)) >= 1:
            extra = f"（可用 {PILL_SUB} 顶替）"
        lines.append(f"{mark} {pill} {have_pill}/1{extra}")
    else:
        lines.append("♻️ 炼气境内无需丹药，堆灵气与灵石即可")

    if r == 0:
        lv = level_of(user)
        mark = "✅" if lv >= CULTIVATION_LEVEL_MIN else "❎"
        lines.append(f"{mark} 等级 {lv}/{CULTIVATION_LEVEL_MIN}")
    return lines


@zc_command("修仙", "境界", "我的境界", "修仙之路")
async def cultivation_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    save_data(user_data)

    r = int(user.get("境界", 0))
    stage = stage_of(user)
    st = stage_stats(r, stage)
    rmul = realm_multiplier(r)
    nxt = realm_label(r + 1, 0) if is_stage_realm(r + 1) else realm_name(r + 1)
    if is_stage_realm(r) and stage < 2:
        nxt = realm_label(r, stage + 1)
    rate = success_rate(r)

    lines = [
        qq_t("修仙之路"),
        "",
        f"♡ 昵称：{ctx.nickname}",
        f"☯️ 境界：{realm_label(r, stage)}",
        f"🌫️ 灵气：{int(user.get('灵气', 0))}",
        f"🪨 灵石：下品×{int(user.get('下品灵石', 0))}"
        f"　中品×{int(user.get('中品灵石', 0))}"
        f"　上品×{int(user.get('上品灵石', 0))}",
        f"📈 境界加成：攻+{st['攻击']} 防+{st['防御']}"
        f" 血+{st['生命']} 暴击+{st['暴击']}% 暴伤+{st['暴伤']}%"
        + (f"\n🗡️ 境界穿透：{st['穿透']}（无视 BOSS 防御的真伤）"
           if st.get("穿透") else ""),
        f"🔜 下一境界：{nxt}（成功率 {rate}%）",
    ]
    lines += _fmt_req(user, r)
    lines += [
        "",
        qq_f(),
        "💡 发【破境】尝试突破",
        "💡 灵气来自每日/每周任务，灵石开宝箱/打BOSS获得",
        "🔮 器灵觉醒：【蕴养 武器】需仙品+20 装备"
        "（金丹解锁，属性×1.5 且强化无上限，同时只能有一个）",
        "🔮 取消蕴养：【取消蕴养】移除当前器灵（强化退回 +20）",
        "💡 【灵石】:关于灵石",
    ]
    return [{"type": "text", "data": {"text": "\n".join(lines)}}]


@zc_command("破境", "渡劫", "突破境界")
async def breakthrough_realm(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_daily_reset(user)

    r = int(user.get("境界", 0))
    next_r = r + 1

    if r == 0:
        if level_of(user) < CULTIVATION_LEVEL_MIN:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n凡人修仙需先打好基础：达到 {CULTIVATION_LEVEL_MIN} 级后，"
                        f"服用【开脉丹】方可踏入炼气一层\n"
                        f"（发【购买 开脉丹】即可，2钻石/颗，常驻有售）")}}]

    need_qi = qi_need(r)
    have_qi = int(user.get("灵气", 0))
    stone, cnt = stone_need(r)
    pill, price = pill_need(r)

    # —— 小境界（筑基起的 前/中/后期，或炼气二~九层）——
    stage = stage_of(user)
    is_major = (is_stage_realm(r) and stage >= 2) or \
               (not is_stage_realm(r) and r in MAJOR_REALM_THRESHOLDS)
    if not is_major:
        need_qi = int(need_qi * SMALL_QI_RATE)
        stone, cnt = small_stone_need(r, stage)   # 小境界也收灵石，按档位打折
        if is_stage_realm(r):
            # 筑基起小境界吃「本大境界」的丹药（筑基=筑基丹、金丹=结金丹…）
            pill, price = pill_need(r - 1)
            next_r = r
        elif r == 0:
            # 凡体→炼气一层：消耗开脉丹
            pill, price = pill_need(0)
        else:
            pill, price = None, 0

    lacks = []
    if have_qi < need_qi:
        lacks.append(f"灵气 {have_qi}/{need_qi}")
    if stone and int(user.get(stone, 0)) < cnt:
        lacks.append(f"{stone} {int(user.get(stone, 0))}/{cnt}")
    if pill and int(user.get(pill, 0)) < 1:
        # 固元丹可顶替任意小境界主丹（自动消耗，不占手动操作）
        if not is_major and int(user.get(PILL_SUB, 0)) >= 1:
            pill, price = PILL_SUB, PILL_PRICE[PILL_SUB]
        else:
            lacks.append(f"{pill}（特惠商店 {price} 钻）")
    if lacks:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n❌ 破境条件不足：\n  " + "\n  ".join(lacks) +
                    f"\n💡 发【修仙】查看详情")}}]

    # —— 大境界突破 → 弹三选一 + 渡劫双路线（交互状态机）——
    if is_major:
        cost = safe_break_cost(r)
        # 把 pending 数据挂到 bot.pending_choices
        import bot as _bot
        choice_key = f"{group_key}-{user_key}"
        _bot.pending_choices[choice_key] = {
            "step": 0,
            "group_key": group_key,
            "user_key": user_key,
            "realm": r,
            "next_realm": next_r,
            "need_qi": need_qi,
            "stone_need": (stone, cnt),
            "pill_need": (pill, price),
            "safe_cost": cost,
            "拒绝提示": f"💡 请先完成破境选择：【1】稳扎稳打 / 【2】逆天雷劫",
            "created": _time.time(),
        }
        cost_text = "、".join(f"{n}×{c}" for n, c in cost) if cost else "无"
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n☯️ 即将突破【{realm_name(next_r)}】！"
                    f"这是一次大境界突破，请选择：\n\n"
                    f"【1】稳扎稳打——消耗 {cost_text}，100% 成功\n"
                    f"【2】逆天雷劫——按正常成功率结算，成功后属性加成更丰厚"
                    f"\n💡 回复 1 或 2")}}]

    # —— 小境界 → 走原来的简单流程（不交互）——
    return await _simple_breakthrough(ctx, user, r, next_r, need_qi, stone, cnt, pill, price)


async def _simple_breakthrough(ctx, user, r, next_r, need_qi, stone, cnt, pill, price):
    """小境界破境：单次指令直接结算，不交互（不出图）"""
    user_key = str(ctx.user_id)
    before_stage = stage_of(user)
    have_qi = int(user.get("灵气", 0))
    # 扣消耗：成功全扣，失败扣 30~80%
    rate = success_rate(r)
    # 凝气丹：仅在成功率为 100% 以下时自动吃一颗，本次 +15%（失败也照扣）
    had_qi_pill = rate < 100 and int(user.get("凝气丹", 0) or 0) > 0
    if had_qi_pill:
        user["凝气丹"] = int(user.get("凝气丹", 0)) - 1
        rate = min(100, rate + PILL_RATE_BONUS)
    if random.randint(1, 100) <= rate:
        user["灵气"] = have_qi - need_qi
        if stone:
            user[stone] = int(user.get(stone, 0)) - cnt
        if pill:
            user[pill] = int(user.get(pill, 0)) - 1
        user["境界"] = next_r
        if is_stage_realm(r):
            user["境界小阶"] = min(2, before_stage + 1)
        else:
            user["境界小阶"] = 0
        save_data(user_data)
        st = stage_gain_stats(r, before_stage, next_r, 0 if is_stage_realm(r) else 0) \
            if is_stage_realm(r) else realm_gain_stats(r, next_r)
        new_label = realm_label(next_r, int(user.get("境界小阶", 0) or 0))
        text_seg = {"type": "text", "data": {"text": (
            f"\n☯️ 破境成功！恭喜踏入【{new_label}】\n"
            f"消耗：灵气 {need_qi}"
            + (f"　{stone}×{cnt}" if stone else "")
            + (f"　{pill}×1" if pill else "　（炼气境内无需丹药）"))}}
        if r != 0:
            # 小境界只发文字
            return [{"type": "at", "data": {"qq": user_key}}, text_seg]
        realm_card_seg = {"type": "image", "data": {"realm_card": {
            "昵称": user.get("昵称") or user_key,
            "旧境界": realm_name(r),
            "新境界": new_label,
            "属性": [("攻击", f"+{st['攻击']}"), ("防御", f"+{st['防御']}"),
                     ("生命", f"+{st['生命']}"), ("暴击", f"+{st['暴击']}%")],
            "战力": f"{power(user):,}",
            "台词": "山高自有客行路，水深自有渡船人。",
            "日期": today_str(),
        }}}
        return [{"type": "at", "data": {"qq": user_key}}, text_seg, realm_card_seg]

    # 失败：随机损失 30%~80% 灵气，灵石和丹药保留
    loss_rate = random.randint(30, 80)
    loss = int(have_qi * loss_rate / 100)
    # 护脉丹：自动吃一颗，本次灵气不清空
    guard_note = ""
    if int(user.get("护脉丹", 0) or 0) > 0:
        user["护脉丹"] = int(user.get("护脉丹", 0)) - 1
        loss = 0
        guard_note = "\n🛡️ 护脉丹自动生效（灵气分毫未损）"
    user["灵气"] = have_qi - loss
    save_data(user_data)
    fail_tip = ""
    if had_qi_pill:
        fail_tip = f"\n（凝气丹已消耗，本次成功率 {rate}%）"
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n💥 破境失败（成功率 {rate}%）\n"
                + (f"灵气 {user['灵气']}（未损）" if loss == 0
                   else f"灵气溃散 {loss}（{loss_rate}%），剩余 {user['灵气']}")
                + guard_note + fail_tip + "\n"
                + (f"{pill} 与灵石尚在，可再次尝试" if pill
                   else "灵石尚在，可再次尝试"))}}]


async def handle_pending_choice(ctx, pending, clean_text):
    """处理修仙破境等多轮交互的后续回复

    pending 数据结构见 breakthrough_realm 里挂的内容。
    返回：reply 列表 / SILENCE / None（None 表示不是选项回复，让 bot.py 拒绝或继续分发）
    """
    import bot as _bot
    choice_key = f"{str(ctx.group_id)}-{str(ctx.user_id)}"
    step = int(pending.get("step", 0))
    r = int(pending["realm"])
    next_r = int(pending["next_realm"])
    user_key = str(ctx.user_id)
    group_key = str(ctx.group_id)

    # 读最新 user 数据（怕中途数据变了）
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    # === step 0：选路线（稳扎稳打 / 逆天雷劫） ===
    if step == 0:
        text = clean_text.strip()
        if text in ("1", "稳扎稳打", "稳妥", "稳"):
            # 稳扎稳打 → 检查灵石够不够
            cost = pending["safe_cost"]
            lacks = []
            for st_name, st_cnt in cost:
                if int(user.get(st_name, 0)) < st_cnt:
                    lacks.append(f"{st_name} {int(user.get(st_name, 0))}/{st_cnt}")
            if lacks:
                # 灵石不够 → 强制雷劫
                pending["step"] = 1
                pending["is_safe"] = False
                pending["拒绝提示"] = "💡 正在渡劫，请不要发其他指令"
                return _do_tribulation(user, pending, r, next_r, user_key, auto_fallback_to_trib=True)

            # 灵石够 → 扣 + 100% 成功
            for st_name, st_cnt in cost:
                user[st_name] = int(user.get(st_name, 0)) - st_cnt
            pending["is_safe"] = True
            pending["step"] = 1
            return _do_safe_break(user, pending, r, next_r, user_key, cost)

        elif text in ("2", "逆天雷劫", "雷劫", "渡劫", "逆天"):
            pending["is_safe"] = False
            pending["step"] = 1
            return _do_tribulation(user, pending, r, next_r, user_key)

        # 不是有效选项
        return None

    # === step 1：破境结算完了，等三选一 ===
    if step == 1:
        text = clean_text.strip()
        if text not in ("1", "2", "3"):
            return None
        idx = int(text) - 1
        choices = pending.get("choices", MAJOR_CHOICES_SAFE)
        if idx < 0 or idx >= len(choices):
            return None
        title, desc, buff = choices[idx]
        # 写入 user["修仙属性"]（叠加已有值）
        attrs = user.get("修仙属性", {})
        if not isinstance(attrs, dict):
            attrs = {}
        for k, v in buff.items():
            if k == "天赋点":
                attrs[k] = int(attrs.get(k, 0) or 0) + int(v)
            else:
                attrs[k] = round(float(attrs.get(k, 0.0) or 0.0) + float(v), 3)
        user["修仙属性"] = attrs
        save_data(user_data)
        # 清 pending
        pending["清除"] = True
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n🎯 你选择了【{title}】\n"
                    f"📜 {desc}\n"
                    f"💡 属性已生效，当前战力：{power(user):,}")}}]

    return None


def _break_lacks(user, need_qi, stone, cnt, pill):
    """破境前的现值校验：挂起期间花掉资源的话这里能拦住"""
    if int(user.get("灵气", 0)) < int(need_qi):
        return f"灵气不足（需要 {need_qi}，当前 {int(user.get('灵气', 0))}）"
    if stone and int(user.get(stone, 0)) < int(cnt):
        return f"{stone}不足（需要 {cnt}，当前 {int(user.get(stone, 0))}）"
    if pill and int(user.get(pill, 0)) < 1:
        return f"{pill}不足（需要 1，当前 {int(user.get(pill, 0))}）"
    return ""


def _cancel_break(user_key, pending, why):
    pending["清除"] = True
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n⚠️ {why}，本次破境已取消\n"
                "💡 攒够资源后重新发【突破境界】即可")}}]


def _do_safe_break(user, pending, r, next_r, user_key, cost):
    """稳扎稳打：扣消耗 + 100% 成功 + 弹三选一（稳扎版）"""
    need_qi = int(pending["need_qi"])
    have_qi = int(user.get("灵气", 0))
    stone, cnt = pending["stone_need"]
    pill, _price = pending["pill_need"]
    lacks = _break_lacks(user, need_qi, stone, cnt, pill)
    if lacks:
        # 稳扎稳打的灵石在选路线时已扣过，取消破境必须退还，不能白吞
        for st_name, st_cnt in cost:
            user[st_name] = int(user.get(st_name, 0)) + int(st_cnt)
        return _cancel_break(user_key, pending, lacks)

    user["灵气"] = have_qi - need_qi
    if stone:
        user[stone] = int(user.get(stone, 0)) - cnt
    if pill:
        user[pill] = int(user.get(pill, 0)) - 1
    user["境界"] = next_r
    user["境界小阶"] = 0
    save_data(user_data)

    choices = roll_major_choices(True)
    pending["step"] = 1
    pending["choices"] = choices
    pending["拒绝提示"] = ("💡 请从三选一中挑一个（回复数字）：\n"
                           f"【1】{choices[0][0]}：{choices[0][1]}\n"
                           f"【2】{choices[1][0]}：{choices[1][1]}\n"
                           f"【3】{choices[2][0]}：{choices[2][1]}")

    cost_text = "、".join(f"{n}×{c}" for n, c in cost)
    st = (stage_gain_stats(r, 2, next_r, 0) if is_stage_realm(r)
          else realm_gain_stats(r, next_r))
    realm_card_seg = {"type": "image", "data": {"realm_card": {
        "昵称": user.get("昵称") or user_key,
        "旧境界": realm_label(r, 2) if is_stage_realm(r) else realm_name(r),
        "新境界": realm_label(next_r, 0) if is_stage_realm(next_r) else realm_name(next_r),
        "属性": [("攻击", f"+{st['攻击']}"), ("防御", f"+{st['防御']}"),
                 ("生命", f"+{st['生命']}"), ("暴击", f"+{st['暴击']}%")],
        "战力": f"{power(user):,}",
        "台词": "稳扎稳打，步步为营。",
        "日期": today_str(),
    }}}
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n☯️ 稳扎稳打！成功踏入【{realm_name(next_r)}】\n"
                f"消耗：灵气 {need_qi}"
                + (f"　{stone}×{cnt}" if stone else "")
                + (f"　{pill}×1" if pill else "")
                + f"　稳扎银钱：{cost_text}\n\n"
                f"🎯 大境界选择其一（永久生效）：\n"
                f"【1】{choices[0][0]}：{choices[0][1]}\n"
                f"【2】{choices[1][0]}：{choices[1][1]}\n"
                f"【3】{choices[2][0]}：{choices[2][1]}\n"
                f"💡 回复 1 / 2 / 3")}},
            realm_card_seg]


def _do_tribulation(user, pending, r, next_r, user_key, auto_fallback_to_trib=False):
    """逆天雷劫：随机结算 + 成功额外永久属性 + 弹三选一（雷劫版）"""
    import bot as _bot
    need_qi = int(pending["need_qi"])
    have_qi = int(user.get("灵气", 0))
    stone, cnt = pending["stone_need"]
    pill, _price = pending["pill_need"]
    rate = success_rate(r)

    lacks = _break_lacks(user, need_qi, stone, cnt, pill)
    if lacks:
        return _cancel_break(user_key, pending, lacks)

    # 凝气丹：雷劫同样自动吃一颗（成功率 <100% 时）
    trib_pill = rate < 100 and int(user.get("凝气丹", 0) or 0) > 0
    if trib_pill:
        user["凝气丹"] = int(user.get("凝气丹", 0)) - 1
        rate = min(100, rate + PILL_RATE_BONUS)

    is_success = random.randint(1, 100) <= rate

    if is_success:
        # 成功：扣消耗 + 境界+1 + 雷劫额外永久属性
        user["灵气"] = have_qi - need_qi
        if stone:
            user[stone] = int(user.get(stone, 0)) - cnt
        if pill:
            user[pill] = int(user.get(pill, 0)) - 1
        user["境界"] = next_r
        user["境界小阶"] = 0
        # 雷劫额外永久属性
        bonus = trib_bonus_stats(next_r)
        attrs = user.get("修仙属性", {})
        if not isinstance(attrs, dict):
            attrs = {}
        for k in ("攻加成", "防加成", "血加成"):
            attrs[k] = int(attrs.get(k, 0) or 0) + int(bonus.get(k, 0))
        user["修仙属性"] = attrs
        save_data(user_data)

        choices = roll_major_choices(False)
        pending["step"] = 1
        pending["choices"] = choices
        pending["拒绝提示"] = ("💡 请从三选一中挑一个（回复数字）：\n"
                               f"【1】{choices[0][0]}：{choices[0][1]}\n"
                               f"【2】{choices[1][0]}：{choices[1][1]}\n"
                               f"【3】{choices[2][0]}：{choices[2][1]}")

        bonus_text = f"永久 +攻{bonus['攻加成']} +防{bonus['防加成']} +血{bonus['血加成']}"
        st = (stage_gain_stats(r, 2, next_r, 0) if is_stage_realm(r)
              else realm_gain_stats(r, next_r))
        realm_card_seg = {"type": "image", "data": {"realm_card": {
            "昵称": user.get("昵称") or user_key,
            "旧境界": realm_label(r, 2) if is_stage_realm(r) else realm_name(r),
            "新境界": realm_label(next_r, 0) if is_stage_realm(next_r) else realm_name(next_r),
            "属性": [("攻击", f"+{st['攻击']}"), ("防御", f"+{st['防御']}"),
                     ("生命", f"+{st['生命']}"), ("暴击", f"+{st['暴击']}%")],
            "战力": f"{power(user):,}",
            "台词": "天劫淬体，逆命而行。",
            "日期": today_str(),
        }}}
        trib_line = f"\n⚡ 逆天雷劫成功！{bonus_text}"
        if auto_fallback_to_trib:
            trib_line += "\n（稳扎稳打灵石不足，自动走上了这条荆棘之路）"
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    trib_line
                    + f"\n☯️ 踏入【{realm_name(next_r)}】！\n"
                    f"消耗：灵气 {need_qi}"
                    + (f"　{stone}×{cnt}" if stone else "")
                    + (f"　{pill}×1" if pill else "")
                    + f"\n\n🎯 大境界选择其一（永久生效）：\n"
                    f"【1】{choices[0][0]}：{choices[0][1]}\n"
                    f"【2】{choices[1][0]}：{choices[1][1]}\n"
                    f"【3】{choices[2][0]}：{choices[2][1]}\n"
                    f"💡 回复 1 / 2 / 3")}},
                realm_card_seg]

    # 失败：30-80% 灵气损失（和原来一致）
    loss_rate = random.randint(30, 80)
    loss = int(have_qi * loss_rate / 100)
    user["灵气"] = have_qi - loss
    save_data(user_data)
    # 清 pending
    pending["清除"] = True
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n💥 逆天雷劫失败（成功率 {rate}%）\n"
                f"⚡ 天劫之下，灵气溃散 {loss}（{loss_rate}%），剩余 {user['灵气']}\n"
                + (f"{pill} 与灵石尚在，可再次尝试" if pill
                   else "灵石尚在，可再次尝试"))}}]


@zc_command("修仙榜", "境界榜")
async def rank_cultivation(ctx):
    """按境界降序、灵气降序排前 10，只统计真正入道的人"""
    from plugins.economy import _rank_name
    group_key = str(ctx.group_id)
    users = user_data.get(group_key, {})
    if not isinstance(users, dict) or not users:
        return "本群暂无数据"

    rows = []
    for qq, d in users.items():
        if not isinstance(d, dict):
            continue
        realm = int(d.get("境界", 0))
        qi = int(d.get("灵气", 0))
        if realm <= 0 and qi <= 0:
            continue
        rows.append((realm, qi, _rank_name(group_key, qq, d), qq))
    if not rows:
        return "本群还没有人踏上修仙之路哦～\n💡 发【修仙】查看入门条件"

    rows.sort(key=lambda x: (-x[0], -x[1]))
    return rank_card(
        "修仙之榜",
        [(nick, f"{realm_name(realm)}") for realm, qi, nick, qq in rows],
        subtitle=f"共 {len(rows)} 人踏上修仙之路",
        style="dark",
    )


@zc_command("灵石", "我的灵石")
async def stone_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    return [{"type": "text", "data": {"text": (
        f"🪨 {ctx.nickname} 的灵石\n"
        f"下品灵石 ×{int(user.get('下品灵石', 0))}（炼气期破境用）\n"
        f"中品灵石 ×{int(user.get('中品灵石', 0))}（筑基/金丹破境用）\n"
        f"上品灵石 ×{int(user.get('上品灵石', 0))}（元婴及以上用）\n"
        "💡 获取：开宝箱（35%下品/15%中品/0.5%上品）、BOSS击杀排名\n"
        "💡 合成：100下品→1中品，100中品→1上品\n"
        "　 发【合成灵石 中品】/【合成灵石 上品 全部】\n"
        "💡 灵石是资源不是货币，可【送@某人 数量 下品灵石】")}}]


@zz_command(r"^(?:合成灵石|灵石合成)\s*(中品|上品)(?:灵石)?(?:\s*(\d+|全部))?$")
async def synth_stone(ctx):
    """100 下品→1 中品；100 中品→1 上品；支持「全部」"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    target = f"{ctx.match.group(1)}灵石"
    source = STONE_SYNTH[target]
    have = int(user.get(source, 0))
    raw = ctx.match.group(2)
    if raw == "全部":
        count = have // STONE_SYNTH_RATIO
        if count <= 0:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n🪨 {source}不足：{have}/{STONE_SYNTH_RATIO}\n"
                        f"合成 1 {target} 需要 {STONE_SYNTH_RATIO} {source}")}}]
    else:
        raw_count = int(raw or 1)
        if raw_count <= 0:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        "\n🪨 数量要大于 0\n💡 发【合成灵石 中品 全部】可以一次合完")}}]
        count = raw_count
    cost = STONE_SYNTH_RATIO * count

    have = int(user.get(source, 0))
    if have < cost:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n🪨 {source}不足：{have}/{cost}\n"
                    f"合成 1 {target} 需要 {STONE_SYNTH_RATIO} {source}\n"
                    f"💡 下品灵石可开宝箱或打BOSS获得")}}]

    user[source] = have - cost
    user[target] = int(user.get(target, 0)) + count
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✨ 合成成功！{source}×{cost} → {target}×{count}\n"
                f"🪨 剩余：{source}×{user[source]}　{target}×{user[target]}")}}]
