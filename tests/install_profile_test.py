#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""安装器 profile 配置：tools + panel 都必须被接入。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from install_profile import BUNDLES, PANEL_SRC, PLUGIN_SRC, build_profile_package

PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def main():
    pkg = build_profile_package()
    deps = pkg["dependencies"]
    check("dsh-plugin-ashare-tools" in deps, "依赖含 tools")
    check("dsh-plugin-ashare-panel" in deps, "依赖含 panel")
    check(deps["dsh-plugin-ashare-panel"].startswith("link:"), "panel 用 link:")
    check(PANEL_SRC.exists() and (PANEL_SRC / "package.json").is_file(), "panel 源码存在")
    check(PLUGIN_SRC.exists() and (PLUGIN_SRC / "package.json").is_file(), "tools 源码存在")
    check(BUNDLES.index("dsh-plugin-ashare-tools") < BUNDLES.index("dsh-plugin-ashare-panel"),
          "tools 在 panel 之前")
    check("dsh-plugin-ashare-panel" in BUNDLES, "panel 在 bundles 里")
    check(pkg["version"] == "0.3.3", "profile 版本 0.3.3")
    print(f"INSTALL_PROFILE_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
