# -*- coding: utf-8 -*-
"""灵田系统：离线种植作物，收获后可以吃（换灵气）或卖（换金币/灵石）。

设计原则：
- 纯离线产出，靠时间戳计算成熟，不需要后台任务，重启不丢；
- 种子与作物统一放在「作物背包」，不占主背包；
- 卖钱按「每小时收益」做阶梯，越高级的种子资金门槛越高；
- 作物只产灵气/货币，不直接加战斗属性。
"""
import math
import random
import time

from bot import (bump_ach, bump_newbie_task, bump_week, get_at_qq, group_config,
                 init_user, save_data, save_group, today_str, user_data,
                 zc_command, zz_command)
from qq_emoji import e as qq_e, footer as qq_f, title as qq_t

from plugins.farm_data import *  # noqa: F401,F403  数据表已拆分到 farm_data

# ============ 数据 ============
def _farm(user):
    farm = user.get("灵田")
    if not isinstance(farm, dict):
        farm = {}
        user["灵田"] = farm
    plots = farm.get("地块")
    if not isinstance(plots, list):
        plots = []
        farm["地块"] = plots
    while len(plots) < PLOT_BASE:
        plots.append(None)
    return farm


def _bag(user):
    """作物背包：{"种子": {名: 数}, "作物": {名: 数}}"""
    bag = user.get("作物背包")
    if not isinstance(bag, dict):
        bag = {}
        user["作物背包"] = bag
    for key in ("种子", "作物", "肥料"):
        if not isinstance(bag.get(key), dict):
            bag[key] = {}
    # 兼容旧版「灵草种子」
    old = user.pop("灵草种子", None)
    if isinstance(old, dict):
        for name, cnt in old.items():
            if name in CROPS and int(cnt or 0) > 0:
                bag["种子"][name] = int(bag["种子"].get(name, 0) or 0) + int(cnt)
    return bag


def _fmt_left(seconds):
    seconds = max(0, int(seconds))
    h, m = seconds // 3600, (seconds % 3600) // 60
    if h:
        return f"{h}小时{m}分"
    return f"{m}分钟"


def _fmt_hours(seconds):
    h = seconds / 3600
    return f"{h:.0f}" if h == int(h) else f"{h:.1f}"


def _add(user, key, n):
    user[key] = int(user.get(key, 0) or 0) + int(n)


def add_crop(user, name, n, seed=False):
    """给玩家加作物或种子（供市场买卖/过期退回调用）。

    Args:
        user: 玩家数据。
        name: 作物名。
        n: 数量。
        seed: True 时放进种子槽（种子也能上市场）。
    """
    bag = _bag(user)
    slot = "种子" if seed else "作物"
    bag[slot][name] = int(bag[slot].get(name, 0) or 0) + int(n)


def _price_mult(name):
    """系统回收价每日浮动：同一作物同一天固定，范围 1±PRICE_SWING"""
    rnd = random.Random(f"price-{today_str()}-{name}")
    return round(1 + rnd.uniform(-PRICE_SWING, PRICE_SWING), 2)


def _recover_kind(name):
    """每种作物每天固定一种回收方式：金币 或 灵石"""
    rnd = random.Random(f"recover-{today_str()}-{name}")
    return rnd.choice(["金币", "灵石"])


def _unit_price(name):
    """今日回收单价：基础区间取中值 × 今日浮动，当天固定一个价

    返回 (回收方式, 灵石名或空串, 单价)
    """
    cfg = CROPS[name]
    mult = _price_mult(name)
    kind = _recover_kind(name)
    if kind == "金币":
        lo, hi = cfg["gold"]
        return kind, "", max(1, int(round((lo + hi) / 2 * mult)))
    stone, (lo, hi) = cfg["stone"]
    return kind, stone, max(1, int(round((lo + hi) / 2 * mult)))


def _eat_boost_chance(name):
    """彩蛋：作物越贵，吃出永久属性提升的概率越高（最高 20%）"""
    top = max(c["price"] for n, c in CROPS.items() if n not in FRUITS)
    price = CROPS[name]["price"]
    return min(EAT_BOOST_MAX_RATE, EAT_BOOST_MAX_RATE * (price / top) ** 0.5)


EAT_ATTR_LABEL = {"生命": "血量", "攻击": "攻击", "防御": "防御",
                  "速度": "速度", "穿透": "穿透伤害", "暴伤": "暴伤"}


def _eat_secret_boost(user, name, num):
    """吃作物小概率永久提升一项属性，单次 1%~5%，累计不封顶

    返回本次提升列表 [(属性, 提升比例)]，供结果提示展示
    """
    boost = user.get("食补")
    if not isinstance(boost, dict):
        boost = {}
        user["食补"] = boost
    fields = ("生命", "攻击", "防御", "速度", "穿透", "暴伤")
    try:
        # 只提升当前大于 0 的属性，避免出现 +5% 但实际仍是 0 的情况
        from plugins.weapon import equip_stats
        stats = equip_stats(user)
        usable = [f for f in fields if int(stats.get(f, 0) or 0) > 0]
        if usable:
            fields = usable
    except Exception:
        pass
    chance = _eat_boost_chance(name)
    gains = []
    for _ in range(num):
        if random.random() < chance:
            field = random.choice(fields)
            cur = float(boost.get(field, 0) or 0)
            step = random.uniform(EAT_BOOST_MIN, EAT_BOOST_MAX)
            boost[field] = round(cur + step, 2)
            gains.append((field, step))
    return gains


def _pct(mult):
    return f"{round((mult - 1) * 100):+d}%"


# 各类话术
HARVEST_WORDS = (
    "🌾 第 {i} 块地：{name} 长势喜人，你摘下 ×{n}，小心放进作物背包",
    "🌾 第 {i} 块地：{name} 散发清香，收进背篓 ×{n}",
    "🌾 第 {i} 块地：你麻利地采下 {name} ×{n}，这一趟没白等",
    "🌾 第 {i} 块地：{name} 熟得正好，你收下 ×{n}，顺手擦了把汗",
    "🌾 第 {i} 块地：这一茬 {name} 长得争气，入袋 ×{n}",
    "🌾 第 {i} 块地：{name} 沉甸甸的，你抱着 ×{n} 笑得像个丰收的老农",
    "🌾 第 {i} 块地：你蹲下身子，把 {name} ×{n} 一颗颗收好",
    "🌾 第 {i} 块地：{name} 的香气飘了半块田，收获 ×{n}",
    "🌾 第 {i} 块地：今天的 {name} 很给面子，收了 ×{n}",
)
WITHER_WORDS = (
    "🥀 第 {i} 块地的 {name} 早已枯成残灰，风一吹就散了，什么也没留下",
    "🥀 第 {i} 块地的 {name} 错过了采收时辰，只剩一把枯枝",
    "🥀 第 {i} 块地的 {name} 已经枯死，你只能摇头叹气",
)
STEAL_EMPTY_WORDS = (
    "🥷 你摸进对方的灵田，转了一圈——没有成熟的作物，白跑一趟",
    "🥷 你蹑手蹑脚地翻进去，结果田里光秃秃的，只能空手而归",
    "🥷 对方把灵田看得很紧，成熟作物一株也没有，撤吧",
)
STEAL_FULL_WORDS = (
    "🥷 对方今天的灵田已经被偷过两次了，再偷就要结仇了",
    "🥷 你来晚一步，对方的田今天已经被光顾过两回",
    "🥷 对方灵田的今日「被偷额度」已经满了，换个人试试",
)
# 携带位灵宠守田：稀有度基础值 + 等级最多 9%，总上限 20%
GUARD_RARITY_RATE = {"C": 0.02, "B": 0.035, "A": 0.05,
                     "S": 0.07, "SS": 0.09, "SSS": 0.11}
