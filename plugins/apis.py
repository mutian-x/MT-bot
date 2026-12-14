# -*- coding: utf-8 -*-
"""外部 API 封装：一言 / 诗词 / 笑话 / 随机图片 / 灵宠配图 / 二维码 / 今日要闻

所有接口都有超时和异常兜底，失败返回 None，调用方用本地内容兜底。
"""
import hashlib
import os
import random
import re
import subprocess
import tempfile
import time
import urllib.request
import urllib.parse
import urllib.error
import json

# 超时：文本 3 秒，图片 10 秒
TIMEOUT = 3


# ============ safebooru 标签映射（主图源：无水印、SFW、动漫风） ============
SAFEBOORU_API = "https://safebooru.org/index.php?page=dapi&s=post&q=index&json=1"

# 通用负标签：过滤宝可梦/任天堂同人、Q 版、漫画分镜、纯可爱风，保留更有气势的画
BOORU_NEG_TAGS = (" -pokemon -nintendo -chibi -comic -kawaii"
                  " -text -english_text -watermark -signature -meme")

# 灵宠名字 → safebooru 标签，按顺序匹配（具体的放前面）
PET_TAG_RULES = [
    ("无相佛", "buddha"), ("佛", "buddha"), ("骸骨", "skeleton"),
    ("骨", "skeleton"), ("骸", "skeleton"), ("螳螂", "mantis"),
    ("螳", "mantis"), ("机兵", "robot"), ("使魔", "familiar"),
    ("史莱姆", "slime"), ("触手", "tentacle"), ("像素", "pixel_art"),
    ("机械", "robot"), ("赛博", "cyborg"), ("甲虫", "insect"),
    ("玄武", "turtle"), ("麒麟", "qilin"), ("鲲鹏", "whale"), ("鲲", "whale"),
    ("鳌", "turtle"), ("龙", "dragon"), ("蛟", "dragon"),
    ("凰", "phoenix"), ("凤", "phoenix"), ("鹏", "bird"), ("鹰", "bird"),
    ("雕", "bird"), ("鸦", "crow"), ("麻雀", "bird"), ("鸡", "bird"),
    ("雀", "bird"), ("狐狸", "kitsune"), ("狐", "kitsune"),
    ("猫", "cat"), ("喵", "cat"), ("狼", "wolf"), ("虎", "tiger"),
    ("豹", "leopard"), ("狮", "lion"), ("龟", "turtle"), ("蛇", "snake"),
    ("兔", "rabbit"), ("仓鼠", "mouse"), ("鼠", "mouse"), ("蛙", "frog"),
    ("蛛", "spider"), ("蝎", "scorpion"), ("蝠", "bat"), ("虫", "insect"),
    ("鹿", "deer"), ("猿", "monkey"), ("猴", "monkey"), ("熊", "bear"),
    ("牛", "cow"), ("鲸", "whale"), ("螺", "snail"), ("猬", "hedgehog"),
    ("貂", "weasel"), ("犬", "dog"), ("树", "tree"), ("木", "tree"),
    ("藤", "plant"), ("花", "flower"), ("幽灵", "ghost"), ("冥", "ghost"),
    ("魂", "ghost"), ("修罗", "demon"), ("魔女", "witch"), ("歌姬", "idol"),
    ("女神", "goddess"), ("精灵", "fairy"), ("使魔", "familiar"),
    ("少女", "fantasy"), ("姬", "fantasy"), ("娘", "fantasy"),
    ("刃", "sword"), ("剑", "sword"),
    ("火苗", "fire"), ("火", "fire"), ("冰", "ice"), ("雷", "lightning"),
    ("星", "star"),
]

# 半人半兽标记：出现这些字时出「人形+兽特征」的图（不加 no_humans）
PET_HUMANOID_MARKS = ("姬", "娘", "少女", "魔女", "歌姬", "女神")

# 灵宠名字 → lolicon keyword（Pollinations 兜底用，保留旧字段兼容）
PET_NAME_KEYWORDS = [
    ("凤", "phoenix"), ("凰", "phoenix"), ("龙", "dragon"), ("蛟", "dragon"),
    ("狐", "kitsune"), ("猫", "cat"), ("豹", "leopard"), ("龟", "turtle"),
    ("蛇", "snake"), ("兔", "rabbit"), ("鸡", "bird"), ("雀", "bird"),
    ("鱼", "fish"), ("鼠", "mouse"), ("蛙", "frog"), ("甲虫", "insect"),
    ("触手", "tentacle"), ("刃", "sword"), ("剑", "sword"),
]

# 五行 → 兜底标签（名字里没识别出兽类时用）
PET_ELEMENT_TAGS = {
    "火": "fire",
    "水": "water",
    "木": "forest",
    "金": "sword",
    "土": "rock",
    "无": "magic",
}

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"


