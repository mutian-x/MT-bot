# -*- coding: utf-8 -*-
"""卡片渲染（从 AstrBot 插件搬过来的）：只依赖 Pillow，插件不再出图。

000123 在发消息前调用 :func:`cards.materialize`，把「卡片数据」就地换成
渲染好的本地图片，插件那头只做转发。
"""

import io
import logging
import math
import os
import random
import re
import tempfile
import time

from PIL import Image, ImageDraw, ImageFont

logger = logging.getLogger("000123.cards")


_INLINE_AT_RE = re.compile(
    r'<@!?([A-Za-z0-9_\-]+)>|<qqbot-at-user\s+id="([^"]+)"\s*/>'
)


_AT_MARKUP_RE = re.compile(r'<qqbot-at-user id="[^"]+" />|<qqbot-at-everyone />')


_QQ_SYMBOL_RE = re.compile(r"<\$[^>]*>")


def _is_permission_denied(err: Exception) -> bool:
    """应用未开通白名单接口时官方返回 11253。"""
    text = str(err)
    return "11253" in text or "无接口访问权限" in text


_CQ_ESCAPE = str.maketrans({"&": "&amp;", "[": "&#91;", "]": "&#93;", ",": "&#44;"})


_CQ_UNESCAPE = {"&amp;": "&", "&#91;": "[", "&#93;": "]", "&#44;": ","}


_CQ_PATTERN = re.compile(r"\[CQ:([A-Za-z0-9_.-]+)((?:,[^\]]*)?)\]")


def _normalize_source(source: str) -> str:
    if source.startswith("file:///"):
        return source[8:]
    if source.startswith("file://"):
        return source[7:]
    return source


_CARD_WIDTH = 760


_CARD_PAD = 26


_CARD_FONTS = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\msyhbd.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)


_CARD_EMOJI_FONTS = (
    r"C:\Windows\Fonts\seguiemj.ttf",
    "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf",
    "/System/Library/Fonts/Apple Color Emoji.ttc",
)


_CARD_SYMBOL_FONTS = (
    r"C:\Windows\Fonts\seguisym.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/Apple Symbols.ttf",
)


_PROBE_CHAR = "\U0010fffd"


_FONT_CACHE: dict = {}


def _load_card_font(size: int, candidates=_CARD_FONTS):
    """在候选列表里挑第一个可用的字体，找不到就退回 PIL 自带字体。

    Args:
        size: 字号（像素）。
        candidates: 字体文件路径，按优先级排列。

    Returns:
        PIL 的 FreeTypeFont 或默认位图字体。
    """
    from PIL import ImageFont

    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
    return ImageFont.load_default(size)


def _is_emoji(ch: str) -> bool:
    """判断字符是否属于 emoji 区段（这些字符优先用彩色 emoji 字体画）。"""
    cp = ord(ch)
    return (
        0x1F000 <= cp <= 0x1FAFF
        or 0x2600 <= cp <= 0x27BF
        or 0x2B00 <= cp <= 0x2BFF
        or 0x2300 <= cp <= 0x23FF
        or 0x25A0 <= cp <= 0x25FF
        or cp in (0x2190, 0x21A9, 0x21AA, 0x3030, 0x303D, 0x3297, 0x3299)
    )


def _has_glyph(font, ch: str) -> bool:
    """判断字体里有没有该字符的字形；缺字时 FreeType 会画 .notdef 方框。

    Args:
        font: PIL 字体对象。
        ch: 单个字符。

    Returns:
        有字形返回 True；字体无法探测时按有字形处理。
    """
    from PIL import Image

    try:
        mask = font.getmask(ch)
        if mask.size == (0, 0):
            return False
        data = Image.Image()._new(mask).tobytes()
        probe = font.getmask(_PROBE_CHAR)
        if probe.size == (0, 0):
            return True
        return data != Image.Image()._new(probe).tobytes()
    except Exception:
        return True


# 卡片里能安全渲染的符号：GB2312/GBK 基础区，wqy 等中文字体都有字形。
# 这些字符本身就在 emoji 区段里，但不能替换，否则反而破坏版式。
_CARD_SAFE_SYMBOLS = set("★☆●○◆◇■□▲△▼▽※♪♫→←↑↓")

# 缺 emoji 字体时的等价几何符号：保留「这是哪一类」的语义，且任何字体都画得出来。
_CARD_EMOJI_MAP = {
    # 火 / 星光 / 庆祝 / 荣耀 → 实心星
    "🔥": "★", "✨": "★", "🌟": "★", "🌠": "★", "💥": "★", "⚡": "★",
    "🎉": "★", "🎊": "★", "🏆": "★", "🥇": "★", "🏅": "★", "👑": "★",
    "🎖": "★", "☄": "★",
    # 奖励 / 物品 / 卡牌 → 菱形
    "💳": "◆", "💰": "◆", "💎": "◆", "🎁": "◆", "🪙": "◆", "🎴": "◆",
    "🍖": "◆", "📦": "◆", "🧧": "◆", "🎫": "◆", "🗝": "◆", "🍀": "◆",
    # 对错 → 勾叉
    "✅": "√", "✔": "√", "☑": "√", "❌": "×", "❎": "×", "⛔": "×",
    "🚫": "×", "✖": "×",
    # 提示 / 疑问 / 心
    "⚠": "!", "❗": "!", "❓": "?", "❔": "?",
    "❤": "♥", "💗": "♥", "💕": "♥", "💔": "♥", "♡": "♥", "💘": "♥",
    # 颜色圆点
    "🔴": "●", "🟠": "●", "🟡": "●", "🟢": "●", "🔵": "●", "🟣": "●",
    "🟤": "●", "🟫": "●", "⚫": "●", "⚪": "○",
    # 箭头
    "➡": "→", "⬅": "←", "⬆": "↑", "⬇": "↓", "👉": "→", "👈": "←",
}

# 没单独映射的 emoji 兜底符号（菱形最中性，也不容易被误认为文字）
_CARD_EMOJI_FALLBACK = "◆"


def _replace_broken_emoji(text: str) -> str:
    """把字体画不出来的 emoji 换成几何符号。

    proot/Linux 环境常缺 NotoColorEmoji，FreeType 遇到缺字会画 .notdef 空方框。
    这里按字符区段直接替换，不依赖字体探测，保证任何设备都不会出现方框。

    Args:
        text: 原始文本。

    Returns:
        替换后的文本。
    """
    out = []
    for ch in text:
        if ch in _CARD_SAFE_SYMBOLS or not _is_emoji(ch):
            out.append(ch)
        else:
            out.append(_CARD_EMOJI_MAP.get(ch, _CARD_EMOJI_FALLBACK))
    return "".join(out)


def _clean_card_text(text: str) -> str:
    """清掉官方 @ 标记和小表情代码，换成卡片里能看懂的文字。"""
    text = _QQ_SYMBOL_RE.sub("", text)
    text = re.sub(r"<qqbot-at-everyone\s*/?>", "@全体成员", text)
    text = re.sub(r"<qqbot-at-user[^>]*/>", "@", text)
    text = _INLINE_AT_RE.sub("@", text)
    # 变体选择符和零宽连接符在彩色 emoji 字体里没有字形，会渲染成方框
    for mark in ("\ufe0f", "\ufe0e", "\u200d"):
        text = text.replace(mark, "")
    # emoji 在本机没字体时统一降级成几何符号，避免满屏空方框
    text = _replace_broken_emoji(text)
    return text.strip()


def _card_fonts(size: int):
    """按字号取主字体和「逐字符挑字体」的函数，结果缓存复用。

    Args:
        size: 字号（像素）。

    Returns:
        (主字体, pick)，pick(字符) 返回 (字体, 是否彩色)。
    """
    key = int(size)
    cached = _FONT_CACHE.get(key)
    if cached:
        return cached
    base = _load_card_font(key)
    emoji = _load_card_font(key, _CARD_EMOJI_FONTS)
    symbol = _load_card_font(key, _CARD_SYMBOL_FONTS)
    picked: dict = {}

    def pick(ch: str):
        if ch not in picked:
            chain = [(symbol, False), (base, False)]
            if _is_emoji(ch):
                chain.insert(0, (emoji, True))
            picked[ch] = next(
                ((f, colored) for f, colored in chain if _has_glyph(f, ch)),
                (base, False),
            )
        return picked[ch]

    _FONT_CACHE[key] = (base, pick)
    return _FONT_CACHE[key]


def _wrap_card_lines(text: str, size: int, inner: int) -> list[str]:
    """按像素宽度折行，中英文和 emoji 混排都能正确断行。"""
    _, pick = _card_fonts(size)
    lines: list[str] = []
    for raw in _clean_card_text(text).replace("\ufe0f", "").replace("\ufe0e", "").replace("\u200d", "").splitlines() or [""]:
        if not raw.strip():
            lines.append("")
            continue
        buf, used = "", 0.0
        for ch in raw:
            step = pick(ch)[0].getlength(ch)
            if buf and used + step > inner:
                lines.append(buf)
                buf, used = ch, step
            else:
                buf += ch
                used += step
        lines.append(buf)
    return lines


def _centered_line_x(text: str, size: int, width: int) -> int:
    """算出一行文字在给定宽度里水平居中时的起始 x。"""
    _, pick = _card_fonts(size)
    total = sum(pick(ch)[0].getlength(ch) for ch in text)
    return max(0, int((width - total) / 2))


def _draw_card_lines(
    draw, x: int, y: int, lines: list, size: int, fill, line_height: int
) -> int:
    """从左到右逐字符画多行文字（emoji 走彩色字体），返回画完后的 y。"""
    base, pick = _card_fonts(size)
    ascent = base.getmetrics()[0]
    for line in lines:
        cursor = x
        for ch in line:
            if ch in ("\ufe0f", "\ufe0e", "\u200d"):
                continue
            font, colored = pick(ch)
            top = y + ascent - font.getmetrics()[0]
            try:
                draw.text((cursor, top), ch, font=font, fill=fill, embedded_color=colored)
            except (OSError, ValueError):
                draw.text((cursor, top), ch, font=font, fill=fill)
            cursor += font.getlength(ch)
        y += line_height
    return y


def _fit_text(draw, text: str, size: int, max_width: int) -> str:
    """Trim text with an ellipsis so that it fits into max_width pixels."""
    font = _load_card_font(size)
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return text + "…"


