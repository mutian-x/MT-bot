# -*- coding: utf-8 -*-
"""整点报时卡片渲染

把日期/时间/问候/配图合成一张竖版卡片图，替代纯文字消息。
发图前会先渲染到 data/temp/chime_card_*.png；任何异常都返回 None，
调用方回退成普通图文消息。
"""
import os
import random
import re
import tempfile
import time

from datetime import datetime

try:
    from PIL import Image, ImageDraw, ImageFont, ImageFilter
except Exception:  # pragma: no cover
    Image = None
    ImageDraw = None
    ImageFont = None
    ImageFilter = None

W = 720            # 卡片宽度
PAD = 26           # 外边距
IMG_W = W - PAD * 2 - 28
IMG_H_MIN = 280    # 配图高度下限（极宽图）
IMG_H_MAX = 540    # 配图高度上限（竖图）

FONT_DIR = r"C:\Windows\Fonts"


def _first_existing(*paths):
    """挑第一个真实存在的字体文件；都不在就返回第一个，交给上层回退。"""
    for _p in paths:
        try:
            if _p and os.path.exists(_p):
                return _p
        except Exception:
            continue
    return paths[0] if paths else ""


# 非 Windows（安卓容器/服务器）退到系统已装的中文字体，避免中文渲成方块
_CN_FALLBACKS = (
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)

F_CN = _first_existing(os.path.join(FONT_DIR, "msyh.ttc"), *_CN_FALLBACKS)
F_CN_BD = _first_existing(os.path.join(FONT_DIR, "msyhbd.ttc"),
                          "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
                          *_CN_FALLBACKS)
F_EMOJI = _first_existing(os.path.join(FONT_DIR, "seguiemj.ttf"),
                          "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
                          F_CN)
F_FALLBACK = _first_existing(os.path.join(FONT_DIR, "simhei.ttf"), F_CN)

GOLD = (232, 195, 122)
GOLD_DIM = (186, 155, 96)
TEXT_MAIN = (238, 241, 250)
TEXT_SUB = (172, 180, 205)
TEXT_FOOT = (150, 160, 186)

# 冷色背景风格，每次渲染随机选一种
PALETTES = [
    {"name": "深海蓝", "bg": ((14, 20, 42), (28, 52, 96)), "card": (20, 28, 54, 235)},
    {"name": "青碧", "bg": ((10, 30, 42), (20, 64, 78)), "card": (14, 36, 48, 235)},
    {"name": "静谧紫", "bg": ((22, 18, 46), (54, 34, 88)), "card": (28, 24, 54, 235)},
    {"name": "石墨灰蓝", "bg": ((22, 28, 42), (46, 56, 80)), "card": (30, 36, 52, 235)},
    {"name": "墨绿", "bg": ((12, 28, 32), (26, 58, 56)), "card": (16, 36, 40, 235)},
]

_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")


