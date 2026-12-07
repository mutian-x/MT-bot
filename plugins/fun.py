# -*- coding: utf-8 -*-
"""趣味玩法：偷取 / 群红包 / 悬赏通缉 / 赌石 / 保险柜 / 黑市

偷取：
- @目标 或填 QQ 号；自己 ≥10 级，目标 ≥10 级且铜币 ≥1000 才可下手
- 成功偷走目标 5%~15% 铜币（单次封顶 2000），同一目标 24 小时最多得手一次
- 失败赔等额铜币：一半给目标作补偿，一半进奖池
- 每天 3 次，8 秒冷却；贷款未还清不能偷

红包：
- 塞红包 1000铜币 5：铜币 100 起 / 金币 1 起，金额无上限，份数 2~20
- 总额不能少于份数（每份至少 1）；自己塞的包自己也能抢
- 手气红包按二倍均值法拆分，抢到金额的 3% 进奖池
- 每人每包只能抢一次；24 小时没抢完自动退回
"""
import math
import re
import tempfile
import urllib.request
import wave
from array import array

import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
from plugins.games import _add_jackpot, _get_luck
from plugins.weapon import level_of, add_equipment
from plugins.equip_data import EQUIPMENT, QUALITY_TAG, normalize_quality, roll_quality

_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t

from plugins.fun_data import *  # noqa: F401,F403  参数与话术已拆分到 fun_data

def _reply(user_key, text):
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n" + text}}]


def _has_month_card(user):
    from plugins.vip import month_card_active
    return month_card_active(user)


def _steal_daily(user):
    """月卡用户每天偷取 5 次（普通 3 次）"""
    return STEAL_DAILY + (2 if _has_month_card(user) else 0)


def _ensure_steal_daily(user):
    today = today_str()
    if user.get("偷取日期") != today:
        user["偷取日期"] = today
        user["今日偷取"] = 0


# ============ 趣味玩法面板 ============
@zc_command("趣味玩法", "趣味系统", "趣味中心")
async def fun_panel(ctx):
    return (
        qq_t("趣味玩法") + "\n\n"
        "🕶️ 偷@某人 / 偷 QQ号 —— 偷走对方 5%~15% 铜币\n"
        "🧧 塞红包 <金额> <份数> ｜ 抢红包（自己的也能抢） ｜ 红包\n"
        "🎯 通缉@某人 <赏金> —— 24 小时内他被偷，赏金归你\n"
        "💎 赌石 [颗数] —— 50 金币一颗，最多 10 颗\n"
        "🏷️ 黑市 ｜ 黑市出价 <金额> —— 今日玄品竞拍\n"
        "🏦 存保险柜 <金额> ｜ 取保险柜 —— 冻结 24 小时，偷不到\n"
        "📱 二维码 <内容> —— 生成二维码图片\n"
        "\n" + qq_f()
    )


# ============ 偷取 ============
@zz_command(r"^(?:偷取|偷)(?:\s*(\d+))?$")
async def steal(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    target = get_at_qq(ctx) or (ctx.match.group(1) if ctx.match else None)

    if not target:
        return _reply(user_key, "想偷谁？发【偷@某人】或【偷 QQ号】")
    target = str(target)
    if not target.isdigit():
        return _reply(user_key, "目标 QQ 号不对")
    if target == user_key:
        return _reply(user_key, "不能偷自己……")

    init_user(group_key, user_key)
    me = user_data[group_key][user_key]
    ensure_daily_reset(me)
    _ensure_steal_daily(me)

    victim = user_data[group_key].get(target)
    if not isinstance(victim, dict) or not victim:
        return _reply(user_key, f"{target} 在本群还没有任何记录")
    nick = victim.get("昵称") or target

    from plugins.bank import loan_active
    if loan_active(me):
        return _reply(user_key, "贷款未还清前不能干这行，先发【还债】结清")

    my_lv = level_of(me)
    if my_lv < STEAL_MIN_LEVEL:
        return _reply(user_key, f"偷东西也得有点身手：需 {STEAL_MIN_LEVEL} 级（你 {my_lv} 级）")

    used = int(me.get("今日偷取", 0) or 0)

    remain_cd = game_cooldown_left(me, "偷取")
    if remain_cd > 0:
        return _reply(user_key, f"手脚还没歇过来，{remain_cd} 秒后再偷")

    v_lv = level_of(victim)
    v_coin = int(victim.get("铜币", 0) or 0)
    if v_lv < STEAL_TARGET_MIN_LEVEL:
        return _reply(user_key, f"{nick} 才 {v_lv} 级，受新手保护，偷不了")
    if v_coin < STEAL_TARGET_COPPER:
        return _reply(user_key, f"{nick} 身上只有 {v_coin} 铜币，油水太少（需 ≥{STEAL_TARGET_COPPER}）")

    last = float(victim.get("上次被偷", 0) or 0)
    gap = _t.time() - last
    # 被通缉的目标不再受 24 小时保护，方便赏金猎人接单
    bounty_active = bool(_bounty_map(group_key).get(target))
    if not bounty_active and gap < STEAL_TARGET_GAP:
        hours = int((STEAL_TARGET_GAP - gap + 3599) // 3600)
        return _reply(user_key, f"{nick} 刚被偷过，24 小时内不会再次得手（约 {hours} 小时后可再试）")

    if used >= _steal_daily(me):
        # 隐藏限制：超过正常次数后仍可出手，但几乎必然失手（不对外说明）
        rate = 1
    else:
        luck = _get_luck(me)
        rate = 45 + int(luck * 0.5)
        diff = v_lv - my_lv
        if diff > 0:
            rate -= (diff // 5) * 10
        rate = max(15, min(80, rate))

    amt = min(STEAL_CAP, max(1, int(v_coin * random.uniform(0.05, 0.15))))

    me["今日偷取"] = used + 1
    mark_game_cooldown(me, "偷取")

    if random.randint(1, 100) <= rate:
        me["铜币"] = int(me.get("铜币", 0) or 0) + amt
        victim["铜币"] = v_coin - amt
        victim["上次被偷"] = _t.time()
        bounty_line = _claim_bounty(group_key, target, me)
        save_data(user_data)
        line = random.choice(STEAL_SUCCESS_LINES).format(nick=nick, amt=amt)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "at", "data": {"qq": target}},
                {"type": "text", "data": {"text": (
                    f"\n🕶️ {line}\n"
                    f"今日已出手 {used + 1} 次" + bounty_line + "\n"
                    f"⚠️ {nick} 24 小时内不会再次失窃")}}]

    penalty = min(amt, int(me.get("铜币", 0) or 0))
    comp = penalty // 2
    me["铜币"] = int(me.get("铜币", 0) or 0) - penalty
    victim["铜币"] = v_coin + comp
    if penalty - comp > 0:
        _add_jackpot(group_key, penalty - comp)
    save_data(user_data)
    line = random.choice(STEAL_FAIL_LINES).format(nick=nick)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "at", "data": {"qq": target}},
            {"type": "text", "data": {"text": (
                f"\n💥 {line}\n"
                + (f"赔了 {penalty} 铜币：{comp} 给 {nick} 作补偿，"
                   f"{penalty - comp} 进奖池\n" if penalty > 0
                   else "你身无分文，赔了个寂寞\n")
                + f"今日已出手 {used + 1} 次")}}]


# ============ 通缉 ============
def _bounty_map(group_key):
    cfg = group_config.setdefault(group_key, {})
    b = cfg.get("通缉")
    if not isinstance(b, dict):
        b = {}
        cfg["通缉"] = b
    return b