GUARD_RATE_CAP = 0.20
STEAL_GUARD_WORDS = (
    "🐾 {pet} 突然从田埂后窜出来，你吓得连滚带爬地逃走了",
    "🐾 你刚伸手，{pet} 就竖起了毛盯着你，偷菜计划当场破产",
    "🐾 {pet} 稳稳守在田边，你连一根菜叶都没碰到就被赶了出去",
    "🐾 {pet} 低吼一声扑了过来，你丢下麻袋就跑",
)
STEAL_FAIL_WORDS = (
    "🥷 你脚下一滑踩断了树枝，惊动了田里的灵宠",
    "🥷 刚摸到菜叶，远处传来一声低吼，你只好收手",
    "🥷 田边的禁制突然亮起，把你弹了个屁股蹲",
)


def _guard_rate(pet):
    """携带位灵宠的守田成功率：稀有度 + 等级，最多 20%"""
    if not isinstance(pet, dict):
        return 0.0
    rate = GUARD_RARITY_RATE.get(str(pet.get("稀有度") or "C"), 0.02)
    lv = max(1, min(100, int(pet.get("等级", 1) or 1)))
    return min(GUARD_RATE_CAP, rate + lv / 100 * 0.09)


def _yield_amount(plot, steal=False):
    """计算一次收获/偷取的作物数量（偷取不吃虫害）"""
    amount = 1
    if plot.get("事件") == "灵雨":
        amount += 1
    elif not steal and plot.get("事件") == "虫害" and random.random() < 0.5:
        amount = 0
    if amount > 0 and random.random() < BONUS_YIELD_RATE:
        amount += random.choice([1, 2])
    if amount > 0:
        fert = plot.get("肥料")
        if fert == "丰产肥":
            amount += 1
        elif fert == "沃土肥":
            amount += 2
    return amount


def _tree_fruit(plot, now=None):
    """结算果树累积的果子（离线也算）：最多 8 颗，满了就不再结果

    返回 (当前果数, 下一颗的结果时间)
    """
    now = time.time() if now is None else now
    if not isinstance(plot.get("果数"), int):
        plot["果数"] = 0
        plot["下次结果"] = float(plot.get("成熟", 0) or now)
    interval = float(plot.get("结果", 0) or 0)
    nxt = float(plot.get("下次结果", 0) or 0)
    if interval > 0:
        while plot["果数"] < TREE_FRUIT_CAP and now >= nxt:
            plot["果数"] += 1
            if plot["果数"] >= TREE_FRUIT_CAP:
                break
            nxt += interval
    # 果实满了：停止生长；否则记录下一颗的时间
    plot["下次结果"] = nxt if plot["果数"] < TREE_FRUIT_CAP else now
    return plot["果数"], float(plot["下次结果"])


def _amount(group):
    """解析数量：数字或「全部」，返回 (数量, 是否全部)"""
    if not group:
        return 1, False
    if group == "全部":
        return 0, True
    return max(1, int(group)), False


# ============ 今日作物商店 ============
def _crop_shop(group_key):
    """4 个种子槽，全群共享库存；每天 0 点换一批，种子价格 ±20% 浮动"""
    today = today_str()
    cfg = group_config.setdefault(str(group_key), {})
    store = cfg.get("作物商店")
    if not isinstance(store, dict) or store.get("日期") != today:
        rnd = random.Random(f"cropshop-{group_key}-{today}")
        names = [n for n in CROPS if n not in FRUITS] + list(TREES)
        rnd.shuffle(names)
        goods = []
        for name in names[:4]:
            base = (TREES.get(name) or CROPS[name])["price"]
            price = max(1, int(round(base * rnd.uniform(0.8, 1.2))))
            total = rnd.randint(3, 20)
            goods.append({"名称": name, "价格": price, "原价": base,
                          "总量": total, "库存": total})
        store = {"日期": today, "商品": goods}
        cfg["作物商店"] = store
        save_group(group_config)
    return store


# ============ 百草灵田 · 作物商店 ============
@zc_command("百草灵田", "作物商店", "种子商店")
async def farm_shop(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    store = _crop_shop(group_key)

    lines = [qq_t("百草灵田"),
             "",
             f"💰 你的金币：{int(user.get('金币', 0) or 0):,}",
             "",
             "🌰 今日种子（全群共享，0 点刷新）"]
    for i, it in enumerate(store["商品"], 1):
        name = it["名称"]
        if name in TREES:
            grow = f"{_fmt_hours(TREES[name]['grow'])}小时成树"
        else:
            grow = f"{_fmt_hours(CROPS[name]['grow'])}小时"
        lines.append(f"{i}. {name}　{it['价格']}金币　{grow}")
        lines.append(f"   全群剩 {it['库存']}/{it['总量']}")
    lines.append("")
    lines.append("🧪 常驻肥料（一块地只能施一种）")
    for name, cfg in FERTILIZERS.items():
        lines.append(f"=>{name}　{cfg['price']}金币")
        lines.append(f"   {cfg['desc']}")
    lines.append("")
    lines.append(qq_f())
    lines.append("💡 灵田 / 农场 / 作物背包：我的灵田与背包")
    lines.append("💡 作物行情：查看今日售价并交售")
    lines.append("💡 买种子 <序号> <数量>（包括树苗）")
    lines.append("💡 买肥料 <名称> <数量>")
    lines.append("💡 厨房：作物可作为食材制作其他物品")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}}]


