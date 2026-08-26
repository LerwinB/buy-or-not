#!/usr/bin/env python3
"""生成 PWA 占位图标，可后续替换为真实设计图。"""

from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

BASE_DIR = Path(__file__).resolve().parent.parent
ICONS_DIR = BASE_DIR / "app" / "static" / "icons"
ICONS_DIR.mkdir(parents=True, exist_ok=True)

BACKGROUND = "#f97316"
FOREGROUND = "#ffffff"


def find_font(size: int):
    """尝试寻找一个能渲染 emoji 或中文的系统字体。"""
    candidates = [
        "/System/Library/Fonts/Apple Color Emoji.ttc",
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for path in candidates:
        try:
            return ImageFont.truetype(str(path), size)
        except Exception:
            continue
    return ImageFont.load_default()


def draw_icon(size: int, text: str, output: Path):
    img = Image.new("RGB", (size, size), BACKGROUND)
    draw = ImageDraw.Draw(img)

    # 画一个白色圆角背景（用圆模拟）
    margin = size // 8
    draw.ellipse(
        [margin, margin, size - margin, size - margin],
        outline=FOREGROUND,
        width=size // 16,
    )

    font = find_font(size // 3)
    bbox = draw.textbbox((0, 0), text, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]
    x = (size - text_w) // 2
    y = (size - text_h) // 2 - bbox[1] // 2
    draw.text((x, y), text, font=font, fill=FOREGROUND)

    img.save(output, "PNG")
    print(f"已生成: {output}")


def main():
    draw_icon(192, "🛒", ICONS_DIR / "icon-192.png")
    draw_icon(512, "🛒", ICONS_DIR / "icon-512.png")


if __name__ == "__main__":
    main()
