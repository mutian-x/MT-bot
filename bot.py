import asyncio
import contextvars  # 供 plugins/ops.py 通过 from bot import * 使用
import copy
import hashlib
import json
import math
import os
import random
import re
import shutil
import socket
import sys as _sys
import tempfile
import time as _t
import traceback
from datetime import date, datetime

import aiohttp
import websockets
from websockets.exceptions import ConnectionClosed

from qq_emoji import e as qq_e, title as qq_t, footer as qq_f  # QQ 小表情符号（面板装饰）


# 数据目录固定在可执行文件/源码旁边，避免换个工作目录启动就读到空存档
# PyInstaller --onefile 时 __file__ 不存在，sys.executable 就是 exe 本身
if getattr(_sys, "frozen", False):
    BASE_DIR = os.path.dirname(_sys.executable)
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
LOG_DIR = os.path.join(BASE_DIR, "logs")

# PyInstaller --onefile：打包资源在临时解压目录 _MEIPASS，退出即删
# 首次启动时把 data/ 下的必要模板拷到 exe 旁边，持久化
# 图片目录：不仅检查目录存在，还检查图片数量；少于最新数量则重新释放
_MEI = getattr(_sys, "_MEIPASS", None)
_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}


def _count_images(root):
    """递归统计目录里的图片文件数"""
    n = 0
    for rp, _, fs in os.walk(root):
        for f in fs:
            if os.path.splitext(f)[1].lower() in _IMAGE_EXTS:
                n += 1
    return n


if getattr(_sys, "frozen", False) and _MEI is not None:
    _src_data = os.path.join(_MEI, "data")
    if os.path.isdir(_src_data):
        os.makedirs(DATA_DIR, exist_ok=True)
        for _name in os.listdir(_src_data):
            _src = os.path.join(_src_data, _name)
            _dst = os.path.join(DATA_DIR, _name)
            if os.path.isdir(_src):
                # 图片目录（c_images / boss_images / pet_images / biao）：
                # 若目标图片数量 < 源数量 → 删掉目标全量重拷；否则补缺失
                os.makedirs(_dst, exist_ok=True)
                _src_img = _count_images(_src)
                _dst_img = _count_images(_dst) if os.path.isdir(_dst) else 0
                if _dst_img < _src_img:
                    if os.path.isdir(_dst):
                        shutil.rmtree(_dst, ignore_errors=True)
                    shutil.copytree(_src, _dst)
                else:
                    for _root, _dirs, _files in os.walk(_src):
                        _rel = os.path.relpath(_root, _src)
                        _out = _dst if _rel == "." else os.path.join(_dst, _rel)
                        os.makedirs(_out, exist_ok=True)
                        for _f in _files:
                            _fd = os.path.join(_out, _f)
                            if not os.path.exists(_fd):
                                shutil.copy2(os.path.join(_root, _f), _fd)
            elif not os.path.exists(_dst):    # 文件不覆盖用户已有数据
                shutil.copy2(_src, _dst)

# ============ 日志 ============
import logging
import logging.handlers

os.makedirs(LOG_DIR, exist_ok=True)
logger = logging.getLogger("mtbot")
if not logger.handlers:
    logger.setLevel(logging.INFO)
    _fmt = logging.Formatter("[%(asctime)s] [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")
    _fh = logging.handlers.RotatingFileHandler(
        os.path.join(LOG_DIR, "bot.log"), maxBytes=5 * 1024 * 1024,
        backupCount=5, encoding="utf-8")
    _fh.setFormatter(_fmt)
    _ch = logging.StreamHandler()
    _ch.setFormatter(_fmt)
    logger.addHandler(_fh)
    logger.addHandler(_ch)
    logger.propagate = False


def today_str():
    """每次都取当天日期。原来用模块级 today 常量，跨零点后会一直停在昨天"""
    return str(date.today())


# ==== 插件化：让插件里的 import bot 指向当前运行的 __main__ ====
if __name__ == "__main__":
    _sys.modules.setdefault("bot", _sys.modules["__main__"])

# ============ 版本号（打包/更新时同步改这里和 AI/app.py 的 AI_VERSION） ============
BOT_VERSION = "1.1.0"

# 机器人自身 QQ / 昵称（首次调用 get_login_info 后缓存，供合并转发卡片等用）
BOT_SELF_ID = ""
BOT_NICKNAME = "小穆"

# ============ 游戏冷却（秒），设成 0 就是关闭限制 ============
GAME_COOLDOWN = {
    "猜拳": 8,
    "摇骰子": 8,
    "21点": 8,
    "偷取": 8,
}

# 机器人唤醒名：整句「小穆」/「小穆.」，或只 @机器人 时回应
BOT_WAKE_NAME = "小穆"
WAKE_REPLIES = [
    "我在～ 发【菜单】看看我会什么",
    "来啦来啦～ 先发【签到】领今天的资源吧",
    "小穆在！发【菜单】看看全部玩法",
    "叫我干嘛～ 发【今日运势】看看今天运气怎么样",
    "我在～ 想玩游戏就发【游戏中心】",
    "到！有事发【菜单】，没事也可以发【今日运势】",
    "我在我在～ 发【背包】看看你的家底",
    "唤醒成功✨ 发【每日任务】看看今天能领什么",
]

zc_commands = {}
zz_commands = []

pending_calls = {}
call_counter = 0
pending_verify_tasks = {}
pending_choices = {}    # 修仙破境交互等待：key=f"{group_key}-{user_key}" → dict(step, data)
active_ws = None  # 当前桥接连接，供整点报时等主动推送使用

# ============ 全局资源配置 ============
CURRENCY_TYPES = ["铜币", "金币", "钻石"]
CARD_TYPES = ["禁言卡", "解禁卡", "踢人卡", "段位保护卡"]
# 宝箱：宝箱=普通品质，其余为副本专属高品质
CHEST_TYPES = ["宝箱", "精致宝箱", "传说宝箱", "神话宝箱"]
RESOURCE_TYPES = (CURRENCY_TYPES + CARD_TYPES
                  + ["经验", "下品灵石", "中品灵石", "上品灵石"] + CHEST_TYPES)
_RES_ALT = "|".join(RESOURCE_TYPES)
# ============ API 调用 ============
# 发送节流：所有会产生群/私聊消息的 action 统一排队并随机抖动
# 单群最小间隔 1.5~3 秒，全局最小间隔 0.4~1.2 秒，发送前再随机等 0.6~1.8 秒
# （原来只有 send_with_delay 有延迟，call_api 直接发，整点报时/结算/语音会成串打出去）
_SEND_ACTIONS = {
    "send_group_msg", "send_group_ai_record", "send_group_forward_msg",
    "send_group_poke", "send_private_msg", "send_like",
    "set_msg_emoji_like", "send_group_sign", "send_group_notice",
}
_send_lock = asyncio.Lock()
_last_send_any = 0.0
_last_send_group = {}


async def _wait_send_slot(action, params):
    """官方机器人接口本身有频控，不再做本地随机延迟。"""
    return


async def call_api(websocket, action, params, timeout=None):
    if timeout is None:
        # 发消息类 action 可能附带富媒体上传/卡片渲染，5 秒容易被误判成超时
        timeout = 45 if action in _SEND_ACTIONS else 5
    global call_counter
    call_counter += 1
    echo = f"call_{call_counter}"

    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    pending_calls[echo] = fut

    try:
        await _wait_send_slot(action, params)
        await websocket.send(json.dumps({
            "action": action,
            "params": params,
            "echo": echo
        }))
        result = await asyncio.wait_for(fut, timeout=timeout)
        return result.get("status") == "ok", result
    except asyncio.TimeoutError:
        return False, {"error": "timeout"}
    except ConnectionClosed:
        # 桥接断开/重连时 send 会抛这个，属于正常断线，不当作错误
        return False, {"error": "disconnected"}
    finally:
        pending_calls.pop(echo, None)


async def fetch_bot_info(websocket):
    """获取并缓存机器人自身 QQ 号和昵称（失败时保留旧值）"""
    global BOT_SELF_ID, BOT_NICKNAME
    try:
        ok, res = await call_api(websocket, "get_login_info", {}, timeout=8)
        if ok:
            info = res.get("data") or {}
            if info.get("user_id"):
                BOT_SELF_ID = str(info["user_id"])
            if info.get("nickname"):
                BOT_NICKNAME = info["nickname"]
    except Exception:
        pass
    return BOT_SELF_ID, BOT_NICKNAME


# ============ 每日一言词库（纯内置，不读外部文件） ============
DAILY_SENTENCES = [
    # --- 温暖励志 ---
    "星光不问赶路人，时光不负有心人。",
    "生活明朗，万物可爱，人间值得，未来可期。",
    "不要因为没有掌声而丢掉自己的梦想。",
    "种一棵树最好的时间是十年前，其次是现在。",
    "愿你走出半生，归来仍是少年。",
    "人生如逆旅，我亦是行人。",
    "保持热爱，奔赴山海。",
    "慢慢来，会好的，你又不差。",
    "乾坤未定，你我皆是黑马。",
    "你若盛开，蝴蝶自来；你若精彩，天自安排。",
    "心之所向，素履以往；生如逆旅，一苇以航。",
    "山高路远，看世界，也找自己。",
    "所有的努力，都会在某一刻开出花来。",
    "别慌，月亮也正在大海某处迷茫。",
    "愿你以渺小启程，以伟大结束。",
    "纵有疾风起，人生不言弃。",
    "生活的答案，藏在每一次不放弃里。",
    "把日子过成诗，把远方走成家。",
    "愿你所行皆坦途，所遇皆良善。",
    "今天也要做一束光，照亮自己，也温暖别人。",
    "前路浩浩荡荡，万事皆可期待。",
    "你只管努力，剩下的交给时间。",
    "人生没有白走的路，每一步都算数。",
    "熬过低谷，繁花自会盛开。",
    "把热爱当作路，把坚持当作灯。",
    "愿你在冷铁卷刃前，得以窥见天光。",
    "春有百花秋有月，夏有凉风冬有雪。",
    "海到无边天作岸，山登绝顶我为峰。",
    "长风破浪会有时，直挂云帆济沧海。",
    "千磨万击还坚劲，任尔东西南北风。",
    "会当凌绝顶，一览众山小。",
    "宝剑锋从磨砺出，梅花香自苦寒来。",
    "路漫漫其修远兮，吾将上下而求索。",
    "天生我材必有用，千金散尽还复来。",
    "莫愁前路无知己，天下谁人不识君。",
    "须知少年凌云志，曾许人间第一流。",
    "但愿人长久，千里共婵娟。",
    "落红不是无情物，化作春泥更护花。",
    "谁言寸草心，报得三春晖。",
    "纸上得来终觉浅，绝知此事要躬行。",
    "问渠那得清如许？为有源头活水来。",
    "非淡泊无以明志，非宁静无以致远。",
    "博观而约取，厚积而薄发。",
    "天行健，君子以自强不息。",
    "地势坤，君子以厚德载物。",
    "不积跬步，无以至千里；不积小流，无以成江海。",
    "锲而不舍，金石可镂。",
    "仰天大笑出门去，我辈岂是蓬蒿人。",
    "竹杖芒鞋轻胜马，谁怕？一蓑烟雨任平生。",
    # --- 古典诗句 · 写景 ---
    "大漠孤烟直，长河落日圆。",
    "疏影横斜水清浅，暗香浮动月黄昏。",
    "接天莲叶无穷碧，映日荷花别样红。",
    "明月松间照，清泉石上流。",
    "两个黄鹂鸣翠柳，一行白鹭上青天。",
    "忽如一夜春风来，千树万树梨花开。",
    "日出江花红胜火，春来江水绿如蓝。",
    "沾衣欲湿杏花雨，吹面不寒杨柳风。",
    "山中何事？松花酿酒，春水煎茶。",
    "落霞与孤鹜齐飞，秋水共长天一色。",
    "云想衣裳花想容，春风拂槛露华浓。",
    "青天有月来几时？我今停杯一问之。",
    "山不在高，有仙则名；水不在深，有龙则灵。",
    "蝉噪林逾静，鸟鸣山更幽。",
    "明月几时有？把酒问青天。",
    # --- 悲凉 · 孤独 · 无常 ---
    "人生天地间，忽如远行客。",
    "年年岁岁花相似，岁岁年年人不同。",
    "物是人非事事休，欲语泪先流。",
    "无可奈何花落去，似曾相识燕归来。",
    "此情可待成追忆，只是当时已惘然。",
    "曾经沧海难为水，除却巫山不是云。",
    "十年生死两茫茫，不思量，自难忘。",
    "无边落木萧萧下，不尽长江滚滚来。",
    "夕阳无限好，只是近黄昏。",
    "抽刀断水水更流，举杯消愁愁更愁。",
    "弃我去者，昨日之日不可留。",
    "前不见古人，后不见来者。念天地之悠悠，独怆然而涕下。",
    "月落乌啼霜满天，江枫渔火对愁眠。",
    "白日放歌须纵酒，青春作伴好还乡。",
    "冠盖满京华，斯人独憔悴。",
    "千秋万岁名，寂寞身后事。",
    "死去元知万事空，但悲不见九州同。",
    "山河破碎风飘絮，身世浮沉雨打萍。",
    "寻寻觅觅，冷冷清清，凄凄惨惨戚戚。",
    "天若有情天亦老，人间正道是沧桑。",
    "悲莫悲兮生别离，乐莫乐兮新相知。",
    "从此无心爱良夜，任他明月下西楼。",
    "人面不知何处去，桃花依旧笑春风。",
    "本是同根生，相煎何太急。",
    "世情薄，人情恶，雨送黄昏花易落。",
    "阁中帝子今何在？槛外长江空自流。",
    "百岁光阴一梦蝶，重回首往事堪嗟。",
    "念桥边红药，年年知为谁生。",
    "侬今葬花人笑痴，他年葬侬知是谁。",
    "一朝春尽红颜老，花落人亡两不知。",
    # --- 豁达 · 哲思 ---
    "人生得意须尽欢，莫使金樽空对月。",
    "行到水穷处，坐看云起时。",
    "回首向来萧瑟处，也无风雨也无晴。",
    "不以物喜，不以己悲。",
    "穷则独善其身，达则兼济天下。",
    "己所不欲，勿施于人。",
    "知足者富，强行者有志。",
    "人生天地之间，若白驹之过隙，忽然而已。",
    "往者不可谏，来者犹可追。",
    "知人者智，自知者明。",
    "胜人者有力，自胜者强。",
    "上善若水，水善利万物而不争。",
    "祸兮福之所倚，福兮祸之所伏。",
    "静水流深，沧笙踏歌。",
    "此心安处是吾乡。",
    # —— 爱情篇 ——
    "愿有岁月可回首，且以深情共白头。",
    "山有木兮木有枝，心悦君兮君不知。",
    "只愿君心似我心，定不负相思意。",
    "两情若是久长时，又岂在朝朝暮暮。",
    "入我相思门，知我相思苦。",
    "衣带渐宽终不悔，为伊消得人憔悴。",
    "身无彩凤双飞翼，心有灵犀一点通。",
    "在天愿作比翼鸟，在地愿为连理枝。",
    "你若安好，便是晴天。",
    "南风知我意，吹梦到西洲。",
    "海底月是天上月，眼前人是心上人。",
    "白茶清欢无别事，我在等风也等你。",
    "春风十里不如你。",
    "斯人若彩虹，遇上方知有。",
    "愿得一心人，白首不相离。",
    # —— 人生篇 ——
    "星光不问赶路人，时光不负有心人。",
    "生活明朗，万物可爱，人间值得，未来可期。",
    "愿你出走半生，归来仍是少年。",
    "心若向阳，无畏悲伤。",
    "万物皆有裂痕，那是光照进来的地方。",
    "种一棵树最好的时间是十年前，其次是现在。",
    "你只管努力，剩下的交给时间。",
    "凡心所向，素履所往，生如逆旅，一苇以航。",
    "慢慢来，比较快。",
    "昨日之深渊，今日之浅谈。",
    "愿你成为自己的太阳，无需凭借谁的光。",
    "你要悄悄拔尖，然后惊艳所有人。",
    "不慌不忙，做一个温柔有力量的人。",
    "所有的幸运，都是努力埋下的伏笔。",
    "保持热爱，奔赴山海。",
]

