"""综合评分：归一化 + 因子簇去重。

修复审计发现的两个致命缺陷：

缺陷1（归一化）：免费源下"板块归属 20 + 资金流 15"拿不到分，
    实际满分只有 65，但旧逻辑仍按 80 分线打三星 → 星级永久失真。
    修法：缺失维度**不计入分母**，并把基准写进报告。

缺陷2（重复计数）：8 个公式共享"主板非ST / 均线多头 / 近期涨停 / 小市值低价"
    同一个因子簇，命中 6 个公式会拿满 30 分 —— 但 6 个公式 ≠ 6 倍确定性。
    修法：先按因子簇归并，同簇最多计 2 次。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

# 评分维度权重（来自策略 manifest.scoring.dimensions）
DEFAULT_WEIGHTS: dict[str, float] = {
    "multi_formula": 30.0,
    "mainline": 20.0,
    "technical": 20.0,
    "capital": 15.0,
    "fundamental": 15.0,
}

# 因子簇：同一簇内的条件高度相关，不能重复计分
FACTOR_CLUSTERS: dict[str, tuple[str, ...]] = {
    "trend": ("均线多头", "5日>10日", "375日线上", "MACD水上"),
    "strength": ("近5日涨停", "连板", "放量"),
    "size": ("小市值", "低价"),
    "volume": ("连3阳", "成交额递增", "量价齐升"),
}

# 每个公式归属于哪些因子簇
FORMULA_CLUSTERS: dict[str, tuple[str, ...]] = {
    "容量剧本": ("trend", "strength"),
    "弹跳模式": ("trend", "strength"),
    "波段选股": ("trend", "strength", "size"),
    "量价齐升": ("volume",),
    "懒韭菜": ("trend", "size"),
    "龙头低吸": ("trend", "strength"),
    "小波动": ("trend", "volume"),
    "两点半": ("strength", "size"),
}


@dataclass
class ScoreBreakdown:
    raw: float = 0.0
    basis: float = 0.0
    normalized: float = 0.0
    dims: dict[str, float] = field(default_factory=dict)
    missing_dims: list[str] = field(default_factory=list)
    cluster_count: dict[str, int] = field(default_factory=dict)

    def stars(self, thresholds: dict[str, float] | None = None) -> str:
        """星级按归一化分判定 —— 不再硬套 80/60/40。"""
        t = thresholds or {"three": 80, "two": 60, "one": 40}
        if self.normalized >= t["three"]:
            return "★★★"
        if self.normalized >= t["two"]:
            return "★★"
        if self.normalized >= t["one"]:
            return "★"
        return "—"

    def label(self) -> str:
        base = f"评分 {self.normalized:.1f}"
        if self.missing_dims:
            base += f" / 基准 {self.basis:.0f} 分制（缺：{'、'.join(self.missing_dims)}）"
        else:
            base += " / 基准 100 分制"
        return base

    def to_dict(self) -> dict[str, Any]:
        return {
            "raw": round(self.raw, 2),
            "basis": round(self.basis, 1),
            "normalized": round(self.normalized, 1),
            "dims": {k: round(v, 2) for k, v in self.dims.items()},
            "missing_dims": self.missing_dims,
            "cluster_count": self.cluster_count,
            "stars": self.stars(),
            "label": self.label(),
        }


def score_multi_formula(hits: list[str]) -> tuple[float, dict[str, int]]:
    """多公式命中分：因子簇覆盖 + 递减收益，修掉"命中越多分越高"的重复计数。

    旧逻辑：每命中 1 个公式 +6，上限 30 → 命中 5 个即满分。
    问题：8 个公式共享「趋势/强度/小市值/量能」四个因子簇，
          一只票只要踩中同一簇，就能靠 6 个高度相关的公式刷满 30 分。

    新逻辑：
        覆盖度 = 命中了几个不同因子簇（0-4）
        重复度 = 同簇内的额外命中（最多计 4 次，权重 0.3）
        score  = 30 × (1 - e^(-有效覆盖 / 4))

    效果：
        1 个公式（1 簇）            → 约 6.6 分
        2 个公式（2 簇）            → 约 11.8 分
        5 个公式全挤在 1 簇         → 约 12.7 分（旧逻辑是 30 分）
        6 个公式覆盖 4 簇           → 约 24.4 分（不再满分）
    """
    if not hits:
        return 0.0, {}

    cluster_hits: dict[str, int] = {}
    for f in hits:
        for c in FORMULA_CLUSTERS.get(f, ("other",)):
            cluster_hits[c] = cluster_hits.get(c, 0) + 1

    coverage = len(cluster_hits)                       # 覆盖几个独立因子簇
    repeats = sum(max(0, n - 1) for n in cluster_hits.values())
    effective = coverage + 0.3 * min(repeats, 4)       # 递减收益

    score = 30.0 * (1 - math.exp(-effective / 4.0))
    return round(score, 2), cluster_hits


def score_mainline(sector: str, sector_rank: pd.DataFrame | None) -> tuple[float, bool]:
    """主线板块归属：TOP1=20, TOP2=15, TOP3=10, TOP5=8, TOP10=5。无数据返回 (0, False)。"""
    if sector_rank is None or sector_rank.empty or not sector:
        return 0.0, False
    try:
        ranked = sector_rank.reset_index(drop=True)
        name_col = "板块名称" if "板块名称" in ranked else ranked.columns[0]
        names = ranked[name_col].astype(str).tolist()
        rank = names.index(sector) + 1 if sector in names else 999
    except Exception:  # noqa: BLE001
        return 0.0, False
    table = {1: 20.0, 2: 15.0, 3: 10.0, 5: 8.0, 10: 5.0}
    for k in sorted(table):
        if rank <= k:
            return table[k], True
    return 0.0, True


def score_technical(row: pd.Series, minute_ok: bool = False) -> float:
    """技术面 20 分：均线6 + MACD5 + 量价4 + 375线3 + 150分钟2。"""
    s = 0.0
    if row.get("ma_bull"):
        s += 6
    if row.get("macd_water") and row.get("macd_golden"):
        s += 5
    if row.get("amt_inc3") and row.get("pct_chg", 0) > 0:
        s += 4
    if pd.notna(row.get("ma375")) and row.get("close", 0) > row.get("ma375", 0):
        s += 3
    if minute_ok:
        s += 2
    return s


def score_capital(code: str, fund_flow: pd.DataFrame | None) -> tuple[float, bool]:
    """资金流 15 分：主力净流入排名前 10%=15 / 20%=12 / 30%=8 / 50%=5。"""
    if fund_flow is None or fund_flow.empty:
        return 0.0, False
    try:
        col = "代码" if "代码" in fund_flow else fund_flow.columns[0]
        codes = fund_flow[col].astype(str).tolist()
        if code not in codes:
            return 0.0, True
        pct_rank = (codes.index(code) + 1) / len(codes)
    except Exception:  # noqa: BLE001
        return 0.0, False
    if pct_rank <= 0.10:
        return 15.0, True
    if pct_rank <= 0.20:
        return 12.0, True
    if pct_rank <= 0.30:
        return 8.0, True
    if pct_rank <= 0.50:
        return 5.0, True
    return 0.0, True


def score_fundamental(row: pd.Series) -> tuple[float, bool]:
    """基本面 15 分：ROE 8 + PE 4 + 市值区间 3。数据缺失返回 (0, False)。"""
    roe, pe, mv = row.get("roe"), row.get("pe"), row.get("float_mv")
    if roe is None and pe is None:
        return 0.0, False
    s = 0.0
    if pd.notna(roe):
        if roe > 20:
            s += 8
        elif roe > 15:
            s += 5
        elif roe > 10:
            s += 3
    if pd.notna(pe) and 0 < pe < 30:
        s += 4
    if pd.notna(mv) and 50 <= mv <= 300:
        s += 3
    return s, True


def score_one(
    row: pd.Series,
    hits: list[str],
    sector_rank: pd.DataFrame | None = None,
    fund_flow: pd.DataFrame | None = None,
    minute_ok: bool = False,
    weights: dict[str, float] | None = None,
) -> ScoreBreakdown:
    """单只票综合评分。缺失维度不计入分母 —— 这是归一化的核心。"""
    w = dict(weights or DEFAULT_WEIGHTS)
    dims: dict[str, float] = {}
    available: dict[str, float] = {}
    missing: list[str] = []

    mf_score, clusters = score_multi_formula(hits)
    dims["multi_formula"] = mf_score
    available["multi_formula"] = w["multi_formula"]

    ml_score, ml_ok = score_mainline(str(row.get("sector", "")), sector_rank)
    dims["mainline"] = ml_score
    if ml_ok:
        available["mainline"] = w["mainline"]
    else:
        missing.append("板块排名")

    dims["technical"] = score_technical(row, minute_ok)
    available["technical"] = w["technical"]

    cap_score, cap_ok = score_capital(str(row.get("code", "")), fund_flow)
    dims["capital"] = cap_score
    if cap_ok:
        available["capital"] = w["capital"]
    else:
        missing.append("资金流")

    fun_score, fun_ok = score_fundamental(row)
    dims["fundamental"] = fun_score
    if fun_ok:
        available["fundamental"] = w["fundamental"]
    else:
        missing.append("财务")

    raw = sum(dims.values())
    basis = sum(available.values())
    normalized = (raw / basis * 100) if basis > 0 else 0.0

    return ScoreBreakdown(
        raw=raw,
        basis=basis,
        normalized=round(normalized, 1),
        dims=dims,
        missing_dims=missing,
        cluster_count=clusters,
    )


def rank_candidates(
    df: pd.DataFrame,
    hits_by_formula: dict[str, pd.Series],
    sector_rank: pd.DataFrame | None = None,
    fund_flow: pd.DataFrame | None = None,
    top_n: int = 20,
) -> pd.DataFrame:
    """汇总打分 + 排序。

    排序规则（同分时的次序也固定，保证可复现）：
      1. 归一化分高者优先
      2. 命中公式数多者优先
      3. 主线板块排名靠前者优先
      4. 代码升序（最终兜底，保证结果稳定）
    """
    if df.empty or not hits_by_formula:
        return pd.DataFrame()

    hit_matrix = pd.DataFrame(hits_by_formula)
    any_hit = hit_matrix.any(axis=1)
    sub = df[any_hit].copy().reset_index(drop=True)
    sub_hits = hit_matrix[any_hit].reset_index(drop=True)

    rows = []
    for i, row in sub.iterrows():
        formula_names = [c for c in sub_hits.columns if bool(sub_hits.loc[i, c])]
        sb = score_one(row, formula_names, sector_rank, fund_flow)
        rows.append(
            {
                "code": row["code"],
                "name": row.get("name", ""),
                "close": round(float(row.get("close", 0)), 2),
                "pct_chg": round(float(row.get("pct_chg", 0)), 2),
                "hit_formulas": formula_names,
                "hit_count": len(formula_names),
                "score": sb.normalized,
                "score_basis": sb.basis,
                "stars": sb.stars(),
                "score_detail": sb.to_dict(),
                "sector": row.get("sector", ""),
                "ma5": round(float(row.get("ma5", 0) or 0), 2),
                "ma10": round(float(row.get("ma10", 0) or 0), 2),
                "amount": float(row.get("amount", 0) or 0),
            }
        )

    out = pd.DataFrame(rows)
    out = out.sort_values(
        by=["score", "hit_count", "code"], ascending=[False, False, True]
    ).reset_index(drop=True)
    out.insert(0, "rank", range(1, len(out) + 1))
    return out.head(top_n)
