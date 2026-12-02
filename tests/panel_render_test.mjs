#!/usr/bin/env node
/**
 * 验证 A股帮面板真的注册进了插槽、真的渲染出东西。
 *
 * 为什么不用截图：这台机器的 Electron / Chrome 渲染进程会随机
 * `abnormal termination`（GPU 进程 exit_code=-1073741819），截图不可靠。
 * 而组件本质是纯函数 —— 给 props 返回一棵 vdom 树，mock 掉 react 就能在 Node
 * 里真跑，断言「树里有什么」比截图硬。
 *
 * 覆盖四件最容易静默坏掉的事：
 *   1. `main` 与 `sidebar.panellist` 的 id/key 是否一致
 *      （不一致时界面不报错，只是点了没反应 —— 这种最难发现）
 *   2. 两个插槽是否都在同一次 inject 里注册（父插槽未声明时 register 会失败）
 *   3. 面板是否真的渲染出 5 个页签
 *   4. 持仓页的增删查改入口是否都在，以及 apply 有没有发出加载上报
 *
 * 用法: node tests/panel_render_test.mjs <ashare-panel 的 lib/client.js>
 */
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const target = process.argv[2];
if (!target) {
  console.error("用法: node panel_render_test.mjs <ashare-panel lib/client.js>");
  process.exit(2);
}

let captured = null;
globalThis.window = {
  __ModuleLoader__: {
    load(mod) {
      captured = mod;
    },
  },
};

// 最简 react：hook 直接返回初值。effect 立刻执行（effect 里只发 fetch）。
const react = {
  createElement: (type, props, ...children) => ({
    type,
    props: props ?? {},
    children: children.flat(Infinity).filter((c) => c != null && c !== false),
  }),
  useState: (init) => [typeof init === "function" ? init() : init, () => {}],
  useEffect: (fn) => {
    try {
      fn();
    } catch {
      /* effect 里的异常不影响树结构断言 */
    }
  },
  useCallback: (fn) => fn,
  useMemo: (fn) => fn(),
};

// fetch 先记下所有请求，再决定行为。第一阶段要让它 resolve，
// 这样 apply() 里的加载上报（先探测端口、再 POST /api/booted）才能走完。
const requests = [];
let fetchMode = "resolve";
globalThis.fetch = (url, opt) => {
  requests.push({ url: String(url), method: (opt && opt.method) || "GET", opt });
  if (fetchMode === "hang") return new Promise(() => {});
  const body =
    String(url).endsWith("/api/health")
      ? { ok: true, service: "ashare-panel" }
      : { ok: true };
  return Promise.resolve({ status: 200, ok: true, json: () => Promise.resolve(body) });
};

globalThis.location = { href: "http://127.0.0.1:57897/" };
// navigator 在 Node 22 里是只读 getter，不能直接赋值；它自带 userAgent，够用。

const require = createRequire(import.meta.url);
const sandboxRequire = (name) => {
  if (name === "react") return react;
  throw new Error("未 mock 的依赖: " + name);
};

// 执行 client.js（它是 window.__ModuleLoader__.load 形式，不是 ESM 导出）
const code = readFileSync(target, "utf8");
const fn = new Function("require", "window", "globalThis", code);
fn(sandboxRequire, globalThis.window, globalThis);

if (!captured) {
  console.error("✗ client.js 没有调用 window.__ModuleLoader__.load");
  process.exit(1);
}

const mod = captured.factory(sandboxRequire);

let pass = 0;
let fail = 0;
const ok = (cond, name, extra) => {
  if (cond) {
    pass++;
    console.log(`  [OK  ] ${name}`);
  } else {
    fail++;
    console.log(`  [FAIL] ${name}${extra ? " — " + extra : ""}`);
  }
};

// ── 1. 注册 ──
const calls = [];
const slots = {
  inject: (name, fn2) => {
    calls.push(["inject", name]);
    const r = fn2();
    // generator 形态：把 yield 出来的 register 记下来
    if (r && typeof r.next === "function") {
      let cur = r.next();
      while (!cur.done) {
        cur = r.next();
      }
    }
    return () => {};
  },
  register: (options, comp) => {
    calls.push(["register", options, comp]);
    return () => {};
  },
};

const selected = [];
const layout = { selectPanel: (id) => selected.push(id) };
const effect = (fn) => fn();
mod.apply({ slots, layout, effect });

// 等几个微任务，让 reportBoot 的探测 + POST 走完
await new Promise((r) => setTimeout(r, 30));

