# -*- coding: utf-8 -*-
"""群日报 / 操作日志 / 新人欢迎 / 投票报名

从 bot.py 拆分出来的插件；导入即自动注册指令（@zc_command / @zz_command）。
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403


_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t
from datetime import timedelta  # noqa: E402  周报日期窗口要用
import os  # noqa: E402 词云落盘路径
import re  # noqa: E402 消息分词
import atexit  # noqa: E402 词云退出兜底写盘

# ============ 今日群内词云（日报用） ============
WORD_FREQ_FILE = os.path.join(bot.DATA_DIR, "word_freq.json")
_WORD_STOP = {
    "这个", "那个", "什么", "怎么", "可以", "没有", "就是", "不是", "我们", "你们",
    "他们", "现在", "然后", "但是", "所以", "因为", "如果", "还是", "已经", "一个",
    "这样", "那样", "真的", "知道", "觉得", "好像", "应该", "可能", "自己", "时候",
    "今天", "明天", "昨天", "哈哈", "嘿嘿", "哈哈", "在的", "是的", "好的", "收到",
}


# 词频放在内存里，攒够一批再落盘。
# 原来每条群消息都 _load_json + _save_json（原子写 + 备份检查），
# 实测 1000 条要 4.1 秒，而且跑在 global_lock 内——纯浪费。
_WORD_CACHE = None
_WORD_LOCK = __import__("threading").Lock()
_WORD_DIRTY = False
_WORD_PENDING = 0
_WORD_LAST_FLUSH = 0.0
_WORD_FLUSH_INTERVAL = 30.0    # 最多 30 秒写一次
_WORD_FLUSH_EVERY = 50         # 或攒够 50 条消息


def _word_store():
    """拿内存里的词频表；只在第一次访问时读盘"""
    global _WORD_CACHE
    if _WORD_CACHE is None:
        data = _load_json(WORD_FREQ_FILE, {}) or {}
        _WORD_CACHE = data if isinstance(data, dict) else {}
    return _WORD_CACHE


def _word_flush(force=False):
    """把内存词频落盘；没变更或没到时候就跳过"""
    global _WORD_DIRTY, _WORD_PENDING, _WORD_LAST_FLUSH
    with _WORD_LOCK:
        if not _WORD_DIRTY:
            return
        now = _t.time()
        if (not force and _WORD_PENDING < _WORD_FLUSH_EVERY
                and now - _WORD_LAST_FLUSH < _WORD_FLUSH_INTERVAL):
            return
        try:
            _save_json(_WORD_CACHE, WORD_FREQ_FILE)
            _WORD_DIRTY = False
            _WORD_PENDING = 0
            _WORD_LAST_FLUSH = now
        except Exception:  # noqa: BLE001 写盘失败不影响主流程
            pass


atexit.register(_word_flush, True)   # 正常退出时兜底写一次


def note_words(group_key, text):
    """把一条群消息拆成候选词并计数（只统计当天，供日报词云用）。
    只改内存，不写盘；写盘由 _word_flush 按时间/条数触发。
    """
    global _WORD_DIRTY, _WORD_PENDING
    if not text:
        return
    cleaned = re.sub(r"\[CQ:[^\]]*\]", " ", str(text))
    tokens = re.findall(r"[\u4e00-\u9fa5]{2,4}", cleaned)
    if not tokens:
        return
    today = today_str()
    with _WORD_LOCK:
        store = _word_store()
        day_changed = store.get("日期") != today
        if day_changed:
            store.clear()
            store.update({"日期": today, "群": {}})
        bucket = store.setdefault("群", {}).setdefault(str(group_key), {})
        for word in tokens:
            if word in _WORD_STOP:
                continue
            bucket[word] = int(bucket.get(word, 0)) + 1
        if len(bucket) > 800:   # 防无限膨胀：只留出现次数最多的 800 个
            top = sorted(bucket.items(), key=lambda kv: -kv[1])[:800]
            store["群"][str(group_key)] = dict(top)
        _WORD_DIRTY = True
        _WORD_PENDING += 1
        # 跨天必须立刻写，否则新一天的第一批词还没落盘就退出就丢了
        need_flush = (day_changed
                      or _WORD_PENDING >= _WORD_FLUSH_EVERY
                      or _t.time() - _WORD_LAST_FLUSH >= _WORD_FLUSH_INTERVAL)
    if need_flush:
        _word_flush(True)


def word_cloud(group_key, top=8):
    """取今天该群出现次数最多的词（读内存，不碰磁盘）"""
    with _WORD_LOCK:
        store = _word_store()
        if store.get("日期") != today_str():
            return []
        bucket = (store.get("群") or {}).get(str(group_key)) or {}
        rows = [(w, int(c)) for w, c in bucket.items() if int(c) >= 2]
    rows.sort(key=lambda kv: -kv[1])
    return rows[:top]

# ============ 群运营工具（日报 / 操作日志 / 新人欢迎 / 投票报名） ============
_op_ctx = contextvars.ContextVar("op_ctx", default=None)

ops_log = load_ops()
OPS_KEEP = 200
_NOTICE_SEEN = {}   # 进退群事件去重：桥接偶尔会把同一次事件推送两遍


def log_op(group_key, operator, nickname, action, target="", detail=""):
    """记录一条管理操作，方便事后追责"""
    group_key = str(group_key)
    lst = ops_log.setdefault(group_key, [])
    lst.append({
        "时间": datetime.now().strftime("%m-%d %H:%M"),
        "操作人": f"{nickname}({operator})" if nickname else str(operator),
        "操作": action,
        "对象": str(target) if target else "",
        "详情": detail,
    })
    if len(lst) > OPS_KEEP:
        del lst[:-OPS_KEEP]
    try:
        save_ops(ops_log)
    except Exception as e:
        logger.warning(f"[日志] 写入失败：{type(e).__name__}: {e}")


def log_here(action, target="", detail=""):
    """用当前消息的操作人身份记一条日志（系统触发的自动操作不会记录）"""
    c = _op_ctx.get()
    if not c:
        return
    log_op(c["群"], c["QQ"], c["昵称"], action, target, detail)


# ---------- 邀请进群奖励 ----------
INVITE_REWARD_DIAMONDS = 10


def _first_time_join(cfg, invitee_key):
    """在群级记录里登记进群；返回是否第一次进群"""
    rec = cfg.get("邀请已入群")
    if not isinstance(rec, list):
        rec = []
        cfg["邀请已入群"] = rec
    if invitee_key in {str(x) for x in rec}:
        return False
    rec.append(invitee_key)
    save_group(group_config)
    return True


def _reward_inviter(group_key, inviter_key, invitee_key):
    """给邀请人发钻石；返回发放数量"""
    if not inviter_key or inviter_key in ("0", "None", invitee_key, QUN_BUTLER_UIN):
        return 0
    init_user(group_key, inviter_key)
    user = user_data[group_key][inviter_key]
    user["钻石"] = int(user.get("钻石", 0) or 0) + INVITE_REWARD_DIAMONDS
    save_data(user_data)
    log_op(group_key, inviter_key, "", "邀请新人", invitee_key,
           f"+{INVITE_REWARD_DIAMONDS}钻石")
    return INVITE_REWARD_DIAMONDS


@zc_command("操作日志", "管理日志", "群日志","群聊日志")
async def ops_log_cmd(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_master(cfg, user_key) or is_qq_admin(ctx) or is_whitelist(cfg, user_key)):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n仅群主/管理员可用"}}]
    lst = ops_log.get(group_key, [])
    if not lst:
        return ("本群还没有管理操作记录\n\n"
                "被记录的操作：禁言/解禁/踢人/撤回\n"
                "黑名单、白名单、违禁词增删、清除数据")
    lines = [qq_t("管理日志")]
    for it in lst[-20:][::-1]:
        tgt = f" → {it['对象']}" if it.get("对象") else ""
        dt = f"（{it['详情']}）" if it.get("详情") else ""
        lines.append(f"{it['时间']} {it['操作人']} {it['操作']}{tgt}{dt}")
    lines.append(f"\n共 {len(lst)} 条（最多 {OPS_KEEP} 条）")
    lines.append(qq_f())
    return "\n".join(lines)


# ---------- 群数据日报 ----------
DAILY_REPORT_HOUR = 23
CMD_COUNTER = {}  # 群 -> {"日期": 今天, "计数": {指令: 次数}}，本次运行期间统计


def bump_cmd(group_key, command):
    today = today_str()
    st = CMD_COUNTER.get(group_key)
    if not st or st.get("日期") != today:
        st = {"日期": today, "计数": {}}
        CMD_COUNTER[group_key] = st
    st["计数"][command] = st["计数"].get(command, 0) + 1


def _report_data(group_key):
    """汇总群日报所需数据。

    Args:
        group_key: 群标识。

    Returns:
        dict：today/total/speakers/signers/newbies/commands。
    """
    today = today_str()
    users = user_data.get(group_key, {})
    speakers = []
    newbies = []
    signers = 0
    total = 0
    for qq, u in users.items():
        n = u.get("今日发言", 0) if u.get("今日任务日期") == today else 0
        if n > 0:
            speakers.append((n, u.get("昵称", qq), qq))
            total += n
        if u.get("签到时间") == today:
            signers += 1
        if u.get("首次发言日期") == today:
            newbies.append(u.get("昵称", qq))
    speakers.sort(reverse=True)
    st = CMD_COUNTER.get(group_key)
    commands = []
    if st and st.get("日期") == today and st.get("计数"):
        commands = sorted(st["计数"].items(), key=lambda x: -x[1])[:5]
    return {"today": today, "total": total, "speakers": speakers,
            "signers": signers, "newbies": newbies, "commands": commands}


def build_report_card(group_key):
    """构造群日报卡片的载荷。

    Args:
        group_key: 群标识。

    Returns:
        卡片载荷 dict（交给插件渲染成图片）。
    """
    d = _report_data(group_key)
    return {
        "日期": d["today"],
        "概览": [("发言", d["total"]), ("活跃", len(d["speakers"])),
                 ("签到", d["signers"]), ("新面孔", len(d["newbies"]))],
        "发言": [{"名字": nick, "条数": n} for n, nick, qq in d["speakers"][:5]],
        "指令": [{"名字": name, "次数": cnt} for name, cnt in d["commands"]],
        "热词": [{"词": w, "次数": c} for w, c in word_cloud(group_key, 12)],
        "页脚": f"每天 {DAILY_REPORT_HOUR}:00 自动播报 · 发【群日报 关】可关闭",
    }


def build_daily_report(group_key):
    d = _report_data(group_key)
    today = d["today"]
    total = d["total"]
    speakers = d["speakers"]
    signers = d["signers"]
    newbies = d["newbies"]

    lines = [f"->{today} 群数据日报",
             f"💬 今日发言：{total} 条 / {len(speakers)} 人",
             f"📅 今日签到：{signers} 人",
             f"🆕 今日新面孔：{len(newbies)} 人"
             + (f"（{'、'.join(newbies[:5])}）" if newbies else "")]
    if speakers:
        lines.append("")
        lines.append("🏆 发言 Top5：")
        for i, (n, nick, qq) in enumerate(speakers[:5], 1):
            medal = ["🥇", "🥈", "🥉"][i - 1] if i <= 3 else f"{i}."
            lines.append(f"{medal} {nick}（{n} 条）")
    words = word_cloud(group_key, 10)
    if words:
        lines.append("")
        lines.append("☁️ 今日群内热词：")
        lines.append("　" + "　".join(f"{w}({c})" for w, c in words))
    elif d["commands"]:
        lines.append("")
        lines.append("⌨️ 常用指令 Top5：")
        for name, cnt in d["commands"]:
            lines.append(f"· {name} ×{cnt}")
    if total == 0 and signers == 0:
        lines.append("")
        lines.append("😴 " + qq_e("咸鱼") + "今天群里有点安静，明天来聊两句吧")
    lines.append("")
    lines.append(f"⏰ 每天 {DAILY_REPORT_HOUR}:00 自动播报（群管可发【群日报 关】关闭）")
    return "\n".join(lines)


@zc_command("群日报", "日报", "群数据","群聊日报")
async def daily_report_cmd(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_super(cfg, user_key) or is_qq_admin(ctx) or is_whitelist(cfg, user_key)):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n仅群主/管理员可用"}}]
    return [{"type": "image", "data": {"report_card": build_report_card(group_key)}}]


@zz_command(r"^群日报\s*(开|关)$")
async def switch_daily_report(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_super(cfg, user_key) or is_qq_admin(ctx)):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n您没有权限哦~"}}]
    val = ctx.match.group(1)
    cfg["群日报"] = val
    save_group(group_config)
    log_here(f"群日报{val}")
    if val == "开":
        return f"群日报已开启\n每天 {DAILY_REPORT_HOUR}:00 自动发一条群数据日报"
    return "群日报已关闭"


_DAILY_REPORT_KEY_FILE = os.path.join(bot.DATA_DIR, "daily_report_last.json")


def _load_report_last_key():
    return bot._load_json(_DAILY_REPORT_KEY_FILE, {}).get("last_key", "")


def _save_report_last_key(key):
    bot._save_json({"last_key": key}, _DAILY_REPORT_KEY_FILE)


async def daily_report_loop():
    """每天 23:00 发群数据日报；只在 23 点这一小时发，错过就跳过，不补发"""
    last_key = _load_report_last_key()
    while True:
        try:
            now = datetime.now()
            # 严格窗口：只在 23:00~23:59 发。当天 23 点没在线就跳过，
            # 绝不跨到次日早上补报（用户明确要求：早上不能报）。
            # 只有真正发出去了才记 last_key，避免先记再发把当天名额消耗掉。
            if now.hour == DAILY_REPORT_HOUR:
                key = now.strftime("%Y%m%d")
                if key != last_key and bot.active_ws is not None:
                    ok = True
                    for gk, cfg in list(group_config.items()):
                        if not gk.isdigit():            # 跳过测试群号等非数字 key
                            continue
                        if cfg.get("群日报", "开") != "开":
                            continue
                        if not group_online(gk):
                            continue
                        try:
                            await send_with_delay(bot.active_ws, {
                                "action": "send_group_msg",
                                "params": {"group_id": int(gk),
                                           "message": [{"type": "image", "data": {
                                               "report_card": build_report_card(gk)}}]}
                            })
                        except ConnectionClosed:
                            ok = False
                            break
                        except Exception as e:
                            logger.warning(f"[日报] 群 {gk} 发送失败：{type(e).__name__}: {e}")
                    if ok:
                        last_key = key
                        _save_report_last_key(key)
        except Exception as e:
            logger.warning(f"[日报] 循环异常：{type(e).__name__}: {e}")
        await asyncio.sleep(30)


# ---------- 群数据周报 ----------
WEEKLY_REPORT_HOUR = 22
WEEKLY_DAYS = 7
_WEEKLY_FILE = os.path.join(bot.DATA_DIR, "weekly_stats.json")
_WEEKLY_LAST_FILE = os.path.join(bot.DATA_DIR, "weekly_report_last.json")


def snapshot_weekly(group_key):
    """把该群当天的发言/签到/新人/指令写进 7 天滚动表。

    同一天的快照可重复调用（按用户覆盖写），所以定时拍一次即可。
    """
    group_key = str(group_key)
    today = today_str()
    data = bot._load_json(_WEEKLY_FILE, {})
    days = data.setdefault(group_key, {})
    for qq, u in (user_data.get(group_key) or {}).items():
        day = str(u.get("今日任务日期") or today)
        n = int(u.get("今日发言", 0) or 0)
        signed = u.get("签到时间") == day
        newborn = u.get("首次发言日期") == day
        if n <= 0 and not signed and not newborn:
            continue
        slot = days.setdefault(day, {}).setdefault(str(qq), {})
        slot["名字"] = u.get("昵称", str(qq))
        slot["发言"] = n
        slot["签到"] = 1 if signed else int(slot.get("签到", 0) or 0)
        slot["新人"] = 1 if newborn else int(slot.get("新人", 0) or 0)
    st = CMD_COUNTER.get(group_key)
    if st and st.get("日期") == today and st.get("计数"):
        days.setdefault(today, {})["_指令"] = dict(st["计数"])
    # 当天的热词也存一份，供周报词云聚合（word_cloud 只统计当天）
    words = word_cloud(group_key, 200)
    if words:
        days.setdefault(today, {})["_热词"] = {w: c for w, c in words}
    for old in sorted(days)[: -WEEKLY_DAYS - 1]:
        days.pop(old, None)
    bot._save_json(data, _WEEKLY_FILE)


def _week_data(group_key):
    """汇总最近 7 天的群数据。

    Args:
        group_key: 群标识。

    Returns:
        dict：days/total/signers/newbies/speakers/commands。
    """
    group_key = str(group_key)
    data = bot._load_json(_WEEKLY_FILE, {}).get(group_key, {})
    start = datetime.now().date() - timedelta(days=WEEKLY_DAYS - 1)
    window = [str(start + timedelta(days=i)) for i in range(WEEKLY_DAYS)]
    users, commands, words = {}, {}, {}
    total = signers = newbies = 0
    for day in window:
        for key, slot in (data.get(day) or {}).items():
            if not isinstance(slot, dict):
                continue
            if key == "_指令":
                for name, cnt in slot.items():
                    commands[name] = commands.get(name, 0) + int(cnt or 0)
                continue
            if key == "_热词":
                for word, cnt in slot.items():
                    words[word] = words.get(word, 0) + int(cnt or 0)
                continue
            msg = int(slot.get("发言", 0) or 0)
            item = users.setdefault(key, {"名字": slot.get("名字", key), "发言": 0})
            if slot.get("名字"):
                item["名字"] = slot["名字"]
            item["发言"] += msg
            total += msg
            signers += int(slot.get("签到", 0) or 0)
            newbies += int(slot.get("新人", 0) or 0)
    speakers = sorted(((u["发言"], u["名字"], qq) for qq, u in users.items() if u["发言"] > 0),
                      reverse=True)
    commands_top = sorted(commands.items(), key=lambda x: -x[1])[:5]
    words_top = sorted(words.items(), key=lambda x: -x[1])[:20]
    return {"days": window, "total": total, "signers": signers, "newbies": newbies,
            "speakers": speakers, "commands": commands_top, "words": words_top}


def build_week_card(group_key, late=False):
    """构造群周报卡片载荷。

    Args:
        group_key: 群标识。
        late: 是否为漏报后的补报。

    Returns:
        卡片载荷 dict。
    """
    d = _week_data(group_key)
    window = d["days"]
    span = f"{window[0][5:]} ~ {window[-1][5:]}"
    return {
        "标题": "群 数 据 周 报",
        "日期": ("补报 · " if late else "") + span,
        "概览": [("发言", d["total"]), ("活跃", len(d["speakers"])),
                 ("签到", d["signers"]), ("新面孔", d["newbies"])],
        "发言": [{"名字": nick, "条数": n} for n, nick, qq in d["speakers"][:5]],
        "热词": [{"词": word, "次数": cnt} for word, cnt in d["words"]],
        "热词标题": "本周群内热词",
        "页脚": f"每周日 {WEEKLY_REPORT_HOUR}:00 自动播报 · 发【群周报 关】可关闭",
    }


@zc_command("群周报", "周报")
async def weekly_report_cmd(ctx):
    """发【群周报】/【周报】手动查看最近 7 天群数据。"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_super(cfg, user_key) or is_qq_admin(ctx) or is_whitelist(cfg, user_key)):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n仅群主/管理员可用"}}]
    return [{"type": "image", "data": {"report_card": build_week_card(group_key)}}]


