# -*- coding: utf-8 -*-
"""每日任务 + 每日活跃（合并）

活跃度由每日任务进度累积：签到 / 发言 / 游戏 / 抽奖 / 钓鱼 各 20，上限 100。
活跃度达到 50、100 时自动发奖；同一档每天只发一次，0 点随每日任务一起刷新。
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403

ACTIVITY_TARGET = 100

# (活跃度门槛, 奖励)
ACTIVITY_TIERS = (
    (50, {"铜币": 2000, "经验": 100}),
    (100, {"金币": 200, "灵气": 30, "宝箱": 1, "灵宠令": 1}),
)

# (任务名, 单项上限)  五项各 20，合计 100
ACTIVITY_ROWS = (
    ("签到", 20),
    ("发言", 20),
    ("游戏", 20),
    ("抽奖", 20),
    ("钓鱼", 20),
)


def _activity_breakdown(user):
    """返回 [(名称, 已得, 上限)]，按今日任务进度计算"""
    t = user.get("今日任务")
    if not isinstance(t, dict):
        t = {}
    speak = min(int(t.get("发言", 0) or 0), 5)
    got = {
        "签到": 20 if t.get("签到") else 0,
        "发言": 4 * speak,
        "游戏": 20 if t.get("游戏") else 0,
        "抽奖": 20 if t.get("抽奖") else 0,
        "钓鱼": 20 if t.get("钓鱼") else 0,
    }
    return [(name, got.get(name, 0), cap) for name, cap in ACTIVITY_ROWS]


def activity_points(user):
    rows = _activity_breakdown(user)
    return min(ACTIVITY_TARGET, sum(r[1] for r in rows)), rows


def _bar(total):
    filled = min(10, max(0, int(total * 10 / ACTIVITY_TARGET)))
    return "▰" * filled + "▱" * (10 - filled)


def _apply_reward(user, reward):
    parts = []
    double = False
    try:  # 周日 / 节假日：每日任务经验 ×2
        from plugins.weekly import is_rest_day
        double = is_rest_day()
    except Exception:
        double = False
    for key, val in reward.items():
        if key == "经验":
            gained = gain_exp(user, val * (2 if double else 1))
            parts.append(f"经验 +{gained}" + ("（周日/节假日 ×2）" if double else ""))
        else:
            user[key] = int(user.get(key, 0) or 0) + val
            parts.append(f"{key} +{val}")
    return parts


def check_activity_rewards(user):
    """按当前活跃度发放未领取的档次奖励，返回提示文本或 None"""
    total, _ = activity_points(user)
    claimed = user.get("活跃已领")
    if not isinstance(claimed, list):
        claimed = []
        user["活跃已领"] = claimed
    got = []
    for threshold, reward in ACTIVITY_TIERS:
        if threshold in claimed or total < threshold:
            continue
        claimed.append(threshold)
        got.append(f"🎁 活跃度 {threshold}：{'，'.join(_apply_reward(user, reward))}")
    if not got:
        return None
    return "\n".join(got)


def activity_hint(user):
    """给签到等结算文案用的一行提示"""
    total, _ = activity_points(user)
    claimed = user.get("活跃已领") or []
    if all(t in claimed for t, _ in ACTIVITY_TIERS):
        return f"\n🔥 今日活跃 {total}/{ACTIVITY_TARGET}（奖励已全部领取）"
    return f"\n🔥 今日活跃 {total}/{ACTIVITY_TARGET} · 发【每日任务】查看"


@zc_command("每日任务", "今日任务", "每日活跃", "活跃", "活跃度", "活跃面板")
async def daily_task_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_daily_reset(user)

    # 打开面板时补发已达成但漏发的档次
    extra = check_activity_rewards(user)
    task = user["今日任务"]
    speak = int(task.get("发言", 0) or 0)
    done = lambda b: "✅" if b else "❎"
    total, rows = activity_points(user)
    claimed = user.get("活跃已领") or []

    lines = [
        qq_t("每日任务"),
        f"📅 {today_str()}　♡ {ctx.nickname}",
        "",
        "♪ " + qq_e("姜饼人") + "今日任务（0点刷新）",
        f"{done(task.get('签到'))} 签到（+50铜币 +10灵气）",
        f"{done(speak >= 5)} 发言5条（{min(speak, 5)}/5）+100铜币 +10灵气",
        f"{done(task.get('游戏'))} 玩1次游戏（+50铜币 +10灵气）",
        f"{done(task.get('抽奖'))} 抽奖1次（+100铜币 +10灵气）",
        f"{done(task.get('钓鱼'))} 钓鱼1次（+60铜币 +10灵气）",
        f"{done(task.get('全完成'))} 全部完成（随机+30~50金币 +20灵气）",
        "",
        f"🔥 活跃度：{total}/{ACTIVITY_TARGET}　{_bar(total)}",
    ]
    for name, got, cap in rows:
        mark = "✅" if got >= cap else "❎"
        lines.append(f"  {mark} {name} {got}/{cap}")
    for threshold, reward in ACTIVITY_TIERS:
        rw = "，".join(f"{v}{k}" for k, v in reward.items())
        if threshold in claimed:
            lines.append(f"🎁 {threshold} 活跃：{rw}（已领取）")
        elif total >= threshold:
            lines.append(f"🎁 {threshold} 活跃：{rw}（可领取）")
        else:
            lines.append(f"🎁 {threshold} 活跃：{rw}（还差 {threshold - total}）")
    lines.append("")
    if extra:
        lines.append(extra)
    lines.append("💡 完成每日任务自动涨活跃，达标自动发奖")
    lines.append(qq_f())

    save_data(user_data)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n".join(lines)}}]
