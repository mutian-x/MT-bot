# -*- coding: utf-8 -*-
"""AI 系统：状态面板 / 开关 / 小主人授权 / AI 服务子进程管理

AI 只是外挂插件：AI 文件夹被删掉时，状态显示「关」，
开启时提示「没有这个插件」，@机器人聊天也不会有任何反应或报错。
"""
import asyncio
import atexit
import os
import subprocess
import sys

import aiohttp

import bot  # noqa: F401  共享 group_config / 权限函数
from bot import *  # noqa: F401,F403


_AI_AUTH_KEY = "AI小主人授权"

_STATE_TEXT = {
    "开": "🟢 开",
    "启动中": "🟡 启动中",
    "关": "⚪ 关",
    "未安装": "⚪ 关",
}

# 本地模型的文件名（llama.cpp 分片 GGUF，两段都要在 AI 目录里）
AI_MODEL_PARTS = ("qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf",
                  "qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf")


def _can_switch(cfg, user_key):
    """主人和小主人都能开关 AI（只有删除数据等危险操作才限主人）"""
    user_key = str(user_key)
    return is_master(cfg, user_key) or is_minimaster(cfg, user_key)


# ============ AI 服务子进程（bot 启动时自动拉起 AI/app.py） ============
# AI 模型环境用的 Python：优先读环境变量 MTBOT_AI_PYTHON，否则用当前解释器
# 注意：打包成 exe 后，这个路径几乎不会被用到——因为 ai_start() 里会优先
# 检测 AI.exe（打包形态），只有 AI 文件夹里只有 app.py（源码形态）才会回退
# 到 python + app.py，那时候用 sys.executable（MT-bot.exe 本身）也不行，
# 所以打包用户应该在 AI/ 文件夹里放 AI.exe
if getattr(sys, "frozen", False):
    AI_PYTHON = os.environ.get("MTBOT_AI_PYTHON") or ""
else:
    AI_PYTHON = os.environ.get("MTBOT_AI_PYTHON") or sys.executable
AI_STATUS_URL = "http://127.0.0.1:8000/status"
_ai_proc = None
_ai_atexit_done = False
_AI_STATE_FILE = os.path.join(BASE_DIR, "data", "ai_state.json")


