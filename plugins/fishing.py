# -*- coding: utf-8 -*-
"""钓鱼系统

- 输入【钓鱼】抛一竿，每竿消耗 1 个鱼饵，默认从最低级鱼饵开始用
- 鱼竿只能换成更高阶的，且每人只有一竿
- 今日货架全群共享，每天 0 点刷新：2 个鱼竿货架（当天共 2~10 根，先到先得）+ 3 个鱼饵货架（鱼饵不限量）
- 每人每小时最多钓 10 竿，整点刷新，防止刷屏
- 天气、时段、鱼竿、鱼饵、今日运势共同影响渔获
- 钓到的鱼自动结算，换成铜币/金币/灵石/钻石，或灵气/经验
"""
import random
from datetime import datetime

import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403

# ============ 鱼竿 ============
ROD_ORDER = ["普通鱼竿", "竹制鱼竿", "铁质鱼竿", "精钢鱼竿",
             "灵纹鱼竿", "玄冰鱼竿", "龙鳞鱼竿", "太虚鱼竿"]
RODS = {
    "普通鱼竿": {"阶": 1, "价格": 0, "加成": 0.00, "说明": "新手自带，钓点小鱼够用"},
    "竹制鱼竿": {"阶": 2, "价格": 300, "加成": 0.05, "说明": "轻便顺手，略有提升"},
    "铁质鱼竿": {"阶": 3, "价格": 1100, "加成": 0.10, "说明": "结实耐用，中鱼更稳"},
    "精钢鱼竿": {"阶": 4, "价格": 3400, "加成": 0.16, "说明": "韧性强，稀有鱼更容易上钩"},
    "灵纹鱼竿": {"阶": 5, "价格": 9000, "加成": 0.24, "说明": "刻有灵纹，可牵引灵气鱼"},
    "玄冰鱼竿": {"阶": 6, "价格": 22500, "加成": 0.34, "说明": "寒潭玄冰所制，深水不折"},
    "龙鳞鱼竿": {"阶": 7, "价格": 55000, "加成": 0.46, "说明": "龙鳞缠身，巨物也拉得上来"},
    "太虚鱼竿": {"阶": 8, "价格": 130000, "加成": 0.62, "说明": "传说中能钓起太虚龙鱼的神竿"},
}

# ============ 鱼饵 ============
BAIT_ORDER = ["普通鱼饵", "红虫", "蚯蚓", "虾饵",
              "香料饵", "灵蜜饵", "龙涎饵", "太虚饵"]
BAITS = {
    "普通鱼饵": {"阶": 1, "价格": 8, "加成": 0.00, "说明": "最普通的饵，什么鱼都可能咬"},
    "红虫": {"阶": 2, "价格": 14, "加成": 0.04, "说明": "腥味足，小鱼最爱"},
    "蚯蚓": {"阶": 3, "价格": 22, "加成": 0.09, "说明": "老钓客的万能饵"},
    "虾饵": {"阶": 4, "价格": 32, "加成": 0.15, "说明": "鲜虾入水，肉食鱼活跃"},
    "香料饵": {"阶": 5, "价格": 44, "加成": 0.22, "说明": "秘制香料，灵鱼也难拒绝"},
    "灵蜜饵": {"阶": 6, "价格": 52, "加成": 0.30, "说明": "灵蜜调和，专引玄品以上"},
    "龙涎饵": {"阶": 7, "价格": 58, "加成": 0.40, "说明": "龙涎一滴，深水巨物闻香而来"},
    "太虚饵": {"阶": 8, "价格": 64, "加成": 0.52, "说明": "太虚之气凝成，神品鱼的唯一诱惑"},
}

# ============ 天气（每天按日期固定随机，全群一致） ============
WEATHERS = {
    "晴朗": {"普通": 1.15, "稀有": 0.95, "鱼": 0.02, "空军": 0.00},
    "多云": {"普通": 1.00, "稀有": 1.00, "鱼": 0.00, "空军": 0.00},
    "小雨": {"普通": 1.05, "稀有": 1.10, "鱼": 0.03, "空军": -0.01},
    "雷雨": {"普通": 0.90, "稀有": 1.35, "鱼": -0.03, "空军": 0.03},
    "大雾": {"普通": 0.95, "稀有": 1.25, "鱼": -0.01, "空军": 0.02},
    "大风": {"普通": 0.90, "稀有": 1.15, "鱼": -0.04, "空军": 0.05},
    "雪天": {"普通": 0.85, "稀有": 1.20, "鱼": -0.03, "空军": 0.02},
    "灵潮": {"普通": 0.80, "稀有": 1.60, "鱼": 0.04, "空军": -0.02},
}
_WEATHER_WEIGHT = [("晴朗", 22), ("多云", 22), ("小雨", 16), ("雷雨", 10),
                   ("大雾", 10), ("大风", 9), ("雪天", 8), ("灵潮", 3)]

# ============ 时段 ============
def time_period(now=None):
    """按小时返回当前时段。"""
    h = (now or datetime.now()).hour
    if 5 <= h < 8:
        return "清晨"
    if 8 <= h < 11:
        return "上午"
    if 11 <= h < 14:
        return "正午"
    if 14 <= h < 17:
        return "下午"
    if 17 <= h < 20:
        return "黄昏"
    if 20 <= h < 23:
        return "夜晚"
    return "深夜"


