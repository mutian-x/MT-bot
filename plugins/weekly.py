"""周任务池：每周抽 4 条（1 简单 / 2 中等 / 1 较难），由 bot.py 的老周任务系统计数与发奖。

为什么要这个文件：
- 原来 `bot.py::WEEK_TASKS` 是 7 条固定任务、每周都一样，玩久了没变化；
- 现在改成「20 条池子按 ISO 周抽签」，同周所有人看到同一组（用周号当随机种子，不用落盘）；
- 计数仍然走 `bot.bump_week(user, "签到")` 这一套，所以各系统不用改，只要指标名对得上。

指标名必须与 `bump_week` 的调用处一致：发言 / 签到 / 抽奖 / 赠送 / PVP / 钓鱼 / 收获。
"""
from __future__ import annotations

import datetime as _dt

EASY, MID, HARD = "简单", "中等", "较难"

# 20 条池子：同一指标 + 不同目标值 = 不同难度，避免新增计数点
TASK_POOL = [
    {"名称": "签到", "目标": 3, "难度": EASY, "奖励": "铜币 +300"},
    {"名称": "发言", "目标": 15, "难度": EASY, "奖励": "铜币 +300"},
    {"名称": "钓鱼", "目标": 5, "难度": EASY, "奖励": "铜币 +300"},
    {"名称": "收获", "目标": 2, "难度": EASY, "奖励": "铜币 +300"},
    {"名称": "抽奖", "目标": 5, "难度": EASY, "奖励": "铜币 +300"},
    {"名称": "赠送", "目标": 2, "难度": EASY, "奖励": "铜币 +400"},
    {"名称": "PVP", "目标": 2, "难度": EASY, "奖励": "铜币 +400"},
    {"名称": "发言", "目标": 40, "难度": EASY, "奖励": "金币 +40"},

    {"名称": "签到", "目标": 6, "难度": MID, "奖励": "金币 +60"},
    {"名称": "发言", "目标": 80, "难度": MID, "奖励": "金币 +60"},
    {"名称": "钓鱼", "目标": 15, "难度": MID, "奖励": "金币 +60"},
    {"名称": "PVP", "目标": 5, "难度": MID, "奖励": "金币 +80"},
    {"名称": "抽奖", "目标": 15, "难度": MID, "奖励": "金币 +80"},
    {"名称": "收获", "目标": 6, "难度": MID, "奖励": "钻石 +2"},
    {"名称": "赠送", "目标": 6, "难度": MID, "奖励": "钻石 +2"},
    {"名称": "签到", "目标": 7, "难度": MID, "奖励": "钻石 +3"},

    {"名称": "发言", "目标": 150, "难度": HARD, "奖励": "钻石 +8 + 灵宠令 ×1"},
    {"名称": "钓鱼", "目标": 40, "难度": HARD, "奖励": "钻石 +8 + 精致宝箱 ×1"},
    {"名称": "PVP", "目标": 12, "难度": HARD, "奖励": "钻石 +8 + 段位保护卡 ×1"},
    {"名称": "抽奖", "目标": 30, "难度": HARD, "奖励": "钻石 +10"},
]


def week_tag(day=None) -> str:
    d = day or _dt.date.today()
    iso = d.isocalendar()
    return f"{iso[0]}-W{iso[1]:02d}"


def weekly_tasks(tag: str | None = None) -> list[dict]:
    """本周 4 条任务（1 简单 / 2 中等 / 1 较难），同周固定、同类不重复指标"""
    import random
    tag = tag or week_tag()
    rnd = random.Random(f"weekly-{tag}")
    out, used = [], set()
    for level, count in ((EASY, 1), (MID, 2), (HARD, 1)):
        pool = [t for t in TASK_POOL if t["难度"] == level and t["名称"] not in used]
        for t in rnd.sample(pool, min(count, len(pool))):
            used.add(t["名称"])
            out.append(dict(t))
    return out


def bot_week_tasks(tag: str | None = None):
    """给 bot.py 的周任务系统用：[(名称, 目标, 奖励字典), ...]"""
    def _rewards(reward: str) -> dict:
        out = {}

        def _num(seg: str) -> int:
            return int("".join(ch for ch in seg if ch.isdigit()) or 0)

        for label in ("铜币", "金币", "钻石"):
            if label in reward:
                out[label] = _num(reward.split(label)[1])
        if "灵宠令" in reward:
            out["灵宠令"] = 1
        if "宝箱" in reward:
            out["精致宝箱"] = 1
        if "段位保护卡" in reward:
            out["段位保护卡"] = 1
        return out or {"铜币": 200}

    return [(t["名称"], int(t["目标"]), _rewards(t["奖励"]))
            for t in weekly_tasks(tag)]


def is_rest_day(today=None) -> bool:
    """周日 或 节假日 → 当天签到 / 每日任务经验 ×2"""
    d = today or _dt.date.today()
    if d.weekday() == 6:
        return True
    try:
        from plugins.festivals import festival_of
        return bool(festival_of(d))
    except Exception:
        return False