def _claim_bounty(group_key, target, user):
    """偷到被通缉者时，把赏金转给小偷；返回附带文案"""
    b = _bounty_map(group_key)
    rec = b.get(str(target))
    if not isinstance(rec, dict):
        return ""
    amt = int(rec.get("金额", 0) or 0)
    b.pop(str(target), None)
    save_group(group_config)
    if amt <= 0:
        return ""
    user["铜币"] = int(user.get("铜币", 0) or 0) + amt
    return f"\n🎯 领到通缉赏金 +{amt} 铜币"


def _expire_bounties(group_key):
    b = _bounty_map(group_key)
    notes = []
    for tgt, rec in list(b.items()):
        if _t.time() - float(rec.get("时间", 0) or 0) < BOUNTY_EXPIRE:
            continue
        amt = int(rec.get("金额", 0) or 0)
        poster = str(rec.get("发布人", ""))
        b.pop(tgt, None)
        if amt > 0 and poster:
            init_user(group_key, poster)
            u = user_data[group_key][poster]
            u["铜币"] = int(u.get("铜币", 0) or 0) + amt
            notes.append(f"⏰ 对 {rec.get('昵称') or tgt} 的通缉无人完成，"
                         f"退回 {amt} 铜币")
    if notes:
        save_group(group_config)
        save_data(user_data)
    return notes


