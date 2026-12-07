# -*- coding: utf-8 -*-
"""商店 / 背包 / 购买 / 出售市场

商店 = 常驻卡牌 + 今日特供 7 槽（装备只在特供里卖，品质随机）
市场 = 玩家自定义价格寄售卡牌与装备
从 bot.py 拆分出来的插件；导入即自动注册指令。
"""
import time

import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
from plugins.shop_data import (
    SHOP_CARD_PRICE, SHOP_STONE_PRICE, STONE_DUAL_PRICE,
    CHEST_TIERS, CHEST_BY_NAME, CHEST_ALIAS,
)  # 商品共用价格表
from plugins.equip_data import (
    EQUIPMENT, QUALITIES, QUALITY_TAG, SLOT_LIMITS, SLOT_NAMES, TYPE_ICON,
    base_price, normalize_quality, roll_quality,
)
from plugins.cultivation_data import PILLS

_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t

MARKET_PAGE_SIZE = 8              # 市场每页展示条数
MARKET_EXPIRE_SECONDS = 7 * 86400 # 上架 7 天未售出自动退回
MARKET_RECYCLE_RATE = 0.80        # 系统回收价 = 分解铜币 ×80%
MARKET_RECYCLE_DAILY = 5          # 每人每天可回收的件数


# ============ 寄售市场存档 ============
def market_load():
    data = load_market()
    if not isinstance(data, list):
        return []
    # 旧品质名（普通/优秀/极品/神话）→ 新名（凡品/灵品/玄品/仙品）
    changed = False
    for m in data:
        q = m.get("品质")
        if isinstance(q, str) and q:
            nq = normalize_quality(q)
            if nq != q:
                m["品质"] = nq
                changed = True
    if changed:
        save_market(data)
    return data


def market_save(data):
    save_market(data)


def _group_market(group_key):
    return [m for m in market_load() if str(m.get("群")) == str(group_key)]


# ============ 商店 ============
@zc_command("商店", "商城", "商店系统", "每日特供", "特供商店", "特供",
            "特惠商店")
