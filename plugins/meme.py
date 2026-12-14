"""作图工厂：纯 Pillow 本地生成，不依赖外部 API、不消耗额度。

奖状（`作图 奖状<1-4> <称呼> <内容>`）：
  底图取自 data/cert_bg，称呼顶格左对齐，正文另起一行空两格，
  右下角落款 + 日期，再把「穆天科技」红章歪着盖上去（字压在图下面）。
"""
from __future__ import annotations

import math
import os
import random
import tempfile
import time

from PIL import Image, ImageDraw, ImageFont

_FONT_CACHE: dict = {}

# 底图存放在 data/cert_bg（打包后由 bot.DATA_DIR 指向 exe 旁边的 data）
_CERT_BG_DIR = ""
try:
    import bot as _bot  # noqa: F401

    _CERT_BG_DIR = os.path.join(getattr(_bot, "DATA_DIR", "") or "", "cert_bg")
except Exception:  # 单独 import 自测时
    _CERT_BG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "cert_bg")

# 每张底图：正文区域、章的位置（相对宽高比例）、章的角度、落款的小偏移
# 文本统一黑色；章的位置固定不动，只把落款小字往右挪到章下面
_CERT_LAYOUT = [
    dict(body=(0.17, 0.40, 0.83, 0.66), seal=(0.795, 0.735), seal_scale=0.135,
         stamp_angle=-12, sign_dx=3, sign_dx2=-2),
    dict(body=(0.15, 0.40, 0.85, 0.68), seal=(0.80, 0.80), seal_scale=0.13,
         stamp_angle=-6, sign_dx=-3, sign_dx2=4),
    dict(body=(0.15, 0.40, 0.85, 0.68), seal=(0.83, 0.82), seal_scale=0.12,
         stamp_angle=-16, sign_dx=2, sign_dx2=-5),
    dict(body=(0.17, 0.42, 0.83, 0.68), seal=(0.82, 0.83), seal_scale=0.115,
         stamp_angle=-4, sign_dx=-4, sign_dx2=6),
]

_TEXT = (25, 25, 25)      # 正文黑
_SIGN = (35, 35, 35)      # 落款小字黑
_STAMP = (190, 46, 40)    # 印章红


