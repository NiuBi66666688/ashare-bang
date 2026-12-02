"""付费策略保护链路 · 端到端测试（离线，无需联网）。

覆盖「卖策略」这件事上真正会出事的七种情况：

    A 正常路径      真 license 解真包，内容完整
    B 篡改 license  偷偷加策略 → 验签必须失败
    C 跨 license    拿别人的合法 license 解我的包 → 必须失败
    D 换机器        指纹不匹配 → gate 拒绝 + 解密拒绝（纵深防御）
    E 门禁矩阵      免费/付费/未购买 × 有无 license
    F 过期          license 到期 → 拒绝
    G 错公钥        客户端换成另一对密钥 → 验签失败

用法：
    python tests/license_e2e.py          # 全部通过返回 0

依赖：cryptography（系统 Python 一般自带）
"""

from __future__ import annotations

import base64
import io
import json
import shutil
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core import license as lic  # noqa: E402

OK = 0
FAIL = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global OK, FAIL
    if cond:
        OK += 1
        print(f"  [OK ] {name}")
    else:
        FAIL += 1
        print(f"  [ERR] {name}  {detail}")


def _make_strategy_dir(base: Path) -> Path:
    """造一个最小策略目录（含该被排除的垃圾文件，验证打包过滤）。"""
    d = base / "my-alpha-1"
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.yaml").write_text("id: my-alpha-1\nname: 我的阿尔法\n", encoding="utf-8")
    (d / "formulas.py").write_text("def f1_alpha(df):\n    '''阿尔法。'''\n    return []\n", encoding="utf-8")
    (d / "SKILL.md").write_text("# 我的阿尔法\n\n只买跌不动的。\n", encoding="utf-8")
    cache = d / "__pycache__"
    cache.mkdir(exist_ok=True)
    (cache / "formulas.cpython-313.pyc").write_bytes(b"\x00\x01junk")
    (d / ".DS_Store").write_bytes(b"junk")
    return d