async def shangdian(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    daily_lines = []
    for i, it in enumerate(daily_shop_items(group_key), 1):
        stock_left = int(it.get("库存", 0))
        if it["折扣"] < 1.0:
            price_text = f"{it['价格']} {it['货币']}（原价 {it['原价']}，{it['折扣'] * 10:g}折）"
        else:
            price_text = f"{it['价格']} {it['货币']}"
        stock_text = "全群已抢光" if stock_left <= 0 else f"全群剩 {stock_left} 件"
        daily_lines.append(f"  {i}. {it['名称']}\n")
        daily_lines.append(f"     {price_text}\n")
        daily_lines.append(f"     {stock_text}\n")
        # 说明行：装备额外附带上的一句武器说明
        desc = it.get("说明", "")
        if it.get("类型") == "装备" and it["名称"] in EQUIPMENT:
            eq_desc = EQUIPMENT[it["名称"]][7]
            desc = f"{desc}｜{eq_desc}" if desc else eq_desc
        if desc:
            daily_lines.append(f"     {desc}\n")

    return [
        {"type": "at", "data": {"qq": user_key}},
        {"type": "text", "data": {"text": (
            "\n"
            + qq_t("商店系统") + "\n"
            f"💰 铜币：{fmt_num(user['铜币'])}\n"
            f"💰 金币：{fmt_num(user['金币'])}\n"
            f"💎 钻石：{fmt_num(user['钻石'])}\n"
            f"⚔️ 战力：{fmt_num(power(user))}\n"
            f"❤️ 血量：{fmt_num(hp_now(user))}/{fmt_num(hp_max(user))}\n\n"
            "♪ " + qq_e("变色钻石") + "常驻卡牌（不限量）\n"
            "  禁言卡　100金币\n"
            "  解禁卡　100金币\n"
            "  踢人卡　30钻石\n\n"
            "♪ " + qq_e("猫猫拳") + "装备养成（不限量）\n"
            f"  突破石　1000金币，或 {STONE_DUAL_PRICE['突破石'][0]}铜币+{STONE_DUAL_PRICE['突破石'][1]}精魄（上限+5）\n"
            f"  洗练石　300金币，或 {STONE_DUAL_PRICE['洗练石'][0]}铜币+{STONE_DUAL_PRICE['洗练石'][1]}精魄（重掷词条）\n"
            "  宝箱　500金币（随机装备/金币/丹药/增益）\n"
            "  开脉丹　2钻石（10级踏入炼气一层必备）\n\n"
            "♪ " + qq_e("姜饼人") + "整合礼包（钻石，VIP 及以上专属）\n"
            "  发【礼包】查看全部\n\n"
            "♪ " + qq_e("四叶草") + "今日特供\n"
            + "".join(daily_lines) +
            "\n" + qq_f() + "\n"
            "💡 精魄兑换 突破石 1：铜币+精魄换材料\n"
            "💡 购买 禁言卡 2\n"
            "💡 购买 突破石 1 / 购买 洗练石 1（金币）\n"
            "💡 购买 宝箱 / 开宝箱 3\n"
            "💡 买10宝箱 / 开10宝箱（数字也可写前面）\n"
            "💡 购买特供 1\n"
            "💡 礼包 / 购买礼包 1\n"
            "💡 SVIP购买 回血药 5（SVIP 专属，无视轮换）\n"
            "💡 出售 铁剑 500 / 市场")}}
    ]


# ============ 背包 ============
@zc_command("背包", "查看背包", "背包系统")
async def bag(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    card_lines = []
    for card_name in CARD_TYPES:
        card_lines.append(f"{card_name}：{user.get(card_name, 0)} 张\n")

    equip_lines = []
    for slot in SLOT_LIMITS:
        items = owned_keys(user, slot)
        if not items:
            continue
        on_body = set(equipped_keys(user, slot))
        parts = []
        for k, c in items:
            if k in on_body:
                parts.append(f"{_key_label(k)}×{c}"
                             + ("（✅已装备）" if c <= 1 else "（✅已装备 1 件）"))
            else:
                parts.append(f"{_key_label(k)}×{c}（▫️未装备）")
        equip_lines.append(f"{TYPE_ICON.get(slot, '·')}{slot}：" + "、".join(parts) + "\n")
    if not equip_lines:
        equip_lines.append("装备：暂无\n")

    chest_lines = "".join(
        f"{c['icon']} {c['name']}：{int(user.get(c['field'], 0) or 0)} 个\n"
        for c in CHEST_TIERS)
    from plugins.cultivation_data import PILLS
    pill_lines = "".join(
        f"💊 {p}：{int(user.get(p, 0) or 0)} 颗\n"
        for p in PILLS if int(user.get(p, 0) or 0) > 0) or "💊 暂无丹药\n"
    text = (
            qq_t("个人背包") + "\n"
            f"💰 铜币：{fmt_num(user['铜币'])}\n"
            f"💰 金币：{fmt_num(user['金币'])}\n"
            f"💎 钻石：{fmt_num(user['钻石'])}\n"
            f"⚔️ 战力：{fmt_num(power(user))}\n"
            f"❤️ 血量：{fmt_num(hp_now(user))}/{fmt_num(hp_max(user))}\n\n"
            "♪ " + qq_e("猫猫拳") + "装备\n" + "".join(equip_lines) +
            "\n♪ 卡牌库存\n" + "".join(card_lines) +
            f"\n♪ 消耗品\n🩹 回血药：{user.get('回血药', 0)} 瓶\n"
            f"💊 还魂丹：{user.get('还魂丹', 0)} 颗\n" +
            f"💠 突破石：{user.get('突破石', 0)} 颗\n"
            f"🔮 洗练石：{user.get('洗练石', 0)} 颗\n"
            f"✨ 装备精魄：{user.get('装备精魄', 0)}\n" +
            chest_lines +
            "\n♪ 丹药\n" + pill_lines +
            "\n" + qq_f() + "\n"
            "💡 查看 装备名：看单件装备详情\n"
            "💡 回血：仅副本外回血\n"
            "💡 一键分解：批量清理未装备的凡品装备\n"
            "💡 一键分解 <灵品>\n"
            "💡 精魄兑换 突破石：铜币+精魄换材料\n"
            "💡 送@某人 数量 资源名\n"
            "📖 卡牌用法发【使用说明】"
    )
    return [{"type": "text", "data": {"text": text}}]


# ============ 购买常驻卡牌 / 装备养成消耗品 ============
def _buy_core(ctx, item_name, buy_num):
    """购买核心：供「购买 宝箱 10」与「买10宝箱」两种写法共用"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)

    if buy_num < 1:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n购买数量不能小于1"}}]
    if buy_num > 99:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n单次最多购买99个"}}]

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    if item_name in SHOP_STONE_PRICE:
        single_price, currency_type = SHOP_STONE_PRICE[item_name]
        unit_text = "个" if item_name == "宝箱" else "颗"
    else:
        single_price, currency_type = SHOP_CARD_PRICE[item_name]
        unit_text = "张"
    total_cost = single_price * buy_num

    if user[currency_type] < total_cost:
        return [
            {"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n余额不足！\n需要 {total_cost}{currency_type}\n当前：{user[currency_type]}{currency_type}"}}
        ]

    user[currency_type] = int(user.get(currency_type, 0) or 0) - total_cost
    user[item_name] = int(user.get(item_name, 0) or 0) + buy_num
    save_data(user_data)

    return [
        {"type": "at", "data": {"qq": user_key}},
        {"type": "text", "data": {"text": f"\n购买成功！\n购买：{item_name} ×{buy_num}\n消耗：{total_cost}{currency_type}\n剩余{currency_type}: {user[currency_type]}\n{item_name}库存：{user[item_name]}{unit_text}"}}
    ]


@zz_command(r"^购买\s*(禁言卡|解禁卡|踢人卡|突破石|洗练石|宝箱|开脉丹)\s*(\d+)?$")
async def buy_card(ctx):
    count_str = ctx.match.group(2)
    return _buy_core(ctx, ctx.match.group(1), int(count_str) if count_str else 1)


@zz_command(r"^买\s*(\d+)?\s*个?\s*(禁言卡|解禁卡|踢人卡|突破石|洗练石|宝箱|开脉丹)$")
async def buy_card_front(ctx):
    """数字前置写法：买10宝箱 / 买10个宝箱 / 买宝箱"""
    count_str = ctx.match.group(1)
    return _buy_core(ctx, ctx.match.group(2), int(count_str) if count_str else 1)


from plugins.shop_data import (CHEST_COST, CHEST_RARE, CHEST_PILLS, CHEST_PILL_W,  # noqa: F401
                               CHEST_CFG, CHEST_POOL_CAP, CHEST_RARE_RATE)  # 宝箱数据已并入 shop_data
from plugins.shop_data import _CHEST_QUIPS  # noqa: F401  下划线名不会被 * 导出

def _chest_pick(rnd):
    """6% 稀有饰品，6% 钻石档，88% 铜币/金币档（单箱期望约 305 金币）"""
    cheap, diamond = [], []
    for name, row in EQUIPMENT.items():
        if name in CHEST_RARE:
            continue
        if row[6] == "钻石":
            diamond.append(name)
        else:
            cheap.append(name)
    roll = rnd.random()
    if roll < 0.06:
        return rnd.choice(CHEST_RARE)
    if roll < 0.12:
        return rnd.choice(diamond)
    return rnd.choice(cheap)


# 各品质宝箱参数：装备概率 / 装备品质权重 / 金币 / 丹药 / 增益 / 铜币 / 钻石 / 灵石
# 严格分档：普通箱只给基础物资+铜币档装备，好装备只在高品质宝箱里出
def _chest_pick_tier(tier, rnd):
    """按宝箱档次抽装备：先判稀有，再按钻石价格上限过滤普通池"""
    if CHEST_RARE_RATE.get(tier, 0) and rnd.random() < CHEST_RARE_RATE[tier]:
        return rnd.choice(CHEST_RARE)
    cap = CHEST_POOL_CAP.get(tier, 0)
    pool = []
    for name, row in EQUIPMENT.items():
        if name in CHEST_RARE:
            continue
        if row[6] == "钻石" and (cap <= 0 or int(row[5]) > cap):
            continue
        pool.append(name)
    return rnd.choice(pool or ["木剑"])


def _chest_quality(tier, rnd):
    r = rnd.random()
    acc = 0.0
    for q, p in zip(QUALITIES, CHEST_CFG[tier]["qp"]):
        acc += p
        if r < acc:
            return q
    return QUALITIES[0]


def _open_chest_core(ctx, num, tier_name="普通宝箱"):
    """开箱核心：供「开宝箱 3」与「开3宝箱」等写法共用"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    num = max(1, min(num, 10))
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    tier = CHEST_BY_NAME[tier_name]["level"]
    field = CHEST_BY_NAME[tier_name]["field"]
    cfg = CHEST_CFG[tier]  # noqa: F841  (保留局部变量，方便后续扩展)
    have = int(user.get(field, 0) or 0)
    if have < num:
        tip = (f"\n发【购买 宝箱】补货（{CHEST_COST} 金币/个）" if tier == 1
               else "\n高品质宝箱只能副本掉落，去【进入副本】碰碰运气吧")
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n你只有 {have} 个{tier_name}，不够开 {num} 个" + tip)}}]

    user[field] = have - num
    lines = []
    exp_total = 0
    gold_back = 0
    copper_back = 0
    diamond_back = 0
    pet_token_back = 0
    stone_total = {"下品灵石": 0, "中品灵石": 0, "上品灵石": 0}
    card_texts = []
    bait_back = {}
    seed_back = {}
    from plugins.fishing import random_bait
    from plugins.farm import random_seed, _bag as _crop_bag
    from plugins.collection import chest_card_drop
    for _ in range(num):
        exp = random.randint(*cfg["exp"])
        exp_total += exp
        # 收藏卡独立判定：10%/箱（受今日运势影响）
        drop = chest_card_drop(user)
        if drop:
            card_texts.append(drop)
        # 灵石独立判定
        extra = ""
        sroll = random.random()
        for threshold, stone, rng in cfg["stones"]:
            if sroll < threshold:
                n = random.randint(*rng)
                stone_total[stone] += n
                extra = f"｜{stone}×{n}"
                break
        # 钻石独立判定
        if cfg["diamond"] > 0 and random.random() < cfg["diamond"]:
            d = random.randint(*cfg["diamond_range"])
            diamond_back += d
            extra += f"｜💎钻石×{d}"
        # 灵宠令独立判定
        if cfg.get("pet_token", 0) > 0 and random.random() < cfg["pet_token"]:
            pet_token_back += 1
            extra += "｜🎴灵宠令×1"
        # 鱼饵 / 种子小概率附带掉落
        if random.random() < 0.12:
            bname = random_bait(random, tier)
            bn = random.randint(1, 2)
            bait_back[bname] = bait_back.get(bname, 0) + bn
            extra += f"｜🪱{bname}×{bn}"
        if random.random() < 0.08:
            sname = random_seed(random)
            seed_back[sname] = seed_back.get(sname, 0) + 1
            extra += f"｜🌰{sname}种子×1"

        # 主奖励：装备 / 金币 / 丹药 / 增益 / 铜币
        roll = random.random()
        acc = cfg["equip"]
        if roll < acc:
            name = _chest_pick_tier(tier, random)
            quality = _chest_quality(tier, random)
            add_equipment(user, name, quality, 1)
            lines.append(f"  · {name}·{QUALITY_TAG.get(quality, quality)}"
                         f"（{EQUIPMENT[name][0]}）+{exp}经验{extra}")
            continue
        acc += cfg["gold"]
        if roll < acc:
            g = random.randint(*cfg["gold_range"])
            gold_back += g
            lines.append(f"  · 💰 金币返还 +{g}｜+{exp}经验{extra}")
            continue
        acc += cfg["pill"]
        if roll < acc:
            pill = random.choices(CHEST_PILLS, weights=CHEST_PILL_W)[0]
            user[pill] = int(user.get(pill, 0)) + 1
            lines.append(f"  · 💊 {pill}×1（破境丹药）+{exp}经验{extra}")
            continue
        acc += cfg["buff"]
        if roll < acc and not active_buff_name(user):
            buff = random.choice(list(BUFFS))
            gains = user.get("增益")
            if not isinstance(gains, dict):
                gains = {}
                user["增益"] = gains
            gains[buff] = today_str()
            lines.append(f"  · ✨ 今日增益【{buff}】（当天有效）+{exp}经验{extra}")
            continue
        c = random.randint(*cfg["copper"])
        copper_back += c
        lines.append(f"  · 🪙 铜币 +{c}｜+{exp}经验{extra}")

    user["经验"] = int(user.get("经验", 0)) + exp_total
    if gold_back:
        user["金币"] = int(user.get("金币", 0)) + gold_back
    if copper_back:
        user["铜币"] = int(user.get("铜币", 0)) + copper_back
    if diamond_back:
        user["钻石"] = int(user.get("钻石", 0)) + diamond_back
    if pet_token_back:
        user["灵宠令"] = int(user.get("灵宠令", 0)) + pet_token_back
    for stone, cnt in stone_total.items():
        if cnt > 0:
            user[stone] = int(user.get(stone, 0)) + cnt
    if bait_back:
        bait_bag = user.get("鱼饵")
        if not isinstance(bait_bag, dict):
            bait_bag = {}
            user["鱼饵"] = bait_bag
        for name, cnt in bait_back.items():
            bait_bag[name] = int(bait_bag.get(name, 0) or 0) + cnt
    if seed_back:
        seed_bag = _crop_bag(user)["种子"]
        for name, cnt in seed_back.items():
            seed_bag[name] = int(seed_bag.get(name, 0) or 0) + cnt
    stone_text = "，".join(f"{c}{s}" for s, c in stone_total.items() if c > 0)
    stone_line = f"\n🪨 灵石收获：{stone_text}（修仙破境材料）" if stone_text else ""
    bait_line = ("\n🪱 鱼饵："
                 + "，".join(f"{k}×{v}" for k, v in bait_back.items())) if bait_back else ""
    seed_line = ("\n🌰 种子："
                 + "，".join(f"{k}×{v}" for k, v in seed_back.items())) if seed_back else ""
    save_data(user_data)

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n{CHEST_BY_NAME[tier_name]['icon']} {tier_name} ×{num} 已开启\n"
                + "\n".join(lines) +
                f"\n共获得 {exp_total} 经验，当前等级：{level_of(user)}"
                + f"\n{random.choice(_CHEST_QUIPS)}"
                + stone_line
                + bait_line
                + seed_line
                + (f"\n💎 钻石 +{diamond_back}" if diamond_back else "")
                + (f"\n🎴 灵宠令 +{pet_token_back}" if pet_token_back else "")
                + "".join(card_texts) +
                f"\n剩余{tier_name}：{user[field]} 个\n"
                f"当前战力：{power(user)}\n"
                "💡 装备太多发【一键分解】｜材料不够发【精魄兑换】\n"
                "发【装备 名字】即可生效")}}]


