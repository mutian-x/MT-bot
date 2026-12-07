# -*- coding: utf-8 -*-
"""节日系统：节日 API + 本地节日表 + 节日加成

节日签到额外奖励、节日商店更低折扣。
优先用外部节假日 API（timor.tech）判断当天是否节日：
  · 每天首次检查时请求一次，成功结果落盘缓存；
  · API 不可用 / 当天没有缓存时，回退到本地节日表。
"""
import json
import os
import urllib.request
from datetime import date, timedelta

HOLIDAY_API = "https://timor.tech/api/holiday/info/{}"
HOLIDAY_API_TIMEOUT = 4
_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# 当天 API 结果的内存缓存：{"date": "2026-11-15", "ok": true, "name": "国庆节"}
_api_mem = {}

# 节日表：(月, 日) → (节日名, 持续天数)
# 持续天数：从节日当天起连续几天算节假日
# 这是全项目唯一的节日表：商店折扣、签到加成、整点报时都读这里
FESTIVALS = {
    (1, 1): ("元旦", 2),
    (2, 14): ("情人节", 1),
    (3, 8): ("妇女节", 1),
    (3, 12): ("植树节", 1),
    (4, 1): ("愚人节", 1),
    (4, 4): ("清明节", 1),
    (5, 1): ("劳动节", 3),
    (5, 4): ("青年节", 1),
    (6, 1): ("儿童节", 1),
    (7, 1): ("建党节", 1),
    (8, 1): ("建军节", 1),
    (9, 10): ("教师节", 1),
    (10, 1): ("国庆节", 7),
    (10, 31): ("万圣夜", 1),
    (11, 11): ("光棍节", 1),
    (12, 24): ("平安夜", 1),
    (12, 25): ("圣诞节", 1),
}

# 星期类节日：(月, 星期几(0=周一), 最小日, 最大日, 名称)
WEEKDAY_FESTIVALS = [
    (5, 6, 8, 14, "母亲节"),     # 5 月第二个星期日
    (6, 6, 15, 21, "父亲节"),    # 6 月第三个星期日
    (11, 3, 22, 28, "感恩节"),   # 11 月第四个星期四
]

# 春节档：简单用 2 月 10 日起算一周（真实农历每年不同，但公历近似足够）
SPRING_FESTIVAL_BASE = (2, 10)  # 春节档起点
SPRING_FESTIVAL_DAYS = 7        # 春节档持续天数

# 节日商店折扣偏移（基准概率 → 节日概率）
# 基准：[5% 0.5折, 15% 0.7折, 30% 0.8折, 25% 0.9折, 25% 原价]
# 节日：[20% 0.5折, 25% 0.7折, 25% 0.8折, 15% 0.9折, 15% 原价]
FESTIVAL_SHOP_DISCOUNT = (0.20, 0.25, 0.25, 0.15, 0.15)


def _api_cache_path():
    """缓存文件路径：打包后在 exe 旁边的 data 目录"""
    try:
        import bot
        base = getattr(bot, "BASE_DIR", "") or getattr(bot, "DATA_DIR", "")
    except Exception:
        base = ""
    if not base:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "data", "festival_api.json")


def _load_api_cache():
    """读取落盘的 API 结果（只保留当天有效的）"""
    global _api_mem
    if _api_mem:
        return _api_mem
    try:
        with open(_api_cache_path(), "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and data.get("date"):
            _api_mem = data
    except Exception:
        pass
    return _api_mem


def _parse_holiday(data):
    """从 API 返回里取出节日名（非节日返回空串）"""
    holiday = data.get("holiday") or {}
    kind = data.get("type") or {}
    if holiday.get("holiday"):
        return str(holiday.get("name") or "")
    # type: 0 工作日 / 1 周末 / 2 节日 / 3 调休
    try:
        if int(kind.get("type") or 0) == 2:
            return str(kind.get("name") or "")
    except Exception:
        pass
    return ""


def refresh_holiday_cache(today=None):
    """请求节日 API 并缓存（同步，失败静默返回空串）"""
    global _api_mem
    if today is None:
        today = date.today()
    key = today.isoformat()
    cached = _load_api_cache()
    if cached.get("date") == key and cached.get("ok"):
        return cached.get("name", "")
    try:
        req = urllib.request.Request(
            HOLIDAY_API.format(key), headers={"User-Agent": _UA})
        with urllib.request.urlopen(req, timeout=HOLIDAY_API_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
        name = _parse_holiday(json.loads(raw))
    except Exception:
        return ""
    _api_mem = {"date": key, "ok": True, "name": name}
    try:
        path = _api_cache_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(_api_mem, f, ensure_ascii=False)
    except Exception:
        pass
    return name


async def refresh_holiday_cache_async(today=None):
    """异步版：不阻塞消息处理"""
    import asyncio
    return await asyncio.to_thread(refresh_holiday_cache, today)


def api_festival_of(today=None):
    """当天 API 判定的节日名（没有缓存 / 非节日返回空串）"""
    if today is None:
        today = date.today()
    cached = _load_api_cache()
    if cached.get("date") == today.isoformat() and cached.get("ok"):
        return cached.get("name", "")
    return ""


def festival_of(today=None):
    """返回当天的节日名，没有就返回空串（整点报时 / 商店 / 签到共用）

    当天有 API 缓存时以 API 为准（更准，含调休/临时节日），
    否则回退本地节日表。
    """
    if today is None:
        today = date.today()
    api_name = api_festival_of(today)
    if _load_api_cache().get("date") == today.isoformat():
        return api_name
    for (fm, fd), (name, days) in FESTIVALS.items():
        base = date(today.year, fm, fd)
        if base <= today < base + timedelta(days=days):
            return name
    # 春节档特例
    sf = date(today.year, SPRING_FESTIVAL_BASE[0], SPRING_FESTIVAL_BASE[1])
    if sf <= today < sf + timedelta(days=SPRING_FESTIVAL_DAYS):
        return "春节"
    # 星期类节日
    for month, weekday, day_min, day_max, name in WEEKDAY_FESTIVALS:
        if (today.month == month and today.weekday() == weekday
                and day_min <= today.day <= day_max):
            return name
    return ""


def get_festival(today=None):
    """返回今天的节日名（如果是节日），否则返回 None"""
    return festival_of(today) or None
