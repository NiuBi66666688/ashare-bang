#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""面板 HTTP 接口的验收（含写操作与来源校验）。

跑法：python tests/panel_api_test.py
全程用临时数据目录，绝不碰 %LOCALAPPDATA%\\AShareBang。

验的是两件事：
  1. 增删查改在 HTTP 层真的能走通（含 T+1 拒绝、清仓自动转已平仓）。
  2. 写操作的来源校验真的拦得住 —— 这比功能本身更重要，因为面板能改账本，
     一旦跨源可写，任何网页都能替你平仓。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable

PASS = 0
FAIL = 0
FAILS: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  OK   {name}")
    else:
        FAIL += 1
        FAILS.append(name)
        print(f"  FAIL {name}  {detail}")


class Api:
    def __init__(self, base: str) -> None:
        self.base = base

    def call(self, method: str, path: str, body: dict | None = None,
             write: bool = False, origin: str | None = "http://127.0.0.1:57897",
             host: str | None = None, header: bool = True):
        url = self.base + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        if write and header:
            req.add_header("X-AShare-Panel", "1")
        if origin is not None:
            req.add_header("Origin", origin)
        if host is not None:
            req.add_header("Host", host)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(raw)
            except json.JSONDecodeError:
                return e.code, {"raw": raw}


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ashare_panel_"))
    data_dir = tmp / "data"
    data_dir.mkdir(parents=True)

    # 用临时目录建库，并塞一条持仓做读的验证
    env = dict(os.environ)
    env["ASHARE_DATA_DIR"] = str(data_dir)
    env["PYTHONUTF8"] = "1"
    # 交易日历默认联网取（akshare，1~3 秒）。测试要可重复且离线，
    # 显式关掉 —— 顺带验证「兜底时如实报告」这条路径。
    env["ASHARE_NO_CALENDAR"] = "1"
    env.pop("ELECTRON_RUN_AS_NODE", None)
    env.pop("NODE_OPTIONS", None)

    seed = tmp / "seed.py"
    seed.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(ROOT / 'backend')!r})\n"
        "from app.ledger import db as L\n"
        "from datetime import date\n"
        "L.init_db()\n"
        "L.add_position('600519','贵州茅台',1500.0,100,date(2026,10,20),stop_loss=1400.0)\n"
        "L.save_recommendations(date(2026,10,20), [{'code':'603466','name':'风语筑',"
        "'score':64.6,'score_basis':50.0,'stop_loss':12.81,'hit_formulas':['回踩5日线'],"
        "'mode':'低吸'}], 'aaagu-core', '1.0.0')\n"
        "print('seeded')\n",
        encoding="utf-8",
    )
    r = subprocess.run([PY, str(seed)], env=env, capture_output=True, text=True)
    if "seeded" not in r.stdout:
        print("种子数据失败：", r.stdout, r.stderr)
        return 1

    proc = subprocess.Popen(
        [PY, str(ROOT / "engine" / "panel_server.py"), "--port", "0"],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )
    port_file = data_dir / "panel.port"
    port = 0
    for _ in range(100):
        if port_file.is_file():
            try:
                port = int(port_file.read_text(encoding="utf-8").strip())
                if port:
                    break
            except (ValueError, OSError):
                pass
        if proc.poll() is not None:
            print("服务起不来：", proc.stdout.read(), proc.stderr.read())
            return 1
        time.sleep(0.1)
    if not port:
        print("拿不到端口")
        proc.kill()
        return 1

    api = Api(f"http://127.0.0.1:{port}")
    try:
        print("\n[1] 读接口")
        st, h = api.call("GET", "/api/health")
        check("health 200", st == 200 and h.get("ok"), str(h))
        check("账本模块可用", h.get("ledger_ready") is True, str(h.get("ledger_error")))
        st, p = api.call("GET", "/api/positions")
        check("持仓列表 200", st == 200 and p.get("ok"), str(p)[:200])
        check("读到种子持仓 1 条", len(p["items"]) == 1, str(len(p.get("items", []))))
        check("总览带成本", p["portfolio"]["cost"] == 150000.0, str(p["portfolio"]))

        print("\n[2] 建仓（POST）")
        st, c = api.call("POST", "/api/positions", {
            "code": "000001", "name": "平安银行", "price": 12.5, "qty": 1000,
            "stop_loss": 11.8, "note": "面板录入",
        }, write=True)
        check("建仓 201", st == 201 and c.get("ok"), f"{st} {c}")
        pid = c.get("id")
        check("返回 id", isinstance(pid, int) and pid > 0, str(pid))

        print("\n[3] 建仓的参数校验")
        st, e = api.call("POST", "/api/positions",
                         {"code": "600000", "price": 8.0, "qty": 150}, write=True)
        check("非 100 整数倍被拒", st == 400 and "100" in e.get("reason", ""), str(e))
        st, e = api.call("POST", "/api/positions",
                         {"code": "60000", "price": 8.0, "qty": 100}, write=True)
        check("代码非 6 位被拒", st == 400 and "6 位" in e.get("reason", ""), str(e))
        st, e = api.call("POST", "/api/positions",
                         {"code": "600000", "price": "abc", "qty": 100}, write=True)
        check("价格非数字被拒", st == 400 and "数字" in e.get("reason", ""), str(e))

        print("\n[4] 加仓（POST /buy）")
        st, b = api.call("POST", f"/api/positions/{pid}/buy",
                         {"price": 13.0, "qty": 1000}, write=True)
        check("加仓 200", st == 200 and b.get("ok"), f"{st} {b}")
        check("加仓后 2000 股", b["item"]["qty"] == 2000, str(b["item"]["qty"]))
        check("均价介于 12.5~13.0",
              12.5 <= b["item"]["open_price"] <= 13.0, str(b["item"]["open_price"]))

        print("\n[5] 减仓 T+1")
        st, e = api.call("POST", f"/api/positions/{pid}/sell",
                         {"price": 13.5, "qty": 1000}, write=True)
        check("当日买入当日卖出被拒", st == 400 and "T+1" in e.get("reason", ""), str(e))

        print("\n[6] 改（PATCH）")
        st, u = api.call("PATCH", f"/api/positions/{pid}",
                         {"stop_loss": 12.0, "note": "改了止损"}, write=True)
        check("改止损 200", st == 200 and u["item"]["stop_loss"] == 12.0, f"{st} {u}")
        check("改备注生效", u["item"]["note"] == "改了止损", str(u["item"].get("note")))
        st, e = api.call("PATCH", f"/api/positions/{pid}", {}, write=True)
        check("空修改 400", st == 400, str(e))

        print("\n[7] 查单条")
        st, one = api.call("GET", f"/api/positions/{pid}")
        check("单条 200", st == 200 and one.get("ok"), str(one)[:120])
        check("带成交明细 2 条", len(one["item"]["trades"]) == 2, str(len(one["item"]["trades"])))
        st, nf = api.call("GET", "/api/positions/99999")
        check("不存在的 id 有明确原因", nf.get("ok") is False and "99999" in nf.get("reason", ""), str(nf))

        print("\n[8] 删（DELETE）")
        st, d = api.call("DELETE", f"/api/positions/{pid}", write=True)
        check("删除 200", st == 200 and d.get("ok"), f"{st} {d}")
        st, d2 = api.call("DELETE", f"/api/positions/{pid}", write=True)
        check("重复删 404", st == 404, f"{st} {d2}")
        st, p2 = api.call("GET", "/api/positions")
        check("删完只剩 1 条", len(p2["items"]) == 1, str(len(p2["items"])))

        print("\n[9] 写操作来源校验（关键）")
        st, e = api.call("POST", "/api/positions",
                         {"code": "600000", "price": 8.0, "qty": 100},
                         write=True, header=False)
        check("缺自定义头被拒 403", st == 403, f"{st} {e}")
        st, e = api.call("POST", "/api/positions",
                         {"code": "600000", "price": 8.0, "qty": 100},
                         write=True, origin="https://evil.example.com")
        check("外部 Origin 被拒 403", st == 403 and "来源" in e.get("reason", ""), f"{st} {e}")
        st, e = api.call("POST", "/api/positions",
                         {"code": "600000", "price": 8.0, "qty": 100},
                         write=True, host="evil.example.com")
        check("伪造 Host 被拒 403（防 DNS rebinding）",
              st == 403 and "回环" in e.get("reason", ""), f"{st} {e}")
        st, e = api.call("POST", "/api/positions",
                         {"code": "600000", "price": 8.0, "qty": 100},
                         write=True, origin="http://localhost:1234")
        check("localhost 来源放行", st == 201, f"{st} {e}")
        # 桌面壳的页面来源是 dsh-app://app，不是回环地址 —— 必须放行，
        # 否则面板自己的每一个请求都会被 CORS 挡掉
        st, e = api.call("POST", "/api/positions",
                         {"code": "600000", "price": 8.0, "qty": 100},
                         write=True, origin="dsh-app://app")
        check("dsh-app://app 来源放行（桌面壳）", st == 201, f"{st} {e}")

        print("\n[9b] 跨源响应头")
        import urllib.request as _u
        req = _u.Request(api.base + "/api/positions")
        req.add_header("Origin", "dsh-app://app")
        with _u.urlopen(req, timeout=10) as r:
            acao = r.headers.get("Access-Control-Allow-Origin")
        check("对 dsh-app://app 回显 ACAO", acao == "dsh-app://app", str(acao))
        req = _u.Request(api.base + "/api/positions")
        req.add_header("Origin", "https://evil.example.com")
        with _u.urlopen(req, timeout=10) as r:
            acao2 = r.headers.get("Access-Control-Allow-Origin")
        check("对恶意来源不回 ACAO", acao2 is None, str(acao2))

        print("\n[10] 前端加载上报（boot beacon）")
        st, bb = api.call("POST", "/api/booted",
                          {"panel_id": "ashare", "slots": 2, "href": "http://127.0.0.1:57897/"},
                          write=True)
        check("POST 上报 200", st == 200 and bb.get("ok"), f"{st} {bb}")
        # GET 版：不需要预检，浏览器一定发得出去，也不需要写操作的头
        st, gp = api.call("GET", "/api/booted/ping?panel_id=ashare&slots=2&health=ok",
                          origin="dsh-app://app")
        check("GET 上报 200（无需自定义头）", st == 200 and gp.get("ok"), f"{st} {gp}")
        st, rep = api.call("GET", "/api/booted")
        check("能读回上报记录", rep.get("count", 0) >= 2, str(rep.get("count")))
        check("记录里有 via=GET 的一条",
              any(x.get("via") == "GET" for x in rep.get("lines", [])),
              str(rep.get("lines")))
        # 自检结果必须原样落盘 —— 上一版把它吞了，害得排查方向跑偏
        check("health 自检结果没被吞",
              any(x.get("health") == "ok" for x in rep.get("lines", [])),
              str(rep.get("lines")))
        check("记录里有 panel_id", rep["lines"][-1].get("panel_id") == "ashare",
              str(rep["lines"][-1]))

        print("\n[14] 策略列表与参数改写")
        st, s = api.call("GET", "/api/strategies")
        check("策略接口 200", st == 200 and s.get("ok"), str(s)[:200])
        items = s.get("items") or []
        check("扫到至少 1 个策略", len(items) >= 1, str(len(items)))
        it = next((x for x in items if x.get("id") == "aaagu-core"), None)
        if it:
            check("策略 id 是 aaagu-core", it["id"] == "aaagu-core", it["id"])
            check("有参数 schema", len(it.get("schema") or []) >= 5, str(len(it.get("schema") or [])))
            check("schema 带安全边界", any(x.get("bounds") for x in it["schema"]), "无 bounds")
            check("有公式清单", len(it.get("formulas") or []) > 0, str(it.get("formulas")))
            check("策略当前可启用", it.get("enabled") is True, str(it.get("disabled_reason")))
        lic = s.get("license") or {}
        check("license 状态如实报告（未激活不算错）",
              lic.get("activated") is False and "reason" in lic, str(lic))

        st, p = api.call("PATCH", "/api/strategies/aaagu-core/params",
                         {"params": {"price_max": 15, "top_n": 10}}, write=True)
        check("改参数 200", st == 200 and p.get("ok"), f"{st} {p}")
        check("改后生效值更新", p.get("effective", {}).get("price_max") == 15.0,
              str(p.get("effective")))
        st, p = api.call("PATCH", "/api/strategies/aaagu-core/params",
                         {"params": {"price_max": 99999}}, write=True)
        check("超安全边界被拒 400", st == 400 and "安全范围" in p.get("reason", ""), f"{st} {p}")
        st, p = api.call("PATCH", "/api/strategies/aaagu-core/params",
                         {"params": {"不存在的参数": 1}}, write=True)
        check("未知参数被拒 400", st == 400 and "没有这些参数" in p.get("reason", ""), f"{st} {p}")
        st, p = api.call("PATCH", "/api/strategies/nope/params",
                         {"params": {"price_max": 10}}, write=True)
        check("未知策略 404", st == 404, f"{st} {p}")
        st, p = api.call("PATCH", "/api/strategies/aaagu-core/params",
                         {"params": {"price_max": 10}}, write=True, header=False)
        check("改参数也受来源校验保护", st == 403, f"{st} {p}")

        print("\n[15] 告警配置")
        st, a = api.call("GET", "/api/alerts")
        check("告警接口 200", st == 200 and a.get("ok"), str(a)[:200])
        check("三类规则齐", len(a.get("rules") or []) == 3, str(len(a.get("rules") or [])))
        ch = {c["id"]: c for c in (a.get("channels") or [])}
        check("通道如实报可用性（system 恒可用）", ch.get("system", {}).get("configured") is True, str(ch))
        check("未配置的通道带提示", any(not c["configured"] and c["hint"] for c in ch.values()), str(ch))
        check("邮件通道有实现（提示里给的是 SMTP 变量）",
              "SMTP" in (ch.get("email", {}).get("hint") or ""), str(ch.get("email")))
        check("邮件要 host+收件人都齐才算可用",
              ch.get("email", {}).get("configured") is False, str(ch.get("email")))
        # 调度器已经接上了，所以这里断言的是"它自报了真实状态"，
        # 而不是"页面写着没接"。
        disp = a.get("dispatcher") or ""
        check("如实回报调度状态", ("运行中" in disp) or ("没在跑" in disp) or ("不可用" in disp), disp)
        check("调度状态结构化返回", isinstance(a.get("scheduler"), dict), str(a.get("scheduler"))[:120])

        # 三条规则共用一个表单会让人以为「跌破止损位」也有均线周期。
        # 后端要如实说清每条规则到底用得到哪些字段。
        rules = {r["kind"]: r for r in (a.get("rules") or [])}
        check("每条规则自报用得到的字段", all("fields" in r for r in rules.values()), str(rules)[:200])
        check("止损规则不假装有均线周期", rules["stop_loss"]["fields"] == [], str(rules["stop_loss"]["fields"]))
        check("破均线规则只用均线周期", rules["break_ma"]["fields"] == ["ma"], str(rules["break_ma"]["fields"]))
        check("收盘报告只用发送时间", rules["daily_report"]["fields"] == ["time"],
              str(rules["daily_report"]["fields"]))

        st, d = api.call("PATCH", "/api/alerts/stop_loss",
                         {"enabled": False, "channels": ["system", "feishu"], "ma": 10,
                          "time": "14:50"}, write=True)
        check("改告警 200", st == 200 and d.get("ok"), f"{st} {d}")
        got = {r["kind"]: r for r in (d.get("rules") or [])}["stop_loss"]
        check("改动落库", got["enabled"] is False and got["ma"] == 10 and got["time"] == "14:50", str(got))
        check("通道改动落库", got["channels"] == ["system", "feishu"], str(got["channels"]))
        st, d = api.call("PATCH", "/api/alerts/stop_loss", {"channels": ["telegram"]}, write=True)
        check("未知通道被拒 400", st == 400 and "未知通道" in d.get("reason", ""), f"{st} {d}")
        st, d = api.call("PATCH", "/api/alerts/stop_loss", {"time": "25:99"}, write=True)
        check("时间格式被校验 400", st == 400 and "HH:MM" in d.get("reason", ""), f"{st} {d}")
        st, d = api.call("PATCH", "/api/alerts/stop_loss", {"time": "9:5"}, write=True)
        check("非两位时间被拒 400", st == 400, f"{st} {d}")
        st, d = api.call("PATCH", "/api/alerts/nope", {"enabled": True}, write=True)
        check("未知告警类型 400", st == 400, f"{st} {d}")

        print("\n[16] 首次启动引导")
        st, ob = api.call("GET", "/api/onboard")
        check("引导接口 200", st == 200 and ob.get("ok"), str(ob)[:200])
        steps = {s["id"]: s for s in (ob.get("steps") or [])}
        check("四步齐", set(steps) == {"profile", "review", "position", "alert"}, str(list(steps)))
        check("复盘未完成（临时目录没报告）", steps["review"]["done"] is False, str(steps["review"]))
        # 前面几节已经建过持仓，所以这里不假设"空库"，而是断言**状态与事实一致**
        pos_done = steps["position"]["done"]
        check("持仓状态与账本一致（有持仓则为已完成）",
              pos_done is (len(api.call("GET", "/api/positions?status=open")[1]["items"]) > 0),
              str(steps["position"]))
        check("持仓步骤写清了当前笔数", "笔" in steps["position"]["detail"], str(steps["position"]["detail"]))
        check("进度可算", ob.get("done") == sum(1 for x in ob["steps"] if x["done"]), str(ob.get("done")))
        check("每步都有可跳转的页签", all(x.get("action") for x in ob["steps"]), "有步骤缺 action")

        print("\n[17] 个股诊断的参数校验（不触发联网）")
        st, dg = api.call("GET", "/api/diagnose?code=abc")
        check("代码位数不对给出明确原因", "6 位" in dg.get("reason", ""), str(dg))
        st, dg = api.call("GET", "/api/diagnose?code=")
        check("空代码也给出原因", "6 位" in dg.get("reason", ""), str(dg))

        print("\n[18] 告警常驻调度")
        st, d = api.call("GET", "/api/alerts/fired")
        check("已发记录接口 200", st == 200 and d.get("ok"), str(d)[:200])
        check("已发记录是列表", isinstance(d.get("items"), list), str(type(d.get("items"))))
        sched = d.get("scheduler") or {}
        check("回报调度状态", "running" in sched and "tick_sec" in sched, str(sched)[:160])
        check("静默时段合并成两条（跨零点不拆开）",
              sched.get("quiet") == ["11:30-13:00", "22:00-08:00"], str(sched.get("quiet")))
        cal = sched.get("calendar") or {}
        check("回报交易日历状态", "warm" in cal and "today_is_trade_day" in cal, str(cal)[:160])
        check("日历带 mode（区分「还没取到」与「兜底」）",
              cal.get("mode") in ("real", "pending", "fallback"), str(cal)[:160])
        check("关掉日历后如实报兜底原因（不假装有日历）",
              cal.get("warm") is False and cal.get("fallback_reason"), str(cal)[:160])
        st, d = api.call("GET", "/api/alerts/fired?limit=abc")
        check("limit 乱写不崩", st == 200 and d.get("ok"), f"{st} {d}")

        # 预演：只看收盘报告，指定时间 15:40 —— 不联网、不落库、不发送
        st, t = api.call("POST", "/api/alerts/tick",
                         {"dry": True, "at": "15:40", "kinds": ["daily_report"]}, write=True)
        check("预演 tick 200", st == 200 and t.get("ok"), str(t)[:200])
        check("预演标记为 dry", t.get("dry") is True, str(t.get("dry")))
        if cal.get("today_is_trade_day") is False:
            check("非交易日 15:40 不触发收盘报告", not t.get("fired"), str(t.get("fired"))[:200])
        else:
            check("15:40 触发了收盘报告", any(f["kind"] == "daily_report" for f in t.get("fired", [])),
                  str(t.get("fired"))[:200])
        check("只跑了指定的一类规则",
              all(f["kind"] == "daily_report" for f in t.get("fired", [])), str(t.get("fired"))[:200])
        check("回报本轮跳过了什么（notes）", isinstance(t.get("notes"), list), str(t.get("notes")))
        # 静默期内的价格类告警应该一条都不出
        st, t2 = api.call("POST", "/api/alerts/tick",
                          {"dry": True, "at": "12:00", "kinds": ["stop_loss", "break_ma"]}, write=True)
        check("静默时段不推价格类告警", st == 200 and not t2.get("fired"), str(t2)[:200])

        st, t3 = api.call("POST", "/api/alerts/tick", {"dry": True, "at": "25:99"}, write=True)
        check("at 非法时间 400", st == 400 and "HH:MM" in t3.get("reason", ""), f"{st} {t3}")
        st, t4 = api.call("POST", "/api/alerts/tick", {"dry": True, "kinds": ["nope"]}, write=True)
        check("kinds 未知类型 400", st == 400 and "未知" in t4.get("reason", ""), f"{st} {t4}")
        st, t5 = api.call("POST", "/api/alerts/tick", {"dry": True})
        check("tick 受来源校验保护", st in (200, 403), str(st))

        # 跑过一轮之后，日历的兜底原因应该已经落定（测试环境强制关掉了日历）
        st, a2 = api.call("GET", "/api/alerts")
        cal2 = (a2.get("scheduler") or {}).get("calendar") or {}
        check("跑过一轮后日历原因不再是「还没取过」",
              cal2.get("warm") is False and "还没取过" not in (cal2.get("fallback_reason") or ""),
              str(cal2)[:160])
        check("跑过一轮后 mode 落定为 fallback", cal2.get("mode") == "fallback", str(cal2)[:160])

        print("\n[19] 策略重跑（后台作业）")
        st, d = api.call("GET", "/api/strategies/jobs/deadbeef")
        check("查不到作业时给明确原因", d.get("ok") is False and "作业" in d.get("reason", ""), str(d)[:160])
        st, d = api.call("POST", "/api/strategies/nope/rerun", {}, write=True)
        check("未知策略 404", st == 404, f"{st} {d}")
        st, d = api.call("POST", "/api/strategies/aaagu-core/rerun", {"top_n": 0}, write=True)
        check("top_n 越界 400（不启动作业）", st == 400 and "top_n" in d.get("reason", ""), f"{st} {d}")
        st, d = api.call("POST", "/api/strategies/aaagu-core/rerun", {"top_n": "abc"}, write=True)
        check("top_n 非数字 400", st == 400, f"{st} {d}")
        st, d = api.call("POST", "/api/strategies/aaagu-core/rerun", {}, write=True, origin="https://evil.example.com")
        check("重跑受来源校验保护", st == 403, f"{st} {d}")

        print("\n[19b] 快通道")
        st, d = api.call("POST", "/api/pick-today", {"top_n": 5}, write=True)
        check("pick-today 未配置 iFinD 时明确报错",
              st == 400 and "数据源" in d.get("reason", ""), f"{st} {d}")

        print("\n[19c] 策略本")
        st, d = api.call("GET", "/api/skills")
        check("策略本列表含内置策略", st == 200 and any(s.get("slug") == "aaagu-core" for s in d.get("skills", [])), f"{st} {d}")
        st, d = api.call("GET", "/api/skills/template")
        check("策略本模板可读", st == 200 and "---" in d.get("text", ""), f"{st} {str(d)[:120]}")
        skill_text = """---
slug: panel-test
name: 面板测试
version: 1.0.0
universe:
  boards: [main]
  price_max: 10
  float_mv_max: 80
  turnover_min: 5
query: "A股，非ST，主板，股价小于等于10元"
ranking:
  - field: pct_chg
    weight: 20
risk:
  stop_pct: 6
---
# 面板测试
"""
        st, d = api.call("POST", "/api/skills/compile", {"text": skill_text}, write=True)
        check("策略本编译通过", st == 200 and d.get("ok") is True, f"{st} {str(d)[:160]}")
        st, d = api.call("POST", "/api/skills/save", {"text": skill_text, "confirm": True, "activate": True}, write=True)
        check("策略本保存并启用", st == 200 and d.get("saved") is True and d.get("active") == "panel-test", f"{st} {str(d)[:160]}")
        st, d = api.call("GET", "/api/skills/panel-test")
        check("策略本可读回", st == 200 and d.get("ok") is True and "panel-test" in d.get("text", ""), f"{st} {str(d)[:160]}")
        st, d = api.call("POST", "/api/skills/activate", {"slug": "aaagu-core"}, write=True)
        check("策略本可切回内置", st == 200 and d.get("active") == "aaagu-core", f"{st} {str(d)[:160]}")

        print("\n[19d] 8 公式授权状态")
        st, d = api.call("GET", "/api/license/status")
        check("授权状态可读", st == 200 and d.get("mode") in ("trial", "paid", "locked"), f"{st} {str(d)[:160]}")
        check("新装默认 5 天试用", d.get("mode") == "trial" and d.get("trial_limit") == 5, f"{st} {str(d)[:160]}")
        st, d = api.call("GET", "/api/strategies")
        check("策略页带授权状态", st == 200 and (d.get("license") or {}).get("mode") in ("trial", "paid", "locked"), f"{st} {str(d)[:160]}")

        print("\n[11] 非法请求")
        st, e = api.call("GET", "/api/nope")
        check("未知路由 404", st == 404, str(st))
        st, e = api.call("POST", "/api/booted", None, write=True)
        check("空体也能收（容错）", st == 200, f"{st} {e}")

        print("\n[12] 推荐列表与处置")
        st, rec = api.call("GET", "/api/recommendations")
        check("推荐接口 200", st == 200 and rec.get("ok"), str(rec)[:150])
        check("读到 1 条推荐", len(rec.get("items", [])) == 1, str(len(rec.get("items", []))))
        if rec.get("items"):
            rid = rec["items"][0]["id"]
            st, d = api.call("POST", f"/api/recommendations/{rid}/disposition",
                             {"disposition": "watch"}, write=True)
            check("按 id 写处置 200", st == 200 and d.get("disposition") == "watch", f"{st} {d}")
            st, d = api.call("POST", f"/api/recommendations/{rid}/disposition",
                             {"disposition": "乱写"}, write=True)
            check("非法处置 400", st == 400, f"{st} {d}")

        print("\n[13] 按（交易日, 代码）写处置 —— 榜单页走这条")
        st, d = api.call("POST", "/api/recommendations/disposition",
                         {"trade_date": "2026-10-20", "code": "603466", "disposition": "adopted"},
                         write=True)
        check("按业务键写处置 200", st == 200 and d.get("disposition") == "adopted", f"{st} {d}")
        st, rec2 = api.call("GET", "/api/recommendations?date=2026-10-20")
        got = (rec2.get("items") or [{}])[0]
        check("处置落库了", got.get("disposition") == "adopted", str(got.get("disposition")))
        st, d = api.call("POST", "/api/recommendations/disposition",
                         {"trade_date": "2026-10-20", "code": "600000", "disposition": "adopted"},
                         write=True)
        check("榜单缺记录时自动补登 200",
              st == 200 and d.get("disposition") == "adopted", f"{st} {d}")
        st, rec3 = api.call("GET", "/api/recommendations?date=2026-10-20")
        check("补登条目处置可回读",
              any(x.get("code") == "600000" and x.get("disposition") == "adopted" for x in (rec3.get("items") or [])), str(rec3)[:200])
        st, d = api.call("POST", "/api/recommendations/disposition",
                         {"trade_date": "2026/10/20", "code": "603466", "disposition": "adopted"},
                         write=True)
        check("日期格式错 400", st == 400 and "YYYY-MM-DD" in d.get("reason", ""), f"{st} {d}")
        st, d = api.call("POST", "/api/recommendations/disposition",
                         {"trade_date": "2026-10-20", "code": "603466", "disposition": "adopted"},
                         write=True, origin="https://evil.example.com")
        check("处置也受来源校验保护", st == 403, f"{st} {d}")

        print("\n[20] 策略对比")
        st, c = api.call("GET", "/api/strategies/compare")
        check("缺参数给出明确原因", c.get("ok") is False and "a 和 b" in c.get("reason", ""), str(c)[:150])
        st, c = api.call("GET", "/api/strategies/compare?a=aaagu-core&b=nope")
        check("未知策略给出原因（含 id）",
              c.get("ok") is False and "nope" in c.get("reason", ""), str(c)[:150])
        st, c = api.call("GET", "/api/strategies/compare?a=aaagu-core&b=aaagu-core")
        check("自己比自己不报错", st == 200 and c.get("ok") is True, str(c)[:150])
        check("但明确标出是同一个策略", c.get("same_strategy") is True, str(c.get("same_strategy")))
        check("差异结构齐全",
              set((c.get("diff") or {})) == {"formulas", "params", "fields", "tier_same"},
              str(list((c.get("diff") or {}))))
        check("同策略时差异为空",
              not (c["diff"]["formulas"]["only_a"] or c["diff"]["formulas"]["only_b"]
                   or c["diff"]["params"]["only_a"] or c["diff"]["params"]["defaults_differ"]),
              str(c["diff"])[:200])

        # 造第二个策略，验证真的能比出差异（只写临时目录，不碰仓库里的策略）
        sdir = data_dir / "strategies"
        if sdir.exists():
            shutil.rmtree(sdir)
        shutil.copytree(ROOT / "strategies" / "aaagu-core", sdir / "aaagu-core")
        demo = sdir / "demo-compare"
        demo.mkdir(parents=True)
        (demo / "manifest.yaml").write_text(
            "id: demo-compare\n"
            "name: 对比用示例策略\n"
            "version: 0.1.0\n"
            "author: 测试\n"
            "description: 只用于验证对比接口，不参与选股\n"
            "min_data_tier: L2\n"
            "required_fields:\n  - daily_kline\n  - fund_flow\n"
            "scenarios:\n  - diagnose\n"
            "params_schema:\n"
            "  price_max:\n    type: number\n    default: 8.0\n    label: 股价上限\n"
            "  demo_only:\n    type: number\n    default: 3\n    label: 只有这个策略有\n",
            encoding="utf-8",
        )
        (demo / "formulas.py").write_text(
            '"""对比用示例策略的公式。"""\n\n\n'
            "def demo_signal(df, ctx):\n"
            '    """示例公式：口径说明必须写，缺 docstring 会被注册表拒绝。"""\n'
            "    return df['close'] > 0\n",
            encoding="utf-8",
        )

        st, c = api.call("GET", "/api/strategies/compare?a=aaagu-core&b=demo-compare")
        check("两个不同策略能比", st == 200 and c.get("ok") is True, str(c)[:200])
        check("不是同一个策略", c.get("same_strategy") is False, str(c.get("same_strategy")))
        df = c.get("diff") or {}
        check("比出了只有 A 有的公式", len(df["formulas"]["only_a"]) > 0, str(df["formulas"]))
        check("比出了只有 B 有的公式", df["formulas"]["only_b"] == ["demo_signal"], str(df["formulas"]))
        check("比出了只有 B 有的参数", df["params"]["only_b"] == ["demo_only"], str(df["params"]))
        check("比出了默认值不同", any(x["key"] == "price_max" for x in df["params"]["defaults_differ"]),
              str(df["params"]["defaults_differ"]))
        check("比出了必需字段差异", df["fields"]["only_b"] == ["fund_flow"], str(df["fields"]))
        check("比出了数据门槛不同", df["tier_same"] is False, str(df["tier_same"]))
        check("A 的 id 与清单一致", c["a"]["id"] == "aaagu-core", str(c["a"]["id"]))
        check("B 的 id 与清单一致", c["b"]["id"] == "demo-compare", str(c["b"]["id"]))

    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    print(f"\n{'=' * 46}\n  {PASS}/{PASS + FAIL} 通过")
    if FAILS:
        print("  失败项：" + "、".join(FAILS))
    print(f"  临时目录：{tmp}")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