_CHEST_RE = "(普通宝箱|精致宝箱|传说宝箱|神话宝箱|装备宝箱|宝箱)"


@zz_command(rf"^(?:开|使用)?\s*{_CHEST_RE}\s*(\d+)?$")
async def open_chest(ctx):
    tier = CHEST_ALIAS[ctx.match.group(1)]
    return _open_chest_core(ctx, int(ctx.match.group(2) or 1), tier)


@zz_command(rf"^开\s*(\d+)?\s*个?\s*{_CHEST_RE}$")
async def open_chest_front(ctx):
    """数字前置写法：开10宝箱 / 开10个精致宝箱"""
    tier = CHEST_ALIAS[ctx.match.group(2)]
    return _open_chest_core(ctx, int(ctx.match.group(1) or 1), tier)


# ============ 出售 / 市场 ============
MARKET_FEE = 0.05    # 成交时扣卖家 5% 交易税（直接销毁）
def _sellable_keys(user, name):
    """可出售的键（排除正装着的），按 强化等级/品质 从低到高"""
    slot = EQUIPMENT[name][0]
    equipped = equipped_keys(user, slot)
    out = []
    for k, c in owned_keys(user, slot):
        kn, kq, kp = split_key(k)
        if kn != name or c <= 0:
            continue
        if equipped.count(k) >= c:
            continue
        out.append((k, kq, kp))
    out.sort(key=lambda t: (t[2], QUALITIES.index(t[1]) if t[1] in QUALITIES else 0))
    return out


@zz_command(r"^出售\s*(?!市场\s*\d)(\S+)\s*(\d+)\s*(\S+)?$")
async def sell_item(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    raw_name = ctx.match.group(1).strip()
    # 数量支持 全部/一半；写成数字就按数字
    try:
        price = int(ctx.match.group(2))
    except ValueError:
        price = parse_amount(ctx.match.group(2))
    want_q = (ctx.match.group(3) or "").strip()
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    from plugins.bank import loan_active
    if loan_active(user):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 贷款未还清前不能用市场\n先发【还债】结清贷款")}}]

    if price < 1:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n价格需大于 0 铜币"}}]

    market = market_load()

    from plugins.cultivation_data import PILLS
    from plugins.farm import CROPS as FARM_CROPS, _bag as farm_bag
    if raw_name in FARM_CROPS:
        # 作物格式：出售 <作物> <数量|全部|一半> <总价>
        bag = farm_bag(user)
        have = int(bag["作物"].get(raw_name, 0) or 0)
        if price == -1:
            qty = have
        elif price == -2:
            qty = max(1, have // 2)
        else:
            qty = price
        total_price = int(want_q) if want_q.isdigit() else 0
        if total_price <= 0:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n总价至少 1 铜币"}}]
        if qty < 1 or qty > have:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n你没有那么多 {raw_name}\n作物背包里有 {have} 个")}}]
        bag["作物"][raw_name] = have - qty
        entry = {"群": str(group_key), "卖家": str(user_key),
                 "卖家昵称": ctx.nickname, "名称": raw_name, "类型": "作物",
                 "数量": qty, "品质": "", "强化": 0, "价格": total_price,
                 "时间": time.time()}
    elif raw_name in CARD_TYPES or raw_name in PILLS or raw_name in CHEST_ALIAS:
        if raw_name in CHEST_ALIAS:
            field = CHEST_BY_NAME[CHEST_ALIAS[raw_name]]["field"]
            if user.get(field, 0) < 1:
                return [{"type": "at", "data": {"qq": user_key}},
                        {"type": "text", "data": {"text": f"\n你没有【{raw_name}】"}}]
            user[field] = int(user.get(field, 0)) - 1
            kind, entry_name = "宝箱", field
        else:
            if user.get(raw_name, 0) < 1:
                return [{"type": "at", "data": {"qq": user_key}},
                        {"type": "text", "data": {"text": f"\n你没有【{raw_name}】"}}]
            user[raw_name] -= 1
            kind, entry_name = ("丹药" if raw_name in PILLS else "卡牌"), raw_name
        entry = {"群": str(group_key), "卖家": str(user_key),
                 "卖家昵称": ctx.nickname, "名称": entry_name, "类型": kind,
                 "品质": "", "强化": 0, "价格": price, "时间": time.time()}
    else:
        base_name, q_in, p_in = (split_key(raw_name)
                                 if ("·" in raw_name or "+" in raw_name) else (raw_name, "", 0))
        if base_name not in EQUIPMENT:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n不能出售【{raw_name}】\n"
                        "可出售：卡牌、丹药、宝箱 或 装备"
                        "（可带品质，例如 出售 铁剑 500 灵品）")}}]
        # 第三段也能写 灵品+3
        wq, wp = want_q, None
        if want_q and "+" in want_q:
            wq, _, p_txt = want_q.partition("+")
            wp = int(p_txt) if p_txt.isdigit() else None
        target_q = wq or q_in
        target_p = wp if wp is not None else (p_in or None)
        if target_q and target_q not in QUALITIES:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n没有「{target_q}」这个品质\n可选：{'、'.join(QUALITIES)}")}}]
        slot = EQUIPMENT[base_name][0]
        cands = _sellable_keys(user, base_name)
        if target_q or target_p is not None:
            k = item_key(base_name, target_q or QUALITIES[0], target_p or 0)
            hit = [c for c in cands if c[0] == k]
            if not hit:
                return [{"type": "at", "data": {"qq": user_key}},
                        {"type": "text", "data": {"text": (
                            f"\n你没有可出售的【{_sell_label(k)}】（装着的要先卸下）")}}]
            key, quality, plus = hit[0]
        else:
            if not cands:
                return [{"type": "at", "data": {"qq": user_key}},
                        {"type": "text", "data": {"text": (
                            f"\n你没有可出售的【{base_name}】（装着的要先卸下）")}}]
            key, quality, plus = cands[0]
        extra_bt = bt_level(user, slot, key)
        extra_rf = reforge_of(user, slot, key)
        from plugins.weapon import _enchant_key_of
        if _enchant_key_of(user, key):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        "\n🔮 这件装备正在器灵寄宿中，出售会让器灵丢失\n"
                        "先发【取消蕴养】再出售")}}]
        remove_equipment(user, slot, key, 1)
        entry = {"群": str(group_key), "卖家": str(user_key),
                 "卖家昵称": ctx.nickname, "名称": base_name, "类型": "装备",
                 "品质": quality, "强化": int(plus), "价格": price,
                 "突破": extra_bt, "洗练": extra_rf, "时间": time.time()}

    # 编号只在优先复用本群已空缺的位置，避免下架后编号越跳越大
    used_ids = {int(m.get("id", 0)) for m in market if str(m.get("群")) == str(group_key)}
    new_id = 1
    while new_id in used_ids:
        new_id += 1
    entry["id"] = new_id
    market.append(entry)
    market_save(market)
    save_data(user_data)
    shown = entry["名称"]
    if entry["类型"] == "宝箱":
        shown = _chest_label(entry["名称"])
    if entry["类型"] == "作物":
        shown += f" ×{int(entry.get('数量', 1) or 0)}"
    if entry["品质"]:
        shown += f"·{_q_tag(entry['品质'])}"
    if entry.get("强化"):
        shown += f"+{entry['强化']}"
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 已上架：{shown}\n"
                f"价格：{entry['价格']} 铜币\n"
                f"发【市场】看当前统一编号，按编号【撤回】下架")}}]


def _chest_label(field):
    """存储键 → 展示名（宝箱 → 普通宝箱）"""
    for c in CHEST_TIERS:
        if c["field"] == field:
            return c["name"]
    return field


def _sell_label(key):
    name, q, plus = split_key(key)
    label = f"{name}·{q}"
    if plus:
        label += f"+{plus}"
    return label


def _extra_text(entry):
    """装备的突破/洗练描述，没有就返回空串"""
    hints = []
    bt = int(entry.get("突破") or 0)
    if bt > 0:
        hints.append(f"突破+{bt}")
    rf = entry.get("洗练")
    if isinstance(rf, dict) and rf.get("词条"):
        field = "暴伤" if rf["词条"] == "爆伤" else rf["词条"]
        unit = "%" if field in ("暴击", "暴伤") else ""
        hints.append(f"{field}+{rf['数值']}{unit}")
    return "（" + "／".join(hints) + "）" if hints else ""


def _restore_extras(user, entry):
    """买下/撤回时把突破与洗练数据恢复到新键上"""
    if entry.get("类型") != "装备" or entry["名称"] not in EQUIPMENT:
        return ""
    slot = EQUIPMENT[entry["名称"]][0]
    key = item_key(entry["名称"], entry.get("品质") or QUALITIES[0],
                   int(entry.get("强化") or 0))
    bt = int(entry.get("突破") or 0)
    if bt > 0:
        _extra_map(user, "装备突破", slot)[key] = bt
    rf = entry.get("洗练")
    if isinstance(rf, dict) and rf.get("词条"):
        _extra_map(user, "装备洗练", slot)[key] = rf
    return _extra_text(entry)


