#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""告警常驻调度：让配好的规则真的会在到点时发出来。

为什么单独一个模块而不是塞进 panel_server：
  面板服务是 HTTP 门面，它的职责是"响应请求"；定时判断是另一件事，
  混在一起会让 panel_server 变成什么都干一点的地方，也不好单独测。

四条设计约束：

  1. **幂等靠数据库，不靠内存。** 去重用 `alerts_sent.dedup_key` 的唯一索引
     （这个表和 `mark_alert()` 早就在账本里，只是之前没人调用）。进程重启、
     面板重开都不会把同一条再发一遍。

  2. **一次 tick 不无谓联网。** 止损/破均线只在**有持仓**时才算；取不到
     价格就跳过这一轮，不重试、不阻塞 —— 定时任务卡住比漏一次更糟。

  3. **发不出去要留痕。** 通道没配、webhook 返回非 2xx，都写进告警记录，
     面板上能回答"为什么我没收到"。

  4. **静默时段只约束价格类告警。** 收盘报告是用户自己指定的时间，用户把它
     设成 23:00 就是想在 23:00 收到，再用静默时段把它吞掉是越权。

诚实边界（写在这里，也写在面板上）：
  * 只跳过周末，**不认节假日** —— 节假日最多多发一次"今天还没跑复盘"的提醒。
    要精确就接交易日历，代价是每天多一次网络请求，收益不值。
  * 只在应用运行时生效。应用没开就什么都不会发，这不是缺陷而是本地优先的
    必然结果：没有服务器，就没有 7×24 的定时器。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

# 与 panel_server 保持同一套路径口径：数据只落 %LOCALAPPDATA%\AShareBang
DATA_DIR = Path(os.environ.get("ASHARE_DATA_DIR")
                or (Path(os.environ["LOCALAPPDATA"]) / "AShareBang")).resolve()
REPORT_DIR = DATA_DIR / "reports"

BACKEND_DIR = (Path(__file__).resolve().parents[1] / "backend").resolve()
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

TICK_SEC = 60          # 一分钟一次。收盘报告精确到分，够了。
PRICE_LOOKBACK = 90    # 算 MA 和最新收盘，90 个自然日足够
MAX_PRICE_CODES = 30   # 一次查价最多这么多只，防止持仓很多时把数据源打爆

# 价格类告警的额外节流。
#
# 一分钟一轮是给"收盘报告"这种纯本地判断用的；止损/破均线要拉行情，
# 每分钟对每只持仓都查一遍既没必要也不礼貌（数据源会限流）。
# 所以价格类规则：只在交易时段内、且距上次查价至少 5 分钟才真去拉。
PRICE_WINDOW = (9 * 60 + 15, 15 * 60 + 10)
PRICE_MIN_INTERVAL = 300.0
_LAST_PRICE_CHECK = 0.0

# 收盘报告的有效窗口（分钟）。过了这个窗口就不再补发 ——
# 晚上十点打开应用突然收到一条"下午三点半的收盘报告"是噪音，不是提醒。
DAILY_WINDOW_MIN = 90

# 静默时段（只作用于价格类告警）。用分钟数表示，避免和 date.time 来回转。
QUIET_SPANS = ((11 * 60 + 30, 13 * 60), (22 * 60, 24 * 60), (0, 8 * 60))

_LOCK = threading.Lock()
_STATE = {
    "running": False,
    "started_at": "",
    "last_tick": "",
    "last_error": "",
    "ticks": 0,
    "sent": 0,
}
_THREAD: threading.Thread | None = None


# ---------------------------------------------------------------------------
# 通道
# ---------------------------------------------------------------------------

def _post_json(url: str, payload: dict, timeout: int = 8) -> tuple[bool, str]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            body = r.read(2048).decode("utf-8", "replace")
            ok = 200 <= r.status < 300
            return ok, body[:300]
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}"
    except Exception as e:  # noqa: BLE001 — 推送失败不能让 tick 崩
        return False, f"{type(e).__name__}: {e}"


def _send_feishu(title: str, text: str) -> tuple[bool, str]:
    from app.core.config import settings

    url = settings.feishu_webhook
    if not url:
        return False, "FEISHU_WEBHOOK 没配"
    return _post_json(url, {"msg_type": "text", "content": {"text": f"{title}\n{text}"}})


