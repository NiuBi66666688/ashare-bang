/**
 * A股帮面板 · 插件入口（host 侧）
 *
 * 职责只有一个：**随应用启动面板的只读数据服务**。
 *
 * 为什么 host 侧要管这件事：
 *   面板跑在浏览器里，读不了本机文件；引擎是 stdio 的 MCP 服务，只有对话里的
 *   模型能调。要展示榜单就必须有一条浏览器能走的通道，而拉起那条通道的时机
 *   只有 host 侧知道 —— 应用起来了，服务才该起来；应用退了，服务该跟着退。
 *
 * 边界：
 *   * **不实现任何业务逻辑**。数据怎么算、算得对不对，全在 Python 引擎里。
 *   * **不读不写用户数据**。只负责 spawn，读写都在 Python 那边（且是只读）。
 *   * Python 路径不写死 —— 装到含中文的目录、或用户换了 Python 版本都不能失效。
 *
 * 浏览器那一半在 `exports["./client"]`（`lib/client.js`），
 * 本文件只给 Loader 一个 host 侧的行，避免 profile 解析不到。
 */

import { spawn } from 'node:child_process'
import { appendFileSync, existsSync, mkdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'ashare-panel'

const HERE = dirname(fileURLToPath(import.meta.url))

/**
 * 启动诊断日志。
 *
 * 为什么要落文件：host 侧插件的 `ctx.logger` 输出会被应用收进自己的日志体系，
 * 排查时不一定找得到；而「apply 到底有没有被调用」是这个插件最容易出错的一环
 * （空 patch 的 bundle、入口解析不到、engines 不满足，表现都是**静默不加载**）。
 * 落一行文件，一眼就能区分「没加载」和「加载了但起不来」。
 *
 * 写在数据目录下（不是用户数据本体，是诊断日志），失败也不影响主流程。
 */
function trace(msg) {
  try {
    const dir = process.env.ASHARE_DATA_DIR || join(process.env.LOCALAPPDATA || '.', 'AShareBang')
    if (!existsSync(dir)) mkdirSync(dir, { recursive: true })
    appendFileSync(join(dir, 'panel-boot.log'), `${new Date().toISOString()} ${msg}\n`, 'utf8')
  } catch {
    /* 日志写不了就算了，不能让诊断本身把插件搞挂 */
  }
}

/**
 * 找 Python。顺序与 cordis.patch.yml 里 MCP 那行保持一致，
 * 免得出现「引擎能起来但面板起不来」这种自相矛盾的状态。
 * @returns 可执行的 python 路径（可能只是 'python'，交给 PATH 解析）
 */
function findPython() {
  const la = process.env.LOCALAPPDATA || ''
  const pf = process.env.ProgramFiles || 'C:/Program Files'
  const cands = [
    process.env.ASHARE_PYTHON,
    la && join(la, 'Programs', 'Python', 'Python314', 'python.exe'),
    la && join(la, 'Programs', 'Python', 'Python313', 'python.exe'),
    la && join(la, 'Programs', 'Python', 'Python312', 'python.exe'),
    join(pf, 'Python314', 'python.exe'),
    join(pf, 'Python313', 'python.exe'),
    'python',
  ].filter(Boolean)
  return cands.find((p) => p === 'python' || existsSync(p)) || 'python'
}

/**
 * 找引擎目录。安装态从 resourcesPath 反推（与 MCP 那行的 !!js 表达式同一套规则），
 * 开发态回退到仓库里的 engine/。
 */
function findEngine() {
  if (process.env.ASHARE_ENGINE_DIR) return process.env.ASHARE_ENGINE_DIR
  const res = (process.resourcesPath || '').replace(/\\/g, '/')
  if (res) return `${res}/ashare/engine`
  return join(HERE, '..', '..', '..', '..', 'engine')
}

/**
 * @param {import('@deepseek-ai/cordis').Context} ctx
 */
export function apply(ctx) {
  trace('apply 被调用')
  const script = join(findEngine(), 'panel_server.py')
  trace(`引擎脚本 ${script} exists=${existsSync(script)}`)
  if (!existsSync(script)) {
    // 大声记一笔，但**不抛错**：面板起不来不该把整个应用拖死。
    // 界面上会显示「数据服务未连接」，比应用打不开好。
    ctx.logger?.error?.(`[ashare-panel] 找不到数据服务：${script}`)
    return
  }

  const py = findPython()
  trace(`Python ${py} exists=${py === 'python' || existsSync(py)}`)

  ctx.effect(() => {
    let child
    try {
      child = spawn(py, [script], {
        stdio: 'ignore',
        windowsHide: true,
        // ASHARE_PARENT_PID：让面板服务看住宿主，宿主被强杀时自己退出。
        // 只靠 ctx.effect 的清理不够 —— 应用崩掉、被任务管理器结束的时候
        // 那段清理根本跑不到，子进程会活下来继续占着 8765，
        // 下次启动的新服务就绑不上端口，前端反而连到旧服务上。
        env: {
          ...process.env,
          PYTHONUTF8: '1',
          PYTHONIOENCODING: 'utf-8',
          ASHARE_PARENT_PID: String(process.pid),
        },
      })
      trace(`spawn ok pid=${child.pid}`)
    } catch (e) {
      trace(`spawn 抛错 ${e}`)
      ctx.logger?.error?.(`[ashare-panel] 启动数据服务失败：${e}`)
      return () => {}
    }

    child.on('error', (e) => {
      trace(`child error ${e}`)
      ctx.logger?.error?.(`[ashare-panel] 数据服务出错：${e}`)
    })
    child.on('exit', (code) => {
      trace(`child exit code=${code}`)
      if (code !== 0 && code !== null) ctx.logger?.warn?.(`[ashare-panel] 数据服务退出：code=${code}`)
    })
    ctx.logger?.info?.(`[ashare-panel] 数据服务已启动（pid=${child.pid}）`)

    return () => {
      // 应用退出时把子进程收掉。kill 失败不影响退出，所以吞掉异常。
      try {
        child.kill()
      } catch {
        /* ignore */
      }
    }
  }, 'ashare-panel: read-only data service')
}
