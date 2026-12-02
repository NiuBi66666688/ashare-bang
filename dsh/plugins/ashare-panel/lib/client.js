window.__ModuleLoader__.load({
	id: "dsh-plugin-ashare-panel",
	factory: (require) => {
		var module = { exports: {} };
		var exports = module.exports;
		Object.defineProperty(exports, Symbol.toStringTag, { value: "Module" });
		let react = require("react");

		//#region 常量
		/**
		 * 面板在 `main` 插槽里的 key，也是 `sidebar.panellist` 的 id。
		 * 这两个必须一致：`ctx.layout.selectPanel(id)` 找不到对应 key 会直接抛
		 * `main panel "x" is not registered`。
		 */
		const PANEL_ID = "ashare";

		/**
		 * 面板服务的默认端口。**不能只认这一个** —— 服务端有端口顺延逻辑
		 * （8765 被占就往后找），只写死 8765 会出现"服务起来了但界面永远连不上"。
		 * 所以真正用哪个端口由 `resolveApi()` 探测决定。
		 */
		const API_PORTS = [];
		for (let p = 8765; p < 8777; p++) API_PORTS.push(p);
		const API_FALLBACK = "http://127.0.0.1:8765";

		/** 写操作必须带的头。服务端靠它强制预检，挡住普通网页的 form POST。 */
		const WRITE_HEADER = "X-AShare-Panel";

		/**
		 * 涨红跌绿 —— 按 A 股习惯，与欧美相反。
		 * 这两个色值同时用在榜单和诊断页，抽出来避免两处不一致。
		 */
		const UP = "#E5484D";
		const DOWN = "#2E9E5B";
		const WARN = "#D9A32B";
		//#endregion

		//#region 样式
		// 全部内联 + 跟随 currentColor，这样明暗主题都不用各写一套。
		// 不用 CSS Module：那是上游构建产物，我们的包没有构建步骤。
		const BORDER = "1px solid color-mix(in srgb, currentColor 14%, transparent)";
		const BORDER_SOFT = "1px solid color-mix(in srgb, currentColor 8%, transparent)";

		const S = {
			page: {
				display: "flex",
				flexDirection: "column",
				height: "100%",
				overflow: "hidden",
				color: "inherit",
			},
			header: {
				padding: "18px 28px 0",
				borderBottom: BORDER,
				flex: "0 0 auto",
			},
			titleRow: {
				display: "flex",
				alignItems: "baseline",
				gap: "10px",
				marginBottom: "14px",
			},
			title: { fontSize: "17px", fontWeight: 600, letterSpacing: "0.2px" },
			subtitle: { fontSize: "12px", opacity: 0.55 },
			tabs: { display: "flex", gap: "22px" },
			tab: {
				background: "none",
				border: "none",
				padding: "0 0 10px",
				fontSize: "13px",
				cursor: "pointer",
				color: "inherit",
				opacity: 0.55,
				borderBottom: "2px solid transparent",
				fontFamily: "inherit",
			},
			tabActive: { opacity: 1, borderBottom: "2px solid " + UP, fontWeight: 600 },
			body: { flex: "1 1 auto", overflowY: "auto", padding: "20px 28px 32px" },
			card: {
				border: BORDER,
				borderRadius: "10px",
				padding: "14px 16px",
				marginBottom: "16px",
			},
			table: { width: "100%", borderCollapse: "collapse", fontSize: "13px" },
			th: {
				textAlign: "left",
				fontWeight: 500,
				opacity: 0.5,
				fontSize: "11px",
				letterSpacing: "0.4px",
				padding: "0 10px 8px",
				borderBottom: BORDER,
				whiteSpace: "nowrap",
			},
			td: {
				padding: "10px",
				borderBottom: BORDER_SOFT,
				verticalAlign: "middle",
			},
			num: { fontVariantNumeric: "tabular-nums" },
			mono: { fontFamily: "ui-monospace, SFMono-Regular, Consolas, monospace", fontSize: "12px" },
			muted: { opacity: 0.5, fontSize: "12px" },
			healthBar: {
				display: "flex",
				flexWrap: "wrap",
				gap: "8px 18px",
				alignItems: "center",
				fontSize: "12px",
			},
			dot: { width: "7px", height: "7px", borderRadius: "50%", display: "inline-block", marginRight: "6px" },
			empty: {
				padding: "44px 20px",
				textAlign: "center",
				opacity: 0.6,
				fontSize: "13px",
				lineHeight: 1.9,
			},
			todo: { fontSize: "13px", lineHeight: 2, opacity: 0.75 },
			disclaimer: { fontSize: "11px", opacity: 0.4, lineHeight: 1.7, marginTop: "18px" },
			btn: {
				background: "none",
				border: BORDER,
				borderRadius: "6px",
				padding: "3px 10px",
				fontSize: "12px",
				color: "inherit",
				cursor: "pointer",
				fontFamily: "inherit",
				whiteSpace: "nowrap",
			},
			btnPrimary: {
				background: UP,
				border: "1px solid " + UP,
				borderRadius: "6px",
				padding: "5px 14px",
				fontSize: "12px",
				color: "#fff",
				cursor: "pointer",
				fontFamily: "inherit",
				fontWeight: 600,
			},
			btnDanger: { color: UP, borderColor: "color-mix(in srgb, " + UP + " 45%, transparent)" },
			btnOn: { borderColor: UP, color: UP, fontWeight: 600 },
			formGrid: {
				display: "grid",
				gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))",
				gap: "12px",
				marginTop: "12px",
			},
			field: { display: "flex", flexDirection: "column", gap: "4px" },
			label: { fontSize: "11px", opacity: 0.55, letterSpacing: "0.3px" },
			input: {
				background: "color-mix(in srgb, currentColor 5%, transparent)",
				border: BORDER,
				borderRadius: "6px",
				padding: "6px 9px",
				fontSize: "13px",
				color: "inherit",
				fontFamily: "inherit",
				width: "100%",
				boxSizing: "border-box",
			},
			errBox: {
				marginTop: "12px",
				padding: "9px 12px",
				borderRadius: "7px",
				fontSize: "12px",
				lineHeight: 1.7,
				color: UP,
				background: "color-mix(in srgb, " + UP + " 10%, transparent)",
			},
			statRow: { display: "flex", flexWrap: "wrap", gap: "28px", alignItems: "baseline" },
			stat: { display: "flex", flexDirection: "column", gap: "3px" },
			statNum: { fontSize: "20px", fontWeight: 600, fontVariantNumeric: "tabular-nums" },
			badge: {
				display: "inline-block",
				fontSize: "11px",
				padding: "1px 7px",
				borderRadius: "20px",
				border: BORDER,
				opacity: 0.8,
			},
		};
		//#endregion

		//#region 侧边栏图标
		/**
		 * 侧边栏导航图标：三根递增柱 + 柱顶点，与品牌 mark 同构。
		 * 用 currentColor 而不是红色 —— rail 收起时一堆彩色小块很吵，
		 * 而品牌位（sidebar.brand.mark）已经是红色了，这里不需要再强调。
		 */
		function PanelGlyph({ size }) {
			const s = size ?? 16;
			const bars = [
				[4, 18, 8],
				[12.5, 13, 13],
				[21, 7.5, 18.5],
			];
			return react.createElement(
				"svg",
				{ width: s, height: s, viewBox: "0 0 32 32", fill: "none", "aria-hidden": "true" },
				bars.flatMap(([x, y, h], i) => [
					react.createElement("rect", {
						key: "r" + i, x, y, width: 5, height: h, rx: 1, fill: "currentColor",
					}),
					react.createElement("circle", {
						key: "c" + i, cx: x + 2.5, cy: y - 2.6, r: 1.2, fill: "currentColor",
					}),
				]),
			);
		}
		//#endregion

		//#region 数据通道
		/**
		 * 探测面板服务在哪个端口。
		 *
		 * 服务端会顺延端口，所以不能只试 8765。探测一次后缓存住 ——
		 * 每页都重新探一遍会让首次打开明显变慢。
		 * 判据是 `service === "ashare-panel"`，避免把别的服务当成自己。
		 */
		let apiBasePromise = null;

		function resolveApi() {
			if (apiBasePromise) return apiBasePromise;
			apiBasePromise = (async () => {
				for (const p of API_PORTS) {
					const base = "http://127.0.0.1:" + p;
					try {
						const r = await fetch(base + "/api/health", { cache: "no-store" });
						const d = await r.json();
						if (d && d.service === "ashare-panel") return base;
					} catch (e) {
						// 这个端口没服务，试下一个。**不能**在这里 return，
						// 否则第一个空端口就会让整个面板判死。
					}
				}
				return API_FALLBACK;
			})();
			return apiBasePromise;
		}

		/**
		 * 拉一次接口。失败时把「连不上」和「服务返回错误」分开说 ——
		 * 前者是服务没起来，后者是数据有问题，用户该做的事完全不同。
		 */
		function useApi(path) {
			const [state, setState] = react.useState({ loading: true, data: null, error: null });
			const reload = react.useCallback(() => {
				setState((prev) => ({ loading: true, data: prev.data, error: null }));
				resolveApi()
					.then((base) => fetch(base + path, { cache: "no-store" }).then((r) => r.json()))
					.then((d) => setState({ loading: false, data: d, error: null }))
					.catch(() =>
						setState({
							loading: false,
							data: null,
							error: "连不上数据服务。它由应用启动时拉起，若刚启动请等两秒再点刷新。",
						}),
					);
			}, [path]);
			react.useEffect(reload, [reload]);
			return [state, reload];
		}

		/**
		 * 写操作。统一带 `X-AShare-Panel: 1`，服务端靠这个头强制预检。
		 * 返回 { status, data }，**不抛异常** —— 调用方要能把 reason 显示出来，
		 * 抛异常会让"为什么没改成"这个问题失去答案。
		 */
		async function send(method, path, body) {
			const base = await resolveApi();
			const opt = {
				method,
				headers: { "Content-Type": "application/json" },
				cache: "no-store",
			};
			opt.headers[WRITE_HEADER] = "1";
			if (body !== undefined) opt.body = JSON.stringify(body);
			let r;
			try {
				r = await fetch(base + path, opt);
			} catch (e) {
				return { status: 0, data: { ok: false, reason: "连不上数据服务，操作没有生效。" } };
			}
			let data;
			try {
				data = await r.json();
			} catch (e) {
				data = { ok: false, reason: "服务返回了非 JSON 内容（" + r.status + "）" };
			}
			return { status: r.status, data };
		}
		//#endregion

		//#region 格式化
		function money(v) {
			if (v == null || v === "") return "—";
			const n = Number(v);
			return Number.isFinite(n) ? n.toFixed(2) : String(v);
		}

		function signed(v, digits) {
			if (v == null || v === "") return "—";
			const n = Number(v);
			if (!Number.isFinite(n)) return String(v);
			return (n >= 0 ? "+" : "") + n.toFixed(digits == null ? 2 : digits);
		}

		function tint(v) {
			const n = Number(v);
			if (!Number.isFinite(n) || n === 0) return "inherit";
			return n > 0 ? UP : DOWN;
		}

		function todayIso() {
			const d = new Date();
			const m = String(d.getMonth() + 1).padStart(2, "0");
			const day = String(d.getDate()).padStart(2, "0");
			return d.getFullYear() + "-" + m + "-" + day;
		}
		//#endregion

		//#region 今日榜单
		function HealthBar({ data }) {
			const d = data || {};
			const [live, reload] = useApi("/api/data-health");
			react.useEffect(() => {
				const id = window.setInterval(reload, 30000);
				const onOnline = () => reload();
				const onVisible = () => { if (!document.hidden) reload(); };
				window.addEventListener("online", onOnline);
				document.addEventListener("visibilitychange", onVisible);
				return () => { window.clearInterval(id); window.removeEventListener("online", onOnline); document.removeEventListener("visibilitychange", onVisible); };
			}, [reload]);
			const h = (live.data && live.data.ok) ? live.data : (d.data_health || {});
			const missing = h.missing || [];
			const available = h.available || [];
			const ok = live.data ? !missing.length : !h.degraded;
			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement(
					"div",
					{ style: S.healthBar },
					react.createElement(
						"span",
						null,
						react.createElement("span", {
							style: Object.assign({}, S.dot, { background: ok ? DOWN : WARN }),
						}),
						"数据源等级 ",
						react.createElement("b", null, h.tier || "?"),
					),
					d.counts ? react.createElement("span", null, "候选 ", d.counts.candidates, " → 个人化后 ", d.counts.after_persona) : null,
					d.trade_date ? react.createElement("span", null, "交易日 ", d.trade_date) : null,
					d.elapsed_sec ? react.createElement("span", null, "耗时 ", d.elapsed_sec, "s") : null,
					h.checked_at ? react.createElement("span", { style: S.muted }, "运行态检查 ", String(h.checked_at).slice(11, 19)) : null,
				),
				react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px", lineHeight: 1.8 }) },
					"实时可用 " + available.length + " 项" + (h.ifind_configured ? " · iFinD 已接入" : " · iFinD 未配置") + "；缺 " + missing.length + " 项" + (missing.length ? "：" + missing.slice(0, 9).join("、") : "")),
			);
		}

		function BoardTable({ items, tradeDate, marked, busy, onMark }) {
			const head = ["#", "代码 / 名称", "涨幅", "评分", "止损位", "命中公式", "个人加权", "处置"];
			return react.createElement(
				"table",
				{ style: S.table },
				react.createElement(
					"thead",
					null,
					react.createElement(
						"tr",
						null,
						head.map((t) => react.createElement("th", { key: t, style: S.th }, t)),
					),
				),
				react.createElement(
					"tbody",
					null,
					items.map((it) => {
						const p = typeof it.pct_chg === "number" ? it.pct_chg : null;
						const disp = marked[it.code];
						return react.createElement(
							"tr",
							{ key: it.code || it.rank },
							react.createElement("td", { style: Object.assign({}, S.td, S.num, S.muted) }, it.rank),
							react.createElement(
								"td",
								{ style: S.td },
								react.createElement("span", { style: S.mono }, it.code),
								" ",
								react.createElement("b", null, it.name),
								it.sector ? react.createElement("span", { style: Object.assign({}, S.muted, { marginLeft: "8px" }) }, it.sector) : null,
							),
							react.createElement(
								"td",
								{ style: Object.assign({}, S.td, S.num, { color: p == null ? "inherit" : p >= 0 ? UP : DOWN, fontWeight: 600 }) },
								p == null ? "—" : (p >= 0 ? "+" : "") + p.toFixed(2) + "%",
							),
							react.createElement(
								"td",
								{ style: Object.assign({}, S.td, S.num) },
								react.createElement("b", null, it.final_score != null ? it.final_score : "—"),
								react.createElement("span", { style: S.muted }, " / " + (it.score_basis != null ? it.score_basis : "?")),
							),
							react.createElement("td", { style: Object.assign({}, S.td, S.num, S.mono) }, it.stop_loss != null ? it.stop_loss : "—"),
							react.createElement(
								"td",
								{ style: S.td },
								(it.hit_formulas || []).join("、") || react.createElement("span", { style: S.muted }, "—"),
							),
							react.createElement(
								"td",
								{ style: Object.assign({}, S.td, S.muted) },
								it.personal_reasons || "—",
								it.personal_boost ? " (+" + it.personal_boost + ")" : "",
							),
							react.createElement(
								"td",
								{ style: Object.assign({}, S.td, { whiteSpace: "nowrap" }) },
								disp
									? react.createElement(
											"span",
											{ style: Object.assign({}, S.badge, disp === "adopted" ? { color: UP, borderColor: "color-mix(in srgb, " + UP + " 40%, transparent)" } : null) },
											disp === "adopted" ? "已采纳" : "已跳过",
									  )
									: [
											react.createElement(
												"button",
												{ key: "a", style: S.btn, disabled: !!busy?.[it.code], onClick: () => onMark(it, "adopted") },
												busy?.[it.code] ? "处理中…" : "采纳",
											),
											react.createElement(
												"button",
												{ key: "s", style: Object.assign({}, S.btn, { marginLeft: "6px" }), disabled: !!busy?.[it.code], onClick: () => onMark(it, "skipped") },
												"跳过",
											),
									  ],
							),
						);
					}),
				),
			);
		}

		function PickTodayBox() {
			const [busy, setBusy] = react.useState(false);
			const [data, setData] = react.useState(null);
			const [err, setErr] = react.useState("");

			const run = react.useCallback(async () => {
				setBusy(true); setErr(""); setData(null);
				const res = await send("POST", "/api/pick-today", { top_n: 5 });
				setBusy(false);
				if (res.data && res.data.ok) setData(res.data);
				else setErr((res.data && res.data.reason) || "生成失败（HTTP " + res.status + "）");
			}, []);

			const picks = (data && data.picks) || [];
			const table = picks.length
				? react.createElement(
					"table",
					{ style: S.table },
					react.createElement("thead", null,
						react.createElement("tr", null,
							["代码", "名称", "现价", "买入区间", "止损", "仓位", "理由"].map((h) =>
								react.createElement("th", { key: h, style: S.th }, h)),
						),
					),
					react.createElement("tbody", null,
						picks.map((it) =>
							react.createElement("tr", { key: it.code },
								react.createElement("td", { style: Object.assign({}, S.td, S.mono) }, it.code),
								react.createElement("td", { style: S.td }, it.name),
								react.createElement("td", { style: Object.assign({}, S.td, S.num) }, money(it.price)),
								react.createElement("td", { style: Object.assign({}, S.td, S.num) },
									money(it.entry_low) + "–" + money(it.entry_high)),
								react.createElement("td", { style: Object.assign({}, S.td, S.num, { color: DOWN }) }, money(it.stop_loss)),
								react.createElement("td", { style: Object.assign({}, S.td, S.num) },
									(it.position_pct != null ? it.position_pct + "%" : "—") +
									(it.qty ? "（" + it.qty + " 股）" : "")),
								react.createElement("td", { style: Object.assign({}, S.td, S.muted) }, it.reason),
							),
						),
					),
				)
				: react.createElement("div", { style: S.empty }, "没有符合当前策略参数的票；可放宽参数或检查 iFinD 条件。");

			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement(
					"div",
					{ style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "12px", flexWrap: "wrap" } },
					react.createElement(
						"div",
						null,
						react.createElement("div", { style: { fontSize: "14px", fontWeight: 600 } }, "今日推荐（快通道）"),
						react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "4px" }) },
							"按当前策略调客户自己的 iFinD：选股 → 实时行情 → 快评分。日线公式深度验证不阻塞本次结果。"),
					),
					react.createElement("button", {
						style: Object.assign({}, S.btnPrimary, busy ? { opacity: 0.6 } : null),
						onClick: run, disabled: busy,
					}, busy ? "计算中…" : "生成今日推荐"),
				),
				data ? react.createElement(
					"div",
					{ style: { marginTop: "12px" } },
					table,
					react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px" }) },
						"候选 " + data.candidates + " 只｜出卡 " + picks.length + " 只｜耗时 " +
						(data.elapsed_ms && data.elapsed_ms.total != null ? data.elapsed_ms.total + "ms" : "—") +
						"｜生成于 " + (data.generated_at || "—")),
					react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "6px" }) }, data.data_note || ""),
				) : null,
				err ? react.createElement("div", { style: S.errBox }, err) : null,
			);
		}


		//#region 金融自动化 / 自选提醒 / 推送通道
		const TASK_TYPE_LABEL = {
			premarket_brief: "盘前简报",
			auction_pre_scan: "竞价预扫描",
			auction_score: "09:25 竞价打分",
			open_execution: "开盘执行",
			intraday_scan: "盘中扫描",
			postmarket_review: "盘后复盘",
			price_alert: "目标价提醒",
			news_digest: "公告新闻摘要",
			custom: "自定义任务",
		};

		function AutomationPanel() {
			const [state, reload] = useApi("/api/automation");
			const [form, setForm] = react.useState({ name: "", type: "intraday_scan", schedule: "10:00" });
			const [msg, setMsg] = react.useState("");
			const d = state.data;
			const set = (k, v) => setForm((prev) => Object.assign({}, prev, { [k]: v }));

			const add = async () => {
				setMsg("");
				const res = await send("POST", "/api/automation/tasks", {
					name: form.name.trim() || TASK_TYPE_LABEL[form.type],
					type: form.type,
					schedule: form.schedule.trim(),
					days: "1-5",
					enabled: true,
					params: {},
				});
				if (res.data && res.data.ok) {
					setMsg("任务已保存");
					setForm((prev) => Object.assign({}, prev, { name: "" }));
					reload();
				} else {
					setMsg((res.data && res.data.reason) || "保存失败");
				}
			};

			const run = async (id) => {
				setMsg("执行中…");
				const res = await send("POST", "/api/automation/tasks/" + encodeURIComponent(id) + "/run", { dry: false });
				setMsg(res.data && res.data.ok ? "任务已执行，结果见运行记录" : (res.data && res.data.reason) || "执行失败");
				reload();
			};

			if (state.loading && !d) return react.createElement("div", { style: S.empty }, "读取自动化任务…");
			if (state.error) return react.createElement("div", { style: S.errBox }, state.error);
			if (!d || !d.ok) return react.createElement("div", { style: S.errBox }, (d && d.reason) || "自动化模块不可用");

			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement(
					"div",
					{ style: { display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "10px" } },
					react.createElement("div", null,
						react.createElement("b", { style: { fontSize: "14px" } }, "金融自动化"),
						react.createElement("span", { style: Object.assign({}, S.muted, { marginLeft: "8px" }) },
							"盘前 / 09:25 竞价 / 盘中 / 盘后；本地调度"),
					),
					react.createElement(
						"label",
						{ style: { display: "flex", alignItems: "center", gap: "6px" } },
						react.createElement("span", { style: S.muted }, "授权"),
						react.createElement("select", {
							style: Object.assign({}, S.input, { width: "150px", height: "28px", padding: "2px 6px" }),
							value: (d.authorization && d.authorization.level) || "A0",
							onChange: async (e) => {
								const res = await send("POST", "/api/automation/authorization", { level: e.target.value });
								if (res.data && res.data.ok) reload();
								else setMsg((res.data && res.data.reason) || "授权保存失败");
							},
						},
							react.createElement("option", { value: "A0" }, "A0 只读"),
							react.createElement("option", { value: "A1" }, "A1 提醒"),
							react.createElement("option", { value: "A2" }, "A2 单笔确认"),
							react.createElement("option", { value: "A3" }, "A3 策略预授权"),
							react.createElement("option", { value: "A4" }, "A4 阶段受限自动"),
						),
					),
				),
				react.createElement(
					"div",
					{ style: { marginTop: "10px", display: "flex", flexDirection: "column", gap: "6px" } },
					(d.tasks || []).map((t) => react.createElement(
						"div",
						{ key: t.id, style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12px" } },
						react.createElement("span", { style: Object.assign({}, S.badge, { minWidth: "92px", textAlign: "center" }) },
							TASK_TYPE_LABEL[t.type] || t.type),
						react.createElement("b", { style: { flex: "1 1 auto" } }, t.name),
						react.createElement("span", { style: S.muted }, t.schedule + " · " + (t.enabled ? "开" : "关")),
						react.createElement("button", { style: S.btn, onClick: () => run(t.id) }, "运行一次"),
					)),
					!(d.tasks || []).length ? react.createElement("div", { style: S.muted }, "还没有任务。") : null,
				),
				react.createElement(
					"div",
					{ style: Object.assign({}, S.formGrid, { marginTop: "10px" }) },
					react.createElement("label", { style: S.field },
						react.createElement("span", { style: S.label }, "类型"),
						react.createElement("select", {
							style: S.input, value: form.type,
							onChange: (e) => set("type", e.target.value),
						}, Object.keys(TASK_TYPE_LABEL).map((k) => react.createElement("option", { key: k, value: k }, TASK_TYPE_LABEL[k])))),
					react.createElement("label", { style: S.field },
						react.createElement("span", { style: S.label }, "名称（可空）"),
						react.createElement("input", { style: S.input, value: form.name, onChange: (e) => set("name", e.target.value), placeholder: "例如：开盘扫描" })),
					react.createElement("label", { style: S.field },
						react.createElement("span", { style: S.label }, "时间（HH:MM，可逗号分隔）"),
						react.createElement("input", { style: S.input, value: form.schedule, onChange: (e) => set("schedule", e.target.value), placeholder: "10:00,13:05" })),
					react.createElement("button", { style: Object.assign({}, S.btnPrimary, { alignSelf: "end" }), onClick: add }, "新增任务"),
				),
				msg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px" }) }, msg) : null,
				(d.runs || []).length
					? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "10px", lineHeight: 1.7 }) },
						"最近运行：" + (d.runs || []).slice(0, 3).map((r) => r.task_id + " " + r.status).join("；"))
					: null,
				react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px", lineHeight: 1.7 }) },
					"09:25 只做打分和开盘计划；要参与集合竞价，必须在 09:20 前完成最终委托。"),
			);
		}

		function WatchTargetsPanel() {
			const [state, reload] = useApi("/api/automation");
			const [form, setForm] = react.useState({ code: "", name: "", target_price: "", direction: "above" });
			const [msg, setMsg] = react.useState("");
			const d = state.data;
			const set = (k, v) => setForm((prev) => Object.assign({}, prev, { [k]: v }));

			const add = async () => {
				setMsg("");
				const res = await send("POST", "/api/automation/targets", {
					code: form.code.trim(), name: form.name.trim(), target_price: form.target_price,
					direction: form.direction,
				});
				if (res.data && res.data.ok) {
					setMsg("目标价已保存");
					setForm({ code: "", name: "", target_price: "", direction: "above" });
					reload();
				} else setMsg((res.data && res.data.reason) || "保存失败");
			};
			const del = async (id) => {
				const res = await send("DELETE", "/api/automation/targets/" + encodeURIComponent(id), {});
				if (!res.data || !res.data.ok) setMsg((res.data && res.data.reason) || "删除失败");
				reload();
			};

			if (state.loading && !d) return react.createElement("div", { style: S.empty }, "读取自选目标价…");
			if (state.error) return react.createElement("div", { style: S.errBox }, state.error);
			if (!d || !d.ok) return react.createElement("div", { style: S.errBox }, (d && d.reason) || "自动化模块不可用");

			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement("b", { style: { fontSize: "14px" } }, "自选目标价提醒"),
				react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "4px" }) }, "盘中触达目标价后推送；同一目标价每天只提醒一次。"),
				react.createElement(
					"div",
					{ style: Object.assign({}, S.formGrid, { marginTop: "10px" }) },
					react.createElement("label", { style: S.field },
						react.createElement("span", { style: S.label }, "代码"),
						react.createElement("input", { style: S.input, value: form.code, onChange: (e) => set("code", e.target.value), placeholder: "600519" })),
					react.createElement("label", { style: S.field },
						react.createElement("span", { style: S.label }, "名称（可空）"),
						react.createElement("input", { style: S.input, value: form.name, onChange: (e) => set("name", e.target.value) })),
					react.createElement("label", { style: S.field },
						react.createElement("span", { style: S.label }, "目标价"),
						react.createElement("input", { style: S.input, type: "number", value: form.target_price, onChange: (e) => set("target_price", e.target.value) })),
					react.createElement("label", { style: S.field },
						react.createElement("span", { style: S.label }, "方向"),
						react.createElement("select", { style: S.input, value: form.direction, onChange: (e) => set("direction", e.target.value) },
							react.createElement("option", { value: "above" }, "大于等于"),
							react.createElement("option", { value: "below" }, "小于等于"),
							react.createElement("option", { value: "cross_up" }, "上穿"),
							react.createElement("option", { value: "cross_down" }, "下穿"))),
					react.createElement("button", { style: Object.assign({}, S.btnPrimary, { alignSelf: "end" }), onClick: add }, "添加目标价"),
				),
				msg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px" }) }, msg) : null,
				react.createElement(
					"div",
					{ style: { marginTop: "10px", display: "flex", flexDirection: "column", gap: "6px" } },
					(d.targets || []).map((t) => react.createElement(
						"div",
						{ key: t.id, style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12px" } },
						react.createElement("b", null, t.code),
						react.createElement("span", null, t.name || ""),
						react.createElement("span", { style: S.muted }, "目标 " + t.target_price + " · " + t.direction),
						react.createElement("span", { style: Object.assign({}, S.muted, { flex: "1 1 auto" }) }, t.last_triggered_at ? "今日已触发" : ""),
						react.createElement("button", { style: S.btn, onClick: () => del(t.id) }, "删除"),
					)),
					!(d.targets || []).length ? react.createElement("div", { style: S.muted }, "还没有目标价。") : null,
				),
			);
		}

		function PushChannelsPanel() {
			const [state, reload] = useApi("/api/automation");
			const [form, setForm] = react.useState({ kind: "feishu", name: "", webhook: "" });
			const [msg, setMsg] = react.useState("");
			const d = state.data;
			const set = (k, v) => setForm((prev) => Object.assign({}, prev, { [k]: v }));

			const add = async () => {
				setMsg("");
				const cfg = form.kind === "serverchan" ? { sendkey: form.webhook } :
					form.kind === "pushplus" ? { token: form.webhook } : { webhook: form.webhook };
				const res = await send("POST", "/api/automation/channels", {
					kind: form.kind, name: form.name.trim() || form.kind, config: cfg,
				});
				if (res.data && res.data.ok) {
					setMsg("通道已保存");
					setForm((prev) => Object.assign({}, prev, { name: "", webhook: "" }));
					reload();
				} else setMsg((res.data && res.data.reason) || "保存失败");
			};
			const test = async (id) => {
				setMsg("测试中…");
				const res = await send("POST", "/api/automation/channels/" + encodeURIComponent(id) + "/test", {});
				setMsg(res.data && res.data.result ? JSON.stringify(res.data.result) : (res.data && res.data.reason) || "测试失败");
			};
			const del = async (id) => {
				const res = await send("DELETE", "/api/automation/channels/" + encodeURIComponent(id), {});
				if (!res.data || !res.data.ok) setMsg((res.data && res.data.reason) || "删除失败");
				reload();
			};

			if (state.loading && !d) return react.createElement("div", { style: S.empty }, "读取推送通道…");
			if (state.error) return react.createElement("div", { style: S.errBox }, state.error);
			if (!d || !d.ok) return react.createElement("div", { style: S.errBox }, (d && d.reason) || "自动化模块不可用");

			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement("b", { style: { fontSize: "14px" } }, "推送通道（用户自定义）"),
				react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "4px" }) }, "飞书 / 企业微信 / QQ / ServerChan / PushPlus；个人微信没有官方机器人 API，走企业微信或合规第三方。"),
				react.createElement(
					"div",
					{ style: Object.assign({}, S.formGrid, { marginTop: "10px" }) },
					react.createElement("label", { style: S.field },
						react.createElement("span", { style: S.label }, "类型"),
						react.createElement("select", { style: S.input, value: form.kind, onChange: (e) => set("kind", e.target.value) },
							react.createElement("option", { value: "feishu" }, "飞书"),
							react.createElement("option", { value: "wecom" }, "企业微信"),
							react.createElement("option", { value: "qq" }, "QQ 机器人"),
							react.createElement("option", { value: "serverchan" }, "ServerChan"),
							react.createElement("option", { value: "pushplus" }, "PushPlus"))),
					react.createElement("label", { style: S.field },
						react.createElement("span", { style: S.label }, "名称"),
						react.createElement("input", { style: S.input, value: form.name, onChange: (e) => set("name", e.target.value) })),
					react.createElement("label", { style: S.field },
						react.createElement("span", { style: S.label }, "Webhook / Key / Token"),
						react.createElement("input", { style: S.input, value: form.webhook, onChange: (e) => set("webhook", e.target.value) })),
					react.createElement("button", { style: Object.assign({}, S.btnPrimary, { alignSelf: "end" }), onClick: add }, "保存通道"),
				),
				msg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px" }) }, msg) : null,
				react.createElement(
					"div",
					{ style: { marginTop: "10px", display: "flex", flexDirection: "column", gap: "6px" } },
					(d.channels || []).map((c) => react.createElement(
						"div",
						{ key: c.id, style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12px" } },
						react.createElement("b", null, c.kind),
						react.createElement("span", { style: S.muted }, c.name),
						react.createElement("button", { style: S.btn, onClick: () => test(c.id) }, "测试"),
						react.createElement("button", { style: S.btn, onClick: () => del(c.id) }, "删除"),
					)),
					!(d.channels || []).length ? react.createElement("div", { style: S.muted }, "还没有推送通道。") : null,
				),
			);
		}
		//#endregion

		function BoardTab() {
			const [state, reload] = useApi("/api/board");
			const [marked, setMarked] = react.useState({});
			const [busy, setBusy] = react.useState({});
			const [markErr, setMarkErr] = react.useState("");
			const d = state.data;

			react.useEffect(() => {
				if (d && d.dispositions) setMarked(Object.assign({}, d.dispositions));
			}, [d && d.trade_date]);

			/**
			 * 标记处置。这不是"收藏"——它是个人化学习的数据源：
			 * 采纳/跳过的统计会进 persona，下一轮排序会因此不同。
			 * 所以标记失败必须说出来，不能假装成功。
			 */
			const onMark = react.useCallback(async (item, disp) => {
				setMarkErr("");
				setBusy((prev) => Object.assign({}, prev, { [item.code]: true }));
				try {
					const res = await send("POST", "/api/recommendations/disposition", {
						trade_date: (state.data && state.data.trade_date) || "",
						code: item.code, disposition: disp,
						name: item.name, score: item.score, score_basis: item.score_basis,
						hit_formulas: item.hit_formulas || [], mode: item.mode,
						entry_low: item.entry_low, entry_high: item.entry_high, stop_loss: item.stop_loss,
						strategy_id: (d && d.strategy && d.strategy.id) || "aaagu-core",
						strategy_version: (d && d.strategy && d.strategy.version) || "",
					});
					if (res.data && res.data.ok) {
						setMarked((prev) => Object.assign({}, prev, { [item.code]: disp }));
					} else {
						setMarkErr((res.data && res.data.reason) || "标记失败（HTTP " + res.status + "）");
					}
				} finally {
					setBusy((prev) => Object.assign({}, prev, { [item.code]: false }));
				}
			}, [state.data, d]);

			if (state.loading && !d) return react.createElement("div", { style: S.empty }, "读取中…");
			if (state.error) return react.createElement("div", { style: S.empty }, state.error);
			if (!d) return react.createElement("div", { style: S.empty }, "没有数据");

			if (!d.ok && !(d.items || []).length) {
				return react.createElement(
					"div",
					null,
					react.createElement(PickTodayBox),
					react.createElement(
						"div",
						{ style: S.empty },
						react.createElement("div", { style: { fontSize: "15px", marginBottom: "10px" } }, "还没有复盘结果"),
						react.createElement("div", null, d.reason || ""),
						react.createElement("div", { style: { marginTop: "14px" } }, "也可以用上面的「生成今日推荐」直接走快通道，不必等复盘报告。"),
					),
				);
			}

			return react.createElement(
				"div",
				null,
				react.createElement(PickTodayBox),
				react.createElement(AutomationPanel),
				react.createElement(
					"div",
					{ style: { display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "10px" } },
					react.createElement(
						"div",
						{ style: S.muted },
						"策略 ", (d.strategy && d.strategy.id) || "—",
						" · 个人档案 ", (d.persona && d.persona.name) || "—",
					),
					react.createElement("button", { onClick: reload, style: S.btn, title: "只重读本地报告，不重新计算" }, "刷新页面"),
				),
				markErr ? react.createElement("div", { style: S.errBox }, markErr) : null,
				react.createElement("div", { style: Object.assign({}, S.muted, { marginBottom: "8px" }) }, "刷新只重读本地报告；要按新条件选股，用左侧「智能选股」。"),
				react.createElement(BoardTable, {
					items: d.items || [],
					tradeDate: d.trade_date,
					marked,
					busy,
					onMark,
				}),
				react.createElement(
					"div",
					{ style: Object.assign({}, S.muted, { marginTop: "10px" }) },
					"标记采纳 / 跳过会写进本地账本，参与下一轮的个人化加权 —— 这不是收藏，是训练数据。",
				),
				d.persona && d.persona.summary
					? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "12px" }) }, d.persona.summary)
					: null,
				d.disclaimer ? react.createElement("div", { style: S.disclaimer }, d.disclaimer) : null,
			);
		}
		//#endregion

		//#region 持仓账本（增删查改）
		/**
		 * 这一页是面板的核心 —— 其余页签都是看，只有这里要能改。
		 *
		 * 三个刻意的取舍：
		 *  1. 表单**内联展开**在列表上方，不用弹窗。弹窗在 Electron 的窄窗口里
		 *     会被裁掉，而且用户填到一半点外面就丢了。
		 *  2. 报错**原样显示服务端 reason**。T+1 拒绝、非 100 整数倍、
		 *     代码位数不对，这些原因必须让用户看到，前端自己编一套提示只会更糟。
		 *  3. 已平仓的行不给"加仓/减仓"按钮。允许对一个已清仓的持仓减仓，
		 *     在语义上就是错的，界面上不该给这个入口。
		 */
		const FORM_META = {
			create: {
				title: "建仓",
				hint: "A 股买入必须是 100 股整数倍。止损位建议填 —— 没有止损的持仓在告警页里没法监控。",
				fields: [
					["code", "股票代码", "text", "600519"],
					["name", "名称", "text", "贵州茅台"],
					["price", "成本价", "number", "1500"],
					["qty", "数量（股）", "number", "100"],
					["open_date", "建仓日期", "date", ""],
					["stop_loss", "止损位", "number", ""],
					["target", "目标价", "number", ""],
					["note", "备注", "text", ""],
				],
			},
			buy: {
				title: "加仓",
				hint: "按加权平均成本重算持仓均价，手续费摊进成本。",
				fields: [
					["price", "成交价", "number", ""],
					["qty", "数量（股）", "number", "100"],
				],
			},
			sell: {
				title: "减仓",
				hint: "卖光会自动转成已平仓。T+1：今天买入的部分今天不能卖。",
				fields: [
					["price", "成交价", "number", ""],
					["qty", "数量（股）", "number", ""],
					["exit_reason", "离场原因", "text", "止盈 / 止损 / 换股"],
				],
			},
			edit: {
				title: "修改",
				hint: "只能改止损、目标价和备注。代码、成本、数量是既成事实，录错了请删掉重录。",
				fields: [
					["stop_loss", "止损位", "number", ""],
					["target", "目标价", "number", ""],
					["note", "备注", "text", ""],
				],
			},
		};

		function Field({ name, label, type, placeholder, value, onChange }) {
			return react.createElement(
				"label",
				{ style: S.field },
				react.createElement("span", { style: S.label }, label),
				react.createElement("input", {
					style: S.input,
					type: type,
					name: name,
					placeholder: placeholder || "",
					value: value == null ? "" : value,
					onChange: (e) => onChange(name, e.target.value),
				}),
			);
		}

		function PositionForm({ mode, item, onDone, onCancel }) {
			const meta = FORM_META[mode];
			const [values, setValues] = react.useState(() => {
				const init = {};
				if (mode === "create") {
					init.open_date = todayIso();
				} else if (mode === "sell") {
					init.qty = item ? String(item.qty) : "";
				}
				if (mode === "edit" && item) {
					init.stop_loss = item.stop_loss == null ? "" : String(item.stop_loss);
					init.target = item.target == null ? "" : String(item.target);
					init.note = item.note == null ? "" : String(item.note);
				}
				return init;
			});
			const [err, setErr] = react.useState("");
			const [busy, setBusy] = react.useState(false);

			const set = react.useCallback((k, v) => {
				setValues((prev) => Object.assign({}, prev, { [k]: v }));
			}, []);

			const submit = react.useCallback(async () => {
				setErr("");
				setBusy(true);
				// 空字符串不发给服务端 —— 服务端把 "" 当成"没填"，
				// 但 update 时传 "" 会被当成"要清空"，语义不同，必须过滤。
				const body = {};
				for (const [k] of meta.fields) {
					const v = values[k];
					if (v !== undefined && String(v).trim() !== "") body[k] = v;
				}
				let res;
				if (mode === "create") res = await send("POST", "/api/positions", body);
				else if (mode === "buy") res = await send("POST", "/api/positions/" + item.id + "/buy", body);
				else if (mode === "sell") res = await send("POST", "/api/positions/" + item.id + "/sell", body);
				else res = await send("PATCH", "/api/positions/" + item.id, body);
				setBusy(false);
				if (res.data && res.data.ok) onDone();
				else setErr((res.data && res.data.reason) || "操作失败（HTTP " + res.status + "）");
			}, [mode, item, values, meta.fields, onDone]);

			return react.createElement(
				"div",
				{ style: Object.assign({}, S.card, { borderColor: "color-mix(in srgb, " + UP + " 35%, transparent)" }) },
				react.createElement(
					"div",
					{ style: { display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "12px" } },
					react.createElement(
						"div",
						null,
						react.createElement("b", { style: { fontSize: "14px" } }, meta.title),
						item ? react.createElement("span", { style: Object.assign({}, S.mono, { marginLeft: "8px" }) }, item.code + " " + (item.name || "")) : null,
					),
					react.createElement("button", { style: S.btn, onClick: onCancel }, "取消"),
				),
				react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "6px", lineHeight: 1.7 }) }, meta.hint),
				react.createElement(
					"div",
					{ style: S.formGrid },
					meta.fields.map(([name, label, type, ph]) =>
						react.createElement(Field, {
							key: name, name, label, type, placeholder: ph,
							value: values[name], onChange: set,
						}),
					),
				),
				err ? react.createElement("div", { style: S.errBox }, err) : null,
				react.createElement(
					"div",
					{ style: { marginTop: "14px", display: "flex", gap: "10px" } },
					react.createElement(
						"button",
						{ style: Object.assign({}, S.btnPrimary, busy ? { opacity: 0.6 } : null), onClick: submit, disabled: busy },
						busy ? "提交中…" : "确认" + meta.title,
					),
					react.createElement("button", { style: S.btn, onClick: onCancel }, "取消"),
				),
			);
		}

		function StatBar({ pf }) {
			if (!pf) return null;
			const cells = [
				["持仓", pf.open_count],
				["已平", pf.closed_count],
				["持仓成本", "¥" + money(pf.cost)],
				["持仓市值", pf.market_value == null ? "—" : "¥" + money(pf.market_value)],
				["浮动盈亏", signed(pf.unrealized_pnl)],
				["收益率", pf.unrealized_pct == null ? "—" : signed(pf.unrealized_pct) + "%"],
				["胜率", (pf.win_rate == null ? "—" : pf.win_rate.toFixed(1) + "%")],
			];
			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement(
					"div",
					{ style: S.statRow },
					cells.map(([k, v], i) =>
						react.createElement(
							"div",
							{ key: k, style: S.stat },
							react.createElement("span", { style: S.label }, k),
							react.createElement(
								"span",
								{ style: Object.assign({}, S.statNum, (k === "浮动盈亏" || k === "收益率") ? { color: tint(pf.unrealized_pnl) } : null) },
								v,
							),
						),
					),
				),
			);
		}

		function PositionRow({ it, onEdit }) {
			const open = it.status === "open";
			return react.createElement(
				"tr",
				null,
				react.createElement(
					"td",
					{ style: S.td },
					react.createElement("span", { style: S.mono }, it.code),
					" ",
					react.createElement("b", null, it.name || ""),
				),
				react.createElement("td", { style: Object.assign({}, S.td, S.mono, S.muted) }, it.open_date),
				react.createElement("td", { style: Object.assign({}, S.td, S.num) }, money(it.open_price)),
				react.createElement("td", { style: Object.assign({}, S.td, S.num) }, it.qty),
				react.createElement("td", { style: Object.assign({}, S.td, S.num, S.mono) }, it.current_price == null ? "—" : money(it.current_price)),
				react.createElement("td", { style: Object.assign({}, S.td, S.num, { color: tint(it.unrealized_pnl), fontWeight: 600 }) }, it.unrealized_pnl == null ? "—" : signed(it.unrealized_pnl)),
				react.createElement("td", { style: Object.assign({}, S.td, S.num, { color: tint(it.unrealized_pnl), fontWeight: 600 }) }, it.unrealized_pct == null ? "—" : signed(it.unrealized_pct) + "%"),
				react.createElement("td", { style: Object.assign({}, S.td, S.num, S.mono) }, it.stop_loss == null ? "—" : money(it.stop_loss)),
				react.createElement("td", { style: Object.assign({}, S.td, S.num, S.mono) }, it.target == null ? "—" : money(it.target)),
				react.createElement(
					"td",
					{ style: S.td },
					react.createElement("span", { style: Object.assign({}, S.badge, open ? { color: UP, borderColor: "color-mix(in srgb, " + UP + " 40%, transparent)" } : null) }, open ? "持仓中" : "已平仓"),
					it.exit_reason ? react.createElement("span", { style: Object.assign({}, S.muted, { marginLeft: "6px" }) }, it.exit_reason) : null,
				),

				react.createElement(
					"td",
					{ style: Object.assign({}, S.td, { whiteSpace: "nowrap" }) },
					open ? react.createElement("button", { style: S.btn, onClick: () => onEdit("buy", it) }, "加仓") : null,
					open ? react.createElement("button", { style: Object.assign({}, S.btn, { marginLeft: "6px" }), onClick: () => onEdit("sell", it) }, "减仓") : null,
					react.createElement("button", { style: Object.assign({}, S.btn, { marginLeft: "6px" }), onClick: () => onEdit("edit", it) }, "改"),
					react.createElement("button", { style: Object.assign({}, S.btn, S.btnDanger, { marginLeft: "6px" }), onClick: () => onEdit("delete", it) }, "删"),
				),
			);
		}


		//#region 交易执行（模拟盘 / A0–A4）
		function ExecutionPanel() {
			const [state, reload] = useApi("/api/execution");
			const [form, setForm] = react.useState({ code: "", side: "buy", qty: "100", price: "", strategy_level: "A2", conditional: false, trigger_price: "", trigger_direction: "above" });
			const [msg, setMsg] = react.useState("");
			const d = state.data;
			const set = (k, v) => setForm((prev) => Object.assign({}, prev, { [k]: v }));

			const create = async () => {
				setMsg("");
				const res = await send("POST", "/api/execution/intents", {
					code: form.code.trim(), side: form.side, qty: Number(form.qty),
					price: Number(form.price), strategy_level: form.strategy_level,
					order_type: "limit", phase: "continuous",
					conditional: !!form.conditional, trigger_price: form.trigger_price,
					trigger_direction: form.trigger_direction,
				});
				if (res.data && res.data.ok) {
					setMsg("订单意向已创建：" + res.data.intent.status);
					reload();
				} else setMsg((res.data && res.data.reason) || "创建失败");
			};
			const act = async (id, action) => {
				const res = await send("POST", "/api/execution/intents/" + encodeURIComponent(id) + "/" + action, {});
				if (res.data && res.data.ok) { setMsg("已更新"); reload(); }
				else setMsg((res.data && res.data.reason) || "操作失败");
			};
			const refresh = async (id) => {
				const res = await send("POST", "/api/execution/refresh", { intent_id: id });
				if (res.data && res.data.ok) { setMsg("状态已刷新"); reload(); }
				else setMsg((res.data && res.data.reason) || "刷新失败");
			};
			const [brokerForm, setBrokerForm] = react.useState({ name: "", base_url: "", health_path: "/health" });
			const [brokerMsg, setBrokerMsg] = react.useState("");
			const setBroker = (k, v) => setBrokerForm((prev) => Object.assign({}, prev, { [k]: v }));
			const addBroker = async () => {
				setBrokerMsg("");
				const res = await send("POST", "/api/execution/brokers", { kind: "custom", name: brokerForm.name || "自定义券商", config: { base_url: brokerForm.base_url, health_path: brokerForm.health_path } });
				if (res.data && res.data.ok) { setBrokerMsg("已添加，先测试再启用"); reload(); }
				else setBrokerMsg((res.data && res.data.reason) || "添加失败");
			};
			const brokerAct = async (id, action, body) => {
				const res = await send("POST", "/api/execution/brokers/" + encodeURIComponent(id) + "/" + action, body || {});
				if (res.data && res.data.ok) { setBrokerMsg("已更新"); reload(); }
				else setBrokerMsg((res.data && res.data.reason) || "操作失败");
			};

			if (state.loading && !d) return react.createElement("div", { style: S.empty }, "读取执行中心…");
			if (state.error) return react.createElement("div", { style: S.errBox }, state.error);
			if (!d || !d.ok) return react.createElement("div", { style: S.errBox }, (d && d.reason) || "执行中心不可用");
			const auth = d.authorization || {};
			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement("div", { style: { display: "flex", justifyContent: "space-between", gap: "8px", flexWrap: "wrap" } },
					react.createElement("div", null,
						react.createElement("b", { style: { fontSize: "14px" } }, "交易执行（模拟盘）"),
						react.createElement("span", { style: Object.assign({}, S.muted, { marginLeft: "8px" }) }, "当前授权 " + (auth.level || "A0") + " · " + (auth.label || "只读")),
					),
					react.createElement("span", { style: S.muted }, "paper 模拟盘已内置；自定义券商需先测试再启用"),
				),
				react.createElement("div", { style: { marginTop: "10px", display: "flex", flexDirection: "column", gap: "6px" } },
					(d.brokers || []).map((b) => react.createElement("div", { key: b.id, style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12px", flexWrap: "wrap" } },
						react.createElement("b", null, b.name), react.createElement("span", { style: S.muted }, b.kind + " · " + b.status + (b.enabled ? " · 已启用" : " · 未启用")),
						b.kind === "custom" ? react.createElement("button", { style: S.btn, onClick: () => brokerAct(b.id, "test") }, "测试") : null,
						b.kind === "custom" && b.status === "ok" && !b.enabled ? react.createElement("button", { style: S.btn, onClick: () => brokerAct(b.id, "enable", { enabled: true }) }, "启用") : null,
						b.kind === "custom" ? react.createElement("button", { style: S.btn, onClick: () => { const a = window.prompt("账户别名（只存本地）", ""); if (a) brokerAct(b.id, "bind", { account_label: a }); } }, "绑定账户") : null,
					)),
				),
				react.createElement("div", { style: Object.assign({}, S.formGrid, { marginTop: "8px" }) },
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "自定义券商名称"), react.createElement("input", { style: S.input, value: brokerForm.name, onChange: (e) => setBroker("name", e.target.value) })),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "Base URL"), react.createElement("input", { style: S.input, value: brokerForm.base_url, onChange: (e) => setBroker("base_url", e.target.value), placeholder: "http://127.0.0.1:9000" })),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "健康路径"), react.createElement("input", { style: S.input, value: brokerForm.health_path, onChange: (e) => setBroker("health_path", e.target.value) })),
					react.createElement("button", { style: Object.assign({}, S.btnPrimary, { alignSelf: "end" }), onClick: addBroker }, "添加自定义券商"),
				),
				brokerMsg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "6px" }) }, brokerMsg) : null,
				react.createElement("div", { style: Object.assign({}, S.formGrid, { marginTop: "10px" }) },
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "代码"),
						react.createElement("input", { style: S.input, value: form.code, onChange: (e) => set("code", e.target.value), placeholder: "600519" })),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "方向"),
						react.createElement("select", { style: S.input, value: form.side, onChange: (e) => set("side", e.target.value) },
							react.createElement("option", { value: "buy" }, "买入"), react.createElement("option", { value: "sell" }, "卖出"))),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "数量"),
						react.createElement("input", { style: S.input, type: "number", value: form.qty, onChange: (e) => set("qty", e.target.value) })),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "限价"),
						react.createElement("input", { style: S.input, type: "number", value: form.price, onChange: (e) => set("price", e.target.value) })),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "策略申请等级"),
						react.createElement("select", { style: S.input, value: form.strategy_level, onChange: (e) => set("strategy_level", e.target.value) },
							react.createElement("option", { value: "A2" }, "A2 单笔确认"),
							react.createElement("option", { value: "A3" }, "A3 策略预授权"))),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "条件单"),
						react.createElement("input", { type: "checkbox", checked: !!form.conditional, onChange: (e) => set("conditional", e.target.checked) })),
					form.conditional ? react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "触发价"),
						react.createElement("input", { style: S.input, type: "number", value: form.trigger_price, onChange: (e) => set("trigger_price", e.target.value) })) : null,
					form.conditional ? react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "触发方向"),
						react.createElement("select", { style: S.input, value: form.trigger_direction, onChange: (e) => set("trigger_direction", e.target.value) },
							react.createElement("option", { value: "above" }, "大于等于"),
							react.createElement("option", { value: "below" }, "小于等于"))) : null,
					react.createElement("button", { style: Object.assign({}, S.btnPrimary, { alignSelf: "end" }), onClick: create, disabled: !form.code || !form.price }, "创建订单意向"),
				),
				msg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px" }) }, msg) : null,
				react.createElement("div", { style: { marginTop: "10px", display: "flex", flexDirection: "column", gap: "6px" } },
					(d.intents || []).slice(0, 10).map((it) => react.createElement("div", { key: it.id, style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12px", flexWrap: "wrap" } },
						react.createElement("b", null, it.code), react.createElement("span", null, it.side + " " + it.qty + " @ " + it.price),
						react.createElement("span", { style: S.muted }, it.status + " · " + it.auth_level),
						it.status === "pending_confirm" ? react.createElement("button", { style: S.btnPrimary, onClick: () => act(it.id, "confirm") }, "确认提交") : null,
						(it.status === "pending_confirm" || it.status === "authorized" || it.status === "armed") ? react.createElement("button", { style: S.btn, onClick: () => act(it.id, "cancel") }, "取消") : null,
						it.status === "submitted" ? react.createElement("button", { style: S.btn, onClick: () => refresh(it.id) }, "刷新状态") : null,
					)),
					!(d.intents || []).length ? react.createElement("div", { style: S.muted }, "还没有订单意向。") : null,
				),
				react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px", lineHeight: 1.7 }) }, "A0/A1 不能下单；A2 每单确认；A3/A4 预授权后直接进入模拟盘。真实券商需单独接入。"),
			);
		}
		//#endregion

		function PortfolioTab() {
			const [filter, setFilter] = react.useState("all");
			const [state, reload] = useApi("/api/positions?status=" + filter);
			const [editor, setEditor] = react.useState(null);
			const [delErr, setDelErr] = react.useState("");

			react.useEffect(() => {
				const id = window.setInterval(reload, 60000);
				const onOnline = () => reload();
				const onVisible = () => { if (!document.hidden) reload(); };
				window.addEventListener("online", onOnline);
				document.addEventListener("visibilitychange", onVisible);
				return () => { window.clearInterval(id); window.removeEventListener("online", onOnline); document.removeEventListener("visibilitychange", onVisible); };
			}, [reload]);

			const d = state.data;
			const items = (d && d.items) || [];

			const onEdit = react.useCallback((mode, item) => {
				setDelErr("");
				setEditor({ mode, item });
			}, []);

			const onDone = react.useCallback(() => {
				setEditor(null);
				reload();
			}, [reload]);

			const doDelete = react.useCallback(async (item) => {
				setDelErr("");
				const res = await send("DELETE", "/api/positions/" + item.id);
				if (res.data && res.data.ok) {
					setEditor(null);
					reload();
				} else {
					setDelErr((res.data && res.data.reason) || "删除失败");
				}
			}, [reload]);

			const head = ["代码 / 名称", "建仓日", "成本", "数量", "现价", "浮动盈亏", "收益率", "止损", "目标", "状态", "操作"];

			return react.createElement(
				"div",
				null,
				react.createElement(ExecutionPanel),
				react.createElement(StatBar, { pf: d && d.portfolio }),
				react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "-4px", marginBottom: "10px" }) }, "现价自动刷新：免费 L1 优先 · 60 秒/联网/回到页面时更新；取不到价显示 —"),
				react.createElement(
					"div",
					{ style: { display: "flex", alignItems: "center", justifyContent: "space-between", gap: "12px", marginBottom: "12px", flexWrap: "wrap" } },
					react.createElement(
						"div",
						{ style: { display: "flex", gap: "8px" } },
						[
							["all", "全部"],
							["open", "持仓中"],
							["closed", "已平仓"],
						].map(([id, label]) =>
							react.createElement(
								"button",
								{
									key: id,
									style: id === filter ? Object.assign({}, S.btn, S.btnOn) : S.btn,
									onClick: () => setFilter(id),
								},
								label,
							),
						),
					),
					react.createElement(
						"div",
						{ style: { display: "flex", gap: "8px" } },
						react.createElement("button", { style: S.btn, onClick: reload }, "刷新"),
						react.createElement(
							"button",
							{ style: S.btnPrimary, onClick: () => setEditor({ mode: "create", item: null }) },
							"+ 建仓",
						),
					),
				),
				editor && editor.mode !== "delete"
					? react.createElement(PositionForm, {
							mode: editor.mode,
							item: editor.item,
							onDone,
							onCancel: () => setEditor(null),
					  })
					: null,
				editor && editor.mode === "delete"
					? react.createElement(
							"div",
							{ style: Object.assign({}, S.card, { borderColor: "color-mix(in srgb, " + UP + " 40%, transparent)" }) },
							react.createElement("b", null, "确认删除这一条？"),
							react.createElement(
								"div",
								{ style: Object.assign({}, S.muted, { marginTop: "6px", lineHeight: 1.8 }) },
								editor.item.code + " " + (editor.item.name || "") + " · " + editor.item.qty + " 股 · 建仓 " + editor.item.open_date,
								react.createElement("br"),
								"成交明细会一起删掉。已平仓的记录建议留着 —— 那是复盘时的自证材料。",
							),
							delErr ? react.createElement("div", { style: S.errBox }, delErr) : null,
							react.createElement(
								"div",
								{ style: { marginTop: "12px", display: "flex", gap: "10px" } },
								react.createElement("button", { style: Object.assign({}, S.btnPrimary, { background: UP }), onClick: () => doDelete(editor.item) }, "确认删除"),
								react.createElement("button", { style: S.btn, onClick: () => setEditor(null) }, "取消"),
							),
					  )
					: null,
				state.error ? react.createElement("div", { style: S.errBox }, state.error) : null,
				items.length
					? react.createElement(
							"table",
							{ style: S.table },
							react.createElement(
								"thead",
								null,
								react.createElement(
									"tr",
									null,
									head.map((t) => react.createElement("th", { key: t, style: S.th }, t)),
								),
							),
							react.createElement(
								"tbody",
								null,
								items.map((it) => react.createElement(PositionRow, { key: it.id, it, onEdit })),
							),
					  )
					: react.createElement(
							"div",
							{ style: S.empty },
							react.createElement("div", { style: { fontSize: "15px", marginBottom: "8px" } }, "还没有持仓记录"),
							react.createElement("div", null, "点右上角「+ 建仓」开始记。记下来的每一笔都会进本地账本，"),
							react.createElement("div", null, "平仓后自动算盈亏和胜率 —— 这些数字是复盘时唯一能信的东西。"),
					  ),
				react.createElement(
					"div",
					{ style: S.disclaimer },
					"账本只存在本机（%LOCALAPPDATA%\\AShareBang\\ledger.db），不上传。所有数字由代码计算，模型不参与。",
				),
			);
		}
		//#endregion

		//#region 个股诊断
		/**
		 * 诊断要联网取日线，一次 1~3 秒，所以**必须用户主动点**才发请求 ——
		 * 进页面就自动拉，会让切页签变成等待。服务端有 90 秒缓存兜住连点。
		 */
		function DiagnoseTab() {
			const [code, setCode] = react.useState("");
			const [mode, setMode] = react.useState("default");
			const [busy, setBusy] = react.useState(false);
			const [res, setRes] = react.useState(null);

			const run = react.useCallback(async () => {
				const digits = String(code || "").replace(/\D/g, "");
				if (digits.length !== 6) {
					setRes({ data: null, error: "股票代码要 6 位数字" });
					return;
				}
				setBusy(true);
				setRes(null);
				const base = await resolveApi();
				try {
					const r = await fetch(
						base + "/api/diagnose?code=" + encodeURIComponent(digits) +
							"&mode=" + encodeURIComponent(mode || "default"),
						{ cache: "no-store" },
					);
					const d = await r.json();
					setRes({ data: d, error: d && d.ok ? null : (d && d.reason) || "诊断失败" });
				} catch (e) {
					setRes({ data: null, error: "连不上数据服务。" });
				}
				setBusy(false);
			}, [code, mode]);

			const d = res && res.data;
			const st = (d && d.structure) || {};

			return react.createElement(
				"div",
				null,
				react.createElement(
					"div",
					{ style: S.card },
					react.createElement(
						"div",
						{ style: S.formGrid },
						react.createElement(Field, {
							name: "code", label: "股票代码", type: "text", placeholder: "600519",
							value: code, onChange: (k, v) => setCode(v),
						}),
						react.createElement(
							"label",
							{ style: S.field },
							react.createElement("span", { style: S.label }, "止损模式"),
							react.createElement(
								"select",
								{
									style: S.input,
									value: mode,
									onChange: (e) => setMode(e.target.value),
								},
								["default", "龙头低吸", "弹跳模式", "两点半", "波段选股", "容量剧本"].map((m) =>
									react.createElement("option", { key: m, value: m }, m === "default" ? "默认（技术位优先）" : m),
								),
							),
						),
					),
					react.createElement(
						"div",
						{ style: { marginTop: "12px", display: "flex", gap: "10px", alignItems: "center" } },
						react.createElement(
							"button",
							{ style: Object.assign({}, S.btnPrimary, busy ? { opacity: 0.6 } : null), onClick: run, disabled: busy },
							busy ? "取数中…" : "诊断",
						),
						react.createElement("span", { style: S.muted }, "日线级诊断 · 首次约 2 秒"),
					),
				),
				res && res.error ? react.createElement("div", { style: S.errBox }, res.error) : null,
				d && d.ok
					? react.createElement(
							"div",
							null,
							react.createElement(
								"div",
								{ style: S.card },
								react.createElement(
									"div",
									{ style: { display: "flex", alignItems: "baseline", gap: "10px", flexWrap: "wrap" } },
									react.createElement("b", { style: { fontSize: "16px" } }, d.name || d.code),
									react.createElement("span", { style: Object.assign({}, S.mono, S.muted) }, d.code),
									react.createElement("span", { style: { fontSize: "18px", fontWeight: 600 } }, money(d.close)),
									react.createElement(
										"span",
										{ style: { color: tint(d.pct_chg), fontWeight: 600 } },
										signed(d.pct_chg) + "%",
									),
									d.cached ? react.createElement("span", { style: S.muted }, "（90 秒内缓存）") : null,
								),
								react.createElement(
									"div",
									{ style: Object.assign({}, S.statRow, { marginTop: "14px" }) },
									[
										["MA5", money(st.ma5)],
										["MA10", money(st.ma10)],
										["MA20", money(st.ma20)],
										["MA375", money(st.ma375)],
										["MACD DIF", st.macd_dif],
										["MACD DEA", st.macd_dea],
									].map(([k, v]) =>
										react.createElement(
											"div",
											{ key: k, style: S.stat },
											react.createElement("span", { style: S.label }, k),
											react.createElement("span", { style: { fontSize: "14px", fontVariantNumeric: "tabular-nums" } }, v == null ? "—" : v),
										),
									),
								),
								react.createElement(
									"div",
									{ style: Object.assign({}, S.healthBar, { marginTop: "12px" }) },
									react.createElement(
										"span",
										null,
										react.createElement("span", { style: Object.assign({}, S.dot, { background: st.ma_bull ? UP : DOWN }) }),
										"均线多头 ",
										react.createElement("b", null, st.ma_bull ? "是" : "否"),
									),
									react.createElement(
										"span",
										null,
										react.createElement("span", { style: Object.assign({}, S.dot, { background: st.macd_water ? UP : DOWN }) }),
										"MACD 水上 ",
										react.createElement("b", null, st.macd_water ? "是" : "否"),
									),
									react.createElement(
										"span",
										null,
										"可交易 ",
										react.createElement(
											"b",
											{ style: { color: d.tradable && d.tradable.ok ? DOWN : UP } },
											d.tradable && d.tradable.ok ? "可以" : "不行",
										),
										d.tradable && !d.tradable.ok ? "（" + d.tradable.reason + "）" : "",
									),
								),
							),
							react.createElement(
								"div",
								{ style: S.card },
								react.createElement("div", { style: S.label }, "止损位"),
								react.createElement(
									"div",
									{ style: { display: "flex", alignItems: "baseline", gap: "12px", marginTop: "6px" } },
									react.createElement("span", { style: { fontSize: "22px", fontWeight: 600, color: UP } }, money(d.stop_loss)),
									react.createElement(
										"span",
										{ style: S.muted },
										d.close ? "距现价 " + signed(((d.stop_loss / d.close - 1) * 100)) + "%" : "",
									),
								),
								react.createElement(
									"div",
									{ style: Object.assign({}, S.muted, { marginTop: "6px", lineHeight: 1.8 }) },
									"取技术位与固定百分比中更近的那个，且不超过 -10%。除权日需要另行调整，否则会误触发。",
								),
							),
							(d.signals || []).length
								? react.createElement(
										"div",
										{ style: S.card },
										react.createElement("div", { style: S.label }, "信号"),
										react.createElement(
											"ul",
											{ style: Object.assign({}, S.todo, { margin: "6px 0 0", paddingLeft: "20px" }) },
											d.signals.map((x) => react.createElement("li", { key: x }, x)),
										),
								  )
								: null,
							(d.risks || []).length
								? react.createElement(
										"div",
										{ style: S.card },
										react.createElement("div", { style: S.label }, "风险"),
										react.createElement(
											"ul",
											{ style: Object.assign({}, S.todo, { margin: "6px 0 0", paddingLeft: "20px", color: UP }) },
											d.risks.map((x) => react.createElement("li", { key: x }, x)),
										),
								  )
								: null,
							react.createElement("div", { style: S.disclaimer }, d.data_note || ""),
					  )
					: null,
			);
		}
		//#endregion

		//#region 策略管理
		/**
		 * 参数能改，但**边界由服务端说了算**。
		 * 前端不做范围校验的最终判断 —— 前端的校验只是省一次往返，
		 * 真正的安全边界必须写在服务端（`PARAM_BOUNDS`）。
		 */
		function ParamRow({ spec, value, onChange }) {
			const isEnum = spec.enum && spec.enum.length;
			const hint = spec.bounds
				? "范围 " + spec.bounds[0] + " ~ " + spec.bounds[1]
				: spec.type === "boolean"
				? "true / false"
				: "";
			return react.createElement(
				"label",
				{ style: S.field },
				react.createElement(
					"span",
					{ style: S.label },
					spec.label,
					spec.overridden ? react.createElement("span", { style: { color: UP, marginLeft: "5px" } }, "· 已改") : null,
				),
				isEnum
					? react.createElement(
							"select",
							{ style: S.input, value: String(value), onChange: (e) => onChange(spec.key, e.target.value) },
							spec.enum.map((v) => react.createElement("option", { key: String(v), value: String(v) }, String(v))),
					  )
					: react.createElement("input", {
							style: S.input,
							type: spec.type === "boolean" ? "text" : spec.type === "number" ? "number" : "text",
							value: value == null ? "" : String(value),
							onChange: (e) => onChange(spec.key, e.target.value),
					  }),
				hint ? react.createElement("span", { style: Object.assign({}, S.muted, { fontSize: "10px" }) }, hint) : null,
			);
		}

		/**
		 * 改完参数后重跑并对比。
		 *
		 * 为什么不是一个按钮直接 await：一次重跑缓存命中约 20 秒、首次要逐只
		 * 拉日线可能 3~5 分钟。HTTP 请求挂在那里等，浏览器会超时、用户会以为
		 * 卡死。所以服务端做成后台作业，这里每 2 秒轮一次状态。
		 */
		function RerunBox({ item }) {
			const [job, setJob] = react.useState(null);
			const [err, setErr] = react.useState("");
			const [busy, setBusy] = react.useState(false);
			const timer = react.useRef(null);

			const stop = react.useCallback(() => {
				if (timer.current) {
					clearInterval(timer.current);
					timer.current = null;
				}
			}, []);

			// 组件卸载时一定要停掉轮询，否则离开页签后还在后台打请求
			react.useEffect(() => stop, [stop]);

			const poll = react.useCallback(
				(jid) => {
					stop();
					timer.current = setInterval(async () => {
						const res = await send("GET", "/api/strategies/jobs/" + jid);
						const d = res.data;
						if (!d || !d.ok) {
							stop();
							setBusy(false);
							setErr((d && d.reason) || "查不到作业状态");
							return;
						}
						setJob(d);
						if (d.state !== "running") {
							stop();
							setBusy(false);
						}
					}, 2000);
				},
				[stop],
			);

			const start = react.useCallback(async () => {
				setErr("");
				setJob(null);
				setBusy(true);
				const res = await send("POST", "/api/strategies/" + item.id + "/rerun", {});
				const d = res.data;
				if (!d || !d.ok) {
					setBusy(false);
					setErr((d && d.reason) || "重跑没能启动（HTTP " + res.status + "）");
					return;
				}
				setJob(d);
				poll(d.job_id);
			}, [item, poll]);

			const diff = job && job.diff;
			let body = null;
			if (job && job.state === "running") {
				const sec = typeof job.elapsed === "number" ? job.elapsed.toFixed(0) : "0";
				body = react.createElement(
					"div",
					{ style: Object.assign({}, S.muted, { marginTop: "10px" }) },
					"重跑中… 已用 ",
					react.createElement("b", null, sec + " 秒"),
					"。缓存命中约 20 秒，首次要逐只拉日线可能 3~5 分钟，可以先做别的。",
					job.hint ? react.createElement("div", { style: { marginTop: "4px", color: WARN } }, job.hint) : null,
				);
			} else if (job && job.state === "failed") {
				body = react.createElement(
					"div",
					{ style: S.errBox },
					"重跑失败：",
					job.reason || "没有原因（这本身是缺陷）",
				);
			} else if (job && job.state === "done" && diff) {
				const same = !diff.added.length && !diff.removed.length && !diff.moved.length;
				const line = (label, color, text) =>
					react.createElement(
						"div",
						{ style: { marginTop: "6px" } },
						react.createElement("span", { style: Object.assign({}, S.muted, { marginRight: "6px" }) }, label),
						react.createElement("span", { style: color ? { color } : null }, text),
					);
				const names = (arr, extra) =>
					arr.length
						? arr
								.map((x) => (x.name ? x.name + "(" + x.code + ")" : x.code) + (extra ? extra(x) : ""))
								.join("、")
						: "—";
				body = react.createElement(
					"div",
					{ style: Object.assign({}, S.card, { marginTop: "10px", background: "color-mix(in srgb, currentColor 3%, transparent)" }) },
					react.createElement(
						"div",
						{ style: S.healthBar },
						react.createElement("span", null, "重跑前 ", react.createElement("b", null, diff.count_before), " 只"),
						react.createElement("span", null, "重跑后 ", react.createElement("b", null, diff.count_after), " 只"),
						react.createElement("span", null, "保住 ", react.createElement("b", null, diff.kept), " 只"),
						react.createElement("span", { style: S.muted }, "耗时 " + (job.elapsed ?? "?") + " 秒"),
					),
					same
						? react.createElement(
								"div",
								{ style: Object.assign({}, S.muted, { marginTop: "8px", lineHeight: 1.8 }) },
								"榜单没有任何变化 —— 说明刚改的参数在当前行情下不敏感。这不等于参数无效，只是这一轮没触发差异。",
						  )
						: null,
					diff.added.length ? line("新进 " + diff.added.length + " 只", DOWN, names(diff.added, (x) => (x.rank ? " #" + x.rank : ""))) : null,
					diff.removed.length ? line("掉出 " + diff.removed.length + " 只", UP, names(diff.removed)) : null,
					diff.moved.length
						? line(
								"名次变动 " + diff.moved.length + " 只",
								null,
								diff.moved
									.slice(0, 6)
									.map((x) => (x.name || x.code) + " " + (x.from ?? "?") + "→" + (x.to ?? "?"))
									.join("、") + (diff.moved.length > 6 ? " …" : ""),
						  )
						: null,
				);
			}

			return react.createElement(
				"div",
				{ style: { marginTop: "10px" } },
				react.createElement(
					"button",
					{
						style: Object.assign({}, S.btn, busy ? { opacity: 0.55 } : null),
						onClick: start,
						disabled: busy,
					},
					busy ? "重跑中…" : "重跑并对比",
				),
				err ? react.createElement("div", { style: S.errBox }, err) : null,
				body,
			);
		}

		function StrategyCard({ item, onSaved }) {
			const [vals, setVals] = react.useState(() => Object.assign({}, item.effective));
			const [err, setErr] = react.useState("");
			const [msg, setMsg] = react.useState("");
			const [busy, setBusy] = react.useState(false);

			const set = react.useCallback((k, v) => {
				setVals((prev) => Object.assign({}, prev, { [k]: v }));
			}, []);

			const save = react.useCallback(async () => {
				setErr("");
				setMsg("");
				setBusy(true);
				const patch = {};
				for (const s of item.schema) {
					const now = vals[s.key];
					if (now === undefined) continue;
					// 只提交改动过的，避免把未改的参数也写进 persona 造成"看起来改过"
					if (String(now) !== String(item.effective[s.key])) patch[s.key] = now;
				}
				if (!Object.keys(patch).length) {
					setBusy(false);
					setMsg("没有改动");
					return;
				}
				const res = await send("PATCH", "/api/strategies/" + item.id + "/params", { params: patch });
				setBusy(false);
				if (res.data && res.data.ok) {
					setMsg("已保存，下一轮复盘生效");
					if (onSaved) onSaved();
				} else {
					setErr((res.data && res.data.reason) || "保存失败（HTTP " + res.status + "）");
				}
			}, [item, vals, onSaved]);

			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement(
					"div",
					{ style: { display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "12px", flexWrap: "wrap" } },
					react.createElement(
						"div",
						null,
						react.createElement("b", { style: { fontSize: "15px" } }, item.name),
						react.createElement("span", { style: Object.assign({}, S.mono, S.muted, { marginLeft: "8px" }) }, item.id + " v" + item.version),
					),
					react.createElement(
						"span",
						{ style: Object.assign({}, S.badge, item.enabled ? { color: DOWN, borderColor: "color-mix(in srgb, " + DOWN + " 40%, transparent)" } : { color: WARN, borderColor: "color-mix(in srgb, " + WARN + " 40%, transparent)" }) },
						item.enabled ? "可启用" : "数据不足",
					),
				),
				item.description
					? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "6px", lineHeight: 1.8 }) }, item.description)
					: null,
				react.createElement(
					"div",
					{ style: Object.assign({}, S.healthBar, { marginTop: "10px" }) },
					react.createElement("span", null, "公式 ", react.createElement("b", null, (item.formulas || []).length), " 个"),
					react.createElement("span", null, "场景 ", (item.scenarios || []).join(" / ") || "—"),
					react.createElement("span", null, "数据门槛 ", item.min_data_tier),
					item.missing_optional && item.missing_optional.length
						? react.createElement("span", { style: { color: WARN } }, "缺可选数据 " + item.missing_optional.length + " 项（只降级，不阻塞）")
						: null,
					item.disabled_reason ? react.createElement("span", { style: { color: UP } }, item.disabled_reason) : null,
				),
				react.createElement(
					"div",
					{ style: Object.assign({}, S.muted, { marginTop: "12px" }) },
					"参数（改完点保存，下一轮复盘按新参数算）",
				),
				react.createElement(
					"div",
					{ style: S.formGrid },
					(item.schema || []).map((s) =>
						react.createElement(ParamRow, { key: s.key, spec: s, value: vals[s.key], onChange: set }),
					),
				),
				err ? react.createElement("div", { style: S.errBox }, err) : null,
				msg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "10px", color: DOWN }) }, msg) : null,
				react.createElement(
					"div",
					{ style: { marginTop: "12px" } },
					react.createElement(
						"button",
						{ style: Object.assign({}, S.btnPrimary, busy ? { opacity: 0.6 } : null), onClick: save, disabled: busy },
						busy ? "保存中…" : "保存参数",
					),
					react.createElement(RerunBox, { item: item }),
				),
			);
		}

		/**
		 * 策略之间的对比。
		 *
		 * 差异计算放在服务端（`/api/strategies/compare`），不在这里重写一遍 ——
		 * 同一套比较逻辑写两份，迟早会不一致，而且不一致时没人会发现。
		 * 只有装了第二个策略才有意义，所以只有一个时这里只说明情况。
		 */
		function StrategyCompare({ items }) {
			const ids = (items || []).map((x) => x.id);
			const [a, setA] = react.useState(ids[0] || "");
			const [b, setB] = react.useState(ids[1] || ids[0] || "");
			const [res, setRes] = react.useState(null);
			const [busy, setBusy] = react.useState(false);
			const [err, setErr] = react.useState("");

			const run = react.useCallback(async () => {
				setBusy(true);
				setErr("");
				const r = await send("GET", "/api/strategies/compare?a=" + encodeURIComponent(a) + "&b=" + encodeURIComponent(b));
				setBusy(false);
				if (!r.data || !r.data.ok) {
					setRes(null);
					setErr((r.data && r.data.reason) || "对比失败（HTTP " + r.status + "）");
					return;
				}
				setRes(r.data);
			}, [a, b]);

			if (!items || items.length < 2) {
				return react.createElement(
					"div",
					{ style: S.card },
					react.createElement("div", { style: S.label }, "策略对比"),
					react.createElement(
						"div",
						{ style: Object.assign({}, S.muted, { marginTop: "8px", lineHeight: 1.8 }) },
						"现在只装了 1 个策略，没有可比的对象。装上第二个（内置或付费策略包）之后，这里能逐项比公式、参数默认值和数据门槛。",
					),
				);
			}

			const sel = (val, on) =>
				react.createElement(
					"select",
					{ style: S.input, value: val, onChange: (e) => on(e.target.value) },
					ids.map((id) => react.createElement("option", { key: id, value: id }, id)),
				);

			const d = res && res.diff;
			const row = (label, av, bv) =>
				react.createElement(
					"div",
					{ style: { marginTop: "6px", display: "flex", gap: "10px", flexWrap: "wrap" } },
					react.createElement("span", { style: Object.assign({}, S.muted, { minWidth: "86px" }) }, label),
					react.createElement("span", { style: { flex: 1, minWidth: "180px" } }, "A：" + (av || "—")),
					react.createElement("span", { style: { flex: 1, minWidth: "180px" } }, "B：" + (bv || "—")),
				);
			const list = (arr) => (arr && arr.length ? arr.join("、") : "—");

			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement("div", { style: S.label }, "策略对比"),
				react.createElement(
					"div",
					{ style: Object.assign({}, S.formGrid, { marginTop: "10px" }) },
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "A"), sel(a, setA)),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "B"), sel(b, setB)),
				),
				err ? react.createElement("div", { style: S.errBox }, err) : null,
				d
					? react.createElement(
							"div",
							{ style: Object.assign({}, S.card, { marginTop: "10px", background: "color-mix(in srgb, currentColor 3%, transparent)" }) },
							res.same_strategy
								? react.createElement("div", { style: Object.assign({}, S.muted, { marginBottom: "8px" }) }, "两边选的是同一个策略，下面全是「相同」。换一个再比。")
								: null,
							row("版本", res.a.version, res.b.version),
							row("数据门槛", res.a.min_data_tier + (d.tier_same ? "（相同）" : ""), res.b.min_data_tier),
							row("适用场景", list(res.a.scenarios), list(res.b.scenarios)),
							row("公式数", String(res.a.formulas.length), String(res.b.formulas.length)),
							row("仅 A 有", list(d.formulas.only_a), list(d.formulas.only_b)),
							row("共有公式", list(d.formulas.shared), list(d.formulas.shared)),
							row("仅 A 参数", list(d.params.only_a), list(d.params.only_b)),
							row("默认值不同", (d.params.defaults_differ || []).map((x) => x.key + " " + x.a).join("、"), (d.params.defaults_differ || []).map((x) => x.key + " " + x.b).join("、")),
							row("必需字段差异", list(d.fields.only_a), list(d.fields.only_b)),
					  )
					: null,
				react.createElement(
					"div",
					{ style: { marginTop: "12px" } },
					react.createElement(
						"button",
						{ style: Object.assign({}, S.btnPrimary, busy ? { opacity: 0.6 } : null), onClick: run, disabled: busy || !a || !b },
						busy ? "对比中…" : "对比",
					),
				),
			);
		}

		function SkillBookCard() {
			const [state, reload] = useApi("/api/skills");
			const [text, setText] = react.useState("");
			const [busy, setBusy] = react.useState(false);
			const [msg, setMsg] = react.useState("");
			const [err, setErr] = react.useState("");
			const [preview, setPreview] = react.useState(null);
			const d = state.data;
			const skills = (d && d.skills) || [];
			const active = (d && d.active) || "aaagu-core";

			const loadTemplate = react.useCallback(async () => {
				setErr(""); setMsg("");
				const res = await send("GET", "/api/skills/template");
				if (res.data && res.data.ok) setText(res.data.text || "");
				else setErr((res.data && res.data.reason) || "模板读取失败");
			}, []);

			const loadActive = react.useCallback(async () => {
				setErr(""); setMsg("");
				const res = await send("GET", "/api/skills/" + encodeURIComponent(active));
				if (res.data && res.data.ok) setText(res.data.text || "");
				else setErr((res.data && res.data.reason) || "读取失败");
			}, [active]);

			const compile = react.useCallback(async () => {
				setBusy(true); setErr(""); setMsg(""); setPreview(null);
				const res = await send("POST", "/api/skills/compile", { text });
				setBusy(false);
				setPreview(res.data || null);
				if (!res.data || !res.data.ok) {
					setErr((res.data && (res.data.errors || []).join("；")) || (res.data && res.data.reason) || "编译失败");
				} else {
					setMsg("编译通过；确认后点「保存并启用」");
				}
			}, [text]);

			const save = react.useCallback(async () => {
				setBusy(true); setErr(""); setMsg("");
				const res = await send("POST", "/api/skills/save", { text, confirm: true, activate: true });
				setBusy(false);
				if (res.data && res.data.ok && res.data.saved) {
					setMsg("已保存到本机策略本，并设为当前策略");
					setPreview(res.data);
					reload();
				} else {
					setErr((res.data && (res.data.errors || []).join("；")) || (res.data && res.data.reason) || "保存失败");
				}
			}, [text, reload]);

			const activate = react.useCallback(async (slug) => {
				setErr(""); setMsg("");
				const res = await send("POST", "/api/skills/activate", { slug });
				if (res.data && res.data.ok) {
					setMsg("当前策略已切换为 " + res.data.active);
					reload();
				} else {
					setErr((res.data && res.data.reason) || "切换失败");
				}
			}, [reload]);

			if (!d) return null;
			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement("div", { style: { fontSize: "14px", fontWeight: 600 } }, "策略本（客户自己的 skill.md）"),
				react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "4px", lineHeight: 1.8 }) },
					"粘贴/编辑 skill.md，先编译预览，确认后保存到本机并设为当前策略。保存的是 YAML 契约 + Markdown 解释，不执行代码。"),
				react.createElement(
					"div",
					{ style: { display: "flex", gap: "8px", flexWrap: "wrap", marginTop: "10px" } },
					react.createElement("button", { style: S.btn, onClick: loadTemplate, disabled: busy }, "载入模板"),
					react.createElement("button", { style: S.btn, onClick: loadActive, disabled: busy }, "载入当前策略"),
					react.createElement("button", { style: S.btn, onClick: compile, disabled: busy || !text.trim() }, busy ? "处理中…" : "编译预览"),
					react.createElement("button", { style: S.btnPrimary, onClick: save, disabled: busy || !text.trim() }, "保存并启用"),
				),
				react.createElement("textarea", {
					style: Object.assign({}, S.input, { width: "100%", minHeight: "180px", marginTop: "10px", fontFamily: "ui-monospace, Consolas, monospace", fontSize: "12px", resize: "vertical" }),
					value: text,
					onChange: (e) => setText(e.target.value),
					placeholder: "点「载入模板」开始；必须有 YAML front matter（--- 开头），否则编译会报错。",
				}),
				msg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px", color: DOWN }) }, msg) : null,
				err ? react.createElement("div", { style: S.errBox }, err) : null,
				preview ? react.createElement("pre", {
					style: Object.assign({}, S.mono, { whiteSpace: "pre-wrap", maxHeight: "260px", overflow: "auto", padding: "10px", border: BORDER_SOFT, borderRadius: "8px", marginTop: "10px" }),
				}, JSON.stringify(preview.spec || preview.preview || preview, null, 2)) : null,
				react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "12px" }) }, "当前策略：", react.createElement("b", null, active)),
				react.createElement("div", { style: { display: "flex", flexDirection: "column", gap: "6px", marginTop: "8px" } },
					skills.map((s) => react.createElement("div", {
						key: s.slug,
						style: { display: "flex", alignItems: "center", gap: "10px", justifyContent: "space-between" },
					},
						react.createElement("span", null,
							react.createElement("b", null, s.name || s.slug),
							" ", react.createElement("span", { style: S.mono }, s.slug),
							" ", react.createElement("span", { style: S.muted }, s.version || "")),
						s.slug === active
							? react.createElement("span", { style: S.badge }, "当前")
							: react.createElement("button", { style: S.btn, onClick: () => activate(s.slug) }, "启用"),
					))),
			);
		}


		//#region 策略注册表 / 策略市场
		const STRATEGY_SOURCE_LABEL = { platform: "平台自研", certified: "认证第三方", private: "我的私有" };
		const STRATEGY_CONTACT_EMAIL = "support@example.com";
		function StrategyRegistryPanel() {
			const [state, reload] = useApi("/api/strategy-registry");
			const [msg, setMsg] = react.useState("");
			const [indexUrl, setIndexUrl] = react.useState("");
			const [indexBusy, setIndexBusy] = react.useState(false);
			const [indexMsg, setIndexMsg] = react.useState("");
			const d = state.data;
			const act = async (path, body) => {
				const res = await send("POST", path, body || {});
				if (res.data && res.data.ok) {
					setMsg("已更新");
					reload();
				} else setMsg((res.data && res.data.reason) || "操作失败");
			};
			if (state.loading && !d) return react.createElement("div", { style: S.empty }, "读取策略注册表…");
			if (state.error) return react.createElement("div", { style: S.errBox }, state.error);
			if (!d || !d.ok) return react.createElement("div", { style: S.errBox }, (d && d.reason) || "策略注册表不可用");
			return react.createElement(
				"div",
				null,
				react.createElement(
					"div",
					{ style: S.card },
					react.createElement("b", { style: { fontSize: "14px" } }, "我的策略与注册表"),
					react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "4px" }) }, "内置、客户私有、平台/认证第三方统一版本；启用只切换当前策略，不执行任意代码。"),
					react.createElement("div", { style: { marginTop: "10px", display: "flex", gap: "6px" } },
						react.createElement("input", { style: Object.assign({}, S.input, { flex: 1 }), value: indexUrl, onChange: (e) => setIndexUrl(e.target.value), placeholder: "策略索引 URL，例如 https://example.com/index.json" }),
						react.createElement("button", { style: S.btnPrimary, disabled: indexBusy || !indexUrl.trim(), onClick: async () => {
							setIndexBusy(true); setIndexMsg("");
							const res = await send("POST", "/api/strategy-registry/import-index", { url: indexUrl.trim() });
							setIndexBusy(false);
							if (res.data && res.data.ok) { setIndexMsg("导入 " + res.data.imported + "，跳过 " + res.data.skipped + (res.data.errors && res.data.errors.length ? "，错误 " + res.data.errors.length : "")); reload(); }
							else setIndexMsg((res.data && res.data.reason) || "导入失败");
						} }, indexBusy ? "导入中…" : "导入索引源")),
					indexMsg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "4px" }) }, indexMsg) : null,
					react.createElement(
						"div",
						{ style: { marginTop: "10px", display: "flex", flexDirection: "column", gap: "6px" } },
						(d.items || []).map((it) => react.createElement(
							"div",
							{ key: it.id, style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12px", flexWrap: "wrap" } },
							react.createElement("b", null, it.name),
							react.createElement("span", { style: S.mono }, it.id + " v" + it.version),
							react.createElement("span", { style: S.muted }, STRATEGY_SOURCE_LABEL[it.source] || it.source),
							react.createElement("span", { style: S.muted }, it.enabled ? "当前启用" : (it.status === "installed" ? "已安装" : it.status)),
							it.source !== "private" && !it.enabled
								? react.createElement("button", { style: S.btn, onClick: () => act("/api/strategy-registry/toggle", { id: it.id, enabled: true }) }, "启用")
								: null,
							it.enabled
								? react.createElement("button", { style: S.btn, onClick: () => act("/api/strategy-registry/toggle", { id: it.id, enabled: false }) }, "停用")
								: null,
						)),
					),
					msg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px" }) }, msg) : null,
				),
				react.createElement(
					"div",
					{ style: S.card },
					react.createElement("b", { style: { fontSize: "14px" } }, "策略市场"),
					react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "4px" }) }, "平台自研 + 认证第三方；当前只做货架/安装/启用，不执行任意代码。付费策略购买/退款请邮件联系 " + STRATEGY_CONTACT_EMAIL + "（人工确认）。"),
					react.createElement(
						"div",
						{ style: { marginTop: "10px", display: "flex", flexDirection: "column", gap: "6px" } },
						(d.market || []).map((it) => react.createElement(
							"div",
							{ key: it.id, style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12px", flexWrap: "wrap" } },
							react.createElement("b", null, it.name),
							react.createElement("span", { style: S.muted }, STRATEGY_SOURCE_LABEL[it.source] || it.source),
							react.createElement("span", { style: S.muted }, it.version),
							react.createElement("span", null, it.price_cny > 0 ? "¥" + it.price_cny : "免费"),
								react.createElement("span", { style: S.muted }, it.backtest && Object.keys(it.backtest).length ? "回测已提供" : "暂无回测"),
								react.createElement("span", { style: S.muted }, it.tn && Object.keys(it.tn).length ? "T+N 已提供" : "暂无 T+N"),
							react.createElement("span", { style: S.muted }, it.status === "installed" ? "已安装" : (it.price_cny > 0 && !it.entitled ? "需授权" : "可安装")),
							it.price_cny > 0 && !it.entitled
								? react.createElement("button", {
									style: S.btnPrimary,
									onClick: () => {
										const subject = encodeURIComponent("A股帮策略购买：" + it.id);
										if (typeof window !== "undefined") window.location.href = "mailto:" + STRATEGY_CONTACT_EMAIL + "?subject=" + subject;
									},
								}, "邮件购买")
								: null,
							it.price_cny > 0 && !it.entitled
								? react.createElement("button", {
									style: S.btn,
									onClick: () => {
										const order = typeof window !== "undefined" ? window.prompt("已邮件确认后，输入订单号/授权单号（本地记录）") : "";
										if (order) act("/api/strategy-registry/purchase", { id: it.id, order_id: order });
									},
								}, "录入授权单号")
								: null,
							it.status !== "installed" && it.can_install
								? react.createElement("button", { style: S.btnPrimary, onClick: () => act("/api/strategy-registry/install", { id: it.id }) }, "安装")
								: null,
						)),
						!(d.market || []).length ? react.createElement("div", { style: S.muted }, "暂无上架策略。") : null,
					),
					(d.pending || []).length
						? react.createElement(
							"div",
							{ style: S.card },
							react.createElement("b", { style: { fontSize: "14px" } }, "待审策略"),
							(d.pending || []).map((it) => react.createElement(
								"div",
								{ key: it.id, style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12px", flexWrap: "wrap", marginTop: "6px" } },
								react.createElement("b", null, it.name),
								react.createElement("span", { style: S.muted }, STRATEGY_SOURCE_LABEL[it.source] || it.source),
								react.createElement("button", { style: S.btnPrimary, onClick: async () => {
									const note = typeof window !== "undefined" ? window.prompt("审核备注（可空）", "") : "";
									const res = await send("POST", "/api/strategy-registry/review", { id: it.id, action: "approve", note: note || "" });
									if (res.data && res.data.ok) reload(); else setMsg((res.data && res.data.reason) || "审核失败");
								} }, "通过"),
								react.createElement("button", { style: S.btn, onClick: async () => {
									const note = typeof window !== "undefined" ? window.prompt("拒绝原因", "") : "";
									const res = await send("POST", "/api/strategy-registry/review", { id: it.id, action: "reject", note: note || "" });
									if (res.data && res.data.ok) reload(); else setMsg((res.data && res.data.reason) || "审核失败");
								} }, "拒绝"),
							)),
						)
						: null,
					(d.orders || []).length
						? react.createElement(
							"div",
							{ style: S.card },
							react.createElement("b", { style: { fontSize: "14px" } }, "订单与授权"),
							(d.orders || []).slice(0, 10).map((o) => react.createElement(
								"div",
								{ key: o.id, style: { display: "flex", alignItems: "center", gap: "8px", fontSize: "12px", flexWrap: "wrap", marginTop: "6px" } },
								react.createElement("span", null, o.order_no),
								react.createElement("span", { style: S.muted }, o.strategy_id),
								react.createElement("span", null, "¥" + o.amount_cny),
								react.createElement("span", { style: S.muted }, o.status),
								o.status === "pending" ? react.createElement("button", { style: S.btn, onClick: async () => {
									const res = await send("POST", "/api/strategy-registry/orders/confirm", { order_id: o.id });
									if (res.data && res.data.ok) reload(); else setMsg((res.data && res.data.reason) || "确认失败");
								} }, "确认支付") : null,
								o.status === "paid" ? react.createElement("button", { style: S.btn, onClick: async () => {
									const res = await send("POST", "/api/strategy-registry/orders/refund", { order_id: o.id });
									if (res.data && res.data.ok) reload(); else setMsg((res.data && res.data.reason) || "退款失败");
								} }, "退款") : null, react.createElement("a", { style: Object.assign({}, S.btn, { textDecoration: "none", display: "inline-block" }), href: "mailto:" + STRATEGY_CONTACT_EMAIL + "?subject=" + encodeURIComponent("A股帮策略退款/咨询：" + o.order_no) }, "邮件退款/咨询"),
							)),
						)
						: null,
				),
			);
		}
		//#endregion


		function BacktestPanel() {
			const today = new Date();
			const iso = (d) => d.toISOString().slice(0, 10);
			const [code, setCode] = react.useState("002242");
			const [start, setStart] = react.useState(iso(new Date(today.getTime() - 730 * 86400000)));
			const [end, setEnd] = react.useState(iso(today));
			const [busy, setBusy] = react.useState(false);
			const [data, setData] = react.useState(null);
			const [err, setErr] = react.useState("");
			const run = async () => {
				setBusy(true); setErr(""); setData(null);
				const res = await send("POST", "/api/backtest", { codes: code.split(",").map((x) => x.trim()).filter(Boolean), start, end, initial_cash: 100000, stop_loss_pct: 7, take_profit_pct: 20, max_hold_days: 10 });
				setBusy(false);
				if (res.data && res.data.ok) setData(res.data);
				else setErr((res.data && res.data.reason) || "回测失败");
			};
			const m = (data && data.metrics) || null;
			const metricCards = m ? [
				["总收益", signed(m.total_return_pct) + "%"],
				["最大回撤", signed(m.max_drawdown_pct) + "%"],
				["胜率", m.win_rate_pct + "%"],
				["交易", m.trades + " 笔"],
			].map((x) => react.createElement("div", { key: x[0], style: { background: "#fafafa", border: BORDER_SOFT, borderRadius: "8px", padding: "8px" } },
				react.createElement("div", { style: S.muted }, x[0]),
				react.createElement("div", { style: { fontSize: "16px", fontWeight: 700, marginTop: "3px" } }, x[1]))) : null;
			const tradeRows = (data && data.trades ? data.trades : []).slice(0, 20).map((t, i) =>
				react.createElement("tr", { key: i },
					react.createElement("td", { style: S.td }, t.code || ""),
					react.createElement("td", { style: S.td }, t.entry_date),
					react.createElement("td", { style: S.td }, t.exit_date),
					react.createElement("td", { style: S.td }, money(t.entry_price)),
					react.createElement("td", { style: S.td }, money(t.exit_price)),
					react.createElement("td", { style: S.td }, t.qty),
					react.createElement("td", { style: Object.assign({}, S.td, { color: tint(t.pnl) }) }, signed(t.pnl)),
					react.createElement("td", { style: S.td }, t.reason)));
			const batchBox = data && data.items && data.items.length > 1 ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "6px", lineHeight: 1.8 }) },
				data.items.map((it) => react.createElement("div", { key: it.code }, it.code + " " + (it.metrics ? signed(it.metrics.total_return_pct) + "% · " + (it.metrics.trades || 0) + " 笔" : "")))) : null;
			const resultBox = m ? react.createElement("div", { style: { marginTop: "10px" } },
				react.createElement("div", { style: { display: "grid", gridTemplateColumns: "repeat(4, minmax(0, 1fr))", gap: "8px" } }, metricCards),
				react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px" }) }, "买入持有 " + (m.buy_and_hold_pct == null ? "—" : signed(m.buy_and_hold_pct) + "%") + " · 手续费 " + money((m.buy_fees || 0) + (m.sell_fees || 0)) + " · " + data.start + " ~ " + data.end),
				batchBox,
				react.createElement("div", { style: { overflowX: "auto", marginTop: "8px" } },
					react.createElement("table", { style: S.table },
						react.createElement("thead", null, react.createElement("tr", null, ["代码", "买入", "卖出", "买入价", "卖出价", "数量", "盈亏", "原因"].map((h) => react.createElement("th", { key: h, style: S.th }, h)))),
						react.createElement("tbody", null, tradeRows)))) : null;
			return react.createElement("div", { style: S.card },
				react.createElement("div", { style: { display: "flex", justifyContent: "space-between", gap: "8px" } },
					react.createElement("b", null, "真实日线回测 · 公开 MA20 演示"),
					react.createElement("span", { style: S.muted }, "T+1 · 费用 · 涨跌停")),
				react.createElement("div", { style: S.formGrid },
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "代码（逗号可批量，最多 5）"), react.createElement("input", { style: S.input, value: code, onChange: (e) => setCode(e.target.value), placeholder: "002242,600519" })),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "开始"), react.createElement("input", { style: S.input, type: "date", value: start, onChange: (e) => setStart(e.target.value) })),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "结束"), react.createElement("input", { style: S.input, type: "date", value: end, onChange: (e) => setEnd(e.target.value) })),
					react.createElement("button", { style: Object.assign({}, S.btnPrimary, { alignSelf: "end" }), onClick: run, disabled: busy }, busy ? "回测中…" : "运行回测")),
				react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px", lineHeight: 1.7 }) }, "公开 MA20：收盘上穿 20 日线，次日开盘买入；止损/止盈/最大持有按通用引擎。不是个人策略，不构成建议。"),
				err ? react.createElement("div", { style: S.errBox }, err) : null,
				resultBox);
		}

		function StrategyTab() {
			const [state, reload] = useApi("/api/strategies");
			const [licText, setLicText] = react.useState("");
			const [licBusy, setLicBusy] = react.useState(false);
			const [licMsg, setLicMsg] = react.useState("");
			const [licErr, setLicErr] = react.useState("");
			const [onlineUrl, setOnlineUrl] = react.useState("");
			const [orderId, setOrderId] = react.useState("");
			const [actKey, setActKey] = react.useState("");
			const [onlineBusy, setOnlineBusy] = react.useState(false);
			const [onlineMsg, setOnlineMsg] = react.useState("");
			const [onlineErr, setOnlineErr] = react.useState("");
			const activateLicense = react.useCallback(async () => {
				setLicBusy(true); setLicMsg(""); setLicErr("");
				const res = await send("POST", "/api/license/activate", { license: licText });
				setLicBusy(false);
				if (res.data && res.data.ok) {
					setLicMsg("已激活，8 公式已解锁");
					reload();
				} else {
					setLicErr((res.data && res.data.reason) || "激活失败");
				}
			}, [licText, reload]);
			const activateOnline = react.useCallback(async () => {
				setOnlineBusy(true); setOnlineMsg(""); setOnlineErr("");
				const res = await send("POST", "/api/license/activate-online", {
					server_url: onlineUrl, order_id: orderId, activation_key: actKey,
				});
				setOnlineBusy(false);
				if (res.data && res.data.ok) {
					setOnlineMsg("在线激活成功，8 公式已解锁");
					reload();
				} else {
					setOnlineErr((res.data && res.data.reason) || "在线激活失败");
				}
			}, [onlineUrl, orderId, actKey, reload]);
			const d = state.data;

			if (state.loading && !d) return react.createElement("div", { style: S.empty }, "读取中…");
			if (state.error) return react.createElement("div", { style: S.empty }, state.error);
			if (!d) return react.createElement("div", { style: S.empty }, "没有数据");
			if (!d.ok) return react.createElement("div", { style: S.empty }, d.reason || "策略模块不可用");

			const lic = d.license || {};
			return react.createElement(
				"div",
				null,
				react.createElement(BacktestPanel),
				react.createElement(
					"div",
					{ style: S.card },
					react.createElement(
						"div",
						{ style: S.healthBar },
						react.createElement(
							"span",
							null,
							react.createElement("span", { style: Object.assign({}, S.dot, { background: lic.activated ? DOWN : WARN }) }),
							"8 公式 ",
							react.createElement("b", null, lic.mode === "owner" ? "全能版" : lic.mode === "paid" ? "已解锁" : lic.mode === "trial" ? "试用中" : "未解锁"),
						),
						lic.mode === "owner"
							? react.createElement("span", { style: S.muted }, "全能个人版 · 全功能已解锁 · 公式明文")
							: lic.activated
								? react.createElement("span", null, "授权给 ", lic.licensee || "—", " · 到期 ", lic.expires || "—")
								: react.createElement("span", { style: S.muted }, lic.reason || ""),
					),
					react.createElement(
						"div",
						{ style: Object.assign({}, S.muted, { marginTop: "8px", lineHeight: 1.8 }) },
						lic.mode === "owner" ? "全能个人版：不试用、不需要 license、8 公式源码明文；发布版仍保留试用/加密。" : "客户自己的 skill.md 免费；付费只针对平台 8 公式（aaagu-core）。试用按交易日计，同一天重跑不重复扣。",
					),
					react.createElement(
						"details",
						{ style: { marginTop: "10px" } },
						react.createElement("summary", { style: { cursor: "pointer", fontSize: "12px", opacity: 0.7 } }, "已购买？粘贴 license 或在线激活"),
						react.createElement("textarea", {
							style: Object.assign({}, S.input, { width: "100%", minHeight: "84px", marginTop: "8px", fontFamily: "ui-monospace, Consolas, monospace", fontSize: "11px", resize: "vertical" }),
							value: licText,
							onChange: (e) => setLicText(e.target.value),
							placeholder: '{"license_id":"...","plan":"paid","strategies":["aaagu-core"],"machine_fp":"...","signature":"..."}',
						}),
						react.createElement(
							"div",
							{ style: { display: "flex", gap: "8px", alignItems: "center", marginTop: "8px" } },
							react.createElement("button", {
								style: S.btnPrimary,
								onClick: activateLicense,
								disabled: licBusy || !licText.trim(),
							}, licBusy ? "激活中…" : "激活"),
							licMsg ? react.createElement("span", { style: Object.assign({}, S.muted, { color: DOWN }) }, licMsg) : null,
						),
						licErr ? react.createElement("div", { style: S.errBox }, licErr) : null,
						react.createElement(
							"div",
							{ style: { borderTop: BORDER_SOFT, marginTop: "10px", paddingTop: "10px" } },
							react.createElement("div", { style: Object.assign({}, S.muted, { marginBottom: "6px" }) }, "或：在线激活（订单号）"),
							react.createElement("input", {
								style: Object.assign({}, S.input, { width: "100%", marginBottom: "6px" }),
								value: onlineUrl, onChange: (e) => setOnlineUrl(e.target.value),
								placeholder: "激活服务地址，例如 http://127.0.0.1:8788",
							}),
							react.createElement("input", {
								style: Object.assign({}, S.input, { width: "100%", marginBottom: "6px" }),
								value: orderId, onChange: (e) => setOrderId(e.target.value),
								placeholder: "订单号，例如 ASB-2026-001",
							}),
							react.createElement("input", {
								style: Object.assign({}, S.input, { width: "100%", marginBottom: "6px" }),
								value: actKey, onChange: (e) => setActKey(e.target.value),
								type: "password",
								placeholder: "激活码（服务端启用时才需要）",
							}),
							react.createElement(
								"div",
								{ style: { display: "flex", gap: "8px", alignItems: "center", marginTop: "8px" } },
								react.createElement("button", {
									style: S.btnPrimary,
									onClick: activateOnline,
									disabled: onlineBusy || !onlineUrl.trim() || !orderId.trim(),
								}, onlineBusy ? "激活中…" : "在线激活"),
								onlineMsg ? react.createElement("span", { style: Object.assign({}, S.muted, { color: DOWN }) }, onlineMsg) : null,
							),
							onlineErr ? react.createElement("div", { style: S.errBox }, onlineErr) : null,
						),
					),
				),
				d.release
					? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "-6px", marginBottom: "10px" }) },
						"版本 " + (d.release.version || "—") + " · 通道 " + (d.release.channel || "stable") +
						" · 灰度 " + (d.release.rollout_percent != null ? d.release.rollout_percent : "—") + "%（bucket " +
						(d.release.bucket != null ? d.release.bucket : "—") + "）")
					: null,
				react.createElement(StrategyRegistryPanel),
				react.createElement(SkillBookCard),
				(d.items || []).map((it) =>
					react.createElement(StrategyCard, { key: it.id, item: it, onSaved: reload }),
				),
				react.createElement(StrategyCompare, { items: d.items }),
				react.createElement(
					"div",
					{ style: S.disclaimer },
					"策略参数改的是「个人覆盖」，写在 persona.yaml 的 params 里，不改策略包本身。所有改动留痕在 param_history。",
				),
			);
		}
		//#endregion

		//#region 告警
		/**
		 * 三条规则、五种通道。**通道可用性如实显示** ——
		 * webhook 没配却显示"已启用"，等于骗用户。
		 *
		 * 调度器接在 `engine/alert_scheduler.py`：60 秒一轮，去重靠数据库唯一索引。
		 * 但"本地优先"决定了它只在应用开着时生效，这句话必须写在页面上，
		 * 否则用户会以为关掉应用也能收到提醒。
		 */
		function AlertCard({ rule, channels, onSaved }) {
			const [enabled, setEnabled] = react.useState(rule.enabled);
			const [chs, setChs] = react.useState(rule.channels || ["system"]);
			const [ma, setMa] = react.useState(String(rule.ma));
			const [tm, setTm] = react.useState(rule.time);
			const [err, setErr] = react.useState("");
			const [msg, setMsg] = react.useState("");
			const [busy, setBusy] = react.useState(false);
			// 后端会告诉前端这类规则有哪些字段；老版本没这个字段就退回两个都显示，
			// 总比把用户的参数藏起来强。用 useMemo 稳住引用，否则每次渲染都新建
			// 一个数组，save 的 useCallback 会一直失效。
			const fields = react.useMemo(() => rule.fields || ["ma", "time"], [rule.kind]);

			const toggleCh = react.useCallback((id) => {
				setChs((prev) => (prev.indexOf(id) >= 0 ? prev.filter((x) => x !== id) : prev.concat([id])));
			}, []);

			const save = react.useCallback(async () => {
				setErr("");
				setMsg("");
				if (!chs.length) {
					setErr("至少要留一个通道，否则规则存下来也没人收得到");
					return;
				}
				setBusy(true);
				// 只提交这类规则用得到的字段。把用不到的也发上去，
				// 会在 persona 里留下「看起来配过、其实不生效」的值。
				const body = { enabled, channels: chs };
				if (fields.indexOf("ma") >= 0) body.ma = Number(ma);
				if (fields.indexOf("time") >= 0) body.time = tm;
				const res = await send("PATCH", "/api/alerts/" + rule.kind, body);
				setBusy(false);
				if (res.data && res.data.ok) {
					setMsg("已保存");
					if (onSaved) onSaved();
				} else {
					setErr((res.data && res.data.reason) || "保存失败");
				}
			}, [rule.kind, enabled, chs, ma, tm, onSaved, fields]);

			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement(
					"div",
					{ style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: "12px" } },
					react.createElement(
						"div",
						null,
						react.createElement("b", { style: { fontSize: "14px" } }, rule.label),
						react.createElement("span", { style: Object.assign({}, S.mono, S.muted, { marginLeft: "8px" }) }, rule.kind),
					),
					react.createElement(
						"button",
						{
							style: enabled ? Object.assign({}, S.btn, S.btnOn) : S.btn,
							onClick: () => setEnabled(!enabled),
						},
						enabled ? "已开启" : "已关闭",
					),
				),
				react.createElement(
					"div",
					{ style: Object.assign({}, S.muted, { marginTop: "10px" }) },
					"推送通道",
				),
				react.createElement(
					"div",
					{ style: { display: "flex", flexWrap: "wrap", gap: "8px", marginTop: "6px" } },
					(channels || []).map((c) =>
						react.createElement(
							"button",
							{
								key: c.id,
								style: chs.indexOf(c.id) >= 0 ? Object.assign({}, S.btn, S.btnOn) : S.btn,
								onClick: () => toggleCh(c.id),
								title: c.hint || "",
							},
							c.id,
							c.configured ? "" : "（未配置）",
						),
					),
				),
				// 只渲染这类规则**真正用得到**的字段。三条规则共用一个表单
				// 会让人以为「跌破止损位」也有均线周期 —— 那只是模板复用，
				// 不是真实参数，改了也不会生效，属于会误导人的界面。
				fields.length
					? react.createElement(
							"div",
							{ style: S.formGrid },
							fields.indexOf("ma") >= 0
								? react.createElement(Field, {
										name: "ma", label: "均线周期", type: "number",
										value: ma, onChange: (k, v) => setMa(v),
								  })
								: null,
							fields.indexOf("time") >= 0
								? react.createElement(Field, {
										name: "time", label: "发送时间（HH:MM）", type: "text",
										value: tm, onChange: (k, v) => setTm(v),
								  })
								: null,
					  )
					: react.createElement(
							"div",
							{ style: Object.assign({}, S.muted, { marginTop: "10px", lineHeight: 1.8 }) },
							"这条规则没有额外参数：止损价来自持仓记录，盘中跌破就提醒。",
					  ),
				err ? react.createElement("div", { style: S.errBox }, err) : null,
				msg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "10px", color: DOWN }) }, msg) : null,
				react.createElement(
					"div",
					{ style: { marginTop: "12px" } },
					react.createElement(
						"button",
						{ style: Object.assign({}, S.btnPrimary, busy ? { opacity: 0.6 } : null), onClick: save, disabled: busy },
						busy ? "保存中…" : "保存",
					),
				),
			);
		}

		/**
		 * 调度状态 + 手动跑一轮。
		 *
		 * 「立即检查一次」不是装饰：定时任务最怕的是"看起来在跑，其实什么都没发"。
		 * 有个能当场跑一遍的按钮，用户才能把「配了」和「会响」区分开。
		 * 预演（dry）走同一套判断逻辑但不落库不发送，用来回答"现在到底会发什么"。
		 */
		function SchedulerCard({ info, onRan }) {
			const [busy, setBusy] = react.useState("");
			const [res, setRes] = react.useState(null);
			const [err, setErr] = react.useState("");
			const st = info || {};
			const cal = st.calendar;

			const run = react.useCallback(
				async (dry) => {
					setBusy(dry ? "dry" : "real");
					setErr("");
					setRes(null);
					const r = await send("POST", "/api/alerts/tick", { dry: !!dry });
					setBusy("");
					if (!r.data || !r.data.ok) {
						setErr((r.data && r.data.reason) || "检查失败（HTTP " + r.status + "）");
						return;
					}
					setRes(r.data);
					if (onRan) onRan();
				},
				[onRan],
			);

			const line = (k, v, color) =>
				react.createElement(
					"span",
					{ key: k },
					react.createElement("span", { style: Object.assign({}, S.muted, { marginRight: "5px" }) }, k),
					react.createElement("b", { style: color ? { color } : null }, v),
				);

			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement(
					"div",
					{ style: { display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "12px", flexWrap: "wrap" } },
					react.createElement(
						"div",
						null,
						react.createElement("b", null, "常驻调度"),
						react.createElement("span", { style: Object.assign({}, S.mono, S.muted, { marginLeft: "8px" }) }, "每 " + (st.tick_sec || 60) + " 秒一轮"),
					),
					react.createElement(
						"span",
						{ style: Object.assign({}, S.badge, st.running ? { color: DOWN, borderColor: "color-mix(in srgb, " + DOWN + " 40%, transparent)" } : { color: WARN, borderColor: "color-mix(in srgb, " + WARN + " 40%, transparent)" }) },
						st.running ? "运行中" : "未运行",
					),
				),
				react.createElement(
					"div",
					{ style: Object.assign({}, S.healthBar, { marginTop: "10px" }) },
					line("上次检查", st.last_tick || "还没跑过"),
					line("已发", (st.sent || 0) + " 条"),
					line("静默", (st.quiet || []).join("、") || "—", st.in_quiet_now ? WARN : null),
					line(
						"日历",
						// 三种状态要分开说。「还没取到」是正常的冷启动，
						// 说成「兜底」会让人以为数据源坏了，去白折腾一圈。
						!cal
							? "—"
							: cal.mode === "real" || cal.warm
							? "真实交易日历（含节假日）"
							: cal.mode === "pending"
							? "还没取到（首轮检查后更新）"
							: "周一到周五兜底",
						cal && (cal.mode === "real" || cal.warm) ? null : cal && cal.mode === "pending" ? null : WARN,
					),
				),
				cal && !cal.warm && cal.fallback_reason
					? react.createElement(
							"div",
							{ style: Object.assign({}, S.muted, { marginTop: "6px", color: cal.mode === "pending" ? null : WARN }) },
							cal.mode === "pending"
								? "真实交易日历还没取（第一轮检查时拉一次，之后缓存）。这期间按周一到周五判断。"
								: "没取到真实交易日历（" + cal.fallback_reason + "），节假日会被当成交易日多查一次。",
					  )
					: null,
				react.createElement(
					"div",
					{ style: Object.assign({}, S.muted, { marginTop: "8px", lineHeight: 1.8 }) },
					"只在应用开着时生效 —— 本地优先意味着没有服务器，也就没有 7×24 的定时器。",
					"静默时段只约束价格类告警；收盘报告按你设的时间发，不会被静默吞掉。",
				),
				err ? react.createElement("div", { style: S.errBox }, err) : null,
				res
					? react.createElement(
							"div",
							{ style: Object.assign({}, S.card, { marginTop: "10px", background: "color-mix(in srgb, currentColor 3%, transparent)" }) },
							react.createElement(
								"div",
								{ style: S.healthBar },
								line("本次触发", (res.fired || []).length + " 条"),
								line("去重跳过", (res.skipped || []).length + " 条"),
								res.dry ? line("模式", "预演（未发送）", WARN) : null,
							),
							(res.fired || []).length === 0
								? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px" }) }, "这一轮没有需要发的告警。")
								: (res.fired || []).map((f, i) =>
										react.createElement(
											"div",
											{ key: "f" + i, style: { marginTop: "8px", lineHeight: 1.8 } },
											react.createElement("b", null, f.title),
											react.createElement("div", { style: S.muted }, (f.channels || []).map((c) => c.channel + (c.ok ? " ✓" : " ✗ " + c.detail)).join(" · ")),
										),
								  ),
							(res.errors || []).length
								? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px", color: UP }) }, res.errors.join("；"))
								: null,
							(res.notes || []).length
								? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px" }) }, res.notes.join("；"))
								: null,
					  )
					: null,
				react.createElement(
					"div",
					{ style: { marginTop: "12px", display: "flex", gap: "8px", flexWrap: "wrap" } },
					react.createElement(
						"button",
						{ style: Object.assign({}, S.btnPrimary, busy ? { opacity: 0.6 } : null), onClick: () => run(false), disabled: !!busy },
						busy === "real" ? "检查中…" : "立即检查一次",
					),
					react.createElement(
						"button",
						{ style: Object.assign({}, S.btn, busy ? { opacity: 0.6 } : null), onClick: () => run(true), disabled: !!busy },
						busy === "dry" ? "预演中…" : "只预演，不发送",
					),
				),
			);
		}

		function FiredList() {
			const [state, reload] = useApi("/api/alerts/fired?limit=20");
			const d = state.data;
			if (!d || !d.ok) return null;
			const items = d.items || [];
			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement(
					"div",
					{ style: { display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "12px" } },
					react.createElement("div", { style: S.label }, "已发记录（最近 20 条）"),
					react.createElement(
						"button",
						{ style: S.btn, onClick: reload },
						"刷新",
					),
				),
				items.length === 0
					? react.createElement(
							"div",
							{ style: Object.assign({}, S.muted, { marginTop: "8px" }) },
							"还没有发过任何告警。配好规则后点上面的「立即检查一次」就能验证一次。",
					  )
					: items.map((it, i) =>
							react.createElement(
								"div",
								{ key: "a" + i, style: { marginTop: "8px", display: "flex", gap: "10px", alignItems: "baseline", flexWrap: "wrap" } },
								react.createElement("span", { style: S.mono, title: it.sent_at }, (it.sent_at || "").slice(5, 16)),
								react.createElement("span", { style: S.badge }, it.kind),
								react.createElement("span", null, it.title || it.code || "—"),
								react.createElement("span", { style: S.muted }, it.channel),
							),
					  ),
			);
		}

		function AlertTab() {
			const [state, reload] = useApi("/api/alerts");
			const d = state.data;

			if (state.loading && !d) return react.createElement("div", { style: S.empty }, "读取中…");
			if (state.error) return react.createElement("div", { style: S.empty }, state.error);
			if (!d) return react.createElement("div", { style: S.empty }, "没有数据");
			if (!d.ok) return react.createElement("div", { style: S.empty }, d.reason || "告警模块不可用");

			return react.createElement(
				"div",
				null,
				react.createElement(WatchTargetsPanel),
				react.createElement(PushChannelsPanel),
				react.createElement(SchedulerCard, { info: d.scheduler, onRan: reload }),
				(d.rules || []).map((r) =>
					react.createElement(AlertCard, { key: r.kind, rule: r, channels: d.channels, onSaved: reload }),
				),
				react.createElement(FiredList, null),
				react.createElement(
					"div",
					{ style: S.card },
					react.createElement("div", { style: S.label }, "通道可用性"),
					react.createElement(
						"div",
						{ style: Object.assign({}, S.healthBar, { marginTop: "8px" }) },
						(d.channels || []).map((c) =>
							react.createElement(
								"span",
								{ key: c.id, title: c.hint || "" },
								react.createElement("span", { style: Object.assign({}, S.dot, { background: c.configured ? DOWN : WARN }) }),
								c.id,
								c.configured ? "" : "（未配置）",
							),
						),
					),
					react.createElement(
						"div",
						{ style: Object.assign({}, S.muted, { marginTop: "8px", lineHeight: 1.8 }) },
						(d.channels || [])
							.filter((c) => !c.configured)
							.map((c) => c.id + "：" + (c.hint || "未配置"))
							.join("；") || "五个通道全部可用。",
					),
					react.createElement(
						"div",
						{ style: Object.assign({}, S.muted, { marginTop: "8px", lineHeight: 1.8 }) },
						"静默时段 ", (d.quiet_hours || []).join("、"), "。静默期内不推送价格类告警，避免盘中反复打扰。",
					),
				),
			);
		}
		//#endregion

		//#region 首次启动引导
		/**
		 * 四步引导。判据全部来自真实数据 —— 跑没跑过复盘看报告文件，
		 * 有没有持仓看账本，"点过就算完成"的自欺欺人在这里没有意义。
		 *
		 * 关掉记在 localStorage；数据都齐了自动不再显示。
		 */
		const ONBOARD_KEY = "ashare.onboard.dismissed";


		//#region 新手导入（全部可跳过）
		const SETUP_KEY = "ashare.setup.dismissed";

		const LLM_PRESETS = {
			zhipu: { label: "智谱 GLM", base_url: "https://open.bigmodel.cn/api/paas/v4", model: "glm-4-flash" },
			qwen: { label: "阿里千问 / 百炼", base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1", model: "qwen-plus" },
			hunyuan: { label: "腾讯混元", base_url: "https://api.hunyuan.cloud.tencent.com/v1", model: "hunyuan-turbos-latest" },
			deepseek: { label: "DeepSeek", base_url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
			"openai-compatible": { label: "自定义 OpenAI-compatible", base_url: "https://api.openai.com/v1", model: "gpt-4o-mini" },
		};

		function OnboardingSetup({ go }) {
			const [llm, reloadLlm] = useApi("/api/llm/status");
			const [ifind] = useApi("/api/ifind/status");
			const [hidden, setHidden] = react.useState(() => {
				try { return typeof localStorage !== "undefined" && localStorage.getItem(SETUP_KEY) === "1"; } catch (e) { return false; }
			});
			const [step, setStep] = react.useState(0);
			const [form, setForm] = react.useState({ provider: "zhipu", name: "智谱 GLM", base_url: "https://open.bigmodel.cn/api/paas/v4", model: "glm-4-flash", api_key: "" });
			const [busy, setBusy] = react.useState(false);
			const [msg, setMsg] = react.useState("");
			const [err, setErr] = react.useState("");
			const set = (k, v) => setForm((prev) => Object.assign({}, prev, { [k]: v }));
			const chooseProvider = (e) => {
				const key = e.target.value;
				const p = LLM_PRESETS[key] || LLM_PRESETS["openai-compatible"];
				setForm((prev) => Object.assign({}, prev, { provider: key, name: p.label, base_url: p.base_url, model: p.model }));
			};
			const dismiss = () => {
				try { if (typeof localStorage !== "undefined") localStorage.setItem(SETUP_KEY, "1"); } catch (e) { /* ignore */ }
				setHidden(true);
			};
			const save = async () => {
				setBusy(true); setMsg(""); setErr("");
				const res = await send("POST", "/api/llm/config", form);
				setBusy(false);
				if (res.data && res.data.ok) { setMsg("已保存到 A股帮内部配置，不会改变 DSH 当前对话模型"); setForm((p) => Object.assign({}, p, { api_key: "" })); reloadLlm(); }
				else setErr((res.data && res.data.reason) || "连接失败");
			};
			const clear = async () => {
				if (!window.confirm("清除全部本机模型配置？")) return;
				const res = await send("POST", "/api/llm/clear", {});
				if (res.data && res.data.ok) { setMsg("已清除"); reloadLlm(); } else setErr("清除失败");
			};
			const switchLlm = async (id) => {
				const res = await send("POST", "/api/llm/active", { id });
				if (res.data && res.data.ok) { setMsg("已切换内部模型配置"); reloadLlm(); } else setErr("切换失败");
			};
			const deleteLlm = async (id) => {
				if (!window.confirm("删除这个模型配置？")) return;
				const res = await send("POST", "/api/llm/delete", { id });
				if (res.data && res.data.ok) { setMsg("已删除"); reloadLlm(); } else setErr("删除失败");
			};
			if (hidden) return null;
			const ld = llm.data || {};
			const id = ifind.data || {};
			const steps = ["大模型", "数据源", "券商"];
			const stepBox = (n, title, body) => step === n ? react.createElement("div", { style: { marginTop: "10px" } },
				react.createElement("b", null, title), body) : null;
			return react.createElement("div", { style: S.card },
				react.createElement("div", { style: { display: "flex", justifyContent: "space-between", gap: "10px", alignItems: "center" } },
					react.createElement("div", null,
						react.createElement("b", { style: { fontSize: "14px" } }, "新手导入"),
						react.createElement("span", { style: Object.assign({}, S.muted, { marginLeft: "8px" }) }, "全部可跳过 · 只保存本机")),
					react.createElement("button", { style: S.btn, onClick: dismiss }, "跳过全部")),
				react.createElement("div", { style: { display: "flex", gap: "6px", marginTop: "10px" } },
					steps.map((name, i) => react.createElement("span", { key: name, style: { fontSize: "12px", padding: "4px 8px", borderRadius: "999px", background: i === step ? "#eef2ff" : "#f5f5f5", color: i === step ? "#3347b8" : "#777" } }, (i + 1) + ". " + name))),
				stepBox(0, "1. 模型接入（可选；已有 DSH 模型可跳过）",
					react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "4px", lineHeight: 1.7 }) }, "支持智谱、千问、腾讯混元、DeepSeek 或任意 OpenAI-compatible。A股帮对话当前由 DSH 模型设置驱动；已有可用模型可跳过，这里只保存内部任务预留配置。"),
					react.createElement("div", { style: S.formGrid },
						react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "Provider"), react.createElement("select", { style: S.input, value: form.provider, onChange: chooseProvider }, Object.keys(LLM_PRESETS).map((k) => react.createElement("option", { key: k, value: k }, LLM_PRESETS[k].label)))),
						react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "Base URL"), react.createElement("input", { style: S.input, value: form.base_url, onChange: (e) => set("base_url", e.target.value), placeholder: "https://api.openai.com/v1" })),
						react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "模型"), react.createElement("input", { style: S.input, value: form.model, onChange: (e) => set("model", e.target.value), placeholder: "gpt-4o-mini / qwen-plus" })),
						react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "API Key"), react.createElement("input", { style: S.input, type: "password", value: form.api_key, onChange: (e) => set("api_key", e.target.value), autoComplete: "off", placeholder: ld.configured ? "已保存；替换时再填" : "sk-..." }))),
					react.createElement("div", { style: { display: "flex", gap: "8px", marginTop: "8px" } },
						react.createElement("button", { style: S.btnPrimary, onClick: save, disabled: busy || !form.base_url || !form.model || !form.api_key }, busy ? "测试中…" : "保存内部配置"),
						ld.configured ? react.createElement("button", { style: S.btn, onClick: clear }, "清除全部密钥") : null))),
				stepBox(1, "2. 自己的数据源（可选）",
					react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "4px", lineHeight: 1.8 }) }, id.configured ? "iFinD 已配置；免费 L1 自动可用。" : "免费 L1 已内置；iFinD 需要自己的 MCP Key。"),
					react.createElement("button", { style: Object.assign({}, S.btn, { marginTop: "8px" }), onClick: () => go && go("source") }, "去数据源配置")),
				stepBox(2, "3. 自己的券商（可选）",
					react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "4px", lineHeight: 1.8 }) }, "QMT/Ptrade/OpenAPI 需要券商权限和本机 Broker Bridge；当前只支持模拟盘和自定义 HTTP 桥，不会假装真实成交。"),
					react.createElement("button", { style: Object.assign({}, S.btn, { marginTop: "8px" }), onClick: () => go && go("portfolio") }, "去交易执行")),
				(ld.providers || []).length ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px", lineHeight: 1.9 }) },
					(ld.providers || []).map((p) => react.createElement("div", { key: p.id, style: { display: "flex", gap: "6px", alignItems: "center", flexWrap: "wrap" } },
						react.createElement("span", null, (p.name || p.provider) + " · " + p.model + (p.id === ld.active_id ? "（当前）" : "")),
						p.id !== ld.active_id ? react.createElement("button", { style: S.btn, onClick: () => switchLlm(p.id) }, "切换") : null,
						react.createElement("button", { style: S.btn, onClick: () => deleteLlm(p.id) }, "删除")))) : null,
				msg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px", color: UP }) }, msg) : null,
				err ? react.createElement("div", { style: S.errBox }, err) : null,
				react.createElement("div", { style: { display: "flex", justifyContent: "space-between", gap: "8px", marginTop: "12px" } },
					react.createElement("button", { style: S.btn, onClick: () => setStep((s) => Math.max(0, s - 1)), disabled: step === 0 }, "上一步"),
					react.createElement("div", { style: { display: "flex", gap: "8px" } },
						step < 2 ? react.createElement("button", { style: S.btnPrimary, onClick: () => setStep((s) => Math.min(2, s + 1)) }, "下一步（可跳过）") : react.createElement("button", { style: S.btnPrimary, onClick: dismiss }, "完成") ,
						react.createElement("button", { style: S.btn, onClick: dismiss }, "跳过")),
			);
		}
		function OnboardCard({ go }) {
			const [state] = useApi("/api/onboard");
			const [hidden, setHidden] = react.useState(() => {
				try {
					return typeof localStorage !== "undefined" && localStorage.getItem(ONBOARD_KEY) === "1";
				} catch (e) {
					return false;
				}
			});
			const d = state.data;
			if (hidden || !d || !d.ok || d.finished) return null;

			const dismiss = () => {
				try {
					if (typeof localStorage !== "undefined") localStorage.setItem(ONBOARD_KEY, "1");
				} catch (e) {
					// 存不了就只在本次会话隐藏
				}
				setHidden(true);
			};

			return react.createElement(
				"div",
				{ style: Object.assign({}, S.card, { borderColor: "color-mix(in srgb, " + UP + " 35%, transparent)" }) },
				react.createElement(
					"div",
					{ style: { display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: "12px" } },
					react.createElement(
						"div",
						null,
						react.createElement("b", { style: { fontSize: "14px" } }, "开始用 A股帮"),
						react.createElement("span", { style: Object.assign({}, S.muted, { marginLeft: "8px" }) }, d.done + " / " + d.total + " 步"),
					),
					react.createElement("button", { style: S.btn, onClick: dismiss }, "不再显示"),
				),
				react.createElement(
					"div",
					{ style: { marginTop: "12px", display: "flex", flexDirection: "column", gap: "10px" } },
					(d.steps || []).map((s, i) =>
						react.createElement(
							"div",
							{ key: s.id, style: { display: "flex", gap: "10px", alignItems: "flex-start" } },
							react.createElement(
								"span",
								{
									style: Object.assign({}, S.badge, {
										minWidth: "20px", textAlign: "center",
										color: s.done ? DOWN : "inherit",
										borderColor: s.done ? "color-mix(in srgb, " + DOWN + " 40%, transparent)" : undefined,
									}),
								},
								s.done ? "✓" : i + 1,
							),
							react.createElement(
								"div",
								{ style: { flex: "1 1 auto" } },
								react.createElement(
									"div",
									{ style: { fontSize: "13px", fontWeight: s.done ? 400 : 600 } },
									s.title,
									react.createElement("span", { style: Object.assign({}, S.muted, { marginLeft: "8px", fontWeight: 400 }) }, s.detail || ""),
								),
								s.done ? null : react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "3px", lineHeight: 1.7 }) }, s.hint),
							),
							s.done
								? null
								: react.createElement(
										"button",
										{ style: S.btn, onClick: () => go && go(s.action) },
										"去处理",
								  ),
						),
					),
				),
			);
		}
		//#endregion

		//#region iFinD 数据源
		/**
		 * 客户自己的 iFinD MCP 密钥配置页。
		 *
		 * 密钥只写本机 DPAPI 密文；此页面永远不回显完整 token。
		 * 保存前先做一次真实 tools/list，避免“存了个坏 key，用户以为配好了”。
		 */

		//#region 金融证据库（FinRAG）
		function FinRAGPanel() {
			const [state, reload] = useApi("/api/finrag");
			const [form, setForm] = react.useState({ title: "", content: "", code: "", source: "", doc_type: "announcement", source_tier: "official" });
			const [q, setQ] = react.useState("");
			const [url, setUrl] = react.useState("");
			const [results, setResults] = react.useState([]);
			const [conflicts, setConflicts] = react.useState([]);
			const [msg, setMsg] = react.useState("");
			const set = (k, v) => setForm((prev) => Object.assign({}, prev, { [k]: v }));
			const d = state.data;

			const ingest = async () => {
				setMsg("");
				const res = await send("POST", "/api/finrag/ingest", Object.assign({}, form));
				if (res.data && res.data.ok) { setMsg("已入库，分块 " + res.data.doc.chunks); setForm((p) => Object.assign({}, p, { title: "", content: "" })); reload(); }
				else setMsg((res.data && res.data.reason) || "入库失败");
			};
			const ingestUrl = async () => {
				setMsg("");
				const res = await send("POST", "/api/finrag/ingest-url", { url, code: form.code, source_tier: form.source_tier, doc_type: form.doc_type });
				if (res.data && res.data.ok) { setMsg("URL 已入库，分块 " + res.data.doc.chunks); setUrl(""); reload(); }
				else setMsg((res.data && res.data.reason) || "抓取失败");
			};
			const checkConflicts = async () => {
				setMsg("");
				const res = await send("GET", "/api/finrag/context?q=" + encodeURIComponent(q));
				if (res.data && res.data.ok) { setConflicts(res.data.conflicts || []); if (!(res.data.conflicts || []).length) setMsg("没有发现 claim 冲突。"); }
				else setMsg((res.data && res.data.reason) || "冲突检查失败");
			};
			const search = async () => {
				setMsg("");
				const res = await send("GET", "/api/finrag/search?q=" + encodeURIComponent(q));
				if (res.data && res.data.ok) { setResults(res.data.results || []); if (!(res.data.results || []).length) setMsg("没有命中证据。"); }
				else setMsg((res.data && res.data.reason) || "检索失败");
			};
			return react.createElement(
				"div",
				{ style: S.card },
				react.createElement("div", { style: { fontSize: "15px", fontWeight: 600 } }, "金融证据库（FinRAG）"),
				react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "6px", lineHeight: 1.8 }) }, "公告/新闻/政策文本本地入库，检索结果带标题、来源等级、时间、URL 和 chunk 引用。不是通用聊天 RAG，不替代实时行情。"),
				react.createElement("div", { style: S.formGrid },
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "标题"), react.createElement("input", { style: S.input, value: form.title, onChange: (e) => set("title", e.target.value) })),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "代码（可空）"), react.createElement("input", { style: S.input, value: form.code, onChange: (e) => set("code", e.target.value), placeholder: "600519" })),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "来源"), react.createElement("input", { style: S.input, value: form.source, onChange: (e) => set("source", e.target.value), placeholder: "上交所/公司公告" })),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "来源等级"), react.createElement("select", { style: S.input, value: form.source_tier, onChange: (e) => set("source_tier", e.target.value) },
						["official", "exchange", "broker", "media", "social", "unknown"].map((x) => react.createElement("option", { key: x, value: x }, x)))),
					react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "类型"), react.createElement("select", { style: S.input, value: form.doc_type, onChange: (e) => set("doc_type", e.target.value) },
						["announcement", "news", "policy", "research", "filing", "other"].map((x) => react.createElement("option", { key: x, value: x }, x)))),
				),
				react.createElement("textarea", { style: Object.assign({}, S.input, { width: "100%", minHeight: "90px", marginTop: "8px", boxSizing: "border-box" }), value: form.content, onChange: (e) => set("content", e.target.value), placeholder: "粘贴公告/新闻/政策正文…" }),
				react.createElement("div", { style: { display: "flex", gap: "8px", marginTop: "8px" } },
					react.createElement("input", { style: Object.assign({}, S.input, { flex: 1 }), value: url, onChange: (e) => setUrl(e.target.value), placeholder: "公告/新闻 URL（http/https，HTML/文本）" }),
					react.createElement("button", { style: S.btn, onClick: ingestUrl, disabled: !url }, "抓取入库"),
				),
				react.createElement("div", { style: { display: "flex", gap: "8px", marginTop: "8px" } },
					react.createElement("button", { style: S.btnPrimary, onClick: ingest, disabled: !form.title || !form.content }, "入库"),
					react.createElement("input", { style: Object.assign({}, S.input, { flex: 1 }), value: q, onChange: (e) => setQ(e.target.value), placeholder: "检索关键词，如：茅台 分红" }),
					react.createElement("button", { style: S.btn, onClick: search, disabled: !q }, "检索"),
					react.createElement("button", { style: S.btn, onClick: checkConflicts, disabled: !q }, "查冲突"),
				),
				msg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "6px" }) }, msg) : null,
				react.createElement("div", { style: { marginTop: "10px", display: "flex", flexDirection: "column", gap: "6px" } },
					results.map((r, i) => react.createElement("div", { key: i, style: Object.assign({}, S.card, { padding: "8px" }) },
						react.createElement("b", null, r.title), react.createElement("span", { style: Object.assign({}, S.muted, { marginLeft: "8px" }) }, r.source_tier + " · " + r.published_at),
						react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "4px", lineHeight: 1.7 }) }, r.snippet),
						react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "4px", fontSize: "11px" }) }, r.citation),
					)),
					conflicts.map((c, i) => react.createElement("div", { key: "c" + i, style: Object.assign({}, S.card, { padding: "8px", borderColor: "color-mix(in srgb, #d97706 45%, transparent)" }) },
						react.createElement("b", null, "证据冲突：" + (c.code || "—") + " · " + c.key + " · " + (c.period || "未注明")),
						react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "4px", lineHeight: 1.7 }) }, (c.values || []).map((v) => (v.value + (v.unit || "") + "（" + (v.source_tier || "") + " " + (v.published_at || "") + "）")).join(" vs ")),
					)),
					!(d && d.docs || []).length ? react.createElement("div", { style: S.muted }, "还没有入库证据。") : null,
				),
			);
		}
		//#endregion


		//#region 智能选股
		function SmartPickTab() {
			const strat = useApi("/api/strategies");
			const auto = useApi("/api/automation");
			const [selected, setSelected] = react.useState("aaagu-core");
			const [query, setQuery] = react.useState("");
			const [cards, setCards] = react.useState([]);
			const [busy, setBusy] = react.useState(false);
			const [msg, setMsg] = react.useState("");
			const [err, setErr] = react.useState("");
			const [source, setSource] = react.useState("");
			const [meta, setMeta] = react.useState(null);
			const strategies = (strat.data && strat.data.items) || [];
			const targets = (auto.data && auto.data.targets) || [];
			const targetByCode = {};
			targets.forEach((x) => { targetByCode[x.code] = x; });
			const targetFor = (code) => targetByCode[code];

			const run = react.useCallback(async () => {
				setBusy(true); setErr(""); setMsg(""); setCards([]); setSource(""); setMeta(null);
				const body = { strategy: selected, top_n: 10 };
				if (query.trim()) body.query = query.trim();
				const res = await send("POST", "/api/pick-today", body);
				if (res.data && res.data.ok) {
					setCards(res.data.picks || []);
					setSource("iFinD 快通道");
					setMeta({ candidates: res.data.candidates, after_persona: null, reason: "" });
					setMsg("策略 " + selected + " · 候选 " + (res.data.candidates || 0) + " · 快筛 " + (res.data.picks || []).length);
					setBusy(false); return;
				}
				// iFinD 限流/不可用时，先用免费 L1 全市场快照按策略降级
				const fb = await send("POST", "/api/smart-fallback", { strategy: selected, top_n: 10 });
				if (fb.data && fb.data.ok && (fb.data.picks || []).length) {
					setCards(fb.data.picks || []);
					setSource("免费L1降级");
					setMeta({ candidates: fb.data.candidates, matched: fb.data.matched, reason: (res.data && res.data.reason) || "" });
					setMsg("iFinD 限流，已降级到免费 L1 快照；" + (fb.data.data_note || ""));
					setBusy(false); return;
				}
				// 免费源也不可用时，回退本地最新复盘报告；只回退同一策略
				try {
					const b = await send("GET", "/api/board");
					const bd = b.data || {};
					const sid = (bd.strategy && bd.strategy.id) || "";
					if (bd.ok && sid === selected && (bd.items || []).length) {
						setCards((bd.items || []).map((x) => Object.assign({}, x, { price: x.entry_high, qty: 100, source: "local_report" })));
						setSource("本地复盘回退");
						setMeta({ candidates: (bd.counts && bd.counts.candidates), after_persona: (bd.counts && bd.counts.after_persona), trade_date: bd.trade_date, report: bd.source, reason: (res.data && res.data.reason) || "" });
						setMsg("iFinD 暂不可用，已展示本地最新复盘结果（" + (bd.trade_date || "") + "）");
						setBusy(false); return;
					}
				} catch (e) { /* fall through */ }
				setErr((res.data && res.data.reason) || "选股失败（HTTP " + res.status + "）");
				setBusy(false);
			}, [selected, query]);

			const addWatch = async (card) => {
				setMsg(""); setErr("");
				let price = Number(card.price || card.entry_high || card.entry_low || 0);
				if (!price) {
					const raw = typeof window !== "undefined" ? window.prompt("输入目标价（自选提醒）", "") : "";
					price = Number(raw || 0);
				}
				if (!price) { setErr("没有可用的目标价"); return; }
				const res = await send("POST", "/api/automation/targets", {
					code: card.code, name: card.name || "", target_price: price,
					direction: "above", note: "智能选股：" + selected,
				});
				if (res.data && res.data.ok) { setMsg("已加入自选：" + card.code); auto.reload(); }
				else setErr((res.data && res.data.reason) || "加入自选失败");
			};
			const delWatch = async (target) => {
				setMsg(""); setErr("");
				if (!window.confirm("从自选删除 " + target.code + "？")) return;
				const res = await send("DELETE", "/api/automation/targets/" + encodeURIComponent(target.id), {});
				if (res.data && res.data.ok) { setMsg("已删除自选：" + target.code); auto.reload(); }
				else setErr((res.data && res.data.reason) || "删除失败");
			};
			const buy = async (card) => {
				setMsg(""); setErr("");
				const qty = Number(card.qty || 100);
				const price = Number(card.price || card.entry_high || card.entry_low || 0);
				if (!price) { setErr("没有可用的买入价"); return; }
				const res = await send("POST", "/api/execution/intents", {
					code: card.code, name: card.name || "", side: "buy", qty, price: price,
					stop_loss: card.stop_loss, target: card.entry_high,
					strategy_id: selected, strategy_level: "A2", order_type: "limit", phase: "continuous",
				});
				if (res.data && res.data.ok) setMsg("模拟买入已创建：" + (res.data.intent.status || ""));
				else setErr((res.data && res.data.reason) || "买入失败（需要 A2 授权）");
			};

			return react.createElement("div", null,
				react.createElement("div", { style: S.card },
					react.createElement("div", { style: { fontSize: "15px", fontWeight: 600 } }, "按策略选股"),
					react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "6px", lineHeight: 1.8 }) }, "先选策略，再用该策略参数跑真实候选；iFinD 不可用时回退本地最新复盘。买入选模拟盘，需 A2。"),
					react.createElement("div", { style: Object.assign({}, S.formGrid, { marginTop: "10px" }) },
						react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "策略"),
							react.createElement("select", { style: S.input, value: selected, onChange: (e) => setSelected(e.target.value) },
								(strategies.length ? strategies : [{ id: "aaagu-core", name: "A股自适应交易系统" }]).map((s) => react.createElement("option", { key: s.id, value: s.id }, s.id + " · " + (s.name || ""))))),
						react.createElement("label", { style: S.field }, react.createElement("span", { style: S.label }, "附加条件（可空）"),
							react.createElement("input", { style: S.input, value: query, onChange: (e) => setQuery(e.target.value), placeholder: "不填则用策略自身参数" })),
						react.createElement("button", { style: Object.assign({}, S.btnPrimary, { alignSelf: "end" }), onClick: run, disabled: busy }, busy ? "选股中…" : "运行策略选股"),
					),
					msg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px" }) }, msg) : null,
					err ? react.createElement("div", { style: S.errBox }, err) : null,
				),
				cards.length ? react.createElement("div", { style: S.card },
					react.createElement("div", { style: { display: "flex", justifyContent: "space-between", gap: "8px" } },
						react.createElement("b", null, "选股结果"),
						react.createElement("span", { style: S.muted }, source + " · " + cards.length + " 只")),
					source === "本地复盘回退" && meta ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "6px", lineHeight: 1.7 }) },
						"本地报告 " + (meta.report || "") + " · 候选 " + (meta.candidates == null ? "—" : meta.candidates) + " → 个人化后 " + (meta.after_persona == null ? "—" : meta.after_persona) + " → 公式命中 " + cards.length + " 只" + (meta.reason ? "；iFinD 原因：" + String(meta.reason).slice(0, 120) : "")) : null,
					react.createElement("div", { style: { overflowX: "auto", marginTop: "8px" } },
						react.createElement("table", { style: S.table },
							react.createElement("thead", null, react.createElement("tr", null,
								["代码 / 名称", "现价", "涨幅", "评分", "买入区间", "止损", "数量", "操作"].map((h) => react.createElement("th", { key: h, style: S.th }, h)))),
							react.createElement("tbody", null, cards.map((c, i) => react.createElement("tr", { key: c.code || i },
								react.createElement("td", { style: S.td }, react.createElement("span", { style: S.mono }, c.code), " ", react.createElement("b", null, c.name || "")),
								react.createElement("td", { style: Object.assign({}, S.td, S.num) }, c.price == null ? "—" : money(c.price)),
								react.createElement("td", { style: Object.assign({}, S.td, S.num, { color: tint(c.pct_chg) }) }, c.pct_chg == null ? "—" : signed(c.pct_chg) + "%"),
								react.createElement("td", { style: Object.assign({}, S.td, S.num) }, c.score == null ? "—" : money(c.score)),
								react.createElement("td", { style: Object.assign({}, S.td, S.num) }, c.entry_low == null ? "—" : money(c.entry_low) + " - " + money(c.entry_high)),
								react.createElement("td", { style: Object.assign({}, S.td, S.num) }, c.stop_loss == null ? "—" : money(c.stop_loss)),
								react.createElement("td", { style: Object.assign({}, S.td, S.num) }, c.qty == null ? "—" : c.qty),
								react.createElement("td", { style: Object.assign({}, S.td, { whiteSpace: "nowrap" }) },
									targetFor(c.code) ? react.createElement("button", { style: S.btn, onClick: () => delWatch(targetFor(c.code)) }, "删除自选") : react.createElement("button", { style: S.btn, onClick: () => addWatch(c) }, "加自选"),
									react.createElement("button", { style: Object.assign({}, S.btn, { marginLeft: "6px" }), onClick: () => buy(c) }, "模拟买入")),
							)))),
					),
				) : null,
			);
		}
		//#endregion

		function IfindTab() {
			const [state, reload] = useApi("/api/ifind/status");
			const [toolsState, reloadTools] = useApi("/api/ifind/tools?server=stock");
			const [token, setToken] = react.useState("");
			const [agent, setAgent] = react.useState("A股帮");
			const [busy, setBusy] = react.useState(false);
			const [msg, setMsg] = react.useState("");
			const [err, setErr] = react.useState("");
			const [query, setQuery] = react.useState("今日涨幅大于5%且市值小于100亿");
			const [result, setResult] = react.useState(null);

			const d = state.data;
			const configured = !!(d && d.configured);
			const tools = (toolsState.data && toolsState.data.tools) || [];

			const save = react.useCallback(async () => {
				setErr(""); setMsg(""); setBusy(true);
				const res = await send("POST", "/api/ifind/config", { token, agent_name: agent });
				setBusy(false);
				if (res.data && res.data.ok) {
					setToken("");
					const n = res.data.test && res.data.test.tool_count;
					setMsg("已保存并测试通过" + (n != null ? "：当前账号有 " + n + " 个 stock 工具" : ""));
					reload(); reloadTools();
				} else {
					setErr((res.data && res.data.reason) || "保存失败（HTTP " + res.status + "）");
				}
			}, [token, agent, reload, reloadTools]);

			const test = react.useCallback(async () => {
				setErr(""); setMsg(""); setBusy(true);
				const res = await send("POST", "/api/ifind/test", {});
				setBusy(false);
				if (res.data && res.data.ok) {
					const n = res.data.test && res.data.test.tool_count;
					setMsg("连接正常" + (n != null ? "：当前账号有 " + n + " 个 stock 工具" : ""));
					reload(); reloadTools();
				} else {
					setErr((res.data && res.data.reason) || "测试失败（HTTP " + res.status + "）");
				}
			}, [reload, reloadTools]);

			const clear = react.useCallback(async () => {
				if (!window.confirm("确定清除本机保存的 iFinD 密钥？清除后需要重新配置。")) return;
				setErr(""); setMsg(""); setBusy(true);
				const res = await send("POST", "/api/ifind/clear", {});
				setBusy(false);
				if (res.data && res.data.ok) {
					setMsg("已清除本机密钥");
					setResult(null);
					reload(); reloadTools();
				} else {
					setErr((res.data && res.data.reason) || "清除失败");
				}
			}, [reload, reloadTools]);

			const run = react.useCallback(async () => {
				setErr(""); setMsg(""); setResult(null); setBusy(true);
				const res = await send("POST", "/api/ifind/smart-select", { query, searchtype: "stock" });
				setBusy(false);
				if (res.data && res.data.ok) {
					setResult(res.data.result);
				} else {
					setErr((res.data && res.data.reason) || "选股失败（HTTP " + res.status + "）");
				}
			}, [query]);

			if (state.error) return react.createElement("div", { style: S.empty }, state.error);
			if (!d) return react.createElement("div", { style: S.empty }, "读取配置状态中…");

			return react.createElement(
				"div",
				null,
				react.createElement(
					"div",
					{ style: S.card },
					react.createElement("div", { style: { fontSize: "15px", fontWeight: 600 } }, "内置免费数据源（L1）"),
					react.createElement(
						"div",
						{ style: Object.assign({}, S.muted, { marginTop: "6px", lineHeight: 1.8 }) },
						"已内置在引擎里，不需要 API Key。今日榜单、复盘、选股默认优先走免费源；iFinD 只是 L3 增强，不配置也能跑。",
					),
					react.createElement(
						"div",
						{ style: Object.assign({}, S.healthBar, { marginTop: "10px" }) },
						react.createElement("span", null, react.createElement("span", { style: Object.assign({}, S.dot, { background: DOWN }) }), "已启用"),
						react.createElement("span", null, "能力等级 L1 · 无需密钥"),
					),
				),
				react.createElement(HealthBar),
				react.createElement(FinRAGPanel),
				react.createElement(
					"div",
					{ style: S.card },
					react.createElement("div", { style: { fontSize: "15px", fontWeight: 600 } }, "iFinD 数据源（客户自己的密钥）"),
					react.createElement(
						"div",
						{ style: Object.assign({}, S.muted, { marginTop: "6px", lineHeight: 1.8 }) },
						"在 iFinD MCP 官网「个人中心 → 密钥」获取 MCP Key，填到这里。密钥只保存在本机（Windows DPAPI 加密），不会上传到 A股帮 服务器。",
					),
					react.createElement(
						"div",
						{ style: Object.assign({}, S.healthBar, { marginTop: "14px" }) },
						react.createElement("span", null, react.createElement("span", {
							style: Object.assign({}, S.dot, { background: configured ? DOWN : WARN }),
						}), configured ? "已配置 " + (d.masked_token || "") : "未配置"),
						react.createElement("span", null, "Agent 名称 ", react.createElement("b", null, d.agent_name || "—")),
						d.updated_at ? react.createElement("span", null, "更新于 ", d.updated_at) : null,
					),
					react.createElement(
						"div",
						{ style: S.formGrid },
						react.createElement(
							"label",
							{ style: S.field },
							react.createElement("span", { style: S.label }, configured ? "替换密钥（留空则不改）" : "MCP Key"),
							react.createElement("input", {
								style: S.input,
								type: "password",
								value: token,
								placeholder: configured ? "已保存；需要替换时再填" : "粘贴 iFinD MCP Key",
								onChange: (e) => setToken(e.target.value),
								autoComplete: "off",
							}),
						),
						react.createElement(
							"label",
							{ style: S.field },
							react.createElement("span", { style: S.label }, "Agent 名称（用于服务端识别，建议英文）"),
							react.createElement("input", {
								style: S.input,
								type: "text",
								value: agent,
								onChange: (e) => setAgent(e.target.value),
							}),
						),
					),
					react.createElement(
						"div",
						{ style: { marginTop: "14px", display: "flex", gap: "10px", flexWrap: "wrap" } },
						react.createElement("button", {
							style: Object.assign({}, S.btnPrimary, busy ? { opacity: 0.6 } : null),
							onClick: save, disabled: busy || !token.trim(),
						}, busy ? "处理中…" : "保存并测试"),
						react.createElement("button", { style: S.btn, onClick: test, disabled: busy || !configured }, "测试连接"),
						react.createElement("button", { style: Object.assign({}, S.btn, S.btnDanger), onClick: clear, disabled: busy || !configured }, "清除密钥"),
					),
					msg ? react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "10px", color: DOWN }) }, msg) : null,
					err ? react.createElement("div", { style: S.errBox }, err) : null,
				),
				react.createElement(
					"div",
					{ style: S.card },
					react.createElement("div", { style: S.label }, "当前账号可用的 stock 工具"),
					configured
						? (tools.length
							? react.createElement("div", { style: { display: "flex", flexWrap: "wrap", gap: "8px", marginTop: "10px" } },
								tools.map((t) => react.createElement("span", { key: t.name, style: S.badge, title: t.description || "" }, t.name)))
							: react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px" }) }, toolsState.loading ? "读取中…" : "没有拿到工具列表；可点「测试连接」重试"))
						: react.createElement("div", { style: Object.assign({}, S.muted, { marginTop: "8px" }) }, "配置密钥后显示"),
				),
				react.createElement(
					"div",
					{ style: S.disclaimer },
					"iFinD MCP 由同花顺提供；本产品只做本地密钥保存、请求转发与结果整理。密钥丢失/泄露请到 iFinD 官网重置。",
				),
			);
		}
		//#endregion

		//#region 面板
		const TABS = [
			["board", "今日榜单"],
			["smart", "智能选股"],
			["portfolio", "持仓"],
			["diagnose", "个股诊断"],
			["strategy", "策略"],
			["alert", "告警"],
			["source", "数据源"],
		];

		const SECTIONS = [
			{ id: "ashare-board", label: "今日榜单", tab: "board", order: 100, glyph: "board" },
			{ id: "ashare-smart", label: "智能选股", tab: "smart", order: 101, glyph: "smart" },
			{ id: "ashare-portfolio", label: "持仓", tab: "portfolio", order: 102, glyph: "portfolio" },
			{ id: "ashare-diagnose", label: "个股诊断", tab: "diagnose", order: 103, glyph: "diagnose" },
			{ id: "ashare-strategy", label: "策略", tab: "strategy", order: 104, glyph: "strategy" },
			{ id: "ashare-alert", label: "告警", tab: "alert", order: 105, glyph: "alert" },
			{ id: "ashare-source", label: "数据源", tab: "source", order: 106, glyph: "source" },
		];

		function sectionPage(tab, label) {
			return function SectionPage(props) {
				return react.createElement(PanelPage, Object.assign({}, props, {
					initialTab: tab, single: true, sectionTitle: label,
				}));
			};
		}

		function SectionGlyph(kind) {
			return function Glyph({ size }) {
				const s = size ?? 16;
				const common = { width: s, height: s, viewBox: "0 0 32 32", fill: "none", "aria-hidden": "true" };
				if (kind === "smart") {
				return react.createElement("svg", common,
					react.createElement("path", { d: "M5 8h22M5 16h14M5 24h18", stroke: "currentColor", strokeWidth: 2, strokeLinecap: "round" }),
					react.createElement("circle", { cx: 23, cy: 22, r: 4, stroke: "currentColor", strokeWidth: 2 }),
					react.createElement("path", { d: "M26 25l4 4", stroke: "currentColor", strokeWidth: 2, strokeLinecap: "round" }));
			}
			if (kind === "portfolio") {
					return react.createElement("svg", common,
						react.createElement("rect", { x: 5, y: 9, width: 22, height: 15, rx: 3, stroke: "currentColor", strokeWidth: 2 }),
						react.createElement("path", { d: "M10 9V7a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v2", stroke: "currentColor", strokeWidth: 2 }),
						react.createElement("circle", { cx: 16, cy: 17, r: 2, fill: "currentColor" }));
				}
				if (kind === "diagnose") {
					return react.createElement("svg", common,
						react.createElement("circle", { cx: 14, cy: 14, r: 8, stroke: "currentColor", strokeWidth: 2 }),
						react.createElement("path", { d: "M20 20l6 6", stroke: "currentColor", strokeWidth: 2, strokeLinecap: "round" }),
						react.createElement("path", { d: "M10 14h8M14 10v8", stroke: "currentColor", strokeWidth: 1.5, strokeLinecap: "round" }));
				}
				if (kind === "strategy") {
					return react.createElement("svg", common,
						react.createElement("circle", { cx: 8, cy: 8, r: 3, stroke: "currentColor", strokeWidth: 2 }),
						react.createElement("circle", { cx: 24, cy: 8, r: 3, stroke: "currentColor", strokeWidth: 2 }),
						react.createElement("circle", { cx: 16, cy: 24, r: 3, stroke: "currentColor", strokeWidth: 2 }),
						react.createElement("path", { d: "M10 10l4 11M22 10l-4 11M11 8h10", stroke: "currentColor", strokeWidth: 1.5 }));
				}
				if (kind === "alert") {
					return react.createElement("svg", common,
						react.createElement("path", { d: "M8 23h16l-2-3v-6a6 6 0 0 0-12 0v6l-2 3z", stroke: "currentColor", strokeWidth: 2, strokeLinejoin: "round" }),
						react.createElement("path", { d: "M14 26h4", stroke: "currentColor", strokeWidth: 2, strokeLinecap: "round" }));
				}
				if (kind === "source") {
					return react.createElement("svg", common,
						react.createElement("ellipse", { cx: 16, cy: 8, rx: 9, ry: 4, stroke: "currentColor", strokeWidth: 2 }),
						react.createElement("path", { d: "M7 8v8c0 2.2 4 4 9 4s9-1.8 9-4V8M7 16v8c0 2.2 4 4 9 4s9-1.8 9-4v-8", stroke: "currentColor", strokeWidth: 2 }));
				}
				return react.createElement("svg", common,
					[4, 12.5, 21].map((x, i) => react.createElement("rect", {
						key: i, x, y: [18, 13, 7.5][i], width: 5, height: [8, 13, 18.5][i], rx: 1, fill: "currentColor",
					})));
			};
		}

		function AShareMark({ size }) {
			const s = size ?? 24;
			return react.createElement(
				"svg",
				{ width: s, height: s, viewBox: "0 0 32 32", fill: "none", "aria-hidden": "true" },
				[4, 12.5, 21].map((x, i) => react.createElement("rect", {
					key: i, x, y: [18, 13, 7.5][i], width: 5, height: [8, 13, 18.5][i], rx: 1, fill: UP,
				})),
			);
		}

		function AShareName() {
			return react.createElement("span", { style: { fontWeight: 700, letterSpacing: "0.5px" } }, "A股帮");
		}

		/**
		 * `initialTab` 是给测试和以后的深链跳转留的口子：
		 * 从告警通知点进来时应该直接落在持仓页，而不是又回到榜单。
		 */
		function PanelPage({ initialTab, single, sectionTitle }) {
			const [tab, setTab] = react.useState(initialTab || "board");
			let body;
			if (tab === "board") {
				body = react.createElement(
					"div",
					null,
					react.createElement(OnboardingSetup, { go: setTab }),
					react.createElement(OnboardCard, { go: setTab }),
					react.createElement(BoardTab),
				);
			} else if (tab === "smart") body = react.createElement(SmartPickTab);
			else if (tab === "portfolio") body = react.createElement(PortfolioTab);
			else if (tab === "diagnose") body = react.createElement(DiagnoseTab);
			else if (tab === "strategy") body = react.createElement(StrategyTab);
			else if (tab === "source") body = react.createElement(IfindTab);
			else body = react.createElement(AlertTab);

			return react.createElement(
				"div",
				{ style: S.page },
				react.createElement(
					"div",
					{ style: S.header },
					react.createElement(
						"div",
						{ style: S.titleRow },
						react.createElement("div", { style: S.title }, single ? sectionTitle || "A股帮" : "A股帮"),
						react.createElement("div", { style: S.subtitle }, single ? "A股帮 · 本地计算 · 数据不出本机" : "本地计算 · 数据不出本机"),
					),
					single
						? null
						: react.createElement(
							"div",
							{ style: S.tabs },
							TABS.map(([id, label]) =>
								react.createElement(
									"button",
									{
										key: id,
										type: "button",
										style: id === tab ? Object.assign({}, S.tab, S.tabActive) : S.tab,
										onClick: () => setTab(id),
									},
									label,
								),
							),
						),
				),
				react.createElement("div", { style: S.body }, body),
			);
		}
		//#endregion

		//#region 注册
		/** 需要的服务：UI 插槽注册表 + 布局（用于默认落在今日榜单）。 */
		const inject = ["slots", "layout"];

		/**
		 * 上报"面板代码真的在浏览器里执行了"。
		 *
		 * 为什么需要这个：Electron 的界面是 JS 渲染的，看 HTML 源码、截图都
		 * 证明不了面板有没有被加载（截图还会受 GPU/远程桌面影响）。让这里发一次
		 * 请求，服务端写一行日志，就有了可验证的证据链。
		 *
		 * 用 GET + `mode: "no-cors"`，**不用**带自定义头的 POST：
		 *  - 带自定义头会先发 OPTIONS 预检，预检一旦被跨源策略挡掉，
		 *    请求根本不会到服务端，日志里一个字都没有 —— 看起来就像"没加载"，
		 *    而这个结论是错的（踩过）。
		 *  - GET 是简单请求，`no-cors` 下一定发得出去，服务端一定收得到。
		 *  - 响应读不到无所谓，我们只要"它到达了"这个事实。
		 *
		 * 失败**必须静默** —— 上报是诊断手段，不能因为它让面板打不开。
		 */
		function reportBoot() {
			try {
				if (typeof fetch !== "function") return;
				resolveApi().then((base) => {
					// 顺手确认数据通道通不通：能读到 /api/health 的 JSON，
					// 说明跨源放行、服务在跑、面板能拿到数据。
					// 读不到就记 blocked —— 这比"面板空白"这种症状有用得多。
					fetch(base + "/api/health", { cache: "no-store" })
						.then((r) => r.json())
						.then((d) => ping(base, d && d.service === "ashare-panel" ? "ok" : "bad-payload"))
						.catch(() => ping(base, "blocked"));
				}).catch(() => {});
			} catch (e) {
				// 诊断手段，永不影响主流程
			}
		}

		function ping(base, health) {
			const q = [
				"panel_id=" + encodeURIComponent(PANEL_ID),
				"slots=2",
				"health=" + encodeURIComponent(health),
				"href=" + encodeURIComponent(typeof location !== "undefined" ? location.href : ""),
				"ua=" + encodeURIComponent(typeof navigator !== "undefined" ? navigator.userAgent : ""),
			].join("&");
			fetch(base + "/api/booted/ping?" + q, { mode: "no-cors", cache: "no-store" }).catch(() => {});
		}

		/**
		 * 把面板挂进界面。
		 *
		 * 两个插槽是**同一次注册的两个面**：
		 *   * `sidebar.panellist` 提供导航行的 id / 排序 / 文案，并在 `only: id`
		 *     调用时渲染图标 —— 所以同一个组件既是图标也是入口声明。
		 *   * `main` 是 keyed 插槽，`key` 与上面的 `id` 必须相同，
		 *     否则点击导航会抛 `main panel "ashare" is not registered`。
		 *
		 * 用 `inject` 套 `inject` 的写法，与上游 brand-official 一致：
		 * 直接 register 会因为父插槽还没声明而失败。
		 */
		function apply(ctx) {
			reportBoot();
			try {
				document.title = "A股帮";
				const hideGeneric = () => {
					const labels = new Set(["插件", "自动化任务"]);
					for (const el of document.querySelectorAll("button")) {
						if (labels.has((el.textContent || "").trim())) el.style.display = "none";
					}
				};
				hideGeneric();
				const obs = new MutationObserver(hideGeneric);
				obs.observe(document.documentElement, { childList: true, subtree: true });
				setInterval(() => {
					if (document.title !== "A股帮") document.title = "A股帮";
				}, 1000);
			} catch (e) {
				/* 浏览器环境才有的副作用，Electron 里同样适用 */
			}

			// 侧边栏品牌位：直接注册 A股帮 的 mark/name，不再依赖 asar 品牌补丁。
			ctx.slots.inject("sidebar.brand.mark", () =>
				ctx.slots.inject("sidebar.brand.name", function* () {
					yield ctx.slots.register({ name: "sidebar.brand.mark" }, AShareMark);
					yield ctx.slots.register({ name: "sidebar.brand.name" }, AShareName);
				}),
			);

			// 六个一级入口：直接是并列的侧边栏项，不再套一层「A股帮」再点页签。
			ctx.slots.inject("main", () =>
				ctx.slots.inject("sidebar.panellist", function* () {
					for (const s of SECTIONS) {
						yield ctx.slots.register(
							{ name: "sidebar.panellist", id: s.id, order: s.order, label: s.label },
							SectionGlyph(s.glyph),
						);
						yield ctx.slots.register({ name: "main", key: s.id }, sectionPage(s.tab, s.label));
					}
				}),
			);

			// 打开就是「今日榜单」，不是通用聊天页。失败不影响面板可用。
			try {
				ctx.effect(() => {
					const t = setTimeout(() => {
						try {
							ctx.layout?.selectPanel?.("ashare-board");
						} catch (e) {
							/* 布局服务还没准备好就算了 */
						}
					}, 0);
					return () => clearTimeout(t);
				}, "ashare: default panel");
			} catch (e) {
				/* 诊断性默认值，不影响主流程 */
			}
		}
		//#endregion

		exports.apply = apply;
		exports.inject = inject;
		return module.exports;
	},
});
