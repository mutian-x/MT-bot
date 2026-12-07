# -*- coding: utf-8 -*-
"""PVP 擂台（重构版）

- 约战1 = 一局定胜负（双倍积分）
- 约战2 = 双倍积分（保护卡不生效）
- 下注金额同时作为每局随机种子（混入少量时间防作弊）
- 6个段位 + 连胜保护卡 + 段位变化通知
"""
import asyncio
import bot
from bot import *

_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t


def _pet_power(user):
    """PVP 用的战力：叠上携带灵宠加成（按 50% 折算，避免宠物喧宾夺主）。"""
    from plugins.pet import pet_carry_bonus
    from plugins.weapon import power as _base_power
    return int(_base_power(user) * (1 + pet_carry_bonus(user) * 0.5))

# ============ 常量 ============
# (段位名, 进入该段位所需积分)：越往上间隔越大，顶端更有含金量
RANKS = [
    ("见习", 0), ("懵懂", 100), ("初识", 250), ("老练", 450),
    ("高手", 700), ("大神", 1000), ("宗师", 1400), ("超神", 1900),
]
PVP_MIN_BET, PVP_MAX_BET = 1, 500
PVP_EXPIRE_SECONDS = 60
PVP_WINNER_RATE = 0.9
_PVP_WIN_QUIPS = [
    "这一局赢得漂亮，小穆已经开始怀疑人生。",
    "赌神附体，建议立刻去买彩票。",
    "骰子说：今天你是我爹。",
    "小穆默默把“再来一局”的按钮藏了起来。",
    "赢了铜币，输了人品，但人品可以再攒。",
]
_PVP_LOSE_QUIPS = [
    "小穆赢得毫无波澜，甚至有点想笑。",
    "骰子今天和你八字不合。",
    "你的铜币走得很安详，没有痛苦。",
    "输了不要紧，要紧的是你还想再输一次。",
    "小穆表示：承让，承让，主要是你让的。",
]
_PVP_DRAW_QUIPS = [
    "平局，双方都觉得自己亏了。",
    "骰子说：今天谁也不想得罪。",
    "打得很好，下次别打了。",
]
BET_FEE = 0.10          # 围观押宝：输方池抽 10% 进奖池
WIN_BASE = (30, 42)
LOSE_BASE = (28, 37)
DOUBLE = 2
MODE_SINGLE = 1     # 单倍积分局：一局定胜负，段位保护卡生效
MODE_DOUBLE = 2     # 双倍积分局：一局定胜负，段位保护卡不生效
MODE_PRACTICE = 3   # 练习局：不积分、不发连胜卡、押注照常、挂机照样禁赛
PVP_CARD_PRICE = 1          # 段位保护卡单价（钻石）
PVP_CARD_DAILY_MAX = 2      # 每日可购买张数
PVP_AFK_BAN = 3600          # 挂机判负禁赛时长（秒）
PROMO_DIAMOND = {           # 段位晋升奖励（同段位同赛季只发一次）
    "白银": 1, "黄金": 2, "铂金": 3, "钻石": 4,
    "大师": 6, "宗师": 8, "大神": 10, "超神": 12,
}


def pvp_ban_left(user):
    """剩余禁赛秒数；没被禁赛返回 0"""
    if not isinstance(user, dict):
        return 0
    try:
        until = float(user.get("pvp禁赛直到", 0) or 0)
    except (TypeError, ValueError):
        until = 0
    return max(0, int(until - _t.time()))


