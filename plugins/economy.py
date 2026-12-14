# -*- coding: utf-8 -*-
"""银行 / 个人信息 / 排行榜 / 赠送 / 签到 / 今日运势

从 bot.py 拆分出来的插件；导入即自动注册指令（@zc_command / @zz_command）。
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
from plugins.pvp import get_rank as _pvp_get_rank  # noqa: E402,F401
from plugins.cultivation_data import PILLS as _PILLS
_RES_ALT = bot._RES_ALT

# 主人指令【获取】可发放的全部基础资源：
# 货币/卡/经验/灵石/宝箱 + 全部破境丹药 + 灵气/灵宠材料/装备材料
_OWNER_RESOURCES = tuple(dict.fromkeys(
    tuple(bot.RESOURCE_TYPES) + tuple(_PILLS) + (
        "灵气", "灵宠粮", "灵髓", "灵宠令",
        "突破石", "洗练石", "装备精魄", "回血药", "还魂丹",
    )
))
_OWNER_RES_ALT = "|".join(_OWNER_RESOURCES)

# 【送/给】可赠送的基础物资：货币/卡/灵石/宝箱 + 丹药 + 灵宠/装备/修仙材料
# 不含经验（角色成长属性不可赠送）
GIFTABLE_RESOURCES = tuple(r for r in _OWNER_RESOURCES if r != "经验")

_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t


def _equip_brief(user):
    """一行装备摘要（由 __init__ 注入的 equipped_keys 提供数据）"""
    parts = []
    for slot in ("武器", "盔甲", "饰品"):
        try:
            keys = equipped_keys(user, slot)
        except Exception:
            keys = []
        for k in keys:
            parts.append(str(k).split("·")[0])
    return "、".join(parts) if parts else "赤手空拳"

# ============ 银行 ============
# 定期存款 / 取款 / 贷款 已迁到 plugins/bank.py（那边注册得更晚，正则更长）


UPGRADE_RATE = 110    # 升级：110 铜 = 1 金，110 金 = 1 钻（约 11% 手续费）
DOWNGRADE_RATE = 100  # 降级：1 金 = 100 铜，1 钻 = 100 金


def _exchange_reply(user_key, text):
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n" + text}}]


@zz_command(r"^兑换\s*(\d+)\s*(铜币|金币|钻石)$")
async def exchange(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    num = int(ctx.match.group(1))
    currency = ctx.match.group(2)

    if num <= 0:
        return _exchange_reply(user_key, "数量必须大于0")

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    # 金币/钻石 = 用上一级货币升级购买；铜币 = 把金币降级换回来
    if currency == "金币":
        cost, cost_cur, gain = num * UPGRADE_RATE, "铜币", num
    elif currency == "钻石":
        cost, cost_cur, gain = num * UPGRADE_RATE, "金币", num
    else:
        need = max(1, (num + DOWNGRADE_RATE - 1) // DOWNGRADE_RATE)
        cost, cost_cur, gain = need, "金币", need * DOWNGRADE_RATE

    have = int(user.get(cost_cur, 0) or 0)
    if have < cost:
        return _exchange_reply(
            user_key, f"{cost_cur}不足！\n本次需要：{cost:,} {cost_cur}\n你拥有：{have:,} {cost_cur}")

    user[cost_cur] = have - cost
    user[currency] = int(user.get(currency, 0) or 0) + gain
    save_data(user_data)
    return _exchange_reply(
        user_key, f"兑换成功\n消耗：{cost:,} {cost_cur}\n获得：{gain:,} {currency}\n"
                  f"当前{currency}：{int(user.get(currency, 0) or 0):,}")


@zz_command(r"^(?:兑换全部|全部兑换)\s*(铜币|金币|钻石)$")
async def exchange_all(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    currency = ctx.match.group(1)

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    if currency == "金币":
        have, cost_cur, num = int(user.get("铜币", 0) or 0), "铜币", 0
        num = have // UPGRADE_RATE
        cost = num * UPGRADE_RATE
    elif currency == "钻石":
        have, cost_cur = int(user.get("金币", 0) or 0), "金币"
        num = have // UPGRADE_RATE
        cost = num * UPGRADE_RATE
    else:
        have, cost_cur = int(user.get("金币", 0) or 0), "金币"
        num, cost = have * DOWNGRADE_RATE, have

    if num <= 0:
        return _exchange_reply(user_key, f"没有可以兑换的{cost_cur}")

    user[cost_cur] = have - cost
    user[currency] = int(user.get(currency, 0) or 0) + num
    save_data(user_data)
    return _exchange_reply(
        user_key, f"兑换成功（全部）\n消耗：{cost:,} {cost_cur}\n获得：{num:,} {currency}\n"
                  f"当前{currency}：{int(user.get(currency, 0) or 0):,}")


@zz_command(r"^换回\s*(\d+)\s*金币$")
async def exchange_back(ctx):
    """钻石降级换回金币（1 钻石 = 100 金币）。"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    num = int(ctx.match.group(1))
    if num <= 0:
        return _exchange_reply(user_key, "数量必须大于0")

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    need = max(1, (num + DOWNGRADE_RATE - 1) // DOWNGRADE_RATE)
    have = int(user.get("钻石", 0) or 0)
    if have < need:
        return _exchange_reply(
            user_key, f"钻石不足！\n换回 {num:,} 金币需要 {need} 钻石\n你拥有：{have} 钻石")

    user["钻石"] = have - need
    user["金币"] = int(user.get("金币", 0) or 0) + need * DOWNGRADE_RATE
    save_data(user_data)
    return _exchange_reply(
        user_key, f"兑换成功\n消耗：{need} 钻石\n获得：{need * DOWNGRADE_RATE:,} 金币\n"
                  f"当前金币：{int(user.get('金币', 0) or 0):,}")


def _deposit_count(user):
    try:
        from plugins.bank import ensure_bank
        return len(ensure_bank(user)["存款"])
    except Exception:
        return 0


def _deposit_brief(user):
    try:
        from plugins.bank import ensure_bank
        ds = ensure_bank(user)["存款"]
    except Exception:
        ds = []
    if not ds:
        return "　暂无（发【银行】查看）"
    by = {}
    for d in ds:
        by[d["货币"]] = by.get(d["货币"], 0) + int(d["本金"])
    return "　" + "、".join(f"{v} {k}" for k, v in by.items()) + "（发【银行】查看详情）"


def _deposit_copper(user):
    try:
        from plugins.bank import ensure_bank
        ds = ensure_bank(user)["存款"]
    except Exception:
        ds = []
    rate = {"铜币": 1, "金币": 100, "钻石": 10000}
    return sum(int(d["本金"]) * rate.get(d["货币"], 1) for d in ds)


# ============ 个人信息 ============
@zc_command("个人信息", "信息", "查看信息", "查看")
async def profile(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    target = get_at_qq(ctx)

    # 查看别人：只显示基础信息（保护隐私）
    if target:
        target = str(target)
        other = user_data.get(group_key, {}).get(target)
        if not other:
            return [{"type": "text", "data": {"text": f"\n未找到 {target} 的数据\n（对方在本群还没有任何记录）"}}]
        level, remain, next_need = calc_level(other["经验"])
        nick = other.get("昵称", "未知")
        pvp_score = int(other.get("pvp积分", 0))
        pvp_rank = _pvp_get_rank(pvp_score)
        elem = other.get("五行属性", "") or ""
        from plugins.weapon import level_of as _lv_of
        from plugins.cultivation_data import realm_name as _realm_name
        _lv = _lv_of(other)
        if elem:
            elem_str = f"{element_label(elem)}"
        elif _lv < ELEMENT_SELECT_LEVEL:
            elem_str = f"⚪未解锁（Lv.{ELEMENT_SELECT_LEVEL}）"
        else:
            elem_str = "⚪普通（无属性）"
        _realm = int(other.get("境界", 0) or 0)
        text = (
            qq_t("个人信息") + "\n"
            f"♡ 昵称：{nick}\n"
            f"🎐 等级：Lv.{level}\n"
            f"📊 经验：{other['经验']}\n"
            f"📅 签到：{other['签到次数']}天\n"
            f"⚔️ 战力：{weapon_power(other)}\n"
            f"☯️ 境界：{_realm_name(_realm)}\n"
            f"🎖️ PVP段位：{pvp_rank}（{pvp_score}分）\n"
            f"🎨 五行：{elem_str}\n"
        )
        return [{"type": "text", "data": {"text": text}}]

    # 查看自己：显示完整信息
    init_user(group_key, user_key)
    me = user_data[group_key][user_key]
    cfg = group_config[group_key]
    level, remain, next_need = calc_level(me["经验"])

    # 动态生成货币列表
    currency_lines = []
    for c in CURRENCY_TYPES:
        currency_lines.append(f"{c}：{fmt_num(me.get(c, 0))}\n")

    pvp_score = int(me.get("pvp积分", 0))
    pvp_rank = _pvp_get_rank(pvp_score)
    pvp_win_streak = int(me.get("pvp连胜", 0))
    rank_protection = int(me.get("段位保护卡", 0))

    # 装备属性数值
    from plugins.weapon import equip_stats as _equip_stats
    s = _equip_stats(me)

    # BOSS 相关个人数据（BOSS 面板只展示 BOSS 本体，个人进度统一放这里）
    try:
        from plugins.boss import attack_limit, get_boss
        _boss = get_boss(group_key)
        _boss_used = (_boss.get("出手") or {}).get(user_key, 0)
        _boss_extra = int(me.get("今日额外出手", 0) or 0)
        _extra_str = f"（额外+{_boss_extra}）" if _boss_extra else ""
        boss_line = (
            f"👹 BOSS：今日出手 {_boss_used}/{attack_limit(me)}{_extra_str}"
            f"　本只伤害 {(_boss.get('伤害') or {}).get(user_key, 0)}"
            f"　今日总伤害 {fmt_num(int(me.get('今日BOSS伤害', 0) or 0))}\n"
        )
    except Exception:
        boss_line = ""

    # 天赋摘要：只显示可用点数
    from plugins.talent import talent_available
    from plugins.cultivation_data import realm_name as _realm_name
    t_avail = talent_available(me)
    t_text = f"可用 {t_avail} 点"
    _realm = int(me.get("境界", 0) or 0)

    text = (
        qq_t("个人信息") + "\n"
        f"♡ 昵称：{ctx.nickname}\n"
        f"🎐 等级：Lv.{level}\n"
        f"📊 经验：{fmt_num(remain)}/{fmt_num(next_need)}\n"
        f"📅 签到：{me['签到次数']}天\n"
        f"⚔️ 战力：{fmt_num(weapon_power(me))}\n"
        f"☯️ 境界：{_realm_name(_realm)}\n"
        f"❤️ 血量：{fmt_num(hp_now(me))}/{fmt_num(hp_max(me))}\n"
        f"🗡️ 攻击 {s['攻击']}　🛡️ 防御 {s['防御']}　💨 速度 {s.get('速度', 0)}\n"
        f"💥 暴击 {s['暴击']}%　💢 暴伤 {s['暴伤']}%　🗡️ 穿透 {s.get('穿透', 0)}\n"
        f"🎨 五行：{element_label(me.get('五行属性', '') or '') if me.get('五行属性') else ('⚪未解锁（Lv.' + str(ELEMENT_SELECT_LEVEL) + '）' if level < ELEMENT_SELECT_LEVEL else '⚪普通（无属性）')}\n"
        f"✨ 天赋：{t_text}\n"
        f"{boss_line}"
        f"🎖️ PVP段位：{pvp_rank}（{pvp_score}分） 🔥连胜：{pvp_win_streak} 🛡️保护卡：{rank_protection}\n\n"
        "♪ " + qq_e("变色钻石") + "我的资产\n"
        + "".join(currency_lines) + "\n"
        f"🏦 定期存款（{_deposit_count(me)}笔）\n"
        f"{_deposit_brief(me)}\n\n"
        + qq_f() + "\n"
        "💡 五行天赋：查看五行和天赋详情\n"
        "💡 卡牌、装备详情请看【背包】或【装备】"
    )
    return [{"type": "text", "data": {"text": text}}]

# ============ 排行榜 ============
def _get_group_users(group_key):
    return user_data.get(group_key, {})


def _rank_name(group_key, qq, data):
    """榜单展示名，带上佩戴的成就称号"""
    from plugins.achievements import titled_name
    return titled_name(group_key, qq, data.get("昵称") or "未知")


@zc_command("财富榜", "资产榜")
async def rank_wealth(ctx):
    group_key = str(ctx.group_id)
    users = _get_group_users(group_key)
    if not users:
        return "本群暂无数据"

    ranking = []
    for qq, data in users.items():
        total = data.get("铜币", 0) + data.get("金币", 0) * 100 + data.get("钻石", 0) * 10000
        total += _deposit_copper(data)
        nick = _rank_name(group_key, qq, data)
        ranking.append((total, nick, qq))
    ranking.sort(reverse=True)

    return rank_card(
        "财富之榜",
        [(nick, "") for total, nick, qq in ranking],
        subtitle=f"共 {len(users)} 位用户参与 · 不显示具体资产",
        style="podium",
    )


@zc_command("等级榜")
async def rank_level(ctx):
    group_key = str(ctx.group_id)
    users = _get_group_users(group_key)
    if not users:
        return "本群暂无数据"

    ranking = []
    for qq, data in users.items():
        exp = data.get("经验", 0)
        lv, _, _ = calc_level(exp)
        nick = _rank_name(group_key, qq, data)
        ranking.append((exp, lv, nick, qq))
    ranking.sort(reverse=True)

    return rank_card(
        "等级之榜",
        [(nick, f"Lv.{lv}　{exp:,} 经验") for exp, lv, nick, qq in ranking],
        subtitle=f"共 {len(users)} 位用户参与",
        style="cards",
    )


@zc_command("活跃榜")
async def rank_active(ctx):
    group_key = str(ctx.group_id)
    users = _get_group_users(group_key)
    if not users:
        return "本群暂无数据"

    ranking = []
    today = today_str()
    for qq, data in users.items():
        # 只统计今天真正发过言的人，否则零点后会显示昨天的数据
        if data.get("今日任务日期") != today:
            continue
        count = data.get("今日发言", 0)
        if count <= 0:
            continue
        nick = _rank_name(group_key, qq, data)
        ranking.append((count, nick, qq))
    ranking.sort(reverse=True)

    if not ranking:
        return "今日还没有人发言哦~"

    return rank_card(
        "活跃之榜",
        [(nick, f"{count} 条") for count, nick, qq in ranking],
        subtitle=f"今日发言 · 共 {len(ranking)} 人",
        style="cards",
    )

@zc_command("签到榜")
async def rank_sign(ctx):
    group_key = str(ctx.group_id)
    users = _get_group_users(group_key)
    if not users:
        return "本群暂无数据"

    today_str = str(date.today())
    ranking = []
    for qq, data in users.items():
        if data.get("签到时间") != today_str:
            continue
        ts = data.get("今日签到时间戳", 0)
        if ts <= 0:
            continue
        nick = _rank_name(group_key, qq, data)
        ranking.append((ts, nick, qq))
    ranking.sort()

    if not ranking:
        return "今天还没有人签到哦~"

    return rank_card(
        "签到之榜",
        [(nick, _t.strftime("%H:%M:%S", _t.localtime(ts))) for ts, nick, qq in ranking],
        subtitle=f"今日签到 · 共 {len(ranking)} 人（按先后）",
        style="cards",
    )


@zc_command("段位榜", "PVP榜", "积分榜")
async def rank_pvp(ctx):
    group_key = str(ctx.group_id)
    users = _get_group_users(group_key)
    if not users:
        return "本群暂无数据"

    ranking = []
    for qq, data in users.items():
        score = int(data.get("pvp积分", 0))
        if score <= 0 and int(data.get("pvp场次", 0)) == 0:
            continue
        rank_name = _pvp_get_rank(score)
        nick = _rank_name(group_key, qq, data)
        ranking.append((score, rank_name, nick, qq))
    ranking.sort(key=lambda x: x[0], reverse=True)

    if not ranking:
        return "本群还没人参与过 PVP 哦～"

    return rank_card(
        "段位之榜",
        [(nick, f"{rank_name} · {score} 分") for score, rank_name, nick, qq in ranking],
        subtitle=f"PVP 段位 · 共 {len(ranking)} 位参赛者",
        style="dark",
    )


@zc_command("排行榜单", "排行榜", "榜单")
async def rank_menu(ctx):
    return (
        qq_t("排行榜单") + "\n"
        "♡ 发下面的指令看对应的榜（图片）\n\n"
        "💰 财富榜　总资产（现金 + 存款）\n"
        "🎐 等级榜　经验与等级\n"
        "🙋 活跃榜　今日发言条数\n"
        "📅 签到榜　今日签到先后\n"
        "⚔️ 战力榜　装备与等级的综合战力\n"
        "🏅 段位榜　PVP 段位与积分\n"
        "🧘 修仙榜　境界与灵气\n"
        "🌀 副本榜　最高通关层数\n"
        "👹 BOSS榜　今日世界 BOSS 伤害\n"
        + qq_f()
    )


# ============ 排行榜周奖 ============
# 每周一结算：各组榜单前 3 名发宝箱 + 下品灵石
RANK_SEASON_REWARD = (2, 1, 1)              # 第1~3名宝箱
RANK_SEASON_STONE = (10, 6, 3)              # 第1~3名下品灵石


def _week_tag():
    iso = datetime.now().isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def _rank_board_lists(group_key):
    """返回 (财富榜、修仙榜、活跃榜) 各自前 3 名"""
    users = user_data.get(group_key, {})
    wealth, cultivation, active = [], [], []
    for qq, d in users.items():
        if not isinstance(d, dict):
            continue
        nick = _rank_name(group_key, qq, d)
        total = (int(d.get("铜币", 0) or 0) + int(d.get("金币", 0) or 0) * 100
                 + int(d.get("钻石", 0) or 0) * 10000 + _deposit_copper(d))
        wealth.append((total, nick, d))
        realm = int(d.get("境界", 0) or 0)
        qi = int(d.get("灵气", 0) or 0)
        if realm > 0 or qi > 0:
            cultivation.append(((realm, qi), nick, d))
        acc = d.get("成就累计")
        acts = int(acc.get("总发言", 0) or 0) if isinstance(acc, dict) else 0
        if acts <= 0:
            acts = int(d.get("今日发言", 0) or 0)
        if acts > 0:
            active.append((acts, nick, d))

    wealth.sort(key=lambda x: -x[0])
    cultivation.sort(key=lambda x: (-x[0][0], -x[0][1]))
    active.sort(key=lambda x: -x[0])
    return wealth[:3], cultivation[:3], active[:3]


async def settle_rank_rewards():
    """每周一由 chime 调用：三榜前 3 名发宝箱+灵石，群内播报"""
    week_tag = _week_tag()
    results = []
    for gk, cfg in list(group_config.items()):
        if cfg.get("榜单赛季") == week_tag:
            continue
        if not group_online(gk):
            # 关机的群先不发消息，但赛季标记仍要设，避免下次重复结算
            cfg["榜单赛季"] = week_tag
            continue
        wealth, cultivation, active = _rank_board_lists(gk)
        if not (wealth or cultivation or active):
            cfg["榜单赛季"] = week_tag
            continue

        lines = [qq_t("榜单周奖"), f"📅 {week_tag}", ""]
        medals = ["🥇", "🥈", "🥉"]
        for title, rows in (("修仙榜", cultivation), ("财富榜", wealth), ("活跃榜", active)):
            if not rows:
                continue
            lines.append("♪ " + qq_e("四叶草") + f"{title}")
            for i, (_val, nick, user) in enumerate(rows):
                chest, stone = RANK_SEASON_REWARD[i], RANK_SEASON_STONE[i]
                user["宝箱"] = int(user.get("宝箱", 0) or 0) + chest
                user["下品灵石"] = int(user.get("下品灵石", 0) or 0) + stone
                lines.append(f"  {medals[i]} {nick}　宝箱×{chest}　下品灵石×{stone}")
            lines.append("")
        lines.append("💡 每周一 8 点结算，想上榜就多活跃")
        cfg["榜单赛季"] = week_tag
        results.append((gk, "\n".join(lines)))

    if results:
        save_data(user_data)
        save_group(group_config)
    if bot.active_ws is None:
        return
    for gk, msg in results:
        try:
            await call_api(bot.active_ws, "send_group_msg", {
                "group_id": int(gk), "message": msg,
            })
            await asyncio.sleep(0.3)
        except Exception as e:
            logger.warning(f"[榜单周奖] 群 {gk} 发送失败：{e}")


# ============ 赠送资源 ============
def _transfer_equipment(sender, receiver, raw, num, user_key, target_qq):
    """赠送装备（含品质/强化），返回消息段；raw 不是装备名时返回 None"""
    from plugins.equip_data import EQUIPMENT, QUALITY_TAG
    from plugins.weapon import (add_equipment, ensure_equip, equipped_keys,
                                owned_keys, split_key)

    raw = raw.strip()
    base = raw.split("·")[0]
    if base not in EQUIPMENT:
        return None

    ensure_equip(sender)
    ensure_equip(receiver)
    slot = EQUIPMENT[base][0]
    equipped = set(equipped_keys(sender, slot))
    has_q = "·" in raw
    want_q = split_key(raw)[1] if has_q else None
    want_plus = split_key(raw)[2] if has_q else None

    cands = []
    for k, c in owned_keys(sender, slot):
        nm, q, plus = split_key(k)
        if nm != base or k in equipped:
            continue
        if want_q and q != want_q:
            continue
        if want_plus and plus != want_plus:
            continue
        cands.append((k, q, plus, int(c)))

    def _err(msg):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n" + msg}}]

    if not cands:
        return _err(f"你没有可送的【{base}】\n（正装备着的不能送）")
    if len(cands) > 1 and not has_q:
        opts = "、".join(
            f"{base}·{QUALITY_TAG.get(q, q)}" + (f"+{p}" if p else "")
            for _, q, p, _ in cands)
        return _err(f"你有好几件【{base}】，请指定品质再送：\n{opts}")

    key, q, plus, have = cands[0]
    from plugins.weapon import _enchant_key_of
    if _enchant_key_of(sender, key):
        return _err("这件装备正在器灵寄宿中，赠送会让器灵丢失\n"
                    "先发【取消蕴养】再赠送")
    shown = f"{QUALITY_TAG.get(q, q)} {base}" + (f"+{plus}" if plus else "")
    if have < num:
        return _err(f"{shown} 数量不足\n你拥有：{have}")

    bag = sender["装备"][slot]
    left = have - num
    if left > 0:
        bag[key] = left
    else:
        bag.pop(key, None)
    add_equipment(receiver, base, q, num, plus)
    return [
        {"type": "at", "data": {"qq": user_key}},
        {"type": "text", "data": {"text": "\n赠送成功\n向 "}},
        {"type": "at", "data": {"qq": target_qq}},
        {"type": "text", "data": {"text": (
            f" 送出 {shown} ×{num}\n你剩余该装备：{left}")}},
    ]


@zz_command(rf"^(送|给)\s*(\d+)\s*(\S+)$")
async def send_resource(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    target_qq = get_at_qq(ctx)
    if not target_qq:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n请艾特赠送目标用户"}}]

    num = int(ctx.match.group(2))
    res_name = ctx.match.group(3)

    if num <= 0:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n数量必须大于0"}}]

    init_user(group_key, user_key)
    init_user(group_key, target_qq)
    sender = user_data[group_key][user_key]
    receiver = user_data[group_key][target_qq]

    from plugins.bank import loan_active
    if loan_active(sender):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 贷款未还清前不能赠送\n先发【还债】结清贷款")}}]

    from plugins.farm import gift_from_bag
    farm_handled, farm_ok, farm_msg = gift_from_bag(sender, receiver, res_name, num)
    if farm_handled:
        if not farm_ok:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n" + farm_msg}}]
        bump_week(sender, "赠送")
        save_data(user_data)
        return [
            {"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n赠送成功\n向 "}},
            {"type": "at", "data": {"qq": target_qq}},
            {"type": "text", "data": {"text": " " + farm_msg}}
        ]

    if res_name not in GIFTABLE_RESOURCES:
        ret = _transfer_equipment(sender, receiver, res_name, num,
                                  user_key, target_qq)
        if ret is not None:
            msg = bump_week(sender, "赠送")
            save_data(user_data)
            if msg:
                ret[-1]["data"]["text"] += "\n" + msg.strip()
            return ret
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n物品不存在！可赠送：{', '.join(GIFTABLE_RESOURCES)}\n"
                    "也可以送装备：送 @某人 1 铁剑·灵品+3")}}]

    have = int(sender.get(res_name, 0) or 0)
    if have < num:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n{res_name}余额不足！\n你拥有：{have}"}}]

    sender[res_name] = have - num
    receiver[res_name] = int(receiver.get(res_name, 0) or 0) + num
    week_msg = bump_week(sender, "赠送")
    if res_name == "铜币":
        bump_ach(sender, "赠送铜币", num)
    save_data(user_data)
    tail = f"\n你剩余{res_name}：{sender[res_name]}"
    if week_msg:
        tail += "\n" + week_msg.strip()
    return [
        {"type": "at", "data": {"qq": user_key}},
        {"type": "text", "data": {"text": f"\n赠送成功\n向 "}},
        {"type": "at", "data": {"qq": target_qq}},
        {"type": "text", "data": {"text": f" 送出 {res_name} ×{num}{tail}"}}
    ]