def _render_text_card_pages(
    title: str, body: str, max_height: int = 7200, size: int = 20
) -> list:
    """把一大段文字渲染成「长图」，超过单张高度上限就自动分页。

    Args:
        title: 卡片标题，多页时自动加「(1/3)」这类页脚标记。
        body: 正文，@ 标记与小表情代码会在绘制前清理。
        max_height: 单张图的高度上限，避免 QQ 侧压缩到看不清。
        size: 正文字号。

    Returns:
        临时 JPG 绝对路径列表（按页顺序）。
    """
    from PIL import Image, ImageDraw

    width = _CARD_WIDTH
    pad = _CARD_PAD
    inner = width - pad * 2
    line_height = size + 8
    title_size = 30
    lines = _wrap_card_lines(_clean_card_text(body or ""), size, inner)
    per_page = max(12, (max_height - pad * 2 - 96) // line_height)
    chunks = [lines[i:i + per_page] for i in range(0, len(lines), per_page)] or [[]]
    paths = []
    stamp = int(time.time() * 1000)
    for index, chunk in enumerate(chunks, 1):
        heading = title if len(chunks) == 1 else f"{title}（{index}/{len(chunks)}）"
        height = pad * 2 + 78 + len(chunk) * line_height
        canvas = Image.new("RGB", (width, height), (255, 255, 255))
        draw = ImageDraw.Draw(canvas)
        y = _draw_card_lines(draw, pad, pad, [heading], title_size, (32, 32, 32), 50)
        y += 10
        draw.line([(pad, y), (width - pad, y)], fill=(226, 226, 226), width=2)
        y += 20
        _draw_card_lines(draw, pad, y, chunk, size, (52, 52, 52), line_height)
        path = os.path.join(
            tempfile.gettempdir(),
            f"000123_text_{stamp}_{index}_{random.randint(0, 999)}.jpg",
        )
        canvas.save(path, "JPEG", quality=88)
        paths.append(path)
    return paths


def _render_list_card(spec: dict) -> str:
    """把榜单（今日要闻 / 今日热榜）渲染成一张带序号的卡片。

    Args:
        spec: ``{"title": 标题, "subtitle": 副标题, "rows": [{"text": 内容, "note": 角标}],
            "footer": 页脚}``。

    Returns:
        临时 JPG 的绝对路径。

    Raises:
        ValueError: 没有任何条目时抛出。
    """
    from PIL import Image, ImageDraw

    title = str(spec.get("title") or "榜单")
    subtitle = str(spec.get("subtitle") or "")
    footer = str(spec.get("footer") or "")
    rows = [r for r in (spec.get("rows") or []) if isinstance(r, dict)]
    if not rows:
        raise ValueError("榜单没有可用条目")

    width, pad = _CARD_WIDTH, _CARD_PAD
    inner = width - pad * 2
    title_size, sub_size, text_size, footer_size = 36, 20, 25, 20
    line_h = 38
    badge_gap = 48
    text_w = inner - badge_gap
    rank_colors = ((214, 76, 62), (219, 138, 58), (198, 158, 46))

    items = []
    for index, row in enumerate(rows, 1):
        text = _clean_card_text(str(row.get("text") or "")).strip()
        items.append((index, _wrap_card_lines(text, text_size, text_w) or [""]))

    header_h = 74 + (26 if subtitle else 0)
    body_h = sum(line_h * len(lines) + 20 for _, lines in items)
    total = pad * 2 + header_h + body_h + (34 if footer else 0)

    canvas = Image.new("RGB", (width, total), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    y = pad
    y = _draw_card_lines(draw, pad, y, [title], title_size, (32, 32, 32), 48)
    if subtitle:
        y = _draw_card_lines(draw, pad, y + 4, [subtitle], sub_size, (130, 130, 130), 26)
    y += 10
    draw.line([(pad, y), (width - pad, y)], fill=(226, 226, 226), width=2)
    y += 18

    for index, lines in items:
        color = rank_colors[index - 1] if index <= 3 else (154, 160, 166)
        center = y + 19
        draw.ellipse(
            [pad, center - 17, pad + 34, center + 17], fill=color
        )
        badge_font = _card_fonts(20)[0]
        draw.text((pad + 17, center - 1), str(index), font=badge_font,
                  fill=(255, 255, 255), anchor="mm")
        _draw_card_lines(draw, pad + badge_gap, y, lines, text_size, (44, 44, 44), line_h)
        y += line_h * len(lines) + 20
        if index < len(items):
            draw.line(
                [(pad + badge_gap, y - 10), (width - pad, y - 10)],
                fill=(238, 238, 238), width=1,
            )

    if footer:
        draw.text(
            (width // 2, total - pad - 12), footer,
            font=_card_fonts(footer_size)[0], fill=(150, 150, 150), anchor="mm",
        )

    path = os.path.join(
        tempfile.gettempdir(),
        f"000123_list_{int(time.time() * 1000)}_{random.randint(0, 999)}.jpg",
    )
    canvas.save(path, "JPEG", quality=90)
    return path


def _render_sign_card_tall(info: dict, source: str) -> str:
    """长图版签到海报：配图满幅铺底，数据压在底部玻璃面板里。

    Args:
        info: 签到数据（同 ``_render_sign_card``）。
        source: 背景图路径。

    Returns:
        生成的 JPEG 绝对路径。
    """
    from PIL import Image, ImageDraw

    width = 860
    pad = 52
    top = 620
    # 先把底部文字排出来，卡片高度跟着内容走（一言很长时也不会被切掉/压字）
    quote = str(info.get("一言") or "")
    quotes = _wrap_card_lines(f"「{quote}」", 21, width - pad * 2)[:2] if quote else []
    tips = [str(x) for x in (info.get("提醒") or [])][:2]
    clist = [str(x) for x in (info.get("清单") or [])][:3]
    body_h = (268 + 96 + 22 + 34 + len(clist) * 38
              + len(tips) * 34 + len(quotes) * 34 + 60)
    height = int(min(1800, max(1240, top + body_h)))
    content_bottom = top + body_h

    canvas = _cover_art(source, width, height)
    if canvas is None:
        canvas = Image.new("RGB", (width, height), (26, 28, 34))
    canvas = canvas.convert("RGBA")

    # 面板上方渐变过渡 + 底部面板，保证文字在任何图上都读得清
    veil = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    vd = ImageDraw.Draw(veil)
    for y in range(top - 170, height):
        if y < top:
            t = (y - (top - 170)) / 170
            vd.line((0, y, width, y), fill=(10, 12, 18, int(170 * t)))
        else:
            vd.line((0, y, width, y), fill=(10, 12, 18, 208))
    canvas = Image.alpha_composite(canvas, veil)
    draw = ImageDraw.Draw(canvas)

    draw.text((pad, top + 40), str(info.get("标题") or "签到成功"),
              font=_load_card_font(30, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS),
              fill=(255, 255, 255))
    draw.text((width - pad, top + 46), str(info.get("日期") or ""),
              font=_load_card_font(21), fill=(200, 196, 190), anchor="ra")

    streak = int(info.get("连签") or 0)
    num_font = _load_card_font(126, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS)
    draw.text((pad - 4, top + 88), str(streak), font=num_font, fill=(255, 255, 255))
    num_w = draw.textlength(str(streak), font=num_font)
    draw.text((pad + num_w + 12, top + 176), "天连签", font=_load_card_font(26),
              fill=(232, 228, 222))

    y = top + 268
    for index, (label, value) in enumerate((
        ("铜币", f"+{int(info.get('铜币') or 0)}"),
        ("经验", f"+{int(info.get('经验') or 0)}"),
        ("累计", f"{int(info.get('累计') or 0)} 天"),
    )):
        x = pad + index * 252
        draw.text((x, y), label, font=_load_card_font(19), fill=(190, 186, 180))
        draw.text((x, y + 28), value, font=_load_card_font(30, (r"C:\Windows\Fonts\msyhbd.ttc",)
                                                           + _CARD_FONTS),
                  fill=(250, 246, 238))

    bar_y = y + 96
    milestone = int(info.get("里程碑") or 0)
    ratio = min(1.0, streak / milestone) if milestone else 0.0
    draw.rounded_rectangle((pad, bar_y, width - pad, bar_y + 10), radius=5,
                           fill=(0, 0, 0, 96))
    if ratio > 0:
        draw.rounded_rectangle((pad, bar_y, pad + int((width - pad * 2) * ratio), bar_y + 10),
                               radius=5, fill=(226, 190, 120))
    if milestone:
        draw.text((pad, bar_y + 22), f"距 {milestone} 天里程碑还差 {max(0, milestone - streak)} 天",
                  font=_load_card_font(20), fill=(206, 202, 196))

    yy = bar_y + 66
    for line in clist:
        rows = _wrap_card_lines(line, 22, width - pad * 2)
        if len(rows) > 1:                      # 一行放不下就补省略号
            rows = [rows[0][:-1] + "…"]
        yy = _draw_card_lines(draw, pad, yy, rows, 22, (216, 212, 206), 38)

    for line in tips:
        yy = _draw_card_lines(draw, pad, yy + 4,
                              _wrap_card_lines(line, 21, width - pad * 2)[:1],
                              21, (230, 170, 96), 34)

    if quotes:
        yy = _draw_card_lines(draw, pad, yy + 12, quotes, 21, (176, 172, 166), 34)

    canvas = canvas.crop((0, 0, width, min(height, max(content_bottom, yy + 40))))
    path = os.path.join(tempfile.gettempdir(), f"000123_sign_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.convert("RGB").save(path, quality=90)
    logger.info(f"[000123] 签到海报（长图版）已生成：{width}x{canvas.height} → {path}")
    return path


def _render_sign_card(info: dict) -> str:
    """画一张签到海报：上半张随机背景图，下半连签天数、今日收益、里程碑与一言。

    Args:
        info: 000123 传来的签到数据，字段见 ``000123/plugins/economy.py``：
            昵称 / 日期 / 连签 / 累计 / 铜币 / 经验 / 里程碑 / 清单 / 提醒 / 一言 / 背景。

    Returns:
        生成的 JPEG 绝对路径，调用方负责删除。
    """
    from PIL import Image, ImageDraw

    source = str(info.get("背景") or "")
    if source and os.path.exists(source) and _art_aspect(source) >= 1.3:
        return _render_sign_card_tall(info, source)

    width, img_h, pad = 860, 620, 56
    canvas = Image.new("RGB", (width, 2400), (255, 255, 255))
    draw = ImageDraw.Draw(canvas, "RGBA")

    title = str(info.get("标题") or "签到成功")

    source = str(info.get("背景") or "")
    art = None
    if source and os.path.exists(source):
        try:
            raw = Image.open(source).convert("RGB")
            ratio = max(width / raw.width, img_h / raw.height)
            raw = raw.resize(
                (max(1, int(raw.width * ratio)), max(1, int(raw.height * ratio))),
                Image.LANCZOS,
            )
            left = (raw.width - width) // 2
            top = (raw.height - img_h) // 2
            art = raw.crop((left, top, left + width, top + img_h))
        except (OSError, ValueError):
            art = None
    if art is not None:
        canvas.paste(art, (0, 0))
        draw.rectangle((0, 0, width, img_h), fill=(0, 0, 0, 46))
        # 左上角标题徽标：签到 / 补签 一眼区分
        title_font = _load_card_font(32)
        title_w = draw.textlength(title, font=title_font)
        draw.rounded_rectangle(
            (pad - 14, pad - 16, pad + title_w + 14, pad + 44),
            radius=14,
            fill=(0, 0, 0, 120),
        )
        draw.text((pad, pad - 6), title, font=title_font, fill=(255, 255, 255))
    else:
        # 没背景图时用一条深色头带，保证版式不塌
        draw.rectangle((0, 0, width, 210), fill=(28, 30, 36))
        draw.text((pad, 74), title, font=_load_card_font(46), fill=(255, 255, 255))
        draw.text((pad, 138), str(info.get("日期") or ""), font=_load_card_font(24),
                  fill=(214, 218, 226))
        img_h = 210
    if art is not None:
        draw.text((pad, img_h - 84), f"{info.get('昵称') or '群友'} · {info.get('日期') or ''}",
                  font=_load_card_font(26), fill=(255, 255, 255))

    ink, gray, faint = (24, 24, 28), (128, 128, 134), (140, 140, 146)
    y = img_h + 44
    for index, ch in enumerate("CONSECUTIVE"):
        draw.text((pad + index * 15, y), ch, font=_load_card_font(19), fill=faint)

    streak = int(info.get("连签") or 0)
    y += 30
    num_font = _load_card_font(118, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS)
    draw.text((pad - 4, y), str(streak), font=num_font, fill=ink)
    num_w = draw.textlength(str(streak), font=num_font)
    draw.text((pad + num_w + 10, y + 52), "天连签", font=_load_card_font(32), fill=(80, 80, 86))

    y += 154
    pills = (
        ("铜币", f"+{int(info.get('铜币') or 0)}"),
        ("经验", f"+{int(info.get('经验') or 0)}"),
        ("累计", f"{int(info.get('累计') or 0)} 天"),
    )
    for index, (label, value) in enumerate(pills):
        x = pad + index * 250
        draw.rounded_rectangle((x, y, x + 220, y + 90), radius=16, fill=(247, 246, 243))
        draw.text((x + 20, y + 16), label, font=_load_card_font(20), fill=faint)
        draw.text((x + 20, y + 44), value, font=_load_card_font(32), fill=ink)

    y += 132
    next_n = int(info.get("里程碑") or 0)
    ratio = min(1.0, streak / next_n) if next_n else 1.0
    draw.rounded_rectangle((pad, y, width - pad, y + 8), radius=4, fill=(232, 230, 226))
    if ratio > 0:
        draw.rounded_rectangle((pad, y, pad + max(8, int((width - pad * 2) * ratio)), y + 8),
                               radius=4, fill=(28, 28, 32))
    if next_n:
        tip = f"距 {next_n} 天里程碑还差 {next_n - streak} 天" if streak < next_n \
            else f"已解锁连签 {next_n} 天里程碑"
    else:
        tip = "连签里程碑已全部解锁"
    draw.text((pad, y + 20), tip, font=_load_card_font(20), fill=faint)

    y += 68
    for item in list(info.get("清单") or [])[:3]:
        text_item = str(item)
        rows = _wrap_card_lines(text_item, 22, width - pad * 2)
        if len(rows) > 1:                      # 一行放不下就补省略号，别悄悄截断
            rows = [rows[0][:-1] + "…"]
        y = _draw_card_lines(draw, pad, y, rows, 22, (70, 70, 76), 36)
    for item in list(info.get("提醒") or [])[:2]:
        text_item = str(item)
        y = _draw_card_lines(draw, pad, y + 4,
                             _wrap_card_lines(text_item, 22, width - pad * 2)[:2],
                             22, (186, 106, 42), 34)

    quote = str(info.get("一言") or "")
    if quote:
        y += 10
        y = _draw_card_lines(draw, pad, y,
                             _wrap_card_lines(quote, 21, width - pad * 2)[:2],
                             21, faint, 32)

    canvas = canvas.crop((0, 0, width, min(2400, y + pad)))
    path = os.path.join(
        tempfile.gettempdir(),
        f"000123_sign_{int(time.time() * 1000)}_{random.randint(0, 999)}.jpg",
    )
    canvas.save(path, "JPEG", quality=90)
    logger.info(f"[000123] 签到海报已生成：{canvas.width}x{canvas.height} → {path}")
    return path


def _render_image_card(text: str, sources: list) -> str:
    """用 PIL 画一张「图片在上、文字在下」的长图。

    Args:
        text: 正文，@ 标记和小表情代码会在绘制前清理。
        sources: 本地图片路径列表。

    Returns:
        临时 JPG 的绝对路径。

    Raises:
        ValueError: 所有图片都无法打开时抛出。
    """
    from PIL import Image, ImageDraw

    width, pad = _CARD_WIDTH, _CARD_PAD
    inner = width - pad * 2
    line_height = 46
    lines = _wrap_card_lines(text, 30, inner)

    pieces = []
    for src in sources:
        try:
            with Image.open(src) as raw:
                im = raw.convert("RGBA")
        except Exception as e:
            logger.warning(
                f"[000123] 卡片图片读取失败（{src}）：{type(e).__name__}: {e}"
            )
            continue
        # 透明 PNG 直接转 RGB 会变黑底，先铺白底再合成
        flat = Image.new("RGB", im.size, (255, 255, 255))
        flat.paste(im, mask=im.split()[-1])
        im = flat
        if im.width > inner:
            ratio = inner / im.width
            im = im.resize((inner, max(1, int(im.height * ratio))), Image.LANCZOS)
        if im.height > 1400:
            width_1400 = max(1, int(im.width * 1400 / im.height))
            im = im.resize((width_1400, 1400), Image.LANCZOS)
        pieces.append(im)
    if not pieces:
        raise ValueError("没有可用的图片")

    gap = 10
    image_height = sum(p.height for p in pieces) + gap * (len(pieces) - 1)
    text_height = line_height * len(lines)
    total = pad * 2 + image_height + text_height + (18 if lines else 0)
    canvas = Image.new("RGB", (width, total), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    y = pad
    for piece in pieces:
        # 比内容区窄的图居中放，不放大，避免糊掉
        canvas.paste(piece, (pad + (inner - piece.width) // 2, y))
        y += piece.height + gap
    y += 8
    _draw_card_lines(draw, pad, y, lines, 30, (34, 34, 34), line_height)

    name = f"000123_card_{int(time.time() * 1000)}_{random.randint(100, 999)}.jpg"
    path = os.path.join(tempfile.gettempdir(), name)
    canvas.save(path, "JPEG", quality=88)
    logger.info(f"[000123] 图文卡片已生成：{width}x{total} → {path}")
    return path


def _cover_art(source: str, width: int, height: int):
    """Fill a width x height box with an image, cropping the overflow (center)."""
    from PIL import Image

    path = source[8:] if source.startswith("file:///") else source
    raw = Image.open(path)
    if raw.mode != "RGB":
        raw = raw.convert("RGB")
    ratio = max(width / raw.width, height / raw.height)
    raw = raw.resize(
        (max(width, int(raw.width * ratio)), max(height, int(raw.height * ratio))),
        Image.LANCZOS,
    )
    left = (raw.width - width) // 2
    top = (raw.height - height) // 2
    return raw.crop((left, top, left + width, top + height))


def _fit_art(source: str, width: int, height: int, blur: int = 26):
    """完整显示整张立绘（不裁头），空出来的地方用同图模糊铺底。

    Args:
        source: 立绘路径（支持 file:/// 前缀）。
        width: 目标宽。
        height: 目标高。
        blur: 背景模糊半径。

    Returns:
        PIL.Image（RGB），尺寸为 width x height；图缺失时返回占位图。
    """
    from PIL import Image, ImageFilter

    path = source[8:] if source.startswith("file:///") else source
    try:
        raw = Image.open(path)
    except Exception:
        return _placeholder_art(width, height)
    if raw.mode != "RGB":
        raw = raw.convert("RGB")

    # 背景：cover + 模糊 + 压暗，避免两侧出现死白
    back = _cover_art(source, width, height).filter(ImageFilter.GaussianBlur(blur))
    back = Image.blend(back, Image.new("RGB", back.size, (10, 12, 18)), 0.55)

    # 前景：contain，等比缩到框内，居中
    ratio = min(width / raw.width, height / raw.height)
    fw = max(1, int(raw.width * ratio))
    fh = max(1, int(raw.height * ratio))
    front = raw.resize((fw, fh), Image.LANCZOS)
    back.paste(front, ((width - fw) // 2, (height - fh) // 2))
    return back


def _scrim_art(image, top_alpha: int = 40, bottom_alpha: int = 250, split: float = 0.30):
    """Darken an image with a vertical gradient so light text stays readable."""
    from PIL import Image

    width, height = image.size
    mask = Image.new("L", (1, height))
    pixels = mask.load()
    cut = max(1, int(height * split))
    for y in range(height):
        if y < cut:
            pixels[0, y] = int(top_alpha * y / cut)
        else:
            ratio = (y - cut) / max(1, height - cut)
            pixels[0, y] = int(top_alpha + (bottom_alpha - top_alpha) * ratio)
    dark = Image.new("RGB", (width, height), (4, 6, 10))
    return Image.composite(dark, image, mask.resize((width, height)))


def _render_boss_clear_card(info: dict) -> str:
    """按立绘比例挑版式：宽图用上图下文，长图用立绘铺满。

    Args:
        info: 000123 传来的结算数据。

    Returns:
        生成的 JPEG 绝对路径。
    """
    source = str(info.get("背景") or "")
    if source and _art_aspect(source) < 1.35:
        return _render_boss_clear_stack(info)
    return _render_boss_clear_overlay(info)


def _render_boss_clear_stack(info: dict) -> str:
    """宽/方立绘用的击杀结算：上图下文，860 宽。

    Args:
        info: 000123 传来的结算数据。

    Returns:
        生成的 JPEG 绝对路径。
    """
    from PIL import Image, ImageDraw

    bold = (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS
    width, pad, art_h = 860, 48, 420
    base = (12, 14, 20)
    canvas = Image.new("RGB", (width, 1100), base)
    source = str(info.get("背景") or "")
    art = _cover_art(source, width, art_h) if source else None
    if art is None:
        art = _placeholder_art(width, art_h)
    canvas.paste(art, (0, 0))

    veil = Image.new("RGBA", (width, art_h), (0, 0, 0, 0))
    vd = ImageDraw.Draw(veil)
    for y in range(art_h):
        if y < art_h * 0.40:
            continue
        t = (y - art_h * 0.40) / (art_h * 0.60)
        vd.line((0, y, width, y), fill=base + (int(240 * t ** 1.3),))
    canvas.paste(Image.alpha_composite(canvas.crop((0, 0, width, art_h)).convert("RGBA"),
                                       veil).convert("RGB"), (0, 0))
    # 结算图里的 BOSS 已经死了，直接盖灰章
    _stamp_dead_seal(canvas, (width // 2, int(art_h * 0.50)), 220)
    draw = ImageDraw.Draw(canvas, "RGBA")

    layer = int(info.get("层") or 0)
    tier = int(info.get("阶") or 0)
    best = int(info.get("最高层") or 0)

    draw.text((pad, art_h - 196), "B O S S   击 杀", font=_load_card_font(22),
              fill=(255, 214, 140))
    big = _load_card_font(96, bold)
    draw.text((pad, art_h - 168), str(layer), font=big, fill=(255, 255, 255))
    num_w = draw.textlength(str(layer), font=big)
    draw.text((pad + num_w + 12, art_h - 112), "层通关", font=_load_card_font(30),
              fill=(255, 255, 255))
    draw.text((pad, art_h - 48), f"【{info.get('名称') or 'BOSS'}】·{info.get('类型') or 'BOSS'}"
                                f"　第 {tier} 阶", font=_load_card_font(20), fill=(255, 208, 150))

    if info.get("新纪录"):
        draw.rounded_rectangle((width - 214, 30, width - pad, 70), radius=20,
                               fill=(214, 76, 62, 230))
        draw.text((width - 131, 50), "NEW RECORD", font=_load_card_font(18),
                  fill=(255, 255, 255), anchor="mm")

    grade = info.get("评级") or {}
    grade_name = str(grade.get("等级") or "")
    y = art_h + 28
    if grade_name:
        tone = {"SSS": (232, 194, 120), "SS": (188, 146, 224), "S": (116, 172, 232),
                "A": (112, 194, 142), "B": (176, 180, 190), "C": (146, 152, 164),
                "D": (214, 116, 104)}.get(grade_name, (200, 200, 200))
        draw.rounded_rectangle((pad, y, pad + 232, y + 96), radius=20,
                               fill=(8, 10, 16, 180), outline=tone, width=2)
        draw.text((pad + 76, y + 48), grade_name, font=_load_card_font(46, bold),
                  fill=tone, anchor="mm")
        draw.text((pad + 146, y + 40), "评级", font=_load_card_font(16), fill=(180, 184, 196))
        draw.text((pad + 146, y + 62), f"{int(grade.get('分数') or 0)} 分",
                  font=_load_card_font(20), fill=(232, 232, 238))
        draw.text((pad + 264, y + 20), f"最高通关 第 {best} 层", font=_load_card_font(20),
                  fill=(176, 184, 198))
        draw.text((pad + 264, y + 52),
                  f"铜币 {int(info.get('铜币') or 0):,}　经验 {int(info.get('经验') or 0)}",
                  font=_load_card_font(20), fill=(255, 196, 100))
        y += 116
    else:
        draw.text((pad, y + 6), f"最高通关 第 {best} 层", font=_load_card_font(20),
                  fill=(176, 184, 198))
        y += 44

    draw.line((pad, y, width - pad, y), fill=(54, 58, 70), width=1)
    y += 20
    draw.text((pad, y), "击 杀 收 获", font=_load_card_font(22), fill=(255, 255, 255))
    y += 44
    drops = [str(d) for d in (info.get("掉落") or []) if str(d).strip()][:4]
    for item in drops:
        y = _draw_card_lines(draw, pad, y, _wrap_card_lines(item, 24, width - 2 * pad)[:1],
                             24, (232, 236, 242), 40)
    if not drops:
        draw.text((pad, y), "无掉落", font=_load_card_font(22), fill=(150, 156, 168))
        y += 40

    hp, hp_max = int(info.get("生命") or 0), int(info.get("血上限") or 0)
    ratio = hp / hp_max if hp_max > 0 else 0.0
    y += 10
    draw.text((pad, y), "生命", font=_load_card_font(18), fill=(160, 168, 182))
    draw.text((width - pad, y), f"{hp:,} / {hp_max:,}", font=_load_card_font(18),
              fill=(232, 236, 242), anchor="ra")
    y += 30
    draw.rounded_rectangle((pad, y, width - pad, y + 10), radius=5, fill=(255, 255, 255, 40))
    if ratio > 0:
        draw.rounded_rectangle((pad, y, pad + max(10, int((width - 2 * pad) * min(1.0, ratio))),
                                y + 10), radius=5, fill=(86, 200, 128, 235))
    y += 44
    draw.text((width // 2, y), "【下一层】继续深入　·　【撤退】带着奖励离开",
              font=_load_card_font(17), fill=(168, 176, 190), anchor="ma")

    height = max(640, min(1100, y + 58))
    canvas = canvas.crop((0, 0, width, height))
    out = os.path.join(tempfile.gettempdir(), f"000123_boss_clear_{int(time.time() * 1000)}_{random.randint(100, 999)}.jpg")
    canvas.save(out, quality=90)
    logger.info(f"[000123] BOSS 结算海报（上图下文）已生成：{width}x{height} → {out}")
    return out


def _render_boss_clear_overlay(info: dict) -> str:
    """画一张副本 BOSS 击杀结算海报：立绘铺满，上层数、收获与血量。

    Args:
        info: 000123 传来的结算数据，字段见 ``000123/plugins/dungeon.py``：
            名称 / 类型 / 阶 / 层 / 最高层 / 新纪录 / 铜币 / 经验 / 生命 / 血上限 / 掉落 / 背景。

    Returns:
        生成的 JPEG 绝对路径，调用方负责删除。
    """
    from PIL import Image, ImageDraw

    width, height, pad = 860, 1040, 48
    source = str(info.get("背景") or "")
    art = None
    if source:
        try:
            art = _scrim_art(_cover_art(source, width, height), 70, 255, 0.20)
        except (OSError, ValueError):
            art = None
    if art is None:
        # 没有立绘时用深色渐变兜底，避免整块纯黑
        art = Image.new("RGB", (width, height), (10, 12, 18))
        grad = ImageDraw.Draw(art)
        for y in range(height):
            tone = int(18 + 26 * (1 - y / height))
            grad.line((0, y, width, y), fill=(tone, tone + 3, tone + 9))
    canvas = art.copy()
    # 顶部再压一层薄纱，浅色立绘上也能看清标题与层数
    top_veil = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    tv = ImageDraw.Draw(top_veil)
    for y in range(min(460, height)):
        tv.line((0, y, width, y), fill=(6, 8, 14, int(148 * (1 - y / 460) ** 1.4)))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), top_veil).convert("RGB")
    draw = ImageDraw.Draw(canvas, "RGBA")
    layer = int(info.get("层") or 0)
    best = int(info.get("最高层") or 0)
    tier = int(info.get("阶") or 0)

    draw.text((pad + 4, 40), "B O S S   击 杀", font=_load_card_font(24),
              fill=(255, 214, 140), stroke_width=2, stroke_fill=(0, 0, 0, 140))
    if info.get("新纪录"):
        draw.rounded_rectangle((width - 226, 34, width - 52, 78), radius=22,
                               fill=(214, 76, 62, 225))
        draw.text((width - 139, 56), "NEW RECORD", font=_load_card_font(19),
                  fill=(255, 255, 255), anchor="mm")

    grade = info.get("评级") or {}
    grade_name = str(grade.get("等级") or "")
    if grade_name:
        tone = {"SSS": (232, 194, 120), "SS": (188, 146, 224), "S": (116, 172, 232),
                "A": (112, 194, 142), "B": (176, 180, 190), "C": (146, 152, 164),
                "D": (214, 116, 104)}.get(grade_name, (200, 200, 200))
        draw.rounded_rectangle((width - 268, 104, width - pad, 246), radius=22,
                               fill=(8, 10, 16, 168), outline=tone, width=2)
        draw.text((width - 154, 172), grade_name, font=_load_card_font(66, (
            r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS), fill=tone, anchor="mm")
        draw.text((width - 154, 222), f"评级 · {int(grade.get('分数') or 0)} 分",
                  font=_load_card_font(18), fill=(226, 224, 232), anchor="mm")

    big = _load_card_font(128)
    draw.text((pad, 152), str(layer), font=big, fill=(255, 255, 255),
              stroke_width=3, stroke_fill=(0, 0, 0, 170))
    num_w = draw.textlength(str(layer), font=big)
    draw.text((pad + num_w + 16, 208), "层通关", font=_load_card_font(36),
              fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0, 150))
    draw.text((pad + 4, 300), f"【{info.get('名称') or 'BOSS'}】·{info.get('类型') or 'BOSS'}"
                             f"　第 {tier} 阶", font=_load_card_font(24),
              fill=(255, 208, 150), stroke_width=2, stroke_fill=(0, 0, 0, 150))
    draw.text((pad + 4, 338), f"最高通关 第 {best} 层", font=_load_card_font(21),
              fill=(206, 212, 224), stroke_width=2, stroke_fill=(0, 0, 0, 140))

    top = 400
    draw.rounded_rectangle((pad - 8, top, width - pad + 8, top + 396), radius=26,
                           fill=(6, 8, 12, 138))
    draw.text((pad + 24, top + 26), "击 杀 收 获", font=_load_card_font(24),
              fill=(255, 255, 255), stroke_width=2, stroke_fill=(0, 0, 0, 130))
    draw.text((width - pad - 24, top + 32),
              f"铜币 {int(info.get('铜币') or 0):,}　经验 {int(info.get('经验') or 0)}",
              font=_load_card_font(21), fill=(255, 196, 100), anchor="ra",
              stroke_width=2, stroke_fill=(0, 0, 0, 130))

    y = top + 82
    drops = [str(d) for d in (info.get("掉落") or []) if str(d).strip()][:4]
    for item in drops:
        draw.line((pad + 24, y - 8, width - pad - 24, y - 8), fill=(255, 255, 255, 24), width=1)
        y = _draw_card_lines(draw, pad + 24, y + 6, _wrap_card_lines(item, 26, width - 2 * pad - 60)[:1],
                             26, (238, 240, 245), 46)

    hp, hp_max = int(info.get("生命") or 0), int(info.get("血上限") or 0)
    ratio = hp / hp_max if hp_max > 0 else 0.0
    draw.text((pad + 24, top + 296), "生命", font=_load_card_font(20), fill=(176, 184, 198))
    draw.text((width - pad - 24, top + 296), f"{hp:,} / {hp_max:,}", font=_load_card_font(20),
              fill=(238, 240, 245), anchor="ra")
    draw.rounded_rectangle((pad + 24, top + 326, width - pad - 24, top + 338), radius=6,
                           fill=(255, 255, 255, 42))
    if ratio > 0:
        bar_w = int((width - 2 * pad - 48) * min(1.0, ratio))
        draw.rounded_rectangle((pad + 24, top + 326, pad + 24 + max(12, bar_w), top + 338),
                               radius=6, fill=(86, 200, 128, 235))
    detail = grade.get("明细") or []
    if detail:
        parts = [f"{label} {value}" for label, value in detail[:4]]
        draw.text((width - pad - 24, top + 352), "　".join(parts),
                  font=_load_card_font(18), fill=(198, 204, 218), anchor="ra")
    draw.text((pad + 24, top + 352), "下一层，继续深入？", font=_load_card_font(20),
              fill=(160, 168, 182))

    draw.text((width // 2, height - 54),
              "【下一层】继续深入　·　【撤退】带着奖励离开",
              font=_load_card_font(18), fill=(178, 186, 200), anchor="mm",
              stroke_width=2, stroke_fill=(0, 0, 0, 130))

    # 章盖在立绘上、与评级徽章同一行，避免看起来像盖在玩家结算面板上
    _stamp_dead_seal(canvas, (470, 180), 158)

    out = os.path.join(tempfile.gettempdir(), f"000123_boss_clear_{int(time.time() * 1000)}_{random.randint(100, 999)}.jpg")
    canvas.save(out, quality=90)
    logger.info(f"[000123] BOSS 结算海报已生成：{width}x{height} → {out}")
    return out


def _render_battle_card(info: dict) -> str:
    """画一张副本收尾结算单（阵亡 / 撤退 / 逃生），收据风浅色。

    Args:
        info: 000123 传来的结算数据，字段见 ``000123/plugins/dungeon.py``：
            kind / 结果 / 层 / 最高层 / 剩余次数 / 原因 / 丢失 / 铜币掉落 / 带走 / 吐槽。

    Returns:
        生成的 JPEG 绝对路径，调用方负责删除。
    """
    from PIL import Image, ImageDraw

    themes = {
        "defeat": ((214, 74, 58), "本 次 结 束", "阵 亡", (250, 240, 238)),
        "retreat": ((58, 110, 200), "安 全 撤 退", "撤 退", (238, 243, 251)),
        "escape": ((214, 138, 58), "惊 险 逃 生", "逃 生", (252, 246, 236)),
    }
    kind = str(info.get("kind") or "defeat")
    tone, banner, stamp, card_bg = themes.get(kind, themes["defeat"])

    width = 860
    height = 1400  # 先按大画布画，最后按内容裁剪
    canvas = Image.new("RGB", (width, height), (246, 244, 239))
    draw = ImageDraw.Draw(canvas, "RGBA")
    draw.rounded_rectangle((40, 40, width - 40, height - 40), radius=26, fill=card_bg,
                           outline=(226, 222, 212), width=2)
    draw.rounded_rectangle((40, 40, width - 40, 176), radius=26, fill=tone)
    draw.rectangle((40, 130, width - 40, 176), fill=tone)
    draw.text((78, 74), banner, font=_load_card_font(34), fill=(255, 255, 255))
    draw.text((width - 78, 88), f"第 {int(info.get('层') or 0)} 层", font=_load_card_font(22),
              fill=(255, 255, 255), anchor="ra")

    layer = int(info.get("层") or 0)
    draw.text((76, 214), str(layer), font=_load_card_font(118), fill=tone)
    num_w = draw.textlength(str(layer), font=_load_card_font(118))
    draw.text((80 + num_w + 10, 258), "层收尾", font=_load_card_font(32), fill=(72, 72, 78))

    rows = [("最高通关", f"第 {int(info.get('最高层') or 0)} 层")]
    paragraphs = []
    if info.get("场景"):
        paragraphs.append(("现场", str(info["场景"])))
    if kind == "defeat":
        if info.get("原因"):
            paragraphs.append(("结束原因", str(info["原因"])))
        paragraphs.append(("未通关丢失", str(info.get("丢失") or "无")))
        rows.append(("铜币掉落", f"-{int(info.get('铜币掉落') or 0):,}"))
        rows.append(("今日剩余", str(info.get("剩余次数") or "-")))
    elif kind == "escape":
        paragraphs.append(("安全带出", str(info.get("带走") or "无")))
        if info.get("丢失"):
            paragraphs.append(("没拿稳的", str(info["丢失"])))
        rows.append(("今日剩余", str(info.get("剩余次数") or "-")))
    else:
        rows.append(("本层状态", str(info.get("本层状态") or "未通关，暂存已清空")))
        rows.append(("今日剩余", str(info.get("剩余次数") or "-")))
        if info.get("备注"):
            paragraphs.append(("本次推进", str(info["备注"])))
    if info.get("台词"):
        paragraphs.append(("它的临别一句", f"「{info['台词']}」"))
    if info.get("提示"):
        paragraphs.append(("小提示", str(info["提示"])))

    y = 390
    for label, value in rows:
        draw.text((76, y), label, font=_load_card_font(24), fill=(140, 136, 128))
        draw.text((width - 76, y - 2), value, font=_load_card_font(25), fill=(36, 36, 40),
                  anchor="ra")
        label_w = draw.textlength(label, font=_load_card_font(24))
        dots = "." * max(4, int((width - 300 - label_w) / 9))
        draw.text((88 + label_w, y + 6), dots, font=_load_card_font(19), fill=(214, 210, 200))
        y += 60
    draw.line((76, y + 4, width - 76, y + 4), fill=(226, 222, 212), width=2)

    y += 28
    for label, value in paragraphs:
        draw.text((76, y), label, font=_load_card_font(21), fill=(150, 146, 138))
        y = _draw_card_lines(draw, 76, y + 30, _wrap_card_lines(value, 23, width - 200)[:2],
                             23, (54, 54, 60), 38) + 10

    # 按内容裁剪高度（段落画完后的 y + 吐槽区）
    tail = 190 if info.get("吐槽") else 90
    height = max(900, min(height, y + tail))
    canvas = canvas.crop((0, 0, width, height))
    draw = ImageDraw.Draw(canvas, "RGBA")
    draw.rounded_rectangle((40, 40, width - 40, height - 40), radius=26,
                           outline=(226, 222, 212), width=2)

    st = Image.new("RGBA", (210, 210), (0, 0, 0, 0))
    sd = ImageDraw.Draw(st)
    sd.ellipse((6, 6, 204, 204), outline=tone + (215,), width=5)
    sd.text((105, 105), stamp, font=_load_card_font(38), fill=tone + (235,), anchor="mm")
    st = st.rotate(-13, resample=Image.BICUBIC)
    canvas.paste(st, (width - 268, 172), st)

    if info.get("吐槽"):
        draw.line((76, height - 150, width - 76, height - 150), fill=(226, 222, 212), width=2)
        _draw_card_lines(draw, 76, height - 122,
                         _wrap_card_lines(str(info["吐槽"]), 21, width - 152)[:2],
                         21, (150, 146, 138), 34)

    out = os.path.join(tempfile.gettempdir(),
                       f"000123_battle_{int(time.time() * 1000)}_{random.randint(100, 999)}.jpg")
    canvas.save(out, quality=90)
    logger.info(f"[000123] 副本结算单已生成：{width}x{height} → {out}")
    return out


def _load_card_art(source: str, max_h: int, max_w: int):
    """读取本地图片，铺白底后按最大宽高等比缩小。

    Args:
        source: 本地图片路径。
        max_h: 允许的最大高度。
        max_w: 允许的最大宽度。

    Returns:
        RGB 模式的 PIL 图片。
    """
    from PIL import Image

    if source.startswith("file:///"):
        source = source[8:]
    with Image.open(source) as raw:
        art = raw.convert("RGBA")
    flat = Image.new("RGB", art.size, (255, 255, 255))
    flat.paste(art, mask=art.split()[-1])
    art = flat
    if art.height > max_h:
        art = art.resize(
            (max(1, int(art.width * max_h / art.height)), max_h), Image.LANCZOS
        )
    if art.width > max_w:
        art = art.resize(
            (max_w, max(1, int(art.height * max_w / art.width))), Image.LANCZOS
        )
    return art


def _render_boss_card(info: dict, source: str) -> str:
    """把 000123 传来的 BOSS 详情画成图鉴卡：立绘 + 属性 + 词条 + 台词。

    Args:
        info: 000123 挂在 image 段 data 里的 boss 字典。
        source: 立绘本地路径。

    Returns:
        临时 JPG 的绝对路径。

    Raises:
        ValueError: 立绘读不出来时抛出，调用方回退成直接发原图。
    """
    from PIL import Image, ImageDraw

    width, pad = _CARD_WIDTH, _CARD_PAD
    inner = width - pad * 2
    name = str(info.get("名称") or "")
    affix = str(info.get("词条") or "")
    # 词条 BOSS 的名字带「词条-」前缀，标题里去掉，词条单独一行展示
    if affix and name.startswith(affix + "-"):
        name = name[len(affix) + 1:]
    subtitle = " ｜ ".join(
        x for x in (str(info.get("类型") or ""), str(info.get("层级") or "")) if x
    )

    try:
        art = _load_card_art(source, 520, inner)
    except Exception:
        art = _placeholder_art(inner, 320)

    attrs = [
        ("五行", str(info.get("五行") or "")),
        ("速度", str(info.get("速度") or "")),
        ("血量", str(info.get("血量") or "")),
        ("攻击", str(info.get("攻击") or "")),
        ("防御", str(info.get("防御") or "")),
        ("反击率", str(info.get("反击率") or "")),
        ("反击伤害", str(info.get("反击伤害") or "")),
    ]
    attrs = [(k, v) for k, v in attrs if v]

    title_lines = _wrap_card_lines(name, 36, inner)
    body: list = []
    for para in (
        str(info.get("词条说明") or ""),
        str(info.get("警告") or ""),
        str(info.get("提示") or ""),
    ):
        if para:
            body.append("")
            body.extend(_wrap_card_lines(para, 25, inner))
    quote = str(info.get("台词") or "")
    if quote:
        body.append("")
        body.extend(_wrap_card_lines(f"「{quote}」", 25, inner))
    footer = str(info.get("页脚") or "")

    row_h = 46
    attr_rows = (len(attrs) + 1) // 2
    height = pad + art.height + 22 + 54 * len(title_lines)
    if subtitle:
        height += 34
    height += 24 + attr_rows * row_h
    if affix:
        height += 46
    height += 42 * len(body)
    if footer:
        height += 40
    height += pad + 200

    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    y = pad
    canvas.paste(art, (pad + (inner - art.width) // 2, y))
    y += art.height + 22
    y = _draw_card_lines(draw, pad, y, title_lines, 36, (20, 20, 20), 54)
    if subtitle:
        y = _draw_card_lines(draw, pad, y, [subtitle], 22, (128, 128, 128), 34)
    y += 8
    draw.line([(pad, y), (width - pad, y)], fill=(226, 226, 226), width=2)
    y += 18
    if affix:
        y = _draw_card_lines(draw, pad, y, [f"🧬 词条：{affix}"], 26, (150, 60, 40), 40)
        y += 6
    col_w = inner // 2
    for i, (key, value) in enumerate(attrs):
        cx = pad + (i % 2) * col_w
        cy = y + (i // 2) * row_h
        _draw_card_lines(draw, cx, cy, [key], 22, (140, 140, 140), row_h)
        # 「反击伤害」这类四字标签要把数值往右让，避免贴在一起
        _draw_card_lines(
            draw, cx + max(92, 23 * len(key) + 14), cy, [value], 25, (32, 32, 32), row_h
        )
    y += attr_rows * row_h
    y = _draw_card_lines(draw, pad, y, body, 25, (72, 72, 72), 42)
    if footer:
        y += 10
        footer_width = sum(_card_fonts(20)[1](ch)[0].getlength(ch) for ch in footer)
        _draw_card_lines(
            draw,
            max(pad, (width - int(footer_width)) // 2),
            y,
            [footer],
            20,
            (160, 160, 160),
            34,
        )
        y += 34
    canvas = canvas.crop((0, 0, width, min(height, y + pad)))

    path = os.path.join(
        tempfile.gettempdir(),
        f"000123_boss_{int(time.time() * 1000)}_{random.randint(100, 999)}.jpg",
    )
    canvas.save(path, "JPEG", quality=90)
    logger.info(
        f"[000123] BOSS 详情卡已生成：{width}x{canvas.height} → {path}"
    )
    return path


def _boss_stat_pairs(info: dict) -> list:
    """按顺序取 BOSS 的展示属性，缺的跳过。"""
    pairs = []
    for label, key in (("五行", "五行"), ("速度", "速度"), ("当前血量", "血量"),
                       ("攻击", "攻击"), ("防御", "防御"), ("反击率", "反击率"),
                       ("反击伤害", "反击伤害"), ("词条", "词条")):
        value = info.get(key)
        if value not in (None, ""):
            pairs.append((label, str(value)))
    return pairs


def _render_boss_detail_dark(info: dict, source: str) -> str:
    """战斗里用的 BOSS 详情卡：深色底，左侧立绘 + 右侧标题 + 属性格。

    Args:
        info: BOSS 数据字典（名称/类型/层级/五行/等级/血量/攻击/防御/词条/台词等）。
        source: 立绘路径（file:// 或本地绝对路径）。

    Returns:
        渲染出的 JPEG 路径。
    """
    from PIL import Image, ImageDraw

    bold = (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS
    width = 860
    canvas = Image.new("RGB", (width, 1800), (13, 15, 21))
    draw = ImageDraw.Draw(canvas)
    for y in range(1800):
        tone = int(16 + 10 * y / 1800)
        draw.line((0, y, width, y), fill=(tone, tone + 2, tone + 10))

    art = _load_card_art(source, 300, 300)
    if art is None:
        art = _placeholder_art(300, 300)
    mask = Image.new("L", (art.width, art.height), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, art.width, art.height), radius=20, fill=255
    )
    canvas.paste(art, (46, 46), mask)

    gold = (226, 190, 120)
    draw.text((390, 56), str(info.get("类型") or "BOSS"),
              font=_load_card_font(20), fill=(150, 154, 168))
    draw.line((390, 92, 510, 92), fill=(70, 74, 88), width=2)
    draw.text((390, 104), str(info.get("名称") or "未知 BOSS"),
              font=_load_card_font(40, bold), fill=(248, 238, 216))
    if info.get("层级"):
        draw.text((390, 166), str(info["层级"]),
                  font=_load_card_font(22), fill=gold)
    line = "　".join(
        f"{label} {info[key]}"
        for label, key in (("五行", "五行"), ("速度", "速度"))
        if info.get(key)
    )
    if line:
        draw.text((390, 208), line, font=_load_card_font(21), fill=(168, 172, 186))

    cells = [(label, value) for label, value in _boss_stat_pairs(info)
             if label in ("当前血量", "防御", "攻击", "反击伤害")][:4]
    y = 388
    for index, (label, value) in enumerate(cells):
        cx = 46 + (index % 2) * 396
        cy = y + (index // 2) * 96
        draw.rounded_rectangle((cx, cy, cx + 372, cy + 80), radius=16, fill=(24, 27, 36))
        draw.text((cx + 22, cy + 12), label,
                  font=_load_card_font(18), fill=(130, 134, 148))
        draw.text((cx + 22, cy + 38), _fit_text(draw, value, 28, 320),
                  font=_load_card_font(28), fill=(240, 240, 246))

    y = 388 + max(1, (len(cells) + 1) // 2) * 96 + 24
    if info.get("词条"):
        draw.text((46, y), f"◆ 词条 · {info['词条']}",
                  font=_load_card_font(24), fill=gold)
        y += 42
    if info.get("词条说明"):
        y = _draw_card_lines(draw, 46, y, _wrap_card_lines(str(info["词条说明"]), 23, width - 92),
                             23, (196, 200, 210), 38) + 14
    for key, tone in (("警告", (232, 176, 96)), ("提示", (150, 190, 226))):
        if info.get(key):
            icon = "⚠️ " if key == "警告" else "💡 "
            y = _draw_card_lines(draw, 46, y, _wrap_card_lines(icon + str(info[key]), 23, width - 92),
                                 23, tone, 38) + 10
    if info.get("台词"):
        y = _draw_card_lines(draw, 46, y + 8, _wrap_card_lines(str(info["台词"]), 25, width - 92),
                             25, (206, 208, 218), 44) + 26

    canvas = canvas.crop((0, 0, width, min(1800, y + 74)))
    draw = ImageDraw.Draw(canvas)
    draw.line((46, canvas.height - 62, width - 46, canvas.height - 62),
              fill=(52, 56, 70), width=1)
    draw.text((width // 2, canvas.height - 40), str(info.get("页脚") or ""),
              font=_load_card_font(19), fill=(120, 124, 138), anchor="ma")

    path = os.path.join(tempfile.gettempdir(), f"000123_bossdark_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] BOSS 战斗卡已生成：{width}x{canvas.height} → {path}")
    return path


def _art_aspect(source: str) -> float:
    """量立绘的高宽比，量不到就按竖图估 1.4。"""
    from PIL import Image

    path = _normalize_source(source)
    try:
        with Image.open(path) as im:
            return im.height / max(1, im.width)
    except Exception:
        return 1.4


def _render_receipt_card(info: dict) -> str:
    """银行小票风回执（取款/放款/还款）。

    Args:
        info: 标题、副标题、金额、单位、明细行、备注、页脚。

    Returns:
        渲染出的 JPEG 路径。
    """
    from PIL import Image, ImageDraw

    bold = (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS
    width = 640
    pad = 40
    canvas = Image.new("RGB", (width, 1200), (250, 249, 246))
    draw = ImageDraw.Draw(canvas)

    y = 46
    draw.text((width // 2, y), str(info.get("标题") or "银行凭条"),
              font=_load_card_font(30, bold), fill=(46, 46, 52), anchor="ma")
    y += 48
    if info.get("副标题"):
        draw.text((width // 2, y), str(info["副标题"]), font=_load_card_font(18),
                  fill=(148, 146, 142), anchor="ma")
        y += 34
    draw.line((pad, y, width - pad, y), fill=(206, 202, 194), width=2)
    y += 36

    amount = str(info.get("金额") or "")
    if amount:
        draw.text((width // 2, y), amount, font=_load_card_font(62, bold),
                  fill=(38, 38, 44), anchor="ma")
        y += 78
        unit = str(info.get("单位") or "")
        if unit:
            draw.text((width // 2, y), unit, font=_load_card_font(20),
                      fill=(150, 148, 144), anchor="ma")
            y += 32
    y += 8

    rows = [(str(k), str(v)) for k, v in (info.get("明细") or [])]
    for label, value in rows:
        draw.text((pad, y), label, font=_load_card_font(20), fill=(140, 138, 134))
        draw.text((width - pad, y), value, font=_load_card_font(22), fill=(52, 52, 58),
                  anchor="ra")
        label_w = draw.textlength(label, font=_load_card_font(20))
        dots = "." * max(3, int((width - 2 * pad - 150 - label_w) / 9))
        draw.text((pad + label_w + 8, y + 5), dots, font=_load_card_font(17),
                  fill=(216, 212, 204))
        y += 44

    if info.get("备注"):
        y += 6
        draw.line((pad, y, width - pad, y), fill=(226, 222, 214), width=1)
        y += 18
        y = _draw_card_lines(draw, pad, y, _wrap_card_lines(str(info["备注"]), 19, width - 2 * pad),
                             19, (140, 138, 134), 30)

    y += 26
    draw.line((pad, y, width - pad, y), fill=(206, 202, 194), width=2)
    y += 26
    if info.get("页脚"):
        draw.text((width // 2, y), str(info["页脚"]), font=_load_card_font(18),
                  fill=(160, 158, 152), anchor="ma")
        y += 30
    y += 30

    canvas = canvas.crop((0, 0, width, y))
    path = os.path.join(tempfile.gettempdir(), f"000123_receipt_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=92)
    logger.info(f"[000123] 银行凭条已生成：{width}x{y} → {path}")
    return path


def _stamp_dead_seal(canvas, center: tuple, size: int = 220) -> None:
    """在立绘中央盖一枚灰色「已阵亡」章。

    Args:
        canvas: 目标画布（RGB）。
        center: 章的中心坐标。
        size: 章的外径。
    """
    from PIL import Image, ImageDraw

    seal = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sd = ImageDraw.Draw(seal)
    tone = (206, 208, 214, 235)
    # 先垫一层半透明暗底，浅色立绘上也能看清
    sd.ellipse((2, 2, size - 2, size - 2), fill=(10, 12, 18, 108))
    sd.ellipse((6, 6, size - 6, size - 6), outline=tone, width=max(5, size // 26))
    sd.ellipse((size * 0.13, size * 0.13, size * 0.87, size * 0.87),
               outline=(206, 208, 214, 130), width=2)
    text = "已 阵 亡"
    font = _load_card_font(int(size * 0.20), (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS)
    sd.text((size / 2, size / 2 - size * 0.04), text, font=font, fill=tone, anchor="mm")
    sd.text((size / 2, size / 2 + size * 0.16), "D E F E A T E D",
            font=_load_card_font(int(size * 0.062)), fill=(206, 208, 214, 190), anchor="mm")
    seal = seal.rotate(-13, resample=Image.BICUBIC)
    canvas.paste(seal, (int(center[0] - seal.width / 2), int(center[1] - seal.height / 2)), seal)


def _draw_boss_text_block(draw, info: dict, width: int, y0: int, bold) -> int:
    """从 y0 起向下画 BOSS 卡的整块文字（类型/名称/层级/属性/词条/台词）。

    抽出来是为了让「上图下文」和「满幅海报」两种版式共用同一套文字排版，
    只改起点，不改内容顺序。

    Args:
        draw: 目标绘制对象。
        info: BOSS 数据字典。
        width: 画布宽度。
        y0: 文字块起始 y。
        bold: 粗体字体候选链。

    Returns:
        画完之后的 y 坐标。
    """
    gold = (226, 190, 120)
    y = y0
    draw.text((46, y), str(info.get("类型") or "BOSS"),
              font=_load_card_font(20), fill=(226, 222, 214))
    y += 26
    name = _fit_text(draw, str(info.get("名称") or "未知 BOSS"), 44, width - 92)
    draw.text((46, y), name, font=_load_card_font(44, bold), fill=(250, 246, 238))
    y += 62
    if info.get("层级"):
        draw.text((46, y), str(info["层级"]), font=_load_card_font(22), fill=gold)
        y += 44

    pairs = _boss_stat_pairs(info)[:6]
    for index, (label, value) in enumerate(pairs):
        cx = 46 + (index % 3) * 258
        cy = y + (index // 3) * 92
        draw.text((cx, cy), label, font=_load_card_font(18), fill=(136, 140, 154))
        draw.text((cx, cy + 28), _fit_text(draw, value, 26, 230),
                  font=_load_card_font(26), fill=(240, 240, 246))
    y += ((len(pairs) + 2) // 3) * 92 + 6

    draw.line((46, y, width - 46, y), fill=(56, 60, 74), width=1)
    y += 24
    if info.get("词条"):
        draw.text((46, y), f"◆ 词条 · {info['词条']}", font=_load_card_font(24), fill=gold)
        y += 42
    if info.get("词条说明"):
        y = _draw_card_lines(draw, 46, y, _wrap_card_lines(str(info["词条说明"]), 23, width - 92),
                             23, (192, 196, 208), 38) + 12
    for key, tone in (("警告", (232, 176, 96)), ("提示", (150, 190, 226))):
        if info.get(key):
            icon = "⚠️ " if key == "警告" else "💡 "
            y = _draw_card_lines(draw, 46, y, _wrap_card_lines(icon + str(info[key]), 23, width - 92),
                                 23, tone, 38) + 10
    if info.get("台词"):
        y = _draw_card_lines(draw, 46, y + 6, _wrap_card_lines(str(info["台词"]), 25, width - 92),
                             25, (204, 206, 216), 44) + 12
    return y


def _render_boss_detail_poster(info: dict, source: str) -> str:
    """超长立绘用的 BOSS 卡：整图铺满当背景，文字压在底部。

    和「上图下文」的区别：不再在图片下面留一块纯背景色，而是让立绘一直铺到
    卡片底边；只在纵向做轻微裁切（卡片高度贴着图片比例走 1000~1500），
    所以长图的头、脚都能保住。

    Args:
        info: BOSS 数据字典。
        source: 立绘路径。

    Returns:
        渲染出的 JPEG 路径。
    """
    from PIL import Image, ImageDraw

    bold = (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS
    width = 860
    aspect = _art_aspect(source) if source else 1.7
    height = max(1000, min(1500, int(width * aspect)))
    base = (16, 18, 26)
    if aspect <= 1.0:
        # 横幅/方图：整张图等比缩进画面（左右或上下留白用同图模糊补），不裁主体
        canvas = _fit_art(source, width, height) if source else None
    else:
        canvas = _cover_art(source, width, height)
    if canvas is None:
        canvas = _placeholder_art(width, height)

    # 底部压暗：38% 起渐深，下半部分接近不透明，保证压在画上的文字可读
    veil = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    vd = ImageDraw.Draw(veil)
    start = int(height * 0.38)
    for y in range(start, height):
        t = (y - start) / max(1, height - start)
        vd.line((0, y, width, y), fill=base + (int(230 * min(1.0, t * 2.4)),))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), veil).convert("RGB")
    if info.get("已阵亡"):
        _stamp_dead_seal(canvas, (width // 2, int(height * 0.34)), 230)

    # 先把文字画在透明层上量高度，再贴到底部，做到「文字位置不变、只是改背景」
    layer = Image.new("RGBA", (width, 1100), (0, 0, 0, 0))
    end_y = _draw_boss_text_block(ImageDraw.Draw(layer), info, width, 0, bold)
    layer = layer.crop((0, 0, width, max(1, end_y)))
    top = max(int(height * 0.32), height - layer.height - 34)
    canvas.paste(layer, (0, top), layer)

    draw = ImageDraw.Draw(canvas)
    draw.text((width // 2, height - 34), str(info.get("页脚") or ""),
              font=_load_card_font(19), fill=(160, 164, 178), anchor="ma")

    path = os.path.join(tempfile.gettempdir(), f"000123_bossposter_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] BOSS 图鉴卡（满幅海报）已生成：{width}x{height} → {path}")
    return path


def _render_boss_detail_stack(info: dict, source: str) -> str:
    """宽/方立绘用的 BOSS 卡：上图下文，宽 860。

    Args:
        info: BOSS 数据字典。
        source: 立绘路径。

    Returns:
        渲染出的 JPEG 路径。
    """
    from PIL import Image, ImageDraw

    bold = (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS
    width = 860
    # 立绘完整显示：高度跟着图片比例走（420~760），宽图不会被裁到只剩身体
    aspect = _art_aspect(source) if source else 1.2
    if 0.95 <= aspect <= 1.35:
        # 方图：裁成 860×860，上下左右留白等长
        art_h = width
    else:
        art_h = max(420, min(760, int(width * aspect)))
    base = (16, 18, 26)
    canvas = Image.new("RGB", (width, 1600), base)
    art = _fit_art(source, width, art_h) if source else _placeholder_art(width, art_h)
    canvas.paste(art, (0, 0))
    veil = Image.new("RGBA", (width, art_h), (0, 0, 0, 0))
    vd = ImageDraw.Draw(veil)
    for y in range(art_h):
        if y < art_h * 0.45:
            continue
        t = (y - art_h * 0.45) / (art_h * 0.55)
        vd.line((0, y, width, y), fill=base + (int(235 * t ** 1.3),))
    canvas.paste(Image.alpha_composite(canvas.crop((0, 0, width, art_h)).convert("RGBA"),
                                       veil).convert("RGB"), (0, 0))
    if info.get("已阵亡"):
        # 已击败的 BOSS 在立绘中央盖灰章，避免误以为还能打
        _stamp_dead_seal(canvas, (width // 2, int(art_h * 0.52)), 230)
    draw = ImageDraw.Draw(canvas)

    gold = (226, 190, 120)
    draw.text((46, art_h - 132), str(info.get("类型") or "BOSS"),
              font=_load_card_font(20), fill=(208, 204, 196))
    name = _fit_text(draw, str(info.get("名称") or "未知 BOSS"), 44, width - 92)
    draw.text((46, art_h - 106), name, font=_load_card_font(44, bold), fill=(250, 246, 238))
    if info.get("层级"):
        draw.text((46, art_h - 44), str(info["层级"]), font=_load_card_font(22), fill=gold)

    y = art_h + 34
    pairs = _boss_stat_pairs(info)[:6]
    for index, (label, value) in enumerate(pairs):
        cx = 46 + (index % 3) * 258
        cy = y + (index // 3) * 92
        draw.text((cx, cy), label, font=_load_card_font(18), fill=(136, 140, 154))
        draw.text((cx, cy + 28), _fit_text(draw, value, 26, 230),
                  font=_load_card_font(26), fill=(240, 240, 246))
    y += ((len(pairs) + 2) // 3) * 92 + 10

    draw.line((46, y, width - 46, y), fill=(56, 60, 74), width=1)
    y += 24
    if info.get("词条"):
        draw.text((46, y), f"◆ 词条 · {info['词条']}", font=_load_card_font(24), fill=gold)
        y += 42
    if info.get("词条说明"):
        y = _draw_card_lines(draw, 46, y, _wrap_card_lines(str(info["词条说明"]), 23, width - 92),
                             23, (192, 196, 208), 38) + 12
    for key, tone in (("警告", (232, 176, 96)), ("提示", (150, 190, 226))):
        if info.get(key):
            icon = "⚠️ " if key == "警告" else "💡 "
            y = _draw_card_lines(draw, 46, y, _wrap_card_lines(icon + str(info[key]), 23, width - 92),
                                 23, tone, 38) + 10
    if info.get("台词"):
        y = _draw_card_lines(draw, 46, y + 6, _wrap_card_lines(str(info["台词"]), 25, width - 92),
                             25, (204, 206, 216), 44) + 20

    height = max(620, min(1600, y + 74))
    canvas = canvas.crop((0, 0, width, height))
    draw = ImageDraw.Draw(canvas)
    draw.text((width // 2, height - 40), str(info.get("页脚") or ""),
              font=_load_card_font(19), fill=(118, 122, 136), anchor="ma")

    path = os.path.join(tempfile.gettempdir(), f"000123_bossstack_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] BOSS 图鉴卡（上图下文）已生成：{width}x{height} → {path}")
    return path


def _render_boss_detail_wide(info: dict, source: str) -> str:
    """图鉴用的横向 BOSS 卡：左立绘占 6、右信息占 4，高度随立绘比例伸缩。

    Args:
        info: BOSS 数据字典。
        source: 立绘路径。

    Returns:
        渲染出的 JPEG 路径。
    """
    from PIL import Image, ImageDraw

    bold = (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS
    width = 1080
    art_w = 640  # 6 : 4（立绘 640 / 文字 440）
    text_x = art_w + 26
    text_w = width - text_x - 52
    base = (17, 18, 24)
    # 竖图给高一点、横图矮一点；先按 1000 高铺满作画，最后按内容裁
    aspect_h = int(min(880, max(560, art_w * _art_aspect(source))))
    draw_h = 1000

    canvas = Image.new("RGB", (width, draw_h), base)
    art = _cover_art(source, art_w, draw_h)
    if art is None:
        art = _placeholder_art(art_w, draw_h)
    mask = Image.new("L", (art_w, draw_h), 255)
    md = ImageDraw.Draw(mask)
    # 立绘尽可能完整（等比 contain），不够的地方用底色留白补，右半加渐变压暗给文字让位
    canvas = Image.new("RGB", (width, draw_h), base)
    try:
        art = Image.open(source).convert("RGB") if source else None
    except Exception:
        art = None
    if art is not None and art.width > 0 and art.height > 0:
        scale = min(width / art.width, draw_h / art.height)
        pw, ph = max(1, int(art.width * scale)), max(1, int(art.height * scale))
        art = art.resize((pw, ph), Image.LANCZOS)
        # 先贴在画布顶部，最终卡片高度确定后再整体居中（见函数末尾）
        canvas.paste(art, ((width - pw) // 2, 0))
    scrim = Image.new("RGBA", (width, draw_h), (0, 0, 0, 0))
    sd2 = ImageDraw.Draw(scrim)
    fade_from = art_w - 150
    for x in range(width):
        if x < fade_from:
            continue
        t = min(1.0, (x - fade_from) / 190.0)
        sd2.line((x, 0, x, draw_h), fill=base + (int(238 * t ** 0.9),))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), scrim).convert("RGB")
    if info.get("已阵亡"):
        _stamp_dead_seal(canvas, (art_w // 2, 360), 250)
    # 文字先画在独立透明层，量出真实高度后再决定卡片高度、让立绘上下留白对称
    strip = canvas.copy()
    layer = Image.new("RGBA", (width, draw_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)

    gold = (226, 190, 120)
    draw.text((text_x, 54), str(info.get("类型") or "BOSS"),
              font=_load_card_font(20), fill=(146, 150, 164))
    name = _fit_text(draw, str(info.get("名称") or "未知 BOSS"), 38, text_w)
    draw.text((text_x, 88), name, font=_load_card_font(38, bold), fill=(248, 238, 216))
    if info.get("层级"):
        draw.text((text_x, 146), str(info["层级"]), font=_load_card_font(21), fill=gold)
    draw.line((text_x, 186, width - 52, 186), fill=(58, 62, 76), width=1)

    pairs = _boss_stat_pairs(info)[:8]
    pitch = text_w // 2
    for index, (label, value) in enumerate(pairs):
        cx = text_x + (index % 2) * pitch
        cy = 210 + (index // 2) * 82
        draw.text((cx, cy), label, font=_load_card_font(18), fill=(124, 128, 142))
        draw.text((cx, cy + 25), _fit_text(draw, value, 24, pitch - 14),
                  font=_load_card_font(24), fill=(238, 238, 246))

    y = 210 + ((len(pairs) + 1) // 2) * 82 + 22
    if info.get("词条说明"):
        y = _draw_card_lines(draw, text_x, y, _wrap_card_lines(str(info["词条说明"]), 21, text_w),
                             21, (176, 180, 192), 34) + 4
    for key, tone in (("警告", (222, 168, 92)), ("提示", (146, 184, 220))):
        if info.get(key):
            icon = "⚠️ " if key == "警告" else "💡 "
            y = _draw_card_lines(draw, text_x, y + 6, _wrap_card_lines(icon + str(info[key]), 21, text_w),
                                 21, tone, 34)
    if info.get("台词"):
        y = _draw_card_lines(draw, text_x, y + 14, _wrap_card_lines(str(info["台词"]), 22, text_w),
                             22, (200, 202, 214), 38) + 10

    # 卡片高度：文字区与「立绘 + 上下留白」取大者；立绘按最终高度居中贴，上下留白相等
    ph = int(locals().get("ph", 0))
    bbox = layer.getbbox()
    content_bottom = bbox[3] if bbox else 0
    height = int(min(draw_h, max(aspect_h, content_bottom + 66, ph + 60)))
    canvas = Image.new("RGB", (width, height), base)
    if ph:
        off = max(0, (height - ph) // 2)
        canvas.paste(strip.crop((0, 0, width, min(ph, height))), (0, off))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), layer.crop((0, 0, width, height))).convert("RGB")
    draw = ImageDraw.Draw(canvas)
    draw.text((width - 52, height - 32), str(info.get("页脚") or ""),
              font=_load_card_font(18), fill=(116, 120, 134), anchor="ra")
    path = os.path.join(tempfile.gettempdir(), f"000123_bossview_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] BOSS 图鉴卡已生成：{width}x{height} → {path}")
    return path


def _placeholder_art(width: int, height: int, label: str = "(无)") -> object:
    """画一块灰底占位图，立绘缺失时顶上，别让卡片直接空白。"""
    from PIL import Image, ImageDraw

    art = Image.new("RGB", (width, height), (247, 247, 247))
    draw = ImageDraw.Draw(art)
    draw.rounded_rectangle(
        (0, 0, width - 1, height - 1), radius=18, outline=(226, 226, 226), width=2
    )
    _draw_card_lines(
        draw,
        _centered_line_x(label, 24, width),
        height // 2 - 15,
        [label],
        24,
        (168, 168, 168),
        30,
    )
    return art


_PET_RARITY_COLOR = {
    "C": (140, 152, 164),
    "B": (108, 160, 220),
    "A": (150, 128, 226),
    "S": (226, 176, 92),
    "SS": (238, 132, 96),
    "SSS": (232, 96, 140),
}
_PET_STARS = {"C": 1, "B": 2, "A": 3, "S": 4, "SS": 5, "SSS": 6}
_PET_BG_TOP = (34, 27, 56)
_PET_BG_BOTTOM = (17, 15, 26)


def _pet_tone(rarity: str) -> tuple:
    """稀有度主题色，占位/未知返回中性灰。"""
    return _PET_RARITY_COLOR.get(str(rarity or ""), (150, 152, 158))


def _pet_bg(width: int, height: int):
    """紫黑渐变底：卡牌风格的统一背景。"""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (width, height), _PET_BG_BOTTOM)
    draw = ImageDraw.Draw(img)
    for y in range(height):
        k = y / max(1, height - 1)
        draw.line((0, y, width, y), fill=tuple(
            int(_PET_BG_TOP[i] * (1 - k) + _PET_BG_BOTTOM[i] * k) for i in range(3)))
    return img


def _pet_art(source: str, w: int, h: int, radius: int = 18, ring=None):
    """把立绘 cover 裁成圆角矩形，可按稀有度描边；失败退回灰底占位。"""
    from PIL import Image, ImageDraw

    try:
        raw = Image.open(_normalize_source(source)).convert("RGB")
    except Exception:
        raw = _placeholder_art(w, h).convert("RGB")
    scale = max(w / raw.width, h / raw.height)
    raw = raw.resize((max(w, int(raw.width * scale)), max(h, int(raw.height * scale))),
                     Image.LANCZOS)
    left, top = (raw.width - w) // 2, (raw.height - h) // 2
    raw = raw.crop((left, top, left + w, top + h))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=255)
    out = Image.new("RGB", (w, h), (16, 14, 24))
    out.paste(raw, (0, 0), mask)
    if ring:
        ImageDraw.Draw(out).rounded_rectangle((1, 1, w - 2, h - 2), radius=radius,
                                              outline=ring, width=3)
    return out


def _pet_pips(draw, x: int, y: int, bond: int, count: int = 10, step: int = 26,
              bar: int = 20, tone: tuple = (232, 120, 156)) -> None:
    """把亲密画成十格能量条，比一行小字更容易一眼看出。"""
    filled = round(max(0, min(100, int(bond))) / 100 * count)
    for i in range(count):
        bx = x + i * step
        draw.rounded_rectangle((bx, y, bx + bar, y + 10), radius=4,
                               fill=tone if i < filled else (56, 50, 78))


def _render_pet_card_legacy(info: dict, source: str) -> str:
    """把 000123 传来的灵宠数据画成图鉴卡：立绘 + 属性 + 被动 + 主动。

    Args:
        info: 000123 挂在 image 段 data 里的 pet 字典。
        source: 立绘本地路径。

    Returns:
        临时 JPG 的绝对路径。
    """
    from PIL import Image, ImageDraw

    width, pad = _CARD_WIDTH, _CARD_PAD
    inner = width - pad * 2
    try:
        art = _load_card_art(source, 440, inner)
    except Exception:
        art = _placeholder_art(inner, 320)

    name = str(info.get("名称") or "")
    rarity = str(info.get("稀有度") or "")
    rarity_name = str(info.get("稀有度名") or "")
    element = str(info.get("五行") or "")
    subtitle = " ｜ ".join(
        x
        for x in (
            f"【{rarity_name}·{rarity}】" if rarity else "",
            f"{element}属性" if element else "",
            f"Lv.{info.get('等级')}" if info.get("等级") else "",
        )
        if x
    )
    attrs = [
        (str(k), str(v))
        for k, v in (info.get("attrs") or [])
        if str(v or "").strip()
    ]
    paras = [str(p) for p in (info.get("段落") or []) if str(p or "").strip()]
    footer = str(info.get("页脚") or "")

    title_lines = _wrap_card_lines(name, 36, inner)
    body: list = []
    for index, para in enumerate(paras):
        if index:
            body.append("")
        body.extend(_wrap_card_lines(para, 25, inner))

    row_h = 46
    attr_rows = (len(attrs) + 1) // 2
    height = pad + art.height + 22 + 54 * len(title_lines)
    if subtitle:
        height += 34
    height += 28 + attr_rows * row_h + 18
    height += 42 * len(body)
    if footer:
        height += 40
    height += pad + 120

    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    y = pad
    canvas.paste(art, (pad + (inner - art.width) // 2, y))
    y += art.height + 22
    y = _draw_card_lines(draw, pad, y, title_lines, 36, (20, 20, 20), 54)
    if subtitle:
        y = _draw_card_lines(draw, pad, y, [subtitle], 22, (128, 128, 128), 34)
    y += 8
    draw.line([(pad, y), (width - pad, y)], fill=(226, 226, 226), width=2)
    y += 18
    col_w = inner // 2
    for i, (key, value) in enumerate(attrs):
        cx = pad + (i % 2) * col_w
        cy = y + (i // 2) * row_h
        _draw_card_lines(draw, cx, cy, [key], 22, (140, 140, 140), row_h)
        _draw_card_lines(
            draw, cx + max(88, 23 * len(key) + 14), cy, [value], 25, (32, 32, 32), row_h
        )
    y += attr_rows * row_h + 18
    y = _draw_card_lines(draw, pad, y, body, 25, (72, 72, 72), 42)
    if footer:
        y += 10
        footer_width = sum(_card_fonts(20)[1](ch)[0].getlength(ch) for ch in footer)
        _draw_card_lines(
            draw,
            max(pad, (width - int(footer_width)) // 2),
            y,
            [footer],
            20,
            (160, 160, 160),
            34,
        )
        y += 34
    canvas = canvas.crop((0, 0, width, min(height, y + pad)))

    path = os.path.join(
        tempfile.gettempdir(),
        f"000123_pet_{int(time.time() * 1000)}_{random.randint(100, 999)}.jpg",
    )
    canvas.save(path, "JPEG", quality=90)
    logger.info(f"[000123] 灵宠详情卡已生成：{width}x{canvas.height} → {path}")
    return path


def _render_pet_pair_card_legacy(info: dict) -> str:
    """出战位 + 携带位双卡：各一张立绘，右侧属性 / 亲密条。

    Args:
        info: 000123 挂在 image 段 data["pet_pair"] 里的字典。

    Returns:
        临时 JPG 的绝对路径。
    """
    import tempfile
    import time

    from PIL import Image, ImageDraw

    width, pad = _CARD_WIDTH, _CARD_PAD
    inner = width - pad * 2
    slots = info.get("槽位") or []

    canvas = Image.new("RGB", (width, 1240), (247, 246, 242))
    draw = ImageDraw.Draw(canvas)
    _draw_card_lines(draw, _centered_line_x("我 的 灵 宠", 32, width), 44,
                     ["我 的 灵 宠"], 32, (34, 34, 38), 42)

    top = 118
    block_h = 372
    art_size = 224
    for i, slot in enumerate(slots[:2]):
        y0 = top + i * (block_h + 16)
        draw.rounded_rectangle((pad, y0, width - pad, y0 + block_h), radius=22,
                               fill=(255, 255, 255), outline=(232, 230, 224), width=2)
        tag = str(slot.get("tag") or ("出战" if i == 0 else "携带"))
        tone = (56, 128, 96) if tag == "出战" else (122, 96, 168)
        draw.rounded_rectangle((pad + 18, y0 + 16, pad + 92, y0 + 48), radius=16, fill=tone)
        _draw_card_lines(draw, pad + 32, y0 + 22, [tag], 20, (255, 255, 255), 26)

        try:
            art = _load_card_art(str(slot.get("file") or ""), art_size, art_size)
        except Exception:
            art = None
        if art is None:
            art = _placeholder_art(art_size, art_size)
        canvas.paste(art, (pad + 18, y0 + 58))

        tx = pad + 18 + art_size + 26
        tw = width - pad - tx - 20
        name = _fit_text(draw, str(slot.get("名称") or "（空）"), 28, tw)
        _draw_card_lines(draw, tx, y0 + 56, [name], 28, (32, 32, 36), 38)
        sub = " ｜ ".join(
            x for x in (
                f"【{slot.get('稀有度名')}·{slot.get('稀有度')}】" if slot.get("稀有度") else "",
                f"{slot.get('五行')}属性" if slot.get("五行") else "",
                f"Lv.{slot.get('等级')}" if slot.get("等级") else "",
            ) if x
        ) or "——"
        _draw_card_lines(draw, tx, y0 + 100, [sub], 19, (120, 120, 126), 27)

        bond = int(slot.get("亲密") or 0)
        _draw_card_lines(draw, tx, y0 + 140, [f"💗 亲密 {bond}/100"], 19, (150, 110, 120), 27)
        bar_y = y0 + 176
        draw.rounded_rectangle((tx, bar_y, tx + tw, bar_y + 10), radius=5, fill=(236, 233, 228))
        if bond > 0:
            draw.rounded_rectangle((tx, bar_y, tx + max(10, int(tw * bond / 100)), bar_y + 10),
                                   radius=5, fill=(214, 128, 146))

        attr = str(slot.get("属性") or "效果型")
        _draw_card_lines(draw, tx, y0 + 202,
                         _wrap_card_lines(f"属性：{attr}", 19, tw), 19, (86, 86, 92), 26)
        passive = str(slot.get("被动") or "")
        if passive:
            _draw_card_lines(draw, tx, y0 + 246,
                             _wrap_card_lines(passive, 19, tw), 19, (86, 86, 92), 26)
        active = str(slot.get("主动") or "")
        if active:
            _draw_card_lines(draw, tx, y0 + 302,
                             _wrap_card_lines(active, 18, tw), 18, (96, 88, 120), 24)

    footer = str(info.get("页脚") or "出战会追击 · 携带给全域加成")
    _draw_card_lines(draw, _centered_line_x(footer, 18, width), top + 2 * (block_h + 16) + 18,
                     [footer], 18, (150, 148, 144), 26)
    height = top + 2 * (block_h + 16) + 62
    canvas = canvas.crop((0, 0, width, height))

    path = tempfile.gettempdir() + f"/000123_petpair_{int(time.time() * 1000)}.jpg"
    canvas.save(path, "JPEG", quality=90)
    logger.info(f"[000123] 灵宠双卡已生成：{width}x{height} → {path}")
    return path


def _render_pet_gallery_legacy(items: list, title: str = "") -> str:
    """把多只灵宠拼成一张长图：两列网格，每格立绘 + 名字 + 品质等级。

    Args:
        items: [{"file": 本地路径, "名称": .., "稀有度": .., "稀有度名": ..,
                 "五行": .., "等级": ..}, ...]，没有立绘的条目留空显示「(无)」。
        title: 图顶部的标题，可为空，居中显示。

    Returns:
        临时 JPG 的绝对路径。

    Raises:
        ValueError: 一条灵宠都没有时抛出，调用方回退成直接发原图。
    """
    from PIL import Image, ImageDraw

    width, pad = _CARD_WIDTH, _CARD_PAD
    inner = width - pad * 2
    gap = 16
    cell_w = (inner - gap) // 2
    thumb_h = cell_w
    cells: list = []
    for item in items:
        try:
            art = _load_card_art(str(item.get("file") or ""), thumb_h, cell_w)
        except Exception:
            art = None
        cells.append((art, item))
    if not cells:
        raise ValueError("灵宠拼图没有可用的立绘")

    rows = (len(cells) + 1) // 2
    cell_h = thumb_h + 84
    height = pad + (48 if title else 0) + rows * cell_h + pad + 20
    canvas = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    y = pad
    if title:
        label = _clean_card_text(title)
        y = _draw_card_lines(
            draw, _centered_line_x(label, 30, width), y, [label], 30, (30, 30, 30), 48
        )
    for index, (art, item) in enumerate(cells):
        cx = pad + (index % 2) * (cell_w + gap)
        cy = y + (index // 2) * cell_h
        if art is None:
            # 没立绘也要占位，否则整格里只剩名字，看着像漏图
            draw.rounded_rectangle(
                (cx, cy, cx + cell_w, cy + thumb_h),
                radius=16,
                fill=(247, 247, 247),
                outline=(226, 226, 226),
                width=2,
            )
            _draw_card_lines(
                draw,
                cx + _centered_line_x("(无)", 22, cell_w),
                cy + thumb_h // 2 - 14,
                ["(无)"],
                22,
                (168, 168, 168),
                28,
            )
        else:
            canvas.paste(art, (cx + (cell_w - art.width) // 2, cy + thumb_h - art.height))
        name = str(item.get("名称") or "")
        rarity = str(item.get("稀有度") or "")
        element = str(item.get("五行") or "")
        line = " ".join(
            x
            for x in (
                f"【{item.get('稀有度名') or rarity}】" if rarity else "",
                f"{element}" if element else "",
                f"Lv.{item.get('等级')}" if item.get("等级") else "",
            )
            if x
        )
        _draw_card_lines(
            draw, cx, cy + thumb_h + 8, _wrap_card_lines(name, 24, cell_w), 24,
            (32, 32, 32), 30,
        )
        _draw_card_lines(
            draw, cx, cy + thumb_h + 42, _wrap_card_lines(line, 20, cell_w), 20,
            (140, 140, 140), 26,
        )
    canvas = canvas.crop((0, 0, width, min(height, y + rows * cell_h + pad)))
    path = os.path.join(
        tempfile.gettempdir(),
        f"000123_pets_{int(time.time() * 1000)}_{random.randint(100, 999)}.jpg",
    )
    canvas.save(path, "JPEG", quality=90)
    logger.info(f"[000123] 灵宠拼图已生成：{width}x{canvas.height} → {path}")
    return path


def _rank_rows(spec: dict) -> tuple:
    """Return (title, subtitle, footer, rows) from a rank spec."""
    rows = [r for r in (spec.get("rows") or []) if isinstance(r, dict)][:10]
    return (str(spec.get("title") or "排行榜"), str(spec.get("subtitle") or ""),
            str(spec.get("footer") or ""), rows)


def _render_rank_podium(spec: dict) -> str:
    """Render a podium style leaderboard (top 3 on steps).

    Args:
        spec: Card payload with title/subtitle/footer and rows.

    Returns:
        Path of the rendered JPEG.
    """
    from PIL import Image, ImageDraw

    width = 860
    pad = 26
    title, subtitle, footer, rows = _rank_rows(spec)
    if not rows:
        raise ValueError("排行榜没有条目")
    rest = rows[3:]
    height = 420 + len(rest) * 54 + (96 if footer else 50)
    canvas = Image.new("RGB", (width, height), (250, 249, 246))
    draw = ImageDraw.Draw(canvas)

    draw.text((pad, 40), title, font=_load_card_font(34, (r"C:\Windows\Fonts\msyhbd.ttc",)
                                                     + _CARD_FONTS), fill=(32, 32, 38))
    if subtitle:
        draw.text((pad, 90), subtitle, font=_load_card_font(20), fill=(146, 142, 134))

    base = 380
    steps = [(2, 150), (1, 200), (3, 120)]  # (rank, height) 中间最高
    colors = {1: (206, 158, 62), 2: (176, 180, 188), 3: (188, 132, 92)}
    col_w = 220
    for index, (rank, step_h) in enumerate(steps):
        if rank > len(rows):
            continue                        # 不足 3 人时跳过空位，避免 IndexError
        cx = width // 2 + (index - 1) * (col_w + 18)
        top = base - step_h
        draw.rounded_rectangle((cx - col_w // 2, top, cx + col_w // 2, base), radius=18,
                               fill=colors[rank])
        item = rows[rank - 1]
        name = _fit_text(draw, str(item.get("name") or ""), 22, col_w - 30)
        draw.text((cx, top - 34), name, font=_load_card_font(22), fill=(56, 56, 62),
                  anchor="ma")
        if rank == 1:  # 冠军小皇冠，纯图元绘制，不依赖字体
            crown = [(cx - 30, top + 62), (cx - 22, top + 34), (cx - 10, top + 52),
                     (cx, top + 26), (cx + 10, top + 52), (cx + 22, top + 34),
                     (cx + 30, top + 62)]
            draw.polygon(crown, fill=(255, 255, 255, 235))
        draw.text((cx, top + step_h - 96), f"NO.{rank}", font=_load_card_font(20),
                  fill=(255, 255, 255), anchor="ma")
        value = str(item.get("value") or "")
        if value:
            draw.text((cx, top + step_h - 56), _fit_text(draw, value, 20, col_w - 24),
                      font=_load_card_font(20), fill=(255, 255, 255), anchor="ma")

    y = base + 30
    for index, item in enumerate(rest, start=4):
        draw.text((pad + 6, y + 2), f"{index}", font=_load_card_font(22), fill=(168, 164, 156))
        draw.text((pad + 46, y), _fit_text(draw, str(item.get("name") or ""), 24, 520),
                  font=_load_card_font(24), fill=(52, 52, 58))
        value = str(item.get("value") or "")
        if value:
            draw.text((width - pad, y + 2), value, font=_load_card_font(22),
                      fill=(126, 122, 116), anchor="ra")
        draw.line((pad, y + 44, width - pad, y + 44), fill=(236, 232, 224), width=1)
        y += 54

    if footer:
        draw.text((width // 2, height - 44), footer, font=_load_card_font(20),
                  fill=(150, 146, 140), anchor="ma")

    path = os.path.join(tempfile.gettempdir(), f"000123_rankp_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] 领奖台排行榜已生成：{width}x{height} → {path}")
    return path


def _render_rank_dark(spec: dict) -> str:
    """Render a dark style leaderboard.

    Args:
        spec: Card payload with title/subtitle/footer and rows.

    Returns:
        Path of the rendered JPEG.
    """
    from PIL import Image, ImageDraw

    width = 860
    pad = 30
    title, subtitle, footer, rows = _rank_rows(spec)
    if not rows:
        raise ValueError("排行榜没有条目")
    height = 210 + len(rows) * 74 + (84 if footer else 44)
    canvas = Image.new("RGB", (width, height), (13, 15, 21))
    draw = ImageDraw.Draw(canvas)
    for y in range(min(height, 320)):
        tone = int(16 + 22 * (1 - y / 320))
        draw.line((0, y, width, y), fill=(tone, tone + 2, tone + 9))

    draw.text((pad, 44), title, font=_load_card_font(34, (r"C:\Windows\Fonts\msyhbd.ttc",)
                                                     + _CARD_FONTS), fill=(248, 238, 216))
    if subtitle:
        draw.text((pad, 96), subtitle, font=_load_card_font(20), fill=(136, 140, 154))
    draw.line((pad, 134, width - pad, 134), fill=(52, 56, 70), width=1)

    gold = (226, 190, 120)
    y = 162
    for index, item in enumerate(rows, start=1):
        name = _fit_text(draw, str(item.get("name") or ""), 26, 520)
        value = str(item.get("value") or "")
        if index <= 3:
            draw.text((pad, y - 6), f"{index:02d}", font=_load_card_font(44),
                      fill=gold)
        else:
            draw.text((pad, y + 4), f"{index:02d}", font=_load_card_font(24),
                      fill=(92, 98, 116))
        draw.text((pad + 76, y), name,
                  font=_load_card_font(26 if index <= 3 else 24),
                  fill=(250, 246, 238) if index <= 3 else (170, 174, 186))
        if value:
            draw.text((width - pad, y + 2), value, font=_load_card_font(22),
                      fill=gold if index <= 3 else (128, 132, 146), anchor="ra")
        y += 74
        if index < len(rows):
            draw.line((pad, y - 20, width - pad, y - 20), fill=(34, 38, 48), width=1)

    if footer:
        draw.text((width // 2, height - 40), footer, font=_load_card_font(19),
                  fill=(110, 114, 128), anchor="ma")

    path = os.path.join(tempfile.gettempdir(), f"000123_rankd_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] 深色排行榜已生成：{width}x{height} → {path}")
    return path


def _render_rank_cards(spec: dict) -> str:
    """Render a card-row style leaderboard.

    Args:
        spec: Card payload with title/subtitle/footer and rows.

    Returns:
        Path of the rendered JPEG.
    """
    from PIL import Image, ImageDraw

    width = 860
    pad = 26
    title, subtitle, footer, rows = _rank_rows(spec)
    if not rows:
        raise ValueError("排行榜没有条目")
    height = 202 + (len(rows) - 1) * 86 + (86 if footer else 30)
    canvas = Image.new("RGB", (width, height), (244, 241, 234))
    grad = ImageDraw.Draw(canvas)
    for gy in range(height):
        t = gy / max(1, height - 1)
        grad.line((0, gy, width, gy),
                  fill=(int(247 - 14 * t), int(243 - 18 * t), int(234 - 26 * t)))
    draw = ImageDraw.Draw(canvas)

    draw.text((pad, 38), title, font=_load_card_font(32, (r"C:\Windows\Fonts\msyhbd.ttc",)
                                                     + _CARD_FONTS), fill=(30, 30, 36))
    if subtitle:
        draw.text((pad, 84), subtitle, font=_load_card_font(19), fill=(140, 136, 128))

    accents = [(212, 84, 66), (208, 152, 60), (120, 150, 96)]
    y = 128
    for index, item in enumerate(rows, start=1):
        draw.rounded_rectangle((pad, y, width - pad, y + 74), radius=16, fill=(255, 255, 255),
                               outline=(230, 226, 216), width=1)
        accent = accents[index - 1] if index <= 3 else (186, 182, 174)
        draw.rounded_rectangle((pad, y, pad + 8, y + 74), radius=4, fill=accent)
        draw.text((pad + 30, y + 18), f"{index}", font=_load_card_font(30), fill=accent)
        name = _fit_text(draw, str(item.get("name") or ""), 25, 470)
        draw.text((pad + 82, y + 24), name, font=_load_card_font(25), fill=(44, 44, 50))
        value = str(item.get("value") or "")
        if value:
            draw.text((width - pad - 22, y + 26), value, font=_load_card_font(22),
                      fill=(120, 116, 110), anchor="ra")
        y += 86

    if footer:
        draw.text((width // 2, height - 44), footer, font=_load_card_font(19),
                  fill=(148, 144, 136), anchor="ma")

    path = os.path.join(tempfile.gettempdir(), f"000123_rankc_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] 卡片式排行榜已生成：{width}x{height} → {path}")
    return path


_RANK_RENDERERS = {
    "podium": _render_rank_podium,
    "dark": _render_rank_dark,
    "cards": _render_rank_cards,
}


def _render_rank_dispatch(spec: dict) -> str:
    """按 spec["style"] 选排行榜版式，缺省用浅色列表。

    Args:
        spec: 排行榜卡片载荷。

    Returns:
        Path of the rendered JPEG.
    """
    renderer = _RANK_RENDERERS.get(str(spec.get("style") or ""), _render_rank_card)
    return renderer(spec)


def _render_rank_card(spec: dict) -> str:
    """Render a leaderboard card (top 3 highlighted).

    Args:
        spec: title/subtitle/footer plus rows of {name, value}.

    Returns:
        Path of the rendered JPEG.
    """
    from PIL import Image, ImageDraw

    width = 860
    pad = 26
    rows = [r for r in (spec.get("rows") or []) if isinstance(r, dict)][:10]
    if not rows:
        raise ValueError("排行榜没有条目")
    height = 220 + len(rows) * 62 + (90 if spec.get("footer") else 44)
    canvas = Image.new("RGB", (width, height), (247, 246, 243))
    draw = ImageDraw.Draw(canvas)

    draw.text((pad, 40), str(spec.get("title") or "排行榜"),
              font=_load_card_font(34, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS),
              fill=(32, 32, 38))
    subtitle = str(spec.get("subtitle") or "")
    if subtitle:
        draw.text((pad, 90), subtitle, font=_load_card_font(20), fill=(146, 142, 134))
    draw.line((pad, 128, width - pad, 128), fill=(224, 220, 212), width=2)

    medals = [(214, 76, 62), (192, 140, 62), (150, 150, 156)]
    y = 156
    for index, item in enumerate(rows, start=1):
        name = str(item.get("name") or "")
        value = str(item.get("value") or "")
        if index <= 3:
            color = medals[index - 1]
            draw.ellipse((pad, y - 2, pad + 36, y + 34), fill=color)
            draw.text((pad + 18, y + 16), str(index), font=_load_card_font(20),
                      fill=(255, 255, 255), anchor="mm")
        else:
            draw.text((pad + 8, y + 4), f"{index}", font=_load_card_font(22),
                      fill=(160, 156, 148))
        draw.text((pad + 56, y), _fit_text(draw, name, 25, 500), font=_load_card_font(25),
                  fill=(38, 38, 44) if index <= 3 else (64, 64, 70))
        if value:
            draw.text((width - pad, y + 2), value, font=_load_card_font(23),
                      fill=(120, 116, 110), anchor="ra")
        if index < len(rows):
            draw.line((pad, y + 50, width - pad, y + 50), fill=(238, 236, 230), width=1)
        y += 62

    draw.line((pad, y + 8, width - pad, y + 8), fill=(224, 220, 212), width=2)
    footer = str(spec.get("footer") or "")
    if footer:
        draw.text((width // 2, y + 30), footer, font=_load_card_font(20),
                  fill=(150, 146, 140), anchor="ma")

    path = os.path.join(tempfile.gettempdir(), f"000123_rank_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] 排行榜卡片已生成：{width}x{height} → {path}")
    return path


def _seal_image(text: str, size: int = 240, tone: tuple = (188, 62, 52)) -> "Image.Image":
    """画一枚圆形公章：红环 + 五角星 + 沿上弧排布的横向文字。

    Args:
        text: 公章上的文字，例如「穆天科技」。
        size: 正方形边长（像素）。
        tone: 主色 (r, g, b)，默认印章红。

    Returns:
        RGBA 图像，调用方自行贴到画布上。
    """
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    ring = max(3, int(size * 0.030))
    draw.ellipse((ring, ring, size - ring, size - ring), outline=tone + (238,), width=ring)

    cx, cy = size / 2, size / 2
    star_r = size * 0.17
    cy_star = cy + size * 0.06
    points = []
    for i in range(10):
        ang = -math.pi / 2 + i * math.pi / 5
        radius = star_r if i % 2 == 0 else star_r * 0.42
        points.append((cx + radius * math.cos(ang), cy_star + radius * math.sin(ang)))
    draw.polygon(points, fill=tone + (238,))

    chars = [c for c in text if not c.isspace()]
    if not chars:
        return img
    font_size = max(11, int(size * 0.128))
    radius = size * 0.340
    spread = min(150.0, 23.0 * len(chars))
    for index, char in enumerate(chars):
        offset = (index + 0.5) / len(chars) - 0.5
        angle = -90 + offset * spread          # -90° 为正上方，y 轴向下
        rad = math.radians(angle)
        px = cx + radius * math.cos(rad)
        py = cy + radius * math.sin(rad)
        tile = Image.new("RGBA", (font_size * 2, font_size * 2), (0, 0, 0, 0))
        ImageDraw.Draw(tile).text((font_size, font_size), char,
                                  font=_load_card_font(font_size,
                                                       (r"C:\Windows\Fonts\msyhbd.ttc",)
                                                       + _CARD_FONTS),
                                  fill=tone + (238,), anchor="mm")
        rotated = tile.rotate(-(angle + 90), resample=Image.BICUBIC)
        img.alpha_composite(rotated, (int(px - font_size), int(py - font_size)))
    return img


def _render_pvp_card(info: dict) -> str:
    """PVP 擂台决斗战报：双方血条 + 胜负 + 积分变化。

    Args:
        info: {"原因","回合","双方":[{昵称,段位,血量,上限,积分,胜}],"说明"}

    Returns:
        渲染出的 JPEG 路径。
    """
    from PIL import Image, ImageDraw

    bold = (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS
    width, height = 860, 792
    canvas = Image.new("RGB", (width, height), (14, 16, 24))
    d = ImageDraw.Draw(canvas)
    sides = info.get("双方") or []
    reason = str(info.get("原因") or "")
    d.text((46, 44), "P V P 擂 台", font=_load_card_font(30, bold), fill=(236, 232, 224))
    # 胜负判定：胜利（鲜红）/ 失败（灰白）/ 平局（淡蓝）——大字压在画面正中
    result = str(info.get("结果") or ("平局" if not any(s.get("胜") for s in sides) else "胜利"))
    palette = {"胜利": (222, 72, 52),
               "失败": (152, 156, 168),
               "平局": (86, 146, 206)}
    result_color = palette.get(result, palette["平局"])
    d.text((width - 46, 52), reason, font=_load_card_font(20),
           fill=(150, 154, 170), anchor="ra")
    d.line((46, 104, width - 46, 104), fill=(46, 50, 64), width=1)

    for i in range(min(2, len(sides))):
        side = sides[i]
        x = 46 if i == 0 else width - 46 - 330
        y = 126
        win = bool(side.get("胜"))
        d.text((x, y), str(side.get("昵称") or "?"), font=_load_card_font(34, bold),
               fill=(246, 218, 150) if win else (238, 234, 226))
        d.text((x, y + 46), str(side.get("段位") or ""), font=_load_card_font(20),
               fill=(232, 176, 96) if win else (150, 154, 170))
        hp = int(side.get("血量", 0) or 0)
        cap = max(1, int(side.get("上限", 80) or 80))
        bar_y = y + 96
        d.rounded_rectangle((x, bar_y, x + 330, bar_y + 16), radius=8, fill=(38, 42, 54))
        fill_w = int(330 * max(0, min(hp, cap)) / cap)
        if fill_w > 0:
            d.rounded_rectangle((x, bar_y, x + fill_w, bar_y + 16), radius=8,
                                fill=(96, 200, 140) if win else (196, 90, 90))
        d.text((x, bar_y + 30), f"{hp} / {cap} 血", font=_load_card_font(19), fill=(176, 180, 196))

    # 正中大字：胜利 / 失败 / 平局（参考手游结算页的书法大字，压深色衬底更醒目）
    big = Image.new("RGBA", (width, 200), (0, 0, 0, 0))
    bd = ImageDraw.Draw(big)
    bd.text((width // 2, 100), result, font=_load_card_font(118, bold),
            fill=result_color + (236,), anchor="mm",
            stroke_width=5, stroke_fill=(14, 12, 12, 220))
    big = big.rotate(-7, resample=Image.BICUBIC, center=(width // 2, 100))
    canvas.paste(big, (0, 292), big)

    # 结算条
    y = 560
    names = [str(s.get("昵称") or "?") for s in sides]
    winner = next((s for s in sides if s.get("胜")), None)
    d.rounded_rectangle((46, y, width - 46, y + 128), radius=16, fill=(26, 22, 18))
    title = f"胜者：{winner.get('昵称')}" if winner else "平局"
    d.text((70, y + 22), title, font=_load_card_font(30, bold), fill=(240, 206, 130))
    for i, side in enumerate(sides):
        delta = side.get("积分变化")
        delta_text = f"{'+' if (delta or 0) >= 0 else ''}{delta} 分" if delta is not None else ""
        d.text((70, y + 72 + i * 28),
               f"{names[i]}  {delta_text}", font=_load_card_font(20), fill=(206, 202, 194))

    # 规则提示
    y = 692
    tips = info.get("说明") or [
        "明牌回合制：先手先亮招，后手可用克制招反制（消耗 1 怒）",
        "克制顺序：攻克蓄 · 蓄克守 · 守克破 · 破克攻",
    ]
    for line in tips[:3]:
        d.text((46, y), f"· {line}", font=_load_card_font(19), fill=(140, 144, 160))
        y += 30

    d.text((width // 2, height - 42), "PVP擂台 · 对局内不继承装备/灵宠/天赋",
           font=_load_card_font(18), fill=(110, 114, 130), anchor="ma")
    path = os.path.join(tempfile.gettempdir(), f"000123_pvp_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=92)
    logger.info(f"[000123] PVP 战报已生成：{width}x{height} → {path}")
    return path


def _render_promo_card(info: dict) -> str:
    """段位晋升卡，三种样式：cert（证书）/ dark（深色战报）/ ticket（票券）。

    Args:
        info: {"样式","昵称","旧段位","新段位","积分","赛季","奖励","时间","对手"}

    Returns:
        渲染出的 JPEG 路径。
    """
    from PIL import Image, ImageDraw

    bold = (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS
    style = str(info.get("样式") or "cert")
    nick = str(info.get("昵称") or "群友")
    old = str(info.get("旧段位") or "—")
    new = str(info.get("新段位") or "—")
    score = int(info.get("积分", 0) or 0)
    season = str(info.get("赛季") or "")
    reward = str(info.get("奖励") or "")
    stamp_text = "晋升"

    if style == "dark_ticket":
        width, height = 860, 900
        canvas = Image.new("RGB", (width, height), (16, 15, 22))
        d = ImageDraw.Draw(canvas)
        glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        for r in range(300, 60, -20):
            gd.ellipse((width // 2 - r, 150 - r, width // 2 + r, 150 + r), fill=(226, 176, 96, 6))
        canvas = Image.alpha_composite(canvas.convert("RGBA"), glow).convert("RGB")
        d = ImageDraw.Draw(canvas)
        d.text((46, 52), "RANK UP", font=_load_card_font(22, bold), fill=(150, 120, 70))
        d.text((width - 46, 58), f"NO. {int(time.time()) % 10000:04d}", font=_load_card_font(20),
               fill=(120, 116, 110), anchor="ra")
        d.text((46, 96), "段位晋升券", font=_load_card_font(34, bold), fill=(246, 240, 228))
        # 票券打孔线
        dash_y = 588
        for x in range(46, width - 46, 26):
            d.line((x, dash_y, x + 13, dash_y), fill=(88, 80, 68), width=2)
        d.ellipse((46 - 20, dash_y - 20, 46 + 20, dash_y + 20), fill=(9, 9, 13))
        d.ellipse((width - 46 - 20, dash_y - 20, width - 46 + 20, dash_y + 20), fill=(9, 9, 13))
        d.text((46, 200), f"{nick}　·　{season}", font=_load_card_font(20), fill=(160, 152, 140))
        d.text((46, 258), old, font=_load_card_font(44, bold), fill=(126, 122, 132))
        d.text((46, 330), "↓  晋升为", font=_load_card_font(22), fill=(190, 160, 104))
        d.text((46, 374), new, font=_load_card_font(78, bold), fill=(246, 206, 120))
        d.text((46, 500), f"当前积分 {score}", font=_load_card_font(20), fill=(160, 156, 148))
        d.text((46, dash_y + 34), "晋升奖励", font=_load_card_font(20), fill=(168, 150, 120))
        d.text((46, dash_y + 70), reward or "—", font=_load_card_font(30, bold), fill=(238, 232, 220))
        d.text((46, dash_y + 128), "每个段位每赛季只发一次，升到才算", font=_load_card_font(17),
               fill=(130, 126, 122))
        d.text((width // 2, height - 46), "PVP擂台 · 明牌回合制", font=_load_card_font(18),
               fill=(110, 108, 116), anchor="ma")
        path = os.path.join(tempfile.gettempdir(), f"000123_promodt_{int(time.time() * 1000)}.jpg")
        canvas.save(path, quality=92)
        return path

    if style == "dark":
        width, height = 860, 980
        canvas = Image.new("RGB", (width, height), (12, 14, 22))
        d = ImageDraw.Draw(canvas)
        # 顶部光晕
        glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        for r in range(320, 60, -20):
            gd.ellipse((width // 2 - r, 120 - r, width // 2 + r, 120 + r),
                       fill=(226, 176, 96, 6))
        canvas = Image.alpha_composite(canvas.convert("RGBA"), glow).convert("RGB")
        d = ImageDraw.Draw(canvas)
        d.text((width // 2, 92), "RANK UP", font=_load_card_font(24, bold), fill=(150, 120, 70),
               anchor="ma")
        d.text((width // 2, 148), "段 位 晋 升", font=_load_card_font(40, bold), fill=(246, 240, 228),
               anchor="ma")
        d.text((width // 2, 216), f"{nick}　·　{season}", font=_load_card_font(20), fill=(150, 154, 170),
               anchor="ma")
        d.text((width // 2, 320), old, font=_load_card_font(44, bold), fill=(120, 124, 140), anchor="ma")
        d.text((width // 2, 396), "↓", font=_load_card_font(36, bold), fill=(180, 150, 96), anchor="ma")
        d.text((width // 2, 452), new, font=_load_card_font(96, bold), fill=(246, 206, 120), anchor="ma")
        d.text((width // 2, 588), f"当前积分 {score}", font=_load_card_font(24), fill=(206, 202, 214),
               anchor="ma")
        y = 660
        d.rounded_rectangle((86, y, width - 86, y + 120), radius=16, fill=(26, 24, 32))
        d.text((110, y + 24), "晋升奖励", font=_load_card_font(20), fill=(226, 190, 120))
        d.text((110, y + 62), reward or "—", font=_load_card_font(24, bold), fill=(238, 234, 226))
        d.text((width // 2, height - 46), "同一段位每个赛季只发一次晋升奖励", font=_load_card_font(18),
               fill=(110, 114, 130), anchor="ma")
        path = os.path.join(tempfile.gettempdir(), f"000123_promodark_{int(time.time() * 1000)}.jpg")
        canvas.save(path, quality=92)
        return path

    if style == "ticket":
        width, height = 820, 640
        canvas = Image.new("RGB", (width, height), (243, 240, 233))
        d = ImageDraw.Draw(canvas)
        d.rounded_rectangle((40, 40, width - 40, height - 40), radius=22, fill=(252, 250, 245),
                            outline=(206, 176, 116), width=3)
        # 打孔线
        dash_y = 300
        for x in range(70, width - 70, 26):
            d.line((x, dash_y, x + 12, dash_y), fill=(196, 168, 112), width=2)
        d.ellipse((40 - 22, dash_y - 22, 40 + 22, dash_y + 22), fill=(243, 240, 233))
        d.ellipse((width - 40 - 22, dash_y - 22, width - 40 + 22, dash_y + 22), fill=(243, 240, 233))
        d.text((76, 84), "段位晋升券", font=_load_card_font(34, bold), fill=(58, 50, 40))
        d.text((76, 140), f"{nick}　·　{season}", font=_load_card_font(20), fill=(132, 122, 106))
        d.text((76, 196), f"{old} → {new}", font=_load_card_font(46, bold), fill=(168, 126, 46))
        d.text((width - 76, 96), "NO.  %04d" % (int(time.time()) % 10000), font=_load_card_font(18),
               fill=(150, 140, 124), anchor="ra")
        d.text((76, 340), "晋升奖励", font=_load_card_font(20), fill=(150, 140, 124))
        d.text((76, 376), reward or "—", font=_load_card_font(26, bold), fill=(64, 56, 46))
        d.text((76, 436), f"当前积分 {score}", font=_load_card_font(20), fill=(120, 112, 100))
        d.text((76, 500), "此券为赛季纪念，不兑换实物", font=_load_card_font(17), fill=(160, 150, 134))
        path = os.path.join(tempfile.gettempdir(), f"000123_promoticket_{int(time.time() * 1000)}.jpg")
        canvas.save(path, quality=92)
        return path

    # cert（默认）：米色证照风
    width, height = 860, 980
    canvas = Image.new("RGB", (width, height), (246, 243, 236))
    d = ImageDraw.Draw(canvas)
    d.rectangle((26, 26, width - 26, height - 26), outline=(198, 168, 110), width=3)
    d.rectangle((38, 38, width - 38, height - 38), outline=(206, 180, 126), width=1)
    d.text((width // 2, 96), "段 位 晋 升", font=_load_card_font(40, bold), fill=(52, 46, 40), anchor="ma")
    d.line((width // 2 - 120, 156, width // 2 + 120, 156), fill=(196, 166, 108), width=2)
    d.text((width // 2, 196), f"{nick}　·　{season}", font=_load_card_font(21), fill=(122, 112, 98),
           anchor="ma")
    d.text((width // 2, 276), old, font=_load_card_font(46, bold), fill=(150, 142, 128), anchor="ma")
    d.text((width // 2, 348), "→", font=_load_card_font(40, bold), fill=(180, 150, 96), anchor="ma")
    d.text((width // 2, 430), new, font=_load_card_font(72, bold), fill=(168, 126, 46), anchor="ma")
    d.text((width // 2, 528), f"积分 {score}", font=_load_card_font(23), fill=(112, 104, 92), anchor="ma")
    y = 626
    d.text((90, y), "晋升奖励", font=_load_card_font(21), fill=(140, 130, 116))
    d.text((width - 90, y), reward or "—", font=_load_card_font(21), fill=(64, 58, 50), anchor="ra")
    d.line((90, y + 54, width - 90, y + 54), fill=(216, 200, 172), width=1)
    d.text((90, y + 84), "「段位只代表过去这段时间的手气，不代表下一个赛季。」",
           font=_load_card_font(20), fill=(130, 120, 106))
    # 右下角红章
    stamp = Image.new("RGBA", (210, 210), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stamp)
    sd.ellipse((8, 8, 202, 202), outline=(176, 72, 60, 255), width=6)
    sd.ellipse((20, 20, 190, 190), outline=(176, 72, 60, 110), width=2)
    sd.text((105, 105), "晋 升", font=_load_card_font(48, bold), fill=(176, 72, 60, 255), anchor="mm")
    stamp = stamp.rotate(-13, resample=Image.BICUBIC)
    canvas.paste(stamp, (664, height - 320), stamp)
    d.text((width // 2, height - 56), "PVP擂台 · 段位证书", font=_load_card_font(18),
           fill=(150, 140, 126), anchor="ma")
    path = os.path.join(tempfile.gettempdir(), f"000123_promocert_{int(time.time() * 1000)}.jpg")
    canvas.save(path, quality=92)
    return path


def _render_season_card(info: dict) -> str:
    """赛季结算卡：全部参赛者排名（自动结算时由机器人发出）。

    Args:
        info: {"赛季","时间","榜单":[{名次,昵称,段位,积分,场次,胜场}],"参赛人数","规则"}

    Returns:
        渲染出的 JPEG 路径。
    """
    from PIL import Image, ImageDraw

    bold = (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS
    rows = list(info.get("榜单") or [])
    width = 860
    row_h = 92
    head_h = 210
    foot_h = 150
    height = head_h + row_h * len(rows) + foot_h
    height = max(760, min(2400, height))
    canvas = Image.new("RGB", (width, height), (16, 18, 26))
    d = ImageDraw.Draw(canvas)
    d.rectangle((0, 0, width, 190), fill=(30, 26, 38))
    d.text((46, 44), "赛 季 结 算", font=_load_card_font(34, bold), fill=(244, 238, 226))
    d.text((46, 96), f"{info.get('时间') or ''}　·　{info.get('赛季') or ''}",
           font=_load_card_font(20), fill=(176, 168, 190))
    d.text((width - 46, 96), f"{info.get('参赛人数') or len(rows)} 人参赛",
           font=_load_card_font(20), fill=(196, 176, 132), anchor="ra")

    y = head_h
    for i, row in enumerate(rows):
        idx = int(row.get("名次", 0) or 0)
        tone = (232, 196, 120) if idx <= 3 else (150, 154, 170)
        d.rounded_rectangle((46, y, width - 46, y + row_h - 12), radius=14, fill=(24, 27, 36))
        d.text((76, y + 20), str(idx), font=_load_card_font(24, bold), fill=tone)
        d.text((140, y + 12), str(row.get("昵称") or "?"), font=_load_card_font(24, bold),
               fill=(240, 236, 228))
        d.text((140, y + 50), f"{row.get('段位') or ''} · {row.get('场次', 0)} 场 {row.get('胜场', 0)} 胜",
               font=_load_card_font(18), fill=(156, 160, 176))
        d.text((width - 76, y + 20), str(row.get("积分") or 0), font=_load_card_font(26, bold),
               fill=(232, 226, 214), anchor="ra")
        y += row_h
        if y > height - foot_h - 40 and i < len(rows) - 1:
            d.text((width // 2, y + 6), f"…（其余 {len(rows) - i - 1} 人略）",
                   font=_load_card_font(18), fill=(140, 144, 160), anchor="ma")
            break

    d.text((46, height - 92), str(info.get("规则") or "积分衰减：超神 -250 / 大神 -150 / 其余 -80"),
           font=_load_card_font(18), fill=(126, 130, 146))
    d.text((width // 2, height - 44), "新赛季已开始 · 段位按积分衰减继承",
           font=_load_card_font(18), fill=(110, 114, 130), anchor="ma")
    path = os.path.join(tempfile.gettempdir(), f"000123_season_{int(time.time() * 1000)}.jpg")
    canvas.save(path, quality=92)
    logger.info(f"[000123] 赛季结算卡已生成：{width}x{height} → {path}")
    return path


def _render_lucky_card(info: dict) -> str:
    """活动抽幸运儿：红金喜报风，名字 + 奖励 + 规则胶囊 + 印章。

    Args:
        info: 000123 挂在 image 段 data["lucky_card"] 里的字典。

    Returns:
        临时 JPG 的绝对路径。
    """
    import random
    import tempfile
    import time

    from PIL import Image, ImageDraw

    width, height = 860, 1120
    canvas = Image.new("RGBA", (width, height), (96, 22, 24, 255))
    draw = ImageDraw.Draw(canvas)
    for row in range(height):
        t = row / height
        draw.line((0, row, width, row),
                  fill=(int(126 - 46 * t), int(30 - 8 * t), int(32 - 10 * t), 255))

    # 彩纸
    rnd = random.Random(str(info.get("昵称") or "") + str(info.get("日期") or ""))
    confetti = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    cd = ImageDraw.Draw(confetti)
    palette = [(255, 214, 120), (255, 138, 138), (140, 220, 255), (170, 255, 190), (255, 255, 255)]
    for _ in range(110):
        x, y = rnd.randint(0, width), rnd.randint(0, height)
        r = rnd.randint(3, 8)
        col = rnd.choice(palette) + (rnd.randint(90, 190),)
        if rnd.random() < 0.5:
            cd.ellipse((x, y, x + r, y + r), fill=col)
        else:
            cd.rectangle((x, y, x + int(r * 1.6), y + int(r * 0.7)), fill=col)
    canvas = Image.alpha_composite(canvas, confetti)
    draw = ImageDraw.Draw(canvas)

    gold = (232, 196, 116)
    draw.rectangle((30, 30, width - 30, height - 30), outline=gold, width=3)
    draw.rectangle((46, 46, width - 46, height - 46), outline=gold, width=1)

    def center(text, size, y, fill, bold=False):
        font = _load_card_font(size, (r"C:\Windows\Fonts\msyhbd.ttc",)
                               + _CARD_FONTS) if bold else _load_card_font(size)
        one = _wrap_card_lines(str(text), size, width - 160)[:1]
        line_w = sum(font.getlength(ch) for ch in one[0]) if one else 0
        _draw_card_lines(draw, int((width - line_w) / 2), y, one, size, fill,
                         int(size * 1.3))

    center("🎊 喜 报 🎊", 34, 92, gold, True)
    center("本次活动抽出一名幸运儿", 22, 146, (240, 214, 176))
    center("天 选 之 人", 46, 216, gold, True)
    center(_fit_text(draw, str(info.get("昵称") or "群友"), 86, width - 200), 86, 300,
           (255, 248, 232), True)
    center(f"—— {info.get('活动名') or '活动'} ——", 26, 420, (240, 214, 176))
    draw.line((250, 476, width - 250, 476), fill=(gold[0], gold[1], gold[2], 160), width=2)
    center(f"🎁 奖励 钻石 ×{int(info.get('奖励') or 0)}", 30, 500, (255, 236, 196), True)
    center(str(info.get("状态") or ""), 20, 552, (222, 196, 176))
    center(f"本场共有 {int(info.get('人数') or 0)} 人报名", 21, 592, (222, 196, 176))

    chips = (("参与人数", f"{int(info.get('人数') or 0)} 人"),
             ("奖励", f"{int(info.get('奖励') or 0)} 钻"),
             ("限定", "每场 1 次"))
    cw, gap = 220, 18
    left0 = (width - 3 * cw - 2 * gap) / 2
    for i, (label, value) in enumerate(chips):
        left = left0 + i * (cw + gap)
        draw.rounded_rectangle((left, 648, left + cw, 756), radius=18,
                               fill=(255, 232, 208), outline=gold, width=2)
        f1, f2 = _load_card_font(19), _load_card_font(30, (r"C:\Windows\Fonts\msyhbd.ttc",)
                                                     + _CARD_FONTS)
        w1 = sum(f1.getlength(ch) for ch in label)
        w2 = sum(f2.getlength(ch) for ch in value)
        draw.text((left + cw / 2 - w1 / 2, 670), label, font=f1, fill=(176, 128, 96))
        draw.text((left + cw / 2 - w2 / 2, 700), value, font=f2, fill=(120, 40, 34))

    seal = _seal_image("幸运儿", 200, (206, 62, 52))
    canvas.paste(seal, (width - 246, height - 268), seal)
    center("下一场活动记得报名哦", 20, height - 84, (214, 186, 168))

    path = tempfile.gettempdir() + f"/000123_lucky_{int(time.time() * 1000)}.jpg"
    canvas.convert("RGB").save(path, "JPEG", quality=92)
    logger.info(f"[000123] 幸运儿卡已生成：{width}x{height} → {path}")
    return path


def _render_cert_card(info: dict) -> str:
    """Render an achievement certificate (paper, gold frame, seal).

    Args:
        info: Card payload with nickname, achievement name/desc and date.

    Returns:
        Path of the rendered JPEG.
    """
    from PIL import Image, ImageDraw

    width, height = 860, 980
    canvas = Image.new("RGB", (width, height), (250, 247, 240))
    draw = ImageDraw.Draw(canvas)
    gold = (186, 146, 78)
    draw.rectangle((26, 26, width - 26, height - 26), outline=gold, width=3)
    draw.rectangle((40, 40, width - 40, height - 40), outline=(222, 210, 186), width=1)

    draw.text((width // 2, 96), "A C H I E V E M E N T", font=_load_card_font(19),
              fill=(158, 146, 122), anchor="ma")
    draw.text((width // 2, 132), "成 就 达 成", font=_load_card_font(34), fill=(48, 44, 38),
              anchor="ma")
    draw.line((width // 2 - 120, 196, width // 2 + 120, 196), fill=gold, width=2)

    nick = _fit_text(draw, str(info.get("昵称") or "群友"), 40, width - 200)
    draw.text((width // 2, 244), nick,
              font=_load_card_font(40, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS),
              fill=(40, 38, 34), anchor="ma")
    draw.text((width // 2, 302), "达成成就", font=_load_card_font(20), fill=(150, 140, 122),
              anchor="ma")

    names = info.get("成就") or []
    lines = _wrap_card_lines("、".join(str(n) for n in names), 34, width - 180)[:3]
    y = _draw_card_lines(draw, 90, 352, [""] * 0, 34, (0, 0, 0), 46)
    for line in lines:
        line_w = draw.textlength(line, font=_load_card_font(34))
        draw.text(((width - line_w) / 2, y), line,
                  font=_load_card_font(34, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS),
                  fill=(120, 74, 42))
        y += 46

    desc = str(info.get("说明") or "")
    if desc:
        y = _draw_card_lines(draw, 90, y + 24, _wrap_card_lines(desc, 22, width - 180)[:3],
                             22, (110, 102, 92), 34)
    # 中间留白处放一枚淡金色「穆天科技」印章，和旧版勋章同一个色调
    seal = _seal_image(str(info.get("印章") or "穆天科技"), 190, (206, 180, 132))
    canvas.paste(seal, (width // 2 - 95, 512), seal)
    draw.line((width // 2 - 150, 716, width // 2 + 150, 716), fill=(232, 224, 206), width=2)
    draw.line((90, height - 200, width - 90, height - 200), fill=(230, 222, 206), width=2)
    draw.text((90, height - 172), f"日期　{info.get('日期') or ''}", font=_load_card_font(20),
              fill=(140, 132, 118))
    draw.text((90, height - 140), f"奖励　{info.get('奖励') or '💎 1 钻石'}",
              font=_load_card_font(20), fill=(140, 132, 118))

    stamp = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stamp)
    sd.ellipse((5, 5, 195, 195), outline=(190, 70, 56, 220), width=6)
    sd.text((100, 98), "已达成", font=_load_card_font(34, (r"C:\Windows\Fonts\msyhbd.ttc",)
                                                      + _CARD_FONTS),
            fill=(190, 70, 56, 220), anchor="mm")
    stamp = stamp.rotate(-12, expand=True, resample=Image.BICUBIC)
    canvas.paste(stamp, (width - 272, height - 292), stamp)

    path = os.path.join(tempfile.gettempdir(), f"000123_cert_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] 成就证书已生成：{width}x{height} → {path}")
    return path


def _render_realm_card(info: dict) -> str:
    """Render a small realm breakthrough card.

    Args:
        info: Card payload with old/new realm, stats and combat power.

    Returns:
        Path of the rendered JPEG.
    """
    from PIL import Image, ImageDraw

    width, height = 860, 640
    canvas = Image.new("RGB", (width, height), (14, 16, 24))
    draw = ImageDraw.Draw(canvas)
    for y in range(height):
        tone = int(18 + 20 * (1 - y / height))
        draw.line((0, y, width, y), fill=(tone, tone + 2, tone + 8))
    draw.ellipse((width // 2 - 250, -160, width // 2 + 250, 200), fill=(38, 44, 74))

    draw.text((width // 2, 54), "境 界 突 破", font=_load_card_font(22), fill=(226, 196, 130),
              anchor="ma")
    draw.text((width // 2, 96), "破 境 成 功", font=_load_card_font(40), fill=(255, 246, 226),
              anchor="ma")

    old = _fit_text(draw, str(info.get("旧境界") or "凡人"), 30, 300)
    new = _fit_text(draw, str(info.get("新境界") or "炼气一层"), 44, 360)
    draw.text((width // 2 - 60, 220), old, font=_load_card_font(30), fill=(150, 156, 172),
              anchor="ra")
    draw.text((width // 2 + 10, 208), "→", font=_load_card_font(40), fill=(226, 196, 130))
    draw.text((width // 2 + 80, 200), new,
              font=_load_card_font(44, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS),
              fill=(255, 232, 178))

    stats = info.get("属性") or []
    cell_w = (width - 120 - 20 * (len(stats) - 1)) // max(1, len(stats)) if stats else 0
    y = 320
    for index, (label, value) in enumerate(stats):
        cx = 60 + index * (cell_w + 20)
        draw.rounded_rectangle((cx, y, cx + cell_w, y + 132), radius=18,
                               outline=(84, 88, 104), width=1)
        draw.text((cx + cell_w / 2, y + 34), str(label), font=_load_card_font(21),
                  fill=(150, 156, 172), anchor="ma")
        draw.text((cx + cell_w / 2, y + 70), str(value),
                  font=_load_card_font(34, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS),
                  fill=(120, 214, 168), anchor="ma")

    power = str(info.get("战力") or "")
    if power:
        draw.text((width // 2, 500), f"当前战力 {power}", font=_load_card_font(24),
                  fill=(222, 226, 236), anchor="ma")
    quote = str(info.get("台词") or "")
    if quote:
        draw.text((width // 2, 548), f"「{quote}」", font=_load_card_font(21),
                  fill=(140, 146, 160), anchor="ma")
    draw.text((width // 2, 596), f"{info.get('昵称') or ''} · {info.get('日期') or ''}",
              font=_load_card_font(19), fill=(110, 116, 130), anchor="ma")

    path = os.path.join(tempfile.gettempdir(), f"000123_realm_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] 破境卡已生成：{width}x{height} → {path}")
    return path


def _render_word_cloud(words: list, width: int, height: int):
    """把热词排成一张词云图（字号按热度、颜色轮换、矩形避让）。

    Args:
        words: [{"词": str, "次数": int}, ...]，已按次数降序。
        width: 画布宽。
        height: 画布高。

    Returns:
        RGBA 图片；没有可用词时返回 None。
    """
    from PIL import Image, ImageDraw

    colors = [(206, 96, 72), (206, 152, 58), (86, 132, 176), (108, 148, 96),
              (150, 110, 168), (176, 104, 128), (96, 132, 132)]
    rows = [(str(w.get("词") or "").strip(), int(w.get("次数") or 0)) for w in words]
    rows = [(w, c) for w, c in rows if w]
    if not rows:
        return None
    top = max(c for _, c in rows) or 1
    canvas = Image.new("RGBA", (width, height), (255, 255, 255, 0))
    draw = ImageDraw.Draw(canvas)

    boxes = []
    rnd = random.Random(f"cloud-{rows[0][0]}-{len(rows)}")
    for index, (word, count) in enumerate(rows):
        ratio = count / top
        for attempt in range(160):
            size = int(16 + 50 * ratio * (0.86 ** (attempt // 20)))
            size = max(14, min(66, size))
            font = _load_card_font(size, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS)
            tw = int(draw.textlength(word, font=font))
            th = int(size * 1.28)
            if tw > width:
                continue
            x = rnd.randint(0, max(0, width - tw))
            y = rnd.randint(0, max(0, height - th))
            box = (x - 4, y - 4, x + tw + 4, y + th + 4)
            if any(not (box[2] <= b[0] or box[0] >= b[2] or box[3] <= b[1] or box[1] >= b[3])
                   for b in boxes):
                continue
            boxes.append(box)
            draw.text((x, y), word, font=font, fill=colors[index % len(colors)])
            break
    return canvas if boxes else None


def _render_report_card(info: dict) -> str:
    """Render the group daily report card.

    Args:
        info: Card payload with stats, top speakers and top commands.

    Returns:
        Path of the rendered JPEG.
    """
    from PIL import Image, ImageDraw

    width = 860
    pad = 26
    speakers = [s for s in (info.get("发言") or []) if isinstance(s, dict)][:5]
    commands = [c for c in (info.get("指令") or []) if isinstance(c, dict)][:5]
    words = [w for w in (info.get("热词") or []) if isinstance(w, dict)][:20]
    words_h = 0 if not words else 336
    height = 300 + len(speakers) * 56 + 70 + len(commands) * 44 + words_h + 110
    canvas = Image.new("RGB", (width, height), (246, 245, 242))
    draw = ImageDraw.Draw(canvas)

    draw.text((pad, 40), str(info.get("标题") or "群 数 据 日 报"),
              font=_load_card_font(32, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS),
              fill=(34, 34, 40))
    draw.text((width - pad, 46), str(info.get("日期") or ""), font=_load_card_font(20),
              fill=(146, 142, 134), anchor="ra")
    draw.line((pad, 96, width - pad, 96), fill=(224, 220, 212), width=2)

    cells = info.get("概览") or []
    cell_w = (width - pad * 2 - 16 * (len(cells) - 1)) // max(1, len(cells)) if cells else 0
    y = 126
    for index, (label, value) in enumerate(cells):
        cx = pad + index * (cell_w + 16)
        draw.rounded_rectangle((cx, y, cx + cell_w, y + 116), radius=16, fill=(255, 255, 255),
                               outline=(230, 226, 218), width=1)
        draw.text((cx + cell_w / 2, y + 30), str(label), font=_load_card_font(20),
                  fill=(150, 146, 138), anchor="ma")
        draw.text((cx + cell_w / 2, y + 62), str(value),
                  font=_load_card_font(34, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS),
                  fill=(44, 44, 52), anchor="ma")

    y = 278
    if speakers:
        draw.text((pad, y), "发言榜", font=_load_card_font(21), fill=(150, 112, 44))
        y += 40
        top = max((int(s.get("条数") or 0) for s in speakers), default=1) or 1
        for index, item in enumerate(speakers, start=1):
            name = str(item.get("名字") or "")
            count = int(item.get("条数") or 0)
            draw.text((pad, y + 4), f"{index}", font=_load_card_font(21), fill=(170, 166, 158))
            draw.text((pad + 30, y), _fit_text(draw, name, 24, 260), font=_load_card_font(24),
                      fill=(48, 48, 54))
            bar_w = 300
            filled = int(bar_w * count / top)
            draw.rounded_rectangle((pad + 320, y + 12, pad + 320 + bar_w, y + 24), radius=6,
                                   fill=(232, 228, 220))
            draw.rounded_rectangle((pad + 320, y + 12, pad + 320 + max(6, filled), y + 24),
                                   radius=6, fill=(206, 156, 70))
            draw.text((width - pad, y + 2), f"{count} 条", font=_load_card_font(21),
                      fill=(120, 116, 110), anchor="ra")
            y += 56
        y += 14

    words = [w for w in (info.get("热词") or []) if isinstance(w, dict)][:20]
    if words:
        draw.text((pad, y), str(info.get("热词标题") or "今日群内热词"),
                  font=_load_card_font(21), fill=(150, 112, 44))
        y += 36
        cloud = _render_word_cloud(words, width - pad * 2, 300)
        if cloud is not None:
            canvas.paste(cloud, (pad, y), cloud)
            y += cloud.height + 6
    elif commands:
        draw.text((pad, y), "常用指令", font=_load_card_font(21), fill=(150, 112, 44))
        y += 38
        for item in commands:
            draw.text((pad, y), f"· {item.get('名字')}", font=_load_card_font(22),
                      fill=(64, 64, 70))
            draw.text((width - pad, y), f"×{item.get('次数')}", font=_load_card_font(21),
                      fill=(130, 126, 120), anchor="ra")
            y += 44

    footer = str(info.get("页脚") or "")
    bottom = min(canvas.height, y + 40)
    if footer:
        bottom = min(canvas.height, bottom + 66)
    canvas = canvas.crop((0, 0, width, max(320, bottom)))
    if footer:
        ImageDraw.Draw(canvas).text((width // 2, canvas.height - 40), footer,
                                    font=_load_card_font(20), fill=(150, 146, 140),
                                    anchor="ma")

    path = os.path.join(tempfile.gettempdir(), f"000123_report_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] 群日报卡片已生成：{width}x{height} → {path}")
    return path


def _render_boss_spawn_card(info: dict) -> str:
    """Render the "boss arrived" card used by summon and daily refresh.

    Args:
        info: Card payload from 000123 (boss stats, badge line, footer hint).

    Returns:
        Path of the rendered JPEG.
    """
    from PIL import Image, ImageDraw

    width, height = 860, 1080
    pad = 26
    art_h = 560
    canvas = Image.new("RGB", (width, height), (10, 12, 16))
    art = _cover_art(str(info.get("背景") or ""), width, art_h)
    if art is None:
        art = Image.new("RGB", (width, art_h), (16, 18, 24))
        grad = ImageDraw.Draw(art)
        for y in range(art_h):
            tone = int(22 + 26 * (1 - y / art_h))
            grad.line((0, y, width, y), fill=(tone, tone + 3, tone + 9))
    else:
        art = _scrim_art(art, 50, 255, 0.16)
    canvas.paste(art, (0, 0))
    band = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    band_draw = ImageDraw.Draw(band)
    for by in range(360):
        band_draw.line((0, by, width, by), fill=(0, 0, 0, int(160 * (1 - by / 360))))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), band).convert("RGB")
    draw = ImageDraw.Draw(canvas)

    draw.text((pad, 44), "B O S S 　降 临", font=_load_card_font(22), fill=(240, 200, 110))
    badge = str(info.get("类型") or "")
    if badge:
        draw.text((width - pad, 44), badge, font=_load_card_font(20), fill=(226, 230, 236),
                  anchor="ra")

    name = str(info.get("名称") or "未知 BOSS")
    y = 96
    y = _draw_card_lines(draw, pad, y, _wrap_card_lines(name, 42, width - pad * 2)[:2],
                         42, (255, 255, 255), 56)
    meta = str(info.get("层级") or "")
    if meta:
        draw.text((pad, y + 4), meta, font=_load_card_font(23), fill=(236, 206, 148))

    # 属性区（浅纸面，深字），召唤/日常通用
    paper = (246, 245, 242)
    draw.rectangle((0, art_h, width, height), fill=paper)
    draw.line((0, art_h, width, art_h), fill=(226, 222, 214), width=3)

    x = pad + 10
    y = art_h + 30
    rows = [(label, value) for label, value in (info.get("属性") or []) if value != ""]
    col_w = (width - pad * 2 - 20) // 2
    for index, (label, value) in enumerate(rows):
        col, line_index = index % 2, index // 2
        cx = x + col * col_w
        cy = y + line_index * 62
        draw.text((cx, cy), label, font=_load_card_font(21), fill=(150, 146, 138))
        draw.text((cx, cy + 28), str(value), font=_load_card_font(26), fill=(30, 30, 36))

    y += ((len(rows) + 1) // 2) * 62 + 18
    draw.line((x, y, width - pad - 10, y), fill=(222, 218, 208), width=2)
    y += 22

    affix = str(info.get("词条") or "")
    if affix:
        y = _draw_card_lines(draw, x, y, _wrap_card_lines(f"🧬 词条：{affix}", 24, width - 100)[:1],
                             24, (170, 96, 66), 36)
        desc = str(info.get("词条说明") or "")
        if desc:
            y = _draw_card_lines(draw, x, y + 2, _wrap_card_lines(desc, 22, width - 100)[:2],
                                 22, (110, 106, 100), 34)
        y += 8

    extra = str(info.get("补充") or "")
    if extra:
        y = _draw_card_lines(draw, x, y, _wrap_card_lines(extra, 23, width - 100)[:3],
                             23, (60, 60, 68), 36)
    quote = str(info.get("台词") or "")
    if quote:
        y = _draw_card_lines(draw, x, y + 6, _wrap_card_lines(f"「{quote}」", 21,
                                                              width - 100)[:2],
                             21, (130, 126, 120), 32)

    bottom = min(height, max(y + 84, art_h + 380))
    canvas = canvas.crop((0, 0, width, bottom))
    draw = ImageDraw.Draw(canvas)
    hint = str(info.get("提示") or "发【打BOSS】出手")
    draw.text((width // 2, bottom - 46), hint, font=_load_card_font(21),
              fill=(130, 126, 120), anchor="ma")

    path = os.path.join(tempfile.gettempdir(), f"000123_spawn_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] BOSS 降临卡已生成：{width}x{bottom} → {path}")
    return path


def _render_world_kill_card(info: dict) -> str:
    """Render the world boss kill report (kill recap + next boss arrival).

    Args:
        info: Card payload from 000123 (names, damage stats, next boss info).

    Returns:
        Path of the rendered JPEG.
    """
    from PIL import Image, ImageDraw

    width, height = 860, 1180
    pad = 26
    art_h = 500
    canvas = Image.new("RGB", (width, height), (10, 12, 16))
    art = _cover_art(str(info.get("背景") or ""), width, art_h)
    if art is None:
        art = Image.new("RGB", (width, art_h), (14, 16, 22))
        grad = ImageDraw.Draw(art)
        for y in range(art_h):
            tone = int(20 + 24 * (1 - y / art_h))
            grad.line((0, y, width, y), fill=(tone, tone + 3, tone + 9))
    else:
        art = _scrim_art(art, 60, 255, 0.18)
    canvas.paste(art, (0, 0))
    # 顶部再叠一层渐隐黑纱，保证浅色立绘上的白字可读
    band = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    band_draw = ImageDraw.Draw(band)
    for by in range(340):
        band_draw.line((0, by, width, by), fill=(0, 0, 0, int(150 * (1 - by / 340))))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), band).convert("RGB")
    draw = ImageDraw.Draw(canvas)

    is_event = str(info.get("阶名") or "") == "世界事件"
    failed = is_event and str(info.get("结果") or "") == "失败"
    draw.text((pad, 44), "世 界 事 件" if is_event else "世 界 　B O S S",
              font=_load_card_font(22), fill=(240, 200, 110))
    right = ("限时讨伐 · 时间到" if failed else
             "限时讨伐 · 已结束" if is_event else
             f"第 {info.get('序号') or 1} 只 · {info.get('阶') or 1} 阶 "
             f"{info.get('阶名') or ''}")
    draw.text((width - pad, 44), right, font=_load_card_font(20),
              fill=(226, 230, 236), anchor="ra")
    draw.text((pad, 82), "讨 伐 失 败" if failed else ("讨 伐 成 功" if is_event else "击 杀"),
              font=_load_card_font(46, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS),
              fill=(255, 196, 196) if failed else (255, 240, 196))

    name = str(info.get("名称") or "未知 BOSS")
    name_lines = _wrap_card_lines(name, 40, width - pad * 2)[:2]
    y = 156
    y = _draw_card_lines(draw, pad, y, name_lines, 40, (255, 255, 255), 54)
    if failed:
        sub_line = "仍在肆虐 · 讨伐未完成"
    else:
        sub_line = f"已倒下 · 尾刀 {info.get('尾刀') or '未知'}"
    draw.text((pad, y + 6), sub_line,
              font=_load_card_font(24), fill=(232, 232, 238))
    draw.text((pad, art_h - 54),
              f"参与 {int(info.get('参与') or 0)} 人 · 总伤害 "
              f"{int(info.get('总伤害') or 0):,}",
              font=_load_card_font(23), fill=(255, 218, 148))

    # 下半部分用浅色纸面，文字全部深色，避免浅立绘压白字看不清
    paper = (246, 245, 242)
    draw.rectangle((0, art_h, width, height), fill=paper)
    draw.line((0, art_h, width, art_h), fill=(226, 222, 214), width=3)

    x = pad + 10
    y = art_h + 26
    draw.text((x, y), "伤害榜首", font=_load_card_font(21), fill=(176, 124, 40))
    y += 40
    for index, item in enumerate(info.get("榜首") or [], start=1):
        nick, dmg = str(item[0]), int(item[1])
        draw.text((x, y), f"{index}",
                  font=_load_card_font(24, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS),
                  fill=(196, 142, 52))
        nm = _fit_text(draw, nick, 24, 240 if index == 1 else 300)
        draw.text((x + 34, y), nm, font=_load_card_font(24), fill=(38, 38, 44))
        if index == 1 and int(info.get("参与") or 0) >= 2:
            # MVP：伤害第一且不是单人独打
            nx = x + 34 + int(draw.textlength(nm, font=_load_card_font(24))) + 10
            badge = (255, 214, 138)
            draw.rounded_rectangle((nx, y + 2, nx + 62, y + 30), radius=8, fill=badge)
            draw.text((nx + 31, y + 16), "MVP", font=_load_card_font(17, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS),
                      fill=(122, 78, 12), anchor="mm")
        draw.text((width - pad - 10, y), f"{dmg:,}", font=_load_card_font(23),
                  fill=(96, 100, 108), anchor="ra")
        y += 44

    y += 4
    rank = int(info.get("我的排名") or 0)
    if rank:
        draw.line((x, y, width - pad - 10, y), fill=(222, 218, 208), width=2)
        y += 22
        draw.text((x, y), "你的战绩", font=_load_card_font(21), fill=(176, 124, 40))
        y += 38
        stats = f"第 {rank} 名 · 伤害 {int(info.get('我的伤害') or 0):,}"
        draw.text((x, y), stats, font=_load_card_font(25), fill=(30, 30, 36))
        y += 42
        reward = str(info.get("我的奖励") or "")
        if reward:
            y = _draw_card_lines(draw, x, y, _wrap_card_lines(reward, 22, width - 260)[:2],
                                 22, (72, 74, 82), 34)
        bonus = str(info.get("我的加成") or "")
        if bonus:
            y = _draw_card_lines(draw, x, y + 4, _wrap_card_lines(bonus, 21, width - 260)[:1],
                                 21, (160, 108, 36), 32)

    y += 14
    draw.line((x, y, width - pad - 10, y), fill=(222, 218, 208), width=2)
    y += 22

    nxt = info.get("新王") or None
    if nxt:
        thumb = _load_card_art(str(nxt.get("背景") or ""), 108, 108)
        if thumb is not None:
            canvas.paste(thumb, (x, y))
            tx = x + 126
        else:
            tx = x
        draw.text((tx, y), "新 王 登 基", font=_load_card_font(21), fill=(190, 92, 62))
        draw.text((tx, y + 32),
                  _fit_text(draw, str(nxt.get("名称") or ""), 27, width - tx - 46),
                  font=_load_card_font(27, (r"C:\Windows\Fonts\msyhbd.ttc",) + _CARD_FONTS),
                  fill=(28, 28, 34))
        draw.text((tx, y + 74),
                  f"血量 {int(nxt.get('血量') or 0):,} · 防御 {int(nxt.get('防御') or 0):,}"
                  f" · 反击 {int(nxt.get('反击率') or 0)}%",
                  font=_load_card_font(20), fill=(100, 104, 112))
        y += 124
        quote = str(nxt.get("台词") or "")
        if quote:
            y = _draw_card_lines(draw, x, y, _wrap_card_lines(f"「{quote}」", 21,
                                                              width - pad * 2 - 20)[:2],
                                 21, (120, 116, 110), 32)
        footer = "全员出手已重置，继续战斗"
    else:
        tail = str(info.get("结尾") or "今日的战斗告一段落")
        y = _draw_card_lines(draw, x, y, _wrap_card_lines(tail, 23, width - pad * 2 - 20)[:2],
                             23, (60, 60, 68), 36)
        footer = ""

    bottom = min(height, max(y + 78, art_h + 420))
    canvas = canvas.crop((0, 0, width, bottom))
    draw = ImageDraw.Draw(canvas)
    if footer:
        draw.text((width // 2, bottom - 44), footer, font=_load_card_font(21),
                  fill=(130, 126, 120), anchor="ma")

    path = os.path.join(tempfile.gettempdir(), f"000123_kill_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] 世界BOSS结算卡已生成：{width}x{bottom} → {path}")
    return path


_FARM_TONE = {
    "ripe": (86, 160, 96),
    "grow": (96, 120, 190),
    "tree": (198, 158, 74),
    "empty": (176, 172, 164),
    "withered": (150, 116, 108),
}


_FARM_LABEL = {"ripe": "可收获", "grow": "生长中", "tree": "果树",
               "empty": "空地", "withered": "枯萎"}


def _render_farm_card(info: dict) -> str:
    """灵田面板卡：地块网格（支持 1~10 块，单数也能排） + 作物背包。"""
    from PIL import Image, ImageDraw
    plots = list(info.get("地块") or [])[:10]
    bag = info.get("背包") or {}
    width = 860
    cols = 2
    rows = max(1, (len(plots) + cols - 1) // cols)
    cell_w, cell_h, gap = 372, 168, 20
    grid_top = 178
    bag_lines = []
    for key in ("种子", "作物", "肥料"):
        items = bag.get(key) or {}
        if not items:
            bag_lines.append(f"{key}：空")
            continue
        parts = [f"{name}×{num}" for name, num in items.items()]
        line = f"{key}：" + "　".join(parts)
        # 一行放不下就折行（按字数估算，不省略任何物品）
        per_line = 26
        chunks = [line[i:i + per_line] for i in range(0, len(line), per_line)] or [line]
        bag_lines.extend(chunks)
    bag_h = 30 * len(bag_lines) + 40
    height = grid_top + rows * cell_h + (rows - 1) * gap + bag_h + 120

    canvas = Image.new("RGB", (width, height), (252, 251, 247))
    draw = ImageDraw.Draw(canvas)
    draw.text((width // 2, 44), "百 草 灵 田", font=_load_card_font(42, (_CARD_FONTS[1],)
                                                              + _CARD_FONTS),
              fill=(38, 40, 46), anchor="ma")
    draw.text((width // 2, 104),
              f"{info.get('昵称') or '群友'} · {info.get('地块数') or 0}/"
              f"{info.get('上限') or 10} 块地", font=_load_card_font(21),
              fill=(128, 132, 142), anchor="ma")
    draw.line((44, 144, width - 44, 144), fill=(226, 222, 210), width=2)

    for i, plot in enumerate(plots):
        col, row = i % cols, i // cols
        x = 44 + col * (cell_w + gap)
        y = grid_top + row * (cell_h + gap)
        kind = str(plot.get("状态") or "empty")
        tone = _FARM_TONE.get(kind, _FARM_TONE["empty"])
        draw.rounded_rectangle((x, y, x + cell_w, y + cell_h), radius=18,
                               fill=(255, 255, 255), outline=(232, 228, 216), width=2)
        draw.rounded_rectangle((x + 16, y + 20, x + 22, y + cell_h - 20), radius=3, fill=tone)
        draw.text((x + 40, y + 18), str(i + 1), font=_load_card_font(24),
                  fill=(196, 192, 184))
        name = str(plot.get("名称") or "空地")
        draw.text((x + 44, y + 54), name, font=_load_card_font(30),
                  fill=(38, 40, 46) if kind != "empty" else (150, 146, 138))
        note = str(plot.get("文案") or "")
        if note:
            draw.text((x + 44, y + 100), note, font=_load_card_font(19),
                      fill=(128, 132, 142))
        if kind in ("grow", "tree"):
            ratio = max(0.0, min(1.0, float(plot.get("进度") or 0)))
            draw.rounded_rectangle((x + 44, y + 132, x + cell_w - 24, y + 140),
                                   radius=4, fill=(234, 232, 226))
            done = int((cell_w - 68) * ratio)
            if done > 0:
                draw.rounded_rectangle((x + 44, y + 132, x + 44 + done, y + 140),
                                       radius=4, fill=tone)
        else:
            draw.text((x + cell_w - 24, y + 20), _FARM_LABEL.get(kind, ""),
                      font=_load_card_font(19, (_CARD_FONTS[1],) + _CARD_FONTS),
                      fill=tone, anchor="ra")

    bag_top = grid_top + rows * cell_h + (rows - 1) * gap + 18
    draw.line((44, bag_top, width - 44, bag_top), fill=(226, 222, 210), width=2)
    yy = bag_top + 22
    for line in bag_lines:
        br = _wrap_card_lines(line, 20, width - 120)
        yy = _draw_card_lines(draw, 44, yy, br[:1], 20, (86, 88, 96), 30)
        yy -= 30
        yy += 32

    draw.text((width // 2, height - 52), "· 播种 1 聚灵草 ｜ 收获 ｜ 施肥 ｜ 开垦 ｜ 偷菜 @某人 ·",
              font=_load_card_font(18), fill=(150, 146, 138), anchor="ma")
    path = os.path.join(tempfile.gettempdir(), f"000123_farm_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] 灵田面板卡已生成：{width}x{height} → {path}")
    return path


def _render_harvest_card(info: dict) -> str:
    """收获报告卡。"""
    from PIL import Image, ImageDraw
    items = list(info.get("条目") or [])[:6]
    width = 860
    height = 176 + 24 + len(items) * 122 + 150
    canvas = Image.new("RGB", (width, height), (252, 251, 247))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, width, 132), fill=(88, 132, 96))
    draw.text((44, 40), "收 获 报 告", font=_load_card_font(40, (_CARD_FONTS[1],) + _CARD_FONTS),
              fill=(255, 255, 255))
    draw.text((width - 44, 56), str(info.get("日期") or ""), font=_load_card_font(22),
              fill=(228, 240, 228), anchor="ra")
    draw.text((44, 172), f"本次收获 {info.get('块数') or 0} 块地", font=_load_card_font(22),
              fill=(128, 132, 142))

    y = 214
    for item in items:
        draw.rounded_rectangle((44, y, width - 44, y + 112), radius=16, fill=(255, 255, 255))
        lines = _wrap_card_lines(str(item.get("文本") or ""), 24, width - 400)
        _draw_card_lines(draw, 72, y + 26, lines[:2], 24, (38, 40, 46), 38)
        tag = str(item.get("标签") or "")
        if tag:
            draw.text((width - 72, y + 26), tag, font=_load_card_font(20),
                      fill=item.get("色") or (86, 160, 96), anchor="ra")
        y += 122

    draw.line((44, y + 8, width - 44, y + 8), fill=(226, 222, 210), width=2)
    draw.text((44, y + 34), "入库合计", font=_load_card_font(21), fill=(128, 132, 142))
    draw.text((44, y + 68), str(info.get("合计") or ""), font=_load_card_font(30,
              (_CARD_FONTS[1],) + _CARD_FONTS), fill=(38, 40, 46))
    path = os.path.join(tempfile.gettempdir(), f"000123_harvest_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] 收获报告卡已生成：{width}x{height} → {path}")
    return path


def _render_price_card(info: dict) -> str:
    """今日作物行情卡。"""
    from PIL import Image, ImageDraw
    rows = list(info.get("行") or [])[:16]
    width = 860
    height = 176 + len(rows) * 64 + 110
    canvas = Image.new("RGB", (width, height), (252, 251, 247))
    draw = ImageDraw.Draw(canvas)
    draw.text((width // 2, 44), "今 日 作 物 行 情",
              font=_load_card_font(38, (_CARD_FONTS[1],) + _CARD_FONTS),
              fill=(38, 40, 46), anchor="ma")
    draw.text((width // 2, 100), f"{info.get('日期') or ''} · 回收价每天浮动 ±40%",
              font=_load_card_font(20), fill=(128, 132, 142), anchor="ma")
    draw.line((44, 142, width - 44, 142), fill=(226, 222, 210), width=2)

    y = 166
    for row in rows:
        draw.text((44, y + 12), str(row.get("名") or ""), font=_load_card_font(25,
                  (_CARD_FONTS[1],) + _CARD_FONTS), fill=(38, 40, 46))
        draw.text((300, y + 14), str(row.get("时") or ""), font=_load_card_font(20),
                  fill=(128, 132, 142))
        draw.text((410, y + 14), str(row.get("方式") or ""), font=_load_card_font(20),
                  fill=(128, 132, 142))
        draw.text((640, y + 10), str(row.get("价") or ""), font=_load_card_font(27,
                  (_CARD_FONTS[1],) + _CARD_FONTS), fill=(38, 40, 46), anchor="ra")
        swing = str(row.get("浮动") or "")
        tone = (198, 96, 72) if swing.startswith("-") else (86, 160, 96)
        draw.text((width - 44, y + 14), swing, font=_load_card_font(20), fill=tone,
                  anchor="ra")
        draw.line((44, y + 56, width - 44, y + 56), fill=(238, 235, 228), width=1)
        y += 64

    draw.text((width // 2, height - 54),
              "· 交售 <作物> <数量> ｜ 挂售作物 <作物> <数量> <总价> ·",
              font=_load_card_font(18), fill=(150, 146, 138), anchor="ma")
    path = os.path.join(tempfile.gettempdir(), f"000123_price_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] 行情卡已生成：{width}x{height} → {path}")
    return path


def _render_talent_card(info: dict) -> str:
    """五行天赋雷达卡（宣纸风格）：六维属性占比 + 中心五行与精通点。"""
    from PIL import Image, ImageDraw

    axes = list(info.get("轴") or [])[:6]
    if len(axes) < 3:
        raise ValueError("天赋数据不完整")
    width, height = 860, 980
    paper = (246, 242, 232)
    ink = (56, 50, 40)
    muted = (128, 118, 100)
    seal = (176, 96, 72)

    canvas = Image.new("RGB", (width, height), paper)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((26, 26, width - 26, height - 26), outline=(206, 190, 158), width=3)
    draw.rectangle((36, 36, width - 36, height - 36), outline=(214, 202, 176), width=1)

    bold = (_CARD_FONTS[1],) + _CARD_FONTS
    draw.text((width // 2, 84), "五 行 天 赋", font=_load_card_font(36, bold),
              fill=ink, anchor="mm")
    head = (f"{info.get('昵称') or '群友'} · Lv.{info.get('等级') or 1}"
            f" · 可用天赋点 {info.get('可用点') or 0}"
            f" · 战力 {int(info.get('战力') or 0):,}")
    draw.text((width // 2, 132), head, font=_load_card_font(19), fill=muted, anchor="mm")

    cx, cy, radius = width // 2, 452, 196
    count = len(axes)

    def vertex(r, index):
        ang = -math.pi / 2 + index * 2 * math.pi / count
        return cx + r * math.cos(ang), cy + r * math.sin(ang)

    for level in (0.25, 0.5, 0.75, 1.0):
        draw.polygon([vertex(radius * level, i) for i in range(count)],
                     outline=(208, 196, 168))
    for i in range(count):
        draw.line((cx, cy, *vertex(radius, i)), fill=(208, 196, 168), width=1)

    points = [vertex(radius * float(a.get("比例") or 0.2), i)
              for i, a in enumerate(axes)]
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.polygon(points, fill=(150, 172, 132, 82))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")
    draw = ImageDraw.Draw(canvas)

    disc = 84
    draw.ellipse((cx - disc, cy - disc, cx + disc, cy + disc), fill=(252, 248, 238),
                 outline=seal, width=3)
    elem = str(info.get("五行") or "")
    elem_color = {"金": (188, 158, 78), "木": (96, 150, 96), "水": (86, 130, 188),
                  "火": (190, 84, 62), "土": (172, 132, 86)}.get(elem, (140, 132, 120))
    draw.text((cx, cy - 26), elem or "无", font=_load_card_font(50, bold),
              fill=elem_color, anchor="mm")
    mastery = int(info.get("精通") or 0)
    mastery_max = int(info.get("精通上限") or 6)
    draw.text((cx, cy + 18), f"五行精通 {mastery}/{mastery_max}",
              font=_load_card_font(15), fill=muted, anchor="mm")
    gap = 17
    x0 = cx - (mastery_max - 1) * gap / 2
    for i in range(mastery_max):
        x = x0 + i * gap
        y = cy + 44
        if i < mastery:
            draw.ellipse((x - 5, y - 5, x + 5, y + 5), fill=seal)
        else:
            draw.ellipse((x - 5, y - 5, x + 5, y + 5), outline=(206, 196, 176), width=2)

    draw.polygon(points, outline=(108, 128, 96), width=3)
    for x, y in points:
        draw.ellipse((x - 5, y - 5, x + 5, y + 5), fill=(96, 116, 84))

    for i, axis in enumerate(axes):
        lx, ly = vertex(radius + 62, i)
        draw.text((lx, ly), _fit_text(draw, str(axis.get("名") or ""), 22, 150),
                  font=_load_card_font(22, bold), fill=ink, anchor="mm")
        draw.text((lx, ly + 26), str(axis.get("值") or ""), font=_load_card_font(19),
                  fill=muted, anchor="mm")
        draw.text((lx, ly + 50), str(axis.get("占比") or ""), font=_load_card_font(17),
                  fill=(150, 170, 130), anchor="mm")

    draw.text((width // 2, 800), "属性强度占比", font=_load_card_font(19, bold),
              fill=ink, anchor="mm")
    line = "　".join(f"{a.get('名')} {a.get('占比')}" for a in axes)
    draw.text((width // 2, 834), line, font=_load_card_font(18), fill=muted, anchor="mm")

    draw.line((70, 872, width - 70, 872), fill=(226, 220, 204), width=1)
    draw.text((width // 2, 908), str(info.get("页脚") or ""), font=_load_card_font(18),
              fill=muted, anchor="mm")

    path = os.path.join(tempfile.gettempdir(),
                        f"000123_talent_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=92)
    logger.info(f"[000123] 五行天赋卡已生成：{width}x{height} → {path}")
    return path


def _render_farm_sale_card(info: dict) -> str:
    """交售凭条卡。"""
    from PIL import Image, ImageDraw
    width, height = 720, 860
    canvas = Image.new("RGB", (width, height), (250, 249, 245))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((36, 36, width - 36, height - 36), radius=22, fill=(255, 255, 255),
                           outline=(228, 224, 214), width=2)
    draw.text((width // 2, 84), "交 售 凭 条", font=_load_card_font(36, (_CARD_FONTS[1],)
              + _CARD_FONTS), fill=(38, 40, 46), anchor="ma")
    draw.text((width // 2, 134), f"{info.get('日期') or ''} · 百草灵田",
              font=_load_card_font(21), fill=(128, 132, 142), anchor="ma")
    draw.line((84, 176, width - 84, 176), fill=(226, 222, 210), width=2)

    crop = str(info.get("作物") or "")
    num = info.get("数量") or 0
    _draw_card_lines(draw, 96, 206, [f"🌾 {crop} ×{num}"], 28, (38, 40, 46), 42)
    draw.text((width - 96, 214), f"{info.get('单价') or ''} / 份", font=_load_card_font(21),
              fill=(128, 132, 142), anchor="ra")

    y = 300
    for label, value, tone in (
        ("单价", f"{info.get('单价') or ''}", (38, 40, 46)),
        ("数量", f"{num} 份", (38, 40, 46)),
        ("今日浮动", str(info.get("浮动") or ""),
         (198, 96, 72) if str(info.get("浮动") or "").startswith("-") else (86, 160, 96)),
    ):
        draw.text((96, y), label, font=_load_card_font(22), fill=(140, 136, 128))
        draw.text((width - 96, y - 2), value, font=_load_card_font(23), fill=tone, anchor="ra")
        draw.line((96, y + 44, width - 96, y + 44), fill=(240, 238, 232), width=1)
        y += 64

    draw.text((96, 500), "合计入账", font=_load_card_font(21), fill=(128, 132, 142))
    draw.text((96, 532), str(info.get("入账") or "—"),
              font=_load_card_font(46, (_CARD_FONTS[1],) + _CARD_FONTS), fill=(198, 158, 74))
    draw.line((96, 626, width - 96, 626), fill=(226, 222, 210), width=2)
    draw.text((96, 654), f"当前金币 {int(info.get('金币') or 0):,}",
              font=_load_card_font(22), fill=(38, 40, 46))
    draw.text((96, 700), f"剩余 {crop} ×{int(info.get('剩余') or 0)}",
              font=_load_card_font(20), fill=(128, 132, 142))
    draw.text((width // 2, height - 74), "百草灵田 · 本凭条仅供参考",
              font=_load_card_font(18), fill=(160, 156, 148), anchor="ma")
    path = os.path.join(tempfile.gettempdir(), f"000123_sale_{int(time.time() * 1000)}_"
                        f"{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=90)
    logger.info(f"[000123] 交售凭条已生成：{width}x{height} → {path}")
    return path


_FISH_QUALITY_COLOR = {
    "凡品": (150, 152, 158), "灵品": (86, 138, 214), "玄品": (150, 104, 200),
    "地品": (214, 148, 60), "天品": (206, 74, 62), "仙品": (222, 176, 72),
    "神品": (226, 122, 208),
}


def _render_fish_catch_card(info: dict) -> str:
    """Render the fishing catch report (dark wave poster).

    Args:
        info: Catch summary with 日期/时间/天气/用饵/剩余/条目/点评.

    Returns:
        Path of the generated JPEG.
    """
    from PIL import Image, ImageDraw

    width, pad, head, row_h = 860, 44, 210, 86
    items = list(info.get("条目") or [])[:12]
    height = head + 34 + row_h * max(1, len(items)) + 168

    canvas = Image.new("RGB", (width, height), (14, 22, 30))
    draw = ImageDraw.Draw(canvas)
    # 顶部海面渐变，底部 60px 过渡回正文底色
    for y in range(head + 60):
        tone = min(1.0, y / head)
        base = (int(18 + 18 * tone), int(34 + 30 * tone), int(46 + 34 * tone))
        if y > head:
            k = (y - head) / 60
            base = tuple(int(base[i] * (1 - k) + (14, 22, 30)[i] * k) for i in range(3))
        draw.line((0, y, width, y), fill=base)

    draw.text((pad, 54), "渔 获 战 报", font=_load_card_font(40), fill=(240, 246, 250))
    sub = " · ".join(str(x) for x in (info.get("日期"), info.get("时间"), info.get("天气")) if x)
    draw.text((pad, 112), sub, font=_load_card_font(20), fill=(150, 186, 200))

    y = head + 30
    for item in items:
        tone = _FISH_QUALITY_COLOR.get(str(item.get("品质") or ""), (150, 152, 158))
        draw.rounded_rectangle((pad, y, width - pad, y + row_h - 14), radius=16,
                               fill=(24, 34, 44))
        draw.rounded_rectangle((pad + 16, y + 22, pad + 24, y + row_h - 36), radius=4,
                               fill=tone)
        _draw_card_lines(draw, pad + 44, y + 14, [str(item.get("名称") or "")], 26,
                         (238, 242, 246), 34)
        draw.text((pad + 44, y + 50), str(item.get("品质") or ""),
                  font=_load_card_font(17), fill=tone)
        draw.text((width - pad - 18, y + 22), str(item.get("收益") or ""),
                  font=_load_card_font(24), fill=(240, 210, 140), anchor="ra")
        y += row_h

    y += 6
    draw.line((pad, y, width - pad, y), fill=(44, 62, 74), width=1)
    y += 24
    draw.text((pad, y), str(info.get("汇总") or ""), font=_load_card_font(20),
              fill=(240, 210, 140))
    y += 34
    draw.text((pad, y), str(info.get("用饵") or ""), font=_load_card_font(19),
              fill=(150, 186, 200))
    y += 30
    draw.text((pad, y), str(info.get("点评") or ""), font=_load_card_font(19),
              fill=(150, 186, 200))

    path = os.path.join(tempfile.gettempdir(),
                        f"000123_fish_{int(time.time() * 1000)}_{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=92)
    logger.info(f"[000123] 渔获战报已生成：{width}x{height} → {path}")
    return path


def _render_fish_drop_card(info: dict) -> str:
    """Render the rare-catch poster for one special fish.

    Args:
        info: Fish info with 名称/品质/收益/天气/时段/鱼竿/点评.

    Returns:
        Path of the generated JPEG.
    """
    from PIL import Image, ImageDraw

    width, height = 860, 720
    tone = _FISH_QUALITY_COLOR.get(str(info.get("品质") or ""), (150, 152, 158))
    canvas = Image.new("RGB", (width, height), (16, 20, 28))
    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for y in range(height):
        ratio = y / height
        gd.line((0, y, width, y), fill=(30, 58, 62, int(255 * (0.55 - 0.35 * ratio))))
    canvas = Image.alpha_composite(canvas.convert("RGBA"), glow).convert("RGB")

    rings = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rings)
    for radius, alpha in ((300, 26), (250, 34), (200, 44)):
        rd.ellipse((width // 2 - radius, 250 - radius, width // 2 + radius, 250 + radius),
                   outline=tone + (alpha,), width=2)
    canvas = Image.alpha_composite(canvas.convert("RGBA"), rings).convert("RGB")
    draw = ImageDraw.Draw(canvas)

    head = "🌊 出 货 ！"
    pick = _card_fonts(30)[1]
    head_w = sum(pick(ch)[0].getlength(ch) for ch in head)
    _draw_card_lines(draw, int(width / 2 - head_w / 2), 282, [head], 30, (150, 200, 210), 40)
    draw.text((width // 2, 400), str(info.get("名称") or ""),
              font=_load_card_font(72), fill=(246, 238, 220), anchor="mm")

    pill = f"● {info.get('品质') or ''}"
    pill_font = _load_card_font(22)
    pill_w = draw.textlength(pill, font=pill_font)
    draw.rounded_rectangle((width // 2 - pill_w / 2 - 22, 462,
                            width // 2 + pill_w / 2 + 22, 512),
                           radius=25, fill=(56, 42, 24), outline=tone, width=2)
    draw.text((width // 2, 487), pill, font=pill_font, fill=tone, anchor="mm")
    draw.text((width // 2, 566), str(info.get("收益") or ""),
              font=_load_card_font(34), fill=(240, 214, 150), anchor="mm")
    draw.text((width // 2, 622), str(info.get("点评") or ""),
              font=_load_card_font(20), fill=(160, 178, 190), anchor="mm")
    foot = " · ".join(str(x) for x in (info.get("时段"), info.get("天气"),
                                       info.get("鱼竿")) if x)
    draw.text((width // 2, 676), foot, font=_load_card_font(17),
              fill=(126, 142, 156), anchor="mm")

    path = os.path.join(tempfile.gettempdir(),
                        f"000123_fishdrop_{int(time.time() * 1000)}_{random.randint(100, 999)}.jpg")
    canvas.save(path, quality=92)
    logger.info(f"[000123] 出货卡已生成：{width}x{height} → {path}")
    return path


# ======================= 灵宠卡（游戏卡牌风） =======================
def _render_pet_pair_card(info: dict) -> str:
    """出战位 + 携带位双卡（游戏卡牌风）：稀有度光边 + 星级 + 十格亲密条。

    Args:
        info: 000123 挂在 image 段 data["pet_pair"] 里的字典（槽位/页脚）。

    Returns:
        临时 JPG 的绝对路径。
    """
    import tempfile
    import time

    from PIL import ImageDraw

    width, pad = _CARD_WIDTH, _CARD_PAD
    slots = info.get("槽位") or []
    block_h = 330
    top = 128
    height = top + 2 * (block_h + 18) + 66
    canvas = _pet_bg(width, height)
    draw = ImageDraw.Draw(canvas)

    _draw_card_lines(draw, pad, 34, ["MY PETS"], 20, (168, 150, 255), 26)
    _draw_card_lines(draw, pad, 62, ["我 的 灵 宠"], 32, (246, 242, 255), 42)

    for i, slot in enumerate(slots[:2]):
        y0 = top + i * (block_h + 18)
        tone = _pet_tone(str(slot.get("稀有度") or ""))
        draw.rounded_rectangle((pad, y0, width - pad, y0 + block_h), radius=24,
                               fill=(31, 27, 48), outline=tone, width=3)
        tag = str(slot.get("tag") or ("出战" if i == 0 else "携带"))
        draw.rounded_rectangle((pad + 16, y0 + 16, pad + 104, y0 + 46), radius=14, fill=tone)
        _draw_card_lines(draw, pad + 30, y0 + 21, [tag], 18, (20, 17, 28), 26)
        stars = "★" * _PET_STARS.get(str(slot.get("稀有度") or ""), 1)
        _draw_card_lines(draw, width - pad - 16 - 22 * len(stars), y0 + 20,
                         [stars], 20, tone, 26)

        art = _pet_art(str(slot.get("file") or ""), 232, 232, 20, tone)
        canvas.paste(art, (pad + 18, y0 + 62))

        tx = pad + 18 + 232 + 24
        tw = width - pad - tx - 18
        _draw_card_lines(draw, tx, y0 + 64,
                         [_fit_text(draw, str(slot.get("名称") or "（空）"), 30, tw)],
                         30, (246, 242, 255), 40)
        sub = " ｜ ".join(
            x for x in (
                f"{slot.get('稀有度名')}·{slot.get('稀有度')}" if slot.get("稀有度") else "",
                f"{slot.get('五行')}" if slot.get("五行") else "",
                f"Lv.{slot.get('等级')}" if slot.get("等级") else "",
            ) if x
        ) or "——"
        _draw_card_lines(draw, tx, y0 + 108, [sub], 18, (188, 176, 222), 26)

        bond = int(slot.get("亲密") or 0)
        _pet_pips(draw, tx, y0 + 146, bond, count=10, step=min(34, tw // 10), bar=min(26, tw // 12))
        _draw_card_lines(draw, tx, y0 + 164, [f"亲密 {bond}/100"], 16, (160, 150, 196), 24)

        attr = str(slot.get("属性") or "无属性加成")
        draw.rounded_rectangle((tx, y0 + 196, width - pad - 18, y0 + 236), radius=12,
                               fill=(42, 36, 62))
        _draw_card_lines(draw, tx + 14, y0 + 204,
                         [_fit_text(draw, attr, 17, tw - 28)], 17, (216, 208, 246), 26)

        passive = str(slot.get("被动") or "")
        for _pre in ("被动：", "被动:", "被动"):
            if passive.startswith(_pre):
                passive = passive[len(_pre):].strip()
                break
        if passive:
            _draw_card_lines(draw, tx, y0 + 246,
                             _wrap_card_lines("被动　" + passive, 16, tw)[:2],
                             16, (168, 158, 200), 23)
        active = str(slot.get("主动") or "")
        for _pre in ("主动：", "主动:", "主动"):
            if active.startswith(_pre):
                active = active[len(_pre):].strip()
                break
        if active:
            _draw_card_lines(draw, tx, y0 + 288,
                             _wrap_card_lines("主动　" + active, 16, tw)[:1],
                             16, (168, 158, 200), 23)

    footer = str(info.get("页脚") or "出战会追击 · 携带给全域加成")
    _draw_card_lines(draw, _centered_line_x(footer, 16, width), height - 46,
                     [footer], 16, (132, 122, 170), 24)

    path = tempfile.gettempdir() + f"/000123_petpair_{int(time.time() * 1000)}.jpg"
    canvas.save(path, "JPEG", quality=90)
    logger.info(f"[000123] 灵宠双卡已生成：{width}x{height} → {path}")
    return path


def _render_pet_card(info: dict, source: str) -> str:
    """灵宠图鉴详情卡（游戏卡牌风）：左侧立绘，右侧等级/亲密，下方数据条。

    Args:
        info: 000123 挂在 image 段 data["pet"] 里的字典。
        source: 立绘本地路径。

    Returns:
        临时 JPG 的绝对路径。
    """
    import tempfile
    import time

    from PIL import ImageDraw

    width, pad = _CARD_WIDTH, _CARD_PAD
    tone = _pet_tone(str(info.get("稀有度") or ""))
    paras = [str(p) for p in (info.get("段落") or [])][:4]
    attrs = [(str(a[0]), str(a[1])) for a in (info.get("attrs") or []) if len(a) >= 2]
    # 头部已经写了五行/等级，下面就不再重复
    attrs = [a for a in attrs if a[0] not in ("五行", "等级")][:4]
    if not attrs:
        attrs = [("上限", f"Lv.{info.get('上限') or info.get('等级') or 1}")]
    height = 470 + len(attrs) * 72 + len(paras) * 130 + 96
    canvas = _pet_bg(width, height)
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((pad - 8, 18, width - pad + 8, height - 18), radius=28,
                           outline=tone, width=3)

    art = _pet_art(source, 336, 384, 22, tone)
    canvas.paste(art, (pad + 8, 46))

    x = pad + 8 + 336 + 24
    tw = width - pad - x - 16
    _draw_card_lines(draw, x, 52, [_fit_text(draw, f"【{info.get('稀有度名') or info.get('稀有度') or ''}·{info.get('稀有度') or ''}】", 18, tw)],
                     18, tone, 26)
    _draw_card_lines(draw, x, 84, [_fit_text(draw, str(info.get("名称") or ""), 34, tw)],
                     34, (246, 242, 255), 44)
    _draw_card_lines(draw, x, 138, [f"{info.get('五行') or '—'}属性"], 18, (186, 174, 220), 26)
    _draw_card_lines(draw, x, 168, [f"Lv.{info.get('等级') or 1}"], 30, (246, 242, 255), 40)

    bond = int(info.get("亲密") or 0)
    _draw_card_lines(draw, x, 222, ["亲密度"], 15, (160, 150, 196), 22)
    _pet_pips(draw, x, 246, bond, count=10, step=min(28, tw // 11), bar=min(18, tw // 14))
    _draw_card_lines(draw, x, 276, [f"{bond}/100"], 15, (160, 150, 196), 22)

    y = 470
    for label, value in attrs[:4]:
        value = "".join(ch for ch in value if not _is_emoji(ch)).strip() or "—"
        draw.rounded_rectangle((pad, y, width - pad, y + 62), radius=16, fill=(34, 29, 52))
        _draw_card_lines(draw, pad + 20, y + 18, [label], 18, (162, 152, 196), 26)
        draw.text((width - pad - 20, y + 16), _fit_text(draw, value, 21, width // 2),
                  font=_load_card_font(21), fill=(246, 240, 255), anchor="ra")
        y += 72

    for para in paras:
        text = "".join(ch for ch in str(para) if not _is_emoji(ch))
        head, _, rest = text.partition("：")
        draw.rounded_rectangle((pad, y + 6, width - pad, y + 116), radius=18, fill=(34, 29, 52))
        _draw_card_lines(draw, pad + 20, y + 20, [head], 17, tone, 24)
        _draw_card_lines(draw, pad + 20, y + 48,
                         _wrap_card_lines(rest or text, 19, width - pad * 2 - 40)[:2],
                         19, (220, 212, 246), 27)
        y += 130

    foot = str(info.get("页脚") or "灵宠图鉴")
    _draw_card_lines(draw, _centered_line_x(foot, 16, width), height - 48,
                     [foot], 16, (120, 110, 156), 24)

    path = tempfile.gettempdir() + f"/000123_pet_{int(time.time() * 1000)}_{random.randint(100, 999)}.jpg"
    canvas.save(path, "JPEG", quality=90)
    logger.info(f"[000123] 灵宠详情卡已生成：{width}x{height} → {path}")
    return path


def _render_pet_gallery(items: list, title: str = "") -> str:
    """多只灵宠拼一张卡牌网格图（仓库/十连/市场共用）。

    Args:
        items: [{"file": .., "名称": .., "稀有度": .., "稀有度名": .., "五行": ..,
                 "等级": .., "价格": ..}, ...]
        title: 顶部标题，可为空。

    Returns:
        临时 JPG 的绝对路径。

    Raises:
        ValueError: 一条都没有时抛出，调用方回退成发原图。
    """
    import tempfile
    import time

    from PIL import ImageDraw

    width, pad = _CARD_WIDTH, _CARD_PAD
    inner = width - pad * 2
    gap = 18
    cell_w = (inner - gap) // 2
    thumb_h = int(cell_w * 0.74)
    cell_h = thumb_h + 104
    rows = (len(items) + 1) // 2
    if not items or rows == 0:
        raise ValueError("灵宠拼图没有可用条目")
    height = pad + 76 + rows * cell_h + pad

    canvas = _pet_bg(width, height)
    draw = ImageDraw.Draw(canvas)
    head = _clean_card_text(title) if title else "灵 宠"
    _draw_card_lines(draw, _centered_line_x(head, 26, width), pad, [head],
                     26, (246, 242, 255), 36)

    for index, item in enumerate(items):
        cx = pad + (index % 2) * (cell_w + gap)
        cy = pad + 76 + (index // 2) * cell_h
        tone = _pet_tone(str(item.get("稀有度") or ""))
        draw.rounded_rectangle((cx, cy, cx + cell_w, cy + cell_h - 12), radius=20,
                               fill=(31, 27, 48), outline=tone, width=3)
        stars = "★" * _PET_STARS.get(str(item.get("稀有度") or ""), 1)
        _draw_card_lines(draw, cx + cell_w - 14 - 15 * len(stars), cy + 10,
                         [stars], 15, tone, 22)
        art = _pet_art(str(item.get("file") or ""), cell_w - 24, thumb_h - 16, 16, tone)
        canvas.paste(art, (cx + 12, cy + 32))

        name = _fit_text(draw, str(item.get("名称") or ""), 22, cell_w - 28)
        _draw_card_lines(draw, cx + 14, cy + thumb_h + 22, [name], 22, (246, 242, 255), 30)
        sub = " ".join(
            x for x in (
                f"{item.get('稀有度名') or item.get('稀有度') or ''}·{item.get('稀有度') or ''}",
                f"{item.get('五行')}" if item.get("五行") else "",
                f"Lv.{item.get('等级')}" if item.get("等级") else "",
            ) if x
        )
        price = int(item.get("价格") or 0)
        chip_font = _load_card_font(14)
        chip = f"{price:,} 铜币" if price else ""
        chip_w = int(chip_font.getlength(chip)) + 24 if chip else 0
        sub_w = cell_w - 28 - (chip_w + 10 if chip else 0)
        _draw_card_lines(draw, cx + 14, cy + thumb_h + 56,
                         [_fit_text(draw, sub, 15, max(60, sub_w))], 15, (168, 158, 200), 22)
        if chip:
            top_y = cy + thumb_h + 50
            draw.rounded_rectangle((cx + cell_w - 14 - chip_w, top_y,
                                    cx + cell_w - 14, top_y + 30),
                                   radius=10, fill=(44, 36, 66))
            draw.text((cx + cell_w - 14 - chip_w // 2, top_y + 6), chip,
                      font=chip_font, fill=(236, 208, 150), anchor="ma")

    path = os.path.join(tempfile.gettempdir(),
                        f"000123_pets_{int(time.time() * 1000)}_{random.randint(100, 999)}.jpg")
    canvas.save(path, "JPEG", quality=90)
    logger.info(f"[000123] 灵宠拼图已生成：{width}x{height} → {path}")
    return path



