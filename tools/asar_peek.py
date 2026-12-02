"""最小 asar 读取器：列目录 / 抽单文件。不依赖 @electron/asar，因为 npm 网络不稳。

asar 格式（Chromium pickle）：
  [0:4]   uint32 = 4
  [4:8]   uint32 = headerSize          # 后面这块 pickle 的字节数
  [8:12]  uint32 = headerSize - 4      # JSON 字符串长度
  [12:12+headerSize-4]  JSON 目录树
  文件区起点 = 8 + headerSize（4 字节对齐）
"""
from __future__ import annotations

import json
import struct
import sys
from pathlib import Path


def read_header(path: Path) -> tuple[dict, int]:
    """实测布局（本机 0.2.1-rc.2 的 app.asar）：
        [0:4]=4  [4:8]=header_size  [8:12]=jsonLen+4  [12:16]=jsonLen  [16:16+jsonLen]=JSON
    """
    with open(path, "rb") as f:
        head = f.read(16)
        if len(head) < 16:
            raise ValueError("不是 asar：文件太短")
        _, header_size, json_len_p4, json_len = struct.unpack("<IIII", head)
        raw = f.read(json_len)
    if len(raw) != json_len:
        raise ValueError(f"asar 头截断：期望 {json_len}，实得 {len(raw)}")
    base = 8 + header_size
    # 文件区按 4 字节对齐
    if base % 4:
        base += 4 - (base % 4)
    return json.loads(raw.decode("utf-8")), base


def walk(node: dict, prefix: str = ""):
    for name, child in node.get("files", {}).items():
        p = f"{prefix}/{name}" if prefix else name
        if "files" in child:
            yield from walk(child, p)
        else:
            yield p, child


def main() -> int:
    asar = Path(sys.argv[1])
    header, base = read_header(asar)
    entries = list(walk(header))
    print(f"# 共 {len(entries)} 个条目，文件区起点 {base}")

    if len(sys.argv) == 2:
        for p, _ in entries:
            print(p)
        return 0

    pat = sys.argv[2].lower()
    hits = [(p, e) for p, e in entries if pat in p.lower()]
    for p, e in hits:
        print(f"{e.get('size', 0):>10}  {p}")
    print(f"# 命中 {len(hits)} 个")

    if len(sys.argv) >= 4:
        want = sys.argv[3]
        for p, e in entries:
            if p == want or p.replace("\\", "/") == want.replace("\\", "/"):
                if "offset" not in e:
                    print(f"# {p} 是目录或无 offset")
                    return 1
                off = base + int(e["offset"])
                size = int(e["size"])
                with open(asar, "rb") as f:
                    f.seek(off)
                    data = f.read(size)
                out = Path("asar_out") / p.replace("/", "__")
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(data)
                print(f"# 已抽出 -> {out}  ({size} 字节)")
                return 0
        print(f"# 没找到 {want}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