def _send_wecom(title: str, text: str) -> tuple[bool, str]:
    from app.core.config import settings

    url = settings.wecom_webhook
    if not url:
        return False, "WECOM_WEBHOOK 没配"
    return _post_json(url, {"msgtype": "text", "text": {"content": f"{title}\n{text}"}})


def _send_serverchan(title: str, text: str) -> tuple[bool, str]:
    from app.core.config import settings

    key = settings.serverchan_key
    if not key:
        return False, "SERVERCHAN_KEY 没配"
    return _post_json(f"https://sctapi.ftqq.com/{key}.send", {"title": title, "desp": text})


def _send_email(title: str, text: str) -> tuple[bool, str]:
    """走用户自己的邮箱账号发。端口 465 用 SSL，其余走 STARTTLS。

    不发 HTML：告警正文是纯文本，转成 HTML 只会多一层转义出错的概率。
    """
    import smtplib
    from email.header import Header
    from email.mime.text import MIMEText
    from email.utils import formataddr, formatdate

    from app.core.config import settings

    if not (settings.smtp_host and settings.smtp_to):
        return False, "SMTP_HOST / SMTP_TO 没配"
    sender = settings.smtp_from or settings.smtp_user or settings.smtp_to

    msg = MIMEText(text, "plain", "utf-8")
    msg["Subject"] = Header(title, "utf-8")
    msg["From"] = formataddr((str(Header("A股帮", "utf-8")), sender))
    msg["To"] = settings.smtp_to
    msg["Date"] = formatdate(localtime=True)

    try:
        if int(settings.smtp_port) == 465:
            srv = smtplib.SMTP_SSL(settings.smtp_host, int(settings.smtp_port), timeout=12)
        else:
            srv = smtplib.SMTP(settings.smtp_host, int(settings.smtp_port), timeout=12)
        with srv:
            if int(settings.smtp_port) != 465:
                try:
                    srv.starttls()
                except smtplib.SMTPNotSupportedError:
                    pass          # 有些内网中继本来就不加密，不该因此失败
            if settings.smtp_user:
                srv.login(settings.smtp_user, settings.smtp_password)
            srv.sendmail(sender, [x.strip() for x in settings.smtp_to.split(",") if x.strip()], msg.as_string())
        return True, f"已发到 {settings.smtp_to}"
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}"


def _send_system(title: str, text: str) -> tuple[bool, str]:
    """系统通道 = 只落到本地告警记录，面板顶部会显示。

    不弹 Windows 通知：那需要一个常驻的托盘进程，而面板本身就在用户眼前。
    往系统通知中心塞一条关掉就找不回来的消息，不如在面板里留一条能翻回去的记录。
    标题由记录表自己的 kind/code 字段承载，这里不需要再用。
    """
    return True, "已记录（面板可见）"


CHANNEL_SENDERS = {
    "system": _send_system,
    "feishu": _send_feishu,
    "wecom": _send_wecom,
    "serverchan": _send_serverchan,
    "email": _send_email,
}


def dispatch(title: str, text: str, channels) -> list[dict]:
    """按通道逐个发。一个通道失败不影响其他通道。

    所有通道签名统一成 (title, text) —— 第一版让 system 只收 text，
    结果 `_send_system() missing 1 required positional argument`，
    而且这条错误只在真实发送时才出现，dry-run 是发现不了的。
    """
    results = []
    for ch in channels or ("system",):
        fn = CHANNEL_SENDERS.get(ch)
        if fn is None:
            results.append({"channel": ch, "ok": False,
                            "detail": "这个通道还没有实现（email 缺 SMTP 账号配置项）"})
            continue
        try:
            ok, detail = fn(title, text)
        except Exception as e:  # noqa: BLE001
            ok, detail = False, f"{type(e).__name__}: {e}"
        results.append({"channel": ch, "ok": ok, "detail": detail})
    return results


# ---------------------------------------------------------------------------
# 数据
# ---------------------------------------------------------------------------

def _persona():
    from app.core.persona import load_persona_or_default

    return load_persona_or_default()


