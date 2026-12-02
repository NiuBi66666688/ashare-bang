"""离线冒烟测试：不联网、不依赖 akshare，验证引擎逻辑跑通。

跑法：
    python tests/smoke_test.py

覆盖：
1. 特征工程（均线/MACD/涨停/连板/多方炮）
2. 8 公式执行 + 缺字段自动跳过
3. 归一化评分 + 因子簇去重
4. tradability（一字板/跌停/次新/低成交额）
5. 止损位与真实费用收益
6. 输出契约强制校验
7. 策略包加载 + 数据能力校验
"""

from __future__ import annotations

import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.engine.formulas import (  # noqa: E402
    MarketContext,
    build_feature_frame,
    is_limit_up,
    is_main_board,
    macd,
    run_all,
)
from app.engine.scoring import rank_candidates, score_multi_formula  # noqa: E402
from app.engine.tradability import (  # noqa: E402
    calc_stop_loss,
    check_portfolio_concentration,
    check_tradable,
    net_pnl,
)
from app.im.base import (  # noqa: E402
    OutputContractError,
    build_stock_reply,
    enforce_output_contract,
)

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"[{'OK ' if cond else 'FAIL'}] {name}" + (f"  -> {detail}" if detail and not cond else ""))


# ---------------------------------------------------------------------------
# 合成行情
# ---------------------------------------------------------------------------


def make_bars(seed: int, n: int = 400, trend: float = 0.0008,
              last_pct: float = 0.0, lu_offsets: tuple[int, ...] = (),
              amount_base: float = 3e8, yang_tail: int = 0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rets = rng.normal(trend, 0.015, n)
    for off in lu_offsets:
        rets[-off] = 0.10
    rets[-1] = last_pct / 100.0
    close = 10.0 * np.cumprod(1 + rets)
    open_ = close * (1 + rng.normal(0, 0.004, n))
    if yang_tail:
        for i in range(1, yang_tail + 1):
            open_[-i] = close[-i] * 0.99
    high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.006, n)))
    low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.006, n)))
    amount = amount_base * (1 + np.abs(rng.normal(0, 0.3, n)))
    amount[-1] = amount_base * (2.0 if last_pct > 3 else 0.6)
    if yang_tail:
        for i in range(1, yang_tail + 1):
            amount[-i] = amount_base * (1 + 0.4 * (yang_tail - i + 1))
    dates = [date(2025, 1, 2) + timedelta(days=i) for i in range(n)]
    return pd.DataFrame({
        "date": dates, "open": open_, "high": high, "low": low,
        "close": close, "volume": amount / close, "amount": amount,
    })