def current_weather():
    """当天的天气；用日期做种子，重启也不会变。"""
    today = today_str()
    rnd = random.Random(f"fishweather-{today}")
    names = [n for n, _ in _WEATHER_WEIGHT]
    weights = [w for _, w in _WEATHER_WEIGHT]
    return rnd.choices(names, weights=weights, k=1)[0]


# ============ 32 种鱼 ============
QUALITY_RANK = {"凡品": 1, "灵品": 2, "玄品": 3, "地品": 4,
                "天品": 5, "仙品": 6, "神品": 7}
QUALITY_ICON = {"凡品": "⚪", "灵品": "🔵", "玄品": "🟣", "地品": "🟠",
                "天品": "🔴", "仙品": "🌟", "神品": "👑"}

FISH = [
    {"名称": "小鲫鱼", "品质": "凡品", "货币": "铜币", "价": (1200, 2600), "权重": 220, "时段": (), "天气": ()},
    {"名称": "泥鳅", "品质": "凡品", "货币": "铜币", "价": (1500, 3000), "权重": 210, "时段": (), "天气": ()},
    {"名称": "白条鱼", "品质": "凡品", "货币": "铜币", "价": (1800, 3400), "权重": 200,
     "时段": ("上午", "正午", "下午"), "天气": ()},
    {"名称": "河虾", "品质": "凡品", "货币": "铜币", "价": (2000, 3800), "权重": 190,
     "时段": ("夜晚", "深夜"), "天气": ()},
    {"名称": "鲤鱼", "品质": "灵品", "货币": "铜币", "价": (6000, 12000), "权重": 60, "时段": (), "天气": ()},
    {"名称": "草鱼", "品质": "灵品", "货币": "铜币", "价": (8000, 15000), "权重": 55,
     "时段": ("清晨", "上午"), "天气": ()},
    {"名称": "黑鱼", "品质": "灵品", "货币": "铜币", "价": (9000, 18000), "权重": 50,
     "时段": ("夜晚", "深夜"), "天气": ()},
    {"名称": "鲈鱼", "品质": "灵品", "货币": "铜币", "价": (12000, 24000), "权重": 45,
     "时段": ("清晨", "黄昏"), "天气": ()},
    {"名称": "桂鱼", "品质": "玄品", "货币": "金币", "价": (20, 45), "权重": 16,
     "时段": ("清晨",), "天气": ()},
    {"名称": "鳗鱼", "品质": "玄品", "货币": "金币", "价": (30, 70), "权重": 15,
     "时段": ("深夜",), "天气": ()},
    {"名称": "锦鲤", "品质": "玄品", "货币": "金币", "价": (50, 110), "权重": 13,
     "时段": (), "天气": ("晴朗", "多云")},
    {"名称": "河豚", "品质": "玄品", "货币": "金币", "价": (60, 140), "权重": 12,
     "时段": (), "天气": ("小雨", "雷雨")},
    {"名称": "灵纹鱼", "品质": "地品", "货币": "下品灵石", "价": (15, 40), "权重": 4.0,
     "时段": (), "天气": ("大雾", "灵潮")},
    {"名称": "月光鱼", "品质": "地品", "货币": "下品灵石", "价": (30, 80), "权重": 3.5,
     "时段": ("夜晚", "深夜"), "天气": ()},
    {"名称": "赤焰鲤", "品质": "地品", "货币": "下品灵石", "价": (50, 120), "权重": 3.0,
     "时段": ("正午",), "天气": ("晴朗",)},
    {"名称": "玄冰鱼", "品质": "地品", "货币": "下品灵石", "价": (60, 150), "权重": 2.5,
     "时段": ("深夜",), "天气": ("雪天",)},
    {"名称": "龙须鱼", "品质": "天品", "货币": "钻石", "价": (8, 20), "权重": 0.8,
     "时段": (), "天气": ("雷雨",)},
    {"名称": "星辉鱼", "品质": "天品", "货币": "钻石", "价": (15, 40), "权重": 0.6,
     "时段": ("深夜",), "天气": ("大雾",)},
    {"名称": "九色锦鲤", "品质": "仙品", "货币": "钻石", "价": (60, 120), "权重": 0.15,
     "时段": ("黄昏",), "天气": ("灵潮",)},
    {"名称": "太虚龙鱼", "品质": "神品", "货币": "钻石", "价": (300, 500), "权重": 0.02,
     "时段": ("深夜",), "天气": ("灵潮",)},
    # —— 灵气 / 经验 / 高阶灵石鱼 ——
    {"名称": "清心鱼", "品质": "灵品", "货币": "灵气", "价": (60, 150), "权重": 48,
     "时段": (), "天气": ()},
    {"名称": "悟道鱼", "品质": "灵品", "货币": "经验", "价": (120, 280), "权重": 42,
     "时段": ("清晨",), "天气": ("大雾",)},
    {"名称": "聚灵鱼", "品质": "玄品", "货币": "灵气", "价": (250, 600), "权重": 11,
     "时段": (), "天气": ("灵潮",)},
    {"名称": "参悟鱼", "品质": "玄品", "货币": "经验", "价": (500, 1000), "权重": 10,
     "时段": ("深夜",), "天气": ("大雾",)},
    {"名称": "灵脉鱼", "品质": "地品", "货币": "灵气", "价": (800, 2000), "权重": 3.2,
     "时段": ("深夜",), "天气": ("灵潮",)},
    {"名称": "道韵鱼", "品质": "地品", "货币": "经验", "价": (1500, 3500), "权重": 2.8,
     "时段": ("清晨",), "天气": ("大雾",)},
    {"名称": "碧水灵鱼", "品质": "地品", "货币": "中品灵石", "价": (2, 6), "权重": 2.2,
     "时段": (), "天气": ("小雨", "雷雨")},
    {"名称": "紫府鱼", "品质": "天品", "货币": "灵气", "价": (4000, 9000), "权重": 0.6,
     "时段": ("深夜",), "天气": ("灵潮",)},
    {"名称": "星辰古鱼", "品质": "天品", "货币": "经验", "价": (6000, 15000), "权重": 0.55,
     "时段": ("夜晚", "深夜"), "天气": ("晴朗",)},
    {"名称": "天河灵鱼", "品质": "天品", "货币": "上品灵石", "价": (1, 3), "权重": 0.45,
     "时段": (), "天气": ("雷雨",)},
    {"名称": "太清灵鱼", "品质": "仙品", "货币": "灵气", "价": (15000, 40000), "权重": 0.12,
     "时段": ("清晨",), "天气": ("灵潮",)},
    {"名称": "大道鱼", "品质": "仙品", "货币": "经验", "价": (25000, 60000), "权重": 0.10,
     "时段": ("深夜",), "天气": ("大雾", "灵潮")},
]