def latest_report() -> tuple[dict, str]:
    """最新一份复盘报告 + 它的交易日。找不到返回 ({}, "")。"""
    if not REPORT_DIR.is_dir():
        return {}, ""
    best = None
    for p in REPORT_DIR.glob("review_*.json"):
        stem = p.stem.replace("review_", "")
        if len(stem) == 8 and stem.isdigit():
            if best is None or stem > best[0]:
                best = (stem, p)
    if best is None:
        return {}, ""
    try:
        raw = json.loads(best[1].read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}, ""
    return raw, f"{best[0][:4]}-{best[0][4:6]}-{best[0][6:]}"


def _open_positions() -> list[dict]:
    try:
        from app.ledger import db as ledger

        return ledger.list_positions(status="open")
    except Exception:  # noqa: BLE001
        return []


def _quotes(codes: list[str]) -> dict[str, dict]:
    """批量取最新收盘与均线。取不到就返回空 —— 宁可这一轮不告警。"""
    out: dict[str, dict] = {}
    if not codes:
        return out
    try:
        from app.datasource.hub import DataHub

        hub = DataHub()
        today = date.today()
        start = today - timedelta(days=PRICE_LOOKBACK)
        for code in codes[:MAX_PRICE_CODES]:
            try:
                bars = hub.daily(code, start, today)
                if bars is None or bars.empty:
                    continue
                close = float(bars["close"].iloc[-1])
                mas = {}
                for n in (5, 10, 20, 30, 60):
                    if len(bars) >= n:
                        mas[n] = round(float(bars["close"].tail(n).mean()), 3)
                out[code] = {"close": round(close, 2), "mas": mas,
                             "last_date": str(bars.index[-1])[:10]}
            except Exception:  # noqa: BLE001
                continue
    except Exception:  # noqa: BLE001
        return {}
    return out


# ---------------------------------------------------------------------------
# 生成告警
# ---------------------------------------------------------------------------

# 交易日历缓存。akshare 取一次要 1~3 秒，绝不能每个 tick 都取。
_TRADE_DAYS: set[date] | None = None
_TRADE_DAYS_ERR = ""
# 「还没取过」与「取过但失败」必须分开：前者是正常的冷启动状态，
# 后者才是要让用户看见的问题。混成一个空字符串会把两者都说成"兜底"。
_PENDING = "还没取过日历（服务起来 20 秒后第一轮检查才取）"


def _looks_like_weekday_fill(days: list[date]) -> bool:
    """判断这份"日历"是不是"每个工作日都算交易日"的兜底结果。

    第一版判据写成"所有日期都是工作日"，那是错的 —— **真日历里的交易日
    本来就都是工作日**，这个条件恒成立，等于永远判定为兜底。
    正确的判据是比数量：真日历里春节/国庆那些工作日一定缺，所以
    天数必然**少于**区间内的工作日总数。
    """
    if not days:
        return True
    lo, hi = days[0], days[-1]
    weekdays, cur = 0, lo
    while cur <= hi:
        if cur.weekday() < 5:
            weekdays += 1
        cur += timedelta(days=1)
    return len(days) >= weekdays


def _trade_days() -> set[date] | None:
    """真实交易日历。取不到就返回 None，调用方退回「周一到周五」。

    为什么要判「是不是真日历」而不是有就信：
    `FreeAdapter.trade_calendar` 自己也有兜底（akshare 挂了就返回工作日），
    所以"拿到了列表"不等于"拿到了日历"。
    """
    global _TRADE_DAYS, _TRADE_DAYS_ERR
    if _TRADE_DAYS is not None:
        return _TRADE_DAYS
    try:
        from app.core.config import settings

        if settings.no_calendar:
            _TRADE_DAYS_ERR = "ASHARE_NO_CALENDAR=1"
            return None
    except Exception:  # noqa: BLE001
        pass
    try:
        from app.datasource.free_adapter import FreeAdapter

        today = date.today()
        days = FreeAdapter.trade_calendar(
            date(today.year - 1, 12, 1), date(today.year + 1, 1, 31)
        )
        if not days:
            _TRADE_DAYS_ERR = "日历为空"
            return None
        if _looks_like_weekday_fill(days):
            _TRADE_DAYS_ERR = "数据源返回的是工作日兜底，不含节假日"
            return None
        _TRADE_DAYS = set(days)
        return _TRADE_DAYS
    except Exception as e:  # noqa: BLE001
        _TRADE_DAYS_ERR = f"{type(e).__name__}: {e}"
        return None