def _curl_bytes(url, referer=None, timeout=10, ua=None):
    """curl 兜底（绕过部分站点对 urllib 的 403 / SSL 吊销检查），返回 bytes 或 None"""
    try:
        args = ["curl.exe", "-s", "-L", "--ssl-no-revoke",
                "--max-time", str(int(timeout)), "-A", ua or _UA]
        if referer:
            args += ["-e", referer]
        args.append(url)
        out = subprocess.run(args, capture_output=True, timeout=timeout + 10)
        return out.stdout or None
    except Exception:
        return None


def _http_get_json(url, ua=None, timeout=TIMEOUT):
    """GET 请求并解析 JSON，失败返回 None（urllib 失败时用 curl 兜底）"""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": ua or _UA})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="ignore")
            return json.loads(raw)
    except Exception:
        pass
    raw = _curl_bytes(url, timeout=timeout, ua=ua)
    if raw:
        try:
            return json.loads(raw.decode("utf-8", errors="ignore"))
        except Exception:
            pass
    return None


def _http_get_bytes(url, referer=None, timeout=10, ua=None):
    """GET 请求返回 bytes，失败返回 None（urllib 失败时用 curl 兜底）"""
    try:
        headers = {"User-Agent": ua or _UA}
        if referer:
            headers["Referer"] = referer
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except Exception:
        pass
    return _curl_bytes(url, referer=referer, timeout=timeout, ua=ua)


def _save_temp_image(img_bytes, suffix=".jpg"):
    """把图片 bytes 存到 data/temp 临时文件，返回路径"""
    tmpdir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "data", "temp")
    os.makedirs(tmpdir, exist_ok=True)
    fd, path = tempfile.mkstemp(suffix=suffix, dir=tmpdir)
    with os.fdopen(fd, "wb") as f:
        f.write(img_bytes)
    return path


def _http_get_bytes_any(url, referer=None, timeout=15):
    """下载 bytes；urllib 被 Cloudflare 拦截时回退 curl.exe（Windows）"""
    data = _http_get_bytes(url, referer=referer, timeout=timeout)
    if data:
        return data
    try:
        import subprocess
        import sys
        if sys.platform == "win32":
            args = ["curl.exe", "-s", "-L", "--ssl-no-revoke",
                    "--max-time", str(int(timeout))]
            if referer:
                args += ["-e", referer]
            args.append(url)
            out = subprocess.run(args, capture_output=True, timeout=timeout + 10)
            if out.stdout:
                return out.stdout
    except Exception:
        pass
    return None


def _save_image_any(data):
    """按文件头识别格式存到 data/temp，返回路径或 None"""
    if not data or len(data) < 3000:
        return None
    sig = data[:4]
    if sig[:3] == b"\xff\xd8\xff":
        ext = ".jpg"
    elif sig == b"\x89PNG":
        ext = ".png"
    elif sig[:4] == b"RIFF":
        ext = ".webp"
    elif sig[:4] == b"GIF8":
        ext = ".gif"
    else:
        return None
    return _save_temp_image(data, suffix=ext)


def _cache_image(data, cache_file):
    """把图片 bytes 落到缓存文件（按真实格式换扩展名），返回最终路径"""
    path = _save_image_any(data)
    if not path:
        return None
    ext = os.path.splitext(path)[1]
    final = os.path.splitext(cache_file)[0] + ext
    try:
        os.replace(path, final)
    except Exception:
        return path
    return final


# ============ 一言（hitokoto.cn） ============
def get_hitokoto():
    """返回随机一句话，格式：{"text": "...", "from": "..."} 或 None"""
    data = _http_get_json("https://v1.hitokoto.cn/")
    if not data or "hitokoto" not in data:
        return None
    return {
        "text": data.get("hitokoto", ""),
        "from": data.get("from", "") or data.get("from_who", "") or "",
    }


# ============ 诗词 ============
def get_poem():
    """返回随机古诗词，格式：{"content": "...", "author": "...", "origin": "..."} 或 None"""
    for url in ("https://v1.jinrishici.com/all.json",
                "https://api.gushi.ci/all.json"):
        data = _http_get_json(url)
        if data and "content" in data:
            return {
                "content": data.get("content", ""),
                "author": data.get("author", ""),
                "origin": data.get("origin", ""),
            }
    return None


# ============ 笑话（一言抖机灵分类） ============
def get_joke():
    """返回一句抖机灵/笑话，格式：{"text": "...", "from": "..."} 或 None"""
    data = _http_get_json("https://v1.hitokoto.cn/?c=l")
    if not data or "hitokoto" not in data:
        return None
    return {
        "text": data.get("hitokoto", ""),
        "from": data.get("from", "") or "",
    }


