"""金融证据库：公告/新闻/政策文本入库、分块、元数据、可引用检索。

第一版使用本地 SQLite + 关键词检索，不调用外部 embedding/LLM。
"""
from __future__ import annotations

import json
import re
import urllib.request
import uuid
from html.parser import HTMLParser
from datetime import datetime
from pathlib import Path
from typing import Any

from app.ledger.db import connect

SCHEMA = """
CREATE TABLE IF NOT EXISTS financial_docs (
  id TEXT PRIMARY KEY,
  code TEXT DEFAULT '',
  title TEXT NOT NULL,
  doc_type TEXT DEFAULT 'announcement',
  source TEXT DEFAULT '',
  source_tier TEXT DEFAULT 'unknown',
  url TEXT DEFAULT '',
  published_at TEXT DEFAULT '',
  effective_at TEXT DEFAULT '',
  meta TEXT DEFAULT '{}',
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS financial_chunks (
  id TEXT PRIMARY KEY,
  doc_id TEXT NOT NULL,
  chunk_no INTEGER NOT NULL,
  text TEXT NOT NULL,
  created_at TEXT DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_fin_docs_code ON financial_docs(code);
CREATE INDEX IF NOT EXISTS idx_fin_chunks_doc ON financial_chunks(doc_id);
CREATE TABLE IF NOT EXISTS financial_terms (
  term TEXT NOT NULL,
  doc_id TEXT NOT NULL,
  chunk_id TEXT NOT NULL,
  PRIMARY KEY(term, chunk_id)
);
CREATE INDEX IF NOT EXISTS idx_fin_terms_term ON financial_terms(term);
"""

DOC_TYPES = {"announcement", "news", "policy", "research", "filing", "other"}
SOURCE_TIERS = {"official": 5, "exchange": 4, "broker": 3, "media": 2, "social": 1, "unknown": 0}


def _uid(prefix: str) -> str:
    return prefix + "_" + uuid.uuid4().hex[:12]


def init_schema(db_path: Path | None = None) -> None:
    with connect(db_path) as conn:
        conn.executescript(SCHEMA)


SYNONYMS = {
    "营收": ["营业收入", "营业总收入"],
    "净利": ["净利润"],
    "归母": ["归母净利润"],
    "利润": ["净利润", "归母净利润"],
}


def _terms(text: str) -> list[str]:
    text = (text or "").lower()
    out: set[str] = set()
    for w in re.findall(r"[a-z0-9_]{2,}", text):
        out.add(w)
    for run in re.findall(r"[一-鿿]+", text):
        if 1 < len(run) <= 8:
            out.add(run)
        for i in range(len(run) - 1):
            out.add(run[i:i + 2])
    return list(out)


def _query_terms(q: str) -> list[str]:
    q = (q or "").strip().lower()
    terms = set(_terms(q))
    for k, vals in SYNONYMS.items():
        if k in q:
            for v in vals:
                terms.update(_terms(v))
    return list(terms)[:32]


def _chunks(text: str, max_len: int = 800, overlap: int = 100) -> list[str]:
    text = re.sub(r"\r\n?", "\n", text or "").strip()
    if not text:
        return []
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    out: list[str] = []
    for p in paras:
        if len(p) <= max_len:
            out.append(p)
            continue
        start = 0
        while start < len(p):
            out.append(p[start:start + max_len])
            start += max_len - overlap
    return out or [text[:max_len]]


UNIT_MAP = {
    "元": ("cny", 1.0, "元"), "万元": ("cny", 1e4, "元"), "亿元": ("cny", 1e8, "元"),
    "%": ("pct", 1.0, "%"), "pct": ("pct", 1.0, "%"), "百分点": ("pct", 1.0, "%"),
    "股": ("shares", 1.0, "股"), "万股": ("shares", 1e4, "股"), "亿股": ("shares", 1e8, "股"),
    "手": ("lots", 100.0, "股"),
}


