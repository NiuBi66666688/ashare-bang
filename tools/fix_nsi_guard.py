#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""一次性修补 setup.nsi：把运行期的 FileExists 判断改成编译期 !if。

为什么要改：`File` 是**编译期**指令。写在 `${If} ${FileExists} ... ${EndIf}`
里面看起来像"有就打包、没有就跳过"，但 makensis 在编译时就要找到文件，
找不到直接报 `no files found` 并中止 —— 运行期判断根本来不及生效。
必须用 `!if /FileExists` 在预处理阶段判断。

跑法：python tools/fix_nsi_guard.py
幂等：已经改过就什么都不做。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

NSI = Path(__file__).resolve().parent / "setup.nsi"

OLD = (
    '  ${If} ${FileExists} "${PAYLOADDIR}\\LICENSE-DSH.txt"\n'
    '    File "/oname=LICENSE-DeepSeek-Harness.txt" "${PAYLOADDIR}\\LICENSE-DSH.txt"\n'
    "  ${EndIf}\n"
    '  ${If} ${FileExists} "${PAYLOADDIR}\\THIRD_PARTY_NOTICES.md"\n'
    '    File "${PAYLOADDIR}\\THIRD_PARTY_NOTICES.md"\n'
    "  ${EndIf}"
)

NEW = (
    "  ; File 是**编译期**指令：运行期的 ${If} ${FileExists} 挡不住它，\n"
    '  ; 缺文件时 makensis 直接报 "no files found" 并中止。必须用 !if 在编译期判断。\n'
    '  !if /FileExists "${PAYLOADDIR}\\LICENSE-DSH.txt"\n'
    '    File "/oname=LICENSE-DeepSeek-Harness.txt" "${PAYLOADDIR}\\LICENSE-DSH.txt"\n'
    "  !else\n"
    '    !warning "缺少 LICENSE-DSH.txt —— MIT 合规要求，必须随包分发"\n'
    "  !endif\n"
    '  !if /FileExists "${PAYLOADDIR}\\THIRD_PARTY_NOTICES.md"\n'
    '    File "${PAYLOADDIR}\\THIRD_PARTY_NOTICES.md"\n'
    "  !else\n"
    '    !warning "缺少 THIRD_PARTY_NOTICES.md —— MIT 合规要求，必须随包分发"\n'
    "  !endif"
)


def main() -> int:
    text = NSI.read_bytes().decode("utf-8-sig")   # 保住 BOM，NSIS 要它
    if "!if /FileExists" in text:
        print("已经是编译期判断，无需修改")
        return 0
    if OLD not in text:
        print("锚点没找到 —— setup.nsi 的许可证段可能被改过，请人工核对")
        return 1
    NSI.write_bytes(text.replace(OLD, NEW).encode("utf-8-sig"))
    print("已改为编译期判断，BOM 保留")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
