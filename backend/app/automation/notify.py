"""用户自定义推送通道。

通道配置存本地 SQLite；凭据只在本机。任何发送失败都必须返回原因，不能假装成功。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from app.automation import store


def _post_json(url: str, payload: dict[str, Any], timeout: int = 8) -> tuple[bool, str]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(1024).decode("utf-8", "replace")
            return 200 <= r.status < 300, body[:300]
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


def _post_form(url: str, payload: dict[str, str], timeout: int = 8) -> tuple[bool, str]:
    data = urllib.parse.urlencode(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(1024).decode("utf-8", "replace")
            return 200 <= r.status < 300, body[:300]
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


def _cfg(channel: dict[str, Any]) -> dict[str, Any]:
    cfg = channel.get("config") if isinstance(channel.get("config"), dict) else {}
    return cfg


def send(channel: dict[str, Any], title: str, text: str) -> dict[str, Any]:
    kind = channel.get("kind") or ""
    cfg = _cfg(channel)
    message = f"{title}\n{text}".strip()
    if kind == "system":
        return {"ok": True, "channel": "system", "detail": "本地记录"}
    if kind == "feishu":
        url = str(cfg.get("webhook") or os.getenv("FEISHU_WEBHOOK") or "")
        if not url:
            return {"ok": False, "channel": kind, "error": "未配置 webhook"}
        ok, detail = _post_json(url, {"msg_type": "text", "content": {"text": message}})
        return {"ok": ok, "channel": kind, "detail": detail}
    if kind == "wecom":
        url = str(cfg.get("webhook") or os.getenv("WECOM_WEBHOOK") or "")
        if not url:
            return {"ok": False, "channel": kind, "error": "未配置 webhook"}
        ok, detail = _post_json(url, {"msgtype": "text", "text": {"content": message}})
        return {"ok": ok, "channel": kind, "detail": detail}
    if kind == "qq":
        url = str(cfg.get("webhook") or cfg.get("url") or "")
        if not url:
            return {"ok": False, "channel": kind, "error": "未配置 QQ 机器人 webhook"}
        # QQ 官方/桥接实现的字段不同；默认按 content 发送，可在配置里用 key 指定字段。
        key = str(cfg.get("content_key") or "content")
        ok, detail = _post_json(url, {key: message})
        return {"ok": ok, "channel": kind, "detail": detail}
    if kind == "serverchan":
        key = str(cfg.get("sendkey") or cfg.get("key") or os.getenv("SERVERCHAN_KEY") or "")
        if not key:
            return {"ok": False, "channel": kind, "error": "未配置 SendKey"}
        ok, detail = _post_form(f"https://sctapi.ftqq.com/{key}.send",
                                {"title": title[:64], "desp": text})
        return {"ok": ok, "channel": kind, "detail": detail}
    if kind == "pushplus":
        token = str(cfg.get("token") or os.getenv("PUSHPLUS_TOKEN") or "")
        if not token:
            return {"ok": False, "channel": kind, "error": "未配置 PushPlus token"}
        ok, detail = _post_json("https://www.pushplus.plus/send",
                                {"token": token, "title": title[:64], "content": text,
                                 "template": "txt"})
        return {"ok": ok, "channel": kind, "detail": detail}
    return {"ok": False, "channel": kind, "error": f"未知通道：{kind}"}


def dispatch(channel_ids: list[str] | None, title: str, text: str,
             db_path=None) -> list[dict[str, Any]]:
    channels = store.list_channels(db_path)
    by_id = {c["id"]: c for c in channels}
    selected = []
    if channel_ids:
        for cid in channel_ids:
            if cid in by_id and by_id[cid]["enabled"]:
                selected.append(by_id[cid])
    if not selected:
        selected = [c for c in channels if c["enabled"]]
    if not selected:
        selected = [{"id": "system", "kind": "system", "name": "本地", "config": {}, "enabled": True}]
    return [send(c, title, text) for c in selected]


def test(channel_id: str, db_path=None) -> dict[str, Any]:
    channel = next((c for c in store.list_channels(db_path) if c["id"] == channel_id), None)
    if not channel:
        raise ValueError("推送通道不存在")
    return send(channel, "A股帮推送测试", "这是一条测试消息；收到即通道可用。")


__all__ = ["send", "dispatch", "test"]
