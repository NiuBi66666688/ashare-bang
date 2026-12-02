"""License 与策略包保护（付费策略不进源码的落地实现）。

三个机制：
1. **License 验签**：Ed25519 公钥验签，离线可验；绑定机器指纹与有效期
2. **策略包加密**：AES-256-GCM，密钥由「license 签名 + 机器指纹」派生
   → 同一个 .dshb 包，换机器解不开；没有有效 license 也解不开
3. **能力门禁**：`License.can_use(strategy_id)` 决定这个策略能否加载

⚠️ 诚实的边界：纯本地方案只能**提高破解门槛**，做不到绝对防护。
   SKILL.md 一旦解密到磁盘就可能被读走。所以真正的选股逻辑
   （阈值、权重、黑名单规则）应当编译进二进制或由服务端下发，
   SKILL.md 只承载"怎么用"这类低价值内容。详见 docs/实施方案.md 第 6 节。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import platform
import socket
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

try:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import (
        Ed25519PrivateKey,
        Ed25519PublicKey,
    )
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    CRYPTO_OK = True
except Exception:  # noqa: BLE001
    CRYPTO_OK = False

BUNDLE_MAGIC = b"DSHB1"
SALT_LEN = 16
NONCE_LEN = 12

# ⚠️ 发布前替换成你自己的公钥（用 tools/license_tool.py 生成密钥对）
# 也允许用 ASHARE_LICENSE_PUBLIC_KEY 注入（便于构建/测试，不把私钥带进仓库）
# 首发公钥（对应私钥 keys/ashare_private.pem，已 gitignore；轮换时同步替换）
# 仍允许 ASHARE_LICENSE_PUBLIC_KEY 覆盖，便于测试/多环境。
PUBLIC_KEY_B64 = os.getenv(
    "ASHARE_LICENSE_PUBLIC_KEY",
    "jLOor0azy4Bq+bIaJLyNdcnMA3Vv6ucj3jNMz1ahVmU=",
)


class LicenseError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# 机器指纹
# ---------------------------------------------------------------------------


def machine_fingerprint() -> str:
    """机器指纹：MAC + 主机名 + 平台 + 用户名，哈希取前 32 位。

    注意：这不是硬件级指纹（换网卡会变）。够用即可；
    若需要更强绑定，Windows 上可加主板/磁盘序列号（wmic/ctypes）。
    """
    parts = [
        f"{uuid.getnode():012x}",
        socket.gethostname(),
        platform.system(),
        platform.machine(),
        os.getenv("USERNAME") or os.getenv("USER") or "",
    ]
    raw = "|".join(parts).encode()
    return hashlib.sha256(raw).hexdigest()[:32]


# ---------------------------------------------------------------------------
# License
# ---------------------------------------------------------------------------


@dataclass
class License:
    license_id: str
    plan: str
    strategies: list[str] = field(default_factory=list)
    machine_fp: str = ""
    expires_at: str = ""          # YYYY-MM-DD，空表示永久
    issued_at: str = ""
    signature: str = ""           # base64(Ed25519 sig)
    raw: dict[str, Any] = field(default_factory=dict)

    # ---------- 校验 ----------
    def expired(self, today: date | None = None) -> bool:
        if not self.expires_at:
            return False
        try:
            exp = date.fromisoformat(self.expires_at)
        except ValueError:
            return True
        return (today or date.today()) > exp

    def machine_ok(self) -> bool:
        if not self.machine_fp:
            return True
        return self.machine_fp == machine_fingerprint()

    def can_use(self, strategy_id: str) -> bool:
        if self.expired() or not self.machine_ok():
            return False
        return strategy_id in self.strategies or "*" in self.strategies

    def status(self) -> dict[str, Any]:
        return {
            "license_id": self.license_id,
            "plan": self.plan,
            "strategies": self.strategies,
            "expires_at": self.expires_at,
            "machine_ok": self.machine_ok(),
            "expired": self.expired(),
            "valid": self.machine_ok() and not self.expired(),
        }

    def payload_bytes(self) -> bytes:
        """签名的原文：除 signature 外全部字段，键排序，紧凑 JSON。"""
        body = {k: v for k, v in self.raw.items() if k != "signature"}
        return json.dumps(body, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False).encode()

    def secret_bytes(self) -> bytes:
        """派生策略包密钥的种子：签名 + license 里声明的机器指纹。

        注意：这里必须用 **license 声明的** machine_fp，而不是本机 fingerprint()。
        因为打包发生在构建机/CI 上，若取本机指纹，用户机器上就解不开。
        机器绑定由 gate()/can_use() 负责拦截，密钥派生只负责"这份包只服务这张 license"。
        """
        anchor = self.machine_fp or ""
        return hashlib.sha256((self.signature + "|" + anchor).encode()).digest()


def verify_license(data: dict[str, Any], public_key_b64: str | None = None) -> License:
    """验签并返回 License。签名不对直接抛异常。"""
    if not CRYPTO_OK:
        raise LicenseError("缺少 cryptography 依赖，无法验签（pip install cryptography）")

    pub_b64 = public_key_b64 or PUBLIC_KEY_B64
    if pub_b64.startswith("REPLACE_WITH"):
        raise LicenseError("公钥未配置：请先用 tools/license_tool.py 生成密钥对并替换 PUBLIC_KEY_B64")

    lic = License(
        license_id=str(data.get("license_id", "")),
        plan=str(data.get("plan", "free")),
        strategies=list(data.get("strategies") or []),
        machine_fp=str(data.get("machine_fp", "")),
        expires_at=str(data.get("expires_at", "")),
        issued_at=str(data.get("issued_at", "")),
        signature=str(data.get("signature", "")),
        raw=data,
    )
    if not lic.signature:
        raise LicenseError("license 缺少 signature 字段")

    pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_b64))
    try:
        pub.verify(base64.b64decode(lic.signature), lic.payload_bytes())
    except Exception as e:  # noqa: BLE001
        raise LicenseError(f"license 验签失败（文件被改动或公钥不匹配）：{e}") from e
    return lic


def load_license(path: Path, public_key_b64: str | None = None) -> License | None:
    """读取本地 license。文件不存在返回 None（降级为免费版）。"""
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return verify_license(data, public_key_b64)
    except LicenseError:
        raise
    except Exception as e:  # noqa: BLE001
        raise LicenseError(f"license 读取失败：{e}") from e


# ---------------------------------------------------------------------------
# 策略包加解密（.dshb）
# ---------------------------------------------------------------------------


def _derive_key(secret: bytes, salt: bytes) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(), length=32, salt=salt,
        info=b"ashare-strategy-bundle-v1",
    ).derive(secret)


def encrypt_bundle(payload: bytes, license_obj: License, out_path: Path) -> Path:
    """打包加密（私有仓构建流水线用）。格式：MAGIC + salt + nonce + ciphertext。"""
    if not CRYPTO_OK:
        raise LicenseError("缺少 cryptography 依赖")
    salt = os.urandom(SALT_LEN)
    nonce = os.urandom(NONCE_LEN)
    key = _derive_key(license_obj.secret_bytes(), salt)
    ct = AESGCM(key).encrypt(nonce, payload, None)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(BUNDLE_MAGIC + salt + nonce + ct)
    return out_path


def decrypt_bundle(path: Path, license_obj: License, enforce: bool = True) -> bytes:
    """解密策略包到内存。磁盘上永远不落地明文。

    enforce=True 时额外校验有效期与机器绑定（纵深防御：即便密钥派生被绕过，
    过期/换机的 license 也解不出内容）。
    """
    if not CRYPTO_OK:
        raise LicenseError("缺少 cryptography 依赖")
    if enforce:
        if license_obj.expired():
            raise LicenseError(f"license 已于 {license_obj.expires_at} 到期，无法解密策略包")
        if not license_obj.machine_ok():
            raise LicenseError("license 绑定的机器与当前机器不一致，无法解密策略包")
    blob = path.read_bytes()
    if not blob.startswith(BUNDLE_MAGIC):
        raise LicenseError("不是有效的 .dshb 文件（magic 不匹配）")
    off = len(BUNDLE_MAGIC)
    salt = blob[off:off + SALT_LEN]
    nonce = blob[off + SALT_LEN:off + SALT_LEN + NONCE_LEN]
    ct = blob[off + SALT_LEN + NONCE_LEN:]
    key = _derive_key(license_obj.secret_bytes(), salt)
    try:
        return AESGCM(key).decrypt(nonce, ct, None)
    except Exception as e:  # noqa: BLE001
        raise LicenseError(
            "策略包解密失败：license 与机器不匹配，或包已损坏"
        ) from e


# ---------------------------------------------------------------------------
# 门禁：策略能否加载
# ---------------------------------------------------------------------------


@dataclass
class GateResult:
    allowed: bool
    reason: str = ""
    tier: str = "free"     # free / paid / trial


def gate(strategy_id: str, license_obj: License | None,
         free_strategies: tuple[str, ...] = ("aaagu-core",)) -> GateResult:
    """决定某个策略能否加载。

    - 免费策略：永远允许
    - 付费策略：需要有效 license 且包含该策略
    - 无 license：降级为免费，明确告知原因（不崩、不静默）
    """
    if strategy_id in free_strategies:
        return GateResult(True, "免费策略", "free")

    if license_obj is None:
        return GateResult(False, f"策略 {strategy_id} 需要授权（未找到 license 文件）", "free")

    if license_obj.expired():
        return GateResult(False, f"license 已于 {license_obj.expires_at} 到期", "free")

    if not license_obj.machine_ok():
        return GateResult(
            False,
            "license 绑定的机器与当前机器不一致（换机器需重新激活）",
            "free",
        )

    if not license_obj.can_use(strategy_id):
        return GateResult(False, f"当前 license（{license_obj.plan}）不含策略 {strategy_id}", "free")

    return GateResult(True, "已授权", "paid")


# ---------------------------------------------------------------------------
# 签发（仅私有仓/服务端使用，不要打包进客户端）
# ---------------------------------------------------------------------------


def generate_keypair(out_dir: Path) -> tuple[Path, Path]:
    if not CRYPTO_OK:
        raise LicenseError("缺少 cryptography 依赖")
    priv = Ed25519PrivateKey.generate()
    out_dir.mkdir(parents=True, exist_ok=True)
    priv_pem = out_dir / "ashare_private.pem"
    pub_b64 = out_dir / "ashare_public.b64"
    priv_pem.write_bytes(priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ))
    pub_b64.write_text(base64.b64encode(
        priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
    ).decode(), encoding="utf-8")
    return priv_pem, pub_b64


def issue_license(
    private_key_pem: Path,
    license_id: str,
    plan: str,
    strategies: list[str],
    machine_fp: str = "",
    expires_at: str = "",
    out_path: Path | None = None,
) -> dict[str, Any]:
    """签发 license（服务端/私有仓调用）。"""
    if not CRYPTO_OK:
        raise LicenseError("缺少 cryptography 依赖")
    priv = serialization.load_pem_private_key(private_key_pem.read_bytes(), password=None)

    body = {
        "license_id": license_id,
        "plan": plan,
        "strategies": strategies,
        "machine_fp": machine_fp,
        "expires_at": expires_at,
        "issued_at": date.today().isoformat(),
    }
    payload = json.dumps(body, sort_keys=True, separators=(",", ":"),
                         ensure_ascii=False).encode()
    sig = base64.b64encode(priv.sign(payload)).decode()
    lic = {**body, "signature": sig}

    if out_path:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(lic, ensure_ascii=False, indent=2), encoding="utf-8")
    return lic