# ============ 灵田 + 作物背包 ============
@zc_command("灵田", "我的灵田", "农场", "开心农场", "作物背包", "我的作物", "作物仓")
async def farm_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    farm = _farm(user)
    plots = farm["地块"]
    bag = _bag(user)
    now = time.time()

    lines = [qq_t("百草灵田"),
             f"🌱 {ctx.nickname} 的灵田",
             ""]

    # ---- 上：作物背包（只显示 物品 × 数量）----
    lines.append("♪ " + qq_e("四叶草") + "作物背包")
    lines.append("🌰 种子")
    seeds = {k: int(v) for k, v in bag["种子"].items() if int(v or 0) > 0}
    lines.extend([f"  {k} ×{v}" for k, v in seeds.items()] or ["  空"])
    lines.append("🌾 作物")
    crops = {k: int(v) for k, v in bag["作物"].items() if int(v or 0) > 0}
    lines.extend([f"  {k} ×{v}" for k, v in crops.items()] or ["  空"])
    lines.append("🧪 肥料")
    ferts = {k: int(v) for k, v in bag["肥料"].items() if int(v or 0) > 0}
    lines.extend([f"  {k} ×{v}" for k, v in ferts.items()] or ["  空"])
    lines.append("")

    # ---- 下：我的灵田（状态 / 成熟时间 / 肥料）----
    lines.append(f"🌱 我的灵田（{len(plots)}/{PLOT_MAX}）")
    cards = []
    for idx, plot in enumerate(plots, start=1):
        if not isinstance(plot, dict):
            lines.append(f"{idx}. 🟫 空地")
            cards.append({"名称": "空地", "状态": "empty", "文案": "", "进度": 0})
            continue
        name = plot.get("作物", "?")
        if plot.get("类型") == "树":
            grown = float(plot.get("成树", 0) or 0)
            if now < grown:
                lines.append(f"{idx}. 🌱 {name}苗　生长中　还需 {_fmt_left(grown - now)}")
                ratio = 1 - (grown - now) / max(1.0, float(TREES[name]["grow"]))
                cards.append({"名称": f"{name}苗", "状态": "grow",
                              "文案": f"还需 {_fmt_left(grown - now)}", "进度": ratio})
            else:
                fruits, nxt = _tree_fruit(plot, now)
                if fruits >= TREE_FRUIT_CAP:
                    lines.append(f"{idx}. 🌳 {name}　果实已满 {fruits}/{TREE_FRUIT_CAP}　可采收")
                elif fruits > 0:
                    lines.append(f"{idx}. 🌳 {name}　已结果 {fruits}/{TREE_FRUIT_CAP}"
                                 f"　下一颗还需 {_fmt_left(nxt - now)}")
                else:
                    lines.append(f"{idx}. 🌳 {name}　结果中　还需 {_fmt_left(nxt - now)}")
                cards.append({"名称": name, "状态": "tree",
                              "文案": f"已结果 {fruits}/{TREE_FRUIT_CAP}",
                              "进度": fruits / TREE_FRUIT_CAP})
            continue
        left = float(plot.get("成熟", 0) or 0) - now
        wither = float(plot.get("枯萎", 0) or 0)
        if wither and now > wither:
            lines.append(f"{idx}. 🥀 {name}　已枯萎")
            cards.append({"名称": name, "状态": "withered", "文案": "已枯萎", "进度": 1})
            continue
        if left <= 0:
            state = "已成熟"
            extra = f"　{_fmt_left(wither - now)}后枯萎" if wither else ""
            icon = "🌾"
            cards.append({"名称": name, "状态": "ripe", "文案": "已成熟", "进度": 1})
        else:
            state = "生长中"
            extra = f"　还需 {_fmt_left(left)}"
            icon = "🌿"
            grow = float(CROPS.get(name, {}).get("grow", 0) or 1)
            cards.append({"名称": name, "状态": "grow", "文案": f"还需 {_fmt_left(left)}",
                          "进度": max(0.0, min(1.0, 1 - left / grow))})
        fert = plot.get("肥料")
        if fert:
            extra += f"　{fert}"
        lines.append(f"{idx}. {icon} {name}　{state}{extra}")

    lines.append(qq_f())
    lines.append("💡 播种 <序号> <名称>｜收获 <序号>｜施肥 <肥料> <序号>｜开垦｜拔除 <序号>")
    lines.append("💡 吃 <作物> <数量>：食用背包里的作物可获得灵气")
    lines.append("💡 作物行情：查看售价并交售｜偷菜 @某人｜百草灵田：作物商店")

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}},
            {"type": "image", "data": {"farm_card": {
                "昵称": ctx.nickname, "地块数": len(plots), "上限": PLOT_MAX,
                "地块": cards,
                "背包": {"种子": seeds, "作物": crops, "肥料": ferts},
            }}}]


# ============ 作物行情 ============
@zc_command("作物行情", "今日作物行情", "作物价格")
async def farm_price(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    lines = [qq_t("作物行情"), f"📅 {today_str()}　", ""]
    rows = []
    for name in CROPS:
        mult = _price_mult(name)
        kind, stone, unit = _unit_price(name)
        if kind == "金币":
            lines.append(f"· {name}　金币回收 {unit}/份（{_pct(mult)}）")
        else:
            lines.append(f"· {name}　{stone}回收 {unit}/份（{_pct(mult)}）")
        rows.append({"名": name,
                     "时": (f"{_fmt_hours(CROPS[name]['grow'])}h"
                            if CROPS[name]["grow"] else "—"),
                     "方式": kind if kind == "金币" else stone,
                     "价": str(unit), "浮动": _pct(mult)})
    lines.append("")
    lines.append(f"🌾 你的作物：{'、'.join(f'{k}×{int(v)}' for k, v in _bag(user)['作物'].items() if int(v or 0) > 0) or '无'}")
    lines.append(qq_f())
    lines.append("💡 交售 <作物> <数量>：直接卖给系统（按今日回收方式）")
    lines.append("💡 出售 <作物> <数量> <总价>：挂市场卖给玩家（铜币）")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}},
            {"type": "image", "data": {"price_card": {
                "日期": today_str(), "行": rows,
            }}}]


# ============ 买种子（按今日商店序号） ============
@zz_command(r"^买种子\s*(\d+)(?:\s*(\d+))?$")
async def farm_buy_seed(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    idx = int(ctx.match.group(1))
    num = max(1, int(ctx.match.group(2) or 1))

    store = _crop_shop(group_key)
    goods = store["商品"]
    if idx < 1 or idx > len(goods):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n没有第 {idx} 号种子\n💡 发【百草灵田】查看今日种子")}}]

    it = goods[idx - 1]
    name = it["名称"]
    if int(it["库存"]) < num:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n{name} 全群只剩 {int(it['库存'])} 份了")}}]

    cost = int(it["价格"]) * num
    have = int(user.get("金币", 0) or 0)
    if have < cost:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n金币不够：需要 {cost}，你只有 {have}")}}]

    user["金币"] = have - cost
    it["库存"] = int(it["库存"]) - num
    bag = _bag(user)
    bag["种子"][name] = int(bag["种子"].get(name, 0) or 0) + num
    save_group(group_config)
    save_data(user_data)
    label = "树苗" if name in TREES else "种子"
    icon = "🌳" if name in TREES else "🌰"
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n{icon} 买到 {name} {label} ×{num}，花费 {cost} 金币\n"
                f"💡 发【播种 <序号> {name}】种下")}}]