# ============ 提示话术 ============
TRASH_LINES = [
    "👟 钓上来一只破鞋子……什么也没有",
    "🥾 一截烂木头，白高兴一场",
    "🪣 一只生锈的铁桶，卖不了钱",
    "🌿 一大团水草，缠在钩上扯了半天",
    "🦴 几根鱼骨头，鱼早跑了",
    "🗑️ 一袋垃圾，你默默扔回了岸边",
    "🧦 一只泡得发白的袜子……你决定洗手",
]
NOTHING_LINES = [
    "🌊 浮漂动了一下，提竿却空空如也",
    "💤 等了半天，鱼连个泡泡都没吐",
    "🍃 水面平静得像镜子，今天这条河不太给面子",
    "🪝 饵被啃掉了，鱼却没上钩",
    "🌫️ 水下一点动静都没有，你怀疑这里根本没鱼",
]

# ============ 钓鱼话术（按整场结果随机点评） ============
FISH_LEGEND_WORDS = [
    "这一竿下去，整条河的运气都被你钓上来了。",
    "钓到了这条鱼，足够让你的嘴巴歪成耐克。",
    "你怀疑自己不是在钓鱼，是在水里捞钻石。",
    "岸边的大爷看了半天，默默把鱼竿收了起来。",
    "这条鱼上岸的瞬间，天边好像响了一声。",
    "你不是来钓鱼的，你是来进货的。",
    "别说是鱼了，水里的龙王都想跟你签个合同。",
]
FISH_RARE_WORDS = [
    "手感不对，拉上来一看，果然不是凡物。",
    "你决定不告诉别人，这条鱼到底值多少钱。",
    "今天这条河，好像格外给你面子。",
    "鱼护里的光，差点把你眼睛晃到。",
    "这一竿，够你在群里吹到明天。",
]
FISH_NORMAL_WORDS = [
    "稳稳上鱼，今天的手感不错。",
    "鱼不大，但胜在来得勤。",
    "你熟练地摘钩、甩竿，一气呵成。",
    "旁边钓鱼佬的眼神开始不对劲了。",
    "这条鱼挣扎了三秒，然后认命了。",
    "你开始怀疑，这河里是不是开了个连锁店。",
    "不算爆护，但今晚的汤有着落了。",
]
FISH_CHEST_WORDS = [
    "鱼没钓到几条，水底的家当倒是被你捞了不少。",
    "你怀疑这河里有人搬家，而且搬得很急。",
    "这一竿不亏，钩子挂上来的比鱼值钱。",
    "收废品的大爷看了都直呼内行。",
    "别人钓鱼，你钓家当。",
]
FISH_MULTI_WORDS = [
    "这一波下来，鱼护都快装不下了。",
    "你不是在钓鱼，你是在清库存。",
    "鱼：今天这条河是待不下去了。",
    "手都甩酸了，鱼还在排队咬钩。",
    "建议先别走，这河里的鱼像是来赴宴的。",
]
FISH_TRASH_WORDS = [
    "一竿一个惊喜，虽然惊喜都不太想要。",
    "你开始认真考虑转行去捡垃圾。",
    "河神今天可能心情不好。",
    "钓鱼嘛，重在参与，你这样安慰自己。",
    "再钓两竿，说不定能凑齐一套家具。",
]
FISH_NOTHING_WORDS = [
    "水面平静得像在嘲笑你。",
    "你钓的不是鱼，是耐心。",
    "鱼可能去开会了，一条都没来。",
    "这一竿，钓上来一口新鲜的空气。",
    "你和水面僵持了很久，谁也没先开口。",
]
FISH_MIXED_WORDS = [
    "有鱼有垃圾，这才是真实的钓鱼人生。",
    "今天的收获很杂，但总算没有空军。",
    "一半是海味，一半是环卫。",
]