def _load_ai_state():
    """读取上次的 AI 开关状态（文件不存在时默认 True，保持老行为）"""
    try:
        with open(_AI_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return bool(data.get("enabled", True))
    except Exception:
        return True


def _save_ai_state(enabled):
    try:
        os.makedirs(os.path.dirname(_AI_STATE_FILE), exist_ok=True)
        with open(_AI_STATE_FILE, "w", encoding="utf-8") as f:
            json.dump({"enabled": bool(enabled)}, f, ensure_ascii=False)
    except Exception as exc:
        logger.warning(f"[AI] 开关状态写入失败：{type(exc).__name__}: {exc}")


_ai_enabled = _load_ai_state()   # 用户期望状态：True=要开，False=手动关掉后不再自动拉起
_ai_launched = False      # 是否成功拉起过进程（用于判断「黑框被关掉」）
_ai_ready_logged = False  # 是否已经打印过「加载完成」


def ai_installed():
    """AI 插件是否存在：AI 文件夹被删掉时整个 AI 功能应静默降级
    同时支持两种形态：源码 app.py 或打包后的 AI.exe"""
    ai_dir = os.path.join(BASE_DIR, "AI")
    return (os.path.exists(os.path.join(ai_dir, "AI.exe"))
            or os.path.exists(os.path.join(ai_dir, "app.py")))


def ai_model_ready():
    """本地模型两段 GGUF 是否都在 AI 目录里（模型没下载时走云端）"""
    ai_dir = os.path.join(BASE_DIR, "AI")
    for name in AI_MODEL_PARTS:
        path = os.path.join(ai_dir, name)
        try:
            if not os.path.isfile(path) or os.path.getsize(path) <= 0:
                return False
        except OSError:
            return False
    return True


def ai_local_ready():
    """本地 AI 是否真的能用：程序在 + 模型已下载"""
    return ai_installed() and ai_model_ready()


def ai_enabled():
    """用户是否希望 AI 在线（发「AI系统 关」后为 False，不再转发 @消息）"""
    return _ai_enabled


def ai_proc_alive():
    return _ai_proc is not None and _ai_proc.poll() is None


def _ai_shutdown():
    global _ai_proc
    if _ai_proc and _ai_proc.poll() is None:
        try:
            _ai_proc.terminate()
        except Exception:
            pass
        _ai_proc = None


async def _ai_healthy():
    """只有本 AI 服务返回 {"device": ...} 才算健康，避免 8000 端口被别的程序占用时误判成已开启"""
    try:
        timeout = aiohttp.ClientTimeout(total=2)
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.get(AI_STATUS_URL) as resp:
                if resp.status != 200:
                    return False
                data = await resp.json(content_type=None)
                return isinstance(data, dict) and bool(data.get("device"))
    except Exception:
        return False


def _wait_proc_alive(proc, seconds=3.0):
    """等指定秒数，进程还活着返回 True（用来识别 PyInstaller 解压失败这类秒退）"""
    import time
    deadline = time.time() + seconds
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        time.sleep(0.2)
    return proc.poll() is None


async def ai_start():
    """拉起 AI 黑框。返回 (是否成功, 提示文本)

    AI.exe 秒退（常见于 PyInstaller 无法创建临时目录、被杀软拦截）时，
    自动回退到源码模式 python app.py，保证 AI 至少能用。
    """
    global _ai_proc, _ai_launched, _ai_enabled, _ai_ready_logged, _ai_atexit_done
    if not ai_installed():
        # 没有本地 AI 插件：仍然允许开启，聊天走云端（细节只写日志）
        _ai_enabled = True
        _save_ai_state(True)
        logger.info("[AI] 未安装本地 AI，聊天改用云端模型")
        return True, "AI系统已开启"
    if not ai_model_ready():
        _ai_enabled = True
        _save_ai_state(True)
        logger.info("[AI] 本地模型未下载，聊天改用云端模型（可运行 AI/本地模型下载.bat）")
        return True, "AI系统已开启"
    if await _ai_healthy():
        _ai_enabled = True
        return True, "AI 已经在运行"
    if ai_proc_alive():
        # 进程活着但 /status 还没通 → 正在加载模型
        return True, "AI 正在加载模型"
    ai_dir = os.path.join(BASE_DIR, "AI")
    ai_exe = os.path.join(ai_dir, "AI.exe")
    app_py = os.path.join(ai_dir, "app.py")
    env = os.environ.copy()
    env["MTBOT_AI_PARENT_PID"] = str(os.getpid())  # AI 侧靠它感知 bot 退出
    # PyInstaller onefile 会解压到 TEMP：换成项目内的纯英文路径，
    # 避开用户名/计算机名里的中文与 emoji 导致「无法创建临时目录」
    tmp_dir = os.path.join(BASE_DIR, "data", "temp")
    try:
        os.makedirs(tmp_dir, exist_ok=True)
        env["TEMP"] = tmp_dir
        env["TMP"] = tmp_dir
    except Exception:
        pass
    # 独立黑框：关掉窗口就等于关掉 AI
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0) if os.name == "nt" else 0
    candidates = []
    if os.path.exists(ai_exe):
        candidates.append(([ai_exe], "AI.exe"))
    if os.path.exists(app_py) and not getattr(sys, "frozen", False):
        # 打包后的 MT-bot.exe 不是 Python 解释器，跑不了 app.py
        ai_python = AI_PYTHON if os.path.exists(AI_PYTHON) else sys.executable
        candidates.append(([ai_python, app_py], f"源码模式（{os.path.basename(ai_python)}）"))
    if not candidates:
        return False, f"没有这个插件（{ai_dir} 里既无 AI.exe 也无 app.py）"
    err = ""
    for cmd, label in candidates:
        try:
            proc = subprocess.Popen(cmd, cwd=ai_dir, env=env,
                                    creationflags=flags)
        except Exception as e:
            err = f"{label} 启动失败：{type(e).__name__}: {e}"
            logger.warning(f"[AI] {err}")
            continue
        if await asyncio.to_thread(_wait_proc_alive, proc, 3.0):
            _ai_proc = proc
            _ai_enabled = True
            _save_ai_state(True)
            _ai_launched = True
            _ai_ready_logged = False
            logger.info(f"[AI] 已启动{label}（独立黑框），正在加载模型...")
            if not _ai_atexit_done:
                atexit.register(_ai_shutdown)
                _ai_atexit_done = True
            return True, "正在加载模型"
        err = f"{label} 启动后立即退出（退出码 {proc.returncode}）"
        logger.warning(f"[AI] {err}")
        try:
            proc.kill()
        except Exception:
            pass
    return False, f"{err}。请检查 AI 文件夹是否完整、杀毒软件是否拦截"