def is_trade_day(d: date) -> tuple[bool, str]:
    """是不是交易日，以及依据。"""
    days = _trade_days()
    if days is None:
        return d.weekday() < 5, f"周一到周五兜底（{_TRADE_DAYS_ERR or '无日历'}）"
    return d in days, "交易日历"


def _minutes(now: datetime) -> int:
    return now.hour * 60 + now.minute


def in_quiet(now: datetime) -> bool:
    m = _minutes(now)
    return any(lo <= m < hi for lo, hi in QUIET_SPANS)


def _hhmm_ok(s: str) -> bool:
    try:
        h, m = str(s).split(":")
        return 0 <= int(h) <= 23 and 0 <= int(m) <= 59
    except (ValueError, TypeError):
        return False


def daily_report_alert(persona, now: datetime) -> dict | None:
    cfg = (persona.alerts or {}).get("daily_report")
    if not cfg or not cfg.enabled or not _hhmm_ok(cfg.time):
        return None
    hh, mm = (int(x) for x in cfg.time.split(":"))
    due = hh * 60 + mm
    if _minutes(now) < due:
        return None
    if _minutes(now) - due > DAILY_WINDOW_MIN:
        return None      # 过窗不补发，见 DAILY_WINDOW_MIN 的说明
    trade, _basis = is_trade_day(now.date())
    if not trade:
        return None

    raw, day = latest_report()
    items = raw.get("items") or []
    today = now.strftime("%Y-%m-%d")
    if day == today:
        head = f"收盘报告 · {today}（共 {len(items)} 只候选）"
    elif day:
        head = f"今天（{today}）还没跑复盘，最近一份是 {day}"
    else:
        head = f"今天（{today}）还没跑复盘，本地还没有任何报告"

    lines = [head]
    for it in items[:5]:
        rank = it.get("rank")
        name = it.get("name") or ""
        code = it.get("code") or ""
        score = it.get("final_score", it.get("score"))
        stop = it.get("stop_loss")
        bits = [f"{rank}. {name}({code})" if name else f"{rank}. {code}"]
        if score is not None:
            bits.append(f"评分 {score}")
        if stop is not None:
            bits.append(f"止损 {stop}")
        lines.append(" · ".join(str(b) for b in bits))
    if len(items) > 5:
        lines.append(f"…… 另有 {len(items) - 5} 只，详见面板")
    lines.append("以上为数据整理，不构成投资建议。")
    return {
        "kind": "daily_report",
        "code": "",
        "title": f"收盘报告 {today}",
        "text": "\n".join(lines),
        "dedup": f"daily_report:{today}",
        "channels": list(cfg.channels) or ["system"],
    }


def stop_loss_alerts(persona, now: datetime) -> list[dict]:
    cfg = (persona.alerts or {}).get("stop_loss")
    if not cfg or not cfg.enabled:
        return []
    if in_quiet(now):
        return []
    positions = [p for p in _open_positions() if p.get("stop_loss")]
    if not positions:
        return []
    quotes = _quotes([p["code"] for p in positions])
    today = now.strftime("%Y-%m-%d")
    out = []
    for p in positions:
        q = quotes.get(p["code"])
        if not q:
            continue
        sl = float(p["stop_loss"])
        if q["close"] > sl:
            continue
        out.append({
            "kind": "stop_loss",
            "code": p["code"],
            "title": f"跌破止损：{p.get('name') or p['code']}",
            "text": (f"{p.get('name') or ''}({p['code']}) 最新收盘 {q['close']}，"
                     f"已跌破你设的止损位 {sl}（差 {round(q['close'] - sl, 2)}）。\n"
                     f"这是价格触发的提醒，不是卖出指令。"),
            "dedup": f"stop_loss:{p['code']}:{today}",
            "channels": list(cfg.channels) or ["system"],
        })
    return out