def _q_tag(q):
    """市场展示用：品质名带上对应表情（灵宠按稀有度单独处理）"""
    return QUALITY_TAG.get(q, q) if q else ""


def _market_expire(group_key):
    """7 天未售出的商品自动退回卖家背包，返回退回件数"""
    market = market_load()
    now = time.time()
    keep, expired = [], []
    changed = False
    for m in market:
        if str(m.get("群")) != str(group_key) or m.get("银行回收"):
            keep.append(m)
            continue
        t = float(m.get("时间") or 0)
        if t <= 0:
            m["时间"] = now      # 老数据补时间，从今天起算
            changed = True
            keep.append(m)
            continue
        if now - t >= MARKET_EXPIRE_SECONDS:
            expired.append(m)
        else:
            keep.append(m)
    if not expired:
        if changed:
            market_save(keep)
        return 0
    market_save(keep)
    for m in expired:
        seller_key = str(m.get("卖家"))
        init_user(group_key, seller_key)
        seller = user_data[group_key][seller_key]
        if m.get("类型") == "装备":
            add_equipment(seller, m["名称"], m.get("品质") or QUALITIES[0], 1,
                          plus=int(m.get("强化") or 0))
            _restore_extras(seller, m)
        elif m.get("类型") == "灵宠":
            from plugins.pet import _warehouse_push, _promote_from_warehouse
            pdata = m.get("灵宠数据") or {}
            if pdata:
                _warehouse_push(seller, pdata)
                _promote_from_warehouse(seller)
        elif m.get("类型") == "作物":
            from plugins.farm import add_crop
            add_crop(seller, m["名称"], int(m.get("数量", 1) or 0))
        else:
            seller[m["名称"]] = int(seller.get(m["名称"], 0)) + 1
    save_data(user_data)
    return len(expired)


def recall_all_expired_markets():
    """每天 0 点后把所有群「上架满 7 天未售出」的挂单回收给卖家"""
    groups = {str(m.get("群")) for m in market_load() if m.get("群")}
    total = 0
    for gk in groups:
        try:
            total += _market_expire(gk)
        except Exception as e:  # noqa: BLE001 单个群出错不影响其他群
            from bot import logger
            logger.warning(f"[市场] 群 {gk} 超时回收异常：{type(e).__name__}: {e}")
    return total


# ============ 市场统一连续编号 ============
# 寄售商品（按 id 升序）在前、求购单（按 id 升序）在后，编号从 1 起全局连续。
# 列表渲染与所有「按编号」指令共用这一份表，跨页/筛选都不重排编号，
# 避免「看到第 3 行、指令却解析成别的单」造成资金错单。
def _market_rows(group_key):
    items = sorted(_group_market(group_key),
                   key=lambda m: int(m.get("id", 0) or 0))
    wants = sorted((p for p in _purchase_list(group_key)
                    if int(p.get("剩余", 0) or 0) > 0),
                   key=lambda p: int(p.get("id", 0) or 0))
    rows = []
    for m in items:
        rows.append((len(rows) + 1, "寄售", m))
    for p in wants:
        rows.append((len(rows) + 1, "求购", p))
    return rows


def _resolve_no(group_key, no, want_type, other_cmd):
    """把统一编号解析成 (类型, 条目, 错误文案)；成功时错误文案为 None"""
    hit = next((r for r in _market_rows(group_key) if r[0] == no), None)
    if not hit:
        return None, None, ("\n市场里没有编号 %d 的条目\n"
                           "发【市场】看当前列表，编号以最新列表为准" % no)
    if hit[1] != want_type:
        kind = "求购单" if hit[1] == "求购" else "寄售商品"
        return None, None, ("\n编号 %d 是%s\n请发【%s %d】"
                           % (no, kind, other_cmd, no))
    return hit[1], hit[2], None


async def _market_render(ctx, kind=None, page=1):
    group_key = str(ctx.group_id)
    expired = _market_expire(group_key)
    rows = _market_rows(group_key)
    if kind == "求购":
        rows = [r for r in rows if r[1] == "求购"]
    elif kind:
        # 筛选视图沿用同一套全局编号（只隐藏行，不重排），避免指令错单
        rows = [r for r in rows if r[1] == "寄售" and r[2].get("类型") == kind]
    if not rows:
        if kind == "求购":
            hint = "市场里还没有求购单\n发【求购 铁剑 500 2】挂单收装备"
        elif kind:
            hint = f"市场里还没有人寄售的{kind}\n发【出售 {kind} 500】上架"
        else:
            hint = "市场里还没有人寄售的东西或求购单\n发【出售 铁剑 500】上架，或【求购 铁剑 500 2】挂单收"
        return [{"type": "text", "data": {"text": "\n" + hint}}]
    pages = max(1, (len(rows) + MARKET_PAGE_SIZE - 1) // MARKET_PAGE_SIZE)
    if int(page) < 1:
        page = 1
    elif int(page) > pages:
        return [{"type": "text", "data": {"text": (
            f"\n市场只有 {pages} 页，没有第 {int(page)} 页\n"
            f"发【市场】从第 1 页看起，发【市场 2】看第 2 页")}}]
    title = qq_t(f"交易|{kind}") if kind else qq_t("交易市场")
    lines = [title]
    if expired:
        lines.append(f"🗑️ {expired} 件超过 7 天未售出的商品已自动回收")
    start_idx = (page - 1) * MARKET_PAGE_SIZE
    pet_data = []            # 本页要拼图的灵宠数据
    for no, typ, obj in rows[start_idx:start_idx + MARKET_PAGE_SIZE]:
        if typ == "求购":
            p = obj
            q = f"·{_q_tag(p['品质'])}" if p.get("品质") else ""
            left = int(p.get("剩余", 0) or 0)
            mine = "（我）" if str(p.get("买家")) == str(ctx.user_id) else ""
            lines.append(f"{no}. 📌收 {p['名称']}{q} ×{left}　"
                         f"{int(p.get('单价', 0))} 铜币/件　"
                         f"@{p.get('买家昵称') or p.get('买家')}{mine}")
            continue
        m = obj
        if m.get("类型") == "灵宠":
            from plugins.pet_data import ELEMENT_EMOJI, RARITY_COLOR
            pdata = m.get("灵宠数据") or {}
            elem = ELEMENT_EMOJI.get(pdata.get("五行", ""), "")
            rc = RARITY_COLOR.get(m.get("品质", ""), "")
            stats = "，".join(f"{k}+{v}" for k, v in pdata.get("属性", {}).items()) or "效果型"
            nm = f"{rc}{m['品质']} {elem}{pdata.get('五行','')} {m['名称']}（{stats}）"
            q = ""
            pet_data.append({**pdata, "价格": int(m.get("价格") or 0),
                             "卖家": str(m.get("卖家昵称") or m.get("卖家") or "")})
        else:
            q = f"·{_q_tag(m['品质'])}" if m.get("品质") else ""
            if m.get("强化"):
                q += f"+{m['强化']}"
            nm = _chest_label(m["名称"]) if m.get("类型") == "宝箱" else m["名称"]
            if m.get("类型") == "作物":
                nm += f" ×{int(m.get('数量', 1) or 0)}"
        mine = "（我）" if str(m.get("卖家")) == str(ctx.user_id) else ""
        lines.append(f"{no}. {nm}{q}{_extra_text(m)}　"
                     f"{m['价格']} 铜币　@{m.get('卖家昵称') or m.get('卖家')}{mine}")
    lines.append(f"　第 {page}/{pages} 页　共 {len(rows)} 条")
    lines.append(qq_f()
                 + "💡 寄售商品与求购单统一连续编号，跨页不重置\n"
                 + "💡 购买市场 编号：买别人寄售的东西\n"
                 + "💡 出售市场 编号（或 接单 编号）：把手里的货卖给求购单\n"
                 + "💡 求购 铁剑 500 2：挂单收装备/卡牌/宝箱，冻结铜币\n"
                 + "💡 出售 铁剑 500：上架装备/卡牌/丹药/灵宠\n"
                 + "💡 出售 九幽花 2 500：作物按 <作物> <数量> <总价> 上架\n"
                 + "💡 出售 铁剑 500 灵品+3：指定品质强化\n"
                 + "💡 撤回 编号 / 回收 编号 / 撤求购 编号\n"
                 + "💡 成交扣卖家 5% 交易税；上架 7 天未售出自动回收\n"
                 + "💡 市场 2 / 市场 装备 / 市场 求购：翻页与筛选")
    # 灵宠商品拼成一张图，跟在文字后面发
    segs = [{"type": "text", "data": {"text": "\n".join(lines)}}]
    if pet_data:
        from plugins.pet import _pet_gallery_seg
        gallery = await _pet_gallery_seg(pet_data, f"市场灵宠 · 第 {page} 页")
        if gallery:
            segs.append(gallery)
    return segs


@zc_command("市场", "寄售市场", "交易市场")
async def market_view(ctx):
    return await _market_render(ctx)


@zz_command(r"^市场\s+(\d+|装备|卡牌|丹药|宝箱|灵宠|作物|求购)(?:\s+(\d+))?$")
async def market_query(ctx):
    """市场 2：翻页；市场 装备 / 市场 求购：筛选并翻页（编号沿用全局）"""
    arg = ctx.match.group(1)
    page = int(ctx.match.group(2) or 1)
    if arg.isdigit():
        return await _market_render(ctx, None, int(arg))
    return await _market_render(ctx, arg, page)


@zz_command(r"^购买\s*市场\s*(\d+)$")
async def market_buy(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    no = int(ctx.match.group(1))
    _typ, _obj, _err = _resolve_no(group_key, no, "寄售", "出售市场")
    if _err:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": _err}}]
    eid = int(_obj["id"])
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    from plugins.bank import loan_active
    if loan_active(user):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 贷款未还清前不能用市场\n先发【还债】结清贷款")}}]

    market = market_load()
    entry = next((m for m in market
                  if int(m.get("id", 0)) == eid and str(m.get("群")) == str(group_key)), None)
    if not entry:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n本群市场里没有编号 {eid} 的商品"}}]
    if str(entry.get("卖家")) == str(user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n这是你自己挂的，不能买"}}]
    # 老存档里的灵宠挂单可能没有灵宠数据，别让玩家花钱买到一只空宠物
    if entry.get("类型") == "灵宠" and not entry.get("灵宠数据"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n这只灵宠的数据已丢失，无法购买\n"
                    "可以让卖家发【撤回 编号】取回")}}]

    price = int(entry.get("价格", 0))
    fee = int(price * MARKET_FEE)
    # 灵宠：仓库放不下就别买，避免买完被自动转成灵髓
    if entry.get("类型") == "灵宠":
        from plugins.pet import pet_warehouse_full_hint
        hint = pet_warehouse_full_hint(user, 1)
        if hint:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        "\n⚠️ 买不了：灵宠仓库放不下\n" + hint)}}]
    if user["铜币"] < price:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n铜币不足：需要 {price}，你只有 {user['铜币']}")}}]

    user["铜币"] -= price
    if not entry.get("银行回收"):
        seller_key = str(entry.get("卖家"))
        init_user(group_key, seller_key)
        seller = user_data[group_key][seller_key]
        seller["铜币"] = seller.get("铜币", 0) + price - fee

    if entry.get("类型") == "装备":
        add_equipment(user, entry["名称"], entry.get("品质") or QUALITIES[0], 1,
                      plus=int(entry.get("强化") or 0))
        extra = f"已放入【{EQUIPMENT[entry['名称']][0]}】背包"
        extra += _restore_extras(user, entry)
    elif entry.get("类型") == "灵宠":
        from plugins.pet_data import ELEMENT_EMOJI, RARITY_COLOR, RARITY_LABEL
        pdata = entry.get("灵宠数据") or {}
        # 已有出战灵宠则放入灵宠仓库（仓库满则转灵髓）
        if user.get("灵宠"):
            from plugins.pet import _warehouse_push
            ok, ess = _warehouse_push(user, pdata)
            if ok:
                extra = f"已放入灵宠仓库，发【灵宠仓库】查看"
            else:
                extra = f"灵宠仓库已满，自动转灵髓 ×{ess}"
        else:
            user["灵宠"] = pdata
            extra = "已成为你的灵宠，发【灵宠】查看"
        rr = entry.get("品质", "")
        rc = RARITY_COLOR.get(rr, "")
        rl = RARITY_LABEL.get(rr, "")
        elem = ELEMENT_EMOJI.get(pdata.get("五行", ""), "")
        shown = f"{rc}{rl} {elem}{pdata.get('五行','')} {entry['名称']}"
    elif entry.get("类型") == "种子":
        from plugins.farm import add_crop
        qty = int(entry.get("数量", 1) or 0)
        add_crop(user, entry["名称"], qty, seed=True)
        extra = f"{entry['名称']} 种子 ×{qty} 已放入作物背包"
    elif entry.get("类型") == "作物":
        from plugins.farm import add_crop
        qty = int(entry.get("数量", 1) or 0)
        add_crop(user, entry["名称"], qty)
        extra = f"{entry['名称']} ×{qty} 已放入作物背包"
    else:
        user[entry["名称"]] = user.get(entry["名称"], 0) + 1
        extra = "已放入背包"

    market = [m for m in market if int(m.get("id", 0)) != int(eid)]
    market_save(market)
    save_data(user_data)
    if entry.get("类型") == "灵宠":
        nm = shown
        q = ""
    else:
        q = f"·{_q_tag(entry.get('品质'))}" if entry.get("品质") else ""
        if entry.get("强化"):
            q += f"+{entry['强化']}"
        nm = _chest_label(entry["名称"]) if entry.get("类型") == "宝箱" else entry["名称"]
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 购买成功：{nm}{q}\n"
                f"花费 {price} 铜币，剩余 {user['铜币']} 铜币\n"
                f"交易税 {fee} 铜币（由卖家承担）\n{extra}")}}]


