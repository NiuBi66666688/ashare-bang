#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""在线激活：本地 license server -> 客户端换 license。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.entitlement import Entitlement
from app.core.license import LicenseError, generate_keypair

PORT = 8899
BASE = f"http://127.0.0.1:{PORT}"
PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def wait_health():
    for _ in range(50):
        try:
            with urllib.request.urlopen(BASE + "/health", timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def main():
    tmp = Path(tempfile.mkdtemp(prefix="ashare_online_"))
    priv, pub = generate_keypair(tmp / "keys")
    pub_b64 = pub.read_text(encoding="utf-8").strip()
    orders = tmp / "orders.json"
    orders.write_text(json.dumps({
        "orders": {
            "ORDER-ONLINE-1": {"plan": "paid", "strategies": ["aaagu-core"], "expires_at": "2099-01-01"}
        },
        "used": [],
    }), encoding="utf-8")

    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "tools" / "license_server.py"),
         "--priv", str(priv), "--orders", str(orders), "--port", str(PORT),
         "--activation-key", "test-secret"],
        cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        check(wait_health(), "license server 启动")
        ent = Entitlement(
            state_path=tmp / "entitlement.json",
            license_path=tmp / "license.json",
            public_key_b64=pub_b64,
        )
        st = ent.activate_online(BASE, "ORDER-ONLINE-1", "test-secret")
        check(st["mode"] == "paid" and st["activated"] is True, "在线激活 paid")
        check((tmp / "license.json").is_file(), "license 落到本机")

        try:
            ent.activate_online(BASE, "ORDER-ONLINE-1", "test-secret")
        except LicenseError as e:
            check("已经激活" in str(e), "同一订单不能重复使用")
        else:
            check(False, "重复订单应被拒")

        try:
            Entitlement(state_path=tmp / "e2.json", public_key_b64=pub_b64).activate_online(
                BASE, "ORDER-ONLINE-1", "wrong-key")
        except LicenseError as e:
            check("鉴权" in str(e), "错误激活码被拒")
        else:
            check(False, "错误激活码应被拒")

        try:
            Entitlement(state_path=tmp / "e3.json", public_key_b64=pub_b64).activate_online(
                BASE, "NO-SUCH-ORDER", "test-secret")
        except LicenseError as e:
            check("订单" in str(e), "未知订单被拒")
        else:
            check(False, "未知订单应被拒")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    print(f"LICENSE_ONLINE_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
