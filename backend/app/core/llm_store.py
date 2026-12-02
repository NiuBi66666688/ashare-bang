"""多 provider 的大模型本机配置（DPAPI）。

支持智谱、千问、腾讯混元、任意 OpenAI-compatible 端点。
旧版单 provider 文件会自动迁移，不丢配置。
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.config import APP_DIR
from app.core.ifind_store import _mask, _protect, _unprotect

DEFAULT_LLM_PATH = APP_DIR / "llm.cred"


class LLMCredentials:
    def __init__(self, path: Path | None = None) -> None:
        self.path = Path(path) if path else DEFAULT_LLM_PATH

    def _read(self) -> dict[str, Any]:
        if not self.path.is_file():
            return {"version": 2, "active_id": "", "providers": []}
        try:
            data = json.loads(_unprotect(self.path.read_bytes()).decode("utf-8"))
        except Exception:
            return {"version": 2, "active_id": "", "providers": []}
        if not isinstance(data, dict):
            return {"version": 2, "active_id": "", "providers": []}
        providers = data.get("providers")
        if isinstance(providers, list):
            return data
        # v1 单 provider 迁移
        if str(data.get("api_key") or "").strip():
            item = {
                "id": "default", "name": data.get("provider") or "OpenAI-compatible",
                "provider": data.get("provider") or "openai-compatible",
                "base_url": data.get("base_url") or "", "model": data.get("model") or "",
                "api_key": data.get("api_key") or "", "updated_at": data.get("updated_at") or "",
            }
            return {"version": 2, "active_id": "default", "providers": [item]}
        return {"version": 2, "active_id": "", "providers": []}

    def _write(self, data: dict[str, Any]) -> None:
        encrypted = _protect(json.dumps(data, ensure_ascii=False).encode("utf-8"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_bytes(encrypted)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.path)

    def load(self) -> dict[str, Any] | None:
        data = self._read()
        providers = data.get("providers") or []
        if not providers:
            return None
        active = data.get("active_id") or providers[0].get("id")
        item = next((p for p in providers if p.get("id") == active), providers[0])
        return dict(item)

    def save(self, data: dict[str, Any]) -> str:
        key = str(data.get("api_key") or "").strip()
        if not key:
            raise ValueError("API Key 不能为空")
        doc = self._read()
        pid = str(data.get("id") or "").strip()
        if not pid:
            # 以 provider+base_url+model 生成稳定 id，避免重复
            import hashlib
            raw = f"{data.get('provider')}|{data.get('base_url')}|{data.get('model')}"
            pid = "llm_" + hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]
        item = {
            "id": pid, "name": str(data.get("name") or data.get("provider") or "OpenAI-compatible")[:80],
            "provider": str(data.get("provider") or "openai-compatible"),
            "base_url": str(data.get("base_url") or "").rstrip("/"),
            "model": str(data.get("model") or "").strip(),
            "api_key": key,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        providers = [p for p in (doc.get("providers") or []) if p.get("id") != pid]
        providers.append(item)
        doc = {"version": 2, "active_id": pid, "providers": providers}
        self._write(doc)
        return pid

    def set_active(self, pid: str) -> None:
        doc = self._read()
        if not any(p.get("id") == pid for p in doc.get("providers") or []):
            raise ValueError("没有这个模型配置")
        doc["active_id"] = pid
        self._write(doc)

    def delete(self, pid: str) -> None:
        doc = self._read()
        providers = [p for p in (doc.get("providers") or []) if p.get("id") != pid]
        if len(providers) == len(doc.get("providers") or []):
            raise ValueError("没有这个模型配置")
        active = doc.get("active_id")
        if active == pid:
            active = providers[0]["id"] if providers else ""
        self._write({"version": 2, "active_id": active, "providers": providers})

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass

    def status(self) -> dict[str, Any]:
        doc = self._read()
        providers = []
        for p in doc.get("providers") or []:
            providers.append({
                "id": p.get("id"), "name": p.get("name") or "", "provider": p.get("provider") or "",
                "base_url": p.get("base_url") or "", "model": p.get("model") or "",
                "masked_key": _mask(str(p.get("api_key") or "")), "updated_at": p.get("updated_at") or "",
            })
        active_id = doc.get("active_id") or ""
        active = next((p for p in providers if p["id"] == active_id), providers[0] if providers else None)
        if not active:
            return {"configured": False, "provider": "", "base_url": "", "model": "", "masked_key": "",
                    "updated_at": "", "active_id": "", "providers": []}
        return {
            "configured": True, "provider": active["provider"], "base_url": active["base_url"],
            "model": active["model"], "masked_key": active["masked_key"],
            "updated_at": active["updated_at"], "active_id": active["id"], "providers": providers,
        }


__all__ = ["LLMCredentials", "DEFAULT_LLM_PATH"]