def _ban_text(label, left):
    minutes = max(1, (left + 59) // 60)
    return f"\n⛔ {label}因 PVP 挂机判负，禁赛中（还剩 {minutes} 分钟）"

PVP_PENDING_FILE = os.path.join(bot.DATA_DIR, "pvp_pending.json")


def _load_pending():
    """启动时加载进行中的约战；键是 (group, from, to) 元组的字符串形式"""
    raw = _load_json(PVP_PENDING_FILE, {})
    out = {}
    now = _t.time()
    for k, rec in raw.items():
        try:
            g, f, t = k.split("|", 2)
            # 过期的不恢复（让首次访问时自动退款）
            out[(g, f, t)] = rec
        except Exception:
            continue
    return out


def _save_pending():
    raw = {f"{g}|{f}|{t}": rec for (g, f, t), rec in pvp_pending.items()}
    _save_json(raw, PVP_PENDING_FILE)


pvp_pending = _load_pending()
# 正在进行比赛（BO3 等）中的玩家集合：{(group_key, user_key)}，防止并发约战
pvp_active = set()


def _pvp_active_key(group_key, user_key):
    return (str(group_key), str(user_key))


def _is_pvp_active(group_key, user_key):
    return _pvp_active_key(group_key, user_key) in pvp_active


def _lock_pvp(group_key, *user_keys):
    for uk in user_keys:
        pvp_active.add(_pvp_active_key(group_key, uk))


def _unlock_pvp(group_key, *user_keys):
    for uk in user_keys:
        pvp_active.discard(_pvp_active_key(group_key, uk))


def get_rank(score):
    score = max(0, int(score))
    name = RANKS[0][0]
    for rname, threshold in RANKS:
        if score >= threshold:
            name = rname
        else:
            break
    return name


def next_rank_info(score):
    """返回 (距离下一段位还差几分, 下一段位名)；已封顶返回 (0, None)"""
    score = max(0, int(score))
    for rname, threshold in RANKS:
        if score < threshold:
            return threshold - score, rname
    return 0, None


def _pvp_key(group_key, from_key, target_key):
    return (str(group_key), str(from_key), str(target_key))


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


def _pending_for_target(group_key, user_key):
    gk = str(group_key)
    uk = str(user_key)
    now = _t.time()
    result = []
    for (g, f, t), rec in list(pvp_pending.items()):
        if g != gk or t != uk:
            continue
        if now - rec["time"] > PVP_EXPIRE_SECONDS:
            _refund_and_remove((g, f, t))
            continue
        result.append((f, rec))
    return result


def _pending_from_or_to(group_key, user_key):
    gk = str(group_key)
    uk = str(user_key)
    # 进行中的比赛也算占用
    if _is_pvp_active(gk, uk):
        return ("__active__", "__active__", {"amount": 0, "mode": 0, "time": _t.time(), "from_nick": ""})
    now = _t.time()
    for (g, f, t), rec in list(pvp_pending.items()):
        if g != gk:
            continue
        if now - rec["time"] > PVP_EXPIRE_SECONDS:
            _refund_and_remove((g, f, t))
            continue
        if f == uk or t == uk:
            return (f, t, rec)
    return None


def _parse_bet(clean):
    """从指令文本取押注：先剥掉「约战/对战/单挑 + 模式数字」，避免把模式当押注"""
    mm = re.match(r"^(?:约战|对战|单挑)\s*([123])?", clean or "")
    body = clean[mm.end():] if mm else (clean or "")
    m = re.search(r"(\d+)\s*$", body)
    return int(m.group(1)) if m else 0


def _refund_and_remove(key):
    rec = pvp_pending.pop(key, None)
    if not rec:
        return
    _save_pending()
    group_key, from_key, target_key = key
    amount = rec["amount"]
    init_user(group_key, from_key)
    init_user(group_key, target_key)
    me = user_data[group_key][from_key]
    opp = user_data[group_key][target_key]
    me["铜币"] = me.get("铜币", 0) + amount
    opp["铜币"] = opp.get("铜币", 0) + amount
    save_data(user_data)
    _refund_bets(group_key, rec)


def _refund_bets(group_key, rec):
    """约战取消/过期时，把围观押宝全额退回；返回退款总额"""
    bets = rec.get("押注") if isinstance(rec.get("押注"), dict) else {}
    total = 0
    for side in ("攻", "守"):
        for uk, amt in (bets.get(side) or {}).items():
            amt = int(amt or 0)
            if amt <= 0:
                continue
            init_user(group_key, str(uk))
            u = user_data[group_key][str(uk)]
            u["铜币"] = int(u.get("铜币", 0) or 0) + amt
            total += amt
    if total > 0:
        save_data(user_data)
    return total


def _settle_bets(group_key, rec, winner_side):
    """押宝结算；winner_side 为 '攻'/'守'，平局传 None（全额退回）"""
    if not isinstance(rec, dict):
        return ""
    bets = rec.get("押注") if isinstance(rec.get("押注"), dict) else {}
    pools = {"攻": {}, "守": {}}
    for side in pools:
        for uk, amt in (bets.get(side) or {}).items():
            amt = int(amt or 0)
            if amt > 0:
                pools[side][str(uk)] = amt
    if not pools["攻"] and not pools["守"]:
        return ""
    if winner_side not in ("攻", "守") or not pools[winner_side]:
        total = _refund_bets(group_key, rec)
        return f"\n🎲 押宝退款：共退回 {total} 铜币"

    win = pools[winner_side]
    lose = pools["守" if winner_side == "攻" else "攻"]
    win_pool = sum(win.values())
    lose_pool = sum(lose.values())
    fee = int(lose_pool * BET_FEE)
    prize = lose_pool - fee
    if fee > 0:
        from plugins.games import _add_jackpot
        _add_jackpot(group_key, fee)

    paid = 0
    for uk, amt in win.items():
        gain = amt + prize * amt // win_pool
        init_user(group_key, uk)
        u = user_data[group_key][uk]
        u["铜币"] = int(u.get("铜币", 0) or 0) + gain
        paid += gain
    save_data(user_data)
    return (f"\n🎲 押宝结算：{winner_side}方 {len(win)} 人押中，"
            f"共分 {paid} 铜币（抽成 {fee} 进奖池）")


def _pvp_power_bonus(my_power, opp_power):
    """战力加成按双方差距给：高出对手50%以上 +2，高出15%以上 +1，差不多不加"""
    if opp_power <= 0:
        return 2 if my_power > 0 else 0
    if my_power >= opp_power * 1.5:
        return 2
    if my_power >= opp_power * 1.15:
        return 1
    return 0


def _luck_dice(rnd, luck):
    """掷一颗受运势影响的骰子：正运概率重掷取大，负运概率重掷取小"""
    d = rnd.randint(1, 6)
    if luck > 0 and d < 6:
        # 正运气：以 luck*4% 概率重掷并取较大值（提拉，不直接加成）
        if rnd.random() * 100 < luck * 4:
            d = max(d, rnd.randint(1, 6))
    elif luck < 0 and d > 2:
        # 负运气：以 |luck|*4% 概率重掷并取较小值（压低，2 兜底）
        if rnd.random() * 100 < -luck * 4:
            d = max(2, min(d, rnd.randint(1, 6)))
    return d


def _pvp_roll(user, seed_mix=0, opp_power=0):
    seed_val = _pet_power(user) * 1000 + seed_mix + int(_t.time() * 1000) % 1000003
    rnd = random.Random(seed_val)
    luck = _get_luck(user)
    dice = [_luck_dice(rnd, luck) for _ in range(3)]
    # 战力只给最多 2 点的骰子加成，不直接加入总分（防止战力碾压）
    power_bonus = _pvp_power_bonus(_pet_power(user), opp_power)
    return dice, sum(dice) + power_bonus, power_bonus


def _apply_score_change(user, delta, mode_flag):
    base = delta  # 正数加，负数减
    mult = DOUBLE if mode_flag == MODE_DOUBLE else 1
    real = int(base * mult)
    user["pvp积分"] = max(0, int(user.get("pvp积分", 0)) + real)
    old_rank = get_rank(int(user.get("pvp积分", 0)) - real)
    new_rank = get_rank(user["pvp积分"])
    rank_changed = old_rank != new_rank and real != 0
    return real, rank_changed, old_rank, new_rank


def _would_drop_rank(user, real):
    """扣完这一局会不会掉段（real 是负数）"""
    if real >= 0:
        return False
    cur = int(user.get("pvp积分", 0))
    return get_rank(max(0, cur + real)) != get_rank(cur)


def _bump_match_stat(user, won):
    """本赛季场次/胜场（赛季结算清空）；累计场次由 bump_pvp_count 维护"""
    user["pvp赛季场次"] = int(user.get("pvp赛季场次", 0) or 0) + 1
    if won:
        user["pvp胜场"] = int(user.get("pvp胜场", 0) or 0) + 1
        user["pvp赛季胜场"] = int(user.get("pvp赛季胜场", 0) or 0) + 1


def _handle_consequence(user, mode_flag, did_win, allow_card=True):
    msgs = []
    is_double = mode_flag == MODE_DOUBLE
    if did_win:
        base = random.randint(*WIN_BASE)
        real, rank_changed, old_rank, new_rank = _apply_score_change(user, base, mode_flag)
        streak = int(user.get("pvp连胜", 0)) + 1
        user["pvp连胜"] = streak
        msgs.append(f"🏆 胜 +{real}分")
        if streak >= 3 and allow_card:
            user["段位保护卡"] = int(user.get("段位保护卡", 0)) + 1
            msgs.append("🔥 连胜3局！段位保护卡 ×1（只在单倍局掉段时自动生效）")
            user["pvp连胜"] = 0
        if rank_changed:
            season = _current_week_tag()
            store = user.get("pvp晋升记录")
            store = store if isinstance(store, dict) else {}
            done = store.get(season)
            done = done if isinstance(done, list) else []
            if new_rank not in done:
                done.append(new_rank)
                store[season] = done
                # 只留最近 3 个赛季，避免存档无限膨胀
                for old_season in list(store)[:-3]:
                    store.pop(old_season, None)
                user["pvp晋升记录"] = store
                dia = PROMO_DIAMOND.get(new_rank, 2)
                user["钻石"] = int(user.get("钻石", 0)) + dia
                user["pvp待播晋升"] = {
                    "旧段位": old_rank, "新段位": new_rank,
                    "积分": int(user.get("pvp积分", 0)),
                    "赛季": season, "奖励": f"钻石 ×{dia}",
                }
                msgs.append(f"🎖️ 段位变化：{old_rank} → {new_rank}　晋升奖励 钻石 ×{dia}")
            else:
                msgs.append(f"🎖️ 段位变化：{old_rank} → {new_rank}（该段位本赛季奖励已领）")
    else:
        user["pvp连胜"] = 0
        base = -random.randint(*LOSE_BASE)
        mult = DOUBLE if is_double else 1
        real = int(base * mult)
        # 保护卡只在单倍局、且这一局真的会掉段时才自动消耗
        if (not is_double and int(user.get("段位保护卡", 0) or 0) > 0
                and _would_drop_rank(user, real)):
            user["段位保护卡"] = int(user.get("段位保护卡", 0)) - 1
            msgs.append(f"🛡️ 段位保护卡生效！本局不掉段（不扣分，剩 {user['段位保护卡']} 张）")
        else:
            real, rank_changed, old_rank, new_rank = _apply_score_change(user, base, mode_flag)
            msgs.append(f"💀 败 {real}分")
            if rank_changed:
                msgs.append(f"📉 段位变化：{old_rank} → {new_rank}")
    _bump_match_stat(user, did_win)
    # 周任务 PVP 计数：每打一场（无论胜负）都累计
    week_msg = bump_pvp_count(user)
    if week_msg:
        msgs.append(week_msg)
    return msgs


# ============ 约战 ============
# ============ 人机对战（约战@机器人） ============
BOT_POWER = 10 ** 9   # 机器人战力视为无限：它恒定 +2 加成，玩家永远拿不到加成


def _bot_roll(luck=0):
    """机器人的骰子：与玩家相同的运势加成 + 恒定 +2 战力加成"""
    dice = [_luck_dice(random, luck) for _ in range(3)]
    return dice, sum(dice) + 2


def _bot_dice_text(my_dice, my_score, my_pb, bot_dice, bot_score):
    return (f"你的骰子：{'+'.join(map(str, my_dice))}={sum(my_dice)}"
            f" 战力加成 +{my_pb}\n"
            f"小穆骰子：{'+'.join(map(str, bot_dice))}={sum(bot_dice)}"
            f" 战力加成 +2\n"
            f"合计：你 {my_score} vs {bot_score} 小穆")


async def _pvp_vs_bot(ctx, group_key, user_key, mode):
    """约战机器人：即时开打，无需接受；机器人货币无限，输掉的押注直接销毁"""
    init_user(group_key, user_key)
    me = user_data[group_key][user_key]

    if is_dead_today(me):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n💀 你今天已阵亡，明天再约"
                    "\n💡 有还魂丹就发【复活】，没有就花 2 钻石复活"
                    "（每复活一次翻倍），也能找有丹的人【复活@你】")}}]
    from plugins.bank import loan_active
    if loan_active(me):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 贷款未还清前不能打 PVP\n先发【还债】结清贷款")}}]
    if _pending_from_or_to(group_key, user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你已有一个待处理的约战，请先接受或拒绝"}}]

    clean = re.sub(r"\[CQ:.*?\]", "", ctx.raw_message).strip()
    # 不写金额＝无押注人机局（只算积分），写金额才是带押注
    amount = _parse_bet(clean)
    if amount > 0 and amount < PVP_MIN_BET:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n押注至少 {PVP_MIN_BET} 铜币（不加数字＝无押注）")}}]
    if amount > 0 and me["铜币"] < amount:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你只有 {me['铜币']} 铜币"}}]

    if amount > 0:
        me["铜币"] -= amount
    # 携带位灵宠助战：每场约战算一次“灵宠出力”，60% 亲密 +1
    from plugins.pet import pet_bond_roll
    pet_bond_roll(me, "携带")
    save_data(user_data)
    from plugins import arena as _arena
    return await _arena.start_match(group_key, user_key, None, amount, {},
                                    double=(mode == MODE_DOUBLE), bot_side=True,
                                    practice=(mode == MODE_PRACTICE))


async def _bot_single(ctx, group_key, user_key, amount, double=False):
    me = user_data[group_key][user_key]
    luck = _get_luck(me)
    my_dice, my_score, my_pb = _pvp_roll(me, amount, BOT_POWER)
    bot_dice, bot_score = _bot_roll(luck)
    dice_text = _bot_dice_text(my_dice, my_score, my_pb, bot_dice, bot_score)

    if my_score == bot_score:
        me["铜币"] += amount
        save_data(user_data)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n⚔️ 人机对战 · 势均力敌！\n{dice_text}\n🤝 平局，押注退回\n"
                    f"💬 {random.choice(_PVP_DRAW_QUIPS)}")}}]

    win_amount = int(amount * 2 * PVP_WINNER_RATE)
    mode_flag = MODE_DOUBLE if double else MODE_SINGLE
    if my_score > bot_score:
        me["铜币"] += win_amount      # 机器人货币无限，直接赔付
        bump_ach(me, "PVP胜场")
        me_msgs = _handle_consequence(me, mode_flag, True)
        result = f"🏆 你赢了！拿走 {win_amount} 铜币\n💬 {random.choice(_PVP_WIN_QUIPS)}"
    else:
        from plugins.games import _add_jackpot
        _add_jackpot(group_key, amount)   # 玩家输掉的押注进奖池
        me_msgs = _handle_consequence(me, mode_flag, False)
        result = f"🤖 小穆赢了，你的 {amount} 铜币进入奖池\n💬 {random.choice(_PVP_LOSE_QUIPS)}"
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n⚔️ 人机对战（{'双倍积分' if double else '单倍积分'}）⚔️\n{dice_text}\n\n{result}\n"
                f"━━━ 你的结算 ━━━\n{'｜'.join(me_msgs)}")}}]