def get_daily_sentence(date_str):
    hash_val = int(hashlib.md5(date_str.encode('utf-8')).hexdigest(), 16)
    return DAILY_SENTENCES[hash_val % len(DAILY_SENTENCES)]


def get_hourly_sentence(date_str, hour):
    """整点报时用：同一天不同整点换一句，相邻整点不会重复。

    Args:
        date_str: 日期字符串（YYYY-MM-DD）。
        hour: 当前整点（0~23）。

    Returns:
        该整点的一句话。
    """
    total = len(DAILY_SENTENCES)
    base = int(hashlib.md5(date_str.encode('utf-8')).hexdigest(), 16) % total
    step = next((s for s in (7, 11, 13, 3, 1) if math.gcd(s, total) == 1), 1)
    return DAILY_SENTENCES[(base + int(hour) * step) % total]


# 节日判定与整点报时文案分别由 plugins/festivals.py、plugins/chime.py 负责


# ============ 发送消息 ============
# 关机播报一次性放行：关机瞬间要回一句「已关机」，之后再无任何群消息
_power_off_notice = {}

# 卡片渲染（编排在 bot 这边，插件只负责转发）：找不到渲染包就当没有
_card_materialize = None
_card_warned = False


def _get_card_materializer():
    """懒加载卡片渲染包：plugins.cards（内置）→ 旧版外部 cards 目录"""
    global _card_materialize, _card_warned
    if _card_materialize is not None:
        return _card_materialize
    # 内置渲染包（放在 plugins/cards 里）；必须等 plugins 导入完成后再加载
    try:
        from plugins.cards import materialize as fn
        logger.info("[卡片] 渲染包已加载（plugins.cards）")
        _card_materialize = fn
        return fn
    except Exception:
        # 启动早期 plugins 可能还没导入完，此时静默跳过，下次发消息再试
        if "plugins" not in _sys.modules:
            return None

    here = os.path.dirname(os.path.abspath(__file__))
    exe = os.path.dirname(os.path.abspath(_sys.executable))
    roots = [
        here,                       # 旧版：000123/cards
        os.path.dirname(here),      # 兼容更早：上一层目录放 cards
        exe,                        # bot.exe 所在目录
        os.path.dirname(exe),       # exe 上一层
        os.getcwd(),                # 启动目录
        os.path.dirname(os.getcwd()),
    ]
    for root in dict.fromkeys(roots):
        if not root or not os.path.isdir(os.path.join(root, "cards")):
            continue
        if root not in _sys.path:
            _sys.path.insert(0, root)
        try:
            from cards import materialize as fn
        except Exception:  # noqa: BLE001 某一份坏了就换下一条路径
            continue
        logger.info(f"[卡片] 渲染包已加载：{os.path.join(root, 'cards')}")
        _card_materialize = fn
        return fn
    if not _card_warned:
        _card_warned = True
        logger.warning("[卡片] 没找到 cards 渲染包，卡片渲染仍由 AstrBot 插件负责")
    return None


def allow_power_off_notice(group_key, seconds=10):
    _power_off_notice[str(group_key)] = _t.time() + seconds


async def send_with_delay(websocket, message_data):
    # 关机闸门：关机群一律不发任何群消息（含定时播报、群日志、AI 回复）
    if message_data.get("action") == "send_group_msg":
        gid = str((message_data.get("params") or {}).get("group_id", ""))
        cfg = group_config.get(gid)
        if cfg and cfg.get("关机") == "开":
            if _t.time() > _power_off_notice.get(gid, 0):
                return False
            _power_off_notice.pop(gid, None)

    # 卡片就地出图：把带卡片数据的 image 段换成渲染好的本地图片
    card_fn = None
    if message_data.get("action") in ("send_group_msg", "send_private_msg"):
        card_fn = _get_card_materializer()
    if card_fn:
        params = message_data.get("params") or {}
        segs = params.get("message")
        if isinstance(segs, list) and any(
            isinstance(s, dict) and s.get("type") == "image" for s in segs
        ):
            try:
                new_segs = await card_fn(segs)
                if new_segs is not segs:
                    params["message"] = new_segs
            except Exception as e:  # noqa: BLE001 渲染失败也要把消息发出去
                logger.warning(f"[卡片] 渲染异常，退回原消息：{type(e).__name__}: {e}")

    await _wait_send_slot(message_data.get("action"), message_data.get("params"))
    try:
        await websocket.send(json.dumps(message_data))
    except ConnectionClosed:
        # 连接已断开（桥接重启/断网），这条回复直接丢弃
        return False
    return True


# ============ 数据读写 ============
def _backup_path(path):
    return path + ".bak"


def _load_json(path, default):
    """读 JSON，坏文件自动回退到 .bak，避免一次坏写就让机器人起不来"""
    for p in (path, _backup_path(path)):
        if not os.path.exists(p):
            continue
        try:
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
            logger.warning(f"[数据] 读取 {p} 失败：{e}")
    return default


_last_backup = {}


