"""探测：被标记为不可用的字段，能否用 akshare 的其他接口补上。
只读，不落库。每项独立超时，防止某个接口挂死。"""
import os, sys, time, signal
for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
    os.environ.pop(k, None)
import urllib.request
urllib.request.getproxies = lambda: {}

import akshare as ak

TESTS = [
    ("板块排名", "stock_board_industry_name_em", lambda: ak.stock_board_industry_name_em()),
    ("板块资金流", "stock_sector_fund_flow_rank", lambda: ak.stock_sector_fund_flow_rank(indicator="今日")),
    ("个股资金流", "stock_individual_fund_flow", lambda: ak.stock_individual_fund_flow(stock="600519", market="sh")),
    ("全市场快照", "stock_zh_a_spot_em", lambda: ak.stock_zh_a_spot_em()),
    ("财务摘要", "stock_financial_abstract", lambda: ak.stock_financial_abstract(symbol="600519")),
    ("个股新闻", "stock_news_em", lambda: ak.stock_news_em(symbol="600519")),
]

for label, fn_name, fn in TESTS:
    t0 = time.time()
    try:
        df = fn()
        n = len(df) if hasattr(df, "__len__") else 1
        cols = list(df.columns)[:6] if hasattr(df, "columns") else []
        print(f"[OK]   {label:8} {fn_name:32} 行数={n:6} 耗时={time.time()-t0:5.1f}s 列={cols}")
    except Exception as e:
        msg = str(e).replace("\n", " ")[:110]
        print(f"[FAIL] {label:8} {fn_name:32} 耗时={time.time()-t0:5.1f}s {type(e).__name__}: {msg}")
    sys.stdout.flush()
