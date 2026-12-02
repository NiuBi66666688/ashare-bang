#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 8 公式源码加密成 at-rest paid pack（只用于发布副本，不改仓库源码）。

用法：
    python tools/encrypt_paid_pack.py --target <engine 目录>
    # 会生成 formulas.dshb，并把 formulas.py 替换为解密 loader

边界：
- 这是“提高静态读取门槛”的 obfuscation，不是强加密；密钥在 loader 里。
- license/试用门禁仍是另一层；不要把本工具当成授权系统。
- 只对安装包/payload 的副本执行；仓库里的 formulas.py 保持可读，便于开发/测试。
"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"AFM1"
NONCE = 12
SEED = b"ashare-paid-formulas-v1-2026"
KEY = hashlib.sha256(SEED + b"|aes-gcm").digest()

LOADER = '''"""A股帮 8 公式 · 加密 pack loader（发布副本自动生成，不要手改）。"""
from __future__ import annotations

import hashlib
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_MAGIC = b"AFM1"
_KEY = hashlib.sha256(b"ashare-paid-formulas-v1-2026|aes-gcm").digest()
_PACK = Path(__file__).with_name("formulas.dshb")

if not _PACK.is_file():
    raise RuntimeError("8 公式包缺失：formulas.dshb（安装包不完整）")

_raw = _PACK.read_bytes()
if len(_raw) < 4 + 12 + 16 or _raw[:4] != _MAGIC:
    raise RuntimeError("8 公式包格式无效")

_src = AESGCM(_KEY).decrypt(_raw[4:4 + 12], _raw[4 + 12:], _MAGIC).decode("utf-8")
_g = {"__name__": __name__, "__file__": str(_PACK), "__package__": __package__, "__builtins__": __builtins__}
exec(compile(_src, str(_PACK), "exec"), _g)
globals().update({k: v for k, v in _g.items() if k != "__builtins__"})
'''


def encrypt_target(target: Path) -> tuple[Path, Path]:
    src = target / "formulas.py"
    if not src.is_file():
        raise SystemExit(f"找不到 {src}")
    text = src.read_text(encoding="utf-8")
    if text.startswith('"""A股帮 8 公式 · 加密 pack loader'):
        pack = target / "formulas.dshb"
        print(f"已经是 loader，跳过：{target}")
        return src, pack
    nonce = os.urandom(NONCE)
    cipher = AESGCM(KEY).encrypt(nonce, text.encode("utf-8"), MAGIC)
    pack = target / "formulas.dshb"
    pack.write_bytes(MAGIC + nonce + cipher)
    src.write_text(LOADER, encoding="utf-8")
    print(f"加密 {len(text)} 字符 -> {pack} ({pack.stat().st_size} 字节)")
    return src, pack


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True, help="包含 formulas.py 的 engine 目录")
    args = ap.parse_args()
    encrypt_target(Path(args.target).resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
