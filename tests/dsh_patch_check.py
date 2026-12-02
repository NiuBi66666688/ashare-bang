"""校验 DSH 集成层的 patch 文件能否被解析、结构是否符合上游语法。"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
FILES = [
    ROOT / "dsh/plugins/ashare-tools/cordis.patch.yml",
    ROOT / "dsh/profiles/ashare-bang/cordis.patch.yml",
]

# 上游用 `!!js <expr>` 让 loader 在注入完成后求值；pyyaml 不认识这个 tag
class _JsTag(str):
    pass


def _js(loader, node):
    return _JsTag(loader.construct_scalar(node))


yaml.SafeLoader.add_constructor("!js", _js)
yaml.SafeLoader.add_constructor("tag:yaml.org,2002:js", _js)

ok = 0
fail = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global ok, fail
    if cond:
        ok += 1
        print(f"  [OK ] {name}")
    else:
        fail += 1
        print(f"  [ERR] {name}  {detail}")


def walk_rows(doc):
    """把 patch 数组拆成 (kind, row) 序列。"""
    for entry in doc:
        if not isinstance(entry, dict):
            raise TypeError(f"patch 条目不是映射：{entry!r}")
        if "insert" in entry:
            for row in entry["insert"]:
                yield "insert", row
        elif "id" in entry:
            yield ("disable" if row_is_disabled(entry) else "override"), entry
        else:
            raise TypeError(f"无法识别的 patch 条目：{list(entry)}")


def row_is_disabled(row):
    return row.get("disabled") is True


for f in FILES:
    print(f"\n=== {f.relative_to(ROOT)} ===")
    try:
        doc = yaml.safe_load(f.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        check("YAML 可解析", False, str(e))
        continue
    check("YAML 可解析", True)
    check("顶层是数组", isinstance(doc, list), type(doc).__name__)

    try:
        rows = list(walk_rows(doc))
    except TypeError as e:
        check("每个条目是 insert 或 id 行", False, str(e))
        continue
    check("每个条目是 insert 或 id 行", True)

    ids = [r.get("id") for _, r in rows]
    check("行 id 无重复", len(ids) == len(set(ids)), str(ids))

    for kind, row in rows:
        name = row.get("name")
        if kind == "insert":
            check(f"insert 行 {row['id']} 有 name", bool(name))
        if name == "@deepseek-ai/dsh-mcp-client":
            c = row.get("config") or {}
            check("mcp 行有 serverName", bool(c.get("serverName")), str(c))
            check(
                "serverName 符合 [A-Za-z0-9_-]{1,32}",
                isinstance(c.get("serverName"), str)
                and 1 <= len(c["serverName"]) <= 32
                and all(ch.isalnum() or ch in "_-" for ch in c["serverName"]),
                str(c.get("serverName")),
            )
            check("transport 是 stdio", c.get("transport") == "stdio", str(c.get("transport")))
            check("有 command", bool(c.get("command")))
            check("args 是数组", isinstance(c.get("args"), list), str(type(c.get("args"))))
            check(
                "超时字段名是 toolCallTimeoutMs（不是 timeoutMs）",
                "toolCallTimeoutMs" in c and "timeoutMs" not in c,
                str(sorted(c)),
            )
            check("超时 ≥ 60s", (c.get("toolCallTimeoutMs") or 0) >= 60000)
        # override 行只有 id + config，没有 name，所以要按 id 也要按 name 两头匹配
        is_sysprompt = name == "@deepseek-ai/dsh-system-prompt" or row.get("id") == "system-prompt"
        if is_sysprompt:
            c = row.get("config") or {}
            check("system-prompt 行有 personaPrefix", isinstance(c.get("personaPrefix"), str), str(sorted(c)))
            check(
                "personaPrefix 不含 {{…}}（严格插值，写错会炸）",
                "{{" not in (c.get("personaPrefix") or ""),
                "含 {{",
            )

print(f"\n{'=' * 46}\n结果：{ok} PASS / {fail} FAIL")
sys.exit(0 if fail == 0 else 1)