# ============ nekosia 随机图片（主用图源） ============
_NEKOSIA_CATS = ["catgirl", "foxgirl", "kitsune", "angel", "elf", "wolf-girl", "bunny-girl"]
# Cloudflare 会拦完整的 Chrome UA（403），精简 UA 才放行（与 tools/img_picker.py 一致）
_NEKOSIA_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"


def _nekosia_image():
    """从 nekosia.cat 下载一张全年龄二次元图，返回本地路径或 None"""
    cat = random.choice(_NEKOSIA_CATS)
    url = f"https://api.nekosia.cat/api/v1/images/{cat}?count=1"
    data = _http_get_json(url, ua=_NEKOSIA_UA, timeout=15)
    if not data or not data.get("success"):
        return None
    # count=1 时接口返回单个对象，count>1 才返回 images 数组
    items = data.get("images") or ([data] if data.get("image") else [])
    if not items:
        return None
    im = items[0].get("image") or {}
    # 优先 compressed：original 常有 10MB+，报时用不上那么大的
    img_url = ((im.get("compressed") or {}).get("url")
               or (im.get("original") or {}).get("url"))
    if not img_url:
        return None
    img_bytes = _http_get_bytes(img_url, timeout=20, ua=_NEKOSIA_UA)
    if not img_bytes:
        return None
    # 统一压成 1600px 以内的 JPEG：发送快，卡片渲染也不占内存
    try:
        import io as _io
        from PIL import Image
        pic = Image.open(_io.BytesIO(img_bytes)).convert("RGB")
        if max(pic.size) > 1600:
            pic.thumbnail((1600, 1600))
        buf = _io.BytesIO()
        pic.save(buf, "JPEG", quality=85)
        return _save_temp_image(buf.getvalue(), suffix=".jpg")
    except Exception:
        # 没有 PIL 时按文件头存原图
        return _save_image_any(img_bytes)


# ============ 本地兜底图（data/c_images） ============
_C_IMAGE_CACHE = {"dir": "", "sig": None, "files": []}
_IMG_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif")


def _local_c_image():
    """从 data/c_images 随机取一张本地图，返回路径或 None（新增图片自动纳入）"""
    folder = os.path.join(_data_dir(), "c_images")
    try:
        names = [n for n in os.listdir(folder)
                 if os.path.splitext(n)[1].lower() in _IMG_EXTS]
        sig = (os.stat(folder).st_mtime, len(names))
    except Exception:
        names, sig = [], None
    if folder != _C_IMAGE_CACHE["dir"] or sig != _C_IMAGE_CACHE["sig"]:
        _C_IMAGE_CACHE["dir"] = folder
        _C_IMAGE_CACHE["sig"] = sig
        _C_IMAGE_CACHE["files"] = [os.path.join(folder, n) for n in names]
    if not _C_IMAGE_CACHE["files"]:
        return None
    return random.choice(_C_IMAGE_CACHE["files"])


def get_random_image():
    """节日/报时用：nekosia 图源，失败回退本地 c_images"""
    return _nekosia_image() or _local_c_image()


def _data_dir():
    """数据根目录：优先用 bot.DATA_DIR（打包后指向 exe 旁边），否则用源码目录/data"""
    try:
        import bot
        d = getattr(bot, "DATA_DIR", "")
        if d:
            return d
    except Exception:
        pass
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "data")


def _pet_cache_dir():
    """灵宠图片缓存目录：data/pet_images/"""
    return os.path.join(_data_dir(), "pet_images")


def _pet_cache_key(pet):
    """灵宠缓存 key：名称_稀有度_五行，用 hash 避免中文文件名问题"""
    raw = f"{pet.get('名称', '')}_{pet.get('稀有度', 'C')}_{pet.get('五行', '无')}"
    import hashlib
    return hashlib.md5(raw.encode("utf-8")).hexdigest()[:16]


# ============ 二维码生成（api.qrserver.com，免 key） ============
def get_qrcode(text, size=200):
    """把文本生成二维码图片，返回本地路径或 None"""
    if not text:
        return None
    url = ("https://api.qrserver.com/v1/create-qr-code/?size={s}x{s}&data={d}"
           .format(s=int(size), d=urllib.parse.quote(text)))
    img_bytes = _http_get_bytes(url, timeout=10)
    if not img_bytes:
        return None
    return _save_temp_image(img_bytes, suffix=".png")


# ============ 今日要闻（60s「60 秒读懂世界」优先，知乎热榜兜底；都免 key） ============
SIXTY_NEWS_URL = "https://60s.viki.moe/v2/60s"
ZHIHU_HOT_URL = "https://api.zhihu.com/topstory/hot-list"


def _news_from_sixty(limit=12):
    """60s 短新闻：一天一组「60 秒读懂世界」，比热榜更像新闻"""
    data = _http_get_json(SIXTY_NEWS_URL, timeout=6)
    if not isinstance(data, dict) or data.get("code") != 200:
        return None
    body = data.get("data")
    if not isinstance(body, dict):
        return None
    news = body.get("news")
    if not isinstance(news, list):
        return None
    out = []
    for item in news:
        text = str(item or "").strip()
        if text:
            out.append(text)
        if len(out) >= limit:
            break
    return out or None


