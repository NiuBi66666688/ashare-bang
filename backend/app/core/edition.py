"""版本隔离：release（发布版）与 personal（全能个人版）。

个人版通过 ASHARE_EDITION=personal 启动：
- Entitlement 直接 owner，不试用、不 license
- 引擎目录里 formulas.py 是明文，不加载 formulas.dshb
- 独立 DSH_HOME / 数据目录，不与发布版共用
"""
from __future__ import annotations

import os

EDITIONS = ("release", "personal")


def edition() -> str:
    raw = (os.getenv("ASHARE_EDITION") or "release").strip().lower()
    return raw if raw in EDITIONS else "release"


def is_personal() -> bool:
    return edition() == "personal"


def is_release() -> bool:
    return edition() == "release"


__all__ = ["edition", "is_personal", "is_release", "EDITIONS"]
