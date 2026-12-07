# -*- coding: utf-8 -*-
"""会员卡 / VIP / SVIP（钻石购买）

会员卡（30 天，可叠加续费）：
  小月卡 25 钻 / 30 天
  大月卡 50 钻 / 30 天（每日奖励翻倍）
  · 每日签到：铜币 +50%，经验 ×2
  · 会员卡福利：每日领 50金币 + 1宝箱 + 5普通鱼饵 + 10下品灵石 + 100经验
  · 新手任务全部完成，送 30 天小月卡
VIP：288 钻石 / 永久
  · 全部整合礼包（含修仙/强化/战斗/宝箱/补给/经验/丹药）为 VIP 专属
  · 每日 BOSS 出手 +2，副本进入 +1
  · 每日会员福利：灵宠令 ×3 + 金币 + 经验 + 铜币
SVIP：688 钻石 / 永久
  · 包含 VIP 全部特权（BOSS 出手 +4、副本进入 +2）
  · 【SVIP购买】无视特供轮换与全群库存，随时按原价购买
  · 每日会员福利：灵宠令 ×5 + 宝箱
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
from plugins.equip_data import QUALITY_TAG, roll_quality
from plugins.weapon import add_equipment

_t = bot._t

SMALL_CARD_PRICE = 25      # 钻石 / 30 天
BIG_CARD_PRICE = 50        # 钻石 / 30 天（奖励翻倍）
CARD_DAYS = 30
VIP_PRICE = 288            # 钻石 / 永久
SVIP_PRICE = 688           # 钻石 / 永久（含 VIP 全部特权 + 无视轮换）

# 会员卡：小月卡 / 大月卡，字段分开存，互不影响叠加
CARD_CONF = {
    "小月卡": (SMALL_CARD_PRICE, CARD_DAYS, "月卡到期"),
    "大月卡": (BIG_CARD_PRICE, CARD_DAYS, "大月卡到期"),
}
CARD_ORDER = ("小月卡", "大月卡")

# 小月卡每日奖励；大月卡全部 ×2
CARD_DAILY_REWARD = {"金币": 50, "宝箱": 1, "普通鱼饵": 5,
                     "下品灵石": 10, "经验": 100}


def small_card_active(user):
    """小月卡（旧「月卡到期」字段继续沿用，老玩家时长不丢）"""
    return float(user.get("月卡到期", 0) or 0) > _t.time()


def big_card_active(user):
    return float(user.get("大月卡到期", 0) or 0) > _t.time()


def month_card_active(user):
    """小月卡或大月卡任意一个生效，都算会员卡生效"""
    return small_card_active(user) or big_card_active(user)


def vip_active(user):
    """VIP 或 SVIP 都算作有 VIP 特权（礼包拦截用这个）"""
    return user.get("VIP") == "永久" or user.get("SVIP") == "永久"


def svip_active(user):
    """只有 SVIP（用于 SVIP 专属的购买通道）"""
    return user.get("SVIP") == "永久"


def _reply(user_key, text):
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n" + text}}]


def _add_bait(user, name, num):
    bait = user.get("鱼饵")
    if not isinstance(bait, dict):
        bait = {}
        user["鱼饵"] = bait
    bait[name] = int(bait.get(name, 0) or 0) + num


def grant_card_daily(user, day=None):
    """发放当日会员卡奖励（签到与【会员卡福利】共用，每天只发一次）。

    Returns:
        (reward, big) 成功；None 表示无卡或今天已领。
    """
    if not month_card_active(user):
        return None
    day = day or today_str()
    if user.get("月卡福利日期") == day:
        return None
    big = big_card_active(user)
    mult = 2 if big else 1
    reward = {k: v * mult for k, v in CARD_DAILY_REWARD.items()}
    user["月卡福利日期"] = day
    user["金币"] = int(user.get("金币", 0) or 0) + reward["金币"]
    user["宝箱"] = int(user.get("宝箱", 0) or 0) + reward["宝箱"]
    user["下品灵石"] = int(user.get("下品灵石", 0) or 0) + reward["下品灵石"]
    user["经验"] = int(user.get("经验", 0) or 0) + reward["经验"]
    _add_bait(user, "普通鱼饵", reward["普通鱼饵"])
    return reward, big


def card_expiry_hint(user, days=3):
    """会员卡剩余不足 days 天时的续费提醒；没有则返回空串。"""
    now = _t.time()
    lines = []
    for name, field, cmd in (("小月卡", "月卡到期", "续月卡"),
                             ("大月卡", "大月卡到期", "续大月卡")):
        ts = float(user.get(field, 0) or 0)
        if ts <= now:
            continue
        left = (ts - now) / 86400
        if left <= days:
            left_days = max(1, int(left) + (1 if left != int(left) else 0))
            date_str = _t.strftime("%m-%d %H:%M", _t.localtime(ts))
            lines.append(f"⚠️ 你的{name}将在 {left_days} 天内到期（{date_str}），"
                         f"发【{cmd}】即可续费")
    return "\n".join(lines)


def _card_status(user, field):
    ts = float(user.get(field, 0) or 0)
    if ts <= _t.time():
        return "未开通"
    left = max(0, int((ts - _t.time()) // 86400) + 1)
    return ("生效中（" + _t.strftime("%m-%d %H:%M", _t.localtime(ts))
            + f" 到期，剩 {left} 天）")


# ============ 会员中心面板 ============
@zc_command("会员中心", "会员", "我的会员")
async def vip_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    if svip_active(user):
        vip_text = "👑👑 SVIP 永久生效中（含 VIP 全部特权 + 无视轮换）"
    elif vip_active(user):
        vip_text = "👑 VIP 永久生效中"
    else:
        vip_text = "未开通"

    card_lines = "\n".join(
        "♪ " + qq_e("四叶草") + f"{name}　{price} 钻石 / {days} 天"
        + ("（每日奖励 ×2）" if name == "大月卡" else "")
        for name, (price, days, _f) in CARD_CONF.items()
    )

    return (
        qq_t("会员中心") + "\n\n"
        f"💳 小月卡：{_card_status(user, '月卡到期')}\n"
        f"💳 大月卡：{_card_status(user, '大月卡到期')}\n"
        f"👑 VIP / SVIP：{vip_text}\n"
        f"💎 我的钻石：{user.get('钻石', 0)}\n\n"
        f"{card_lines}\n"
        "每日【会员卡福利】：50金币 + 1宝箱 + 5普通鱼饵\n"
        "　+ 10下品灵石 + 100经验（大月卡全部 ×2）\n"
        "　签到时会自动发放，也可单独发【会员卡福利】领取\n"
        "会员卡期间签到：铜币 +50%，经验 ×2\n"
        "快到期（3 天内）签到时会有续费提醒，发【续月卡】/【续大月卡】\n\n"
        "♪ " + qq_e("四叶草") + f"VIP　{VIP_PRICE} 钻石 / 永久：整合礼包专属、"
        "BOSS 出手 +2、副本 +1、"
        "每日福利（灵宠令 ×3 + 金币 + 经验 + 铜币）\n"
        "♪ " + qq_e("四叶草") + f"SVIP　{SVIP_PRICE} 钻石 / 永久：含 VIP 全部、"
        "BOSS 出手 +4、副本 +2、"
        "每日福利（灵宠令 ×5 + 宝箱 + 金币）\n\n"
        "购买小月卡 / 购买大月卡　｜　购买VIP / 购买SVIP\n"
        "会员卡福利 / 会员福利　｜　礼包\n"
        "SVIP购买 <名称> <数量>：无视特供轮换，随时按原价买\n\n"
        + qq_f()
    )


# ============ 购买会员卡（小月卡 / 大月卡） ============
async def _buy_card(ctx, kind):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    price, days, field = CARD_CONF[kind]

    if int(user.get("钻石", 0)) < price:
        return _reply(user_key, f"💎 钻石不足：{kind}需要 {price} 钻石，"
                                f"你只有 {user.get('钻石', 0)}")

    user["钻石"] = int(user.get("钻石", 0)) - price
    base = max(_t.time(), float(user.get(field, 0) or 0))
    user[field] = base + days * 86400
    save_data(user_data)
    expiry = _t.strftime("%Y-%m-%d %H:%M", _t.localtime(user[field]))
    double_line = "（每日奖励 ×2）" if kind == "大月卡" else ""
    return _reply(user_key, (
        f"✅ {kind}开通成功！{double_line}\n"
        f"有效期至：{expiry}（+{days} 天）\n"
        f"每日奖励：" + " + ".join(f"{k}×{v}" for k, v in CARD_DAILY_REWARD.items())
        + ("（翻倍）" if kind == "大月卡" else "") + "\n"
        f"特权：签到铜币+50%经验×2｜每日会员卡福利\n"
        f"每天发【会员卡福利】领取奖励\n"
        f"剩余钻石：{user['钻石']}"))


@zc_command("购买小月卡", "开通小月卡", "续费小月卡",
            "续月卡", "续小月卡", "月卡续费")
async def buy_small_card(ctx):
    return await _buy_card(ctx, "小月卡")


@zc_command("购买大月卡", "开通大月卡", "续费大月卡",
            "续大月卡", "大月卡续费")
async def buy_big_card(ctx):
    return await _buy_card(ctx, "大月卡")


@zc_command("购买月卡", "开通月卡", "续费月卡")
async def buy_month_card(ctx):
    """「月卡」默认指小月卡（与老玩家旧月卡字段一致）"""
    return await _buy_card(ctx, "小月卡")


# ============ 购买 VIP ============
@zc_command("购买VIP", "开通VIP", "购买vip", "开通vip")
async def buy_vip(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    if vip_active(user):
        return _reply(user_key, (
            "你已经是永久 VIP 或 SVIP 了\n"
            "如需升级到 SVIP（含无视轮换通道），发【购买SVIP】"))
    if int(user.get("钻石", 0)) < VIP_PRICE:
        return _reply(user_key, f"💎 钻石不足：VIP 需要 {VIP_PRICE} 钻石，"
                                f"你只有 {user.get('钻石', 0)}")

    user["钻石"] -= VIP_PRICE
    user["VIP"] = "永久"
    save_data(user_data)
    return _reply(user_key, (
        f"👑 VIP 开通成功（永久）！\n"
        f"解锁 VIP 专属礼包：经验礼包、丹药礼包\n"
        f"发【会员中心】查看全部特权\n"
        f"剩余钻石：{user['钻石']}"))


# ============ 购买 SVIP ============
@zc_command("购买SVIP", "开通SVIP", "购买svip", "开通svip", "购买超级会员", "开通超级会员")
async def buy_svip(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    if svip_active(user):
        return _reply(user_key, "👑👑 你已经是永久 SVIP 了，无需重复购买")
    if int(user.get("钻石", 0)) < SVIP_PRICE:
        return _reply(user_key, f"💎 钻石不足：SVIP 需要 {SVIP_PRICE} 钻石，"
                                f"你只有 {user.get('钻石', 0)}")

    user["钻石"] -= SVIP_PRICE
    user["SVIP"] = "永久"
    user["VIP"] = "永久"   # SVIP 自动解锁 VIP 所有特权
    save_data(user_data)
    return _reply(user_key, (
        f"👑👑 SVIP 开通成功（永久）！\n"
        f"解锁：\n"
        f"  · VIP 全部特权（经验/丹药礼包）\n"
        f"  · 【SVIP购买 名称 数量】无视特供轮换与库存\n"
        f"发【会员中心】查看全部特权\n"
        f"剩余钻石：{user['钻石']}"))


# ============ SVIP 专属购买通道（无视特供轮换与库存） ============
def _svip_catalog(group_key):
    """SVIP 可买清单：今日特供全部（按原价）+ 全部经验商品 + 回血药"""
    from plugins.shop import daily_shop_items
    cat = {}
    for it in daily_shop_items(group_key):
        entry = dict(it)
        entry["价格"] = int(it.get("原价", it["价格"]))
        cat[it["名称"]] = entry
    from plugins.shop_data import SHOP_EXP
    for name, exp, price in SHOP_EXP:
        cat.setdefault(name, {"名称": name, "类型": "经验",
                              "价格": int(price), "货币": "铜币",
                              "数值": int(exp), "说明": f"买后立即 +{exp} 经验"})
    cat.setdefault("回血药", {"名称": "回血药", "类型": "药品",
                              "价格": 70, "货币": "金币",
                              "说明": "使用后回复 30% 最大血量"})
    return cat


@zz_command(r"^(?:SVIP|svip|超级会员|超级VIP)购买\s*(\S+?)(?:\s+(\d+))?$")
async def svip_buy(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    if not svip_active(user):
        return _reply(user_key, (
            "这是 SVIP 专属通道\n"
            "发【购买SVIP】开通（688 钻石，永久）\n"
            "含 VIP 全部特权 + 无视特供轮换与库存"))

    name = ctx.match.group(1)
    num = int(ctx.match.group(2) or 1)
    cat = _svip_catalog(group_key)
    it = cat.get(name)
    if not it:
        return _reply(user_key, (
            "SVIP 商店没有这件商品\n"
            "可买：今日特供全部商品、经验类商品、回血药\n"
            "发【SVIP购买 经验卡 3】试试"))
    if it["类型"] == "装备" and num != 1:
        return _reply(user_key, "装备一次只能买 1 件")
    num = max(1, min(num, 99))

    currency = it["货币"]
    total = int(it["价格"]) * num
    if int(user.get(currency, 0)) < total:
        return _reply(user_key, f"{currency}不足：{name} ×{num} 需要 {total} {currency}，"
                                f"你只有 {user.get(currency, 0)}")

    user[currency] = int(user.get(currency, 0)) - total

    if it["类型"] == "装备":
        quality = roll_quality(random)
        add_equipment(user, name, quality, 1)
        extra = (f"品质：{QUALITY_TAG.get(quality, quality)}\n"
                 f"已放入背包，发【装备 {name}】即可生效")
    elif it["类型"] == "经验":
        gain = int(it["数值"]) * num
        user["经验"] = int(user.get("经验", 0)) + gain
        extra = f"经验 +{gain}，当前经验 {user['经验']}"
    else:
        user[name] = int(user.get(name, 0)) + num
        extra = f"已放入背包，当前 {name} {user[name]}"

    save_data(user_data)
    return _reply(user_key, (
        f"👑 SVIP 购买成功：{name} ×{num}\n"
        f"花费 {total} {currency}（原价，无折扣）\n"
        f"剩余 {currency}：{user[currency]}\n{extra}"))


# ============ 会员卡福利（每日领取，签到也会自动发） ============
@zc_command("会员卡福利", "月卡福利", "领月卡福利", "月卡奖励")
async def month_card_welfare(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    if not month_card_active(user):
        return _reply(user_key, (
            "你还没有开通会员卡\n"
            f"发【购买小月卡】{SMALL_CARD_PRICE} 钻石 / {CARD_DAYS} 天，"
            f"或【购买大月卡】{BIG_CARD_PRICE} 钻石 / {CARD_DAYS} 天（奖励 ×2）"))

    got = grant_card_daily(user)
    if not got:
        return _reply(user_key, (
            "今天的会员卡福利已经领过了（签到时会自动发放）\n明天再来～"))

    reward, big = got
    save_data(user_data)
    title = "大月卡福利（双倍）" if big else "小月卡福利"
    return _reply(user_key, (
        f"💳 {title}领取成功！\n"
        f"💰 金币 +{reward['金币']}\n"
        f"🎁 宝箱 +{reward['宝箱']}\n"
        f"🪱 普通鱼饵 +{reward['普通鱼饵']}\n"
        f"💠 下品灵石 +{reward['下品灵石']}\n"
        f"✨ 经验 +{reward['经验']}\n"
        f"明天记得再来领～"))


# ============ VIP / SVIP 每日会员福利 ============
@zc_command("会员福利", "领会员福利", "VIP福利", "SVIP福利")
async def vip_welfare(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    if not vip_active(user):
        return _reply(user_key, (
            "会员福利是 VIP / SVIP 专属\n"
            f"发【购买VIP】{VIP_PRICE} 钻石永久开通，"
            f"或【购买SVIP】{SVIP_PRICE} 钻石（含每日宝箱）"))

    today = today_str()
    if user.get("会员福利日期") == today:
        return _reply(user_key, "今天的会员福利已经领过了，明天再来～")

    user["会员福利日期"] = today
    if svip_active(user):
        tkn, gold, exp, copper, chest = 5, 8, 300, 1500, 1
    else:
        tkn, gold, exp, copper, chest = 3, 5, 150, 800, 0
    user["灵宠令"] = int(user.get("灵宠令", 0) or 0) + tkn
    user["金币"] = int(user.get("金币", 0) or 0) + gold
    user["经验"] = int(user.get("经验", 0) or 0) + exp
    user["铜币"] = int(user.get("铜币", 0) or 0) + copper
    if chest:
        user["宝箱"] = int(user.get("宝箱", 0) or 0) + chest

    save_data(user_data)
    return _reply(user_key, (
        f"{'👑👑 SVIP' if svip_active(user) else '👑 VIP'} 每日会员福利\n"
        f"🎴 灵宠令 +{tkn}\n"
        f"🪙 金币 +{gold}\n"
        f"✨ 经验 +{exp}\n"
        f"💰 铜币 +{copper}"
        + (f"\n🎁 宝箱 +{chest}" if chest else "")
        + "\n明天记得再来领～"))
