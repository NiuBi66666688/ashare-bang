"""Persona 个人化层。

这是整个个人桌面版的**核心**：
同一套方法论 + 不同的个人参数 → 必须得出不同的结论。

如果所有人看到同一份榜单，这个工具就退化成"一个看盘软件"，没有存在意义。

个人化不是"加个设置页"，而是**参与计算**：
    公式口径 → 板块权限 → 流动性约束 → 黑名单 → 自选加权 → 风格决定公式范围
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

import pandas as pd
import yaml

log = logging.getLogger(__name__)


class Style(str, Enum):
    ULTRA_SHORT = "ultra_short"   # 超短 1-3 天
    SHORT = "short"               # 短线 3-10 天
    SWING = "swing"               # 波段 2 周以上
    MIXED = "mixed"               # 混合，随大盘自适应


class Risk(str, Enum):
    CONSERVATIVE = "保守"
    BALANCED = "稳健"
    AGGRESSIVE = "激进"


class Board(str, Enum):
    MAIN = "main"    # 主板 60x / 00x
    GEM = "gem"      # 创业板 30x
    STAR = "star"    # 科创板 68x
    BSE = "bse"      # 北交所 8x / 4x / 9x


# 风格 → 启用的公式（个人化最直接的体现）
STYLE_FORMULAS: dict[Style, tuple[str, ...]] = {
    Style.ULTRA_SHORT: ("弹跳模式", "龙头低吸", "两点半", "容量剧本"),
    Style.SHORT: ("龙头低吸", "容量剧本", "弹跳模式", "量价齐升"),
    Style.SWING: ("波段选股", "懒韭菜", "小波动", "量价齐升"),
    Style.MIXED: ("容量剧本", "弹跳模式", "波段选股", "量价齐升",
                  "懒韭菜", "龙头低吸", "小波动", "两点半"),
}

# 风格 → 仓位上限（与风险偏好相乘）
STYLE_POSITION_CAP: dict[Style, float] = {
    Style.ULTRA_SHORT: 0.80,
    Style.SHORT: 0.70,
    Style.SWING: 0.60,
    Style.MIXED: 0.75,
}

RISK_MULTIPLIER: dict[Risk, float] = {
    Risk.CONSERVATIVE: 0.6,
    Risk.BALANCED: 1.0,
    Risk.AGGRESSIVE: 1.2,
}

# 参数安全边界：防止用户改坏（改坏了要能拦住，不是默默出错）
PARAM_BOUNDS: dict[str, tuple[float, float]] = {
    "price_max": (1.0, 500.0),
    "float_mv_max": (10.0, 5000.0),
    "turnover_min": (0.5, 100.0),
    "top_n": (5.0, 50.0),
}


class PersonaError(ValueError):
    """档案不合法 —— 拒绝启动，不带着坏参数跑。"""


def board_of(code: str) -> Board:
    code = str(code).zfill(6)
    if code.startswith("30"):
        return Board.GEM
    if code.startswith("68"):
        return Board.STAR
    if code.startswith(("8", "4", "9")):
        return Board.BSE
    return Board.MAIN


@dataclass
class AlertConfig:
    enabled: bool = True
    channels: tuple[str, ...] = ("system",)
    ma: int = 5
    time: str = "15:35"


@dataclass
class Persona:
    """个人档案。从 persona.yaml 加载，也支持界面修改后写回。"""

    name: str = "我"
    style: Style = Style.MIXED
    hold_days: int = 5
    risk: Risk = Risk.BALANCED
    capital: float = 100_000.0
    boards: tuple[Board, ...] = (Board.MAIN,)
    params: dict[str, dict[str, Any]] = field(default_factory=dict)
    watchlist: list[str] = field(default_factory=list)
    blacklist: list[str] = field(default_factory=list)
    focus_sectors: list[str] = field(default_factory=list)
    alerts: dict[str, AlertConfig] = field(default_factory=dict)
    llm_mode: str = "cloud"          # cloud / local
    mask_positions: bool = True
    source_path: Path | None = None

    # ---------- 校验 ----------
    def validate(self) -> None:
        if self.capital <= 0:
            raise PersonaError("本金必须大于 0")
        if not self.boards:
            raise PersonaError("至少要开通一个板块权限")
        for sid, kv in self.params.items():
            for k, v in kv.items():
                bounds = PARAM_BOUNDS.get(k)
                if bounds and isinstance(v, (int, float)):
                    lo, hi = bounds
                    if not (lo <= float(v) <= hi):
                        raise PersonaError(
                            f"参数 {sid}.{k} = {v} 超出安全范围 [{lo}, {hi}]"
                        )
        overlap = set(self.watchlist) & set(self.blacklist)
        if overlap:
            raise PersonaError(f"同一只票不能既在自选又在黑名单：{sorted(overlap)}")

    # ---------- 派生量 ----------
    def merged_params(self, strategy_id: str, defaults: dict[str, Any]) -> dict[str, Any]:
        """策略默认参数 ← 个人覆盖。个人覆盖优先。"""
        out = dict(defaults)
        out.update(self.params.get(strategy_id, {}))
        return out

    def enabled_formulas(self) -> tuple[str, ...]:
        return STYLE_FORMULAS.get(self.style, STYLE_FORMULAS[Style.MIXED])

    def liquidity_floor(self) -> float:
        """流动性下限：单票成交额必须 > 本金的 200 倍，否则买不到量。

        20 万本金 → 4000 万成交额；200 万 → 4 亿。下限兜底 5000 万。
        """
        return max(self.capital * 200, 5e7)

    def position_cap(self) -> float:
        """总仓位上限 = 风格上限 × 风险系数，封顶 95%。"""
        return min(STYLE_POSITION_CAP.get(self.style, 0.75)
                   * RISK_MULTIPLIER.get(self.risk, 1.0), 0.95)

    def single_position_cap(self) -> float:
        """单票上限。分散 3-5 只，单票不超过 1/3 仓位。"""
        return round(self.position_cap() / 3, 3)

    def personal_boost(self, code: str, sector: str = "") -> tuple[float, list[str]]:
        """个人加权：自选 +5，关注板块 +3。上限 8 分，且单独记录不混入归一化分。"""
        boost, reasons = 0.0, []
        if code in self.watchlist:
            boost += 5.0
            reasons.append("自选池")
        if sector and sector in self.focus_sectors:
            boost += 3.0
            reasons.append(f"关注板块:{sector}")
        return min(boost, 8.0), reasons

    # ---------- 过滤 ----------
    def filter_universe(self, df: pd.DataFrame) -> pd.DataFrame:
        """板块权限 + 流动性 + 黑名单。这三条是硬过滤，不参与打分。"""
        if df.empty:
            return df
        out = df.copy()

        if "code" in out:
            allowed = {b.value for b in self.boards}
            mask = out["code"].astype(str).map(lambda c: board_of(c).value in allowed)
            out = out[mask]
            out = out[~out["code"].astype(str).isin(self.blacklist)]

        if "amount" in out:
            out = out[out["amount"] >= self.liquidity_floor()]

        return out.reset_index(drop=True)

    # ---------- 持久化 ----------
    @classmethod
    def load(cls, path: Path) -> "Persona":
        if not path.exists():
            p = cls()
            p.source_path = path
            p.save()
            log.info("未找到 persona.yaml，已生成默认档案：%s", path)
            return p

        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        prof = raw.get("profile", {}) or {}

        def _enum(enum_cls, val, default):
            if val is None:
                return default
            try:
                return enum_cls(val)
            except ValueError:
                raise PersonaError(f"{enum_cls.__name__} 取值非法：{val}") from None

        boards_raw = prof.get("boards", ["main"])
        boards = tuple(_enum(Board, b, Board.MAIN) for b in boards_raw)

        alerts = {}
        for k, v in (raw.get("alerts") or {}).items():
            if isinstance(v, dict):
                alerts[k] = AlertConfig(
                    enabled=bool(v.get("enabled", True)),
                    channels=tuple(v.get("channels", ["system"])),
                    ma=int(v.get("ma", 5)),
                    time=str(v.get("time", "15:35")),
                )

        p = cls(
            name=str(prof.get("name", "我")),
            style=_enum(Style, prof.get("style"), Style.MIXED),
            hold_days=int(prof.get("hold_days", 5)),
            risk=_enum(Risk, prof.get("risk"), Risk.BALANCED),
            capital=float(prof.get("capital", 100_000)),
            boards=boards,
            params=raw.get("params") or {},
            watchlist=[str(c).zfill(6) for c in (raw.get("watchlist") or [])],
            blacklist=[str(c).zfill(6) for c in (raw.get("blacklist") or [])],
            focus_sectors=list(raw.get("focus_sectors") or []),
            alerts=alerts,
            llm_mode=str((raw.get("privacy") or {}).get("llm_mode", "cloud")),
            mask_positions=bool((raw.get("privacy") or {}).get("mask_positions", True)),
            source_path=path,
        )
        p.validate()
        return p

    def save(self, path: Path | None = None) -> Path:
        target = path or self.source_path
        if target is None:
            raise PersonaError("未指定保存路径")
        data = {
            "profile": {
                "name": self.name,
                "style": self.style.value,
                "hold_days": self.hold_days,
                "risk": self.risk.value,
                "capital": self.capital,
                "boards": [b.value for b in self.boards],
            },
            "params": self.params,
            "watchlist": self.watchlist,
            "blacklist": self.blacklist,
            "focus_sectors": self.focus_sectors,
            "alerts": {
                k: {"enabled": v.enabled, "channels": list(v.channels),
                    "ma": v.ma, "time": v.time}
                for k, v in self.alerts.items()
            },
            "privacy": {"llm_mode": self.llm_mode, "mask_positions": self.mask_positions},
        }
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8"
        )
        self.source_path = target
        return target

    # ---------- 摘要（写进报告，让人知道这份结论是按什么口径算的）----------
    def summary(self) -> str:
        return (
            f"{self.name}｜{self.style.value}｜持 {self.hold_days} 天｜{self.risk.value}"
            f"｜本金 {self.capital/1e4:.0f} 万｜板块 "
            f"{'/'.join(b.value for b in self.boards)}"
            f"｜公式 {len(self.enabled_formulas())} 个"
            f"｜仓位上限 {self.position_cap():.0%}（单票 {self.single_position_cap():.0%}）"
        )


DEFAULT_PERSONA_YAML = """\
# A股帮 · 个人档案
# 直接编辑这个文件就能改变推荐结果，不需要打开任何设置页。
# 改错了不会崩 —— 平台会校验并告诉你哪一项不合法。

