#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""本地券商桥最小示例：只演示协议，不接真实券商、不产生真实成交。"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ORDERS: dict[str, dict] = {}


class Handler(BaseHTTPRequestHandler):
    def _json(self, code: int, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        if self.path == "/health":
            return self._json(200, {"ok": True})
        if self.path.startswith("/orders/"):
            oid = self.path.rsplit("/", 1)[-1]
            return self._json(200, ORDERS.get(oid, {"ok": False, "reason": "not found"}))
        self._json(404, {"ok": False, "reason": "not found"})

    def do_POST(self):
        if self.path != "/orders":
            return self._json(404, {"ok": False, "reason": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        cid = str(body.get("client_order_id") or "")
        if not cid:
            return self._json(400, {"ok": False, "reason": "missing client_order_id"})
        oid = "STUB-" + cid[-8:]
        ORDERS[oid] = {"ok": True, "broker_order_id": oid, "status": "submitted", "filled_price": None}
        self._json(200, {"ok": True, "broker_order_id": oid, "filled_price": None})

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 9000), Handler).serve_forever()
