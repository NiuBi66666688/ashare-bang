/**
 * A股帮 · 工具层插件入口（Cordis 插件形态）
 *
 * 职责边界（很重要，别越界）：
 *   ① 把 prompts/ashare-system.md 注册成 system prompt 的一个段
 *   ② 启动时自检引擎入口是否存在，把"引擎没起来"和"没有数据"区分开
 *
 * **本插件不实现任何选股逻辑。** 所有数字来自 Python 引擎（走 MCP）。
 * 之所以这样切：量化生态在 Python，用 TS 重写等于重做一遍，还会丢掉回测能力。
 * MCP 是 DSH 官方支持的接缝，不该绕开。
 *
 * API 依据（已核对上游 0.2.1-rc.2）：
 *   ctx.systemPrompt.section({ name, order, text, interpolate })
 *   —— packages/core/system-prompt/README.zh.md「贡献提示词段」
 *   personaPrefix 的 order 是 0，第一方指导在其后；红线放在 10，紧跟身份。
 */

import { existsSync, readFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'ashare-tools'

/** 依赖系统提示词注册表；它由 @deepseek-ai/dsh-system-prompt 提供，base 必装 */
export const inject = ['systemPrompt']

const HERE = dirname(fileURLToPath(import.meta.url))

/**
 * @param {import('@deepseek-ai/cordis').Context} ctx
 * @param {{ promptFile?: string }} config
 */
export function apply(ctx, config = {}) {
  injectRedLines(ctx, config)
  checkEngine(ctx)
}

/** ① 红线提示词：从 .md 读，避免把长文本塞进 YAML 后没法单独审 */
function injectRedLines(ctx, config) {
  const file = config.promptFile
    ? resolve(HERE, config.promptFile)
    : join(HERE, 'prompts', 'ashare-system.md')

  if (!existsSync(file)) {
    // 宁可大声失败，也不要让模型在没有红线约束的情况下自由发挥
    ctx.logger?.error?.(`[ashare-tools] 找不到红线提示词：${file}`)
    return
  }

  const text = readFileSync(file, 'utf8')
  ctx.systemPrompt.section({
    name: 'ashare:redlines',
    order: 10,
    text,
    // 术语表里有 "375 日线"、"{...}" 之类的字样，关掉插值防止被吃掉
    interpolate: false,
  })
  ctx.logger?.info?.(`[ashare-tools] 红线提示词已注入（${text.length} 字符）`)
}

/**
 * ② 引擎自检
 *
 * 只做文件存在性检查，**不发任何 MCP 调用** —— 连接与工具注册是
 * dsh-mcp-client 的职责，这里再探一次只会重复连接、掩盖真实错误。
 * 但"引擎目录没配 / mcp_server.py 不在"是最常见的安装事故，
 * 提前在日志里点名，比让用户看到"没有数据"再猜要省事得多。
 */
function checkEngine(ctx) {
  const engineDir = process.env.ASHARE_ENGINE_DIR
  const python = process.env.ASHARE_PYTHON || 'python'

  if (!engineDir) {
    ctx.logger?.warn?.(
      '[ashare-tools] 未设置 ASHARE_ENGINE_DIR，MCP 服务器无法启动，选股/诊断将不可用',
    )
    return
  }

  const entry = join(engineDir, 'mcp_server.py')
  if (!existsSync(entry)) {
    ctx.logger?.error?.(`[ashare-tools] 引擎入口不存在：${entry}`)
    return
  }

  const dataDir = process.env.ASHARE_DATA_DIR
  if (!dataDir) {
    ctx.logger?.warn?.(
      '[ashare-tools] 未设置 ASHARE_DATA_DIR，将回退到 %LOCALAPPDATA%\\AShareBang',
    )
  }

  ctx.logger?.info?.(`[ashare-tools] 引擎入口就绪：${entry}（解释器 ${python}）`)
}