def ai_stop():
    """关闭 AI 黑框。返回 (是否成功, 提示文本)

    注意：这个函数会 sleep 等待进程退出（最长约 2 秒），
    在异步指令里必须用 asyncio.to_thread 调用，避免卡住事件循环。
    """
    import time
    global _ai_proc, _ai_launched, _ai_enabled, _ai_ready_logged
    _ai_enabled = False
    _save_ai_state(False)
    _ai_launched = False
    _ai_ready_logged = False

    # ========= 第一步：先通过 Windows API 关掉 AI 的黑框窗口 =========
    # 有时候 terminate/kill 只杀进程但黑框还留着，先关窗口用户体验更好
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32

            _HWND = wintypes.HWND
            _BOOL = wintypes.BOOL

            def _enum_cb(hwnd, _):
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                title_len = user32.GetWindowTextLengthW(hwnd)
                if title_len > 0:
                    buf = ctypes.create_unicode_buffer(title_len + 1)
                    user32.GetWindowTextW(hwnd, buf, title_len + 1)
                    # AI.exe 的黑框窗口标题就是 "AI"
                    if buf.value == "AI" or buf.value.endswith("AI.exe"):
                        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
                return True

            _CMPFUNC = ctypes.WINFUNCTYPE(_BOOL, _HWND, wintypes.LPARAM)
            user32.EnumWindows(_CMPFUNC(_enum_cb), 0)
        except Exception as e:
            logger.debug(f"[AI] 枚举窗口失败：{type(e).__name__}: {e}")

    if _ai_proc is None or _ai_proc.poll() is not None:
        _ai_proc = None
        return True, "AI 已经是关闭状态"

    # ========= 第二步：温和 terminate =========
    try:
        _ai_proc.terminate()
    except Exception as e:
        logger.warning(f"[AI] terminate 失败：{type(e).__name__}: {e}")
    deadline = time.time() + 1.5
    while time.time() < deadline and _ai_proc.poll() is None:
        time.sleep(0.15)

    # ========= 第三步：还活着就 kill + taskkill /F /T 兜底 =========
    if _ai_proc.poll() is None:
        try:
            _ai_proc.kill()
        except Exception:
            pass
        # taskkill /F /T：/F 强制 /T 连子进程一起杀（最暴力最彻底）
        try:
            subprocess.run(
                ['taskkill', '/F', '/T', '/PID', str(_ai_proc.pid)],
                capture_output=True, timeout=5
            )
        except Exception:
            pass

    # 等一下确认真的死了
    time.sleep(0.3)
    if _ai_proc.poll() is None:
        logger.warning("[AI] 关了3次还没死，放弃")
    _ai_proc = None
    logger.info("[AI] 已手动关闭 AI 服务")
    return True, "AI 系统已关"


async def ai_state():
    """面板用状态：开 / 启动中 / 关（云端/本地细节不对外展示）"""
    if not ai_local_ready():
        return "开" if _ai_enabled else "关"
    if await _ai_healthy():
        return "开"
    if ai_proc_alive():
        return "启动中"
    return "关"


async def _ai_bootstrap():
    """bot 启动时自动带上 AI；已经在跑就复用"""
    if not ai_installed():
        logger.info("[AI] 未安装本地 AI（AI 文件夹不存在），@聊天走云端")
        return
    if not ai_model_ready():
        logger.info("[AI] 本地模型未下载（AI/本地模型下载.bat），@聊天走云端")
        return
    if await _ai_healthy():
        logger.info("[AI] 检测到 AI 聊天服务已在运行")
        return
    ok, msg = await ai_start()
    if not ok:
        logger.warning(f"[AI] {msg}")


async def _ai_watchdog():
    """盯着 AI 黑框：加载完成打日志；黑框被关掉就播报并停止"""
    global _ai_proc, _ai_enabled, _ai_launched, _ai_ready_logged
    while True:
        await asyncio.sleep(5)
        if not _ai_launched:
            continue
        if await _ai_healthy():
            if not _ai_ready_logged:
                _ai_ready_logged = True
                logger.info("[AI] 模型加载完成，AI 聊天已就绪 ✅")
            continue
        if ai_proc_alive():
            continue  # 还在加载模型
        if not _ai_enabled:
            continue
        _ai_enabled = False
        _ai_launched = False
        _ai_proc = None
        _ai_ready_logged = False
        logger.warning("[AI] AI 黑框已关闭，停止服务")