def _norm_claim(c: dict[str, Any]) -> dict[str, Any]:
    unit = str(c.get("unit") or "").strip()
    dim, factor, base = UNIT_MAP.get(unit, (("unit:" + unit) if unit else "none", 1.0, unit))
    value = c.get("value")
    normalized = value
    try:
        if isinstance(value, (int, float)):
            normalized = round(float(value) * factor, 6)
    except (TypeError, ValueError):
        normalized = value
    return {"key": str(c["key"]), "value": value, "unit": unit,
            "period": str(c.get("period") or ""), "dimension": dim,
            "base_unit": base, "norm_value": normalized}


def extract_claims(text: str, title: str = "") -> list[dict[str, Any]]:
    """规则抽取：营收/净利润/同比。只抽明确数字，不猜。"""
    text = text or ""
    period = ""
    pm = re.search(r"(20\d{2}\s*年?\s*(?:上半年|下半年|半年度|一季度|二季度|三季度|四季度|1-9月|前三季度|年度|全年)?)", text)
    if pm:
        period = re.sub(r"\s+", "", pm.group(1))
    out: list[dict[str, Any]] = []
    def add(key, value, unit, idx, length):
        try:
            v = float(value)
        except (TypeError, ValueError):
            return
        out.append({"key": key, "value": v, "unit": unit, "period": period,
                    "source": "rule", "confidence": 0.55,
                    "evidence": text[max(0, idx - 40): idx + length + 60]})
    money = [
        ("revenue", r"(营业收入|营业总收入|营收)[^。；]{0,30}?([0-9]+(?:\.[0-9]+)?)\s*(亿元|万元|元)"),
        ("net_profit", r"(归属于上市公司股东的净利润|归母净利润|净利润)[^。；]{0,30}?([0-9]+(?:\.[0-9]+)?)\s*(亿元|万元|元)"),
    ]
    for key, pat in money:
        for m in re.finditer(pat, text):
            add(key, m.group(2), m.group(3), m.start(), len(m.group(0)))
    yoy = [
        ("revenue_yoy", r"(营业收入|营业总收入|营收)[^。；]{0,20}?(?:同比|比上年同期)(增长|下降|减少|增加)?\s*([0-9]+(?:\.[0-9]+)?)%"),
        ("net_profit_yoy", r"(归属于上市公司股东的净利润|归母净利润|净利润)[^。；]{0,20}?(?:同比|比上年同期)(增长|下降|减少|增加)?\s*([0-9]+(?:\.[0-9]+)?)%"),
    ]
    for key, pat in yoy:
        for m in re.finditer(pat, text):
            v = float(m.group(3))
            if m.group(2) in ("下降", "减少"):
                v = -v
            add(key, v, "%", m.start(), len(m.group(0)))
    seen = set()
    uniq = []
    for c in out:
        sig = (c["key"], c["value"], c["unit"], c["period"])
        if sig in seen:
            continue
        seen.add(sig)
        uniq.append(c)
    return uniq


def _claims_meta(body: dict[str, Any], meta: dict[str, Any]) -> dict[str, Any]:
    claims = body.get("claims")
    if not claims and body.get("extract_claims", True) and body.get("content"):
        claims = extract_claims(str(body.get("content") or ""), str(body.get("title") or ""))
    if not claims:
        return meta
    if not isinstance(claims, list):
        raise ValueError("claims 必须是数组")
    out = []
    for c in claims:
        if not isinstance(c, dict) or not c.get("key"):
            raise ValueError("claim 需要 key")
        item = _norm_claim(c)
        item["source"] = str(c.get("source") or "manual")
        item["evidence"] = str(c.get("evidence") or "")
        item["confidence"] = float(c.get("confidence") or (0.55 if item["source"] == "rule" else 1.0))
        out.append(item)
    meta = dict(meta or {})
    meta["claims"] = out
    meta["claim_source"] = "rule" if all(x["source"] == "rule" for x in out) else "mixed"
    return meta


