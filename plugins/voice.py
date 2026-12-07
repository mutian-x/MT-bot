# -*- coding: utf-8 -*-
"""语音中心

从 bot.py 拆分出来的插件；导入即自动注册指令（@zc_command / @zz_command）。
"""
import os
import random
import re
import tempfile
import time

import bot  # noqa: F401  共享 user_data / save_data 等全局状态
from bot import *  # noqa: F401,F403


_load_json = bot._load_json
_save_json = bot._save_json
_t = bot._t

# 语音临时文件放系统临时目录：带中文的用户目录，有些解码器读不到
_VOICE_TMP = os.path.join(tempfile.gettempdir(), "mt_bot_voice")
# 这几个值等于「不做调整」，直接按音色原声合成
_UNSET = {"", "+0%", "-0%", "0%", "+0Hz", "-0Hz", "0Hz"}

# 桥接层入站时会按 CQ 码规范做转义（见 astrbot_plugin_qq_official_bridge 的
# _CQ_ESCAPE：& [ ] , → &amp; &#91; &#93; &#44;），000123 这边只删 CQ 码、
# 从来不做反转义。这些实体会被 TTS 当成正文念出来（实测「&#44;」会念成
# 「和井四十四分号」，一句话凭空多一秒），听感上就是「吞字」。
_CQ_UNESCAPE = (("&amp;", "&"), ("&#91;", "["), ("&#93;", "]"), ("&#44;", ","))

# 整块删掉：这些内容念出来只是噪音，还会把后面的句子冲掉
_TTS_DROP = (
    re.compile(r"\[CQ:[^\]]*\]"),           # 残留的 CQ 码
    re.compile(r"<qqbot-at-user[^>]*/?>"),  # 官方 at 标签
    re.compile(r"<@!?[0-9A-Za-z]{4,}>"),    # at 占位符 <@openid>
    # 只认这些已知的表情/媒体占位，别用通配的 \[[^\]]*\]，
    # 否则用户自己打的「他说[不要]走」会把「不要」吞掉
    re.compile(
        r"\[(?:表情|图片|语音|视频|文件|动画表情|链接|卡片消息|小程序"
        r"|回复|合并转发|位置|音乐|红包|戳一戳|QQ表情|商城表情)[^\]]*\]"
    ),
)

# emoji / 装饰符号 / 变体选择符 / 零宽字符：TTS 会念成「笑脸」或多停顿半秒
_TTS_NOISE = re.compile(
    "[\U0001F000-\U0001FAFF"   # 各类 emoji
    "\U00002600-\U000027BF"    # 杂项符号与装饰符（✿ ❀ ★ 之类）
    "\U0001F1E6-\U0001F1FF"    # 国旗
    "\U0000FE00-\U0000FE0F"    # 变体选择符
    "\U00002B00-\U00002BFF"    # 箭头
    "\U0000200B-\U0000200F"    # 零宽字符
    "\U0000E000-\U0000F8FF]"   # 私用区（客户端自定义表情）
)


def _clean_tts_text(text):
    """把入站文本洗成适合朗读的纯文字。

    去掉 CQ 实体、at 占位符、表情占位、emoji 和不可见字符。
    合成前必须过这一步，否则这些标记会被念成一串乱码，听起来像吞字。
    """
    for raw, real in _CQ_UNESCAPE:
        text = text.replace(raw, real)
    for pat in _TTS_DROP:
        text = pat.sub("", text)
    text = _TTS_NOISE.sub("", text)
    # 换行/制表压成空格，再滤掉剩余控制字符
    text = re.sub(r"[\r\n\t]+", " ", text)
    text = "".join(ch for ch in text if ch.isprintable())
    return " ".join(text.split())


def _record_seg(path):
    """OneBot v11 语音段；桥接层会剥掉 file:/// 前缀，按本地文件上传。"""
    return [{"type": "record",
             "data": {"file": "file:///" + str(path).replace("\\", "/")}}]


async def _tts_mp3(text, voice, rate="", pitch=""):
    """用 edge-tts 合成 mp3，返回本地路径。

    rate / pitch 形如 "+6%" / "-18Hz"，传 +0% / +0Hz 就按音色原声走。
    """
    import edge_tts

    os.makedirs(_VOICE_TMP, exist_ok=True)
    path = os.path.join(
        _VOICE_TMP, f"tts_{int(time.time() * 1000)}_{random.randrange(100000)}.mp3"
    )
    kwargs = {}
    if rate and rate not in _UNSET:
        kwargs["rate"] = rate
    if pitch and pitch not in _UNSET:
        kwargs["pitch"] = pitch
    await edge_tts.Communicate(text, voice, **kwargs).save(path)
    if not os.path.exists(path) or os.path.getsize(path) <= 0:
        raise RuntimeError("edge-tts 没有返回音频")
    return path

