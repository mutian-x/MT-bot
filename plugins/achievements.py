# -*- coding: utf-8 -*-
"""成就系统（查询结算制 + 统一事件钩子）

设计要点：
1. 判定全部基于 user_data 里已有的字段实时计算，不改动其它插件的业务逻辑；
   只有"累计类"数据需要计数，统一由 bot.bump_ach() 在埋点处累加。
2. 达成即记录（第一次判定为真时写进 成就已达成），奖励在面板手动领取。
3. 播报钩子只有一个：bot.process_group_message 里的 achievement_hook()。
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
from plugins.weapon import WEAPONS, weapon_power

_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t

ACH_CATEGORIES = ["财富", "社交", "运气", "战力", "副本", "群管", "钓鱼", "种田", "彩蛋"]
ACH_NAME_MAX = 6            # 群头衔/群名片上限，成就名都 <= 6 字
ACH_REWARD_DIAMOND = 1      # 每个成就 1 颗钻石


DIAMOND_WORTH = 10000   # 1 钻石 = 100 金币 = 10000 铜币


def _deposit(u):
    """存款折合钻石（铜币/金币/钻石存款都算）"""
    copper = u.get("存款铜币", 0) + u.get("存款金币", 0) * 100
    return u.get("存款钻石", 0) + copper / DIAMOND_WORTH


def _assets(u):
    """总资产折合钻石（铜币、金币、钻石、存款全部计入）"""
    copper = u.get("铜币", 0) + u.get("金币", 0) * 100
    return u.get("钻石", 0) + copper / DIAMOND_WORTH + _deposit(u)


def _cnt(u, key):
    c = u.get("成就累计")
    return int(c.get(key, 0)) if isinstance(c, dict) else 0


def _equipped_all(u):
    eq = u.get("已装备")
    out = []
    if isinstance(eq, dict):
        for v in eq.values():
            if isinstance(v, list):
                out.extend(str(x) for x in v)
    return out


def _weapon_kinds(u):
    """拥有多少种武器（只看武器槽背包，不看品质）"""
    bag = (u.get("装备") or {}).get("武器")
    if not isinstance(bag, dict):
        return 0
    kinds = set()
    for k, c in bag.items():
        if int(c or 0) <= 0:
            continue
        name = str(k).split("·")[0]
        if name in WEAPONS:
            kinds.add(name)
    return len(kinds)


def _days_since(day_text):
    try:
        y, m, d = (int(x) for x in str(day_text).split("-"))
        return (date.today() - date(y, m, d)).days
    except Exception:
        return -1


ACHIEVEMENTS = []


def _add(aid, name, cat, desc, cond):
    assert len(name) <= ACH_NAME_MAX, name
    ACHIEVEMENTS.append({"id": aid, "名称": name, "分类": cat,
                         "说明": desc, "条件": cond})


# ---------------- 财富 6 ----------------
_add("fortune_50", "小有积蓄", "财富", "总资产折合 50 钻石",
     lambda u, d, i: _assets(u) >= 50)
_add("fortune_100", "富甲一方", "财富", "总资产折合 100 钻石",
     lambda u, d, i: _assets(u) >= 100)
_add("fortune_200", "财大气粗", "财富", "总资产折合 200 钻石",
     lambda u, d, i: _assets(u) >= 200)
_add("fortune_500", "富可敌国", "财富", "总资产折合 500 钻石",
     lambda u, d, i: _assets(u) >= 500)
_add("bank_50", "存钱罐", "财富", "存款折合 50 钻石",
     lambda u, d, i: _deposit(u) >= 50)
_add("donate_100000", "大慈善家", "财富", "累计赠送 100,000 铜币",
     lambda u, d, i: _cnt(u, "赠送铜币") >= 100000)

# ---------------- 社交 7 ----------------
_add("chat_100", "冒个泡", "社交", "累计发言 100 条",
     lambda u, d, i: _cnt(u, "总发言") >= 100)
_add("chat_1000", "话痨", "社交", "累计发言 1,000 条",
     lambda u, d, i: _cnt(u, "总发言") >= 1000)
_add("chat_5000", "群聊之光", "社交", "累计发言 5,000 条",
     lambda u, d, i: _cnt(u, "总发言") >= 5000)
_add("sign_10", "签到新星", "社交", "累计签到 10 天",
     lambda u, d, i: u.get("签到次数", 0) >= 10)
_add("sign_100", "百签达人", "社交", "累计签到 100 天",
     lambda u, d, i: u.get("签到次数", 0) >= 100)
_add("pvp_10", "人气之星", "社交", "PVP 擂台胜 10 场",
     lambda u, d, i: _cnt(u, "PVP胜场") >= 10)
_add("voice_20", "群灵魂", "社交", "发送 20 条 AI 语音",
     lambda u, d, i: _cnt(u, "语音次数") >= 20)

# ---------------- 运气 7 ----------------
_add("dia_1", "欧皇附体", "运气", "抽奖抽中钻石 1 次",
     lambda u, d, i: _cnt(u, "中钻石") >= 1)
_add("dia_5", "欧气爆棚", "运气", "抽奖抽中钻石 5 次",
     lambda u, d, i: _cnt(u, "中钻石") >= 5)
_add("bad_5", "非酋之心", "运气", "抽中倒霉日 5 次",
     lambda u, d, i: _cnt(u, "中倒霉日") >= 5)
_add("bad_20", "命中注定", "运气", "抽中倒霉日 20 次",
     lambda u, d, i: _cnt(u, "中倒霉日") >= 20)
_add("edge_10", "双刃剑客", "运气", "抽中双刃剑 10 次",
     lambda u, d, i: _cnt(u, "中双刃剑") >= 10)
_add("lot_50", "抽奖达人", "运气", "累计抽奖 50 次",
     lambda u, d, i: _cnt(u, "抽奖次数") >= 50)
_add("lot_200", "抽奖狂魔", "运气", "累计抽奖 200 次",
     lambda u, d, i: _cnt(u, "抽奖次数") >= 200)
_add("luck_peak_3", "时来运转", "运气", "累计 3 次运气值满 +20",
     lambda u, d, i: _cnt(u, "运气满值") >= 3)
_add("lucky_win", "天选之人", "运气", "被抽为活动幸运儿 1 次",
     lambda u, d, i: _cnt(u, "活动幸运儿") >= 1)

# ---------------- 战力 7 ----------------
_add("wpn_any", "战五渣", "战力", "装上任意一件武器",
     lambda u, d, i: any(str(k).split("·")[0] in WEAPONS
                         for k in (u.get("已装备") or {}).get("武器", [])))
_add("wpn_legend", "神兵利器", "战力", "装备龙渊剑或赤霄",
     lambda u, d, i: any(str(k).split("·")[0] in ("龙渊剑", "赤霄")
                         for k in (u.get("已装备") or {}).get("武器", [])))
_add("wpn_3", "铁匠常客", "战力", "拥有 3 种武器",
     lambda u, d, i: _weapon_kinds(u) >= 3)
_add("wpn_all", "收藏家", "战力", "收集全部 8 种武器",
     lambda u, d, i: _weapon_kinds(u) >= len(WEAPONS))
_add("boss_kill", "屠龙勇士", "战力", "参与击杀世界 BOSS 1 次",
     lambda u, d, i: _cnt(u, "BOSS击杀") >= 1)
_add("boss_top", "BOSS杀手", "战力", "BOSS 伤害榜第一 1 次",
     lambda u, d, i: _cnt(u, "BOSS第一") >= 1)
_add("power_300", "力拔山河", "战力", "战力达到 300",
     lambda u, d, i: weapon_power(u) >= 300)

# ---------------- 副本 9 ----------------
def _dungeon_max_layer(u):
    return int((u.get("副本") or {}).get("最高层", 0) or 0)

def _dungeon_runs(u):
    """累计通关副本层数（每次 BOSS 结算 bump 一次）"""
    return _cnt(u, "副本通关次数")

_add("dungeon_3", "初试身手", "副本", "副本最高通关第 3 层",
     lambda u, d, i: _dungeon_max_layer(u) >= 3)
_add("dungeon_5", "初露锋芒", "副本", "副本最高通关第 5 层",
     lambda u, d, i: _dungeon_max_layer(u) >= 5)
_add("dungeon_10", "渐入佳境", "副本", "副本最高通关第 10 层",
     lambda u, d, i: _dungeon_max_layer(u) >= 10)
_add("dungeon_20", "登堂入室", "副本", "副本最高通关第 20 层",
     lambda u, d, i: _dungeon_max_layer(u) >= 20)
_add("dungeon_50", "副本老手", "副本", "副本最高通关第 50 层",
     lambda u, d, i: _dungeon_max_layer(u) >= 50)
_add("dungeon_100", "无尽征服者", "副本", "副本最高通关第 100 层",
     lambda u, d, i: _dungeon_max_layer(u) >= 100)
_add("dungeon_clear_10", "小有所成", "副本", "累计通关副本 BOSS 10 次",
     lambda u, d, i: _dungeon_runs(u) >= 10)
_add("dungeon_clear_50", "职业玩家", "副本", "累计通关副本 BOSS 50 次",
     lambda u, d, i: _dungeon_runs(u) >= 50)
_add("dungeon_element", "元素大师", "副本", "通关时五行克制生效",
     lambda u, d, i: _cnt(u, "副本克制通关") >= 1)

# ---------------- 群管 4 ----------------
_add("quiet_10", "执法者", "群管", "禁言他人 10 次",
     lambda u, d, i: _cnt(u, "禁言次数") >= 10)
_add("kick_3", "铁面无私", "群管", "踢出他人 3 次",
     lambda u, d, i: _cnt(u, "踢人次数") >= 3)
_add("vote_5", "一呼百应", "群管", "发起投票 5 次",
     lambda u, d, i: _cnt(u, "发起投票") >= 5)
_add("white_1", "群之柱石", "群管", "进入白名单或成为主人",
     lambda u, d, i: (str(i["user_key"]) in i["cfg"].get("白名单", [])
                      or is_master(i["cfg"], str(i["user_key"]))))

# ---------------- 彩蛋 5 ----------------
_add("night_50", "夜猫子", "彩蛋", "凌晨 0~5 点发言 50 条",
     lambda u, d, i: _cnt(u, "凌晨发言") >= 50)
_add("veteran_180", "老熟人", "彩蛋", "首次发言至今满 180 天",
     lambda u, d, i: _days_since(u.get("首次发言日期")) >= 180)
_add("legend_30", "传说", "彩蛋", "达成 30 个成就",
     lambda u, d, i: d >= 30)
_add("bottle_throw", "漂流者", "彩蛋", "扔漂流瓶 20 个",
     lambda u, d, i: _cnt(u, "扔瓶") >= 20)
_add("bottle_pick", "拾荒者", "彩蛋", "捞漂流瓶 20 个",
     lambda u, d, i: _cnt(u, "捞瓶") >= 20)
_add("jackpot_dice", "双六王", "彩蛋", "摇骰子双六通杀并清空奖池",
     lambda u, d, i: _cnt(u, "双六奖池") >= 1)
_add("jackpot_bj", "黑杰克", "彩蛋", "21点自然黑杰克并清空奖池",
     lambda u, d, i: _cnt(u, "黑杰克") >= 1)
_add("jackpot_rps", "拳王", "彩蛋", "猜拳 5 连胜并清空奖池",
     lambda u, d, i: _cnt(u, "猜拳五连") >= 1)


# ---------------- 钓鱼 5 ----------------
_add("fish_10", "初学垂钓", "钓鱼", "累计钓鱼 10 次",
     lambda u, d, i: _cnt(u, "钓鱼次数") >= 10)
_add("fish_100", "老钓客", "钓鱼", "累计钓鱼 100 次",
     lambda u, d, i: _cnt(u, "钓鱼次数") >= 100)
_add("fish_500", "钓神", "钓鱼", "累计钓鱼 500 次",
     lambda u, d, i: _cnt(u, "钓鱼次数") >= 500)
_add("fish_chest", "水里捞宝", "钓鱼", "钓鱼时捞到宝箱 10 次",
     lambda u, d, i: _cnt(u, "钓鱼宝箱") >= 10)
_add("fish_god", "太虚龙鱼", "钓鱼", "钓到太虚龙鱼 1 次",
     lambda u, d, i: _cnt(u, "太虚龙鱼") >= 1)

# ---------------- 种田 3 ----------------
_add("farm_10", "初次丰收", "种田", "累计收获作物 10 次",
     lambda u, d, i: _cnt(u, "作物收获") >= 10)
_add("farm_100", "种田大户", "种田", "累计收获作物 100 次",
     lambda u, d, i: _cnt(u, "作物收获") >= 100)
_add("farm_kinds", "五谷丰登", "种田", "收获过 10 种不同作物",
     lambda u, d, i: len(u.get("作物收获种类") or []) >= 10)


def _series_done(u, series):
    from plugins.collection import series_progress
    return series_progress(u, series)[2]


_add("collect_taoyuan", "桃园结义", "彩蛋", "集齐【桃园三英】全部3张收藏卡",
     lambda u, d, i: _series_done(u, "桃园三英"))
_add("collect_beauties", "倾国倾城", "彩蛋", "集齐【四大美人】全部4张收藏卡",
     lambda u, d, i: _series_done(u, "四大美人"))
_add("collect_honghuang", "洪荒之主", "彩蛋", "集齐【洪荒遗宝】全部10张收藏卡",
     lambda u, d, i: _series_done(u, "洪荒遗宝"))
_add("collect_beasts", "万兽之王", "彩蛋", "集齐【上古神兽】全部10张收藏卡",
     lambda u, d, i: _series_done(u, "上古神兽"))
_add("collect_zodiac", "生肖守护", "彩蛋", "集齐【十二生肖】全部12张收藏卡",
     lambda u, d, i: _series_done(u, "十二生肖"))
_add("collect_constellation", "星宫之主", "彩蛋", "集齐【十二星座】全部12张收藏卡",
     lambda u, d, i: _series_done(u, "十二星座"))
_add("collect_swords", "剑魄琴心", "彩蛋", "集齐【十大名剑】全部10张收藏卡",
     lambda u, d, i: _series_done(u, "十大名剑"))
_add("collect_sins", "罪业缠身", "彩蛋", "集齐【七宗罪】全部7张收藏卡",
     lambda u, d, i: _series_done(u, "七宗罪"))
_add("collect_virtues", "德行之光", "彩蛋", "集齐【七美德】全部7张收藏卡",
     lambda u, d, i: _series_done(u, "七美德"))
_add("collect_holy", "圣德昭昭", "彩蛋", "集齐【七圣德】全部7张收藏卡",
     lambda u, d, i: _series_done(u, "七圣德"))
_add("collect_graces", "天赐恩典", "彩蛋", "集齐【七恩辞】全部7张收藏卡",
     lambda u, d, i: _series_done(u, "七恩辞"))

ACH_BY_ID = {a["id"]: a for a in ACHIEVEMENTS}


def _ach_name(aid):
    a = ACH_BY_ID.get(aid)
    return a["名称"] if a else ""


def titled_name(group_key, user_key, name=""):
    """给展示名加上佩戴的成就称号：「【欧皇】某某」

    官方机器人没有设置群头衔的接口，称号只在机器人自己的输出里生效。
    """
    user = (user_data.get(str(group_key)) or {}).get(str(user_key)) or {}
    title = _ach_name(user.get("佩戴成就"))
    shown = name or user.get("昵称") or str(user_key)
    return f"【{title}】{shown}" if title else shown


# ---------------- 判定与结算 ----------------
def check_new(group_key, user_key):
    """结算：把新达成的成就写进存档，返回新达成列表（不发奖）"""
    group_key, user_key = str(group_key), str(user_key)
    if group_key not in user_data or user_key not in user_data[group_key]:
        return []
    user = user_data[group_key][user_key]
    got = user.get("成就已达成")
    if not isinstance(got, dict):
        got = {}
        user["成就已达成"] = got
    info = {"group_key": group_key, "user_key": user_key,
            "cfg": group_config.get(group_key, {})}
    new = []
    for a in ACHIEVEMENTS:
        if a["id"] in got:
            continue
        try:
            ok = bool(a["条件"](user, len(got), info))
        except Exception:
            ok = False
        if ok:
            got[a["id"]] = today_str()
            new.append(a)
    if new:
        save_data(user_data)
    return new


def _pending(user):
    got = user.get("成就已达成") or {}
    claimed = set(user.get("成就已领取") or [])
    return [a for a in ACHIEVEMENTS if a["id"] in got and a["id"] not in claimed]


# ---------------- 成就面板 ----------------
@zc_command("查看成就", "成就", "我的成就", "成就系统", "成就面板")
async def achievement_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    new = check_new(group_key, user_key)   # 面板即结算
    got = user.get("成就已达成") or {}
    claimed = set(user.get("成就已领取") or [])
    pending = _pending(user)
    wearing = _ach_name(user.get("佩戴成就")) or "无"
    total = len(ACHIEVEMENTS)

    lines = [
        qq_t("成就系统"),
        f"♡ 昵称：{ctx.nickname}",
        f"🏆 已达成：{len(got)}/{total}",
        f"🎁 待领取：{len(pending)}个",
        f"👑 佩戴：{wearing}",
        "",
    ]
    for cat in ACH_CATEGORIES:
        lines.append(f"—— {cat} ——")
        for a in ACHIEVEMENTS:
            if a["分类"] != cat:
                continue
            if a["id"] in claimed:
                mark = "✅"
            elif a["id"] in got:
                mark = "🎁"
            else:
                mark = "🔒"
            lines.append(f"{mark} {a['名称']}·{a['说明']}")
        lines.append("")
    if new:
        lines.append("🎉 新达成：" + "、".join(a["名称"] for a in new))
    lines.append(qq_f())
    lines.append("💡 领取成就奖励 / 佩戴成就 名（空格可省）")
    lines.append("💡 每达成1个领1颗钻石")
    return [{"type": "text", "data": {"text": "\n".join(lines)}}]


# ---------------- 领取奖励 ----------------
@zc_command("领取成就奖励", "领取成就", "成就奖励")
async def claim_achievements(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    new = check_new(group_key, user_key)

    pending = _pending(user)
    if not pending:
        tip = ("🎉 本次新达成：" + "、".join(a["名称"] for a in new) + "\n") if new else ""
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n{tip}目前没有可领取的成就奖励\n"
                    f"💡 发【查看成就】看看还差什么")}}]

    reward = len(pending) * ACH_REWARD_DIAMOND
    user["钻石"] = user.get("钻石", 0) + reward
    claimed = set(user.get("成就已领取") or []) | {a["id"] for a in pending}
    user["成就已领取"] = sorted(claimed)
    save_data(user_data)

    names = "、".join(a["名称"] for a in pending)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🎁 领取成功！\n{names}\n"
                f"钻石 +{reward}（当前 {user['钻石']}）")}}]


# ---------------- 佩戴 / 取消佩戴 ----------------
async def _apply_title(ctx, group_key, user_key, title_text):
    """先试群头衔（真 QQ 协议端可用），官方机器人没有这个接口就只在本机器人内生效"""
    try:
        ok, _ = await call_api(ctx.ws, "set_group_special_title", {
            "group_id": int(group_key),
            "user_id": int(user_key),
            "special_title": title_text,
            "duration": -1,
        })
    except Exception:
        ok = False
    if ok:
        return True, "群头衔已同步"
    return True, "机器人内称号已生效（官方机器人不能改群头衔/群名片）"


@zz_command(r"^(?:佩戴|戴上)\s*(?:成就|称号|头衔)?\s*(.+)$")
async def equip_achievement(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    name = ctx.match.group(1).strip()
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    target = None
    for a in ACHIEVEMENTS:
        if a["名称"] == name or a["id"] == name:
            target = a
            break
    if not target:
        # 允许只写前缀，唯一命中才算
        cands = [a for a in ACHIEVEMENTS if a["名称"].startswith(name)]
        if len(cands) == 1:
            target = cands[0]
    if not target:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有找到成就【{name}】\n💡 发【查看成就】看看都有哪些"}}]

    check_new(group_key, user_key)
    if target["id"] not in (user.get("成就已达成") or {}):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你还没有达成【{target['名称']}】\n条件：{target['说明']}"}}]

    ok, where = await _apply_title(ctx, group_key, user_key, target["名称"])
    if not ok:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n佩戴失败：机器人需要是管理员或群主\n"
                    "（若你本人是群主/其他管理员，需要机器人自己是群主才能改）")}}]

    user["佩戴成就"] = target["id"]
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n👑 已佩戴成就【{target['名称']}】\n{where}\n"
                f"称号会显示在排行榜、天梯这类列表里：\n"
                f"  {titled_name(group_key, user_key)}\n"
                f"💡 发【取消佩戴】卸下")}}]


@zc_command("取消佩戴", "卸下成就", "取消成就", "卸下称号")
async def unequip_achievement(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    old = _ach_name(user.get("佩戴成就"))
    if not old:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你现在没有佩戴成就"}}]

    user["佩戴成就"] = ""
    save_data(user_data)

    # 真 QQ 协议端会真的清掉群头衔；官方机器人这里失败也无所谓
    try:
        await call_api(ctx.ws, "set_group_special_title", {
            "group_id": int(group_key),
            "user_id": int(user_key),
            "special_title": "",
            "duration": -1,
        })
    except Exception:
        pass
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n已取消佩戴【{old}】\n排行榜里会恢复成普通昵称")}}]


# ---------------- 播报钩子 ----------------
async def achievement_hook(data, websocket):
    """每条群消息处理完后调用一次：新达成成就就插播一条提示"""
    try:
        group_id = data.get("group_id")
        user_id = data.get("user_id")
        if group_id is None or user_id is None:
            return
        group_key, user_key = str(group_id), str(user_id)
        users = user_data.get(group_key)
        if not users or user_key not in users:
            return
        new = check_new(group_key, user_key)
        if not new:
            return
        user = users[user_key]
        names = "、".join(a["名称"] for a in new)
        desc = "；".join(a.get("说明") or "" for a in new if a.get("说明"))
        cert = {"type": "image", "data": {"cert_card": {
            "昵称": user.get("昵称") or user_key,
            "成就": [a["名称"] for a in new],
            "说明": desc or "达成后自动记录，可在【成就】里查看",
            "日期": date.today().isoformat(),
            "奖励": f"{len(new)} 颗钻石（发【领取成就奖励】领取）",
        }}}
        await send_with_delay(websocket, {
            "action": "send_group_msg",
            "params": {"group_id": int(group_key), "message": [cert]},
        })
    except Exception as e:
        logger.warning(f"[成就] 播报失败：{type(e).__name__}: {e}")
