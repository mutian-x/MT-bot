# -*- coding: utf-8 -*-
"""小穆 AI 聊天后端（无前端，仅供 QQ 机器人主程序调用）

接口：
  GET  /status  -> {"device": "CUDA GPU (GGUF)" 或 "CPU (GGUF)"}
  POST /chat    {"group_id": "...", "nickname": "...", "message": "..."}
                -> {"reply": "..."}
  POST /clear   清空所有群的聊天历史（机器人【刷新】时调用）

说明：
  - 模型：Qwen2.5-7B-Instruct Q4_K_M（GGUF 分卷，llama.cpp 自动加载第二卷）
  - 人设读 persona.txt，长期记忆读 memory.txt，每次请求实时读取，改完不用重启
  - 聊天历史按群保存在内存里，每个群只留最近 20 轮，重启即清空
  - 自动检测 GPU（llama-cpp-python 编译时如果带了 CUDA 就用 GPU offload）
"""
import logging
import multiprocessing
import os
import random
import re
import sys
import threading

# 日志走 stdout，父进程（bot.py）靠这些行判断模型是否加载完成
logging.basicConfig(level=logging.INFO, format="%(message)s",
                    stream=sys.stdout, force=True)
logger = logging.getLogger("ai")

# 模型文件名（同时用于下面“按模型位置自动定位目录”的判断）
MODEL_NAME = "qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf"

# ================= 路径适配 =================
if getattr(sys, 'frozen', False):
    # frozen: 模型/人设可能在 ①exe同级的 AI/ ②exe同目录 ③上一级的 AI/
    _exe_dir = os.path.dirname(sys.executable)
    application_path = _exe_dir
    for _c in (os.path.join(_exe_dir, "AI"),
               _exe_dir,
               os.path.join(os.path.dirname(_exe_dir), "AI")):
        if os.path.isfile(os.path.join(_c, MODEL_NAME)):
            application_path = _c
            break
    # PyInstaller onefile 下 sys.stderr/stdout 偶尔是 None，uvicorn 一启动就会炸
    import io
    _null = io.StringIO()
    if sys.stdin is None:
        sys.stdin = _null
    if sys.stdout is None:
        sys.stdout = _null
    if sys.stderr is None:
        sys.stderr = _null
else:
    application_path = os.path.dirname(os.path.abspath(__file__))
os.chdir(application_path)

from fastapi import FastAPI
from pydantic import BaseModel
from llama_cpp import Llama

# ================= 配置区 =================
AI_VERSION = "1.0.1"
MODEL_PATH = "./" + MODEL_NAME
PERSONA_FILE = "persona.txt"
MEMORY_FILE = "memory.txt"
PRIVATE_PERSONA_FILE = "private_persona.txt"
PRIVATE_MEMORY_FILE = "private_memory.txt"
HISTORY_ROUNDS = 20
PORT = 8000

# GPU / CPU 两套参数（7B Q4_K_M）
# GPU 可用时：上下文拉满、batch 放大、layers 全丢 GPU
# CPU 模式下：保守参数，线程数 = 逻辑核数 - 2，留资源给系统和 bot
def _detect_gpu():
    """检测 llama-cpp-python 是否支持 GPU offload（CUDA / Metal / OpenCL）"""
    try:
        from llama_cpp import llama_supports_gpu_offload
        return bool(llama_supports_gpu_offload())
    except Exception:
        return False


def _cpu_threads():
    """CPU 线程数 = 逻辑核数 - 2；最少 2 个"""
    try:
        n = multiprocessing.cpu_count()
        return max(2, n - 2)
    except Exception:
        return 6


HAS_GPU = _detect_gpu()

