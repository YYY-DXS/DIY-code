"""生成 aep2ecproj 的应用图标（PNG + 多尺寸 ICO）。

用法：
    python tools/make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
BASE = 1024
OUT_SIZE = 512
RADIUS = int(112 * OUT_SIZE / 512)
ICO_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def gradient(size: int) -> Image.Image:
    """左上紫 → 右下蓝的斜向渐变。"""
    image = Image.new("RGB", (size, size))
    top = (108, 92, 231)
    bottom = (45, 156, 219)
    pixels = image.load()
    for y in range(size):
        for x in range(size):
            t = (x + y) / (2 * size - 2)
            pixels[x, y] = (
                int(top[0] + (bottom[0] - top[0]) * t),
                int(top[1] + (bottom[1] - top[1]) * t),
                int(top[2] + (bottom[2] - top[2]) * t),
            )
    return image


def rounded_mask(size: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(mask)
    draw.rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    return mask


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in (
        r"C:\Windows\Fonts\seguibl.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
    ):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def build() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)

    canvas = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    shape = gradient(BASE).convert("RGBA")
    shape.putalpha(rounded_mask(BASE, RADIUS * 2))
    canvas.alpha_composite(shape)

    draw = ImageDraw.Draw(canvas)

    # 左侧白色 A：AEP 的转写起点
    font = load_font(int(BASE * 0.60))
    draw.text((int(BASE * 0.28), int(BASE * 0.50)), "A", font=font, fill=(255, 255, 255, 255), anchor="mm")

    # 右侧橙色箭头：转写成 EffectCraft 工程
    shaft_y = int(BASE * 0.50)
    x0, x1 = int(BASE * 0.56), int(BASE * 0.84)
    head = int(BASE * 0.075)
    width = int(BASE * 0.055)
    color = (255, 159, 67, 255)
    draw.line([(x0, shaft_y), (x1 - head // 2, shaft_y)], fill=color, width=width)
    draw.line([(x1 - head * 1.2, shaft_y - head), (x1, shaft_y)], fill=color, width=width, joint="curve")
    draw.line([(x1 - head * 1.2, shaft_y + head), (x1, shaft_y)], fill=color, width=width, joint="curve")

    preview = canvas.resize((OUT_SIZE, OUT_SIZE), Image.LANCZOS)
    preview.save(ASSETS / "app.png")
    preview.save(ASSETS / "app.ico", sizes=ICO_SIZES)
    print(f"已生成：{ASSETS / 'app.ico'}")
    print(f"已生成：{ASSETS / 'app.png'}")


if __name__ == "__main__":
    build()
