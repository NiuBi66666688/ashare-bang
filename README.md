# A股帮 · 个人桌面 AI 智能体

> 装在自己电脑上、用自己的数据源、按自己的风格交易、数据只在自己机器上。
> 桌面壳直接套 GitHub 开源的 **DeepSeek Harness（DSH）**，我们只做增删查改。
> 完整方案见 [`docs/实施方案.md`](docs/实施方案.md)（v0.3 套壳 DSH 版；v0.1 SaaS / v0.2 自建壳已归档到 `docs/archive/`）。

---

## 一句话

**同一套交易方法论 + 你的个人参数 = 只属于你的结论。**

如果所有人看到同一份榜单，这个工具就退化成"一个看盘软件"。

## 三条原则

**① 数字由代码算，语言由模型说**
LLM 不参与任何数值计算。均线、MACD、涨停、评分全部由 `engine` 产出；模型只负责理解意图、选工具、说人话。

**② 本地优先（Local-first）**
行情缓存、持仓账本、个人档案、策略包全在 `%LOCALAPPDATA%\AShareBang\`，可读、可改、可备份、可带走。断网仍能诊断、看历史、改参数、写复盘。

**③ 个人化参与计算，不是设置页**
`persona.yaml` 直接改变公式口径 → 命中集合 → 排序。改一个数字，榜单就变。

## 为什么套 DSH 而不是自己写壳

| | 自建壳（v0.2 方案） | 套 DSH（v0.3） |
|---|---|---|
| 工作量 | 3-4 个月（会话/流式/工具调用/审批/沙箱全自建） | 2-3 周（写 bundle + patch） |
| 维护 | 上游模型/协议一变就追 | DSH 社区跟进 |
| 桌面端 | 自己接 Tauri | `pnpm run start:desktop` 已有 |
| 风险 | 做出来可能还不如 WorkBuddy | MIT 协议，可商用 |

DSH 是 `deepseek-ai/deepseek-harness`，TypeScript，MIT，基于 **Cordis** 的 "Everything is a Plugin"。
我们的全部定制都收敛在**一个 bundle**（`dsh-plugin-ashare-tools`）里，不 fork、不改上游源码——这样上游升级时我们只需要跟着改 patch。

## 架构：三层 + 一条边界

```
┌──────────────────────────────────────────────┐
│  DSH 桌面端（Electron，上游代码，不改）        │
│  └─ ashare-bang profile                      │
│       ├─ dsh-base（上游）                     │
│       └─ dsh-plugin-ashare-tools（我们写的）   │
│            ├─ cordis.patch.yml  增删改          │
│            ├─ prompts/          注入红线        │
│            └─ MCP 客户端 → 下面                 │
└──────────────────┬───────────────────────────┘
                   │ JSON-RPC over stdio
┌──────────────────▼───────────────────────────┐
│  ashare-engine（Python，本仓 backend/）        │
│  数据源适配 · 特征工程 · 8 公式 · 评分          │
│  tradability · Persona · 账本 · 推送           │
└──────────────────┬───────────────────────────┘
                   │
┌──────────────────▼───────────────────────────┐
│  数据源（用户自备，可插拔，逐字段降级）         │
└──────────────────────────────────────────────┘
```

**边界很硬**：DSH 侧只做「对话 + 工具调度 + 界面」，`ashare-engine` 侧只做「算」。两边通过 MCP 协议通信，引擎可以单独跑、单独测、单独替换。**DSH 换成别的壳，引擎不用改一行。**

## Persona 怎么影响结果

```yaml
profile:
  style: ultra_short      # 决定启用哪 4 个公式
  capital: 200000         # 决定流动性下限（成交额 > 本金×200，保底 5000 万）
  boards: [main, gem]     # 决定能买哪些板块
params:
  aaagu-core:
    price_max: 15.0       # 覆盖策略默认的 12 元