@zz_command(r"^群?周报\s*(开|关)$")
async def switch_weekly_report(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_super(cfg, user_key) or is_qq_admin(ctx)):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n您没有权限哦~"}}]
    val = ctx.match.group(1)
    cfg["群周报"] = val
    save_group(group_config)
    log_here(f"群周报{val}")
    if val == "开":
        return (f"群周报已开启\n每周日 {WEEKLY_REPORT_HOUR}:00 自动发一条群数据周报"
                "\n漏发的话，下次机器人上线后会自动补报")
    return "群周报已关闭"


def _last_sunday_report(now):
    """最近一个已经到点的「周日 22:00」。"""
    back = (now.weekday() + 1) % 7   # 周日 = 0，周一 = 1 …
    day = (now - timedelta(days=back)).date()
    return datetime.combine(day, datetime.min.time()) + timedelta(
        hours=WEEKLY_REPORT_HOUR)


async def _send_weekly_report(due, late=False):
    """发周报；返回是否真的发出了内容。"""
    if bot.active_ws is None:
        return False
    for gk, cfg in list(group_config.items()):
        if not str(gk).isdigit():
            continue
        if cfg.get("群周报", "开") != "开" or not group_online(gk):
            continue
        card = build_week_card(gk, late)
        if not card["概览"][0][1] and not card["概览"][2][1]:
            continue    # 这一周没有任何数据，不必发空卡
        try:
            await send_with_delay(bot.active_ws, {
                "action": "send_group_msg",
                "params": {"group_id": int(gk),
                           "message": [{"type": "image", "data": {"report_card": card}}]}
            })
        except ConnectionClosed:
            break
        except Exception as e:
            logger.warning(f"[周报] 群 {gk} 发送失败：{type(e).__name__}: {e}")
    return True


