/* 双人舞对拍排练台前端：无构建、无外部依赖。 */
(function () {
  "use strict";

  // ------------------------------------------------------------- utilities
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));

  function esc(v) {
    return String(v == null ? "" : v)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  function coordStr(c) { return "(" + c[0] + "," + c[1] + ")"; }

  let toastTimer = null;
  function toast(msg) {
    let el = $("#toast");
    if (!el) {
      el = document.createElement("div");
      el.id = "toast";
      el.className = "toast";
      document.body.appendChild(el);
    }
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2600);
  }

  async function api(url, options) {
    const opts = Object.assign({ headers: {} }, options);
    if (opts.body && typeof opts.body !== "string") {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const resp = await fetch(url, opts);
    let data = null;
    try { data = await resp.json(); } catch (e) { /* non-json */ }
    if (!resp.ok) {
      const err = new Error((data && data.error) || ("HTTP " + resp.status));
      err.details = data && data.details;
      err.payload = data;
      throw err;
    }
    return data;
  }

  // 注意：不能用 form.name 取名为 name 的控件——HTMLFormElement 自带
  // 反映 name 属性的字符串 IDL 属性，会遮蔽命名字段访问。
  function field(form, name) {
    return form.querySelector('[name="' + name + '"]');
  }

  function scrollToCard(el) {
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }

  function showError(container, err) {
    if (!container) return;
    let html = "<strong>" + esc(err.message || "操作失败") + "</strong>";
    if (err.details && err.details.length) {
      html += "<ul>" + err.details.map((d) => "<li>" + esc(d) + "</li>").join("") + "</ul>";
    }
    container.innerHTML = html;
    container.hidden = false;
  }

  const STATUS_META = {
    active: { text: "进行中", cls: "badge-active", banner: "ok" },
    withdrawn: { text: "原排法已撤下", cls: "badge-withdrawn", banner: "warn" },
    infeasible: { text: "原排法无解", cls: "badge-failed", banner: "error" },
  };
  const PLAN_STATUS_META = {
    active: { text: "当前生效", cls: "badge-active" },
    superseded: { text: "已被续排取代", cls: "badge-superseded" },
    withdrawn: { text: "已撤下", cls: "badge-withdrawn" },
    failed: { text: "无解记录", cls: "badge-failed" },
  };
  const KIND_LABEL = { original: "原始排法", continuation: "续排" };

  // ------------------------------------------------------------- index page
  const EXAMPLES = {
    junction: {
      name: "示例·交汇让行",
      route_a: "(0,1),(1,1),(2,1)",
      route_b: "(1,2),(1,1),(1,0)",
      stays_a: "",
      stays_b: "1",
    },
    trap: {
      name: "示例·对穿死锁（登记第2/2步触发续排无解）",
      route_a: "(0,2),(1,2),(2,2),(2,3),(2,4)",
      route_b: "(3,2),(2,2),(1,2),(1,1),(1,0)",
      stays_a: "1",
      stays_b: "",
    },
  };

  function initIndexPage() {
    const form = $("#create-form");
    if (!form) return;

    $$("[data-example]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const ex = EXAMPLES[btn.dataset.example];
        if (!ex) return;
        field(form, "name").value = ex.name;
        field(form, "route_a").value = ex.route_a;
        field(form, "route_b").value = ex.route_b;
        field(form, "stays_a").value = ex.stays_a;
        field(form, "stays_b").value = ex.stays_b;
        $("#create-error").hidden = true;
        toast("已填入示例，点击“求解最少拍走法”");
      });
    });

    form.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const errBox = $("#create-error");
      errBox.hidden = true;
      const btn = $("#create-submit");
      btn.disabled = true;
      btn.textContent = "求解中…";
      try {
        const payload = {
          name: field(form, "name").value,
          route_a: field(form, "route_a").value,
          route_b: field(form, "route_b").value,
          stays_a: field(form, "stays_a").value,
          stays_b: field(form, "stays_b").value,
        };
        const detail = await api("/api/sessions", { method: "POST", body: payload });
        window.location.href = "/sessions/" + detail.session.id;
      } catch (err) {
        showError(errBox, err);
        btn.disabled = false;
        btn.textContent = "求解最少拍走法";
      }
    });
  }

  // ------------------------------------------------------------- session page
  function initSessionPage() {
    const dataEl = $("#session-data");
    if (!dataEl) return;
    const state = {
      data: JSON.parse(dataEl.textContent),
      planId: null,
      beat: 0,
      playing: false,
      timer: null,
      audioCtx: null,
    };

    let session = state.data.session;
    state.planId = state.data.active_plan_id ||
      (state.data.plans.length ? state.data.plans[state.data.plans.length - 1].id : null);

    const currentPlan = () => state.data.plans.find((p) => p.id === state.planId) || null;

    // ---- banner + header badge
    function renderHeader() {
      $("#session-title").textContent = session.name;
      $("#session-meta").textContent =
        "排练 #" + session.id + " · 创建于 " + session.created_at +
        (session.updated_at && session.updated_at !== session.created_at ? " · 更新于 " + session.updated_at : "");
      const meta = STATUS_META[session.status] || STATUS_META.active;
      const badge = $("#status-badge");
      badge.textContent = meta.text;
      badge.className = "badge " + meta.cls;

      const slot = $("#banner-slot");
      if (session.status === "withdrawn") {
        slot.innerHTML =
          '<div class="banner banner-warn"><strong>续排接不下去：原排法已撤下</strong>' +
          "系统按最近一次登记的实际步号重排时，在“同拍不重位、禁止对穿”约束下找不到可行走法，" +
          "因此已撤下当前排法；<strong>所有实走登记仍保留</strong>在下方记录中。可核对后重新登记正确步号再次续排。</div>";
      } else if (session.status === "infeasible") {
        const orig = state.data.plans.find((p) => p.kind === "original");
        slot.innerHTML =
          '<div class="banner banner-error"><strong>录入的路线在当前规则下无可行走法</strong>' +
          esc(orig && orig.reason ? orig.reason : "请检查路线相邻性、停留步与交汇方式。") +
          "</div>";
      } else {
        slot.innerHTML =
          '<div class="banner banner-ok"><strong>当前排法可用</strong>' +
          "逐拍表与示意图默认展示当前生效排法；排练中可用下方登记栏记录实际进度并续排。</div>";
      }
    }

    // ---- config chips
    function renderConfig() {
      const s = session;
      const shared = new Set();
      s.coords_a.forEach((c) => {
        if (s.coords_b.some((d) => d[0] === c[0] && d[1] === c[1])) shared.add(c.join(","));
      });
      const chips = (coords, stays1, cls) =>
        '<div class="chip-row">' + coords.map((c, i) => {
          const stay = stays1.indexOf(i + 1) >= 0;
          const isShared = shared.has(c.join(","));
          const classes = ["chip"];
          if (stay) classes.push(cls === "a" ? "stay-a" : "stay-b");
          if (isShared) classes.push("shared");
          return '<span class="' + classes.join(" ") + '" title="第' + (i + 1) + '步">' +
            '<span class="step-no">' + (i + 1) + "</span>" + esc(coordStr(c)) +
            (stay ? "·停" : "") + (isShared ? "·共线" : "") + "</span>";
        }).join("") + "</div>";

      $("#config-view").innerHTML =
        '<div class="config-block"><div class="config-line"><span class="config-tag a">A 路线</span>' +
        chips(s.coords_a, s.stays_a, "a") + "</div></div>" +
        '<div class="config-block"><div class="config-line"><span class="config-tag b">B 路线</span>' +
        chips(s.coords_b, s.stays_b, "b") + "</div></div>" +
        '<p class="muted small" style="margin:6px 0 0">橙色描边=两条路线共用的地贴；“·停”=该步允许等拍。' +
        "停留设置 A：" + esc(s.stays_a.length ? s.stays_a.join("、") : "无（末位自动留驻）") +
        "；B：" + esc(s.stays_b.length ? s.stays_b.join("、") : "无（末位自动留驻）") + "。</p>";

      // registration step hints + inputs max
      $("#reg-a").max = s.coords_a.length;
      $("#reg-b").max = s.coords_b.length;
      $("#step-hints").innerHTML =
        '<span class="chip" style="border-color:#93c5fd;background:var(--a-soft);color:#1e40af">A：' +
        s.coords_a.map((c, i) => (i + 1) + "=" + coordStr(c)).join("  ") + "</span>" +
        '<span class="chip" style="border-color:#fca5a5;background:var(--b-soft);color:#991b1b">B：' +
        s.coords_b.map((c, i) => (i + 1) + "=" + coordStr(c)).join("  ") + "</span>";
    }

    // ---- geometry / SVG
    function geometry(plan) {
      const all = session.coords_a.concat(session.coords_b);
      let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
      all.forEach((c) => {
        minX = Math.min(minX, c[0]); maxX = Math.max(maxX, c[0]);
        minY = Math.min(minY, c[1]); maxY = Math.max(maxY, c[1]);
      });
      const cell = 62, margin = 52;
      const W = (maxX - minX + 1) * cell + margin * 2;
      const H = (maxY - minY + 1) * cell + margin * 2;
      const sx = (x) => margin + (x - minX) * cell + cell / 2;
      const sy = (y) => margin + (y - minY) * cell + cell / 2;
      return { minX, maxX, minY, maxY, cell, W, H, sx, sy };
    }

    function positionsAt(plan, beat) {
      // returns {a:[x,y], b:[x,y], aStep, bStep} at beat boundary (beat 0 = 开场)
      const beats = plan.beats || [];
      if (beat === 0) {
        const first = beats[0];
        if (first) {
          return { a: first.a.from_coord, b: first.b.from_coord,
                   aStep: first.a.from_step, bStep: first.b.from_step };
        }
        const ai = (plan.base_a_step ? plan.base_a_step - 1 : 0);
        const bi = (plan.base_b_step ? plan.base_b_step - 1 : 0);
        return { a: session.coords_a[ai], b: session.coords_b[bi], aStep: ai + 1, bStep: bi + 1 };
      }
      const b = beats[beat - 1];
      return { a: b.a.coord, b: b.b.coord, aStep: b.a.step, bStep: b.b.step };
    }

    function renderSvg(plan) {
      const g = geometry(plan);
      const svg = $("#svg-view");
      const pathOf = (coords) => coords.map((c, i) =>
        (i === 0 ? "M" : "L") + g.sx(c[0]).toFixed(1) + " " + g.sy(c[1]).toFixed(1)).join(" ");

      const shared = new Set();
      session.coords_a.forEach((c) => {
        if (session.coords_b.some((d) => d[0] === c[0] && d[1] === c[1])) shared.add(c.join(","));
      });

      let html = '<svg viewBox="0 0 ' + g.W + " " + g.H + '" role="img" aria-label="路线与逐拍位置">';
      // faint lattice dots
      for (let x = g.minX; x <= g.maxX; x++) {
        for (let y = g.minY; y <= g.maxY; y++) {
          html += '<circle cx="' + g.sx(x) + '" cy="' + g.sy(y) + '" r="2" fill="#dbe3f0"/>';
        }
      }
      // shared-cell amber rings
      shared.forEach((key) => {
        const [x, y] = key.split(",").map(Number);
        html += '<circle cx="' + g.sx(x) + '" cy="' + g.sy(y) + '" r="16" fill="none" stroke="#f59e0b" stroke-width="2" stroke-dasharray="4 3" opacity="0.9"/>';
      });
      // routes
      html += '<path class="route-line a" d="' + pathOf(session.coords_a) + '"/>';
      html += '<path class="route-line b" d="' + pathOf(session.coords_b) + '"/>';
      // stickers + step labels
      session.coords_a.forEach((c, i) => {
        const isShared = shared.has(c.join(","));
        html += '<circle class="sticker a' + (isShared ? " shared" : "") + '" cx="' + g.sx(c[0]) + '" cy="' + g.sy(c[1]) + '" r="10"><title>A 第' + (i + 1) + "步 " + coordStr(c) + "</title></circle>";
        html += '<text class="sticker-label" x="' + g.sx(c[0]) + '" y="' + (g.sy(c[1]) + 24) + '">A' + (i + 1) + "</text>";
      });
      session.coords_b.forEach((c, i) => {
        const isShared = shared.has(c.join(","));
        html += '<circle class="sticker b' + (isShared ? " shared" : "") + '" cx="' + g.sx(c[0]) + '" cy="' + g.sy(c[1]) + '" r="10"><title>B 第' + (i + 1) + "步 " + coordStr(c) + "</title></circle>";
        html += '<text class="sticker-label" x="' + g.sx(c[0]) + '" y="' + (g.sy(c[1]) - 15) + '">B' + (i + 1) + "</text>";
      });

      if (plan.feasible) {
        const pos = positionsAt(plan, state.beat);
        const dancer = (letter, colorCls, c) => {
          const cx = g.sx(c[0]), cy = g.sy(c[1]);
          return '<g class="dancer dancer-' + colorCls + '">' +
            '<circle class="dancer-pulse ' + colorCls + '" cx="' + cx + '" cy="' + cy + '" r="12"/>' +
            '<circle class="dancer-body" cx="' + cx + '" cy="' + cy + '" r="15"/>' +
            '<text class="dancer-text" x="' + cx + '" y="' + (cy + 0.5) + '">' + letter + "</text></g>";
        };
        html += dancer("A", "a", pos.a);
        html += dancer("B", "b", pos.b);
      }
      html += "</svg>";
      svg.innerHTML = html;

      $("#legend").innerHTML =
        '<div class="legend-item"><span class="legend-line" style="background:var(--a)"></span>A 路线 / 舞者</div>' +
        '<div class="legend-item"><span class="legend-line" style="background:var(--b)"></span>B 路线 / 舞者</div>' +
        '<div class="legend-item"><span class="legend-dot" style="background:#fff;border-color:#f59e0b"></span>共用/交汇地贴</div>' +
        '<div class="legend-item"><span class="legend-dot" style="background:#111827"></span>当前拍位置</div>';
    }

    // ---- beat table
    function beatCheck(plan, beatNo) {
      // beatNo: 1-based beat row; returns {ok, text}
      const prev = positionsAt(plan, beatNo - 1);
      const cur = positionsAt(plan, beatNo);
      const pa = prev.a, pb = prev.b, na = cur.a, nb = cur.b;
      if (na[0] === nb[0] && na[1] === nb[1]) {
        return { ok: false, text: "同拍同处 " + coordStr(na) };
      }
      if (pa[0] === nb[0] && pa[1] === nb[1] && pb[0] === na[0] && pb[1] === na[1]) {
        return { ok: false, text: "对穿交换" };
      }
      return { ok: true, text: "✓ 无冲突" };
    }

    function actionPill(v, who) {
      const cls = "action-pill action-" + v.action + (who === "b" && v.action === "move" ? " b" : "");
      return '<span class="' + cls + '">' + esc(v.action_label) + "</span>";
    }

    function renderTable(plan) {
      const tbody = $("#beat-tbody");
      if (!plan.feasible) {
        tbody.innerHTML = '<tr><td colspan="8" class="muted" style="padding:22px">该排法无解，无逐拍表。</td></tr>';
        return;
      }
      const rows = [];
      const first = plan.beats[0];
      const initA = first ? first.a.from_coord : session.coords_a[(plan.base_a_step ? plan.base_a_step - 1 : 0)];
      const initB = first ? first.b.from_coord : session.coords_b[(plan.base_b_step ? plan.base_b_step - 1 : 0)];
      const initAStep = first ? first.a.from_step : (plan.base_a_step || 1);
      const initBStep = first ? first.b.from_step : (plan.base_b_step || 1);

      rows.push(
        '<tr data-beat="0" class="initial-row' + (state.beat === 0 ? " active-row" : "") + '">' +
        '<td class="beat-no">0<br><span class="muted small">开场</span></td>' +
        '<td class="coord-cell">' + initAStep + "</td><td class=\"coord-cell\">" + coordStr(initA) + "</td>" +
        '<td><span class="action-pill" style="background:#f3f4f6;color:#4b5563">就位</span></td>' +
        '<td class="coord-cell">' + initBStep + "</td><td class=\"coord-cell\">" + coordStr(initB) + "</td>" +
        '<td><span class="action-pill" style="background:#f3f4f6;color:#4b5563">就位</span></td>' +
        '<td><span class="check-ok">✓ 站位不同</span></td></tr>'
      );

      plan.beats.forEach((b) => {
        const chk = beatCheck(plan, b.beat);
        rows.push(
          '<tr data-beat="' + b.beat + '" class="' + (state.beat === b.beat ? "active-row" : "") + '">' +
          '<td class="beat-no">' + b.beat + "</td>" +
          '<td class="coord-cell">' + b.a.step + "</td>" +
          '<td class="coord-cell">' + coordStr(b.a.coord) + "</td>" +
          "<td>" + actionPill(b.a, "a") + "</td>" +
          '<td class="coord-cell">' + b.b.step + "</td>" +
          '<td class="coord-cell">' + coordStr(b.b.coord) + "</td>" +
          "<td>" + actionPill(b.b, "b") + "</td>" +
          '<td>' + (chk.ok ? '<span class="check-ok">' + chk.text + "</span>"
                         : '<span class="check-bad">⚠ ' + esc(chk.text) + "</span>") + "</td>" +
          "</tr>"
        );
      });
      tbody.innerHTML = rows.join("");
      $$("tr[data-beat]", tbody).forEach((tr) => {
        tr.addEventListener("click", () => setBeat(Number(tr.dataset.beat)));
      });
    }

    // ---- plan panel
    function renderPlanPanel() {
      const plan = currentPlan();
      const title = $("#plan-title");
      const summary = $("#plan-summary");
      const messages = $("#plan-messages");
      const transport = $("#transport");
      messages.innerHTML = "";

      if (!plan) {
        title.textContent = "排法";
        summary.innerHTML = "";
        transport.hidden = true;
        $("#svg-view").innerHTML = "";
        $("#beat-tbody").innerHTML = '<tr><td colspan="8" class="muted" style="padding:22px">暂无排法。</td></tr>';
        return;
      }

      const pm = PLAN_STATUS_META[plan.status] || PLAN_STATUS_META.active;
      const baseInfo = plan.kind === "continuation"
        ? "自登记 A 第 " + plan.base_a_step + " 步 / B 第 " + plan.base_b_step + " 步续排"
        : "从各自第 1 步出发";
      title.innerHTML = esc(KIND_LABEL[plan.kind] || "排法") +
        ' <span class="badge ' + pm.cls + '" style="vertical-align:2px">' + esc(pm.text) + "</span>";

      if (plan.feasible) {
        const waits = plan.beats.reduce((n, b) => n + (b.a.action === "wait" ? 1 : 0) + (b.b.action === "wait" ? 1 : 0), 0);
        summary.innerHTML =
          '<span class="stat"><b>' + plan.total_beats + "</b>最少拍数</span>" +
          '<span class="stat a"><b>' + session.coords_a.length + "</b>A 路线块数</span>" +
          '<span class="stat b"><b>' + session.coords_b.length + "</b>B 路线块数</span>" +
          '<span class="stat"><b>' + waits + "</b>等待拍次（两人合计）</span>" +
          '<span class="stat"><b>' + plan.explored + "</b>BFS 探索状态</span>";
        messages.innerHTML =
          '<div class="alert alert-ok" style="margin-top:10px">✅ 已求得最少 ' + plan.total_beats +
          " 拍走法（" + esc(baseInfo) + "）。点击表格行或拖动滑块可逐拍核对位置与走停。</div>";
        transport.hidden = false;
        const range = $("#beat-range");
        range.max = plan.total_beats;
        if (state.beat > plan.total_beats) state.beat = plan.total_beats;
        range.value = state.beat;
        updateReadout(plan);
      } else {
        summary.innerHTML =
          '<span class="stat"><b>无解</b>' + esc(baseInfo) + "</span>";
        messages.innerHTML =
          '<div class="alert alert-error" style="margin-top:10px">⚠ 该次求解不可行：' +
          esc(plan.reason || "未找到合法走法") + "</div>";
        transport.hidden = true;
        state.beat = 0;
      }

      renderSvg(plan);
      renderTable(plan);
    }

    function updateReadout(plan) {
      $("#beat-readout").textContent = "第 " + state.beat + " 拍 / 共 " + plan.total_beats + " 拍" +
        (state.beat === 0 ? "（开场站位）" : "");
    }

    function setBeat(n) {
      const plan = currentPlan();
      if (!plan || !plan.feasible) return;
      state.beat = Math.max(0, Math.min(plan.total_beats, n));
      $("#beat-range").value = state.beat;
      updateReadout(plan);
      renderSvg(plan);
      $$("#beat-tbody tr").forEach((tr) => {
        tr.classList.toggle("active-row", Number(tr.dataset.beat) === state.beat);
      });
    }

    // ---- playback + tick sound
    function ensureAudio() {
      if (!state.audioCtx) {
        const AC = window.AudioContext || window.webkitAudioContext;
        if (AC) state.audioCtx = new AC();
      }
      if (state.audioCtx && state.audioCtx.state === "suspended") state.audioCtx.resume();
    }
    function tick() {
      if (!$("#sound-on").checked || !state.audioCtx) return;
      const ctx = state.audioCtx;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = state.beat === 0 ? 660 : 880;
      gain.gain.setValueAtTime(0.0001, ctx.currentTime);
      gain.gain.exponentialRampToValueAtTime(0.12, ctx.currentTime + 0.01);
      gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.16);
      osc.connect(gain).connect(ctx.destination);
      osc.start(); osc.stop(ctx.currentTime + 0.18);
    }
    function stopPlay() {
      state.playing = false;
      clearInterval(state.timer);
      const btn = $("#beat-play");
      if (btn) { btn.textContent = "▶ 播放"; btn.classList.remove("btn-primary"); btn.classList.add("btn-primary"); }
    }
    function togglePlay() {
      const plan = currentPlan();
      if (!plan || !plan.feasible) return;
      if (state.playing) { stopPlay(); return; }
      ensureAudio();
      if (state.beat >= plan.total_beats) setBeat(0);
      state.playing = true;
      $("#beat-play").textContent = "⏸ 暂停";
      state.timer = setInterval(() => {
        tick();
        if (state.beat >= plan.total_beats) { stopPlay(); return; }
        setBeat(state.beat + 1);
      }, 900);
    }

    // ---- history
    function renderHistory() {
      const regs = state.data.registrations.slice().reverse();
      const plans = state.data.plans.slice().reverse();
      let html = '<h3 class="history-h">实走登记（SQLite 持久化，只追加）</h3>';
      if (regs.length === 0) {
        html += '<p class="muted small">尚无登记。发现漏拍时在左侧登记两人实际步号。</p>';
      } else {
        html += regs.map((r) => {
          const ca = session.coords_a[r.a_step - 1];
          const cb = session.coords_b[r.b_step - 1];
          return '<div class="reg-item"><div class="reg-head">' +
            '<span class="reg-steps"><span class="dot dot-a"></span>A 第 ' + r.a_step + ' 步 ' +
            '<span class="coord-cell">' + esc(coordStr(ca)) + "</span> &nbsp; " +
            '<span class="dot dot-b"></span>B 第 ' + r.b_step + ' 步 ' +
            '<span class="coord-cell">' + esc(coordStr(cb)) + "</span></span>" +
            '<span class="reg-time">#' + r.id + " · " + esc(r.created_at) + "</span></div>" +
            (r.note ? '<div class="reg-note">备注：' + esc(r.note) + "</div>" : "") +
            "</div>";
        }).join("");
      }

      html += '<h3 class="history-h" style="margin-top:16px">排法记录（点击查看）</h3>';
      html += plans.map((p) => {
        const pm = PLAN_STATUS_META[p.status] || PLAN_STATUS_META.active;
        const selected = p.id === state.planId ? " selected" : "";
        const base = p.kind === "continuation"
          ? "续排自 A" + p.base_a_step + "/B" + p.base_b_step + " · "
          : "";
        const resultLine = p.feasible
          ? "最少 <b>" + p.total_beats + "</b> 拍"
          : '<span class="plan-reason">无解：' + esc(p.reason || "") + "</span>";
        return '<div class="plan-item viewable' + selected + '" data-plan-id="' + p.id + '">' +
          '<div class="plan-head-line"><span><strong>' + esc(KIND_LABEL[p.kind] || "排法") + "</strong> " +
          '<span class="badge ' + pm.cls + '">' + esc(pm.text) + "</span></span>" +
          '<span class="plan-time">#' + p.id + " · " + esc(p.created_at) + "</span></div>" +
          '<div class="small muted" style="margin-top:3px">' + esc(base) + resultLine + "</div>" +
          "</div>";
      }).join("");

      $("#history-view").innerHTML = html;
      $$(".plan-item.viewable", $("#history-view")).forEach((item) => {
        item.addEventListener("click", () => {
          stopPlay();
          state.planId = Number(item.dataset.planId);
          state.beat = 0;
          renderPlanPanel();
          renderHistory();
          scrollToCard($("#plan-card"));
        });
      });
    }

    function renderAll() {
      renderHeader();
      renderConfig();
      renderHistory();
      renderPlanPanel();
    }

    // ---- register form
    const regForm = $("#register-form");
    regForm.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const errBox = $("#register-error");
      errBox.hidden = true;
      const btn = $("#register-submit");
      btn.disabled = true;
      btn.textContent = "登记并续排中…";
      try {
        const detail = await api("/api/sessions/" + session.id + "/register", {
          method: "POST",
          body: {
            a_step: $("#reg-a").value,
            b_step: $("#reg-b").value,
            note: field(regForm, "note").value,
          },
        });
        state.data = detail;
        session = detail.session;
        state.planId = detail.active_plan_id ||
          (detail.plans.length ? detail.plans[detail.plans.length - 1].id : null);
        state.beat = 0;
        stopPlay();
        renderAll();
        field(regForm, "note").value = "";
        if (detail.session.status === "withdrawn") {
          toast("续排无解，原排法已撤下；实走登记已保留");
        } else {
          toast("已登记实走进度并生成续排");
        }
      } catch (err) {
        showError(errBox, err);
      } finally {
        btn.disabled = false;
        btn.textContent = "登记并续排";
      }
    });

    // ---- transport bindings
    $("#beat-range").addEventListener("input", (e) => { stopPlay(); setBeat(Number(e.target.value)); });
    $("#beat-prev").addEventListener("click", () => { stopPlay(); setBeat(state.beat - 1); });
    $("#beat-next").addEventListener("click", () => { stopPlay(); setBeat(state.beat + 1); });
    $("#beat-play").addEventListener("click", togglePlay);
    $("#sound-on").addEventListener("change", () => { if ($("#sound-on").checked) ensureAudio(); });

    // ---- delete
    $("#delete-session").addEventListener("click", async () => {
      if (!window.confirm("确定删除排练 #" + session.id + "「" + session.name +
        "」？\n其全部排法与实走登记都会一并删除，且不可恢复。")) return;
      try {
        await api("/api/sessions/" + session.id, { method: "DELETE" });
        toast("排练已删除");
        window.location.href = "/";
      } catch (err) {
        alert("删除失败：" + err.message);
      }
    });

    renderAll();
  }

  let uiInited = false;
  document.addEventListener("DOMContentLoaded", () => {
    if (uiInited) return;
    uiInited = true;
    initIndexPage();
    initSessionPage();
  });
})();
