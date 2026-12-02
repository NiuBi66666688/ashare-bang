# 第三方组件与许可声明

A股帮（下称"本软件"）是一个**独立分发**的桌面应用。它的对话与插件运行时基于
DeepSeek Harness 构建，并按上游许可做了本地修改。

## DeepSeek Harness

- 项目：https://github.com/deepseek-ai/deepseek-harness
- 许可：MIT License，Copyright (c) 2026 DeepSeek
- 全文见安装目录下 `LICENSE-DeepSeek-Harness.txt`

本软件对上游产物做了以下修改（MIT 允许，但需声明）：

1. `resources/app.asar` 内 `package.json` 的应用标识改为 A股帮（`com.asharebang.desktop`），
   并移除了指向 `harness.deepseek.com` 的强制升级策略。
2. `resources/app.asar` 内 `lib/main.js` 的默认数据目录由 `~/.dsh` 改为 `~/.ashare-bang`，
   并在启动时注入 A股帮引擎所需的环境变量。
3. 可执行文件改名为 `AShareBang.exe`，替换了窗口/托盘图标，移除了原自动更新配置。
4. 界面文案、窗口标题、菜单与「关于」面板中的产品名做了替换，使其呈现为 A股帮。
5. 追加了自有插件 `dsh-plugin-ashare-tools`（MCP 引擎桥接与提示词）
   与 `dsh-plugin-ashare-panel`（侧边栏入口与五个页签），
   以及本地 Python 选股引擎（`resources/ashare/`）。

**商标说明**：DeepSeek、DeepSeek Harness 是其权利人的商标。本软件仅以"基于
DeepSeek Harness 构建"作事实性说明，不代表 DeepSeek 官方出品、背书或支持。

## Electron / Chromium

- Electron：MIT License，Copyright (c) Electron contributors / OpenJS Foundation
- Chromium：BSD 3-Clause 及若干第三方许可
- 全文见安装目录下 `LICENSE.electron.txt` 与 `LICENSES.chromium.html`

## 其它随附组件

| 组件 | 用途 | 许可 |
| --- | --- | --- |
| 7-Zip | 解压支持 | GNU LGPL + unRAR 限制条款，见 `7zip-installer-*.txt` |
| LibreOffice Kit | 文档读写（上游能力，本软件未主动使用） | MPL 2.0 |
| Python 及 pandas / numpy / akshare | 选股引擎运行环境（**由用户自行安装，不随本软件分发**） | PSF / BSD / MIT / Apache-2.0 |

## 数据来源

行情数据来自公开免费接口（新浪财经、东方财富等）。本软件不存储、不分发这些数据，
仅在本机做即时计算。数据可能存在延迟、缺失或错误，**不构成投资建议**。

## 本软件自有部分

`resources/ashare/` 下的选股引擎、策略包与面板代码为自有实现，
不含任何上游受限代码。策略包的口径与公式在 `strategies/*/manifest.yaml`
与 `formulas.py` 中公开可查。