def fish_flavor(counts, best_rank, chest_n):
    """按整场渔获挑选一句钓鱼话术。"""
    if best_rank >= 6:
        pool = FISH_LEGEND_WORDS
    elif best_rank == 5:
        pool = FISH_RARE_WORDS
    elif chest_n:
        pool = FISH_CHEST_WORDS
    elif counts["fish"] >= 5:
        pool = FISH_MULTI_WORDS
    elif counts["fish"] > 0:
        pool = FISH_NORMAL_WORDS
    elif counts["trash"] and counts["nothing"]:
        pool = FISH_MIXED_WORDS
    elif counts["trash"]:
        pool = FISH_TRASH_WORDS
    else:
        pool = FISH_NOTHING_WORDS
    return random.choice(pool)


def _bait_aliases():
    """鱼饵简称：普通鱼饵/普通饵/普通 都能指向普通鱼饵。"""
    m = {}
    for name in BAIT_ORDER:
        m[name] = name
        if name.endswith("鱼饵"):
            m[name[:-2]] = name
            m[name[:-2] + "饵"] = name
        elif name.endswith("饵"):
            m[name[:-1]] = name
            m[name[:-1] + "鱼饵"] = name
    return m


BAIT_ALIAS = _bait_aliases()


def random_bait(rnd=None, tier_bonus=1):
    """按稀有度加权随机一种鱼饵，供开宝箱/抽灵宠的附带奖励使用。"""
    rnd = rnd or random
    base = [50, 25, 12, 6, 3, 2, 1.5, 0.5]
    weights = [max(0.2, w * (1 + tier_bonus * i * 0.12))
               for i, w in enumerate(base)]
    return rnd.choices(BAIT_ORDER, weights=weights, k=1)[0]


FISH_HOURLY_LIMIT = 10      # 每人每小时最多钓鱼次数（整点刷新）


def _hour_key():
    """当前小时标识，用于整点重置钓鱼次数。"""
    return datetime.now().strftime("%Y-%m-%d %H")


def _hour_used(user):
    """本小时已钓鱼次数；跨小时自动归零。"""
    if user.get("钓鱼小时") != _hour_key():
        return 0
    return int(user.get("本小时钓鱼", 0) or 0)


def _bump_hour(user, n):
    key = _hour_key()
    if user.get("钓鱼小时") != key:
        user["钓鱼小时"] = key
        user["本小时钓鱼"] = 0
    user["本小时钓鱼"] = int(user.get("本小时钓鱼", 0) or 0) + n


def _ensure_fishing(user):
    """给首次进入钓鱼系统的玩家发新手鱼竿和 10 个普通鱼饵。

    Returns:
        是否有改动（调用方按需落盘，避免只查看面板也写数据库）。
    """
    changed = False
    if "鱼竿" not in user:
        user["鱼竿"] = "普通鱼竿"
        if not isinstance(user.get("鱼饵"), dict):
            user["鱼饵"] = {"普通鱼饵": 10}
        changed = True
    elif not isinstance(user.get("鱼饵"), dict):
        user["鱼饵"] = {}
        changed = True
    if user.get("鱼竿") not in RODS:
        user["鱼竿"] = "普通鱼竿"
        changed = True
    return changed


def _bait_count(user, name):
    """安全读取某鱼饵数量，脏数据按 0 处理。"""
    bag = user.get("鱼饵")
    if not isinstance(bag, dict):
        return 0
    try:
        return max(0, int(bag.get(name, 0) or 0))
    except (TypeError, ValueError):
        return 0


def _bait_total(user):
    return sum(_bait_count(user, n) for n in BAIT_ORDER)


def _take_bait(user, prefer=None):
    """取出一个鱼饵，返回 (名称, 剩余总数)；没有饵返回 (None, 0)。

    prefer 指定时只消耗该鱼饵（指定饵用完了就返回 None）。
    """
    bag = user.get("鱼饵")
    if not isinstance(bag, dict):
        bag = {}
        user["鱼饵"] = bag
    if prefer:
        n = _bait_count(user, prefer)
        if n <= 0:
            return None, _bait_total(user)
        bag[prefer] = n - 1
        return prefer, _bait_total(user)
    for name in BAIT_ORDER:
        n = _bait_count(user, name)
        if n > 0:
            bag[name] = n - 1
            return name, _bait_total(user)
    return None, 0


def _bait_text(user):
    parts = [f"{n}×{_bait_count(user, n)}" for n in BAIT_ORDER
             if _bait_count(user, n) > 0]
    return "、".join(parts) if parts else "（空）"


def _luck(user):
    """今日运势的运气值（-20~+20），没看运势按 0 算。"""
    if user.get("今日运势日期") != today_str():
        return 0
    fortune = user.get("今日运势")
    if not isinstance(fortune, dict):
        return 0
    try:
        return int(fortune.get("运气值", 0))
    except (TypeError, ValueError):
        return 0


def _rod_bonus(name):
    return float((RODS.get(name) or RODS["普通鱼竿"])["加成"])