# ============ 买肥料 ============
@zz_command(r"^买肥料\s*(\S+)(?:\s*(\d+))?$")
async def farm_buy_fertilizer(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    name = ctx.match.group(1)
    num = max(1, int(ctx.match.group(2) or 1))

    if name not in FERTILIZERS:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n没有这种肥料\n可买：" + "、".join(FERTILIZERS) + "\n💡 发【种子商店】查看")}}]

    cost = FERTILIZERS[name]["price"] * num
    have = int(user.get("金币", 0) or 0)
    if have < cost:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n金币不够：需要 {cost}，你只有 {have}")}}]

    user["金币"] = have - cost
    bag = _bag(user)
    bag["肥料"][name] = int(bag["肥料"].get(name, 0) or 0) + num
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🧪 买到 {name} ×{num}，花费 {cost} 金币\n"
                f"💡 发【施肥 {name} <序号>】使用")}}]


# ============ 施肥 ============
@zz_command(r"^施肥\s*(\S+)(?:\s*(\d+))?$")
async def farm_fertilize(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    farm = _farm(user)
    plots = farm["地块"]
    bag = _bag(user)

    name = ctx.match.group(1)
    idx_raw = ctx.match.group(2)
    if name not in FERTILIZERS:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n没有这种肥料\n可用：" + "、".join(FERTILIZERS) + "\n💡 发【种子商店】购买")}}]
    if int(bag["肥料"].get(name, 0) or 0) <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n你没有 {name}\n💡 发【买肥料 {name}】购买")}}]

    if idx_raw:
        idx = int(idx_raw) - 1
        if idx < 0 or idx >= len(plots) or not isinstance(plots[idx], dict):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": f"\n第 {idx_raw} 块地没有作物"}}]
    else:
        # 不指定序号：优先挑「还在生长、未施肥」的地块
        _now = time.time()
        idx = next((i for i, p in enumerate(plots)
                    if isinstance(p, dict) and not p.get("肥料")
                    and p.get("类型") != "树"
                    and float(p.get("成熟", 0) or 0) > _now), -1)
        if idx < 0:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        "\n没有可施肥的地块\n"
                        "💡 肥料只能在生长阶段使用，一块地只能施一种肥，"
                        "发【施肥 <肥料> <序号>】指定")}}]

    plot = plots[idx]
    if plot.get("类型") == "树":
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "🍃 这棵树不喜欢这个肥料，撒下去全被根须拱了出来\n"
                    "💡 不想要的话可以【拔除 <序号>】")}}]
    if plot.get("肥料"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n第 {idx + 1} 块地已经施过 {plot['肥料']} 了\n"
                    "一块地只能施一种肥料")}}]

    now = time.time()
    cfg = CROPS.get(plot.get("作物"), {})
    if float(plot.get("成熟", 0) or 0) <= now:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n第 {idx + 1} 块地的作物已经成熟，不能再施肥了\n"
                    "💡 成熟的作物只能【收获】，或者等着被别人偷")}}]
    if name in ("速生肥", "腐熟肥"):
        ratio = 0.7 if name == "速生肥" else 0.85
        left = float(plot["成熟"]) - now
        plot["成熟"] = now + left * ratio
        plot["枯萎"] = float(plot["成熟"]) + cfg.get("grow", 0) * WITHER_MULT
        detail = (f"剩余生长缩短 {int(round((1 - ratio) * 100))}%，"
                  f"还需 {_fmt_left(plot['成熟'] - now)}")
    elif name == "沃土肥":
        detail = "收获时额外 +2 作物"
    else:
        detail = "收获时额外 +1 作物"

    plot["肥料"] = name
    bag["肥料"][name] = int(bag["肥料"][name]) - 1
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🧪 第 {idx + 1} 块地施用 {name}：{detail}")}}]


# ============ 播种 ============
@zz_command(r"^播种(?:\s+(\d+))?\s*(\S+)$")
async def farm_plant(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    farm = _farm(user)
    plots = farm["地块"]
    bag = _bag(user)

    idx_raw = ctx.match.group(1)
    name = ctx.match.group(2)

    if name in FRUITS:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n{name} 是果子，不能播种\n💡 需要种树苗，长成后采收")}}]
    if name not in CROPS and name not in TREES:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n没有这种作物/树苗\n可种：" + "、".join([n for n in CROPS if n not in FRUITS] + list(TREES))
                    + "\n💡 发【种子商店】查看")}}]
    if int(bag["种子"].get(name, 0) or 0) <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n你没有 {name}" + (" 树苗" if name in TREES else " 种子")
                    + "\n💡 发【百草灵田】看今日商店购买")}}]

    if idx_raw:
        idx = int(idx_raw) - 1
        if idx < 0 or idx >= len(plots):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": f"\n没有第 {idx_raw} 块地"}}]
        if isinstance(plots[idx], dict):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": f"\n第 {idx_raw} 块地已经种着东西了"}}]
    else:
        idx = next((i for i, p in enumerate(plots) if not isinstance(p, dict)), -1)
        if idx < 0:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        "\n没有空地了\n💡 发【开垦】扩充，或先【收获】成熟作物")}}]

    now = time.time()
    bag["种子"][name] = int(bag["种子"][name]) - 1
    bump_newbie_task(user, "种植")

    if name in TREES:
        tcfg = TREES[name]
        grown = now + tcfg["grow"]
        plots[idx] = {"类型": "树", "作物": name, "种下": now, "成树": grown,
                      "结果": tcfg["result"], "果数": 0,
                      "下次结果": grown + tcfg["result"],
                      "事件": None, "肥料": None}
        save_data(user_data)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n🌱 第 {idx + 1} 块地种下 {name} 树苗\n"
                    f"⏳ {_fmt_hours(tcfg['grow'])} 小时长成大树，"
                    f"再过 {_fmt_hours(tcfg['result'])} 小时第一次结果\n"
                    f"🌳 之后每 {_fmt_hours(tcfg['result'])} 小时结 1 颗果，"
                    f"最多累积 {TREE_FRUIT_CAP} 颗")}}]

    cfg = CROPS[name]
    event = None
    # 携带灵宠：在田边守着，虫害概率降低（最多 −40%）
    try:
        from plugins.pet import pet_carry_bonus
        pest_rate = PEST_RATE * (1 - min(0.4, pet_carry_bonus(user) * 2))
    except Exception:
        pest_rate = PEST_RATE
    roll = random.random()
    if roll < RAIN_RATE:
        event = "灵雨"
    elif roll < RAIN_RATE + pest_rate:
        event = "虫害"

    plot = {"作物": name, "种下": now, "成熟": now + cfg["grow"],
            "枯萎": now + cfg["grow"] * (1 + WITHER_MULT), "事件": event}
    # 产量在种下时定死，偷菜按份扣，收获结算剩余
    plot["产量"] = _yield_amount(plot)
    plots[idx] = plot
    save_data(user_data)

    extra = ""
    if event == "灵雨":
        extra = "\n🌧️ 天降灵雨，收获时多 1 份"
    elif event == "虫害":
        extra = "\n🐛 遇到虫害，收获时有 50% 可能颗粒无收"
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🌱 第 {idx + 1} 块地种下 {name}\n"
                f"⏳ {_fmt_hours(cfg['grow'])} 小时后成熟" + extra)}}]