@zz_command(r"^(?:约战|对战|单挑)(?:([123])\s*)?")
async def pvp_challenge(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    mode_match = ctx.match.group(1)
    mode = int(mode_match) if mode_match else MODE_SINGLE   # 默认单倍局
    target = get_at_qq(ctx)

    if not target:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n约战/对战/单挑要 @ 一个人\n"
                    "例：对战@小明（不押注） 或 约战2@小明 200")}}]
    if str(target) == str(user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n自己打自己可不行"}}]
    # 挂机判负禁赛：禁赛期间不能发起/参与 PVP
    my_ban = pvp_ban_left(user_data.get(group_key, {}).get(user_key))
    if my_ban:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": _ban_text("你", my_ban)}}]
    # 约战机器人：即时开打
    if str(target) == str(ctx.self_id):
        return await _pvp_vs_bot(ctx, group_key, user_key, mode)

    init_user(group_key, user_key)
    init_user(group_key, target)
    me = user_data[group_key][user_key]
    opp = user_data[group_key][target]
    opp_ban = pvp_ban_left(opp)
    if opp_ban:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": _ban_text("对方", opp_ban)}}]

    if is_dead_today(me) and is_dead_today(opp):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n💀 你们两个今天都阵亡了"}}]
    if is_dead_today(me):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n💀 你今天已阵亡，明天再约"
                    "\n💡 有还魂丹就发【复活】，没有就花 2 钻石复活"
                    "（每复活一次翻倍），也能找有丹的人【复活@你】")}}]
    if is_dead_today(opp):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n对方今天已阵亡（可以让有还魂丹的人【复活@对方】）")}}]

    from plugins.bank import loan_active
    if loan_active(me) or loan_active(opp):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 贷款未还清前不能打 PVP\n先发【还债】结清贷款")}}]

    my_pending = _pending_from_or_to(group_key, user_key)
    if my_pending:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你已有一个待处理的约战，请先接受或拒绝"}}]

    target_pending = _pending_from_or_to(group_key, target)
    if target_pending:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n对方已有约战/对局待处理，请稍后"}}]

    clean = re.sub(r"\[CQ:.*?\]", "", ctx.raw_message).strip()
    is_arena = clean.startswith("约战") or clean.startswith("单挑")
    amount = _parse_bet(clean)
    # 对战@某人 不写押注：直接开一局明牌擂台（不冻结铜币，只结算积分）
    if amount <= 0 and not is_arena:
        from plugins.pet import pet_bond_roll
        pet_bond_roll(me, "携带")
        pet_bond_roll(opp, "携带")
        save_data(user_data)
        from plugins import arena as _arena
        return await _arena.start_match(group_key, user_key, str(target), 0, {},
                                        double=(mode == MODE_DOUBLE),
                                        practice=(mode == MODE_PRACTICE))

    if amount > 0 and amount < PVP_MIN_BET:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n押注至少 {PVP_MIN_BET} 铜币（不写数字＝无押注）"}}]

    if amount > 0:
        if me["铜币"] < amount:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": f"\n你只有 {me['铜币']} 铜币"}}]
        if opp["铜币"] < amount:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": f"\n对方只有 {opp['铜币']} 铜币"}}]
        me["铜币"] -= amount
        opp["铜币"] -= amount
        save_data(user_data)

    if mode == MODE_PRACTICE:
        mode_label = "练习局（不计分、不发卡，押注照常）"
    elif mode == MODE_DOUBLE:
        mode_label = "双倍积分（保护卡不生效）"
    else:
        mode_label = "普通积分（保护卡生效）"
    key = _pvp_key(group_key, user_key, target)
    pvp_pending[key] = {
        "from": user_key,
        "from_nick": ctx.nickname,
        "amount": amount,
        "mode": mode,
        "time": _t.time(),
    }
    _save_pending()
    bet_line = (f"押注：{amount} 铜币／每方（已冻结）" if amount > 0
                else "押注：无（只算积分，不扣铜币）")
    return [
        {"type": "at", "data": {"qq": user_key}},
        {"type": "text", "data": {"text": f" 向 "}},
        {"type": "at", "data": {"qq": target}},
        {"type": "text", "data": {"text": (
            f"\n发起{'单挑' if clean.startswith('单挑') else '约战'}！【明牌擂台 · {mode_label}】\n"
            f"{bet_line}\n"
            f"⏳ 对方 {PVP_EXPIRE_SECONDS} 秒内发【接受】应战，或【拒绝】")}}
    ]