def break_ma_alerts(persona, now: datetime) -> list[dict]:
    cfg = (persona.alerts or {}).get("break_ma")
    if not cfg or not cfg.enabled:
        return []
    if in_quiet(now):
        return []
    n = int(cfg.ma or 5)
    positions = _open_positions()
    if not positions:
        return []
    quotes = _quotes([p["code"] for p in positions])
    today = now.strftime("%Y-%m-%d")
    out = []
    for p in positions:
        q = quotes.get(p["code"])
        if not q or n not in (q.get("mas") or {}):
            continue
        ma = q["mas"][n]
        if q["close"] >= ma:
            continue
        out.append({
            "kind": "break_ma",
            "code": p["code"],
            "title": f"跌破 MA{n}：{p.get('name') or p['code']}",
            "text": (f"{p.get('name') or ''}({p['code']}) 最新收盘 {q['close']}，"
                     f"已跌破 MA{n} {ma}。\n这是价格触发的提醒，不是卖出指令。"),
            "dedup": f"break_ma:{p['code']}:{today}:{n}",
            "channels": list(cfg.channels) or ["system"],
        })
    return out


# ---------------------------------------------------------------------------
# tick
# ---------------------------------------------------------------------------

def price_rules_allowed(now: datetime, dry: bool = False) -> tuple[bool, str]:
    """价格类规则这一轮要不要真去拉行情。dry 是用户主动要看的，不受节流约束。"""
    if dry:
        return True, ""
    trade, basis = is_trade_day(now.date())
    if not trade:
        return False, f"今天不是交易日（{basis}）"
    lo, hi = PRICE_WINDOW
    if not lo <= _minutes(now) <= hi:
        return False, "不在交易时段（09:15-15:10）"
    global _LAST_PRICE_CHECK
    gap = time.time() - _LAST_PRICE_CHECK
    if gap < PRICE_MIN_INTERVAL:
        return False, f"距上次查价 {int(gap)} 秒，未到 {int(PRICE_MIN_INTERVAL)} 秒间隔"
    _LAST_PRICE_CHECK = time.time()
    return True, ""


def tick(now: datetime | None = None, dry: bool = False,
         kinds: list[str] | None = None) -> dict:
    """跑一轮判断。

    dry=True 只算不发（面板的"预演"用它）；
    kinds 限定只跑哪几类规则（预演时想单看收盘报告，不必顺带联网查行情）。
    """
    now = now or datetime.now()
    want = set(kinds) if kinds else None
    fired, skipped, errors, notes = [], [], [], []

    try:
        persona = _persona()
    except Exception as e:  # noqa: BLE001
        _STATE["last_error"] = f"{type(e).__name__}: {e}"
        return {"ok": False, "reason": f"读不到个人档案：{e}", "fired": []}

    candidates = []
    try:
        if want is None or "daily_report" in want:
            one = daily_report_alert(persona, now)
            if one:
                candidates.append(one)
    except Exception as e:  # noqa: BLE001
        errors.append(f"收盘报告：{type(e).__name__}: {e}")

    price_kinds = {"stop_loss", "break_ma"}
    if want is not None:
        price_kinds &= want
    if price_kinds:
        allowed, why = price_rules_allowed(now, dry)
        if not allowed:
            notes.append(f"价格类告警本轮跳过：{why}")
            price_kinds = set()

    for fn, label, kind in ((stop_loss_alerts, "止损", "stop_loss"),
                            (break_ma_alerts, "破均线", "break_ma")):
        if kind not in price_kinds:
            continue
        try:
            candidates.extend(fn(persona, now) or [])
        except Exception as e:  # noqa: BLE001
            errors.append(f"{label}：{type(e).__name__}: {e}")

    for c in candidates:
        # 去重必须在发送之前：先发后记会导致 webhook 成功但数据库写失败时重复推送
        if not dry:
            try:
                from app.ledger import db as ledger

                is_new = ledger.mark_alert(
                    c["kind"], c["code"], c["dedup"],
                    channel=",".join(c["channels"]), payload={"title": c["title"]},
                )
            except Exception as e:  # noqa: BLE001
                errors.append(f"去重写入失败（这一条不发，避免重复）：{e}")
                continue
            if not is_new:
                skipped.append({"kind": c["kind"], "code": c["code"], "why": "今天已经发过"})
                continue
        results = dispatch(c["title"], c["text"], c["channels"]) if not dry else [
            {"channel": ch, "ok": True, "detail": "dry-run"} for ch in c["channels"]
        ]
        fired.append({
            "kind": c["kind"],
            "code": c["code"],
            "title": c["title"],
            "text": c["text"],
            "channels": results,
        })
        if not dry:
            with _LOCK:
                _STATE["sent"] += 1

    with _LOCK:
        _STATE["ticks"] += 1
        _STATE["last_tick"] = now.isoformat(timespec="seconds")
        _STATE["last_error"] = "；".join(errors[:3])

    return {
        "ok": True,
        "at": now.isoformat(timespec="seconds"),
        "fired": fired,
        "skipped": skipped,
        "errors": errors,
        "notes": notes,
        "dry": dry,
    }