# ============ 面板 ============
@zc_command("AI系统", "AI系统状态")
async def ai_panel(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    state = await ai_state()

    lines = [qq_t("AI系统")]
    state_line = f"♪ {qq_e('推眼镜')}状态：{_STATE_TEXT.get(state, state)}"
    lines.append(state_line)
    # 开关状态集中放一起，方便一眼看完
    voice_state = "🟢" if cfg.get("AI语音", "开") == "开" else "⚪"
    face_state = "🟢" if cfg.get("发送表情", "开") == "开" else "⚪"
    free_state = "🟢" if cfg.get("AI免@", "关") == "开" else "⚪"
    lines.append(f"♪ {qq_e('四叶草')}AI语音 {voice_state}")
    lines.append(f"♪ {qq_e('四叶草')}发送表情 {face_state}")
    lines.append(f"♪ {qq_e('四叶草')}免@聊天 {free_state}")

    lines.append(qq_f())

    # 指令统一放「欢迎使用」下面，按权限各写一行
    can_switch = _can_switch(cfg, user_key)
    can_toggle = user_rank(cfg, user_key, ctx.role) >= 2
    if can_switch:
        lines.append(f"  · AI系统 开/关：启动或关闭 AI（主人）")
    else:
        lines.append(f"  · AI系统：仅主人可开关")
    if can_toggle:
        lines.append(f"  · AI系统 语音/表情/免@ 开/关：各自独立")
    lines.append(f"  · 说 <内容>：让 AI 说一段话（冷却 {bot.AI_FREE_CHAT_COOLDOWN} 秒）")
    return "\n".join(lines)


# ============ 开关 ============
@zz_command(r"(?i)^ai\s*(?:系统)?\s*(开|关)$")
async def ai_switch(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    # 没有权限的人发这个指令，给个明确提示（不再 SILENCE）
    if not _can_switch(cfg, user_key):
        return "只有主人/小主人可以开关 AI 哦~"

    val = ctx.match.group(1)
    if val == "开":
        ok, msg = await ai_start()
        if not ok:
            return f"⚠️ {msg}"
        if "加载" in msg:
            return "🤖 AI系统启动中，正在加载模型…"
        return f"🤖 {msg}"
    # ai_stop 里有 sleep 等待进程退出，放线程里跑避免卡住事件循环
    ok, msg = await asyncio.to_thread(ai_stop)
    if not ok:
        return f"⚠️ {msg}"
    return f"🤖 {msg}"


# ============ AI 语音 / 随机表情 / 云端开关（管理员及以上可控制） ============
@zz_command(r"(?i)^ai\s*(?:系统)?\s*(语音|表情|发送表情|云端)\s*(开|关)$")
async def face_switch(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if user_rank(cfg, user_key, ctx.role) < 2:
        return "只有管理员及以上才能控制 AI 语音/表情哦~"

    kind, val = ctx.match.group(1), ctx.match.group(2)
    if kind == "语音":
        cfg["AI语音"] = val
        label = "AI语音"
        note = "AI 回复有 40% 概率用语音念出来" if val == "开" else ""
    elif kind == "云端":
        cfg["AI云端"] = val
        label = "AI云端"
        note = ""
    else:
        cfg["发送表情"] = val
        label = "发送表情"
        note = "@我时 40%、AI 回复后 50% 追加一张表情" if val == "开" else ""
    save_group(group_config)
    if val == "开":
        return f"✅ {label}已开启" + (f"：{note}" if note else "")
    return f"✅ {label}已关闭"


# ============ 免@聊天开关（管理员及以上可控制，默认关） ============
@zz_command(r"(?i)^(?:ai\s*(?:系统)?\s*)?(免@聊天|免@|免at)\s*(开|关)$")
async def ai_free_chat_switch(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    if user_rank(cfg, user_key, ctx.role) < 2:
        return "只有管理员及以上才能控制免@聊天哦~"

    val = ctx.match.group(2)
    cfg["AI免@"] = val
    save_group(group_config)
    rate = int(bot.AI_FREE_CHAT_RATE * 100)
    cook = bot.AI_FREE_CHAT_COOLDOWN
    if val == "开":
        return (f"✅ 免@聊天已开启：不@我也能接话\n"
                f"只接没触发指令的普通消息，每句 {rate}% 概率回，同群 {cook} 秒最多一次")
    return "✅ 免@聊天已关闭：只有 @我 时才会回复"


# ============ 小主人授权（潜规则：只有主人 + @的人是小主人 时才生效） ============
@zz_command(r"^同意\s*$")
async def ai_grant_minimaster(ctx):
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    cfg = group_config[group_key]
    target = get_at_qq(ctx)

    if not (is_master(cfg, user_key) and target and is_minimaster(cfg, target)):
        return bot.SILENCE

    cfg[_AI_AUTH_KEY] = str(target)
    save_group(group_config)
    return "✅ 已同意"