async def weekly_snapshot_loop():
    """每 5 分钟给各群打一次当日快照，供周报聚合。"""
    while True:
        try:
            for gk in list(group_config):
                if str(gk).isdigit():
                    snapshot_weekly(gk)
        except Exception as e:
            logger.warning(f"[周报] 快照异常：{type(e).__name__}: {e}")
        await asyncio.sleep(300)


async def weekly_report_loop():
    """每周日 22:00 发群数据周报；错过则在之后补报一次。"""
    while True:
        try:
            now = datetime.now()
            due = _last_sunday_report(now)
            if due <= now:
                last = str(bot._load_json(_WEEKLY_LAST_FILE, {}).get("last") or "")
                if last != due.date().isoformat():
                    late = (now - due).total_seconds() > 3 * 3600
                    # 同样：没真发出去就别记 last，下一轮继续补
                    if await _send_weekly_report(due, late):
                        bot._save_json({"last": due.date().isoformat()}, _WEEKLY_LAST_FILE)
        except Exception as e:
            logger.warning(f"[周报] 循环异常：{type(e).__name__}: {e}")
        await asyncio.sleep(120)


# ---------- 新人欢迎（人机验证通过后） ----------
WELCOME_CHARACTER = "zh-CN-XiaoxiaoNeural"  # 8 号晓晓（TTS 音色名）
WELCOME_LINES = [
    "欢迎新朋友来到本群，先签到再逛菜单，奖励都在等你哦。",
    "新成员你好呀，发个签到，今天的好运就从这里开始。",
    "欢迎加入，聊天打怪两不误，慢慢玩就都会了。",
    "有新人啦，先看看菜单，不懂就发使用说明。",
    "欢迎欢迎，记得每天签到，不然奖励会偷偷溜走。",
    "新朋友驾到，先领一份签到奖励再走吧。",
    "欢迎入群，这里有很多小游戏，玩之前先看使用说明哦。",
    "新面孔出现，发个菜单看看能玩什么吧。",
]


