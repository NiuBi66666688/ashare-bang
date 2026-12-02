#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""8 公式 at-rest pack：加密、loader 可导入、篡改被拒。"""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "backend" / "app" / "engine" / "formulas.py"
TOOL = ROOT / "tools" / "encrypt_paid_pack.py"
PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def main():
    tmp = Path(tempfile.mkdtemp(prefix="ashare_paid_pack_"))
    shutil.copy2(SRC, tmp / "formulas.py")
    r = subprocess.run(
        [sys.executable, str(TOOL), "--target", str(tmp)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    check(r.returncode == 0, f"加密命令成功：{r.stderr[:200]}")
    pack = tmp / "formulas.dshb"
    check(pack.is_file() and pack.stat().st_size > 100, "生成 formulas.dshb")
    loader = (tmp / "formulas.py").read_text(encoding="utf-8")
    check("加密 pack loader" in loader, "formulas.py 已替换为 loader")
    check("def f1_capacity" not in loader, "loader 不再包含公式源码")

    mod = load(tmp / "formulas.py", "enc_formulas_test")
    check(len(mod.FORMULAS) == 8, f"8 个公式：{len(mod.FORMULAS)}")
    check(callable(mod.run_all), "run_all 可调用")
    check(mod.MarketContext.__name__ == "MarketContext", "MarketContext 可用")

    # 篡改一字节，loader 必须拒绝
    raw = bytearray(pack.read_bytes())
    raw[-1] ^= 0xFF
    pack.write_bytes(bytes(raw))
    try:
        load(tmp / "formulas.py", "enc_formulas_tampered")
    except Exception:
        check(True, "篡改 pack 被拒")
    else:
        check(False, "篡改 pack 应被拒")

    print(f"PAID_PACK_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