# ============ 接受（模式1：直接打1局；模式2：连打3局） ============
@zc_command("接受", "应战")
async def pvp_accept(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)

    pendings = _pending_for_target(group_key, user_key)
    if not pendings:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n没有人向你约战"}}]

    from_key, rec = pendings[0]
    amount = rec["amount"]
    mode = rec.get("mode", 1)
    init_user(group_key, from_key)
    init_user(group_key, user_key)
    me = user_data[group_key][user_key]
    opp = user_data[group_key][from_key]

    my_ban = pvp_ban_left(me)
    if my_ban:
        _refund_and_remove(_pvp_key(group_key, from_key, user_key))
        save_data(user_data)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    _ban_text("你", my_ban) + "\n约战已取消")}}]

    opp_ban = pvp_ban_left(opp)
    if opp_ban:
        _refund_and_remove(_pvp_key(group_key, from_key, user_key))
        save_data(user_data)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    _ban_text("对方", opp_ban) + "\n约战已取消")}}]

    if is_dead_today(me):
        _refund_and_remove(_pvp_key(group_key, from_key, user_key))
        save_data(user_data)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n💀 你今天已阵亡，押注已退回"}}]
    if is_dead_today(opp):
        _refund_and_remove(_pvp_key(group_key, from_key, user_key))
        save_data(user_data)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n对方已阵亡，约战取消，押注已退回"}}]

    from plugins.bank import loan_active
    if loan_active(me) or loan_active(opp):
        _refund_and_remove(_pvp_key(group_key, from_key, user_key))
        save_data(user_data)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 贷款未还清前不能打 PVP，约战取消、押注已退回\n"
                    "先发【还债】结清贷款")}}]

    pvp_pending.pop(_pvp_key(group_key, from_key, user_key), None)
    _save_pending()

    init_user(group_key, from_key)
    init_user(group_key, user_key)
    from plugins import arena as _arena
    res = await _arena.start_match(group_key, from_key, user_key, amount, rec,
                                   double=(mode == MODE_DOUBLE),
                                   practice=(mode == MODE_PRACTICE))
    # 开局失败（有人还在别的对局里）：退回押注，别让钱卡住
    if _arena._key(group_key, from_key, user_key) not in _arena.matches:
        if amount > 0:
            user_data[group_key][from_key]["铜币"] += amount
            user_data[group_key][user_key]["铜币"] += amount
            save_data(user_data)
            res.append({"type": "text", "data": {"text": "\n押注已退回双方，等这局打完再约"}})
    return res


