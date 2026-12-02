#!/usr/bin/env node
/**
 * 验证品牌组件真的渲染出「A股帮」，而不是靠肉眼看截图。
 *
 * 为什么不用截图：这台机器的 GPU / renderer 进程不稳定（Electron 和 Chrome 都会
 * 随机 abnormal termination），截图不可靠。而组件本质是纯函数 —— 给 props 返回
 * 一棵 vdom 树。用 mock 掉 react/jsx-runtime 和 primitives，直接在 Node 里跑，
 * 就能断言「返回的树里有什么」，比截图更硬。
 *
 * 同时验证 slot 注册：上游用「inject 套 inject + generator」的写法注册侧边栏与
 * 对话首页的品牌位。这套写法如果 mock 不对，注册会静默失败（侧边栏退回鲸鱼），
 * 所以这里把 inject/register 的调用链完整走一遍。
 *
 * 用法: node tests/brand_render_test.mjs <解出来的 client.js>
 */
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const target = process.argv[2];
if (!target) {
  console.error("用法: node brand_render_test.mjs <brand-official client.js>");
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

// 用一个最简的 jsx runtime：不渲染，只记录调用
const jsx = (type, props) => ({ type, props: props ?? {} });
const jsxs = (type, props) => ({ type, props: props ?? {}, multi: true });
const Fragment = Symbol("Fragment");

const primitives = {
  FishLogo: "FishLogo-stub",
  BrandWordmark: "BrandWordmark-stub",
};

const requireMock = (name) => {
  if (name === "react/jsx-runtime") return { jsx, jsxs, Fragment };
  if (name === "@deepseek-ai/dsh-client-ui-primitives") return primitives;
  throw new Error(`未预期的依赖: ${name}`);
};

// 载入被测模块（它会调用 window.__ModuleLoader__.load）
const code = readFileSync(target, "utf8");
new Function("window", code)(globalThis.window);
if (!captured) {
  console.error("FAIL 模块没有调用 __ModuleLoader__.load");
  process.exit(1);
}

const mod = captured.factory(requireMock);

// ── mock slot registry ──
const registered = new Map();
const injectCalls = [];
function runCallback(cb) {
  const r = cb();
  // 最内层是 generator function，要真的迭代才会执行 register
  if (typeof r === "function") {
    const it = r();
    if (it && typeof it.next === "function") for (const _ of it) void _;
    return;
  }
  if (r && typeof r.next === "function") for (const _ of r) void _;
}
const ctx = {
  slots: {
    inject(name, cb) {
      injectCalls.push(name);
      runCallback(cb);
    },
    register(decl, comp) {
      registered.set(decl.name, comp);
      return { registered: decl.name };
    },
  },
};

const results = [];
const check = (ok, name, detail = "") => {
  results.push({ ok, name, detail });
  console.log(`[${ok ? "OK  " : "FAIL"}] ${name}${detail ? " — " + detail : ""}`);
};

// ── 1. apply 是否注册了三个 slot ──
try {
  mod.apply(ctx);
} catch (err) {
  check(false, "apply() 执行", String(err));
}
check(injectCalls.includes("sidebar.brand.mark"), "注入 sidebar.brand.mark", injectCalls.join(", "));
check(injectCalls.includes("sidebar.brand.name"), "注入 sidebar.brand.name");
check(injectCalls.includes("conversation.hero.brand.mark"), "注入 conversation.hero.brand.mark");
check(registered.has("sidebar.brand.mark"), "注册 sidebar.brand.mark");
check(registered.has("sidebar.brand.name"), "注册 sidebar.brand.name");
check(registered.has("conversation.hero.brand.mark"), "注册 conversation.hero.brand.mark");

// ── 2. 三个组件实际渲染出什么 ──
function walk(node, out = []) {
  if (!node || typeof node !== "object") return out;
  if (node.type) out.push(node);
  const ch = node.props?.children;
  if (Array.isArray(ch)) ch.forEach((c) => walk(c, out));
  else if (ch) walk(ch, out);
  return out;
}

function describe(comp, props) {
  const tree = comp(props);
  const nodes = walk(tree);
  const types = nodes.map((n) => n.type);
  const texts = nodes.filter((n) => n.type === "text").map((n) => n.props.children);
  return { tree, nodes, types, texts };
}

for (const [slot, expectText] of [
  ["sidebar.brand.mark", null],
  ["sidebar.brand.name", "A股帮"],
  ["conversation.hero.brand.mark", null],
]) {
  const comp = registered.get(slot);
  if (!comp) continue;
  const { types, texts, tree } = describe(comp, { size: 24 });
  check(tree.type === "svg", `${slot} 返回 svg`, `viewBox=${tree.props.viewBox}`);
  check(types.filter((t) => t === "rect").length === 3, `${slot} 有三根柱`, types.join(","));
  check(types.filter((t) => t === "circle").length === 3, `${slot} 有三个柱顶点`);
  const reds = walk(tree)
    .filter((n) => n.type === "rect" || n.type === "circle")
    .every((n) => n.props.fill === "#E5484D");
  check(reds, `${slot} 柱子用 A 股红 #E5484D`);
  if (expectText) {
    check(texts.includes(expectText), `${slot} 文字是「${expectText}」`, JSON.stringify(texts));
  }
  // 不能残留上游组件
  check(!types.includes("FishLogo-stub") && !types.includes("BrandWordmark-stub"),
    `${slot} 不含上游鲸鱼/字标`);
}

// ── 汇总 ──
const bad = results.filter((r) => !r.ok);
console.log(`\n${"=".repeat(52)}`);
console.log(`通过 ${results.length - bad.length}/${results.length}`);
if (bad.length) {
  console.log("失败项：");
  for (const r of bad) console.log(`  - ${r.name} ${r.detail}`);
  process.exit(1);
}
console.log("全绿。");