def random_seed(rnd=None):
    """随机一种可种植的种子（作物/树苗），供开宝箱、抽灵宠的附带奖励使用。"""
    rnd = rnd or random
    pool = [n for n in CROPS if n not in FRUITS] + list(TREES)
    return rnd.choice(pool)


def _bump_harvest(user, name):
    """记录收获次数与收获过的作物种类（成就用）。"""
    try:
        bump_ach(user, "作物收获")
        kinds = user.get("作物收获种类")
        if not isinstance(kinds, list):
            kinds = []
            user["作物收获种类"] = kinds
        if name and str(name) not in kinds:
            kinds.append(str(name))
    except Exception:
        pass


# ============ 收获 ============
def _harvest_one(user, idx, plot):
    name = plot.get("作物")
    now = time.time()
    bag = _bag(user)
    if plot.get("类型") == "树":
        tcfg = TREES[name]
        fruit = tcfg["fruit"]
        fruits, _ = _tree_fruit(plot, now)
        if fruits <= 0:
            return f"🌳 第 {idx + 1} 块地 {name} 还没结果"
        bag["作物"][fruit] = int(bag["作物"].get(fruit, 0) or 0) + fruits
        _bump_harvest(user, fruit)
        interval = float(plot.get("结果", tcfg["result"]))
        plot["果数"] = 0
        plot["下次结果"] = now + interval
        return (f"🌳 第 {idx + 1} 块地 {name} 采收 {fruit} ×{fruits}"
                f"（已放进作物背包），下一颗还需 {_fmt_left(interval)}")

    wither = float(plot.get("枯萎", 0) or 0)
    if wither and now > wither:
        return random.choice(WITHER_WORDS).format(i=idx + 1, name=name)

    total = int(plot.get("产量", 0) or 0) or _yield_amount(plot)
    stolen = int(plot.get("被偷", 0) or 0)
    amount = max(0, total - stolen)
    if amount <= 0:
        if total <= 0:
            return f"🐛 第 {idx + 1} 块地 {name} 被虫害毁了，颗粒无收"
        return f"🥷 第 {idx + 1} 块地 {name} 已经被偷光了"

    bag["作物"][name] = int(bag["作物"].get(name, 0) or 0) + amount
    _bump_harvest(user, name)
    text = random.choice(HARVEST_WORDS).format(i=idx + 1, name=name, n=amount)
    if random.random() < SEED_DROP_RATE:
        bag["种子"][name] = int(bag["种子"].get(name, 0) or 0) + 1
        text += "，掉落种子 ×1"
    return text + "（已放进作物背包）"


@zz_command(r"^收获(?:\s*(\d+))?$")
async def farm_harvest(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    farm = _farm(user)
    plots = farm["地块"]
    now = time.time()

    idx_raw = ctx.match.group(1)
    if idx_raw:
        idx = int(idx_raw) - 1
        if idx < 0 or idx >= len(plots) or not isinstance(plots[idx], dict):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": f"\n第 {idx_raw} 块地没有可收获的作物"}}]
        plot = plots[idx]
        if plot.get("类型") == "树":
            fruits, nxt = _tree_fruit(plot, now)
            if fruits <= 0:
                return [{"type": "at", "data": {"qq": user_key}},
                        {"type": "text", "data": {"text": (
                            f"\n{plot.get('作物')} 还没结果，还需 {_fmt_left(nxt - now)}")}}]
        elif float(plot.get("成熟", 0) or 0) > now:
            left = float(plot["成熟"]) - now
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n{plot.get('作物')} 还没成熟，还需 {_fmt_left(left)}")}}]
        lines = [_harvest_one(user, idx, plot)]
        if plot.get("类型") != "树":
            plots[idx] = None
    else:
        lines = []
        for i, plot in enumerate(plots):
            if not isinstance(plot, dict):
                continue
            if plot.get("类型") == "树":
                if _tree_fruit(plot, now)[0] <= 0:
                    continue
            elif float(plot.get("成熟", 0) or 0) > now:
                continue
            lines.append(_harvest_one(user, i, plot))
            if plot.get("类型") != "树":
                plots[i] = None
        if not lines:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n没有可收获的作物或果子，再等等吧"}}]

    if any("已放进作物背包" in ln for ln in lines):
        for _m in (bump_newbie_task(user, "种植"), bump_week(user, "收获")):
            if _m:
                lines.append(_m)
    # 携带灵宠帮忙守田/防虫：收获时算一次“灵宠出力”，60% 亲密 +1
    try:
        from plugins.pet import pet_bond_roll
        pet_bond_roll(user, "携带")
    except Exception:
        pass
    save_data(user_data)
    lines.append("")
    lines.append("💡 可【吃 <作物>】换灵气，或【卖作物 <作物>】换钱")

    bag = _bag(user)
    items = []
    for ln in lines[:10]:
        tag, color = "", None
        if "掉落种子" in ln:
            tag, color = "掉落种子 ×1", (198, 158, 74)
        elif "颗粒无收" in ln:
            tag, color = "颗粒无收", (198, 96, 72)
        elif "枯萎" in ln:
            tag, color = "已枯萎", (150, 116, 108)
        elif "偷光了" in ln:
            tag, color = "被偷光了", (150, 116, 108)
        if ln.startswith(("🌾", "🌿", "🌳", "🐛", "🥷", "🌱")):
            items.append({"文本": ln, "标签": tag, "色": color})
    total_crop = sum(int(v or 0) for v in bag["作物"].values())
    summary = f"作物库存 {total_crop} 份　种子 {sum(int(v or 0) for v in bag['种子'].values())} 颗"

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n" + "\n".join(lines)}},
            {"type": "image", "data": {"harvest_card": {
                "日期": today_str(), "块数": len(items), "条目": items, "合计": summary,
            }}}]