# ============ 主人资源发放 ============
@zz_command(r"^获取\s*(\d+)\s*(.+)$")
async def get_resource(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not is_master(cfg, user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n该指令仅机器人主人可用"}}]

    num = int(ctx.match.group(1))
    res_name = ctx.match.group(2).strip()

    if num <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n数量必须大于0"}}]

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    # 作物/种子/肥料：进作物背包
    from plugins.farm import owner_add_bag
    farm_handled, farm_ok, farm_msg = owner_add_bag(user, res_name, num)
    if farm_handled:
        save_data(user_data)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n" + farm_msg}}]

    # 基础资源：货币/卡/经验/灵石/宝箱/丹药/灵气/灵宠材料/装备材料
    if res_name in _OWNER_RESOURCES:
        user[res_name] = int(user.get(res_name, 0) or 0) + num
        save_data(user_data)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n发放成功！\n{res_name} +{num}\n"
                    f"当前{res_name}: {user[res_name]}")}}]

    # 装备：支持「木剑」或「木剑·仙品」（也可带强化等级 木剑·仙品+3）
    from plugins.weapon import add_equipment, split_key
    from plugins.equip_data import EQUIPMENT
    name, quality, plus = split_key(res_name)
    if name in EQUIPMENT:
        add_equipment(user, name, quality, num, plus)
        save_data(user_data)
        tag = f"{name}·{quality}" + (f"+{plus}" if plus else "")
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n发放成功！\n{tag} ×{num}\n（已放入背包）")}}]

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                "\n物品不存在！可用：铜币/金币/钻石/经验/下中上品灵石/"
                "各类宝箱卡/全部破境丹药/灵气/灵宠粮/灵髓/灵宠令/"
                "突破石/洗练石/装备精魄/回血药/还魂丹/全部装备（可带品质，如 木剑·仙品）")}}]