def _save_json(data, path):
    """原子写：先写 .tmp 再 os.replace，防止写到一半进程退出把存档截断"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    # 每 5 分钟留一份 .bak，坏档时可以回滚
    now = _t.time()
    if os.path.exists(path) and now - _last_backup.get(path, 0) > 300:
        try:
            shutil.copy2(path, _backup_path(path))
            _last_backup[path] = now
        except OSError:
            pass
    os.replace(tmp, path)


# ============ 数据存储（SQLite，详见 dbstore.py） ============
import dbstore as _db  # noqa: E402

DB_PATH = os.path.join(DATA_DIR, "bot.db")
_db.init(DB_PATH)


def load_ops():
    return _db.load_ops()


def save_ops(data):
    _db.save_ops(data)


def load_market():
    return _db.load_market()


def save_market(data):
    _db.save_market(data)


user_data = _db.load_users()

# 首次启动：库是空的、但旁边还有老的 JSON 存档 → 自动导一次（JSON 文件本身不动）
# 加 imported_at 判断：清空全部数据后重启，不能再从旧 JSON 把数据导回来
if not user_data and not _db.get_meta("imported_at"):
    _json_users = os.path.join(DATA_DIR, "user_data.json")
    if os.path.exists(_json_users):
        _migrated = _db.import_json(DATA_DIR)
        logger.info(f"[数据] 检测到旧 JSON 存档，已自动导入 SQLite：{_migrated}")
        logger.info("[数据] 运行 python zhuan.py 可以看迁移详情，并把 JSON 改名成 .bak")
        user_data = _db.load_users()


def save_data(data):
    _db.save_users(data)


PENDING_PATH = os.path.join(DATA_DIR, "migrate_pending.json")
_pending_old = None


def rank_card(title, rows, footer="", subtitle="", style="list"):
    """构造排行榜卡片消息段。

    Args:
        title: 卡片标题，例如「财富之榜」。
        rows: [(名字, 数值文本), ...]，最多取前 10。
        footer: 卡片底部说明。
        subtitle: 标题下的一行小字，例如参与人数。
        style: 版式，list / podium / dark / cards。

    Returns:
        OneBot 消息段列表。
    """
    return [{"type": "image", "data": {"rank_card": {
        "title": str(title),
        "subtitle": str(subtitle),
        "footer": str(footer),
        "style": str(style),
        "rows": [{"name": str(n), "value": str(v)} for n, v in rows[:10]],
    }}}]


def _merge_old_data(old, new):
    """老存档合并进新档：新档已有的大数值取大的，老档独有的字段补进来。"""
    if isinstance(old, dict) and isinstance(new, dict):
        out = dict(new)
        for key, value in old.items():
            out[key] = _merge_old_data(value, out[key]) if key in out else value
        return out
    if isinstance(old, list) and isinstance(new, list):
        out = list(new)
        for item in old:
            if item not in out:
                out.append(item)
        return out
    empty = (None, "", 0, False)
    if new in empty or new == [] or new == {}:
        return old
    if old in empty or old == [] or old == {}:
        return new
    num = (int, float)
    if isinstance(old, num) and isinstance(new, num) \
            and not isinstance(old, bool) and not isinstance(new, bool):
        return max(old, new)
    return new


def claim_pending_old(group_key, nickname, user):
    """旧存档按昵称挂起，玩家第一次发言时认领合并（迁移脚本认不出新档里还没出现过的人）。"""
    global _pending_old
    if _pending_old is None:
        try:
            with open(PENDING_PATH, "r", encoding="utf-8") as f:
                _pending_old = json.load(f)
        except (OSError, ValueError):
            _pending_old = {}
    if not _pending_old:
        return False
    key = f"{group_key}|{str(nickname or '').strip()}"
    record = _pending_old.pop(key, None)
    if not isinstance(record, dict):
        return False
    user.update(_merge_old_data(record, user))
    try:
        with open(PENDING_PATH, "w", encoding="utf-8") as f:
            json.dump(_pending_old, f, ensure_ascii=False, indent=1)
    except OSError as e:
        logger.warning(f"[迁移] 保存 migrate_pending.json 失败：{e}")
    save_data(user_data)
    logger.info(f"[迁移] {key} 已认领旧存档（铜币 {user.get('铜币')}）")
    return True


group_config = _db.load_groups()


def save_group(data):
    _db.save_groups(data)


bottles = _db.load_bottles()


def save_bottles(data):
    _db.save_bottles(data)


def migrate_group_config():
    """老存档里 黑名单/白名单/待踢 可能混着 int 和 str，统一成 str，否则名单判定失效"""
    if not isinstance(group_config, dict):
        return
    for cfg in group_config.values():
        if not isinstance(cfg, dict):
            continue
        for field in ("黑名单", "白名单", "待踢"):
            lst = cfg.get(field)
            if isinstance(lst, list):
                cfg[field] = [str(x) for x in lst]


migrate_group_config()


def init_user(group_key, user_key):
    defaults = {
        "铜币": 0, "金币": 0, "钻石": 0, "经验": 0, "等级": 1,
        "存款铜币": 0, "存款金币": 0, "存款钻石": 0,
        "签到次数": 0, "签到时间": "", "禁言卡": 0, "解禁卡": 0,
        "踢人卡": 0, "段位保护卡": 0, "昵称": "",
        "回血药": 0, "还魂丹": 0,
        "突破石": 0, "洗练石": 0, "宝箱": 0, "精致宝箱": 0,
        "传说宝箱": 0, "神话宝箱": 0, "开脉丹": 0,
        "收藏卡": {},             # {系列: {卡名: 数量}}
        "装备突破": {}, "装备洗练": {},
        "pvp积分": 0, "pvp段位": "见习", "pvp连胜": 0, "pvp场次": 0,
        "违禁次数": 0, "验证": 0, "验证答案": None, "验证错误次数": 0,
        "已领新手礼包": False,
        "游戏": {},
        "游戏冷却": {},
        "今日发言": 0,
        "今日签到时间戳": 0,
        "今日任务日期": "",
        "今日任务": {"签到": False, "发言": 0, "游戏": False, "抽奖": False,
                 "钓鱼": False, "全完成": False},
        "今日抽奖次数": 0,
        "今日运势日期": "",
        "今日运势": {},
        "今日扔瓶": 0,
        "今日捞瓶": 0,
        "今日点赞日期": "",
        "今日语音次数": 0,
        "上次语音时间": 0,
        "武器": {},
        "装备武器": "",
        "装备": {"武器": {}, "盔甲": {}, "饰品": {}},
        "已装备": {"武器": [], "盔甲": [], "饰品": []},
        "当前血量": 0,
        "今日死亡": False,
        "今日复活": False,
        "今日付费复活": False,
        "今日额外出手": 0,
        "副本": {"最高层": 0, "日期": "", "进行中": None},
        "增益": {},
        "境界": 0, "灵气": 0,
        "下品灵石": 0, "中品灵石": 0, "上品灵石": 0,
        "鱼竿": "普通鱼竿",
        "鱼饵": {"普通鱼饵": 10},
        "今日商店": {},
        "连签天数": 0,
        "上次签到日期": "",
        "周任务日期": "",
        "周统计": {},
        "周任务已领": [],
        "成就已达成": {},
        "成就已领取": [],
        "佩戴成就": "",
        "成就累计": {},
        "银行": {"信用": 1, "存款": [], "贷款": None, "黑户到期": "",
                 "违约次数": 0, "利息累计": 0, "利息信用": 0},
        "五行属性": "",           # 空或"普通"或"金/木/水/火/土"，10 级前为空
        # —— 灵宠系统 ——
        "灵宠": None,             # 当前灵宠 dict 或 None
        "灵宠待售": None,         # 待定价挂市场的灵宠
        "灵宠令": 0,              # 抽卡券
        "灵宠粮": 0,              # 升级材料
        "灵髓": 0,                # 升级材料（灵宠转化）
        "灵宠抽卡数": 0,          # 累计抽卡（小保底计数）
        "灵宠小保底": False,      # 小保底是否已用
        "灵宠周抽卡数": 0,        # 本周抽卡（大保底计数）
        "灵宠大保底": False,      # 本周大保底是否已用
        "灵宠大保底周": "",       # 大保底归属周
        "灵宠令购买日": "",       # 灵宠令每日限购
        "灵宠令今日购买": 0,
        # —— 新手任务 ——
        "新手任务": {},           # {任务名: 完成数}
        "新手任务已领": False,    # 全部完成奖励是否已领
    }
    user_data.setdefault(group_key, {})
    if user_key not in user_data[group_key]:
        user_data[group_key][user_key] = copy.deepcopy(defaults)
    else:
        for k, v in defaults.items():
            if k not in user_data[group_key][user_key]:
                user_data[group_key][user_key][k] = copy.deepcopy(v)


# ============ 成就计数器 ============
def bump_ach(user, key, n=1):
    """成就累计计数；任何异常都不能影响主流程"""
    try:
        c = user.get("成就累计")
        if not isinstance(c, dict):
            c = {}
            user["成就累计"] = c
        c[key] = int(c.get(key, 0)) + n
    except Exception:
        pass


# ============ 周任务 / 连签 ============
# ============ 五行属性 ============
ELEMENTS = ["普通", "金", "木", "水", "火", "土"]
ELEMENT_EMOJI = {"普通": "⚪", "金": "🟡", "木": "🟢", "水": "🔵", "火": "🔴", "土": "🟤"}
# 相克链：火→金→木→土→水→火（A 克 B = 伤害 ×1.35；被克 ×0.65；普通属性不参与克制）
ELEMENT_COUNTER = {"火": "金", "金": "木", "木": "土", "土": "水", "水": "火"}
ELEMENT_SELECT_LEVEL = 10              # 多少级才能选属性
ELEMENT_REROLL_COST = 50               # 重选属性消耗钻石
ELEMENT_COUNTER_MULT = 1.35            # 克制伤害倍率
ELEMENT_WEAK_MULT = 0.65               # 被克伤害倍率
ELEMENT_BOSS_RATE = 0.50               # BOSS 50% 概率带五行属性
ELEMENT_SUMMON_RATE = 0.50             # 召唤 BOSS 同样 50%
ELEMENT_EVENT_RATE = 0.50              # 世界事件 BOSS 50%
ELEMENT_DUNGEON_MOB_RATES = {"BOSS": 0.40, "精英": 0.40, "小怪": 0.25}  # 副本


def _split_elems(value):
    """把「火+木」这类复合五行拆成列表；「普通」/空 返回空列表。"""
    if not value or value == "普通":
        return []
    parts = str(value).replace("、", "+").replace("/", "+").split("+")
    return [p for p in (x.strip() for x in parts) if p and p != "普通"]


def element_mult(attacker, defender, player_mastery=0.0):
    """攻击者对防御者的克制倍率。attacker/defender 为空或"普通"时返回 1.0

    player_mastery：调用方（通常是玩家）的五行精通值（0~0.30）。
      精通值每 +0.05 → 克制倍率 +0.10、被克倍率 -0.10。
      上限 0.30：克制 1.3→1.6、被克 0.7→0.4。

    复合五行（如「火+木」）：取所有组合里对「持双属性方」最有利的一档。
      即攻击方双属性 → 挑最能克制对手的元素；防守方双属性 → 对手更容易打出克制。
    """
    atk_list = _split_elems(attacker)
    def_list = _split_elems(defender)
    if not atk_list or not def_list:
        return 1.0
    m = max(0.0, min(0.30, float(player_mastery or 0.0)))
    mults = []
    for a in atk_list:
        for d in def_list:
            if ELEMENT_COUNTER.get(a) == d:          # 攻击者克防御者
                mults.append(round(ELEMENT_COUNTER_MULT + m, 3))
            elif ELEMENT_COUNTER.get(d) == a:        # 防御者克攻击者
                mults.append(round(ELEMENT_WEAK_MULT - m, 3))
            else:
                mults.append(1.0)
    return max(mults)


def element_label(elem):
    """属性面板显示：🟢木 这种；复合属性显示成「🔥火 · 🌿木」"""
    if not elem or elem == "普通":
        return "⚪无"
    parts = _split_elems(elem)
    if len(parts) > 1:
        return " · ".join(f"{ELEMENT_EMOJI.get(p, '')}{p}" for p in parts)
    return f"{ELEMENT_EMOJI.get(elem, '')}{elem}"


def rand_element(rnd=None, element_rate=None):
    """随机出一个属性；1-element_rate 概率是"普通"，否则随机五行之一"""
    if element_rate is None:
        element_rate = ELEMENT_BOSS_RATE
    r = rnd or random
    if r.random() < element_rate:
        return r.choice(["金", "木", "水", "火", "土"])
    return "普通"


# ============ 周任务 / 连签 ============
WEEK_TASKS = [
    ("发言", 30, {"金币": 30, "经验": 100, "灵宠令": 1}),
    ("签到", 5, {"金币": 50, "经验": 150, "灵宠令": 1}),
    ("抽奖", 10, {"金币": 40, "铜币": 300, "灵宠令": 1}),
    ("赠送", 5, {"金币": 30, "灵宠令": 1}),
    ("PVP", 5, {"金币": 50, "经验": 50, "灵宠令": 1}),
    ("钓鱼", 10, {"金币": 40, "铜币": 300, "灵宠令": 1}),
    ("收获", 1, {"金币": 30, "经验": 100, "灵宠令": 1}),
]
WEEK_TASK_TEXT = {"发言": "发言 30 条", "签到": "签到 5 天",
                  "抽奖": "抽奖 10 次", "赠送": "赠送 5 次",
                  "PVP": "PVP 5 场", "钓鱼": "钓鱼 10 竿",
                  "收获": "农场收获 1 次"}

# Q群管家：按 QQ 号忽略其所有消息（玩家无法改 QQ 号，避免用昵称冒充）
QUN_BUTLER_UIN = "2854196310"


def week_start_str():
    d = date.today()
    return str(d.fromordinal(d.toordinal() - d.weekday()))


def _week_defs():
    """本周任务表：优先用 weekly 池子抽签（20 条抽 4），失败回退固定表"""
    try:
        from plugins.weekly import bot_week_tasks
        defs = bot_week_tasks()
        if defs:
            return defs
    except Exception:
        pass
    return list(WEEK_TASKS)


def ensure_weekly_reset(user):
    """跨周重置周任务计数，返回是否重置了"""
    wk = week_start_str()
    if user.get("周任务日期") != wk:
        user["周任务日期"] = wk
        user["周统计"] = {name: 0 for name, _, _ in _week_defs()}
        user["周任务已领"] = []
        user["周任务全完成"] = False
        return True
    if not isinstance(user.get("周统计"), dict):
        user["周统计"] = {name: 0 for name, _, _ in _week_defs()}
    if not isinstance(user.get("周任务已领"), list):
        user["周任务已领"] = []
    return False


def bump_week(user, key, n=1):
    """周任务计数 + 自动领奖；返回提示消息或 None"""
    try:
        ensure_weekly_reset(user)
        st = user.setdefault("周统计", {})
        st[key] = int(st.get(key, 0)) + n
        return _auto_claim_week(user)
    except Exception:
        return None


def _auto_claim_week(user):
    """自动领取已达成的周任务奖励，返回提示消息或 None"""
    claimed = user.setdefault("周任务已领", [])
    st = user.setdefault("周统计", {})
    got = []
    for name, target, reward in _week_defs():
        if name in claimed:
            continue
        if int(st.get(name, 0)) < target:
            continue
        claimed.append(name)
        for cur, amt in reward.items():
            user[cur] = int(user.get(cur, 0)) + amt
        user["灵气"] = int(user.get("灵气", 0)) + 30
        got.append((name, reward))
    if not got:
        return None

    msg_lines = []
    for name, reward in got:
        rw = "，".join(f"{v}{k}" for k, v in reward.items())
        msg_lines.append(f" 完成周任务[{name}]：{rw} +30 灵气")

    if len(claimed) == len(WEEK_TASKS) and not user.get("周任务全完成"):
        user["周任务全完成"] = True
        user["钻石"] = int(user.get("钻石", 0)) + 1
        user["宝箱"] = int(user.get("宝箱", 0)) + 1
        user["灵气"] = int(user.get("灵气", 0)) + 50
        user["灵宠令"] = int(user.get("灵宠令", 0)) + 1
        msg_lines.append("🎉 本周任务全部完成！额外 +1 钻石 +1 宝箱 +1 灵宠令 +50 灵气")

    return "\n".join(msg_lines)


def claim_week_rewards(user):
    """领取已达成的周任务奖励，返回 [(任务名, 奖励字典)]"""
    ensure_weekly_reset(user)
    claimed = user.setdefault("周任务已领", [])
    st = user.setdefault("周统计", {})
    got = []
    for name, target, reward in _week_defs():
        if name in claimed:
            continue
        if int(st.get(name, 0)) < target:
            continue
        claimed.append(name)
        for cur, amt in reward.items():
            user[cur] = int(user.get(cur, 0)) + amt
        user["灵气"] = int(user.get("灵气", 0)) + 30
        got.append((name, reward))
    return got


# ============ 等级换算 ============
def game_cooldown_left(user, name):
    """返回还需要等待的秒数，0 表示可以玩"""
    cd = GAME_COOLDOWN.get(name, 0)
    if cd <= 0:
        return 0
    last = user.get("游戏冷却", {}).get(name, 0)
    remain = cd - (_t.time() - last)
    return max(0, int(remain + 0.999))


def mark_game_cooldown(user, name):
    user.setdefault("游戏冷却", {})[name] = _t.time()


def calc_level(total_exp):
    level = 1
    used = 0
    while True:
        need = level * 100
        if total_exp - used < need:
            break
        used += need
        level += 1
    remain = total_exp - used
    next_need = level * 100
    return level, remain, next_need


def fmt_num(n):
    """大数字简写：10000 → 10K，1500000 → 1.5M，2000000000 → 2B"""
    try:
        n = int(n)
    except Exception:
        return str(n)
    sign = "-" if n < 0 else ""
    n = abs(n)
    for unit, div in (("B", 1000000000), ("M", 1000000), ("K", 1000)):
        if n >= div:
            v = n / div
            if v >= 100:
                return f"{sign}{v:.0f}{unit}"
            return f"{sign}{v:.1f}".replace(".0", "") + unit
    return f"{sign}{n}"


# ============ 限时增益（铜币消耗） ============
BUFFS = {
    "双倍经验": (8000, "当天游戏经验 ×2"),
    "伤害加成": (12000, "当天 BOSS 伤害 +20%"),
    "好运": (8000, "当天运势 +10（BOSS/PVP 生效）"),
    "强化折扣": (8000, "当天强化费用 -25%"),
    "升品好运": (10000, "当天升品成功率 +12%"),
    "暴击提升": (9000, "当天暴击率 +15%"),
    "减伤护体": (9000, "当天受到 BOSS 反击伤害 -25%"),
    "副本补给": (12000, "当天进副本额外 +3 行动点"),
}


def parse_amount(text):
    """解析数量参数：全部/所有/全 → -1，一半/半 → -2，其余按正整数（失败 0）。"""
    t = str(text or "").strip()
    if t in ("全部", "所有", "全", "all", "ALL"):
        return -1
    if t in ("一半", "半", "half", "HALF"):
        return -2
    try:
        return max(0, int(t))
    except ValueError:
        return 0


def buff_active(user, name):
    """增益是否在今日生效"""
    b = user.get("增益")
    return isinstance(b, dict) and b.get(name) == today_str()


def active_buff_name(user):
    """返回今天生效中的增益名；没有则返回空串（一天只能持有一种增益）"""
    b = user.get("增益")
    if isinstance(b, dict):
        for n in BUFFS:
            if b.get(n) == today_str():
                return n
    return ""


def luck_bonus(user):
    """好运增益带来的额外运气值"""
    return 10 if buff_active(user, "好运") else 0


def gain_exp(user, amount):
    """统一加经验，双倍经验增益生效时翻倍；返回实际加了多少"""
    n = int(amount)
    if buff_active(user, "双倍经验"):
        n *= 2
    user["经验"] = int(user.get("经验", 0)) + n
    return n

# ============ 每日重置 ============
def _note_words(group_key, text):
    """把消息文本交给 ops 的词频收集器（供群日报词云用）。

    Args:
        group_key: 群标识。
        text: 消息纯文本。
    """
    try:
        from plugins.ops import note_words
        note_words(group_key, text)
    except Exception:  # noqa: BLE001 统计失败不能影响正常收发
        pass


def ensure_daily_reset(user):
    """跨天自动重置今日字段，返回是否重置了"""
    date_key = str(date.today())
    if user.get("今日任务日期") != date_key:
        user["今日任务日期"] = date_key
        user["今日任务"] = {"签到": False, "发言": 0, "游戏": False, "抽奖": False,
                        "钓鱼": False, "全完成": False}
        user["活跃已领"] = []
        user["今日发言"] = 0
        user["今日签到时间戳"] = 0
        user["今日抽奖次数"] = 0
        user["今日运势日期"] = ""
        user["今日扔瓶"] = 0
        user["今日捞瓶"] = 0
        user["今日点赞日期"] = ""
        user["今日语音次数"] = 0
        user["今日游戏次数"] = {}   # {"摇骰子": n, "21点": n, "猜拳": n}
        user["猜拳连胜"] = 0
        user["猜拳押注连胜"] = 0
        user.pop("_补签前连签", None)
        user.pop("_补签前上次签到日期", None)
        # 今日商店 不在这里清空：它的购买次数按日期归属（plugins/shop.py
        # 的 shop_bought_map），跨天自己失效。否则「当天第一次互动」才触发的
        # 重置会把当天已经买过的次数抹掉，看起来就像深夜突然刷新了。
        user["当前血量"] = 0
        user["今日死亡"] = False
        user["今日复活"] = False
        user["今日付费复活"] = False
        user["今日付费复活次数"] = 0
        user["今日额外出手"] = 0
        user["今日额外出手组"] = 0
        user["今日BOSS伤害"] = 0
        user.pop("_boss_pet_revived", None)   # 灵宠复活被动每日重置
        ensure_weekly_reset(user)
        return True
    if "今日复活" not in user:
        user["今日复活"] = False
    if "今日付费复活" not in user:
        user["今日付费复活"] = False
    if "今日付费复活次数" not in user:
        user["今日付费复活次数"] = 0
    if "今日额外出手" not in user:
        user["今日额外出手"] = 0
    if "今日额外出手组" not in user:
        user["今日额外出手组"] = 0
    if "今日BOSS伤害" not in user:
        user["今日BOSS伤害"] = 0
    if not isinstance(user.get("活跃已领"), list):
        user["活跃已领"] = []
    ensure_weekly_reset(user)
    return False


def _activity_reward_msg(user):
    """结算每日活跃档次奖励；返回提示文本或 None"""
    try:
        from plugins.activity import check_activity_rewards
        return check_activity_rewards(user)
    except Exception:
        return None


def try_complete_task(user, task_name, currency, amount):
    """尝试完成一个任务，返回提示消息或 None"""
    tasks = user["今日任务"]

    if task_name == "发言":
        # 发言任务特殊：累计到 5
        if tasks.get("发言", 0) >= 5:
            return None
        tasks["发言"] = tasks.get("发言", 0) + 1
        if tasks["发言"] < 5:
            return _activity_reward_msg(user)
    else:
        if tasks.get(task_name):
            return None
        tasks[task_name] = True

    # 同步新手任务（游戏；签到/钓鱼/收获在各自模块按实际次数计数）
    if task_name == "游戏":
        bump_newbie_task(user, "游戏")

    # 发奖励
    user[currency] += amount
    user["灵气"] = int(user.get("灵气", 0)) + 10
    msg = f" 完成任务[{task_name}]：+{amount} {currency} +10 灵气"

    # 检查全部完成
    all_done = (
        tasks.get("签到") and
        tasks.get("发言", 0) >= 5 and
        tasks.get("游戏") and
        tasks.get("抽奖") and
        tasks.get("钓鱼")
    )
    if all_done and not tasks.get("全完成"):
        tasks["全完成"] = True
        bonus = random.randint(30, 50)
        user["金币"] += bonus
        user["灵气"] = int(user.get("灵气", 0)) + 20
        msg += f"\n🎉 今日任务全部完成！额外 +{bonus} 金币 +20 灵气"
        # 10% 概率额外获得 1 灵宠令
        if random.random() < 0.10:
            user["灵宠令"] = int(user.get("灵宠令", 0)) + 1
            msg += "\n🎴 运气不错！额外获得 灵宠令 ×1"

    act = _activity_reward_msg(user)
    if act:
        msg += "\n" + act
    return msg


# ============ 新手任务 ============
NEWBIE_TASKS = [
    ("签到", 1, "签到 1 次"),
    ("强化", 1, "强化装备 1 次"),
    ("装备", 1, "穿戴装备 1 件"),
    ("游戏", 1, "玩 1 次游戏"),
    ("副本", 2, "通关副本 2 层"),
    ("PVP", 3, "参与 PVP 3 场"),
    ("世界BOSS", 1, "参与世界 BOSS 1 次"),
    ("抽灵宠", 1, "抽灵宠 1 次"),
    ("钓鱼", 3, "钓鱼 3 竿"),
    ("种植", 1, "播种或收获 1 次"),
]
NEWBIE_TASK_NAMES = dict((k, t) for k, _, t in NEWBIE_TASKS)
NEWBIE_TASK_TARGETS = dict((k, v) for k, v, _ in NEWBIE_TASKS)


def bump_newbie_task(user, task_name, n=1):
    """新手任务计数 + 自动完成全部奖励；返回提示消息或 None"""
    if task_name not in NEWBIE_TASK_TARGETS:
        return None
    nt = user.setdefault("新手任务", {})
    if not isinstance(nt, dict):
        nt = {}
        user["新手任务"] = nt
    target = NEWBIE_TASK_TARGETS[task_name]
    cur = int(nt.get(task_name, 0))
    if cur >= target:
        return None
    nt[task_name] = min(target, cur + n)
    msg = None
    if nt[task_name] >= target:
        msg = f" 完成新手任务[{NEWBIE_TASK_NAMES[task_name]}]"
    # 全部完成领奖
    if (not user.get("新手任务已领")
            and all(int(nt.get(k, 0)) >= v for k, v in NEWBIE_TASK_TARGETS.items())):
        user["新手任务已领"] = True
        user["宝箱"] = int(user.get("宝箱", 0)) + 1
        user["神话宝箱"] = int(user.get("神话宝箱", 0)) + 2
        user["灵宠令"] = int(user.get("灵宠令", 0)) + 10
        # 新手赠礼：30 天小月卡（与已有月卡时长叠加）
        _card_base = max(_t.time(), float(user.get("月卡到期", 0) or 0))
        user["月卡到期"] = _card_base + 30 * 86400
        add = ("\n🎉 新手任务全部完成！奖励：宝箱 ×1 + 神话宝箱 ×2"
               " + 灵宠令 ×10 + 小月卡 30 天")
        msg = (msg + add) if msg else add
    return msg
# ============ 群初始化 ============
async def init_group(websocket, group_id, self_id, set_identity=True):
    """刷新机器人自己的群权限缓存；set_identity 为 True 时顺便设置群名片/头衔（仅初始化用）"""
    group_key = str(group_id)
    if group_key not in group_config:
        group_config[group_key] = {}

    ok, data = await call_api(websocket, "get_group_member_info", {
        "group_id": int(group_id),
        "user_id": int(self_id)
    })

    if ok and data.get("data"):
        role = data["data"].get("role", "member")
    else:
        role = "member"

    group_config[group_key]["bot_role"] = role
    group_config[group_key]["bot_is_owner"] = (role == "owner")
    group_config[group_key]["bot_is_admin"] = (role in ["owner", "admin"])

    if not set_identity:
        return
    # 机器人自己：群昵称改为「小穆」；若机器人是群主，再挂「Robot」专属头衔
    try:
        await call_api(websocket, "set_group_card", {
            "group_id": int(group_id), "user_id": int(self_id),
            "card": "小穆"})
        if role == "owner":
            await call_api(websocket, "set_group_special_title", {
                "group_id": int(group_id), "user_id": int(self_id),
                "special_title": "Robot", "duration": -1})
    except Exception:
        pass


# ============ AI 聊天（小穆人设，后端在 AI/app.py） ============
AI_CHAT_URL = "http://127.0.0.1:8000/chat"
AI_CLEAR_URL = "http://127.0.0.1:8000/clear"
AI_CHAT_TIMEOUT = 60
AI_VOICE_RATE = 0.4                     # 被 @ 时 AI 回复走语音的概率
AI_FREE_VOICE_RATE = 0.5                # 免@聊天时走语音的概率（其余发文字）
AI_FACE_RATE = 0.5                      # AI 回复后追加一张 data/biao 表情图片的概率
AI_VOICE_CHARACTER = "zh-CN-XiaoxiaoNeural"  # 8 号晓晓（TTS 音色名）
AI_VOICE_MAX_CHARS = 50                 # 语音最多 50 字，超了改发文字

# ============ 私聊 AI ============
# 必须先私聊发对暗号才解锁；解锁前所有私聊消息静默丢弃，解锁后只走 AI，不执行任何指令
PRIVATE_PASSPHRASE = "初始化歪比巴卜"
PRIVATE_UNLOCK_FILE = os.path.join(DATA_DIR, "private_unlock.json")
_private_unlocked = set()
_private_unlock_raw = _load_json(PRIVATE_UNLOCK_FILE, [])
if isinstance(_private_unlock_raw, (list, tuple, set)):
    _private_unlocked = {str(x) for x in _private_unlock_raw}
_ai_private_pending = set()
PRIVATE_VOICE_RATE = 0.5                # 私聊 AI 走语音的概率
PRIVATE_FACE_RATE = 0.5                 # 私聊 AI 追加表情图片的概率
PRIVATE_AI_FAIL_HINT = "（我现在有点卡，等会儿再聊～）"

# ---- 云端车道（Kilo 免费池，OpenAI 兼容）：先云端、失败自动回落本地 ----
# 关掉：把群设置里的「AI云端」改成「关」，或把 AI_CLOUD_URL 改成空串
AI_CLOUD_URL = "https://api.kilo.ai/api/gateway/v1/chat/completions"
# 模型兜底池：按顺序试，任一个超时 / 报错 / 正文为空就换下一个，全部失败才回落本地。
# 换到哪个模型只写后台日志，机器人对外永远不提模型（只说 AI 系统 开/关）。
# 顺序不是死的：某个模型成功一次，下次自动排到最前面，常用的那条基本第一发就中。
AI_CLOUD_MODELS = (
    "kilo-auto/free",                          # 自动路由，手机实测 2.4s 出正文
    "reflection/beam-contributor",             # 手机实测 2.5s 出正文
    "nvidia/nemotron-3-ultra-550b-a55b:free",  # 1M，中文质量最好
    "nvidia/nemotron-3.5-super-v1:free",       # 1M，支持图片，偏慢
    "recursive/flint-v1.1:free",               # 推理模型，手机实测 37s，只留作最后兜底
)
AI_CLOUD_MODEL = AI_CLOUD_MODELS[0]     # 兼容旧写法，实际按上面的池子轮
# 别往池子里加这几个：openrouter/free（手机实测 33s 且正文为空）、
# stealth/glyph-cluster、nvidia/nemotron-3.5-lightning:free、meta/muse-ember-1.1:free
# —— 都是只出思考段，等于白占一次超时。
AI_CLOUD_KEY = ""                       # 留空 = 匿名调用（实测可用）；有真密钥再填
AI_CLOUD_TRY_TIMEOUT = 9                # 单个模型最多等多久
AI_CLOUD_BUDGET = 26                    # 云端总预算，超了直接回落本地（别让群里干等）
AI_CLOUD_TIMEOUT = AI_CLOUD_BUDGET      # 旧名兼容
AI_CLOUD_MAX_TOKENS = 800
AI_CLOUD_ROUNDS = 4                     # 云端自带的短期上下文轮数（user+assistant 记一轮）
AI_CLOUD_PERSONA_MAX = 4000             # 人设+记忆最多塞多少字
AI_CLOUD_PROMPT_MAX = 6000              # 历史总字数预算，超了从最旧的丢
AI_CLOUD_INPUT_MAX = 2000               # 单条用户消息最多截多少字
AI_CLOUD_GROUPS_MAX = 200               # 最多记多少个群的云端上下文（防内存涨）

AI_LOCAL_TIMEOUT_AFTER_CLOUD = 45       # 云端已经等过了，本地再等 45 秒就够
AI_FAIL_HINT = "（我这会儿有点卡，等会儿再问我一次～）"
AI_FAIL_COOLDOWN = 180                  # 两条车道都失败时，同一个群多久内只提示一次

# 疑似手机号 / 身份证 / 银行卡的消息只走本地，不外发
AI_SENSITIVE_ROUTE_LOCAL = True

# 云端车道的输出约束（人设之外再加一层，避免带 Markdown 或前缀）
AI_CLOUD_STYLE_HINT = ("输出要求：只写你要说的话，不要加「小穆：」这类前缀，"
                       "不要用 Markdown，不要输出思考过程。")


def _ai_voice_text(text):
    """把 AI 回复洗成适合念的短句：去表情/符号/换行，超长返回空（改发文字）"""
    clean = re.sub(r"[^\u4e00-\u9fff\u3000-\u303f0-9a-zA-Z，。！？、,.!?]", "", text)
    clean = re.sub(r"\s+", "", clean).strip()
    if not clean or len(clean) > AI_VOICE_MAX_CHARS:
        return ""
    return clean


_ai_cloud_hist = {}                     # group_key -> [{"role":..,"content":..}]
_ai_cloud_persona_cache = {"group": {"ts": 0.0, "text": ""},
                           "private": {"ts": 0.0, "text": ""}}
_ai_fail_at = {}                        # group_key -> 两条车道都失败/最近一次无回复的时间
_ai_hint_at = {}                        # group_key -> 上次发失败提示的时间

# 免@聊天（群配置 AI免@ = 开 才生效，默认关）：没触发任何指令的普通消息才可能被 AI 接
AI_FREE_CHAT_RATE = 0.70                # 每条消息被 AI 接的概率
AI_FREE_CHAT_COOLDOWN = 8               # 同一个群多少秒内最多免@回一次（生成成功后计时）
AI_QUEUE_WAIT = 20                      # AI 排队超过这么久还没轮到生成，就丢弃这条回复
AI_FREE_CHAT_MIN_LEN = 2                # 太短的消息（“嗯”“1”）不接
_ai_free_at = {}                        # group_key -> 上次免@回复成功的时间
_ai_free_pending = set()                # 正在生成免@回复的群，避免并发堆叠
_ai_lane = {"cloud_ok": 0, "cloud_fail": 0, "local_ok": 0, "local_fail": 0}
_AI_ROLE_HINT = {"owner": "（对方是群主）", "admin": "（对方是群管理员）"}
# 疑似手机号 / 身份证 / 银行卡：命中就只走本地，不外发
_AI_SENSITIVE_RE = re.compile(
    r"(?<!\d)(?:1[3-9]\d{9}"
    r"|[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx]"
    r"|\d{16,19})(?!\d)")


def _ai_cloud_persona(private=False):
    """云端车道的 system 提示：群聊读 persona/memory，私聊读 private_persona/private_memory"""
    now = _t.time()
    cache = _ai_cloud_persona_cache["private" if private else "group"]
    if now - cache["ts"] < 60 and cache["text"]:
        return cache["text"]
    parts = []
    # 打包后优先读 exe 旁边的 AI/（用户可改），没有再用内置的一份
    base = os.path.join(BASE_DIR, "AI")
    if not os.path.isdir(base):
        base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "AI")
    names = (("private_persona.txt", "private_memory.txt") if private
             else ("persona.txt", "memory.txt"))
    for name in names:
        try:
            with open(os.path.join(base, name), "r", encoding="utf-8", errors="ignore") as f:
                txt = f.read().strip()
            if txt:
                parts.append(txt)
        except Exception:
            pass
    default = ("你叫小穆，是和他私下聊天的朋友，也是会陪着他、惦记他的那个人。"
               if private else "你叫小穆，是在 QQ 群里聊天的朋友。")
    text = "\n\n".join(parts)[:AI_CLOUD_PERSONA_MAX] or default
    cache.update(ts=now, text=text)
    return text


def _ai_cloud_should_skip(text):
    """疑似隐私信息（手机号/身份证/银行卡）时返回 True，调用方改走本地"""
    return bool(AI_SENSITIVE_ROUTE_LOCAL and _AI_SENSITIVE_RE.search(text or ""))


def _ai_free_chat_ok(group_key, clean_text, raw, cfg):
    """免@聊天判定：只有「没触发任何指令的普通消息」才可能被 AI 接走

    - 群配置 AI免@ = 关（默认）时永远 False
    - @了别人 / 太短 / 纯符号的消息不接
    - 同一个群 AI_FREE_CHAT_COOLDOWN 秒内最多接一次（生成成功后开始计时），
      且每条按 AI_FREE_CHAT_RATE 概率
    """
    if (cfg or {}).get("AI免@", "关") != "开":
        return False
    text = (clean_text or "").strip()
    if len(text) < AI_FREE_CHAT_MIN_LEN:
        return False
    if "[CQ:at" in (raw or ""):
        return False  # 在跟别人说话，不当成对机器人说
    if not re.search(r"[一-龥A-Za-z]", text):
        return False
    # 只发了指令名（没带参数）的消息不交给 AI，避免被当成闲聊
    if text in zc_commands:
        return False
    gk = str(group_key)
    if gk in _ai_free_pending:
        return False
    if _t.time() - _ai_free_at.get(gk, 0) < AI_FREE_CHAT_COOLDOWN:
        return False
    if random.random() >= AI_FREE_CHAT_RATE:
        return False
    _ai_free_pending.add(gk)
    return True


def _ai_cloud_hist_of(gk):
    """取某群的云端上下文，并把总字数压到 AI_CLOUD_PROMPT_MAX 以内（从最旧丢）"""
    hist = _ai_cloud_hist.get(gk) or []
    if len(_ai_cloud_hist) > AI_CLOUD_GROUPS_MAX:      # 群太多就丢最久没说话的
        for k in list(_ai_cloud_hist)[:len(_ai_cloud_hist) - AI_CLOUD_GROUPS_MAX]:
            _ai_cloud_hist.pop(k, None)
    budget, tail = AI_CLOUD_PROMPT_MAX, []
    for item in reversed(hist):
        length = len(item.get("content") or "")
        if budget - length < 0:
            break
        budget -= length
        tail.append(item)
    tail.reverse()
    return tail


_AI_MODEL_PARTS = ("qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf",
                   "qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf")


def _local_ai_ready():
    """本地 AI 是否能用：AI.exe / app.py 在，且两段模型文件都下载好"""
    ai_dir = os.path.join(BASE_DIR, "AI")
    if not (os.path.exists(os.path.join(ai_dir, "AI.exe"))
            or os.path.exists(os.path.join(ai_dir, "app.py"))):
        return False
    for name in _AI_MODEL_PARTS:
        path = os.path.join(ai_dir, name)
        try:
            if not os.path.isfile(path) or os.path.getsize(path) <= 0:
                return False
        except OSError:
            return False
    return True


_ai_model_pref = {"model": ""}           # 上次成功的模型，下次优先用它


def _ai_cloud_headers():
    headers = {"Content-Type": "application/json"}
    if AI_CLOUD_KEY:
        headers["Authorization"] = f"Bearer {AI_CLOUD_KEY}"
    return headers


async def _ai_cloud_call(sess, model, msgs):
    """单模型请求：返回 (正文, 失败原因)；不抛异常，交给调用方决定换哪个"""
    async with sess.post(AI_CLOUD_URL, headers=_ai_cloud_headers(), json={
        "model": model,
        "messages": msgs,
        "temperature": 0.8,
        "max_tokens": AI_CLOUD_MAX_TOKENS,
        "stream": False,
    }) as resp:
        if resp.status != 200:
            try:
                body = (await resp.text())[:100].replace("\n", " ")
            except Exception:
                body = ""
            return None, f"HTTP {resp.status} {body}".strip()
        try:
            data = await resp.json(content_type=None)
        except Exception:
            return None, "返回不是 JSON"
    if not isinstance(data, dict):
        return None, "返回格式异常"
    if data.get("error"):
        return None, str(data["error"])[:100]
    msg = ((data.get("choices") or [{}])[0] or {}).get("message") or {}
    reply = (msg.get("content") or "").strip()
    if not reply:
        # 推理模型会把正文全塞进 reasoning_content，正文空 = 这条没用，换下一个
        return None, "正文为空（可能只有思考段）"
    return reply, ""


async def ai_chat_cloud(group_key, nickname, text, role="", private=False):
    """Kilo 免费池多模型兜底（OpenAI 兼容）；全部失败返回 None，由调用方回落本地"""
    gk = str(group_key)
    msgs = [{"role": "system",
             "content": _ai_cloud_persona(private) + "\n\n" + AI_CLOUD_STYLE_HINT}]
    msgs.extend(_ai_cloud_hist_of(gk))
    hint = ""
    if nickname:
        if private:
            hint = f"（私聊对象 {nickname} 对你说）"
        else:
            hint = f"（群里 {nickname} 对你说{_AI_ROLE_HINT.get(role, '')}）"
    msgs.append({"role": "user", "content": (hint + text)[:AI_CLOUD_INPUT_MAX]})

    models = list(AI_CLOUD_MODELS)
    good = _ai_model_pref.get("model")
    if good in models:                       # 上次成功过的排最前，省掉一次兜底
        models.remove(good)
        models.insert(0, good)
    deadline = _t.time() + AI_CLOUD_BUDGET
    tried, last_err = 0, ""
    try:
        timeout = aiohttp.ClientTimeout(total=AI_CLOUD_BUDGET + 2)
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            for model in models:
                remain = deadline - _t.time()
                if remain <= 1.0:
                    last_err = last_err or "总预算用尽"
                    break
                tried += 1
                wait = min(AI_CLOUD_TRY_TIMEOUT, remain)
                t0 = _t.time()
                try:
                    reply, err = await asyncio.wait_for(
                        _ai_cloud_call(sess, model, msgs), timeout=wait)
                except asyncio.TimeoutError:
                    reply, err = None, f"超时 {wait:.0f}s"
                except Exception as e:  # noqa: BLE001
                    reply, err = None, f"{type(e).__name__}: {e}"
                if reply:
                    _ai_model_pref["model"] = model
                    logger.info(f"[AI] 云端 {model} 命中"
                                f"（第 {tried} 个，{_t.time() - t0:.1f}s）")
                    hist = _ai_cloud_hist.setdefault(gk, [])
                    hist.append({"role": "user", "content": text[:AI_CLOUD_INPUT_MAX]})
                    hist.append({"role": "assistant", "content": reply[:AI_CLOUD_INPUT_MAX]})
                    del hist[:max(0, len(hist) - AI_CLOUD_ROUNDS * 2)]
                    return reply
                logger.info(f"[AI] 云端 {model} 未出正文"
                            f"（{_t.time() - t0:.1f}s：{err}），换下一个")
                last_err = err
    except Exception as e:  # noqa: BLE001
        logger.info(f"[AI] 云端请求异常（{type(e).__name__}），回落本地")
        return None
    if tried:
        logger.info(f"[AI] 云端 {tried} 个模型都失败（{last_err}），回落本地")
    return None


async def _ai_local_chat(group_key, nickname, text, role, timeout_s, private=False):
    """本地 llama.cpp 服务（AI/app.py 或 AI.exe）：失败返回 None，不抛异常"""
    local_text = text
    if private:
        # AI.exe 可能还是旧版，不认识 private 字段；用一句正向人格提示带入私聊语气
        local_text = (
            "（现在是小穆和你在私下聊天，像亲近的朋友一样，温柔、自然、简短地回应。）\n"
            + text
        )
    try:
        timeout = aiohttp.ClientTimeout(total=timeout_s)
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.post(AI_CHAT_URL, json={
                "group_id": str(group_key),
                "nickname": nickname or "",
                "role": role,
                "message": local_text,
                "private": private,
            }) as resp:
                if resp.status != 200:
                    return None
                data = await resp.json()
                reply = (data.get("reply") or "").strip()
                return reply or None
    except Exception as e:
        # AI 文件夹被删掉时属于正常降级，不刷警告
        if ai_installed():
            logger.warning(f"[AI] 聊天请求失败：{type(e).__name__}: {e}")
        return None


async def ai_chat(group_key, nickname, text, role="", cloud=None, private=False):
    """@机器人但没匹配到指令时调用；先云端，失败回落本地；都失败返回 None

    cloud 为 None 时看群设置「AI云端」；私聊传 True，固定先走云端再回落本地。
    本地 AI（AI 文件夹 / 模型）不存在时直接只走云端，不再等本地超时。
    """
    gk = str(group_key)
    cfg = group_config.get(gk, {})
    local_ready = _local_ai_ready()
    if cloud is None:
        use_cloud = (cfg.get("AI云端", "关") == "开") or not local_ready
    else:
        use_cloud = bool(cloud)
    cloud_tried = False
    cloud_t0 = 0.0
    if AI_CLOUD_URL and use_cloud:
        if _ai_cloud_should_skip(text):
            logger.info("[AI] 消息疑似含隐私信息，跳过云端只走本地")
        else:
            cloud_tried = True
            cloud_t0 = _t.time()
            reply = await ai_chat_cloud(gk, nickname, text, role, private)
            if reply:
                _ai_lane["cloud_ok"] += 1
                logger.info(f"[AI] 云端回复 {_t.time() - cloud_t0:.1f}s")
                return reply
            _ai_lane["cloud_fail"] += 1
            logger.info(f"[AI] 云端未出结果（{_t.time() - cloud_t0:.1f}s），回落本地")
    if not local_ready:
        # 本地 AI 没装或模型没下载：不发起本地请求，直接结束
        _ai_fail_at[gk] = _t.time()
        return None
    local_timeout = AI_LOCAL_TIMEOUT_AFTER_CLOUD if cloud_tried else AI_CHAT_TIMEOUT
    local_t0 = _t.time()
    reply = await _ai_local_chat(gk, nickname, text, role, local_timeout, private)
    if reply:
        _ai_lane["local_ok"] += 1
        logger.info(f"[AI] 本地回复 {_t.time() - local_t0:.1f}s")
        return reply
    _ai_lane["local_fail"] += 1
    _ai_fail_at[gk] = _t.time()
    return None


# ---- AI 回复小表情（零素材：直接用 qq_emoji 里的 QQ 原生小表情符号） ----
# 不依赖 data/biao 目录，也不要图片；想在后面升级成表情包，只需改 _ai_emoji_decorate
AI_EMOJI_ON = True
AI_EMOJI_COOLDOWN = 8           # 同一群多少秒内最多带一次
AI_EMOJI_RECENT_MAX = 6         # 每群记住最近用过的几个，尽量不重复
AI_EMOJI_MIN_REPLY = 2          # 回复太短不加（太短时容易变成纯表情）
AI_EMOJI_MAX_REPLY = 300        # 太长也不加，视觉上会糊

AI_EMOJI_POOL = {
    "开心": ("惊喜小飞猪", "可爱小飞猪", "猫猫拳", "举手"),
    "无语": ("咸鱼", "咸鱼跳", "绿鸭子斜眼看"),
    "生气": ("愤怒脸", "恶魔", "猫爪勾引"),
    "害羞": ("爱心", "手拿玫瑰", "粉色爱"),
    "惊讶": ("变色钻石", "弹跳", "猫爪合十"),
    "委屈": ("哭", "柴犬吐白沫", "小黑"),
    "得意": ("推眼镜", "四叶草", "顶"),
    "疑惑": ("疑问", "不约", "坏坏熊"),
}

AI_EMOJI_WORDS = {
    "开心": ("哈哈", "嘿", "笑", "好耶", "开心", "棒", "赞", "喜欢", "太好", "真香", "妙", "嘻嘻"),
    "无语": ("无语", "服了", "离谱", "就这", "算了", "emmm", "……", "难绷"),
    "生气": ("生气", "气死", "烦", "哼", "可恶", "恼", "滚", "欠揍"),
    "害羞": ("害羞", "脸红", "不好意思", "羞", "别夸"),
    "惊讶": ("哇", "天哪", "居然", "竟然", "啊这", "真的假的", "好家伙"),
    "委屈": ("委屈", "呜呜", "哭", "难过", "伤心", "可怜", "心酸"),
    "得意": ("当然", "必须", "稳了", "小意思", "那还", "轻轻松松", "拿捏"),
    "疑惑": ("？", "?", "不懂", "啥", "什么", "咋", "为什么"),
}

_ai_emoji_at = {}       # group_key -> 上次带表情的时间
_ai_emoji_recent = {}   # group_key -> [最近用过的表情名]


def _ai_emotion_of(text):
    """按关键词猜情绪：命中数最多者胜；同分时按 AI_EMOJI_WORDS 的字典顺序"""
    best, best_hits = "", 0
    for emo, words in AI_EMOJI_WORDS.items():
        hits = sum(1 for w in words if w in text)
        if hits > best_hits:
            best, best_hits = emo, hits
    return best


def _ai_emoji_decorate(group_key, answer, cfg=None, force=False):
    """给回复尾部拼一个匹配情绪的 QQ 小表情；不满足条件时原样返回

    force=True 时跳过冷却、猜不出情绪就按「开心」挑一个（免@聊天保证「文字+表情」这一半）
    """
    cfg = cfg if cfg is not None else group_config.get(str(group_key), {})
    if not AI_EMOJI_ON or cfg.get("发送表情", "开") != "开":
        return answer
    if not answer or "<$" in answer:
        return answer
    if not (AI_EMOJI_MIN_REPLY <= len(answer) <= AI_EMOJI_MAX_REPLY):
        return answer
    gk = str(group_key)
    now = _t.time()
    if not force and now - _ai_emoji_at.get(gk, 0) < AI_EMOJI_COOLDOWN:
        return answer
    emotion = _ai_emotion_of(answer) or ("开心" if force else "")
    if not emotion:
        return answer
    recent = _ai_emoji_recent.get(gk, [])
    names = [n for n in AI_EMOJI_POOL[emotion] if qq_e(n)]
    fresh = [n for n in names if n not in recent]
    name = random.choice(fresh or names)
    symbol = qq_e(name)
    if not symbol:
        return answer
    _ai_emoji_at[gk] = now
    _ai_emoji_recent[gk] = (recent + [name])[-AI_EMOJI_RECENT_MAX:]
    return answer + symbol


_ai_reply_sem = asyncio.Semaphore(1)   # AI 生成串行（llama.cpp 不支持并发推理，并发会崩溃）


async def _ai_reply(group_key, user_key, nickname, text, role, websocket, group_id,
                    free_chat=False):
    """后台生成并发送 AI 回复：不占用 global_lock，指令可正常并发执行

    free_chat=True 表示这句是免@聊天接的：语音概率用 AI_FREE_VOICE_RATE。
    回复后按 AI_FACE_RATE 概率追加一张 data/biao 表情图片，不再拼 <$...> 小表情。
    """
    gk = str(group_key)
    try:
        try:
            await asyncio.wait_for(
                _ai_reply_sem.acquire(), timeout=AI_QUEUE_WAIT
            )
        except asyncio.TimeoutError:
            logger.info(f"[AI] 排队超过 {AI_QUEUE_WAIT} 秒，丢弃这条回复")
            return
        try:
            answer = await ai_chat(group_key, nickname, text, role)
        finally:
            _ai_reply_sem.release()
        if not answer:
            # 两条车道都没出话：同一个群 AI_FAIL_COOLDOWN 秒内最多提示一次
            now = _t.time()
            if now - _ai_hint_at.get(gk, 0) > AI_FAIL_COOLDOWN:
                _ai_hint_at[gk] = now
                try:
                    await send_with_delay(websocket, {
                        "action": "send_group_msg",
                        "params": {"group_id": group_id, "message": [
                            {"type": "at", "data": {"qq": user_key}},
                            {"type": "text", "data": {"text": "\n" + AI_FAIL_HINT}},
                        ]}
                    })
                except Exception:
                    pass
            return
        if free_chat:
            _ai_free_at[gk] = _t.time()   # 只有真正生成出回复才进入冷却
        # 被 @ 时 40%、免@聊天时 50% 走语音（AI系统里可关）；语音失败或太长就退回文字
        cfg = group_config.get(gk, {})
        voice_rate = AI_FREE_VOICE_RATE if free_chat else AI_VOICE_RATE
        replied = False
        if cfg.get("AI语音", "开") == "开" and random.random() < voice_rate:
            voice_text = _ai_voice_text(answer)
            if voice_text:
                ok, res = await call_api(websocket, "send_group_ai_record", {
                    "group_id": int(group_id),
                    "text": voice_text,
                    "character": AI_VOICE_CHARACTER,
                }, timeout=60)
                if ok:
                    logger.info("AI 语音回复完毕")
                    replied = True
                else:
                    logger.warning(f"[AI] 语音发送失败，改发文字：{res}")
        if not replied:
            await send_with_delay(websocket, {
                "action": "send_group_msg",
                "params": {"group_id": group_id, "message": [
                    {"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n" + answer}},
                ]}
            })
            logger.info("AI 聊天回复完毕")
        # 回复后按概率追加一张本地表情图片（data/biao）
        if cfg.get("发送表情", "开") == "开" and random.random() < AI_FACE_RATE:
            try:
                from plugins.sticker import random_face_path
                face_path = await asyncio.to_thread(random_face_path, "")
            except Exception:
                face_path = None
            if face_path:
                await send_with_delay(websocket, {
                    "action": "send_group_msg",
                    "params": {"group_id": group_id,
                               "message": [{"type": "image",
                                            "data": {"file": face_path}}]}
                })
                logger.info("[AI] 追加表情图片")
    except Exception as e:
        logger.warning(f"[AI] 后台回复失败：{type(e).__name__}: {e}")
    finally:
        if free_chat:
            _ai_free_pending.discard(gk)


# ============ 私聊 AI ============
def _save_private_unlock():
    try:
        _save_json(sorted(_private_unlocked), PRIVATE_UNLOCK_FILE)
    except Exception as e:
        logger.warning(f"[私聊] 保存暗号授权失败：{type(e).__name__}: {e}")


async def _send_private_text(websocket, user_key, text):
    if not (text or "").strip():
        return False
    ok, _ = await call_api(websocket, "send_private_msg", {
        "user_id": int(user_key),
        "message": [{"type": "text", "data": {"text": text}}],
    }, timeout=30)
    return ok


async def _private_tts(text):
    """edge-tts 直接合成 mp3（QQ 私聊语音接受 mp3），返回临时文件路径"""
    import edge_tts

    path = os.path.join(
        tempfile.gettempdir(),
        f"000123_tts_{int(_t.time() * 1000)}_{random.randrange(100000)}.mp3",
    )
    await edge_tts.Communicate(text, AI_VOICE_CHARACTER).save(path)
    if not os.path.exists(path) or os.path.getsize(path) <= 0:
        raise RuntimeError("edge-tts 没有返回音频")
    return path


async def _ai_private_reply(websocket, user_key, nickname, text):
    """私聊只走 AI：先云端，失败回落本地；语音/表情图片都按概率开启"""
    priv_key = f"private:{user_key}"
    if priv_key in _ai_private_pending:
        return
    _ai_private_pending.add(priv_key)
    try:
        try:
            await asyncio.wait_for(_ai_reply_sem.acquire(), timeout=AI_QUEUE_WAIT)
        except asyncio.TimeoutError:
            logger.info(f"[私聊] AI 排队超过 {AI_QUEUE_WAIT} 秒，丢弃这条回复")
            return
        try:
            answer = await ai_chat(priv_key, nickname, text, "",
                                   cloud=True, private=True)
        finally:
            _ai_reply_sem.release()
        if not answer:
            now = _t.time()
            if now - _ai_hint_at.get(priv_key, 0) > AI_FAIL_COOLDOWN:
                _ai_hint_at[priv_key] = now
                await _send_private_text(websocket, user_key, PRIVATE_AI_FAIL_HINT)
            return

        replied = False
        if random.random() < PRIVATE_VOICE_RATE:
            voice_text = _ai_voice_text(answer)
            if voice_text:
                audio_path = ""
                try:
                    audio_path = await _private_tts(voice_text)
                    ok, _ = await call_api(websocket, "send_private_msg", {
                        "user_id": int(user_key),
                        "message": [{"type": "record", "data": {"file": audio_path}}],
                    }, timeout=60)
                    replied = bool(ok)
                except Exception as e:
                    logger.warning(f"[私聊] 语音发送失败，改发文字：{type(e).__name__}: {e}")
                finally:
                    if audio_path:
                        try:
                            os.remove(audio_path)
                        except OSError:
                            pass
        if not replied:
            await _send_private_text(websocket, user_key, answer)
        if random.random() < PRIVATE_FACE_RATE:
            try:
                from plugins.sticker import random_face_path
                face_path = await asyncio.to_thread(random_face_path, "")
            except Exception:
                face_path = None
            if face_path:
                await call_api(websocket, "send_private_msg", {
                    "user_id": int(user_key),
                    "message": [{"type": "image", "data": {"file": face_path}}],
                }, timeout=30)
        logger.info("[私聊] AI 回复完毕")
    except Exception as e:
        logger.warning(f"[私聊] AI 回复失败：{type(e).__name__}: {e}")
    finally:
        _ai_private_pending.discard(priv_key)


async def process_private_message(data, websocket):
    """私聊入口：先验暗号；解锁后只触发 AI，不执行任何指令"""
    user_key = str(data.get("user_id") or "")
    if not user_key:
        return
    sender = data.get("sender") or {}
    nickname = str(sender.get("nickname") or "私聊用户")
    raw = str(data.get("raw_message") or "")
    clean_text = re.sub(r"\[CQ:.*?\]", "", raw).strip()

    if clean_text == PRIVATE_PASSPHRASE:
        if user_key in _private_unlocked:
            await _send_private_text(websocket, user_key, "✅ 暗号已经验证过了，直接说话就行。")
        else:
            _private_unlocked.add(user_key)
            _save_private_unlock()
            await _send_private_text(
                websocket, user_key,
                "✅ 暗号正确，私聊 AI 已开启。\n直接说话就行，我不会执行任何指令。",
            )
            logger.info(f"[私聊] {nickname}({user_key}) 暗号验证通过")
        return

    if user_key not in _private_unlocked:
        return  # 没说过暗号：全部静默屏蔽

    if not clean_text:
        return
    logger.info(f"[私聊] {nickname}({user_key}) 说：{clean_text[:80]}")
    asyncio.create_task(_ai_private_reply(websocket, user_key, nickname, clean_text))


async def ai_clear_history():
    """清空 AI 聊天历史（【刷新】时调用）；返回是否成功"""
    _ai_cloud_hist.clear()
    try:
        timeout = aiohttp.ClientTimeout(total=5)
        async with aiohttp.ClientSession(timeout=timeout) as sess:
            async with sess.post(AI_CLEAR_URL) as resp:
                return resp.status == 200
    except Exception as e:
        logger.warning(f"[AI] 清空历史失败：{type(e).__name__}: {e}")
        return False


# ============ 命令注册 ============
def zc_command(*names):
    def decorator(func):
        for name in names:
            zc_commands[name] = func
        return func
    return decorator


def zz_command(pattern):
    def decorator(func):
        zz_commands.append({"pattern": pattern, "func": func})
        return func
    return decorator


# 插件返回这个值 = 指令已经处理，但故意不回复（潜规则指令用）
SILENCE = object()


# ============ 指令简写 / 容错匹配 ============
COMMAND_ALIASES = {
    "qd": "签到", "qiandao": "签到", "sign": "签到", "dl": "签到",
    "cd": "菜单", "menu": "菜单",
    "sy": "使用说明", "sm": "使用说明", "help": "使用说明",
    "bj": "背包", "bb": "背包", "bag": "背包",
    "yh": "银行", "yq": "银行", "bank": "银行",
    "ph": "排行榜单", "paihang": "排行榜单", "rank": "排行榜单",
    "xx": "个人信息", "my": "个人信息", "me": "个人信息",
    "cj": "抽奖", "choujiang": "抽奖",
    "wp": "武器", "weapon": "武器", "武器战力": "武器",
    "sc": "商店", "shop": "商店", "store": "商店",
    "boss": "世界boss", "bs": "世界boss",
    "pvp": "pvp擂台", "pk": "pvp擂台",
    "rw": "每日任务", "task": "每日任务",
    "qg": "群管", "qz": "群管",
    "yy": "语音", "voice": "语音",
    "cjxt": "查看成就", "chengjiu": "查看成就", "ach": "查看成就",
    "lq": "领取成就奖励", "lqcj": "领取成就奖励",
    "zw": "周任务", "weekly": "周任务", "week": "周任务",
    "qh": "强化装备", "qianghua": "强化装备", "sp": "升品装备", "shengpin": "升品装备",
    "ai": "AI系统",
}

# 面向玩家的回复统一 @ 发送者；列表里已带 @ 就不重复加
def _ensure_at(reply, user_key):
    user_key = str(user_key)
    if isinstance(reply, str):
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n" + reply}}]
    if isinstance(reply, list):
        for seg in reply:
            if isinstance(seg, dict) and seg.get("type") == "at":
                # 已经带 @：确保紧跟的第一个 text 以 \n 开头（插件作者可能漏了）
                for seg2 in reply:
                    if isinstance(seg2, dict) and seg2.get("type") == "text":
                        t = seg2["data"].get("text", "")
                        if isinstance(t, str) and t and not t.startswith("\n"):
                            seg2["data"]["text"] = "\n" + t
                        break
                return reply
        # 没有 @：在最前面加 at，并确保第一个 text 以 \n 开头
        for seg in reply:
            if isinstance(seg, dict) and seg.get("type") == "text":
                t = seg["data"].get("text", "")
                if isinstance(t, str) and t and not t.startswith("\n"):
                    seg["data"]["text"] = "\n" + t
                break
        return [{"type": "at", "data": {"qq": user_key}}] + reply
    return reply

_TRIM_CHARS = "吧啊呀哦啦呢么嘛呗哈~～!！。.，,"


def _resolve_command(text):
    """把简写/别名/多字写法归一成已注册的指令名；认不出就原样返回"""
    if text in zc_commands:
        return text

    key = text.strip().strip(_TRIM_CHARS).strip()
    if not key:
        return text
    if key in zc_commands:
        return key

    lower = key.lower()
    if lower in COMMAND_ALIASES:
        return COMMAND_ALIASES[lower]

    # 去掉"查看/打开/进入/我的/我要"这类前缀
    for prefix in ("查看", "打开", "进入", "我的", "我要", "来一个", "整一个"):
        if key.startswith(prefix) and key[len(prefix):] in zc_commands:
            return key[len(prefix):]

    # 去掉"系统/功能/面板/模块"这类后缀
    for suffix in ("系统", "功能", "面板", "模块"):
        if key.endswith(suffix) and key[:-len(suffix)] in zc_commands:
            return key[:-len(suffix)]

    # 唯一字首匹配（至少 2 个字），例如"签到系"→"签到系统"
    if len(key) >= 2:
        cands = {name for name in zc_commands if name.startswith(key)}
        if len(cands) == 1:
            return cands.pop()

    return text


# ============ 消息上下文 ============
class MessageContext:
    def __init__(self, data, websocket):
        self.group_id = data["group_id"]
        self.user_id = data["user_id"]
        self.self_id = data.get("self_id")
        sender = data.get("sender", {})
        self.nickname = sender.get("card") or sender.get("nickname") or "未知"
        self.raw_message = data["raw_message"]
        self.role = sender.get("role", "member")
        self.message = data["message"]
        self.ws = websocket
        self.match = None
        self.message_id = data.get("message_id")


def get_at_qq(ctx):
    """返回第一个真实 @ 目标的字符串 QQ 号；@全体成员 这类非数字目标直接跳过"""
    for seg in ctx.message:
        if seg.get("type") == "at":
            qq = str(seg.get("data", {}).get("qq", ""))
            if qq.isdigit():
                return qq
    return None


# ============ 权限辅助 ============
def is_master(cfg, user_key):
    return str(user_key) == str(cfg.get("主人"))


def is_minimaster(cfg, user_key):
    """小主人：主人指定，名额一个；除删除数据外权限与主人相同"""
    mm = cfg.get("小主人")
    return bool(mm) and str(user_key) == str(mm)


def is_super(cfg, user_key):
    """主人或小主人"""
    return is_master(cfg, user_key) or is_minimaster(cfg, user_key)


def ai_identity(cfg, ctx):
    """AI 聊天用的说话人身份：主人 > 小主人 > 群主 > 管理员 > 群员"""
    uk = str(ctx.user_id)
    if is_master(cfg, uk):
        return "主人"
    if is_minimaster(cfg, uk):
        return "小主人"
    if ctx.role == "owner":
        return "群主"
    if ctx.role == "admin":
        return "管理员"
    return "群员"


def is_qq_admin(ctx):
    return ctx.role in ("owner", "admin")


def is_whitelist(cfg, user_key):
    return str(user_key) in {str(x) for x in (cfg.get("白名单") or [])}


def group_online(group_key):
    """该群是否处在线（未关机）状态。后台循环在发群消息前先检查这个。"""
    cfg = group_config.get(str(group_key))
    return bool(cfg) and cfg.get("关机") != "开"


def user_key_str(ctx):
    return str(ctx.user_id)


# ============ 权限等级（以下犯上拦截） ============
_role_cache = {}
ROLE_CACHE_TTL = 300
ROLE_FAIL_TTL = 1800          # 接口没权限时缓存 30 分钟，别每条指令都撞一次
_role_api_off_until = 0.0     # 命中「应用无接口访问权限」后，本进程内直接静默跳过


async def get_member_role(websocket, group_key, user_id):
    """查群成员身份，5 分钟缓存，避免每条指令都打一次接口

    轻量版官方机器人没有「获取群成员信息」权限，接口会一直返回
    11253「应用无接口访问权限」。这种一眼判死的错误直接按普通成员处理，
    并把缓存拉长到 30 分钟、整个进程暂时不再调用，避免刷一屏 400 日志。
    """
    global _role_api_off_until
    key = (str(group_key), str(user_id))
    now = _t.time()
    cached = _role_cache.get(key)
    if cached:
        role, ts, ttl = cached
        if now - ts < ttl:
            return role
    if now < _role_api_off_until:
        return "member"
    try:
        # 官方通道给的是 openid 字符串，int() 会直接抛错；这种身份也判不了权
        gid, uid = int(group_key), int(user_id)
    except (TypeError, ValueError):
        _role_cache[key] = ("member", now, ROLE_FAIL_TTL)
        return "member"
    ok, res = await call_api(websocket, "get_group_member_info", {
        "group_id": gid,
        "user_id": uid,
        "no_cache": True,
    })
    role, ttl = "member", ROLE_FAIL_TTL
    if ok and isinstance(res.get("data"), dict):
        role = res["data"].get("role", "member")
        ttl = ROLE_CACHE_TTL
    elif "11253" in str(res) or "40012010" in str(res):
        # 权限问题不会在运行期自愈，先整体停 30 分钟
        _role_api_off_until = now + ROLE_FAIL_TTL
    _role_cache[key] = (role, now, ttl)
    return role


def user_rank(cfg, user_key, role=None):
    """权限从高到低：群主 5 > 机器人主人 4 > 小主人 3 > 管理员 2 > 白名单 1 > 普通 0"""
    if role == "owner":
        return 5
    if str(user_key) == str(cfg.get("主人")):
        return 4
    if is_minimaster(cfg, user_key):
        return 3
    if role == "admin":
        return 2
    if is_whitelist(cfg, user_key):
        return 1
    return 0


async def check_target_permission(ctx, cfg, target):
    """以下犯上检查：只能对权限比自己低的人动手。None 表示放行，否则返回提示语"""
    if not target:
        return "请艾特目标用户"
    target = str(target)
    if target == str(ctx.self_id):
        return "无法对机器人自己操作"
    if target == str(ctx.user_id):
        return None
    target_role = await get_member_role(ctx.ws, str(ctx.group_id), target)
    my_rank = user_rank(cfg, str(ctx.user_id), ctx.role)
    tgt_rank = user_rank(cfg, target, target_role)
    if tgt_rank >= my_rank:
        if tgt_rank == 5:
            return "对方是群主，任何人都不能对群主执行这个操作"
        if tgt_rank == 4:
            return "对方是机器人主人，权限比你高，不能对其操作"
        if tgt_rank == 3:
            return "对方是小主人，权限不低于你，不能对其操作"
        if tgt_rank == 2:
            return "对方是群管理员，权限不低于你，不能对其操作"
        return "对方权限不低于你，不能对其操作"
    return None


# ============ 违禁词检测 ============
async def check_weici(ctx, group_key, user_key, cfg, clean_text):
    if is_master(cfg, user_key):
        return None
    if cfg.get("违禁词处理", "关") == "关":
        return None
    wei = cfg.get("违禁词", [])
    if not wei:
        return None

    hit = None
    for w in wei:
        if w and w in clean_text:
            hit = w
            break
    if not hit:
        return None

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    user["违禁次数"] = user.get("违禁次数", 0) + 1
    count = user["违禁次数"]
    save_data(user_data)

    parts = [{"type": "at", "data": {"qq": user_key}}]

    recall_ok = False
    if ctx.message_id:
        ok, _ = await call_api(ctx.ws, "delete_msg", {"message_id": ctx.message_id})
        recall_ok = ok

    if recall_ok:
        parts.append({"type": "text", "data": {"text": f" 已撤回消息，触发违禁词「{hit}」\n"}})
    else:
        parts.append({"type": "text", "data": {"text": f" 触发违禁词「{hit}」\n"}})

    if count == 1:
        parts.append({"type": "text", "data": {"text": "⚠️ 第 1 次警告，请勿再发违禁内容"}})
    elif count == 2:
        ok, _ = await call_api(ctx.ws, "set_group_ban", {
            "group_id": int(group_key),
            "user_id": int(user_key),
            "duration": 10 * 60
        })
        if ok:
            parts.append({"type": "text", "data": {"text": "⚠️ 第 2 次违规，禁言 10 分钟"}})
        else:
            parts.append({"type": "text", "data": {"text": "⚠️ 第 2 次违规（禁言失败，可能权限不足）"}})
    elif count == 3:
        ok, _ = await call_api(ctx.ws, "set_group_ban", {
            "group_id": int(group_key),
            "user_id": int(user_key),
            "duration": 3600
        })
        if ok:
            parts.append({"type": "text", "data": {"text": "⚠️ 第 3 次违规，禁言 1 小时，再犯将移出群聊"}})
        else:
            parts.append({"type": "text", "data": {"text": "⚠️ 第 3 次违规（禁言失败，可能权限不足）"}})
    else:
        hei = cfg.setdefault("黑名单", [])
        if user_key not in hei:
            hei.append(user_key)
        dai = cfg.setdefault("待踢", [])
        if user_key not in dai:
            dai.append(user_key)
        save_group(group_config)
        await call_api(ctx.ws, "set_group_ban", {
            "group_id": int(group_key),
            "user_id": int(user_key),
            "duration": 7 * 24 * 3600
        })
        parts.append({"type": "text", "data": {"text": "🚫 第 4 次违规，已加入黑名单并等待踢出"}})

    return parts


# ============ 处理单条群消息 ============
async def _process_group_message(data, websocket):
    ctx = MessageContext(data, websocket)
    group_key = str(ctx.group_id)
    user_key = str(ctx.user_id)
    _op_ctx.set({"群": group_key, "QQ": user_key, "昵称": ctx.nickname})
    raw = data.get("raw_message", "")
    clean_text = re.sub(r"\[CQ:.*?\]", "", raw).strip()

    logger.info("=" * 40)
    logger.info(f"[群 {ctx.group_id}] {ctx.nickname}({ctx.user_id}) 说：{ctx.raw_message}")
    logger.info(f"角色：{ctx.role}")
    logger.info(f"清洗后：{clean_text}")

    # 初始化命令（未注册群也能用）
    target = get_at_qq(ctx)
    is_at_bot = (target is not None and str(target) == str(ctx.self_id))

    if is_at_bot and clean_text == "初始化":
        if group_key in group_config:
            reply = "本群已注册过了哦~"
        else:
            group_config[group_key] = {
                "主人": user_key,
                "黑名单": [], "白名单": [], "违禁词": [],
                "违禁词处理": "关", "人机验证": "关",
                "权限卡牌": "关", "待踢": [],
                "整点报时": "开",
                "整点报时图": "开", "整点报时语音": "开",
                "今日要闻": "开", "今日热榜": "开",
                "群日报": "开", "入群欢迎": "开", "退群提醒": "开", "防撤回": "关",
                "欢迎表情": "开", "AI免@": "关",
                "群介绍": "本群还没有设置群介绍哦~\n主人可发送【设置群介绍 内容】来设置",
                "词条": {},
            }
            init_user(group_key, user_key)
            await init_group(websocket, group_key, ctx.self_id)
            save_group(group_config)
            save_data(user_data)
            reply = (f"注册成功！\n本群主人：{ctx.nickname}({user_key})\n"
                     f"⚠️ 请确保机器人是群主或管理员，否则群管功能无法使用")
        await send_with_delay(websocket, {
            "action": "send_group_msg",
            "params": {"group_id": ctx.group_id, "message": reply}
        })
        return

    # 未注册群忽略
    if group_key not in group_config:
        return


    nick = ctx.nickname
    cfg = group_config[group_key]

    # 关机状态：除 主人/小主人/群主 的【开机】外全部屏蔽（含统计与 AI 聊天）
    if cfg.get("关机") == "开":
        if not (clean_text == "开机"
                and (is_super(cfg, user_key) or ctx.role == "owner")):
            return

    if cfg.get("违禁词处理") == "开":
        for w in cfg.get("违禁词", []):
            if w in nick:
                nick = "***"  # 或者用 "违规昵称"
                break

    init_user(group_key, user_key)
    user = user_data[group_key][user_key]
    user["昵称"] = nick
    claim_pending_old(group_key, nick, user)

    # 黑名单检查（放最前，被拉黑的人不参与任务）
    hei = cfg.get("黑名单", [])
    if user_key in hei:
        await jinyan_user(ctx.ws, group_key, user_key, 7 * 24 * 3600)
        dai = cfg.setdefault("待踢", [])
        if user_key not in dai:
            dai.append(user_key)
            save_group(group_config)
        await send_with_delay(websocket, {
            "action": "send_group_msg",
            "params": {
                "group_id": ctx.group_id,
                "message": f"⚠️ {ctx.nickname}({user_key}) 在黑名单中发言，已禁言一周\n"
                           f"待管理员发送「处理黑名单」执行踢出"
            }
        })
        return

    # 每日重置（在统计发言之前）
    ensure_daily_reset(user)

    # 发言统计（只在这里统计一次）
    task_msg = None
    if clean_text:
        user["今日发言"] = user.get("今日发言", 0) + 1
        _note_words(group_key, clean_text)
        bump_ach(user, "总发言")
        if _t.localtime().tm_hour < 5:
            bump_ach(user, "凌晨发言")
        if not user.get("首次发言日期"):
            user["首次发言日期"] = today_str()
        task_msg = try_complete_task(user, "发言", "铜币", 100)
        week_msg = bump_week(user, "发言")
        if week_msg:
            task_msg = (task_msg or "") + "\n" + week_msg
    save_data(user_data)

    if task_msg:
        await send_with_delay(websocket, {
            "action": "send_group_msg",
            "params": {"group_id": ctx.group_id, "message": [
                {"type": "at", "data": {"qq": str(ctx.user_id)}},
                {"type": "text", "data": {"text": "\n" + task_msg}},
            ]}
        })

    # 人机验证
    if need_verify(ctx, cfg, user_key):
        verify_reply = await handle_verify(ctx, group_key, user_key, cfg, clean_text)
        if verify_reply:
            await send_with_delay(websocket, {
                "action": "send_group_msg",
                "params": {"group_id": ctx.group_id, "message": verify_reply}
            })
            logger.info("人机验证处理完毕")
        return

    # 纯图片/纯表情消息不进入指令与 AI；带文字的图片要放行
    if ("[CQ:image" in raw or "[CQ:face" in raw) and not clean_text:
        return
    has_image = "[CQ:image" in raw

    # 游戏状态检查
    game = user.get("游戏", {})
    if game.get("类型") == "猜数字" and re.match(r"^\d+$", clean_text):
        reply = await handle_guess_number(ctx, group_key, user_key, clean_text)
        if reply:
            await send_with_delay(websocket, {
                "action": "send_group_msg",
                "params": {"group_id": ctx.group_id, "message": reply}
            })
            logger.info("猜数字处理完毕")
        return

    # 唤醒：整句「小穆」/「小穆.」，或 @机器人且没有其他内容
    wake_text = clean_text.strip()
    is_wake = wake_text in (BOT_WAKE_NAME,
                            BOT_WAKE_NAME + ".",
                            BOT_WAKE_NAME + "。")
    if is_wake or (is_at_bot and not wake_text):
        await send_with_delay(websocket, {
            "action": "send_group_msg",
            "params": {
                "group_id": ctx.group_id,
                "message": [
                    {"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n" + random.choice(WAKE_REPLIES)}}
                ]
            }
        })
        # 唤醒属于聊天，保留随机表情；指令回复不再追加表情图
        if cfg.get("发送表情", "开") == "开" and random.random() < 0.40:
            try:
                from plugins.sticker import send_random_face
                asyncio.create_task(send_random_face(ctx))
            except Exception:
                pass
        logger.info("唤醒回应完毕")
        return

    # 交互等待检查（修仙破境等多轮交互）
    # 只有「选项回复」才拦截；玩家发其他系统指令时直接放行，挂起状态保留
    choice_key = f"{group_key}-{user_key}"
    pending = pending_choices.get(choice_key)
    if pending:
        # 超时清理：挂起超过 10 分钟自动释放，避免玩家被锁死
        if _t.time() - pending.get("created", 0) > 600:
            pending_choices.pop(choice_key, None)
            if clean_text.strip() in ("1", "2", "3", "稳扎稳打", "逆天雷劫", "雷劫", "渡劫"):
                await send_with_delay(websocket, {
                    "action": "send_group_msg",
                    "params": {"group_id": ctx.group_id,
                               "message": [{"type": "at", "data": {"qq": user_key}},
                                           {"type": "text", "data": {"text": (
                                               "\n⏰ 这次破境选择已过期（超过 10 分钟）\n"
                                               "💡 重新发【突破境界】即可再来一次")}}]}
                })
                return
        elif clean_text.strip() in ("放弃", "取消", "退出", "算了"):
            pending_choices.pop(choice_key, None)
            await send_with_delay(websocket, {
                "action": "send_group_msg",
                "params": {"group_id": ctx.group_id,
                           "message": [{"type": "at", "data": {"qq": user_key}},
                                       {"type": "text", "data": {"text": (
                                           "\n已放弃本次选择，可以继续其他指令了\n"
                                           "💡 想再破境，重新发一次指令即可")}}]}
            })
            return
        else:
            from plugins.cultivation import handle_pending_choice
            reply = await handle_pending_choice(ctx, pending, clean_text)
            if reply is not None:
                if pending.get("清除"):
                    pending_choices.pop(choice_key, None)
                if reply is SILENCE:
                    return
                reply = _ensure_at(reply, user_key)
                await send_with_delay(websocket, {
                    "action": "send_group_msg",
                    "params": {"group_id": ctx.group_id, "message": reply}
                })
                logger.info("交互等待处理完毕")
                return
            # 不是选项回复（比如玩家去用别的系统）→ 保留 pending，继续往下分发
            # 但确实像选项却没被当前步骤认下时，必须给个提示，不能静默
            if clean_text.strip() in ("1", "2", "3", "稳扎稳打", "稳妥", "稳",
                                      "逆天雷劫", "雷劫", "渡劫", "逆天"):
                await send_with_delay(websocket, {
                    "action": "send_group_msg",
                    "params": {"group_id": ctx.group_id, "message": pending.get(
                        "拒绝提示", "请先完成当前选择（回复 1 / 2 / 3）")}
                })
                return

    # 命令分发（支持简写/别名/多字写法）
    reply = None
    command = _resolve_command(clean_text)

    # 副本中禁止战力相关操作（换装备/强化/修仙/灵宠/天赋/世界BOSS/世界事件等）
    _blk_user = user_data.get(group_key, {}).get(user_key)
    if _blk_user is not None:
        try:
            from plugins.dungeon import dungeon_blocked_reply
            _blk_msg = dungeon_blocked_reply(_blk_user, command, clean_text)
        except Exception:
            _blk_msg = None
        if _blk_msg:
            await send_with_delay(websocket, {
                "action": "send_group_msg",
                "params": {"group_id": ctx.group_id,
                           "message": [{"type": "at", "data": {"qq": user_key}},
                                       {"type": "text",
                                        "data": {"text": "\n" + _blk_msg}}]}
            })
            logger.info("副本中战力操作已拦截：%s", command)
            return

    if command in zc_commands:
        reply = await zc_commands[command](ctx)
        bump_cmd(group_key, command)
    else:
        for item in zz_commands:
            m = re.search(item["pattern"], clean_text)
            if m:
                ctx.match = m
                reply = await item["func"](ctx)
                break

    if reply is SILENCE:
        return

    if reply:
        reply = _ensure_at(reply, user_key)
        await send_with_delay(websocket, {
            "action": "send_group_msg",
            "params": {"group_id": ctx.group_id, "message": reply}
        })
        logger.info("执行完毕")
        return

    # 违禁词检测
    weici_reply = await check_weici(ctx, group_key, user_key, cfg, clean_text)
    if weici_reply:
        await send_with_delay(websocket, {
            "action": "send_group_msg",
            "params": {"group_id": ctx.group_id, "message": weici_reply}
        })
        logger.info("违禁词处理完毕")
        return

    # AI 聊天：@机器人（或群开了「AI免@」且这句没触发任何指令）交给模型回答
    # 注意：_ai_enabled=False 时跳过（用户用「AI系统 关」关闭后就不再转发）
    # @机器人 + 图片：AI 看不了图，给个明确提示
    if is_at_bot and has_image:
        await send_with_delay(websocket, {
            "action": "send_group_msg",
            "params": {
                "group_id": ctx.group_id,
                "message": [
                    {"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n我暂时看不了图片，直接打字和我聊吧～"}}
                ]
            }
        })
        return

    ai_trigger = is_at_bot and not has_image
    ai_free = False
    if not ai_trigger and clean_text and not has_image and ai_enabled():
        ai_trigger = _ai_free_chat_ok(group_key, clean_text, raw, cfg)
        if ai_trigger:
            ai_free = True
            logger.info("免@聊天命中：交给 AI 回复")
    if ai_trigger and clean_text and ai_enabled():
        # 后台任务生成回复：AI 推理很慢，不能占着 global_lock 把其他指令堵住
        asyncio.create_task(_ai_reply(group_key, user_key, ctx.nickname, clean_text,
                                      ai_identity(cfg, ctx), websocket, ctx.group_id,
                                      free_chat=ai_free))
        return
_message_sem = asyncio.Semaphore(50)
global_lock = asyncio.Lock()

# 纯本地图片特效：不读写玩家数据，没必要跟所有指令抢全局串行锁。
# 以前一张图处理期间一直占着 global_lock，其他群消息全在排队，
# 表现就是「发了素描/像素/切图，机器人有时候半天没反应」。
_IMAGE_FX_RE = re.compile(
    r"^(?:像素画|像素艺术|拼豆图纸|图纸|字符画图|字符画图片|大字符画|"
    r"素描|线稿|铅笔画|老照片|做旧|复古|切图|九宫格|九宫|混淆|解混淆|"
    r"还原图片|解密图|黑白|反色|模糊|马赛克|"
    r"像素(?:\s*\d+)?|拼豆(?:\s*\d+)?|素描(?:\s*[深重浓轻浅淡])?|"
    r"切图(?:\s*\d+)?|(?:\d+|[二两三四六八九十])宫格|"
    r"字符画\s*(?:大|图))(?:\s|$)"
)
_image_fx_sem = asyncio.Semaphore(8)


async def process_group_message(data, websocket):
    """消息入口：异常兜底 + 并发上限，避免一条坏消息把回复整个吞掉"""
    if str(data.get("user_id", "")) == QUN_BUTLER_UIN:
        return  # 不处理 Q群管家的任何消息
    try:
        raw_msg = str(data.get("raw_message") or "")
        clean_msg = re.sub(r"\[CQ:.*?\]", "", raw_msg).strip()
        if _IMAGE_FX_RE.match(clean_msg):
            # 图片特效走独立通道：本地算，不占全局锁，别把别的消息堵住
            async with _image_fx_sem:
                await _process_group_message(data, websocket)
        else:
            async with _message_sem:
                async with global_lock:
                    await _process_group_message(data, websocket)
        # 成就播报：放在外层，任何分支（含提前 return）都能覆盖
        await achievement_hook(data, websocket)
    except Exception as e:
        logger.warning(f"[错误] 处理群消息失败：{type(e).__name__}: {e}")
        traceback.print_exc()
        group_id = data.get("group_id")
        if group_id is None:
            return
        try:
            await websocket.send(json.dumps({
                "action": "send_group_msg",
                "params": {
                    "group_id": group_id,
                    "message": f"⚠️ 指令执行出错（{type(e).__name__}），已记录日志，请联系管理员"
                }
            }))
        except Exception:
            pass


# ============ 主消息处理 ============
async def _catch_up_expired_tasks():
    """上线后补跑超时处理：机器人离线期间的红包/通缉/黑市/约战"""
    await asyncio.sleep(2)
    try:
        from plugins import fun as _fun, pvp as _pvp
        await _fun.flush_expired_packets()
        await _pvp.flush_expired_challenges()
    except Exception as e:
        logger.warning(f"[补跑] 超时任务补跑失败：{type(e).__name__}: {e}")


async def handle_message(websocket):
    global active_ws
    active_ws = websocket
    logger.info(" AstrBot 桥接插件已成功连接！")
    asyncio.create_task(_catch_up_expired_tasks())

    try:
        async for message in websocket:
            try:
                data = json.loads(message)
            except (json.JSONDecodeError, TypeError):
                continue

            if "echo" in data and "post_type" not in data:
                echo = data["echo"]
                fut = pending_calls.get(echo)
                if fut is not None and not fut.done():
                    fut.set_result(data)
                continue

            if data.get("post_type") == "message" and data.get("message_type") == "group":
                asyncio.create_task(process_group_message(data, websocket))
            elif data.get("post_type") == "message" and data.get("message_type") == "private":
                asyncio.create_task(process_private_message(data, websocket))
            elif data.get("post_type") == "notice":
                asyncio.create_task(handle_notice(data, websocket))

    except ConnectionClosed:
        logger.info(" AstrBot 桥接连接断开，等待插件自动重连...")
    finally:
        # 连接断了就把还在等的调用全部唤醒成失败，避免每条指令白等 5 秒
        for fut in list(pending_calls.values()):
            if not fut.done():
                fut.set_result({"status": "failed", "error": "disconnected"})
        pending_calls.clear()


# ============ 工具函数 ============
async def ti_user(websocket, group_id, user_id, reject=False):
    ok, _ = await call_api(websocket, "set_group_kick", {
        "group_id": int(group_id),
        "user_id": int(user_id),
        "reject_add_request": reject
    })
    if ok:
        log_here("踢人", user_id)
    return ok


async def jinyan_user(websocket, group_id, user_id, duration):
    ok, _ = await call_api(websocket, "set_group_ban", {
        "group_id": int(group_id),
        "user_id": int(user_id),
        "duration": duration
    })
    if ok:
        if duration:
            detail = f"{duration // 3600} 小时" if duration >= 3600 else f"{duration // 60} 分钟"
            log_here("禁言", user_id, detail)
        else:
            log_here("解禁", user_id)
    return ok


async def chehui_user(websocket, message_id):
    ok, _ = await call_api(websocket, "delete_msg", {"message_id": message_id})
    if ok:
        log_here("撤回消息", "", f"消息ID {message_id}")
    return ok


async def set_card_user(websocket, group_id, user_id, card):
    ok, _ = await call_api(websocket, "set_group_card", {
        "group_id": int(group_id),
        "user_id": int(user_id),
        "card": card
    })
    if ok:
        log_here("改名", user_id, card)
    return ok


# ============ 插件注册（导入即自动注册指令） ============
import plugins  # noqa: E402,F401

# 核心流程与插件之间的反向依赖：必须在 import plugins 之后绑定
from plugins.games import handle_guess_number  # noqa: E402,F401
from plugins.admin import need_verify, handle_verify  # noqa: E402,F401
from plugins.ops import (  # noqa: E402,F401
    _op_ctx, bump_cmd, log_here, log_op, send_welcome, daily_report_loop,
    handle_notice, weekly_report_loop, weekly_snapshot_loop,
)
from plugins.chime import hourly_chime_loop  # noqa: E402,F401
from plugins.ai_system import (  # noqa: E402,F401
    _ai_bootstrap, _ai_watchdog, ai_enabled, ai_installed,
)
from plugins.achievements import achievement_hook  # noqa: E402,F401
from plugins.bank import bank_check_loop  # noqa: E402,F401


# ============ 主入口 ============
def _port_in_use(host: str, port: int) -> bool:
    """启动前探测端口，避免第二个实例静默失败（pythonw 启动时看不到报错）"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