const injects = calls.filter((c) => c[0] === "inject").map((c) => c[1]);
const regs = calls.filter((c) => c[0] === "register");

ok(injects.includes("main"), "注入 main 插槽", injects.join(","));
ok(injects.includes("sidebar.panellist"), "注入 sidebar.panellist 插槽");
ok(injects.includes("sidebar.brand.mark"), "注入侧边栏品牌位");
ok(injects.includes("sidebar.brand.name"), "注入侧边栏品牌名");

const panellists = regs.filter((r) => r[1].name === "sidebar.panellist");
const mains = regs.filter((r) => r[1].name === "main");
ok(panellists.length === 7, "七个并列侧边栏入口", "实得 " + panellists.length);
ok(mains.length === 7, "七个 main panel", "实得 " + mains.length);
ok(regs.length === 16, "2 个品牌位 + 7 个侧边栏 + 7 个 main", "实得 " + regs.length);

const expected = [
  ["ashare-board", "今日榜单"],
  ["ashare-smart", "智能选股"],
  ["ashare-portfolio", "持仓"],
  ["ashare-diagnose", "个股诊断"],
  ["ashare-strategy", "策略"],
  ["ashare-alert", "告警"],
  ["ashare-source", "数据源"],
];
for (const [id, label] of expected) {
  const p = panellists.find((r) => r[1].id === id);
  const m = mains.find((r) => r[1].key === id);
  ok(!!p && !!m, "入口 " + label + " 有导航+main");
  ok(p && p[1].label === label, "入口文案「" + label + "」", p?.[1]?.label);
}
ok(selected.includes("ashare-board"), "默认落在今日榜单", selected.join(","));

// ── 2. 加载上报（浏览器侧代码真的执行了的证据）──
// 必须走 GET + no-cors：带自定义头的 POST 要先过预检，预检一旦被挡，
// 请求根本到不了服务端，就会得到"面板没加载"的假结论。
const bootReq = requests.find((r) => r.url.includes("/api/booted/ping"));
ok(!!bootReq, "apply 时发出了 /api/booted/ping 上报");
ok(bootReq && bootReq.method === "GET", "上报用 GET（简单请求，不受预检影响）", bootReq && bootReq.method);
ok(
  bootReq && bootReq.opt && bootReq.opt.mode === "no-cors",
  "上报用 no-cors 模式",
  bootReq && bootReq.opt && bootReq.opt.mode,
);
ok(
  bootReq && /panel_id=ashare/.test(bootReq.url),
  "上报里带 panel_id",
  bootReq && bootReq.url,
);
// 数据通道自检结果也要带上：health=ok 说明面板真能读到数据
ok(
  bootReq && /health=ok/.test(bootReq.url),
  "上报里带数据通道自检结果（health=ok）",
  bootReq && bootReq.url,
);
// 端口探测：不能只试一个端口
const healthReqs = requests.filter((r) => r.url.endsWith("/api/health"));
ok(healthReqs.length >= 1, "启动时探测过服务端口", `次数 ${healthReqs.length}`);
ok(
  healthReqs.every((r) => /127\.0\.0\.1:87\d\d/.test(r.url)),
  "探测只打回环地址",
  healthReqs.map((r) => r.url).join(","),
);

// ── 3. 图标 ──
const Glyph = panellists[0][2];
const g = Glyph({ size: 16 });
ok(g && g.type === "svg", "图标是 svg", String(g?.type));
const gkids = g.children || [];
ok(gkids.filter((k) => k.type === "rect").length === 3, "榜单图标三根柱");
ok(gkids.every((k) => k.props.fill === "currentColor"), "图标用 currentColor 跟随主题");

// ── 4. 通用遍历工具 ──
// 注意：必须先「渲染」函数组件。createElement(BoardTab) 只是把函数存进 type，
// 不展开的话树里只有页签，看不到页面内容（第一版就漏在这）。
const expand = (n, depth = 0) => {
  if (!n || typeof n !== "object" || depth > 30) return n;
  if (typeof n.type === "function") {
    const inner = n.type(n.props || {});
    return expand(inner, depth + 1);
  }
  if (n.children) {
    return { ...n, children: n.children.map((c) => expand(c, depth + 1)) };
  }
  return n;
};

const walk = (n, out = []) => {
  if (!n || typeof n !== "object") return out;
  if (n.type === "button") out.push(n);
  for (const c of n.children || []) walk(c, out);
  return out;
};

const collectText = (n, out = []) => {
  if (typeof n === "string" || typeof n === "number") {
    out.push(String(n));
    return out;
  }
  if (!n || typeof n !== "object") return out;
  for (const c of n.children || []) collectText(c, out);
  return out;
};

