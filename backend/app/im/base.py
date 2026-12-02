"""统一消息网关：渠道差异只存在于 Adapter，编排层与计算层完全不知道消息来自哪里。

入站：飞书/企微/QQ/公众号 webhook → 验签 → 归一化 → 幂等去重 → Orchestrator
出站：Orchestrator → 按渠道能力裁剪格式 → Adapter 发送

合规要点（写进代码，不靠自觉）：
- 微信个人号（wechaty/hook）坚决不接 —— 违反协议、批量封号、平台连带
- 每条涉及个股的出站消息，必须过 OutputContract 校验，缺段不发送
"""

from __future__ import annotations

import hashlib
import time
from abc import ABC, abstractmethod
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, time
from enum import Enum
from typing import Any

from app.core.config import DISCLAIMER_STANDARD_V1, REQUIRED_OUTPUT_SECTIONS


class Channel(str, Enum):
    FEISHU = "feishu"          # 飞书：自建应用机器人，卡片能力最强
    WECOM = "wecom"            # 企业微信：自建应用
    QQ = "qq"                  # QQ 开放平台机器人（非个人号协议）
    WECHAT_MP = "wechat_mp"    # 微信公众号：服务号/订阅消息
    WEB = "web"                # 平台自有控制台


# 各渠道能力 —— 出站时据此裁剪，避免"发了但显示不出来"
CHANNEL_CAPABILITY: dict[Channel, dict[str, bool]] = {
    Channel.FEISHU: {"card": True, "markdown": True, "buttons": True, "file": True, "max_len": 30000},
    Channel.WECOM: {"card": True, "markdown": True, "buttons": False, "file": True, "max_len": 2048},
    Channel.QQ: {"card": False, "markdown": False, "buttons": False, "file": False, "max_len": 1000},
    Channel.WECHAT_MP: {"card": False, "markdown": False, "buttons": False, "file": False, "max_len": 2000},
    Channel.WEB: {"card": True, "markdown": True, "buttons": True, "file": True, "max_len": 100000},
}


@dataclass
class InternalMessage:
    """归一化后的内部消息。所有渠道都转成这个结构。"""

    tenant_id: int
    user_id: int
    channel: Channel
    external_id: str            # 渠道侧唯一 id，用于幂等
    thread_id: str = ""
    text: str = ""
    attachments: list[dict[str, Any]] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)
    received_at: datetime = field(default_factory=datetime.now)

    def dedup_key(self) -> str:
        return hashlib.sha256(f"{self.channel.value}:{self.external_id}".encode()).hexdigest()[:32]


@dataclass
class OutboundMessage:
    text: str
    channel: Channel
    title: str = ""
    level: str = "info"          # info / warning / critical
    sections: dict[str, str] = field(default_factory=dict)   # 结构化输出契约
    buttons: list[dict[str, str]] = field(default_factory=list)


class OutputContractError(RuntimeError):
    """输出契约不完整 —— 涉及个股的回复缺段，禁止发出。"""


def enforce_output_contract(sections: dict[str, str]) -> None:
    """合规硬闸门：涉及个股的回复必须包含策略/数据/结论/风险/声明五段。

    这条不是提示词约束，是代码级拦截。缺一段就抛异常，消息发不出去。
    """
    missing = [s for s in REQUIRED_OUTPUT_SECTIONS if not sections.get(s)]
    if missing:
        raise OutputContractError(
            f"输出缺少必需段落：{'、'.join(missing)}。涉及个股的回复不允许发出。"
        )


class ChannelAdapter(ABC):
    """渠道适配器基类。入站解析 + 出站发送 + 签名校验。"""

    channel: Channel

    @abstractmethod
    def verify(self, headers: dict[str, str], body: bytes) -> bool:
        """验签。生产环境必须实现，否则任何人可伪造请求。"""

    @abstractmethod
    def parse_inbound(self, payload: dict[str, Any]) -> InternalMessage | None:
        """把渠道原始 payload 转成 InternalMessage。"""

    @abstractmethod
    def send(self, msg: OutboundMessage) -> bool:
        """按渠道能力裁剪后发送。"""

    # ---------- 通用能力 ----------
    def render(self, msg: OutboundMessage) -> str:
        """按渠道长度与格式能力裁剪。超长截断并提示查看完整版。"""
        cap = CHANNEL_CAPABILITY[self.channel]
        text = msg.text
        if msg.title:
            text = f"【{msg.title}】\n{text}"
        limit = cap["max_len"]
        if len(text) > limit:
            text = text[: limit - 40] + "\n…（内容过长已截断，完整版请到 Web 控制台查看）"
        if not cap["markdown"]:
            # 去掉 markdown 标记，避免 QQ/公众号显示成原始符号
            for token in ("**", "__", "###", "##", "#", "`"):
                text = text.replace(token, "")
        return text


class RateLimiter:
    """推送防骚扰：每小时上限 + 静默时段 + 幂等去重。

    不做这三件，用户三天就会关掉推送。
    """

    def __init__(self, max_per_hour: int = 10,
                 quiet: tuple[tuple[str, str], ...] = (("11:30", "13:00"), ("22:00", "08:00"))) -> None:
        self.max_per_hour = max_per_hour
        self.quiet = [(self._t(a), self._t(b)) for a, b in quiet]
        self._sent: dict[int, list[float]] = defaultdict(list)
        self._dedup: set[str] = set()

    @staticmethod
    def _t(s: str) -> time:
        h, m = s.split(":")
        return time(int(h), int(m))

    def in_quiet_hours(self, now: datetime | None = None) -> bool:
        now = now or datetime.now()
        cur = now.time()
        for start, end in self.quiet:
            if start <= end:
                if start <= cur <= end:
                    return True
            else:  # 跨零点
                if cur >= start or cur <= end:
                    return True
        return False

    def allow(self, user_id: int, dedup_key: str, level: str = "info") -> tuple[bool, str]:
        if dedup_key in self._dedup:
            return False, "重复告警，已忽略"
        if level != "critical" and self.in_quiet_hours():
            return False, "静默时段，已挂起"
        now = time.time()
        window = [t for t in self._sent[user_id] if now - t < 3600]
        self._sent[user_id] = window
        if len(window) >= self.max_per_hour and level != "critical":
            return False, f"已达每小时上限 {self.max_per_hour} 条，建议合并为摘要"
        self._sent[user_id].append(now)
        self._dedup.add(dedup_key)
        return True, "OK"


def build_stock_reply(
    strategy: str,
    data_note: str,
    conclusion: str,
    risk: str,
    extra: str = "",
) -> dict[str, str]:
    """组装符合输出契约的段落。所有涉及个股的回复都必须走这里。"""
    sections = {
        "策略": strategy,
        "数据": data_note,
        "结论": conclusion,
        "风险": risk,
        "声明": DISCLAIMER_STANDARD_V1,
    }
    if extra:
        sections["补充"] = extra
    enforce_output_contract(sections)
    return sections


def sections_to_text(sections: dict[str, str]) -> str:
    order = list(REQUIRED_OUTPUT_SECTIONS)
    lines: list[str] = []
    for key in order:
        if key in sections:
            lines.append(f"【{key}】{sections[key]}")
    for key, val in sections.items():
        if key not in order:
            lines.append(f"【{key}】{val}")
    return "\n".join(lines)
