"""iFinD MCP 远程服务客户端（HTTP JSON-RPC）。

不依赖官方 SDK：协议是标准的 MCP HTTP transport：
  initialize -> Mcp-Session-Id -> notifications/initialized -> tools/list -> tools/call

安全边界：
- token 只从 IfindCredentials（DPAPI）读取，或由调用方在内存中显式传入；
- 不写日志、不回显 token；
- 只允许调用 SERVERS 白名单里的服务，工具名必须先通过 tools/list 校验；
- 默认并发 2（免费版上限），可用 IFIND_MCP_CONCURRENCY 调整。
"""
from __future__ import annotations

import json
import math
import os
import threading
from typing import Any

import requests

from app.core.ifind_store import IfindCredentials

BASE_URL = (os.getenv("IFIND_MCP_BASE_URL") or "https://api-mcp.51ifind.com:8643/ds-mcp-servers").rstrip("/")
SERVERS: dict[str, str] = {
    "stock": f"{BASE_URL}/hexin-ifind-ds-stock-mcp",
    "fund": f"{BASE_URL}/hexin-ifind-ds-fund-mcp",
    "edb": f"{BASE_URL}/hexin-ifind-ds-edb-mcp",
    "news": f"{BASE_URL}/hexin-ifind-ds-news-mcp",
    "bond": f"{BASE_URL}/hexin-ifind-ds-bond-mcp",
    "global_stock": f"{BASE_URL}/hexin-ifind-ds-global-stock-mcp",
    "index": f"{BASE_URL}/hexin-ifind-ds-index-mcp",
    "future": f"{BASE_URL}/hexin-ifind-ds-futures-mcp",
    "enterprise": f"{BASE_URL}/kuaicha-enterprise-mcp",
    "law": f"{BASE_URL}/hexin-law-mcp",
}
SERVER_LABELS: dict[str, str] = {
    "stock": "A股",
    "fund": "基金",
    "edb": "宏观/行业",
    "news": "新闻公告",
    "bond": "债券",
    "global_stock": "港美股",
    "index": "指数板块",
    "future": "期货期权",
    "enterprise": "工商企业",
    "law": "法律",
}
DEFAULT_AGENT_NAME = "AshareBang"
PROTOCOL_VERSION = "2025-03-26"

# 免费版 2、个人版 5、企业版 10。默认按最保守的 2 限流。
_MAX_CONCURRENCY = max(1, int(os.getenv("IFIND_MCP_CONCURRENCY", "2")))


BLOCKED_KEYS = {"__proto__", "prototype", "constructor"}


def _validate_params(params: Any) -> None:
    if not isinstance(params, dict):
        raise IfindError("params 必须是 JSON 对象")

    def walk(value: Any) -> None:
        if value is None:
            return
        if isinstance(value, list):
            for item in value:
                walk(item)
            return
        if isinstance(value, dict):
            for key, item in value.items():
                if key in BLOCKED_KEYS:
                    raise IfindError("params 包含被禁止的字段")
                walk(item)
            return
        if isinstance(value, float) and not math.isfinite(value):
            raise IfindError("params 包含非法数字")
        if not isinstance(value, (str, int, float, bool)):
            raise IfindError("params 包含不支持的值类型")

    walk(params)
    try:
        json.dumps(params, allow_nan=False)
    except ValueError as e:
        raise IfindError("params 不是有效 JSON") from e