watchlist: [600519]       # 排序 +5
blacklist: [600xxx]       # 永不推荐
focus_sectors: [半导体]    # 排序 +3
```

| Persona | 公式范围 | 流动性门槛 | 板块 |
|---|---|---|---|
| 超短 / 20 万 / 主板+创业板 | 4 个（弹跳/龙头/两点半/容量） | 5000 万 | main+gem |
| 波段 / 200 万 / 仅主板 | 4 个（波段/懒韭菜/小波动/量价齐升） | 4 亿 | main |

**同一天、同一份数据 → 两份完全不同的榜单。**（实测见 [`docs/Persona效果验证.md`](docs/Persona效果验证.md)：档案 A 152→110 只 8 公式 264s，档案 B 152→126 只 4 公式 19s，入选集合不同而非仅排序不同。）

## 快速开始

### 0. 安装版（推荐，双击就能用）

```
双击  A股帮-安装程序-0.3.2.exe
```

- 默认装到 `%LOCALAPPDATA%\Programs\AShareBang`，**不需要管理员权限**，不碰系统目录
- **重装会沿用上次的安装位置**（安装器读注册表 `HKCU\Software\AShareBang\InstallDir`）。
  想知道自己装在哪，看这个注册表值；`python tools/verify_install.py` 也会直接读它
- 独立 home：`~/.ashare-bang`。**你原有的 DeepSeek Harness 一个字节都不动**，两套可以同时装、同时开
- 桌面与开始菜单各一个快捷方式，图标是深色底 + 三根红 K 柱
- 卸载时会单独问一次「要不要连本机数据一起删」——行情缓存、持仓账本、persona 都在 `~/.ashare-bang` 和 `%LOCALAPPDATA%\AShareBang`，默认保留

**0.3.2 的改动**：面板五个页签全部落地（今日榜单 / 个股诊断 / 持仓 / 策略 / 告警），
持仓支持建仓·加仓·减仓·改·删，策略支持改参数后重跑并对比榜单变化，
告警接上了常驻调度（含飞书/企业微信/Server酱/邮件四个推送通道）。

**0.3.1 的改动**：界面完成品牌化。侧边栏、对话首页、窗口标题、菜单、关于面板、
欢迎页、favicon、PWA 清单、默认工作区目录全部是 A股帮，界面上看不到上游品牌。
模型的 provider 名（`DeepSeek-V4.1-Flash`）与账号登录仍显示 DeepSeek ——
那是真实要登录、要配 key 的服务，藏掉反而不知道怎么用。

**唯一前置**：Python 3.12+ 且装好 `pandas numpy akshare`。

```bash
pip install pandas numpy akshare
```

安装器会自己找 Python（`%LOCALAPPDATA%\Programs\Python\Python3xx`、`%PROGRAMFILES%\Python3xx` 依次探测），
找不到会弹窗提示。装好后界面能打开，但涉及行情计算的功能会提示数据不可用——不会白屏、不会崩。

> 为什么引擎要用系统 Python 而不是随包打包一个：pandas + numpy + akshare 打进去会让安装包从 120MB 涨到 350MB+，
> 而且用户机器上通常已经有了。这是有意的取舍，不是省事。

**装完自己验一遍**（19 项，含装配与引擎实测）：

```bash
python tools/verify_install.py
# 通过 19/19 → 全绿。可以启动 AShareBang.exe。
```

2026-10-21 本机实测结果：

| 项 | 结果 |
|---|---|
| 安装体积 / 文件数 | 1.1GB / 7843 |
| `app.asar` | 174.3MB，`dsh --version` 返回 0.2.1-rc.2（说明 asar 结构合法） |
| profile 预置 | 4 个 bundle，应用首次启动**没有覆盖** |
| `--dump-config` | exit=0，1306 行，`mcp-ashare-engine` 在第 1260 行 |
| 引擎被拉起 | ✅ 应用启动后进程里有 `python.exe .../resources/ashare/engine/mcp_server.py` |
| 引擎工具 | 6 个：review / diagnose / portfolio / stop_loss / strategy / alert |
| Web UI | ✅ 已建会话（`dsh.sessions.current` 落盘） |
| 原版 DSH | 5 个 bundle 未变，`~/.dsh` 未被注入 |

### A. 只跑引擎（不装 DSH，验证选股逻辑）

```bash
cd ashare-bang

# 1. 离线冒烟测试（不联网，75 项断言）
python tests/smoke_test.py

# 2. 付费策略保护链路端到端测试（不联网，30 项断言）
python tests/license_e2e.py

# 3. DSH patch 文件结构校验（不联网，19 项断言）
python tests/dsh_patch_check.py

# 4. 账本增删查改的离线验收（不联网，39 项断言，全用临时库）
python tests/ledger_crud_test.py

# 5. 面板 HTTP 接口验收（含写操作来源校验，47 项断言）
python tests/panel_api_test.py

# 6. 面板前端渲染验收（51 项断言）
node tests/panel_render_test.mjs dsh/plugins/ashare-panel/lib/client.js