# ============ 签到 ============
def _can_makeup_sign(user):
    """返回 (是否可补签, 原因)：上次签到日期+2==今天，且今天未签"""
    from datetime import date, timedelta
    day = today_str()
    if user.get("签到时间") == day:
        return False, "今天已签到"
    last = user.get("上次签到日期")
    if not last:
        return False, "从未签到过"
    try:
        last_d = date.fromisoformat(last)
        today_d = date.today()
        if last_d + timedelta(days=2) == today_d:
            return True, ""
        return False, "不符合补签条件"
    except Exception:
        return False, "日期异常"


@zc_command("签到", "签到系统", "我要签到")
async def qiandao(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_daily_reset(user)
    day = today_str()

    if user["签到时间"] == day:
        return (f"♡ {ctx.nickname}\n✨ 今天已经签过到了呦\n不必重复签到哦~")

    # 先记录"签到前是否满足补签条件"（昨天漏签）
    can_makeup, _ = _can_makeup_sign(user)

    note = ["⚠️ 昨天漏签了，发【补签】花 💎1 钻石补签，连签不断"] if can_makeup else []
    msgs = await _do_sign(ctx, user, day, note=note)

    # 签完后附带补签提醒（不拦截）
    if can_makeup:
        msgs.append({"type": "text", "data": {"text": (
            "\n\n⚠️ 你昨天忘记签到了！\n"
            "发送【补签】花 💎 1 钻石补签昨天的签到\n"
            "（不补签的话连签会从 1 重新计算）")}})

    return msgs


def _makeup_prompt(ctx, user_key):
    """显示补签提示页面（已废弃，保留以便兼容旧调用）"""
    return [
        {"type": "text", "data": {"text": "🎉 签到 🎉\n🎀"}},
        {"type": "at", "data": {"qq": user_key}},
        {"type": "text", "data": {
            "text": "\n\n⚠️ 你昨天忘记签到了！\n花费 💎 1 钻石可以补签昨天的签到\n补签后连签天数不会断\n\n发送【补签】花钻石补签\n发送【签到】仅签到今天（连签会断）"}}
    ]


async def _do_sign(ctx, user, day, generate_fortune=True, note=None, with_card=True,
                   title="签到成功"):
    """执行实际签到逻辑（返回消息段列表）。

    参数：
        day: 签到的日期（YYYY-MM-DD），用于支持补签昨天
        generate_fortune: 是否生成今日运势（补签的"昨天"那次传 False）
        note: 要显示在签到海报里的提醒行（如昨天漏签）
        with_card: 是否附上签到海报（补签也复用同一张海报）
        title: 海报左上角标题，补签传「补签成功」
    """
    user["签到时间"] = day
    if day == today_str():
        user["今日签到时间戳"] = int(_t.time())
    tongb = random.randint(90, 540)   # 原 50~300，+80%
    jingyan = random.randint(10, 150)   # 原 2~75，提高日常经验收益
    from plugins.vip import month_card_active
    _mc = month_card_active(user)
    if _mc:
        tongb = int(tongb * 1.5)   # 月卡：铜币 +50%
        jingyan *= 2               # 月卡：经验 ×2
    user["铜币"] += tongb
    exp_gain = gain_exp(user, jingyan)
    try:  # 周日 / 节假日：签到经验 ×2
        from plugins.weekly import is_rest_day
        if is_rest_day():
            exp_gain *= 2
            rest_bonus = "🎉 周日/节假日：经验 ×2\n"
        else:
            rest_bonus = ""
    except Exception:
        rest_bonus = ""
    user["签到次数"] = int(user.get("签到次数", 0)) + 1
    count = user["签到次数"]

    from datetime import date as _d
    sign_d = _d.fromisoformat(day)
    prev_day = str(_d.fromordinal(sign_d.toordinal() - 1))
    last_sign = user.get("上次签到日期", "")

    if last_sign == prev_day:
        # 正常连续签到
        user["连签天数"] = int(user.get("连签天数", 0)) + 1
        user.pop("_补签前连签", None)         # 已连上，清除暂存
        user.pop("_补签前上次签到日期", None)
    else:
        # 非连续签到（不管漏了几天）：暂存原连签和原 last_sign，
        # 等玩家决定是否补签昨天（补签资格由 buqian 里判断"昨天没签"）
        if day == today_str() and last_sign:
            # 只有今天、且非首次签到才允许补签（首次签到没有"昨天"可补）
            user["_补签前连签"] = int(user.get("连签天数", 0))
            user["_补签前上次签到日期"] = last_sign
        else:
            user.pop("_补签前连签", None)
            user.pop("_补签前上次签到日期", None)
        user["连签天数"] = 1
    user["上次签到日期"] = day
    streak = int(user["连签天数"])
    streak_bonus = min(streak, 30) * 8
    user["铜币"] += streak_bonus

    # 每日固定给 1 灵宠粮（养成抓手，不破坏平衡）
    user["灵宠粮"] = int(user.get("灵宠粮", 0)) + 1

    bonus_lines = []
    bonus_lines.append(f"🔥 连续签到 {streak} 天：+{streak_bonus} 铜币")
    bonus_lines.append("🍖 每日签到：灵宠粮 ×1")

    # 每日 12% 概率触发奇遇
    if random.random() < 0.12:
        rolls = [
            ("💰 奇遇：捡到 15 铜币", lambda u: u.__setitem__("铜币", int(u.get("铜币", 0)) + 15)),
            ("💎 奇遇：捡到 1 金币", lambda u: u.__setitem__("金币", int(u.get("金币", 0)) + 1)),
            ("🎴 奇遇：灵宠令 ×1", lambda u: u.__setitem__("灵宠令", int(u.get("灵宠令", 0)) + 1)),
            ("🪙 奇遇：中品灵石 ×1", lambda u: u.__setitem__("中品灵石", int(u.get("中品灵石", 0)) + 1)),
            ("🎁 奇遇：精致宝箱 ×1", lambda u: u.__setitem__("精致宝箱", int(u.get("精致宝箱", 0)) + 1)),
        ]
        txt, fn = random.choice(rolls)
        fn(user)
        bonus_lines.append(f"✨ {txt}")

    # 节日加成
    try:
        from plugins.festivals import get_festival
        fest = get_festival(_d.fromisoformat(day))
    except Exception:
        fest = None
    if fest:
        tc = random.randint(150, 600)
        tkn = random.randint(2, 4)
        food = random.randint(3, 6)
        user["铜币"] = int(user.get("铜币", 0)) + tc
        user["灵宠令"] = int(user.get("灵宠令", 0)) + tkn
        user["灵宠粮"] = int(user.get("灵宠粮", 0)) + food
        bonus_lines.append(f"🎉 今日【{fest}】福利：+{tc} 铜币 + 灵宠令 ×{tkn} + 灵宠粮 ×{food}")
    if _mc:
        bonus_lines.append("💳 月卡加成：铜币 +50%，经验 ×2")
    # 里程碑奖励：跨过时全部发放（支持补签连跨多个）
    for milestone, reward in ((7, ("金币", 2)), (14, ("金币", 5)),
                              (30, ("钻石", 1)), (60, ("钻石", 1)), (100, ("钻石", 1))):
        # 上次签到前的连签天数 = streak - 1（本次签到贡献 1 天）
        if streak - 1 < milestone <= streak:
            cur, amt = reward
            user[cur] = int(user.get(cur, 0)) + amt
            bonus_lines.append(f"🔥 连签 {milestone} 天奖励：{cur} ×{amt}")
    # 连签里程碑额外送灵宠令（鼓励长期签到）
    for milestone, amt in ((7, 2), (14, 3), (30, 5), (60, 8), (100, 10)):
        if streak - 1 < milestone <= streak:
            user["灵宠令"] = int(user.get("灵宠令", 0)) + amt
            bonus_lines.append(f"🎴 连签 {milestone} 天奖励：灵宠令 ×{amt}")
    week_msg = bump_week(user, "签到")
    if week_msg:
        bonus_lines.append(week_msg.strip())

    # 新手前 7 天签到额外奖励（与全员循环奖励叠加）
    if count == 6:
        # 第 6 天：3 个不同的随机种子
        from plugins.farm import CROPS, _bag
        seed_pool = [k for k, v in CROPS.items() if int(v.get("grow", 0)) > 0]
        picks = random.sample(seed_pool, 3)
        bag = _bag(user)
        for s in picks:
            bag["种子"][s] = int(bag["种子"].get(s, 0) or 0) + 1
        bonus_lines.append(f"🎁 新手第6天礼包：{'、'.join(picks)} 种子各×1")
    elif count == 7:
        # 第 7 天：10 个高品质鱼饵（太虚饵）
        bag = user.get("鱼饵")
        if not isinstance(bag, dict):
            bag = {}
            user["鱼饵"] = bag
        bag["太虚饵"] = int(bag.get("太虚饵", 0) or 0) + 10
        bonus_lines.append("🎁 新手第7天礼包：高品质鱼饵·太虚饵 ×10")
    elif count <= 7:
        newbie_7 = {1: ("精致宝箱", 5), 2: ("灵宠令", 10), 3: ("钻石", 10),
                    4: ("神话宝箱", 1), 5: ("钻石", 10)}
        cur, amt = newbie_7[count]
        user[cur] = int(user.get(cur, 0)) + amt
        bonus_lines.append(f"🎁 新手第{count}天礼包：{cur} ×{amt}")

    # 全员循环签到奖励：每 7 天一轮，按累计签到次数计算（第 10 天 = 第 3 天奖励）
    cyc = (count - 1) % 7 + 1
    if cyc == 4:
        n = random.randint(1, 200)
        user["下品灵石"] = int(user.get("下品灵石", 0)) + n
        bonus_lines.append(f"🔄 签到循环·第4天：下品灵石 ×{n}")
    else:
        cyc_rewards = {1: ("灵宠令", 5), 2: ("钻石", 5), 3: ("精致宝箱", 2),
                       5: ("段位保护卡", 2), 6: ("钻石", 5), 7: ("宝箱", 5)}
        cur, amt = cyc_rewards[cyc]
        user[cur] = int(user.get(cur, 0)) + amt
        label = "普通宝箱" if cur == "宝箱" else cur
        bonus_lines.append(f"🔄 签到循环·第{cyc}天：{label} ×{amt}")

    if count > 30:
        user["金币"] += 5
        bonus_lines.append("🏆 签到超过30天老玩家奖励：金币 ×5")

    task_msg = try_complete_task(user, "签到", "铜币", 50)
    if task_msg:
        bonus_lines.append(task_msg)

    newbie_msg = bump_newbie_task(user, "签到")
    if newbie_msg:
        bonus_lines.append(newbie_msg)

    # 会员卡：签到即发当日奖励（与【会员卡福利】共用同一天次数）
    # 补签昨天时不发，避免和今天的福利日期冲突
    card_hint = ""
    if day == today_str():
        try:
            from plugins.vip import grant_card_daily, card_expiry_hint
            got = grant_card_daily(user)
            if got:
                reward, big = got
                bonus_lines.insert(0, "💳 " + ("大月卡双倍奖励：" if big else "小月卡奖励：")
                                   + "、".join(f"{k}×{v}" for k, v in reward.items()))
            card_hint = card_expiry_hint(user)
            if card_hint:
                bonus_lines.append(card_hint)
        except Exception:
            card_hint = ""

    # 每日奇遇：12% 概率触发一次随机小奖励
    if random.random() < 0.12:
        kind = random.choice(["铜币", "金币", "宝箱", "下品灵石"])
        if kind == "铜币":
            amt = random.randint(200, 800)
            user["铜币"] += amt
            bonus_lines.append(f"🌠 今日奇遇：路边茶摊老板看你顺眼，塞来 {amt} 铜币")
        elif kind == "金币":
            amt = random.randint(5, 20)
            user["金币"] = int(user.get("金币", 0)) + amt
            bonus_lines.append(f"🌠 今日奇遇：替老掌柜跑腿送信，得金币 ×{amt}")
        elif kind == "宝箱":
            user["宝箱"] = int(user.get("宝箱", 0)) + 1
            bonus_lines.append("🌠 今日奇遇：山道捡到一只旧木箱，宝箱 ×1（发【开宝箱】）")
        else:
            amt = random.randint(1, 2)
            user["下品灵石"] = int(user.get("下品灵石", 0)) + amt
            bonus_lines.append(f"🌠 今日奇遇：溪边石缝里有灵光，下品灵石 ×{amt}")

    # 静默生成今日运势（仅当是今天的签到时）
    if generate_fortune and day == today_str():
        try:
            _generate_fortune_for(user, str(ctx.user_id), day)
        except Exception:
            pass

    save_data(user_data)

    bonus_text = ""
    if bonus_lines:
        bonus_text = "\n" + "\n".join(bonus_lines) + "\n"

    # 每日一言：优先调用外部 API（一言/诗词），命中悲凉关键词或失败时用本地词库兜底
    _SAD_WORDS = ("死亡", "绝望", "自杀", "坟墓", "尸体", "血腥", "毁灭",
                  "凋零", "陨落", "离别", "破碎", "终结", "亡", "墓", "坟", "尸")
    sentence = None
    try:
        from plugins import apis
        if random.random() < 0.5:
            data = apis.get_poem()
            if data:
                sentence = f"「{data['content']}」—— {data.get('author', '')}《{data.get('origin', '')}》"
        if not sentence:
            data = apis.get_hitokoto()
            if data:
                frm = f"（{data['from']}）" if data.get("from") else ""
                sentence = f"{data['text']} {frm}".strip()
    except Exception:
        pass
    if not sentence or any(w in sentence for w in _SAD_WORDS):
        sentence = get_daily_sentence(day)

    try:
        from plugins.bank import signin_reminder
        bank_text = signin_reminder(user)
    except Exception:
        bank_text = ""
    try:
        from plugins.activity import activity_hint
        act_text = activity_hint(user)
    except Exception:
        act_text = ""
    # 官方机器人没有真实头像，签到只发「@ + 文字」，不再配图
    result = [
        {"type": "text", "data": {
            "text": "🎉 签到成功 🎉" + qq_e("四叶草") + "\n🎀"}},
        {"type": "at", "data": {"qq": str(ctx.user_id)}},
        {"type": "text", "data": {"text": "\n"}},
    ]
    result.append({"type": "text", "data": {
        "text": f"\n昵称：{getattr(ctx, 'nickname', '') or '群友'}\n签到时间：{day}\n获得铜币：{tongb}\n获得经验：{exp_gain}\n累计签到：{count}天\n连签：{streak}天，加油！\n{rest_bonus}{bonus_text}{bank_text}{act_text}\n💬 {sentence}"}})

    if with_card:
        # 签到海报：桥接看到 sign_card 就渲染成图单独发，渲染失败或关了 image_card 时退回上面的文字
        next_ms = next((m for m in (7, 14, 30, 60, 100) if m > streak), 0)
        remind = [str(x) for x in (note or [])]
        if card_hint:
            remind.insert(0, card_hint.strip().splitlines()[0])
        for extra in (bank_text, act_text):
            line = (extra or "").strip().splitlines()[0].strip() if (extra or "").strip() else ""
            if line:
                remind.append(line)
        result.append({"type": "image", "data": {"sign_card": {
            "标题": title,
            "昵称": getattr(ctx, "nickname", "") or "群友",
            "日期": day,
            "连签": streak,
            "累计": count,
            "铜币": tongb + streak_bonus,
            "经验": exp_gain,
            "里程碑": next_ms,
            "清单": [str(x)[:40] for x in _card_bonus_lines(bonus_lines)[:3]],
            "提醒": remind[:2],
            "一言": sentence,
            "背景": _sign_background(f"{day}|{ctx.user_id}"),
        }}})
    return result


def _card_bonus_lines(bonus_lines):
    """海报上只放 3 条奖励，月卡相关的排在前面（否则会被后面的条目挤掉）"""
    lines = [str(x) for x in (bonus_lines or []) if str(x).strip()]
    head = [x for x in lines if x.startswith("💳")]
    rest = [x for x in lines if not x.startswith("💳")]
    return head + rest


def _sign_background(seed=""):
    """按种子从本地图库取一张签到海报背景图（同人同天稳定、近期不重复）。"""
    try:
        from plugins import gallery

        picked = gallery.pick(seed or bot.today_str(), ("tall", "square", "wide"))
        if picked:
            return picked[0]
    except Exception:
        pass
    folder = os.path.join(bot.DATA_DIR, "c_images")
    try:
        files = [
            f for f in os.listdir(folder)
            if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
        ]
    except OSError:
        return ""
    return os.path.join(folder, random.choice(files)) if files else ""


# ============ 补签 ============
@zc_command("补签", "补签签到")
async def buqian(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_daily_reset(user)
    day = today_str()

    # 前置条件 1：今天必须先签到
    if user["签到时间"] != day:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 不符合补签条件\n"
                    "请先发【签到】完成今日签到\n"
                    "然后再发【补签】补昨天")}}]

    from datetime import date as _d
    today_d = _d.today()
    yesterday = str(_d.fromordinal(today_d.toordinal() - 1))

    # 前置条件 2：昨天必须没签到（不管漏签时长，只要昨天没签就能补）
    # 首次签到的玩家没有"上次签到日期"，不存在可补的昨天，直接拦截
    if user.get("_补签前连签") is None or not user.get("_补签前上次签到日期"):
        # 连续签到的玩家不会有这个暂存 → 昨天没漏签
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 不符合补签条件\n"
                    "你昨天已经签到过了~")}}]

    # 前置条件 3：钻石足够
    if int(user.get("钻石", 0)) < 1:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n💎 钻石不足，补签需要 1 钻石"}}]

    # 弹出暂存
    orig_streak = user.pop("_补签前连签", 0)
    orig_last_sign = user.pop("_补签前上次签到日期", "")

    # 扣钻石
    user["钻石"] -= 1

    # ---- 补签昨天 ----
    # 伪装状态：把"上次签到日期"暂时设为 orig_last_sign，streak 恢复为 orig_streak
    # 让 _do_sign 自己判断"昨天"和 orig_last_sign 的关系
    user["上次签到日期"] = orig_last_sign
    user["连签天数"] = orig_streak

    # 调 _do_sign 补昨天（不生成运势），接住它返回的消息段（带签到海报）
    segs = await _do_sign(ctx, user, yesterday, generate_fortune=False, with_card=True,
                          title="补签成功")

    # ---- 恢复今天的连签 ----
    # 现在 _do_sign 已经处理完昨天的签到逻辑
    # 判断是"续上连签"还是"从零开始"
    day_before_yesterday = str(_d.fromordinal(today_d.toordinal() - 2))

    if orig_last_sign == day_before_yesterday:
        # ★ 只漏了昨天这一天 → 连签续上：
        # orig_streak 是漏签前的连签数，昨天补签 +1，今天之前断了但现在修复 → +1
        # _do_sign(yesterday) 内部 prev_day=前天 = orig_last_sign → streak = orig_streak+1
        # 再 +1 今天 → 最终 orig_streak + 2
        # _do_sign 已经把 streak 算成 orig_streak+1（昨天那次），现在手动 +1
        user["连签天数"] = int(user["连签天数"]) + 1
    else:
        # ★ 漏了很久 → 补签昨天只算 1 天，今天再算 1 天 → 连签 = 2
        # _do_sign(yesterday) 内部 orig_last_sign != 前天 → streak 被重置为 1
        # 手动 +1 今天 → 最终 2
        user["连签天数"] = 2

    user["上次签到日期"] = day
    # _do_sign 用昨天做参数，会把「签到时间」覆盖成昨天；
    # 这里恢复成今天，否则补签后今天还能再签一次，签到榜/日报也会漏掉这个人
    user["签到时间"] = day
    final_streak = int(user["连签天数"])

    save_data(user_data)

    # —— 重写消息段：补签专属 header，但复用 _do_sign 已算出的 @、奖励、连签与海报
    # segs 结构：[text:"🎉签到成功", at, text:"\n", text:"完整奖励说明+每日一句+bonus...", image(sign_card)]
    bonus_tail = ""
    for seg in segs:
        if seg.get("type") == "text" and "获得铜币" in seg.get("data", {}).get("text", ""):
            # 找到完整奖励说明段
            txt = seg["data"]["text"]
            # 把"签到时间"换成"补签日期"
            txt = txt.replace("签到时间：", "补签日期：").replace("累计签到", "补签后累计签到")
            bonus_tail = txt
            break

    # 头像和@从原 segs 里捞出来
    head_at = next((s for s in segs if s.get("type") == "at"), None)
    head_img = next((s for s in segs if s.get("type") == "image"), None)

    # 补签海报：复用签到海报，把标题/连签/提醒换成补签版
    if head_img:
        card = (head_img.get("data") or {}).get("sign_card")
        if isinstance(card, dict):
            card["标题"] = "补签成功"
            card["连签"] = final_streak
            card["里程碑"] = next(
                (m for m in (7, 14, 30, 60, 100) if m > final_streak), 0
            )
            card["提醒"] = ["💎 花费 1 钻石", f"连签恢复为 {final_streak} 天"]

    result = [
        {"type": "text", "data": {"text": (
            "✨ 补签成功 ✨\n💎 花费 1 钻石\n🎀")}},
    ]
    if head_at:
        result.append(head_at)
    result.append({"type": "text", "data": {"text": "\n"}})
    if head_img:
        result.append(head_img)
    result.append({"type": "text", "data": {"text": bonus_tail + (
        f"\n\n💪 补签后连签恢复为 {final_streak} 天 🔥" if final_streak > 1 else
        f"\n\n💪 补签完成"
    )}})
    return result


