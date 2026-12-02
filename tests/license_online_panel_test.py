#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""面板 /api/license/activate-online -> 本地 license server 端到端。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.core.license import generate_keypair

LIC_PORT = 8899
PANEL_PORT = 8898
LIC = f"http://127.0.0.1:{LIC_PORT}"
PANEL = f"http://127.0.0.1:{PANEL_PORT}"
PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def call(url, path, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url + path, data=data, method="POST" if body is not None else "GET")
    if data:
        req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8", "replace"))


def wait(url, path="/health"):
    for _ in range(50):
        try:
            if call(url, path)[0] == 200:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def main():
    tmp = Path(tempfile.mkdtemp(prefix="ashare_online_panel_"))
    priv, pub = generate_keypair(tmp / "keys")
    pub_b64 = pub.read_text(encoding="utf-8").strip()
    data_dir = tmp / "data"
    data_dir.mkdir()
    orders = tmp / "orders.json"
    orders.write_text(json.dumps({
        "orders": {"ORDER-PANEL-1": {"plan": "paid", "strategies": ["aaagu-core"], "expires_at": "2099-01-01"}},
        "used": [],
    }), encoding="utf-8")

    env = dict(os.environ)
    env["ASHARE_DATA_DIR"] = str(data_dir)
    env["ASHARE_LICENSE_PUBLIC_KEY"] = pub_b64
    env["PYTHONUTF8"] = "1"
    lic_proc = subprocess.Popen(
        [sys.executable, str(ROOT / "tools" / "license_server.py"),
         "--priv", str(priv), "--orders", str(orders), "--port", str(LIC_PORT),
         "--activation-key", "panel-secret"],
        cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    panel_proc = subprocess.Popen(
        [sys.executable, str(ROOT / "engine" / "panel_server.py"), "--port", str(PANEL_PORT)],
        cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        check(wait(LIC), "license server 启动")
        check(wait(PANEL, "/api/health"), "panel 启动")
        st, d = call(PANEL, "/api/license/status")
        check(st == 200 and d.get("mode") == "trial", "面板初始 trial")
        st, d = call(
            PANEL, "/api/license/activate-online",
            {"server_url": LIC, "order_id": "ORDER-PANEL-1", "activation_key": "panel-secret"},
            {"X-AShare-Panel": "1", "Origin": PANEL},
        )
        check(st == 200 and d.get("ok") and d.get("status", {}).get("mode") == "paid", f"面板在线激活 paid：{st} {str(d)[:160]}")
        st, d = call(PANEL, "/api/license/status")
        check(st == 200 and d.get("mode") == "paid" and d.get("activated") is True, "状态回读 paid")
    finally:
        for p in (panel_proc, lic_proc):
            p.terminate()
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()

    print(f"LICENSE_ONLINE_PANEL_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
