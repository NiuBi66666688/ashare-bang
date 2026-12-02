"""全局配置与不可越的红线常量（个人桌面版）。

设计原则（写死在代码里，不靠提示词约束）：
1. 数字由代码算，语言由模型说 —— LLM 不参与任何数值计算。
2. 本地优先 —— 数据只在自己机器上，断网也能用，不依赖任何服务器。
3. 数据是你的 —— 全部落本地文件，能看见、能改、能备份、能带走。
4. 个人化参与计算 —— Persona 直接改变公式口径与排序，不是"设置页"。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


def _app_dir() -> Path:
    """应用数据目录。Windows 用 %LOCALAPPDATA%，其他平台用 ~/.ashare-bang。

    可以用 ASHARE_DATA_DIR 覆盖（便携版/U 盘模式就靠它）。
    """
    override = os.getenv("ASHARE_DATA_DIR")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = os.getenv("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")
        return Path(base) / "AShareBang"
    return Path.home() / ".ashare-bang"


APP_DIR = _app_dir()

# 代码仓库位置（开发时用；打包后策略包会被复制到 APP_DIR）
CODE_DIR = Path(__file__).resolve().parents[3]

DATA_DIR = APP_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
REPORT_DIR = APP_DIR / "reports"
NOTE_DIR = APP_DIR / "notes"
STRATEGY_DIR = APP_DIR / "strategies"      # 用户可改的策略包
LEDGER_DB = APP_DIR / "ledger.db"
PERSONA_FILE = APP_DIR / "persona.yaml"
SECRETS_DB = APP_DIR / "secrets.db"
LOG_DIR = APP_DIR / "logs"

# 开发期：APP_DIR 下没有策略包时，回退到代码仓库里的内置策略
BUILTIN_STRATEGY_DIR = CODE_DIR / "strategies"


class DataTier(str, Enum):
    """数据源等级 —— 决定能跑哪些公式、评分基准是多少。"""

    L1_FREE = "L1"      # 免费源：日线级，无板块/资金流/竞价
    L2_PRO = "L2"       # Tushare 级：有板块/资金流/财务
    L3_INST = "L3"      # iFinD 级：有热搜/竞价 L2/筹码


TIER_SCORE_BASIS: dict[DataTier, float] = {
    DataTier.L1_FREE: 65.0,
    DataTier.L2_PRO: 85.0,
    DataTier.L3_INST: 100.0,
}

# 输出契约：涉及个股的回复必须包含这些段，缺一段就不允许发出。
# 个人工具也保留 —— 它是自证材料（复盘"我当时为什么买"）。
REQUIRED_OUTPUT_SECTIONS: tuple[str, ...] = ("策略", "数据", "结论", "风险", "声明")

DISCLAIMER_STANDARD_V1 = (
    "以上内容为策略规则的计算结果与信息整理，不构成投资建议。"
    "股市有风险，投资需谨慎。请独立判断并自行承担交易后果。"
)

# 交易成本（真实收益必须计入，否则回测/复盘系统性虚高）
FEE_COMMISSION_RATE = 0.00025   # 佣金（双向，万 2.5）
FEE_MIN_COMMISSION = 5.0        # 单笔最低佣金
FEE_STAMP_DUTY = 0.0005         # 印花税（仅卖出）
FEE_TRANSFER_RATE = 0.00001     # 过户费（沪市，双向）


@dataclass(frozen=True)
class Settings:
    app_name: str = "A股帮"
    app_version: str = "0.3.3"
    debug: bool = field(default_factory=lambda: os.getenv("DEBUG", "0") == "1")

    # 本地服务（只监听回环，不对外）
    host: str = "127.0.0.1"
    port: int = field(default_factory=lambda: int(os.getenv("ASHARE_PORT", "8765")))

    # LLM（只用于意图理解与话术，绝不用于计算）
    # 默认云端；llm_mode=local 时走 Ollama
    llm_provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "deepseek"))
    llm_api_key: str = field(default_factory=lambda: os.getenv("LLM_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", "deepseek-chat"))
    ollama_base: str = field(default_factory=lambda: os.getenv("OLLAMA_BASE", "http://127.0.0.1:11434"))
    ollama_model: str = field(default_factory=lambda: os.getenv("OLLAMA_MODEL", "qwen2.5:14b"))

    # 数据源凭证（留空则该源不启用；正式环境走 secrets.db 的 DPAPI 加密存储）
    tushare_token: str = field(default_factory=lambda: os.getenv("TUSHARE_TOKEN", ""))
    ifind_user: str = field(default_factory=lambda: os.getenv("IFIND_USER", ""))
    ifind_password: str = field(default_factory=lambda: os.getenv("IFIND_PASSWORD", ""))
    futu_host: str = field(default_factory=lambda: os.getenv("FUTU_HOST", "127.0.0.1"))
    futu_port: int = field(default_factory=lambda: int(os.getenv("FUTU_PORT", "11111")))

    # 推送（个人 webhook，5 分钟配好）
    feishu_webhook: str = field(default_factory=lambda: os.getenv("FEISHU_WEBHOOK", ""))
    wecom_webhook: str = field(default_factory=lambda: os.getenv("WECOM_WEBHOOK", ""))
    serverchan_key: str = field(default_factory=lambda: os.getenv("SERVERCHAN_KEY", ""))

    # 邮件通道。只支持「已有的邮箱账号 + 授权码」这一种用法 ——
    # 自己发信的服务器不是这个工具该管的事。
    # 端口 465 走 SSL，其余走 STARTTLS；发件人默认等于账号。
    smtp_host: str = field(default_factory=lambda: os.getenv("SMTP_HOST", ""))
    smtp_port: int = field(default_factory=lambda: int(os.getenv("SMTP_PORT", "465")))
    smtp_user: str = field(default_factory=lambda: os.getenv("SMTP_USER", ""))
    smtp_password: str = field(default_factory=lambda: os.getenv("SMTP_PASSWORD", ""))
    smtp_from: str = field(default_factory=lambda: os.getenv("SMTP_FROM", ""))
    smtp_to: str = field(default_factory=lambda: os.getenv("SMTP_TO", ""))

    # 交易日历开关。默认联网取真实日历（含节假日）；
    # 内网/离线环境设 ASHARE_NO_CALENDAR=1 则退回「周一到周五」。
    no_calendar: bool = field(default_factory=lambda: os.getenv("ASHARE_NO_CALENDAR", "") == "1")

    # 网络：Windows 上清环境变量无效（会回退读注册表代理），必须 trust_env=False
    http_timeout: int = 30
    http_retry: int = 2
    http_backoff: float = 1.5

    # 计算
    max_workers: int = field(default_factory=lambda: int(os.getenv("MAX_WORKERS", "6")))
    # 375 日线需要 375 个交易日 ≈ 545 个自然日，留缓冲到 600，
    # 否则 MA375 为 NaN、依赖它的公式会被整体跳过（踩过这个坑）
    kline_lookback_days: int = 600
    batch_api_interval: float = 0.3

    # 推送防骚扰
    push_max_per_hour: int = 10
    push_quiet_hours: tuple[tuple[str, str], ...] = (("11:30", "13:00"), ("22:00", "08:00"))

    def ensure_dirs(self) -> None:
        for d in (APP_DIR, DATA_DIR, CACHE_DIR, REPORT_DIR, NOTE_DIR,
                  STRATEGY_DIR, LOG_DIR):
            d.mkdir(parents=True, exist_ok=True)


settings = Settings()
settings.ensure_dirs()


def resolve_strategy_dir() -> Path:
    """优先用用户目录下的策略包（可改），没有则回退到内置。"""
    if STRATEGY_DIR.exists() and any(STRATEGY_DIR.glob("*/manifest.yaml")):
        return STRATEGY_DIR
    return BUILTIN_STRATEGY_DIR