def _news_from_zhihu(limit=12):
    """知乎热榜标题（旧实现，60s 失败时兜底）"""
    url = ZHIHU_HOT_URL + "?limit=" + str(int(limit))
    data = _http_get_json(url, ua="Mozilla/5.0 (iPhone; CPU iPhone OS 15_0 like Mac OS X) "
                                 "AppleWebKit/605.1.15 Mobile/15E148")
    items = data.get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return None
    titles = []
    for it in items:
        if not isinstance(it, dict):
            continue
        tgt = it.get("target")
        title = tgt.get("title") if isinstance(tgt, dict) else it.get("title")
        if title:
            titles.append(str(title).strip())
        if len(titles) >= limit:
            break
    return titles or None


def get_news(limit=12):
    """返回今日要闻标题列表：60s 短新闻优先，失败回退知乎热榜；都失败返回 None"""
    return _news_from_sixty(limit) or _news_from_zhihu(limit)


# ============ 今日热榜（百度热搜优先，codelife 微博热榜兜底；都免 key） ============
BAIDU_HOT_URL = "https://top.baidu.com/api/board?platform=wise&tab=realtime"
CODELIFE_HOT_URL = "https://api.codelife.cc/api/top/list?lang=cn&id=KqndgxeLl9"


def _hot_from_baidu(limit=15):
    """百度热搜：国内最常说「热搜」的那份榜单"""
    data = _http_get_json(BAIDU_HOT_URL, timeout=6)
    if not isinstance(data, dict) or not data.get("success"):
        return None
    cards = (data.get("data") or {}).get("cards")
    if not isinstance(cards, list) or not cards:
        return None
    groups = cards[0].get("content")
    if not isinstance(groups, list) or not groups:
        return None
    items = groups[0].get("content")
    if not isinstance(items, list):
        return None
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        title = str(it.get("word") or "").strip()
        if not title:
            continue
        tag = str(it.get("newHotName") or it.get("hotTag") or "").strip()
        out.append({
            "title": title,
            "url": str(it.get("url") or ""),
            "hot": "" if tag in ("", "0") else tag,
        })
        if len(out) >= limit:
            break
    return out or None


def _hot_from_codelife(limit=15):
    """微博热榜（旧实现，百度失败时兜底）"""
    data = _http_get_json(CODELIFE_HOT_URL, timeout=6)
    if not isinstance(data, dict) or data.get("code") != 200:
        return None
    items = data.get("data")
    if not isinstance(items, list):
        return None
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        title = it.get("title")
        if not title:
            continue
        out.append({
            "title": str(title).strip(),
            "url": str(it.get("link", "") or ""),
            "hot": str(it.get("hotValue", "") or ""),
        })
        if len(out) >= limit:
            break
    return out or None


def get_hot_list(limit=15):
    """返回热榜前 N 条 [{title, url, hot}, ...]：百度热搜优先，失败回退微博热榜"""
    return _hot_from_baidu(limit) or _hot_from_codelife(limit)


# ============ Steam 特惠 ============
STEAM_SPECIALS_URL = (
    "https://store.steampowered.com/api/featuredcategories?cc=cn&l=zh"
)
_STEAM_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
             "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")


def get_steam_specials(limit=10):
    """返回 Steam 国区特惠 [{名称, 折扣, 原价, 现价}, ...]，价格单位元"""
    data = _http_get_json(STEAM_SPECIALS_URL, ua=_STEAM_UA, timeout=8)
    if not isinstance(data, dict):
        return None
    items = (data.get("specials") or {}).get("items")
    if not isinstance(items, list) or not items:
        return None
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        name = str(it.get("name") or "").strip()
        final = it.get("final_price")
        if not name or not isinstance(final, int) or final <= 0:
            continue
        origin = it.get("original_price")
        out.append({
            "名称": name,
            "折扣": int(it.get("discount_percent") or 0),
            "原价": int(origin) / 100 if isinstance(origin, int) else 0.0,
            "现价": final / 100,
        })
        if len(out) >= limit:
            break
    return out or None


# ============ 英文名翻译（Steam 特惠用） ============
# MyMemory 免费接口：无需 key，匿名每天约 1000 词额度，同一 IP 共享。
# 所以必须做本地缓存，同一个游戏名只消耗一次额度。
_TRANS_URL = "https://api.mymemory.translated.net/get"
_TRANS_CACHE_PATH = os.path.join(_data_dir(), "steam_trans.json")
_TRANS_CACHE = None

_CJK_RE = re.compile(r"[\u3400-\u9fff]")
_LATIN_RE = re.compile(r"[A-Za-z]")