def _loop() -> None:
    # 起线程后先等 20 秒：应用刚启动时数据源和账本都还没热，
    # 这时候去拉行情只会白等一次超时。
    time.sleep(20)
    while _STATE["running"]:
        try:
            tick()
        except Exception as e:  # noqa: BLE001 — 线程绝不能因为一轮出错就死掉
            with _LOCK:
                _STATE["last_error"] = f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=2)}"
        # 分片 sleep，停服务时不用等满一分钟
        for _ in range(TICK_SEC):
            if not _STATE["running"]:
                return
            time.sleep(1)


def start() -> bool:
    global _THREAD
    with _LOCK:
        if _STATE["running"]:
            return False
        _STATE["running"] = True
        _STATE["started_at"] = datetime.now().isoformat(timespec="seconds")
    _THREAD = threading.Thread(target=_loop, name="ashare-alert-scheduler", daemon=True)
    _THREAD.start()
    return True


def stop() -> None:
    with _LOCK:
        _STATE["running"] = False


def state() -> dict:
    with _LOCK:
        out = dict(_STATE)
    out["tick_sec"] = TICK_SEC
    out["quiet"] = [f"{lo // 60:02d}:{lo % 60:02d}-{(hi % 1440) // 60:02d}:{(hi % 1440) % 60:02d}"
                    for lo, hi in _merged_quiet()]
    out["in_quiet_now"] = in_quiet(datetime.now())
    # 日历状态只读缓存，**不在这里触发联网** —— 面板首屏不该为了显示一行字等三秒。
    # 真正的取日历发生在第一轮 tick（服务起来 20 秒后）。
    today = datetime.now().date()
    reason = _TRADE_DAYS_ERR
    if _TRADE_DAYS is not None:
        mode = "real"
    elif _TRADE_DAYS_ERR == _PENDING:
        mode = "pending"      # 还没取过，别急着说"兜底"
    else:
        mode = "fallback"
    if _TRADE_DAYS is None and not reason:
        # 冷启动时还没有任何理由可报 —— 与其留空让界面显示一个没解释的黄点，
        # 不如说清"还没取过"。第一轮 tick 之后这里会变成真正的原因。
        reason = _PENDING
        mode = "pending"
    out["calendar"] = {
        "mode": mode,
        "warm": _TRADE_DAYS is not None,
        "fallback_reason": reason,
        "today_is_trade_day": (today in _TRADE_DAYS) if _TRADE_DAYS else today.weekday() < 5,
    }
    return out


def _merged_quiet() -> list[tuple[int, int]]:
    """把跨零点的静默段并成一条。

    QUIET_SPANS 里 22:00-24:00 与 00:00-08:00 实际是同一段，
    分开显示成两条会让人以为有四个静默时段。跨天那段用 hi > 1440 表示。
    """
    zero_start = [s for s in QUIET_SPANS if s[0] == 0]
    to_midnight = [s for s in QUIET_SPANS if s[1] >= 1440]
    rest = [s for s in QUIET_SPANS if s[0] != 0 and s[1] < 1440]
    out = sorted(rest)
    if zero_start and to_midnight:
        out.append((to_midnight[0][0], 1440 + zero_start[0][1]))
    elif zero_start:
        out.extend(zero_start)
    elif to_midnight:
        out.extend(to_midnight)
    return out


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="A股帮告警调度自检")
    ap.add_argument("--once", action="store_true", help="只跑一轮并打印结果")
    ap.add_argument("--dry", action="store_true", help="只算不发")
    ap.add_argument("--at", default="", help="假装现在是这个时间，格式 HH:MM")
    a = ap.parse_args()

    fake = None
    if a.at:
        hh, mm = a.at.split(":")
        fake = datetime.now().replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
    print(json.dumps(tick(now=fake, dry=a.dry), ensure_ascii=False, indent=2))
