#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""iFinD MCP 客户端 + DPAPI 凭证存储的离线测试。

不访问真实 iFinD 服务，不包含真实 token。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
sys.path.insert(0, str(BACKEND))

PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


class MockHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception:
            self.send_response(400)
            self.end_headers()
            return

        if self.headers.get("Authorization") != "test-token":
            self.send_response(401)
            self.end_headers()
            self.wfile.write(b'{"error":{"message":"bad token"}}')
            return

        method = payload.get("method")
        req_id = payload.get("id")

        if method == "initialize":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Mcp-Session-Id", "test-session")
            self.end_headers()
            self.wfile.write(json.dumps({
                "jsonrpc": "2.0", "id": req_id,
                "result": {"protocolVersion": "2025-03-26", "capabilities": {},
                           "serverInfo": {"name": "mock", "version": "1"}},
            }).encode("utf-8"))
            return

        if method == "notifications/initialized":
            self.send_response(200)
            self.end_headers()
            return

        if method == "tools/list":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({
                "jsonrpc": "2.0", "id": req_id,
                "result": {"tools": [
                    {"name": "search_stocks", "description": "智能选股"},
                    {"name": "stock_highfreq_quotes", "description": "高频行情"},
                ]},
            }).encode("utf-8"))
            return

        if method == "tools/call":
            params = payload.get("params") or {}
            name = params.get("name")
            args = params.get("arguments") or {}
            if name == "search_stocks":
                text = json.dumps({"items": [{"code": "600519.SH", "name": "贵州茅台"}],
                                   "query": args.get("query")}, ensure_ascii=False)
            elif name == "stock_highfreq_quotes":
                text = json.dumps({"items": [{"symbol": args.get("symbols"), "last": 1452}]},
                                  ensure_ascii=False)
            else:
                text = "unknown tool"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({
                "jsonrpc": "2.0", "id": req_id,
                "result": {"content": [{"type": "text", "text": text}], "isError": False},
            }, ensure_ascii=False).encode("utf-8"))
            return

        self.send_response(404)
        self.end_headers()


def main():
    global PASS
    server = ThreadingHTTPServer(("127.0.0.1", 0), MockHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    os.environ["IFIND_MCP_BASE_URL"] = f"http://127.0.0.1:{port}/ds-mcp-servers"
    # 必须在设置环境变量之后 import
    from app.datasource.ifind_mcp import IfindClient, IfindError
    from app.core.ifind_store import IfindCredentials

    print("[1] MCP 客户端")
    client = IfindClient(token="test-token", agent_name="A股帮")
    tools = client.list_tools("stock")
    check([t["name"] for t in tools] == ["search_stocks", "stock_highfreq_quotes"], "tools/list 解析")
    check(client._sessions.get("stock") == "test-session", "Mcp-Session-Id 保存")

    res = client.smart_select("市值小于100亿")
    check(res["ok"] is True, "智能选股 ok")
    check(res["parsed"]["items"][0]["code"] == "600519.SH", "智能选股返回解析")
    check(res["parsed"]["query"] == "市值小于100亿", "query 原样传给服务端")

    q = client.quotes("600519.SH", "最新价")
    check(q["ok"] is True and q["parsed"]["items"][0]["last"] == 1452, "实时行情解析")

    try:
        client.call("stock", "not_allowed", {})
    except IfindError:
        check(True, "未授权工具被拒绝")
    else:
        check(False, "未授权工具应被拒绝")

    print("[2] DPAPI 凭证")
    if os.name != "nt":
        print("  skip: 非 Windows，不测 DPAPI")
    else:
        tmp = Path(tempfile.gettempdir()) / "ashare_ifind_test.cred"
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass
        creds = IfindCredentials(tmp)
        check(creds.status()["configured"] is False, "初始未配置")
        creds.save("sk-test-1234567890", "A股帮")
        st = creds.status()
        check(st["configured"] is True, "保存后已配置")
        check(st["masked_token"].endswith("7890）"), "状态只显示尾号")
        check(creds.load()["token"] == "sk-test-1234567890", "DPAPI 解密还原")
        creds.clear()
        check(creds.status()["configured"] is False, "清除后未配置")
        try:
            tmp.unlink()
        except FileNotFoundError:
            pass

    server.shutdown()
    print(f"IFIND_MCP_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