if HAS_GPU:
    # ---- GPU 参数 ----
    N_CTX = 4096                 # 短 persona + 近6轮 + 摘要，4K ctx 够用且省显存
    N_BATCH = 512                # 跟着 ctx 缩小
    N_THREADS = max(2, _cpu_threads() // 2)   # GPU 模式下 CPU 线程少点（注意力计算）
    N_GPU_LAYERS = -1            # -1 = 所有层全扔 GPU
    MAX_NEW_TOKENS = 150         # persona 说最多 80 字，150 足够
    TEMPERATURE = 0.7
    TOP_P = 0.9
    TOP_K = 20
    REPETITION_PENALTY = 1.12    # GPU 更强，惩罚稍松
    DEVICE_LABEL = "GPU (CUDA / Metal)"
else:
    # ---- CPU 参数 ----
    N_CTX = 2048                 # CPU 别开太大，KV cache 省内存；短 persona 够用
    N_BATCH = 256                # 跟着 ctx 缩小
    N_THREADS = _cpu_threads()   # 全部可用核
    N_GPU_LAYERS = 0
    MAX_NEW_TOKENS = 120         # persona 说最多 80 字，CPU 省点
    TEMPERATURE = 0.7
    TOP_P = 0.9
    TOP_K = 20
    REPETITION_PENALTY = 1.15    # CPU 弱，惩罚紧点压制复读
    DEVICE_LABEL = "CPU (GGUF)"

# 模型彻底摆烂时的兜底回复
FALLBACK_REPLIES = ["哈？", "啊这", "你说得对", "绷不住了", "等下，我缓缓", "乐"]

if not os.path.exists(PERSONA_FILE):
    with open(PERSONA_FILE, "w", encoding="utf-8") as f:
        f.write("名字：小穆。身份：10岁群主。\n"
                "性格：略叛逆的抽象少女，喜欢在群里找乐子。\n"
                "沟通风格：只抛出自己的话，不重复群友的问题，不说废话，不用书面语。")
if not os.path.exists(MEMORY_FILE):
    with open(MEMORY_FILE, "w", encoding="utf-8") as f:
        f.write("")

# ================= 加载模型 =================
logger.info(f"正在加载模型（GGUF 7B，{DEVICE_LABEL}），首次加载约 10~30 秒，请稍候...")
try:
    llm = Llama(
        model_path=MODEL_PATH,
        n_ctx=N_CTX,
        n_batch=N_BATCH,
        n_threads=N_THREADS,
        n_gpu_layers=N_GPU_LAYERS,
        verbose=False,
    )
except Exception as e:
    import traceback
    logger.error(f"模型加载失败：{type(e).__name__}: {e}")
    with open("crash_log.txt", "w", encoding="utf-8") as f:
        f.write(traceback.format_exc())
    sys.exit(1)

device = DEVICE_LABEL
logger.info(f"模型加载完成！当前运行设备：{device}")
logger.info(f"  n_ctx={N_CTX}  n_batch={N_BATCH}  n_threads={N_THREADS}  n_gpu_layers={N_GPU_LAYERS}")

# ================= 状态 =================
_histories = {}   # {group_id: [[user_text, reply], ...]}
_lock = threading.Lock()
# llama.cpp 的上下文不支持并发推理：多线程同时 create_chat_completion 会破坏
# 内部状态并让整个进程原生崩溃（表现为闪退）。生成必须串行。
_gen_lock = threading.Lock()

# System prompt 缓存：按文件 mtime 检查是否变了，没变就不重读
_persona_mtime = 0.0
_memory_mtime = 0.0
_persona_cache = ""
_memory_cache = ""


def _build_system_prompt(private=False):
    """按文件 mtime 缓存 persona + memory，没变就不重读、不拼接

    private=True 时读私聊专用人格，避免 AI 在私聊里提菜单/群功能。
    """
    global _persona_mtime, _memory_mtime, _persona_cache, _memory_cache
    if private:
        sys_p = _read_file(PRIVATE_PERSONA_FILE).strip()
        mem = _read_file(PRIVATE_MEMORY_FILE).strip()
        if mem:
            sys_p += f"\n\n【以下是你必须记住的长期记忆】\n{mem}"
        return sys_p or "你叫小穆，是和他私下聊天的朋友，也是会陪着他、惦记他的那个人。"

    try:
        p_m = os.path.getmtime(PERSONA_FILE)
        m_m = os.path.getmtime(MEMORY_FILE)
        if p_m != _persona_mtime:
            _persona_cache = _read_file(PERSONA_FILE)
            _persona_mtime = p_m
        if m_m != _memory_mtime:
            _memory_cache = _read_file(MEMORY_FILE)
            _memory_mtime = m_m
    except OSError:
        pass
    sys_p = _persona_cache.strip()
    mem = _memory_cache.strip()
    if mem:
        sys_p += f"\n\n【以下是你必须记住的长期记忆】\n{mem}"
    return sys_p


# ================= 历史摘要 =================
SUMMARY_THRESHOLD = 6   # 最近保留轮数；超过的更早历史压成 1 段摘要


def _maybe_summarize(group_id, history):
    """历史超过阈值时，把更早的对话压成摘要；同时把上一轮摘要和近 8 轮拼回来"""
    if len(history) <= SUMMARY_THRESHOLD:
        return "", history, None   # 无摘要、全部保留、无需重新摘要

    # 拆分：更早的（需要压摘要）vs 最近 SUMMARY_THRESHOLD 轮
    old = history[:-SUMMARY_THRESHOLD]
    recent = history[-SUMMARY_THRESHOLD:]

    # 调一次 LLM 做短摘要
    lines = []
    for u, r in old:
        lines.append(f"- {u} → {r}")
    prompt = (
        "把以下群聊对话压缩成 3~5 条中文要点，保留时间顺序和关键人物关系。\n"
        "只输出要点列表，不要解释不要寒暄。\n\n"
        + "\n".join(lines)
    )
    try:
        with _lock:
            # 用极短的输出限制 + 低 temperature，快速压缩
            res = llm.create_chat_completion(
                messages=[{"role": "user", "content": prompt}],
                max_tokens=180,
                temperature=0.3,
                top_p=0.9,
                repeat_penalty=1.1,
            )
        summary = _break_loop(_strip_think(
            res["choices"][0]["message"].get("content") or ""
        )).strip()
    except Exception as e:
        logger.warning(f"[AI] 摘要生成失败：{type(e).__name__}: {e}")
        summary = ""
    return summary, recent, old  # 把 old 也返回，chat() 里需要用它覆盖 history


def _watch_parent():
    """bot 拉起本服务时会传父进程 PID；bot 一退出（包括强杀），本服务跟着退出"""
    raw = os.environ.get("MTBOT_AI_PARENT_PID", "")
    if not raw.isdigit():
        return
    ppid = int(raw)

    def _watch_win():
        import ctypes
        SYNCHRONIZE = 0x00100000
        handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, ppid)
        if not handle:
            return
        ctypes.windll.kernel32.WaitForSingleObject(handle, 0xFFFFFFFF)
        logger.warning("[AI] 检测到 bot 已退出，AI 服务随之关闭")
        os._exit(0)

    def _watch_posix():
        import time
        while os.getppid() == ppid:
            time.sleep(5)
        logger.warning("[AI] 检测到 bot 已退出，AI 服务随之关闭")
        os._exit(0)

    target = _watch_win if os.name == "nt" else _watch_posix
    threading.Thread(target=target, daemon=True).start()


