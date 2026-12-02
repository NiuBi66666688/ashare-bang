"""在已存在的 asar 里替换单个文件，用于逐项二分定位问题。

用法:
  aset.py <asar 路径> <内部路径> <新内容文件>
  aset.py <asar 路径> --extract <内部路径> <输出文件>
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from build_app import read_asar, walk, write_asar  # noqa: E402


def main() -> int:
    if len(sys.argv) < 4:
        print(__doc__)
        return 2
    asar = Path(sys.argv[1])

    if sys.argv[2] == "--extract":
        inner, out = sys.argv[3], Path(sys.argv[4])
        header, base = read_asar(asar)
        with open(asar, "rb") as f:
            for p, e in walk(header):
                if p == inner:
                    f.seek(base + int(e["offset"]))
                    out.write_bytes(f.read(int(e["size"])))
                    print(f"抽出 {p} -> {out} ({out.stat().st_size} 字节)")
                    return 0
        print(f"没找到 {inner}")
        return 1

    inner, newfile = sys.argv[2], Path(sys.argv[3])
    tmp = asar.with_suffix(".tmp")
    changed = write_asar(asar, tmp, {inner: newfile.read_bytes()})
    if not changed:
        print(f"!! {inner} 不在 asar 里（或不可替换）")
        tmp.unlink(missing_ok=True)
        return 1
    tmp.replace(asar)
    print(f"已替换 {inner} <- {newfile.name}；asar {asar.stat().st_size} 字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