# ============ 食用（换灵气） ============
@zz_command(r"^(?:食用|吃)\s*(\S+)(?:\s*(\d+|全部))?$")
async def farm_eat(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    bag = _bag(user)
    name = ctx.match.group(1)
    num, all_in = _amount(ctx.match.group(2))

    if name not in CROPS:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n没有这种作物\n💡 发【作物背包】查看")}}]
    have = int(bag["作物"].get(name, 0) or 0)
    if have <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你没有 {name}"}}]
    if all_in:
        num = have
    if num > have:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n{name} 只有 {have} 个"}}]

    lo, hi = CROPS[name]["qi"]
    total = sum(random.randint(lo, hi) for _ in range(num))
    bag["作物"][name] = have - num
    _add(user, "灵气", total)
    gains = _eat_secret_boost(user, name, num)
    save_data(user_data)
    msg = (f"\n🌾 你吃了 {name} ×{num}\n"
           f"🌫️ 灵气 +{total}（当前 {int(user.get('灵气', 0))}）")
    if gains:
        merged = {}
        for field, step in gains:
            merged[field] = merged.get(field, 0.0) + step
        parts = "、".join(f"{EAT_ATTR_LABEL.get(f, f)} +{v * 100:.1f}%" for f, v in merged.items())
        msg += f"\n✨ 你只觉一股暖流游遍全身，{parts}（永久提升）"
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": msg}}]


# ============ 卖作物（换金币/灵石） ============
@zz_command(r"^(?:交售|卖作物)\s*(\S+)(?:\s*(\d+|全部))?(?:\s*(金币|灵石))?$")
async def farm_sell(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    bag = _bag(user)
    name = ctx.match.group(1)
    num, all_in = _amount(ctx.match.group(2))
    ask = ctx.match.group(3)

    if name not in CROPS:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n没有这种作物\n💡 发【作物背包】查看")}}]
    have = int(bag["作物"].get(name, 0) or 0)
    if have <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你没有 {name}"}}]
    if all_in:
        num = have
    if num > have:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n{name} 只有 {have} 个"}}]

    mult = _price_mult(name)
    kind, stone, unit = _unit_price(name)
    if ask and ask != kind:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n今日 {name} 只收 {kind}，不收 {ask}\n"
                    "💡 每种作物每天固定一种回收方式，发【作物行情】查看")}}]
    total = unit * num
    if kind == "灵石":
        _add(user, stone, total)
        got = f"{stone} +{total}（{_pct(mult)}）"
    else:
        _add(user, "金币", total)
        got = f"金币 +{total}（{_pct(mult)}）"

    bag["作物"][name] = have - num
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n💰 卖出 {name} ×{num}\n{got}")}},
            {"type": "image", "data": {"sale_card": {
                "日期": today_str(), "作物": name, "数量": num,
                "单价": f"{unit}" + (f" {stone}" if kind == "灵石" else " 金币"),
                "浮动": _pct(mult),
                "入账": got,
                "金币": int(user.get("金币", 0) or 0),
                "剩余": max(0, have - num),
            }}}]


# ============ 挂售作物（玩家市场） ============
@zz_command(r"^挂售作物\s*(\S+)\s+(\d+|全部)\s+(\d+)$")
async def farm_list_crop(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    bag = _bag(user)
    name = ctx.match.group(1)
    num, all_in = _amount(ctx.match.group(2))
    total_price = int(ctx.match.group(3))

    if name not in CROPS:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n没有这种作物\n💡 发【作物背包】查看"}}]
    have = int(bag["作物"].get(name, 0) or 0)
    if have <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你没有 {name}"}}]
    if all_in:
        num = have
    if num > have:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n{name} 只有 {have} 个"}}]
    if total_price <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n价格至少 1 铜币"}}]

    from plugins.shop import market_load, market_save
    market = market_load()
    used_ids = {int(m.get("id", 0)) for m in market if str(m.get("群")) == str(group_key)}
    new_id = 1
    while new_id in used_ids:
        new_id += 1
    bag["作物"][name] = have - num
    market.append({"id": new_id, "群": str(group_key), "类型": "作物",
                   "名称": name, "数量": num, "价格": total_price,
                   "卖家": str(user_key), "卖家昵称": ctx.nickname,
                   "时间": time.time()})
    try:
        market_save(market)
    except Exception:  # noqa: BLE001 写盘失败时把作物还回背包
        bag["作物"][name] = have
        raise
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 已挂到市场（编号 {new_id}）：{name} ×{num}\n"
                f"总价 {total_price} 铜币（成交扣卖家 5% 税）\n"
                f"💡 发【市场 作物】查看，发【撤回 {new_id}】下架")}}]


# ============ 挂售种子（玩家市场） ============
@zz_command(r"^挂售种子\s*(\S+)\s+(\d+|全部)\s+(\d+)$")
async def farm_list_seed(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    bag = _bag(user)
    name = ctx.match.group(1)
    num, all_in = _amount(ctx.match.group(2))
    total_price = int(ctx.match.group(3))

    if name not in CROPS:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n没有这种作物\n💡 发【作物背包】查看"}}]
    have = int(bag["种子"].get(name, 0) or 0)
    if have <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你没有 {name} 种子"}}]
    if all_in:
        num = have
    if num > have:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n{name} 种子只有 {have} 个"}}]
    if total_price <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n价格至少 1 铜币"}}]

    from plugins.shop import market_load, market_save
    market = market_load()
    used_ids = {int(m.get("id", 0)) for m in market if str(m.get("群")) == str(group_key)}
    new_id = 1
    while new_id in used_ids:
        new_id += 1
    bag["种子"][name] = have - num
    market.append({"id": new_id, "群": str(group_key), "类型": "种子",
                   "名称": name, "数量": num, "价格": total_price,
                   "卖家": str(user_key), "卖家昵称": ctx.nickname,
                   "时间": time.time()})
    try:
        market_save(market)
    except Exception:  # noqa: BLE001 写盘失败时把种子还回背包
        bag["种子"][name] = have
        raise
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 已挂到市场（编号 {new_id}）：{name} 种子 ×{num}\n"
                f"总价 {total_price} 铜币（成交扣卖家 5% 税）\n"
                f"💡 发【市场 种子】查看，发【撤回 {new_id}】下架")}}]


