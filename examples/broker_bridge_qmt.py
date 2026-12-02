#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""A股帮本地 QMT/miniQMT 券商桥（示例实现）。

运行前提：
- Windows 上安装并登录券商 QMT/miniQMT；
- 券商已开通量化交易权限；
- 当前 Python 能 import xtquant（通常由 QMT 安装目录提供）。

只监听 127.0.0.1，不保存/打印券商密码。
A股帮侧把 http://127.0.0.1:9000 当作自定义券商。
"""
from __future__ import annotations

import argparse
import json
import os
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

HOST = "127.0.0.1"
PORT = int(os.getenv("QMT_BRIDGE_PORT", "9000"))
ACCOUNT_ID = os.getenv("QMT_ACCOUNT_ID", "")
ACCOUNT_TYPE = os.getenv("QMT_ACCOUNT_TYPE", "STOCK")
QMT_PATH = os.getenv("QMT_PATH", r"C:\国金QMT交易端模拟\userdata_mini")
SESSION_ID = int(os.getenv("QMT_SESSION_ID", "20261123"))
LOCK = threading.Lock()
ORDERS: dict[str, str] = {}
TRADER = None
ACCOUNT = None
XT = None


def connect() -> tuple[bool, str]:
    global TRADER, ACCOUNT, XT
    try:
        from xtquant import xtconstant  # noqa: F401
        from xtquant.xttrader import XtQuantTrader
        from xtquant.xttype import StockAccount
        XT = __import__("xtquant.xtconstant", fromlist=["xtconstant"])
    except Exception as e:  # noqa: BLE001
        return False, f"xtquant 不可用：{type(e).__name__}: {e}"
    if not ACCOUNT_ID:
        return False, "缺少 QMT_ACCOUNT_ID"
    try:
        TRADER = XtQuantTrader(QMT_PATH, SESSION_ID)
        TRADER.start()
        rc = TRADER.connect()
        if rc != 0:
            return False, f"QMT connect 返回 {rc}"
        ACCOUNT = StockAccount(ACCOUNT_ID, ACCOUNT_TYPE)
        sc = TRADER.subscribe(ACCOUNT)
        if sc != 0:
            return False, f"QMT subscribe 返回 {sc}"
        return True, "connected"
    except Exception as e:  # noqa: BLE001
        return False, f"QMT 初始化失败：{type(e).__name__}: {e}"


def _order_status(order_id: str) -> dict[str, Any]:
    try:
        rows = TRADER.query_stock_orders(ACCOUNT)
        for o in rows or []:
            if str(getattr(o, "order_id", "")) == str(order_id):
                raw = int(getattr(o, "order_status", 0) or 0)
                # QMT 常见状态；以券商实际常量为准
                if raw in (getattr(XT, "ORDER_STATUS_FILLED", 56),):
                    status = "filled"
                elif raw in (getattr(XT, "ORDER_STATUS_CANCELED", 54),):
                    status = "cancelled"
                elif raw in (getattr(XT, "ORDER_STATUS_JUNK", 57),):
                    status = "rejected"
                else:
                    status = "submitted"
                return {"ok": True, "broker_order_id": str(order_id), "status": status,
                        "filled_price": getattr(o, "traded_price", None),
                        "reason": ""}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": f"query failed: {type(e).__name__}: {e}"}
    return {"ok": False, "reason": "order not found"}


class Handler(BaseHTTPRequestHandler):
    def _send(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/health":
            ok, why = connect() if TRADER is None else (True, "connected")
            return self._send(200 if ok else 503, {"ok": ok, "reason": why, "account": ACCOUNT_ID[-4:] if ACCOUNT_ID else ""})
        if self.path.startswith("/orders/"):
            oid = self.path.rsplit("/", 1)[-1]
            return self._send(200, _order_status(oid))
        if self.path == "/account":
            return self._send(200, {"ok": True, "account": ACCOUNT_ID[-4:] if ACCOUNT_ID else ""})
        self._send(404, {"ok": False, "reason": "not found"})

    def do_POST(self):
        if self.path != "/orders":
            return self._send(404, {"ok": False, "reason": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            return self._send(400, {"ok": False, "reason": "invalid json"})
        cid = str(body.get("client_order_id") or "")
        if not cid:
            return self._send(400, {"ok": False, "reason": "missing client_order_id"})
        with LOCK:
            if cid in ORDERS:
                return self._send(200, {"ok": True, "broker_order_id": ORDERS[cid], "filled_price": None})
        if TRADER is None or ACCOUNT is None:
            return self._send(503, {"ok": False, "reason": "QMT 未连接"})
        try:
            code = str(body.get("code") or "")
            if len(code) == 6:
                code = code + (".SH" if code.startswith("6") else ".SZ")
            side = str(body.get("side") or "buy")
            qty = int(body.get("qty") or 0)
            price = float(body.get("price") or 0)
            if qty <= 0 or qty % 100:
                return self._send(400, {"ok": False, "reason": "数量必须是 100 股整数倍"})
            if price <= 0:
                return self._send(400, {"ok": False, "reason": "价格必须大于 0"})
            order_type = XT.STOCK_BUY if side == "buy" else XT.STOCK_SELL
            oid = TRADER.order_stock(ACCOUNT, code, order_type, qty, XT.FIX_PRICE, price, "A股帮", cid)
            if not oid:
                return self._send(502, {"ok": False, "reason": "QMT order_stock 未返回 order_id"})
            with LOCK:
                ORDERS[cid] = str(oid)
            return self._send(200, {"ok": True, "broker_order_id": str(oid), "filled_price": None})
        except Exception as e:  # noqa: BLE001
            return self._send(502, {"ok": False, "reason": f"{type(e).__name__}: {e}"})

    def log_message(self, fmt, *args):
        pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="只测试 xtquant/连接")
    args = ap.parse_args()
    ok, why = connect()
    print(("OK " if ok else "FAIL ") + why)
    if args.check or not ok:
        return 0 if ok else 1
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