# ============ 求购单 ============
PURCHASE_TAX = 0.05                 # 成交时从单价里抽 5% 进奖池
PURCHASE_EXPIRE = 24 * 3600
PURCHASE_QTY_MAX = 20


def _purchase_list(group_key):
    cfg = group_config.setdefault(str(group_key), {})
    lst = cfg.get("求购")
    if not isinstance(lst, list):
        lst = []
        cfg["求购"] = lst
    return lst


def _purchase_find(group_key, eid):
    return next((p for p in _purchase_list(group_key)
                 if int(p.get("id", 0)) == eid), None)


def _purchase_refund(group_key, rec):
    """把剩余冻结的铜币退回买家"""
    left = int(rec.get("剩余", 0) or 0)
    price = int(rec.get("单价", 0) or 0)
    amt = left * price
    if amt > 0:
        buyer = str(rec.get("买家"))
        init_user(group_key, buyer)
        user_data[group_key][buyer]["铜币"] = int(
            user_data[group_key][buyer].get("铜币", 0) or 0) + amt
    return amt


@zz_command(r"^求购\s*(\S+)\s*(\d+)\s*(\d+)?$")
async def purchase_create(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    raw_name = ctx.match.group(1).strip()
    price = int(ctx.match.group(2))
    qty = int(ctx.match.group(3) or 1)

    base = split_key(raw_name)[0] if ("·" in raw_name or "+" in raw_name) else raw_name
    if base in CHEST_ALIAS:
        base = CHEST_BY_NAME[CHEST_ALIAS[base]]["field"]
    if base not in EQUIPMENT and base not in CARD_TYPES and base not in CHEST_TYPES:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n不能求购【{raw_name}】\n"
                    "只能求购装备、卡牌或宝箱，例如 求购 铁剑 500 2")}}]
    if price < 1:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n单价需大于 0 铜币"}}]
    if qty < 1 or qty > PURCHASE_QTY_MAX:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n数量要在 1~{PURCHASE_QTY_MAX} 之间"}}]

    init_user(group_key, user_key)
    me = user_data[group_key][user_key]
    from plugins.bank import loan_active
    if loan_active(me):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 贷款未还清前不能挂求购\n先发【还债】结清贷款")}}]

    total = price * qty
    copper = int(me.get("铜币", 0) or 0)
    if copper < total:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n铜币不足：求购 {qty} 件需冻结 {total}，你只有 {copper}")}}]

    me["铜币"] = copper - total
    lst = _purchase_list(group_key)
    used_ids = {int(p.get("id", 0)) for p in lst}
    eid = 1
    while eid in used_ids:
        eid += 1
    lst.append({"id": eid, "群": str(group_key), "买家": str(user_key),
                "买家昵称": ctx.nickname, "名称": base, "单价": price,
                "数量": qty, "剩余": qty, "时间": _t.time()})
    save_group(group_config)
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 已挂求购：{base} ×{qty}\n"
                f"单价 {price}，冻结 {total} 铜币，剩余 {me['铜币']}\n"
                f"24 小时未成交自动退回；发【市场】看当前统一编号")}}]


@zz_command(r"^出售\s*市场\s*(\d+)$")
@zz_command(r"^接单\s*(\d+)$")
async def purchase_accept(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    no = int(ctx.match.group(1))
    _typ, _obj, _err = _resolve_no(group_key, no, "求购", "购买市场")
    if _err:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": _err}}]
    eid = int(_obj["id"])

    rec = _purchase_find(group_key, eid)
    if not rec:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n本群没有编号 {eid} 的求购单"}}]
    if str(rec.get("买家")) == str(user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n这是你自己的求购单，不能接"}}]
    if int(rec.get("剩余", 0) or 0) <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n这单已经收满了"}}]

    name = rec["名称"]
    price = int(rec.get("单价", 0) or 0)
    fee = int(price * PURCHASE_TAX)
    init_user(group_key, user_key)
    seller = user_data[group_key][user_key]
    buyer_key = str(rec.get("买家"))
    init_user(group_key, buyer_key)
    buyer = user_data[group_key][buyer_key]

    if name in EQUIPMENT:
        slot = EQUIPMENT[name][0]
        cands = _sellable_keys(seller, name)
        if not cands:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n你没有可交易的【{name}】\n（装着的要先卸下）")}}]
        key, quality, plus = cands[0]
        bt = bt_level(seller, slot, key)
        rf = reforge_of(seller, slot, key)
        remove_equipment(seller, slot, key, 1)
        add_equipment(buyer, name, quality, 1, plus=int(plus))
        new_key = item_key(name, quality, int(plus))
        if bt:
            _extra_map(buyer, "装备突破", slot)[new_key] = bt
        if isinstance(rf, dict) and rf.get("词条"):
            _extra_map(buyer, "装备洗练", slot)[new_key] = rf
        shown = f"{name}·{quality}" + (f"+{plus}" if plus else "")
    else:
        if int(seller.get(name, 0) or 0) < 1:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": f"\n你没有【{name}】可交付"}}]
        seller[name] = int(seller.get(name, 0)) - 1
        buyer[name] = int(buyer.get(name, 0)) + 1
        shown = name

    seller["铜币"] = int(seller.get("铜币", 0) or 0) + price - fee
    if fee > 0:
        from plugins.games import _add_jackpot
        _add_jackpot(group_key, fee)

    rec["剩余"] = int(rec["剩余"]) - 1
    if int(rec["剩余"]) <= 0:
        lst = _purchase_list(group_key)
        lst[:] = [p for p in lst if int(p.get("id", 0)) != eid]
    save_group(group_config)
    save_data(user_data)

    left = int(rec.get("剩余", 0) or 0)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 已卖给求购单：{shown}\n"
                f"到账 {price - fee} 铜币（税 {fee} 进奖池）\n"
                + (f"该求购还剩 {left} 件" if left > 0 else "该求购已收满") )}}]


