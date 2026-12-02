"""License 工具（私有仓/服务端用，不要打包进客户端）。

四个子命令：

    python tools/license_tool.py keygen   --out keys/
    python tools/license_tool.py fp
    python tools/license_tool.py issue    --priv keys/ashare_private.pem \
                                          --id ASB-2026-001 --plan pro \
                                          --strategies aaagu-core,my-alpha-1 \
                                          --fp <用户机器指纹> --expires 2027-10-20 \
                                          --out licenses/ASB-2026-001.json
    python tools/license_tool.py pack     --src strategies/my-alpha-1 \
                                          --license licenses/ASB-2026-001.json \
                                          --pub keys/ashare_public.b64 \
                                          --out dist/my-alpha-1.dshb
    python tools/license_tool.py verify   --license licenses/ASB-2026-001.json \
                                          --pub keys/ashare_public.b64

工作流：
    1. 一次性 keygen（公钥写进客户端常量 PUBLIC_KEY_B64，私钥留在私有仓）
    2. 用户购买 → 拿到他的机器指纹（客户端"关于"页显示）→ issue 签发
    3. 私有仓 CI：pack 出 .dshb，上传 CDN / license server
    4. 客户端：verify license → gate 策略 → decrypt_bundle 到内存
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.core import license as lic  # noqa: E402


SKIP_DIRS = {"__pycache__", ".git", ".pytest_cache", ".mypy_cache", "node_modules"}
SKIP_SUFFIX = {".pyc", ".pyo", ".pyd", ".log", ".tmp", ".DS_Store"}


def _tar_dir(src: Path) -> bytes:
    """把策略目录打成 tar（内存），保留相对路径；排除缓存与垃圾文件。"""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for p in sorted(src.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(src)
            if any(part in SKIP_DIRS for part in rel.parts):
                continue
            if p.suffix.lower() in SKIP_SUFFIX or p.name.startswith("."):
                continue
            tar.add(p, arcname=str(rel))
    return buf.getvalue()


def cmd_keygen(args: argparse.Namespace) -> int:
    priv, pub = lic.generate_keypair(Path(args.out))
    print(f"私钥：{priv}\n公钥：{pub}")
    print("\n下一步：把公钥内容写进 backend/app/core/license.py 的 PUBLIC_KEY_B64")
    print("注意：私钥不要进公开仓、不要打包进客户端。")
    return 0


def cmd_fp(args: argparse.Namespace) -> int:
    print(lic.machine_fingerprint())
    return 0


def cmd_issue(args: argparse.Namespace) -> int:
    strategies = [s.strip() for s in args.strategies.split(",") if s.strip()]
    data = lic.issue_license(
        private_key_pem=Path(args.priv),
        license_id=args.id,
        plan=args.plan,
        strategies=strategies,
        machine_fp=args.fp or "",
        expires_at=args.expires or "",
        out_path=Path(args.out) if args.out else None,
    )
    print(json.dumps(data, ensure_ascii=False, indent=2))
    if args.out:
        print(f"\n已写入：{args.out}")
    return 0


def cmd_pack(args: argparse.Namespace) -> int:
    src = Path(args.src)
    if not src.exists():
        print(f"策略目录不存在：{src}", file=sys.stderr)
        return 1

    lic_data = json.loads(Path(args.license).read_text(encoding="utf-8"))
    lic_obj = lic.verify_license(lic_data, public_key_b64=Path(args.pub).read_text().strip())

    payload = _tar_dir(src)
    out = lic.encrypt_bundle(payload, lic_obj, Path(args.out))
    print(f"已加密：{out}（{out.stat().st_size} 字节）")
    print(f"绑定 license：{lic_obj.license_id}｜策略：{lic_obj.strategies}")
    print("注意：该包只能被这份 license 解开；换 license 或改 license 内容都会失败。")
    print("   机器绑定由 gate()/can_use() 拦截，换机器需重新签发。")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    pub = Path(args.pub).read_text().strip() if args.pub else None
    data = json.loads(Path(args.license).read_text(encoding="utf-8"))
    try:
        lic_obj = lic.verify_license(data, public_key_b64=pub)
    except lic.LicenseError as e:
        print(f"失败：{e}", file=sys.stderr)
        return 1
    print(json.dumps(lic_obj.status(), ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="A股帮 license 工具")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("keygen", help="生成 Ed25519 密钥对")
    p.add_argument("--out", default="keys")
    p.set_defaults(func=cmd_keygen)

    p = sub.add_parser("fp", help="打印本机指纹")
    p.set_defaults(func=cmd_fp)

    p = sub.add_parser("issue", help="签发 license")
    p.add_argument("--priv", required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--plan", default="pro")
    p.add_argument("--strategies", required=True, help="逗号分隔，* 表示全部")
    p.add_argument("--fp", default="", help="机器指纹，留空表示不绑定机器")
    p.add_argument("--expires", default="", help="YYYY-MM-DD，留空表示永久")
    p.add_argument("--out", default="")
    p.set_defaults(func=cmd_issue)

    p = sub.add_parser("pack", help="把策略目录加密成 .dshb")
    p.add_argument("--src", required=True)
    p.add_argument("--license", required=True)
    p.add_argument("--pub", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_pack)

    p = sub.add_parser("verify", help="校验 license")
    p.add_argument("--license", required=True)
    p.add_argument("--pub", default="")
    p.set_defaults(func=cmd_verify)

    args = ap.parse_args()
    if not lic.CRYPTO_OK:
        print("缺少 cryptography：pip install cryptography", file=sys.stderr)
        return 2
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