# 4. 跑一次真实复盘（首次建库 4-15 分钟，之后增量很快）
cd backend && python -m app.pipeline.review 2026-10-20
# 输出：%LOCALAPPDATA%\AShareBang\reports\review_20261020.{md,json}
#       %LOCALAPPDATA%\AShareBang\ledger.db（推荐留痕）
#       %LOCALAPPDATA%\AShareBang\persona.yaml（首次自动生成，可直接编辑）
```

### B. 单独测 MCP 协议（不装 DSH）

```bash
# 手写 JSON-RPC over stdio，一行一条 JSON
echo '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{}}' | python engine/mcp_server.py
echo '{"jsonrpc":"2.0","id":2,"method":"tools/list"}' | python engine/mcp_server.py
```

### C. 装进 DSH 桌面端（**已在本机装好，直接双击即可**）

本机已经装完并验证通过。日常使用只有一步：

```
双击「启动A股帮.cmd」
```

浏览器会自动打开 `http://127.0.0.1:xxxx/?token=...`，那就是 A股帮的对话界面。

**重装 / 换机器**（幂等，可反复执行）：

```
双击「安装到DSH.cmd」
```

它背后是 `python tools/install_profile.py`，做四件事并逐项验收：
从 `web` 模板建 profile → junction 接入插件 → 写 bundles 与 patch → `--dump-config` 验层。

> **为什么用 junction 而不是 `dsh plugin add`**：pnpm 对含中文的 `link:` 路径会
> 静默装空（`hoistedDependencies: {}`），reconcile 随后报 "cannot resolve profile bundle"。
> 实测踩过这个坑，改用 `mklink /J` 绕过，代码目录始终只有桌面这一份。

> **为什么 `.cmd` 里没有中文**：cmd.exe 按系统代码页解析 `.cmd`，
> 写死中文路径（如 `D:\新建文件夹 (6)`）会被拆成乱码字节、破坏引号配对。
> 所以 `.cmd` 保持纯 ASCII，中文提示与路径探测全部交给 `tools/*.py`。

**手动方式**（不想用脚本时）：

```bash
python tools/install_profile.py --print-only     # 先看要做什么
python tools/install_profile.py                  # 执行
python tools/launch.py --check                   # 自检：DSH/引擎/Python 依赖
python tools/launch.py --no-open --port 8899     # 启动，不自动开浏览器
```

详细步骤、环境变量表、7 类排错、待验证清单见 [`dsh/profiles/ashare-bang/README.md`](dsh/profiles/ashare-bang/README.md)。

### D. 引擎自检（DSH 里"工具没出现"时先跑这个）

```bash
python tools/check_engine.py --quick   # 协议 + 6 个工具 + 本地调用，不联网
python tools/check_engine.py           # 再加一次真实选股（会联网/建库）
```

它绕过 DSH 直接对引擎做协议级体检，能把"引擎没起来"和"引擎没数据"分开——
这两件事在界面上看起来一模一样，是最容易误判的地方。

## 对 DSH 做了什么（增删查改清单）

**增 11 项**：A股帮面板（今日榜单/个股诊断/持仓/策略管理/告警配置）、启动引导、6 个 MCP 工具（`mcp-ashare-engine` 行）、license 服务、数据健康条。

**删（比原方案说的少）**：只有遥测类真的可删——`session-telemetry-otel`（已落地），
以及启用 `dsh-web-app` 层时的 `desktop-product-telemetry` / `product-analytics` / `message-feedback`。

> 上一版方案里的 `disable: experimental-worktree` 是**错的**：核对上游后确认
> `dsh-base` / `web-app` / `acp-app` / `headless` 四个内置组合包里都没有这个行 id，
> 对不存在的 id 做 disable 会让加载失败。base 本身已经很精简，"删"的空间比想象中小。

**保留**：`tool-bash` / `tool-pwsh` / `tool-fs` / `mcp-resources` / `tool-subagent` / `skill` /
`plugin-manager`（付费策略靠它装，不能删）。

**改 8 项**：品牌（Electron 层）、默认模型（**故意不覆盖**，继承 base 的 `deepseek-flash`）、
中文 persona、默认 profile、`approval.policy: ask` + `sandbox-policy` 根指向数据目录、
启动页、system prompt（`personaPrefix` + `ctx.systemPrompt.section()`）、
`working-directory.defaultDirectory`。

**查 6 个工具**：`ashare_review` / `ashare_diagnose` / `ashare_portfolio` / `ashare_stop_loss` / `ashare_strategy` / `ashare_alert`（模型看到的名字带 `mcp__engine__` 前缀）。

完整表格与**逐条核对来源**见 [`docs/实施方案.md`](docs/实施方案.md) 第 0.1 节与第 4 节。

## 付费策略：不进源码，做成插件卖

