"""生成 A股帮 应用图标（1024x1024 PNG）。

设计：深色圆角底 + 红色 K 线柱（A股红涨）+ 白色上扬趋势线。
用代码画而不是找图，好处是可重复、可调参、无版权风险。
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 1024
OUT = Path(__file__).resolve().parents[1] / "assets" / "icon-ashare.png"


def lerp(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


def main() -> None:
    OUT.parent.mkdir(parents=True, exist_ok=True)

    # 1) 圆角底 + 纵向渐变
    base = Image.new("RGB", (SIZE, SIZE), (0, 0, 0))
    px = base.load()
    top = (26, 26, 32)
    bottom = (48, 22, 26)
    for y in range(SIZE):
        c = lerp(top, bottom, y / (SIZE - 1))
        for x in range(SIZE):
            px[x, y] = c

    mask = Image.new("L", (SIZE, SIZE), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, SIZE - 1, SIZE - 1], radius=int(SIZE * 0.22), fill=255
    )
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    img.paste(base, (0, 0), mask)
    d = ImageDraw.Draw(img)

    # 2) 三根 K 线柱（红涨），高度递增，模拟上升趋势
    red = (230, 57, 70, 255)
    red_dim = (176, 42, 54, 255)
    bar_w = int(SIZE * 0.085)
    gap = int(SIZE * 0.052)
    baseline = int(SIZE * 0.80)
    # (左端 x 比例, 柱高比例, 颜色)
    bars = [
        (0.255, 0.20, red_dim),
        (0.395, 0.30, red),
        (0.535, 0.42, red),
    ]
    for lx, h, color in bars:
        x0 = int(SIZE * lx)
        y0 = baseline - int(SIZE * h)
        d.rounded_rectangle(
            [x0, y0, x0 + bar_w, baseline], radius=int(bar_w * 0.18), fill=color
        )
        # 上下影线
        cx = x0 + bar_w // 2
        d.line([(cx, y0 - int(SIZE * 0.045)), (cx, y0)], fill=color, width=int(SIZE * 0.012))
        d.line([(cx, baseline), (cx, baseline + int(SIZE * 0.035))], fill=color, width=int(SIZE * 0.012))

    # 3) 白色上扬趋势线 + 箭头（穿过三根柱子的顶部）
    pts = [
        (int(SIZE * 0.295), int(SIZE * 0.615)),
        (int(SIZE * 0.435), int(SIZE * 0.515)),
        (int(SIZE * 0.575), int(SIZE * 0.375)),
        (int(SIZE * 0.715), int(SIZE * 0.275)),
    ]
    d.line(pts, fill=(245, 245, 248, 255), width=int(SIZE * 0.032), joint="curve")
    # 箭头（末端指向右上）
    ax, ay = pts[-1]
    d.polygon(
        [
            (ax + int(SIZE * 0.055), ay - int(SIZE * 0.055)),
            (ax - int(SIZE * 0.020), ay - int(SIZE * 0.012)),
            (ax + int(SIZE * 0.012), ay + int(SIZE * 0.028)),
        ],
        fill=(245, 245, 248, 255),
    )

    img.save(OUT, "PNG")
    print(f"已生成 {OUT} ({OUT.stat().st_size} 字节, {SIZE}x{SIZE})")


if __name__ == "__main__":
    main()