async def _play_single(group_key, from_key, to_key, amount, rec=None, double=False):
    init_user(group_key, from_key)
    init_user(group_key, to_key)
    me = user_data[group_key][to_key]
    opp = user_data[group_key][from_key]
    _lock_pvp(group_key, from_key, to_key)
    try:
        return await _play_single_inner(group_key, from_key, to_key, amount, rec, double)
    finally:
        _unlock_pvp(group_key, from_key, to_key)


async def _play_single_inner(group_key, from_key, to_key, amount, rec=None, double=False):
    me = user_data[group_key][to_key]
    opp = user_data[group_key][from_key]

    my_dice, my_score, my_pb = _pvp_roll(me, amount, _pet_power(opp))
    opp_dice, opp_score, opp_pb = _pvp_roll(opp, amount + 1, _pet_power(me))

    dice_text = (f"你的骰子：{'+'.join(map(str, my_dice))}={sum(my_dice)}"
                 f" 战力加成 +{my_pb}\n"
                 f"对方骰子：{'+'.join(map(str, opp_dice))}={sum(opp_dice)}"
                 f" 战力加成 +{opp_pb}\n"
                 f"合计：你 {my_score} vs {opp_score} 对方")

    if my_score == opp_score:
        bet_line = _settle_bets(group_key, rec, None)
        tie_tail = "押注互不扣除" if amount > 0 else "无押注，只算积分"
        me["铜币"] += amount
        opp["铜币"] += amount
        save_data(user_data)
        return [{"type": "at", "data": {"qq": to_key}},
                {"type": "text", "data": {"text": (
                    f"\n⚔️ 一局定胜负 · 势均力敌！\n{dice_text}\n"
                    f"🤝 平局，{tie_tail}{bet_line}")}}]

    bet_line = _settle_bets(group_key, rec,
                            "守" if my_score > opp_score else "攻")
    pot = amount * 2
    win_amount = int(pot * PVP_WINNER_RATE)
    lost_tax = pot - win_amount

    mode_flag = MODE_DOUBLE if double else MODE_SINGLE
    if my_score > opp_score:
        me["铜币"] += win_amount
        bump_ach(me, "PVP胜场")
        win_at = {"type": "at", "data": {"qq": to_key}}
        me_msgs = _handle_consequence(me, mode_flag, True)
        opp_msgs = _handle_consequence(opp, mode_flag, False)
    else:
        opp["铜币"] += win_amount
        bump_ach(opp, "PVP胜场")
        win_at = {"type": "at", "data": {"qq": from_key}}
        me_msgs = _handle_consequence(me, mode_flag, False)
        opp_msgs = _handle_consequence(opp, mode_flag, True)

    save_data(user_data)
    if amount > 0:
        reward_text = f"\n拿走 {win_amount} 铜币（手续费 {lost_tax}）{bet_line}\n"
    else:
        reward_text = "\n🎯 无押注对战，只结算积分\n"
    body_text = (
        reward_text +
        f"━━━ 你的结算 ━━━\n{'｜'.join(me_msgs)}\n"
        f"━━━ 对方结算 ━━━\n{'｜'.join(opp_msgs)}"
    )
    return [
        {"type": "at", "data": {"qq": to_key}},
        {"type": "text", "data": {"text": (
            f"\n⚔️ PVP 一局定胜负（{'双倍积分' if double else '单倍积分'}）⚔️\n{dice_text}\n\n🏆 胜者：")}},
        win_at,
        {"type": "text", "data": {"text": body_text}}
    ]


