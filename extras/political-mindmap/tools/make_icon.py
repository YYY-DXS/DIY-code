"""生成政治思维导图（political-mindmap）的包图标。

用法：
    python make_icon.py
"""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
BASE = 1024
OUT_SIZE = 512
PAPER = (253, 251, 247, 255)
INK = (43, 36, 32, 255)
GOLD = (201, 162, 39, 255)
LINE = (227, 217, 203, 255)


def build() -> None:
    canvas = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((10, 10, BASE - 10, BASE - 10), radius=210, fill=PAPER)
    draw.rounded_rectangle((10, 10, BASE - 10, BASE - 10), radius=210, outline=LINE, width=8)

    root = (int(BASE * 0.28), int(BASE * 0.50))
    branches = [
        ((int(BASE * 0.52), int(BASE * 0.24)), (int(BASE * 0.74), int(BASE * 0.24))),
        ((int(BASE * 0.52), int(BASE * 0.50)), (int(BASE * 0.80), int(BASE * 0.50))),
        ((int(BASE * 0.52), int(BASE * 0.76)), (int(BASE * 0.70), int(BASE * 0.76))),
    ]
    for mid, end in branches:
        draw.line([root, mid, end], fill=(122, 111, 100, 255), width=26, joint="curve")
        draw.ellipse((end[0] - 40, end[1] - 40, end[0] + 40, end[1] + 40), fill=INK)

    draw.ellipse((root[0] - 96, root[1] - 96, root[0] + 96, root[1] + 96), fill=GOLD)
    draw.ellipse((root[0] - 34, root[1] - 34, root[0] + 34, root[1] + 34), fill=PAPER)

    preview = canvas.resize((OUT_SIZE, OUT_SIZE), Image.LANCZOS)
    preview.save(ROOT / "icon.png")
    print(f"已生成：{ROOT / 'icon.png'}")


if __name__ == "__main__":
    build()
