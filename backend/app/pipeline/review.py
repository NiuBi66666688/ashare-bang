"""S1 盘后复盘选股流水线（个人桌面版）。

与 v0.1 的差异：
- 不再有"公共榜单/私有视图"分层 —— 个人工具只需一次本地计算 + 缓存
- 注入 Persona：公式范围、参数口径、板块权限、流动性、黑名单、自选加权全部个人化
- 结果写入本地 SQLite 账本（推荐留痕 + 个人处置）

流程：
    Step 0 交易日校验（非交易日直接退出，不空跑）
    Step 1 载入 Persona（决定后面所有口径）
    Step 2 拉候选池（免费源：涨停池+强势池+炸板池）
    Step 3 批量拉日线（走本地缓存，只补增量）
    Step 4 构建特征 → Persona 硬过滤（板块/流动性/黑名单）
    Step 5 跑公式（只跑这个风格启用的那几个）
    Step 6 打分排序 → 可交易性 → 组合校验 → 个人加权
    Step 7 写账本 + 输出 md/json
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import pandas as pd

from app.core.config import (
    DISCLAIMER_STANDARD_V1,
    PERSONA_FILE,
    REPORT_DIR,
    resolve_strategy_dir,
    settings,
)
from app.core.persona import DEFAULT_PERSONA_YAML, Persona
from app.datasource.hub import DataHub
from app.engine.formulas import MarketContext, build_feature_frame, run_all
from app.engine.scoring import rank_candidates
from app.engine.tradability import (
    calc_stop_loss,
    check_portfolio_concentration,
    check_tradable,
)
from app.ledger import db as ledger
from app.strategy.manifest import StrategyRegistry

log = logging.getLogger(__name__)


@dataclass
class ReviewResult:
    trade_date: date
    ok: bool
    reason: str = ""
    candidates: int = 0
    after_persona: int = 0
    ranked: pd.DataFrame = field(default_factory=pd.DataFrame)
    skipped_formulas: list[str] = field(default_factory=list)
    enabled_formulas: list[str] = field(default_factory=list)
    data_health: dict[str, Any] = field(default_factory=dict)
    market: dict[str, Any] = field(default_factory=dict)
    persona_summary: str = ""
    elapsed_sec: float = 0.0


def load_persona() -> Persona:
    """首次运行自动生成默认 persona.yaml，用户可直接编辑。"""
    if not PERSONA_FILE.exists():
        PERSONA_FILE.parent.mkdir(parents=True, exist_ok=True)
        PERSONA_FILE.write_text(DEFAULT_PERSONA_YAML, encoding="utf-8")
    return Persona.load(PERSONA_FILE)


class ReviewPipeline:
    def __init__(
        self,
        hub: DataHub,
        registry: StrategyRegistry,
        persona: Persona,
        strategy_slug: str = "aaagu-core",
    ) -> None:
        self.hub = hub
        self.registry = registry
        self.persona = persona
        self.strategy = registry.get(strategy_slug)
        self.out_dir = REPORT_DIR
        self.out_dir.mkdir(parents=True, exist_ok=True)

    # ---------- 主流程 ----------
    def run(self, trade_date: date | None = None, top_n: int | None = None) -> ReviewResult:
        t0 = datetime.now()
        td = trade_date or date.today()

        if not self._is_trade_day(td):
            return ReviewResult(td, ok=False, reason=f"{td} 非交易日，跳过")

        # 能力校验：缺 required 字段就不跑，避免产出残缺报告误导决策
        try:
            cap_info = self.strategy.check_data(self.hub)
        except Exception as e:  # noqa: BLE001
            return ReviewResult(td, ok=False, reason=f"数据能力不足：{e}")

        # ★ 个人化：参数口径来自 persona，不是全局默认
        defaults = self.strategy.merge_params({})
        params = self.persona.merged_params(self.strategy.id, defaults)
        if top_n is not None:
            params["top_n"] = top_n
        top_n = int(params.get("top_n", 20))

        enabled = self.persona.enabled_formulas()
        ctx = MarketContext(trade_date=td, params=params)

        # Step 2 候选池
        pool = self._build_pool(td)
        if pool.empty:
            return ReviewResult(td, ok=False, reason="候选池为空（涨停池/强势池均无数据）")

        # Step 3 日线
        codes = pool["code"].astype(str).tolist()
        bars = self._load_bars(codes, td)

        # Step 4 特征 + 个人硬过滤
        feat = build_feature_frame(bars, ctx)
        if feat.empty:
            return ReviewResult(td, ok=False, reason="特征构建为空（日线数据不足）")
        feat = self._enrich(feat, pool)
        before = len(feat)
        feat = self.persona.filter_universe(feat)
        after_persona = len(feat)
        if feat.empty:
            return ReviewResult(
                td, ok=False,
                reason=(f"个人条件过滤后无标的（原始 {before} 只）。"
                        f"可能是板块权限/流动性下限 {self.persona.liquidity_floor()/1e8:.2f} 亿过严"),
            )

        # Step 5 公式（只跑这个风格启用的）
        hits, skipped = run_all(feat, ctx, only=enabled)

        # Step 6 排序
        ranked = rank_candidates(feat, hits, sector_rank=None, fund_flow=None, top_n=len(feat))
        ranked = self._filter_tradable(ranked, bars)
        ranked = check_portfolio_concentration(ranked, max_per_sector=2)

        # ★ 个人加权（自选 +5 / 关注板块 +3），单独成列，不污染归一化分
        if not ranked.empty:
            pairs = [
                self.persona.personal_boost(str(r["code"]), str(r.get("sector", "")))
                for _, r in ranked.iterrows()
            ]
            ranked["personal_boost"] = [p[0] for p in pairs]
            ranked["personal_reasons"] = ["、".join(p[1]) for p in pairs]
            ranked["final_score"] = (ranked["score"] + ranked["personal_boost"]).round(1)
            ranked = ranked.sort_values(
                ["final_score", "score", "hit_count", "code"],
                ascending=[False, False, False, True],
            ).reset_index(drop=True)

        ranked = ranked.head(top_n)
        if "rank" in ranked.columns:
            ranked = ranked.drop(columns=["rank"])
        ranked.insert(0, "rank", range(1, len(ranked) + 1))

        if not ranked.empty:
            ranked["mode"] = [self._guess_mode(row) for _, row in ranked.iterrows()]
            ranked["stop_loss"] = [
                calc_stop_loss(row, str(row["mode"])) for _, row in ranked.iterrows()
            ]

        result = ReviewResult(
            trade_date=td,
            ok=True,
            candidates=before,
            after_persona=after_persona,
            ranked=ranked,
            skipped_formulas=skipped,
            enabled_formulas=list(enabled),
            data_health=self.hub.health_snapshot(),
            market=self._market_summary(pool),
            persona_summary=self.persona.summary(),
            elapsed_sec=round((datetime.now() - t0).total_seconds(), 1),
        )
        result.data_health["capability_check"] = cap_info
        return result

    # ---------- 各步骤 ----------
    def _is_trade_day(self, d: date) -> bool:
        from app.datasource.free_adapter import FreeAdapter

        try:
            return d in FreeAdapter.trade_calendar(d, d)
        except Exception:  # noqa: BLE001
            return d.weekday() < 5

    def _build_pool(self, td: date) -> pd.DataFrame:
        """免费源没有全市场快照，用涨停池+强势池+炸板池拼候选池（约 150-200 只）。"""
        try:
            pool = self.hub.limit_pool(td)
        except Exception as e:  # noqa: BLE001
            log.warning("候选池获取失败: %s", e)
            return pd.DataFrame()
        if pool.empty:
            return pool
        rename = {"代码": "code", "名称": "name", "最新价": "price",
                  "涨跌幅": "pct_chg", "成交额": "amount", "流通市值": "float_mv"}
        pool = pool.rename(columns={k: v for k, v in rename.items() if k in pool})
        if "code" not in pool:
            return pd.DataFrame()
        pool["code"] = pool["code"].astype(str).str.zfill(6)
        for col in ("amount", "float_mv", "pct_chg"):
            if col in pool:
                pool[col] = pd.to_numeric(pool[col], errors="coerce")
        return pool

    def _load_bars(self, codes: list[str], td: date) -> dict[str, pd.DataFrame]:
        """走 DataHub 缓存：首次建库慢，之后只补增量。"""
        start = td - timedelta(days=settings.kline_lookback_days)
        out: dict[str, pd.DataFrame] = {}
        for code in codes:
            try:
                df = self.hub.daily(code, start, td)
                if df is not None and not df.empty:
                    out[code] = df
            except Exception:  # noqa: BLE001
                continue
        return out

    @staticmethod
    def _enrich(feat: pd.DataFrame, pool: pd.DataFrame) -> pd.DataFrame:
        cols = [c for c in ("code", "name", "float_mv", "pct_chg", "amount") if c in pool]
        merged = feat.drop(
            columns=[c for c in ("name", "float_mv", "pct_chg", "amount")
                     if c in feat.columns and c in cols],
            errors="ignore",
        )
        return merged.merge(pool[cols], on="code", how="left", suffixes=("", "_pool"))

    def _filter_tradable(self, ranked: pd.DataFrame, bars: dict[str, pd.DataFrame]) -> pd.DataFrame:
        keep = [row for _, row in ranked.iterrows()
                if check_tradable(row, bars.get(str(row["code"]))).ok]
        return pd.DataFrame(keep) if keep else pd.DataFrame(columns=ranked.columns)

    @staticmethod
    def _guess_mode(row: pd.Series) -> str:
        hits = row.get("hit_formulas") or []
        priority = ["龙头低吸", "容量剧本", "弹跳模式", "两点半",
                    "波段选股", "懒韭菜", "小波动", "量价齐升"]
        for m in priority:
            if m in hits:
                return m
        return "default"

    @staticmethod
    def _market_summary(pool: pd.DataFrame) -> dict[str, Any]:
        """情绪量化：把"冰点/发酵/高潮"这类形容词换成可比的数字。"""
        n = len(pool)
        pct = pool.get("pct_chg", pd.Series(dtype=float)) if "pct_chg" in pool else pd.Series(dtype=float)
        return {
            "pool_size": n,
            "limit_up_est": int((pct >= 9.8).sum()) if n else 0,
            "up_ratio": round(float((pct > 0).sum()) / n * 100, 1) if n else 0.0,
            "note": "免费源无全市场快照，情绪分仅基于候选池估算，不代表全市场",
        }

    # ---------- 输出 ----------
    def render_markdown(self, r: ReviewResult) -> str:
        m = self.strategy
        health = r.data_health
        missing = health.get("capability", {}).get("missing", [])
        basis = float(r.ranked["score_basis"].iloc[0]) if not r.ranked.empty else 0.0

        lines = [
            "═" * 64,
            f"  A股帮 · 复盘选股 | {r.trade_date}",
            f"  策略 {m.id} v{m.version}",
            "═" * 64,
            "",
            f"【个人】{r.persona_summary}",
            f"【数据】等级 {health.get('tier', 'L1')}｜候选 {r.candidates} 只"
            f"→ 个人条件后 {r.after_persona} 只｜耗时 {r.elapsed_sec}s",
            f"        缺失维度：{'、'.join(missing) if missing else '无'}"
            f"｜评分基准 {basis:.0f} 分制",
        ]
        if r.skipped_formulas:
            lines.append(f"        跳过的公式：{'、'.join(r.skipped_formulas)}（字段不足）")
        if r.market:
            lines.append(f"【情绪】{json.dumps(r.market, ensure_ascii=False)}")

        lines.append("")
        if r.ranked.empty:
            lines += ["【结论】今日无符合条件的标的。空仓也是操作。"]
        else:
            lines += [
                "【TOP 榜】",
                f"{'排名':<4}{'代码':<8}{'名称':<10}{'评分':<7}{'加权':<6}"
                f"{'星级':<5}{'模式':<10}{'止损':<8}",
                "─" * 68,
            ]
            for _, row in r.ranked.iterrows():
                boost = row.get("personal_boost", 0) or 0
                boost_s = f"+{boost:.0f}" if boost else "—"
                lines.append(
                    f"{int(row['rank']):<5}{row['code']:<9}{str(row['name'])[:8]:<9}"
                    f"{row['score']:<8.1f}{boost_s:<7}{row['stars']:<6}"
                    f"{str(row['mode'])[:8]:<9}{row['stop_loss']:<8.2f}"
                )
            flagged = r.ranked[r.ranked.get("personal_boost", 0) > 0]
            if not flagged.empty:
                lines += ["", "  个人加权："]
                for _, row in flagged.iterrows():
                    lines.append(
                        f"    {row['code']} {row['name']} +{row['personal_boost']:.0f}"
                        f"（{row['personal_reasons']}）"
                    )

        lines += [
            "",
            f"【仓位】总仓位上限 {self.persona.position_cap():.0%}"
            f"｜单票上限 {self.persona.single_position_cap():.0%}"
            f"｜同板块 ≤2 只（已做相关性校验）",
            "",
            "【风险】破 5 日线减仓、破 10 日线离场；"
            "T+1 限制下当日买入最早次日可卖。",
            "",
            f"【声明】{DISCLAIMER_STANDARD_V1}",
        ]
        return "\n".join(lines)

    def render_json(self, r: ReviewResult) -> dict[str, Any]:
        return {
            "trade_date": str(r.trade_date),
            "ok": r.ok,
            "reason": r.reason,
            "app_version": settings.app_version,
            "strategy": {"id": self.strategy.id, "version": self.strategy.version},
            "persona": {
                "name": self.persona.name,
                "style": self.persona.style.value,
                "risk": self.persona.risk.value,
                "capital": self.persona.capital,
                "boards": [b.value for b in self.persona.boards],
                "enabled_formulas": r.enabled_formulas,
                "position_cap": self.persona.position_cap(),
                "single_cap": self.persona.single_position_cap(),
                "summary": r.persona_summary,
            },
            "candidates": r.candidates,
            "after_persona": r.after_persona,
            "skipped_formulas": r.skipped_formulas,
            "market": r.market,
            "data_health": r.data_health,
            "elapsed_sec": r.elapsed_sec,
            "generated_at": datetime.now().isoformat(timespec="seconds"),
            "disclaimer": DISCLAIMER_STANDARD_V1,
            "items": (
                []
                if r.ranked.empty
                else json.loads(r.ranked.to_json(orient="records", force_ascii=False))
            ),
        }

    def save(self, r: ReviewResult) -> tuple[Path, Path]:
        stem = f"review_{r.trade_date:%Y%m%d}"
        md_path = self.out_dir / f"{stem}.md"
        json_path = self.out_dir / f"{stem}.json"
        md_path.write_text(self.render_markdown(r), encoding="utf-8")
        json_path.write_text(
            json.dumps(self.render_json(r), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return md_path, json_path

    def persist(self, r: ReviewResult) -> int:
        """写入本地账本。重复跑同一天是幂等的。"""
        if not r.ok or r.ranked.empty:
            return 0
        items = []
        for _, row in r.ranked.iterrows():
            items.append({
                "code": row["code"], "name": row.get("name", ""),
                "score": float(row["score"]), "score_basis": float(row["score_basis"]),
                "hit_formulas": row["hit_formulas"], "mode": row.get("mode", ""),
                "entry_low": round(float(row["close"]) * 0.98, 2),
                "entry_high": round(float(row["close"]) * 1.02, 2),
                "stop_loss": float(row.get("stop_loss", 0) or 0),
                "reasons": {"personal": row.get("personal_reasons", "")},
            })
        n = ledger.save_recommendations(
            r.trade_date, items, self.strategy.id, self.strategy.version
        )
        ledger.save_daily_review(
            r.trade_date,
            regime="",
            limit_up=r.market.get("limit_up_est"),
            note=json.dumps(r.market, ensure_ascii=False),
        )
        return n


def run_review(
    trade_date: date | None = None,
    top_n: int | None = None,
    strategy_slug: str = "aaagu-core",
    persist: bool = True,
    enforce_license: bool = True,
) -> tuple[ReviewResult, Path, Path]:
    """入口：供 CLI / 定时任务 / 本地 API 调用。

    enforce_license 默认 True：直接调 Python 也不能绕过 8 公式门禁。
    内部测试/离线回放可显式传 False。
    """
    td = trade_date or date.today()
    if enforce_license and strategy_slug == "aaagu-core":
        try:
            from app.core.entitlement import Entitlement

            ent = Entitlement()
            chk = ent.check("aaagu-core")
            if not chk.get("allowed"):
                return ReviewResult(td, ok=False, reason=chk.get("reason") or "未解锁 8 公式"), Path(), Path()
        except Exception as e:  # noqa: BLE001
            return ReviewResult(td, ok=False, reason=f"授权状态不可用：{type(e).__name__}: {e}"), Path(), Path()

    ledger.init_db()

    hub = DataHub()
    for a in hub.adapters:
        a.probe()

    reg = StrategyRegistry(resolve_strategy_dir())
    reg.scan()

    persona = load_persona()
    pipe = ReviewPipeline(hub, reg, persona, strategy_slug)
    result = pipe.run(trade_date, top_n)
    md, js = pipe.save(result)
    if persist:
        pipe.persist(result)
    if enforce_license and strategy_slug == "aaagu-core" and result.ok:
        try:
            from app.core.entitlement import Entitlement

            Entitlement().consume_trial("aaagu-core")
        except Exception:
            pass
    return result, md, js


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    d = date.fromisoformat(sys.argv[1]) if len(sys.argv) > 1 else date.today()
    res, md, js = run_review(d)
    print(res.reason if not res.ok else
          f"完成：候选 {res.candidates} → 个人过滤后 {res.after_persona} 只，"
          f"输出 {md.name} / {js.name}")
    if res.ok:
        print(md.read_text(encoding="utf-8"))
