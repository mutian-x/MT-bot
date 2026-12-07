# -*- coding: utf-8 -*-
"""PVP 明牌擂台（回合制）

所有人**固定面板**对局：不继承装备/灵宠/天赋/五行/器灵的任何数值，
段位只影响匹配与称号。胜负靠五回合的招式博弈。

流程：
    约战 -> 应战 -> 系统公布双方面板与先手 -> 每回合「先手公开出招 -> 后手反制/承受」
    共 5 回合，血量高者胜；血量相同为平局。
    双倍积分局血量翻倍（80 -> 160），博弈更长。

招式（全部公屏）：
    攻 18 伤害
    破 26 伤害、自伤 8
    守 本回合受伤 x0.35；对方出「攻」时 +1 怒
    蓄 不攻击、+2 怒、下一击 x1.8（同时获得「破守」：下一击无视守的减伤）
    必杀 40 伤害、无视守（需要 3 怒）

克制（克者得额外效果）：
    攻 克 蓄 -> 蓄的清空怒气，攻伤害 x1.5
    蓄 克 守 -> 蓄获得「破守」
    守 克 破 -> 破伤害减半、自伤翻倍，守 +1 怒
    破 克 攻 -> 攻伤害减半

先手盲出：命中克制**不花怒气**。
后手看清再克：需要扣 1 点怒气，不够就只能承受。
被克的一方挂「破绽」：下回合受到的伤害 +30%。

人机对战（bot=True）走同一套擂台，机器人只靠**判断**取胜：
会预测你的习惯、留怒反制、低血时守、能斩杀时放必杀。
"""
import asyncio
import os
import random

import bot
from bot import *

_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t

MATCH_FILE = os.path.join(bot.DATA_DIR, "pvp_matches.json")

BASE_HP = 80
RAGE_MAX = 3
ROUNDS = 5
TURN_SECONDS = 60
MAX_TIMEOUTS = 2          # 同一方累计 2 次超时判负

BOT_KEY = "__bot__"
BOT_NAME = "小穆"

DMG_ATTACK = 18
DMG_BREAK = 26
DMG_BREAK_SELF = 8
DMG_ULT = 40
GUARD_REDUCE = 0.35
CHARGE_MULT = 1.8
WOUND_MULT = 1.3

MOVES = ("攻", "破", "守", "蓄", "必杀")
MOVE_ALIAS = {
    "攻": "攻", "攻击": "攻", "1": "攻",
    "破": "破", "破防": "破", "2": "破",
    "守": "守", "防守": "守", "3": "守",
    "蓄": "蓄", "蓄力": "蓄", "4": "蓄",
    "必杀": "必杀", "大招": "必杀", "5": "必杀",
}
BEATS = {"攻": "蓄", "蓄": "守", "守": "破", "破": "攻"}
BEATEN_BY = {"攻": "破", "蓄": "攻", "守": "蓄", "破": "守"}
INCOMING = {"攻": DMG_ATTACK, "破": DMG_BREAK, "守": 0, "蓄": 0, "必杀": DMG_ULT}

matches = {}


def _key(group_key, a, b):
    return f"{group_key}|{a}|{b or BOT_KEY}"


def _hp_max(m):
    return BASE_HP * (2 if m.get("mode") == 2 else 1)


def _load_matches():
    raw = _load_json(MATCH_FILE, {})
    matches.clear()
    now = _t.time()
    refunded = 0
    for k, m in raw.items():
        try:
            if not isinstance(m, dict):
                continue
            if now - float(m.get("start", 0) or 0) > 1800:
                # 超过 30 分钟的对局不再恢复；押注退回双方，避免钱卡在对局里
                amt = int(m.get("amount", 0) or 0)
                if amt > 0 and not m.get("bot"):
                    gk = str(m.get("group"))
                    for side in (m.get("a"), m.get("b")):
                        if side and side != BOT_KEY:
                            init_user(gk, str(side))
                            user_data[gk][str(side)]["铜币"] = (
                                int(user_data[gk][str(side)].get("铜币", 0) or 0) + amt)
                            refunded += amt
                continue
            matches[k] = m
        except Exception:
            continue
    if refunded:
        save_data(user_data)
        _save_matches()