@zz_command(r"^(?:通缉|悬赏)\s*(\d+)?$")
async def post_bounty(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    target = get_at_qq(ctx)
    if not target:
        return _reply(user_key, "想通缉谁？发【通缉@某人 500】\n"
                                f"赏金 {BOUNTY_MIN}~{BOUNTY_MAX} 铜币，24 小时有效")
    target = str(target)
    if target == user_key:
        return _reply(user_key, "通缉自己？这单没人接的……")

    amount = int(ctx.match.group(1) or BOUNTY_DEFAULT)
    if amount < BOUNTY_MIN or amount > BOUNTY_MAX:
        return _reply(user_key, f"赏金范围 {BOUNTY_MIN}~{BOUNTY_MAX} 铜币，你填了 {amount}")

    notes = _expire_bounties(group_key)
    init_user(group_key, user_key)
    me = user_data[group_key][user_key]

    from plugins.bank import loan_active
    if loan_active(me):
        return _reply(user_key, "贷款未还清前不能发通缉，先发【还债】结清")

    victim = user_data[group_key].get(target)
    if not isinstance(victim, dict) or not victim:
        return _reply(user_key, f"{target} 在本群还没有任何记录")
    v_lv = level_of(victim)
    if v_lv < STEAL_TARGET_MIN_LEVEL:
        return _reply(user_key, f"{victim.get('昵称') or target} 才 {v_lv} 级，受新手保护，不能通缉")
    v_coin = int(victim.get("铜币", 0) or 0)
    if v_coin < STEAL_TARGET_COPPER:
        return _reply(user_key, f"{victim.get('昵称') or target} 身上只有 {v_coin} 铜币，"
                                f"偷不了（需 ≥{STEAL_TARGET_COPPER}），这单没人能接")

    b = _bounty_map(group_key)
    rec = b.get(target)
    if isinstance(rec, dict) and str(rec.get("发布人")) != user_key:
        return _reply(user_key, "已经有人在通缉他了，等这单结束再来")

    total = (int(rec.get("金额", 0) or 0) if isinstance(rec, dict) else 0) + amount
    if total > BOUNTY_MAX:
        return _reply(user_key, f"该目标的通缉赏金最多 {BOUNTY_MAX} 铜币（当前 {total - amount}）")

    if int(me.get("铜币", 0) or 0) < amount:
        return _reply(user_key, f"铜币不足：需要 {amount}，你有 {int(me.get('铜币', 0) or 0)}")

    me["铜币"] = int(me.get("铜币", 0) or 0) - amount
    b[target] = {
        "金额": total,
        "发布人": user_key,
        "发布人昵称": ctx.nickname or user_key,
        "昵称": victim.get("昵称") or target,
        "时间": _t.time(),
    }
    save_data(user_data)
    save_group(group_config)

    lines = []
    if notes:
        lines += notes + [""]
    lines.append(f"🎯 已通缉 {victim.get('昵称') or target}，赏金 {total} 铜币")
    lines.append("24 小时内谁成功偷到他，就能领走全部赏金")
    lines.append(f"当前铜币：{me['铜币']}")
    return _reply(user_key, "\n".join(lines))


# ============ 红包 ============
def _packet_list(group_key):
    cfg = group_config.setdefault(group_key, {})
    lst = cfg.get("红包")
    if not isinstance(lst, list):
        lst = []
        cfg["红包"] = lst
    return lst


def _expire_packets(group_key):
    """超时未抢完的红包退回发起人，返回提示行"""
    lst = _packet_list(group_key)
    keep, notes = [], []
    changed = False
    for p in lst:
        left_parts = int(p.get("剩余份数", 0) or 0)
        if left_parts <= 0:
            # 已抢完，直接清理，避免红包记录越积越多
            changed = True
            continue
        if _t.time() - float(p.get("发出时间", 0) or 0) >= RED_EXPIRE:
            left = int(p.get("剩余", 0) or 0)
            if left > 0:
                sender = str(p.get("发起人", ""))
                cur = p.get("货币", "铜币")
                init_user(group_key, sender)
                u = user_data[group_key][sender]
                u[cur] = int(u.get(cur, 0) or 0) + left
                notes.append(f"⏰ {p.get('昵称') or sender} 的红包超时，"
                             f"退回 {left} {cur}")
            changed = True
            continue
        keep.append(p)
    lst[:] = keep
    if changed:
        save_group(group_config)
        save_data(user_data)
    return notes


def _packet_line(p):
    return (f"🎁 #{p.get('id')} {p.get('昵称') or p.get('发起人')}"
            f"　{p.get('剩余')} {p.get('货币')} / 剩 {p.get('剩余份数')}/{p.get('份数')} 份")


async def flush_expired_packets():
    """整点由 chime 调用：跨群检测超时红包，退回并发群提醒（关机群仍退款但不发消息）"""
    if bot.active_ws is None:
        return
    for gk in list(group_config.keys()):
        try:
            notes = _expire_packets(gk) + _expire_bounties(gk)
            market_note = _settle_black_market(gk)
            if market_note:
                notes.append(market_note)
            if not notes:
                continue
            if not group_online(gk):
                continue  # 数据已在 _expire_packets 内退回，不发群消息
            await send_with_delay(bot.active_ws, {
                "action": "send_group_msg",
                "params": {"group_id": int(gk),
                           "message": "⏰ 超时提醒\n" + "\n".join(notes)}
            })
        except ConnectionClosed:
            return
        except Exception as e:
            logger.warning(f"[红包] 群 {gk} 超时处理异常：{type(e).__name__}: {e}")


@zc_command("红包", "红包列表", "红包面板")
async def red_panel(ctx):
    group_key = str(ctx.group_id)
    notes = _expire_packets(group_key)
    lst = [p for p in _packet_list(group_key) if int(p.get("剩余份数", 0) or 0) > 0]
    lines = ["🧧 【群 红 包】", ""]
    if notes:
        lines += notes + [""]
    if lst:
        lines += [_packet_line(p) for p in lst]
    else:
        lines.append("当前没有进行中的红包")
    lines += [
        "",
        "💡 塞红包 1000铜币 5：塞一个 1000 铜币、5 份的红包",
        "💡 塞红包 100金币 3：金币红包（1 金币起，金额无上限）",
        "💡 抢红包：手气红包，每人每包限抢一次，自己塞的包也能抢",
        "💡 总额无上限，但不能少于份数（每份至少 1）",
        f"💡 抢到金额的 {int(RED_FEE * 100)}% 进奖池；整点检测超时自动退回",
    ]
    return [{"type": "text", "data": {"text": "\n".join(lines)}}]


@zz_command(r"^(?:塞红包|发红包)\s*(\d+)\s*(铜币|金币)(?:\s*(\d+))?$")
async def send_packet(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    amount = int(ctx.match.group(1))
    cur = ctx.match.group(2)
    parts = int(ctx.match.group(3) or RED_DEFAULT_PARTS)

    notes = _expire_packets(group_key)
    init_user(group_key, user_key)
    me = user_data[group_key][user_key]

    lv = level_of(me)
    if lv < RED_MIN_LEVEL:
        return _reply(user_key, f"发红包需要 {RED_MIN_LEVEL} 级（你 {lv} 级）")

    lo = RED_MIN[cur]
    if amount < lo:
        return _reply(user_key, f"{cur}红包总额至少 {lo}，你填了 {amount}")
    if parts < RED_PARTS_MIN or parts > RED_PARTS_MAX:
        return _reply(user_key, f"份数 {RED_PARTS_MIN}~{RED_PARTS_MAX} 份，你填了 {parts}")
    if amount < parts:
        return _reply(user_key, f"每份至少 1 {cur}，{amount} {cur} 分不了 {parts} 份")

    from plugins.bank import loan_active
    if loan_active(me):
        return _reply(user_key, "贷款未还清前不能发红包，先发【还债】结清")

    lst = _packet_list(group_key)
    for p in lst:
        if str(p.get("发起人")) == user_key and int(p.get("剩余份数", 0) or 0) > 0:
            return _reply(user_key, (
                f"你上一个红包还剩 {int(p.get('剩余份数', 0))} 份没人抢完，"
                f"抢完才能发下一轮\n💡 发【红包】查看进度"))

    if int(me.get(cur, 0) or 0) < amount:
        return _reply(user_key, f"{cur}不足：需要 {amount}，你有 {int(me.get(cur, 0) or 0)}")

    me[cur] = int(me.get(cur, 0) or 0) - amount
    nid = max([int(p.get("id", 0) or 0) for p in lst] + [0]) + 1
    lst.append({
        "id": nid,
        "发起人": user_key,
        "昵称": ctx.nickname or user_key,
        "货币": cur,
        "总额": amount,
        "剩余": amount,
        "份数": parts,
        "剩余份数": parts,
        "已抢": {},
        "发出时间": _t.time(),
    })
    save_data(user_data)
    save_group(group_config)

    lines = []
    if notes:
        lines += notes + [""]
    lines.append(f"🧧 红包已塞好：{amount} {cur} / {parts} 份")
    lines.append(f"当前{cur}：{me[cur]}")
    lines.append("💡 让大家发【抢红包】；整点检测超时，没抢完自动退回")
    return _reply(user_key, "\n".join(lines))


@zc_command("抢红包")
async def grab_packet(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)

    notes = _expire_packets(group_key)
    init_user(group_key, user_key)
    me = user_data[group_key][user_key]

    lv = level_of(me)
    if lv < RED_MIN_LEVEL:
        return _reply(user_key, f"抢红包需要 {RED_MIN_LEVEL} 级（你 {lv} 级）")

    lst = _packet_list(group_key)
    mine = []
    for p in lst:
        if int(p.get("剩余份数", 0) or 0) <= 0:
            continue
        if user_key in (p.get("已抢") or {}):
            continue
        mine.append(p)
    if not mine:
        return _reply(user_key, (
            "现在没有你能抢的红包\n"
            "（每个包每人只能抢一次，自己塞的包也能抢）"))

    p = mine[-1]
    cur = p.get("货币", "铜币")
    remain = int(p.get("剩余", 0) or 0)
    left = int(p.get("剩余份数", 0) or 0)

    if left <= 1:
        gross = remain
    else:
        cap = min(remain - (left - 1), max(1, int(remain / left * 2)))
        gross = random.randint(1, max(1, cap))

    fee = int(gross * RED_FEE)
    net = gross - fee
    me[cur] = int(me.get(cur, 0) or 0) + net

    p["剩余"] = remain - gross
    p["剩余份数"] = left - 1
    grabbed = p.get("已抢")
    if not isinstance(grabbed, dict):
        grabbed = {}
        p["已抢"] = grabbed
    grabbed[user_key] = gross

    if fee > 0:
        _add_jackpot(group_key, fee)
    save_data(user_data)
    save_group(group_config)

    lines = []
    if notes:
        lines += notes + [""]
    lines.append(f"🧧 抢到 {net} {cur}"
                 + (f"（抽成 {fee} {cur} 进奖池）" if fee else ""))
    if left - 1 > 0:
        lines.append(f"还剩 {left - 1} 份 / {p['剩余']} {cur}")
    else:
        values = {q: int(v) for q, v in grabbed.items()}
        if values:
            best = max(values, key=lambda q: values[q])
            best_nick = user_data.get(group_key, {}).get(best, {}).get("昵称") or best
            lines.append(f"🎉 红包抢完了！手气最佳：{best_nick}（{values[best]} {cur}）")
        else:
            lines.append("🎉 红包抢完了！")
    lines.append(f"当前{cur}：{me[cur]}")
    return _reply(user_key, "\n".join(lines))


# ============ 赌石 ============
@zz_command(r"^(?:赌石|开原石)\s*(\d+)?$")
async def gamble_stone(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    num = max(1, min(int(ctx.match.group(1) or 1), STONE_BATCH_MAX))

    init_user(group_key, user_key)
    me = user_data[group_key][user_key]

    from plugins.bank import loan_active
    if loan_active(me):
        return _reply(user_key, "贷款未还清前不能赌石，先发【还债】结清")

    cost = STONE_COST * num
    gold = int(me.get("金币", 0) or 0)
    if gold < cost:
        return _reply(user_key, f"赌石 {STONE_COST} 金币/颗，{num} 颗需要 {cost} 金币，你有 {gold}")

    me["金币"] = gold - cost
    from plugins.shop import _chest_pick
    lines, c_total, g_total = [], 0, 0
    st = {"下品灵石": 0, "中品灵石": 0, "上品灵石": 0}
    for _ in range(num):
        r = random.random()
        if r < 0.30:
            lines.append("  · 🪨 一刀下去全是裂，空手而归")
        elif r < 0.55:
            c = random.randint(6000, 12000)
            c_total += c
            lines.append(f"  · 💰 切出翡翠边角料，铜币 +{c}")
        elif r < 0.80:
            g = random.randint(30, 100)
            g_total += g
            lines.append(f"  · 💰 出货了，金币 +{g}")
        elif r < 0.92:
            name = _chest_pick(random)
            q = roll_quality(random)
            add_equipment(me, name, q, 1)
            lines.append(f"  · 🗡️ 石皮下开出一件 {name}·{QUALITY_TAG.get(q, q)}"
                         f"（{EQUIPMENT[name][0]}）")
        elif r < 0.98:
            if random.random() < 0.5:
                n = random.randint(10, 40)
                st["下品灵石"] += n
                lines.append(f"  · 🪨 石中藏灵石：下品灵石×{n}")
            else:
                n = random.randint(1, 2)
                st["中品灵石"] += n
                lines.append(f"  · 🪨 石中藏灵石：中品灵石×{n}")
        else:
            name = _chest_pick(random)
            add_equipment(me, name, "玄品", 1)
            st["上品灵石"] += 1
            lines.append(f"  · ✨ 帝王绿！{name}·玄品 + 上品灵石×1")

    me["铜币"] = int(me.get("铜币", 0) or 0) + c_total
    me["金币"] = int(me.get("金币", 0) or 0) + g_total
    for k, v in st.items():
        if v > 0:
            me[k] = int(me.get(k, 0) or 0) + v
    today = today_str()
    if me.get("赌石日期") != today:
        me["赌石日期"] = today
        me["今日赌石"] = 0
    me["今日赌石"] = int(me.get("今日赌石", 0) or 0) + num
    save_data(user_data)

    stone_text = "，".join(f"{k}×{v}" for k, v in st.items() if v > 0)
    return _reply(user_key, (
        f"💎 赌石 ×{num}（-{cost} 金币）\n"
        + "\n".join(lines)
        + (f"\n🪨 灵石收获：{stone_text}" if stone_text else "")
        + f"\n当前金币：{me['金币']}　铜币：{me['铜币']}"
        + "\n💡 开出的装备在【背包】"))


# ============ 保险柜 ============
def _fmt_left(sec):
    sec = max(0, int(sec))
    h, m = sec // 3600, (sec % 3600) // 60
    if h > 0:
        return f"{h}小时{m}分"
    return f"{m}分钟"


def _vault_state(user):
    amt = int(user.get("保险柜金额", 0) or 0)
    ts = float(user.get("保险柜时间", 0) or 0)
    left = VAULT_LOCK - (_t.time() - ts) if amt > 0 else 0
    return amt, left


@zc_command("保险柜", "金库")
async def vault_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    me = user_data[group_key][user_key]
    amt, left = _vault_state(me)

    lines = [qq_t("保险柜"), ""]
    if amt > 0:
        lines.append(f"🔒 已锁定：{amt} 铜币")
        lines.append(f"⏳ {_fmt_left(left)} 后解锁" if left > 0
                     else "✅ 已解锁，发【取保险柜】取出")
    else:
        lines.append("保险柜目前是空的")
    lines += [
        "",
        "📖 怎么用",
        f"  存保险柜 1000：至少 {VAULT_MIN} 铜币，锁 {VAULT_LOCK // 3600} 小时",
        f"  保管费 {VAULT_FEE:.0%}：存 1000 实际扣 1050，柜内仍是 1000",
        "  取保险柜：到期后取回（没到期不能取）",
        "  锁定期内铜币已移出余额，偷取、罚款都碰不到",
        "  贷款未还清不能存",
    ]
    return [{"type": "text", "data": {"text": "\n".join(lines)}}]


@zz_command(r"^(?:存保险柜|保险柜存入|存金库)\s*(\d+)$")
async def vault_deposit(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    amount = int(ctx.match.group(1))
    if amount < VAULT_MIN:
        return _reply(user_key, f"保险柜最少存 {VAULT_MIN} 铜币，你填了 {amount}")

    init_user(group_key, user_key)
    me = user_data[group_key][user_key]

    from plugins.bank import loan_active
    if loan_active(me):
        return _reply(user_key, "贷款未还清前不能存保险柜，先发【还债】结清")

    old, left = _vault_state(me)
    if left > 0:
        return _reply(user_key, f"保险柜还在锁定期，{_fmt_left(left)} 后解锁\n"
                                "到期取出后才能再存")
    fee = int(amount * VAULT_FEE)
    total = amount + fee
    copper = int(me.get("铜币", 0) or 0)
    if copper < total:
        return _reply(user_key, f"铜币不足：存 {amount} 需另付 {VAULT_FEE:.0%} 保管费 "
                                f"{fee}，共 {total}，你有 {copper}")

    me["铜币"] = copper + old - total
    me["保险柜金额"] = amount
    me["保险柜时间"] = _t.time()
    if fee > 0:
        _add_jackpot(group_key, fee)
    save_data(user_data)

    lines = []
    if old > 0:
        lines.append(f"（上一笔 {old} 铜币已到期，自动回到身上）")
    lines.append(f"🏦 已存入 {amount} 铜币，锁定 {VAULT_LOCK // 3600} 小时")
    lines.append(f"保管费 {fee} 铜币已进奖池")
    lines.append(f"当前铜币：{me['铜币']}")
    return _reply(user_key, "\n".join(lines))


@zz_command(r"^(?:取保险柜|保险柜取出|取金库)$")
async def vault_withdraw(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    me = user_data[group_key][user_key]

    amt, left = _vault_state(me)
    if amt <= 0:
        return _reply(user_key, "保险柜是空的，没东西可取")
    if left > 0:
        return _reply(user_key, f"还在锁定期，{_fmt_left(left)} 后才能取")

    me["铜币"] = int(me.get("铜币", 0) or 0) + amt
    me["保险柜金额"] = 0
    me["保险柜时间"] = 0
    save_data(user_data)
    return _reply(user_key, f"🏦 取出 {amt} 铜币\n当前铜币：{me['铜币']}")


# ============ 二维码生成 ============
@zz_command(r"^二维码\s+(.+)$")
async def make_qrcode(ctx):
    """二维码 文本/链接：生成二维码图片并发送"""
    user_key = str(ctx.user_id)
    text = ctx.match.group(1).strip()
    if not text:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n用法：二维码 内容\n例如：二维码 https://github.com"}}]
    if len(text) > 500:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n内容太长（上限 500 字）"}}]
    try:
        from plugins import apis
        path = apis.get_qrcode(text, size=240)
    except Exception:
        path = None
    if not path:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n二维码生成失败，请稍后再试"}}]
    return [
        {"type": "at", "data": {"qq": user_key}},
        {"type": "text", "data": {"text": f"\n📱 二维码已生成（内容：{text[:30]}{'…' if len(text) > 30 else ''}）"}},
        {"type": "image", "data": {"file": "file:///" + path.replace("\\", "/")}},
    ]


# ============ 黑市 ============
def _market_cfg(group_key):
    cfg = group_config.setdefault(group_key, {})
    m = cfg.get("黑市")
    if not isinstance(m, dict):
        m = {}
        cfg["黑市"] = m
    return m


def _market_generate(group_key):
    from plugins.shop import CHEST_RARE
    pool = list(CHEST_RARE)
    for n, row in EQUIPMENT.items():
        if row[6] == "钻石" and 5 <= row[5] <= 40:
            pool.append(n)
    name = random.choice(pool)
    base = max(3000, min(30000, int(EQUIPMENT[name][5] * 1200)))
    now = _t.time()
    m = {
        "日期": today_str(),
        "物品": name,
        "品质": "玄品",
        "底价": base,
        "截止": now + MARKET_EXPIRE,
        "最高价": 0,
        "最高人": "",
        "最高昵称": "",
    }
    group_config.setdefault(group_key, {})["黑市"] = m
    save_group(group_config)
    return m


def _market_today(group_key):
    m = _market_cfg(group_key)
    if m.get("物品") and _t.time() < float(m.get("截止", 0) or 0):
        return m
    return _market_generate(group_key)


def _settle_black_market(group_key):
    """拍卖到期结算；返回播报文案（没有到期则为空串）"""
    cfg = group_config.get(group_key)
    m = cfg.get("黑市") if isinstance(cfg, dict) else None
    if not isinstance(m, dict) or not m.get("物品"):
        return ""
    if _t.time() < float(m.get("截止", 0) or 0):
        return ""
    name = m["物品"]
    winner = str(m.get("最高人") or "")
    if not winner:
        cfg.pop("黑市", None)
        save_group(group_config)
        return "🏷️ 黑市流拍：今日拍品无人出价"
    init_user(group_key, winner)
    win_quality = normalize_quality(m.get("品质") or "玄品")
    add_equipment(user_data[group_key][winner], name, win_quality, 1)
    save_data(user_data)
    cfg.pop("黑市", None)
    save_group(group_config)
    return (f"🏷️ 黑市成交：{m.get('最高昵称') or winner} 以 "
            f"{int(m.get('最高价', 0) or 0)} 铜币拍得 {name}·{win_quality}")


def _market_line(m):
    name = m.get("物品")
    row = EQUIPMENT.get(name)
    stat = ""
    if row:
        parts = []
        if row[1]:
            parts.append(f"攻{row[1]}")
        if row[2]:
            parts.append(f"防{row[2]}")
        if row[3]:
            parts.append(f"暴{row[3]}%")
        if row[4]:
            parts.append(f"血{row[4]}")
        stat = ("｜" + " ".join(parts)) if parts else ""
    top = int(m.get("最高价", 0) or 0)
    if top > 0:
        bid_text = (f"当前最高：{top} 铜币"
                    f"（{m.get('最高昵称') or m.get('最高人')}）")
    else:
        bid_text = f"暂无出价　底价 {m.get('底价')} 铜币"
    left = _fmt_left(float(m.get("截止", 0) or 0) - _t.time())
    return (f"🏷️ {name}·{normalize_quality(m.get('品质') or '玄品')}{stat}\n"
            f"  {bid_text}｜剩 {left}")


@zc_command("黑市", "黑市拍卖", "拍卖行")
async def black_market_panel(ctx):
    group_key = str(ctx.group_id)
    note = _settle_black_market(group_key)
    m = _market_today(group_key)

    lines = ["🏷️ 【黑 市】", ""]
    if note:
        lines += [note, ""]
    lines.append(_market_line(m))
    lines += [
        "",
        "📖 怎么玩",
        "  1. 发【黑市】查看今日拍品、底价和当前最高价",
        f"  2. 发【黑市出价 X】：首次不低于底价，"
        f"之后每次至少比最高价多 {BID_STEP} 铜币",
        "  3. 出价立即扣铜币，被别人反超会自动退还",
        "  4. 24 小时截拍，最高价者得装备（直接进背包）",
        "  5. 无人出价则流拍，拍品消失",
    ]
    return [{"type": "text", "data": {"text": "\n".join(lines)}}]


@zz_command(r"^(?:黑市出价|拍卖出价)\s*(\d+)$")
async def bid_market(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    amount = int(ctx.match.group(1))

    note = _settle_black_market(group_key)
    m = _market_today(group_key)

    init_user(group_key, user_key)
    me = user_data[group_key][user_key]

    from plugins.bank import loan_active
    if loan_active(me):
        return _reply(user_key, "贷款未还清前不能参与黑市，先发【还债】结清")

    top = int(m.get("最高价", 0) or 0)
    lo = int(m.get("底价", 0) or 0) if top <= 0 else top + BID_STEP
    if amount < lo:
        return _reply(user_key, f"最低出价 {lo} 铜币（当前最高 {top}）")
    if str(m.get("最高人") or "") == user_key:
        return _reply(user_key, "你已经是最高出价了，等别人加价吧")
    if int(me.get("铜币", 0) or 0) < amount:
        return _reply(user_key, f"铜币不足：需要 {amount}，你有 {int(me.get('铜币', 0) or 0)}")

    prev = str(m.get("最高人") or "")
    prev_amt = top
    if prev and prev_amt > 0:
        init_user(group_key, prev)
        pu = user_data[group_key][prev]
        pu["铜币"] = int(pu.get("铜币", 0) or 0) + prev_amt

    me["铜币"] = int(me.get("铜币", 0) or 0) - amount
    m["最高价"] = amount
    m["最高人"] = user_key
    m["最高昵称"] = ctx.nickname or user_key
    save_data(user_data)
    save_group(group_config)

    lines = []
    if note:
        lines.append(note)
    if prev and prev_amt > 0:
        lines.append(f"已退还上一位出价者 {prev_amt} 铜币")
    lines.append(f"🏷️ 出价成功：{amount} 铜币")
    lines.append(f"当前最高：{amount}（{m['最高昵称']}）")
    lines.append(f"当前铜币：{me['铜币']}")
    return _reply(user_key, "\n".join(lines))


# ============ 音乐系统 ============
# QQ 语音消息上限 60 秒，留 1 秒余量
_MUSIC_CLIP_MAX = 59
_MUSIC_TMP = os.path.join(tempfile.gettempdir(), "mt_bot_music")
# 收费与冷却：音乐语音 10 铜币、唱歌 5 铜币，每次用完冷却 4~8 秒
_MUSIC_COST = 10
_SING_COST = 5
_MUSIC_CD_MIN, _MUSIC_CD_MAX = 4, 8


def _music_cd_left(user, key):
    """剩余冷却秒数，0 表示可以使用"""
    return max(0, int(user.get("音乐冷却", {}).get(key, 0) - _t.time() + 0.999))


def _music_check(user, key, cost):
    """冷却 + 铜币检查，返回 (是否通过, 提示)"""
    left = _music_cd_left(user, key)
    if left:
        return False, f"⏳ 冷却中，{left} 秒后再试"
    copper = int(user.get("铜币", 0) or 0)
    if copper < cost:
        return False, f"🪙 铜币不足：需要 {cost} 铜币，你有 {copper}"
    return True, ""


def _music_charge(user, key, cost):
    """扣铜币 + 开始冷却，返回扣完剩余"""
    user["铜币"] = int(user.get("铜币", 0) or 0) - cost
    user.setdefault("音乐冷却", {})[key] = _t.time() + random.uniform(
        _MUSIC_CD_MIN, _MUSIC_CD_MAX)
    save_data(user_data)
    return user["铜币"]

# 音阶频率（Hz）
_NOTE_FREQ = {
    "do": 261.63, "re": 293.66, "mi": 329.63, "fa": 349.23,
    "so": 392.00, "la": 440.00, "ti": 493.88, "do_high": 523.25,
}
_NOTE_ALIAS = {"1": "do", "2": "re", "3": "mi", "4": "fa",
               "5": "so", "6": "la", "7": "ti", "高音do": "do_high"}
_NOTE_RE = re.compile(r"^([a-z_]+?)(\d+(?:\.\d+)?)?$")

# 音色：波形类型 + ADSR（a, d, s, r 秒）；合成方式对齐参考实现
_TIMBRES = {
    "钢琴": {"wave": "piano", "adsr": (0.005, 0.4, 0.3, 0.3)},
    "电音": {"wave": "guitar", "adsr": (0.005, 0.3, 0.2, 0.2)},
    "八音盒": {"wave": "musicbox"},
    "电子琴": {"wave": "square", "adsr": (0.01, 0.1, 0.7, 0.1)},
    "笛子": {"wave": "flute", "adsr": (0.1, 0.05, 0.85, 0.2)},
    "鬼叫": {"wave": "whistle", "adsr": (0.08, 0.05, 0.9, 0.15)},
}
_DEFAULT_TIMBRE = "钢琴"
# 旧名字继续可用
_TIMBRE_ALIAS = {"吉他": "电音", "口哨": "鬼叫"}


def _norm_timbre(name):
    """音色别名转正式名；未知音色返回 None"""
    name = _TIMBRE_ALIAS.get(name, name)
    return name if name in _TIMBRES else None

# 预设歌谱：(音名, 拍数)
_SING_PRESETS = {
    "小星星": [("do", 1), ("do", 1), ("so", 1), ("so", 1), ("la", 1), ("la", 1), ("so", 2),
               ("fa", 1), ("fa", 1), ("mi", 1), ("mi", 1), ("re", 1), ("re", 1), ("do", 2),
               ("so", 1), ("so", 1), ("fa", 1), ("fa", 1), ("mi", 1), ("mi", 1), ("re", 2),
               ("so", 1), ("so", 1), ("fa", 1), ("fa", 1), ("mi", 1), ("mi", 1), ("re", 2),
               ("do", 1), ("do", 1), ("so", 1), ("so", 1), ("la", 1), ("la", 1), ("so", 2),
               ("fa", 1), ("fa", 1), ("mi", 1), ("mi", 1), ("re", 1), ("re", 1), ("do", 2)],
    "两只老虎": [("do", 1), ("re", 1), ("mi", 1), ("do", 1),
                 ("do", 1), ("re", 1), ("mi", 1), ("do", 1),
                 ("mi", 1), ("fa", 1), ("so", 2),
                 ("mi", 1), ("fa", 1), ("so", 2),
                 ("so", 0.5), ("la", 0.5), ("so", 0.5), ("fa", 0.5), ("mi", 1), ("do", 1),
                 ("so", 0.5), ("la", 0.5), ("so", 0.5), ("fa", 0.5), ("mi", 1), ("do", 1),
                 ("do", 1), ("so", 1), ("do", 2),
                 ("do", 1), ("so", 1), ("do", 2)],
    "欢乐颂": [("mi", 1), ("mi", 1), ("fa", 1), ("so", 1),
               ("so", 1), ("fa", 1), ("mi", 1), ("re", 1),
               ("do", 1), ("do", 1), ("re", 1), ("mi", 1),
               ("mi", 1.5), ("re", 0.5), ("re", 2),
               ("mi", 1), ("mi", 1), ("fa", 1), ("so", 1),
               ("so", 1), ("fa", 1), ("mi", 1), ("re", 1),
               ("do", 1), ("do", 1), ("re", 1), ("mi", 1),
               ("re", 1.5), ("do", 0.5), ("do", 2)],
    "小蜜蜂": [("so", 1), ("mi", 1), ("mi", 2),
               ("fa", 1), ("re", 1), ("re", 2),
               ("do", 1), ("re", 1), ("mi", 1), ("fa", 1),
               ("so", 1), ("so", 1), ("so", 2),
               ("so", 1), ("mi", 1), ("mi", 1), ("mi", 1),
               ("fa", 1), ("re", 1), ("re", 2),
               ("do", 1), ("mi", 1), ("so", 1), ("so", 1),
               ("mi", 2), ("mi", 2)],
}
_SING_SCORE_MAX = 20
_SING_NOTE_MAX = 64


def _tmp_music_file(suffix):
    os.makedirs(_MUSIC_TMP, exist_ok=True)
    return os.path.join(
        _MUSIC_TMP, f"{int(_t.time() * 1000)}_{random.randint(1000, 9999)}{suffix}")


def _cleanup(*paths):
    for p in paths:
        try:
            if p and os.path.exists(p):
                os.remove(p)
        except Exception:
            pass


# 临时音频保留时间（秒）：每晚 0 点清理，只删 10 分钟前的文件
_MUSIC_TMP_KEEP = 600


def cleanup_music_temp(max_age=_MUSIC_TMP_KEEP):
    """清掉 _MUSIC_TMP 里过期的音频文件（每晚 0 点由报时循环调用），返回删除数量"""
    now = _t.time()
    removed = 0
    try:
        names = os.listdir(_MUSIC_TMP)
    except Exception:
        return 0
    for n in names:
        p = os.path.join(_MUSIC_TMP, n)
        try:
            if os.path.isfile(p) and now - os.path.getmtime(p) > max_age:
                os.remove(p)
                removed += 1
        except Exception:
            pass
    return removed


def _record_seg(path):
    return [{"type": "record",
             "data": {"file": "file:///" + str(path).replace("\\", "/")}}]


def _adsr_env(n, a, d, s, r, sr):
    """n 个采样的 ADSR 包络；各段总和超过音符长度时按比例压缩"""
    a_n, d_n, r_n = int(a * sr), int(d * sr), int(r * sr)
    total = a_n + d_n + r_n
    if total > n:
        k = n / float(total)
        a_n, d_n, r_n = int(a_n * k), int(d_n * k), int(r_n * k)
    s_n = max(0, n - a_n - d_n - r_n)
    env = [0.0] * n
    for i in range(a_n):
        env[i] = i / a_n
    for i in range(d_n):
        env[a_n + i] = 1 - (1 - s) * i / d_n
    for i in range(s_n):
        env[a_n + d_n + i] = s
    tail = n - (a_n + d_n + s_n)
    base = s
    for i in range(tail):
        env[n - tail + i] = base * (1 - i / tail)
    return env


def _sing_wav(seq, path, timbre=_DEFAULT_TIMBRE, sr=22050, beat=0.4):
    """把 [(音名, 拍数)] 按指定音色合成 wav（纯标准库，不依赖 numpy）"""
    spec = _TIMBRES.get(timbre) or _TIMBRES[_DEFAULT_TIMBRE]
    kind = spec["wave"]
    a, d, s, r = spec.get("adsr", (0.005, 0.1, 0.8, 0.1))
    frames = array("h")
    for name, beats in seq:
        freq = _NOTE_FREQ[name]
        n = max(1, int(sr * beat * beats))
        env = None if kind == "musicbox" else _adsr_env(n, a, d, s, r, sr)
        attack_n = max(1, int(0.005 * sr))
        w = 2 * math.pi * freq
        for i in range(n):
            t = i / sr
            ph = w * t
            if kind == "piano":       # 多泛音 + 中速 ADSR
                v = (math.sin(ph) + 0.5 * math.sin(2 * ph)
                     + 0.25 * math.sin(3 * ph) + 0.12 * math.sin(4 * ph)) / 1.87
            elif kind == "guitar":    # 锯齿波 + 二次泛音 + 软失真 + 快衰减
                saw = 2 * (t * freq - math.floor(t * freq + 0.5))
                v = math.tanh(1.5 * (saw + 0.5 * math.sin(2 * ph)))
            elif kind == "musicbox":  # 高次泛音 + 极快指数衰减
                v = (math.sin(ph) + 0.6 * math.sin(3 * ph)
                     + 0.3 * math.sin(5 * ph)) / 1.9
                e = math.exp(-8 * t)
                if i < attack_n:
                    e *= i / attack_n
                frames.append(int(0.5 * e * v * 32767))
                continue
            elif kind == "flute":     # 基频 + 少量二次泛音 + 柔和包络
                v = (math.sin(ph) + 0.15 * math.sin(2 * ph)) / 1.15
            elif kind == "whistle":   # 正弦 + 5Hz 颤音 + 平滑包络
                v = math.sin(ph * (1 + 0.02 * math.sin(2 * math.pi * 5 * t)))
            else:                     # 电子琴：方波
                v = 1.0 if math.sin(ph) >= 0 else -1.0
            frames.append(int(0.5 * env[i] * v * 32767))
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(frames.tobytes())
    return path


def _download(url, path, timeout=25):
    """下载音频到本地；成功返回 True"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r, open(path, "wb") as f:
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                f.write(chunk)
        return os.path.getsize(path) > 4096
    except Exception:
        return False


def _mp3_frames(data):
    """逐个产出 MP3 帧：(偏移, 帧长, 帧时长ms)"""
    pos = 0
    if data[:3] == b"ID3" and len(data) > 10:
        size = (((data[6] & 0x7F) << 21) | ((data[7] & 0x7F) << 14)
                | ((data[8] & 0x7F) << 7) | (data[9] & 0x7F))
        pos = 10 + size
    while pos + 4 <= len(data):
        if data[pos] != 0xFF or (data[pos + 1] & 0xE0) != 0xE0:
            pos += 1
            continue
        ver = (data[pos + 1] >> 3) & 0x03      # 3=MPEG1 2=MPEG2 0=MPEG2.5
        layer = (data[pos + 1] >> 1) & 0x03    # 1=Layer III
        br_idx = (data[pos + 2] >> 4) & 0x0F
        sr_idx = (data[pos + 2] >> 2) & 0x03
        pad = (data[pos + 2] >> 1) & 0x01
        if ver == 1 or layer != 1 or br_idx in (0, 15) or sr_idx == 3:
            pos += 1
            continue
        sr = _MP3_SR[ver][sr_idx]
        br = (_MP3_BR_V1 if ver == 3 else _MP3_BR_V2)[br_idx] * 1000
        if ver == 3:
            frame_len = 144 * br // sr + pad
            frame_ms = 1152 * 1000.0 / sr
        else:
            frame_len = 72 * br // sr + pad
            frame_ms = 576 * 1000.0 / sr
        if frame_len <= 4:
            pos += 1
            continue
        yield pos, frame_len, frame_ms
        pos += frame_len


def _mp3_duration(path):
    """按帧累计 MP3 时长（秒）"""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except Exception:
        return 0.0
    return sum(ms for _, _, ms in _mp3_frames(data)) / 1000.0


def _mp3_clip(src, dst, start_sec=0, duration=_MUSIC_CLIP_MAX):
    """按帧截取 MP3，不依赖 ffmpeg/pydub；失败返回 None"""
    with open(src, "rb") as f:
        data = f.read()
    start_ms = int(start_sec * 1000)
    end_ms = start_ms + int(duration * 1000)
    out = bytearray()
    elapsed = 0.0
    for pos, frame_len, frame_ms in _mp3_frames(data):
        if start_ms <= elapsed < end_ms:
            out += data[pos:pos + frame_len]
        elapsed += frame_ms
        if elapsed >= end_ms:
            break
    if not out:
        return None
    with open(dst, "wb") as f:
        f.write(out)
    return dst


# MP3 帧参数表（Layer III）
_MP3_BR_V1 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
_MP3_BR_V2 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]
_MP3_SR = {3: [44100, 48000, 32000], 2: [22050, 24000, 16000], 0: [11025, 12000, 8000]}


# ---------- 音乐语音 ----------
def _parse_music_args(arg):
    """'晴天 周杰伦 20 50' → (歌名+歌手, 起始秒, 时长)；末尾最多两个数字是时间"""
    toks = arg.split()
    nums = []
    while toks and len(nums) < 2 and toks[-1].isdigit():
        nums.insert(0, int(toks.pop()))
    keyword = " ".join(toks).strip() or None
    if len(nums) == 2:
        start, duration = nums
    elif len(nums) == 1:
        start, duration = nums[0], _MUSIC_CLIP_MAX
    else:
        start, duration = (0 if keyword else 1), _MUSIC_CLIP_MAX
    return keyword, start, duration


def _build_voice_clip(apis, start_sec, duration=_MUSIC_CLIP_MAX, songs=None, tries=4):
    """抽歌/搜歌 → 下载；整首不足 60 秒就直接发，超过 60 秒才按参数截取"""
    pool = list(songs or [])
    if pool:
        tries = min(len(pool), 6)
    for _ in range(tries):
        music = pool.pop(0) if pool else apis.get_random_music()
        if not music:
            # 歌单接口偶发抽风，继续试下一轮，别一次没抽到就放弃
            continue
        audio = apis.get_music_audio(music["id"])
        if not audio:
            continue
        src = _tmp_music_file(".mp3")
        out = _tmp_music_file("_clip.mp3")
        ok = False
        try:
            if _download(audio, src, timeout=25):
                src_sec = _mp3_duration(src)
                if 0 < src_sec <= _MUSIC_CLIP_MAX:
                    # 本来就是短音频（≤60 秒）：整首直接发，不截
                    os.replace(src, out)
                    ok = True
                else:
                    ok = bool(_mp3_clip(src, out, start_sec, duration))
        except Exception:
            ok = False
        _cleanup(src)
        if ok:
            return music, out
        _cleanup(out)
    return None, None


async def _music_voice_reply(ctx, keyword=None, start_sec=0, duration=_MUSIC_CLIP_MAX):
    """搜歌/抽歌 → 截一段 → 发语音（扣 10 铜币，冷却 4~8 秒）"""
    from plugins import apis
    group_key, user_key = str(ctx.group_id), str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    passed, tip = _music_check(user, "音乐", _MUSIC_COST)
    if not passed:
        return _reply(user_key, "🎧 " + tip)
    songs = None
    if keyword:
        songs = await asyncio.to_thread(apis.search_music, keyword)
        if not songs:
            return _reply(user_key, f"🎧 没搜到「{keyword}」，换个歌名试试~")
    music, out = await asyncio.to_thread(
        _build_voice_clip, apis, start_sec, duration, songs)
    if not out:
        if keyword:
            return _reply(user_key, f"🎧 「{keyword}」这几首都截不了（VIP/版权或格式不支持），换首试试")
        return _reply(user_key, "🎧 没抽到能放的歌（歌单接口抽风或全是 VIP 歌），稍后再试~")
    try:
        real = await asyncio.to_thread(_mp3_duration, out)
        copper_left = int(user.get("铜币", 0) or 0) - _MUSIC_COST
        msg = _record_seg(out) + [{"type": "text", "data": {"text":
            f"\n🎧 {music['name']} - {music.get('artist') or '未知歌手'}"
            f"（{start_sec}~{start_sec + real:.0f} 秒）"
            f"\n🪙 -{_MUSIC_COST}（剩 {copper_left}）"}}]
        # 语音要上传富媒体，5 秒默认超时太短，容易「发出去了但报失败」
        ok, _ = await call_api(ctx.ws, "send_group_msg", {
            "group_id": int(ctx.group_id), "message": msg}, timeout=45)
        if not ok:
            return _reply(user_key, "🎧 语音发送失败，稍后再试")
        _music_charge(user, "音乐", _MUSIC_COST)
    finally:
        _cleanup(out)
    # 语音已经自己发出去了，返回 SILENCE 让分发器别再往下走（否则会掉进 AI 聊天）
    return SILENCE


@zc_command("随机音乐")
async def random_music(ctx):
    """随机音乐：随机一首歌，从第 1 秒截 59 秒发语音"""
    return await _music_voice_reply(ctx, start_sec=1, duration=_MUSIC_CLIP_MAX)


@zz_command(r"^(?:音乐语音|音乐(?!系统|中心)|点歌)\s*(.*)$")
async def music_voice_cmd(ctx):
    """音乐 10 / 点歌 晴天 20 50：截取指定歌曲片段发语音"""
    user_key = str(ctx.user_id)
    keyword, start, duration = _parse_music_args((ctx.match.group(1) or "").strip())
    if start > 600:
        return _reply(user_key, "🎧 起始秒数太大，建议 0~600")
    if duration < 5 or duration > _MUSIC_CLIP_MAX:
        return _reply(user_key, f"🎧 时长只能 5~{_MUSIC_CLIP_MAX} 秒（QQ 语音上限 60 秒）")
    return await _music_voice_reply(ctx, keyword=keyword, start_sec=start, duration=duration)


# ---------- 唱歌 ----------
def _parse_note_token(tok):
    """do / do2 / 1 / la1.5 → (音名, 拍数)；非法返回 None"""
    t = tok.strip().lower()
    if t in _NOTE_ALIAS:
        return _NOTE_ALIAS[t], 1.0
    m = _NOTE_RE.match(t)
    if not m:
        return None
    name = _NOTE_ALIAS.get(m.group(1), m.group(1))
    if name not in _NOTE_FREQ:
        return None
    beats = float(m.group(2)) if m.group(2) else 1.0
    if beats <= 0 or beats > 8:
        return None
    return name, beats


def _parse_score(raw):
    """整段文字 → [(音名, 拍数)]；有非法音符返回 (None, 那个音)"""
    seq = []
    for tok in re.split(r"[\s,，、]+", raw.strip()):
        if not tok:
            continue
        item = _parse_note_token(tok)
        if not item:
            return None, tok
        seq.append(item)
    return seq, ""


def _timbre_of(user):
    return _norm_timbre(user.get("唱歌音色") or "") or _DEFAULT_TIMBRE


@zz_command(r"^唱歌(?:\s+([\s\S]+))?$")
async def sing_song(ctx):
    """唱歌：随机曲目 / 唱指定曲目 / 存本群曲谱 / 换音色"""
    group_key, user_key = str(ctx.group_id), str(ctx.user_id)
    cfg = group_config[group_key]
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    # 曲谱是本群共享数据，和预设曲目放在一起查
    scores = cfg.get("唱歌谱") if isinstance(cfg.get("唱歌谱"), dict) else {}
    timbre = _timbre_of(user)
    arg = (ctx.match.group(1) or "").strip()

    # 曲目 / 音色列表
    if arg in ("列表", "歌单", "曲目", "全部"):
        lines = ["🎼 预设曲目：" + "、".join(_SING_PRESETS)]
        lines.append("🎼 本群曲谱：" + ("、".join(scores) if scores else "还没有"))
        lines.append("🎹 音色：" + "、".join(_TIMBRES) + f"（当前 {timbre}）")
        lines.append("💡 存谱：唱歌 保存 名称 do re mi fa（全群共享）")
        return _reply(user_key, "\n".join(lines))

    # 换音色
    if arg == "音色":
        return _reply(user_key, "🎹 可用音色：" + "、".join(_TIMBRES)
                      + f"\n当前：{timbre}\n切换：唱歌 音色 电音")
    if arg.startswith("音色 "):
        name = _norm_timbre(arg[3:].strip())
        if not name:
            return _reply(user_key, "🎹 没有这个音色，可选：" + "、".join(_TIMBRES))
        user["唱歌音色"] = name
        save_data(user_data)
        return _reply(user_key, f"🎹 音色已切换为「{name}」，以后唱歌都用它")

    # 保存本群曲谱（全群共享）
    if arg.startswith(("保存 ", "存谱 ")):
        rest = arg.split(" ", 1)[1].strip()
        if " " not in rest:
            return _reply(user_key, "🎼 用法：唱歌 保存 名称 do re mi fa（音后加数字表示拍数，如 do2）")
        name, body = rest.split(" ", 1)
        name = name.strip()
        if not name or len(name) > 12:
            return _reply(user_key, "🎼 曲谱名字 1~12 个字")
        seq, bad = _parse_score(body)
        if seq is None:
            return _reply(user_key, f"🎼 谱子里有不认识的音：{bad}\n"
                                    "可用 do re mi fa so la ti do_high（或 1~7）")
        if not seq:
            return _reply(user_key, "🎼 谱子是空的，示例：唱歌 保存 我的歌 do re mi do")
        if len(seq) > _SING_NOTE_MAX:
            return _reply(user_key, f"🎼 最多 {_SING_NOTE_MAX} 个音")
        if name not in scores and len(scores) >= _SING_SCORE_MAX:
            return _reply(user_key, f"🎼 本群最多存 {_SING_SCORE_MAX} 首，先【唱歌 删除 名称】删掉几首")
        scores[name] = [[n, b] for n, b in seq]
        cfg["唱歌谱"] = scores
        save_group(group_config)
        return _reply(user_key, f"🎼 已保存到本群曲谱《{name}》（{len(seq)} 个音）\n"
                                f"群友发【唱歌 {name}】就能听")

    # 删除本群曲谱
    if arg.startswith(("删除 ", "删谱 ")):
        name = arg.split(" ", 1)[1].strip()
        if name not in scores:
            return _reply(user_key, f"🎼 本群没有叫《{name}》的曲谱")
        scores.pop(name)
        cfg["唱歌谱"] = scores
        save_group(group_config)
        return _reply(user_key, f"🎼 已删除《{name}》")

    # 演奏：预设 + 本群曲谱一起用（扣 5 铜币，冷却 4~8 秒）
    passed, tip = _music_check(user, "唱歌", _SING_COST)
    if not passed:
        return _reply(user_key, "🎤 " + tip)
    pool = dict(_SING_PRESETS)
    for k, v in scores.items():
        pool[k] = [(str(n), float(b)) for n, b in v]
    arg_t = _norm_timbre(arg)
    if not arg or arg in ("随机", "随便", "来一首", "来一个"):
        name = random.choice(list(pool))
        seq = pool[name]
        timbre = random.choice(list(_TIMBRES))   # 唱歌：随机曲目 + 随机音色
    elif arg_t and arg_t not in pool:
        # 唱歌 电音：用电音音色随机演奏一首（预设 + 本群曲谱）
        timbre = arg_t
        name = random.choice(list(pool))
        seq = pool[name]
    else:
        parts = arg.split()
        tail_t = _norm_timbre(parts[-1]) if len(parts) > 1 else None
        if tail_t:
            timbre = tail_t
            arg = " ".join(parts[:-1])
        if arg in pool:
            name, seq = arg, pool[arg]
        else:
            seq, bad = _parse_score(arg)
            if seq is None:
                return _reply(user_key, f"🎤 不认识这个音：{bad}\n"
                                        "预设曲目：" + "、".join(_SING_PRESETS)
                                        + "\n存谱：唱歌 保存 名称 do re mi")
            if not seq:
                return _reply(user_key, "🎤 用法：唱歌 / 唱歌 小星星 / 唱歌 电音 / 唱歌 保存 名称 do re mi")
            name = "即兴"
    path = _tmp_music_file(".wav")
    try:
        await asyncio.to_thread(_sing_wav, seq, path, timbre)
        copper_left = int(user.get("铜币", 0) or 0) - _SING_COST
        msg = _record_seg(path) + [{"type": "text", "data": {"text":
            f"\n🎤 《{name}》· {timbre} · {len(seq)} 个音"
            f"\n🪙 -{_SING_COST}（剩 {copper_left}）"}}]
        ok, _ = await call_api(ctx.ws, "send_group_msg", {
            "group_id": int(ctx.group_id), "message": msg}, timeout=45)
        if not ok:
            return _reply(user_key, "🎤 语音发送失败，稍后再试")
        _music_charge(user, "唱歌", _SING_COST)
    finally:
        _cleanup(path)
    # 同上：音频已经发出，避免继续落到 AI 聊天里
    return SILENCE


@zc_command("土味情话", "情话", "撩一下")
async def cheesy_quote(ctx):
    """来一句土味情话"""
    from plugins import apis
    q = await asyncio.to_thread(apis.get_cheesy_quote)
    if not q:
        return _reply(str(ctx.user_id), "💔 情话接口暂时不可用~")
    return _reply(str(ctx.user_id), f"💕 {q}")