def _fish_weight(f, period, weather, rod, bait, luck, pet_bonus=0.0):
    w = float(f["权重"])
    times = f.get("时段") or ()
    if times:
        w *= 2.0 if period in times else 0.45
    weathers = f.get("天气") or ()
    if weathers:
        w *= 2.2 if weather in weathers else 0.5
    rank = QUALITY_RANK[f["品质"]]
    w *= 1 + _rod_bonus(rod) * rank
    bait_cfg = BAITS.get(bait) or BAITS["普通鱼饵"]
    w *= 1 + float(bait_cfg["加成"]) * rank
    w *= max(0.2, 1 + (luck / 20) * 0.10 * (rank - 1))
    wx = WEATHERS.get(weather) or WEATHERS["多云"]
    w *= wx["稀有"] if rank >= 3 else wx["普通"]
    # 携带灵宠：品质越高越容易上钩
    if pet_bonus and rank >= 3:
        w *= 1 + pet_bonus * rank
    return max(0.0, w)


CHESTS = [("宝箱", 55), ("精致宝箱", 28), ("传说宝箱", 13), ("神话宝箱", 4)]
_CHEST_QUALITY = {"宝箱": "灵品", "精致宝箱": "玄品",
                  "传说宝箱": "地品", "神话宝箱": "仙品"}


def _roll_chest(bait_tier):
    weights = []
    for i, (name, base) in enumerate(CHESTS):
        bonus = 1 + (bait_tier - 1) * 0.10 * i
        weights.append(base * bonus)
    return random.choices([n for n, _ in CHESTS], weights=weights, k=1)[0]


def _catch_once(user, period, weather, luck, bait=None):
    """抛一竿，返回 (类型, 结果 dict)。

    类型：fish / chest / trash / nothing
    """
    rod = user.get("鱼竿") or "普通鱼竿"
    bait = bait or "普通鱼饵"
    rod_tier = int((RODS.get(rod) or RODS["普通鱼竿"])["阶"])
    bait_tier = int((BAITS.get(bait) or BAITS["普通鱼饵"])["阶"])
    wx = WEATHERS.get(weather) or WEATHERS["多云"]

    skill = min(0.15, (rod_tier - 1) * 0.012 + (bait_tier - 1) * 0.010)
    # 天气的「鱼」「空军」直接调节上鱼率，空军越高上鱼率越低
    fish_p = 0.60 + skill * 1.2 + wx["鱼"] - wx["空军"]
    fish_p = min(0.86, max(0.30, fish_p))
    chest_p = 0.02 + skill * 0.10 + max(0, luck) * 0.0005
    trash_p = max(0.08, 0.20 - skill * 0.6)
    # 四类概率总和最多 97%，保证顶级装备下也保留少量「空军」
    total_p = fish_p + chest_p + trash_p
    if total_p > 0.97:
        scale = 0.97 / total_p
        fish_p *= scale
        chest_p *= scale
        trash_p *= scale

    r = random.random()
    if r < fish_p:
        from plugins.pet import pet_carry_bonus  # 局部导入，避免模块循环
        pet_bonus = pet_carry_bonus(user)
        pool = [(f, _fish_weight(f, period, weather, rod, bait, luck, pet_bonus))
                for f in FISH]
        pool = [(f, w) for f, w in pool if w > 0]
        fish = random.choices([f for f, _ in pool], weights=[w for _, w in pool], k=1)[0]
        lo, hi = fish["价"]
        amount = random.randint(int(lo), int(hi))
        return "fish", {"鱼": fish, "数量": amount}
    if r < fish_p + chest_p:
        return "chest", {"宝箱": _roll_chest(bait_tier)}
    if r < fish_p + chest_p + trash_p:
        return "trash", {"话": random.choice(TRASH_LINES)}
    return "nothing", {"话": random.choice(NOTHING_LINES)}


def _add(user, currency, amount):
    user[currency] = int(user.get(currency, 0) or 0) + int(amount)


# ============ 今日货架 ============
def _fish_shop(group_key):
    """5 个货架：2 个鱼竿架（当天共 2~10 根，先到先得）+ 3 个鱼饵架（不限量）。"""
    today = today_str()
    cfg = group_config.setdefault(str(group_key), {})
    store = cfg.get("钓鱼商店")
    if (isinstance(store, dict) and store.get("日期") == today
            and store.get("版本") == 2):
        return store

    rnd = random.Random(f"fishshop-{group_key}-{today}")
    rod_pool = [n for n in ROD_ORDER if n != "普通鱼竿"]
    # 当天鱼竿共 2~10 根，同名合并成库存，先到先得
    total_rods = rnd.randint(2, 10)
    picked = [rnd.choice(rod_pool) for _ in range(total_rods)]
    if len(set(picked)) < 2:
        picked[0] = rnd.choice([n for n in rod_pool if n != picked[0]])
    counts = {}
    for name in picked:
        counts[name] = counts.get(name, 0) + 1
    rod_goods = []
    for name, stock in counts.items():
        base = RODS[name]["价格"]
        price = max(1, int(round(base * rnd.uniform(0.85, 1.15))))
        rod_goods.append({"名称": name, "价格": price, "库存": stock})
    rnd.shuffle(rod_goods)
    cut = rnd.randint(1, len(rod_goods) - 1)
    shelves = [
        {"类型": "鱼竿", "商品": rod_goods[:cut]},
        {"类型": "鱼竿", "商品": rod_goods[cut:]},
    ]

    bait_names = list(BAIT_ORDER)
    rnd.shuffle(bait_names)
    for name in bait_names[:3]:
        base = BAITS[name]["价格"]
        price = max(1, int(round(base * rnd.uniform(0.85, 1.15))))
        shelves.append({"类型": "鱼饵", "商品": [{
            "名称": name, "价格": price}]})

    store = {"版本": 2, "日期": today, "货架": shelves}
    cfg["钓鱼商店"] = store
    save_group(group_config)
    return store