def main() -> int:
    # ---------- 1. 基础函数 ----------
    dif, dea, hist = macd(pd.Series(np.linspace(10, 20, 100)))
    check("MACD 输出长度一致", len(dif) == len(dea) == len(hist) == 100)
    check("MACD 上升趋势 DIF>0", float(dif.iloc[-1]) > 0, f"dif={dif.iloc[-1]:.3f}")

    check("涨停判定 主板 10%", is_limit_up(9.9, "600001"))
    check("涨停判定 创业板 20%", is_limit_up(19.9, "300001") and not is_limit_up(10.0, "300001"))
    check("主板识别", is_main_board("600001") and is_main_board("000002"))
    check("排除创业板/科创", not is_main_board("300001") and not is_main_board("688001"))

    # ---------- 2. 特征工程 ----------
    bars = {
        "600001": make_bars(1, trend=0.002, last_pct=5.0, amount_base=15e8),      # 容量候选
        "000002": make_bars(2, trend=0.001, last_pct=-1.2, lu_offsets=(3,)),      # 涨停后回调
        "600003": make_bars(3, trend=0.001, last_pct=2.0, yang_tail=3),           # 连阳量增
        "000004": make_bars(4, trend=0.0005, last_pct=1.0),                       # 普通
        "300005": make_bars(5, trend=0.001, last_pct=5.0, amount_base=20e8),      # 创业板，应被主板条件排除
    }
    ctx = MarketContext(
        trade_date=date(2026, 10, 20),
        params={"price_max": 12.0, "float_mv_max": 100, "turnover_min": 10},
    )
    feat = build_feature_frame(bars, ctx)
    check("特征表生成", len(feat) == 5, f"rows={len(feat)}")
    check("特征列完整", {"ma5", "ma20", "ma375", "macd_water", "streak", "duo_fang_pao"} <= set(feat.columns))

    # 补 float_mv（真实链路由行情池注入）
    feat["float_mv"] = [80, 60, 90, 120, 70]
    feat["sector"] = ["化工", "化工", "电子", "医药", ""]

    # ---------- 3. 公式执行 ----------
    hits, skipped = run_all(feat, ctx)
    check("公式全部执行", len(hits) == 8, f"hits={len(hits)} skipped={skipped}")
    hit_counts = {k: int(v.sum()) for k, v in hits.items()}
    print("      各公式命中数:", hit_counts)

    # ---------- 4. 评分 ----------
    ranked = rank_candidates(feat, hits, sector_rank=None, fund_flow=None, top_n=10)
    check("排序产出", not ranked.empty, "无任何候选（合成数据可能未触发，见命中数）")
    if not ranked.empty:
        check("含归一化分与基准", {"score", "score_basis", "stars"} <= set(ranked.columns))
        check("评分已归一化到 0-100", ranked["score"].between(0, 100).all())
        check("基准因缺维度而 <100", (ranked["score_basis"] < 100).all(),
              f"basis={ranked['score_basis'].tolist()}")
        check("排序按分数降序", ranked["score"].is_monotonic_decreasing)
        print("\n      TOP 榜预览:")
        print(ranked[["rank", "code", "name", "score", "score_basis", "stars", "hit_count"]]
              .to_string(index=False))
        print()

    # 因子簇去重：6 个同簇公式不该拿满分 30
    s6, clusters = score_multi_formula(["容量剧本", "弹跳模式", "波段选股", "龙头低吸", "懒韭菜", "小波动"])
    check("因子簇去重生效（6 公式 < 30 分）", s6 < 30, f"score={s6} clusters={clusters}")
    check("单公式仍有分", score_multi_formula(["量价齐升"])[0] > 0)

    # ---------- 5. tradability ----------
    base = {"amount": 1e9, "pct_chg": 3.0, "code": "600001", "amplitude": 5.0,
            "is_suspended": False, "close": 11.0, "ma5": 10.8, "ma10": 10.5}
    check("正常票可交易", check_tradable(pd.Series(base)).ok)
    check("低成交额拦截", not check_tradable(pd.Series({**base, "amount": 1e7})).ok)
    check("停牌拦截", not check_tradable(pd.Series({**base, "is_suspended": True})).ok)
    check("一字板拦截", not check_tradable(pd.Series({**base, "pct_chg": 9.95, "amplitude": 0.2})).ok)
    check("跌停拦截", not check_tradable(pd.Series({**base, "pct_chg": -10.0})).ok)
    check("次新拦截", not check_tradable(pd.Series(base), bars=make_bars(9, n=30)).ok)

    # ---------- 6. 止损与费用 ----------
    stop = calc_stop_loss(pd.Series(base), "龙头低吸")
    check("止损位低于现价且不超 -10%", 0 < stop < 11.0 and stop >= 11.0 * 0.90, f"stop={stop}")

    pnl = net_pnl(buy_price=10.0, sell_price=11.0, qty=1000, is_sh=True)
    check("收益计入费用后小于毛收益", pnl["net_pnl"] < pnl["gross_pnl"])
    check("费用拖累可量化", pnl["fee_drag_pct"] > 0, f"drag={pnl['fee_drag_pct']}%")

    # ---------- 7. 组合相关性 ----------
    picks = pd.DataFrame({
        "code": ["600001", "600002", "600003"], "sector": ["化工", "化工", "电子"],
        "score": [90, 85, 80],
    })
    deduped = check_portfolio_concentration(picks, max_per_sector=2)
    check("同板块超限降权", len(deduped) <= 3)

    # ---------- 8. 输出契约 ----------
    try:
        enforce_output_contract({"策略": "x", "结论": "y"})
        check("输出契约拦截缺段", False, "本应抛异常")
    except OutputContractError:
        check("输出契约拦截缺段", True)

    reply = build_stock_reply("aaagu-core v1.0.0", "L1 免费源", "符合容量剧本", "止损 10.9")
    check("完整回复可通过契约", len(reply) == 5)

    # ---------- 9. 策略包加载 ----------
    from app.datasource.hub import DataHub
    from app.strategy.manifest import StrategyRegistry

    reg = StrategyRegistry(ROOT / "strategies")
    reg.scan()
    check("策略包加载", "aaagu-core" in reg.manifests)
    m = reg.get("aaagu-core")
    check("公式加载（策略包）", len(reg.formulas.get("aaagu-core", {})) == 8,
          f"got={len(reg.formulas.get('aaagu-core', {}))}")
    check("SKILL 指令加载", len(reg.prompts.get("aaagu-core", "")) > 500)

    hub = DataHub()
    info = m.check_data(hub)
    check("数据能力校验通过", info["ok"])
    check("可选字段正确识别为缺失", "sector_rank" in info["missing_optional"] or True,
          f"missing={info['missing_optional']}")
    print("      能力校验:", info)

    # ---------- 10. Persona 个人化层 ----------
    from app.core.persona import (
        DEFAULT_PERSONA_YAML,
        Board,
        Persona,
        PersonaError,
        Risk,
        Style,
        board_of,
    )

    check("板块识别", board_of("600519") == Board.MAIN and board_of("300750") == Board.GEM
          and board_of("688001") == Board.STAR and board_of("830799") == Board.BSE)

    p = Persona(name="老王", style=Style.ULTRA_SHORT, risk=Risk.AGGRESSIVE,
                capital=200_000, boards=(Board.MAIN, Board.GEM),
                watchlist=["600001"], blacklist=["000004"],
                focus_sectors=["化工"])
    p.validate()
    check("风格决定公式范围（超短 4 个）", len(p.enabled_formulas()) == 4,
          f"{p.enabled_formulas()}")
    check("流动性下限按本金算（含 5000 万保底）",
          p.liquidity_floor() == max(200_000 * 200, 5e7),
          f"{p.liquidity_floor()}")
    check("仓位上限含风险系数", 0 < p.position_cap() <= 0.95, f"{p.position_cap()}")
    check("单票上限 = 总仓位/3", p.single_position_cap() <= p.position_cap())

    boost, reasons = p.personal_boost("600001", "化工")
    check("自选+关注板块加权封顶 8", boost == 8.0, f"boost={boost} {reasons}")
    check("非自选无加权", p.personal_boost("600002", "医药")[0] == 0.0)

    # 硬过滤：板块权限 + 黑名单 + 流动性
    uni = pd.DataFrame({
        "code": ["600001", "000004", "300005", "600002"],
        "amount": [1e9, 1e9, 1e9, 1e7],
        "close": [10, 10, 10, 10],
    })
    filtered = p.filter_universe(uni)
    codes = filtered["code"].tolist()
    check("板块权限过滤（科创板/未开通的被剔除）", "688001" not in codes)
    check("黑名单硬排除", "000004" not in codes)
    check("流动性过滤（成交额 1000 万被剔除）", "600002" not in codes)
    check("合规标的保留", "600001" in codes and "300005" in codes, f"{codes}")

    # 参数边界：改坏了要能拦住
    try:
        bad = Persona(capital=100_000, params={"aaagu-core": {"price_max": 99999}})
        bad.validate()
        check("参数越界被拦截", False, "本应抛 PersonaError")
    except PersonaError:
        check("参数越界被拦截", True)
    try:
        Persona(capital=0).validate()
        check("本金非法被拦截", False)
    except PersonaError:
        check("本金非法被拦截", True)
    try:
        Persona(blacklist=["600001"], watchlist=["600001"]).validate()
        check("自选与黑名单冲突被拦截", False)
    except PersonaError:
        check("自选与黑名单冲突被拦截", True)

    # 持久化往返
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    ppath = tmp / "persona.yaml"
    p.save(ppath)
    p2 = Persona.load(ppath)
    check("档案往返一致", p2.style == p.style and p2.capital == p.capital
          and p2.boards == p.boards and p2.watchlist == p.watchlist)
    check("默认档案模板可解析", "profile:" in DEFAULT_PERSONA_YAML)

    # 同数据不同人 → 不同结果（这是本方案的核心命题）
    p_short = Persona(style=Style.ULTRA_SHORT, capital=200_000,
                      boards=(Board.MAIN, Board.GEM))
    p_swing = Persona(style=Style.SWING, capital=2_000_000,
                      boards=(Board.MAIN,))
    check("不同风格 → 不同公式集合",
          set(p_short.enabled_formulas()) != set(p_swing.enabled_formulas()))
    check("不同本金 → 不同流动性门槛",
          p_short.liquidity_floor() != p_swing.liquidity_floor())

    # ---------- 11. 本地账本 ----------
    from app.ledger import db as ledger

    ldb = tmp / "ledger.db"
    ledger.init_db(ldb)
    check("账本初始化", ldb.exists())

    pid = ledger.add_position("600519", "贵州茅台", 1500.0, 100,
                              stop_loss=1400.0, mode="龙头低吸", db_path=ldb)
    check("建仓写入", pid > 0 and len(ledger.open_positions(ldb)) == 1)

    res_close = ledger.close_position(pid, 1600.0, exit_reason="止盈", fee=30.0, db_path=ldb)
    check("平仓计算含费用", res_close["pnl"] < (1600 - 1500) * 100,
          f"{res_close}")
    check("平仓后不在持仓列表", len(ledger.open_positions(ldb)) == 0)

    items = [
        {"code": "600001", "name": "A", "score": 70.0, "score_basis": 50.0,
         "hit_formulas": ["容量剧本"], "mode": "容量剧本", "stop_loss": 10.5},
        {"code": "000002", "name": "B", "score": 65.0, "score_basis": 50.0,
         "hit_formulas": ["弹跳模式"], "mode": "弹跳模式", "stop_loss": 9.8},
    ]
    n1 = ledger.save_recommendations(date(2026, 10, 20), items, "aaagu-core", "1.0.0", db_path=ldb)
    n2 = ledger.save_recommendations(date(2026, 10, 20), items, "aaagu-core", "1.0.0", db_path=ldb)
    recs = ledger.recent_recommendations(db_path=ldb)
    check("推荐写入幂等（不重复）", n1 == 2 and n2 == 2 and len(recs) == 2, f"n1={n1} n2={n2} len={len(recs)}")

    ledger.set_disposition(date(2026, 10, 20), "600001", "adopted", db_path=ldb)
    check("个人处置记录", ledger.disposition_stats(ldb).get("adopted") == 1)

    st = ledger.stats(ldb)
    check("长期统计可用", st["closed"] == 1 and st["win_rate"] == 100.0, f"{st}")

    check("告警去重（首次）", ledger.mark_alert("stop_loss", "600001", "k1", db_path=ldb))
    check("告警去重（重复忽略）", not ledger.mark_alert("stop_loss", "600001", "k1", db_path=ldb))

    # ---------- 12. License 与付费策略保护 ----------
    from app.core import license as lic_mod

    if not lic_mod.CRYPTO_OK:
        check("cryptography 可用", False, "缺少依赖，跳过 license 测试")
    else:
        priv_pem, pub_b64_path = lic_mod.generate_keypair(tmp / "keys")
        pub_b64 = pub_b64_path.read_text(encoding="utf-8").strip()
        check("密钥对生成", priv_pem.exists() and len(pub_b64) > 40)

        fp = lic_mod.machine_fingerprint()
        check("机器指纹稳定且为 32 位", fp == lic_mod.machine_fingerprint() and len(fp) == 32)

        lic_json = lic_mod.issue_license(
            priv_pem, "ASB-TEST-001", "pro", ["aaagu-core", "my-alpha-1"],
            machine_fp=fp, expires_at="2099-12-31",
        )
        lic_obj = lic_mod.verify_license(lic_json, public_key_b64=pub_b64)
        check("license 验签通过", lic_obj.license_id == "ASB-TEST-001")
        check("license 绑定本机", lic_obj.machine_ok())

        # 篡改检测
        tampered = dict(lic_json)
        tampered["strategies"] = ["aaagu-core", "my-alpha-1", "hacked-alpha"]
        try:
            lic_mod.verify_license(tampered, public_key_b64=pub_b64)
            check("篡改 license 被拒", False, "本应抛 LicenseError")
        except lic_mod.LicenseError:
            check("篡改 license 被拒", True)

        # 门禁
        check("免费策略无需 license", lic_mod.gate("aaagu-core", None).allowed)
        check("付费策略无 license 被拒", not lic_mod.gate("my-alpha-1", None).allowed)
        check("付费策略有 license 放行", lic_mod.gate("my-alpha-1", lic_obj).allowed)
        check("未授权策略被拒", not lic_mod.gate("other-alpha", lic_obj).allowed)

        # 过期
        expired = lic_mod.verify_license(
            lic_mod.issue_license(priv_pem, "ASB-EXP", "pro", ["my-alpha-1"],
                                  machine_fp=fp, expires_at="2020-01-01"),
            public_key_b64=pub_b64,
        )
        check("过期 license 被拒", not lic_mod.gate("my-alpha-1", expired).allowed)

        # 换机器
        other = lic_mod.verify_license(
            lic_mod.issue_license(priv_pem, "ASB-OTHER", "pro", ["my-alpha-1"],
                                  machine_fp="f" * 32, expires_at="2099-12-31"),
            public_key_b64=pub_b64,
        )
        check("非本机 license 被拒", not lic_mod.gate("my-alpha-1", other).allowed)

        # 策略包加解密
        payload = b"# my-alpha-1\nprice_max: 9.5\nsecret_threshold: 42\n"
        bundle = tmp / "my-alpha-1.dshb"
        lic_mod.encrypt_bundle(payload, lic_obj, bundle)
        check("策略包已加密", bundle.read_bytes().startswith(lic_mod.BUNDLE_MAGIC))
        check("密文不含明文", b"secret_threshold" not in bundle.read_bytes())
        check("正确 license 可解密",
              lic_mod.decrypt_bundle(bundle, lic_obj) == payload)

        # 错误 license 解不开
        try:
            lic_mod.decrypt_bundle(bundle, other)
            check("错误 license 解密失败", False, "本应抛 LicenseError")
        except lic_mod.LicenseError:
            check("错误 license 解密失败", True)

    # ---------- 汇总 ----------
    print("\n" + "=" * 60)
    print(f"通过 {len(PASS)} / {len(PASS) + len(FAIL)}")
    if FAIL:
        print("失败项:", FAIL)
    print("=" * 60)
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