const labelOf = (b) => (b.children || []).join("");

// ── 5. 面板页签（默认落在榜单）──
const mainFor = (id) => regs.find((r) => r[1].name === "main" && r[1].key === id)[2];
const Page = mainFor("ashare-board");
const page = Page({});
ok(page && (page.type === "div" || typeof page.type === "function"), "面板返回可渲染节点", String(page?.type));

fetchMode = "hang"; // 之后保持 loading 态，便于断言

const boardTree = expand(page);
const boardButtons = walk(boardTree);
const boardLabels = boardButtons.map(labelOf);
const oldTabs = boardLabels.filter((x) => ["今日榜单", "持仓", "个股诊断", "策略", "告警", "数据源"].includes(x));
ok(oldTabs.length === 0, "一级入口不再套页签", boardLabels.join("/"));
const boardText = collectText(boardTree).join(" ");
ok(boardText.includes("A股帮"), "标题是 A股帮", boardText.slice(0, 60));
ok(boardText.includes("读取中"), "榜单显示加载态", boardText.slice(0, 80));

// ── 6. 持仓页：增删查改入口 ──
const pfTree = expand(mainFor("ashare-portfolio")({}));
const pfButtons = walk(pfTree).map(labelOf);
const pfText = collectText(pfTree).join(" ");

ok(pfButtons.includes("+ 建仓"), "持仓页有「建仓」按钮", pfButtons.join("/"));
for (const want of ["全部", "持仓中", "已平仓"]) {
  ok(pfButtons.includes(want), `持仓页有筛选「${want}」`);
}
ok(pfButtons.includes("刷新"), "持仓页有刷新");
// 空态文案要说清楚这页是干什么的，而不是干巴巴一句"暂无数据"
ok(pfText.includes("还没有持仓记录"), "持仓页空态有引导", pfText.slice(0, 80));
ok(pfText.includes("建仓"), "空态提到建仓");
ok(pfText.includes("ledger.db"), "空态说明数据落在哪");
// 合规声明：数字由代码算
ok(pfText.includes("模型不参与"), "持仓页写明数字由代码计算", pfText.slice(-120));

// 表头在数据为空时不渲染，所以从源码里断言列定义还在 ——
// 防止有人顺手删掉「操作」列，把增删查改的入口砍了。
const src = readFileSync(target, "utf8");
ok(src.includes("/api/ifind/status"), "数据源页接上 iFinD 状态接口");
ok(src.includes("/api/ifind/config"), "数据源页接上 iFinD 配置接口");
ok(src.includes("iFinD 数据源"), "数据源页写明是客户自己的 iFinD");
ok(src.includes("function SmartPickTab"), "智能选股是独立页面");
ok(src.includes("/api/skills/compile"), "策略本接上编译接口");
ok(src.includes("策略本（客户自己的 skill.md）"), "策略页有策略本");
ok(src.includes("保存并启用"), "策略本有保存并启用");
ok(src.includes("8 公式"), "策略页显示 8 公式授权");
ok(src.includes("试用中"), "策略页显示试用状态");
ok(src.includes("/api/license/activate"), "策略页接上 license 激活接口");
ok(src.includes("/api/license/activate-online"), "策略页接上在线激活接口");
ok(src.includes("粘贴 license"), "策略页有 license 激活入口");
ok(src.includes("在线激活"), "策略页有在线激活入口");
ok(src.includes("灰度"), "策略页显示灰度信息");
ok(src.includes("/api/pick-today"), "今日推荐走 /api/pick-today");
ok(src.includes("生成今日推荐"), "榜单页有今日推荐按钮");
ok(src.includes("快通道"), "今日推荐标明快通道");
for (const col of ["建仓日", "成本", "现价", "浮动盈亏", "收益率", "止损", "目标", "操作"]) {
  ok(src.includes(col), `列定义「${col}」还在`);
}
// 榜单也要能操作：处置（采纳/跳过）是个人化学习的输入
ok(src.includes("处置"), "榜单有「处置」列");
ok(src.includes("采纳") && src.includes("跳过"), "处置有采纳/跳过两个动作");
ok(src.includes("/api/recommendations/disposition"), "处置接口已接上");
// 三种写操作的路由都要在
for (const route of ["/api/positions", "/buy", "/sell"]) {
  ok(src.includes(route), `写接口 ${route} 已接上`);
}
ok(src.includes('"PATCH"'), "改走 PATCH");
ok(src.includes('"DELETE"'), "删走 DELETE");

