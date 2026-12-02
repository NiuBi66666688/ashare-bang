"""远程策略索引导入。

安全边界：
- 只接受 http/https，拒绝 file/内网跳转；
- 只读 index JSON，不下载/执行策略代码；
- 条目必须有 id/name/version；source 只允许 platform/certified；
- 已存在的 id 不覆盖，避免远程源覆盖本地/私有策略。
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import re
import urllib.parse
import urllib.request
from typing import Any

from app.strategy import registry as reg

MAX_BYTES = 512 * 1024
MAX_ITEMS = 200
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
SHA_RE = re.compile(r"^[a-fA-F0-9]{64}$")


def _safe_url(url: str) -> str:
    u = urllib.parse.urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.netloc:
        raise ValueError("索引地址必须是 http/https")
    if u.username or u.password:
        raise ValueError("索引地址不能带用户名/密码")
    host = u.hostname or ""
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private and host not in ("127.0.0.1", "::1"):
            raise ValueError("不允许导入内网地址")
    except ValueError as e:
        if "内网" in str(e):
            raise
    return urllib.parse.urlunparse(u)


def fetch_index(url: str, timeout: float = 10.0) -> dict[str, Any]:
    safe = _safe_url(url)
    req = urllib.request.Request(safe, headers={"User-Agent": "AShareBang-strategy-index/1", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "json" not in ctype and "text/plain" not in ctype:
            raise ValueError(f"索引响应不是 JSON（{ctype or 'unknown'}）")
        raw = resp.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("索引文件超过 512KB")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError("索引不是有效 UTF-8 JSON") from e
    if not isinstance(data, dict):
        raise ValueError("索引顶层必须是对象")
    return data


MAX_MANIFEST_BYTES = 256 * 1024


def fetch_manifest(url: str, expected_sha: str, timeout: float = 10.0) -> tuple[bytes, dict[str, Any]]:
    """下载策略 manifest，校验 sha256，并做 YAML 解析；不执行任何代码。"""
    safe = _safe_url(url)
    req = urllib.request.Request(safe, headers={"User-Agent": "AShareBang-strategy-index/1", "Accept": "application/yaml,text/yaml,text/plain,application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(MAX_MANIFEST_BYTES + 1)
        if len(raw) > MAX_MANIFEST_BYTES:
            raise ValueError("manifest 超过 256KB")
    got = hashlib.sha256(raw).hexdigest()
    if got.lower() != expected_sha.lower():
        raise ValueError("manifest sha256 不匹配")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as e:
        raise ValueError("manifest 不是 UTF-8") from e
    try:
        import yaml
        spec = yaml.safe_load(text) or {}
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"manifest YAML 解析失败：{type(e).__name__}: {e}") from e
    if not isinstance(spec, dict):
        raise ValueError("manifest 顶层必须是对象")
    return raw, spec


def _clean_item(raw: dict[str, Any], index_url: str) -> dict[str, Any]:
    sid = str(raw.get("id") or "").strip()
    if not ID_RE.fullmatch(sid):
        raise ValueError(f"非法策略 id：{sid!r}")
    source = str(raw.get("source") or "certified")
    if source not in ("platform", "certified"):
        raise ValueError(f"{sid}: source 只允许 platform/certified")
    name = str(raw.get("name") or "").strip()
    if not name or len(name) > 80:
        raise ValueError(f"{sid}: name 为空或过长")
    version = str(raw.get("version") or "").strip() or "0.0.0"
    manifest_url = str(raw.get("manifest_url") or "").strip()
    if manifest_url:
        manifest_url = _safe_url(manifest_url)
    sha = str(raw.get("sha256") or "").strip()
    if sha and not SHA_RE.fullmatch(sha):
        raise ValueError(f"{sid}: sha256 格式不对")
    if manifest_url and not sha:
        raise ValueError(f"{sid}: manifest_url 必须同时提供 sha256")
    price = 0.0
    try:
        price = max(0.0, float(raw.get("price_cny") or 0))
    except (TypeError, ValueError):
        raise ValueError(f"{sid}: price_cny 不是数字") from None
    return {
        "id": sid, "name": name, "version": version, "source": source,
        "author": str(raw.get("author") or "远程索引")[:80],
        "description": str(raw.get("description") or "")[:1000],
        "status": "available", "enabled": 0, "price_cny": price,
        "access": "paid" if price > 0 else "free",
        "license": str(raw.get("license") or "unknown")[:40],
        "review_status": "pending" if source == "certified" else "approved",
        "review_note": "来自远程索引，待审核" if source == "certified" else "",
        "min_tier": str(raw.get("min_tier") or "L1")[:8],
        "required_fields": raw.get("required_fields") if isinstance(raw.get("required_fields"), list) else [],
        "optional_fields": raw.get("optional_fields") if isinstance(raw.get("optional_fields"), list) else [],
        "spec": {"manifest_url": manifest_url, "sha256": sha, "index_name": raw.get("index_name") or ""},
        "backtest": raw.get("backtest") if isinstance(raw.get("backtest"), dict) else {},
        "tn": raw.get("tn") if isinstance(raw.get("tn"), dict) else {},
        "metadata": {"origin": "remote_index", "index_url": index_url, "manifest_url": manifest_url, "sha256": sha},
    }


def import_index(url: str, db_path=None) -> dict[str, Any]:
    data = fetch_index(url)
    items = data.get("strategies")
    if not isinstance(items, list) or not items:
        raise ValueError("索引缺少 strategies 数组")
    if len(items) > MAX_ITEMS:
        raise ValueError(f"索引条目过多（最多 {MAX_ITEMS}）")
    reg.init_schema(db_path)
    imported = 0
    skipped = 0
    errors = []
    with reg.connect(db_path) as conn:
        for raw in items:
            try:
                if not isinstance(raw, dict):
                    raise ValueError("条目不是对象")
                item = _clean_item(raw, url)
                spec = item.get("spec") or {}
                murl = str(spec.get("manifest_url") or "")
                if murl:
                    mraw, mspec = fetch_manifest(murl, str(spec.get("sha256") or ""))
                    mid = str(mspec.get("id") or "").strip()
                    if mid and mid != item["id"]:
                        raise ValueError(f"{item['id']}: manifest id 与索引不一致（{mid}）")
                    spec["manifest_validated"] = True
                    spec["manifest_sha256"] = hashlib.sha256(mraw).hexdigest()
                    spec["manifest_id"] = mid
                    item["spec"] = spec
                exists = conn.execute("SELECT id FROM strategy_catalog WHERE id=?", (item["id"],)).fetchone()
                if exists:
                    skipped += 1
                    continue
                reg._upsert(conn, item)
                imported += 1
            except ValueError as e:
                errors.append(str(e))
    return {"ok": True, "imported": imported, "skipped": skipped, "errors": errors[:20],
            "index": {"name": data.get("name") or "", "schema": data.get("schema") or "", "url": url}}
