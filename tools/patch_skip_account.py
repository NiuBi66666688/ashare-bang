"""A股帮产品化补丁：跳过 DSH 账号登录引导，直接进入主界面。

只改 lib/main.js 的一处判断，不动依赖、不改包名。
触发条件：环境变量 ASHARE_SKIP_ACCOUNT=1。
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from build_app import read_asar, walk, write_asar  # noqa: E402

OLD = """\t\tif (!enteredWorkspace && needsWelcome({
\t\t\tloggedIn: state.loggedIn,
\t\t\thasApiKey: state.hasApiKey
\t\t})) {"""
NEW = """\t\tif (!enteredWorkspace && process.env.ASHARE_SKIP_ACCOUNT !== "1" && needsWelcome({
\t\t\tloggedIn: state.loggedIn,
\t\t\thasApiKey: state.hasApiKey
\t\t})) {"""


def patch(asar: Path) -> None:
    header, base = read_asar(asar)
    entries = dict(walk(header))
    target = "lib/main.js"
    if target not in entries:
        raise SystemExit("asar 里没有 lib/main.js")
    e = entries[target]
    with open(asar, "rb") as f:
        f.seek(base + int(e["offset"]))
        text = f.read(int(e["size"])).decode("utf-8")
    if "ASHARE_SKIP_ACCOUNT" in text:
        print("already patched")
        return
    if OLD not in text:
        raise SystemExit("未找到 welcome 判断锚点，上游可能已变更")
    text = text.replace(OLD, NEW, 1)
    # 备份放在 payload 之外，避免被打进安装包
    backup_dir = ROOT / ".local" / "asar-backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / (asar.parent.parent.parent.parent.name + "-" + asar.name + ".skipacct.bak")
    if not backup.exists():
        shutil.copy2(asar, backup)
    tmp = asar.with_suffix(".asar.tmp")
    write_asar(asar, tmp, {target: text.encode("utf-8")})
    tmp.replace(asar)
    print("patched", asar)


if __name__ == "__main__":
    targets = sys.argv[1:] or [str(Path(r"%USERPROFILE%\Desktop\A股帮-agent\.local\payload-public\app\resources\app.asar"))]
    for t in targets:
        patch(Path(t))
