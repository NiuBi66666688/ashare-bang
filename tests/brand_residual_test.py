#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""残留扫描：确认界面文案里不再出现 DeepSeek 品牌词。

和 extract_brand 的区别：那个是「看看有什么」，这个是「断言没什么」，
所以必须定义清楚什么算漏网：

  ✗ 失败：UI 文案里出现 DeepSeek（含中文的、或带空格的自然语言字符串）
  ✓ 放过：包名 @deepseek-ai/**、provider id deepseek-account、模型名 DeepSeek-V4.1-Flash
          —— 这些是**标识符**，改了会断（前者 require 解析不到，后者匹配不上真实模型）。
          用户自己配 API key 时也必须看到真实的 provider 名，否则不知道怎么填。

扫的是 UI 真正会加载的那些文件，不是整个 asar（依赖库里几万处提及是文档和代码，
不影响界面）。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "tools"))
from asar_peek import read_header, walk  # noqa: E402
from build_app import read_asar  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")

# 界面会加载的文件：固定清单 + 动态发现
# 固定清单是「必须有」的（缺了就说明 asar 结构变了，要人工看一眼）；
# 动态部分把所有 client-ui 包、桌面壳、web-frontend 一并纳入，
# 免得上游新增一个带品牌的文案时，扫描范围没跟上。
UI_FILES = [
    "dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/index.html",
    "dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/manifest.webmanifest",
    "dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/favicon.svg",
    "dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/favicon-dark.svg",
    "renderer/assets/welcome-brand.svg",
    "renderer/welcome.html",
    "lib/preload-welcome.cjs",
    "lib/preload-app.cjs",
    "dsh/node_modules/@deepseek-ai/dsh-client-ui-brand-official/lib/client.js",
    "dsh/node_modules/@deepseek-ai/dsh-client-ui-brand-official/locale/zh.json",
    "dsh/node_modules/@deepseek-ai/dsh-client-ui-brand-official/locale/en.json",
]

# 动态纳入的路径形态（正则）
UI_PATTERNS = [
    r"^lib/(main\.js|preload-[\w-]+\.cjs)$",
    r"^renderer/.*\.(html|js|css|svg)$",
    r"^dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/.*\.(html|js|css|svg|webmanifest)$",
    r"^dsh/node_modules/@deepseek-ai/dsh-client-ui-[\w-]+/lib/.*\.js$",
    r"^dsh/node_modules/@deepseek-ai/dsh-client-ui-[\w-]+/locale/.*\.json$",
    # 这些包的错误文案会直接冒到聊天界面 / 通知里
    r"^dsh/node_modules/@deepseek-ai/dsh-llm-[\w-]+/lib/.*\.js$",
]
_UI_RE = [re.compile(p) for p in UI_PATTERNS]


def is_ui_path(path: str) -> bool:
    return any(r.match(path) for r in _UI_RE)


# 允许保留的形态。
# 分三类，每一类都有明确理由，不是「扫不过就加白」：
#   1. 标识符 —— 改了会断（require 解析不到 / 匹配不上真实模型）
#   2. 服务商语境 —— DeepSeek 是真的要登录、要配 key 的那家，藏掉用户没法用
#   3. 传输层报错 —— 消息里带 DeepSeek 是如实告知哪一环失败
# 产品名 `DeepSeek Harness` 与孤立的 `Harness` **不在白名单里**，出现即失败。
ALLOW = [
    # 1. 标识符
    r"@deepseek-ai/[\w\-./@]+",
    r"_deepseek_ai_[\w.]+",
    r"deepseek-account",
    r"deepseek-model-label-\d+",
    r"llm-deepseek:?",
    r"DeepSeek-V[\d.]+-?\w*",
    r"--dsw-[a-z-]+",
    r"dsh-[\w-]+",
    # 2. 服务商语境（账号 / 登录 / 官方 / 模型 / 网页搜索 / provider 标签）
    r"DeepSeek\s*(账号|登录|官方|模型|服务|网页搜索)",
    r"DeepSeek\s+(Account|account|provider|model|credential|onboarding)",
    r"DeepSeek\s+to\s+(?:use|sign|continue|get)",
    # 3. 传输层报错
    r"DeepSeek\s+(Messages|Files|file|image)",
]

STR_RE = re.compile(r'(["\'])((?:\\.|(?!\1)[^\\])*)\1')


def is_ui_text(lit: str) -> bool:
    """自然语言判定：含中文，或含空格且不是纯标识符。"""
    if re.search(r"[\u4e00-\u9fff]", lit):
        return True
    if " " in lit and not re.match(r"^[a-z0-9./_\-]+$", lit):
        return True
    return False


def strip_allowed(lit: str) -> str:
    for pat in ALLOW:
        lit = re.sub(pat, "", lit)
    return lit


def main() -> int:
    if len(sys.argv) < 2:
        print("用法: brand_residual_test.py <app.asar>")
        return 2
    asar = Path(sys.argv[1])
    header, base = read_asar(asar)

    entries = list(walk(header))
    scanned = [p for p, e in entries if not e.get("unpacked") and is_ui_path(p)]
    # 固定清单里的文件必须在扫描集合里，否则说明路径规则和实际结构对不上
    absent = [p for p in UI_FILES if p not in scanned]

    blobs: dict[str, str] = {}
    with open(asar, "rb") as f:
        for p, e in entries:
            if p in scanned:
                f.seek(base + int(e["offset"]))
                blobs[p] = f.read(int(e["size"])).decode("utf-8", errors="replace")

    fails: list[str] = [f"缺文件 {p}" for p in absent]
    checked = 0
    for path in scanned:
        text = blobs.get(path)
        if text is None:
            continue
        checked += 1
        # 逐条字符串字面量检查。跳过跨行的：那是注释或代码块被正则误吃，
        # 不是真正的文案（第一版没跳，报出一条 200 字的跨行「字符串」）。
        for m in STR_RE.finditer(text):
            lit = m.group(2)
            if len(lit) > 200 or "\n" in lit:
                continue
            if "DeepSeek" not in lit and "deepseek" not in lit:
                continue
            if not is_ui_text(lit):
                continue
            residue = strip_allowed(lit)
            if "DeepSeek" in residue or "deepseek" in residue:
                fails.append(f"{path}\n      {lit[:120]}")
        # 裸文本（html/json/svg 里可能不在引号内）
        if path.endswith((".html", ".json", ".webmanifest")):
            for line_no, line in enumerate(text.splitlines(), 1):
                if "DeepSeek" not in line:
                    continue
                if strip_allowed(line).count("DeepSeek"):
                    fails.append(f"{path}:{line_no}\n      {line.strip()[:120]}")

    print(f"扫描 {checked} 个界面文件（动态发现）")
    if fails:
        print(f"\n发现 {len(fails)} 处残留：")
        for f in fails:
            print(f"  ✗ {f}")
        return 1

    print("无残留：界面文案里已经没有 DeepSeek 品牌词。")
    # 顺带确认新品牌在位
    idx = blobs.get("dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/index.html", "")
    man = blobs.get("dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/manifest.webmanifest", "")
    layout = blobs.get("dsh/node_modules/@deepseek-ai/dsh-client-ui-layout/lib/client.js", "")
    mainjs = blobs.get("lib/main.js", "")
    checks = [
        ("<title>A股帮</title>" in idx, "index.html 标题是 A股帮"),
        ('"name": "A股帮"' in man, "manifest 名称是 A股帮"),
        ("E5484D" in blobs.get("dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/favicon.svg", ""),
         "favicon 是我们的红柱 mark"),
        ("A股帮" in blobs.get("renderer/assets/welcome-brand.svg", ""), "欢迎页字标是 A股帮"),
        ("A股帮" in blobs.get("dsh/node_modules/@deepseek-ai/dsh-client-ui-brand-official/lib/client.js", ""),
         "侧边栏品牌组件是 A股帮"),
        ('const productTitle = "A股帮";' in layout, "窗口标题后缀是 A股帮"),
        ('applicationName: "A股帮"' in mainjs, "「关于」面板应用名是 A股帮"),
    ]
    bad = [n for ok, n in checks if not ok]
    for ok, n in checks:
        print(f"  [{'OK  ' if ok else 'FAIL'}] {n}")

    # 最后一道：产品名换掉之后，界面文案里不该再有孤零零的 "Harness"
    # （上游有些文案写成「…using Harness」，只换短语是换不到的）
    leftover: list[str] = []
    for path, text in blobs.items():
        for m in STR_RE.finditer(text):
            lit = m.group(2)
            if len(lit) > 200 or "\n" in lit:
                continue
            if "Harness" in lit and is_ui_text(lit):
                leftover.append(f"{path}\n      {lit[:120]}")
    if leftover:
        print(f"\n还有 {len(leftover)} 处孤立 Harness（多半是文案只写了 Harness 没写全称）：")
        for f in leftover[:10]:
            print(f"  ✗ {f}")
        bad.append("孤立 Harness")

    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