async def send_welcome(ctx, group_key, user_key):
    cfg = group_config.get(group_key)
    if not cfg or cfg.get("入群欢迎", "开") != "开":
        return
    nick = ctx.nickname
    msg = [
        {"type": "at", "data": {"qq": user_key}},
        {"type": "text", "data": {"text": (
            f"\n🎉 欢迎 {nick} 正式加入本群！\n"
            "———————————\n"
            "① 发【菜单】看看有哪些玩法\n"
            "② 发【签到】领今天的奖励\n"
            "③ 发【使用说明】查看完整教程\n"
            "———————————\n"
            "祝你在这里玩得开心～"
        )}}
    ]
    try:
        await send_with_delay(ctx.ws, {
            "action": "send_group_msg",
            "params": {"group_id": int(group_key), "message": msg}
        })
        await call_api(ctx.ws, "send_group_ai_record", {
            "group_id": int(group_key),
            "text": random.choice(WELCOME_LINES),
            "character": WELCOME_CHARACTER,
        }, timeout=60)
    except ConnectionClosed:
        pass
    except Exception as e:
        logger.warning(f"[欢迎] 发送失败：{type(e).__name__}: {e}")
    if cfg.get("欢迎表情", "开") == "开":
        try:
            from plugins.sticker import send_welcome_face
            await send_welcome_face(ctx.ws, group_key)
        except Exception as e:
            logger.warning(f"[欢迎] 表情发送失败：{type(e).__name__}: {e}")