三条保护线，都在本仓实现并可验证：

1. **Ed25519 验签**——license 被改一个字节就失效（`verify_license`）
2. **AES-256-GCM 加密包 `.dshb`**——密钥由「license 签名 + 声明的机器指纹」经 HKDF 派生，换 license / 换机器都解不开，明文只在内存（`encrypt_bundle` / `decrypt_bundle`）
3. **能力门禁**——`gate()` 决定某个策略能不能加载，免费策略永远放行，付费策略缺 license 时**明确告知原因而不是静默崩**

```bash
PY=python
$PY tools/license_tool.py keygen --out keys/            # ① 一次性生成密钥对
$PY tools/license_tool.py fp                            # ② 用户机器指纹（客户端"关于"页显示）
$PY tools/license_tool.py issue --priv keys/ashare_private.pem \
    --id ASB-2026-001 --plan pro --strategies aaagu-core,my-alpha-1 \
    --fp <用户指纹> --expires 2027-10-20 --out licenses/ASB-2026-001.json   # ③ 签发
$PY tools/license_tool.py pack --src strategies/my-alpha-1 \
    --license licenses/ASB-2026-001.json --pub keys/ashare_public.b64 \
    --out dist/my-alpha-1.dshb                          # ④ 私有仓 CI 打包
$PY tools/license_tool.py verify --license licenses/ASB-2026-001.json --pub keys/ashare_public.b64
```

**诚实说清保护上限**：纯本地方案只能提高破解门槛，做不到绝对防护——SKILL.md 一旦解密到内存就可能被读走。
所以真正的选股逻辑（阈值、权重、黑名单规则）应当 **编译进二进制（Nuitka）或由服务端下发**，`.dshb` 里只放"怎么用"。
高价值策略建议走**服务端执行**（用户传持仓、服务端回结果，逻辑永不出服务器）。**这个取舍必须你来定**，见方案第 6.5 节。

## 目录

```
ashare-bang/
├── docs/
│   ├── 实施方案.md                      # ★ v0.3 套壳 DSH 版
│   ├── Persona效果验证.md                # 两份档案跑出两份榜单的实证
│   └── archive/                         # v0.1 SaaS / v0.2 自建壳
├── dsh/                                 # ★ 对 DSH 的全部定制，不 fork 上游
│   ├── plugins/ashare-tools/            # 我们的 bundle
│   │   ├── package.json                 # 声明 dsh.bundle.patch + engines.dsh
│   │   ├── cordis.patch.yml             # insert MCP 客户端 / insert prompt / disable worktree
│   │   ├── index.js                     # Cordis 插件（只探活，不算数）
│   │   └── prompts/ashare-system.md     # 三条红线 + 工具路由 + 术语口径
│   └── profiles/ashare-bang/            # 启动档案
│       ├── package.json                 # dsh.profile.bundles 有序列表
│       ├── cordis.patch.yml             # 工作目录/沙箱根/审批策略
│       └── README.md                    # 安装、环境变量、排错、待校准项
├── engine/
│   └── mcp_server.py                    # ★ 手写 JSON-RPC over stdio，零依赖，6 工具
├── backend/app/
│   ├── core/
│   │   ├── config.py                    # 本地路径、红线常量、交易费用
│   │   ├── persona.py                   # 个人化层
│   │   └── license.py                   # ★ Ed25519 + AES-GCM + gate
│   ├── datasource/                      # Adapter + 字段级能力声明 + 熔断 + 缓存
│   ├── strategy/manifest.py             # 策略加载 + 数据能力校验
│   ├── engine/                          # 特征 + 8 公式 + 归一化评分 + tradability
│   ├── ledger/db.py                     # SQLite 账本（幂等推荐、处置留痕）
│   ├── pipeline/review.py               # S1 复盘流水线（已注入 Persona）
│   └── im/base.py                       # 输出契约 + 防骚扰
├── strategies/aaagu-core/               # 内置免费策略（可复制改名成自己的）
│   ├── manifest.yaml                    # required_fields 决定数据源门槛
│   ├── SKILL.md                         # 给 LLM 的指令 + 术语词典
│   └── formulas.py
├── tools/license_tool.py                # ★ keygen/fp/issue/pack/verify（不进客户端）
├── tests/smoke_test.py                  # 75 项离线断言
├── tests/license_e2e.py                 # ★ 30 项付费保护端到端断言
├── tests/ledger_crud_test.py            # ★ 39 项账本增删查改断言
├── tests/panel_api_test.py              # ★ 47 项面板 HTTP 接口断言
├── tests/panel_render_test.mjs          # ★ 51 项面板前端渲染断言
└── tests/dsh_patch_check.py             # ★ 19 项 patch 结构断言
```