# ============ 偷菜 ============
@zz_command(r"^偷菜$")
async def farm_steal(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    target = get_at_qq(ctx)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    if not target:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n请艾特要偷菜的人：偷菜 @某人"}}]
    if str(target) == user_key:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n不能偷自己的菜"}}]
    if str(target) not in (user_data.get(group_key) or {}):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n对方还没开通灵田，偷不到东西"}}]
    target_user = user_data[group_key][str(target)]
    if not isinstance(target_user.get("灵田"), dict):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n对方还没开通灵田，偷不到东西"}}]

    farm = _farm(user)
    today = today_str()
    my = farm.get("今日偷取")
    if not isinstance(my, dict) or my.get("日期") != today:
        my = {"日期": today, "次数": 0}
    if int(my.get("次数", 0)) >= STEAL_DAILY:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n今天的 {STEAL_DAILY} 次偷菜机会已经用完了，明天再来")}}]

    init_user(group_key, str(target))
    tf = _farm(target_user)
    rec = tf.get("被偷")
    if not isinstance(rec, dict) or rec.get("日期") != today:
        rec = {"日期": today, "次数": 0, "记录": []}
    if int(rec.get("次数", 0)) >= STOLEN_DAILY:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n" + random.choice(STEAL_FULL_WORDS)}}]
    thieves = rec.get("小偷")
    if not isinstance(thieves, dict):
        thieves = {}
    if thieves.get(user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n你今天已经偷过他的菜了，同一个人一天只能偷一次\n"
                    "换个人试试吧")}}]

    now = time.time()
    cands = []
    for i, plot in enumerate(tf.get("地块") or []):
        if not isinstance(plot, dict):
            continue
        if plot.get("类型") == "树":
            if float(plot.get("成树", 0) or 0) > now:
                continue
            if _tree_fruit(plot, now)[0] <= 0:
                continue
        else:
            if float(plot.get("成熟", 0) or 0) > now:
                continue
            wither = float(plot.get("枯萎", 0) or 0)
            if wither and now > wither:
                continue
            total = int(plot.get("产量", 0) or 0) or _yield_amount(plot)
            if total - int(plot.get("被偷", 0) or 0) <= 0:
                continue
        cands.append((i, plot))
    if not cands:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n" + random.choice(STEAL_EMPTY_WORDS)}}]

    # 对方携带位灵宠守田：按稀有度 + 等级降低偷菜成功率（最多 20%）
    guard = target_user.get("携带灵宠")
    guard_rate = _guard_rate(guard)
    if guard_rate > 0 and random.random() < guard_rate:
        my["次数"] = int(my.get("次数", 0)) + 1
        farm["今日偷取"] = my
        # 守田灵宠成功拦下小偷：60% 亲密 +1（加在被偷方身上）
        from plugins.pet import pet_bond_roll
        pet_bond_roll(target_user, "携带")
        save_data(user_data)
        pet_name = str((guard or {}).get("名称") or "灵宠")
        if random.random() < 0.65:
            word = random.choice(STEAL_GUARD_WORDS).format(pet=pet_name)
        else:
            word = random.choice(STEAL_FAIL_WORDS)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n{word}\n"
                    f"🛡️ 被【{pet_name}】守住了灵田，偷菜失败\n"
                    f"今日偷取 {my['次数']}/{STEAL_DAILY}")}}]

    idx, plot = random.choice(cands)
    name = plot.get("作物")
    if plot.get("类型") == "树":
        tcfg = TREES[name]
        stolen = tcfg["fruit"]
        fruits, _ = _tree_fruit(plot, now)
        amount = min(fruits, random.randint(1, 3))
        if fruits >= TREE_FRUIT_CAP:      # 果实满了被偷后重新开始生长
            plot["下次结果"] = now + float(plot.get("结果", tcfg["result"]))
        plot["果数"] = max(0, fruits - amount)
    else:
        stolen = name
        total = int(plot.get("产量", 0) or 0) or _yield_amount(plot)
        left = max(0, total - int(plot.get("被偷", 0) or 0))
        amount = min(left, random.randint(1, 2))
        # 只扣减这一块地的存量，地块保留，主人还能收剩下的
        plot["被偷"] = int(plot.get("被偷", 0) or 0) + amount
    if amount <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n" + random.choice(STEAL_EMPTY_WORDS)}}]
    add_crop(user, stolen, amount)

    rec["次数"] = int(rec.get("次数", 0)) + 1
    logs = rec.get("记录")
    if not isinstance(logs, list):
        logs = []
    logs.append(f"{ctx.nickname} 偷走 {stolen}×{amount}")
    rec["记录"] = logs[-5:]
    thieves[user_key] = int(thieves.get(user_key, 0) or 0) + 1
    rec["小偷"] = thieves
    tf["被偷"] = rec
    my["次数"] = int(my.get("次数", 0)) + 1
    farm["今日偷取"] = my
    save_data(user_data)

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🥷 你悄悄溜进对方的灵田，偷走了 {stolen} ×{amount}\n"
                f"今日偷取 {my['次数']}/{STEAL_DAILY}　对方今日被偷 {rec['次数']}/{STOLEN_DAILY}\n"
                "💡 作物已放进你的作物背包")}}]


# ============ 开垦 ============
@zz_command(r"^开垦$")
async def farm_expand(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    farm = _farm(user)
    plots = farm["地块"]

    if len(plots) >= PLOT_MAX:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n灵田已经扩到上限 {PLOT_MAX} 块了"}}]

    cost = PLOT_COST[max(0, min(len(PLOT_COST) - 1, len(plots) - PLOT_BASE))]
    have = int(user.get("钻石", 0) or 0)
    if have < cost:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n开垦需要 钻石×{cost}，你只有 {have}\n"
                    "💡 钻石可通过签到、宝箱、BOSS 等获得")}}]

    user["钻石"] = have - cost
    plots.append(None)
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🪓 开垦成功！灵田扩大到 {len(plots)} 块，花费 钻石×{cost}")}}]


# ============ 拔除 ============
@zz_command(r"^拔除\s*(\d+)$")
async def farm_uproot(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    farm = _farm(user)
    plots = farm["地块"]
    idx_raw = ctx.match.group(1)
    idx = int(idx_raw) - 1

    if idx < 0 or idx >= len(plots) or not isinstance(plots[idx], dict):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n第 {idx_raw} 块地没有作物"}}]

    plot = plots[idx]
    name = plot.get("作物", "?")
    plots[idx] = None
    if plot.get("类型") == "树":
        stone, amount = TREES[name]["comp"]
        _add(user, stone, amount)
        msg = f"\n🪓 拔除成功，获得 {stone} ×{amount}"
    else:
        msg = "\n🪓 拔除成功"
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": msg}}]


# ============ 赠送 / 主人发放 ============
def crop_info_segs(user_key, name):
    """查看 <作物>：基础信息（供 查看 指令调用）"""
    cfg = CROPS[name]
    mult = _price_mult(name)
    kind, stone, unit = _unit_price(name)
    q = cfg["qi"]
    lines = [qq_t("作物详情"), "", f"🌱 {name}"]
    if name in FRUITS:
        lines.append("🌳 来源：果树采收（不能播种）")
    else:
        lines.append(f"⏳ 生长时间：{_fmt_hours(cfg['grow'])} 小时")
        lines.append(f"🌰 种子价格：{cfg['price']} 金币")
    lines.append(f"🌫️ 食用：灵气 +{q[0]}~{q[1]}")
    if kind == "金币":
        lines.append(f"💰 今日回收：金币 {unit}/份（{_pct(mult)}）")
    else:
        lines.append(f"💰 今日回收：{stone} {unit}/份（{_pct(mult)}）")
    if name in FRUITS:
        lines.append("💡 由果树结果获得，可【吃】或【交售】")
    else:
        lines.append("💡 播种需先【买种子】，成熟后【收获】")
    lines.append(qq_f())
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}}]