@zz_command(r"^撤求购\s*(\d+)$")
async def purchase_cancel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    no = int(ctx.match.group(1))
    _typ, _obj, _err = _resolve_no(group_key, no, "求购", "撤回")
    if _err:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": _err}}]
    eid = int(_obj["id"])

    rec = _purchase_find(group_key, eid)
    if not rec:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n本群没有编号 {eid} 的求购单"}}]
    if str(rec.get("买家")) != str(user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n只能撤销自己的求购单"}}]

    refund = _purchase_refund(group_key, rec)
    lst = _purchase_list(group_key)
    lst[:] = [p for p in lst if int(p.get("id", 0)) != eid]
    save_group(group_config)
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n已撤销求购，退回 {refund} 铜币"}}]


def _expire_purchases(group_key):
    """24 小时未成交的求购单：退回剩余铜币，返回提示文案"""
    lst = _purchase_list(group_key)
    now = _t.time()
    notes = []
    for rec in list(lst):
        if now - float(rec.get("时间", 0) or 0) < PURCHASE_EXPIRE:
            continue
        refund = _purchase_refund(group_key, rec)
        lst.remove(rec)
        if refund > 0:
            notes.append(f"⏰ {rec.get('名称')} ×{rec.get('剩余')} 的求购超时，"
                         f"退回 {refund} 铜币给 {rec.get('买家昵称') or rec.get('买家')}")
    if notes:
        save_group(group_config)
        save_data(user_data)
    return notes


async def flush_expired_purchases():
    """整点由 chime 调用：跨群清理超时求购单并提醒（关机群仍退款但不发消息）"""
    if bot.active_ws is None:
        return
    for gk in list(group_config.keys()):
        try:
            notes = _expire_purchases(gk)
            if not notes:
                continue
            if not group_online(gk):
                continue
            await send_with_delay(bot.active_ws, {
                "action": "send_group_msg",
                "params": {"group_id": int(gk),
                           "message": "🏷️ 求购提醒\n" + "\n".join(notes)}
            })
        except ConnectionClosed:
            return
        except Exception as e:
            logger.warning(f"[求购] 群 {gk} 超时处理异常：{type(e).__name__}: {e}")


@zz_command(r"^撤回\s*(\d+)$")
async def market_cancel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    no = int(ctx.match.group(1))
    _typ, _obj, _err = _resolve_no(group_key, no, "寄售", "撤求购")
    if _err:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": _err}}]
    eid = int(_obj["id"])

    from plugins.bank import loan_active
    init_user(group_key, user_key)
    if loan_active(user_data[group_key][user_key]):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 贷款未还清前不能用市场\n先发【还债】结清贷款")}}]

    market = market_load()
    hit = next((m for m in market
                if int(m.get("id", 0)) == eid and str(m.get("群")) == str(group_key)), None)
    if not hit:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n本群市场里没有编号 {eid} 的商品"}}]
    if str(hit.get("卖家")) != str(user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n只能撤回自己上架的东西"}}]
    if hit.get("银行回收"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n这是银行没收的抵押品，不能撤回"}}]

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    # 灵宠：仓库放不下就别撤回，避免撤回时被自动转成灵髓
    if hit.get("类型") == "灵宠":
        from plugins.pet import pet_warehouse_full_hint
        hint = pet_warehouse_full_hint(user, 1)
        if hint:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        "\n⚠️ 撤不回：灵宠仓库放不下\n" + hint)}}]
    if hit.get("类型") == "装备":
        add_equipment(user, hit["名称"], hit.get("品质") or QUALITIES[0], 1,
                      plus=int(hit.get("强化") or 0))
        _restore_extras(user, hit)
    elif hit.get("类型") == "灵宠":
        # 灵宠不能按普通物品计数，否则会写成 user["宠物名"] = 1 把灵宠弄丢
        from plugins.pet import _warehouse_push
        pdata = hit.get("灵宠数据") or {}
        if pdata:
            if user.get("灵宠"):
                ok, ess = _warehouse_push(user, pdata)
                if not ok:
                    # 兜底：仓库刚好被塞满，挂单保持不动，别把灵宠烧成灵髓
                    return [{"type": "at", "data": {"qq": user_key}},
                            {"type": "text", "data": {"text": (
                                "\n⚠️ 灵宠仓库已满，撤回失败（挂单仍在市场）\n"
                                "💡 先放生或出售几只再撤回")}}]
            else:
                user["灵宠"] = pdata
    elif hit.get("类型") == "作物":
        from plugins.farm import add_crop
        add_crop(user, hit["名称"], int(hit.get("数量", 1) or 0))
    else:
        user[hit["名称"]] = user.get(hit["名称"], 0) + 1
    market = [m for m in market if int(m.get("id", 0)) != eid]
    market_save(market)
    save_data(user_data)
    q = f"·{_q_tag(hit['品质'])}" if hit.get("品质") else ""
    if hit.get("强化"):
        q += f"+{hit['强化']}"
    tail = "灵宠已回到你的灵宠位/仓库" if hit.get("类型") == "灵宠" else "物品已退回背包"
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n已撤回：{hit['名称']}{q}，{tail}"}}]