def ingest(body: dict[str, Any], db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    title = str(body.get("title") or "").strip()
    content = str(body.get("content") or "").strip()
    if not title or not content:
        raise ValueError("title 和 content 必填")
    doc_type = str(body.get("doc_type") or "announcement")
    if doc_type not in DOC_TYPES:
        raise ValueError("doc_type 不合法")
    source_tier = str(body.get("source_tier") or "unknown")
    if source_tier not in SOURCE_TIERS:
        raise ValueError("source_tier 不合法")
    code = str(body.get("code") or "").strip()
    if code and not re.fullmatch(r"\d{6}", code):
        raise ValueError("code 必须是 6 位数字")
    chunks = _chunks(content)
    did = _uid("doc")
    with connect(db_path) as conn:
        conn.execute(
            "INSERT INTO financial_docs(id,code,title,doc_type,source,source_tier,url,published_at,effective_at,meta) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (did, code, title, doc_type, str(body.get("source") or ""), source_tier,
             str(body.get("url") or ""), str(body.get("published_at") or ""),
             str(body.get("effective_at") or ""),
             json.dumps(_claims_meta(body, body.get("meta") or {}), ensure_ascii=False)),
        )
        for i, text in enumerate(chunks):
            cid = _uid("chunk")
            conn.execute(
                "INSERT INTO financial_chunks(id,doc_id,chunk_no,text) VALUES (?,?,?,?)",
                (cid, did, i, text),
            )
            for term in _terms(text):
                conn.execute(
                    "INSERT OR IGNORE INTO financial_terms(term,doc_id,chunk_id) VALUES (?,?,?)",
                    (term, did, cid),
                )
    return {"id": did, "title": title, "code": code, "chunks": len(chunks),
            "doc_type": doc_type, "source_tier": source_tier}


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.title = ""
        self._in_title = False
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title += data
        text = data.strip()
        if text:
            self.parts.append(text)


def _extract_html(raw: str) -> tuple[str, str]:
    parser = _TextExtractor()
    parser.feed(raw)
    text = "\n".join(parser.parts)
    return parser.title.strip(), text.strip()


def ingest_url(url: str, code: str = "", source_tier: str = "media",
               title: str = "", doc_type: str = "news",
               published_at: str = "", effective_at: str = "",
               db_path: Path | None = None) -> dict[str, Any]:
    url = (url or "").strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("url 必须是 http/https")
    req = urllib.request.Request(url, headers={"User-Agent": "AShareBang/0.3 FinRAG"})
    with urllib.request.urlopen(req, timeout=12) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        raw = resp.read(2_000_000)
    if "pdf" in ctype:
        try:
            import io
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(raw))
            text = "\n".join((page.extract_text() or "") for page in reader.pages).strip()
        except Exception as e:  # noqa: BLE001
            raise ValueError(f"PDF 解析失败：{type(e).__name__}: {e}") from None
        if not text:
            raise ValueError("PDF 没有可提取文本（可能是扫描件）")
        return ingest({
            "title": title or url, "content": text, "code": code,
            "doc_type": doc_type, "source": url, "source_tier": source_tier,
            "url": url, "published_at": published_at, "effective_at": effective_at,
        }, db_path)
    if "html" in ctype:
        encoding = "utf-8"
        m = re.search(r"charset=([\w-]+)", ctype)
        if m:
            encoding = m.group(1)
        page_title, text = _extract_html(raw.decode(encoding, "replace"))
    else:
        page_title, text = "", raw.decode("utf-8", "replace")
    if not text:
        raise ValueError("页面没有可提取文本")
    return ingest({
        "title": title or page_title or url,
        "content": text,
        "code": code, "doc_type": doc_type, "source": url,
        "source_tier": source_tier, "url": url,
        "published_at": published_at, "effective_at": effective_at,
    }, db_path)


