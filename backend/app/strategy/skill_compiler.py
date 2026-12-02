"""客户 skill.md 的编译器与本地策略本存储。

第一版只接受“YAML front matter + Markdown 正文”的模板：
- front matter 是机器可读契约（universe/query/ranking/risk/data）；
- 正文是给人看的解释、术语、正反例，不进入计算；
- 不执行任何代码，只解析 YAML/JSON。

这样既能保证可回测/可审计，又不会被“自由散文”拖成黑箱。
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

from app.core.config import STRATEGY_DIR

SKILLS_DIR = STRATEGY_DIR / "skills"
ACTIVE_FILE = SKILLS_DIR / "active.json"
ALLOWED_BOARDS = {"main", "gem", "star", "bse", "all"}
RANK_FIELDS = {"pct_chg", "amount_yi", "turnover", "volume_ratio", "float_mv_yi", "score"}
DATA_FIELDS = {
    "daily_kline", "limit_pool", "spot_snapshot", "minute_kline", "index_daily",
    "sector_rank", "fund_flow", "hot_rank", "auction_tick", "chip_concentration",
    "dragon_tiger", "financials", "news",
}
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")

SKILL_TEMPLATE = """---
slug: my-dip
name: 我的低吸
version: 1.0.0
style: short
hold_days: 5
universe:
  boards: [main]
  price_max: 12
  float_mv_max: 100
  turnover_min: 10
  exclude_st: true
query: "A股，非ST，主板，股价小于等于12元，流通市值小于等于100亿，成交额大于等于10亿"
data:
  required: [daily_kline]
  optional: [sector_rank, fund_flow]
ranking:
  - field: pct_chg
    weight: 25
  - field: amount_yi
    weight: 20
  - field: volume_ratio
    weight: 15
risk:
  stop_pct: 7
  risk_per_trade: 0.01
  single_position_cap: 0.2
---

# 我的低吸

## 一句话
回踩 5 日线缩量低吸，破位走人。

## 适用行情
中性/偏强；弱势不做。

## 选股范围
主板、非 ST、股价 ≤ 12 元、流通市值 ≤ 100 亿。

## 买入
回踩 5 日线附近，缩量，分两笔。

## 卖出
跌破买入价 7% 止损；冲高不封板减半。

## 仓位与风控
单笔风险 1%，单票不超过 20%。

## 正例 / 反例
（写 3 个正例、3 个反例，带日期和代码。）

