# -*- coding: utf-8 -*-
"""群管面板 / 开关 / 违禁词 / 黑白名单 / 禁言 / 改名 / 踢人 / 验证

从 bot.py 拆分出来的插件；导入即自动注册指令（@zc_command / @zz_command）。
"""
import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403
import time
import random
import dbstore as _DB  # 清除数据时直接删库行（save_data 的缩水保护会跳过删除）


_pending_confirm = {}


_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t

# ============ 解封 ============
@zz_command(r"^(解封|释放|解放|解除待踢)\s*(.*)$")
async def jiefeng(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]

    if not (is_super(cfg, user_key) or ctx.role == "owner"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n仅主人和群主可执行此操作"}}]

    target = get_at_qq(ctx)
    if not target:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n请艾特要解封的人"}}]

    target = str(target)
    dai = cfg.setdefault("待踢", [])

    await jinyan_user(ctx.ws, group_key, target, 0)

    removed = False
    if target in dai:
        dai.remove(target)
        removed = True

    hei = cfg.get("黑名单", [])
    if target in hei:
        hei.remove(target)

    if group_key in user_data and target in user_data[group_key]:
        nick = user_data[group_key][target].get("昵称", "")
        init_user(group_key, target)
        user_data[group_key][target]["昵称"] = nick
        user_data[group_key][target]["验证"] = 1

    save_group(group_config)
    save_data(user_data)

    tip = "已从待踢名单移除，" if removed else "该用户不在待踢名单中，但"
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n{tip}已解禁 {target}\n用户已恢复为正常状态，可以继续玩耍了"}}]


# ============ 群管面板 ============
@zc_command("群管系统", "群管")
async def qunguan(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if is_qq_admin(ctx) or is_whitelist(cfg, user_key) or is_super(cfg, user_key):
        def _mark(key, default="关"):
            return "🟢" if cfg.get(key, default) == "开" else "⚪"

        running = "🔴 关机中" if cfg.get("关机") == "开" else "🟢 运行中"
        return (qq_t("群管系统") + "\n"
                f"♡ Q群：{ctx.group_id}　{running}\n"
                f"♪ {qq_e('变色钻石')}人机验证 {_mark('人机验证')}\n"
                f"♪ {qq_e('变色钻石')}权限卡牌 {_mark('权限卡牌')}\n"
                f"♪ {qq_e('变色钻石')}违禁词 {_mark('违禁词处理')}\n"
                f"♪ {qq_e('变色钻石')}世界事件 {_mark('世界事件')}\n"
                f"♪ {qq_e('四叶草')}整点报时 {_mark('整点报时', '开')}\n"
                f"♪ {qq_e('四叶草')}报时图 {_mark('整点报时图', '开')}\n"
                f"♪ {qq_e('四叶草')}报时语音 {_mark('整点报时语音', '开')}\n"
                f"♪ {qq_e('姜饼人')}今日要闻 {_mark('今日要闻', '开')}\n"
                f"♪ {qq_e('姜饼人')}今日热榜 {_mark('今日热榜', '开')}\n"
                f"♪ {qq_e('姜饼人')}群日报 {_mark('群日报', '开')}\n"
                f"♪ {qq_e('姜饼人')}群周报 {_mark('群周报', '开')}\n"
                + qq_f() + "\n"
                f"💡 使用说明:\n"
                f"  · 禁言@某人 时长 | 解禁@某人 | 踢人@某人　\n"
                f"  · 人机验证 开/关\n"
                f"  · 黑名单 白名单 违禁词 清除数据 数据操作（仅主人）")
    else:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n您没有权限哦~"}}]


# ============ 开关命令 ============
@zz_command(r"^违禁词\s*(开|关)$")
async def switch_weici(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_super(cfg, user_key) or is_qq_admin(ctx)):
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]
    val = ctx.match.group(1)
    cfg["违禁词处理"] = val
    save_group(group_config)
    return f"违禁词处理已{val}"


@zz_command(r"^权限卡牌\s*(开|关)$")
async def switch_kapai(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_super(cfg, user_key) or is_qq_admin(ctx)):
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]
    val = ctx.match.group(1)
    cfg["权限卡牌"] = val
    save_group(group_config)
    return f"权限卡牌已{val}"


@zz_command(r"^人机验证\s*(开|关)$")
async def switch_renji(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_super(cfg, user_key) or is_qq_admin(ctx)):
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]
    val = ctx.match.group(1)
    cfg["人机验证"] = val
    save_group(group_config)
    return f"人机验证已{val}"


@zz_command(r"^整点报时\s*(开|关)$")
async def switch_baoshi(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_super(cfg, user_key) or is_qq_admin(ctx)):
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]
    val = ctx.match.group(1)
    cfg["整点报时"] = val
    save_group(group_config)
    if val == "开":
        return (f"整点报时已开启\n每天 8~22 点的整点，机器人会发送：\n"
                f"🕗 时间/日期/节日的文字报时\n🎙️ 一句随机每日一言的语音（8 号音色）\n"
                f"💡 子开关：整点报时图 开/关、整点报时语音 开/关")
    return "整点报时已关闭"


@zz_command(r"^整点报时图\s*(开|关)$")
async def switch_baoshi_img(ctx):
    """整点报时图：开=发卡片图（默认），关=发文字+图片"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_super(cfg, user_key) or is_qq_admin(ctx)):
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]
    val = ctx.match.group(1)
    cfg["整点报时图"] = val
    save_group(group_config)
    if val == "开":
        return "整点报时图已开启：整点报时发送卡片图"
    return "整点报时图已关闭：整点报时发送文字+图片"


@zz_command(r"^整点报时语音\s*(开|关)$")
async def switch_baoshi_voice(ctx):
    """整点报时语音：开=发送每日一言语音（默认），关=不发送语音"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_super(cfg, user_key) or is_qq_admin(ctx)):
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]
    val = ctx.match.group(1)
    cfg["整点报时语音"] = val
    save_group(group_config)
    if val == "开":
        return "整点报时语音已开启：整点报时附带每日一言语音"
    return "整点报时语音已关闭：整点报时不再发送语音"