## 当前状态

| 模块 | 状态 |
|---|---|
| DataHub + 免费 Adapter + 能力声明 + 熔断 | ✅ |
| 本地行情缓存（增量，parquet→CSV 自动降级） | ✅ |
| 特征工程 + 8 公式 | ✅ |
| 归一化评分 + 因子簇递减收益去重 | ✅ |
| tradability（T+1/一字板/跌停/除权/税费） | ✅ |
| Persona 个人化层 | ✅ |
| SQLite 本地账本 | ✅ |
| S1 复盘流水线（注入 Persona + 写账本） | ✅ |
| **MCP Server（6 工具，JSON-RPC 实测通过）** | ✅ 新增 |
| **DSH bundle + profile（增删查改）** | ✅ 新增 |
| **License 验签 + `.dshb` 加密 + 门禁** | ✅ 新增 |
| **License 工具链（keygen→fp→issue→pack→verify）** | ✅ 新增 30/30 端到端 |
| **DSH 包名/字段/patch 语法核对** | ✅ 已对齐 0.2.1-rc.2 |
| **DSH patch 结构校验** | ✅ 新增 19/19 |
| 离线冒烟测试 | ✅ 75/75 |
| 面板服务自保（端口占用报错 / 宿主退出跟着退） | ✅ 9/9 |
| **DSH 实机启动（`--dump-config` 验层）** | ✅ 阶段 0 已完成 |
| **桌面安装包（245MB，免管理员）** | ✅ 阶段 3 已完成，安装后 24/24 验收全绿 |
| **浏览器端到端（真 Chrome 点五个页签）** | ✅ 14/14，`python tools/browser_e2e.py` |
| **A股帮面板：侧边栏入口 + 今日榜单 + 数据健康条** | ✅ 浏览器侧上报 `health=ok` |
| **持仓账本（增删查改：建仓/加仓/减仓/改/删/查）** | ✅ 39/39 + 129/129 |
| **榜单处置（采纳/跳过，喂个人化学习）** | ✅ |
| 个股诊断页 | ✅ 收盘/均线/MACD/止损位/可交易性，90 秒缓存 |
| 策略管理页（启用/参数/重跑对比/策略间对比） | ✅ 重跑走后台作业，不阻塞请求 |
| 告警配置页 + 常驻调度 | ✅ 五通道；按真实交易日历判断；去重靠数据库唯一索引 |
| 首次启动引导 4 步 | ✅ 判据来自真实数据 |
| 持仓止损监控 + 推送 | ✅ 止损/破均线在交易时段内每 5 分钟查一次 |
| 付费体系（license server + 私有仓流水线） | ⬜ 阶段 4 |
| Tushare / iFinD / Futu Adapter | ⬜ |
| 回测引擎 | ⬜ |

## 已知硬约束

- **`push2*.eastmoney.com` 在本机不可用**：无全市场快照、无板块排名、无资金流、无筹码集中度。
  免费版候选池靠「涨停池 + 强势池 + 炸板池」拼，约 150-200 只。
- **免费源无竞价逐笔**：竞价只能"你贴图、我按规则判读"。
- **首次建库慢**：约 152 只 × 1 秒 + 历史回溯，首次 4-15 分钟，之后增量很快。
- **DSH 版本已锁定**：`@deepseek-ai/dsh` 0.2.1-rc.2，`engines.dsh: ">=0.2.0 <0.3.0"`。
  包名、配置字段、patch 语法均已逐条核对上游源码，核对清单见 `docs/实施方案.md` 第 0.1 节。
- **`!!js` 在 `args` / `command` 上已实测可用**（原先的不确定项已消除）。
  安装版的 patch 用它做运行时探测：引擎路径从 `process.execPath` 反推，
  Python 路径逐个 `existsSync`。所以装到含中文的目录、或用户换 Python 版本都不会失效。

## 隐私

- 行情/持仓/密钥全部本地，无服务器，不上传
- API 密钥用 Windows DPAPI 加密（绑定当前账户）
- LLM 默认脱敏持仓金额，可一键切本地模型（Ollama）完全离线
- 遥测默认关闭
- **注意**：若采用服务端执行的付费策略，持仓数据会出本机——这是 6.5 节取舍的另一面

## 免责

本工具输出的是策略规则的计算结果与信息整理，不构成投资建议。个人自用不构成证券投资咨询业务，但请自行判断并承担交易后果。