profile:
  name: 我
  style: mixed          # ultra_short 超短 / short 短线 / swing 波段 / mixed 混合
  hold_days: 5          # 计划持股天数
  risk: 稳健            # 保守 / 稳健 / 激进
  capital: 100000       # 本金（元），决定流动性下限与仓位计算
  boards: [main]        # main 主板 / gem 创业板 / star 科创板 / bse 北交所

params: {}              # 覆盖策略默认参数，例：aaagu-core: {price_max: 15}

watchlist: []           # 自选池，排序 +5 分
blacklist: []           # 永不推荐
focus_sectors: []       # 常看板块，排序 +3 分

alerts:
  stop_loss:
    enabled: true
    channels: [system]
  break_ma:
    enabled: true
    channels: [system]
    ma: 5
  daily_report:
    enabled: true
    time: "15:35"
    channels: [system]

privacy:
  llm_mode: cloud       # cloud 云端 API / local 本地模型
  mask_positions: true  # 发给 LLM 前脱敏持仓金额
"""


def load_persona_or_default() -> Persona:
    """便捷入口：读 persona.yaml，不存在则生成默认档案。

    MCP Server / 工具层统一用这个，避免各处重复处理"首次运行"逻辑。
    """
    from app.core.config import PERSONA_FILE

    if not PERSONA_FILE.exists():
        PERSONA_FILE.parent.mkdir(parents=True, exist_ok=True)
        PERSONA_FILE.write_text(DEFAULT_PERSONA_YAML, encoding="utf-8")
    return Persona.load(PERSONA_FILE)