def _font(size: int, bold: bool = False):
    key = (size, bold)
    hit = _FONT_CACHE.get(key)
    if hit is not None:
        return hit
    cands = ((r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc"),
             r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\msyh.ttc",
             r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\simsun.ttc",
             "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
             "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
             "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
             "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
             )
    f = ImageFont.load_default()
    for path in cands:
        try:
            f = ImageFont.truetype(path, size)
            break
        except Exception:
            continue
    _FONT_CACHE[key] = f
    return f


def _cert_font(size: int, bold: bool = False):
    """证书正文用楷体，落款/章用黑体或雅黑"""
    key = ("cert", size, bold)
    hit = _FONT_CACHE.get(key)
    if hit is not None:
        return hit
    if bold:
        cands = (r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\simhei.ttf")
    else:
        cands = (r"C:\Windows\Fonts\simkai.ttf", r"C:\Windows\Fonts\STKAITI.TTF",
                 r"C:\Windows\Fonts\simsun.ttc", r"C:\Windows\Fonts\msyh.ttc")
    f = _font(size, bold)
    for path in cands:
        try:
            f = ImageFont.truetype(path, size)
            break
        except Exception:
            continue
    _FONT_CACHE[key] = f
    return f


def _wrap(draw, text: str, font, max_w: int) -> list[str]:
    lines, cur = [], ""
    for ch in str(text):
        if ch == "\n":
            lines.append(cur)
            cur = ""
            continue
        trial = cur + ch
        if draw.textlength(trial, font=font) <= max_w:
            cur = trial
        else:
            lines.append(cur)
            cur = ch
    if cur or not lines:
        lines.append(cur)
    return lines


def _save(canvas: Image.Image) -> str:
    path = os.path.join(tempfile.gettempdir(),
                        f"000123_meme_{int(time.time() * 1000)}_{random.randint(100, 999)}.jpg")
    canvas.convert("RGB").save(path, quality=92)
    return path


def _seal(canvas: Image.Image, text: str, center, size: int, color=(200, 45, 40),
          spacing: float = 0.50, angle: float = -9):
    """红色圆印章：双环 + 五角星 + 环形公司名（字距可调，整体歪一点）"""
    box = size * 2
    layer = Image.new("RGBA", (box, box), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    c = box // 2
    d.ellipse((8, 8, box - 8, box - 8), outline=color + (225,), width=max(4, int(size * 0.055)))
    d.ellipse((int(size * 0.14), int(size * 0.14), box - int(size * 0.14), box - int(size * 0.14)),
              outline=color + (150,), width=max(2, int(size * 0.018)))
    # 五角星
    pts = []
    for i in range(10):
        r = size * 0.26 if i % 2 == 0 else size * 0.105
        ang = -math.pi / 2 + i * math.pi / 5
        pts.append((c + r * math.cos(ang), c + r * math.sin(ang)))
    d.polygon(pts, fill=color + (215,))
    # 环形文字：四个字沿上半圈排开
    fs = int(size * 0.30)
    f = _cert_font(fs, True)
    n = len(text)
    for i, ch in enumerate(text):
        ang = -math.pi / 2 + (i - (n - 1) / 2) * spacing
        r = size * 0.655
        x = c + r * math.cos(ang)
        y = c + r * math.sin(ang)
        tmp = Image.new("RGBA", (fs * 3, fs * 3), (0, 0, 0, 0))
        ImageDraw.Draw(tmp).text((fs * 1.5, fs * 1.5), ch, font=f, fill=color + (232,), anchor="mm")
        tmp = tmp.rotate(-math.degrees(ang) - 90, resample=Image.BICUBIC)
        layer.alpha_composite(tmp, (int(x - fs * 1.5), int(y - fs * 1.5)))
    # 做旧：随机抠掉几个小点
    rnd = random.Random(len(text) * 977 + size)
    for _ in range(90):
        px, py = rnd.randint(10, box - 10), rnd.randint(10, box - 10)
        if (px - c) ** 2 + (py - c) ** 2 > (size * 0.98) ** 2:
            continue
        d.ellipse((px, py, px + 2, py + 2), fill=(0, 0, 0, 0))
    layer = layer.rotate(angle, resample=Image.BICUBIC)
    canvas.paste(layer, (int(center[0] - box // 2), int(center[1] - box // 2)), layer)


def _cert_bg_path(index: int) -> str:
    return os.path.join(_CERT_BG_DIR, f"bg{index}.png")


def _sign_block(canvas, d, cfg, W, H, date_str=None):
    """右下角落款 + 日期：往右挪到章下面，再让章盖在字上面"""
    cx, cy = int(cfg["seal"][0] * W), int(cfg["seal"][1] * H)
    S = int(cfg["seal_scale"] * W)
    fs = max(18, int(W * 0.026))
    fsig = _cert_font(fs)
    date_str = date_str or time.strftime("%Y-%m-%d")
    # 两行右端不对齐、上下错开，压在章下面显得随意
    tx1 = cx + int(S * 0.30) + cfg.get("sign_dx", 0)
    tx2 = cx + int(S * 0.14) + cfg.get("sign_dx2", 0)
    d.text((tx1, cy - int(S * 0.14)), "穆天科技", font=fsig, fill=_SIGN, anchor="rm")
    d.text((tx2, cy + int(S * 0.26)), date_str, font=fsig, fill=_SIGN, anchor="rm")
    _seal(canvas, "穆天科技", (cx, cy), S, color=_STAMP, angle=cfg.get("stamp_angle", -9))


def _tpl_cert(text: str, index: int | None = None, salutation: str | None = None) -> Image.Image:
    """奖状：底图 + （称呼 +）正文 + 落款/日期 + 穆天科技红章"""
    if salutation:
        salutation = salutation.strip()
        if salutation and not salutation.endswith(("：", ":")):
            salutation += "："
    available = [i for i in range(1, len(_CERT_LAYOUT) + 1) if os.path.exists(_cert_bg_path(i))]
    if index not in available:
        index = random.choice(available) if available else 0
    if not index:
        # 底图缺失时退化成一张素色证书，别让指令直接报错
        W, H = 1000, 700
        canvas = Image.new("RGB", (W, H), (252, 248, 240))
        d = ImageDraw.Draw(canvas)
        d.rectangle((28, 28, W - 28, H - 28), outline=(190, 62, 50), width=6)
        d.text((W // 2, 90), "奖　状", font=_cert_font(64, True), fill=(176, 56, 46), anchor="ma")
        f = _cert_font(44, True)
        y = 240
        if salutation:
            d.text((120, y), salutation, font=f, fill=_TEXT, anchor="la")
            y += 60
        for line in _wrap(d, ("　　" if salutation else "") + text, f, W - 240):
            d.text((120 if salutation else W // 2, y), line, font=f,
                   fill=_TEXT, anchor="la" if salutation else "ma")
            y += 62
        d.text((150, H - 130), "穆天科技", font=_cert_font(26, True), fill=(150, 118, 96))
        d.text((150, H - 94), time.strftime("%Y-%m-%d"), font=_cert_font(24), fill=(160, 132, 110))
        _seal(canvas, "穆天科技", (W - 200, H - 170), 130)
        return canvas

    cfg = _CERT_LAYOUT[index - 1]
    canvas = Image.open(_cert_bg_path(index)).convert("RGB")
    W, H = canvas.size
    d = ImageDraw.Draw(canvas)

    x0, y0, x1, y1 = (int(cfg["body"][0] * W), int(cfg["body"][1] * H),
                      int(cfg["body"][2] * W), int(cfg["body"][3] * H))
    bw, bh = x1 - x0, y1 - y0

    if salutation:
        # 称呼顶格左对齐；正文另起一行，开头空两格
        size = int(min(W, H) * 0.065)
        while size > 22:
            f = _cert_font(size)
            lines = _wrap(d, "　　" + text, f, bw)
            lh = int(size * 1.55)
            total = (1 + len(lines)) * lh
            if (len(lines) <= 4 and total <= bh
                    and d.textlength(salutation, font=f) <= bw):
                break
            size -= 2
        f = _cert_font(size)
        lines = _wrap(d, "　　" + text, f, bw)
        lh = int(size * 1.55)
        yy = y0 + max(0, (bh - (1 + len(lines)) * lh) // 2)
        d.text((x0, yy), salutation, font=f, fill=_TEXT, anchor="la")
        yy += lh
        for line in lines:
            d.text((x0, yy), line, font=f, fill=_TEXT, anchor="la")
            yy += lh
    else:
        # 简版：正文居中
        size = int(min(W, H) * 0.075)
        f = _cert_font(size)
        lines = _wrap(d, text, f, bw)
        while size > 22:
            f = _cert_font(size)
            lines = _wrap(d, text, f, bw)
            lh = int(size * 1.45)
            if len(lines) <= 3 and len(lines) * lh <= bh:
                break
            size -= 2
        lh = int(size * 1.45)
        yy = y0 + (bh - len(lines) * lh) // 2
        for line in lines:
            d.text(((x0 + x1) // 2, yy), line, font=f, fill=_TEXT, anchor="ma")
            yy += lh

    _sign_block(canvas, d, cfg, W, H)
    return canvas


TEMPLATES = {
    "奖状": _tpl_cert,
    "奖状1": _tpl_cert,
    "奖状2": _tpl_cert,
    "奖状3": _tpl_cert,
    "奖状4": _tpl_cert,
}


def render(template: str, text: str, salutation: str | None = None) -> str:
    fn = TEMPLATES.get(template) or _tpl_cert
    body = (text or "").strip()[:160] or "……"
    try:
        idx = int(template.replace("奖状", "") or 0) if template.startswith("奖状") else None
    except ValueError:
        idx = None
    if fn is _tpl_cert:
        return _save(fn(body, idx, (salutation or "").strip()[:40] or None))
    return _save(fn(body))


# ============ 指令 ============
try:
    from bot import *  # noqa: F401,F403

    @zz_command(r"^作图\s*(奖状[1-4]?)\s+(\S+)\s+(.+)$")
    async def cert_make(ctx):
        tpl = ctx.match.group(1).strip()
        who = ctx.match.group(2).strip()
        body = ctx.match.group(3).strip()
        try:
            path = render(tpl, body, salutation=who)
        except Exception as e:  # noqa: BLE001
            return [{"type": "text", "data": {"text": f"作图失败：{type(e).__name__}: {e}"}}]
        return [{"type": "image", "data": {"file": "file:///" + path.replace("\\", "/")}}]

    @zz_command(r"^做图\s*(奖状[1-4]?)\s+(.+)$")
    async def cert_make_simple(ctx):
        tpl = ctx.match.group(1).strip()
        body = ctx.match.group(2).strip()
        try:
            path = render(tpl, body)
        except Exception as e:  # noqa: BLE001
            return [{"type": "text", "data": {"text": f"做图失败：{type(e).__name__}: {e}"}}]
        return [{"type": "image", "data": {"file": "file:///" + path.replace("\\", "/")}}]

except Exception:  # 单独 import 时跳过注册
    pass
