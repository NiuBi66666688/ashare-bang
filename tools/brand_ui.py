#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 asar 里的界面品牌从 DeepSeek Harness 换成 A股帮。

三条纪律（踩过才知道）：
  1. **绝不动 `@deepseek-ai/` 包名**。那是 npm 包标识，改了 require 解析不到，
     整个界面白屏。所以这里只按「完整字面量」精确替换，不做全局 replace。
  2. **每条规则必须命中**。找不到就报错退出，不静默跳过 ——
     上游改一次文案，静默跳过就意味着界面上还留着旧品牌，而这种漏很难靠肉眼发现。
  3. **模型名不碰**。`DeepSeek-V4.1-Flash` 这类是 provider 返回的真实模型标识，
     改了就匹配不上。用户自己配 API key 时也必须看到真实的 provider 名字。

界面文案的改法分两类：
  * 品牌名（DeepSeek Harness / DSH）→ A股帮
  * 带品牌的动作文案（"退出 DeepSeek 登录"）→ 去掉品牌，说"账号"
    因为这里的 DeepSeek 指的是登录态，说"退出账号"更准确，也不露品牌。
"""
from __future__ import annotations

from pathlib import Path

# ── 产品名全局替换 ──
# `DeepSeek Harness` 是这个**壳自己的名字**，凡是出现它的地方一律换成 A股帮。
# 与之相对，下面这些**不能动**，因为它们是真实服务商/模型标识，改了就出错：
#   * `@deepseek-ai/*`      —— npm 包名，改了 require 解析不到，界面白屏
#   * `DeepSeek-V4.1-Flash` —— provider 返回的真实模型名，改了匹配不上
#   * `DeepSeek account`    —— 用户真的要用 DeepSeek 账号登录，藏掉反而没法用
# 所以只做「产品名」这一个短语的替换，不做泛化的 DeepSeek → A股帮。
PRODUCT_OLD = "DeepSeek Harness"
PRODUCT_NEW = "A股帮"

# 只扫这些扩展名：运行时会给用户看的代码/文案/静态资源
_PHRASE_EXT = (".js", ".cjs", ".mjs", ".json", ".html", ".css", ".svg")
# 这些目录里的东西不显示在界面上：技能参考资料、文档、源码示例
_PHRASE_SKIP = ("/references/", "/skills/", "/docs/", "/src/")
# 主 bundle 里最大的界面文件约 3.5MB；再大就不是界面代码了
_PHRASE_MAX = 12_000_000


def is_phrase_target(path: str) -> bool:
    """这个路径是否属于「用户能在界面上看到」的运行时代码。"""
    if not path.endswith(_PHRASE_EXT):
        return False
    return not any(s in path for s in _PHRASE_SKIP)


def apply_product_phrase(text: str) -> tuple[str, int]:
    """把产品名换成 A股帮，返回 (新文, 命中数)。"""
    n = text.count(PRODUCT_OLD)
    return (text.replace(PRODUCT_OLD, PRODUCT_NEW), n) if n else (text, 0)


def collect_phrase_blobs(entries, base: int, fp) -> dict[str, bytes]:
    """扫出所有含产品名、且属于界面代码的文件。

    entries 是 [(路径, 条目)]，fp 是已打开的 asar 文件对象。
    逐个 seek 读取、只留下命中的，不会把 182MB 全塞进内存。
    """
    needle = PRODUCT_OLD.encode("utf-8")
    out: dict[str, bytes] = {}
    for p, e in entries:
        if e.get("unpacked") or not is_phrase_target(p):
            continue
        size = int(e["size"])
        if size > _PHRASE_MAX:
            continue
        fp.seek(base + int(e["offset"]))
        data = fp.read(size)
        if needle in data:
            out[p] = data
    return out


# ── 整文件替换：图标与字标 ──
# key 是 asar 内路径，value 是项目里的资产文件名
FILE_REPLACE = {
    "dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/favicon.svg": "favicon.svg",
    "dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/favicon-dark.svg": "favicon-dark.svg",
    "renderer/assets/welcome-brand.svg": "brand-wordmark.svg",
}

# ── 文本替换：(asar 路径, 原文, 新文) ──
# 全部按完整字面量匹配，命中数会被统计；任何一条没命中都算失败。
TEXT_RULES: list[tuple[str, str, str]] = [
    # ── Web UI 入口 ──
    (
        "dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/index.html",
        "<title>DeepSeek Harness</title>",
        "<title>A股帮</title>",
    ),
    (
        "dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/index.html",
        '<html lang="en">',
        '<html lang="zh-CN">',
    ),
    (
        "dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/manifest.webmanifest",
        '"name": "DeepSeek Harness"',
        '"name": "A股帮"',
    ),
    (
        "dsh/node_modules/@deepseek-ai/dsh-web-frontend/dist/manifest.webmanifest",
        '"short_name": "DSH"',
        '"short_name": "A股帮"',
    ),
    # ── 桌面壳：菜单与欢迎页 i18n（preload-welcome 与 preload-app 各一份）──
    ("lib/preload-welcome.cjs", '"About DeepSeek Harness"', '"About A股帮"'),
    ("lib/preload-welcome.cjs", '"DeepSeek Harness"', '"A股帮"'),
    ("lib/preload-welcome.cjs", '"Hide DeepSeek Harness"', '"Hide A股帮"'),
    ("lib/preload-welcome.cjs", '"Quit DeepSeek Harness"', '"Quit A股帮"'),
    ("lib/preload-welcome.cjs", '"Quit DeepSeek Harness?"', '"Quit A股帮?"'),
    ("lib/preload-welcome.cjs", '"Open DeepSeek Harness"', '"Open A股帮"'),
    ("lib/preload-welcome.cjs", '"关于 DeepSeek Harness"', '"关于 A股帮"'),
    ("lib/preload-welcome.cjs", '"隐藏 DeepSeek Harness"', '"隐藏 A股帮"'),
    ("lib/preload-welcome.cjs", '"退出 DeepSeek Harness"', '"退出 A股帮"'),
    ("lib/preload-welcome.cjs", '"退出 DeepSeek Harness？"', '"退出 A股帮？"'),
    ("lib/preload-welcome.cjs", '"打开 DeepSeek Harness"', '"打开 A股帮"'),
    ("lib/preload-welcome.cjs", '"DeepSeek Harness 无法使用"', '"A股帮 无法使用"'),
    (
        "lib/preload-welcome.cjs",
        '"Build potential. Explore intelligence."',
        '"行情、选股、账本，都在本机。"',
    ),
    (
        "lib/preload-welcome.cjs",
        '"组装无限可能，共探智能上限"',
        '"行情、选股、账本，都在本机"',
    ),
    (
        "lib/preload-welcome.cjs",
        '"Configure official DeepSeek models to start using Harness"',
        '"Configure a model provider to get started"',
    ),
    (
        "lib/preload-welcome.cjs",
        '"配置 DeepSeek 官方模型，即可开始使用"',
        '"配置模型服务，即可开始使用"',
    ),
    ("lib/preload-app.cjs", '"About DeepSeek Harness"', '"About A股帮"'),
    ("lib/preload-app.cjs", '"DeepSeek Harness"', '"A股帮"'),
    ("lib/preload-app.cjs", '"Hide DeepSeek Harness"', '"Hide A股帮"'),
    ("lib/preload-app.cjs", '"Quit DeepSeek Harness"', '"Quit A股帮"'),
    ("lib/preload-app.cjs", '"Quit DeepSeek Harness?"', '"Quit A股帮?"'),
    ("lib/preload-app.cjs", '"Open DeepSeek Harness"', '"Open A股帮"'),
    ("lib/preload-app.cjs", '"关于 DeepSeek Harness"', '"关于 A股帮"'),
    ("lib/preload-app.cjs", '"隐藏 DeepSeek Harness"', '"隐藏 A股帮"'),
    ("lib/preload-app.cjs", '"退出 DeepSeek Harness"', '"退出 A股帮"'),
    ("lib/preload-app.cjs", '"退出 DeepSeek Harness？"', '"退出 A股帮？"'),
    ("lib/preload-app.cjs", '"打开 DeepSeek Harness"', '"打开 A股帮"'),
    ("lib/preload-app.cjs", '"DeepSeek Harness 无法使用"', '"A股帮 无法使用"'),
    # 更新流程里的两处（残留扫描发现的，漏了会在更新弹窗里露品牌）
    ("lib/preload-welcome.cjs", '"DeepSeek Harness is unavailable"', '"A股帮 is unavailable"'),
    ("lib/preload-welcome.cjs", '"DeepSeek Harness Update"', '"A股帮 Update"'),
    ("lib/preload-welcome.cjs", '"DeepSeek Harness 更新"', '"A股帮 更新"'),
    # ── 聊天界面：登录态文案（去掉品牌，说"账号"）──
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-chat/lib/client.js",
        '"任务已因退出 DeepSeek 登录而停止。"',
        '"任务已因退出账号而停止。"',
    ),
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-chat/lib/client.js",
        '"请先登录 DeepSeek，并确认请求地址支持账号认证。"',
        '"请先登录账号，并确认请求地址支持账号认证。"',
    ),
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-chat/lib/client.js",
        '"Stopped because you signed out of DeepSeek."',
        '"Stopped because you signed out."',
    ),
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-chat/lib/client.js",
        '"Sign in to DeepSeek and ensure the request destination supports account authentication."',
        '"Sign in and ensure the request destination supports account authentication."',
    ),
    # ── 快捷键设置页：只写了 Harness 没写全称，短语替换兜不到 ──
    # 这里匹配的是句子中间的片段，不是完整字面量（引号在整句两端），所以不带引号。
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-shortcuts/lib/client.js",
        "请升级 Harness 后重试",
        "请升级 A股帮 后重试",
    ),
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-shortcuts/lib/client.js",
        '"重新启动 Harness"',
        '"重新启动 A股帮"',
    ),
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-shortcuts/lib/client.js",
        "Upgrade Harness and try again",
        "Upgrade A股帮 and try again",
    ),
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-shortcuts/lib/client.js",
        '"restart Harness"',
        '"restart A股帮"',
    ),
    # ── 默认工作区目录 ──
    # 上游把首个工作区建在 `<文档>/deepseek-harness/default-workspace`，
    # 这个路径会**直接显示在聊天正文和侧边栏工作区列表里**，是最容易漏的一处。
    # 改成 `<文档>/A股帮/default-workspace`。
    (
        "dsh/node_modules/@deepseek-ai/dsh-api-workspace-controller/lib/index.js",
        'paths.join(directory, "deepseek-harness", DEFAULT_WORKSPACE_DIRECTORY)',
        'paths.join(directory, "A股帮", DEFAULT_WORKSPACE_DIRECTORY)',
    ),
    # ── 品牌展示包的元信息（设置页里能看到）──
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-brand-official/locale/zh.json",
        '"DeepSeek 品牌展示"',
        '"A股帮品牌展示"',
    ),
    # ── 对话首页（打开应用第一眼）──
    # 原标题「探索未至之境」是 DeepSeek 的品牌口号，和投研无关。
    # 换成一句指向动作的话：用户进来就该知道下一步说什么。
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-conversation/lib/client.js",
        '"hero.headline": "探索未至之境"',
        '"hero.headline": "我的A股帮"',
    ),
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-conversation/lib/client.js",
        '"hero.headline": "Into the Unknown"',
        '"hero.headline": "What is moving today"',
    ),
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-conversation/lib/client.js",
        '"hero.preview": "预览版"',
        '"hero.preview": "本地运行"',
    ),
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-conversation/lib/client.js",
        '"hero.preview": "Preview"',
        '"hero.preview": "Local"',
    ),
    # ── 侧边栏品牌位：把鲸鱼 mark 与 DeepSeek 字标换成我们的 ──
    # 选这里而不是改主 bundle 里的 FishLogo / BrandWordmark，是因为：
    #   * 这个文件 1.8KB、未压缩、可读，改错了一眼能看出来
    #   * 主 bundle 里那两个组件是压缩产物的局部，路径数据长达数千字符，
    #     替换风险高，而且同一个 FishLogo 还被别处复用
    #   * sidebar 用的是 slot + fallback：本包注册了 slot，fallback 不会生效，
    #     所以改这里就等于改了整个侧边栏的品牌位
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-brand-official/lib/client.js",
        "\t\tfunction OfficialBrandMark({ size }) {\n"
        "\t\t\treturn (0, react_jsx_runtime.jsx)(_deepseek_ai_dsh_client_ui_primitives.FishLogo, { size });\n"
        "\t\t}",
        "\t\tfunction OfficialBrandMark({ size }) {\n"
        "\t\t\tconst s = size ?? 24;\n"
        "\t\t\treturn (0, react_jsx_runtime.jsxs)(\"svg\", {\n"
        "\t\t\t\twidth: s,\n"
        "\t\t\t\theight: s,\n"
        "\t\t\t\tviewBox: \"0 0 32 32\",\n"
        "\t\t\t\tfill: \"none\",\n"
        "\t\t\t\t\"aria-hidden\": \"true\",\n"
        "\t\t\t\tchildren: [\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"rect\", { x: 4, y: 18, width: 5, height: 8, rx: 1, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"circle\", { cx: 6.5, cy: 15.4, r: 1.2, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"rect\", { x: 12.5, y: 13, width: 5, height: 13, rx: 1, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"circle\", { cx: 15, cy: 10.4, r: 1.2, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"rect\", { x: 21, y: 7.5, width: 5, height: 18.5, rx: 1, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"circle\", { cx: 23.5, cy: 4.9, r: 1.2, fill: \"#E5484D\" })\n"
        "\t\t\t\t]\n"
        "\t\t\t});\n"
        "\t\t}",
    ),
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-brand-official/lib/client.js",
        "\t\tfunction OfficialBrandName() {\n"
        "\t\t\treturn (0, react_jsx_runtime.jsx)(_deepseek_ai_dsh_client_ui_primitives.BrandWordmark, { includeMark: false });\n"
        "\t\t}",
        # 保持上游的 156x24 尺寸，免得侧边栏排版塌掉；只把内容换掉。
        "\t\tfunction OfficialBrandName() {\n"
        "\t\t\treturn (0, react_jsx_runtime.jsxs)(\"svg\", {\n"
        "\t\t\t\twidth: 156,\n"
        "\t\t\t\theight: 24,\n"
        "\t\t\t\tviewBox: \"0 0 156 24\",\n"
        "\t\t\t\tfill: \"none\",\n"
        "\t\t\t\t\"aria-hidden\": \"true\",\n"
        "\t\t\t\tchildren: [\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"rect\", { x: 0, y: 13, width: 4, height: 7, rx: 0.8, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"circle\", { cx: 2, cy: 10.6, r: 1, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"rect\", { x: 6.5, y: 9, width: 4, height: 11, rx: 0.8, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"circle\", { cx: 8.5, cy: 6.6, r: 1, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"rect\", { x: 13, y: 4.5, width: 4, height: 15.5, rx: 0.8, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"circle\", { cx: 15, cy: 2.1, r: 1, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"text\", {\n"
        "\t\t\t\t\t\tx: 24,\n"
        "\t\t\t\t\t\ty: 17.5,\n"
        "\t\t\t\t\t\tfill: \"currentColor\",\n"
        "\t\t\t\t\t\tfontSize: 16,\n"
        "\t\t\t\t\t\tfontWeight: 600,\n"
        "\t\t\t\t\t\tletterSpacing: 0.5,\n"
        "\t\t\t\t\t\tchildren: \"A股帮\"\n"
        "\t\t\t\t\t})\n"
        "\t\t\t\t]\n"
        "\t\t\t});\n"
        "\t\t}\n"
        # 对话首页的大 mark。上游这里没有注册者，用的是 conversation 包里的
        # HeroFish fallback（一只 hover 会游动的鲸鱼）。我们注册同一个 slot 顶掉它，
        # 而不是去改那个压缩过的函数体 —— 后者要处理模板字符串里的花括号配平，风险高。
        "\t\tfunction OfficialHeroMark({ size, className }) {\n"
        "\t\t\tconst s = size ?? 34;\n"
        "\t\t\treturn (0, react_jsx_runtime.jsxs)(\"svg\", {\n"
        "\t\t\t\twidth: s,\n"
        "\t\t\t\theight: s,\n"
        "\t\t\t\tviewBox: \"0 0 32 32\",\n"
        "\t\t\t\tfill: \"none\",\n"
        "\t\t\t\tclassName,\n"
        "\t\t\t\t\"aria-hidden\": \"true\",\n"
        "\t\t\t\tchildren: [\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"rect\", { x: 4, y: 18, width: 5, height: 8, rx: 1, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"circle\", { cx: 6.5, cy: 15.4, r: 1.2, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"rect\", { x: 12.5, y: 13, width: 5, height: 13, rx: 1, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"circle\", { cx: 15, cy: 10.4, r: 1.2, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"rect\", { x: 21, y: 7.5, width: 5, height: 18.5, rx: 1, fill: \"#E5484D\" }),\n"
        "\t\t\t\t\t(0, react_jsx_runtime.jsx)(\"circle\", { cx: 23.5, cy: 4.9, r: 1.2, fill: \"#E5484D\" })\n"
        "\t\t\t\t]\n"
        "\t\t\t});\n"
        "\t\t}",
    ),
    # 把 hero 的注册一起挂进同一组 inject，照抄上游「inject 套 inject」的写法。
    (
        "dsh/node_modules/@deepseek-ai/dsh-client-ui-brand-official/lib/client.js",
        "\t\t\tctx.slots.inject(\"sidebar.brand.mark\", () => ctx.slots.inject(\"sidebar.brand.name\", function* () {\n"
        "\t\t\t\tyield ctx.slots.register({ name: \"sidebar.brand.mark\" }, OfficialBrandMark);\n"
        "\t\t\t\tyield ctx.slots.register({ name: \"sidebar.brand.name\" }, OfficialBrandName);\n"
        "\t\t\t}));",
        "\t\t\tctx.slots.inject(\"sidebar.brand.mark\", () => ctx.slots.inject(\"sidebar.brand.name\", () => ctx.slots.inject(\"conversation.hero.brand.mark\", function* () {\n"
        "\t\t\t\tyield ctx.slots.register({ name: \"sidebar.brand.mark\" }, OfficialBrandMark);\n"
        "\t\t\t\tyield ctx.slots.register({ name: \"sidebar.brand.name\" }, OfficialBrandName);\n"
        "\t\t\t\tyield ctx.slots.register({ name: \"conversation.hero.brand.mark\" }, OfficialHeroMark);\n"
        "\t\t\t})));",
    ),
    # 启动欢迎页：把 Harness/DeepSeek 口径改成 A股帮
    ("lib/main.js", '"Build potential. Explore intelligence."', '"A股帮 · 本地优先的 A 股投研助手"'),
    ("lib/main.js", '"组装无限可能，共探智能上限"', '"A股帮 · 本地优先的 A 股投研助手"'),
    ("lib/main.js", '"Configure official DeepSeek models to start using Harness"', '"配置自己的模型服务，开始使用 A股帮"'),
    ("lib/main.js", '"配置 DeepSeek 官方模型，即可开始使用"', '"配置自己的模型服务，开始使用 A股帮"'),
    ("lib/main.js", '"Add an API key to get started"', '"添加 API Key 开始使用"'),
    ("lib/main.js", '"添加一个 API Key 开始使用"', '"添加 API Key 开始使用"'),
]


def build_replacements(asar_files: dict[str, bytes], assets_dir: Path) -> tuple[dict[str, bytes], list[str]]:
    """按规则生成「路径 -> 新字节」的替换表。

    asar_files 是已从 asar 读出的原文（只含被规则涉及的文件）。
    返回 (替换表, 日志)。任何规则没命中都会抛 SystemExit —— 见模块头部纪律 2。
    """
    repl: dict[str, bytes] = {}
    log: list[str] = []

    # 整文件替换
    for asar_path, asset_name in FILE_REPLACE.items():
        src = assets_dir / asset_name
        if not src.is_file():
            raise SystemExit(f"品牌资产缺失：{src}（先跑 tools/make_brand_svg.py）")
        repl[asar_path] = src.read_bytes()
        log.append(f"整文件 {asar_path.split('/')[-1]} <- {asset_name}")

    # 文本替换：先把原文按文件归组，逐条替换并计数
    by_file: dict[str, str] = {}
    for asar_path, old, new in TEXT_RULES:
        if asar_path not in by_file:
            raw = asar_files.get(asar_path)
            if raw is None:
                raise SystemExit(f"asar 里没有 {asar_path}")
            by_file[asar_path] = raw.decode("utf-8")
        text = by_file[asar_path]
        n = text.count(old)
        if n == 0:
            raise SystemExit(f"规则没命中（上游文案可能变了）：\n  {asar_path}\n  {old!r}")
        by_file[asar_path] = text.replace(old, new)
        log.append(f"{asar_path.split('/')[-1]:34} {n}x  {old[:46]}")

    for asar_path, text in by_file.items():
        repl[asar_path] = text.encode("utf-8")

    # ── 产品名全局替换 ──
    # 放在精确规则之后：精确规则先处理「退出 DeepSeek 登录 → 退出账号」这类
    # 语义改写（它们需要看到原文），剩下的产品名残渣统一在这里清掉。
    # 这样即使上游新增了带产品名的文案，也不会漏 —— 不需要逐条补规则。
    phrase_total = 0
    for asar_path in list(asar_files):
        if not is_phrase_target(asar_path):
            continue
        base_text = repl[asar_path].decode("utf-8") if asar_path in repl else asar_files[asar_path].decode("utf-8")
        new_text, n = apply_product_phrase(base_text)
        if n:
            repl[asar_path] = new_text.encode("utf-8")
            phrase_total += n
            log.append(f"{asar_path.split('/')[-1]:34} {n}x  产品名 {PRODUCT_OLD} -> {PRODUCT_NEW}")
    log.append(f"产品名合计 {phrase_total} 处")

    return repl, log
