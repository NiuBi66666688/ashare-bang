"""付费 8 公式的试用 / 授权状态。

规则（见 docs/A股帮-最终产品方案-v1.0.md）：
- 客户自己的 skill.md：免费，不计试用；
- 平台内置 aaagu-core（8 公式）：5 个交易日试用，之后锁定；
- ¥588 一次性买断：1 台机器，当前版本永久 + 1 年更新（license 可带 expires_at）；
- 状态文件用 HMAC（机器指纹派生密钥）防手改；license 用 Ed25519 验签。

诚实边界：本地状态只能防“随手改”，不能防有能力的破解者。
真正的强保护仍是服务端执行/加密策略包；这里先把产品门禁做对。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from datetime import date
from pathlib import Path
from typing import Any, Callable

from app.core.config import APP_DIR
from app.core.license import (
    PUBLIC_KEY_B64,
    License,
    LicenseError,
    load_license,
    machine_fingerprint,
    verify_license,
)
from app.core.edition import is_personal
from app.core.trading_calendar import is_trading_day

TRIAL_LIMIT = 5
PAID_STRATEGIES: tuple[str, ...] = ("aaagu-core",)
DEFAULT_STATE = APP_DIR / "entitlement.json"
DEFAULT_LICENSE = APP_DIR / "license.json"
LICENSE_CANDIDATES = ("license.json", "license.dshl", "license.txt")


def _state_key() -> bytes:
    return hashlib.sha256(
        ("ashare-entitlement|" + machine_fingerprint()).encode("utf-8")
    ).digest()


def _sign(body: dict[str, Any]) -> str:
    raw = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hmac.new(_state_key(), raw, hashlib.sha256).hexdigest()


class Entitlement:
    def __init__(
        self,
        state_path: Path | None = None,
        license_path: Path | None = None,
        public_key_b64: str | None = None,
        trading_day_fn: Callable[[date], bool] | None = None,
    ) -> None:
        self.state_path = Path(state_path) if state_path else DEFAULT_STATE
        self.license_path = Path(license_path) if license_path else None
        self.public_key_b64 = public_key_b64 or PUBLIC_KEY_B64
        self._is_trading = trading_day_fn or is_trading_day
        self.tampered = False
        self._state = self._load_state()
        self.license_error = ""
        self.license = self._load_license()

    # ---------- 状态文件 ----------
    def _load_state(self) -> dict[str, Any]:
        if not self.state_path.is_file():
            return {"trial_days_used": []}
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            body = raw.get("body") or {}
            sig = str(raw.get("sig") or "")
            if not isinstance(body, dict) or not hmac.compare_digest(sig, _sign(body)):
                self.tampered = True
                return {"trial_days_used": []}
            days = body.get("trial_days_used") or []
            if not isinstance(days, list):
                days = []
            clean = []
            for d in days:
                try:
                    clean.append(date.fromisoformat(str(d)).isoformat())
                except ValueError:
                    continue
            return {"trial_days_used": sorted(set(clean))}
        except (OSError, json.JSONDecodeError):
            self.tampered = True
            return {"trial_days_used": []}

    def _save_state(self) -> None:
        body = {"trial_days_used": sorted(set(self._state.get("trial_days_used") or []))}
        payload = {"body": body, "sig": _sign(body)}
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, self.state_path)

    # ---------- license ----------
    def _license_paths(self) -> list[Path]:
        if self.license_path:
            return [self.license_path]
        return [APP_DIR / name for name in LICENSE_CANDIDATES]

    def _load_license(self) -> License | None:
        for p in self._license_paths():
            if not p.is_file():
                continue
            try:
                lic = load_license(p, self.public_key_b64)
            except LicenseError as e:
                self.license_error = str(e)
                continue
            if lic:
                return lic
        return None

    def _paid(self) -> bool:
        lic = self.license
        return bool(
            lic
            and not lic.expired()
            and lic.machine_ok()
            and lic.can_use("aaagu-core")
        )

    @property
    def trial_days_used(self) -> list[str]:
        return list(self._state.get("trial_days_used") or [])

    def status(self) -> dict[str, Any]:
        if is_personal():
            return {
                "mode": "owner",
                "activated": True,
                "trial_limit": 0,
                "trial_used": 0,
                "trial_remaining": 0,
                "trial_days_used": [],
                "license_id": "PERSONAL",
                "plan": "personal",
                "expires": "",
                "license_error": "",
                "tampered": False,
                "reason": "全能个人版 · 全功能已解锁",
                "price_cny": 0,
                "edition": "personal",
            }
        used = len(self.trial_days_used)
        paid = self._paid()
        if paid:
            mode = "paid"
            reason = "已解锁 8 公式"
        elif used < TRIAL_LIMIT:
            mode = "trial"
            reason = f"试用中：已用 {used}/{TRIAL_LIMIT} 个交易日"
        else:
            mode = "locked"
            reason = "试用已结束；¥588 解锁 8 公式"
        lic = self.license
        return {
            "mode": mode,
            "activated": paid,
            "trial_limit": TRIAL_LIMIT,
            "trial_used": used,
            "trial_remaining": max(0, TRIAL_LIMIT - used),
            "trial_days_used": self.trial_days_used,
            "license_id": getattr(lic, "license_id", "") if lic else "",
            "plan": getattr(lic, "plan", "") if lic else "",
            "expires": getattr(lic, "expires_at", "") if lic else "",
            "license_error": self.license_error,
            "tampered": self.tampered,
            "reason": reason,
            "price_cny": 588,
        }

    def check(self, strategy_id: str = "aaagu-core") -> dict[str, Any]:
        st = self.status()
        if st.get("mode") == "owner":
            return {**st, "allowed": True, "reason": "全能个人版，全功能已解锁"}
        if strategy_id not in PAID_STRATEGIES:
            return {
                **st,
                "allowed": True,
                "mode": "free",
                "reason": "客户自己的策略免费",
            }
        allowed = st["mode"] in ("paid", "trial")
        return {
            **st,
            "allowed": allowed,
            "reason": st["reason"] if allowed else "试用已结束；¥588 解锁 8 公式",
        }

    def consume_trial(self, strategy_id: str = "aaagu-core", day: date | None = None) -> dict[str, Any]:
        """成功使用一次付费策略后调用；同一交易日只记一次。"""
        if is_personal() or strategy_id not in PAID_STRATEGIES or self._paid():
            return self.status()
        d = day or date.today()
        if not self._is_trading(d):
            return self.status()
        key = d.isoformat()
        days = self.trial_days_used
        if key in days or len(days) >= TRIAL_LIMIT:
            return self.status()
        days.append(key)
        self._state["trial_days_used"] = sorted(set(days))
        try:
            self._save_state()
        except OSError:
            pass
        return self.status()

    def activate(self, data: dict[str, Any], public_key_b64: str | None = None) -> dict[str, Any]:
        lic = verify_license(data, public_key_b64 or self.public_key_b64)
        if lic.expired():
            raise LicenseError(f"license 已于 {lic.expires_at} 到期")
        if not lic.machine_ok():
            raise LicenseError("license 绑定的机器与当前机器不一致，请重新签发")
        if not lic.can_use("aaagu-core"):
            raise LicenseError("这张 license 不含 aaagu-core 的 8 公式权限")
        target = self.license_path or DEFAULT_LICENSE
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        self.license = lic
        self.license_error = ""
        return self.status()

    def activate_online(
        self,
        server_url: str,
        order_id: str,
        activation_key: str = "",
        timeout: int = 15,
    ) -> dict[str, Any]:
        """向卖家激活服务换 license；只发订单号/机器指纹，不发密钥。"""
        base = (server_url or "").strip().rstrip("/")
        if not base.startswith(("http://", "https://")):
            raise LicenseError("激活服务地址必须是 http(s)")
        if not (order_id or "").strip():
            raise LicenseError("订单号不能为空")
        try:
            import requests
        except Exception as e:  # noqa: BLE001
            raise LicenseError(f"缺少 requests：{e}") from e
        headers = {"Content-Type": "application/json"}
        if activation_key:
            headers["X-Activation-Key"] = activation_key
        payload = {
            "order_id": order_id.strip(),
            "machine_fp": machine_fingerprint(),
            "product": "aaagu-core",
        }
        try:
            r = requests.post(base + "/activate", json=payload, headers=headers, timeout=timeout)
        except requests.RequestException as e:
            raise LicenseError(f"连不上激活服务：{type(e).__name__}") from e
        try:
            data = r.json()
        except ValueError:
            raise LicenseError(f"激活服务返回非 JSON（HTTP {r.status_code}）") from None
        if r.status_code != 200 or not data.get("ok"):
            raise LicenseError(str(data.get("reason") or f"激活失败（HTTP {r.status_code}）"))
        lic = data.get("license")
        if not isinstance(lic, dict):
            raise LicenseError("激活服务没有返回 license")
        return self.activate(lic)

    def clear_license(self) -> dict[str, Any]:
        target = self.license_path or DEFAULT_LICENSE
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        self.license = None
        self.license_error = ""
        return self.status()

    def reset_trial(self) -> dict[str, Any]:
        self._state = {"trial_days_used": []}
        self._save_state()
        return self.status()


__all__ = ["Entitlement", "TRIAL_LIMIT", "PAID_STRATEGIES", "is_trading_day"]