# ---------- 群成员变动事件（进群 / 退群通知） ----------
async def _fetch_nick(ws, group_key, user_key):
    ok, res = await call_api(ws, "get_group_member_info", {
        "group_id": int(group_key), "user_id": int(user_key)})
    if ok and isinstance(res.get("data"), dict):
        return res["data"].get("card") or res["data"].get("nickname") or user_key
    return user_key


async def handle_notice(data, websocket):
    """OneBot notice 事件：目前只处理群成员进群 / 退群"""
    notice_type = data.get("notice_type")
    group_key = str(data.get("group_id", ""))
    user_key = str(data.get("user_id", ""))
    if not group_key or not user_key:
        return
    if str(user_key) == str(data.get("self_id", "")):
        return  # 机器人自己进退群不处理
    # 同一个进退群事件可能被重复推送，120 秒内只处理一次，避免欢迎/验证提示发两遍
    dedup_key = f"{notice_type}:{data.get('sub_type', '')}:{group_key}:{user_key}"
    now = _t.time()
    if now - _NOTICE_SEEN.get(dedup_key, 0) < 120:
        return
    _NOTICE_SEEN[dedup_key] = now
    if len(_NOTICE_SEEN) > 300:
        for _k in [k for k, v in _NOTICE_SEEN.items() if now - v > 300]:
            _NOTICE_SEEN.pop(_k, None)
    cfg = group_config.get(group_key)
    if not isinstance(cfg, dict):
        return

    if notice_type == "group_increase":
        # 邀请奖励：operator_id 即拉人进群的人；每个新人一辈子只算一次
        first_time = _first_time_join(cfg, user_key)
        if first_time and user_key not in user_data.get(group_key, {}):
            inviter = str(data.get("operator_id") or "")
            self_uid = str(data.get("self_id", ""))
            if inviter and inviter != self_uid:
                _reward_inviter(group_key, inviter, user_key)
        if cfg.get("入群欢迎", "开") != "开":
            return
        nick = str(data.get("nickname") or "").strip() or await _fetch_nick(websocket, group_key, user_key)
        if str(nick).isdigit():
            nick = "新成员"
        if cfg.get("人机验证", "关") == "开":
            # 开了验证：@新人 催他尽快通过人机验证
            msg = [
                {"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n请先完成人机验证：随便发一条消息就会出题\n"
                    "答对后才能正常聊天哦～")}}
            ]
        else:
            # 没开验证：只发一条进群通知
            msg = (f"🎉 新成员 {nick} 加入了本群\n"
                   "发【菜单】看看有什么好玩的～")
        try:
            await send_with_delay(websocket, {
                "action": "send_group_msg",
                "params": {"group_id": int(group_key), "message": msg}
            })
        except ConnectionClosed:
            return
        except Exception as e:
            logger.warning(f"[入群欢迎] 发送失败：{type(e).__name__}: {e}")
        # 欢迎表情：按概率发一张 data/biao/欢迎新人 里的图（同群有冷却，失败不影响欢迎）
        if cfg.get("欢迎表情", "开") == "开":
            try:
                from plugins.sticker import send_welcome_face
                asyncio.create_task(send_welcome_face(websocket, group_key))
            except Exception as e:
                logger.warning(f"[入群欢迎] 表情调度失败：{type(e).__name__}: {e}")
        log_op(group_key, user_key, nick, "加入群聊")

    elif notice_type == "group_decrease":
        nick = (user_data.get(group_key, {}).get(user_key, {}) or {}).get("昵称") or user_key
        # 退群/被踢：清空该玩家的个人数据；群级进群记录保留，防止重复邀请奖励
        users = user_data.get(group_key)
        if isinstance(users, dict) and user_key in users:
            users.pop(user_key, None)
            save_data(user_data)
        if cfg.get("退群提醒", "开") != "开":
            return
        sub = data.get("sub_type")
        if sub == "kick":
            text = f"👋 {nick}（{user_key}）被移出了群聊"
            action = "被移出群聊"
        else:
            text = f"👋 {nick}（{user_key}）退出了群聊"
            action = "退出群聊"
        try:
            await send_with_delay(websocket, {
                "action": "send_group_msg",
                "params": {"group_id": int(group_key), "message": text}
            })
        except ConnectionClosed:
            return
        except Exception as e:
            logger.warning(f"[退群提醒] 发送失败：{type(e).__name__}: {e}")
        log_op(group_key, user_key, nick, action)

    elif notice_type == "group_recall":
        # 防撤回：把被撤回的消息原样再发出来（默认关，仅主人/小主人/群主可开）
        if cfg.get("防撤回", "关") != "开":
            return
        message_id = data.get("message_id")
        if not message_id:
            return
        ok, res = await call_api(websocket, "get_msg", {"message_id": int(message_id)})
        if not ok or not isinstance(res.get("data"), dict):
            return
        msg_body = res["data"].get("message")
        if not msg_body:
            return
        nick = (user_data.get(group_key, {}).get(user_key, {}) or {}).get("昵称") \
               or str(res["data"].get("sender", {}).get("nickname") or user_key)
        operator = str(data.get("operator_id", ""))
        head = (f"💡 {nick} 撤回了一条消息：\n" if operator == user_key
                else f"💡 {nick} 的消息被管理撤回：\n")
        if isinstance(msg_body, str):
            msg_body = [{"type": "text", "data": {"text": msg_body}}]
        try:
            await send_with_delay(websocket, {
                "action": "send_group_msg",
                "params": {"group_id": int(group_key),
                           "message": [{"type": "text", "data": {"text": head}}] + list(msg_body)}
            })
        except ConnectionClosed:
            return
        except Exception as e:
            logger.warning(f"[防撤回] 发送失败：{type(e).__name__}: {e}")

    elif notice_type == "notify" and data.get("sub_type") == "poke":
        # 戳一戳：戳到机器人时，40% 让 AI 卖萌回复，否则回戳一下
        if str(data.get("target_id", "")) != str(data.get("self_id", "")):
            return
        now = _t.time()
        cd_key = (group_key, user_key)
        if now - _poke_cd.get(cd_key, 0) < POKE_COOLDOWN:
            return
        _poke_cd[cd_key] = now
        nick = (user_data.get(group_key, {}).get(user_key, {}) or {}).get("昵称") or user_key
        if random.random() < POKE_AI_RATE:
            try:
                answer = await bot.ai_chat(group_key, nick, "（对方戳了戳你）")
                if answer:
                    await send_with_delay(websocket, {
                        "action": "send_group_msg",
                        "params": {"group_id": int(group_key), "message": [
                            {"type": "at", "data": {"qq": user_key}},
                            {"type": "text", "data": {"text": "\n" + answer}},
                        ]}
                    })
                    return
            except Exception as e:
                logger.warning(f"[戳一戳] AI 回复失败：{type(e).__name__}: {e}")
        try:
            await call_api(websocket, "send_group_poke", {
                "group_id": int(group_key), "user_id": int(user_key)})
        except Exception as e:
            logger.warning(f"[戳一戳] 回戳失败：{type(e).__name__}: {e}")


