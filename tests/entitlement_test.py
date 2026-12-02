#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""试用/付费授权状态测试（不依赖真实 license server）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))
os.environ["ASHARE_DATA_DIR"] = tempfile.mkdtemp(prefix="ashare_ent_test_")

from app.core.entitlement import Entitlement, TRIAL_LIMIT
from app.core.license import (
    generate_keypair,
    issue_license,
    machine_fingerprint,
)

PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="ashare_ent_"))
    state = tmp / "entitlement.json"
    lic_path = tmp / "license.json"

    print("[1] 试用")
    ent = Entitlement(state_path=state, license_path=lic_path, trading_day_fn=lambda d: True)
    st = ent.status()
    check(st["mode"] == "trial" and st["trial_used"] == 0, "初始试用 0/5")
    check(ent.check("aaagu-core")["allowed"] is True, "试用允许 aaagu-core")
    check(ent.check("my-skill")["allowed"] is True, "客户 skill 免费")
    d1 = date(2026, 11, 2)
    ent.consume_trial(day=d1)
    ent.consume_trial(day=d1)
    check(ent.status()["trial_used"] == 1, "同一天只扣一次")

    print("[2] 5 个交易日")
    for i in range(1, TRIAL_LIMIT):
        ent.consume_trial(day=d1 + timedelta(days=i))
    st = ent.status()
    check(st["trial_used"] == TRIAL_LIMIT, "扣满 5 天")
    check(st["mode"] == "locked", "扣满后 locked")
    check(ent.check("aaagu-core")["allowed"] is False, "locked 拒绝付费策略")
    check(ent.check("my-skill")["allowed"] is True, "locked 仍允许客户 skill")
    check(ent.consume_trial(day=d1 + timedelta(days=10))["trial_used"] == TRIAL_LIMIT, "扣满后不再增加")

    print("[3] 非交易日不计")
    ent2 = Entitlement(state_path=tmp / "state2.json", license_path=tmp / "no.json",
                       trading_day_fn=lambda d: False)
    ent2.consume_trial(day=d1)
    check(ent2.status()["trial_used"] == 0, "周末/非交易日不扣")

    print("[4] 有效 license")
    priv, pub = generate_keypair(tmp / "keys")
    pub_b64 = pub.read_text(encoding="utf-8").strip()
    data = issue_license(
        priv,
        license_id="LIC-TEST-1",
        plan="paid",
        strategies=["aaagu-core"],
        machine_fp=machine_fingerprint(),
        expires_at="2099-01-01",
        out_path=lic_path,
    )
    ent3 = Entitlement(state_path=tmp / "state3.json", license_path=lic_path, public_key_b64=pub_b64)
    check(ent3.status()["mode"] == "paid", "有效 license -> paid")
    check(ent3.check("aaagu-core")["allowed"] is True, "paid 允许 aaagu-core")
    before = ent3.status()["trial_used"]
    ent3.consume_trial(day=date(2026, 11, 2))
    check(ent3.status()["trial_used"] == before, "paid 不再扣试用")

    print("[5] 过期 / 换机")
    expired = issue_license(
        priv,
        license_id="LIC-EXPIRED",
        plan="paid",
        strategies=["aaagu-core"],
        machine_fp=machine_fingerprint(),
        expires_at="2000-01-01",
    )
    ent4 = Entitlement(state_path=tmp / "state4.json", license_path=tmp / "no2.json", public_key_b64=pub_b64)
    try:
        ent4.activate(expired)
    except Exception as e:
        check("到期" in str(e) or "expired" in str(e).lower(), "过期 license 拒绝激活")
    else:
        check(False, "过期 license 应拒绝")

    wrong_machine = issue_license(
        priv,
        license_id="LIC-WRONG",
        plan="paid",
        strategies=["aaagu-core"],
        machine_fp="deadbeefdeadbeefdeadbeefdeadbeef",
        expires_at="2099-01-01",
    )
    ent5 = Entitlement(state_path=tmp / "state5.json", license_path=tmp / "no3.json", public_key_b64=pub_b64)
    try:
        ent5.activate(wrong_machine)
    except Exception as e:
        check("机器" in str(e) or "machine" in str(e).lower(), "换机 license 拒绝激活")
    else:
        check(False, "换机 license 应拒绝")

    print("[6] 篡改状态")
    bad = {"body": {"trial_days_used": ["2026-11-02"]}, "sig": "bad"}
    (tmp / "bad.json").write_text(json.dumps(bad), encoding="utf-8")
    ent6 = Entitlement(state_path=tmp / "bad.json", license_path=tmp / "no4.json")
    check(ent6.tampered is True, "HMAC 不对标记 tampered")
    check(ent6.status()["trial_used"] == 0, "篡改后试用清零")

    print("[7] 工具门禁")
    from app.core.config import APP_DIR

    sys.path.insert(0, str(ROOT / "engine"))
    import mcp_server

    ent7 = Entitlement(state_path=APP_DIR / "entitlement.json", license_path=APP_DIR / "nope.json")
    for i in range(TRIAL_LIMIT):
        ent7.consume_trial(day=date(2026, 11, 2) + timedelta(days=i))
    r = mcp_server.tool_review({})
    check(r.get("ok") is False and "试用" in r.get("reason", ""), "review 试用结束被拒")
    r = mcp_server.tool_pick_today({})
    check(r.get("ok") is False and "试用" in r.get("reason", ""), "pick_today 试用结束被拒")

    from app.pipeline.review import run_review

    res, _md, _js = run_review(enforce_license=True)
    check((not res.ok) and "试用" in (res.reason or ""), "直接调 run_review 也被门禁")

    print(f"ENTITLEMENT_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
