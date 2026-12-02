#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""本地交易日历：覆盖年份按真实节假日，未覆盖年份回退工作日。"""
from __future__ import annotations

import sys
import tempfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.trading_calendar import covered_years, is_trading_day, source

PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def main():
    years = covered_years()
    check(2025 in years and 2026 in years, "覆盖 2025/2026")
    check(is_trading_day(date(2026, 10, 1)) is False, "2026 国庆不是交易日")
    check(is_trading_day(date(2026, 11, 6)) is True, "2026-11-06 是交易日")
    check(is_trading_day(date(2026, 11, 7)) is False, "周六不是交易日")
    check(source(date(2026, 10, 1)) == "local_calendar", "覆盖年份用本地日历")
    check(is_trading_day(date(2030, 1, 7)) is True, "未覆盖年份工作日回退")
    check(is_trading_day(date(2030, 1, 5)) is False, "未覆盖年份周末回退")
    check(source(date(2030, 1, 7)) == "weekday_fallback", "未覆盖年份标明 fallback")
    print(f"TRADING_CALENDAR_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