def _shop_items(store):
    """把货架拍平成可购买的序号列表。"""
    items = []
    for shelf_no, shelf in enumerate(store.get("货架") or [], 1):
        for pos, it in enumerate(shelf.get("商品") or []):
            name = str(it.get("名称") or "")
            if shelf.get("类型") == "鱼竿" and name not in RODS:
                continue
            if shelf.get("类型") == "鱼饵" and name not in BAITS:
                continue
            row = dict(it)
            row["类型"] = shelf["类型"]
            row["货架"] = shelf_no
            row["位置"] = pos
            items.append(row)
    return items


# ============ 钓鱼面板（含今日货架） ============
@zc_command("钓鱼系统", "钓鱼面板", "钓鱼中心", "钓鱼商店", "鱼具商店", "鱼竿商店")
async def fishing_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    if _ensure_fishing(user):
        save_data(user_data)

    now = datetime.now()
    period = time_period(now)
    weather = current_weather()
    items = _shop_items(_fish_shop(group_key))
    rod = user.get("鱼竿") or "普通鱼竿"
    rod_cfg = RODS.get(rod) or RODS["普通鱼竿"]
    cur_tier = int(rod_cfg["阶"])

    shop_lines = []
    for idx, it in enumerate(items, 1):
        name = it["名称"]
        if it["类型"] == "鱼竿":
            tier = int(RODS[name]["阶"])
            tip = "（高于手中）" if tier > cur_tier else "（不如手中）"
            stock = int(it.get("库存", 0) or 0)
            stock_tip = f"　剩余 {stock} 根" if stock > 0 else "　已售罄"
            shop_lines.append(f"  {idx}. {name}（{tier}阶）　{int(it['价格']):,} 金币{tip}{stock_tip}")
        else:
            shop_lines.append(f"  {idx}. {name}　{int(it['价格']):,} 金币/个（不限量）")

    lines = [
        qq_t("钓鱼系统"),
        "",
        f"🌤 今日天气：{weather}",
        f"🕗 当前时间：{now:%H:%M}（{period}）",
        "🏪 今日货架：",
        *shop_lines,
        "",
        f"💰 你的金币：{int(user.get('金币', 0) or 0):,}",
        f"🎣 手中鱼竿：{rod}（{cur_tier} 阶）",
        f"🪱 鱼饵：{_bait_text(user)}",
        f"⏳ 本小时剩余：{max(0, FISH_HOURLY_LIMIT - _hour_used(user))} 竿"
        f"（每满 {FISH_HOURLY_LIMIT} 竿，整点刷新）",
        "",
        qq_f(),
        "💡 钓鱼：抛一竿，消耗 1 个鱼饵（默认从最低级鱼饵开始用）",
        "💡 钓鱼 <次数> <鱼饵>",
        "💡 买鱼竿 <序号>｜买鱼饵 <序号> <数量>",
    ]
    return "\n".join(lines)