@zz_command(r"^回收\s*(\d+)$")
async def market_recycle(ctx):
    """系统回收自己挂的凡品/灵品装备，给铜币并释放市场格子"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    no = int(ctx.match.group(1))
    _typ, _obj, _err = _resolve_no(group_key, no, "寄售", "撤求购")
    if _err:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": _err}}]
    eid = int(_obj["id"])

    from plugins.bank import loan_active
    from plugins.weapon import _decompose_reward
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    if loan_active(user):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n⚠️ 贷款未还清前不能用市场\n先发【还债】结清贷款")}}]
    if user.get("市场回收日期") != today_str():
        user["市场回收日期"] = today_str()
        user["市场回收数量"] = 0
    used = int(user.get("市场回收数量", 0) or 0)
    if used >= MARKET_RECYCLE_DAILY:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n今天的系统回收额度已用完（{MARKET_RECYCLE_DAILY}/{MARKET_RECYCLE_DAILY}）\n"
                    "明天再来，或者直接【分解】")}}]

    market = market_load()
    hit = next((m for m in market
                if int(m.get("id", 0)) == eid and str(m.get("群")) == str(group_key)), None)
    if not hit:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n本群市场里没有编号 {eid} 的商品"}}]
    if str(hit.get("卖家")) != str(user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n只能回收自己上架的东西"}}]
    if hit.get("类型") != "装备" or hit.get("品质") not in (QUALITIES[0], QUALITIES[1]):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n系统只回收凡品/灵品品质的装备\n"
                    "玄品/仙品建议挂市场（仙品不可分解，只能出售）")}}]

    copper, _ = _decompose_reward(hit["名称"], hit["品质"],
                                  int(hit.get("强化") or 0))
    pay = max(1, int(copper * MARKET_RECYCLE_RATE))
    user["铜币"] = int(user.get("铜币", 0) or 0) + pay
    user["市场回收数量"] = used + 1
    market_save([m for m in market if int(m.get("id", 0)) != eid])
    save_data(user_data)
    q = f"·{_q_tag(hit['品质'])}" + (f"+{hit['强化']}" if hit.get("强化") else "")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n♻️ 系统已回收：{hit['名称']}{q}\n"
                f"获得 {pay} 铜币（分解价的 {int(MARKET_RECYCLE_RATE * 100)}%）\n"
                f"今日回收额度：{used + 1}/{MARKET_RECYCLE_DAILY}")}}]


# ============ 整合礼包（钻石购买，VIP 及以上专属） ============
# 全部礼包仅 VIP 可买；限购=每日可买次数
GIFT_PACKS = [
    {"名称": "修仙礼包", "价格": 88, "原价": 228, "VIP": True, "限购": 1,
     "内容": [(p, 1) for p in PILLS]
             + [("下品灵石", 50), ("中品灵石", 5), ("灵气", 500)],
     "说明": "全部丹药各×1 + 下品灵石×50 + 中品灵石×5 + 灵气+500"},
    {"名称": "强化礼包", "价格": 20, "原价": 29, "VIP": True,
     "内容": [("突破石", 2), ("洗练石", 3)],
     "说明": "突破石×2 + 洗练石×3"},
    {"名称": "战斗礼包", "价格": 13, "原价": 19, "VIP": True,
     "内容": [("回血药", 5), ("宝箱", 3), ("禁言卡", 1)],
     "说明": "回血药×5 + 宝箱×3 + 禁言卡×1"},
    {"名称": "宝箱礼包", "价格": 35, "原价": 50, "VIP": True, "限购": 2,
     "内容": [("宝箱", 10)],
     "说明": "宝箱×10（开箱出装备/金币/丹药/增益）"},
    {"名称": "补给礼包", "价格": 6, "原价": 9, "VIP": True, "限购": 5,
     "内容": [("回血药", 3), ("宝箱", 2), ("金币", 300)],
     "说明": "回血药×3 + 宝箱×2 + 金币×300（每日补给）"},
    {"名称": "经验礼包", "价格": 18, "原价": 26, "VIP": True, "限购": 3,
     "内容": [("经验", 3000)],
     "说明": "经验 +3000（直冲等级的捷径）"},
    {"名称": "丹药礼包", "价格": 12, "原价": 17, "VIP": True, "限购": 2,
     "内容": [("筑基丹", 1), ("结金丹", 1), ("下品灵石", 30)],
     "说明": "筑基丹×1 + 结金丹×1 + 下品灵石×30"},
    {"名称": "灵宠礼包", "价格": 16, "原价": 26, "VIP": True, "限购": 2,
     "内容": [("灵宠令", 8), ("灵宠粮", 8), ("灵气", 300)],
     "说明": "灵宠令×8 + 灵宠粮×8 + 灵气+300"},
    {"名称": "会员礼包", "价格": 30, "原价": 52, "VIP": True, "限购": 1,
     "内容": [("灵宠令", 12), ("宝箱", 5), ("金币", 1000), ("经验", 1500)],
     "说明": "灵宠令×12 + 宝箱×5 + 金币×1000 + 经验+1500"},
    {"名称": "至尊礼包", "价格": 68, "原价": 128, "SVIP": True, "限购": 1,
     "内容": [("灵宠令", 25), ("宝箱", 10), ("钻石", 10), ("灵气", 800)],
     "说明": "灵宠令×25 + 宝箱×10 + 钻石×10 + 灵气+800"},
]


@zc_command("礼包", "整合礼包", "礼包列表")
async def gift_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    from plugins.vip import vip_active, svip_active
    has_vip = vip_active(user)
    has_svip = svip_active(user)
    store = _gift_store(user)

    lines = [qq_t("整合礼包"), ""]
    for i, p in enumerate(GIFT_PACKS, 1):
        tag = ("👑👑SVIP专属　" if p.get("SVIP")
               else ("👑VIP专属　" if p.get("VIP") else ""))
        limit = p.get("限购")
        left_text = ""
        if limit:
            used = int(store["次数"].get(str(i), 0))
            left_text = f"｜今日剩 {max(0, limit - used)}/{limit}"
        lines.append(f"{i}. {tag}{p['名称']}　💎{p['价格']} 钻"
                     f"（拆开约 {p['原价']} 钻）{left_text}")
        lines.append(f"   {p['说明']}")
    lines.append("")
    lines.append("👑 全部礼包为 VIP 及以上专属，未开通无法购买")
    if has_svip:
        status = "👑👑 SVIP（含 VIP 全部特权 + SVIP购买通道）"
    elif has_vip:
        status = "👑 VIP"
    else:
        status = "普通玩家（发【会员中心】查看）"
    lines.append(f"💡 购买礼包 1　｜　我的状态：{status}")
    lines.append("💡 SVIP 可发【SVIP购买 物品 数量】无视轮换")
    return "\n".join(lines)


def _gift_store(user):
    today = today_str()
    store = user.get("礼包购买")
    if not isinstance(store, dict) or store.get("日期") != today:
        store = {"日期": today, "次数": {}}
        user["礼包购买"] = store
    store.setdefault("次数", {})
    return store


@zz_command(r"^购买礼包\s*(\d+)$")
async def buy_gift(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    idx = int(ctx.match.group(1))
    if idx < 1 or idx > len(GIFT_PACKS):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n礼包只有 1~{len(GIFT_PACKS)} 号，发【礼包】查看"}}]

    pack = GIFT_PACKS[idx - 1]
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    if pack.get("SVIP"):
        from plugins.vip import svip_active
        if not svip_active(user):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n👑👑 【{pack['名称']}】是 SVIP 专属礼包\n"
                        "发【购买SVIP】开通（688 钻石，永久，含 VIP 全部特权）")}}]
    elif pack.get("VIP"):
        from plugins.vip import vip_active
        if not vip_active(user):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n👑 【{pack['名称']}】是 VIP 专属礼包\n"
                        "发【购买VIP】开通（288 钻石，永久）")}}]

    store = _gift_store(user)
    limit = pack.get("限购")
    used = int(store["次数"].get(str(idx), 0))
    if limit and used >= limit:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n【{pack['名称']}】今天已买满 {limit} 次，明天再来")}}]

    if int(user.get("钻石", 0)) < pack["价格"]:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n💎 钻石不足：{pack['名称']} 需要 {pack['价格']} 钻石，"
                    f"你只有 {user.get('钻石', 0)}")}}]

    user["钻石"] -= pack["价格"]
    got = []
    for name, n in pack["内容"]:
        user[name] = int(user.get(name, 0) or 0) + n
        got.append(f"{name}×{n}")
    store["次数"][str(idx)] = used + 1
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🎁 {pack['名称']} 购买成功！\n"
                f"获得：{'、'.join(got)}\n"
                f"花费 {pack['价格']} 钻（拆开约 {pack['原价']} 钻）\n"
                f"剩余钻石：{user['钻石']}")}}]


# ============ 每日特供（10 个槽位：4 装备 + 1 卡牌 + 1 经验 + 1 回血药 + 2 丹药 + 1 灵宠令） ============
# 装备只在今日特供出售，购买时按概率掷品质：凡品 74.5% / 灵品 20% / 玄品 5.3% / 仙品 0.2%。
# 库存是【全群共享】的：别人买完，你就买不到了。

def shop_bought_map(user):
    """今日特供的【个人】购买次数（按日期归属）

    以前直接存在 今日商店 里、只靠 ensure_daily_reset 清空，
    而那个重置是「当天第一次互动时才跑」，于是出现过
    「22 点才刷新次数、商品却没换」的错位。改成带日期后，
    日期一变自然归零，和商品种子（同样用 today_str()）始终同步。
    """
    today = today_str()
    store = user.get("今日商店")
    if not isinstance(store, dict) or store.get("日期") != today:
        store = {"日期": today, "已买": {}}
        user["今日商店"] = store
    store.setdefault("已买", {})
    return store["已买"]


def shop_stock_map(group_key):
    """今日特供的【全群共享】库存（按日期归属）

    存在群配置里，日期一变自动换成新一批货的库存。
    """
    today = today_str()
    cfg = bot.group_config.setdefault(str(group_key), {})
    store = cfg.get("今日特惠")
    if not isinstance(store, dict) or store.get("日期") != today:
        store = {"日期": today, "库存": {}}
        cfg["今日特惠"] = store
    store.setdefault("库存", {})
    return store["库存"]


def _roll_stock(rnd):
    """单件商品的库存：40% 为 1 件，40% 为 2 件，15% 为 3 件，5% 为 4 件"""
    roll = rnd.random()
    if roll < 0.40:
        return 1
    if roll < 0.80:
        return 2
    if roll < 0.95:
        return 3
    return 4


def _discount(rnd):
    """节日时低折概率翻倍（0.5折 20%、0.7折 25%、0.8折 25%、0.9折 15%、原价 15%），
    平时恢复基准（5/15/30/25/25）"""
    try:
        from plugins.festivals import get_festival
        fest = get_festival()
    except Exception:
        fest = None
    roll = rnd.random()
    if fest:
        # 节日：20% 半价、25% 七折、25% 八折、15% 九折、15% 原价
        if roll < 0.20:
            return 0.5
        if roll < 0.45:
            return 0.7
        if roll < 0.70:
            return 0.8
        if roll < 0.85:
            return 0.9
        return 1.0
    else:
        # 基准：5% 半价、15% 七折、30% 八折、25% 九折、25% 原价
        if roll < 0.05:
            return 0.5
        if roll < 0.20:
            return 0.7
        if roll < 0.50:
            return 0.8
        if roll < 0.75:
            return 0.9
        return 1.0


def _equip_entry(name, rnd):
    price, currency = base_price(name)
    slot = EQUIPMENT[name][0]
    item = {
        "key": f"eq_{name}",
        "名称": name,
        "类型": "装备",
        "槽位": slot,
        "价格": max(1, int(price)),
        "货币": currency,
        "限购": 1,
        "数值": 0,
        "说明": f"{TYPE_ICON.get(slot, '·')}{slot}",
        "品质": "随机",
    }
    return _apply_discount(item, rnd)


def _apply_discount(item, rnd):
    d = _discount(rnd)
    item["原价"] = item["价格"]
    item["折扣"] = d
    item["价格"] = max(1, int(item["原价"] * d))
    return item


def daily_shop_items(group_key):
    """群号+日期 做种子：全群同一批货，次日换新；每件有概率打折"""
    rnd = random.Random(f"shop-{group_key}-{today_str()}")
    items = []

    # 4 个装备槽：保证 1 把武器 + 1 套盔甲 + 2 个饰品/武器
    picks = [rnd.choice(SLOT_NAMES["武器"]), rnd.choice(SLOT_NAMES["盔甲"])]
    pool = list(SLOT_NAMES["饰品"]) + list(SLOT_NAMES["武器"])
    rnd.shuffle(pool)
    for name in pool:
        if len(picks) >= 4:
            break
        if name not in picks:
            picks.append(name)
    for name in picks:
        items.append(_equip_entry(name, rnd))

    # 1 个卡牌槽
    cards = list(SHOP_CARD_PRICE.items())
    rnd.shuffle(cards)
    for card, (price, currency) in cards[:1]:
        items.append(_apply_discount({
            "key": f"c_{card}", "名称": card, "类型": "卡片",
            "价格": max(1, int(price)), "货币": currency,
            "限购": 1, "数值": 0, "说明": "卡牌，买后进背包",
        }, rnd))

    # 1 个经验槽：已并入 10 号位轮换（灵宠令 / 段位保护卡 / 还魂丹 / 经验书）

    # 1 个药品槽：回血药固定 70 金币，不打折
    items.append({
        "key": "p_hp_potion", "名称": "回血药", "类型": "药品",
        "价格": 70, "货币": "金币", "原价": 70, "折扣": 1.0,
        "限购": 2, "数值": 0, "说明": "使用后回复 30% 最大血量",
    })

    # 2 个固定丹药槽：按日期轮换（两种错开），全群库存各 3，不打折
    # 开脉丹已常驻商店（购买 开脉丹），不参与轮换
    from plugins.cultivation_data import PILL_PRICE
    rotating = [p for p in PILLS if p != "开脉丹"]
    day = date.today().toordinal()
    for offset in (0, 5):
        pill = rotating[(day + offset) % len(rotating)]
        items.append({
            "key": f"pill_{pill}", "名称": pill, "类型": "丹药",
            "价格": PILL_PRICE[pill], "货币": "钻石",
            "限购": 2, "数值": 0, "说明": "修仙破境必备丹药（发【修仙】查看）",
        })

    # 全群共享库存：种子决定初始上限，持久化记录剩余数量
    stock = shop_stock_map(group_key)
    changed = False
    # 还魂丹每天上架 1~6 颗，数量当天固定（记在「今日特惠」里，否则每次调用都会重掷）
    # 数量用独立 RNG：否则「今天是否已经掷过数量」会改变 rnd 状态，导致同一天的商品每次调用都不同
    qty_rnd = random.Random(f"pill-qty-{group_key}-{today_str()}")
    special_rnd = random.Random(f"special-{group_key}-{today_str()}")
    daily_store = bot.group_config[str(group_key)]["今日特惠"]
    revive_qty = int(daily_store.get("还魂丹数量") or 0)
    if revive_qty <= 0:
        revive_qty = qty_rnd.randint(1, 6)
        daily_store["还魂丹数量"] = revive_qty
        changed = True

    special_pool = [
        {"key": "t_pet", "名称": "灵宠令", "类型": "灵宠令", "价格": 5, "货币": "钻石",
         "限购": 1, "数值": 1, "说明": "灵宠池抽卡道具（常驻 5 钻，这里打折且限购 1 张）",
         "最低": 3},
        {"key": "t_pvp_card", "名称": "段位保护卡", "类型": "道具", "价格": 1, "货币": "钻石",
         "限购": 1, "数值": 1, "说明": "PVP 失败时自动消耗一张，本局不扣分",
         "最低": 1},
        {"key": "t_revive_pill", "名称": "还魂丹", "类型": "还魂丹", "价格": 2, "货币": "钻石",
         "限购": 1, "数值": 1, "库存上限": revive_qty,
         "说明": f"今天共上架 {revive_qty} 颗：阵亡自动消耗 1 颗满血复活，也能【复活@某人】救人",
         "最低": 2},
        {"key": "t_exp_book", "名称": "经验书", "类型": "经验", "价格": 3, "货币": "钻石",
         "限购": 2, "数值": 500, "说明": "买后立即 +500 经验", "最低": 1},
    ]
    special_rnd.shuffle(special_pool)
    last = special_pool[0]
    floor = last.pop("最低")
    token = _apply_discount({
        "key": last["key"], "名称": last["名称"], "类型": last["类型"],
        "价格": last["价格"], "货币": last["货币"],
        "限购": last["限购"], "数值": last["数值"], "说明": last["说明"],
    }, special_rnd)
    token["价格"] = max(floor, int(token["价格"]))
    if last.get("库存上限"):
        token["库存上限"] = int(last["库存上限"])
    items.append(token)

    # 10 号位：固定卖「限时增益」，每天随机一种，铜币结算，一天只能持有一种
    buff_name = special_rnd.choice(list(BUFFS))
    buff_price, buff_desc = BUFFS[buff_name]
    items.append({
        "key": f"buff_{buff_name}", "名称": buff_name, "类型": "增益",
        "价格": max(1000, int(buff_price * 0.8)), "货币": "铜币",
        "原价": int(buff_price), "折扣": 0.8,
        "限购": 1, "数值": 0, "说明": buff_desc,
    })

    for it in items:
        if it["key"] not in stock:
            stock[it["key"]] = int(it.get("库存上限") or
                                   (3 if it["类型"] == "丹药" else _roll_stock(rnd)))
            changed = True
        it["库存"] = int(stock[it["key"]])
        it.setdefault("原价", it["价格"])
        it.setdefault("折扣", 1.0)
    if changed:
        bot.save_group(bot.group_config)

    return items


@zz_command(r"^购买特供\s*(\d+)$")
async def buy_daily_shop(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    idx = int(ctx.match.group(1))
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]

    items = daily_shop_items(group_key)
    if idx < 1 or idx > len(items):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n今天只有 1~{len(items)} 号商品"}}]

    it = items[idx - 1]
    bought = shop_bought_map(user)
    used = int(bought.get(it["key"], 0))
    if used >= it["限购"]:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n【{it['名称']}】你今天已买满 {it['限购']} 次，明天再来")}}]

    # 全群共享库存：别人买完就没了
    stock = shop_stock_map(group_key)
    left = int(stock.get(it["key"], 0))
    if left <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n【{it['名称']}】已被群里抢光了，明天再来吧")}}]

    currency = it["货币"]
    price = it["价格"]
    if user.get(currency, 0) < price:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n{currency}不足：{it['名称']} 需要 {price} {currency}，"
                    f"你只有 {user.get(currency, 0)} {currency}")}}]

    # 增益：一天只能持有一种，且今天已生效的不重复买
    if it.get("类型") == "增益":
        today = today_str()
        gains = user.get("增益") if isinstance(user.get("增益"), dict) else {}
        active = [k for k, v in gains.items() if v == today]
        if it["名称"] in active:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": f"\n【{it['名称']}】今天已经生效了~"}}]
        if active:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n一天只能持有一种增益\n"
                        f"你今天已有【{active[0]}】生效中，明天 0 点后再来买")}}]

    user[currency] = user.get(currency, 0) - price
    bought[it["key"]] = used + 1
    stock[it["key"]] = left - 1
    bot.save_group(bot.group_config)

    if it["类型"] == "装备":
        quality = roll_quality(random)
        add_equipment(user, it["名称"], quality, 1)
        extra = (f"品质：{QUALITY_TAG.get(quality, quality)}\n"
                 f"已放入【{it['槽位']}】背包，发【装备 {it['名称']}】即可生效")
    elif it["类型"] == "卡片":
        user[it["名称"]] = user.get(it["名称"], 0) + 1
        extra = f"已放入背包，当前 {it['名称']} {user[it['名称']]} 张"
    elif it["类型"] == "药品":
        user[it["名称"]] = user.get(it["名称"], 0) + 1
        extra = f"已放入背包，当前 {it['名称']} {user[it['名称']]} 瓶"
    elif it["类型"] == "丹药":
        user[it["名称"]] = user.get(it["名称"], 0) + 1
        extra = f"已放入背包，当前 {it['名称']} {user[it['名称']]} 颗\n发【修仙】查看破境需求"
    elif it["类型"] == "灵宠令":
        user["灵宠令"] = int(user.get("灵宠令", 0)) + int(it["数值"])
        extra = f"已放入背包，当前灵宠令 {user['灵宠令']} 张\n发【灵宠】查看灵宠池"
    elif it["类型"] == "还魂丹":
        user["还魂丹"] = int(user.get("还魂丹", 0)) + int(it["数值"])
        extra = (f"已放入背包，当前还魂丹 {user['还魂丹']} 颗\n"
                 "阵亡时自动消耗 1 颗满血复活（副本内不可用）")
    elif it["类型"] == "增益":
        gains = user.get("增益")
        if not isinstance(gains, dict):
            gains = {}
            user["增益"] = gains
        gains[it["名称"]] = today_str()
        extra = f"今天生效：{it.get('说明') or it['名称']}（跨天自动失效）"
    elif it["类型"] == "道具":
        user[it["名称"]] = int(user.get(it["名称"], 0)) + int(it["数值"])
        extra = f"已放入背包，当前 {it['名称']} {user[it['名称']]} 张\nPVP 失败时自动抵掉一次扣分"
    else:
        got = gain_exp(user, it["数值"])
        extra = f"经验 +{got}，当前经验 {user['经验']}"

    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 购买成功：{it['名称']}\n"
                f"花费 {price} {currency}，剩余 {user[currency]} {currency}\n{extra}")}}]
