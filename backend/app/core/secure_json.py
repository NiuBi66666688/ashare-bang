"""本地秘密字段加密（Windows DPAPI）。

只用于推送 webhook/token 等小配置；不把明文写进 SQLite/日志。
"""
from __future__ import annotations

import base64
import json
from typing import Any

_PREFIX = "dpapi:"


def encrypt_json(data: dict[str, Any]) -> str:
    from app.core.ifind_store import _protect
    raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
    return _PREFIX + base64.b64encode(_protect(raw)).decode("ascii")


def decrypt_json(text: str) -> dict[str, Any]:
    if not text:
        return {}
    if not text.startswith(_PREFIX):
        # 兼容 v0.1 明文通道配置；下次保存时自动加密
        try:
            value = json.loads(text)
            return value if isinstance(value, dict) else {}
        except (TypeError, json.JSONDecodeError):
            return {}
    from app.core.ifind_store import _unprotect
    raw = base64.b64decode(text[len(_PREFIX):].encode("ascii"))
    value = json.loads(_unprotect(raw).decode("utf-8"))
    return value if isinstance(value, dict) else {}


__all__ = ["encrypt_json", "decrypt_json"]