@zz_command(r"^整点报时$")
async def baoshi_status(ctx):
    """只发「整点报时」时给状态和用法，避免这句话落到 AI 聊天"""
    cfg = group_config[str(ctx.group_id)]
    state = cfg.get("整点报时", "开")
    return (
        f"整点报时当前：{state}\n"
        "每天 8~22 点整点播报（时间、日期、节日 + 每日一言语音）\n"
        "切换：【整点报时 开】或【整点报时 关】\n"
        "子开关：【整点报时图 开/关】【整点报时语音 开/关】"
    )


@zz_command(r"^整点报时图$")
async def baoshi_img_status(ctx):
    """只发「整点报时图」时给状态，避免落到 AI 聊天"""
    cfg = group_config[str(ctx.group_id)]
    state = cfg.get("整点报时图", "开")
    return (f"整点报时图当前：{state}\n"
            "切换：【整点报时图 开】或【整点报时图 关】")


@zz_command(r"^整点报时语音$")
async def baoshi_voice_status(ctx):
    """只发「整点报时语音」时给状态，避免落到 AI 聊天"""
    cfg = group_config[str(ctx.group_id)]
    state = cfg.get("整点报时语音", "开")
    return (f"整点报时语音当前：{state}\n"
            "切换：【整点报时语音 开】或【整点报时语音 关】")


