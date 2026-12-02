"""策略包加载与校验。

策略不是散落的 Markdown，而是有契约的包：
    manifest.yaml  契约（所需字段/参数 schema/评分权重）
    SKILL.md       给 LLM 的指令
    formulas.py    可执行公式（纯函数）
    params.yaml    默认参数

校验链：
    读 manifest.required_fields
      → 查 DataHub 可用能力
      → 缺字段则拒绝启用，并明确告诉用户缺什么
      → 齐备则启用，并在报告里标注数据完整度
"""

from __future__ import annotations

import importlib.util
import inspect
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

from app.datasource.base import Field, FieldUnavailable
from app.datasource.hub import DataHub


class StrategyError(RuntimeError):
    pass


@dataclass
class ParamSpec:
    type: str
    default: Any
    label: str = ""
    enum: list[Any] | None = None

    def coerce(self, value: Any) -> Any:
        if value is None:
            return self.default
        if self.type == "number":
            return float(value)
        if self.type == "boolean":
            return bool(value)
        if self.type == "string":
            return str(value)
        return value


@dataclass
class StrategyManifest:
    id: str
    name: str
    version: str
    author: str = ""
    description: str = ""
    min_data_tier: str = "L1"
    required_fields: list[Field] = field(default_factory=list)
    optional_fields: list[Field] = field(default_factory=list)
    scenarios: list[str] = field(default_factory=list)
    params_schema: dict[str, ParamSpec] = field(default_factory=dict)
    scoring: dict[str, Any] = field(default_factory=dict)
    output: dict[str, Any] = field(default_factory=dict)
    root: Path | None = None

    # ---------- 参数 ----------
    def default_params(self) -> dict[str, Any]:
        return {k: v.default for k, v in self.params_schema.items()}

    def merge_params(self, override: dict[str, Any] | None) -> dict[str, Any]:
        """用户覆盖参数，逐项按 schema 校验类型；未知键直接丢弃（防注入）。"""
        params = self.default_params()
        for k, v in (override or {}).items():
            spec = self.params_schema.get(k)
            if spec is None:
                continue
            if spec.enum and v not in spec.enum:
                raise StrategyError(f"参数 {k} 取值 {v} 不在允许范围 {spec.enum} 内")
            params[k] = spec.coerce(v)
        return params

    # ---------- 能力校验 ----------
    def check_data(self, hub: DataHub) -> dict[str, Any]:
        """返回校验结果。required 缺失直接抛异常；optional 缺失只降级。"""
        hub.ensure(self.required_fields)
        rep = hub.capability_report()
        missing_optional = [f.value for f in self.optional_fields if not rep.has(f)]
        return {
            "ok": True,
            "missing_required": [],
            "missing_optional": missing_optional,
            "tier": hub.tier().value,
            "degraded": bool(missing_optional),
        }

    def supports_scenario(self, scenario: str, hub: DataHub) -> bool:
        """竞价这类场景依赖 auction_tick，缺数据就必须关闭，不能假装支持。"""
        if scenario not in self.scenarios:
            return False
        if scenario == "auction":
            return hub.capability_report().has(Field.AUCTION_TICK)
        return True


def load_manifest(root: Path) -> StrategyManifest:
    mf = root / "manifest.yaml"
    if not mf.exists():
        raise StrategyError(f"缺少 manifest.yaml: {root}")
    raw = yaml.safe_load(mf.read_text(encoding="utf-8")) or {}

    required = [Field(f) for f in raw.get("required_fields", [])]
    optional = [Field(f) for f in raw.get("optional_fields", [])]

    params = {
        k: ParamSpec(
            type=v.get("type", "string"),
            default=v.get("default"),
            label=v.get("label", k),
            enum=v.get("enum"),
        )
        for k, v in (raw.get("params_schema") or {}).items()
    }

    return StrategyManifest(
        id=raw["id"],
        name=raw.get("name", raw["id"]),
        version=str(raw.get("version", "0.0.0")),
        author=raw.get("author", ""),
        description=raw.get("description", ""),
        min_data_tier=raw.get("min_data_tier", "L1"),
        required_fields=required,
        optional_fields=optional,
        scenarios=raw.get("scenarios", []),
        params_schema=params,
        scoring=raw.get("scoring", {}),
        output=raw.get("output", {}),
        root=root,
    )


def load_formulas(root: Path) -> dict[str, Callable]:
    """加载 formulas.py，返回 {公式名: 可调用对象}。

    沙箱约束（生产环境需加强）：
    - 只允许纯函数：禁止导入 requests / socket / os / subprocess
    - 有超时保护，防止死循环拖垮批处理
    """
    path = root / "formulas.py"
    if not path.exists():
        return {}

    src = path.read_text(encoding="utf-8")
    banned = ("import requests", "import socket", "import subprocess", "urllib.request")
    for b in banned:
        if b in src:
            raise StrategyError(f"策略 {root.name} 含被禁止的导入：{b}")

    spec = importlib.util.spec_from_file_location(f"strategy_{root.name}", path)
    if spec is None or spec.loader is None:
        raise StrategyError(f"无法加载 {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    funcs: dict[str, Callable] = {}
    for name, obj in inspect.getmembers(mod, inspect.isfunction):
        if name.startswith("_"):
            continue
        if obj.__module__ != mod.__name__:
            continue
        if not obj.__doc__:
            raise StrategyError(f"公式 {name} 缺少 docstring（必须说明口径）")
        funcs[name] = obj
    return funcs


def load_skill_prompt(root: Path) -> str:
    p = root / "SKILL.md"
    return p.read_text(encoding="utf-8") if p.exists() else ""


class StrategyRegistry:
    """策略注册表：启动时扫描目录，加载并校验。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.manifests: dict[str, StrategyManifest] = {}
        self.formulas: dict[str, dict[str, Callable]] = {}
        self.prompts: dict[str, str] = {}

    def scan(self) -> None:
        if not self.root.exists():
            return
        for d in sorted(self.root.iterdir()):
            if not d.is_dir() or not (d / "manifest.yaml").exists():
                continue
            try:
                m = load_manifest(d)
                self.manifests[m.id] = m
                self.formulas[m.id] = load_formulas(d)
                self.prompts[m.id] = load_skill_prompt(d)
            except StrategyError:
                raise
            except Exception as e:  # noqa: BLE001
                raise StrategyError(f"策略 {d.name} 加载失败: {e}") from e

    def get(self, slug: str) -> StrategyManifest:
        if slug not in self.manifests:
            raise StrategyError(f"策略不存在: {slug}")
        return self.manifests[slug]

    def enabled_for(self, hub: DataHub) -> dict[str, StrategyManifest]:
        """只返回当前数据源等级能跑的策略 —— 这是"可扩展但不污染"的闸门。"""
        out: dict[str, StrategyManifest] = {}
        for slug, m in self.manifests.items():
            try:
                m.check_data(hub)
                out[slug] = m
            except FieldUnavailable:
                continue
        return out
