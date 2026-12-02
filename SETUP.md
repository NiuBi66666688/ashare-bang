# A股帮 开源版：启动与模型配置

> 这是开源版说明，不包含作者的桌面配置、API Key、私有策略、账本或个人路径。

## 1. 两种版本

- **作者桌面版**：本机 DSH provider、个人数据、私有策略、历史数据都在作者电脑上。
- **开源版**：从干净 public snapshot 构建；没有任何作者 Key；首次配置全部可跳过。

## 2. 新手可以跳过什么

安装后首次打开，可以跳过：

- 大模型 API
- 数据源 API
- 券商

跳过不影响：

- 免费 L1 行情
- 公开 MA20 演示
- 回测
- 持仓/自选
- FinRAG 本地证据

## 3. 真正对话时需要配置模型

A股帮对话走 **DSH 的模型 provider**，不是仓库里的 key。

首次真正使用对话时：

1. 打开 DSH「设置 → 模型」
2. 选择/新增一个 Provider
3. 填自己的 key
4. 选择模型

支持的方向（以 Provider 实际 OpenAI-compatible 接口为准）：

| 平台 | Base URL 示例 | 模型示例 |
|---|---|---|
| 智谱 GLM | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` |
| 阿里千问/百炼 | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` |
| 腾讯混元 | `https://api.hunyuan.cloud.tencent.com/v1` | `hunyuan-turbos-latest` |
| DeepSeek | `https://api.deepseek.com/v1` | `deepseek-chat` |
| 自定义 | 任意 OpenAI-compatible | 自填 |

不要把 key 写进 `SETUP.md`、代码、GitHub Issue 或截图。

## 4. 新手导入里的“模型接入”

新手导入里的模型表单是 **A股帮内部任务预留配置**，不负责切换当前 DSH 对话模型。

- 已有 DSH 模型：直接跳过
- 想给内部任务预留：可填
- 想切换对话模型：去 DSH 设置

## 5. 开源版构建

在作者工作区：

```powershell
python tools/public_release.py --write --out .local/public-release-final
```

它会：

- 只复制 tracked 白名单
- 排除 docs、tests、截图、本机 profile、私有策略、凭证、账本
- 把公开 MA20 映射成默认策略
- 把作者邮箱替换为 `support@example.com`
- 失败时不会写出目录

## 6. 当前边界

- 开源版不附带作者 Key
- 开源版不保证任何模型厂商接口长期兼容；Base URL/模型名以厂商文档为准
- 真实券商/支付需要用户自己的权限和资质
- 公开仓库不能沿用作者当前 Git 历史（历史含个人文档/截图）
