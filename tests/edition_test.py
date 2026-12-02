#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""个人版/发布版隔离：owner 全解锁 vs 发布版试用/license。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def main():
    os.environ["ASHARE_EDITION"] = "personal"
    from app.core.edition import edition, is_personal
    from app.core.entitlement import Entitlement

    check(edition() == "personal" and is_personal(), "edition=personal")
    st = Entitlement().status()
    check(st["mode"] == "owner" and st["activated"] is True, "personal owner 全解锁")
    check(Entitlement().check("aaagu-core")["allowed"] is True, "personal 付费策略放行")
    check(Entitlement().consume_trial("aaagu-core")["mode"] == "owner", "personal 不计试用")

    os.environ["ASHARE_EDITION"] = "release"
    check(edition() == "release", "edition=release")
    check(Entitlement().status()["mode"] in ("trial", "paid", "locked"), "release 仍走试用/license")
    print(f"EDITION_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