# ============ 拒绝 ============
@zc_command("拒绝", "不接受")
async def pvp_decline(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)

    pendings = _pending_for_target(group_key, user_key)
    if not pendings:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n没有人向你约战"}}]

    from_key, rec = pendings[0]
    _refund_and_remove(_pvp_key(group_key, from_key, user_key))
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n已拒绝「{rec['from_nick']}」的约战\n"
                + (f"押注 {rec['amount']} 铜币已退回双方" if rec["amount"] > 0
                   else "无押注约战已取消"))}}]


# ============ 约战超时提醒 ============
async def flush_expired_challenges():
    """约战超时：自动退款并 @ 双方提醒（由 20 秒循环调用）"""
    if bot.active_ws is None:
        return
    now = _t.time()
    expired = [(k, r) for k, r in list(pvp_pending.items())
               if now - float(r.get("time", 0) or 0) > PVP_EXPIRE_SECONDS]
    for key, _old in expired:
        rec = pvp_pending.get(key)
        if not rec:
            continue
        if _t.time() - float(rec.get("time", 0) or 0) <= PVP_EXPIRE_SECONDS:
            continue
        g, f, t = key
        f_nick = rec.get("from_nick") or str(f)
        t_nick = user_data.get(str(g), {}).get(str(t), {}).get("昵称") or str(t)
        amount = int(rec.get("amount", 0) or 0)
        _refund_and_remove(key)
        try:
            await call_api(bot.active_ws, "send_group_msg", {
                "group_id": int(g),
                "message": [
                    {"type": "at", "data": {"qq": str(f)}},
                    {"type": "text", "data": {"text": " "}},
                    {"type": "at", "data": {"qq": str(t)}},
                    {"type": "text", "data": {"text": (
                        f"\n⏰ 约战超时：{PVP_EXPIRE_SECONDS} 秒内无人应战，双方无事发生\n"
                        + (f"押注 {amount} 铜币已退回双方" if amount > 0
                           else "无押注约战已取消，不扣分"))}},
                ],
            })
            await asyncio.sleep(0.3)
        except Exception as e:
            logger.warning(f"[PVP] 超时提醒发送失败：{type(e).__name__}: {e}")