def _font(path, size):
    for p in (path, F_CN, F_FALLBACK):
        try:
            return ImageFont.truetype(p, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _text_w(text, font, emoji_font=None):
    total = 0
    for ch in text:
        f = emoji_font if (emoji_font and _EMOJI_RE.match(ch)) else font
        try:
            total += f.getlength(ch)
        except Exception:
            total += font.getlength(ch)
    return total


def _draw_rich(draw, x, y, text, font, fill, emoji_font=None):
    """逐字绘制，emoji 用彩色字体，中文用雅黑"""
    for ch in text:
        use_emoji = bool(emoji_font and _EMOJI_RE.match(ch))
        f = emoji_font if use_emoji else font
        if use_emoji:
            try:
                draw.text((x, y - 2), ch, font=f, embedded_color=True)
            except Exception:
                draw.text((x, y), ch, font=font, fill=fill)
        else:
            draw.text((x, y), ch, font=font, fill=fill)
        try:
            x += f.getlength(ch)
        except Exception:
            x += font.getlength(ch)
    return x


def _draw_center(draw, y, text, font, fill, emoji_font=None):
    w = _text_w(text, font, emoji_font)
    _draw_rich(draw, (W - w) / 2, y, text, font, fill, emoji_font)
    return y


def _strip_emoji(text):
    return _EMOJI_RE.sub("", text).strip()


def _cover(img, w, h):
    """等比缩放后居中裁剪"""
    iw, ih = img.size
    scale = max(w / iw, h / ih)
    nw, nh = max(1, int(iw * scale)), max(1, int(ih * scale))
    img = img.resize((nw, nh), Image.LANCZOS)
    left = (nw - w) // 2
    top = (nh - h) // 2
    return img.crop((left, top, left + w, top + h))


def _fit_fill(img, w, h):
    """等比完整显示，空白处用自身模糊图填充（竖图不裁边）"""
    bg = _cover(img, w, h).filter(ImageFilter.GaussianBlur(22))
    iw, ih = img.size
    scale = min(w / iw, h / ih)
    fw, fh = max(1, int(iw * scale)), max(1, int(ih * scale))
    fg = img.resize((fw, fh), Image.LANCZOS)
    bg.paste(fg, ((w - fw) // 2, (h - fh) // 2))
    return bg


def _gradient(size, top_color, bottom_color):
    w, h = size
    base = Image.new("RGB", (1, h))
    dr = ImageDraw.Draw(base)
    for y in range(h):
        t = y / max(1, h - 1)
        dr.point(
            (0, y),
            fill=tuple(int(top_color[i] + (bottom_color[i] - top_color[i]) * t)
                       for i in range(3)))
    return base.resize((w, h))


def _cleanup_temp(out_dir, hours=24):
    """清掉 24 小时前的临时图，避免报时卡片越积越多"""
    try:
        now = time.time()
        for name in os.listdir(out_dir):
            if not name.endswith(".png"):
                continue
            p = os.path.join(out_dir, name)
            try:
                if now - os.path.getmtime(p) > hours * 3600:
                    os.remove(p)
            except Exception:
                pass
    except Exception:
        pass


def render_chime_card(date_str, time_str, greet, fest_text, image_path=None,
                      footer="愿这一刻的你，正在做喜欢的事", palette=None):
    """渲染卡片，返回本地图片路径；失败返回 None

    palette 传 None 时随机选一种冷色风格；也可传 PALETTES 里的一项固定风格。
    """
    if Image is None:
        return None
    # 统一走「金框 + 满幅图 + 当日进度」版式；竖图把配图区压矮一点，减少裁切
    aspect = 0.0
    if image_path and os.path.exists(image_path):
        try:
            with Image.open(image_path) as probe:
                pw, ph = probe.size
            aspect = ph / max(1, pw)
        except Exception:
            aspect = 0.0
    if image_path:
        try:
            path = _render_hour_card(date_str, time_str, greet, fest_text,
                                     image_path=image_path, footer=footer,
                                     art_h=470 if aspect >= 1.35 else 560)
            if path:
                return path
        except Exception:
            pass
    try:
        # 配图按原始宽高比决定显示高度，避免竖图被裁成一条
        src_img = None
        disp_h = 0
        if image_path and os.path.exists(image_path):
            try:
                src_img = Image.open(image_path)
                iw, ih = src_img.size
                disp_h = int(max(IMG_H_MIN,
                                 min(IMG_H_MAX, IMG_W * ih / max(1, iw))))
            except Exception:
                src_img = None
        has_img = src_img is not None
        pal = palette or random.choice(PALETTES)

        # —— 先算高度 ——
        Y_TITLE = PAD + 26
        Y_LINE = Y_TITLE + 54
        Y_DATE = Y_LINE + 26
        Y_TIME = Y_DATE + 42
        Y_IMG = Y_TIME + 84
        Y_GREET = Y_IMG + ((disp_h + 26) if has_img else 0)
        Y_FEST = Y_GREET + 46
        Y_FOOT = Y_FEST + (40 if fest_text else 0) + 18
        img_h = Y_FOOT + 30 + PAD

        canvas = _gradient((W, img_h), pal["bg"][0], pal["bg"][1]).convert("RGBA")
        draw = ImageDraw.Draw(canvas)

        # 外层卡片
        card = Image.new("RGBA", (W - PAD * 2, img_h - PAD * 2), (0, 0, 0, 0))
        ImageDraw.Draw(card).rounded_rectangle(
            (0, 0, card.width - 1, card.height - 1), radius=24,
            fill=pal["card"], outline=(120, 100, 66, 255), width=2)
        canvas.alpha_composite(card, (PAD, PAD))

        f_emoji_s = _font(F_EMOJI, 20)

        # 标题
        f_title = _font(F_CN_BD, 40)
        tw = _text_w("整点报时", f_title)
        draw.text(((W - tw) / 2, Y_TITLE), "整点报时", font=f_title, fill=GOLD)

        # 装饰线
        draw.line((W / 2 - 90, Y_LINE + 6, W / 2 + 90, Y_LINE + 6),
                  fill=(96, 86, 66), width=2)
        draw.ellipse((W / 2 - 4, Y_LINE + 2, W / 2 + 4, Y_LINE + 10), fill=GOLD_DIM)

        # 日期
        f_date = _font(F_CN, 23)
        _draw_center(draw, Y_DATE, date_str, f_date, TEXT_SUB, f_emoji_s)

        # 时间（大字）
        f_time = _font(F_CN_BD, 62)
        _draw_center(draw, Y_TIME, time_str, f_time, GOLD)

        # 配图
        if has_img:
            try:
                rgb = src_img.convert("RGB")
                iw, ih = rgb.size
                if ih > iw * 1.05:          # 竖图：完整显示 + 模糊填充
                    src = _fit_fill(rgb, IMG_W, disp_h)
                else:                        # 横图：轻微裁剪铺满
                    src = _cover(rgb, IMG_W, disp_h)
                mask = Image.new("L", (IMG_W, disp_h), 0)
                ImageDraw.Draw(mask).rounded_rectangle(
                    (0, 0, IMG_W - 1, disp_h - 1), radius=18, fill=255)
                canvas.paste(src, ((W - IMG_W) // 2, Y_IMG), mask)
                draw.rounded_rectangle(
                    ((W - IMG_W) // 2, Y_IMG, (W + IMG_W) // 2, Y_IMG + disp_h),
                    radius=18, outline=(110, 96, 70), width=2)
            except Exception:
                pass

        # 问候 / 节日
        f_greet = _font(F_CN, 26)
        _draw_center(draw, Y_GREET, greet, f_greet, TEXT_MAIN, _font(F_EMOJI, 24))
        if fest_text:
            f_fest = _font(F_CN, 21)
            _draw_center(draw, Y_FEST, fest_text, f_fest, TEXT_SUB, f_emoji_s)

        # 底部
        _draw_center(draw, Y_FOOT, footer, _font(F_CN, 18), TEXT_FOOT)

        out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               "data", "temp")
        os.makedirs(out_dir, exist_ok=True)
        fd, path = tempfile.mkstemp(suffix=".png", dir=out_dir)
        os.close(fd)
        canvas.convert("RGB").save(path, "PNG")
        _cleanup_temp(out_dir)
        return path
    except Exception:
        return None


def _hour_of(time_str):
    """从 "21:00" 这类时间串里取小时，取不到返回 -1。"""
    try:
        return int(str(time_str).split(":")[0])
    except Exception:
        return -1


def _render_wide_card(date_str, time_str, greet, fest_text, image_path=None,
                      footer="愿这一刻的你，正在做喜欢的事", art_h=560):
    """宽/方图版报时卡：金框 + 满幅配图 + 当日进度条。"""
    W, H = 860, art_h + 680
    ink = (14, 18, 30)
    gold = (222, 188, 124)

    canvas = Image.new("RGB", (W, H), ink)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((30, 30, W - 30, H - 30), outline=gold, width=2)
    draw.rectangle((38, 38, W - 38, H - 38), outline=(120, 100, 66), width=1)

    pad = 60
    art_w = W - pad * 2
    art = None
    if image_path and os.path.exists(image_path):
        try:
            with Image.open(image_path) as im:
                art = _cover(im.convert("RGB"), art_w, art_h)
        except Exception:
            art = None
    if art is None:
        art = Image.new("RGB", (art_w, art_h), (26, 30, 44))

    mask = Image.new("L", (art_w, art_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, art_w, art_h), radius=18, fill=255)
    canvas.paste(art, (pad, 120), mask)
    draw.rounded_rectangle((pad, 120, pad + art_w, 120 + art_h), radius=18,
                           outline=(150, 126, 82), width=2)

    # 图上的时间：先压一层渐变，白字才稳
    veil = Image.new("RGBA", (art_w, art_h), (0, 0, 0, 0))
    vd = ImageDraw.Draw(veil)
    for y in range(art_h):
        alpha = int(70 * (1 - abs(y - art_h * 0.52) / (art_h * 0.52)) ** 1.2)
        vd.line((0, y, art_w, y), fill=(8, 10, 18, max(0, alpha)))
    canvas.paste(Image.alpha_composite(canvas.crop((pad, 120, pad + art_w, 120 + art_h))
                                       .convert("RGBA"), veil).convert("RGB"), (pad, 120))
    draw = ImageDraw.Draw(canvas)

    title_font = _font(F_CN, 30)
    draw.text((W // 2, 120 + 168), "整 点 报 时", font=title_font, fill=gold,
              anchor="ma", stroke_width=2, stroke_fill=(10, 12, 20, 190))
    _draw_center(draw, 120 + 236, time_str, _font(F_CN_BD, 140), (250, 248, 242))
    draw.text((W // 2, 120 + 410), date_str, font=_font(F_CN, 26), fill=(236, 232, 226),
              anchor="ma", stroke_width=2, stroke_fill=(10, 12, 20, 170))

    # 当日进度
    hour = _hour_of(time_str)
    y = 120 + art_h + 44
    draw.text((pad, y), "今日进度", font=_font(F_CN, 22), fill=(176, 180, 196))
    if hour >= 0:
        passed = max(0, min(18, hour - 6))
        draw.text((W - pad, y), f"已过 {passed} / 18 小时", font=_font(F_CN, 22),
                  fill=gold, anchor="ra")
    bar_y = y + 44
    draw.rounded_rectangle((pad, bar_y, W - pad, bar_y + 10), radius=5, fill=(52, 56, 72))
    if hour >= 0:
        filled = int((W - pad * 2) * max(0.0, min(1.0, (hour - 6) / 18)))
        if filled > 0:
            draw.rounded_rectangle((pad, bar_y, pad + filled, bar_y + 10), radius=5, fill=gold)
    for tick in range(6, 25, 3):
        tx = pad + int((W - pad * 2) * (tick - 6) / 18)
        draw.line((tx, bar_y + 14, tx, bar_y + 22), fill=(80, 84, 100), width=2)
        draw.text((tx, bar_y + 26), str(tick), font=_font(F_CN, 18),
                  fill=(132, 136, 152), anchor="ma")

    _draw_center(draw, bar_y + 108, greet, _font(F_CN_BD, 32), (246, 244, 238))
    if fest_text:
        py = bar_y + 156
        pill = _font(F_CN, 23)
        pw = draw.textlength(fest_text, font=pill) + 56
        draw.rounded_rectangle((W // 2 - pw // 2, py, W // 2 + pw // 2, py + 56),
                               radius=28, fill=(34, 38, 52), outline=(120, 100, 66), width=1)
        _draw_center(draw, py + 14, fest_text, pill, (236, 232, 224))
    _draw_center(draw, H - 148, footer, _font(F_CN, 21), (176, 180, 196))
    _draw_center(draw, H - 104, "小穆 · 整点报时", _font(F_CN, 19), (150, 128, 84))

    out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "data", "temp")
    os.makedirs(out_dir, exist_ok=True)
    fd, path = tempfile.mkstemp(suffix=".png", dir=out_dir)
    os.close(fd)
    canvas.save(path, "PNG")
    _cleanup_temp(out_dir)
    return path


def _center_text(draw, y, text, font, fill, width=860, stroke=0, stroke_fill=None):
    """按实际包围盒把一行字水平居中，避免中英混排时偏左。"""
    box = draw.textbbox((0, 0), text, font=font, stroke_width=stroke)
    x = (width - (box[2] - box[0])) / 2 - box[0]
    draw.text((x, y), text, font=font, fill=fill,
              stroke_width=stroke, stroke_fill=stroke_fill)


def _render_hour_card(date_str, time_str, greet, fest_text, image_path=None,
                      footer="愿这一刻的你，正在做喜欢的事", art_h=560):
    """整点报时卡：金框 + 配图 + 图内时间 + 当日进度，文字全部按包围盒居中。"""
    W = 860
    pad = 60
    art_w = W - pad * 2
    img_y = 116
    body_top = img_y + art_h + 40
    H = body_top + 500

    canvas = Image.new("RGB", (W, H), (14, 18, 30))
    draw = ImageDraw.Draw(canvas)
    gold = (222, 188, 124)
    draw.rectangle((30, 30, W - 30, H - 30), outline=gold, width=2)
    draw.rectangle((38, 38, W - 38, H - 38), outline=(120, 100, 66), width=1)

    art = None
    if image_path and os.path.exists(image_path):
        try:
            with Image.open(image_path) as im:
                art = _cover(im.convert("RGB"), art_w, art_h)
        except Exception:
            art = None
    if art is None:
        art = Image.new("RGB", (art_w, art_h), (26, 30, 44))

    mask = Image.new("L", (art_w, art_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, art_w, art_h), radius=18, fill=255)
    canvas.paste(art, (pad, img_y), mask)
    draw.rounded_rectangle((pad, img_y, pad + art_w, img_y + art_h), radius=18,
                           outline=(150, 126, 82), width=2)

    # 图内下半部压暗，时间与日期才能看清
    scrim = Image.new("RGBA", (art_w, art_h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(scrim)
    for y in range(art_h):
        t = max(0.0, (y - art_h * 0.30) / (art_h * 0.70))
        sd.line((0, y, art_w, y), fill=(8, 10, 18, int(190 * t ** 1.4)))
    region = canvas.crop((pad, img_y, pad + art_w, img_y + art_h)).convert("RGBA")
    canvas.paste(Image.alpha_composite(region, scrim).convert("RGB"), (pad, img_y))
    draw = ImageDraw.Draw(canvas)

    time_font = _font(F_CN_BD, 128)
    date_font = _font(F_CN, 26)
    time_y = img_y + int(art_h * 0.50)
    _center_text(draw, time_y, time_str, time_font, (255, 253, 248), W,
                 stroke=3, stroke_fill=(6, 8, 14))
    _center_text(draw, time_y + 152, date_str, date_font, (238, 234, 228), W,
                 stroke=2, stroke_fill=(6, 8, 14))

    # 图下：标题 + 短分隔
    y = body_top
    _center_text(draw, y, "整 点 报 时", _font(F_CN, 30), gold, W)
    draw.line((W // 2 - 34, y + 46, W // 2 + 34, y + 46), fill=(150, 126, 82), width=2)

    # 当日进度
    y += 78
    draw.text((pad, y), "今日进度", font=_font(F_CN, 22), fill=(176, 180, 196))
    hour = _hour_of(time_str)
    if hour >= 0:
        passed = max(0, min(18, hour - 6))
        draw.text((W - pad, y), f"已过 {passed} / 18 小时", font=_font(F_CN, 22),
                  fill=gold, anchor="ra")
    bar_y = y + 44
    draw.rounded_rectangle((pad, bar_y, W - pad, bar_y + 10), radius=5, fill=(52, 56, 72))
    if hour >= 0:
        filled = int((W - pad * 2) * max(0.0, min(1.0, (hour - 6) / 18)))
        if filled > 0:
            draw.rounded_rectangle((pad, bar_y, pad + filled, bar_y + 10), radius=5, fill=gold)
    for tick in range(6, 25, 3):
        tx = pad + int((W - pad * 2) * (tick - 6) / 18)
        draw.line((tx, bar_y + 14, tx, bar_y + 22), fill=(80, 84, 100), width=2)
        draw.text((tx, bar_y + 26), str(tick), font=_font(F_CN, 18),
                  fill=(132, 136, 152), anchor="ma")

    y = bar_y + 96
    _center_text(draw, y, greet, _font(F_CN_BD, 32), (246, 244, 238), W)

    if fest_text:
        pf = _font(F_CN, 23)
        box = draw.textbbox((0, 0), fest_text, font=pf)
        pw = (box[2] - box[0]) + 72
        py = y + 58
        draw.rounded_rectangle((W // 2 - pw // 2, py, W // 2 + pw // 2, py + 56),
                               radius=28, fill=(32, 36, 50), outline=(120, 100, 66), width=1)
        _center_text(draw, py + 13, fest_text, pf, (238, 234, 226), W)

    _center_text(draw, H - 132, footer, _font(F_CN, 21), (176, 180, 196), W)
    _center_text(draw, H - 92, "小穆 · 整点报时", _font(F_CN, 19), (150, 128, 84), W)

    out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "data", "temp")
    os.makedirs(out_dir, exist_ok=True)
    fd, path = tempfile.mkstemp(suffix=".png", dir=out_dir)
    os.close(fd)
    canvas.save(path, "PNG")
    _cleanup_temp(out_dir)
    return path


def render_from_text(text_msg, image_path=None, footer="愿这一刻的你，正在做喜欢的事"):
    """从报时纯文本解析出各段再渲染；解析失败返回 None"""
    try:
        parts = [p.strip() for p in text_msg.split("\n") if p.strip()]
        date_line = time_line = greet = fest = ""
        for p in parts:
            if p.startswith("📅"):
                date_line = _strip_emoji(p)
            elif p.startswith("🕗"):
                time_line = _strip_emoji(p).replace("北京时间", "").strip()
            elif p.startswith("🌏"):
                greet = _strip_emoji(p)
            elif p.startswith("🍀") or p.startswith("🎉"):
                fest = _strip_emoji(p)
        if not date_line or not time_line:
            return None
        return render_chime_card(date_line, time_line, _strip_emoji(greet),
                                 _strip_emoji(fest),
                                 image_path=image_path, footer=footer)
    except Exception:
        return None
