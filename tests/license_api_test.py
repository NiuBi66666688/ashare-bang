#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""面板 license 激活端到端测试（临时密钥对 + 临时数据目录）。"""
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
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

from app.core.license import generate_keypair, issue_license, machine_fingerprint

PORT = 8897
BASE = f"http://127.0.0.1:{PORT}"
PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def call(method, path, body=None, headers=True):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if headers:
        req.add_header("X-AShare-Panel", "1")
        req.add_header("Origin", BASE)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8", "replace"))


def main():
    tmp = Path(tempfile.mkdtemp(prefix="ashare_license_api_"))
    data_dir = tmp / "data"
    data_dir.mkdir()
    priv, pub = generate_keypair(tmp / "keys")
    pub_b64 = pub.read_text(encoding="utf-8").strip()
    lic = issue_license(
        priv,
        license_id="LIC-API-1",
        plan="paid",
        strategies=["aaagu-core"],
        machine_fp=machine_fingerprint(),
        expires_at="2099-01-01",
        out_path=tmp / "license.json",
    )

    env = dict(os.environ)
    env["ASHARE_DATA_DIR"] = str(data_dir)
    env["PYTHONUTF8"] = "1"
    env["ASHARE_LICENSE_PUBLIC_KEY"] = pub_b64
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "engine" / "panel_server.py"), "--port", str(PORT)],
        cwd=str(ROOT), env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        ready = False
        for _ in range(50):
            try:
                st, _ = call("GET", "/api/health")
                if st == 200:
                    ready = True
                    break
            except Exception:
                pass
            time.sleep(0.2)
        check(ready, "面板启动")

        st, d = call("GET", "/api/license/status")
        check(st == 200 and d.get("mode") == "trial", f"初始 trial，实际 {st} {d.get('mode')}")

        st, d = call("POST", "/api/license/activate", {"license": lic})
        check(st == 200 and d.get("ok") and d.get("status", {}).get("mode") == "paid", f"激活 paid，实际 {st} {str(d)[:160]}")

        st, d = call("GET", "/api/license/status")
        check(st == 200 and d.get("mode") == "paid" and d.get("activated") is True, f"状态回读 paid，实际 {st} {str(d)[:160]}")

        bad = dict(lic)
        bad["license_id"] = "TAMPERED"
        st, d = call("POST", "/api/license/activate", {"license": bad})
        check(st == 400 and d.get("ok") is False, f"篡改 license 被拒，实际 {st} {str(d)[:160]}")

        st, d = call("GET", "/api/strategies")
        check(st == 200 and (d.get("license") or {}).get("mode") == "paid", "策略页带 paid 状态")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    print(f"LICENSE_API_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