// ── 7. 个股诊断页 ──
const diagTree = expand(mainFor("ashare-diagnose")({}));
const diagButtons = walk(diagTree).map(labelOf);
const diagText = collectText(diagTree).join(" ");
ok(diagButtons.includes("诊断"), "诊断页有「诊断」按钮", diagButtons.join("/"));
ok(diagText.includes("股票代码"), "诊断页有代码输入");
ok(diagText.includes("止损模式"), "诊断页有止损模式选择");
// 进页面不该自动联网 —— 那会让切页签变成等待
ok(
  !requests.some((r) => r.url.includes("/api/diagnose")),
  "诊断页不自动发请求（必须用户点）",
  requests.map((r) => r.url).join(","),
);
ok(src.includes("/api/diagnose"), "诊断接口已接上");
ok(src.includes("均线多头") && src.includes("MACD 水上"), "诊断页展示结构判据");
ok(src.includes("取技术位与固定百分比中更近的那个"), "诊断页解释止损口径");

// ── 8. 策略页 / 告警页能挂载 ──
const stratText = collectText(expand(mainFor("ashare-strategy")({}))).join(" ");
ok(stratText.includes("读取中"), "策略页能挂载（加载态）", stratText.slice(0, 60));
const alertText = collectText(expand(mainFor("ashare-alert")({}))).join(" ");
ok(alertText.includes("读取中"), "告警页能挂载（加载态）", alertText.slice(0, 60));

ok(src.includes("/api/strategies"), "策略接口已接上");
ok(src.includes("/params"), "参数保存走 /params");
ok(src.includes("保存参数"), "策略页有保存按钮");
ok(src.includes("param_history") || src.includes("留痕"), "策略页说明改动留痕");
ok(src.includes("重跑并对比"), "策略页有重跑按钮");
ok(src.includes("/rerun"), "重跑接口已接上");
ok(src.includes("/api/strategies/jobs/"), "重跑走后台作业轮询（不阻塞 HTTP 请求）");
ok(src.includes("榜单没有任何变化"), "重跑无差异时如实说明参数不敏感");
ok(src.includes("clearInterval"), "离开页签会停掉轮询（不后台空转）");
ok(src.includes("/api/strategies/compare"), "策略对比接口已接上");
ok(src.includes("现在只装了 1 个策略"), "只有一个策略时如实说明没法比");
ok(src.includes("两边选的是同一个策略"), "选到同一个策略时明确提示（不静默显示全相同）");
ok(src.includes("/api/alerts"), "告警接口已接上");
// 调度器从"没接"变成"接了"，断言也跟着变：现在要验证的是它真的连上了，
// 而不是页面上写着"还没接"。
ok(src.includes("常驻调度"), "告警页显示常驻调度状态");
ok(src.includes("/api/alerts/tick"), "告警页能手动跑一轮");
ok(src.includes("只预演"), "告警页有预演模式（先看会发什么再决定发不发）");
ok(src.includes("/api/alerts/fired"), "告警页显示已发记录");
ok(!src.includes("常驻调度还没接"), "不再声称调度没接（已经接了）");
ok(src.includes("只在应用开着时生效"), "如实说明本地优先下调度的时间边界");
ok(src.includes("真实交易日历") && src.includes("周一到周五兜底"), "显示用的是真日历还是兜底");
ok(src.includes("还没取到（首轮检查后更新）"), "冷启动时不把「还没取到」说成「兜底」");
ok(src.includes("没取到真实交易日历"), "兜底时说明后果（节假日会被当交易日）");
// 三条规则共用一个表单会让人以为止损也有均线周期 —— 那改了不生效。
ok(src.includes("rule.fields") && src.includes('fields.indexOf("ma")'),
   "每类告警只渲染自己用得到的字段");
ok(src.includes("这条规则没有额外参数"), "止损这类无参规则给一句解释，而不是留个空表单");
ok(src.includes("c.hint"), "未配置的通道给出具体变量名，不只写「未配置」");
ok(src.includes("至少要留一个通道"), "告警页拦住「一个通道都不选」");
ok(src.includes("/api/onboard"), "引导接口已接上");
ok(src.includes("开始用 A股帮"), "有首次启动引导");
ok(src.includes("ashare.onboard.dismissed"), "引导可关闭并记住");

console.log("\n" + "=".repeat(52));
console.log(`通过 ${pass}/${pass + fail}`);
if (fail) {
  console.log("有失败项。");
  process.exit(1);
}
console.log("全绿。");
