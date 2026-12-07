# -*- coding: utf-8 -*-
"""游戏中心 / 猜数字 / 猜拳 / 摇骰子 / 21点 / 抽奖

从 bot.py 拆分出来的插件；导入即自动注册指令（@zc_command / @zz_command）。
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
from plugins.collection import lottery_card_drop


_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t


def _get_luck(user):
    """读取玩家今日运气值；没看运势或跨天则为 0"""
    if user.get("今日运势日期") != today_str():
        return 0
    fortune = user.get("今日运势")
    if not isinstance(fortune, dict):
        return 0
    try:
        return int(fortune.get("运气值", 0))
    except (TypeError, ValueError):
        return 0


GAME_DAILY_LIMIT = 10   # 每个小游戏每天最多玩 10 次


def _game_today_count(user, name):
    return int(user.get("今日游戏次数", {}).get(name, 0))


def _bump_game_count(user, name):
    counts = user.setdefault("今日游戏次数", {})
    counts[name] = int(counts.get(name, 0)) + 1


def _luck_exp(user, base_min, base_max):
    """按运气值加成经验收益：×(1 + luck/100)，luck=±20 时 ±20%"""
    base = random.randint(base_min, base_max)
    luck = _get_luck(user)
    if luck == 0:
        return base
    boosted = int(round(base * (1 + luck / 100)))
    return max(1, boosted)


# ============ 押注 / 奖池 / 每日热门 ============
BET_MIN = 1                 # 单局最低押注（铜币），上不封顶，有多少押多少
BET_WIN_RATE = 1.7              # 赢家拿回 1.7 倍押注
BET_WIN_RATE_HOT = 2.0          # 今日热门游戏赢家拿回 2 倍
JACKPOT_RATE = 0.08             # 每笔押注抽 8% 进奖池
LOTTERY_COST = 80               # 单次抽奖消耗（铜币，全额进奖池）
HOT_GAMES = ["猜拳", "摇骰子", "21点"]

JACKPOT_ACH = {
    "双六奖池": "双六王",
    "黑杰克": "黑杰克",
    "猜拳五连": "拳王",
}


def _hot_game():
    """每日轮换的全局热门游戏（按日期决定，所有群一致）"""
    day = today_str()
    return HOT_GAMES[sum(ord(c) for c in day) % len(HOT_GAMES)]


def _is_hot(name):
    return _hot_game() == name


def _jackpot_cfg(group_key):
    cfg = group_config.setdefault(group_key, {})
    return cfg.setdefault("游戏系统", {})


def get_jackpot(group_key):
    try:
        return max(0, int(_jackpot_cfg(group_key).get("奖池", 0)))
    except (TypeError, ValueError):
        return 0


def _set_jackpot(group_key, amount):
    _jackpot_cfg(group_key)["奖池"] = max(0, int(amount))
    save_group(group_config)


def _add_jackpot(group_key, amount):
    amount = int(amount)
    if amount > 0:
        _set_jackpot(group_key, get_jackpot(group_key) + amount)


def _parse_bet(raw):
    """返回 (押注额, 错误提示)；未填押注则为 0"""
    if not raw:
        return 0, ""
    try:
        bet = int(raw)
    except (TypeError, ValueError):
        return 0, "押注必须是数字"
    if bet < BET_MIN:
        return 0, f"押注至少 {BET_MIN} 铜币"
    return bet, ""


def _loan_bet_block(user_key, user):
    """贷款未还清时禁止押注（防止押注故意输钱转移资产）"""
    from plugins.bank import loan_active
    if loan_active(user):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 贷款未还清前不能押注\n先发【还债】结清贷款")}}]
    return None


def _claim_jackpot(group_key, user, ach_key, label):
    """清空奖池并把铜币给赢家，返回播报文本"""
    pool = get_jackpot(group_key)
    if pool <= 0:
        return ""
    _set_jackpot(group_key, 0)
    user["铜币"] = int(user.get("铜币", 0)) + pool
    bump_ach(user, ach_key)
    title = JACKPOT_ACH.get(ach_key, "")
    extra = f"\n🏅 解锁称号成就【{title}】，发【佩戴成就 {title}】即可戴上（排行榜显示）" if title else ""
    return f"\n\n💥 {label}！奖池清空，{pool} 铜币全部归你！{extra}"


def _exp_after_hot(exp, game_name):
    return int(round(exp * 1.5)) if _is_hot(game_name) else exp


def _bet_rate(game_name):
    return BET_WIN_RATE_HOT if _is_hot(game_name) else BET_WIN_RATE


DROP_PILL_RATE = 0.06        # 还魂丹基础概率
DROP_CARD_RATE = 0.05        # 段位保护卡基础概率
DROP_BET_MIN = 100           # 押注达到这个数才参与掉落
DROP_DAILY_CAP = 1           # 每种道具每天最多掉 1 个


def _win_drop(user, bet):
    """赢一局时小概率掉「还魂丹 / 段位保护卡」：押注越高概率越高，各每日限 1 个。

    低押注（<500）概率减半、高押注（>=1000）乘 1.5，防止押 100 铜刷次数。
    """
    if int(bet or 0) < DROP_BET_MIN:
        return ""
    state = user.get("游戏掉落")
    if not isinstance(state, dict) or state.get("日期") != today_str():
        state = {"日期": today_str(), "还魂丹": 0, "段位保护卡": 0}
        user["游戏掉落"] = state
    mult = 0.5 if bet < 500 else (1.5 if bet >= 1000 else 1.0)
    lines = []
    for item, rate in (("还魂丹", DROP_PILL_RATE), ("段位保护卡", DROP_CARD_RATE)):
        if int(state.get(item, 0)) >= DROP_DAILY_CAP:
            continue
        if random.random() >= min(0.5, rate * mult):
            continue
        state[item] = int(state.get(item, 0)) + 1
        user[item] = int(user.get(item, 0)) + 1
        lines.append(f"{item} ×1")
    if not lines:
        return ""
    return "\n🎁 手气不错，摸到：" + "、".join(lines) + "（每种每天限 1 个）"


# ============ 铜币贡献（进奖池 + 累计小buff） ============
CONTRIB_MIN = 100
CONTRIB_BUFFBASE = 200000      # 概率曲线参数（不向玩家公示）
_CONTRIB_QUIPS = [
    "奖池表示：谢谢老板，老板大气。",
    "你的铜币已经上路，预计明天到达别人的口袋。",
    "贡献完感觉整个人都升华了，钱包也升天了。",
    "奖池吃饱了，打了个响嗝。",
    "你往奖池里扔钱的样子，像极了爱情。",
    "铜币没了，但你的格局大了。",
]


def _contrib_buff_chance(cum):
    """累计贡献越多，触发小buff概率越高；不设贡献上限，概率封顶90%"""
    try:
        cum = max(0, int(cum))
    except (TypeError, ValueError):
        return 0.0
    return min(0.90, cum / (cum + CONTRIB_BUFFBASE))


@zz_command(r"^贡献\s*(\d+)$")
async def contribute(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    num = int(ctx.match.group(1))
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    if num < CONTRIB_MIN:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n单次至少贡献 {CONTRIB_MIN} 铜币")}}]
    copper = int(user.get("铜币", 0))
    if copper < num:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n铜币不足：你有 {copper}，想贡献 {num}")}}]

    user["铜币"] = copper - num
    user["累计贡献"] = int(user.get("累计贡献", 0)) + num
    _add_jackpot(group_key, num)

    result = ""
    if user.get("贡献增益日期") != today_str():
        user["贡献增益日期"] = today_str()
        cum = int(user.get("累计贡献", 0))
        if random.random() < _contrib_buff_chance(cum):
            if active_buff_name(user):
                back = random.randint(500, 1500)
                user["铜币"] = int(user.get("铜币", 0)) + back
                result = f"\n🎁 今天已有增益，贡献回礼 +{back} 铜币"
            else:
                name = random.choice(list(BUFFS))
                gains = user.get("增益")
                if not isinstance(gains, dict):
                    gains = {}
                    user["增益"] = gains
                gains[name] = today_str()
                result = f"\n🎁 触发贡献回礼：获得今日小buff【{name}】"
        else:
            result = "\n（今天的小buff没有触发，明天再贡献试试）"

    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🪙 已贡献 {num} 铜币进奖池\n"
                f"💰 当前奖池：{get_jackpot(group_key)} 铜币\n"
                f"📈 累计贡献：{user['累计贡献']}"
                f"{result}\n"
                f"💬 {random.choice(_CONTRIB_QUIPS)}")}}]


# ============ 猜数字游戏处理 ============
async def handle_guess_number(ctx, group_key, user_key, clean_text):
    """用户输入纯数字时处理猜测"""
    user = user_data[group_key][user_key]
    game = user.get("游戏", {})
    guess = int(clean_text)
    answer = game["答案"]
    low = game.get("最小值", 1)
    high = game.get("最大值", 100)

    if guess < low or guess > high:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n请猜 {low}~{high} 之间的数字"}}]

    if guess == answer:
        remain = game["剩余"]
        base = game["奖励基础"]
        bonus = game["奖励加成"]
        currency = game["奖励货币"]
        reward = base + remain * bonus

        user[currency] += reward
        user["游戏"] = {}
        task_msg = try_complete_task(user, "游戏", "铜币", 50)
        save_data(user_data)

        task_text = ""
        if task_msg:
            task_text = f"\n{task_msg}"

        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n🎉 恭喜你猜对了！\n答案就是 {answer}\n"
                                                  f"剩余次数：{remain}\n"
                                                  f"奖励：{base} + {remain}×{bonus} = {reward} {currency}"
                                                  f"{task_text}"}}]


    # 猜错
    game["剩余"] -= 1
    if guess < answer:
        game["最小值"] = max(low, guess + 1)
        hint = "太小了"
    else:
        game["最大值"] = min(high, guess - 1)
        hint = "太大了"

    if game["剩余"] <= 0:
        user["游戏"] = {}
        save_data(user_data)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n❌ {hint}，次数用完了\n答案是 {answer}，下次加油吧~"}}]

    user["游戏"] = game
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n{hint}\n"
                                              f"范围：{game['最小值']} ~ {game['最大值']}\n"
                                              f"剩余 {game['剩余']} 次"}}]


# ============ 游戏中心 ============
@zc_command("游戏中心", "游戏", "数字游戏")
async def game_center(ctx):
    group_key = str(ctx.group_id)
    return (
        qq_t("游戏中心") + "\n"
        "♡ 请选择游戏\n\n"
        "🔢 猜数字\n"
        "  发【猜数字游戏】查看\n"
        "  费用：1金币/局\n\n"
        "✊ 石头剪刀布\n"
        "  发【猜拳 石头/剪刀/布】\n"
        "  可押注：猜拳 石头 100\n"
        "  赢+经验 输-10铜币（无押注时）\n"
        f"  冷却：{GAME_COOLDOWN['猜拳']}秒\n\n"
        "🎲 摇骰子\n"
        "  发【摇骰子】或【摇骰子 100】\n"
        "  费用：5铜币/局\n"
        f"  冷却：{GAME_COOLDOWN['摇骰子']}秒\n\n"
        "🃏 21点\n"
        "  发【21点】或【21点 100】\n"
        "  费用：10铜币/局\n"
        f"  冷却：{GAME_COOLDOWN['21点']}秒\n\n"
        f"🎰 押注规则\n"
        f"  押注至少 {BET_MIN} 铜币，上不封顶\n"
        f"  赢返 {BET_WIN_RATE} 倍，输的全进奖池\n"
        f"  每笔押注抽 {int(JACKPOT_RATE * 100)}% 进奖池\n"
        f"  双六通杀 / 自然黑杰克 / 押注5连胜 → 清空奖池\n"
        f"  💰 当前奖池：{get_jackpot(group_key)} 铜币\n\n"
        f"🔥 今日热门：{_hot_game()}（经验×1.5，押注赢返2倍）\n\n"
        "🎁 抽奖\n"
        "  发【抽奖】\n"
        f"  费用：{LOTTERY_COST}铜币/次（全额进奖池）\n"
        "  限次：每日10次\n"
        "  可抽中奖池的10%/20%/30%/50%/100%\n"
        "🪙 贡献 1000：铜币进奖池，累计越多每日小buff越容易触发\n"
        + qq_f()
    )

# ============ 猜数字游戏 ============
@zc_command("猜数字游戏", "猜数字")
async def guess_number_rule(ctx):
    return (
        qq_t("数字游戏") + "\n"
        "♡ 规则说明\n\n"
        "1. 机器人想一个数字\n"
        "2. 提示猜大了/猜小了\n"
        "3. 限定次数内猜中获奖\n"
        "4. 越快猜中奖励越多\n\n"
        "💰 难度与奖励（与运势无关，绝对公平）\n"
        "· 简单：1-100，7次\n"
        "  基础300铜币+剩余×300\n"
        "· 普通：1-200，7次\n"
        "  基础80金币+剩余×10\n"
        "· 困难：1-310，7次\n"
        "  基础300金币+剩余×30\n\n"
        + qq_f() + "\n"
        "💡 开始指令\n"
        "· 开始猜数字 简单\n"
        "· 开始猜数字 普通\n"
        "· 开始猜数字 困难\n"
        "· 结束游戏（放弃）\n\n"
        "⚠️ 每局需1金币入场费"
    )


@zz_command(r"^开始猜数字\s*(简单|普通|困难)$")
async def start_guess_number(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    difficulty = ctx.match.group(1)

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    # 检查是否已有游戏
    game = user.get("游戏", {})
    if game.get("类型"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你还有一局【{game['类型']}】没结束\n如需放弃请发送【结束游戏】"}}]

    # 检查金币
    if user["金币"] < 1:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n入场费需要 1 金币\n你当前金币：{}".format(user['金币'])}}]

    # 扣费
    user["金币"] -= 1

    # 生成题目
    config = {
        "简单": {"low": 1, "high": 100, "times": 7, "base": 300, "bonus": 300, "currency": "铜币"},
        "普通": {"low": 1, "high": 200, "times": 7, "base": 80, "bonus": 10, "currency": "金币"},
        "困难": {"low": 1, "high": 310, "times": 7, "base": 300, "bonus": 30, "currency": "金币"},
    }
    c = config[difficulty]
    answer = random.randint(c["low"], c["high"])

    user["游戏"] = {
        "类型": "猜数字",
        "答案": answer,
        "最小值": c["low"],
        "最大值": c["high"],
        "剩余": c["times"],
        "难度": difficulty,
        "奖励基础": c["base"],
        "奖励加成": c["bonus"],
        "奖励货币": c["currency"],
    }
    save_data(user_data)

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n🎮 开始猜数字（{difficulty}）\n"
                                              f"范围：{c['low']} ~ {c['high']}\n"
                                              f"机会：{c['times']} 次\n"
                                              f"奖励：{c['base']} {c['currency']} + 剩余×{c['bonus']}\n\n"
                                              f"请直接回复数字"}}]


@zc_command("结束游戏", "放弃游戏")
async def end_game(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    game = user.get("游戏", {})

    if not game.get("类型"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你当前没有进行中的游戏"}}]

    user["游戏"] = {}
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n已放弃当前【{game['类型']}】游戏"}}]

# ============ 石头剪刀布 ============
@zz_command(r"^猜拳\s*(石头|剪刀|布)(?:\s+(\d+))?$")
async def rock_paper_scissors(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    user_choice = ctx.match.group(1)
    bet, bet_err = _parse_bet(ctx.match.group(2))
    bot_choice = random.choice(["石头", "剪刀", "布"])

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_daily_reset(user)

    if bet_err:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n{bet_err}"}}]
    if bet:
        blocked = _loan_bet_block(user_key, user)
        if blocked:
            return blocked
    if bet > int(user["铜币"]):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n押注 {bet} 铜币\n你当前：{user['铜币']} 铜币"}}]

    if _game_today_count(user, "猜拳") >= GAME_DAILY_LIMIT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n✊ 今日猜拳已达 {GAME_DAILY_LIMIT} 次上限\n明天再来~"}}]

    left = game_cooldown_left(user, "猜拳")
    if left:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n✊ 猜拳冷却中，请 {left} 秒后再来~"}}]
    mark_game_cooldown(user, "猜拳")
    _bump_game_count(user, "猜拳")

    if bet:
        user["铜币"] -= bet

    streak = int(user.get("猜拳连胜", 0))
    bet_streak = int(user.get("猜拳押注连胜", 0))
    jackpot_text = ""

    if user_choice == bot_choice:
        result = "平局"
        if bet:
            user["铜币"] += bet
            reward_text = f"退还押注 {bet} 铜币"
        else:
            reward_text = "平局，无奖惩"
        user["猜拳连胜"] = 0
        user["猜拳押注连胜"] = 0
    elif (user_choice == "石头" and bot_choice == "剪刀") or \
         (user_choice == "剪刀" and bot_choice == "布") or \
         (user_choice == "布" and bot_choice == "石头"):
        result = "你赢了"
        streak += 1
        user["猜拳连胜"] = streak
        exp_gain = _exp_after_hot(_luck_exp(user, 1, 20), "猜拳")
        exp_gain = gain_exp(user, exp_gain)
        if bet:
            payout = int(bet * _bet_rate("猜拳"))
            user["铜币"] += payout
            _add_jackpot(group_key, int(bet * JACKPOT_RATE))
            bet_streak += 1
            user["猜拳押注连胜"] = bet_streak
            reward_text = (f"押注 {bet} → 赢回 {payout} 铜币\n获得 {exp_gain} 经验"
                           f"（押注连胜 {bet_streak}）" + _win_drop(user, bet))
            if bet_streak >= 5:
                jackpot_text = _claim_jackpot(group_key, user, "猜拳五连", "猜拳五连胜")
                user["猜拳连胜"] = 0
                user["猜拳押注连胜"] = 0
        else:
            user["猜拳押注连胜"] = 0
            reward_text = f"获得 {exp_gain} 经验（连胜 {streak}）"
    else:
        result = "你输了"
        user["猜拳连胜"] = 0
        user["猜拳押注连胜"] = 0
        if bet:
            _add_jackpot(group_key, bet)
            reward_text = f"押注 {bet} 铜币全部进奖池"
        elif user["铜币"] >= 10:
            user["铜币"] -= 10
            reward_text = "失去 10 铜币"
        else:
            user["铜币"] = 0
            reward_text = "铜币不足，清空为 0"

    task_msg = try_complete_task(user, "游戏", "铜币", 50)
    save_data(user_data)

    task_text = ""
    if task_msg:
        task_text = f"\n{task_msg}"

    hot_text = "\n🔥 今日热门，经验×1.5、押注赢返2倍" if _is_hot("猜拳") else ""
    return [{"type": "text", "data": {"text": f"✊ 石头剪刀布 ✋\n"
                                              f"你出：{user_choice}\n"
                                              f"机器人：{bot_choice}\n"
                                              f"结果：{result}\n"
                                              f"{reward_text}\n"
                                              f"当前铜币：{user['铜币']}"
                                              f"{hot_text}"
                                              f"{task_text}"
                                              f"{jackpot_text}\n"
                                              f"💰 当前奖池：{get_jackpot(group_key)} 铜币"}}]


# ============ 摇骰子 ============
@zz_command(r"^(?:摇骰子|掷骰子|比大小)(?:\s+(\d+))?$")
async def roll_dice(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    bet, bet_err = _parse_bet(ctx.match.group(1))

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_daily_reset(user)

    if bet_err:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n{bet_err}"}}]
    if bet:
        blocked = _loan_bet_block(user_key, user)
        if blocked:
            return blocked

    if user["铜币"] < 5 + bet:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n入场费 5 铜币 + 押注 {bet} 铜币\n你当前：{user['铜币']} 铜币"}}]

    if _game_today_count(user, "摇骰子") >= GAME_DAILY_LIMIT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n🎲 今日摇骰子已达 {GAME_DAILY_LIMIT} 次上限\n明天再来~"}}]

    left = game_cooldown_left(user, "摇骰子")
    if left:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n🎲 摇骰子冷却中，请 {left} 秒后再来~"}}]
    mark_game_cooldown(user, "摇骰子")
    _bump_game_count(user, "摇骰子")

    user["铜币"] -= 5
    if bet:
        user["铜币"] -= bet

    user_dice = random.randint(1, 6)
    bot_dice = random.randint(1, 6)
    jackpot_text = ""

    if user_dice == 6 and bot_dice == 6:
        result = "双六通杀，你赢了"
        exp_gain = _exp_after_hot(_luck_exp(user, 5, 15), "摇骰子")
        exp_gain = gain_exp(user, exp_gain)
        user["铜币"] += 5
        if bet:
            payout = int(bet * _bet_rate("摇骰子"))
            user["铜币"] += payout
            _add_jackpot(group_key, int(bet * JACKPOT_RATE))
            reward_text = f"押注 {bet} → 赢回 {payout} 铜币\n获得 {exp_gain} 经验" + _win_drop(user, bet)
            jackpot_text = _claim_jackpot(group_key, user, "双六奖池", "双六通杀")
        else:
            reward_text = f"获得 {exp_gain} 经验"
    elif user_dice > bot_dice:
        result = "你赢了"
        exp_gain = _exp_after_hot(_luck_exp(user, 5, 15), "摇骰子")
        exp_gain = gain_exp(user, exp_gain)
        user["铜币"] += 5   # 退还入场费
        if bet:
            payout = int(bet * _bet_rate("摇骰子"))
            user["铜币"] += payout
            _add_jackpot(group_key, int(bet * JACKPOT_RATE))
            reward_text = f"押注 {bet} → 赢回 {payout} 铜币\n获得 {exp_gain} 经验" + _win_drop(user, bet)
        else:
            reward_text = f"获得 {exp_gain} 经验"
    elif user_dice < bot_dice:
        result = "你输了"
        if bet:
            _add_jackpot(group_key, bet)
            reward_text = f"失去入场费 5 铜币，押注 {bet} 铜币全部进奖池"
        else:
            reward_text = "失去 5 铜币"
    else:
        result = "平局"
        user["铜币"] += 5
        if bet:
            user["铜币"] += bet
            reward_text = f"退还入场费和押注 {bet} 铜币"
        else:
            reward_text = "退还入场费"

    task_msg = try_complete_task(user, "游戏", "铜币", 50)
    save_data(user_data)

    task_text = f"\n{task_msg}" if task_msg else ""
    hot_text = "\n🔥 今日热门，经验×1.5、押注赢返2倍" if _is_hot("摇骰子") else ""
    return [{"type": "text", "data": {"text": f"🎲 摇骰子 🎲\n"
                                              f"你摇出：{user_dice}\n"
                                              f"机器人摇出：{bot_dice}\n"
                                              f"结果：{result}\n"
                                              f"{reward_text}\n"
                                              f"当前铜币：{user['铜币']}\n"
                                              f"今日剩余：{GAME_DAILY_LIMIT - _game_today_count(user, '摇骰子')}/{GAME_DAILY_LIMIT}"
                                              f"{hot_text}"
                                              f"{task_text}"
                                              f"{jackpot_text}\n"
                                              f"💰 当前奖池：{get_jackpot(group_key)} 铜币"}}]


# ============ 21 点 ============
def draw_card():
    """抽一张牌，返回点数和显示符号"""
    card = random.randint(1, 13)
    if card == 1:
        return 11, "A"
    elif card == 11:
        return 10, "J"
    elif card == 12:
        return 10, "Q"
    elif card == 13:
        return 10, "K"
    else:
        return card, str(card)


def hand_total(hand):
    """计算手牌点数，A 可算 1 或 11"""
    total = sum(c[0] for c in hand)
    aces = sum(1 for c in hand if c[1] == "A")
    while total > 21 and aces > 0:
        total -= 10
        aces -= 1
    return total


@zz_command(r"^(?:21点|二十一点)(?:\s+(\d+))?$")
async def start_21(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    bet, bet_err = _parse_bet(ctx.match.group(1))

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    game = user.get("游戏", {})
    if game.get("类型"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你还有一局【{game['类型']}】没结束\n如需放弃请发送【结束游戏】"}}]

    if bet_err:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n{bet_err}"}}]
    if bet:
        blocked = _loan_bet_block(user_key, user)
        if blocked:
            return blocked

    if user["铜币"] < 10 + bet:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n入场费 10 铜币 + 押注 {bet} 铜币\n你当前：{user['铜币']} 铜币"}}]

    ensure_daily_reset(user)
    if _game_today_count(user, "21点") >= GAME_DAILY_LIMIT:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n🃏 今日 21 点已达 {GAME_DAILY_LIMIT} 次上限\n明天再来~"}}]

    left = game_cooldown_left(user, "21点")
    if left:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n🃏 21 点冷却中，请 {left} 秒后再来~"}}]
    mark_game_cooldown(user, "21点")
    _bump_game_count(user, "21点")

    user["铜币"] -= 10
    if bet:
        user["铜币"] -= bet

    my_cards = [draw_card(), draw_card()]
    bot_cards = [draw_card()]

    my_total = hand_total(my_cards)

    user["游戏"] = {
        "类型": "21点",
        "我的牌": my_cards,
        "我的点数": my_total,
        "机器人牌": bot_cards,
        "押注": bet,
    }

    # 天生 21 点（两张牌）→ 立即结算，可触发奖池
    if my_total == 21:
        return await do_stand(ctx, user, user["游戏"], natural=True)

    save_data(user_data)

    my_display = " ".join(c[1] for c in my_cards)
    bot_display = " ".join(c[1] for c in bot_cards)

    bet_line = f"押注：{bet} 铜币（赢返 {_bet_rate('21点')} 倍）\n" if bet else ""
    hot_text = "\n🔥 今日热门，经验×1.5、押注赢返2倍" if _is_hot("21点") else ""

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n🃏 21 点 🃏\n"
                                              f"{bet_line}"
                                              f"你的手牌：{my_display}（{my_total} 点）\n"
                                              f"机器人明牌：{bot_display}\n\n"
                                              f"发送【要牌】继续抽牌\n"
                                              f"发送【停牌】停止抽牌"
                                              f"{hot_text}\n"
                                              f"💰 当前奖池：{get_jackpot(group_key)} 铜币"}}]


@zc_command("要牌", "抽牌")
async def hit_21(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    game = user.get("游戏", {})

    if game.get("类型") != "21点":
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你当前没有进行 21 点游戏"}}]

    my_cards = game["我的牌"]
    new_card = draw_card()
    my_cards.append(new_card)
    my_total = hand_total(my_cards)
    game["我的牌"] = my_cards
    game["我的点数"] = my_total

    my_display = " ".join(c[1] for c in my_cards)

    if my_total > 21:
        # 爆点，直接输
        bet = int(game.get("押注", 0) or 0)
        if bet:
            _add_jackpot(group_key, bet)
            lose_text = f"损失 10 铜币，押注 {bet} 铜币全部进奖池"
        else:
            lose_text = "损失 10 铜币"
        user["游戏"] = {}
        task_msg = try_complete_task(user, "游戏", "铜币", 50)
        save_data(user_data)

        task_text = f"\n{task_msg}" if task_msg else ""
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n抽到：{new_card[1]}\n"
                                                  f"你的手牌：{my_display}（{my_total} 点）\n\n"
                                                  f"💥 爆点了！超过 21 点，你输了\n"
                                                  f"{lose_text}"
                                                  f"{task_text}\n"
                                                  f"💰 当前奖池：{get_jackpot(group_key)} 铜币"}}]

    if my_total == 21:
        # 直接停牌
        return await do_stand(ctx, user, game)

    user["游戏"] = game
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n抽到：{new_card[1]}\n"
                                              f"你的手牌：{my_display}（{my_total} 点）\n\n"
                                              f"继续【要牌】或【停牌】"}}]


@zc_command("停牌", "不要了")
async def stand_21(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    game = user.get("游戏", {})

    if game.get("类型") != "21点":
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你当前没有进行 21 点游戏"}}]

    return await do_stand(ctx, user, game)


async def do_stand(ctx, user, game, natural=False):
    """停牌结算"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    bet = int(game.get("押注", 0) or 0)

    my_cards = game["我的牌"]
    bot_cards = game["机器人牌"]

    # 机器人一直抽到 >= 17
    bot_total = hand_total(bot_cards)
    while bot_total < 17:
        bot_cards.append(draw_card())
        bot_total = hand_total(bot_cards)

    my_total = hand_total(my_cards)
    my_display = " ".join(c[1] for c in my_cards)
    bot_display = " ".join(c[1] for c in bot_cards)

    user["游戏"] = {}
    jackpot_text = ""

    if bot_total > 21 or my_total > bot_total:
        result = "机器人爆点，你赢了" if bot_total > 21 else "你的点数更大，你赢了"
        exp_gain = _exp_after_hot(_luck_exp(user, 10, 30), "21点")
        exp_gain = gain_exp(user, exp_gain)
        user["铜币"] += 10   # 退还入场费
        if bet:
            payout = int(bet * _bet_rate("21点"))
            user["铜币"] += payout
            _add_jackpot(group_key, int(bet * JACKPOT_RATE))
            reward_text = f"押注 {bet} → 赢回 {payout} 铜币\n获得 {exp_gain} 经验" + _win_drop(user, bet)
            if natural:
                jackpot_text = _claim_jackpot(group_key, user, "黑杰克", "自然黑杰克")
        else:
            reward_text = f"获得 {exp_gain} 经验"
    elif my_total < bot_total:
        result = "机器人的点数更大，你输了"
        if bet:
            _add_jackpot(group_key, bet)
            reward_text = f"损失 10 铜币，押注 {bet} 铜币全部进奖池"
        else:
            reward_text = "损失 10 铜币"
    else:
        result = "平局"
        user["铜币"] += 10
        if bet:
            user["铜币"] += bet
            reward_text = f"退还入场费和押注 {bet} 铜币"
        else:
            reward_text = "退还入场费"

    task_msg = try_complete_task(user, "游戏", "铜币", 50)
    save_data(user_data)

    task_text = f"\n{task_msg}" if task_msg else ""
    hot_text = "\n🔥 今日热门，经验×1.5、押注赢返2倍" if _is_hot("21点") else ""
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n🃏 结算 🃏\n"
                                              f"你的手牌：{my_display}（{my_total} 点）\n"
                                              f"机器人的手牌：{bot_display}（{bot_total} 点）\n"
                                              f"结果：{result}\n"
                                              f"{reward_text}\n"
                                              f"当前铜币：{user['铜币']}"
                                              f"{hot_text}"
                                              f"{task_text}"
                                              f"{jackpot_text}\n"
                                              f"💰 当前奖池：{get_jackpot(group_key)} 铜币"}}]

