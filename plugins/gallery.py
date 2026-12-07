# -*- coding: utf-8 -*-
"""本地图库（data/c_images）索引、选图与主题色提取。

签到 / 运势 / 报时三个海报共用：按长宽比挑图、按 hash 稳定选图、
最近用过的图进小黑屋，避免连着两天同一张。
"""
import hashlib
import json
import os
import time

import bot

LIB_DIR = os.path.join(bot.DATA_DIR, "c_images")
RECENT_PATH = os.path.join(bot.DATA_DIR, "gallery_recent.json")
INDEX_PATH = os.path.join(bot.DATA_DIR, "gallery_index.json")
TALL_RATIO = 1.3
WIDE_RATIO = 0.85
_RECENT_KEEP = 14          # 每档最近多少张不重复
_RECENT_MAX = 120          # 文件里最多留多少条

_INDEX = None
_RECENT = None
_DIR_SIG = None


def _load_index_cache():
    """读取上次扫描结果（文件名 → mtime/尺寸/主色），避免每次重启都全量解码。"""
    try:
        with open(INDEX_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _scan():
    """扫描图库，返回 [(path, w, h, aspect, rgb)]。

    复用 `data/gallery_index.json`：只对新增/改动过的文件解码，
    且 JPEG 用 `draft` 缩略解码，避免 4K 图拖慢首次启动。
    """
    from PIL import Image

    cache = _load_index_cache()
    items = []
    fresh = {}
    try:
        names = sorted(os.listdir(LIB_DIR))
    except OSError:
        return items
    for name in names:
        path = os.path.join(LIB_DIR, name)
        if not os.path.isfile(path):
            continue
        try:
            stat = os.stat(path)
        except OSError:
            continue
        hit = cache.get(name)
        if (
            isinstance(hit, dict)
            and hit.get("m") == stat.st_mtime
            and hit.get("s") == stat.st_size
            and hit.get("w")
            and hit.get("h")
        ):
            width, height = int(hit["w"]), int(hit["h"])
            rgb = tuple(hit.get("rgb") or (226, 190, 120))
        else:
            try:
                with Image.open(path) as im:
                    # 只读文件头拿尺寸（不decode像素），冷启动也只要几十毫秒
                    width, height = im.size
            except Exception:
                continue
            # 主色按需再算：海报现在用固定配色，采样只在缓存里没有留底时给个默认值
            rgb = tuple(hit.get("rgb") or (226, 190, 120)) if isinstance(hit, dict) \
                else (226, 190, 120)
        items.append((path, width, height, height / max(1, width), rgb))
        fresh[name] = {"m": stat.st_mtime, "s": stat.st_size,
                       "w": width, "h": height, "rgb": list(rgb)}
    try:
        with open(INDEX_PATH, "w", encoding="utf-8") as fh:
            json.dump(fresh, fh, ensure_ascii=False)
    except OSError:
        pass
    return items


def _dir_sig():
    """目录签名（mtime + 文件数）：运行中往 c_images 加图也能被发现。"""
    try:
        names = os.listdir(LIB_DIR)
        mtime = os.stat(LIB_DIR).st_mtime
    except OSError:
        return None
    return (mtime, len(names))


def index():
    """返回图库索引（目录有变化就重扫，保证新增图片也会被用到）。"""
    global _INDEX, _DIR_SIG
    sig = _dir_sig()
    if _INDEX is None or sig != _DIR_SIG:
        _INDEX = _scan()
        _DIR_SIG = sig
    return _INDEX


def _load_recent():
    global _RECENT
    if _RECENT is None:
        try:
            with open(RECENT_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            _RECENT = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            _RECENT = {}
    return _RECENT


def _save_recent():
    data = _load_recent()
    for key in list(data):
        items = data[key]
        if isinstance(items, list) and len(items) > _RECENT_KEEP:
            data[key] = items[-_RECENT_KEEP:]
    try:
        with open(RECENT_PATH, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass


def _pick_from(pool, bucket, seed):
    """按 hash 从池子里挑一张，躲开最近用过的。"""
    if not pool:
        return None
    order = int(hashlib.md5(seed.encode("utf-8")).hexdigest(), 16) % len(pool)
    recent = _load_recent().get(bucket) or []
    for offset in range(len(pool)):
        item = pool[(order + offset) % len(pool)]
        if item[0] not in recent:
            return item
    return pool[order]


def _merged_pool(allow=("tall", "square", "wide")):
    """按允许的档位合并图池（避免只用到某一档，导致看图总觉得只有那几张）"""
    items = index()
    if not items:
        return []

    def bucket_of(aspect):
        if aspect >= TALL_RATIO:
            return "tall"
        if aspect < WIDE_RATIO:
            return "wide"
        return "square"

    pools = {"tall": [], "square": [], "wide": []}
    for item in items:
        pools[bucket_of(item[3])].append(item)

    merged = []
    for name in ("tall", "square", "wide"):
        if name in allow:
            merged.extend(pools[name])
    return merged or list(items)


def pick_fixed(seed, allow=("tall", "square", "wide")):
    """按 seed 稳定选图：同一个 seed 永远同一张（每日固定背景用），不记录最近使用。

    Returns:
        (path, aspect, rgb) 或 None。
    """
    pool = _merged_pool(allow)
    if not pool:
        return None
    order = int(hashlib.md5(str(seed).encode("utf-8")).hexdigest(), 16) % len(pool)
    chosen = pool[order]
    return chosen[0], chosen[3], chosen[4]


def pick(seed, allow=("tall", "square", "wide")):
    """按档位挑一张图。

    Args:
        seed: 稳定性种子，随便给个字符串（例如「日期|用户」）。
        allow: 允许的档位组合。

    Returns:
        (path, aspect, rgb) 或 None。
    """
    items = index()
    if not items:
        return None
    merged = _merged_pool(allow)
    chosen = _pick_from(merged, "mix", seed)
    if chosen is None:
        return None

    bucket = "mix"
    recent = _load_recent()
    used = recent.setdefault(bucket, [])
    used.append(chosen[0])
    if len(used) > _RECENT_KEEP:
        del used[:-_RECENT_KEEP]
    if len(recent) > _RECENT_MAX:
        for key in sorted(recent, key=lambda k: len(recent[k]))[:20]:
            recent.pop(key, None)
    _save_recent()
    return chosen[0], chosen[3], chosen[4]


def theme_from_index(path):
    """从索引里取图片主色。"""
    for item in index():
        if item[0] == path:
            return item[4]
    return (226, 190, 120)


def daily_seed(day, user_key=""):
    """生成本地选图种子。"""
    return f"{day}|{user_key}|{time.strftime('%Y%m%d')}"
