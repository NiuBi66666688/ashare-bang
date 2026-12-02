"""重打包后的收尾：改名、改引用、换图标、关自动更新。

这些改动都在 asar 之外（资源目录 / exe 文件名），可反复执行。
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

NEW_EXE = "AShareBang.exe"
OLD_EXE = "DeepSeek Harness.exe"


def patch_text(path: Path, pairs: list[tuple[str, str]], required: bool = True) -> None:
    if not path.exists():
        if required:
            print(f"  !! 缺少 {path.name}")
        return
    raw = path.read_bytes()
    for enc in ("utf-8", "utf-8-sig", "gbk"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        print(f"  !! {path.name} 无法解码，跳过")
        return
    hits = []
    for old, new in pairs:
        if old in text:
            text = text.replace(old, new)
            hits.append(old)
    if hits:
        path.write_bytes(text.encode(enc))
        print(f"  {path.name}: 替换 {len(hits)} 处")
    else:
        print(f"  {path.name}: 无需改动")


def make_ico(png: Path, ico: Path) -> bool:
    try:
        from PIL import Image
    except ImportError:
        print("  !! 没有 PIL，跳过图标")
        return False
    img = Image.open(png).convert("RGBA")
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    img.save(ico, format="ICO", sizes=sizes)
    print(f"  {ico.name}: {ico.stat().st_size} 字节（{len(sizes)} 种尺寸）")
    return True


def main() -> int:
    if len(sys.argv) < 3:
        print("用法: polish_app.py <payload app 目录> <项目目录>")
        return 2
    app = Path(sys.argv[1])
    proj = Path(sys.argv[2])
    res = app / "resources"

    # ── 1. exe 改名 ──
    old = app / OLD_EXE
    new = app / NEW_EXE
    if old.exists():
        if new.exists():
            new.unlink()
        old.rename(new)
        print(f"exe: {OLD_EXE} -> {NEW_EXE}")
    elif new.exists():
        print(f"exe: 已是 {NEW_EXE}")
    else:
        print(f"!! 找不到 {OLD_EXE}")
        return 1

    # ── 2. CLI 包装脚本里的 exe 名 ──
    patch_text(res / "runtime/cli/bin/dsh.cmd", [(OLD_EXE, NEW_EXE)])
    # ── 3. PATH 注册用的注册表键：不能和原 DSH 抢 ──
    patch_text(
        res / "runtime/cli/command-path.ps1",
        [
            ("Software\\\\DeepSeekHarness\\\\Command", "Software\\\\AShareBang\\\\Command"),
            ("DeepSeekHarness.Command.", "AShareBang.Command."),
        ],
        required=False,
    )

    # ── 4. 关掉自动更新：app-update.yml 指向 DeepSeek 的发布源，
    #      留着它，装完可能被"升级"回原版 DSH ──
    upd = res / "app-update.yml"
    if upd.exists():
        upd.unlink()
        print("已删除 resources/app-update.yml（切断自动更新源）")

    # ── 5. 图标：窗口/任务栏用 icon.png，托盘用 tray.ico ──
    src_png = proj / "assets" / "icon-ashare.png"
    if src_png.exists():
        try:
            from PIL import Image

            img = Image.open(src_png).convert("RGBA")
            for name, size in (("icon.png", 512),):
                out = res / name
                img.resize((size, size), Image.LANCZOS).save(out, format="PNG")
                print(f"  {name}: {out.stat().st_size} 字节")
        except Exception as e:  # noqa: BLE001
            print(f"  !! 换 icon.png 失败: {e}")
        make_ico(src_png, res / "tray.ico")
        # 快捷方式用的图标：exe 内嵌图标改不了（没有 rcedit），
        # 但 .lnk 可以指定外部 ico，桌面/开始菜单看到的仍是我们的图标。
        make_ico(src_png, res / "app.ico")

    # ── 6. 卸载器与安装器残留：我们自己出安装器，旧的两个 exe 不带走 ──
    for name in (f"Uninstall {OLD_EXE}", "Uninstall DeepSeek Harness.exe"):
        p = app / name
        if p.exists():
            p.unlink()
            print(f"已移除 {name}")

    print("收尾完成")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