def _trans_cache():
    """翻译缓存 {英文名: 中文名}，读失败就当空表"""
    global _TRANS_CACHE
    if _TRANS_CACHE is not None:
        return _TRANS_CACHE
    try:
        with open(_TRANS_CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        _TRANS_CACHE = data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        _TRANS_CACHE = {}
    return _TRANS_CACHE


def _trans_save():
    try:
        os.makedirs(os.path.dirname(_TRANS_CACHE_PATH), exist_ok=True)
        tmp = _TRANS_CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_TRANS_CACHE, f, ensure_ascii=False)
        os.replace(tmp, _TRANS_CACHE_PATH)
    except OSError:
        pass


def needs_translate(name):
    """判断是否需要翻译：纯英文名才翻，已经带中文的（国区多数是中文）直接跳过"""
    name = str(name or "").strip()
    if not name or _CJK_RE.search(name):
        return False
    letters = len(_LATIN_RE.findall(name))
    return letters >= 3 and letters / max(1, len(name)) >= 0.5


def _clean_translation(text):
    """清洗译文：去掉书名号和引号，只保留真的翻出中文的结果"""
    text = str(text or "").strip().strip("《》\"'“”‘’ ")
    if not text or "MYMEMORY WARNING" in text.upper():
        return ""
    if not _CJK_RE.search(text):   # 没翻出中文，对玩家没意义，丢弃
        return ""
    return text


def translate_name(name):
    """英文游戏名 → 中文；失败返回空串。结果会落盘缓存，重启后继续命中"""
    name = str(name or "").strip()
    if not needs_translate(name):
        return ""
    cache = _trans_cache()
    hit = cache.get(name)
    if isinstance(hit, str) and hit:
        return hit
    url = ("%s?q=%s&langpair=en%%7Czh-CN&de=000123bot"
           % (_TRANS_URL, urllib.parse.quote(name)))
    data = _http_get_json(url, timeout=6)
    text = ""
    if isinstance(data, dict):
        text = _clean_translation((data.get("responseData") or {}).get("translatedText"))
    if text:
        cache[name] = text
        _trans_save()
    return text


def translate_names(names):
    """批量翻译，返回 {原名: 中文}；命不中的名字值为空串"""
    return {str(n): translate_name(n) for n in (names or [])}


# ============ 随机音乐 / 搜索 ============
# 网易云热歌榜（meting）：拿歌曲 ID 再解析真实音频直链，用于截取发语音。
_NETEASE_CACHE = {"time": 0.0, "list": []}


def _music_song_id(url):
    """从 meting 的 type=url 地址里取出网易云歌曲 ID"""
    try:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(str(url or "")).query)
        return str((q.get("id") or [""])[0])
    except Exception:
        return ""


# 歌单多源。实测（2026-12-05）：injahow 0.35s、qijieya 0.92s、i-meto 6.7s 且常返回 None。
# 所以把快的放前面——i-meto 垫底，只有前两家都挂了才轮到它，别每次都白等 6 秒。
# 字段名也不一样：i-meto 是 title/author，另两家是 name/artist，见 get_random_music。
_NETEASE_SOURCES = (
    "https://api.injahow.cn/meting/?server=netease&type=playlist&id=3778678",
    "https://api.qijieya.cn/meting/?server=netease&type=playlist&id=3778678",
    "https://api.i-meto.com/meting/api"
    "?server=netease&type=playlist&id=3778678&format=json",
)


def _netease_playlist(ttl=600):
    """网易云热歌榜歌单，缓存 10 分钟；多源依次尝试，全失败返回上次缓存或空"""
    now = time.time()
    if _NETEASE_CACHE["list"] and now - _NETEASE_CACHE["time"] < ttl:
        return _NETEASE_CACHE["list"]
    for url in _NETEASE_SOURCES:
        data = _http_get_json(url)
        if isinstance(data, list) and data:
            _NETEASE_CACHE["time"] = now
            _NETEASE_CACHE["list"] = data
            return data
    return _NETEASE_CACHE["list"]


def get_random_music():
    """随机一首网易云热歌：{name, artist, id, page, pic}；接口不可用返回 None"""
    items = _netease_playlist()
    # 刚判定过 VIP/版权（10 分钟内）的歌先跳过，别反复抽到放不了的
    now = time.time()
    failed = {sid for sid, (url, exp) in _AUDIO_CACHE.items()
              if url is None and exp > now} if _AUDIO_CACHE else set()

    songs, fallback = [], []
    for it in (items or []):
        if not isinstance(it, dict):
            continue
        # i-meto 用 title/author，qijieya 和 injahow 用 name/artist，两边都认
        name = str(it.get("title") or it.get("name") or "").strip()
        if not name:
            continue
        sid = _music_song_id(it.get("url"))
        if not sid:
            continue
        entry = {
            "name": name,
            "artist": str(it.get("author") or it.get("artist") or ""),
            "id": sid,
            "page": f"https://music.163.com/song?id={sid}",
            "pic": str(it.get("pic", "") or ""),
        }
        fallback.append(entry)
        if sid not in failed:
            songs.append(entry)
    # 全被过滤掉就退回全量，总比彻底没歌强
    pool = songs or fallback
    if not pool:
        return None
    return random.choice(pool)