def list_docs(code: str = "", limit: int = 50, db_path: Path | None = None) -> list[dict[str, Any]]:
    init_schema(db_path)
    sql = "SELECT * FROM financial_docs"
    args: list[Any] = []
    if code:
        sql += " WHERE code=?"
        args.append(code)
    sql += " ORDER BY published_at DESC, created_at DESC LIMIT ?"
    args.append(int(limit))
    with connect(db_path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return [_doc_row(r) for r in rows]


def _doc_row(r) -> dict[str, Any]:
    return {"id": r["id"], "code": r["code"] or "", "title": r["title"],
            "doc_type": r["doc_type"], "source": r["source"] or "",
            "source_tier": r["source_tier"], "url": r["url"] or "",
            "published_at": r["published_at"] or "", "effective_at": r["effective_at"] or "",
            "meta": json.loads(r["meta"] or "{}"), "created_at": r["created_at"]}


def _snippet(text: str, q: str, radius: int = 90) -> str:
    pos = text.lower().find(q.lower())
    if pos < 0:
        return text[:radius * 2]
    start = max(0, pos - radius)
    end = min(len(text), pos + len(q) + radius)
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def search(q: str, code: str = "", limit: int = 8, as_of: str = "",
           db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    q = (q or "").strip()
    if not q:
        return {"ok": True, "query": q, "results": [], "docs": list_docs(code, limit, db_path)}
    terms = _query_terms(q)
    rows = []
    if terms:
        ph = ",".join("?" for _ in terms)
        sql = f"""SELECT c.*, d.title, d.code, d.source, d.source_tier, d.url,
                         d.published_at, d.effective_at, d.doc_type,
                         COUNT(DISTINCT t.term) AS hits
                  FROM financial_terms t
                  JOIN financial_chunks c ON c.id=t.chunk_id
                  JOIN financial_docs d ON d.id=c.doc_id
                  WHERE t.term IN ({ph})"""
        args: list[Any] = list(terms)
        if code:
            sql += " AND d.code=?"
            args.append(code)
        if as_of:
            sql += " AND (d.effective_at='' OR d.effective_at<=?) AND (d.published_at='' OR d.published_at<=?)"
            args.extend([as_of, as_of])
        sql += " GROUP BY c.id ORDER BY hits DESC, d.published_at DESC, c.chunk_no LIMIT ?"
        args.append(max(1, min(int(limit), 30)))
        with connect(db_path) as conn:
            rows = conn.execute(sql, args).fetchall()
    if not rows:
        like = "%" + q + "%"
        sql = """SELECT c.*, d.title, d.code, d.source, d.source_tier, d.url,
                        d.published_at, d.effective_at, d.doc_type, 0 AS hits
                 FROM financial_chunks c JOIN financial_docs d ON d.id=c.doc_id
                 WHERE (c.text LIKE ? OR d.title LIKE ?)"""
        args = [like, like]
        if code:
            sql += " AND d.code=?"
            args.append(code)
        if as_of:
            sql += " AND (d.effective_at='' OR d.effective_at<=?) AND (d.published_at='' OR d.published_at<=?)"
            args.extend([as_of, as_of])
        sql += " ORDER BY d.published_at DESC, c.chunk_no LIMIT ?"
        args.append(max(1, min(int(limit), 30)))
        with connect(db_path) as conn:
            rows = conn.execute(sql, args).fetchall()
    results = []
    for r in rows:
        title = r["title"] or ""
        score = SOURCE_TIERS.get(r["source_tier"], 0) * 10
        if q in title:
            score += 20
        score += int(r["hits"] or 0) * 3
        if q in (r["text"] or ""):
            score += 5
        results.append({
            "doc_id": r["doc_id"], "chunk_no": r["chunk_no"], "title": title,
            "code": r["code"] or "", "doc_type": r["doc_type"],
            "source": r["source"] or "", "source_tier": r["source_tier"],
            "url": r["url"] or "", "published_at": r["published_at"] or "",
            "effective_at": r["effective_at"] or "", "score": score,
            "snippet": _snippet(r["text"] or "", q),
            "citation": f"{title} / chunk {r['chunk_no']} / {r['source'] or 'unknown'}",
        })
    results.sort(key=lambda x: (-x["score"], x["doc_id"], x["chunk_no"]))
    seen = set()
    best = []
    for item in results:
        if item["doc_id"] in seen:
            continue
        seen.add(item["doc_id"])
        best.append(item)
    return {"ok": True, "query": q, "as_of": as_of, "results": best[:limit],
            "docs": list_docs(code, limit, db_path)}


def evidence_context(q: str, code: str = "", as_of: str = "", limit: int = 5,
                     db_path: Path | None = None) -> dict[str, Any]:
    """给 Agent 的证据上下文：[E1] 标题 + 来源 + 时间 + 摘要 + 引用 + 冲突。"""
    nl = chr(10)
    res = search(q, code=code, limit=limit, as_of=as_of, db_path=db_path)
    lines = []
    citations = []
    for i, r in enumerate(res.get("results") or [], 1):
        tag = f"[E{i}]"
        lines.append(f"{tag} {r['title']} | {r['source']} | {r['source_tier']} | {r['published_at']}")
        lines.append(f"    {r['snippet']}")
        lines.append(f"    citation: {r['citation']} | url: {r['url'] or '-'}")
        citations.append({"tag": tag, **r})
    conflicts = []
    doc_ids = [r["doc_id"] for r in (res.get("results") or [])]
    if doc_ids:
        with connect(db_path) as conn:
            rows = conn.execute(
                "SELECT * FROM financial_docs WHERE id IN (%s)" % ",".join("?" for _ in doc_ids),
                doc_ids,
            ).fetchall()
        groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        for r in rows:
            meta = json.loads(r["meta"] or "{}")
            for c in (meta.get("claims") or []):
                code_key = (r["code"] or "", str(c.get("key") or ""), str(c.get("period") or ""))
                if not code_key[1]:
                    continue
                groups.setdefault(code_key, []).append({
                    "value": c.get("value"), "unit": c.get("unit") or "",
                    "period": c.get("period") or "", "dimension": c.get("dimension") or "none",
                    "norm_value": c.get("norm_value"), "base_unit": c.get("base_unit") or "",
                    "doc_id": r["id"], "title": r["title"], "source": r["source"] or "",
                    "source_tier": r["source_tier"], "published_at": r["published_at"] or "",
                })
        for (cc, key, period), items in groups.items():
            dims = {i["dimension"] for i in items}
            vals = {json.dumps(i["norm_value"], ensure_ascii=False, sort_keys=True) for i in items}
            if len(dims) > 1 or len(vals) > 1:
                conflicts.append({"code": cc, "key": key, "period": period,
                                  "kind": "unit_mismatch" if len(dims) > 1 else "value_mismatch",
                                  "values": items})
                lines.append(f"[冲突] {cc} {key} {period}: " + " vs ".join(
                    f"{i['value']}{i['unit']}（归一 {i['norm_value']}{i['base_unit']}；{i['source_tier']} {i['published_at']}）" for i in items))
    return {"ok": True, "query": q, "as_of": as_of,
            "context": nl.join(lines), "citations": citations,
            "conflicts": conflicts,
            "policy": "引用证据时必须保留 [E1] 标签；摘录不能当实时行情；as_of 之后的信息不得使用；冲突必须列出，不能替用户选一个。"}


def delete_doc(doc_id: str, db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    with connect(db_path) as conn:
        conn.execute("DELETE FROM financial_chunks WHERE doc_id=?", (doc_id,))
        cur = conn.execute("DELETE FROM financial_docs WHERE id=?", (doc_id,))
    return {"ok": True, "deleted": cur.rowcount}


def stats(db_path: Path | None = None) -> dict[str, Any]:
    init_schema(db_path)
    with connect(db_path) as conn:
        docs = conn.execute("SELECT COUNT(*) AS n FROM financial_docs").fetchone()["n"]
        chunks = conn.execute("SELECT COUNT(*) AS n FROM financial_chunks").fetchone()["n"]
    return {"docs": docs, "chunks": chunks, "source_tiers": list(SOURCE_TIERS)}


__all__ = ["init_schema", "ingest", "ingest_url", "list_docs", "search", "evidence_context", "delete_doc", "stats",
           "DOC_TYPES", "SOURCE_TIERS"]