POKE_AI_RATE = 0.4      # 被戳时 AI 卖萌回复的概率
POKE_COOLDOWN = 8       # 同一玩家戳机器人的响应冷却（秒）
_poke_cd = {}


# ---------- 投票 / 报名 ----------
def _nick_of(group_key, qq):
    name = user_data.get(group_key, {}).get(str(qq), {}).get("昵称", str(qq))
    from plugins.achievements import titled_name
    return titled_name(group_key, qq, name)


ACTIVITY_VOTE_REWARD = 3
ACTIVITY_SIGNUP_REWARD = 3
ACTIVITY_LUCKY_REWARD = 30


def _activity_reward(group_key, qq, kind, amount):
    """发放活动钻石；每人每天每类活动限领一次。

    Args:
        group_key: 群标识。
        qq: 玩家 QQ。
        kind: 活动奖励类型。
        amount: 发放钻石数。

    Returns:
        实际发放的钻石数；今日已领取时返回 0。
    """
    group_key, qq = str(group_key), str(qq)
    init_user(group_key, qq)
    user = user_data[group_key][qq]
    state = user.get("活动奖励记录")
    if not isinstance(state, dict) or state.get("日期") != today_str():
        state = {"日期": today_str(), "已领": []}
        user["活动奖励记录"] = state
    claimed = state.setdefault("已领", [])
    if kind in claimed:
        return 0
    claimed.append(kind)
    user["钻石"] = int(user.get("钻石", 0) or 0) + amount
    save_data(user_data)
    return amount


_VOTE_TAIL_RE = re.compile(r"[\(（]\s*([^()（）]*?)\s*[\)）]\s*$")


def _parse_vote_args(s):
    """解析「题目(选项1,选项2)」。括号、逗号中英文都支持。

    返回 (题目, 选项列表)；选项不足两个时列表为空。
    """
    m = _VOTE_TAIL_RE.search(s)
    if m:
        title = s[:m.start()].strip() or "群投票"
        raw = m.group(1)
    else:
        title, raw = "群投票", s
    parts = [p.strip() for p in re.split(r"[,，、|｜]+", raw) if p.strip()]
    if not m and len(parts) >= 3:
        # 兼容旧的「题目|选项A|选项B」写法
        title, parts = parts[0], parts[1:]
    if len(parts) < 2:
        return title, []
    return title, list(dict.fromkeys(parts))[:10]


@zc_command("活动工具", "投票报名", "活动")
async def activity_tools(ctx):
    return (qq_t("活动工具") + "\n"
            f"🎁 投票、报名各奖 {ACTIVITY_VOTE_REWARD} 钻石\n"
            f"   每人每天每项限领 1 次\n\n"
            f"🗳️ 投票\n"
            f"  发起投票 题目(选项A,选项B)\n"
            f"  投 1 / 投 选项名\n"
            f"  查看投票 / 结束投票\n\n"
            f"📝 报名\n"
            f"  发起报名 开黑 3\n"
            f"  报名 / 取消报名 / 报名名单 / 结束报名\n\n"
            f"🌟 抽幸运儿（新玩法）\n"
            f"  报名满 2 人后，发起人或管理发【抽幸运儿】\n"
            f"  幸运儿奖 {ACTIVITY_LUCKY_REWARD} 钻石；抽完自动删除本次报名\n"
            f"  想再抽请重新发起报名\n\n"
            + qq_f())


