"""图片系统：作图（奖状）/ 二维码 / 图片工具箱。

图片工具箱的图源：同一条消息里带的图，或「回复」一张图再发指令。
所有处理都是本地 Pillow，不消耗额度。
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import random
import tempfile
import time
import urllib.request
import uuid

from PIL import Image, ImageFilter, ImageFont, ImageOps

import bot  # bot.DATA_DIR 用；gallery.py 同样写法

try:
    from bot import *  # noqa: F401,F403
except Exception:  # 单独 import 自测时
    pass

MAX_SIDE = 1400  # 处理前先缩到这个尺寸内，避免大图拖慢


def _tmp(prefix: str, ext: str) -> str:
    return os.path.join(tempfile.gettempdir(),
                        f"000123_{prefix}_{int(time.time() * 1000)}_{random.randint(100, 999)}.{ext}")


def make_qr(text: str) -> str:
    """生成清晰可扫的二维码（容错 M、白边 4 模块、PNG 无损）

    关键：按模块数放大，每个模块至少 8px，且绝不缩小。
    之前固定缩到 420px 会把密集二维码糊成一片，手机怎么扫都扫不出来。
    """
    import qrcode
    from qrcode.constants import ERROR_CORRECT_M
    text = str(text or "").strip()
    if not text:
        raise ValueError("内容为空")
    qr = qrcode.QRCode(error_correction=ERROR_CORRECT_M, border=4)
    qr.add_data(text)
    qr.make(fit=True)
    modules = qr.modules_count + qr.border * 2
    qr.box_size = max(8, 720 // modules)   # 模块数多就自动放大整图
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    path = _tmp("qr", "png")
    img.save(path)
    return path


# ============ 图片工具箱 ============
def _font(size: int, bold: bool = True):
    for path in ((r"C:\Windows\Fonts\msyhbd.ttc" if bold else r"C:\Windows\Fonts\msyh.ttc"),
                 r"C:\Windows\Fonts\simhei.ttf", r"C:\Windows\Fonts\msyh.ttc",
                 "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
                 "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
                 "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
                 ):
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _fit(img: Image.Image, max_side: int = MAX_SIDE) -> Image.Image:
    if max(img.size) > max_side:
        ratio = max_side / max(img.size)
        img = img.resize((max(1, int(img.width * ratio)), max(1, int(img.height * ratio))),
                         Image.LANCZOS)
    return img


def _open_image(raw: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(raw))
    img = ImageOps.exif_transpose(img)
    return _fit(img.convert("RGB"))


def _read_image_bytes(data: dict) -> bytes:
    """从桥接的 image 段里拿图片：本地路径优先，其次 url"""
    for key in ("file", "path"):
        p = data.get(key)
        if isinstance(p, str) and p and os.path.exists(p):
            with open(p, "rb") as f:
                return f.read()
    url = data.get("url")
    if not url:
        raise ValueError("消息里没有可用的图片地址")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.read()


def _find_image_seg(segs) -> dict | None:
    for seg in segs or []:
        if isinstance(seg, dict) and seg.get("type") == "image":
            return seg
    return None


def _find_reply_id(segs) -> str:
    for seg in segs or []:
        if isinstance(seg, dict) and seg.get("type") == "reply":
            d = seg.get("data") or {}
            return str(d.get("id") or d.get("message_id") or "")
    return ""


async def _source_image_full(ctx):
    """取图，返回 (PIL 图片, 图片段)；图源：本消息自带 > 回复的那条消息"""
    seg = _find_image_seg(ctx.message)
    if seg is None:
        rid = _find_reply_id(ctx.message)
        if rid:
            try:
                ok, res = await call_api(ctx.ws, "get_msg", {"message_id": int(rid)})
                if ok:
                    seg = _find_image_seg((res.get("data") or {}).get("message") or [])
            except Exception:  # noqa: BLE001
                seg = None
    if seg is None:
        return None, None
    raw = await asyncio.to_thread(_read_image_bytes, seg.get("data") or {})
    return await asyncio.to_thread(_open_image, raw), seg


async def _source_image(ctx) -> Image.Image | None:
    """取要处理的图：本消息自带的图 > 回复的那条消息里的图"""
    img, _seg = await _source_image_full(ctx)
    return img


def _multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    """极简 multipart/form-data 构造（不引第三方库）"""
    boundary = "----000123" + uuid.uuid4().hex
    body = b""
    for k, v in fields.items():
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n"
                 f"{v}\r\n").encode()
    for k, (filename, content, ctype) in files.items():
        body += (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"; "
                 f"filename=\"{filename}\"\r\nContent-Type: {ctype}\r\n\r\n").encode()
        body += content + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    return body, boundary


# freeimage.host 的公开测试 key（Chevereto，免费、无需注册；国内可直连）
_FREEIMAGE_KEY = "6d207e02198a847aa98d0a2a901485a5"


def _upload_image(data: bytes, filename: str = "image.jpg", ctype: str = "image/jpeg") -> str:
    """把图片上传到免费图床，返回直链；失败抛异常"""
    body, boundary = _multipart({}, {"source": (filename, data, ctype)})
    req = urllib.request.Request(
        f"https://freeimage.host/api/1/upload?key={_FREEIMAGE_KEY}",
        data=body,
        headers={"User-Agent": "Mozilla/5.0",
                 "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=40) as resp:
        payload = json.loads(resp.read() or b"{}")
    url = ((payload.get("image") or {}).get("url") or "").strip()
    if not url.startswith("http"):
        raise ValueError("图床没有返回直链")
    return url


def _save_img(img: Image.Image, quality: int = 92) -> str:
    path = _tmp("img", "jpg")
    img.convert("RGB").save(path, quality=quality)
    return path


def _gray(img: Image.Image) -> Image.Image:
    return img.convert("L").convert("RGB")


def _invert(img: Image.Image) -> Image.Image:
    return ImageOps.invert(img.convert("RGB"))


def _blur(img: Image.Image) -> Image.Image:
    radius = max(3, min(img.size) // 60)
    return img.filter(ImageFilter.GaussianBlur(radius))


def _mosaic(img: Image.Image) -> Image.Image:
    block = max(6, min(img.size) // 80)
    small = img.resize((max(1, img.width // block), max(1, img.height // block)), Image.BILINEAR)
    return small.resize(img.size, Image.NEAREST)


# ============ 随机图片 ============
# 多个图源随机挑一个先用，失败就换下一个；全挂了再用本地兜底图
_RANDOM_IMG_APIS = [
    ("alcy", "https://t.alcy.cc/ycy"),
    ("loliapi", "https://www.loliapi.com/acg/"),
    ("xjh", "https://img.xjh.me/random_img.php?type=bg&ctype=nature&return=302"),
    ("picsum", "https://picsum.photos/900/600"),
]
# 本地兜底图目录（data/ 下），按顺序找
_LOCAL_IMG_DIRS = ("random_pic", "c_images", "biao")
_LOCAL_IMG_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif")


def _asset_root() -> str:
    d = globals().get("DATA_DIR")
    if d:
        return d
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")


def _fetch_bytes(url: str, timeout: int = 10) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(8 * 1024 * 1024)


def _decode_image(data: bytes, min_side: int = 200) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img).convert("RGB")
    if min(img.size) < min_side:
        raise ValueError("图片太小")
    return _fit(img)


def _api_random_image():
    apis = list(_RANDOM_IMG_APIS)
    random.shuffle(apis)
    for name, url in apis:
        try:
            return _decode_image(_fetch_bytes(url)), name
        except Exception:  # noqa: BLE001
            continue
    return None, ""


def _local_random_image():
    root = _asset_root()
    for sub in _LOCAL_IMG_DIRS:
        files = []
        for dirpath, _dirs, names in os.walk(os.path.join(root, sub)):
            for n in names:
                if n.lower().endswith(_LOCAL_IMG_EXTS):
                    files.append(os.path.join(dirpath, n))
        random.shuffle(files)
        for path in files[:6]:
            try:
                with open(path, "rb") as f:
                    return _decode_image(f.read(), min_side=64), f"local:{sub}"
            except Exception:  # noqa: BLE001
                continue
    return None, ""


# ============ 指令 ============
try:
    from bot import *  # noqa: F401,F403
    from qq_emoji import e as qq_e, title as qq_t, footer as qq_f

    _NO_IMAGE = ("🖼 把要处理的图片一起发给我，或者回复一张图再发这条指令。\n"
                 "例如：先发图，再回复「黑白」。")

    async def _run_image_cmd(ctx, func, label: str):
        """取图 → 在线程里处理 → 返回图片；出错给文字提示"""
        try:
            img = await _source_image(ctx)
        except Exception as e:  # noqa: BLE001
            return f"🖼 {label}失败：读不到图片（{type(e).__name__}: {e}）"
        if img is None:
            return _NO_IMAGE
        try:
            out = await asyncio.to_thread(func, img)
        except Exception as e:  # noqa: BLE001
            return f"🖼 {label}失败：{type(e).__name__}: {e}"
        return [{"type": "image", "data": {
            "file": "file:///" + _save_img(out).replace("\\", "/")}}]

    @zc_command("图片系统", "图片功能", "图库系统")
    async def image_panel(ctx):
        user_key = str(ctx.user_id)
        lines = [
            qq_t("图片系统"),
            "♪ " + qq_e("姜饼人") + "作图",
            "· 作图 奖状<1-4> <称呼> <内容>：生成一个奖状",
            "♪ " + qq_e("变色钻石") + "图片工具箱（需发送图片）",
            "· 黑白：转成黑白图",
            "· 反色：底片效果",
            "· 模糊：高斯模糊",
            "· 马赛克：像素化打码",
            "· 像素 [格数]：像素画，不填就是 64 格",
            "· 拼豆 [格数]：拼豆图纸（网格 + 色号表），默认 36 格",
            "· 字符画图 [列数|黑白]：彩色字符渲染成图片（默认），加「黑白」切回黑白",
            "· 素描 [深|浅] / 老照片：铅笔线稿 / 做旧",
            "· 切图 [N]：切 2/3/4/6/8/9/10 宫格，默认 9 张",
            "· 混淆 / 解混淆 [密码]：像素整体位移打乱与还原（Hilbert 曲线）",
            "♪ " + qq_e("可爱猫爪") + "随机图片",
            "· 图片 / 随机图片 ：随机来一张",
            "♪ " + qq_e("手拿玫瑰") + "图链",
            "· 图链 / 转链接：回复一张图，返回公开可访问的图片链接",
            "· 添加图片：将图片添加到本地图库（主人/小主人）",
            "♪ " + qq_e("四叶草") + "二维码",
            "· 二维码 <文本>：生成可扫的二维码",
            qq_f(),
        ]
        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": "\n".join(lines)}}]

    @zz_command(r"^二维码\s*(.+)$")
    async def qr_make(ctx):
        text = ctx.match.group(1).strip()
        if not text:
            return "🎨 用法：二维码 https://example.com"
        if len(text) > 200:
            return ("🎨 内容太长了（最多 200 字）：二维码越密越难扫，\n"
                    "长文字建议换成网址，或者拆短一点再生成。")
        try:
            path = make_qr(text)
        except Exception as e:  # noqa: BLE001
            return f"🎨 二维码生成失败：{type(e).__name__}: {e}"
        head = f"🎨 二维码已生成（{len(text)} 字）"
        if len(text) <= 80:
            head += f"\n内容：{text}"
        return [{"type": "text", "data": {"text": head}},
                {"type": "image", "data": {"file": "file:///" + path.replace("\\", "/")}}]

    _LIB_DIR = os.path.join(bot.DATA_DIR, "c_images")

    def _library_count() -> int:
        """图库里现有的图片数量（只数常见图片格式）"""
        try:
            names = os.listdir(_LIB_DIR)
        except OSError:
            return 0
        return len([n for n in names
                    if os.path.splitext(n)[1].lower() in (".jpg", ".jpeg", ".png", ".webp")])

    @zz_command(r"^(?:(?:添加|增加|收录)(?:图片|图|图库)?|入库)$")
    async def img_add_library(ctx):
        group_key = str(ctx.group_id)
        user_key = str(ctx.user_id)
        cfg = group_config.get(group_key)
        if cfg is None:
            return "当前群还没有初始化，先 @我 发【初始化】"
        if not is_super(cfg, user_key):
            return [{"type": "at", "data": {"qq": user_key}},
                    {"type": "text", "data": {"text": "\n仅主人/小主人可以添加图片"}}]

        try:
            img, _seg = await _source_image_full(ctx)
        except Exception as e:  # noqa: BLE001
            return f"🖼 添加失败：读不到图片（{type(e).__name__}: {e}）"
        if img is None:
            return ("🖼 把要添加的图片和【添加图片】一起发，\n"
                    "或者回复一张图片再发【添加图片】。")
        w, h = img.size
        if min(w, h) < 300:
            return f"🖼 这张图太小了（{w}×{h}），换张 300 像素以上的吧。"

        os.makedirs(_LIB_DIR, exist_ok=True)
        name = "add_%s_%s.jpg" % (time.strftime("%Y%m%d"), uuid.uuid4().hex[:8])
        path = os.path.join(_LIB_DIR, name)
        try:
            await asyncio.to_thread(img.save, path, "JPEG", quality=92)
        except Exception as e:  # noqa: BLE001
            return f"🖼 保存失败：{type(e).__name__}: {e}"

        return [{"type": "at", "data": {"qq": user_key}},
                {"type": "text", "data": {"text": (
                    "\n✅ 已加入本地图库（%d×%d，现有 %d 张）\n"
                    "之后的签到、运势和报时海报会用到它" % (w, h, _library_count()))}}]

    @zc_command("随机图片", "来张图", "来图", "图片", "随机图")
    async def random_pic(ctx):
        img = None
        try:
            # 70% 走网络图源，30% 直接用本地兜底
            if random.random() >= 0.30:
                img, _src = await asyncio.to_thread(_api_random_image)
            if img is None:
                img, _src = await asyncio.to_thread(_local_random_image)
        except Exception as e:  # noqa: BLE001
            return f"🖼 取图失败：{type(e).__name__}: {e}"
        if img is None:
            return "🖼 现在没拉到图，也没找到兜底图，稍后再试"
        return [{"type": "image", "data": {
            "file": "file:///" + _save_img(img).replace("\\", "/")}}]

    @zc_command("图链", "转链接", "图片链接", "图床")
    async def img_to_link(ctx):
        try:
            img, seg = await _source_image_full(ctx)
        except Exception as e:  # noqa: BLE001
            return f"🖼 转链接失败：读不到图片（{type(e).__name__}: {e}）"
        if img is None:
            return _NO_IMAGE
        url = ""
        err = ""
        try:
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=90)
            url = await asyncio.to_thread(_upload_image, buf.getvalue(), "image.jpg", "image/jpeg")
        except Exception as e:  # noqa: BLE001
            err = f"{type(e).__name__}: {e}"
            # 兜底：QQ 图片消息自带的直链（临时链接）
            try:
                url = str(((seg or {}).get("data") or {}).get("url") or "")
            except Exception:  # noqa: BLE001
                url = ""
            if url.startswith("http"):
                return (f"🖼 图床没传上去，先用 QQ 自带的临时直链：\n{url}\n"
                        f"（这种链接会过期，别当永久链接用）")
        if not url:
            return f"🖼 转链接失败：{err or '图床没有返回链接'}"
        return (f"🖼 图片链接：\n{url}\n"
                f"（第三方免费图床，公开可访问，别传隐私图）")

    @zc_command("黑白", "灰度")
    async def img_gray(ctx):
        return await _run_image_cmd(ctx, _gray, "黑白")

    @zc_command("反色", "底片")
    async def img_invert(ctx):
        return await _run_image_cmd(ctx, _invert, "反色")

    @zc_command("模糊")
    async def img_blur(ctx):
        return await _run_image_cmd(ctx, _blur, "模糊")

    @zc_command("马赛克", "打码")
    async def img_mosaic(ctx):
        return await _run_image_cmd(ctx, _mosaic, "马赛克")

except Exception:  # 单独 import 时跳过注册
    pass