class IfindError(RuntimeError):
    """iFinD MCP 调用失败。message 可以直接给用户看，不含 token。"""

    def __init__(self, message: str, *, status_code: int | None = None, code: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


class IfindClient:
    def __init__(
        self,
        token: str | None = None,
        agent_name: str | None = None,
        *,
        credentials: IfindCredentials | None = None,
        timeout: int = 60,
    ) -> None:
        self.credentials = credentials or IfindCredentials()
        data = self.credentials.load() if token is None else None
        self.token = (token or (data or {}).get("token") or "").strip()
        raw_agent = (
            agent_name
            or (data or {}).get("agent_name")
            or DEFAULT_AGENT_NAME
        ).strip() or DEFAULT_AGENT_NAME
        # HTTP header 只能是 latin-1；中文 agent_name 会被 requests 拒绝。
        self.agent_name = "".join(
            ch for ch in raw_agent if 32 <= ord(ch) < 127
        ).strip() or DEFAULT_AGENT_NAME
        self.timeout = timeout
        self._sessions: dict[str, str] = {}
        self._req_ids: dict[str, int] = {}
        self._tool_sets: dict[str, set[str]] = {}
        self._tools_raw: dict[str, list[dict[str, Any]]] = {}
        self._lock = threading.RLock()
        self._sem = threading.BoundedSemaphore(_MAX_CONCURRENCY)
        self._http = requests.Session()
        self._http.trust_env = False

    # ---------- 状态 ----------
    @property
    def configured(self) -> bool:
        return bool(self.token)

    def status(self) -> dict[str, Any]:
        st = self.credentials.status()
        st["server_types"] = [
            {"id": k, "label": SERVER_LABELS.get(k, k)} for k in SERVERS
        ]
        st["configured"] = bool(self.token)
        return st

    def reset(self) -> None:
        with self._lock:
            self._sessions.clear()
            self._req_ids.clear()
            self._tool_sets.clear()
            self._tools_raw.clear()

    # ---------- HTTP ----------
    def _headers(self, server_type: str) -> dict[str, str]:
        if not self.token:
            raise IfindError("未配置 iFinD MCP 密钥，请先在「数据源」页配置")
        h = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "Authorization": self.token,
            "User-Agent": self.agent_name,
        }
        sid = self._sessions.get(server_type)
        if sid:
            h["Mcp-Session-Id"] = sid
        return h

    def _next_id(self, server_type: str) -> int:
        with self._lock:
            self._req_ids[server_type] = self._req_ids.get(server_type, 0) + 1
            return self._req_ids[server_type]

    def _post(self, server_type: str, payload: dict[str, Any], timeout: int | None = None):
        url = SERVERS.get(server_type)
        if not url:
            raise IfindError(f"未知服务类型：{server_type}")
        try:
            with self._sem:
                resp = self._http.post(
                    url,
                    json=payload,
                    headers=self._headers(server_type),
                    timeout=timeout or self.timeout,
                )
        except requests.RequestException as e:
            raise IfindError(f"连接 iFinD MCP 失败：{type(e).__name__}") from e

        data: Any = None
        if resp.text.strip():
            try:
                data = resp.json()
            except ValueError:
                data = resp.text
        if resp.status_code in (401, 403):
            raise IfindError(
                "iFinD 密钥无效或没有该服务权限（HTTP %s）" % resp.status_code,
                status_code=resp.status_code,
            )
        if resp.status_code >= 400:
            raise IfindError(
                f"iFinD MCP HTTP {resp.status_code}",
                status_code=resp.status_code,
            )
        return resp, data

    # ---------- MCP 生命周期 ----------
    def _ensure_session(self, server_type: str) -> None:
        if server_type in self._sessions:
            return
        with self._lock:
            if server_type in self._sessions:
                return
            payload = {
                "jsonrpc": "2.0",
                "id": self._next_id(server_type),
                "method": "initialize",
                "params": {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "ashare-bang", "version": "0.1.0"},
                },
            }
            resp, data = self._post(server_type, payload, timeout=30)
            sid = resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id")
            if not sid:
                raise IfindError("iFinD MCP initialize 未返回 Mcp-Session-Id")
            self._sessions[server_type] = sid
            # notification 没有 id，失败不影响后续调用
            try:
                self._post(
                    server_type,
                    {"jsonrpc": "2.0", "method": "notifications/initialized"},
                    timeout=10,
                )
            except IfindError:
                pass

    def _jsonrpc(self, server_type: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self._ensure_session(server_type)
        payload = {
            "jsonrpc": "2.0",
            "id": self._next_id(server_type),
            "method": method,
            "params": params,
        }
        _resp, data = self._post(server_type, payload)
        if not isinstance(data, dict):
            raise IfindError(f"iFinD MCP 返回非 JSON：{str(data)[:200]}")
        if "error" in data:
            err = data.get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise IfindError(f"iFinD MCP 错误：{msg}", code=err.get("code") if isinstance(err, dict) else None)
        result = data.get("result")
        if not isinstance(result, dict):
            raise IfindError("iFinD MCP 返回缺少 result")
        return result

    # ---------- 工具 ----------
    def list_tools(self, server_type: str) -> list[dict[str, Any]]:
        if server_type not in SERVERS:
            raise IfindError(f"未知服务类型：{server_type}")
        with self._lock:
            if server_type in self._tools_raw:
                return self._tools_raw[server_type]
        result = self._jsonrpc(server_type, "tools/list", {})
        tools = result.get("tools")
        if not isinstance(tools, list):
            raise IfindError("iFinD MCP tools/list 返回格式不正确")
        clean = [t for t in tools if isinstance(t, dict) and isinstance(t.get("name"), str)]
        with self._lock:
            self._tools_raw[server_type] = clean
            self._tool_sets[server_type] = {str(t["name"]) for t in clean}
        return clean

    def call(self, server_type: str, tool_name: str, params: dict[str, Any]) -> dict[str, Any]:
        _validate_params(params)
        if server_type not in SERVERS:
            raise IfindError(f"未知服务类型：{server_type}")
        # 强制先拿 tools/list，避免拼错工具名或调用未授权工具
        self.list_tools(server_type)
        allowed = self._tool_sets.get(server_type, set())
        if tool_name not in allowed:
            raise IfindError(f"当前账号没有工具「{tool_name}」，或工具名不对")

        result = self._jsonrpc(
            server_type,
            "tools/call",
            {"name": tool_name, "arguments": params},
        )
        content = result.get("content")
        texts: list[str] = []
        if isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    texts.append(str(item.get("text") or ""))
        text = "\n".join(t for t in texts if t)
        parsed: Any = None
        if text.strip():
            try:
                parsed = json.loads(text)
            except ValueError:
                parsed = None
        is_error = bool(result.get("isError"))
        out: dict[str, Any] = {
            "ok": not is_error,
            "server_type": server_type,
            "tool": tool_name,
            "text": text,
            "parsed": parsed,
        }
        if is_error:
            out["reason"] = text or "iFinD 工具返回错误"
        return out

    # ---------- 业务快捷方法 ----------
    def test(self) -> dict[str, Any]:
        tools = self.list_tools("stock")
        return {
            "ok": True,
            "server_type": "stock",
            "tool_count": len(tools),
            "tools": [str(t.get("name")) for t in tools],
        }

    def smart_select(self, query: str, searchtype: str = "stock") -> dict[str, Any]:
        query = (query or "").strip()
        if not query:
            raise IfindError("选股条件不能为空")
        # iFinD 股票服务的智能选股工具；searchtype 由服务端/工具决定，保留参数以便后续扩展
        return self.call("stock", "search_stocks", {"query": query})

    def quotes(
        self,
        symbols: str,
        indicators: str,
        data_mode: str = "real_time",
        interval: int | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "symbols": symbols,
            "indicators": indicators,
            "data_mode": data_mode,
        }
        if interval is not None:
            params["interval"] = interval
        return self.call("stock", "stock_highfreq_quotes", params)

    def stock_query(self, tool_name: str, query: str) -> dict[str, Any]:
        return self.call("stock", tool_name, {"query": query})


_CACHE_LOCK = threading.Lock()
_CACHED_CLIENT: IfindClient | None = None
_CACHED_KEY: tuple[str, str] | None = None


def get_client(
    *,
    credentials: IfindCredentials | None = None,
    token: str | None = None,
    agent_name: str | None = None,
) -> IfindClient:
    """进程级复用客户端：避免每次工具调用都重新 initialize + tools/list。

    只缓存“已保存的凭证”对应的客户端；配置页做一次性测试时直接用
    IfindClient(...)，不要走这里。
    """
    global _CACHED_CLIENT, _CACHED_KEY
    creds = credentials or IfindCredentials()
    data = creds.load() if token is None else None
    tok = (token or (data or {}).get("token") or "").strip()
    agent = (agent_name or (data or {}).get("agent_name") or DEFAULT_AGENT_NAME).strip() or DEFAULT_AGENT_NAME
    key = (tok, agent)
    with _CACHE_LOCK:
        if _CACHED_CLIENT is not None and _CACHED_KEY == key:
            return _CACHED_CLIENT
        client = IfindClient(
            token=tok or None,
            agent_name=agent,
            credentials=creds,
        )
        _CACHED_CLIENT = client
        _CACHED_KEY = key
        return client


def reset_client() -> None:
    global _CACHED_CLIENT, _CACHED_KEY
    with _CACHE_LOCK:
        _CACHED_CLIENT = None
        _CACHED_KEY = None


__all__ = ["IfindClient", "IfindError", "SERVERS", "SERVER_LABELS", "get_client", "reset_client"]
