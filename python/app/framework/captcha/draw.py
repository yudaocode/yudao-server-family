"""验证码的图像合成与文字绘制（Pillow）。

底图原样取自 Java 基线 yudao-module-system/src/main/resources/images（MIT，原版权与许可在 assets/LICENSE-images.txt）；
字体为 Noto Sans SC Bold、Noto Sans Bold 的子集（SIL OFL 1.1，许可在 assets/fonts/），只含验证码用到的汉字、
水印「芋道源码」与可打印 ASCII。素材随包分发，最小镜像不依赖系统字体。
"""

from __future__ import annotations

import base64
import io
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from app.framework.captcha.codec import random_int

RGB = tuple[int, int, int]
_ASSETS = Path(str(resources.files("app.framework.captcha") / "assets"))


@dataclass(frozen=True)
class ImageSet:
    """启动时解码好的底图与滑块模板（RGBA）。"""

    originals: tuple[Image.Image, ...]
    blocks: tuple[Image.Image, ...]
    pic_clicks: tuple[Image.Image, ...]


def _load_dir(name: str) -> tuple[Image.Image, ...]:
    directory = _ASSETS / name
    images: list[Image.Image] = []
    for path in sorted(directory.glob("*.png")):
        with Image.open(path) as source:
            images.append(source.convert("RGBA"))
    if not images:
        raise RuntimeError(f"验证码图片目录 {name} 为空")
    return tuple(images)


def load_images() -> ImageSet:
    return ImageSet(_load_dir("jigsaw/original"), _load_dir("jigsaw/slidingBlock"), _load_dir("pic-click"))


def font_bytes(name: str) -> bytes:
    return (_ASSETS / "fonts" / name).read_bytes()


class FontCache:
    """按字号缓存 FreeType 字体。"""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._fonts: dict[int, ImageFont.FreeTypeFont] = {}

    def size(self, size: int) -> ImageFont.FreeTypeFont:
        font = self._fonts.get(size)
        if font is None:
            font = ImageFont.truetype(io.BytesIO(self._data), size)
            self._fonts[size] = font
        return font


def pick(images: tuple[Image.Image, ...]) -> Image.Image:
    return images[random_int(len(images))].copy()


def draw_text(
    target: Image.Image, font: ImageFont.FreeTypeFont, text: str, x: float, y: float, angle_degrees: float, rgb: RGB
) -> None:
    """按 Java2D 语义绘制：(x, y) 为基线起点，绕起点旋转 angle（屏幕坐标顺时针为正）。"""
    size = int(font.size)
    pad = size * 2 + 8
    mask = Image.new("L", (pad * 2, pad * 2), 0)
    ImageDraw.Draw(mask).text((pad, pad), text, font=font, fill=255, anchor="ls")
    if angle_degrees:
        # Pillow 的 rotate 逆时针为正
        mask = mask.rotate(-angle_degrees, resample=Image.Resampling.BICUBIC, center=(pad, pad))
    left, top = round(x) - pad, round(y) - pad
    color: tuple[int, ...] = (*rgb, 255) if target.mode == "RGBA" else rgb
    target.paste(color, (left, top), mask)


def water_mark_width(text: str, half_size: int) -> int:
    """AJ getEnOrChLength：多字节字符按「中文」计，(HAN_ZI_SIZE / 2) * 中文数 + 5 + 英文数 * 8。"""
    chinese = sum(1 for ch in text if len(ch.encode("utf-8")) > 1)
    english = len(text) - chinese
    return half_size * chinese + 5 + english * 8


def draw_water_mark(target: Image.Image, font: ImageFont.FreeTypeFont, text: str, half_size: int) -> None:
    """白色、HAN_ZI_SIZE / 2 字号，位于右下角。"""
    if not text:
        return
    x = target.width - water_mark_width(text, half_size)
    y = target.height - half_size + 7
    draw_text(target, font, text, x, y, 0, (255, 255, 255))


def png_base64(image: Image.Image) -> str:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def jpg_base64(image: Image.Image) -> str:
    """JPG 没有透明通道，先转成不透明的 RGB（ImageIO 默认质量约 0.75）。"""
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=75)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def cut_by_template(original: Image.Image, template: Image.Image, x: int) -> Image.Image:
    """AJ cutByTemplate：模板不透明处抠出滑块并在底图留下凹槽，半透明边缘与白色混合。返回滑块图（RGBA）。"""
    width, height = original.size
    source = original.load()
    tpl = template.load()
    jigsaw = Image.new("RGBA", template.size, (0, 0, 0, 0))
    out = jigsaw.load()
    assert source is not None and tpl is not None and out is not None
    snapshot = original.copy().load()
    assert snapshot is not None
    for i in range(template.width):
        for j in range(template.height):
            ox = x + i
            if ox < 0 or ox >= width or j >= height:
                continue
            alpha = _channel(tpl[i, j], 3)
            r, g, b = (_channel(snapshot[ox, j], index) for index in range(3))
            if alpha > 200:
                out[i, j] = (r, g, b, alpha)
                source[ox, j] = _groove_color(snapshot, width, height, ox, j)
            elif alpha > 0:
                ratio = alpha / 255
                source[ox, j] = (*(int(c * (1 - ratio) + 255 * ratio) for c in (r, g, b)), 255)
                out[i, j] = (255, 255, 255, alpha)
    return jigsaw


def _channel(pixel: object, index: int) -> int:
    assert isinstance(pixel, tuple)
    return int(pixel[index])


def _groove_color(pixels: object, width: int, height: int, x: int, y: int) -> tuple[int, int, int, int]:
    """凹槽色：3×3 邻域按列读取，跳过每列中间一行，6 个像素求和后除以 8。"""
    r = g = b = 0
    for tx in range(x - 1, x + 2):
        for row, ty in enumerate(range(y - 1, y + 2)):
            if row == 1:
                continue
            px = -tx if tx < 0 else (x if tx >= width else tx)
            py = -ty if ty < 0 else (y if ty >= height else ty)
            pixel = pixels[px, py]  # type: ignore[index]
            r += pixel[0]
            g += pixel[1]
            b += pixel[2]
    return r // 8, g // 8, b // 8, 255


def set_rgb(target: Image.Image, x: int, y: int, rgb: RGB) -> None:
    if 0 <= x < target.width and 0 <= y < target.height:
        target.putpixel((x, y), (*rgb, 255) if target.mode == "RGBA" else rgb)


def draw_line(target: Image.Image, x0: int, y0: int, x1: int, y1: int, rgb: RGB) -> None:
    """Java2D drawLine（1px）。"""
    ImageDraw.Draw(target).line([(x0, y0), (x1, y1)], fill=rgb, width=1)