def tree_info_segs(user_key, name):
    """查看 <树苗/果树>：基础信息（供 查看 指令调用）"""
    cfg = TREES[name]
    fruit = cfg["fruit"]
    fcfg = CROPS[fruit]
    mult = _price_mult(fruit)
    kind, stone, unit = _unit_price(fruit)
    lines = [qq_t("果树详情"), "", f"🌳 {name}"]
    lines.append(f"🌰 树苗价格：{cfg['price']} 金币（每日商店随机上架）")
    lines.append(f"⏳ 成树时间：{_fmt_hours(cfg['grow'])} 小时")
    lines.append(f"🍎 结果：每 {_fmt_hours(cfg['result'])} 小时结 1 颗{fruit}，"
                 f"最多累积 {TREE_FRUIT_CAP} 颗")
    lines.append(f"🌫️ {fruit}食用：灵气 +{fcfg['qi'][0]}~{fcfg['qi'][1]}")
    if kind == "金币":
        lines.append(f"💰 {fruit}今日回收：金币 {unit}/份（{_pct(mult)}）")
    else:
        lines.append(f"💰 {fruit}今日回收：{stone} {unit}/份（{_pct(mult)}）")
    lines.append("💡 【买种子 <序号>】买树苗，【播种 <序号> <树名>】种下")
    lines.append(qq_f())
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}}]


def _bag_target(name):
    """把「聚灵草 / 聚灵草种子 / 灵桃树 / 灵桃树苗 / 速生肥」映射到 (背包分类, 键)"""
    if name in CROPS:
        return "作物", name
    if name.endswith("种子") and name[:-2] in CROPS:
        return "种子", name[:-2]
    if name in TREES:
        return "种子", name
    if name.endswith("树苗") and name[:-2] in TREES:
        return "种子", name[:-2]
    if name in FERTILIZERS:
        return "肥料", name
    return None, None


def gift_from_bag(sender, receiver, name, num):
    """赠送作物/种子/肥料。返回 (是否本系统物品, 是否成功, 提示文本)"""
    cat, key = _bag_target(name)
    if not cat:
        return False, False, ""
    bag_s, bag_r = _bag(sender), _bag(receiver)
    have = int(bag_s[cat].get(key, 0) or 0)
    if have < num:
        return True, False, f"你的 {name} 只有 {have} 个"
    bag_s[cat][key] = have - num
    bag_r[cat][key] = int(bag_r[cat].get(key, 0) or 0) + num
    return True, True, f"已送出 {name} ×{num}，你剩余 {have - num}"


def owner_add_bag(user, name, num):
    """主人发放作物/种子/肥料。返回 (是否本系统物品, 是否成功, 提示文本)"""
    cat, key = _bag_target(name)
    if not cat:
        return False, False, ""
    bag = _bag(user)
    bag[cat][key] = int(bag[cat].get(key, 0) or 0) + num
    return True, True, f"已发放 {name} ×{num}"


# ============ 厨房：作物 → 食材包 → 灵宠粮 / 热汤 / 供品 ============
# 中转物品「食材包」：每包固定 10 食材分，食材分 = 作物售价 // 10。
# 这样贵作物和便宜作物都按「分」计价，一包永远是同样的价值，不会出现
# 「用便宜草药做出和千年参一样的灵宠粮」这种不公平。
PACK_POINTS = 10
KITCHEN_RECIPES = {
    "灵宠粮": {"包": 2, "说明": "喂灵宠+经验"},
    "热汤": {"包": 2, "说明": "副本内喝掉：回 25% 血量（发【喝汤】）"},
    "供品": {"包": 10, "说明": "召唤 BOSS 的第三种方式（发【召唤BOSS 供品】）"},
}


def _crop_points(name):
    """作物的食材分：按售价折算，聚灵草=1、九幽花=700"""
    crop = CROPS.get(name) or {}
    return max(1, int(crop.get("price", 10)) // 10)


@zc_command("厨房", "食材", "食材包")
async def farm_kitchen(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    bag = _bag(user)
    crops = {k: int(v or 0) for k, v in (bag.get("作物") or {}).items() if int(v or 0) > 0}
    crop_text = "、".join(f"{k}×{v}" for k, v in crops.items()) if crops else "无"
    lines = [qq_t("灵田厨房"), "",
             f"🌿我的作物:{crop_text}", "",
             f"🍱 食材包：{int(user.get('食材包', 0) or 0)} 个（1 包 = {PACK_POINTS} 食材）",
             f"🍲 热汤：{int(user.get('热汤', 0) or 0)} 份　",
             f"🙏 供品：{int(user.get('供品', 0) or 0)} 份",
             "", "【制作】"]
    for name, rec in KITCHEN_RECIPES.items():
        lines.append(f">{name}：食材包 ×{rec['包']} ")
        lines.append(f"\t {rec['说明']}")
    lines += ["", qq_f(),
              "💡 打包 <作物> <数量>：把作物切成食材包",
              "  聚灵草:10 个做 1 包；玉髓参:1 个 做6 包",
              "💡 制作<食物><数量>",
              "💡吃 <作物> <数量>",
              "💡交售/出售<作物>"]
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n" + "\n".join(lines)}}]


@zz_command(r"^(?:打包食材|打包)\s*(\S+)(?:\s*(\d+|全部))?$")
async def farm_pack(ctx):
    """把作物切成食材包：最小份 = 让总食材分凑满 10 的倍数"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    name = ctx.match.group(1).strip()
    if name not in CROPS:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有叫【{name}】的作物"}}]
    bag = _bag(user)
    have = int(bag["作物"].get(name, 0) or 0)
    if have <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n你手里没有【{name}】"}}]
    raw = ctx.match.group(2)
    want = have if (not raw or raw == "全部") else max(1, int(raw))
    want = min(want, have)
    pts = _crop_points(name)
    step = PACK_POINTS // math.gcd(pts, PACK_POINTS)   # 凑满 1 包所需个数
    count = (want // step) * step
    if count <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n【{name}】{pts} 分/个，至少 {step} 个才够 1 包"
                    f"（你只有 {have} 个）")}}]
    packs = count * pts // PACK_POINTS
    bag["作物"][name] = have - count
    user["食材包"] = int(user.get("食材包", 0) or 0) + packs
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🍱 {name} ×{count} → 食材包 ×{packs}\n"
                f"剩余 {name} ×{have - count}｜食材包共 {user['食材包']} 个\n"
                "💡 发【制作 灵宠粮】或【制作 热汤】")}}]


@zz_command(r"^制作\s*(灵宠粮|热汤|供品)(?:\s*(\d+))?$")
async def farm_cook(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    item = ctx.match.group(1)
    num = max(1, int(ctx.match.group(2) or 1))
    rec = KITCHEN_RECIPES[item]
    have = int(user.get("食材包", 0) or 0)
    need = rec["包"] * num
    if have < need:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n食材包不够：{item} ×{num} 需要 {need} 个，你只有 {have} 个\n"
                    "💡 发【打包食材 <作物> <数量>】")}}]
    user["食材包"] = have - need
    user[item] = int(user.get(item, 0) or 0) + num
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🍳 制作成功：{item} ×{num}（耗食材包 {need} 个）\n"
                f"现有：{item} ×{user[item]}｜食材包 {user['食材包']} 个\n"
                f"💡 {rec['说明']}")}}]
