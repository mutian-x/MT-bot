"""图片特效：像素画 / 拼豆图纸 / 字符画 / 素描 / 老照片 / 宫格切图 / 混淆图

全部用 Pillow + numpy 实现，**不引 cv2 / scipy / skimage**——
那几个库会让打出来的 exe 从 30MB 涨到 200MB+，而这里的算法手写反更可控。

图源：同一条消息里带的图，或「回复」一张图再发指令（复用 image_sys 的取图逻辑）。
"""
from __future__ import annotations

import asyncio
import hashlib
import math

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from plugins.image_sys import (
    _font,
    _save_img,
    _source_image,
    _tmp,
)


def _save_png(img: Image.Image) -> str:
    """PNG 输出。混淆图必须走这条路：JPEG 的有损块效应会让逆变换后满屏噪点。"""
    path = _tmp("fx", "png")
    img.save(path, format="PNG", optimize=True)
    return path


def _fit_long(img: Image.Image, long_side: int) -> Image.Image:
    """长边缩到指定像素，短边等比（只缩不放）。"""
    w, h = img.size
    if max(w, h) <= long_side:
        return img
    scale = long_side / max(w, h)
    return img.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)


def _grid_size(img: Image.Image, cols: int) -> tuple[int, int]:
    """按长边算格子数，返回 (列数, 行数)。"""
    w, h = img.size
    if w >= h:
        return cols, max(1, round(h * cols / w))
    return max(1, round(w * cols / h)), cols


