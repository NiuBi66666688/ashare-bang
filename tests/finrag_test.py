#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""FinRAG 金融证据库测试。"""
from __future__ import annotations

import tempfile
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.finrag import store  # noqa: E402

PASS = 0


def check(cond, label):
    global PASS
    if not cond:
        raise AssertionError(label)
    PASS += 1
    print("  ok:", label)


def main():
    with tempfile.TemporaryDirectory() as td:
        db = Path(td) / "ledger.db"
        d = store.ingest({
            "title": "贵州茅台上半年营收增长公告",
            "content": "贵州茅台发布公告。上半年营收同比增长，公司表示将继续推进渠道改革。\n\n风险提示：宏观需求波动。",
            "code": "600519", "doc_type": "announcement", "source": "上交所",
            "source_tier": "exchange", "url": "https://example.com/a",
            "published_at": "2026-08-30", "effective_at": "2026-08-30",
        }, db)
        check(d["chunks"] == 2, "文本分块")
        check(store.stats(db)["docs"] == 1, "文档入库")
        r = store.search("茅台", db_path=db)
        check(len(r["results"]) == 1, "中文两字检索")
        check(r["results"][0]["citation"].startswith("贵州茅台"), "引用元数据")
        check(r["results"][0]["source_tier"] == "exchange", "来源等级")
        r2 = store.search("茅台", as_of="2026-08-01", db_path=db)
        check(len(r2["results"]) == 0, "as_of 之前不可见")
        r3 = store.search("茅台", as_of="2026-09-01", db_path=db)
        check(len(r3["results"]) == 1, "as_of 之后可见")
        ctx = store.evidence_context("茅台", db_path=db)
        check("[E1]" in ctx["context"] and ctx["citations"], "证据上下文带 E1 引用")
        store.delete_doc(d["id"], db)
        check(store.stats(db)["docs"] == 0, "删除文档")

        # URL/HTML 入库（本地 HTTP 服务，不访问外网）
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                body = "<html><head><title>测试公告</title></head><body><p>贵州茅台公告：分红方案。</p></body></html>".encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            def log_message(self, *a):
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            u = store.ingest_url(f"http://127.0.0.1:{srv.server_port}/a", code="600519", source_tier="exchange", db_path=db)
            check(u["chunks"] == 1, "URL HTML 入库")
            rr = store.search("分红", code="600519", db_path=db)
            check(len(rr["results"]) == 1 and rr["results"][0]["title"] == "测试公告", "URL 标题/正文检索")
            store.delete_doc(u["id"], db)
        finally:
            srv.shutdown()

        a = store.ingest({"title": "营收快报A", "content": "公司营收数据。", "code": "600519", "source_tier": "exchange", "claims": [{"key": "revenue", "value": 100, "unit": "亿元", "period": "2026H1"}]}, db)
        b = store.ingest({"title": "营收快报B", "content": "公司营收数据。", "code": "600519", "source_tier": "media", "claims": [{"key": "revenue", "value": 110, "unit": "亿元", "period": "2026H1"}]}, db)
        c = store.evidence_context("营收", code="600519", db_path=db)
        check(len(c["conflicts"]) >= 1, "多来源 claim 冲突检测")
        check("冲突" in c["context"], "冲突写入证据上下文")
        store.delete_doc(a["id"], db)
        store.delete_doc(b["id"], db)
        c = store.ingest({"title": "营收快报C", "content": "公司营收数据。", "code": "600519", "source_tier": "exchange", "claims": [{"key": "revenue", "value": 100, "unit": "亿元", "period": "2026H1"}]}, db)
        d = store.ingest({"title": "营收快报D", "content": "公司营收数据。", "code": "600519", "source_tier": "media", "claims": [{"key": "revenue", "value": 10000000000, "unit": "元", "period": "2026H1"}]}, db)
        ctx2 = store.evidence_context("营收", code="600519", db_path=db)
        check(all(not (x["key"] == "revenue" and x["period"] == "2026H1") for x in ctx2["conflicts"]), "亿元/元归一后不误报")
        store.delete_doc(c["id"], db)
        store.delete_doc(d["id"], db)

        auto = store.ingest({"title": "自动抽取值公告", "content": "2026年上半年，公司营业收入100亿元，同比增长10%；归母净利润20亿元，同比下降5%。", "code": "000001", "source_tier": "exchange"}, db)
        doc = store.list_docs(code="000001", db_path=db)[0]
        check(len(doc["meta"].get("claims") or []) == 4, "公告自动抽取 4 个 claim")
        check(any(c["key"] == "revenue_yoy" and c["value"] == 10 for c in doc["meta"]["claims"]), "同比正增长")
        check(any(c["key"] == "net_profit_yoy" and c["value"] == -5 for c in doc["meta"]["claims"]), "同比下降为负")
        hy = store.search("营收", code="000001", db_path=db)
        check(len(hy["results"]) == 1, "营收同义词命中营业收入")
        store.delete_doc(auto["id"], db)
    print(f"FINRAG_TEST: OK ({PASS})")


if __name__ == "__main__":
    main()