# ============ 今日运势 ============
# 运气值范围与运势等级绑定，整体仍在 -20 ~ +20 内
LUCK_RANGES = {
    "大吉": (12, 20),
    "中吉": (6, 15),
    "小吉": (2, 10),
    "吉": (0, 5),
    "平": (-3, 3),
    "凶": (-12, -4),
    "大凶": (-20, -12),
}


def _luck_for(seed_str, level):
    return random.Random(f"{seed_str}-luck").randint(*LUCK_RANGES[level])


def _generate_fortune_for(user, user_key, day):
    """生成并写入今日运势；如果今天已生成则返回 False"""
    seed_str = f"{user_key}_{day}"

    if user.get("今日运势日期") == day and user.get("今日运势"):
        # 旧版本可能生成「吉」却 -20 这类矛盾数据，就地按等级修正
        fortune = user["今日运势"]
        level = fortune.get("等级")
        rng = LUCK_RANGES.get(level)
        if rng:
            luck_now = int(fortune.get("运气值", 0) or 0)
            if not (rng[0] <= luck_now <= rng[1]):
                luck = _luck_for(seed_str, level)
                fortune["运气值"] = luck
                if luck >= 20:
                    bump_ach(user, "运气满值")
                return True
        return False

    hash_val = int(hashlib.md5(seed_str.encode('utf-8')).hexdigest(), 16)

    levels = ["大吉", "中吉", "小吉", "吉", "平", "凶", "大凶"]
    weights = [10, 20, 25, 20, 15, 8, 2]
    r_level = hash_val % 100
    cumulative = 0
    level = "平"
    for lv, w in zip(levels, weights):
        cumulative += w
        if r_level < cumulative:
            level = lv
            break
    good_things = [
        "睡到自然醒", "给自己买杯喝的", "给老友发条消息", "整理一次桌面",
        "换条路线回家", "认真吃一顿饭", "提前十分钟出门", "把话说明白",
        "存下第一笔小钱", "拍一张天空", "当面夸一次别人", "关掉提醒一小时",
        "翻两页书", "傍晚出去走走", "清一格衣柜", "听完一整张专辑",
        "给群友点个赞", "早点关灯", "写三行日记", "晒十分钟太阳",
        "把待办划掉一件", "做一次深呼吸", "跟家人通个电话", "试一道新菜",
        "把手机放远一点", "看一部老电影", "给自己留一小时空白", "慢慢走一段路",
        "把窗户开一条缝", "换一只新笔芯", "给充电线理个顺", "把鞋刷一刷",
        "提前一站下车走路", "把冰箱清一遍", "给旧朋友留个言", "听一张陌生的专辑",
        "把桌面壁纸换掉", "午饭点一份没吃过的", "把手上的活切成三步", "认真洗一次水果",
        "把被单换个方向铺", "给绿植浇点水", "写下一个不着急的目标", "把常用的东西归位",
        "关掉一个没用的群提醒", "把明天的衣服先准备好", "对着镜子笑一下", "把计划念一遍"
    ]
    bad_things = [
        "赶最后一分钟", "边走路边回消息", "半夜做决定", "空腹灌咖啡",
        "跟人抬杠", "反复刷同一条坏消息", "把活儿拖到明天", "饿着肚子开会",
        "一次性囤半年的东西", "在气头上回消息", "熬夜补剧", "躺床上刷手机",
        "把密码设成生日", "想着明天再运动", "翻旧聊天记录", "半夜点外卖",
        "硬撑着不休息", "跟风买用不上的东西", "把话说太满", "连轴转不喘气",
        "把情绪憋着", "边吃饭边干活", "临时改计划", "在群里较真",
        "空着手赴约", "把手机带上饭桌", "熬夜赶进度", "连刷三小时短视频",
        "饿着肚子做决定", "在群里翻旧账", "答应得太快", "把钥匙随手一丢",
        "把今天的事推到明天", "跟同事比进度", "喝第三杯咖啡", "临睡前看工作消息"
    ]

    lucky_hours = [
        "07:00-09:00", "09:00-11:00", "11:00-13:00", "13:00-15:00",
        "15:00-17:00", "17:00-19:00", "19:00-21:00", "21:00-23:00"
    ]
    lucky_items = [
        "一杯热可可", "一副耳机", "一张旧照片", "一支顺手的笔", "窗边那束光",
        "半块巧克力", "一把伞", "一条围巾", "一张便利贴", "口袋里的硬币",
        "一杯温水", "一块橡皮", "一枚硬币", "一件旧外套", "一张车票",
        "一块方糖", "一本没读完的书", "一个帆布袋",
        "一支笔芯", "一块手表", "一张明信片", "钥匙扣上的挂件", "半瓶香水",
        "一只马克杯", "一张小纸条", "叠好的纸巾", "兜里的糖", "一副手套",
        "磨旧的钱包", "随身的护身符", "一支口红", "半盒薄荷糖", "那顶旧帽子",
        "贴着贴纸的水壶", "一张会员卡"
    ]
    helpers = [
        "属水的群友", "最近很忙的朋友", "家里长辈", "刚进群的新人",
        "一个话不多的老同学", "同星座的人", "做技术的朋友", "楼下便利店老板",
        "坐你旁边的人", "昨天帮过你的人", "群里最安静的那位", "肯听你抱怨的人",
        "半年没联系的老友", "同城的朋友", "比你年长的人", "一起加过班的人",
        "群里爱发图的那位", "懂行的前辈", "带你入门的人", "刚认识的人",
        "隔壁工位的人", "总在半夜在线的人", "跟你同名的朋友", "开车送你回家的人",
        "帮你带过饭的人", "记得你生日的人", "愿意等你的人", "会催你早点睡的人"
    ]
    keywords = [
        "稳住", "轻装", "收尾", "起头", "留白", "转向", "复盘", "慢一点",
        "先做再说", "断舍离", "少即是多", "别硬撑", "说出来", "早一点",
        "放轻松", "别将就", "往前看", "沉住气", "换个角度", "主动一点",
        "别回头", "清一清", "定下来", "缓一缓"
    ]
    tips = [
        "今天适合把拖了很久的一件小事做完，成就感比想象中大。",
        "有句话你今天说出来会轻松很多，别憋着。",
        "别急着答应别人，先看看自己的时间够不够。",
        "把手机调静音两小时，你会发现世界安静得挺好。",
        "今天的花费里，大概有一笔其实不必花。",
        "如果有人约你，去；如果没人约，也很好。",
        "把水杯灌满，一天会顺很多。",
        "今天不适合做决定，适合先睡一觉。",
        "把今天要做的事写三条，写完就不慌了。",
        "遇到卡住的地方，先去走两步再回来。",
        "别在群里较真，赢了也不会有奖品。",
        "今天适合把话说短一点，效果反而更好。",
        "把最不想做的那件事放到早上第一件。",
        "觉得烦的时候，去洗把脸再回来。",
        "今天别硬撑，累了就歇十分钟。",
        "把答应别人的事记下来，别只记在脑子里。",
        "遇到不想去的局，早点说不。",
        "今天适合把旧的东西处理掉一件。",
        "别拿别人的进度来衡量自己。",
        "出门前多带一件外套，晚上用得着。"
    ]

    colors = ["红色", "橙色", "黄色", "绿色", "青色", "蓝色", "紫色", "粉色", "白色", "黑色"]

    good = good_things[(hash_val // 100) % len(good_things)]
    bad = bad_things[(hash_val // 10000) % len(bad_things)]
    color = colors[(hash_val // 1000000) % len(colors)]
    lucky_num = (hash_val // 100000000) % 100
    lucky_hour = lucky_hours[(hash_val // 10000000000) % len(lucky_hours)]
    lucky_item = lucky_items[(hash_val // 1000000000000) % len(lucky_items)]
    helper = helpers[(hash_val // 100000000000000) % len(helpers)]
    keyword = keywords[(hash_val // 10000000000000000) % len(keywords)]
    tip = tips[(hash_val // 1000000000000000000) % len(tips)]

    # 运气值：-20 ~ +20，且与运势等级联动，不会出现「吉」却 -20 的矛盾
    luck = _luck_for(seed_str, level)
    comments_pool = {
        "大吉": [
            "天选之子！今天买彩票大概率中，抽卡大概率出金！",
            "欧皇附体，今天你说什么都是对的！",
            "鸿运当头，建议今天买张刮刮乐试试水。",
            "运势爆棚，赶紧去群里发个红包庆祝一下！"
        ],
        "中吉": [
            "运气不错，适合做些平时不敢做的事。",
            "顺风顺水，适合社交，去群里混个脸熟吧。",
            "小有波澜，但总体向好，稳中求胜。",
            "宜主动出击，今天脱单概率极大。"
        ],
        "小吉": [
            "平稳中带点小惊喜，适合安分守己。",
            "岁月静好，适合摸鱼偷闲。",
            "平平淡淡才是真，今天适合做个安静的吃瓜群众。",
            "宜按部就班，不宜大动干戈。"
        ],
        "吉": [
            "普普通通，平平安安，也是一种福气。",
            "平凡的一天，不打雷不下雨，挺好。",
            "没有什么特别的，建议低调行事。"
        ],
        "平": [
            "今天没有太大的波澜，建议多喝热水。",
            "不好也不坏，建议遇事不决睡大觉。",
            "运势平平，建议少做决定多躺平。"
        ],
        "凶": [
            "诸事不宜，建议躺在床上装死。",
            "水逆的一天，建议管住嘴，少说话多潜水。",
            "今天容易踩坑，凡事多长个心眼。",
            "谨言慎行，别在群里乱发东西。"
        ],
        "大凶": [
            "建议今天不要出门，不要说话，不要呼吸。",
            "今天不宜上网，建议断网保平安。",
            "极度水逆！建议闭关修炼，远离人群。",
            "大凶之兆，今天你最好连手机都别碰。"
        ]
    }
    pool = comments_pool[level]
    comment = pool[(hash_val // 10000000000) % len(pool)]
    fortune = {
        "等级": level,
        "宜": good,
        "忌": bad,
        "幸运颜色": color,
        "幸运数字": lucky_num,
        "幸运时段": lucky_hour,
        "幸运物品": lucky_item,
        "贵人": helper,
        "关键词": keyword,
        "建议": tip,
        "运气值": luck,
        "短评": comment
    }
    user["今日运势日期"] = day
    user["今日运势"] = fortune
    if luck >= 20:
        bump_ach(user, "运气满值")
    return True


def _wrap_text(text, width):
    text = str(text or "")
    if not text:
        return [""]
    return [text[i:i + width] for i in range(0, len(text), width)]


_QUOTE_SAD_WORDS = ("死亡", "绝望", "自杀", "坟墓", "尸体", "血腥", "毁灭",
                    "凋零", "陨落", "离别", "破碎", "终结", "亡", "墓", "坟", "尸")


def _daily_quote(day):
    """取一条每日一言：诗词/一言接口，失败或不合适时用本地词库"""
    try:
        from plugins import apis

        if random.random() < 0.5:
            data = apis.get_poem()
            if data:
                quote = f"「{data['content']}」—— {data.get('author', '')}"
                if not any(w in quote for w in _QUOTE_SAD_WORDS):
                    return quote
        data = apis.get_hitokoto()
        if data:
            frm = f"（{data['from']}）" if data.get("from") else ""
            quote = f"{data['text']} {frm}".strip()
            if not any(w in quote for w in _QUOTE_SAD_WORDS):
                return quote
    except Exception:
        pass
    return get_daily_sentence(day)


_FORTUNE_THEME = {
    "大吉": ((255, 198, 84), (74, 44, 10)),
    "中吉": ((255, 150, 96), (66, 32, 14)),
    "小吉": ((124, 226, 172), (14, 50, 40)),
    "吉": ((124, 194, 255), (12, 38, 64)),
    "平": ((184, 196, 218), (26, 30, 40)),
    "凶": ((198, 150, 222), (38, 20, 48)),
    "大凶": ((234, 106, 106), (52, 12, 16)),
}

_FORTUNE_COLOR_RGB = {
    "红色": (232, 84, 84), "橙色": (240, 156, 72), "黄色": (240, 208, 84),
    "绿色": (112, 200, 124), "青色": (86, 200, 200), "蓝色": (92, 152, 240),
    "紫色": (164, 124, 232), "粉色": (240, 152, 192), "白色": (236, 238, 244),
    "黑色": (70, 72, 82),
    "红": (232, 84, 84), "橙": (240, 156, 72), "黄": (240, 208, 84),
    "绿": (112, 200, 124), "青": (86, 200, 200), "蓝": (92, 152, 240),
    "紫": (164, 124, 232), "粉": (240, 152, 192), "白": (236, 238, 244),
    "黑": (70, 72, 82), "金": (232, 200, 108), "木": (112, 200, 124),
    "水": (92, 152, 240), "火": (232, 96, 96), "土": (196, 156, 104),
}


def _render_fortune_card(nickname, day, fortune, bonus=0, footer="", image_path=None):
    """渲染今日运势竖版卡片（主题色随运势等级变），失败返回 None（调用方退回文字）"""
    try:
        import os
        import tempfile
        import time

        from PIL import Image, ImageDraw, ImageFilter, ImageFont

        W, H = 860, 1400
        level = str(fortune.get("等级") or "平")
        accent, deep = _FORTUNE_THEME.get(level, _FORTUNE_THEME["平"])
        white, soft = (245, 247, 252, 255), (198, 204, 218, 255)

        def _font(size, bold=False):
            names = ("msyhbd.ttc", "msyh.ttc") if bold else ("msyh.ttc", "simhei.ttf")
            for name in names:
                try:
                    return ImageFont.truetype(f"C:/Windows/Fonts/{name}", size)
                except Exception:
                    continue
            # 非 Windows（安卓容器/服务器）：退到系统已装的中文字体，
            # 否则会落到 load_default，中文全部渲成方块。
            for _p in ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
                       "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
                       "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                       "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"):
                try:
                    return ImageFont.truetype(_p, size)
                except Exception:
                    continue
            return ImageFont.load_default()

        # 背景：优先本地图库（data/fortune_bg → data/c_images），没有就纯主题渐变
        # 按日期取图：同一天固定一张，不随人/次数变化
        base_dir = ""
        try:
            import bot as _bot
            base_dir = str(getattr(_bot, "DATA_DIR", "") or "")
        except Exception:
            base_dir = ""
        if not base_dir:
            base_dir = os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
        candidates = []
        for folder in ("fortune_bg", "c_images"):
            try:
                names = sorted(os.listdir(os.path.join(base_dir, folder)))
            except OSError:
                continue
            candidates += [os.path.join(base_dir, folder, n) for n in names
                           if n.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))]
        bg = None
        pick = ""
        if image_path and os.path.exists(str(image_path)):
            pick = str(image_path)   # 调用方已经取到 API 图，直接用
        elif candidates:
            import hashlib
            import random as _random

            seed = hashlib.md5(str(day).encode("utf-8")).hexdigest()
            pick = _random.Random(seed).choice(candidates)
        if pick:
            try:
                raw = Image.open(pick).convert("RGB")
                ratio = max(W / raw.width, H / raw.height)
                raw = raw.resize((max(W, int(raw.width * ratio + 0.5)),
                                  max(H, int(raw.height * ratio + 0.5))), Image.LANCZOS)
                left, top = (raw.width - W) // 2, (raw.height - H) // 2
                bg = raw.crop((left, top, left + W, top + H)).convert("RGBA")
            except Exception:
                bg = None

        if bg is not None:
            # 轻压暗 + 染一点主题色（别把背景图糊成一块黑板）
            bg = Image.blend(bg, Image.new("RGBA", (W, H), (*deep, 255)), 0.38)
            veil = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            vd = ImageDraw.Draw(veil)
            split = int(H * 0.42)
            for row in range(H):
                if row < split:
                    a = int(26 + 46 * row / split)
                else:
                    a = int(72 + 124 * (row - split) / (H - split))
                vd.line(((0, row), (W, row)), fill=(0, 0, 0, a))
            img = Image.alpha_composite(bg, veil)
        else:
            img = Image.new("RGBA", (W, H))
            pen = ImageDraw.Draw(img)
            for row in range(H):
                t = row / (H - 1)
                pen.line(((0, row), (W, row)), fill=(
                    int(deep[0] * (1 - t) + 9 * t),
                    int(deep[1] * (1 - t) + 11 * t),
                    int(deep[2] * (1 - t) + 16 * t),
                    255,
                ))

        # 顶部主题色光晕
        glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(glow).ellipse(
            (W // 2 - 360, 120, W // 2 + 360, 780),
            fill=(accent[0], accent[1], accent[2], 46),
        )
        img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(90)))

        # 半透明元素单独一层：直接画在背景上会把 alpha 写进像素，糊成白块
        shape = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        sd = ImageDraw.Draw(shape)
        text = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(text)

        def _len(t, font):
            return draw.textlength(t, font=font)

        def _wrap(t, font, max_w, limit=3):
            out, cur = [], ""
            for ch in str(t or ""):
                if _len(cur + ch, font) <= max_w:
                    cur += ch
                else:
                    out.append(cur)
                    if len(out) >= limit:
                        return out
                    cur = ch
            if cur and len(out) < limit:
                out.append(cur)
            return out or [""]

        def _center(t, font, y, fill):
            draw.text(((W - _len(t, font)) / 2, y), t, font=font, fill=fill)

        def _right(t, font, y, fill):
            draw.text((W - 70 - _len(t, font), y), t, font=font, fill=fill)

        # 半透明圆角面板（四边等距 44）
        sd.rounded_rectangle(
            (44, 44, W - 44, H - 44), radius=44,
            fill=(8, 10, 16, 72), outline=(255, 255, 255, 40), width=2,
        )

        # 头部：昵称 / 日期 / 标签
        draw.text((76, 78), str(nickname or "群友")[:12], font=_font(42, True), fill=white)
        draw.text((78, 136), str(day), font=_font(24), fill=soft)
        _right("今日运势", _font(24), 88, (*accent, 235))

        # 运势圆环：等级 + 运气值
        cx, cy, radius = W // 2, 420, 132
        sd.ellipse((cx - radius, cy - radius, cx + radius, cy + radius),
                   outline=(255, 255, 255, 38), width=14)
        luck = int(fortune.get("运气值", 0) or 0)
        draw.arc((cx - radius, cy - radius, cx + radius, cy + radius),
                 start=-90, end=-90 + 360 * max(0.0, min(1.0, (luck + 20) / 40)),
                 fill=(*accent, 255), width=14)

        f_level = _font(84, True)
        draw.text((cx - _len(level, f_level) / 2, cy - 78), level,
                  font=f_level, fill=(*accent, 255))
        f_score = _font(30)
        score = f"{luck:+d}"
        draw.text((cx - _len(score, f_score) / 2, cy + 34), score, font=f_score, fill=white)
        if bonus:
            f_note = _font(22)
            note = f"实际 {luck + bonus:+d}"
            draw.text((cx - _len(note, f_note) / 2, cy + 74), note, font=f_note, fill=soft)

        # 短评
        f_comment = _font(31)
        y = 596
        for chunk in _wrap(fortune.get("短评"), f_comment, 690):
            _center(chunk, f_comment, y, (250, 251, 255, 240))
            y += 46

        # 今日关键词：金色胶囊
        keyword = str(fortune.get("关键词") or "")
        sep = max(716, y + 26)
        if keyword:
            f_kw = _font(26, True)
            text_kw = f"今日关键词 · {keyword}"
            kw_w = int(_len(text_kw, f_kw)) + 68
            sd.rounded_rectangle((W // 2 - kw_w // 2, sep - 34, W // 2 + kw_w // 2, sep + 34),
                                 radius=34, fill=(*accent, 46), outline=(*accent, 150), width=1)
            draw.text((W // 2 - _len(text_kw, f_kw) / 2, sep - 19), text_kw,
                      font=f_kw, fill=(*accent, 255))
            sep += 62

        sd.line((78, sep, W - 78, sep), fill=(255, 255, 255, 34), width=2)

        # 宜 / 忌
        def _fortune_row(label, value, color, top):
            sd.rounded_rectangle((76, top, W - 76, top + 88), radius=26,
                                 fill=(255, 255, 255, 42),
                                 outline=(255, 255, 255, 52), width=1)
            sd.rounded_rectangle((96, top + 20, 152, top + 68), radius=18,
                                 fill=(*color, 60))
            f_tag = _font(32, True)
            draw.text((124 - _len(label, f_tag) / 2, top + 24), label,
                      font=f_tag, fill=(*color, 255))
            t = str(value or "")
            size = 32
            while size > 19 and _len(t, _font(size, True)) > W - 330:
                size -= 2
            draw.text((176, top + (88 - size) / 2 - 4), t,
                      font=_font(size, True), fill=white)

        _fortune_row("宜", fortune.get("宜"), (122, 226, 158), sep + 28)
        _fortune_row("忌", fortune.get("忌"), (255, 148, 148), sep + 126)

        # 幸运四项：色 / 数字 / 时段 / 物品
        box_top = sep + 232
        box_w = (W - 152 - 24) // 2
        box_h = 92
        cells = (
            ("幸运色", fortune.get("幸运颜色")),
            ("幸运数字", fortune.get("幸运数字")),
            ("幸运时段", fortune.get("幸运时段")),
            ("幸运物品", fortune.get("幸运物品")),
        )
        for idx, (label, value) in enumerate(cells):
            col, row = idx % 2, idx // 2
            left = 76 + col * (box_w + 24)
            top = box_top + row * (box_h + 12)
            sd.rounded_rectangle((left, top, left + box_w, top + box_h), radius=24,
                                 fill=(255, 255, 255, 38),
                                 outline=(255, 255, 255, 48), width=1)
            draw.text((left + 24, top + 14), label, font=_font(21), fill=soft)
            size = 30
            while size > 18 and _len(str(value), _font(size, True)) > box_w - 120:
                size -= 2
            draw.text((left + 24, top + 44), str(value), font=_font(size, True), fill=white)
            if label == "幸运色":
                rgb = _FORTUNE_COLOR_RGB.get(str(value), (236, 238, 244))
                sd.ellipse((left + box_w - 66, top + 40, left + box_w - 26, top + 80),
                           fill=(*rgb, 255), outline=(255, 255, 255, 90), width=2)

        # 贵人 / 小建议
        y = box_top + 2 * (box_h + 12) + 12
        # 贵人与建议、以及页脚（每日一言）自下而上排，避免长句互相压字
        helper = str(fortune.get("贵人") or "")
        tip = str(fortune.get("建议") or "")
        f_tip = _font(21)
        f_foot = _font(22)
        f_helper = _font(23)
        foot_rows = _wrap(footer, f_foot, W - 170, limit=2) if footer else []
        tip_rows = _wrap(tip, f_tip, W - 160, limit=2) if tip else []
        box_bottom = box_top + 2 * (box_h + 12)
        # 空间不够就逐级让步：先砍建议到 1 行，再砍贵人，最后压紧四个幸运框
        while True:
            foot_h = 32 * len(foot_rows)
            y_foot = H - 40 - foot_h
            y_tip = y_foot - (14 if foot_rows else 0) - 32 * len(tip_rows)
            y_helper = y_tip - (44 if helper else 0)
            if y_helper >= box_bottom + 12:
                break
            if len(tip_rows) > 1:
                tip_rows = tip_rows[:1]
                continue
            if helper:
                helper = ""
                continue
            y_helper = max(y_helper, box_bottom + 8)   # 兜底：实在挤就贴着框排
            y_tip = max(y_tip, y_helper + (44 if helper else 0))
            y_foot = max(y_foot, y_tip + 32 * len(tip_rows) + (14 if foot_rows else 0))
            break

        if helper:
            draw.text((78, y_helper), "贵人", font=_font(21), fill=soft)
            draw.text((146, y_helper - 2), helper, font=f_helper, fill=(250, 251, 255, 240))
        for idx, chunk in enumerate(tip_rows):
            draw.text((78, y_tip + idx * 32), chunk, font=f_tip, fill=(206, 210, 224, 240))
        for idx, chunk in enumerate(foot_rows):
            _center(chunk, f_foot, y_foot + idx * 32, (232, 234, 240, 242))

        img = Image.alpha_composite(img, shape)
        img = Image.alpha_composite(img, text)

        path = os.path.join(tempfile.gettempdir(),
                            f"fortune_{int(time.time() * 1000)}.jpg")
        img.convert("RGB").save(path, "JPEG", quality=92)
        return path
    except Exception as e:
        logger.info(f"[运势] 卡片渲染失败：{type(e).__name__}: {e}")
        return None


@zc_command("今日运势", "运势", "查运势", "算一卦")
async def daily_fortune(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    ensure_daily_reset(user)
    day = today_str()

    _generate_fortune_for(user, user_key, day)
    save_data(user_data)
    fortune = user["今日运势"]

    luck_raw = int(fortune.get("运气值", 0) or 0)
    lb = luck_bonus(user)
    luck_text = f"{luck_raw:+d}"
    if lb:
        luck_text += f"（好运增益 {lb:+d} → 实际 {luck_raw + lb:+d}）"

    # 拼装运势卡片：本地竖图 + 文字渲染，只发图片
    lines = [
        f"昵称：{getattr(ctx, 'nickname', '') or '群友'}",
        f"日期：{day}",
        f"等级：{fortune['等级']}",
        f"关键词：{fortune.get('关键词', '')}",
        f"幸运色：{fortune['幸运颜色']}",
        f"幸运数字：{fortune['幸运数字']}",
        f"幸运时段：{fortune.get('幸运时段', '')}",
        f"幸运物品：{fortune.get('幸运物品', '')}",
        f"贵人：{fortune.get('贵人', '')}",
        f"运气值：{luck_text}",
        f"宜：{fortune['宜']}",
        f"忌：{fortune['忌']}",
        f"短评：{fortune['短评']}",
        f"建议：{fortune.get('建议', '')}",
    ]
    # 背景图：每人每天固定一张（seed = 日期 + 用户），同一个人当天不变、人与人不同
    image_path = None
    try:
        from plugins import gallery

        who = str(getattr(ctx, "user_id", "") or getattr(ctx, "nickname", "") or "")
        picked = await asyncio.to_thread(gallery.pick_fixed, f"{day}|{who}", ("tall",))
        if picked:
            image_path = picked[0]
    except Exception:
        image_path = None

    card_path = _render_fortune_card(
        getattr(ctx, "nickname", "") or "群友",
        day,
        fortune,
        bonus=lb,
        footer=_daily_quote(day),
        image_path=image_path,
    )
    if card_path:
        return [{"type": "image", "data": {"file": card_path}}]

    # 渲染失败时退回纯文字（不带头像）
    logger.info("[运势] 卡片渲染为空，改发文字")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n" + qq_t("今日运势") + "\n"
                                              + "\n".join(lines) + "\n" + qq_f()}}]