## 自由补充
盘感、情绪、不可量化的部分写在这里；不进入计算，只作为人工判读清单。
"""


def _split_front_matter(text: str) -> tuple[dict[str, Any] | None, str]:
    text = (text or "").lstrip("\ufeff")
    if not text.startswith("---"):
        return None, text
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return None, text
    raw = "\n".join(lines[1:end])
    body = "\n".join(lines[end + 1:])
    try:
        meta = yaml.safe_load(raw) or {}
    except yaml.YAMLError:
        return None, text
    if not isinstance(meta, dict):
        return None, text
    return meta, body


def _num(value: Any, default: float, lo: float, hi: float, errors: list[str], name: str) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        errors.append(f"{name} 必须是数字")
        return default
    if not (lo <= v <= hi):
        errors.append(f"{name} 超出范围 [{lo}, {hi}]，收到 {v}")
        return default
    return v


def _build_query(universe: dict[str, Any]) -> str:
    boards = universe.get("boards") or ["main"]
    if isinstance(boards, str):
        boards = [boards]
    parts = ["A股"]
    if universe.get("exclude_st", True):
        parts.append("非ST")
    if "main" in boards and "all" not in boards:
        parts.append("主板")
    price_max = universe.get("price_max")
    mv_max = universe.get("float_mv_max")
    turnover_min = universe.get("turnover_min")
    if price_max:
        parts.append(f"股价小于等于{float(price_max):g}元")
    if mv_max:
        parts.append(f"流通市值小于等于{float(mv_max):g}亿")
    if turnover_min:
        parts.append(f"成交额大于等于{float(turnover_min):g}亿")
    return "，".join(parts)


def compile_skill(text: str) -> dict[str, Any]:
    """把 skill.md 编译成 StrategySpec；返回 errors/warnings，不改磁盘。"""
    errors: list[str] = []
    warnings: list[str] = []
    meta, body = _split_front_matter(text)
    if meta is None:
        return {
            "ok": False,
            "errors": ["缺少合法的 YAML front matter（文件必须以 --- 开头，并有结束 ---）"],
            "warnings": [],
            "spec": None,
        }

    slug = str(meta.get("slug") or "").strip().lower()
    if not SLUG_RE.match(slug):
        errors.append("slug 必须是 2–49 位小写字母/数字/下划线/短横线，例如 my-dip")
    name = str(meta.get("name") or slug or "未命名策略").strip()
    version = str(meta.get("version") or "1.0.0").strip()

    raw_universe = meta.get("universe") or {}
    if not isinstance(raw_universe, dict):
        errors.append("universe 必须是对象")
        raw_universe = {}
    boards = raw_universe.get("boards", ["main"])
    if isinstance(boards, str):
        boards = [boards]
    if not isinstance(boards, list) or not boards:
        errors.append("universe.boards 必须是非空数组")
        boards = ["main"]
    boards = [str(b).strip().lower() for b in boards]
    bad_boards = [b for b in boards if b not in ALLOWED_BOARDS]
    if bad_boards:
        errors.append(f"universe.boards 含不支持的板块：{bad_boards}")
    if "main" not in boards and "all" not in boards:
        warnings.append("快通道目前只对主板做硬过滤；非主板策略可能选不出票")

    universe = {
        "boards": boards,
        "price_max": _num(raw_universe.get("price_max", 12), 12.0, 1.0, 500.0, errors, "universe.price_max"),
        "float_mv_max": _num(raw_universe.get("float_mv_max", 100), 100.0, 10.0, 5000.0, errors, "universe.float_mv_max"),
        "turnover_min": _num(raw_universe.get("turnover_min", 10), 10.0, 0.5, 100.0, errors, "universe.turnover_min"),
        "exclude_st": bool(raw_universe.get("exclude_st", True)),
    }

    query = str(meta.get("query") or "").strip() or _build_query(universe)
    if len(query) > 200:
        warnings.append("query 超过 200 字，iFinD 可能截断或解析失败")

    raw_data = meta.get("data") or {}
    if not isinstance(raw_data, dict):
        raw_data = {}
    required = raw_data.get("required") or ["daily_kline"]
    optional = raw_data.get("optional") or []
    if not isinstance(required, list) or not isinstance(optional, list):
        errors.append("data.required/optional 必须是数组")
        required, optional = ["daily_kline"], []
    required = [str(x) for x in required]
    optional = [str(x) for x in optional]
    unknown_data = [x for x in required + optional if x not in DATA_FIELDS]
    if unknown_data:
        warnings.append(f"未知数据字段（会按缺省处理）：{unknown_data}")

    raw_rank = meta.get("ranking") or []
    if not isinstance(raw_rank, list):
        errors.append("ranking 必须是数组")
        raw_rank = []
    ranking: list[dict[str, Any]] = []
    for i, item in enumerate(raw_rank[:10]):
        if not isinstance(item, dict):
            errors.append(f"ranking[{i}] 必须是对象")
            continue
        field = str(item.get("field") or "").strip()
        if field not in RANK_FIELDS:
            errors.append(f"ranking[{i}].field 不支持：{field}；可用 {sorted(RANK_FIELDS)}")
            continue
        weight = _num(item.get("weight", 10), 10.0, 0.0, 100.0, errors, f"ranking[{i}].weight")
        direction = str(item.get("direction") or "desc").lower()
        if direction not in ("asc", "desc"):
            errors.append(f"ranking[{i}].direction 只能是 asc/desc")
            direction = "desc"
        ranking.append({"field": field, "weight": weight, "direction": direction})

    raw_risk = meta.get("risk") or {}
    if not isinstance(raw_risk, dict):
        errors.append("risk 必须是对象")
        raw_risk = {}
    risk = {
        "stop_pct": _num(raw_risk.get("stop_pct", 7), 7.0, 1.0, 20.0, errors, "risk.stop_pct"),
        "risk_per_trade": _num(raw_risk.get("risk_per_trade", 0.01), 0.01, 0.001, 0.05, errors, "risk.risk_per_trade"),
        "single_position_cap": _num(raw_risk.get("single_position_cap", 0.2), 0.2, 0.05, 0.5, errors, "risk.single_position_cap"),
    }
    if not ranking:
        warnings.append("没有 ranking；快通道会用默认行情评分排序")

    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings, "spec": None}

    try:
        hold_days = int(meta.get("hold_days") or 5)
    except (TypeError, ValueError):
        errors.append("hold_days 必须是整数")
        hold_days = 5

    if errors:
        return {"ok": False, "errors": errors, "warnings": warnings, "spec": None}

    spec = {
        "slug": slug,
        "name": name,
        "version": version,
        "style": str(meta.get("style") or "short"),
        "hold_days": hold_days,
        "universe": universe,
        "query": query,
        "data": {"required": required, "optional": optional},
        "ranking": ranking,
        "risk": risk,
        "body_chars": len(body or ""),
        "source_sha256": hashlib.sha256((text or "").encode("utf-8")).hexdigest(),
    }
    return {"ok": True, "spec": spec, "errors": [], "warnings": warnings}


class SkillStore:
    """本地策略本：一个 skill 一个目录，SKILL.md + spec.json。"""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base = Path(base_dir) if base_dir else SKILLS_DIR

    def _dir(self, slug: str) -> Path:
        if not SLUG_RE.match(slug or ""):
            raise ValueError(f"非法 slug：{slug!r}")
        return self.base / slug

    def save(self, spec: dict[str, Any], text: str, *, overwrite: bool = True) -> Path:
        slug = str(spec.get("slug") or "")
        d = self._dir(slug)
        d.mkdir(parents=True, exist_ok=True)
        skill_md = d / "SKILL.md"
        if skill_md.exists() and not overwrite:
            raise FileExistsError(f"策略 {slug} 已存在")
        if skill_md.exists():
            (d / "SKILL.md.bak").write_text(skill_md.read_text(encoding="utf-8"), encoding="utf-8")
        skill_md.write_text(text, encoding="utf-8")
        spec = dict(spec)
        spec["saved_at"] = datetime.now().isoformat(timespec="seconds")
        (d / "spec.json").write_text(
            json.dumps(spec, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        return d

    def get(self, slug: str) -> dict[str, Any] | None:
        try:
            d = self._dir(slug)
        except ValueError:
            return None
        spec_path = d / "spec.json"
        md_path = d / "SKILL.md"
        if not spec_path.is_file():
            return None
        try:
            spec = json.loads(spec_path.read_text(encoding="utf-8"))
            text = md_path.read_text(encoding="utf-8") if md_path.is_file() else ""
        except (OSError, json.JSONDecodeError):
            return None
        return {"spec": spec, "text": text, "dir": str(d)}

    def list(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not self.base.is_dir():
            return out
        for d in sorted(self.base.iterdir()):
            if not d.is_dir() or not (d / "spec.json").is_file():
                continue
            try:
                spec = json.loads((d / "spec.json").read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            out.append({
                "slug": spec.get("slug") or d.name,
                "name": spec.get("name") or d.name,
                "version": spec.get("version") or "",
                "saved_at": spec.get("saved_at") or "",
                "query": spec.get("query") or "",
            })
        return out

    def active(self) -> str:
        active_file = self.base / "active.json"
        try:
            if active_file.is_file():
                data = json.loads(active_file.read_text(encoding="utf-8"))
                slug = str(data.get("slug") or "").strip()
                if slug == "aaagu-core" or self.get(slug):
                    return slug
        except (OSError, json.JSONDecodeError):
            pass
        return "aaagu-core"

    def activate(self, slug: str) -> None:
        if slug != "aaagu-core" and not self.get(slug):
            raise ValueError(f"没有这个策略：{slug}")
        self.base.mkdir(parents=True, exist_ok=True)
        active_file = self.base / "active.json"
        active_file.write_text(
            json.dumps({"slug": slug, "updated_at": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


__all__ = [
    "compile_skill", "SkillStore", "SKILL_TEMPLATE", "SKILLS_DIR",
    "SLUG_RE", "RANK_FIELDS",
]
