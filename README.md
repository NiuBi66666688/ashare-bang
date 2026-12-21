# A股帮

[![CI](https://github.com/NiuBi66666688/ashare-bang/actions/workflows/ci.yml/badge.svg)](https://github.com/NiuBi66666688/ashare-bang/actions/workflows/ci.yml)

**本地优先的 A 股 AI Agent。** 20 个领域工具挂在本地引擎上，模型负责调度与解释，不生成任何数字；下单按 A0–A4 分级授权。行情、选股、持仓、诊断、回测、策略市集与模拟交易收在一个窗口里，数据全部留在你自己电脑上。

[English](README.en.md) · [下载安装包](../../releases/latest) · [使用说明](SETUP.md) · [发行记录](RELEASE_NOTES.md)

![A股帮 主界面](assets/screenshots/dashboard.png)

首页把「新手导入」放在最上面，三步全部可以跳过：填自己的模型 API、接自己的数据源、连自己的券商。不填也能用行情、选股、持仓和回测。

---

## 两种用法，同一个引擎

| 方式 | 适合 | 说明 |
|---|---|---|
| 面板 | 目标明确 | 七个页签直接操作，全程不经过模型 |
| 对话 | 想省事 | 用自然语言说需求，Agent 调 20 个 MCP 工具完成 |

两条路径走的是同一个本地引擎，所以出来的数字完全一致——模型不参与任何计算，它只决定调哪个工具、怎么解释结果。

这不是把聊天框套在软件外面：Agent 能拿到持仓、能跑回测、能按你的策略选股，也能触发条件告警；涉及下单时，A0–A4 的授权等级决定它能做到哪一步。

## 功能

| 模块 | 说明 |
|---|---|
| 今日榜单 | 涨跌幅、成交额、换手率排行，60 秒自动刷新 |
| 智能选股 | 按策略筛选，实时剔除涨停/接近涨停的不可买标的 |
| 持仓 | 实时市值、浮动盈亏、已实现盈亏，成本与止损管理 |
| 个股诊断 | 均线/MACD/量价/止损位，用实时价而非昨收计算 |
| 策略 | 内置均线趋势演示策略；支持导入策略包、授权单号校验 |
| 告警 | 条件单（价格、涨跌幅、指标触发），本地调度 |
| 数据源 | 多路行情源健康度可视化，失败自动降级 |

---

## 界面

### 策略与策略市集

![策略页](assets/screenshots/strategy.png)

内置策略、市集里的第三方策略、以及自己写的策略本（YAML 契约 + Markdown 说明）在同一个页面管理。策略只描述口径与参数，不执行任意代码。

### 今日榜单

顶部三块是可选的一次性配置；下面是「今日推荐」与「金融自动化」——把盘前竞价、盘中扫描、盘后复盘排成定时任务，全部在本机调度。

## 技术栈

**桌面运行时**

- Electron 桌面外壳，基于 [DeepSeek Harness](https://github.com/deepseek-ai)（MIT）
- Cordis 插件框架：客户端插件注入侧边栏与页签，服务端插件注册工具与提示词
- Node.js / ES Module

**服务层**

- Python 3.12+
- 本地 HTTP JSON API（`panel_server`），仅监听 127.0.0.1
- MCP（Model Context Protocol）JSON-RPC 服务（`mcp_server`），把本地能力注册为 Agent 工具

**数据与存储**

- SQLite（WAL 模式）：持仓账本、条件单、策略、RAG 索引
- pandas / numpy：行情清洗、指标计算、回测
- 文件化缓存与 TTL 分层

**行情源**

- 新浪财经 L1（单只约 0.2s，60 秒缓存）
- 同花顺 iFinD（MCP 接入，限流时自动降级到免费 L1）
- akshare（历史日线）

**AI**

- 多 provider 并存：智谱 / 千问 / 腾讯混元 / DeepSeek / 任意 OpenAI 兼容端点
- FinRAG：本地检索增强，回答带 `[E1]` 证据编号与冲突检测
- Agent 护栏：system prompt 注入三条红线——不得自行计算任何数字、不得承诺收益、涉及个股必须输出【策略】【数据】【结论】【风险】【声明】五段

**安全**

- Windows DPAPI 加密凭据（`ctypes` + `crypt32.CryptProtectData`），密钥绑定当前用户
- 凭据文件权限 0600，写入走临时文件 + 原子替换
- 无云端上传；隐私扫描在构建阶段强制拦截本机路径、邮箱、令牌

**打包与发布**

- NSIS 3.11 安装器：per-user 安装、静默安装/卸载、自定义卸载数据确认页
- ASAR 读写与重写（纯 Python 实现 header 解析）
- 一键构建 → 发行预检 → 干净机器自动验收

---

## 架构

```
┌──────────────────────────────────────────────────┐
│ Electron 桌面外壳（A股帮 品牌）                   │
│  ├─ 客户端插件 ashare-panel                      │
│  │    7 个页签：榜单 / 选股 / 持仓 / 诊断 /       │
│  │              策略 / 告警 / 数据源              │
│  └─ 服务端插件 ashare-tools                      │
│        └─ MCP 客户端 ──┐                         │
└────────────────────────┼─────────────────────────┘
                         │ HTTP / JSON-RPC（127.0.0.1）
┌────────────────────────▼─────────────────────────┐
│ Python 引擎                                       │
│                                                   │
│  panel_server   HTTP JSON API（本地面板）         │
│  mcp_server     MCP JSON-RPC（工具注册）          │
│                                                   │
│  ├─ datasource   新浪 L1 / iFinD / akshare        │
│  ├─ strategy     选股、回测、策略包导入           │
│  ├─ ledger       SQLite 账本、持仓、盈亏          │
│  ├─ execution    模拟撮合、条件单、对账           │
│  ├─ finrag       检索、引用编号、冲突检测         │
│  └─ core         DPAPI 凭据、配置、路径           │
└───────────────────────────────────────────────────┘
```

设计取舍：桌面外壳只负责呈现与调度，全部业务规则、数据访问、加密都放在本地 Python 引擎里。这样 UI 可以替换，引擎可独立测试，也避免把凭据处理散落到渲染进程。

---

## 快速开始

### 用安装包（推荐）

1. 从 [Releases](../../releases/latest) 下载 `A股帮-公开版-*.exe`
2. 双击安装，无需管理员权限，装到当前用户目录
3. 启动后即可使用行情、选股、持仓、诊断、回测

对话功能需要你自己的模型服务：进入设置，选择服务商（智谱 / 千问 / 腾讯混元 / DeepSeek / OpenAI 兼容），填 Base URL、模型名、API Key。

### 从源码运行

前置：Node.js 20+、Python 3.12+、Windows 10/11。

```powershell
pip install -r requirements.txt
# 按 SETUP.md 配置 DSH 运行时与 public profile
```

详见 [SETUP.md](SETUP.md)。

---

## 工程实践

这个项目的发布链路是脚本化的，不靠手工点：

| 环节 | 脚本 | 作用 |
|---|---|---|
| 构建 | `tools/build_public_installer.py` | 同步引擎/后端/插件/策略 → 调 makensis → 产出安装包与 hash |
| 打包 | `tools/build_app.py` | 解析并重写 ASAR header，替换品牌资源 |
| 隐私 | `tools/public_release.py` | 白名单快照 + 扫描本机路径/邮箱/令牌，命中即失败 |
| 预检 | `tools/release_check.py` | 校验快照完整性、安装包 hash、隐私模式、验收证据 |
| 验收 | `tools/validate_public_install.ps1` | 在干净 Windows 上静默安装 → 启动 → 截图 → 隐私扫描 → 卸载 |

预检是**证据驱动**的：只有存在与当前安装包 SHA256 匹配的验收日志（含 `PRIVACY_SCAN_OK`、`app_alive=True`）时，才输出"干净 Windows 验收通过"，否则明确提示未验收。

---

## 目录结构

```
backend/app/        业务引擎（datasource / strategy / ledger / execution / finrag / core）
engine/             本地服务（panel_server HTTP、mcp_server JSON-RPC）
dsh/plugins/        Cordis 插件（客户端面板、服务端工具）
dsh/profiles/       运行配置
strategies/         策略包（含公开演示策略）
tools/              构建、打包、隐私、预检、验收脚本
```

---

## 已知限制

- 内置演示策略为 MA20 均线趋势，仅用于演示流程
- 实盘交易需要本地券商桥（示例见 `examples/broker_bridge_qmt.py`），当前默认模拟盘
- 安装包未做代码签名，首次运行可能出现 SmartScreen 提示

---

## 免责声明

本项目是投研辅助工具，不构成投资建议。内置策略仅用于演示，历史回测不代表未来收益。

---

## 测试

```powershell
pip install -r requirements-dev.txt
python -m pytest tests -q
```

覆盖涨跌停判定、K 线预处理、MA20 信号与回测记账。CI 在 Windows 上跑 Python 3.12 与 3.13 两套。

Windows 安装包通过 [SignPath Foundation](https://signpath.org/) 的免费 OSS 代码签名计划签名。

## 参与

- 想改代码：[CONTRIBUTING.md](CONTRIBUTING.md)
- 发现安全问题：[SECURITY.md](SECURITY.md)（请勿开公开 Issue）
- 版本演进：[CHANGELOG.md](CHANGELOG.md)

## 许可

本项目自身代码以 [MIT](LICENSE) 发布，Copyright (c) 2026 A股帮 Open Source Contributors。

桌面外壳基于 DeepSeek Harness（MIT）构建，其许可全文见 [LICENSE-DSH.txt](LICENSE-DSH.txt)；
对上游产物所做的修改、Electron/Chromium 等第三方组件声明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