# ============ 抽奖 ============
@zc_command("抽奖", "幸运抽奖")
async def lottery(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_daily_reset(user)

    # 检查每日次数
    times_today = user.get("今日抽奖次数", 0)
    if times_today >= 10:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n今日抽奖次数已用完（10/10）\n明天再来吧~"}}]

    if user["铜币"] < LOTTERY_COST:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n抽奖需要 {LOTTERY_COST} 铜币\n你当前：{user['铜币']} 铜币"}}]

    # 扣费 + 记录次数（抽奖费用全额进奖池）
    user["铜币"] -= LOTTERY_COST
    user["今日抽奖次数"] = times_today + 1
    _add_jackpot(group_key, LOTTERY_COST)

    # 抽奖池（权重, 类型, 数值）
    # 总和 10000；运气值通过 _luck_adjust 微调权重
    pool = [
        (1495, "empty",       0),       # 14.95%
        (1800, "coin",        30),      # 18%
        (1200, "coin",        50),      # 12%
        (800,  "coin",        80),      # 8%
        (350,  "coin",        150),     # 3.5%
        (150,  "coin",        500),     # 1.5% 超级加倍
        (600,  "gold",        1),       # 6%
        (250,  "gold",        2),       # 2.5%
        (200,  "gold",        3),       # 2%
        (80,   "gold",        5),       # 0.8%
        (20,   "gold",       10),       # 0.2%
        (15,   "diamond",     1),       # 0.15%
        (5,    "diamond",     3),       # 0.05% 大钻
        (300,  "exp",         50),      # 3%
        (150,  "exp",         100),     # 1.5%
        (250,  "jackpot",     10),      # 2.5% 奖池10%
        (120,  "jackpot",     20),      # 1.2% 奖池20%
        (60,   "jackpot",     30),      # 0.6% 奖池30%
        (20,   "jackpot",     50),      # 0.2% 奖池50%
        (5,    "jackpot",     100),     # 0.05% 奖池100%
        (300,  "double_edge", 0),       # 3%
        (490,  "bad_day",     0),       # 4.9%
        (150,  "mute_card",   0),       # 1.5%
        (120,  "rank_card",   0),       # 1.2%
        (80,   "weapon",      0),       # 0.8% 随机普通武器
        (40,   "mystery_box", 0),       # 0.4% 神秘礼盒
        (200,  "pet_token",   1),       # 2% 灵宠令
    ]

    # 运气值权重微调：好事权重 *(1+luck/100)，坏事权重 *(1-luck/100)
    luck = _get_luck(user)
    good_kinds = {"coin", "gold", "diamond", "exp",
                  "mute_card", "rank_card", "weapon",
                  "mystery_box", "jackpot", "pet_token"}
    bad_kinds = {"empty", "double_edge", "bad_day"}
    adjusted = []
    for w, kind, val in pool:
        if kind in good_kinds:
            w = int(w * (1 + luck / 100))
        elif kind in bad_kinds:
            w = int(w * (1 - luck / 100))
        adjusted.append((max(1, w), kind, val))

    weights = [p[0] for p in adjusted]
    chosen = random.choices(adjusted, weights=weights, k=1)[0]
    kind = chosen[1]

    # 成就计数（查询结算制，这里只记数）
    bump_ach(user, "抽奖次数")
    week_msg = bump_week(user, "抽奖")
    if kind == "diamond":
        bump_ach(user, "中钻石")
    elif kind == "double_edge":
        bump_ach(user, "中双刃剑")
    elif kind == "bad_day":
        bump_ach(user, "中倒霉日")

    if kind == "empty":
        msg = "😅 谢谢惠顾，什么都没有"

    elif kind == "coin":
        amount = chosen[2]
        user["铜币"] += amount
        msg = f"💰 恭喜获得 铜币 ×{amount}"

    elif kind == "gold":
        amount = chosen[2]
        user["金币"] += amount
        msg = f"✨ 恭喜获得 金币 ×{amount}"

    elif kind == "diamond":
        amount = chosen[2]
        user["钻石"] += amount
        msg = f"💎💎💎 恭喜抽中稀有奖励：钻石 ×{amount}！"

    elif kind == "jackpot":
        pct = chosen[2]
        pool = get_jackpot(group_key)
        if pool <= 0:
            msg = f"🏆 抽中奖池{pct}%大奖！但当前奖池空空如也，颗粒无收"
        else:
            amount = pool if pct >= 100 else max(1, int(pool * pct / 100))
            _set_jackpot(group_key, pool - amount)
            user["铜币"] += amount
            if pct >= 100:
                msg = f"🏆🏆 终极大奖！奖池100%清空，{amount} 铜币全部归你！"
            else:
                msg = f"🏆 恭喜抽中奖池{pct}%：+{amount} 铜币\n奖池剩余 {pool - amount} 铜币"

    elif kind == "double_edge":
        user["铜币"] += 200
        if user["经验"] >= 50:
            user["经验"] -= 50
            exp_msg = "扣除 50 经验"
        else:
            user["经验"] = 0
            exp_msg = "清空经验"
        msg = f"⚔️ 双刃剑！获得 铜币 ×200，但代价是{exp_msg}"

    elif kind == "bad_day":
        if user["铜币"] >= 100:
            user["铜币"] -= 100
            msg = "🌧️ 倒霉日降临！损失 100 铜币，去洗把脸吧"
        else:
            msg = "🌧️ 倒霉日降临！但你铜币不足，幸免于难"

    elif kind == "exp":
        amount = chosen[2]
        user["经验"] = int(user.get("经验", 0)) + amount
        msg = f"📚 恭喜获得 经验 ×{amount}"

    elif kind == "mute_card":
        user["禁言卡"] = int(user.get("禁言卡", 0)) + 1
        msg = "🤐 恭喜获得 禁言卡 ×1"

    elif kind == "rank_card":
        user["段位保护卡"] = int(user.get("段位保护卡", 0)) + 1
        msg = "🛡️ 恭喜获得 段位保护卡 ×1"

    elif kind == "weapon":
        # 随机一把普通品质武器（低价池，避免污染高阶装备经济）
        basic = ["木剑", "铁剑", "苦无", "精钢剑"]
        pick = random.choice(basic)
        try:
            from plugins.weapon import add_weapon as _aw
            _aw(user, pick, 1, "普通")
            msg = f"🗡️ 恭喜获得武器【{pick}·普通】×1\n(发【装备】查看)"
        except Exception:
            user["铜币"] += 200
            msg = "🗡️ 武器入袋失败，折算 铜币 ×200"

    elif kind == "mystery_box":
        # 神秘礼盒：随机一张卡牌
        cards = ["禁言卡", "解禁卡", "踢人卡", "段位保护卡"]
        card = random.choice(cards)
        user[card] = int(user.get(card, 0)) + 1
        msg = f"🎁 神秘礼盒开启：{card} ×1"

    elif kind == "pet_token":
        user["灵宠令"] = int(user.get("灵宠令", 0)) + 1
        msg = "🎴 恭喜获得 灵宠令 ×1（抽灵宠用）"

    # 收藏卡独立判定：5%/次
    card_text = lottery_card_drop(user)

    # 抽奖任务
    task_msg = try_complete_task(user, "抽奖", "铜币", 100)
    save_data(user_data)

    task_text = f"\n{task_msg}" if task_msg else ""
    week_text = f"\n{week_msg.strip()}" if week_msg else ""
    remain = 10 - user["今日抽奖次数"]

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n🎁 抽奖结果 🎁\n"
                                              f"{msg}"
                                              f"{card_text}\n"
                                              f"当前铜币：{user['铜币']}\n"
                                              f"今日剩余次数：{remain}/10"
                                              f"{task_text}{week_text}"}}]