# ============ PVP 擂台面板 ============
@zc_command("pvp擂台", "PVP擂台", "擂台", "pvp", "PVP")
async def pvp_arena(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    me = user_data[group_key][user_key]
    my_score = int(me.get("pvp积分", 0))
    my_rank = get_rank(my_score)
    need, nxt = next_rank_info(my_score)
    progress = f"（距{nxt}还差{need}分）" if nxt else "（已达最高段位）"

    now = _t.time()
    for k in list(pvp_pending.keys()):
        if now - pvp_pending[k]["time"] > PVP_EXPIRE_SECONDS:
            _refund_and_remove(k)
    save_data(user_data)

    rank_board = sorted(user_data[group_key].items(),
                        key=lambda kv: int(kv[1].get("pvp积分", 0)), reverse=True)[:5]
    rank_lines = []
    for i, (k, u) in enumerate(rank_board, 1):
        rank_lines.append(f"  {i}. {u.get('昵称') or k}｜{get_rank(int(u.get('pvp积分', 0)))} {int(u.get('pvp积分', 0))}分\n")

    season_n = int(me.get("pvp赛季场次", 0) or 0)
    season_w = int(me.get("pvp赛季胜场", 0) or 0)
    season_rate = f"{season_w * 100 // season_n}%" if season_n else "—"
    total_n = int(me.get("pvp场次", 0) or 0)

    return [
        {"type": "at", "data": {"qq": user_key}},
        {"type": "text", "data": {"text": (
            qq_t("PVP擂台") + "\n"
            f"🎖️ 你的段位：{my_rank}｜{my_score}分{progress}\n"
            f"📊 本赛季：{season_n} 场｜胜率 {season_rate}（累计 {total_n} 场）\n"
            f"🔥 连胜：{int(me.get('pvp连胜', 0))}\n"
            f"🛡️ 段位保护卡：{int(me.get('段位保护卡', 0))} 张\n"
            "\n🏅 本群段位榜：\n" + ("".join(rank_lines) or "  暂无\n") +
            qq_f() +
            "🎲 怎么打：\n"
            "  约战@某人 / 单挑@某人 / 对战@某人 → 普通积分，保护卡生效\n"
            "  对战2@某人 → 双倍积分，保护卡不生效\n"
            "  对战3@某人 → 练习局：不计分、不发卡，押注照常\n"
            f"  想押铜币就加数字（≥{PVP_MIN_BET}，无上限），例：对战2@小明 100\n"
            "\n⚔️ 怎么打（明牌擂台）：\n"
            "  约战 → 对方【接受】→ 系统公布双方完全相同的面板（80 血、3 怒、5 回合）\n"
            "  单挑@某人 → 无押注约战，对方【接受】后开打\n"
            "  每回合先手方发【攻/破/守/蓄/必杀】，后手方看完再出\n"
            "  先手盲中克制不花怒；后手反制要扣 1 怒；被克的一方下回合受伤 +30%\n"
            "  克制：攻>蓄｜蓄>守｜守>破｜破>攻；蓄 +2 怒、下次×1.8；必杀 40 伤,需3 怒\n"
            "  60 秒不出招自动「守」，同一人累计 2 次判负，挂机输禁赛 1 小时\n"
            "  对局内不继承装备/灵宠/天赋/五行，机器人也不加属性，只靠判断\n"
            "  段位：见习 0 → 懵懂 100 → 初识 250 → 老练 450 → 高手 700 → 大神 1000 → 宗师 1400 → 超神 1900"
        )}}
    ]


# ============ 购买段位保护卡 ============
@zz_command(r"^购买\s*(\d*)\s*段位保护卡\s*(\d+)?$")
async def buy_rank_card(ctx):
    """用钻石买段位保护卡（失败时自动挡掉一次扣分）"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    g1 = ctx.match.group(1) or ""
    g2 = ctx.match.group(2) or ""
    n = max(1, int(g1 or g2 or 1))

    today = today_str()
    rec = user.get("保护卡购买")
    if not isinstance(rec, dict) or rec.get("日期") != today:
        rec = {"日期": today, "数量": 0}
    bought = int(rec.get("数量", 0) or 0)
    if bought + n > PVP_CARD_DAILY_MAX:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n今日限购 {PVP_CARD_DAILY_MAX} 张，你已买 {bought} 张")}}]

    cost = n * PVP_CARD_PRICE
    if int(user.get("钻石", 0)) < cost:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n钻石不足：需要 {cost}，你有 {user.get('钻石', 0)}")}}]
    user["钻石"] = int(user["钻石"]) - cost
    user["段位保护卡"] = int(user.get("段位保护卡", 0)) + n
    rec["数量"] = bought + n
    user["保护卡购买"] = rec
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🛡️ 购买成功：段位保护卡 ×{n}，花费 💎{cost}\n"
                f"当前持有：{user['段位保护卡']} 张"
                f"（今日已买 {rec['数量']}/{PVP_CARD_DAILY_MAX}）\n"
                "输掉会掉段时自动消耗一张，本局不扣分（只在单倍积分局生效）")}}]


def bump_pvp_count(user):
    """PVP结束时调用，累计场次"""
    user["pvp场次"] = int(user.get("pvp场次", 0)) + 1
    today = today_str()
    if user.get("pvp活跃日期") != today:
        user["pvp活跃日期"] = today
        user["pvp今日场次"] = 0
    user["pvp今日场次"] = int(user.get("pvp今日场次", 0) or 0) + 1
    msg = bot.bump_week(user, "PVP")
    newbie = bot.bump_newbie_task(user, "PVP")
    if newbie:
        msg = (msg or "") + "\n" + newbie
    return msg


# ============ 赛季结算 ============
SEASON_CHEST_BY_RANK = (5, 4, 3, 2, 1)   # 第1~5名额外装备宝箱


def _season_reward_by_rank(rank_idx, score):
    """根据排名给奖励字典，rank_idx 从 0 开始（0=第1名）；两周赛季，奖励比周赛高一档"""
    if rank_idx == 0:
        rw = {"钻石": 60 + score // 40, "灵宠令": 3}
    elif rank_idx == 1:
        rw = {"钻石": 35 + score // 60, "灵宠令": 2}
    elif rank_idx == 2:
        rw = {"钻石": 20, "灵宠令": 2, "金币": 300}
    elif rank_idx == 3:
        rw = {"钻石": 12, "灵宠令": 1, "金币": 240}
    elif rank_idx == 4:
        rw = {"钻石": 8, "金币": 200}
    elif rank_idx < 10:
        rw = {"钻石": 5, "金币": 150}
    elif rank_idx < 20:
        rw = {"钻石": 2, "金币": 120}
    else:
        rw = {"金币": 100}
    if rank_idx < len(SEASON_CHEST_BY_RANK):
        rw["宝箱"] = SEASON_CHEST_BY_RANK[rank_idx]
    return rw


def _current_week_tag():
    """双周赛季标记 'YYYY-Bxx'：每两周合一个赛季（iso 周数两两合并）"""
    today = datetime.now()
    iso = today.isocalendar()
    return f"{iso[0]}-B{(iso[1] + 1) // 2:02d}"


async def settle_season():
    """赛季结算：遍历所有群，按PVP积分排名发奖励，积分分级衰减（不发放称号）"""
    week_tag = _current_week_tag()
    all_results = []

    for gk, cfg in list(group_config.items()):
        if cfg.get("赛季结算周") == week_tag:
            continue
        if not group_online(gk):
            cfg["赛季结算周"] = week_tag  # 关机群：跳过消息，但赛季仍标记，下次开机也不补发
            continue

        users = user_data.get(gk, {})
        participants = []
        for uk, u in users.items():
            if int(u.get("pvp赛季场次", 0)) > 0:
                participants.append((uk, u))
        if not participants:
            cfg["赛季结算周"] = week_tag
            continue

        participants.sort(key=lambda kv: int(kv[1].get("pvp积分", 0)), reverse=True)

        lines = [qq_t("赛季结算"),
                 f"📅 {week_tag}\n"]
        rows = []

        for rank_idx, (uk, u) in enumerate(participants):
            score = int(u.get("pvp积分", 0))
            sess_n = int(u.get("pvp赛季场次", 0) or 0)
            sess_w = int(u.get("pvp赛季胜场", 0) or 0)
            old_rank = get_rank(score)

            rw = _season_reward_by_rank(rank_idx, score)
            for cur, amt in rw.items():
                u[cur] = int(u.get(cur, 0)) + amt

            if old_rank == "超神":
                decay = 250
            elif old_rank == "大神":
                decay = 150
            else:
                decay = 80
            score_after = max(0, score - decay)
            u["pvp积分"] = score_after
            u["pvp连胜"] = 0
            u["pvp赛季场次"] = 0   # 本赛季计数清零（累计场次保留）
            u["pvp赛季胜场"] = 0

            new_rank = get_rank(score_after)
            u["pvp段位"] = new_rank

            rank_medal = ["🥇", "🥈", "🥉"][rank_idx] if rank_idx < 3 else f"{rank_idx + 1}."
            from plugins.achievements import titled_name
            nick = titled_name(gk, uk, u.get("昵称") or uk)
            rw_text = "，".join(f"+{amt}{cur}" for cur, amt in rw.items())
            lines.append(f"{rank_medal} {nick}  {old_rank}（{score}分）→ {new_rank}（{score_after}分）  {rw_text}")
            rows.append({
                "名次": rank_idx + 1, "昵称": nick, "段位": old_rank,
                "积分": score, "场次": sess_n, "胜场": sess_w,
            })

        lines.append(f"\n共 {len(participants)} 人参赛")
        lines.append("积分规则：超神 -250，大神 -150，其余 -80")
        cfg["赛季结算周"] = week_tag

        save_data(user_data)
        save_group(group_config)
        all_results.append((gk, "\n".join(lines), rows))

    # 机器人不在线：把待播报消息暂存到 cfg，下次在线时补发（连卡片一起存）
    if bot.active_ws is None:
        for gk, msg, _rows in all_results:
            cfg = group_config.get(gk)
            if cfg is not None:
                pend = cfg.setdefault("待播赛季结算", [])
                pend.append({"text": msg, "rows": _rows, "season": week_tag})
        if all_results:
            save_group(group_config)
        return

    for gk, msg, rows in all_results:
        try:
            segs = [{"type": "text", "data": {"text": msg}}]
            if rows:
                segs.append({"type": "image", "data": {"season_card": {
                    "赛季": week_tag,
                    "时间": datetime.now().strftime("%Y-%m-%d"),
                    "榜单": rows[:15],
                    "参赛人数": len(rows),
                    "规则": "积分衰减：超神 -250 / 大神 -150 / 其余 -80",
                }}})
            await bot.send_with_delay(gk, segs)
            await asyncio.sleep(0.3)
        except Exception as e:
            logger.warning(f"[赛季] 群 {gk} 发送失败：{e}")
            # 发送失败也暂存，等下次补发
            cfg = group_config.get(gk)
            if cfg is not None:
                pend = cfg.setdefault("待播赛季结算", [])
                pend.append({"text": msg, "rows": rows, "season": week_tag})
                save_group(group_config)


async def flush_pending_season_msgs():
    """机器人上线时调用：补发积压的赛季结算播报（跳过关机群）"""
    if bot.active_ws is None:
        return
    for gk, cfg in list(group_config.items()):
        pend = cfg.get("待播赛季结算")
        if not pend:
            continue
        if not group_online(gk):
            continue
        for item in pend:
            try:
                if isinstance(item, dict):
                    text = str(item.get("text") or "")
                    rows = item.get("rows") or []
                    segs = [{"type": "text", "data": {"text": text}}]
                    if rows:
                        segs.append({"type": "image", "data": {"season_card": {
                            "赛季": item.get("season") or "",
                            "时间": datetime.now().strftime("%Y-%m-%d"),
                            "榜单": list(rows)[:15],
                            "参赛人数": len(rows),
                            "规则": "积分衰减：超神 -250 / 大神 -150 / 其余 -80",
                        }}})
                    await bot.send_with_delay(gk, segs)
                else:  # 兼容旧存档（纯文本）
                    await bot.send_with_delay(gk, [{"type": "text", "data": {"text": str(item)}}])
                await asyncio.sleep(0.3)
            except Exception as e:
                logger.warning(f"[赛季] 群 {gk} 补发失败：{e}")
                break
        else:
            cfg["待播赛季结算"] = []
            save_group(group_config)