async def main():
    if _port_in_use("127.0.0.1", 8080):
        logger.error(
            "端口 8080 已被占用，多半是上一次的 bot.py 还在后台跑；"
            "请先结束旧进程再启动（本次启动已退出）"
        )
        return
    # 启动时执行一次：清理已下线灵宠并补偿灵宠令
    try:
        from plugins.pet import migrate_deleted_pets
        migrate_deleted_pets()
    except Exception as e:
        logger.warning(f"[灵宠迁移] 执行失败：{type(e).__name__}: {e}")
    # 启动前先读 AI 开关：用户上次用「AI系统 关」关掉过，就不再拉起模型
    if ai_enabled():
        asyncio.create_task(_ai_bootstrap())
    else:
        logger.info("[AI] 开关处于关闭状态（data/ai_state.json），本次不启动模型")
    asyncio.create_task(_ai_watchdog())
    asyncio.create_task(hourly_chime_loop())
    asyncio.create_task(daily_report_loop())
    asyncio.create_task(weekly_snapshot_loop())
    asyncio.create_task(weekly_report_loop())
    asyncio.create_task(bank_check_loop())

    async def _warm_gallery():
        """启动时后台预热本地图库索引，避免第一条签到/运势再等扫描。"""
        try:
            from plugins import gallery

            n = await asyncio.to_thread(lambda: len(gallery.index()))
            logger.info(f"[图库] 索引就绪：{n} 张")
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[图库] 索引预热失败：{type(e).__name__}: {e}")

    asyncio.create_task(_warm_gallery())

    async with websockets.serve(handle_message, "127.0.0.1", 8080):
        logger.info(" Python 脚本已启动，正在监听 ws://127.0.0.1:8080 ...")
        await asyncio.Future()


if __name__ == "__main__":
    asyncio.run(main())