@zc_command("投票", "投票说明")
async def vote_panel(ctx):
    group_key = str(ctx.group_id)
    cfg = group_config[group_key]
    v = cfg.get("投票")
    if not v:
        return ("还没有进行中的投票\n\n"
                "发起方法：发起投票 题目(选项A,选项B)\n"
                "例如：发起投票 谁最帅(小穆,小明)\n"
                "投票：投 1 或 投 选项名\n"
                "查看：查看投票　结束：结束投票")
    lines = [qq_t({v['题目']})]
    for i, (opt, voters) in enumerate(v["选项"].items(), 1):
        lines.append(f"{i}. {opt} —— {len(voters)} 票")
    lines.append(f"\n发起人：{_nick_of(group_key, v['发起人'])}")
    lines.append(qq_f())
    lines.append("投票：投 序号 / 投 选项名")
    lines.append("查看：查看投票　结束：结束投票")
    return "\n".join(lines)


@zz_command(r"^发起投票\s+(.+)$")
async def start_vote(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if cfg.get("投票"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n本群已经有一个进行中的投票了\n请先发【结束投票】"}}]
    s = ctx.match.group(1).strip()
    title, options = _parse_vote_args(s)
    if not options:
        return ("格式：发起投票 题目(选项1,选项2)\n"
                "例如：发起投票 谁最帅(小穆,小明)\n"
                "括号中英文都行，选项之间用逗号分隔")
    cfg["投票"] = {"题目": title, "选项": {o: [] for o in options},
                   "发起人": user_key, "开始": int(_t.time())}
    init_user(group_key, user_key)
    bump_ach(user_data[group_key][user_key], "发起投票")
    save_group(group_config)
    lines = [qq_t({title})]
    for i, o in enumerate(options, 1):
        lines.append(f"{i}. {o}")
    lines.append("\n" + qq_f())
    lines.append("投票：投 序号 / 投 选项名")
    lines.append("结束：发起人或管理员发【结束投票】")
    return "\n".join(lines)


@zz_command(r"^投\s*([^\s]+)$")
async def cast_vote(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    v = cfg.get("投票")
    if not v:
        # 没有进行中的投票就静默，避免别人说"投资""投了"被机器人接话
        return None
    raw = ctx.match.group(1).strip()
    opts = v["选项"]
    target_opt = None
    if raw.isdigit():
        idx = int(raw) - 1
        names = list(opts.keys())
        if 0 <= idx < len(names):
            target_opt = names[idx]
    else:
        for name in opts:
            if name == raw:
                target_opt = name
                break
        if target_opt is None:
            for name in opts:
                if raw in name or name in raw:
                    target_opt = name
                    break
    if target_opt is None:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n没有这个选项哦\n可用：{'、'.join(opts.keys())}"}}]
    for name, voters in opts.items():
        if user_key in voters:
            voters.remove(user_key)
    opts[target_opt].append(user_key)
    save_group(group_config)
    reward = _activity_reward(group_key, user_key, "投票", ACTIVITY_VOTE_REWARD)
    reward_text = f"\n🎁 活动奖励：钻石 +{reward}" if reward else ""
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n已投给【{target_opt}】\n当前 {len(opts[target_opt])} 票{reward_text}"}}]


@zc_command("查看投票", "投票结果")
async def vote_result(ctx):
    group_key = str(ctx.group_id)
    cfg = group_config[group_key]
    v = cfg.get("投票")
    if not v:
        return "当前没有进行中的投票"
    total = sum(len(x) for x in v["选项"].values())
    lines = [qq_t({v['题目']})]
    for i, (opt, voters) in enumerate(v["选项"].items(), 1):
        pct = f"{(len(voters) * 100 // total)}%" if total else "0%"
        who = "、".join(_nick_of(group_key, q) for q in voters[:6])
        if len(voters) > 6:
            who += " 等"
        lines.append(f"{i}. {opt} —— {len(voters)} 票（{pct}）")
        if who:
            lines.append(f"   {who}")
    lines.append(f"\n共 {total} 票　发起人：{_nick_of(group_key, v['发起人'])}")
    lines.append(qq_f())
    return "\n".join(lines)


@zc_command("结束投票")
async def end_vote(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    v = cfg.get("投票")
    if not v:
        return "当前没有进行中的投票"
    if not (is_master(cfg, user_key) or is_qq_admin(ctx) or v["发起人"] == user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n只有发起人或管理员可以结束投票"}}]
    total = sum(len(x) for x in v["选项"].values())
    ranking = sorted(v["选项"].items(), key=lambda x: -len(x[1]))
    lines = [qq_t("投票结果")]
    for i, (opt, voters) in enumerate(ranking, 1):
        medal = ["🥇", "🥈", "🥉"][i - 1] if i <= 3 else f"{i}."
        lines.append(f"{medal} {opt} —— {len(voters)} 票")
    if ranking and len(ranking[0][1]) > 0:
        lines.append(f"\n🎉 结果：【{ranking[0][0]}】胜出")
    lines.append(f"共 {total} 人参与")
    lines.append(qq_f())
    cfg.pop("投票", None)
    save_group(group_config)
    return "\n".join(lines)


@zz_command(r"^发起报名\s*(.*)$")
async def start_signup(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if cfg.get("报名") and not cfg["报名"].get("结束"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n本群已经有一个进行中的报名了\n请先发【结束报名】"}}]
    arg = ctx.match.group(1).strip()
    title, limit = "群报名", 0
    if arg:
        if "|" in arg or "｜" in arg:
            # 兼容老写法：活动名|上限
            parts = [p.strip() for p in re.split(r"[|｜]", arg) if p.strip()]
            if parts:
                title = parts[0]
                if len(parts) > 1 and parts[1].isdigit():
                    limit = int(parts[1])
        elif arg.isdigit():
            limit = int(arg)
        else:
            # 新写法：发起报名 开黑 3 / 发起报名 开黑 3人
            toks = arg.split()
            if toks and re.fullmatch(r"\d+\s*人?", toks[-1]):
                limit = int(re.sub(r"\D", "", toks[-1]))
                title = " ".join(toks[:-1]) or "群报名"
            else:
                title = arg
    cfg["报名"] = {"标题": title, "上限": limit, "名单": [],
                   "发起人": user_key, "结束": False}
    save_group(group_config)
    tip = f"（上限 {limit} 人）" if limit else "（不限人数）"
    return (qq_t("报名开始") + "\n"
            f"{tip}\n\n"
            f"发【报名】加入\n"
            f"发【取消报名】退出\n"
            f"发【报名名单】查看\n"
            f"发【结束报名】收尾\n"
            + qq_f())


@zc_command("报名")
async def do_signup(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    s = cfg.get("报名")
    if not s or s.get("结束"):
        return "当前没有进行中的报名\n发起方法：发起报名 活动名 人数\n例如：发起报名 开黑 3"
    lst = s["名单"]
    if any(item[0] == user_key for item in lst):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你已经报名过了"}}]
    if s.get("上限") and len(lst) >= s["上限"]:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n名额已满（{s['上限']} 人）"}}]
    lst.append([user_key, ctx.nickname])
    save_group(group_config)
    reward = _activity_reward(group_key, user_key, "报名", ACTIVITY_SIGNUP_REWARD)
    reward_text = f"\n🎁 活动奖励：钻石 +{reward}" if reward else ""
    extra = f"/{s['上限']}" if s.get("上限") else ""
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n报名成功！当前 {len(lst)}{extra} 人{reward_text}"}}]


@zc_command("取消报名")
async def cancel_signup(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    s = cfg.get("报名")
    if not s or s.get("结束"):
        return "当前没有进行中的报名"
    lst = s["名单"]
    before = len(lst)
    lst[:] = [item for item in lst if item[0] != user_key]
    if len(lst) == before:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你还没有报名"}}]
    save_group(group_config)
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n已取消报名，当前 {len(lst)} 人"}}]


@zc_command("报名名单")
async def signup_list(ctx):
    group_key = str(ctx.group_id)
    cfg = group_config[group_key]
    s = cfg.get("报名")
    if not s:
        return "当前没有报名"
    lst = s["名单"]
    lines = [qq_t("报名名单")]
    if not lst:
        lines.append("（还没有人报名）")
    for i, (qq, nick) in enumerate(lst, 1):
        lines.append(f"{i}. {nick}")
    if s.get("上限"):
        lines.append(f"\n上限 {s['上限']} 人，已报 {len(lst)} 人")
    else:
        lines.append(f"\n已报 {len(lst)} 人")
    if s.get("结束"):
        lines.append("（报名已结束）")
    lines.append(qq_f())
    return "\n".join(lines)


@zc_command("结束报名")
async def end_signup(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    s = cfg.get("报名")
    if not s:
        return "当前没有报名"
    if s.get("结束"):
        return "报名已经结束了"
    if not (is_master(cfg, user_key) or is_qq_admin(ctx) or s["发起人"] == user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n只有发起人或管理员可以结束报名"}}]
    s["结束"] = True
    save_group(group_config)
    return f"报名已结束\n最终 {len(s['名单'])} 人：{'、'.join(n for _, n in s['名单'][:10])}"


@zc_command("抽幸运儿", "活动幸运儿")
async def draw_lucky(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    s = cfg.get("报名")
    if not s or len(s.get("名单") or []) < 2:
        return "抽幸运儿需要当前报名至少有 2 人\n先发【发起报名 活动名】，再邀请大家【报名】"
    if not (is_master(cfg, user_key) or is_qq_admin(ctx) or s.get("发起人") == user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n只有报名发起人或管理员可以抽幸运儿"}}]
    if s.get("幸运儿"):
        # 旧数据兜底：已经抽过的报名直接清掉
        cfg.pop("报名", None)
        save_group(group_config)
        return (f"本场幸运儿已经产生：{_nick_of(group_key, s['幸运儿'])}\n"
                "本次报名已删除，想再抽请重新发起报名")
    winner = random.choice(s["名单"])
    winner_qq = winner[0]
    act_title = str(s.get("标题") or s.get("活动名") or "活动")
    member_count = len(s.get("名单") or [])
    reward = _activity_reward(group_key, winner_qq, "幸运儿", ACTIVITY_LUCKY_REWARD)
    # 幸运儿成就计数（check_new 会在下次发言时结算）
    bump_ach(user_data[group_key][winner_qq], "活动幸运儿")
    save_data(user_data)
    # 抽完即删除本次报名：想再抽必须重新发起报名
    cfg.pop("报名", None)
    save_group(group_config)
    reward_text = (f"🎁 活动奖励：钻石 +{reward}" if reward
                   else "🎁 今日幸运儿奖励已领取过，本次仅公示结果")
    nick = _nick_of(group_key, winner_qq)
    if not nick or str(nick).isdigit():
        nick = f"群友{str(winner[0])[-4:]}"
    # 正常情况下群友只会看到这张卡；text 是图片渲染/发送失败时的兜底
    segs = [{"type": "text", "data": {"text": "\n"
             + qq_t("活动幸运儿") + "\n"
             f"🎉 恭喜【{nick}】脱颖而出！\n"
             f"{reward_text}\n" + qq_f()}},
            {"type": "image", "data": {"lucky_card": {
                "昵称": nick,
                "活动名": act_title,
                "人数": member_count,
                "奖励": ACTIVITY_LUCKY_REWARD,
                "状态": "奖励已发放" if reward else "今日已领过，本次仅公示",
                "日期": today_str(),
            }}}]
    return segs

