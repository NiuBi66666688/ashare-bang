"""涨跌停阈值：不同板块与 ST 的判定口径。"""
from __future__ import annotations

import pytest

from app.backtest.ma20 import _limit_threshold


@pytest.mark.parametrize(
    "code,expected",
    [
        ("600519", 9.7),   # 沪市主板
        ("000001", 9.7),   # 深市主板
        ("002242", 9.7),   # 中小板并入主板
        ("300750", 19.5),  # 创业板
        ("688981", 19.5),  # 科创板
        ("830799", 29.5),  # 北交所
        ("430047", 29.5),  # 北交所（4 开头）
    ],
)
def test_limit_threshold_by_board(code: str, expected: float) -> None:
    assert _limit_threshold(code) == expected


def test_limit_threshold_unknown_code_falls_back_to_main_board() -> None:
    assert _limit_threshold("") == 9.7
