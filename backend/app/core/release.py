"""发布通道、灰度 bucket 与上线前自检。

灰度不是“随机看运气”：同一台机器必须稳定落在同一个 bucket，
否则用户会今天能升级、明天不能。bucket 由机器指纹哈希决定。

边界：这里只做**发布决策**，不下载/不替换二进制。
真正的 updater、签名校验、回滚在打包/发布流水线里接。
"""
from __future__ import annotations

import hashlib
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.license import PUBLIC_KEY_B64, machine_fingerprint

CHANNELS = ("stable", "beta", "canary")
DEFAULT_ROLLOUT = {"stable": 100, "beta": 25, "canary": 5}
PLACEHOLDER_KEY = "REPLACE_WITH_YOUR_ED25519_PUBLIC_KEY_BASE64"
ROOT = Path(__file__).resolve().parents[3]


def _env_int(name: str, default: int, lo: int = 0, hi: int = 100) -> int:
    raw = os.getenv(name)
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return min(hi, max(lo, int(str(raw).strip())))
    except ValueError:
        return default


def channel() -> str:
    raw = (os.getenv("ASHARE_CHANNEL") or "stable").strip().lower()
    return raw if raw in CHANNELS else "stable"


def rollout_percent(ch: str | None = None) -> int:
    ch = ch or channel()
    default = DEFAULT_ROLLOUT.get(ch, 0)
    return _env_int("ASHARE_ROLLOUT_PERCENT", default)


def bucket(fp: str | None = None) -> int:
    fp = fp or machine_fingerprint()
    raw = hashlib.sha256(("ashare-release|" + fp).encode("utf-8")).hexdigest()
    return int(raw[:8], 16) % 100


def eligible(fp: str | None = None, pct: int | None = None) -> bool:
    pct = rollout_percent() if pct is None else max(0, min(100, int(pct)))
    return bucket(fp) < pct


def parse_version(v: str) -> tuple[int, ...]:
    parts = [int(x) for x in re.findall(r"\d+", str(v or ""))[:4]]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts)


def is_newer(latest: str, current: str) -> bool:
    return parse_version(latest) > parse_version(current)


def status() -> dict[str, Any]:
    ch = channel()
    pct = rollout_percent(ch)
    b = bucket()
    latest = (os.getenv("ASHARE_LATEST_VERSION") or "").strip()
    update_url = (os.getenv("ASHARE_UPDATE_URL") or "").strip()
    available = bool(latest and is_newer(latest, settings.app_version) and b < pct)
    return {
        "ok": True,
        "channel": ch,
        "channel_valid": (os.getenv("ASHARE_CHANNEL") or "stable").strip().lower() in CHANNELS,
        "version": settings.app_version,
        "latest_version": latest,
        "rollout_percent": pct,
        "bucket": b,
        "eligible": b < pct,
        "update_available": available,
        "update_url": update_url,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }


def hardening_checks() -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    def add(cid: str, ok: bool, detail: str) -> None:
        checks.append({"id": cid, "ok": bool(ok), "detail": detail})

    add("public_key", PUBLIC_KEY_B64 != PLACEHOLDER_KEY, "license 公钥不能是占位符")
    add("version", settings.app_version not in ("", "0.0.0"), f"版本号：{settings.app_version}")
    add("channel", (os.getenv("ASHARE_CHANNEL") or "stable").lower() in CHANNELS,
        f"通道：{os.getenv('ASHARE_CHANNEL') or 'stable'}")

    priv = ROOT / "keys" / "ashare_private.pem"
    add("private_key_not_shipped", not (ROOT / "dist").is_dir() or not priv.is_file(),
        "私钥不能出现在 dist/ 打包产物里")
    add("private_key_ignored", not (ROOT / ".gitignore").is_file() or "keys/" in (ROOT / ".gitignore").read_text(encoding="utf-8", errors="ignore"),
        "keys/ 必须在 .gitignore 里")
    return checks


__all__ = [
    "CHANNELS", "DEFAULT_ROLLOUT", "channel", "rollout_percent", "bucket",
    "eligible", "status", "is_newer", "parse_version", "hardening_checks",
]