# ============ 语音中心面板 ============
@zc_command("语音系统", "语音中心", "语音帮助","语音")
async def voice_center(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_daily_reset(user)

    # 冷却状态
    now = int(_t.time())
    last_time = user.get("上次语音时间", 0)
    if now - last_time < 8:
        wait_time = 8 - (now - last_time)
        cd_status = f"⏳ 冷却中，还需等待 {wait_time} 秒"
    else:
        cd_status = "🟢 随时可以发语音"

    return (qq_t("语音中心") + "\n"
            f"♡ 昵称：{ctx.nickname}　\n"
            f"💰 铜币：{user['铜币']}\n"
            f"⏱️ {cd_status}　\n"
            f"💵 2铜币/字（最多50字）\n"
            + qq_f() + "\n"
            f"💡 使用说明:\n"
            f"  · 说 内容：用默认音色\n"
            f"  · 说 序号 内容：指定音色（1~8）\n"
            f"  · 说 随机 内容：随机音色\n"
            f"  · 音色：1温柔知性 2活泼少女 3磁性低音 4阳光少年\n"
            f"    5奶气小男孩 6沉稳大叔 7东北大姨 8陕西妹子(默认2活泼少女)")

@zz_command(r"^(说|发语音)\s+(?:(\d+|随机)\s+)?([\s\S]+)$")
async def play_voice(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)

    # 音色表：edge-tts 免费端点能用的中文音色，用「音色 + 音调 + 语速」三者组合区分角色。
    # 同一个音色改 pitch / rate 就是另一个感觉，参数是实际试听后定的，别随手改太大，
    # 超过 ±30Hz 会出现失真。想换音色就直接改 edge 字段（zh-CN-xxxNeural）。
    voices = {
        1: {"name": "温柔知性女声", "edge": "zh-CN-XiaoxiaoNeural",         "pitch": "+0Hz",  "rate": "-3%"},
        2: {"name": "活泼少女音",   "edge": "zh-CN-XiaoyiNeural",           "pitch": "+2Hz",  "rate": "+6%"},
        3: {"name": "磁性低音男",   "edge": "zh-CN-YunjianNeural",          "pitch": "-18Hz", "rate": "-8%"},
        4: {"name": "阳光少年音",   "edge": "zh-CN-YunxiNeural",            "pitch": "+10Hz", "rate": "+6%"},
        5: {"name": "奶气小男孩",   "edge": "zh-CN-YunxiaNeural",           "pitch": "+0Hz",  "rate": "+4%"},
        6: {"name": "沉稳大叔音",   "edge": "zh-CN-YunyangNeural",          "pitch": "-14Hz", "rate": "-6%"},
        7: {"name": "东北大姨",     "edge": "zh-CN-liaoning-XiaobeiNeural", "pitch": "+0Hz",  "rate": "+0%"},
        8: {"name": "陕西妹子",     "edge": "zh-CN-shaanxi-XiaoniNeural",   "pitch": "+0Hz",  "rate": "+0%"},
    }

    voice_idx_str = ctx.match.group(2)
    # 先净化再校验/计费：字数要和真正读出来的内容一致，
    # 否则一串 &#44; 会被算成 5 个字，实际只读出一个逗号
    text = _clean_tts_text(ctx.match.group(3))

    # 1. 文本长度校验
    if len(text) > 50:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n字数太多了，最多50个字（当前{len(text)}字）"}}]

    if len(text) == 0:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text",
                 "data": {"text": "\n没有可朗读的文字（表情、图片、@ 都会被过滤掉）"}}]

    # 2. 解析角色
    if not voice_idx_str:
        voice_idx = 2  # 默认 2 号活泼少女音
    elif voice_idx_str == "随机":
        voice_idx = random.choice(list(voices.keys()))
    else:
        voice_idx = int(voice_idx_str)
        if voice_idx not in voices:
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n角色序号不存在！可选 1-8 或 随机"}}]

    pick = voices[voice_idx]

    # 3. 计算费用
    cost = len(text) * 2

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    ensure_daily_reset(user)

    # 4. 冷却检查 (8秒)
    now = int(_t.time())
    last_time = user.get("上次语音时间", 0)
    if now - last_time < 8:
        wait_time = 8 - (now - last_time)
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n冷却中，请 {wait_time} 秒后再试~"}}]

    # 6. 扣费检查
    if user["铜币"] < cost:
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text",
                 "data": {"text": f"\n余额不足！\n本次需要 {cost} 铜币（{len(text)}字），你当前只有 {user['铜币']} 铜币"}}]

    # ======== 前置检查全部通过，开始执行 ========

    # 扣除铜币
    user["铜币"] -= cost
    user["上次语音时间"] = now
    save_data(user_data)

    # 合成 → 发送都在 000123 这边完成，音色和语速只由上面的 voices 表决定，
    # 不再依赖 AstrBot 侧的 send_group_ai_record 扩展（那边一行都不用改）。
    try:
        audio = await _tts_mp3(text, pick["edge"], pick["rate"], pick["pitch"])
    except Exception as e:
        user["铜币"] += cost
        user["上次语音时间"] = last_time
        save_data(user_data)
        logger.warning(f"TTS 合成失败：{type(e).__name__}: {e}")
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n语音合成失败，已退还 {cost} 铜币"}}]

    try:
        # 语音要上传富媒体，5 秒默认超时太短
        ok, res = await call_api(ctx.ws, "send_group_msg", {
            "group_id": int(group_key),
            "message": _record_seg(audio),
        }, timeout=45)
    finally:
        try:
            os.remove(audio)
        except OSError:
            pass

    if ok:
        bump_ach(user, "语音次数")
        save_data(user_data)  # bump_ach 只改内存，这里补一次落库
        return [{"type": "text",
                 "data": {"text": f"🎙️ {ctx.nickname} \n花费 {cost} 铜币发送了一条语音"}}]
    else:
        # 发送失败，退还铜币
        user["铜币"] += cost
        user["上次语音时间"] = last_time  # 恢复上次时间
        save_data(user_data)
        logger.warning(f"AI语音发送失败：{res}")
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": f"\n语音发送失败，已退还 {cost} 铜币。\n官方接口报错：{res}"}}]
