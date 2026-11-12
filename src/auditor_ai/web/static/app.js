/* Review queue page. Plain JavaScript, no framework, no build step, no external URL.
   Works under Content-Security-Policy "default-src 'self'": no inline script, no inline
   style attribute (widths are set through the CSSOM), no inline event handler.
   The token comes from the fragment and is sent as X-Review-Token; it never goes in a URL. */
"use strict";

(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const AUTO_PASS = 0.9;
  const TABS = [
    ["needs_review", "Needs review"], ["proposed", "Proposed"], ["auto_passed", "Auto-passed"],
    ["approved", "Approved"], ["rejected", "Rejected"], ["unproposed", "Unproposed"], null, ["all", "All"],
  ];

  // ---------- token ----------
  const token = (new URLSearchParams(location.hash.replace(/^#/, "")).get("token") || "").trim();
  if (!token) {
    $("blocker").classList.remove("hidden");
    return;
  }

  // ---------- state ----------
  const S = {
    ready: false, engagement: null, rows: [], counts: {}, tab: "needs_review", filter: "",
    focus: null, selected: new Set(), anchor: null, editing: false, view: "queue",
    options: [], chosen: null, release: null, signed: false,
  };

  // ---------- api ----------
  function serverGone() {
    return new Error("the server did not answer; is auditor-ai serve still running?");
  }

  async function api(method, path, body) {
    const init = { method, headers: { "X-Review-Token": token } };
    if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, init);
    } catch (err) {
      throw serverGone();
    }
    const text = await response.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch (err) { data = null; }
    if (!response.ok) {
      const detail = data && data.detail !== undefined ? data.detail : text;
      const message = typeof detail === "string" ? detail : JSON.stringify(detail);
      throw new Error(`${response.status}: ${message || response.statusText || "request refused"}`);
    }
    return data;
  }

  let toastTimer = null;
  function toast(message, ok) {
    const el = $("toast");
    el.textContent = message;
    el.classList.toggle("ok", !!ok);
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), ok ? 3500 : 8000);
  }
  function guarded(fn) {
    return async function (...args) {
      try { await fn(...args); } catch (err) { toast(err.message || String(err)); }
    };
  }

  // ---------- data ----------
  async function loadQueue() {
    const [engagement, queue] = await Promise.all([api("GET", "/api/engagement"), api("GET", "/api/queue")]);
    S.engagement = engagement;
    S.counts = engagement.counts;
    S.rows = queue.rows;
    S.signed = engagement.signed;
    renderHeader();
    render();
  }

  function visibleRows() {
    const q = S.filter.trim().toLowerCase();
    return S.rows.filter((r) => (S.tab === "all" || r.status === S.tab) &&
      (!q || r.code.toLowerCase().includes(q) || r.name.toLowerCase().includes(q)));
  }

  function rowByCode(code) { return S.rows.find((r) => r.code === code) || null; }

  function amountText(a) {
    const zero = (s) => /^-?0(\.0+)?$/.test(s);
    if (!zero(a.debit) && zero(a.credit)) return `Dr ${a.debit}`;
    if (zero(a.debit) && !zero(a.credit)) return `Cr ${a.credit}`;
    return `Dr ${a.debit} / Cr ${a.credit}`;
  }

  // ---------- header, tabs, status bar ----------
  function renderHeader() {
    const e = S.engagement;
    $("eng-entity").textContent = e.entity;
    $("eng-period").textContent = `${e.period_start} to ${e.period_end}`;
    $("eng-ccy").innerHTML = e.currencies.map((c) => `<span>${esc(c)}</span>`).join("");
    $("eng-file").textContent = e.file_name;
    $("reviewer").textContent = e.reviewer;
    $("avatar").textContent = e.reviewer.split(/\s+/).map((w) => w[0] || "").join("").slice(0, 2).toUpperCase() || "?";
    $("nav-badge").textContent = e.counts.needs_review;
    $("nav-badge").classList.toggle("hidden", e.counts.needs_review === 0);
    document.title = `Review queue: ${e.entity}`;
  }

  function renderTabs() {
    const total = Object.values(S.counts).reduce((a, b) => a + b, 0);
    $("tabs").innerHTML = TABS.map((t) => t === null ? '<span class="tab-sep"></span>' :
      `<button class="tab ${t[0] === S.tab ? "active" : ""}" type="button" data-tab="${t[0]}">${t[1]} <b>${t[0] === "all" ? total : (S.counts[t[0]] || 0)}</b></button>`).join("");
  }

  function renderStatus(visible) {
    const sel = S.selected.size ? ` · ${S.selected.size} selected` : "";
    $("sb-left").textContent = `${visible.length} item${visible.length === 1 ? "" : "s"} · sorted by severity, then confidence ↑${sel}`;
    const c = S.counts;
    const total = Object.values(c).reduce((a, b) => a + b, 0);
    $("sb-right").textContent = S.signed ? "Signed off · locked" :
      `${total} accounts · ${c.auto_passed || 0} auto-passed · ${c.approved || 0} approved · ${c.unproposed || 0} unproposed`;
  }

  // ---------- grid ----------
  function rowHtml(r) {
    const low = r.confidence !== null && r.confidence < AUTO_PASS;
    const conf = r.confidence === null ? '<span class="faint">—</span>' :
      `<span class="conf ${low ? "low" : ""}"><span class="n">${r.confidence.toFixed(2)}</span><span class="bar"><i data-width="${Math.round(r.confidence * 100)}"></i></span></span>`;
    const flags = r.flags.length ? `<span class="flag ${r.hard_flags ? "hard" : ""} count" title="${esc(r.flags.join("\n"))}">${r.flags.length}</span>` : "";
    const amounts = r.amounts.map((a) => `<span class="amt"><span class="n">${esc(amountText(a))}</span><span class="ccy">${esc(a.currency)}</span></span>`).join("");
    return `<div class="row ${r.code === S.focus ? "focused" : ""} ${S.selected.has(r.code) ? "selected" : ""}" data-code="${esc(r.code)}" tabindex="-1">
      <div class="cell c"><span class="chk"></span></div>
      <div class="cell code">${esc(r.code)}</div>
      <div class="cell name" title="${esc(r.name)}">${esc(r.name)}</div>
      <div class="cell c cls ${r.chart_class === null ? "faint" : ""}">${r.chart_class === null ? "—" : esc(r.chart_class)}</div>
      <div class="cell c side">${r.balance_side === "debit" ? "Dr" : "Cr"}</div>
      <div class="cell r"><span class="amts">${amounts}</span></div>
      <div class="cell line ${r.line_title === null ? "faint" : ""}" title="${esc(r.line_id || "")}">${r.line_title === null ? "no proposal" : esc(r.line_title)}</div>
      <div class="cell r">${conf}</div>
      <div class="cell c"><span class="flags">${flags}</span></div>
      <div class="cell"><span class="chip st-${esc(r.status)}">${esc(r.status.replace("_", " "))}</span></div>
    </div>`;
  }

  function applyBars(root) {
    root.querySelectorAll("i[data-width]").forEach((i) => { i.style.width = `${i.dataset.width}%`; });
  }

  function render() {
    renderTabs();
    const visible = visibleRows();
    if (S.focus && !visible.some((r) => r.code === S.focus)) S.focus = visible.length ? visible[0].code : null;
    if (!S.focus && visible.length) S.focus = visible[0].code;
    const rows = $("rows");
    if (visible.length) {
      rows.innerHTML = visible.map(rowHtml).join("");
      applyBars(rows);
      const focused = rows.querySelector(".row.focused");
      if (focused) focused.scrollIntoView({ block: "nearest" });
    } else {
      const why = S.engagement && S.engagement.empty_reason && !S.filter ? `<p>${esc(S.engagement.empty_reason)}</p>` : "";
      rows.innerHTML = `<div class="empty-state"><div class="card"><h2>Nothing here</h2><p>No account has status "${esc(S.tab.replace("_", " "))}"${S.filter ? " matching the filter" : ""}.</p>${why}</div></div>`;
    }
    renderStatus(visible);
    renderSelbar();
    renderPanel();
  }

  function renderSelbar() {
    $("selbar").classList.toggle("hidden", S.selected.size === 0 || S.view !== "queue");
    $("sel-count").textContent = S.selected.size;
  }

  // ---------- panel ----------
  async function renderPanel() {
    const panel = $("panel");
    const r = S.focus ? rowByCode(S.focus) : null;
    if (!r) {
      panel.innerHTML = '<div class="p-head"><div class="p-title"><span class="nm">No account selected</span></div></div>';
      return;
    }
    let detail = { events: [], notes_count: 0 };
    try { detail = await api("GET", `/api/accounts/${encodeURIComponent(r.code)}`); } catch (err) { toast(err.message); }
    if (S.focus !== r.code) return; // the focus moved while loading
    const low = r.confidence !== null && r.confidence < AUTO_PASS;
    const amounts = r.amounts.map((a) => `<span class="amt"><span class="n">${esc(amountText(a))}</span><span class="ccy">${esc(a.currency)}</span></span>`).join('<span class="sep">·</span>');
    const head = `<div class="p-head">
      <div class="p-title"><span class="code">${esc(r.code)}</span><span class="nm" title="${esc(r.name)}">${esc(r.name)}</span><span class="chip st-${esc(r.status)}">${esc(r.status.replace("_", " "))}</span></div>
      <div class="p-sub"><span>Class <b>${r.chart_class === null ? "—" : esc(r.chart_class)}</b></span><span class="sep">·</span><span><b>${r.balance_side === "debit" ? "Dr" : "Cr"}</b> side</span><span class="sep">·</span>${amounts}<span class="sep">·</span><span>${r.line_title === null ? "no proposal" : `proposed → <b>${esc(r.line_title)}</b>`}</span></div>
    </div>`;
    const source = `<section class="sec"><div class="sec-h">Source <span class="right">exactly as ingested</span></div>
      <div class="raw"><div class="cap"><span>${esc(S.engagement.file_name)}</span><span class="right">${detail.notes_count} file note${detail.notes_count === 1 ? "" : "s"}</span></div>
      ${r.amounts.map((a) => `<div class="cellrow"><span class="hdr">${esc(a.currency)}</span><span class="val">debit ${esc(a.debit)}</span><span class="val">credit ${esc(a.credit)}</span></div>`).join("")}</div>
      <div class="note">Raw cell text and row numbers arrive with increment 5b.</div></section>`;
    const flags = r.flags.length ? `<ul class="flist">${r.flags.map((f) => { const hard = f.startsWith("RULE: "); return `<li class="${hard ? "hard" : ""}"><span class="f ${hard ? "hard" : ""}"></span><span>${esc(f)}</span></li>`; }).join("")}</ul>` : '<div class="note">No flags.</div>';
    const why = `<section class="sec"><div class="sec-h">Why?</div>
      <dl class="kv"><dt>Proposer</dt><dd>${r.source === null ? "nobody: no proposal" : esc(r.source)}</dd><dt>Confidence</dt><dd>${r.confidence === null ? "—" :
        `<div class="confline ${low ? "low" : ""}"><span class="bar"><i data-width="${Math.round(r.confidence * 100)}"></i></span><span class="n">${r.confidence.toFixed(2)}</span><span class="thr">auto-pass ≥ ${AUTO_PASS.toFixed(2)}</span></div>`}</dd></dl>
      <div class="lbl">Rationale</div>${r.rationale === null ? '<div class="note">None.</div>' : `<p class="reason">${esc(r.rationale)}</p>`}
      ${r.abstain_reason ? `<div class="lbl">The model abstained</div><p class="reason">${esc(r.abstain_reason)}</p>` : ""}
      <div class="lbl">Triage flags</div>${flags}</section>`;
    const hist = `<section class="sec"><div class="sec-h">History <span class="right">${detail.events.length} event${detail.events.length === 1 ? "" : "s"}</span></div>
      ${detail.events.length ? `<ul class="hist">${detail.events.map((e) => `<li><span class="t">${esc(e.at.replace("T", " ").slice(0, 16))}</span><span class="w">${esc(e.who)}</span><span>${esc(e.action.toUpperCase())} ${e.old_line_id || e.new_line_id ? `· ${esc(e.old_line_id || "—")} → ${esc(e.new_line_id || "—")}` : ""}${e.note ? ` · ${esc(e.note)}` : ""}</span></li>`).join("")}</ul>` : '<div class="note">Nothing yet this session.</div>'}</section>`;
    const edit = S.editing ? editHtml(r) : "";
    const canAct = !S.signed;
    const foot = S.editing
      ? `<button class="btn btn-accent" type="button" data-act="save-edit">Save correction</button><button class="btn" type="button" data-act="cancel-edit">Cancel <kbd>Esc</kbd></button><span class="hint">Saving sets status → APPROVED (your decision)</span>`
      : `<button class="btn btn-accent" type="button" data-act="approve" ${canAct && r.line_id !== null ? "" : "disabled"}>Approve <kbd>A</kbd></button><button class="btn btn-danger-outline" type="button" data-act="reject" ${canAct && r.line_id !== null ? "" : "disabled"}>Reject <kbd>R</kbd></button><button class="btn" type="button" data-act="edit" ${canAct ? "" : "disabled"}>Edit <kbd>E</kbd></button><button class="btn" type="button" data-act="skip" ${canAct ? "" : "disabled"}>Skip <kbd>S</kbd></button><span class="hint">${S.signed ? "signed off: read only" : "↑↓ updates this panel"}</span>`;
    panel.innerHTML = `${head}<div class="p-body">${source}${S.editing ? edit : why}${S.editing ? "" : hist}</div><div class="p-foot">${foot}</div>`;
    applyBars(panel);
    if (S.editing) {
      const q = panel.querySelector("#pick-q");
      if (q) q.focus();
    }
  }

  function editHtml(r) {
    const opts = S.options.map((o) => {
      const chosen = o.line_id === S.chosen;
      const bad = o.violates.length > 0;
      return `<button class="popt ${chosen ? "chosen" : ""} ${bad ? "violates" : ""}" type="button" data-line="${esc(o.line_id)}" title="${esc(bad ? o.violates.join("\n") : o.line_id)}"><span class="rad"></span><span>${esc(o.title)}</span><span class="id">${esc(o.line_id)}</span>${o.line_id === r.line_id ? '<span class="tag">current</span>' : bad ? `<span class="tag">${esc(o.violates[0])}</span>` : ""}</button>`;
    }).join("");
    const chosenTitle = (S.options.find((o) => o.line_id === S.chosen) || {}).title || S.chosen || "…";
    return `<section class="sec"><div class="sec-h">Edit target line <span class="right">leaf lines of the taxonomy</span></div>
      <div class="picker"><div class="pf"><input id="pick-q" type="search" placeholder="Type to filter lines" autocomplete="off"><kbd>↑↓</kbd></div><div class="popts">${opts || '<div class="popt faint">No line matches.</div>'}</div></div>
      <div class="lbl">Note <span class="req">· required, 1 to 500 characters</span></div>
      <textarea id="edit-note" class="textarea" maxlength="500" placeholder="Why this line? Kept on the decision."></textarea>
      <div class="change"><div class="l">On save · audit event</div><div><b>${esc(S.engagement.reviewer)}</b> · CORRECT · <span class="old">${esc(r.line_title || "no proposal")}</span><span class="arrow">→</span><b>${esc(chosenTitle)}</b></div></div></section>`;
  }

  let linesSeq = 0;
  async function fetchLines(code, q) {
    // Searches overlap while the reviewer types; only the newest reply may be shown.
    const seq = ++linesSeq;
    const options = await api("GET", `/api/accounts/${encodeURIComponent(code)}/lines?q=${encodeURIComponent(q || "")}`);
    return seq === linesSeq ? options : null;
  }

  async function openEdit(q) {
    const r = rowByCode(S.focus);
    if (!r || S.signed) return;
    const options = await fetchLines(r.code, q);
    if (options === null) return; // a newer search replaced this one
    S.options = options;
    if (S.chosen === null || !S.options.some((o) => o.line_id === S.chosen)) {
      const first = S.options.find((o) => o.violates.length === 0) || S.options[0];
      S.chosen = first ? first.line_id : null;
    }
    S.editing = true;
    const note = $("edit-note") ? $("edit-note").value : "";
    await renderPanel();
    if ($("edit-note")) $("edit-note").value = note;
    if ($("pick-q")) { $("pick-q").value = q || ""; $("pick-q").focus(); }
  }

  function closeEdit() {
    S.editing = false; S.options = []; S.chosen = null;
    renderPanel();
  }

  async function rerenderEdit(focusNote) {
    // Re-draw the picker without losing the note already typed or the search text (B4 item 4:
    // choosing a line after typing the note used to blank the note).
    const note = $("edit-note") ? $("edit-note").value : "";
    const q = $("pick-q") ? $("pick-q").value : "";
    await renderPanel();
    if ($("edit-note")) $("edit-note").value = note;
    const input = $("pick-q");
    if (input) input.value = q;
    if (focusNote && $("edit-note")) $("edit-note").focus();
    else if (input) { input.focus(); input.setSelectionRange(q.length, q.length); }
  }

  // ---------- decisions ----------
  async function decide(code, action, extra) {
    const body = Object.assign({ action }, extra || {});
    const reply = await api("POST", `/api/accounts/${encodeURIComponent(code)}/decision`, body);
    S.counts = reply.counts;
    S.rows = S.rows.map((r) => (r.code === code ? reply.row : r));
    const overrode = reply.warnings && reply.warnings.length ? ` — override recorded: ${reply.warnings.join("; ")}` : "";
    toast(`${code}: ${action}${reply.row.line_title ? ` → ${reply.row.line_title}` : ""}${overrode}`, !overrode);
  }

  async function act(action) {
    const r = rowByCode(S.focus);
    if (!r) return;
    if (S.editing) return;
    await decide(r.code, action);
    moveFocus(1, false);
    render();
  }

  async function saveEdit() {
    const r = rowByCode(S.focus);
    const note = ($("edit-note") ? $("edit-note").value : "").trim();
    if (!r || !S.chosen) { toast("choose a line first"); return; }
    if (!note) { toast("a correction needs a note"); $("edit-note").focus(); return; }
    await decide(r.code, "correct", { line_id: S.chosen, note });
    S.editing = false; S.options = []; S.chosen = null;
    moveFocus(1, false);
    render();
  }

  async function bulk(action) {
    const codes = [...S.selected].filter((c) => { const r = rowByCode(c); return r && r.line_id !== null; });
    if (!codes.length) { toast("nothing selected has a proposal to " + action); return; }
    const reply = await api("POST", "/api/decisions/bulk", { codes, action });
    S.counts = reply.counts;
    S.selected.clear();
    const queue = await api("GET", "/api/queue");
    S.rows = queue.rows;
    toast(`${reply.applied} account${reply.applied === 1 ? "" : "s"} ${action}d`, true);
    render();
  }

  async function copyTsv() {
    // Three columns, code / name / proposed line, so a paste into a sheet lines up (B4 item 6).
    const lines = [...S.selected].map(rowByCode).filter(Boolean)
      .map((r) => [r.code, r.name, r.line_title || ""].join("\t"));
    const text = lines.join("\n");
    try {
      await navigator.clipboard.writeText(text);
      toast(`copied ${lines.length} row${lines.length === 1 ? "" : "s"} as TSV`, true);
    } catch (err) {
      toast("the browser refused clipboard access; select the rows and copy by hand");
    }
  }

  // ---------- focus and selection ----------
  function moveFocus(delta, extend) {
    const visible = visibleRows();
    if (!visible.length) return;
    const from = visible.findIndex((r) => r.code === S.focus);
    const i = Math.min(visible.length - 1, Math.max(0, (from < 0 ? 0 : from) + delta));
    const code = visible[i].code;
    if (extend) {
      // An anchor the filter or a tab change removed from view restarts at the focused row.
      let a = S.anchor === null ? -1 : visible.findIndex((r) => r.code === S.anchor);
      if (a < 0) { a = from < 0 ? i : from; S.anchor = visible[a].code; }
      const [lo, hi] = [Math.min(a, i), Math.max(a, i)];
      S.selected.clear();
      for (let k = lo; k <= hi; k++) S.selected.add(visible[k].code);
    }
    S.focus = code;
  }

  // ---------- release view ----------
  async function showRelease() {
    S.view = "release";
    $("nav-queue").classList.remove("active");
    $("nav-release").classList.add("active");
    $("queue-view").classList.add("hidden");
    $("panel").classList.add("hidden");
    $("release-view").classList.remove("hidden");
    renderSelbar();
    await loadRelease();
  }

  function showQueue() {
    S.view = "queue";
    $("nav-release").classList.remove("active");
    $("nav-queue").classList.add("active");
    $("release-view").classList.add("hidden");
    $("queue-view").classList.remove("hidden");
    $("panel").classList.remove("hidden");
    render();
  }

  async function loadRelease() {
    S.release = await api("GET", "/api/release");
    renderRelease();
  }

  function renderRelease() {
    const rel = S.release;
    const view = $("release-view");
    $("nav-dot").classList.toggle("ready", rel.ready);
    const gates = `<ul class="gates">${rel.gates.map((g) => `<li><span class="chip ${g.passed ? "st-approved" : "st-rejected"}">${g.passed ? "PASS" : "FAIL"}</span><div><div>${esc(g.gate)}</div>${g.details.length ? `<div class="details">${esc(g.details.join("\n"))}</div>` : ""}</div></li>`).join("")}</ul>`;
    const moves = rel.moves.length ? `<ul class="moves">${rel.moves.map((m) => `<li><span class="detail">${esc(m.detail)}</span>${m.acknowledged ? '<span class="chip st-approved">acknowledged</span>' : `<button class="btn" type="button" data-ack="${esc(m.line_id)}" ${S.signed ? "disabled" : ""}>Acknowledge</button>`}</li>`).join("")}</ul>` : '<div class="note">No large year-over-year moves, or no signed prior period.</div>';
    const exportAgain = S.exportError
      ? `<div class="paths">export failed: ${esc(S.exportError)}</div><div><button class="btn btn-accent" id="so-retry" type="button">Export again</button> <span class="note">The release is saved; only the workbook is missing.</span></div>`
      : "";
    const signoff = S.signed || rel.signed
      ? `<div class="locked">Signed off. The mappings, the statements and the sign-off record are saved; this session is read only.</div>${S.signedPaths ? `<div class="paths">${esc(S.signedPaths)}</div>` : ""}${exportAgain}`
      : `<div class="signoff">
          <label>Type your name exactly as the session knows it: <input id="so-name" type="text" autocomplete="off" placeholder="${esc(S.engagement.reviewer)}"></label>
          <label><input id="so-confirm" type="checkbox"> I have reviewed every mapping and the gates above; release these statements.</label>
          <div><button class="btn btn-accent" id="so-button" type="button" ${rel.ready ? "" : "disabled"}>Sign off and save</button> ${rel.ready ? "" : '<span class="note">Enabled when every gate passes and every move is acknowledged.</span>'}</div>
        </div>`;
    view.innerHTML = `<h2>Release · ${esc(S.engagement.entity)} · ${esc(S.engagement.period_end)}</h2>
      <h3>Gates</h3>${gates}<h3>Year-over-year moves</h3>${moves}<h3>Sign-off</h3>${signoff}`;
  }

  async function signOff() {
    const name = ($("so-name") ? $("so-name").value : "").trim();
    const confirm = $("so-confirm") ? $("so-confirm").checked : false;
    if (!confirm) { toast("tick the confirmation first"); return; }
    const reply = await api("POST", "/api/sign-off", { reviewer: name, confirm: true });
    S.signed = true;
    S.signedAs = name;
    S.signedPaths = ["mappings:   " + reply.mappings_path, "statements: " + reply.statements_path, "sign-off:   " + reply.signoff_path, reply.export_path && !reply.export_error ? "export:     " + reply.export_path : ""].filter(Boolean).join("\n");
    S.exportError = reply.export_error || null;
    if (S.exportError) toast(`signed off, but the workbook was not written: ${S.exportError}`);
    else toast(`signed off; mapping version ${reply.mappings_version}`, true);
    await loadRelease();
    await loadQueue();
    $("sb-right").textContent = "Signed off · locked";
  }

  async function exportAgain() {
    // The release is saved; a second sign-off request retries the workbook alone.
    const reply = await api("POST", "/api/sign-off", { reviewer: S.signedAs, confirm: true });
    S.exportError = reply.export_error || null;
    if (S.exportError) { toast(`the workbook was not written: ${S.exportError}`); }
    else { S.signedPaths += "\nexport:     " + reply.export_path; toast("workbook written", true); }
    renderRelease();
  }

  // ---------- events ----------
  document.addEventListener("click", guarded(async (ev) => {
    const t = ev.target.closest("button, .row");
    if (!t) return;
    if (t.id === "try-again") return showScreen("start");
    if (t.id === "nav-queue") return showQueue();
    if (t.id === "nav-release") return showRelease();
    if (t.id === "sel-approve") return bulk("approve");
    if (t.id === "sel-reject") return bulk("reject");
    if (t.id === "sel-copy") return copyTsv();
    if (t.id === "sel-clear") { S.selected.clear(); S.anchor = null; return render(); }
    if (t.id === "so-button") return signOff();
    if (t.id === "so-retry") return exportAgain();
    if (t.dataset.tab) { S.tab = t.dataset.tab; S.focus = null; S.selected.clear(); S.anchor = null; S.editing = false; return render(); }
    if (t.dataset.ack) { S.release = await api("POST", "/api/release/acknowledge", { line_id: t.dataset.ack }); return renderRelease(); }
    if (t.dataset.line) { S.chosen = t.dataset.line; return rerenderEdit(true); }
    if (t.dataset.act) {
      const act_ = t.dataset.act;
      if (act_ === "edit") return openEdit("");
      if (act_ === "cancel-edit") return closeEdit();
      if (act_ === "save-edit") return saveEdit();
      return act(act_);
    }
    if (t.classList.contains("row")) {
      const code = t.dataset.code;
      if (ev.shiftKey) { S.anchor = S.anchor || S.focus; S.focus = code; moveFocus(0, true); }
      else if (ev.ctrlKey || ev.metaKey) { if (S.selected.has(code)) S.selected.delete(code); else S.selected.add(code); S.focus = code; }
      else if (ev.target.closest(".chk")) { if (S.selected.has(code)) S.selected.delete(code); else S.selected.add(code); S.anchor = code; }
      else { S.focus = code; S.editing = false; }
      render();
    }
  }));

  $("filter").addEventListener("input", (ev) => { S.filter = ev.target.value; S.anchor = null; render(); });

  document.addEventListener("input", guarded(async (ev) => {
    if (ev.target.id === "pick-q") {
      const q = ev.target.value;
      const options = await fetchLines(S.focus, q);
      if (options === null) return; // a newer keystroke's search replaced this one
      S.options = options;
      if (!S.options.some((o) => o.line_id === S.chosen)) { const first = S.options.find((o) => o.violates.length === 0) || S.options[0]; S.chosen = first ? first.line_id : null; }
      const note = $("edit-note") ? $("edit-note").value : "";
      await renderPanel();
      const input = $("pick-q");
      if (input) { input.value = q; input.focus(); input.setSelectionRange(q.length, q.length); }
      if ($("edit-note")) $("edit-note").value = note;
    }
  }));

  document.addEventListener("keydown", guarded(async (ev) => {
    if (!S.ready) return; // the start, progress and failure screens have no shortcuts
    const typing = ev.target && (ev.target.tagName === "INPUT" || ev.target.tagName === "TEXTAREA");
    if (ev.key === "Escape") {
      if (S.editing) { ev.preventDefault(); return closeEdit(); }
      if (typing) { ev.target.blur(); return; }
      if (S.selected.size) { S.selected.clear(); S.anchor = null; return render(); }
      return;
    }
    if (typing) {
      if (ev.target.id === "pick-q" && (ev.key === "ArrowDown" || ev.key === "ArrowUp")) {
        ev.preventDefault();
        const i = S.options.findIndex((o) => o.line_id === S.chosen);
        const j = Math.min(S.options.length - 1, Math.max(0, i + (ev.key === "ArrowDown" ? 1 : -1)));
        if (S.options[j]) { S.chosen = S.options[j].line_id; await rerenderEdit(false); }
      }
      if (ev.target.id === "edit-note" && ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); return saveEdit(); }
      return;
    }
    if (S.view !== "queue") return;
    if (ev.key === "/") { ev.preventDefault(); return $("filter").focus(); }
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      if (!ev.shiftKey) S.anchor = null;
      moveFocus(ev.key === "ArrowDown" ? 1 : -1, ev.shiftKey);
      return render();
    }
    if (S.editing) return;
    const k = ev.key.toLowerCase();
    if (k === "a") return S.selected.size ? bulk("approve") : act("approve");
    if (k === "r") return S.selected.size ? bulk("reject") : act("reject");
    if (k === "s") return act("skip");
    if (k === "e") { ev.preventDefault(); return openEdit(""); }
    if (k === "c" && (ev.ctrlKey || ev.metaKey) && S.selected.size) { ev.preventDefault(); return copyTsv(); }
  }));

  // ---------- start screen, progress and failure (increment 6) ----------
  const NO_FILE_YET = "No file chosen yet. Excel (.xlsx) or CSV.";

  function uploadRequest(file, fields) {
    // The file travels as the raw body; the fields and the file's name as query parameters.
    const query = Object.entries(Object.assign({ file_name: file.name }, fields))
      .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join("&");
    return {
      url: `/api/upload?${query}`,
      init: {
        method: "POST",
        headers: { "X-Review-Token": token, "Content-Type": "application/octet-stream" },
        body: file,
      },
    };
  }

  function workingText(status) {
    return status.total ? `Classifying accounts, ${status.done} of ${status.total}` : "Reading the file…";
  }

  function failedHtml(status) {
    const rows = status.problems && status.problems.length
      ? `<ul class="problems">${status.problems.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>` : "";
    return `<h1>The file could not be used</h1><p class="lead">${esc(status.message)}</p>${rows}` +
      '<div class="actions"><button class="btn btn-accent" id="try-again" type="button">Try another file</button></div>';
  }

  function showScreen(which) {
    // "start", "working", "failed", or null for the review itself.
    for (const id of ["start", "working", "failed"]) $(id).classList.toggle("hidden", id !== which);
  }

  function showWorking(status) {
    showScreen("working");
    $("working-text").textContent = workingText(status);
    $("working-bar").style.width = status.total ? `${Math.round((100 * status.done) / status.total)}%` : "0%";
  }

  function showFailed(status) {
    $("failed-card").innerHTML = failedHtml(status);
    showScreen("failed");
  }

  let statusTimer = null;
  async function refreshStatus() {
    clearTimeout(statusTimer);
    const status = await api("GET", "/api/status");
    if (status.phase === "ready") {
      showScreen(null);
      S.ready = true;
      await loadQueue();
    } else if (status.phase === "working") {
      showWorking(status);
      statusTimer = setTimeout(guarded(refreshStatus), 1500);
    } else if (status.phase === "failed") {
      showFailed(status);
    } else {
      showScreen("start");
    }
  }

  function chosenFile() {
    const input = $("f-file");
    return input.files && input.files[0] ? input.files[0] : null;
  }

  function formFields() {
    const fields = {
      entity: $("f-entity").value.trim(),
      client_id: $("f-client").value.trim().toLowerCase(),
      period_start: $("f-start").value,
      period_end: $("f-end").value,
      currency: $("f-currency").value.trim().toUpperCase(),
      reviewer: $("f-reviewer").value.trim(),
      number_format: $("f-format").value,
      encoding: $("f-cp1256").checked ? "cp1256" : "utf-8",
      detect_parent_accounts: $("f-parents").checked ? "true" : "false",
    };
    const sheet = $("f-sheet").value.trim();
    if (sheet) fields.sheet = sheet;
    return fields;
  }

  async function startUpload(ev) {
    ev.preventDefault();
    const file = chosenFile();
    if (!file) { toast("Choose the trial balance file first."); return; }
    const { url, init } = uploadRequest(file, formFields());
    $("start-button").disabled = true;
    showWorking({ done: 0, total: 0 });
    let response;
    try {
      response = await fetch(url, init);
    } catch (err) {
      $("start-button").disabled = false;
      showScreen("start");
      throw serverGone();
    }
    $("start-button").disabled = false;
    const data = await response.json().catch(() => null);
    if (!response.ok) {
      showFailed({
        message: (data && data.message) || "The file could not be used.",
        problems: (data && data.problems) || [],
      });
      return;
    }
    await refreshStatus();
  }

  $("start-form").addEventListener("submit", guarded(startUpload));
  $("f-file").addEventListener("change", () => {
    const file = chosenFile();
    $("drop-name").textContent = file ? file.name : NO_FILE_YET;
  });
  const drop = $("drop");
  for (const type of ["dragenter", "dragover"]) {
    drop.addEventListener(type, (ev) => { ev.preventDefault(); drop.classList.add("over"); });
  }
  for (const type of ["dragleave", "drop"]) {
    drop.addEventListener(type, (ev) => { ev.preventDefault(); drop.classList.remove("over"); });
  }
  drop.addEventListener("drop", (ev) => {
    if (ev.dataTransfer && ev.dataTransfer.files && ev.dataTransfer.files.length) {
      $("f-file").files = ev.dataTransfer.files;
      $("drop-name").textContent = ev.dataTransfer.files[0].name;
    }
  });

  // ---------- start ----------
  guarded(refreshStatus)();
})();