@zc_command("我的鱼竿", "鱼竿")
async def my_rod(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_fishing(user)
    rod = user.get("鱼竿") or "普通鱼竿"
    cur_tier = int(RODS.get(rod, RODS["普通鱼竿"])["阶"])
    gold = int(user.get("金币", 0) or 0)
    shop_rods = {}
    for it in _shop_items(_fish_shop(group_key)):
        if it["类型"] == "鱼竿":
            shop_rods[it["名称"]] = (int(it["价格"]), int(it.get("库存", 0) or 0))
    lines = [qq_t("我的鱼竿"), f"🎣 当前：{rod}（{cur_tier} 阶）", f"💰 金币：{gold:,}", ""]
    for name in ROD_ORDER:
        cfg = RODS[name]
        tier = int(cfg["阶"])
        if name == rod:
            tag = "👉 使用中"
        elif tier < cur_tier:
            tag = "— 低阶（已替换）"
        elif name not in shop_rods:
            tag = "🔒 今日未上架"
        else:
            price, stock = shop_rods[name]
            if stock <= 0:
                tag = "🎣 今日货架已售罄"
            else:
                pay = "买得起" if gold >= price else "金币不足"
                tag = f"💰 {price:,}（今日剩 {stock} 根，{pay}）"
        lines.append(f"{name}（{tier} 阶）加成 +{cfg['加成'] * 100:.0f}%　{tag}")
    lines.append("")
    lines.append("只能更换成更高阶，且只能买今日货架上还有库存的")
    lines.append("购买用【买鱼竿 <序号>】，鱼竿货架先到先得")
    lines.append(qq_f())
    return "\n".join(lines)


@zc_command("我的鱼饵", "鱼饵")
async def my_bait(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_fishing(user)
    lines = [qq_t("我的鱼饵")]
    bag = user.get("鱼饵") or {}
    total = 0
    for name in BAIT_ORDER:
        n = int(bag.get(name, 0) or 0)
        if n <= 0:
            continue
        total += n
        lines.append(f"· {name}（{BAITS[name]['阶']}阶）×{n}")
    if total <= 0:
        lines.append("（空）发【钓鱼系统】补充鱼饵")
    lines.append(f"\n合计：{total} 个｜钓鱼时默认优先消耗最低级鱼饵")
    lines.append(qq_f())
    return "\n".join(lines)


@zz_command(r"^买鱼竿\s*(\d+)$")
async def buy_rod(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_fishing(user)
    idx = int(ctx.match.group(1))

    store = _fish_shop(group_key)
    items = _shop_items(store)
    if idx < 1 or idx > len(items):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有第 {idx} 号商品\n💡 发【钓鱼系统】查看今日货架"}}]
    it = items[idx - 1]
    if it["类型"] != "鱼竿":
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n第 {idx} 号是鱼饵，请用【买鱼饵 {idx} 数量】"}}]

    name = it["名称"]
    cur = user.get("鱼竿") or "普通鱼竿"
    new_tier = int(RODS[name]["阶"])
    cur_tier = int((RODS.get(cur) or RODS["普通鱼竿"])["阶"])
    if new_tier <= cur_tier:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "这个钓鱼竿不如你手里拿的好使.."}}]

    stock = int(it.get("库存", 0) or 0)
    if stock <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n这个鱼竿今天已经卖完了\n💡 明天 0 点刷新货架"}}]

    cost = int(it["价格"])
    have = int(user.get("金币", 0) or 0)
    if have < cost:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n金币不够：需要 {cost:,}，你只有 {have:,}"}}]

    # 库存写回群货架（_shop_items 返回的是副本）
    goods = store["货架"][it["货架"] - 1]["商品"]
    goods[it["位置"]]["库存"] = stock - 1
    save_group(group_config)
    user["金币"] = have - cost
    user["鱼竿"] = name
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🎣 换上了 {name}（{new_tier} 阶），花费 {cost:,} 金币\n"
                f"旧鱼竿 {cur} 已替换\n"
                f"今日货架剩余 {stock - 1} 根\n"
                f"💡 加成 +{RODS[name]['加成'] * 100:.0f}%，稀有鱼更容易上钩")}}]


@zz_command(r"^买鱼饵\s*(\d+)(?:\s*(\d+))?$")
async def buy_bait(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_fishing(user)
    idx = int(ctx.match.group(1))
    num = max(1, int(ctx.match.group(2) or 1))

    store = _fish_shop(group_key)
    items = _shop_items(store)
    if idx < 1 or idx > len(items):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有第 {idx} 号商品\n💡 发【钓鱼系统】查看今日货架"}}]
    it = items[idx - 1]
    if it["类型"] != "鱼饵":
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n第 {idx} 号是鱼竿，请用【买鱼竿 {idx}】"}}]

    name = it["名称"]
    cost = int(it["价格"]) * num
    have = int(user.get("金币", 0) or 0)
    if have < cost:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n金币不够：需要 {cost:,}，你只有 {have:,}"}}]

    user["金币"] = have - cost
    bag = user.setdefault("鱼饵", {})
    bag[name] = int(bag.get(name, 0) or 0) + num
    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n🪱 买到 {name} ×{num}，花费 {cost:,} 金币\n"
                f"当前鱼饵：{_bait_text(user)}")}}]


