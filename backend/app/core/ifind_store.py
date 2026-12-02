"""iFinD MCP 凭证的本地安全存储（Windows DPAPI）。

设计约束：
- 明文 token 不落盘、不进日志、不进 Git；
- 用当前 Windows 用户的 DPAPI 加密，换用户/换机器解不开；
- 文件只保存密文 + 非敏感元数据（agent_name、更新时间）；
- 对外只返回“是否已配置”和尾号，不返回完整 token。

非 Windows 直接拒绝，不做“base64 当加密”的假安全。
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.config import APP_DIR

DEFAULT_CRED_PATH = APP_DIR / "ifind.cred"


class CredentialError(RuntimeError):
    """凭证读写失败。"""


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _blob(data: bytes) -> tuple[_DataBlob, ctypes.Array]:
    buf = ctypes.create_string_buffer(data, len(data))
    return _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


def _crypt32():
    if os.name != "nt":
        raise CredentialError("iFinD 凭证存储依赖 Windows DPAPI，当前系统不支持")
    return ctypes.windll.crypt32


def _protect(data: bytes) -> bytes:
    crypt32 = _crypt32()
    in_blob, _in_buf = _blob(data)
    out_blob = _DataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)
    )
    if not ok:
        raise CredentialError(f"CryptProtectData 失败：{ctypes.WinError()}")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)


def _unprotect(data: bytes) -> bytes:
    crypt32 = _crypt32()
    in_blob, _in_buf = _blob(data)
    out_blob = _DataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, None, None, None, 0, ctypes.byref(out_blob)
    )
    if not ok:
        raise CredentialError(f"CryptUnprotectData 失败：{ctypes.WinError()}")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out_blob.pbData)


def _mask(token: str) -> str:
    token = (token or "").strip()
    if not token:
        return ""
    if len(token) <= 8:
        return "已配置"
    return f"已配置（尾号 {token[-4:]}）"


class IfindCredentials:
    """一个 iFinD MCP 密钥的本地加密存储。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_CRED_PATH

    def load(self) -> dict[str, Any] | None:
        """读取并解密；不存在/损坏返回 None（损坏不抛，避免面板白屏）。"""
        if not self.path.is_file():
            return None
        try:
            raw = _unprotect(self.path.read_bytes())
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return None
        if not isinstance(data, dict) or not str(data.get("token") or "").strip():
            return None
        return data

    def save(self, token: str, agent_name: str = "A股帮") -> None:
        token = (token or "").strip()
        if not token:
            raise ValueError("token 不能为空")
        payload = {
            "version": 1,
            "token": token,
            "agent_name": (agent_name or "A股帮").strip() or "A股帮",
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        encrypted = _protect(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_bytes(encrypted)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def status(self) -> dict[str, Any]:
        data = self.load()
        if not data:
            return {
                "configured": False,
                "agent_name": "A股帮",
                "masked_token": "",
                "updated_at": "",
            }
        return {
            "configured": True,
            "agent_name": data.get("agent_name") or "A股帮",
            "masked_token": _mask(str(data.get("token") or "")),
            "updated_at": data.get("updated_at") or "",
        }


__all__ = ["IfindCredentials", "CredentialError", "DEFAULT_CRED_PATH"]
