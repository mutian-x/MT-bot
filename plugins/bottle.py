# -*- coding: utf-8 -*-
"""漂流瓶

从 bot.py 拆分出来的插件；导入即自动注册指令（@zc_command / @zz_command）。
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403


_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t

# ============ 漂流瓶 ============
@zc_command("扔漂流瓶", "扔瓶子")
async def throw_bottle_help(ctx):
    return ("\n"
            + qq_t("漂流宝瓶") + "\n"
            "🍾 漂流瓶里得先装句话才能扔\n\n"
            "📮 扔漂流瓶 内容　例：【扔漂流瓶 今天也在摸鱼】\n"
            "🎣 捞漂流瓶 —— 捞一个别人扔的\n"
            "📖 漂流瓶 —— 看今日剩余次数\n"
            + qq_f())


@zz_command(r"^扔漂流瓶\s*([\s\S]+)$")
async def throw_bottle(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    content = ctx.match.group(1).strip()

    if not content:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n漂流瓶里得先装句话才能扔，发【扔漂流瓶】看用法"}}]

    if len(content) > 200:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n漂流瓶内容太长了，最多 200 字"}}]

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_daily_reset(user)

    if user.get("今日扔瓶", 0) >= 3:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你今天已经扔了 3 个漂流瓶啦，明天再来吧~"}}]

    # 检查违禁词（简单复用判定）
    cfg = group_config[group_key]
    wei = cfg.get("违禁词", [])
    if cfg.get("违禁词处理") == "开":
        for w in wei:
            if w in content:
                return [{"type": "at", "data": {"qq": user_key}},
                        {"type": "text", "data": {"text": f"\n你的漂流瓶包含了违禁词【{w}】，被海警拦截了！"}}]

    # 存入全局池子
    global bottles

    bottles.append({
        "sender": user_key,
        "content": content,
        "time": int(_t.time())
    })
    # 限制池子大小
    if len(bottles) > 1000:
        bottles = bottles[-1000:]

    save_bottles(bottles)

    user["今日扔瓶"] = user.get("今日扔瓶", 0) + 1
    bump_ach(user, "扔瓶")
    save_data(user_data)

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n🍾 你的漂流瓶已经扔进海里啦！\n剩余扔瓶次数：{3 - user['今日扔瓶']}/3"}}]


@zc_command("捞漂流瓶", "捡漂流瓶")
async def pick_bottle(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_daily_reset(user)

    if user.get("今日捞瓶", 0) >= 5:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你今天已经捞了 5 个漂流瓶啦，明天再来吧~"}}]

    global bottles
    if not bottles:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n海面上空空如也，暂时没有漂流瓶...\n要不你扔一个？"}}]

    # 随机捞一个（尽量不捞到自己的，如果池子大于10个的话）

    candidates = bottles
    if len(bottles) > 10:
        my_bottles = [b for b in bottles if b["sender"] == user_key]
        if len(my_bottles) < len(bottles):  # 如果池子里还有别人的
            candidates = [b for b in bottles if b["sender"] != user_key]

    picked = random.choice(candidates)

    # 从池子里移除（捞上来就没了）
    bottles.remove(picked)
    save_bottles(bottles)

    user["今日捞瓶"] = user.get("今日捞瓶", 0) + 1
    bump_ach(user, "捞瓶")
    save_data(user_data)

    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {
                "text": f"\n🌊 你捞到了一个漂流瓶！\n\n💬 内容：{picked['content']}\n\n(剩余捞瓶次数：{5 - user['今日捞瓶']}/5)"}}]








# ============ 漂流瓶说明 ============
@zc_command("漂流瓶", "漂流宝瓶", "漂流瓶信", "瓶子")
async def bottle_intro(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_daily_reset(user)
    throw_left = max(0, 3 - user.get("今日扔瓶", 0))
    pick_left = max(0, 5 - user.get("今日捞瓶", 0))
    return (
        "\n"
        + qq_t("漂流宝瓶") + "\n"
        "🌊 把一句话装进瓶子\n"
        "扔进大海，别人能捞到\n\n"
        "📮 扔漂流瓶 内容\n"
        "  每天3次，最多200字\n"
        "🎣 捞漂流瓶\n"
        "  每天5次，捞走即消失\n\n"
        f"📊 今日：扔 {throw_left}/3\n"
        f"  捞 {pick_left}/5\n\n"
        "⚠️ 含违禁词会被拦截\n"
        + qq_f()
    )