@zz_command(r"^今日要闻\s*(开|关)$")
async def switch_news(ctx):
    """今日要闻开关：白名单以上可控。每天 12 点前的整点报时顺带推送一张要闻卡片。"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_super(cfg, user_key) or is_qq_admin(ctx) or is_whitelist(cfg, user_key)):
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]
    val = ctx.match.group(1)
    cfg["今日要闻"] = val
    save_group(group_config)
    if val == "开":
        return ("今日要闻已开启\n"
                "📰 每天 12 点前的整点报时，会顺带推送一张今日要闻卡片（每天 1 次）\n"
                "需同时开启【整点报时】")
    return "今日要闻已关闭"


@zz_command(r"^今日热榜\s*(开|关)$")
async def switch_hot(ctx):
    """今日热榜开关：白名单以上可控。每天 21 点整点报时推送一张热榜卡片。"""
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_super(cfg, user_key) or is_qq_admin(ctx) or is_whitelist(cfg, user_key)):
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]
    val = ctx.match.group(1)
    cfg["今日热榜"] = val
    save_group(group_config)
    if val == "开":
        return ("今日热榜已开启\n"
                "🔥 每天 21:00 整点报时，会推送一张今日热榜卡片前 15 条（每天 1 次）\n"
                "需同时开启【整点报时】")
    return "今日热榜已关闭"


@zz_command(r"^(?:入群欢迎|退群提醒|欢迎表情)\s*(开|关)$")
async def switch_member_notice(ctx):
    # QQ 官方机器人不下发群成员进出事件，这三个开关改了也不会生效，直接说明
    return ("该功能已下线：官方机器人收不到「有人进群 / 有人退群」的事件，"
            "入群欢迎、欢迎表情、退群提醒都无法触发")


@zz_command(r"^防撤回\s*(开|关)$")
async def switch_anti_recall(ctx):
    # 官方机器人收不到撤回事件，开了也不会触发，直接说明
    return ("该功能已下线：官方机器人收不到「消息撤回」事件，"
            "防撤回无法生效（撤回别人的消息也只在机器人自己发过的近期消息上可用）")


# ============ 违禁词管理 ============
@zc_command("违禁词", "查看违禁词", "查违禁词")
async def weijinci(ctx):
    group_key = str(ctx.group_id)
    cfg = group_config[group_key]
    wei = cfg.setdefault("违禁词", [])
    if not wei:
        return (qq_t("违禁词库") + "\n"
                f"Q群：{group_key}\n\n"
                f"本群违禁词：\n(空)\n\n"
                + qq_f() + "\n"
                f"💡 加违禁词 xx\n"
                f"💡 删违禁词 xx")
    else:
        return (qq_t("违禁词库") + "\n"
                f"Q群：{group_key}\n\n"
                f"本群违禁词：\n{wei}\n\n"
                + qq_f() + "\n"
                f"💡 加违禁词 xx\n"
                f"💡 删违禁词 xx")


@zz_command(r"^(加|添加|增加)违禁词\s*(.+)$")
async def jiawei(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    wei = cfg.setdefault("违禁词", [])
    if is_qq_admin(ctx) or is_super(cfg, user_key):
        val = ctx.match.group(2)
        if val not in wei:
            wei.append(val)
            save_group(group_config)
            log_here("加违禁词", "", val)
            return "添加成功!"
        else:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": f"\n违禁词已经存在了哦~\n本群违禁词:\n{wei}"}}]
    else:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]


@zz_command(r"^(删|删除)违禁词\s*(.+)$")
async def shanwei(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    wei = cfg.setdefault("违禁词", [])
    if is_qq_admin(ctx) or is_super(cfg, user_key):
        val = ctx.match.group(2)
        if val in wei:
            wei.remove(val)
            save_group(group_config)
            log_here("删违禁词", "", val)
            return "删除成功!"
        else:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": f"\n违禁词不存在哦~\n本群违禁词:\n{wei}"}}]
    else:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]


# ============ 清除数据 ============
# 注意：这几个指令只清【当前群】。清空全部数据只给【本群主人】
# 所有清除操作都需要二次验证码确认（4位随机码，120秒内有效）

def _gen_confirm_code(group_key, user_key, action):
    code = str(random.randint(1000, 9999))
    expire = time.time() + 120
    _pending_confirm[(group_key, user_key)] = (code, expire, action)
    return code


@zc_command("清除数据", "清除群数据", "清除用户数据")
async def qingchu(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    if group_key not in group_config:
        return "当前群未注册"
    cfg = group_config[group_key]
    if not is_master(cfg, user_key):  # 删除数据是主人专属，小主人也不行
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n仅本群主人可用（小主人无删除数据权限）"}}]

    clean = re.sub(r"\[CQ:.*?\]", "", ctx.raw_message).strip()
    if clean == "清除用户数据":
        action = "qingchu_user"
        code = _gen_confirm_code(group_key, user_key, action)
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": (
            f"\n⚠️ 【清除用户数据】二次确认\n"
            f"将清除本群所有用户的资产、背包、成就等数据\n"
            f"请发送验证码：【{code}】确认执行\n"
            f"验证码120秒内有效"
        )}}]
    if clean in ("清除数据", "清除群数据"):
        action = "qingchu_group"
        code = _gen_confirm_code(group_key, user_key, action)
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": (
            f"\n⚠️ 【清除群数据】二次确认\n"
            f"将清除本群全部数据（用户 + 群配置）\n"
            f"请发送验证码：【{code}】确认执行\n"
            f"验证码120秒内有效"
        )}}]
    return None


@zc_command("清除全部数据", "清空全部数据")
async def qingchu_all(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    if group_key not in group_config:
        return "当前群未注册"
    cfg = group_config[group_key]
    if not is_master(cfg, user_key):  # 删除数据是主人专属，小主人也不行
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n仅本群主人可用（小主人无删除数据权限）"}}]

    action = "qingchu_all"
    code = _gen_confirm_code(group_key, user_key, action)
    return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": (
        f"\n⚠️ 【清除全部数据】二次确认\n"
        f"将清空所有群与所有用户的全部数据\n"
        f"请发送验证码：【{code}】确认执行\n"
        f"验证码120秒内有效"
    )}}]


@zz_command(r"^\d{4}$")
async def confirm_clear(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    code_input = ctx.match.group(0)
    record = _pending_confirm.get((group_key, user_key))
    if not record:
        return None
    expected_code, expire, action = record
    if time.time() > expire:
        _pending_confirm.pop((group_key, user_key), None)
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n⚠️ 验证码已过期，请重新发送清除指令"}}]
    if code_input != expected_code:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n⚠️ 验证码错误，已取消本次操作"}}]

    _pending_confirm.pop((group_key, user_key), None)

    if group_key not in group_config:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n当前群未注册"}}]
    cfg = group_config[group_key]
    if not is_master(cfg, user_key):  # 删除数据的确认执行同样是主人专属
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n仅本群主人可用（小主人无删除数据权限）"}}]

    if action == "qingchu_user":
        user_data.pop(group_key, None)
        save_data(user_data)
        _DB.delete_group_users(group_key)
        log_here("清除用户数据")
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n✅ 已清除【本群】所有用户数据\n⚠️本群用户的资产、背包已清空"}}]
    elif action == "qingchu_group":
        user_data.pop(group_key, None)
        group_config.pop(group_key, None)
        save_data(user_data)
        save_group(group_config)
        _DB.delete_group_users(group_key)
        log_here("清除群数据")
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": (
            "\n✅ 已清除【本群】全部数据（用户 + 群配置）\n"
            "⚠️本群已变回未注册状态，请重新@机器人发送【初始化】注册"
        )}}]
    elif action == "qingchu_all":
        log_op(str(ctx.group_id), user_key, ctx.nickname, "清空全部数据")
        user_data.clear()
        group_config.clear()
        save_data(user_data)
        save_group(group_config)
        _DB.clear_all()
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": (
            "\n✅ 已清空所有群与所有用户的全部数据\n⚠️请重新@机器人发送【初始化】注册"
        )}}]
    return None


# ============ 黑名单 ============
@zc_command("黑名单", "群聊黑名单", "群黑名单", "查看黑名单")
async def heimingdan(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    hei = cfg.get("黑名单", [])
    bai = cfg.get("白名单", [])
    if is_qq_admin(ctx) or is_whitelist(cfg, user_key) or is_super(cfg, user_key):
        hei_text = "\n".join(str(i) for i in hei) if hei else "（空）"
        return (qq_t("黑名单库") + "\n"
                f"{hei_text}\n\n"
                + qq_f() + "\n"
                f"💡 加入黑名单 @某人\n"
                f"💡 移除黑名单 QQ号")
    else:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]


@zc_command("加入黑名单", "添加黑名单", "加黑名单")
async def jiahei(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    hei = cfg.setdefault("黑名单", [])
    bai = cfg.setdefault("白名单", [])
    if ctx.role == "owner" or is_super(cfg, user_key):
        at = get_at_qq(ctx)
        if at:
            deny = await check_target_permission(ctx, cfg, at)
            if deny:
                return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": f"\n{deny}"}}]
            if at in hei:
                return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n这个人已经在黑名单里了哦~"}}]
            msg_extra = ""
            if at in bai:
                bai.remove(at)
                msg_extra = "\n(已自动从白名单移除)"
            hei.append(at)
            save_group(group_config)
            log_here("加黑名单", at)
            return f"添加成功\n您已成功将{at}加入黑名单{msg_extra}"
        else:
            return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n请艾特你要加入黑名单的人"}}]
    else:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]


@zc_command("移除黑名单", "删除黑名单", "删黑名单")
async def shanhei(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    hei = cfg.setdefault("黑名单", [])
    if ctx.role == "owner" or is_super(cfg, user_key):
        at = get_at_qq(ctx)
        if at:
            deny = await check_target_permission(ctx, cfg, at)
            if deny:
                return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": f"\n{deny}"}}]
            if at in hei:
                hei.remove(at)
                save_group(group_config)
                log_here("移除黑名单", at)
                return f"删除成功\n您已成功将{at}移除黑名单"
            else:
                return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n这个人不在黑名单里哦~"}}]
        else:
            return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n请艾特你要移除黑名单的人"}}]
    else:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]


# ============ 白名单 ============
@zc_command("白名单", "权限白名单", "群白名单", "查看白名单")
async def baimingdan(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    bai = cfg.get("白名单", [])
    if is_qq_admin(ctx) or is_whitelist(cfg, user_key) or is_super(cfg, user_key):
        if bai:
            lines = []
            for qq in bai:
                nick = user_data.get(group_key, {}).get(str(qq), {}).get("昵称", "")
                lines.append(f"{qq} ({nick})" if nick else f"{qq}")
            bai_text = "\n".join(lines)
        else:
            bai_text = "（空）"
        return (qq_t("白名单库") + "\n"
                f"(拥有部分管理员权限)\n"
                f"{bai_text}\n\n"
                + qq_f() + "\n"
                f"💡 加入白名单 @某人\n"
                f"💡 移除白名单 @某人")
    else:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]


@zc_command("加入白名单", "加白名单", "增加白名单", "添加白名单")
async def jiabai(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    bai = cfg.setdefault("白名单", [])
    hei = cfg.get("黑名单", [])
    if ctx.role == "owner" or is_super(cfg, user_key):
        at = get_at_qq(ctx)
        if at:
            deny = await check_target_permission(ctx, cfg, at)
            if deny:
                return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": f"\n{deny}"}}]
            if at in bai:
                return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n这个人已经在白名单里了哦~"}}]
            if at in hei:
                return [{"type": "at", "data": {"qq": user_key}},
                        {"type": "text", "data": {"text": f"\n⚠️ {at} 在黑名单中\n如确认加入白名单，请发送：确认加入白名单@{at}"}}]
            bai.append(at)
            save_group(group_config)
            log_here("加白名单", at)
            return f"添加成功\n您已成功将{at}加入白名单"
        else:
            return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n请艾特你要加入白名单的人"}}]
    else:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]


@zc_command("确认加入白名单")
async def queren_jiabai(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    bai = cfg.setdefault("白名单", [])
    hei = cfg.get("黑名单", [])
    if ctx.role == "owner" or is_super(cfg, user_key):
        at = get_at_qq(ctx)
        if not at:
            return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n请艾特要加入白名单的人"}}]
        deny = await check_target_permission(ctx, cfg, at)
        if deny:
            return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": f"\n{deny}"}}]
        if at in bai:
            return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n这个人已经在白名单里了哦~"}}]
        if at in hei:
            hei.remove(at)
        bai.append(at)
        save_group(group_config)
        await jinyan_user(ctx.ws, group_key, at, 0)
        return f" 已将 {at} 从黑名单移出并加入白名单，同时解除禁言"
    else:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]


@zc_command("移除白名单", "删除白名单", "删白名单")
async def shanbai(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    bai = cfg.setdefault("白名单", [])
    if ctx.role == "owner" or is_super(cfg, user_key):
        at = get_at_qq(ctx)
        if at:
            deny = await check_target_permission(ctx, cfg, at)
            if deny:
                return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": f"\n{deny}"}}]
            if at in bai:
                bai.remove(at)
                save_group(group_config)
                log_here("移除白名单", at)
                return f"删除成功\n您已成功将{at}移除白名单"
            else:
                return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n这个人不在白名单里哦~"}}]
        else:
            return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n请艾特你要移除白名单的人"}}]
    else:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]


# ============ 禁言与解禁 ============
@zz_command(r"^(禁言|禁)\s*(\d+)\s*(分钟)?$")
async def jinyan(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    bai = cfg.get("白名单", [])
    target = get_at_qq(ctx)
    if not target:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n请艾特你要禁言的人"}}]
    if target == user_key:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n不能禁言自己哦~"}}]

    deny = await check_target_permission(ctx, cfg, target)
    if deny:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": f"\n{deny}"}}]

    minutes = int(ctx.match.group(2))
    if minutes <= 0:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n禁言时间必须大于 0 分钟"}}]
    if minutes > 43200:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n单次最多禁言 43200 分钟（30 天）"}}]
    duration = minutes * 60

    if is_qq_admin(ctx) or is_super(cfg, user_key):
        ok = await jinyan_user(ctx.ws, group_key, target, duration)
        if not ok:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n禁言失败：机器人可能不是管理员，或对方权限高于机器人"}}]
        init_user(group_key, user_key)
        bump_ach(user_data[group_key][user_key], "禁言次数")
        return [{"type": "at", "data": {"qq": target}}, {"type": "text", "data": {"text": f"\n已被禁言 {minutes} 分钟"}}]

    if user_key in bai:
        if cfg.get("权限卡牌", "关") == "关":
            return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n本群权限卡牌已关闭，无法使用"}}]
        init_user(group_key, user_key)
        user = user_data[group_key][user_key]
        cards = user["禁言卡"]
        if cards > 0:
            ok = await jinyan_user(ctx.ws, group_key, target, duration)
            if not ok:
                return [{"type": "at", "data": {"qq": user_key}},
                        {"type": "text", "data": {"text": "\n禁言失败，未扣除禁言卡（机器人不是管理员或对方权限高于机器人）"}}]
            user["禁言卡"] = cards - 1
            bump_ach(user, "禁言次数")
            save_data(user_data)
            return [{"type": "at", "data": {"qq": target}},
                    {"type": "text", "data": {"text": f"\n已被禁言 {minutes} 分钟\n(消耗 1 张禁言卡，剩余 {cards - 1} 张)"}}]
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您的禁言卡不足哦~"}}]

    return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]


@zz_command(r"^(解禁|解)$")
async def jiejin(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    bai = cfg.get("白名单", [])
    target = get_at_qq(ctx)
    if not target:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n请艾特你要解禁的人"}}]
    if target == user_key:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n无法操作哦~"}}]

    deny = await check_target_permission(ctx, cfg, target)
    if deny:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": f"\n{deny}"}}]

    if is_qq_admin(ctx) or is_super(cfg, user_key):
        ok = await jinyan_user(ctx.ws, group_key, target, 0)
        if not ok:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n解禁失败：机器人可能不是管理员"}}]
        return [{"type": "at", "data": {"qq": target}}, {"type": "text", "data": {"text": "\n解禁成功"}}]

    if user_key in bai:
        if cfg.get("权限卡牌", "关") == "关":
            return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n本群权限卡牌已关闭，无法使用"}}]
        init_user(group_key, user_key)
        user = user_data[group_key][user_key]
        cards = user["解禁卡"]
        if cards > 0:
            ok = await jinyan_user(ctx.ws, group_key, target, 0)
            if not ok:
                return [{"type": "at", "data": {"qq": user_key}},
                        {"type": "text", "data": {"text": "\n解禁失败，未扣除解禁卡（机器人可能不是管理员）"}}]
            user["解禁卡"] = cards - 1
            save_data(user_data)
            return [{"type": "at", "data": {"qq": target}},
                    {"type": "text", "data": {"text": f"\n解禁成功\n(消耗 1 张解禁卡，剩余 {cards - 1} 张)"}}]
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您的解禁卡不足哦~"}}]

    return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]


# ============ 踢人卡 ============
@zz_command(r"^(?:踢|踢人|踢出|移出)\s*$")
async def ti_card(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    bai = cfg.get("白名单", [])
    target = get_at_qq(ctx)
    if not target:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n请艾特你要踢出群的人"}}]
    if target == user_key:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n不能踢自己哦~"}}]

    deny = await check_target_permission(ctx, cfg, target)
    if deny:
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": f"\n{deny}"}}]

    if is_qq_admin(ctx) or is_super(cfg, user_key):
        ok = await ti_user(ctx.ws, group_key, target, reject=False)
        if not ok:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n踢人失败：机器人可能不是管理员，或对方权限高于机器人"}}]
        init_user(group_key, user_key)
        bump_ach(user_data[group_key][user_key], "踢人次数")
        return [{"type": "at", "data": {"qq": target}}, {"type": "text", "data": {"text": "\n已移出群聊"}}]

    if user_key in bai:
        if cfg.get("权限卡牌", "关") == "关":
            return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n本群权限卡牌已关闭，无法使用"}}]
        init_user(group_key, user_key)
        user = user_data[group_key][user_key]
        cards = user["踢人卡"]
        if cards > 0:
            ok = await ti_user(ctx.ws, group_key, target, reject=False)
            if not ok:
                return [{"type": "at", "data": {"qq": user_key}},
                        {"type": "text", "data": {"text": "\n踢人失败，未扣除踢人卡（机器人不是管理员或对方权限高于机器人）"}}]
            user["踢人卡"] = cards - 1
            bump_ach(user, "踢人次数")
            save_data(user_data)
            return [{"type": "at", "data": {"qq": target}},
                    {"type": "text", "data": {"text": f"\n已移出群聊\n(消耗 1 张踢人卡，剩余 {cards - 1} 张)"}}]
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您的踢人卡不足哦~"}}]

    return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]


# ============ 处理黑名单 ============
@zc_command("处理黑名单")
async def chuli_heimingdan(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    bai = cfg.get("白名单", [])
    if not (is_qq_admin(ctx) or is_super(cfg, user_key) or user_key in bai):
        return [{"type": "at", "data": {"qq": user_key}}, {"type": "text", "data": {"text": "\n您没有权限哦~"}}]
    dai = cfg.setdefault("待踢", [])
    if not dai:
        return "当前没有待踢名单哦~"
    kicked = []
    for qq in dai[:]:
        await ti_user(ctx.ws, group_key, qq, reject=False)
        kicked.append(qq)
    cfg["待踢"] = []
    save_group(group_config)
    return f" 已处理 {len(kicked)} 人：\n" + "\n".join(kicked)


# ============ 主人刷新群权限缓存 + 清空 AI 聊天历史 ============
@zz_command(r"^刷新$")
async def refresh_group_info(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not is_super(cfg, user_key):
        return None  # 普通人说一句"刷新"不该被怼，直接忽略
    # 只重新拉取权限缓存；群名片/头衔设置在初始化时做一次就够了
    await init_group(ctx.ws, group_key, ctx.self_id, set_identity=False)
    save_group(group_config)
    if await ai_clear_history():
        extra = "\nAI 聊天记录已清空"
    else:
        extra = "\n（AI 服务未启动，聊天历史未能清空）"
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n群权限缓存已重新加载" + extra}}]


# ============ 开关机 / 小主人 ============








# ============ 开关机 / 小主人 ============
def _minimaster_label(group_key, cfg):
    mm = cfg.get("小主人")
    if not mm:
        return "未设置（主人发【添加小主人@某人】）"
    u = user_data.get(str(group_key), {}).get(str(mm), {})
    return f"{u.get('昵称') or mm}（{mm}）"


@zc_command("关机")
async def power_off(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_super(cfg, user_key) or ctx.role == "owner"):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n仅主人、小主人或群主可以关机"}}]
    if cfg.get("关机") == "开":
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n已经处于关机状态了"}}]
    cfg["关机"] = "开"
    save_group(group_config)
    log_here("关机")
    bot.allow_power_off_notice(group_key)   # 放行下面这一条「已关机」，之后全静默
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                "\n💤 已关机\n"
                "除【开机】外，所有指令、统计与 AI 聊天全部暂停\n"
                "恢复请发【开机】（主人/小主人/群主）")}}]


@zc_command("开机")
async def power_on(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    # 能走到这里说明已通过 bot.py 的关机闸门（主人/小主人/群主）
    if cfg.get("关机") != "开":
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n正在运行中，不需要开机"}}]
    cfg["关机"] = "关"
    save_group(group_config)
    log_here("开机")
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n✅ 已开机，所有功能恢复正常"}}]


@zz_command(r"^(?:添加小主人|设置小主人)(?:\s*(\d+))?$")
async def add_minimaster(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not is_master(cfg, user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n只有主人可以任命小主人"}}]
    target = get_at_qq(ctx) or (ctx.match.group(1) if ctx.match else None)
    if not target:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n发【添加小主人@某人】或【添加小主人 QQ号】\n"
                    "小主人名额只有 1 个，除删除数据外权限与主人相同")}}]
    target = str(target)
    if target == user_key:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n你就是主人，不需要再当小主人"}}]
    old = cfg.get("小主人")
    cfg["小主人"] = target
    cfg.pop("AI小主人授权", None)     # 换人后 AI 开关权限重新审批
    save_group(group_config)
    log_here("添加小主人", target)
    old_text = f"\n（原小主人 {old} 已被替换）" if old and str(old) != target else ""
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": (
                f"\n✅ 已任命 {target} 为小主人{old_text}\n"
                "权限与主人相同，但不能删除数据\n"
                "发【移除小主人】可收回")}}]


@zz_command(r"^(?:移除小主人|撤销小主人|取消小主人)\s*$")
async def remove_minimaster(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not is_master(cfg, user_key):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n只有主人可以移除小主人"}}]
    old = cfg.pop("小主人", None)
    if not old:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n当前没有设置小主人"}}]
    cfg.pop("AI小主人授权", None)
    save_group(group_config)
    log_here("移除小主人", str(old))
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n✅ 已移除小主人 {old}"}}]


# ============ 人机验证 ============
def need_verify(ctx, cfg, user_key):
    if cfg.get("人机验证", "关") == "关":
        return False
    if is_super(cfg, user_key):
        return False
    if ctx.role in ("owner", "admin"):
        return False
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    if user.get("验证") == 1:
        return False
    return True


async def verify_timeout_task(websocket, group_key, user_key, key):
    _op_ctx.set(None)  # 系统自动操作，不算某个人干的
    try:
        await asyncio.sleep(120)
    finally:
        pending_verify_tasks.pop(key, None)
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    if user.get("验证") == 1:
        return

    cfg = group_config.get(group_key)
    if not cfg or not user.get("验证答案"):
        return

    dai = cfg.setdefault("待踢", [])
    if user_key not in dai:
        dai.append(user_key)
    user["验证答案"] = None
    save_data(user_data)
    save_group(group_config)
    await jinyan_user(websocket, group_key, user_key, 7 * 24 * 3600)
    await websocket.send(json.dumps({
        "action": "send_group_msg",
        "params": {
            "group_id": int(group_key),
            "message": [
                {"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n超时未回答，疑似人机，已加入待踢名单"}}
            ]
        }
    }))


async def handle_verify(ctx, group_key, user_key, cfg, clean_text):
    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    if user.get("验证答案") is None:
        a = random.randint(1, 50)
        b = random.randint(1, 50)
        answer = a + b
        user["验证答案"] = answer
        user["验证"] = 0
        user["验证错误次数"] = 0
        save_data(user_data)
        key = f"{group_key}_{user_key}"
        if key in pending_verify_tasks:
            pending_verify_tasks[key].cancel()
        task = asyncio.create_task(verify_timeout_task(ctx.ws, group_key, user_key, key))
        pending_verify_tasks[key] = task
        return [
            {"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": f"\n接下来进行人机验证\n请回答：{a} + {b} = ?\n限时 2 分钟，仅回复数字"}}
        ]
    m = re.search(r"\d+", clean_text)
    if not m:
        return [
            {"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n请回复纯数字答案"}}
        ]
    answer = int(m.group())
    if answer == user["验证答案"]:
        user["验证"] = 1
        user["验证答案"] = None
        user["验证错误次数"] = 0
        key = f"{group_key}_{user_key}"
        task = pending_verify_tasks.pop(key, None)
        if task:
            task.cancel()
        gift_text = ""
        # 新手礼包只发一次，否则每次解封重置验证都能再薅一遍
        if not user.get("已领新手礼包"):
            user["已领新手礼包"] = True
            user["铜币"] += 1000
            user["金币"] += 10
            user["钻石"] += 10
            user["禁言卡"] += 1
            user["解禁卡"] += 1
            user["踢人卡"] += 1
            gift_text = "\n🎁 新手大礼包：\n铜币1000 \n金币10 \n钻石10 \n各类权限卡牌各1张"
        save_data(user_data)
        log_op(group_key, user_key, ctx.nickname, "通过人机验证")
        await send_welcome(ctx, group_key, user_key)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n回答正确！\n恭喜正式加入本群" + gift_text}}]
    else:
        user["验证错误次数"] = user.get("验证错误次数", 0) + 1
        err_count = user["验证错误次数"]

        if err_count >= 3:
            user["验证答案"] = None
            save_data(user_data)
            key = f"{group_key}_{user_key}"
            task = pending_verify_tasks.pop(key, None)
            if task:
                task.cancel()

            dai = cfg.setdefault("待踢", [])
            if user_key not in dai:
                dai.append(user_key)
            save_group(group_config)

            await jinyan_user(ctx.ws, group_key, user_key, 7 * 24 * 3600)

            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n连续答错 3 次，疑似人机，已加入待踢名单并禁言一周"}}]
        else:
            a = random.randint(1, 50)
            b = random.randint(1, 50)
            user["验证答案"] = a + b
            save_data(user_data)

            return [
                {"type": "at", "data": {"qq": user_key}},
                {"type": "text",
                 "data": {"text": f"\n回答错误（{err_count}/3）\n请重新作答：{a} + {b} = ?\n（限时 2 分钟，倒计时不重置）"}}
            ]




# ============ 发公告（管理员以上） ============
@zz_command(r"^(?:发公告|公告|群公告)\s*(.+)$")
async def send_announcement(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if not (is_qq_admin(ctx) or is_super(cfg, user_key)):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n仅群主、管理员或主人可以发公告"}}]
    content_text = (ctx.match.group(1) or "").strip()
    if not content_text:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n请输入公告内容：【发公告 内容】"}}]
    if len(content_text) > 500:
        content_text = content_text[:500] + "…（公告过长，已截断）"
    role_label = {"owner": "群主", "admin": "管理员"}.get(ctx.role, "主人" if is_super(cfg, user_key) else "成员")
    date_str = bot.today_str()
    nickname = getattr(ctx, "nickname", user_key) or user_key
    row_lines = []
    for line in content_text.split("\n"):
        row_lines.append("│ " + line)
    ann = (
        "┌─ 📢 群公告 " + "─" * 14 + "┐\n"
        + "\n".join(row_lines) + "\n"
        + "│                                │\n"
        + "│              —— " + nickname + "（" + role_label + "）· " + date_str + "\n"
        + "└" + "─" * 26 + "┘"
    )
    log_here("发公告", content_text[:60])
    return [{"type": "text", "data": {"text": "\n" + ann}}]


# ============ 数据备份（仅主人） ============
_pending_backup_del = {}


def _is_owner(ctx):
    return is_master(group_config.get(str(ctx.group_id), {}), str(ctx.user_id))


def _no_backup_perm(user_key):
    return [{"type": "at", "data": {"qq": user_key}},
            {"type": "text", "data": {"text": "\n只有群主人可以操作备份哦~"}}]


def _size_text(num):
    num = int(num or 0)
    if num >= 1024 * 1024:
        return f"{num / 1024 / 1024:.1f}MB"
    return f"{max(1, num // 1024)}KB"


def _backup_line(idx, item):
    people = f"{item['玩家数']}人　" if "玩家数" in item else ""
    tag = f"·{item['标签']}" if item.get("标签") else ""
    return (f"{idx}. {item['时间']}　{item['类型']}{tag}\n"
            f"　　{people}{_size_text(item['大小'])}")


@zc_command("数据操作", "数据备份", "备份中心", "备份管理")
async def backup_home(ctx):
    user_key = str(ctx.user_id)
    if not _is_owner(ctx):
        return _no_backup_perm(user_key)
    status = _DB.backup_status()
    latest = status["最近"]
    age = status["年龄分钟"]
    warn = ""
    if age is None:
        last_line = "还没有备份"
    else:
        last_line = f"{latest['时间']}（{max(0, int(age))} 分钟前）"
        if age > 70:
            warn = "⚠️ 自动备份超过 70 分钟没动静，检查一下机器人是否正常运行\n"
    items = _DB.list_backups(5)
    recent = "\n".join(_backup_line(i + 1, it) for i, it in enumerate(items)) or "　暂无"
    return (
        qq_t("数据操作") + "\n"
        f"（只有群主人能操作）\n\n"
        f"🕒 最近一次：{last_line}\n"
        f"📦 一共有 {status['数量']} 份，占用 {_size_text(status['占用'])}\n"
        f"🗜️ 每天自动打包：{status['每日压缩包']} 个\n\n"
        f"{warn}"
        f"📋 最近几份：\n{recent}\n\n"
        "怎么用：\n"
        "· 备份列表 —— 看全部备份\n"
        "· 马上备份 —— 立刻存一份（更新、发奖励前先点这个）\n"
        "· 备份详情 2 —— 检查第 2 份能不能用\n"
        "· 导出备份 2 —— 打包成文件，方便拷到别的地方\n"
        "· 删除备份 2 —— 删第 2 份（还要再确认一次）\n"
        "· 回档玩家 @某人 2 —— 只把他一个人恢复到第 2 份\n"
        "· 回档全服 2 —— 全服恢复到第 2 份（还要再确认一次）\n\n"
        "会自动备份：每小时 1 份、每小时留 7 天、\n"
        "每天留 30 天、每周留 12 份、每月留 12 份\n"
        "每日压缩包留 30 个，导出的包也留最近 30 个（旧的自动删）\n"
        + qq_f()
    )


@zc_command("备份列表", "备份记录", "查看备份")
async def backup_list(ctx):
    user_key = str(ctx.user_id)
    if not _is_owner(ctx):
        return _no_backup_perm(user_key)
    items = _DB.list_backups()
    if not items:
        return "还没有任何备份"
    show = items[:15]
    body = "\n".join(_backup_line(i + 1, it) for i, it in enumerate(show))
    more = "" if len(items) <= 15 else f"\n（只显示最近 15 份，共 {len(items)} 份）"
    return (f"📦 备份列表（共 {len(items)} 份）\n\n{body}{more}\n\n"
            "发【备份详情 序号】可以检查，【导出备份 序号】可以打包带走")


@zc_command("马上备份", "立即备份", "手动备份")
async def backup_now(ctx):
    user_key = str(ctx.user_id)
    if not _is_owner(ctx):
        return _no_backup_perm(user_key)
    info = _DB.snapshot("手动")
    if not info:
        return "备份失败，请稍后再试"
    people = f"{info['玩家数']} 人" if "玩家数" in info else "未知"
    return (
        "✅ 已经存好一份备份\n"
        f"文件：{info['文件']}\n"
        f"时间：{info['时间']}\n"
        f"玩家数：{people}　大小：{_size_text(info['大小'])}\n"
        f"能不能用：{'正常' if info.get('完整') else '检查没通过，建议再备份一次'}\n\n"
        "手动备份会保留最近 30 份"
    )


@zz_command(r"^(?:备份详情|检查备份|备份检查)\s*(\d+)$")
async def backup_detail(ctx):
    user_key = str(ctx.user_id)
    if not _is_owner(ctx):
        return _no_backup_perm(user_key)
    items = _DB.list_backups()
    idx = int(ctx.match.group(1))
    if idx < 1 or idx > len(items):
        return f"没有第 {idx} 份备份，发【备份列表】看看"
    item = items[idx - 1]
    info = _DB.verify_backup(item["文件"])
    if not info:
        return "这个备份已经找不到了，发【备份列表】刷新一下"
    if not info.get("完整"):
        return (f"❌ 第 {idx} 份备份打不开\n"
                f"文件：{item['文件']}\n"
                f"{info.get('错误') or '文件可能已经损坏'}")
    return (
        f"✅ 第 {idx} 份备份能正常打开\n"
        f"文件：{item['文件']}\n"
        f"时间：{item['时间']}（{item['类型']}）\n"
        f"玩家数：{info.get('玩家数', '?')}　群数：{info.get('群数', '?')}\n"
        f"铜币总量：{info.get('铜币', 0):,}　金币总量：{info.get('金币', 0):,}\n"
        f"钻石总量：{info.get('钻石', 0):,}\n"
        f"大小：{_size_text(item['大小'])}"
    )


@zz_command(r"^(?:导出备份|备份导出)\s*(\d+)$")
async def backup_export(ctx):
    user_key = str(ctx.user_id)
    if not _is_owner(ctx):
        return _no_backup_perm(user_key)
    items = _DB.list_backups()
    idx = int(ctx.match.group(1))
    if idx < 1 or idx > len(items):
        return f"没有第 {idx} 份备份，发【备份列表】看看"
    item = items[idx - 1]
    got = _DB.export_backup(item["文件"])
    if not got:
        return "这个备份已经找不到了"
    path, size = got
    return (
        f"✅ 第 {idx} 份已经打包好\n"
        f"文件：{path}\n"
        f"大小：{_size_text(size)}\n"
        "把这个文件拷到别的电脑或网盘，就算本机坏了也能恢复"
    )


@zz_command(r"^(?:删除备份|备份删除)\s*(\d+)\s*(确认)?$")
async def backup_delete(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    if not _is_owner(ctx):
        return _no_backup_perm(user_key)
    items = _DB.list_backups()
    idx = int(ctx.match.group(1))
    if idx < 1 or idx > len(items):
        return f"没有第 {idx} 份备份，发【备份列表】看看"
    item = items[idx - 1]
    if not ctx.match.group(2):
        _pending_backup_del[(group_key, user_key)] = (item["文件"], time.time() + 120)
        return (f"⚠️ 确定要删第 {idx} 份吗？\n"
                f"文件：{item['文件']}（{item['时间']}）\n"
                f"再发一次：【删除备份 {idx} 确认】（120 秒内有效）")
    record = _pending_backup_del.get((group_key, user_key))
    if not record or record[0] != item["文件"] or time.time() > record[1]:
        return "确认已经过期了，请重新发【删除备份 序号】"
    _pending_backup_del.pop((group_key, user_key), None)
    freed = _DB.delete_backup(item["文件"])
    if freed is None:
        return "这个备份已经不存在了"
    if freed == -1:
        return "这是保护类备份，不能删"
    return f"✅ 已删除：{item['文件']}\n释放空间：{_size_text(freed)}"


# ---------- 回档 ----------
_pending_rollback = {}

_RESTORE_KEYS = ("金币", "铜币", "钻石", "经验", "下品灵石", "宝箱", "灵宠令")


def _reload_memory():
    """回档后把内存数据换成库里最新的（原地更新，插件里的引用不会失效）"""
    user_data.clear()
    user_data.update(_DB.load_users())
    group_config.clear()
    group_config.update(_DB.load_groups())
    try:
        bot.bottles[:] = _DB.load_bottles()
    except Exception:
        pass


def _restore_diff(old, new):
    lines = []
    for k in _RESTORE_KEYS:
        o = int((old or {}).get(k, 0) or 0)
        n = int((new or {}).get(k, 0) or 0)
        if o != n:
            lines.append(f"· {k}：{o:,} → {n:,}")
    return "\n".join(lines[:8]) or "（数值没有变化）"


@zz_command(r"^(?:回档玩家|恢复玩家|玩家回档)\s*(\d+)?$")
async def rollback_user(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    if not _is_owner(ctx):
        return _no_backup_perm(user_key)
    target = get_at_qq(ctx)
    if not target:
        return ("要把谁恢复一下？\n"
                "用法：回档玩家 @某人 2\n"
                "（2 是备份序号，不写就用最近一份；发【备份列表】看序号）")
    items = _DB.list_backups()
    idx = int(ctx.match.group(1) or 1)
    if idx < 1 or idx > len(items):
        return f"没有第 {idx} 份备份，发【备份列表】看看"
    item = items[idx - 1]
    got = _DB.restore_user(item["文件"], group_key, str(target))
    if not got:
        return f"第 {idx} 份备份里没有他（{target}）的记录"
    old, new = got
    user_data.setdefault(group_key, {})[str(target)] = new
    log_here("回档玩家", f"{target} <- {item['文件']}")
    return (
        f"✅ 已把 {target} 恢复到：{item['时间']} 的备份\n"
        f"备份：{item['文件']}\n\n"
        f"{_restore_diff(old, new)}\n\n"
        "只有这一个人被恢复，其他人不受影响"
    )


@zz_command(r"^(?:回档全服|全服回档)\s*(\d+)\s*(确认)?$")
async def rollback_all(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    if not _is_owner(ctx):
        return _no_backup_perm(user_key)
    items = _DB.list_backups()
    idx = int(ctx.match.group(1))
    if idx < 1 or idx > len(items):
        return f"没有第 {idx} 份备份，发【备份列表】看看"
    item = items[idx - 1]
    if not ctx.match.group(2):
        _pending_rollback[(group_key, user_key)] = (item["文件"], time.time() + 180)
        people = f"{item['玩家数']} 人" if "玩家数" in item else "未知人数"
        return (
            f"⚠️ 全服回档确认\n"
            f"所有人都会回到：{item['时间']}（{people}）\n"
            f"这之后的所有进度、奖励、聊天记录都会消失\n"
            f"回档前会自动先存一份「回档前」备份，万一后悔还能找回\n\n"
            f"确定请再发：【回档全服 {idx} 确认】（180 秒内有效）"
        )
    record = _pending_rollback.get((group_key, user_key))
    if not record or record[0] != item["文件"] or time.time() > record[1]:
        return "确认已经过期了，请重新发【回档全服 序号】"
    _pending_rollback.pop((group_key, user_key), None)
    result = _DB.restore_database(item["文件"])
    if not result:
        return "回档失败：找不到这份备份"
    if result.get("错误"):
        return f"回档失败：{result['错误']}"
    _reload_memory()
    log_here("全服回档", f"{item['文件']}")
    return (
        f"✅ 全服已回档到：{result.get('时间') or item['时间']}\n"
        f"玩家数：{result.get('玩家数', '?')}　群数：{result.get('群数', '?')}\n"
        f"回档前数据已另存：{result.get('回档前')}\n"
        "大家重新发指令就会按这份数据继续玩"
    )