def _save_matches():
    _save_json(matches, MATCH_FILE)


def _nick(group_key, user_key, m=None):
    if user_key == BOT_KEY:
        return BOT_NAME
    return (user_data.get(str(group_key), {}).get(str(user_key), {}).get("昵称")
            or str(user_key))


def _other(m, who):
    return m["b"] if who == m["a"] else m["a"]


def _move_of(user_key):
    for m in matches.values():
        if user_key in (m["a"], m["b"]):
            return m
    return None


def _hp_txt(hp, cap):
    """双方血量文字等宽：数值右对齐，避免 72/80 与 160/160 长度不一"""
    return f"{max(0, int(hp)):>3}/{int(cap)}"


def _hp_bar(hp, cap):
    hp = max(0, int(hp))
    filled = int(round(hp / max(1, cap) * 10))
    return "█" * filled + "░" * (10 - filled) + " " + _hp_txt(hp, cap)


def _panel_text(group_key, m):
    first = m["first"]
    cap = _hp_max(m)
    return (
        "━━━ 本场面板━━━\n"
        f"❤️ {cap} 血｜⚡ 怒气上限 {RAGE_MAX}｜🔄 {ROUNDS} 回合\n"
        f"⚔️ 攻 {DMG_ATTACK}｜💥 破 {DMG_BREAK}（自伤 {DMG_BREAK_SELF}）"
        f"｜🛡️ 守 受伤 ×{GUARD_REDUCE}｜⚡ 蓄 +2 怒->下次×{CHARGE_MULT}"
        f"｜☄️ 必杀 {DMG_ULT}（3 怒）\n"
        f"🔁 克制：攻>蓄｜蓄>守｜守>破｜破>攻\n"
        f"👉 先手盲克不花怒；后手反制要花 1 怒；被克者下回合 +30% 受伤\n"
        f"⏰ 每回合 {TURN_SECONDS} 秒，超时自动「守」，同一人超时 {MAX_TIMEOUTS} 次判负（禁赛 1 小时）\n"
        f"🎬 第 1 回合由 {_nick(group_key, first, m)} 先手"
    )


async def start_match(group_key, from_key, to_key, amount, rec=None, double=False, bot_side=False,
                      practice=False):
    """开一局：from_key 是发起方，to_key 为 None 表示人机。"""
    for m in matches.values():
        if m.get("group") != group_key:
            continue
        if from_key in (m.get("a"), m.get("b")) or (to_key and to_key in (m.get("a"), m.get("b"))):
            who = _nick(group_key, from_key, m)
            return [
                {"type": "at", "data": {"qq": from_key}},
                {"type": "text", "data": {"text": (
                    f"\n⏳ 你正在进行一场对局（{who} 之前那局还没打完）\n"
                    "先把它打完，或等它超时判负")}},
            ]
    key = _key(group_key, from_key, to_key)
    matches.pop(key, None)
    b = to_key if to_key is not None else BOT_KEY
    mode = 2 if double else 1
    if practice:
        mode = 3
    cap = BASE_HP * (2 if mode == 2 else 1)
    m = {
        "group": group_key, "a": from_key, "b": b, "bot": bool(bot_side or to_key is None),
        "amount": int(amount or 0), "rec": rec or {}, "mode": mode,
        "practice": bool(practice), "cap": cap,
        "hp": {from_key: cap, b: cap},
        "rage": {from_key: 0, b: 0},
        "wound": {from_key: 0, b: 0},
        "charge": {from_key: 0, b: 0},
        "pierce": {from_key: 0, b: 0},
        "hist": {from_key: [], b: []},
        "turn": 1, "first": from_key,
        "pending": {}, "warns": {from_key: 0, b: 0},
        "deadline": _t.time() + TURN_SECONDS, "start": _t.time(),
    }
    matches[key] = m

    head = (f"\n⚔️ PVP 擂台开局（{'练习局（不计分）' if practice else ('双倍局' if double else '普通局')}）\n"
            f"{_nick(group_key, from_key, m)} vs {_nick(group_key, b, m)}\n"
            + _panel_text(group_key, m))
    if m["bot"] and m["first"] == b:
        _bot_take_turn(group_key, m)
        head += f"\n\n🤖 {BOT_NAME} 已出招：{m['pending'][b]}\n发【守】反制他"
    else:
        head += "\n先手发【攻/破/守/蓄/必杀】开始"
    _save_matches()
    return [
        {"type": "at", "data": {"qq": from_key}},
        {"type": "text", "data": {"text": head}},
    ]


