"""iFinD 文本表格的价格解析：只认带代码的那一行，脏数据要能跳过。"""
from __future__ import annotations

import pytest

import panel_server as ps


def _table(header: str, rows: list[str]) -> str:
    lines = ["", header, "|---|---|"] + rows
    return "\n".join(lines)


def test_parses_close_price_column() -> None:
    answer = _table("| 代码 | 名称 | 收盘价 |", ["| 002242 | 九阳股份 | 31.86 |"])
    assert ps._parse_summary_price(answer, "002242") == pytest.approx(31.86)


def test_parses_latest_price_column() -> None:
    answer = _table("| 代码 | 最新价 |", ["| 600519 | 1688.00 |"])
    assert ps._parse_summary_price(answer, "600519") == pytest.approx(1688.0)


def test_thousands_separator_is_removed() -> None:
    answer = _table("| 代码 | 现价 |", ["| 600519 | 1,688.50 |"])
    assert ps._parse_summary_price(answer, "600519") == pytest.approx(1688.5)


def test_returns_none_without_price_column() -> None:
    answer = _table("| 代码 | 名称 |", ["| 002242 | 九阳股份 |"])
    assert ps._parse_summary_price(answer, "002242") is None


def test_returns_none_when_code_not_present() -> None:
    answer = _table("| 代码 | 收盘价 |", ["| 000001 | 12.30 |"])
    assert ps._parse_summary_price(answer, "002242") is None


def test_returns_none_for_empty_answer() -> None:
    assert ps._parse_summary_price("", "002242") is None
    assert ps._parse_summary_price("没有任何表格", "002242") is None


def test_skips_unparsable_cell_and_keeps_scanning() -> None:
    answer = _table("| 代码 | 收盘价 |", ["| 002242 | 停牌 |", "| 002242 | 31.86 |"])
    assert ps._parse_summary_price(answer, "002242") == pytest.approx(31.86)