_SEARCH_APIS = (
    "https://api.qijieya.cn/meting/?server=netease&type=search&id={kw}",
    "https://api.i-meto.com/meting/api?server=netease&type=search&id={kw}&format=json",
)


def search_music(keyword, limit=10):
    """按歌名/歌手搜网易云歌曲，返回 [{name, artist, id, page, pic}]"""
    kw = urllib.parse.quote(str(keyword or "").strip())
    if not kw:
        return []
    for tpl in _SEARCH_APIS:
        data = _http_get_json(tpl.format(kw=kw))
        if not isinstance(data, list):
            continue
        songs = []
        for it in data[:limit]:
            if not isinstance(it, dict):
                continue
            sid = _music_song_id(it.get("url"))
            name = str(it.get("name") or it.get("title") or "").strip()
            if not sid or not name:
                continue
            songs.append({
                "name": name,
                "artist": str(it.get("artist") or it.get("author") or ""),
                "id": sid,
                "page": f"https://music.163.com/song?id={sid}",
                "pic": str(it.get("pic") or ""),
            })
        if songs:
            return songs
    return []


class _RedirectFound(Exception):
    def __init__(self, url):
        super().__init__(url)
        self.url = url


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """遇到 302 直接抛出，避免把整首歌下载下来"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            fp.close()
        except Exception:
            pass
        raise _RedirectFound(urllib.parse.urljoin(req.full_url, newurl))


_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirect)


_MUSIC_AUDIO_APIS = (
    "https://api.injahow.cn/meting/?server=netease&type=url&id={sid}",
    "https://api.qijieya.cn/meting/?server=netease&type=url&id={sid}",
    "https://api.i-meto.com/meting/api?server=netease&type=url&id={sid}",
)

# 音频直链缓存：解析一次要走 302 + 外网，同一首歌连抽几次没必要重复打。
# 网易云直链本身带时间戳、几小时内有效，缓存 30 分钟很安全；
# 失败（VIP/版权）也缓存 10 分钟，免得同一首歌反复试三个源白等。
_AUDIO_CACHE: dict[str, tuple[str | None, float]] = {}
_AUDIO_TTL = 1800
_AUDIO_FAIL_TTL = 600
_AUDIO_CACHE_MAX = 400


def get_music_audio(song_id, timeout=8):
    """网易云歌曲真实音频直链（带缓存 + 多镜像）；VIP/版权歌返回 None"""
    if not song_id:
        return None
    sid = str(song_id)
    now = time.time()
    hit = _AUDIO_CACHE.get(sid)
    if hit and hit[1] > now:
        return hit[0]

    url = None
    for tpl in _MUSIC_AUDIO_APIS:
        try:
            resp = _REDIRECT_OPENER.open(urllib.request.Request(
                tpl.format(sid=sid), headers={"User-Agent": _UA}), timeout=timeout)
        except _RedirectFound as e:
            url = e.url
            break
        except Exception:
            continue
        try:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "audio" in ctype or "octet-stream" in ctype:
                url = resp.geturl()
                break
        finally:
            try:
                resp.close()
            except Exception:
                pass

    # 缓存满了先清过期的；还不够就整个清掉，别让这个 dict 无限涨
    if len(_AUDIO_CACHE) >= _AUDIO_CACHE_MAX:
        stale = [k for k, v in _AUDIO_CACHE.items() if v[1] < now]
        for k in stale[:_AUDIO_CACHE_MAX // 2]:
            _AUDIO_CACHE.pop(k, None)
        if len(_AUDIO_CACHE) >= _AUDIO_CACHE_MAX:
            _AUDIO_CACHE.clear()
    _AUDIO_CACHE[sid] = (url, now + (_AUDIO_TTL if url else _AUDIO_FAIL_TTL))
    return url



# ============ 土味情话（lovelive.tools，免 key，返回纯文本） ============
def get_cheesy_quote():
    """返回一句土味情话，失败返回 None"""
    url = "https://api.lovelive.tools/api/SweetNothings"
    raw = _http_get_bytes(url, timeout=10)
    if not raw:
        return None
    try:
        text = raw.decode("utf-8", errors="ignore").strip()
    except Exception:
        return None
    # 有些实现返回 JSON 包裹，兼容一下
    if text.startswith("{"):
        try:
            obj = json.loads(text)
            text = str(obj.get("data") or obj.get("content") or obj.get("text") or "").strip()
        except Exception:
            pass
    return text or None


def _pet_cache_file(pet):
    """返回灵宠缓存文件路径（命中已有缓存时返回实际存在的那个）"""
    cache_dir = _pet_cache_dir()
    os.makedirs(cache_dir, exist_ok=True)
    # 优先按中文名匹配（用户手动放在 data/pet_images 里的图片）
    name = pet.get("名称", "")
    if name:
        for ext in (".jpg", ".png", ".webp", ".gif"):
            p = os.path.join(cache_dir, name + ext)
            if os.path.exists(p) and os.path.getsize(p) > 0:
                return p
    # 再按 md5 key 匹配（自动下载的缓存）
    key = _pet_cache_key(pet)
    for ext in (".jpg", ".png", ".webp", ".gif"):
        p = os.path.join(cache_dir, key + ext)
        if os.path.exists(p) and os.path.getsize(p) > 0:
            return p
    return os.path.join(cache_dir, key + ".jpg")


def _pet_booru_tags(pet):
    """灵宠 → safebooru 查询标签；半人半兽的用 1girl 前缀，纯兽类加 no_humans"""
    name = pet.get("名称", "")
    tag = None
    for key, t in PET_TAG_RULES:
        if key in name:
            tag = t
            break
    humanoid = any(m in name for m in PET_HUMANOID_MARKS)
    if tag is None:
        tag = PET_ELEMENT_TAGS.get(pet.get("五行", "无"))
        if tag is None:
            return None
        # 五行兜底多是风景/元素，配 1girl 不合适，统一按兽类处理
        return tag + " no_humans"
    return ("1girl " + tag) if humanoid else (tag + " no_humans")


def _safebooru_urls(tags, limit=40, timeout=15):
    """safebooru 标签搜索，返回 [(url, width, height), ...]"""
    url = (SAFEBOORU_API + "&limit=" + str(int(limit))
           + "&tags=" + urllib.parse.quote(tags))
    raw = _http_get_bytes_any(url, referer="https://safebooru.org/", timeout=timeout)
    if not raw:
        return []
    try:
        arr = json.loads(raw.decode("utf-8", errors="ignore"))
    except Exception:
        return []
    if not isinstance(arr, list):
        return []
    out = []
    for it in arr:
        if not isinstance(it, dict):
            continue
        u = it.get("sample_url")
        if not u and it.get("directory") and it.get("image"):
            u = "https://safebooru.org/images/{}/{}".format(it["directory"], it["image"])
        if not u:
            continue
        out.append((u, int(it.get("width") or 0), int(it.get("height") or 0)))
    return out


def get_pet_image(pet):
    """根据灵宠配图，返回本地图片路径或 None

    带本地缓存：同一灵宠只抓一次，后续直接读 data/pet_images/。
    顺序：safebooru 标签搜索（无水印）→ data/c_images 本地兜底图。
    """
    cache_file = _pet_cache_file(pet)
    if os.path.exists(cache_file) and os.path.getsize(cache_file) > 0:
        return cache_file

    # 1) safebooru：标签匹配，无水印；排除 Q 版/漫画分镜，优先大图
    tags = _pet_booru_tags(pet)
    if tags:
        items = _safebooru_urls(tags + BOORU_NEG_TAGS, limit=40)
        big = [u for u, w, h in items if w >= 1000 and h >= 700]
        pool = big or [u for u, w, h in items]
        random.shuffle(pool)
        for u in pool[:4]:
            data = _http_get_bytes_any(u, referer="https://safebooru.org/", timeout=20)
            final = _cache_image(data, cache_file) if data else None
            if final:
                return final

    # 2) 兜底：本地 data/c_images 随机图
    path = _local_c_image()
    if path:
        try:
            with open(path, "rb") as f:
                if _cache_image(f.read(), cache_file):
                    return _pet_cache_file(pet)
        except Exception:
            pass
        return path
    return None


def get_pet_image_cached(pet):
    """只取已缓存的灵宠配图，不联网（多只灵宠拼图时用，避免一串网络请求）

    返回本地缓存路径或 None。
    """
    cache_file = _pet_cache_file(pet)
    if os.path.exists(cache_file) and os.path.getsize(cache_file) > 0:
        return cache_file
    return None


# ============ BOSS 配图（按阶级共用图池，本地缓存） ============
# 阶级 1~8 对应的 safebooru 标签，视觉上逐级升级
BOSS_TIER_TAGS = {
    1: "monster no_humans",
    2: "demon no_humans",
    3: "dragon no_humans wings",
    4: "oni no_humans",
    5: "angel no_humans",
    6: "cyborg no_humans",
    7: "mecha no_humans",
    8: "cthulhu",
}
BOSS_IMAGE_POOL = 4  # 每阶级缓存 4 张轮换


def _boss_cache_dir():
    """BOSS 图片缓存目录：data/boss_images/"""
    d = os.path.join(_data_dir(), "boss_images")
    os.makedirs(d, exist_ok=True)
    return d


def _boss_grouped_image(d, name, seed_key="", slot=0):
    """取同名多图里的一张（如「巨人僵尸 (1).png」~「巨人僵尸 (18).png」）。

    同一只 BOSS（同一 seed_key）永远拿到同一张，避免「查看时一张、打死时另一张」；
    不同序号/层再按 slot 往后错开一位，所以同一只 BOSS 的第 1 只、第 3 只不会撞图。

    Args:
        d: BOSS 图片目录。
        name: BOSS 中文名。
        seed_key: 稳定种子（名称 + 日期）。
        slot: 序号或层数，用来在同一张图库里轮换起步点。

    Returns:
        图片路径；没有同名多图时返回 None。
    """
    pat = re.compile(r"^" + re.escape(name) + r"\s*[\(（\[]?\s*\d+\s*[\)）\]]?$")
    exts = (".jpg", ".jpeg", ".png", ".webp", ".gif")
    by_stem = {}
    for f in os.listdir(d):
        stem, ext = os.path.splitext(f)
        if ext.lower() not in exts or not pat.match(stem):
            continue
        p = os.path.join(d, f)
        try:
            size = os.path.getsize(p)
        except OSError:
            size = 0
        if size <= 0:
            continue
        # 同一张图常有 .png/.webp 两份副本，按文件名去重，只留体积最大的那份
        old = by_stem.get(stem)
        if old is None or size > old[0]:
            by_stem[stem] = (size, p)
    files = sorted(p for _, p in by_stem.values())
    if not files:
        return None
    digest = hashlib.sha256(f"{name}|{seed_key}".encode("utf-8")).digest()
    base = int.from_bytes(digest[:8], "big") % len(files)
    step = int(slot) if slot else 0
    return files[(base + step) % len(files)]


def get_boss_image(boss):
    """取 BOSS 配图，返回本地路径或 None

    优先按 BOSS 中文名匹配 data/boss_images/<名称>.<ext>（一 BOSS 一图）；
    同名多图（<名称> (1)、<名称> (2)…）随机取一张；
    都没有时才退回按阶级共用的图池。
    """
    d = _boss_cache_dir()
    # 世界事件的 BOSS 是「灾象名 + · + 降临者」，配图挂在降临者身上
    name = str(boss.get("原名") or boss.get("降临者") or boss.get("名称") or "")
    # 同一只 BOSS 永远用同一张图：种子取名称+日期+系统，序号/层用来在库里轮换起步点
    seed_key = "|".join(str(boss.get(k) or "") for k in ("名称", "日期", "类型"))
    try:
        slot = int(boss.get("序号") or boss.get("层") or 0)
    except (TypeError, ValueError):
        slot = 0
    # 兼容旧数据：没有「原名」字段时，去掉副本词条前缀（"狂暴-九尾妖狐" → "九尾妖狐"）
    affix = boss.get("词条")
    if not boss.get("原名") and affix and name.startswith(str(affix) + "-"):
        name = name[len(str(affix)) + 1:]
    if name:
        for ext in (".jpg", ".png", ".webp", ".gif"):
            p = os.path.join(d, name + ext)
            if os.path.exists(p) and os.path.getsize(p) > 0:
                return p
        grouped = _boss_grouped_image(d, name, seed_key, slot)
        if grouped:
            return grouped
    try:
        tier = int(boss.get("等级") or 1)
    except Exception:
        tier = 1
    tier = max(1, min(8, tier))

    slots = list(range(1, BOSS_IMAGE_POOL + 1))
    random.Random(seed_key or name).shuffle(slots)
    for slot in slots:
        for ext in (".jpg", ".png", ".webp"):
            p = os.path.join(d, f"tier{tier}_{slot}{ext}")
            if os.path.exists(p) and os.path.getsize(p) > 0:
                return p

    # 池子还没建：抓图填一个空位
    tags = BOSS_TIER_TAGS.get(tier, "monster no_humans")
    used = {os.path.splitext(f)[0] for f in os.listdir(d)}
    empty = [i for i in range(1, BOSS_IMAGE_POOL + 1) if f"tier{tier}_{i}" not in used]
    slot = random.choice(empty) if empty else random.randint(1, BOSS_IMAGE_POOL)

    items = _safebooru_urls(tags + BOORU_NEG_TAGS, limit=40)
    big = [u for u, w, h in items if w >= 1200 and h >= 800]
    pool = big or [u for u, w, h in items]
    random.shuffle(pool)
    base = os.path.join(d, f"tier{tier}_{slot}.jpg")
    for u in pool[:4]:
        data = _http_get_bytes_any(u, referer="https://safebooru.org/", timeout=20)
        final = _cache_image(data, base) if data else None
        if final:
            return final
    return _local_c_image()