def _bot_take_turn(group_key, m):
    """机器人在自己该出招时挑一招写进 pending。"""
    b = BOT_KEY if m["bot"] else m["b"]
    if not m["bot"] or b in m["pending"]:
        return None
    opp = _other(m, b)
    sees = m["pending"].get(opp)
    mv = _bot_pick(m, b, opp, sees)
    m["pending"][b] = mv
    if mv == "必杀":
        m["rage"][b] = 0
    return mv


def _predict(m, opp):
    """按对手历史出招猜下一手；偏好压制他最常见的招。"""
    hist = m.get("hist", {}).get(opp) or []
    if not hist:
        return random.choice(("攻", "守", "蓄", "破"))
    counts = {mv: hist.count(mv) for mv in MOVES[:4]}
    if len(hist) >= 2 and hist[-1] == hist[-2]:
        # 连着两把同招的人，多数会换招，猜他换成「能打这个招的下一环」
        return BEATEN_BY[hist[-1]]
    return max(counts, key=counts.get)


def _bot_pick(m, b, opp, opp_move):
    """机器人决策：只看局势与习惯，不加强数值。"""
    rage = int(m["rage"][b])
    cap = _hp_max(m)
    my_hp, op_hp = int(m["hp"][b]), int(m["hp"][opp])
    low_hp = my_hp <= cap * 0.3

    # 后手：看得见对面出招
    if opp_move:
        incoming = INCOMING.get(opp_move, 0)
        if opp_move == "破":
            incoming = DMG_BREAK + DMG_BREAK_SELF
        # 斩杀优先：满怒且对面血不多
        if rage >= RAGE_MAX and op_hp <= DMG_ULT:
            return "必杀"
        if opp_move == "必杀":
            # 必杀无法被克制、也挡不住，只能对拼
            return "破" if op_hp > 26 else "攻"
        # 对面开蓄：留着的怒气就是为这一刻准备的，直接打断
        if opp_move == "蓄" and rage >= 1 and random.random() > 0.05:
            return "攻"
        # 反制「攻 / 破」要花怒，但怒要留给蓄力，所以只在怒多时才反制
        counter = BEATEN_BY.get(opp_move)
        if counter and rage >= 1 and incoming >= DMG_ATTACK:
            need = 2 if opp_move == "攻" else 1     # 对「攻」保留 1 怒，用来打断蓄力
            if rage >= need and random.random() > 0.08:
                return counter
            return "守"
        # 没怒可反制
        if low_hp or incoming >= DMG_BREAK:
            return "守"
        if opp_move in ("守", "蓄"):
            return "蓄" if rage < 2 else "攻"
        return "守"

    # 先手：盲出，靠预测
    if rage >= RAGE_MAX and op_hp <= DMG_ULT:
        return "必杀"
    if op_hp <= 18 and rage >= 1:
        return "攻"
    if low_hp:
        return "守"
    if rage == 0 and my_hp > cap * 0.42:
        # 没怒就先攒一口，保证随时能打断对面的蓄力
        return "蓄"
    if rage < 2 and my_hp > cap * 0.55 and random.random() < 0.45:
        return "蓄"
    pred = _predict(m, opp)
    guess = BEATEN_BY[pred]
    # 对面攒着怒：很可能在等「蓄力 + 破」的连招，用「攻」打断他的蓄
    if int(m["rage"][opp]) >= 2 and random.random() < 0.65:
        return "攻"
    # 少量随机，避免被摸清
    if random.random() < 0.12:
        return random.choice(("攻", "守", "蓄", "破"))
    # 对面有破绽时追伤害
    if m["wound"].get(opp):
        return "破" if op_hp > 26 else "攻"
    return guess


