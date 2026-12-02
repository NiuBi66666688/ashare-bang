#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""发布通道、灰度 bucket、上线前自检。"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ["ASHARE_DATA_DIR"] = tempfile.mkdtemp(prefix="ashare_release_test_")

from app.core import release

PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def main():
    print("[1] 版本比较")
    check(release.parse_version("0.3.3") == (0, 3, 3, 0), "parse 0.3.3")
    check(release.is_newer("0.3.4", "0.3.3"), "0.3.4 更新")
    check(not release.is_newer("0.3.3", "0.3.3"), "同版本不更新")
    check(not release.is_newer("0.3.2", "0.3.3"), "旧版本不更新")

    print("[2] 灰度 bucket")
    b = release.bucket("machine-a")
    check(b == release.bucket("machine-a"), "同机器稳定")
    check(0 <= b < 100, "bucket 在 0-99")
    check(release.eligible("machine-a", 100) is True, "100% 全量")
    check(release.eligible("machine-a", 0) is False, "0% 不放开")
    low = next(i for i in range(200) if release.bucket(f"m{i}") < 5)
    check(release.eligible(f"m{low}", 5) is True, "5% 命中")
    high = next(i for i in range(200) if release.bucket(f"m{i}") >= 5)
    check(release.eligible(f"m{high}", 5) is False, "5% 未命中")

    print("[3] 通道与状态")
    os.environ["ASHARE_CHANNEL"] = "canary"
    os.environ["ASHARE_ROLLOUT_PERCENT"] = "100"
    os.environ["ASHARE_LATEST_VERSION"] = "0.3.4"
    st = release.status()
    check(st["channel"] == "canary" and st["channel_valid"] is True, "canary 通道")
    check(st["version"] == "0.3.3", "当前版本 0.3.3")
    check(st["rollout_percent"] == 100 and st["update_available"] is True, "可升级")
    check(st["bucket"] == release.bucket(), "状态带 bucket")

    os.environ["ASHARE_CHANNEL"] = "nope"
    st = release.status()
    check(st["channel"] == "stable" and st["channel_valid"] is False, "非法通道回落 stable")

    print("[4] 上线自检")
    checks = {c["id"]: c for c in release.hardening_checks()}
    check("public_key" in checks and checks["public_key"]["ok"], "公钥不是占位符")
    check("version" in checks and checks["version"]["ok"], "版本号有效")
    check("private_key_ignored" in checks and checks["private_key_ignored"]["ok"], "keys/ 已忽略")
    check(len(checks) >= 5, "自检项齐全")

    for k in ("ASHARE_CHANNEL", "ASHARE_ROLLOUT_PERCENT", "ASHARE_LATEST_VERSION"):
        os.environ.pop(k, None)
    print(f"RELEASE_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
