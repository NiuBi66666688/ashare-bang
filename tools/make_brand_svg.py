#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成 A股帮 的 SVG 品牌资产：方形 mark、横向字标、favicon。

设计约束（有意为之，不是省事）：
  * **mark 只有三根递增的柱**。第一版加了上扬折线，在 32px 下折线和柱顶糊成一团、
    箭头看不见 —— 信息量超了。缩到只有一个元素后，小尺寸才立得住。
  * **不用渐变、不用阴影、不用圆角大底**。上游 DSH 的界面本身是中性黑白，
    品牌位放一块彩色渐变只会显得是贴上去的。
  * **透明底**。sidebar 有明暗两套主题，带底色的方块在深色主题下会糊。
  * **红只出现在柱子上**。A 股里红=涨，这个红是语义色不是装饰色，
    所以不做成按钮色、不做成边框色，只在品牌图形里出现。
  * **主题切换走 CSS 媒体查询而不是 currentColor**。这些 SVG 是被 <img> 引用的，
    独立文档里没有父级颜色可继承，currentColor 会退化成黑色。上游的
    welcome-brand.svg 也是同一个做法。

产出：
  assets/brand-mark.svg       方形 mark 32x32（sidebar / 通用）
  assets/brand-wordmark.svg   横向字标 472x40（欢迎页 welcome-brand.svg 用这个尺寸）
  assets/favicon.svg          50x50（Web UI 标签页，浅色）
  assets/favicon-dark.svg     50x50（Web UI 标签页，深色）
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"

RED = "#E5484D"
RED_DARK = "#F2555A"

# 三根递增柱：x, y, h，底边统一 26，宽 5
BARS = [(4.0, 18.0, 8.0), (12.5, 13.0, 13.0), (21.0, 7.5, 18.5)]
BAR_W = 5.0
R = 1.2  # 柱顶圆点半径


def bars(scale: float = 1.0, ox: float = 0.0, oy: float = 0.0, color: str = RED, dots: bool = True) -> str:
    out = []
    for x, y, h in BARS:
        out.append(
            f'<rect x="{ox + x * scale:.2f}" y="{oy + y * scale:.2f}" '
            f'width="{BAR_W * scale:.2f}" height="{h * scale:.2f}" rx="{1.0 * scale:.2f}" fill="{color}"/>'
        )
        if dots:
            out.append(
                f'<circle cx="{ox + (x + BAR_W / 2) * scale:.2f}" cy="{oy + (y - 2.6) * scale:.2f}" '
                f'r="{R * scale:.2f}" fill="{color}"/>'
            )
    return "".join(out)


def brand_mark() -> str:
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32" viewBox="0 0 32 32" fill="none" '
        'role="img" aria-label="A股帮">'
        f"{bars()}"
        "</svg>\n"
    )


def brand_wordmark() -> str:
    """472x40，和上游 welcome-brand.svg 同尺寸，直接替换不用改布局。"""
    s = 1.0
    mark = bars(scale=s, ox=5.0, oy=6.5, dots=False)
    return (
        '<svg width="472" height="40" viewBox="0 0 472 40" fill="none" xmlns="http://www.w3.org/2000/svg" '
        'role="img" aria-label="A股帮">'
        "<style>"
        ".t{fill:#0f1115}"
        "@media (prefers-color-scheme: dark){.t{fill:#f9fafb}}"
        "</style>"
        f"{mark}"
        '<text class="t" x="42" y="28.5" '
        'font-family="Microsoft YaHei, PingFang SC, Noto Sans SC, Source Han Sans SC, sans-serif" '
        'font-size="25" font-weight="600" letter-spacing="1.5">A股帮</text>'
        "</svg>\n"
    )


def favicon(dark: bool) -> str:
    """50x50，和上游 favicon.svg 同 viewBox，直接替换。"""
    s = 1.56  # 32 -> 50
    color = RED_DARK if dark else RED
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="50" height="50" viewBox="0 0 50 50" fill="none" '
        'role="img" aria-label="A股帮">'
        f"{bars(scale=s, ox=0.0, oy=0.0, color=color)}"
        "</svg>\n"
    )


def main() -> int:
    ASSETS.mkdir(exist_ok=True)
    files = {
        "brand-mark.svg": brand_mark(),
        "brand-wordmark.svg": brand_wordmark(),
        "favicon.svg": favicon(dark=False),
        "favicon-dark.svg": favicon(dark=True),
    }
    for name, text in files.items():
        p = ASSETS / name
        p.write_text(text, encoding="utf-8")
        print(f"{p.name:24} {len(text):>6} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