# ============ 钓鱼 ============
@zz_command(r"^(?:钓鱼|去钓鱼|钓一竿)(?:\s*(\d+))?(?:\s*(\S+))?$")
async def go_fishing(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    _ensure_fishing(user)

    bait_raw = ctx.match.group(2) if ctx.match else None
    fixed_bait = None
    if bait_raw:
        fixed_bait = BAIT_ALIAS.get(bait_raw)
        if not fixed_bait:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n没有【{bait_raw}】这种鱼饵\n"
                        f"可用：{'、'.join(BAIT_ORDER)}")}}]
        if _bait_count(user, fixed_bait) <= 0:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": (
                        f"\n你的 {fixed_bait} 用完了\n"
                        f"💡 发【钓鱼系统】补货，或直接发【钓鱼】默认用最低级鱼饵")}}]

    if _bait_total(user) <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n🪱 你已经没有鱼饵了\n"
                    "💡 发【钓鱼系统】买点鱼饵再来")}}]

    n = max(1, min(10, int(ctx.match.group(1) or 1)))
    n = min(n, _bait_total(user))
    left_hour = FISH_HOURLY_LIMIT - _hour_used(user)
    if left_hour <= 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    f"\n⏳ 本小时已经钓了 {FISH_HOURLY_LIMIT} 竿\n"
                    "整点报时后次数刷新，先歇一会儿吧")}}]
    n = min(n, left_hour)
    now = datetime.now()
    period = time_period(now)
    weather = current_weather()
    luck = _luck(user)

    used = {}
    lines = []
    best_rank = 0
    chest_n = 0
    counts = {"fish": 0, "trash": 0, "nothing": 0}
    entries = []      # 卡片用：每竿的渔获（鱼/宝箱）
    best_entry = None  # 卡片用：品质最高的那条鱼

    for _ in range(n):
        bait, _left = _take_bait(user, fixed_bait)
        if not bait:
            break
        used[bait] = used.get(bait, 0) + 1
        bump_ach(user, "钓鱼次数")
        kind, res = _catch_once(user, period, weather, luck, bait)
        if kind == "fish":
            f = res["鱼"]
            cur = f["货币"]
            # 鱼饵加成直接乘在卖价上，高级饵才真正值钱
            bait_bonus = float((BAITS.get(bait) or BAITS["普通鱼饵"])["加成"])
            amount = max(1, int(round(res["数量"] * (1 + bait_bonus))))
            if cur == "经验":
                # 走统一加经验，享受双倍经验增益
                amount = gain_exp(user, amount)
            else:
                _add(user, cur, amount)
            counts["fish"] += 1
            best_rank = max(best_rank, QUALITY_RANK.get(f["品质"], 1))
            lines.append(f"🐟 {QUALITY_ICON[f['品质']]} {f['名称']}（{f['品质']}）"
                         f" → {cur} +{amount:,}")
            entries.append({"名称": f["名称"], "品质": f["品质"],
                            "收益": f"{cur} +{amount:,}"})
            if best_entry is None or QUALITY_RANK[f["品质"]] > QUALITY_RANK[best_entry["品质"]]:
                best_entry = {"名称": f["名称"], "品质": f["品质"],
                              "收益": f"{cur} +{amount:,}", "序": QUALITY_RANK[f["品质"]]}
            if f["名称"] == "太虚龙鱼":
                bump_ach(user, "太虚龙鱼")
        elif kind == "chest":
            name = res["宝箱"]
            user[name] = int(user.get(name, 0) or 0) + 1
            chest_n += 1
            bump_ach(user, "钓鱼宝箱")
            lines.append(f"🎁 捞到 {name} ×1")
            entries.append({"名称": f"🎁 {name}", "品质": _CHEST_QUALITY.get(name, "玄品"),
                            "收益": "物品 +1"})
        elif kind == "trash":
            counts["trash"] += 1
            lines.append(res["话"])
        else:
            counts["nothing"] += 1
            lines.append(res["话"])

    cast_n = sum(used.values())
    _bump_hour(user, cast_n)
    # 每日任务仍按【今日钓鱼】计数
    today = today_str()
    if user.get("钓鱼日期") != today:
        user["钓鱼日期"] = today
        user["今日钓鱼"] = 0
    user["今日钓鱼"] = int(user.get("今日钓鱼", 0) or 0) + cast_n
    task_msgs = []
    if cast_n > 0:
        for _m in (try_complete_task(user, "钓鱼", "铜币", 60),
                   bump_newbie_task(user, "钓鱼", cast_n),
                   bump_week(user, "钓鱼", cast_n)):
            if _m:
                task_msgs.append(_m)
    # 携带灵宠帮忙诱鱼（出稀有鱼时）：60% 亲密 +1
    if best_rank >= 3:
        try:
            from plugins.pet import pet_bond_roll
            pet_bond_roll(user, "携带")
        except Exception:
            pass
    save_data(user_data)

    used_text = "、".join(f"{k}×{v}" for k, v in used.items())
    out = [f"🪱 本次用饵：{used_text}"]
    out.extend(lines)
    flavor = fish_flavor(counts, best_rank, chest_n)
    out.append(flavor)
    out.extend(task_msgs)
    out.append(f"⏳ 本小时剩余 {max(0, FISH_HOURLY_LIMIT - _hour_used(user))} 竿")
    out.append(f"🪱 剩余鱼饵：{_bait_text(user)}")

    # 出图规则：地品以上出货用特写卡；玄品/宝箱/一次 3 条以上用战报卡
    left_hour = max(0, FISH_HOURLY_LIMIT - _hour_used(user))
    text = "\n".join(out)
    if cast_n <= 0:
        return text

    if best_entry and best_entry["序"] >= 4:
        # 天品以上单独一套「重货」点评，别和地品共用一句
        if best_entry["序"] >= 6:
            comment = random.choice([
                "这一竿落下去，连风都停了半拍。",
                "水面没有涟漪，只有一道光从深处升上来。",
                "竿身在颤，你听见了不属于这片水的回响。",
            ])
        elif best_entry["序"] == 5:
            comment = random.choice([
                "鱼线绷成一条直线，整片湖都在往你这边沉。",
                "这种货色，老钓客一辈子也见不到两次。",
            ])
        else:
            comment = flavor
        payload = {"名称": best_entry["名称"], "品质": best_entry["品质"],
                   "收益": best_entry["收益"], "天气": weather, "时段": period,
                   "鱼竿": user.get("鱼竿") or "普通鱼竿", "点评": comment}
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n" + text}},
                {"type": "image", "data": {"fish_drop": payload}}]

    if best_rank >= 3 or chest_n or counts["fish"] >= 5:
        total = {}
        for entry in entries:
            cur, _, amount = entry["收益"].rpartition(" +")
            total[cur] = total.get(cur, 0) + int(amount.replace(",", "") or 0)
        summary = "　".join(f"{k} +{v:,}" for k, v in total.items())
        payload = {"日期": today, "时间": period, "天气": weather,
                   "用饵": used_text, "剩余": left_hour,
                   "条目": entries, "汇总": summary or "无收益", "点评": flavor}
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n" + text}},
                {"type": "image", "data": {"fish_card": payload}}]

    return text
