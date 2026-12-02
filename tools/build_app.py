"""把已安装的 DeepSeek Harness 重打包成独立的「A股帮」应用。

为什么走重打包而不是源码构建：本机没有 MSVC/Windows SDK，且 GitHub 拉取
在 16 分钟内只拿到 5MB 就 early EOF，源码构建这条路在当前环境不可行。
重打包产出的仍然是**一个真正独立的安装包**：独立目录、独立 DSH home、
独立 profile、独立卸载项，原 DSH 完全不受影响。

只改两处 asar 内容，都做过风险评估：
  * package.json —— 应用身份 + 关掉指向 DeepSeek 服务器的强制更新策略
  * lib/main.js  —— 默认 home 从 .dsh 改到 .ashare-bang
这两个文件都不在 desktop-runtime.json 的 sha256 清单里（清单只覆盖
dsh/node_modules/**），所以不会触发运行时完整性校验失败。
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
import sys
from pathlib import Path

from brand_ui import (
    FILE_REPLACE,
    TEXT_RULES,
    apply_product_phrase,
    build_replacements,
    collect_phrase_blobs,
)

HOME_NAME = ".ashare-bang"
APP_DISPLAY = "A股帮"

BLOCK = 4194304  # asar integrity 的 blockSize，照抄原包


# ───────────────────────────── asar 读写 ─────────────────────────────
def read_asar(path: Path) -> tuple[dict, int]:
    with open(path, "rb") as f:
        head = f.read(16)
        _, header_size, _, json_len = struct.unpack("<IIII", head)
        raw = f.read(json_len)
    if len(raw) != json_len:
        raise ValueError(f"asar 头截断：期望 {json_len}，实得 {len(raw)}")
    base = 8 + header_size
    if base % 4:
        base += 4 - base % 4
    return json.loads(raw.decode("utf-8")), base


def walk(node: dict, prefix: str = ""):
    """按 header 顺序产出 (路径, 条目 dict)。条目是引用，可直接改。"""
    for name, child in node.get("files", {}).items():
        p = f"{prefix}/{name}" if prefix else name
        if "files" in child:
            yield from walk(child, p)
        else:
            yield p, child


def integrity(data: bytes) -> dict:
    blocks = [hashlib.sha256(data[i : i + BLOCK]).hexdigest() for i in range(0, len(data), BLOCK)] or [
        hashlib.sha256(b"").hexdigest()
    ]
    return {"algorithm": "SHA256", "hash": blocks[0], "blockSize": BLOCK, "blocks": blocks}


def write_asar(src: Path, dst: Path, replacements: dict[str, bytes]) -> list[str]:
    """按 header 顺序重写 asar，返回被替换的路径列表。

    必须两遍：头部长度 = 16 + padded(JSON)，而 JSON 里含偏移，
    所以先定 size/offset 拼出 JSON 拿到 n，再以 16+n 为数据区起点落盘。
    第一版只占位 16 字节，回填时把数据区前 n 字节覆盖掉了，回读全是空。
    """
    header, base = read_asar(src)
    entries = list(walk(header))
    changed: list[str] = []

    # 先记下原始偏移：第一遍会把 e["offset"] 改成新值，第二遍还要按旧值读源数据
    orig = {p: (int(e["offset"]), int(e["size"])) for p, e in entries if not e.get("unpacked")}

    # ── 第一遍：定 size / offset / integrity ──
    # ⚠️ offset 必须写成**字符串**。原始 asar 里就是 "offset":"0"，
    # 写成数字会让 Electron 的 asar 解析器读不到文件，整个 app.asar 被当成
    # 无效包，Electron 退回 default_app 打印用法后退出（这个坑花了一轮才定位）。
    offset = 0
    for p, e in entries:
        if e.get("unpacked"):
            continue
        if p in replacements:
            e["size"] = len(replacements[p])
            # integrity 必须在序列化 JSON 之前算好，否则写进头里的还是旧哈希
            e["integrity"] = integrity(replacements[p])
            changed.append(p)
        e["offset"] = str(offset)
        offset += int(e["size"])
    data_total = offset

    payload = json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    payload += b" " * ((-len(payload)) % 4)
    n = len(payload)

    # ── 第二遍：写头部 + 数据区 ──
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        fout.write(struct.pack("<IIII", 4, 8 + n, 4 + n, n) + payload)
        for p, e in entries:
            if e.get("unpacked"):
                continue
            if p in replacements:
                data = replacements[p]
            else:
                o, s = orig[p]
                fin.seek(base + o)
                data = fin.read(s)
                if len(data) != s:
                    raise ValueError(f"读 {p} 截断：期望 {s}，实得 {len(data)}")
            fout.write(data)

    # ── 自检：文件长度必须等于 16+n+数据区 ──
    expect = 16 + n + data_total
    got = dst.stat().st_size
    if got != expect:
        raise ValueError(f"asar 长度不符：期望 {expect}，实得 {got}")
    return changed


# ───────────────────────────── 内容改造 ─────────────────────────────
def patch_main_js(text: str) -> tuple[str, list[str]]:
    notes: list[str] = []

    # 1) 默认 home 改到 .ashare-bang —— 与原 DSH 的 .dsh 完全隔离
    old = 'const DSH_HOME_DIR_NAME = ".dsh";'
    if old in text:
        text = text.replace(old, f'const DSH_HOME_DIR_NAME = "{HOME_NAME}";')
        notes.append(f"home: .dsh -> {HOME_NAME}")
    else:
        notes.append("!! 未找到 DSH_HOME_DIR_NAME，home 未隔离")

    # 2) 在文件最前面注入环境变量引导，供 MCP 客户端拉起本地引擎
    #    process.getBuiltinModule 是 Node 22+ 的 API（Electron 44 内置 Node 24），
    #    在 ESM 里拿 fs 不用 require，避免 loader 在 ESM 下没有 require 的问题。
    bootstrap = """// A股帮 bootstrap: 把随包携带的引擎与 Python 路径暴露给 MCP 客户端
{const _fs=process.getBuiltinModule('fs'),_path=process.getBuiltinModule('path');
const _res=(process.resourcesPath||'').replace(/\\\\/g,'/');
if(_res){process.env.ASHARE_ENGINE_DIR||=_res+'/ashare/engine';
process.env.ASHARE_APP_DIR||=_res+'/ashare';}
process.env.PYTHONUTF8='1';process.env.PYTHONIOENCODING='utf-8';
if(!process.env.ASHARE_DATA_DIR){const _la=process.env.LOCALAPPDATA;
if(_la)process.env.ASHARE_DATA_DIR=_path.join(_la,'AShareBang');}
if(!process.env.ASHARE_PYTHON){const _la=process.env.LOCALAPPDATA||'',_pf=process.env.ProgramFiles||'C:/Program Files';
const _c=[_la+'\\\\Programs\\\\Python\\\\Python314\\\\python.exe',_la+'\\\\Programs\\\\Python\\\\Python313\\\\python.exe',
_la+'\\\\Programs\\\\Python\\\\Python312\\\\python.exe',_pf+'\\\\Python314\\\\python.exe',_pf+'\\\\Python313\\\\python.exe'];
const _hit=_c.find((p)=>{try{return _fs.existsSync(p)}catch(_){return false}});
if(_hit)process.env.ASHARE_PYTHON=_hit;}}
"""
    if not text.startswith("// A股帮 bootstrap"):
        text = bootstrap + text
        notes.append("已注入 ASHARE_* 环境变量引导（引擎路径 / Python / 数据目录）")
    return text, notes


def build_manifest(orig: dict) -> dict:
    m = dict(orig)
    m["name"] = "@asharebang/desktop"
    m["productName"] = APP_DISPLAY
    m["description"] = "A股帮 · 个人 A 股投研智能体（基于 DeepSeek Harness）"
    m["dshDesktopAppId"] = "com.asharebang.desktop"
    # 关键：原值指向 harness.deepseek.com，会弹「此版本不再受支持」并强制升级，
    # 升级完就变回原版 DSH。必须整块删掉。
    m.pop("dshMandatoryUpdatePolicy", None)
    m["dshDesktopUpdateChannel"] = "latest"
    return m


def main() -> int:
    if len(sys.argv) < 3:
        print("用法: build_app.py <staging app 目录> <payload 输出目录>")
        return 2
    src_app = Path(sys.argv[1])
    out_app = Path(sys.argv[2])

    asar_src = src_app / "resources" / "app.asar"
    if not asar_src.exists():
        print(f"找不到 {asar_src}")
        return 1

    if out_app.exists():
        print(f"清空 {out_app}")
        shutil.rmtree(out_app)
    print(f"复制应用到 {out_app} …")
    shutil.copytree(src_app, out_app)

    # ── 读出要改的文件 ──
    header, base = read_asar(asar_src)
    entries = list(walk(header))
    want = {"package.json", "lib/main.js"}
    want |= set(FILE_REPLACE)
    want |= {p for p, _, _ in TEXT_RULES}
    blobs: dict[str, bytes] = {}
    with open(asar_src, "rb") as f:
        for p, e in entries:
            if p in want and not e.get("unpacked"):
                f.seek(base + int(e["offset"]))
                blobs[p] = f.read(int(e["size"]))
        if set(blobs) != want:
            print(f"asar 里缺文件：{sorted(want - set(blobs))}")
            return 1
        # 再把所有含产品名的界面文件一并读进来（品牌化靠这一批兜底）
        blobs.update(collect_phrase_blobs(entries, base, f))

    orig_manifest = json.loads(blobs["package.json"].decode("utf-8"))
    new_manifest = build_manifest(orig_manifest)
    main_js = blobs["lib/main.js"].decode("utf-8")
    new_main, notes = patch_main_js(main_js)
    # main.js 也要清产品名。必须作用在 patch 之后的版本上 ——
    # 否则 build_replacements 返回的是「原文 + 品牌」，会把 bootstrap 覆盖回去。
    new_main, main_phrase_n = apply_product_phrase(new_main)
    notes.append(f"main.js 产品名替换 {main_phrase_n} 处")

    repl = {
        "package.json": (json.dumps(new_manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8"),
        "lib/main.js": new_main.encode("utf-8"),
    }

    # ── 界面品牌化：图标 / 字标 / 菜单 / 欢迎页 / 聊天文案 ──
    assets_dir = Path(__file__).resolve().parent.parent / "assets"
    brand_repl, brand_log = build_replacements(blobs, assets_dir)
    # main.js 的 patch 先做了 home 与 bootstrap，品牌规则要作用在**改过的**版本上，
    # 否则后面会把带 bootstrap 的版本又覆盖回原文。
    if "lib/main.js" in brand_repl:
        brand_repl["lib/main.js"] = new_main.encode("utf-8")
    repl.update(brand_repl)
    for line in brand_log:
        print(f"  [brand] {line}")

    dst_asar = out_app / "resources" / "app.asar"
    changed = write_asar(asar_src, dst_asar, repl)
    print(f"asar 已重写：{dst_asar}  ({dst_asar.stat().st_size} 字节)")
    print(f"  替换 {changed}")
    for n in notes:
        print(f"  {n}")

    # 回读校验：能解析、目标文件内容正确
    h2, b2 = read_asar(dst_asar)
    ok = True
    with open(dst_asar, "rb") as f:
        for p, e in walk(h2):
            if p in want:
                f.seek(b2 + int(e["offset"]))
                got = f.read(int(e["size"]))
                exp = repl[p]
                same = got == exp
                ok &= same
                print(f"  回读 {p}: {'一致' if same else '不一致'} ({len(got)} 字节)")
    if not ok:
        print("回读校验失败")
        return 1
    total = sum(1 for _ in walk(h2))
    print(f"  条目总数 {total}（原 {sum(1 for _ in walk(header))}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