# ============ 像素画 ============
def pixel_art(img: Image.Image, cols: int = 64) -> Image.Image:
    """长边压成 cols 格，再用 NEAREST 放大回去，块边缘是硬的。

    cols=2 就是 2×2 共 4 个色块；长图按长边算，短边等比。
    """
    cols = max(2, min(300, int(cols)))
    nw, nh = _grid_size(img, cols)
    small = img.resize((nw, nh), Image.NEAREST)
    # 每格放大的像素数：控制在长边 720 左右
    side = max(2, 720 // max(nw, nh))
    out = small.resize((nw * side, nh * side), Image.NEAREST)
    # 像素画稍微提一点饱和，更像 8-bit 游戏画面
    return ImageEnhance.Color(out).enhance(1.12)


# ============ 拼豆图纸 ============
BEAD_COLORS = 24
BEAD_CELL = 22          # 每格像素，原来 15 太小，手机上看不清格子


def bead_pattern(img: Image.Image, cols: int = 36) -> Image.Image:
    """像素化 + 网格线 + 底部色号表，能照着拼。

    cols 是长边格数：越大越接近原图、越难拼；越小越好拼。
    图和色表都水平居中，不会因为宽度不一致靠左留白。
    """
    cols = max(8, min(80, int(cols)))
    nw, nh = _grid_size(img, cols)
    small = img.resize((nw, nh), Image.LANCZOS)
    # 限色：拼豆买不到那么多颜色，24 色足够
    quant = small.quantize(colors=BEAD_COLORS, method=Image.Quantize.MEDIANCUT).convert("RGB")

    cell = BEAD_CELL
    grid_w, grid_h = nw * cell, nh * cell
    px = quant.load()

    # 统计每种颜色用了多少格，按用量排序
    tally: dict[tuple, int] = {}
    for y in range(nh):
        for x in range(nw):
            tally[px[x, y]] = tally.get(px[x, y], 0) + 1
    ranked = sorted(tally.items(), key=lambda kv: -kv[1])
    index = {rgb: i + 1 for i, (rgb, _n) in enumerate(ranked)}

    # 色表：每行 6 个
    per_row = 6
    rows = max(1, math.ceil(len(ranked) / per_row))
    legend_col_w = 132
    legend_w = per_row * legend_col_w
    # 画布取「图」和「色表」里更宽的那个，两边都居中
    canvas_w = max(grid_w, legend_w) + 24
    canvas_h = grid_h + 46 + rows * 46 + 12
    canvas = Image.new("RGB", (canvas_w, canvas_h), (252, 252, 250))
    draw = ImageDraw.Draw(canvas)

    ox = (canvas_w - grid_w) // 2
    canvas.paste(quant.resize((grid_w, grid_h), Image.NEAREST), (ox, 0))

    # 网格线：每格 1px，10 格加一条粗线方便数
    for i in range(nw + 1):
        x = min(ox + i * cell, ox + grid_w - 1)
        draw.line([(x, 0), (x, grid_h)], fill=(120, 120, 120) if i % 10 else (60, 60, 60), width=1)
    for j in range(nh + 1):
        y = min(j * cell, grid_h - 1)
        draw.line([(ox, y), (ox + grid_w, y)], fill=(120, 120, 120) if j % 10 else (60, 60, 60), width=1)

    # 标题与色表都居中
    font = _font(16, bold=False)
    font_b = _font(18)
    title = f"拼豆图纸 {nw}×{nh}　共 {len(ranked)} 色"
    tw = draw.textlength(title, font=font_b)
    draw.text(((canvas_w - tw) / 2, grid_h + 8), title, font=font_b, fill=(40, 40, 40))
    legend_x0 = (canvas_w - legend_w) // 2 + 6
    for k, (rgb, cnt) in enumerate(ranked):
        row, col = divmod(k, per_row)
        bx = legend_x0 + col * legend_col_w
        by = grid_h + 40 + row * 46
        draw.rectangle([bx, by, bx + 30, by + 30], fill=rgb, outline=(90, 90, 90))
        draw.text((bx + 36, by + 1), f"{index[rgb]:>2d} 号", font=font, fill=(30, 30, 30))
        draw.text((bx + 36, by + 18), f"{cnt} 颗", font=font, fill=(110, 110, 110))
    return canvas


# ============ 字符画（只保留图片版） ============
# 文字版已删：手机一行 15 汉字宽 ≈ 32×8 格，信息量根本不够认出照片，发了也是一堆符号。
# 图片版不受这个限制：把字符渲染成 PNG，每个字符按原图对应颜色着色，辨识度高得多。
#
# 字符选择按**实际墨量**反查，而不是按序号平均切灰阶——
# @ 的墨量接近 0.7、. 只有 0.05，均匀分布会让中间调全落到淡符号上，整张图发飘。
ART_RAMP_IMG = {
    "sym": "@%#*+=-:. ",             # 经典 ASCII 灰阶，层次最全
    "wide": "＠％＃＋＝－：\u3000",
}

# 图片版是 Consolas 渲染（字宽 0.55、行高 1.18）→ 1.18 / 0.55 ≈ 2.15。
ART_ASPECT_IMG = {"sym": 2.15, "wide": 1.05}
ART_MIN_COLS, ART_MAX_COLS = 20, 300
ART_DEFAULT_COLS = 180             # 默认列数放大，字符更密、细节更清楚


def _art_luma(img: Image.Image, cols: int, aspect: float) -> np.ndarray:
    """把图缩成 cols×rows 的亮度矩阵（0=黑 1=白）。"""
    w, h = img.size
    rows = max(2, round(cols * h / w / aspect))
    small = img.convert("L").resize((cols, rows), Image.LANCZOS)
    # 格子只有一两百个，轮廓比灰度重要：先锐化，再按实际分位拉伸，
    # 否则细节全被压成一团中间灰。
    small = small.filter(ImageFilter.UnsharpMask(radius=1.2, percent=180, threshold=2))
    a = np.asarray(small, dtype=np.float32)
    lo, hi = np.percentile(a, 3), np.percentile(a, 97)
    if hi - lo < 8:
        lo, hi = 0.0, 255.0
    return np.clip((a - lo) / (hi - lo), 0.0, 1.0)


def _trim_rows(a: np.ndarray, *others: np.ndarray):
    """裁掉首尾整行近白的行，其他矩阵（比如颜色）按同样的行裁，保证一一对应。"""
    keep = np.where(a.mean(axis=1) < 0.97)[0]
    if not keep.size:
        return (a,) + others
    lo, hi = int(keep[0]), int(keep[-1]) + 1
    return (a[lo:hi],) + tuple(o[lo:hi] for o in others)


# 等宽字体：只有等宽字体逐字符画出来才对得上格子，比例字体会一路歪出去
_MONO_FONTS = (
    r"C:\Windows\Fonts\consola.ttf",        # Consolas
    r"C:\Windows\Fonts\lucon.ttf",          # Lucida Console
    r"C:\Windows\Fonts\cour.ttf",           # Courier New
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/System/Library/Fonts/Menlo.ttc",
)


def _mono_font(size: int):
    for path in _MONO_FONTS:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return _font(size)


def _glyph_ink(font, cw: float, line_h: int, chars: str) -> list[float]:
    """量每个字符实际占多少墨（画到白底数暗像素）。

    符号的"黑"跟笔画粗细不成正比：@ 的墨量接近 70%，而 + 只有 35%。
    直接按序号切灰阶，中间调会整体偏亮、图就发灰；按墨量反查就线性了。
    """
    cell = (max(2, int(cw) + 2), line_h + 2)
    inks = []
    for ch in chars:
        box = Image.new("L", cell, 255)
        ImageDraw.Draw(box).text((1, 0), ch, font=font, fill=0)
        inks.append(float((255.0 - np.asarray(box, np.float32)).mean()) / 255.0)
    return inks


def _ink_lut(inks: list[float]) -> np.ndarray:
    """亮度 0~255 → 墨量最接近的那个字符下标。"""
    raw = np.asarray(inks, np.float32)
    # 绝对值没意义（一行字符总墨量本来就只有几十个百分点），归一化到 0~1 再比
    raw = raw / raw.max() if raw.max() > 0 else raw
    order = np.argsort(raw)
    ink_sorted = raw[order]
    targets = 1.0 - np.arange(256, dtype=np.float32) / 255.0     # 越暗目标墨量越大
    pos = np.clip(np.searchsorted(ink_sorted, targets), 0, len(ink_sorted) - 1)
    left = np.clip(pos - 1, 0, len(ink_sorted) - 1)
    nearer = np.where(np.abs(ink_sorted[left] - targets) <
                      np.abs(ink_sorted[pos] - targets), left, pos)
    return order[nearer]


def ascii_image(img: Image.Image, cols: int = 100, style: str = "sym",
                color: bool = True) -> Image.Image:
    """图片版字符画：字符逐个按固定步距画到 PNG 上，列数不受手机宽度限制。

    color=True 时每个字符按原图对应位置的颜色渲染（深色底），辨识度比黑白高得多；
    字符本身仍然是 ASCII 符号，只是着了色。
    """
    style = style if style in ART_RAMP_IMG else "sym"
    cols = max(ART_MIN_COLS, min(ART_MAX_COLS, int(cols)))
    a = _art_luma(img, cols, ART_ASPECT_IMG[style])

    # 颜色按同样的网格取平均色；亮度裁掉首尾空行时，颜色跟着裁，不能错位
    rgb = None
    if color:
        h = max(2, round(cols * img.height / img.width / ART_ASPECT_IMG[style]))
        small = img.convert("RGB").resize((cols, h), Image.LANCZOS)
        rgb = np.asarray(small, np.float32)
        a, rgb = _trim_rows(a, rgb)
    a, = _trim_rows(a)
    a = a[:170]
    if rgb is not None:
        rgb = rgb[:len(a)]
        # 原色在深色底上暗部会看不见，整体提亮一档；色相和相对浓淡都保留
        rgb = np.clip(rgb * 0.55 + 255.0 * 0.45, 0, 255).astype(np.uint8)

    # 字号跟着列数走，总宽压在 1800 左右（半角符号窄，同样宽度能给更大字号）
    size = max(7, min(26, (3300 if style == "sym" else 2200) // cols))
    line_h = max(size + 1, int(round(size * 1.18)))
    font = _mono_font(size) if style == "sym" else _font(size)
    # 半角字符用等宽字体的 M 宽度，全角字符用一个汉字的宽度
    cw = max(1.0, float(font.getlength("M" if style == "sym" else "国")))
    ramp = ART_RAMP_IMG[style]                # 已含空格（最亮档），等宽渲染不会歪

    lut = _ink_lut(_glyph_ink(font, cw, line_h, ramp))
    idx = lut[np.clip((a * 255.0).astype(np.int32), 0, 255)]

    rows = idx.shape[0]
    pad = 16
    bg = (12, 12, 16) if color else (255, 255, 255)
    canvas = Image.new("RGB", (int(cw * cols) + pad * 2,
                               rows * line_h + pad * 2), bg)
    draw = ImageDraw.Draw(canvas)
    for i in range(rows):
        y = pad + i * line_h
        for j in range(cols):
            ch = ramp[idx[i, j]]
            if ch == " ":
                continue                      # 空格不画，省下大量绘制
            fill = tuple(int(v) for v in rgb[i, j]) if color else (20, 20, 20)
            draw.text((pad + j * cw, y), ch, font=font, fill=fill)
    return canvas


# ============ 素描线稿 ============
def sketch(img: Image.Image, strength: float = 0.9) -> Image.Image:
    """color-dodge 铅笔线稿。

    strength = 线条最深能到多黑（0~1）：
      1.0  纯线稿：死黑线 + 纯白底，细节丢得多
      0.9  默认：深灰线，像 2B 铅笔，细节保留得住
      0.6  浅：像 HB 轻轻打的稿
    """
    strength = max(0.0, min(1.0, float(strength)))
    g = img.convert("L")
    inv = ImageOps.invert(g)
    # 半径要小：平涂色块的边界会被 dodge 放大成一整片灰晕，半径越大越脏
    radius = max(1.2, min(g.size) // 220)
    blurred = inv.filter(ImageFilter.GaussianBlur(radius))
    a = np.asarray(g, dtype=np.float32)
    b = np.asarray(blurred, dtype=np.float32)
    dodge = np.clip(a * 255.0 / np.maximum(255.0 - b, 1.0), 0, 255)

    # dodge 的输出跟图像内容强相关：平涂图整体偏亮、照片整体偏暗。
    # 用实际分布做百分位拉伸，线条深浅才稳定，不用每张图猜参数。
    lo = float(np.percentile(dodge, 1.0))
    hi = float(np.percentile(dodge, 99.5))
    if hi - lo < 8.0:
        norm = dodge
    else:
        norm = np.clip((dodge - lo) * (255.0 / (hi - lo)), 0, 255)
    # 纸色 252，线条按 strength 往下压：strength=1 才是死黑
    out = 252.0 - (255.0 - norm) * strength
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8)).convert("RGB")


# ============ 老照片 ============
def _vignette(size: tuple[int, int], strength: float = 0.62) -> Image.Image:
    """径向暗角遮罩：中心白、四周黑，用作变暗的蒙版。"""
    w, h = size
    yy, xx = np.mgrid[0:h, 0:w]
    cx, cy = w / 2.0, h / 2.0
    r = np.hypot((xx - cx) / max(cx, 1), (yy - cy) / max(cy, 1)) / math.sqrt(2)
    mask = np.clip(1.0 - strength * np.power(r, 2.2), 0.0, 1.0) * 255
    return Image.fromarray(mask.astype(np.uint8)).convert("L")


def old_photo(img: Image.Image) -> Image.Image:
    """棕褐调 + 颗粒噪点 + 暗角。"""
    sepia = ImageOps.colorize(
        img.convert("L"), black="#2a1c0c", white="#f2e4c8", mid="#9c7648"
    )
    arr = np.asarray(sepia, dtype=np.float32)
    # 噪点强度随图幅走，小图上不要糊成雪花
    noise = np.random.default_rng(20261205).normal(0.0, 11.0, arr.shape[:2])
    arr = np.clip(arr + noise[:, :, None], 0, 255).astype(np.uint8)
    out = Image.fromarray(arr)

    mask = _vignette(out.size, 0.66)
    dark = ImageEnhance.Brightness(out).enhance(0.42)
    return Image.composite(dark, out, mask)


# ============ 切图（2/3/4/6/8/9/10 宫格）============
# 数字 → (行, 列)。只收能排成整齐小格的数，5、7 这种排出来缺一角，不做。
TILE_LAYOUTS = {
    2: (1, 2),
    3: (1, 3),
    4: (2, 2),
    6: (2, 3),
    8: (2, 4),
    9: (3, 3),
    10: (2, 5),
}


def grid_tiles(img: Image.Image, count: int = 9) -> list[Image.Image]:
    """切成 rows×cols 张小图，按 1→N（从左到右、从上到下）顺序返回。

    先按行列数均分并居中裁掉余数，避免最后一行/列缺一条边。
    """
    rows, cols = TILE_LAYOUTS.get(int(count), (3, 3))
    w, h = img.size
    cw, ch = w // cols, h // rows
    if cw < 8 or ch < 8:
        return [img.copy()]
    left = (w - cw * cols) // 2
    top = (h - ch * rows) // 2
    tiles = []
    for r in range(rows):
        for c in range(cols):
            x, y = left + c * cw, top + r * ch
            tiles.append(img.crop((x, y, x + cw, y + ch)))
    return tiles


# ============ 混淆图（Hilbert 曲线置换）============
# 主流「混淆图」工具（小番茄 / 光棱坦克 / cnpxs1）用的是同一套算法：
#   1. 用广义 Hilbert 曲线遍历整幅图，把二维像素排成一维序列 curve[]
#   2. 沿这条序列整体循环位移 offset = round(φ' × W × H × key)，φ' = (√5−1)/2
#   3. 混淆 dst[curve[(i+offset)%N]] = src[curve[i]]，解混淆反向搬回来
#
# 为什么不是切块洗牌：切块后一眼就能看出「这是一堆挪了位的碎片」，块边界清清楚楚；
# 曲线置换是**每个像素都被搬走**，看起来是彩色噪点，但颜色直方图与原图逐位相同。
#
# 为什么压缩后还能解：位置映射只由 (宽, 高) 决定，**与像素值完全无关**，
# JPEG 只会改颜色、改不了这个映射。而曲线保持空间局部性（相邻像素在序列里也相邻），
# 压缩损伤被限制在邻近区域，解出来的画面仍然清晰。
SCRAMBLE_LONG = 720          # 长边上限，保证收发两端尺寸可预测
DEFAULT_SECRET = "000123"    # 默认密码 = key 1，与公开工具完全互通


def _seed_of(secret: str) -> int:
    """密码 → 位移倍率 key。默认密码返回 1，产出的图别人用在线工具也能解。"""
    if not secret or secret == DEFAULT_SECRET:
        return 1
    digest = hashlib.md5(secret.encode("utf-8")).hexdigest()
    return int(digest[:8], 16) % 9973 + 1


def _hilbert_curve(width: int, height: int) -> np.ndarray:
    """广义 Hilbert(Gilbert) 曲线：返回按遍历顺序排列的像素线性索引 (y*w+x)。

    迭代 + 显式栈，逐行移植 cnpxs1 / @wang213/hunxiao 的实现。
    顺序必须与公开工具逐位一致，否则两边的图互相解不开。
    """
    w = width
    total = width * height
    order = np.empty(total, dtype=np.int64)
    idx = 0
    depth = int(math.ceil(math.log2(max(width, height)))) * 2 + 8
    stack: list[int] = [0] * (depth * 6)
    if width >= height:
        stack[0:6] = [0, 0, width, 0, 0, height]
    else:
        stack[0:6] = [0, 0, 0, height, width, 0]
    sp = 6

    while sp > 0:
        sp -= 6
        x0, y0, dx1, dy1, dx2, dy2 = stack[sp:sp + 6]
        cell_w = abs(dx1 + dy1)
        cell_h = abs(dx2 + dy2)
        sx1 = (dx1 > 0) - (dx1 < 0)
        sy1 = (dy1 > 0) - (dy1 < 0)
        sx2 = (dx2 > 0) - (dx2 < 0)
        sy2 = (dy2 > 0) - (dy2 < 0)

        if cell_h == 1:
            # 平凡行填充：整行连续，直接批量算下标
            step = sx1 + sy1 * w
            order[idx:idx + cell_w] = y0 * w + x0 + step * np.arange(cell_w)
            idx += cell_w
            continue

        if cell_w == 1:
            step = sx2 + sy2 * w
            order[idx:idx + cell_h] = y0 * w + x0 + step * np.arange(cell_h)
            idx += cell_h
            continue

        hx1, hy1 = dx1 >> 1, dy1 >> 1
        hx2, hy2 = dx2 >> 1, dy2 >> 1
        half_w = abs(hx1 + hy1)
        half_h = abs(hx2 + hy2)

        if 2 * cell_w > 3 * cell_h:
            if (half_w & 1) and cell_w > 2:
                hx1 += sx1
                hy1 += sy1
            need = sp + 12
            if len(stack) < need:
                stack.extend([0] * (need - len(stack)))
            stack[sp:sp + 6] = [x0 + hx1, y0 + hy1, dx1 - hx1, dy1 - hy1, dx2, dy2]
            sp += 6
            stack[sp:sp + 6] = [x0, y0, hx1, hy1, dx2, dy2]
            sp += 6
        else:
            if (half_h & 1) and cell_h > 2:
                hx2 += sx2
                hy2 += sy2
            need = sp + 18
            if len(stack) < need:
                stack.extend([0] * (need - len(stack)))
            stack[sp:sp + 6] = [
                x0 + (dx1 - sx1) + (hx2 - sx2),
                y0 + (dy1 - sy1) + (hy2 - sy2),
                -hx2, -hy2, -(dx1 - hx1), -(dy1 - hy1),
            ]
            sp += 6
            stack[sp:sp + 6] = [x0 + hx2, y0 + hy2, dx1, dy1, dx2 - hx2, dy2 - hy2]
            sp += 6
            stack[sp:sp + 6] = [x0, y0, hx2, hy2, hx1, hy1]
            sp += 6

    return order


# 曲线只由 (宽, 高, key) 决定，同尺寸连续处理时直接复用
_CURVE_CACHE: dict[tuple[int, int, int], tuple[np.ndarray, np.ndarray]] = {}


def _curves(width: int, height: int, key: int = 1) -> tuple[np.ndarray, np.ndarray]:
    cache_key = (width, height, key)
    hit = _CURVE_CACHE.get(cache_key)
    if hit is not None:
        return hit
    curve = _hilbert_curve(width, height)
    total = width * height
    # 黄金分割共轭比 × 总像素数 → 位移量；这是「看起来完全乱掉」的关键。
    # 用 floor(x+0.5) 而不是 round()：JS 的 Math.round 是四舍五入，Python 的
    # round 是「五取偶」，碰上 .5 会差 1 位，导致和公开工具差一个像素就解不开。
    offset = int(math.floor(((math.sqrt(5) - 1) / 2) * total * key + 0.5)) % total
    shifted = np.roll(curve, -offset)      # shifted[i] = curve[(i + offset) % N]
    if len(_CURVE_CACHE) > 8:
        _CURVE_CACHE.clear()
    _CURVE_CACHE[cache_key] = (curve, shifted)
    return curve, shifted


def _permute(img: Image.Image, curve: np.ndarray, shifted: np.ndarray,
             encrypt: bool) -> Image.Image:
    """整像素搬运：dst[to] = src[from]。用 numpy 花式索引一次搬完。"""
    arr = np.asarray(img)
    squeeze = arr.ndim == 2
    if squeeze:
        arr = arr[:, :, None]
    total = curve.size
    flat = arr.reshape(total, -1)
    out = np.empty_like(flat)
    to, frm = (shifted, curve) if encrypt else (curve, shifted)
    out[to] = flat[frm]
    out = out.reshape(arr.shape)
    if squeeze:
        out = out[:, :, 0]
    return Image.fromarray(out, img.mode)


def _scramble(img: Image.Image, secret: str = DEFAULT_SECRET) -> Image.Image:
    """沿 Hilbert 曲线做固定偏移的循环置换——和主流混淆图工具同一套算法。"""
    base = _fit_long(img.convert("RGB"), SCRAMBLE_LONG)
    curve, shifted = _curves(base.width, base.height, _seed_of(secret))
    return _permute(base, curve, shifted, True)


def _unscramble(img: Image.Image, secret: str = DEFAULT_SECRET) -> Image.Image:
    """逆操作。**绝不缩放**——尺寸差一个像素，整条曲线坐标就全错，画面会散成噪点。"""
    src = img.convert("RGB")
    curve, shifted = _curves(src.width, src.height, _seed_of(secret))
    return _permute(src, curve, shifted, False)


# ============ 指令注册 ============
try:
    from bot import *  # noqa: F401,F403

    _NO_IMAGE = ("🎨 把要处理的图片一起发给我，或者回复一张图再发这条指令。\n"
                 "例如：先发图，再回复「像素 32」。")

    def _img_reply(path: str):
        return [{"type": "image", "data": {"file": "file:///" + path.replace("\\", "/")}}]

    async def _run_fx(ctx, func, label: str, *args, png: bool = False):
        """取图 → 后台线程处理 → 回图。出错只回一句文字，不抛异常。"""
        try:
            img = await _source_image(ctx)
        except Exception as e:  # noqa: BLE001
            return f"🎨 {label}失败：读不到图片（{type(e).__name__}: {e}）"
        if img is None:
            return _NO_IMAGE
        try:
            out = await asyncio.to_thread(func, img, *args)
        except Exception as e:  # noqa: BLE001
            return f"🎨 {label}失败：{type(e).__name__}: {e}"
        path = _save_png(out) if png else _save_img(out)
        return _img_reply(path)

    @zc_command("像素画", "像素艺术")
    async def fx_pixel(ctx):
        cols = ctx.match.group(1)
        n = int(cols) if cols else 64
        if n < 2 or n > 300:
            return "🎨 像素格数要在 2~300 之间。不填数字就是默认 64 格。"
        return await _run_fx(ctx, pixel_art, "像素画", n)

    @zz_command(r"^像素(?:\s*(\d{1,3}))?$")
    async def fx_pixel_zz(ctx):
        cols = ctx.match.group(1)
        n = int(cols) if cols else 64
        if n < 2 or n > 300:
            return "🎨 像素格数要在 2~300 之间。不填数字就是默认 64 格。"
        return await _run_fx(ctx, pixel_art, "像素画", n)

    @zc_command("拼豆图纸", "图纸")
    async def fx_bead_zc(ctx):
        return await _run_fx(ctx, bead_pattern, "拼豆图纸", 36)

    @zz_command(r"^拼豆(?:\s*(\d{1,3}))?$")
    async def fx_bead(ctx):
        num = ctx.match.group(1)
        n = int(num) if num else 36
        if n < 8 or n > 80:
            return "🎨 拼豆格数要在 8~80 之间（长边格数）。不填就是默认 36 格，数字越大越细。"
        return await _run_fx(ctx, bead_pattern, "拼豆图纸", n)

    @zc_command("字符画图", "字符画图片", "大字符画")
    async def fx_ascii_img(ctx):
        # 图片版默认彩色：字符按原图颜色着色，辨识度比黑白高很多
        return await _run_fx(ctx, ascii_image, "字符画图", ART_DEFAULT_COLS, "sym", True, png=True)

    @zz_command(r"^(?:字符画图|大字符画)\s*(\d{1,3}|黑白|单色)$")
    async def fx_ascii_img_zz(ctx):
        arg = ctx.match.group(1)
        color = arg not in ("黑白", "单色")
        n = ART_DEFAULT_COLS if arg in ("黑白", "单色") else int(arg)
        if n < ART_MIN_COLS or n > ART_MAX_COLS:
            return (f"🎨 字符画图的列数要在 {ART_MIN_COLS}~{ART_MAX_COLS} 之间，"
                    f"越大越细、图也越大。不填就是 {ART_DEFAULT_COLS}。")
        return await _run_fx(ctx, ascii_image, "字符画图", n, "sym", color, png=True)

    @zz_command(r"^字符画\s*(?:大|图)$")
    async def fx_ascii_alias(ctx):
        # 旧写法「字符画 大 / 字符画 图」也走图片版，不再有纯文字字符画
        return await _run_fx(ctx, ascii_image, "字符画图", ART_DEFAULT_COLS, "sym", True, png=True)

    @zc_command("素描", "线稿", "铅笔画")
    async def fx_sketch(ctx):
        return await _run_fx(ctx, sketch, "素描", 0.9)

    @zz_command(r"^素描(?:\s*(深|重|浓|轻|浅|淡))?$")
    async def fx_sketch_zz(ctx):
        word = ctx.match.group(1) or ""
        if word in ("深", "重", "浓"):
            strength = 1.0
        elif word in ("轻", "浅", "淡"):
            strength = 0.6
        else:
            strength = 0.9
        return await _run_fx(ctx, sketch, "素描", strength)

    @zc_command("老照片", "做旧", "复古")
    async def fx_old(ctx):
        return await _run_fx(ctx, old_photo, "老照片")

    async def _do_tiles(ctx, count: int):
        try:
            img = await _source_image(ctx)
        except Exception as e:  # noqa: BLE001
            return f"🎨 切图失败：读不到图片（{type(e).__name__}: {e}）"
        if img is None:
            return _NO_IMAGE
        try:
            tiles = await asyncio.to_thread(grid_tiles, img, count)
        except Exception as e:  # noqa: BLE001
            return f"🎨 切图失败：{type(e).__name__}: {e}"
        if len(tiles) == 1:
            return f"🎨 这张图太小了，切不出 {count} 宫格（每块至少要 8×8 像素）。"
        return [_img_reply(_save_img(t))[0] for t in tiles]

    @zc_command("切图", "九宫格", "九宫")
    async def fx_tiles_zc(ctx):
        return await _do_tiles(ctx, 9)

    @zz_command(r"^(?:切图|宫格)(?:\s*(\d{1,2}))?$")
    async def fx_tiles(ctx):
        raw = ctx.match.group(1)
        if not raw:
            return await _do_tiles(ctx, 9)
        count = int(raw)
        if count not in TILE_LAYOUTS:
            opts = "、".join(str(k) for k in sorted(TILE_LAYOUTS))
            return f"🎨 只支持 {opts} 宫格（这几个能排成整齐的小格）。"
        return await _do_tiles(ctx, count)

    _CN_TILE_NUM = {"二": 2, "两": 2, "三": 3, "四": 4, "六": 6, "八": 8, "九": 9, "十": 10}

    @zz_command(r"^(二|两|三|四|六|八|九|十)宫格$")
    async def fx_tiles_cn(ctx):
        return await _do_tiles(ctx, _CN_TILE_NUM[ctx.match.group(1)])

    async def _do_scramble(ctx, secret: str, undo: bool):
        label = "解混淆" if undo else "混淆"
        try:
            img = await _source_image(ctx)
        except Exception as e:  # noqa: BLE001
            return f"🎨 {label}失败：读不到图片（{type(e).__name__}: {e}）"
        if img is None:
            return _NO_IMAGE
        try:
            func = _unscramble if undo else _scramble
            out = await asyncio.to_thread(func, img, secret)
        except Exception as e:  # noqa: BLE001
            return f"🎨 {label}失败：{type(e).__name__}: {e}"
        # 一律走 PNG：JPEG 的块效应会让还原时的边缘错位
        return _img_reply(_save_png(out))

    @zz_command(r"^(?:混淆|打乱)(?:\s*密码\s*(\S+))?$")
    async def fx_scramble(ctx):
        secret = ctx.match.group(1) or DEFAULT_SECRET
        return await _do_scramble(ctx, secret, undo=False)

    @zz_command(r"^(?:解混淆|还原图片|解密图)(?:\s*密码\s*(\S+))?$")
    async def fx_unscramble(ctx):
        secret = ctx.match.group(1) or DEFAULT_SECRET
        return await _do_scramble(ctx, secret, undo=True)

except Exception:  # 单独 import 自测时跳过注册
    pass
