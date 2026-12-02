"""引擎自检：直接以 MCP 客户端身份连上 mcp_server.py，逐个验证 15 个工具。

为什么需要它：
  DSH 里"工具没出现"和"引擎没数据"是两种完全不同的故障，但界面上看起来一样。
  这个脚本绕过 DSH，直接对引擎做协议级体检，把问题定位到具体一层。

用法：
    python tools/check_engine.py            # 全部检查
    python tools/check_engine.py --quick    # 只查协议与工具列表，不跑选股

退出码：0 全过；1 有失败。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "engine" / "mcp_server.py"

PY_CANDIDATES = [
    os.environ.get("ASHARE_PYTHON", ""),
    str(Path.home() / "AppData" / "Local" / "Programs" / "Python" / "Python314" / "python.exe"),
    sys.executable,
]


def say(msg: str = "") -> None:
    print(msg, flush=True)


def pick_python() -> str:
    for c in PY_CANDIDATES:
        if not c:
            continue
        p = Path(c)
        if p.is_absolute() and p.exists():
            return str(p)
        if not p.is_absolute():
            return c
    return sys.executable


class McpClient:
    """最小的 stdio MCP 客户端：一行一条 JSON，够用即可。"""

    def __init__(self, python: str, entry: Path) -> None:
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        self.proc = subprocess.Popen(
            [python, str(entry)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=env,
        )
        self._id = 0

    def call(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        req = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            req["params"] = params
        assert self.proc.stdin and self.proc.stdout
        self.proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            err = ""
            if self.proc.stderr:
                err = self.proc.stderr.read()[:800]
            raise RuntimeError(f"引擎无响应（{method}）。stderr:\n{err}")
        return json.loads(line)

    def close(self) -> None:
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self.proc.kill()


def tool_text(resp: dict) -> str:
    """把 tools/call 的返回拼成文本。"""
    result = resp.get("result") or {}
    parts = []
    for c in result.get("content") or []:
        if c.get("type") == "text":
            parts.append(c.get("text") or "")
    return "\n".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description="A股帮 引擎自检")
    ap.add_argument("--quick", action="store_true", help="只查协议与工具列表")
    args = ap.parse_args()

    ok = 0
    fail = 0

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal ok, fail
        if cond:
            ok += 1
            say(f"  [OK ] {name}")
        else:
            fail += 1
            say(f"  [ERR] {name}  {detail}")

    if not ENTRY.exists():
        say(f"[错误] 找不到引擎入口：{ENTRY}")
        return 1

    py = pick_python()
    say("=== A股帮 引擎自检 ===")
    say(f"  入口  : {ENTRY}")
    say(f"  Python: {py}")
    say(f"  数据  : {os.environ.get('ASHARE_DATA_DIR') or '(默认 %LOCALAPPDATA%\\AShareBang)'}")
    say("")

    client = McpClient(py, ENTRY)
    try:
        # ---- 1. 协议 ----
        say("[1] MCP 协议")
        r = client.call("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "ashare-check", "version": "0.3.0"},
        })
        info = (r.get("result") or {}).get("serverInfo") or {}
        check("initialize 成功", bool(info), json.dumps(r, ensure_ascii=False)[:200])
        check("serverInfo.name = ashare-engine", info.get("name") == "ashare-engine", str(info))
        say(f"       版本 {info.get('version')}")

        # ---- 2. 工具清单 ----
        say("[2] 工具清单")
        r = client.call("tools/list")
        tools = (r.get("result") or {}).get("tools") or []
        names = [t["name"] for t in tools]
        expect = [
            "ashare_review", "ashare_diagnose", "ashare_portfolio",
            "ashare_stop_loss", "ashare_strategy", "ashare_alert",
            "ashare_release", "ashare_backtest", "ashare_skill", "ashare_pick_today",
            "ashare_ifind_status", "ashare_ifind_tools", "ashare_ifind_smart_select",
            "ashare_ifind_quote", "ashare_ifind_call",
        ]
        check(f"共 {len(expect)} 个工具", len(tools) == len(expect), f"实际 {len(tools)}")
        for e in expect:
            check(f"  {e}", e in names, str(names))
        for t in tools:
            has_schema = isinstance(t.get("inputSchema"), dict)
            check(f"  {t['name']} 有 inputSchema", has_schema)

        # ---- 3. 轻量调用（不需要联网）----
        say("[3] 轻量调用（本地，不联网）")
        r = client.call("tools/call", {"name": "ashare_strategy", "arguments": {"action": "list"}})
        txt = tool_text(r)
        check("ashare_strategy(list) 返回 JSON", txt.strip().startswith("{"), txt[:200])
        try:
            data = json.loads(txt)
            check("策略列表含 aaagu-core",
                  any("aaagu" in str(s) for s in json.dumps(data, ensure_ascii=False).split(",")),
                  txt[:200])
        except json.JSONDecodeError:
            check("返回可解析", False, txt[:200])

        r = client.call("tools/call", {"name": "ashare_portfolio", "arguments": {}})
        txt = tool_text(r)
        check("ashare_portfolio 可用", txt.strip().startswith("{"), txt[:200])

        r = client.call("tools/call", {"name": "ashare_ifind_status", "arguments": {}})
        txt = tool_text(r)
        check("ashare_ifind_status 可用", '"configured"' in txt, txt[:200])

        r = client.call("tools/call", {"name": "ashare_release", "arguments": {}})
        txt = tool_text(r)
        check("ashare_release 可用", '"channel"' in txt and '"version"' in txt, txt[:200])

        r = client.call("tools/call", {"name": "ashare_skill", "arguments": {"action": "list"}})
        txt = tool_text(r)
        check("ashare_skill(list) 返回 JSON", '"skills"' in txt and '"active"' in txt, txt[:200])

        r = client.call("tools/call", {"name": "ashare_backtest", "arguments": {
            "bars": [
                {"date": "2026-01-05", "open": 10, "high": 10.2, "low": 9.8, "close": 10},
                {"date": "2026-01-06", "open": 10, "high": 10.5, "low": 9.9, "close": 10.4},
            ],
            "signals": ["2026-01-05"],
        }})
        txt = tool_text(r)
        check("ashare_backtest 可用", '"metrics"' in txt and '"trades"' in txt, txt[:200])

        r = client.call("tools/call", {
            "name": "ashare_strategy",
            "arguments": {"action": "params", "strategy": "aaagu-core"},
        })
        txt = tool_text(r)
        check("ashare_strategy(params) 返回参数", '"defaults"' in txt or '"effective"' in txt, txt[:200])

        # ---- 4. 重活：真实选股（会联网 + 可能建库）----
        if not args.quick:
            say("[4] 真实复盘（会联网，首次建库可能数分钟）")
            say("       提示：如需跳过，加 --quick")
            r = client.call("tools/call", {
                "name": "ashare_review",
                "arguments": {"top_n": 5},
            })
            txt = tool_text(r)
            try:
                data = json.loads(txt)
                picks = data.get("picks") or data.get("top") or data.get("rows") or []
                check("ashare_review 返回榜单", bool(picks), txt[:400])
                if picks:
                    say(f"       取到 {len(picks)} 只，示例：{json.dumps(picks[0], ensure_ascii=False)[:180]}")
            except json.JSONDecodeError:
                check("ashare_review 返回可解析", False, txt[:400])

    except Exception as e:  # noqa: BLE001
        say(f"\n[错误] {type(e).__name__}: {e}")
        fail += 1
    finally:
        client.close()

    say("")
    say("=" * 52)
    say(f"通过 {ok} / {ok + fail}")
    say("=" * 52)
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
