#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""只重写已安装应用的 app.asar，用于快速迭代界面改动。

为什么单独一支：
  完整打包要复制 1.1GB 目录 + NSIS 压缩，一轮十几分钟。调界面时不可能每改一个字
  就等一轮。这支只读原 asar、替换目标文件、原地写回，几秒钟，改完直接重启应用看效果。
  确认满意后再跑 build_app.py → make_payload.py → setup.nsi 出正式安装包。

用法：
  python tools/apply_ui_to_install.py                     # 默认安装位置
  python tools/apply_ui_to_install.py --dir <安装目录>
  python tools/apply_ui_to_install.py --dry-run           # 只列会改什么

⚠️ 会直接改安装目录里的 app.asar。改坏了重装一次即可（数据在 ~/.ashare-bang 不受影响）。
"""
from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from brand_ui import (  # noqa: E402
    FILE_REPLACE,
    TEXT_RULES,
    build_replacements,
    collect_phrase_blobs,
)
from build_app import read_asar, walk, write_asar  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(Path(os.environ["LOCALAPPDATA"]) / "Programs" / "AShareBang"))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    asar = Path(args.dir) / "resources" / "app.asar"
    if not asar.is_file():
        print(f"找不到 {asar}")
        return 1

    # 幂等：补丁永远打在**原始** asar 上。
    # 否则第二次跑时原文已被替换掉，规则全部「没命中」，看起来像上游改了文案。
    bak = asar.with_suffix(".asar.bak")
    if bak.is_file():
        src_asar = bak
        print(f"源：{bak.name}（原始备份）")
    else:
        src_asar = asar
        if not args.dry_run:
            shutil.copy2(asar, bak)
            print(f"备份 -> {bak.name}")

    header, base = read_asar(src_asar)
    entries = list(walk(header))
    want = set(FILE_REPLACE) | {p for p, _, _ in TEXT_RULES}
    blobs: dict[str, bytes] = {}
    with open(src_asar, "rb") as f:
        for p, e in entries:
            if p in want and not e.get("unpacked"):
                f.seek(base + int(e["offset"]))
                blobs[p] = f.read(int(e["size"]))
        missing = want - set(blobs)
        if missing:
            print(f"asar 里缺：{sorted(missing)}")
            return 1
        # 含产品名的界面文件一并读入（产品名全局替换靠这一批兜底）
        blobs.update(collect_phrase_blobs(entries, base, f))

    assets = Path(__file__).resolve().parent.parent / "assets"
    repl, log = build_replacements(blobs, assets)

    for line in log:
        print(f"  {line}")

    if args.dry_run:
        print(f"\n[dry-run] 将替换 {len(repl)} 个文件，未写入")
        return 0

    # ⚠️ 不能直接 write_asar(asar, asar, ...)：它同时 open(src,"rb") 和 open(dst,"wb")，
    # 同一路径时 wb 会先把文件截断，src 就读不到任何东西了。必须写临时文件再换名。
    tmp = asar.with_suffix(".asar.new")
    changed = write_asar(src_asar, tmp, repl)
    os.replace(tmp, asar)
    print(f"\n已写入 {len(changed)} 个文件：{asar}")
    print("重启 AShareBang.exe 看效果。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