def run() -> int:
    if not lic.CRYPTO_OK:
        print("缺少 cryptography：pip install cryptography")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="ashare-lic-"))
    try:
        keys = tmp / "keys"
        priv_pem, pub_b64_path = lic.generate_keypair(keys)
        pub = pub_b64_path.read_text().strip()
        fp = lic.machine_fingerprint()

        # ---------------- A 正常路径 ----------------
        print("\n[A] 正常路径")
        check("密钥对已生成", priv_pem.exists() and pub_b64_path.exists())
        check("机器指纹 32 位", len(fp) == 32 and fp == lic.machine_fingerprint())

        src = _make_strategy_dir(tmp)
        tar_dir = sys.modules["tools_license_pack"]._tar_dir  # 复用生产代码，不重写一份
        payload = tar_dir(src)
        with tarfile.open(fileobj=io.BytesIO(payload)) as tar:
            names = sorted(tar.getnames())
        check("打包排除 __pycache__", not any("__pycache__" in n for n in names), str(names))
        check("打包排除 .DS_Store", not any(".DS_Store" in n for n in names), str(names))
        check("打包保留三个业务文件", names == ["SKILL.md", "formulas.py", "manifest.yaml"], str(names))

        good = lic.issue_license(
            private_key_pem=priv_pem, license_id="ASB-T-001", plan="pro",
            strategies=["aaagu-core", "my-alpha-1"], machine_fp=fp,
            expires_at="2099-12-31", out_path=tmp / "licenses/good.json",
        )
        good_obj = lic.verify_license(good, public_key_b64=pub)
        check("签发后验签通过", good_obj.license_id == "ASB-T-001")
        check("有效期判定正确", not good_obj.expired())

        bundle = tmp / "dist/my-alpha-1.dshb"
        lic.encrypt_bundle(payload, good_obj, bundle)
        blob = bundle.read_bytes()
        check("包已生成", blob.startswith(lic.BUNDLE_MAGIC))
        check("密文不含明文（搜不到 SKILL 内容）", "只买跌不动的".encode() not in blob)
        check("密文不含策略名", b"my-alpha-1" not in blob)

        plain = lic.decrypt_bundle(bundle, good_obj)
        check("正确 license 可解密", plain == payload)
        with tarfile.open(fileobj=io.BytesIO(plain)) as tar:
            check("解密后内容完整", "SKILL.md" in tar.getnames())

        # ---------------- B 篡改 license ----------------
        print("\n[B] 篡改 license")
        bad = dict(good)
        bad["strategies"] = list(good["strategies"]) + ["premium-alpha"]
        try:
            lic.verify_license(bad, public_key_b64=pub)
            check("加一个策略就失效", False, "竟然验签通过")
        except lic.LicenseError:
            check("加一个策略就失效", True)

        bad2 = dict(good)
        bad2["expires_at"] = "2099-12-31 "  # 末尾空格，肉眼几乎看不出
        try:
            lic.verify_license(bad2, public_key_b64=pub)
            check("改一个空格就失效", False, "竟然验签通过")
        except lic.LicenseError:
            check("改一个空格就失效", True)

        # ---------------- C 跨 license ----------------
        print("\n[C] 跨 license 解包")
        other = lic.issue_license(
            private_key_pem=priv_pem, license_id="ASB-T-999", plan="pro",
            strategies=["aaagu-core", "my-alpha-1"], machine_fp=fp, expires_at="2099-12-31",
        )
        other_obj = lic.verify_license(other, public_key_b64=pub)
        check("另一份 license 本身合法", other_obj.license_id == "ASB-T-999")
        try:
            lic.decrypt_bundle(bundle, other_obj)
            check("但解不开别人的包", False, "竟然解开了")
        except lic.LicenseError:
            check("但解不开别人的包", True)

        # ---------------- D 换机器 ----------------
        print("\n[D] 换机器")
        foreign = lic.issue_license(
            private_key_pem=priv_pem, license_id="ASB-T-002", plan="pro",
            strategies=["aaagu-core", "my-alpha-1"], machine_fp="0" * 32, expires_at="2099-12-31",
        )
        foreign_obj = lic.verify_license(foreign, public_key_b64=pub)
        g = lic.gate("my-alpha-1", foreign_obj)
        check("gate 拒绝换机器", not g.allowed, g.reason)
        try:
            lic.decrypt_bundle(bundle, foreign_obj)
            check("解密也拒绝（纵深防御）", False, "竟然解开了")
        except lic.LicenseError as e:
            check("解密也拒绝（纵深防御）", "机器" in str(e), str(e))

        # ---------------- E 门禁矩阵 ----------------
        print("\n[E] 门禁矩阵")
        check("免费策略 + 无 license → 放行", lic.gate("aaagu-core", None).allowed)
        check("付费策略 + 无 license → 拒", not lic.gate("my-alpha-1", None).allowed)
        check("付费策略 + 有 license → 放行", lic.gate("my-alpha-1", good_obj).allowed)
        check("未购买策略 → 拒", not lic.gate("premium-alpha", good_obj).allowed)
        check("通配 * 表示全部", lic.verify_license(
            lic.issue_license(private_key_pem=priv_pem, license_id="ASB-T-ALL", plan="ultimate",
                              strategies=["*"], machine_fp=fp), public_key_b64=pub
        ).can_use("premium-alpha"))
        check("免费策略 tier 标记为 free", lic.gate("aaagu-core", None).tier == "free")
        check("付费放行 tier 标记为 paid", lic.gate("my-alpha-1", good_obj).tier == "paid")

        # ---------------- F 过期 ----------------
        print("\n[F] 过期")
        expired = lic.verify_license(
            lic.issue_license(private_key_pem=priv_pem, license_id="ASB-T-003", plan="pro",
                              strategies=["aaagu-core"], machine_fp=fp, expires_at="2020-01-01"),
            public_key_b64=pub,
        )
        check("expired() 判定为真", expired.expired())
        check("gate 拒绝过期", not lic.gate("my-alpha-1", expired).allowed)
        try:
            lic.decrypt_bundle(bundle, expired)
            check("解密也拒绝（纵深防御）", False, "竟然解开了")
        except lic.LicenseError:
            check("解密也拒绝（纵深防御）", True)
        check("空 expires 表示永久", not lic.verify_license(
            lic.issue_license(private_key_pem=priv_pem, license_id="ASB-T-004", plan="pro",
                              strategies=["aaagu-core"], machine_fp=fp),
            public_key_b64=pub,
        ).expired())

        # ---------------- G 错公钥 ----------------
        print("\n[G] 错公钥")
        from cryptography.hazmat.primitives import serialization as _ser
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        fake = base64.b64encode(Ed25519PrivateKey.generate().public_key().public_bytes(
            encoding=_ser.Encoding.Raw, format=_ser.PublicFormat.Raw)).decode()
        try:
            lic.verify_license(good, public_key_b64=fake)
            check("换密钥对的客户端验签失败", False, "竟然通过了")
        except lic.LicenseError:
            check("换密钥对的客户端验签失败", True)

        # ---------------- 汇总 ----------------
        print("\n" + "=" * 52)
        print(f"通过 {OK} / {OK + FAIL}")
        print("=" * 52)
        return 0 if FAIL == 0 else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    # 复用 tools/license_tool.py 里的打包函数，保证「测试的就是生产代码」
    sys.path.insert(0, str(ROOT / "tools"))
    import license_tool as _lt  # noqa: E402

    sys.modules["tools_license_pack"] = _lt
    raise SystemExit(run())