def _resolve_round(group_key, m):
    """结算一回合，返回这一回合的文字播报。"""
    a, b = m["a"], m["b"]
    cap = _hp_max(m)
    first = m["first"]
    second = _other(m, first)
    m1, m2 = m["pending"][first], m["pending"][second]
    m.setdefault("hist", {}).setdefault(first, []).append(m1)
    m.setdefault("hist", {}).setdefault(second, []).append(m2)
    lines = [f"🎬 第 {m['turn']} 回合｜先手：{_nick(group_key, first, m)}"]

    dmg = {a: 0, b: 0}
    self_dmg = {a: 0, b: 0}
    other = {a: b, b: a}

    for who, mv in ((first, m1), (second, m2)):
        if mv == "攻":
            dmg[other[who]] += DMG_ATTACK
        elif mv == "破":
            dmg[other[who]] += DMG_BREAK
            self_dmg[who] += DMG_BREAK_SELF
        elif mv == "必杀":
            dmg[other[who]] += DMG_ULT
        elif mv == "蓄":
            m["rage"][who] = min(RAGE_MAX, m["rage"][who] + 2)
            m["charge"][who] = 1

    for who, mv in ((first, m1), (second, m2)):
        # 蓄力只强化「攻」：破本身已带破防与自伤，不再叠倍率
        if mv == "攻" and m["charge"][who]:
            dmg[other[who]] = int(dmg[other[who]] * CHARGE_MULT)
            m["charge"][who] = 0
            lines.append(f"⚡ {_nick(group_key, who, m)} 的蓄力爆发（伤害 ×{CHARGE_MULT}）")

    counter = {}
    if BEATS.get(m1) == m2:
        counter[second] = first
        _apply_counter(group_key, m, lines, m1, first, second, dmg, self_dmg)
    if BEATS.get(m2) == m1:
        if m["rage"][second] >= 1:
            m["rage"][second] -= 1
            counter[first] = second
            _apply_counter(group_key, m, lines, m2, second, first, dmg, self_dmg)
        else:
            lines.append(f"💤 {_nick(group_key, second, m)} 怒气不足，没能反制")

    # 上回合挂上的破绽：这回合受到的伤害 +30%，结算后清空
    for side in (a, b):
        if m["wound"].get(side):
            dmg[side] = int(dmg[side] * WOUND_MULT)
            m["wound"][side] = 0

    for who, mv in ((first, m1), (second, m2)):
        if mv == "守" and dmg[who] > 0:
            if m["pierce"][other[who]]:
                m["pierce"][other[who]] = 0
                lines.append(f"🛡️ {_nick(group_key, who, m)} 的守被「破守」无视")
            elif m["pending"][other[who]] == "必杀":
                lines.append(f"🛡️ {_nick(group_key, who, m)} 的守挡不住必杀")
            else:
                dmg[who] = int(dmg[who] * GUARD_REDUCE)
                if m["pending"][other[who]] == "攻":
                    m["rage"][who] = min(RAGE_MAX, m["rage"][who] + 1)
                    lines.append(f"🛡️ {_nick(group_key, who, m)} 守住了，+1 怒")

    total = {a: dmg[a] + self_dmg[a], b: dmg[b] + self_dmg[b]}
    for side in (a, b):
        m["hp"][side] = max(0, m["hp"][side] - total[side])

    lines.append("")
    side_blocks = []
    for side in (a, b):
        tag = "（自伤）" if self_dmg[side] else ""
        side_blocks.append(
            f"{_nick(group_key, side, m)}：{m['pending'][side]}{tag} → 受到 {total[side]} 伤害\n"
            f"{_hp_bar(m['hp'][side], cap)}\n⚡{m['rage'][side]}")
    counter_notes = []
    for victim, winner in counter.items():
        m["wound"][victim] = 1
        counter_notes.append(f"💢 {_nick(group_key, victim, m)} 被克制，下回合 +30% 受伤")
    head = "\n".join(lines).rstrip()
    text = head + "\n" + "\n\n".join(side_blocks)
    if counter_notes:
        text += "\n\n" + "\n".join(counter_notes)
    return text


