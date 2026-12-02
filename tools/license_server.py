#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""A股帮 · 最小在线激活服务（卖家侧，不进客户端包）。

用途：把“用户下单 -> 拿到订单号 -> 客户端在线换 license”这条链跑通。
它不是支付系统：订单仍由人工/支付回调写入 orders.json；服务只负责验单、签名、防重复使用。

运行：
    python tools/license_server.py --priv keys/ashare_private.pem --orders licenses/orders.json --port 8788

orders.json：
    {
      "orders": {
        "ORDER-001": {"plan": "paid", "strategies": ["aaagu-core"], "expires_at": "2027-11-06"}
      },
      "used": []
    }

环境变量：
    ASHARE_ACTIVATION_KEY  可选；设置后请求必须带 X-Activation-Key
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import string
import sys
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core.license import issue_license  # noqa: E402

MACHINE_RE = re.compile(r"^[0-9a-f]{8,64}$")
ORDER_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")


def _load_orders(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"orders": {}, "used": []}
    if not isinstance(data, dict):
        return {"orders": {}, "used": []}
    if not isinstance(data.get("orders"), dict):
        data["orders"] = {}
    if not isinstance(data.get("used"), list):
        data["used"] = []
    return data


def _save_orders(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


class Handler(BaseHTTPRequestHandler):
    server_version = "AshareLicense/0.3.3"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:  # 不打印请求体/密钥
        return

    def _send(self, code: int, obj: dict) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "http://127.0.0.1")
        self.end_headers()
        self.wfile.write(raw)

    def _auth_ok(self) -> bool:
        expected = (self.server.activation_key or "").strip()
        if not expected:
            return True
        return self.headers.get("X-Activation-Key", "") == expected

    def do_GET(self) -> None:  # noqa: N802
        if self.path.rstrip("/") == "/health":
            self._send(200, {"ok": True, "service": "ashare-license", "version": "0.3.3"})
            return
        self._send(404, {"ok": False, "reason": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path.rstrip("/") != "/activate":
            self._send(404, {"ok": False, "reason": "not found"})
            return
        if not self._auth_ok():
            self._send(401, {"ok": False, "reason": "激活服务鉴权失败"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > 16384:
                raise ValueError("body size")
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, json.JSONDecodeError):
            self._send(400, {"ok": False, "reason": "请求体必须是 JSON"})
            return

        order_id = str(body.get("order_id") or "").strip()
        machine_fp = str(body.get("machine_fp") or "").strip().lower()
        product = str(body.get("product") or "aaagu-core").strip()
        if not ORDER_RE.match(order_id):
            self._send(400, {"ok": False, "reason": "订单号格式不对"})
            return
        if not MACHINE_RE.match(machine_fp):
            self._send(400, {"ok": False, "reason": "机器指纹格式不对"})
            return

        path: Path = self.server.orders_path
        data = _load_orders(path)
        order = data["orders"].get(order_id)
        if not isinstance(order, dict):
            self._send(404, {"ok": False, "reason": "没有这个订单"})
            return
        if order_id in data["used"]:
            self._send(409, {"ok": False, "reason": "这个订单已经激活过，不能重复使用"})
            return

        strategies = order.get("strategies") or ["aaagu-core"]
        if not isinstance(strategies, list):
            strategies = ["aaagu-core"]
        if product not in strategies and "*" not in strategies:
            self._send(400, {"ok": False, "reason": f"订单不含 {product} 权限"})
            return

        expires_at = str(order.get("expires_at") or "")
        if not expires_at:
            expires_at = (date.today() + timedelta(days=365)).isoformat()
        plan = str(order.get("plan") or "paid")
        lic_id = f"ASB-{order_id}-{date.today():%Y%m%d}-{''.join(random.choices(string.ascii_uppercase + string.digits, k=6))}"
        try:
            lic = issue_license(
                self.server.priv_path,
                license_id=lic_id,
                plan=plan,
                strategies=strategies,
                machine_fp=machine_fp,
                expires_at=expires_at,
            )
        except Exception as e:  # noqa: BLE001
            self._send(500, {"ok": False, "reason": f"签发失败：{type(e).__name__}: {e}"})
            return

        data["used"].append(order_id)
        try:
            _save_orders(path, data)
        except OSError:
            self._send(500, {"ok": False, "reason": "订单状态无法落盘，拒绝签发"})
            return
        self._send(200, {"ok": True, "license": lic, "order_id": order_id, "license_id": lic_id})


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--priv", default=os.getenv("ASHARE_LICENSE_PRIV", str(ROOT / "keys" / "ashare_private.pem")))
    ap.add_argument("--orders", default=os.getenv("ASHARE_ORDERS", str(ROOT / "licenses" / "orders.json")))
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8788)
    ap.add_argument("--activation-key", default=os.getenv("ASHARE_ACTIVATION_KEY", ""))
    args = ap.parse_args()

    priv = Path(args.priv)
    if not priv.is_file():
        print(f"找不到私钥：{priv}")
        return 2
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.priv_path = priv
    srv.orders_path = Path(args.orders)
    srv.activation_key = args.activation_key
    print(f"license server on http://{args.host}:{args.port}  priv={priv}  orders={args.orders}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