_watch_parent()

app = FastAPI()


class ChatRequest(BaseModel):
    group_id: str
    nickname: str = ""
    role: str = ""
    message: str
    private: bool = False


def _read_file(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""


def _strip_think(text):
    """去掉思考标签，防止模型偶尔漏出"""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"</?think>", "", text)
    return text.strip()


def _break_loop(text):
    """模型陷进复读循环时：按句子切，发现最近几句里重复就截断"""
    parts = [p for p in re.split(r"(?<=[。！？!?；;，,\n])", text) if p.strip()]
    if not parts:
        return text.strip()
    out = []
    for p in parts:
        s = p.strip()
        if any(s == q.strip() for q in out[-3:]):
            break
        out.append(p)
    text = "".join(out).strip()

    if len(text) >= 6:
        for n in (2, 3, 4):
            unit = text[:n]
            if unit * 4 == text[: n * 4]:
                text = unit
                break
    return text


@app.get("/status")
def status():
    return {"device": device, "version": AI_VERSION}


@app.post("/clear")
def clear():
    with _lock:
        _histories.clear()
    logger.info("[AI] 聊天历史已清空")
    return {"status": "success"}


@app.post("/chat")
def chat(req: ChatRequest):
    message = (req.message or "").strip()
    if not message:
        return {"reply": ""}
    group_id = str(req.group_id)
    nickname = (req.nickname or "").strip()
    role = (req.role or "").strip()
    private = bool(getattr(req, "private", False))

    if nickname and role:
        user_text = f"{nickname}（{role}）：{message}"
    elif nickname:
        user_text = f"{nickname}：{message}"
    else:
        user_text = message

    # ---- ① System prompt（按 mtime 缓存，没变就不重读）----
    system_prompt = _build_system_prompt(private)

    # ---- ② 读历史 + 决定是否摘要 ----
    with _lock:
        raw_history = list(_histories.get(group_id, []))

    # 如果历史超过阈值，更早的压成摘要；否则全部保留
    summary, history, old_fragment = _maybe_summarize(group_id, raw_history)

    # ---- ③ 拼接 messages ----
    messages = [{"role": "system", "content": system_prompt}]
    if summary:
        messages.append({
            "role": "user",
            "content": f"【以下是更早的{'私聊' if private else '群聊'}摘要，请作为背景参考】\n{summary}"
        })
    for user_msg, assistant_msg in history:
        messages.append({"role": "user", "content": user_msg})
        messages.append({"role": "assistant", "content": assistant_msg})
    messages.append({"role": "user", "content": user_text})

    # ---- ④ LLM 调用单独拿出来（不包在 with _lock 里，避免并发串行）----
    # 但生成必须用 _gen_lock 串行：llama.cpp 上下文并发推理会导致进程崩溃。
    try:
        with _gen_lock:
            result = llm.create_chat_completion(
                messages=messages,
                max_tokens=MAX_NEW_TOKENS,
                temperature=TEMPERATURE,
                top_p=TOP_P,
                top_k=TOP_K,
                repeat_penalty=REPETITION_PENALTY,
            )
        reply = result["choices"][0]["message"].get("content") or ""
    except Exception as e:
        logger.warning(f"[AI] 生成失败：{type(e).__name__}: {e}")
        reply = ""
    reply = _break_loop(_strip_think(reply))

    # ---- ⑤ 写回历史 ----
    with _lock:
        hist = _histories.setdefault(group_id, [])

        # 发生了摘要 → 把 old_fragment（旧历史）用摘要标记替换，recent 保留
        if old_fragment is not None:
            hist[:] = history   # 直接覆盖成 recent（更早的那段已经被压成摘要了）

        if not reply or (hist and reply == hist[-1][1]):
            reply = random.choice(FALLBACK_REPLIES)
        hist.append([user_text, reply])

        # 控制总长度：至少留 SUMMARY_THRESHOLD 轮，最多 30 轮（再长下次摘要会压）
        MAX_SAFE_HIST = SUMMARY_THRESHOLD * 4 + 2   # 34
        if len(hist) > MAX_SAFE_HIST:
            hist[:] = hist[-MAX_SAFE_HIST:]

    return {"reply": reply}


if __name__ == "__main__":
    multiprocessing.freeze_support()
    import uvicorn
    try:
        # log_config=None 绕过 uvicorn 那套 formatter（它会去碰 sys.stderr.isatty()，frozen onefile 下 stderr 可能是 None）
        uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning", log_config=None)
    except Exception:
        import traceback
        with open("crash_log.txt", "w", encoding="utf-8") as f:
            f.write(traceback.format_exc())
        raise