def _apply_counter(group_key, m, lines, move, who, victim, dmg, self_dmg):
    """克制效果：who 用 move 克制了 victim。"""
    if move == "攻":
        m["rage"][victim] = 0
        m["charge"][victim] = 0
        dmg[victim] = int(dmg[victim] * 1.5)
        lines.append(f"⚔️ {_nick(group_key, who, m)} 的攻打断蓄力（伤害 ×1.5、对方怒气清零）")
    elif move == "蓄":
        m["pierce"][who] = 1
        lines.append(f"⚡ {_nick(group_key, who, m)} 破守成功，下一击无视守")
    elif move == "守":
        dmg[who] = max(1, dmg[who] // 2)
        self_dmg[victim] *= 2
        m["rage"][who] = min(RAGE_MAX, m["rage"][who] + 1)
        lines.append(f"🛡️ {_nick(group_key, who, m)} 顶住破防（破伤害减半、自伤翻倍）")
    elif move == "破":
        dmg[who] = max(1, dmg[who] // 2)
        lines.append(f"💥 {_nick(group_key, who, m)} 压住攻击（攻伤害减半）")


def _pvp():
    from plugins import pvp as _p
    return _p


def _card_info(group_key, m, winner, reason, pre):
    """把一局的结果整理成 PVP 战报卡的数据。"""
    a, b = m["a"], m["b"]
    cap = _hp_max(m)
    pvp = _pvp()
    sides = []
    for side in (a, b):
        nick = _nick(group_key, side, m)
        score = 0
        if side != BOT_KEY:
            init_user(group_key, side)
            u = user_data[group_key][side]
            score = int(u.get("pvp积分", 0) or 0)
        sides.append({
            "昵称": nick,
            "段位": pvp.get_rank(score) if side != BOT_KEY else "机器人",
            "血量": int(m["hp"].get(side, 0)),
            "上限": cap,
            "积分变化": score - pre.get(side, 0) if side != BOT_KEY else 0,
            "胜": winner == side,
        })
    return {"原因": reason, "回合": m.get("turn", 1), "双方": sides,
            "结果": ("平局" if winner is None else
                     ("胜利" if winner == a else "失败")),
            "胜方": "" if winner is None else _nick(group_key, winner, m)}


def _finish(group_key, m, winner, reason):
    """结算对局（外层）：先记分数快照，跑完结算后把战报数据挂到 m["card"]。"""
    pvp = _pvp()
    pre = {}
    for side in (m["a"], m["b"]):
        if side != BOT_KEY:
            init_user(group_key, side)
            pre[side] = int(user_data[group_key][side].get("pvp积分", 0) or 0)
    text = _finish_inner(group_key, m, winner, reason)
    try:
        m["card"] = _card_info(group_key, m, winner, reason, pre)
    except Exception as e:  # noqa: BLE001 战报失败不影响结算
        logger.warning(f"[PVP擂台] 战报数据生成失败：{type(e).__name__}: {e}")
    # 段位晋升：谁这局升段了就把证书卡带上（同段位同赛季只发一次，由 pvp 判定）
    for side in (m["a"], m["b"]):
        if side == BOT_KEY:
            continue
        u = user_data[group_key][side]
        promo = u.pop("pvp待播晋升", None)
        if isinstance(promo, dict):
            promo["昵称"] = _nick(group_key, side, m)
            promo["样式"] = "dark"
            m["promo"] = promo
    _ = pvp
    return text


def _finish_inner(group_key, m, winner, reason):
    """结算对局：押注、积分、连胜（人机局钱从/去奖池）。

    人 vs 人必须两边都结算（积分、胜场、押注、赛季统计），
    只结算发起方会让应战方白打一局：押金扣了、分数没动。
    """
    pvp = _pvp()
    a, b = m["a"], m["b"]
    cap = _hp_max(m)
    amount = int(m.get("amount", 0) or 0)
    rec = m.get("rec") or {}
    practice = bool(m.get("practice"))
    mode_flag = pvp.MODE_DOUBLE if m.get("mode") == 2 else pvp.MODE_SINGLE
    is_bot = bool(m.get("bot"))

    init_user(group_key, a)
    if not is_bot:
        init_user(group_key, b)

    if winner is None:
        user_data[group_key][a]["铜币"] += amount
        if not is_bot:
            user_data[group_key][b]["铜币"] += amount
        bet_line = ""
        save_data(user_data)
        return (f"\n🤝 平局（{reason}）｜" + ("押注已退回" if amount > 0 else "无押注")
                + "\n"
                f"❤️ {_nick(group_key, a, m)} {_hp_txt(m['hp'][a], cap)}"
                f"　❤️ {_nick(group_key, b, m)} {_hp_txt(m['hp'][b], cap)}"
                + bet_line)

    if is_bot:
        # 人机：机器人不记账，钱从奖池出、输的押注进奖池
        hu = user_data[group_key][a]
        if winner == a:
            win_amount = int(amount * 2 * pvp.PVP_WINNER_RATE)
            hu["铜币"] += win_amount
            if not practice:
                bump_ach(hu, "PVP胜场")
            # 人机局不发连胜保护卡（否则刷机器就能刷卡）
            msgs = (["🎈 练习局·不计分"] if practice
                    else pvp._handle_consequence(hu, mode_flag, True, allow_card=False))
            save_data(user_data)
            money = (f"\n拿走 {win_amount} 铜币（手续费 {amount * 2 - win_amount}）\n"
                     if amount > 0 else "\n🎯 无押注对战，只结算积分\n")
            return (money
                    + f"🏆 胜者：{_nick(group_key, winner, m)}（{reason}）\n"
                    + f"❤️ {_nick(group_key, a, m)} {_hp_txt(m['hp'][a], cap)}"
                    + f"　vs　{BOT_NAME} {_hp_txt(m['hp'][b], cap)}\n"
                    + f"━━━ 你的结算 ━━━\n{'｜'.join(msgs)}")
        msgs = (["🎈 练习局·不计分"] if practice
                else pvp._handle_consequence(hu, mode_flag, False, allow_card=False))
        save_data(user_data)
        if amount > 0:
            from plugins.games import _add_jackpot
            _add_jackpot(group_key, amount)
        tail = (f"\n{amount} 铜币进入奖池\n" if amount > 0 else "\n🎯 无押注对战，只结算积分\n")
        return (tail
                + f"🏆 胜者：{_nick(group_key, winner, m)}（{reason}）\n"
                + f"❤️ {_nick(group_key, a, m)} {_hp_txt(m['hp'][a], cap)}"
                + f"　vs　{BOT_NAME} {_hp_txt(m['hp'][b], cap)}\n"
                + f"━━━ 你的结算 ━━━\n{'｜'.join(msgs)}")

    # 人 vs 人：两边一起结算
    loser = b if winner == a else a
    win_user = user_data[group_key][winner]
    lose_user = user_data[group_key][loser]
    win_amount = int(amount * 2 * pvp.PVP_WINNER_RATE)
    if amount > 0:
        win_user["铜币"] += win_amount
    if not practice:
        bump_ach(win_user, "PVP胜场")
    win_msgs = (["🎈 练习局·不计分"] if practice
                else pvp._handle_consequence(win_user, mode_flag, True))
    lose_msgs = (["🎈 练习局·不计分"] if practice
                 else pvp._handle_consequence(lose_user, mode_flag, False))
    bet_side = "攻" if winner == a else "守"
    bet_line = ""
    save_data(user_data)

    fee = amount * 2 - win_amount
    money = (f"\n{_nick(group_key, winner, m)} 拿走 {win_amount} 铜币（手续费 {fee}）\n"
             if amount > 0 else "\n🎯 无押注对战，只结算积分\n")
    return (money
            + f"🏆 胜者：{_nick(group_key, winner, m)}（{reason}）\n"
            + f"❤️ {_nick(group_key, a, m)} {_hp_txt(m['hp'][a], cap)}　vs　"
            + f"{_nick(group_key, b, m)} {_hp_txt(m['hp'][b], cap)}\n"
            + f"━━━ 胜方 ━━━\n{'｜'.join(win_msgs)}\n"
            + f"━━━ 败方 ━━━\n{'｜'.join(lose_msgs)}"
            + bet_line)


def _after_round(group_key, m):
    """一回合结束后的收尾：推进回合或判定结束。"""
    a, b = m["a"], m["b"]
    if m["hp"][a] <= 0 or m["hp"][b] <= 0:
        if m["hp"][a] <= 0 and m["hp"][b] <= 0:
            return _finish(group_key, m, None, "双双倒下"), None
        winner = b if m["hp"][a] <= 0 else a
        return _finish(group_key, m, winner, "击倒"), None
    if m["turn"] >= ROUNDS:
        if m["hp"][a] == m["hp"][b]:
            return _finish(group_key, m, None, f"{ROUNDS} 回合打完，血量相同"), None
        return _finish(group_key, m, a if m["hp"][a] > m["hp"][b] else b,
                       f"{ROUNDS} 回合打完，血量高者胜"), None
    m["turn"] += 1
    m["first"] = _other(m, m["first"])
    m["pending"] = {}
    m["deadline"] = _t.time() + TURN_SECONDS
    _save_matches()
    return "", m


def _settle_pending(group_key, m):
    if len(m.get("pending") or {}) < 2:
        _save_matches()
        return None
    rnd = _resolve_round(group_key, m)
    m["pending"] = {}
    tail, alive = _after_round(group_key, m)
    if alive is None:
        matches.pop(_key(group_key, m["a"], m["b"] if not m.get("bot") else None), None)
        _save_matches()
        return rnd + "\n" + tail
    text = rnd + f"\n🎬 第 {alive['turn']} 回合先手：{_nick(group_key, alive['first'], alive)}"
    if alive.get("bot") and alive["first"] == BOT_KEY:
        mv = _bot_take_turn(group_key, alive)
        _save_matches()
        text += f"\n🤖 {BOT_NAME} 已出招：{mv}\n发【守】反制他"
    return text


@zz_command(r"^(?:出招\s*|出\s*)?(攻|攻击|破|破防|守|防守|蓄|蓄力|必杀|大招)$")
async def arena_move(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    raw = (ctx.match.group(1) if ctx.match else "").strip()
    move = MOVE_ALIAS.get(raw)
    at = {"type": "at", "data": {"qq": user_key}}

    m = _move_of(user_key)
    if not m or m.get("group") != group_key:
        return [at, {"type": "text", "data": {"text": "\n你当前没有进行中的 PVP 对局"}}]

    if not m.get("bot"):
        first = m["first"]
        other = _other(m, first)
        if user_key == first and first not in m["pending"]:
            pass
        elif user_key == other and first in m["pending"] and other not in m["pending"]:
            pass
        else:
            wait = other if user_key == first else first
            return [at, {"type": "text", "data": {"text": (
                f"\n⏳ 现在不是你的回合（等 {_nick(group_key, wait, m)} 先出招）"
                if user_key == other else "\n⏳ 你这一回合已经出过招了")}}]

    if not move:
        return [at, {"type": "text", "data": {"text": "\n招式只有：攻 / 破 / 守 / 蓄 / 必杀"}}]
    if move == "必杀" and m["rage"][user_key] < RAGE_MAX:
        return [at, {"type": "text", "data": {"text": (
            f"\n⚡ 怒气不足（{m['rage'][user_key]}/{RAGE_MAX}），必杀要 3 点")}}]

    m["pending"][user_key] = move
    if move == "必杀":
        m["rage"][user_key] = 0

    if m.get("bot"):
        _bot_take_turn(group_key, m)
    _save_matches()

    if len(m["pending"]) < 2:
        return [at, {"type": "text", "data": {"text": (
            f"\n🗡️ 你出招：{move}（已记录）\n等对方反制")}}]

    text = _settle_pending(group_key, m)
    segs = [at, {"type": "text", "data": {"text": "\n" + (text or "")}}]
    card = m.get("card")
    if isinstance(card, dict):
        segs.append({"type": "image", "data": {"pvp_card": card}})
    promo = m.get("promo")
    if isinstance(promo, dict):
        segs.append({"type": "image", "data": {"promo_card": promo}})
    return segs


async def flush_arena():
    """超时处理：60 秒没出招自动「守」，同一方累计 2 次判负。"""
    if bot.active_ws is None:
        return
    now = _t.time()
    for key, m in list(matches.items()):
        try:
            group_key = m.get("group")
            if now - float(m.get("deadline", 0) or 0) < 0:
                continue
            first = m["first"]
            other = _other(m, first)
            who = first if first not in m["pending"] else other
            m["warns"][who] = int(m["warns"].get(who, 0)) + 1
            m["pending"][who] = "守"
            if m["warns"][who] >= MAX_TIMEOUTS:
                # 判负前补齐双方出招：对手要是也没动，就一起按「守」结算
                for side in (m["a"], m["b"]):
                    m["pending"].setdefault(side, "守")
                pvp = _pvp()
                both = int(m["warns"].get(other, 0) or 0) >= MAX_TIMEOUTS
                ban_who = [s for s in (m["a"], m["b"]) if s != BOT_KEY] if both else [who]
                ban_who = [s for s in ban_who if s != BOT_KEY]
                notes = []
                for side in ban_who:
                    init_user(group_key, side)
                    user_data[group_key][side]["pvp禁赛直到"] = _t.time() + pvp.PVP_AFK_BAN
                    notes.append(f"⛔ {_nick(group_key, side, m)} 挂机判负，"
                                 f"PVP 禁赛 {max(1, pvp.PVP_AFK_BAN // 3600)} 小时，本局已结束")
                if ban_who:
                    save_data(user_data)
                ban_note = ("\n" + "\n".join(notes)) if notes else ""
                m["ban_at"] = [str(s) for s in ban_who]
                if both:
                    m["hp"][m["a"]] = 0
                    m["hp"][m["b"]] = 0
                    text = _resolve_round(group_key, m) + "\n" + _finish(
                        group_key, m, None, "双方都挂机超时，判平局") + ban_note
                else:
                    m["hp"][who] = 0
                    text = _resolve_round(group_key, m) + "\n" + _finish(
                        group_key, m, _other(m, who),
                        f"{_nick(group_key, who, m)} 超时 {MAX_TIMEOUTS} 次判负") + ban_note
                matches.pop(key, None)
                _save_matches()
                body = text
                card = m.get("card")
            else:
                if m.get("bot"):
                    _bot_take_turn(group_key, m)
                body = _settle_pending(group_key, m) or (
                    f"⏰ {_nick(group_key, who, m)} 超时，自动出「守」")
            segs = []
            for side in (m.get("ban_at") or []):
                segs.append({"type": "at", "data": {"qq": str(side)}})
            segs.append({"type": "text", "data": {"text": str(body)}})
            card = m.get("card")
            if isinstance(card, dict):
                segs.append({"type": "image", "data": {"pvp_card": card}})
            promo = m.get("promo")
            if isinstance(promo, dict):
                segs.append({"type": "image", "data": {"promo_card": promo}})
            await bot.send_with_delay(group_key, segs)
            await asyncio.sleep(0.3)
        except Exception as e:
            logger.warning(f"[PVP擂台] 超时处理失败：{type(e).__name__}: {e}")


_load_matches()
