/* Account mapping and statement views, served under a same-origin Content-Security-Policy.
   The token comes from the fragment and is sent as X-Review-Token; it never goes in a URL. */
"use strict";

(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const TABS = [
    ["all", "All Accounts"], ["mapped", "Mapped"], ["needs_review", "Needs Review"], ["unmapped", "Unmapped"],
  ];
  const STATUS = {
    automatic: "Automatically mapped", manual: "Manually mapped",
    needs_review: "Needs review", unmapped: "Unmapped",
  };

  // ---------- token ----------
  const token = (new URLSearchParams(location.hash.replace(/^#/, "")).get("token") || "").trim();
  if (!token) {
    $("blocker").classList.remove("hidden");
    return;
  }

  // ---------- state ----------
  const S = {
    engagement: null, rows: [], counts: {}, tab: "all", filter: "",
    focus: null, selected: new Set(), anchor: null, editing: false, view: "queue",
    options: [], choice: null, section: null, sectionChanged: false, saving: false, signed: false, progress: null,
    aiStatus: null, aiConsent: false, aiTurns: [], aiProposals: [], aiBusy: false, aiInitialPrompt: null,
  };

  // ---------- api ----------
  async function api(method, path, body, { download = false } = {}) {
    const init = { method, headers: { "X-Review-Token": token } };
    if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch("." + path, init);
    } catch (err) {
      throw new Error("the server did not answer; is auditor-ai serve still running?");
    }
    if (response.ok && download) return response;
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
  function queuePath() {
    return "/api/queue?include_dormant=" + $("include-dormant").checked;
  }

  function mappingFilter(row) {
    const state = row.mapping.state;
    return state === "automatic" || state === "manual" ? "mapped" : state;
  }

  function queueCounts(rows) {
    const counts = {};
    for (const row of rows) {
      const filter = mappingFilter(row);
      counts[filter] = (counts[filter] || 0) + 1;
    }
    return counts;
  }

  async function loadQueue() {
    const [engagement, queue] = await Promise.all([api("GET", "/api/engagement"), api("GET", queuePath())]);
    S.engagement = engagement;
    S.rows = queue.rows;
    S.counts = queueCounts(S.rows);
    S.signed = engagement.signed;
    renderHeader();
    renderProgress(engagement.mapping_progress);
    render();
  }

  function visibleRows() {
    const q = S.filter.trim().toLowerCase();
    return S.rows.filter((r) => (S.tab === "all" || mappingFilter(r) === S.tab ||
      (S.tab === "placement" && r.mapping.required && r.mapping.placement_required)) &&
      (!q || r.code.toLowerCase().includes(q) || r.name.toLowerCase().includes(q)));
  }

  function rowByCode(code) { return S.rows.find((r) => r.code === code) || null; }

  const isZero = (value) => /^-?0(\.0+)?$/.test(value);

  function moneyText(value, places = 2, parentheses = true) {
    const [whole, fraction = ""] = String(value).replace(/^-/, "").split(".");
    const digits = fraction.padEnd(places, "0");
    const formatted = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (digits ? "." + digits : "");
    return parentheses && value.startsWith("-") && !isZero(value) ? "(" + formatted + ")" : formatted;
  }

  function amountText(a) {
    const side = isZero(a.closing) ? "" : a.closing.startsWith("-") ? "Cr " : "Dr ";
    return side + moneyText(a.closing, 2, false);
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
    document.title = "Account Mapping · " + e.entity;
  }

  function statementsReady() {
    return S.progress && S.progress.complete === S.progress.required &&
      !S.progress.placement_pending && !S.progress.blocker;
  }

  function renderProgress(progress) {
    S.progress = progress;
    const { complete, required, needs_review, unmapped, blocker, accounting_warning, warnings,
      warning_accounts, placement_pending } = progress;
    $("review-placement").classList.toggle("hidden", !placement_pending);
    $("review-ai-issue").classList.toggle("hidden", !(
      blocker || accounting_warning || needs_review || unmapped || placement_pending
    ));
    if (!placement_pending && S.tab === "placement") S.tab = "all";
    const ready = statementsReady();
    const bar = $("progress-bar");
    bar.max = Math.max(1, required);
    bar.value = required ? complete : 1;
    $("progress-count").textContent = complete + " of " + required + " required accounts mapped";
    const remaining = [];
    if (needs_review) remaining.push(needs_review + " to review");
    if (unmapped) remaining.push(unmapped + " to assign");
    if (placement_pending) remaining.push(placement_pending +
      (placement_pending === 1 ? " statement placement to choose" : " statement placements to choose"));
    const message = remaining.length
      ? "To unlock both statements: " + remaining.join(" · ") + "."
      : ready ? "Both statements are ready to view." : "";
    const warningText = warnings ? warnings + " accounting " + (warnings === 1 ? "warning" : "warnings") +
      " across " + warning_accounts + (warning_accounts === 1 ? " account." : " accounts.") : "";
    const accountingText = accounting_warning ? "Accounting warning: " + accounting_warning : "";
    $("progress-message").textContent = [message, blocker, accountingText, warningText].filter(Boolean).join(" ");
    $("mapping-status").classList.toggle("has-blocker", Boolean(blocker));
    for (const id of ["nav-balance", "nav-income"]) {
      $(id).disabled = !ready;
      $(id).title = ready ? "" : $("progress-message").textContent;
    }
    if (!ready && S.view !== "queue") showQueue();
  }

  function renderTabs() {
    $("review-placement").setAttribute("aria-pressed", S.tab === "placement");
    $("tabs").innerHTML = TABS.map(([id, title]) =>
      `<button class="tab ${id === S.tab ? "active" : ""}" aria-pressed="${id === S.tab}" type="button" data-tab="${id}">${title} <b>${id === "all" ? S.rows.length : (S.counts[id] || 0)}</b></button>`).join("");
  }

  function renderStatus(visible) {
    const sel = S.selected.size ? " · " + S.selected.size + " selected" : "";
    $("sb-left").textContent = visible.length + " of " + S.rows.length + " accounts" + sel;
    $("sb-right").textContent = S.signed ? "Signed off · read only" : "";
  }

  function statusChip(mapping) {
    return `<span class="chip st-${mapping.state}">${STATUS[mapping.state]}</span>`;
  }

  function closingAmounts(r) {
    return r.amounts.map((a) => `<span class="amt"><span class="n">${esc(amountText(a))}</span><span class="ccy">${esc(a.currency)}</span></span>`).join("");
  }

  function rowHtml(r) {
    return `<div class="row ${r.code === S.focus ? "focused" : ""} ${S.selected.has(r.code) ? "selected" : ""}" data-code="${esc(r.code)}" tabindex="-1" role="row">
      <div role="cell" class="cell c"><button class="chk" type="button" aria-label="Select account ${esc(r.code)}" aria-pressed="${S.selected.has(r.code)}"></button></div>
      <div role="cell" class="cell code" title="${esc(r.code)}">${esc(r.code)}</div>
      <div role="cell" class="cell name" title="${esc(r.name)}">${esc(r.name)}</div>
      <div role="cell" class="cell r"><span class="amts">${closingAmounts(r)}</span></div>
      <div role="cell" class="cell line" title="${esc(r.mapping.category)}">${esc(r.mapping.category)}</div>
      <div role="cell" class="cell" title="${esc(r.mapping.subcategory)}">${esc(r.mapping.subcategory || "—")}</div>
      <div role="cell" class="cell status-cell">${statusChip(r.mapping)}${r.mapping.warnings.length
        ? `<span class="warning-mark" title="${esc(r.mapping.warnings.join("\n"))}" aria-label="${r.mapping.warnings.length} accounting warnings">!</span>` : ""}
        ${r.mapping.placement_required ? '<span class="placement-note">Choose statement section</span>' : ""}</div>
    </div>`;
  }

  function render() {
    renderTabs();
    const visible = visibleRows();
    if (S.focus && !visible.some((r) => r.code === S.focus)) S.focus = visible.length ? visible[0].code : null;
    if (!S.focus && visible.length) S.focus = visible[0].code;
    const rows = $("rows");
    if (visible.length) {
      rows.innerHTML = visible.map(rowHtml).join("");
      const focused = rows.querySelector(".row.focused");
      if (focused) focused.scrollIntoView({ block: "nearest" });
    } else {
      rows.innerHTML = '<div class="empty-state"><p>No accounts match this view.</p></div>';
    }
    if (S.view === "queue") renderStatus(visible);
    renderSelbar();
    if (S.view === "queue") renderPanel();
  }

  function renderSelbar() {
    $("selbar").classList.toggle("hidden", S.selected.size === 0 || S.view !== "queue");
    $("sel-count").textContent = S.selected.size;
  }

  // ---------- panel ----------
  let panelRequest = 0;
  async function renderPanel() {
    const request = ++panelRequest;
    const panel = $("panel");
    const r = S.focus ? rowByCode(S.focus) : null;
    if (!r) {
      panel.innerHTML = '<div class="p-head"><div class="p-title"><span class="nm">No account selected</span></div></div>';
      return;
    }
    let detail = { events: [], notes_count: 0 };
    try { detail = await api("GET", `/api/accounts/${encodeURIComponent(r.code)}`); } catch (err) { toast(err.message); }
    if (request !== panelRequest || S.focus !== r.code || S.view !== "queue") return;
    const sameAccount = panel.dataset.code === r.code;
    const editNote = sameAccount ? $("edit-note")?.value : undefined;
    const editSubcategory = sameAccount ? $("edit-subcategory")?.value : undefined;
    const mapping = r.mapping;
    const classification = r.classification;
    const head = `<div class="p-head">
      <div class="p-title"><span class="code">${esc(r.code)}</span><span class="nm" title="${esc(r.name)}">${esc(r.name)}</span></div>
      <div class="p-sub">${statusChip(mapping)}${closingAmounts(r)}</div>
    </div>`;
    const source = `<section class="sec"><div class="sec-h">Workbook amounts</div>
      <div class="raw">${r.amounts.map((a) => `<div class="cellrow"><span class="hdr">${esc(a.currency)}</span><span class="val">Debit ${esc(moneyText(a.debit))}</span><span class="val">Credit ${esc(moneyText(a.credit))}</span></div>`).join("")}</div>
      </section>`;
    const mappingDetails = `<section class="sec"><div class="sec-h">Mapping</div>
      <dl class="kv"><dt>Statement</dt><dd>${esc(mapping.statement || "Unassigned")}</dd>
      <dt>Category</dt><dd>${esc(mapping.category)}</dd>
      <dt>Subcategory</dt><dd>${esc(mapping.subcategory || "Unassigned")}</dd>
      ${mapping.statement === "Balance Sheet" && mapping.section ? `<dt>Section</dt><dd>${esc(mapping.section[0].toUpperCase() + mapping.section.slice(1))}</dd>` : ""}
      ${!mapping.chart_based && mapping.detailed_line ? `<dt>Statement line</dt><dd>${esc(mapping.detailed_line)}</dd>` : ""}
      ${classification.chart_code ? `<dt>Chart match</dt><dd>${esc(classification.chart_code)} · ${esc(classification.chart_name)}</dd>` : ""}</dl>
      ${mapping.detail ? `<p class="mapping-note">${esc(mapping.detail)}</p>` : ""}
      ${!mapping.chart_based && r.hard_flags ? '<p class="mapping-note">Check the classification warning before confirming.</p>' : ""}</section>`;
    const warnings = mapping.chart_based ? mapping.warnings : r.flags;
    const flags = warnings.length ? `<ul class="flist">${warnings.map((flag) =>
      `<li><span class="f"></span><span>${esc(flag.replace(/^RULE: /, ""))}</span></li>`).join("")}</ul>` : "";
    const history = `<details class="sec account-notes"><summary>Warnings and history</summary>
      ${flags}${r.rationale && (!mapping.chart_based || mapping.state === "manual") ? `<p class="reason">${esc(r.rationale)}</p>` : ""}
      ${!mapping.chart_based && r.abstain_reason ? `<p class="reason">${esc(r.abstain_reason)}</p>` : ""}
      ${detail.notes_count ? `<p class="note">${detail.notes_count} workbook import notes</p>` : ""}
      ${detail.events.length ? `<ul class="hist">${detail.events.map((e) => `<li><span class="t">${esc(e.at.replace("T", " ").slice(0, 16))}</span><span class="w">${esc(e.who)}</span><span>${esc(e.action)}${e.old_line_id || e.new_line_id ? ` · ${esc(e.old_line_id || "—")} → ${esc(e.new_line_id || "—")}` : ""}${e.note ? ` · ${esc(e.note)}` : ""}</span></li>`).join("")}</ul>` : '<div class="note">No mapping changes this session.</div>'}</details>`;
    const disabled = S.signed ? "disabled" : "";
    const foot = S.editing
      ? '<button class="btn btn-accent" type="button" data-act="save-edit">Save mapping</button><button class="btn" type="button" data-act="cancel-edit">Cancel</button><span class="hint">Saved for this company</span>'
      : `<button class="btn btn-accent" type="button" data-act="edit" ${disabled}>Edit mapping <kbd>E</kbd></button>
         ${mapping.state === "needs_review" && r.line_id && r.status !== "rejected" ? `<button class="btn" type="button" data-act="approve" ${disabled}>Confirm mapping <kbd>A</kbd></button>` : ""}
         <button class="btn" type="button" data-act="reset" ${disabled}>Reset to automatic</button>`;
    panel.dataset.code = r.code;
    panel.innerHTML = `${head}<div class="p-body">${S.editing ? editHtml(r) : mappingDetails + source + history}</div><div class="p-foot">${foot}</div>`;
    if (S.editing) {
      if (editNote !== undefined) $("edit-note").value = editNote;
      if (editSubcategory !== undefined) $("edit-subcategory").value = editSubcategory;
      const q = panel.querySelector("#pick-q");
      if (q) q.focus();
    }
  }

  function editHtml(r) {
    const opts = S.options.map((o) => {
      const chosen = o.line_id === S.choice?.line_id;
      const warning = o.violates[0];
      const current = o.line_id === r.line_id ? '<span class="tag">Current</span>' : "";
      return `<button class="popt ${chosen ? "chosen" : ""}" type="button" data-line="${esc(o.line_id)}" aria-pressed="${chosen}" title="${esc(warning || o.line_id)}"><span class="rad"></span><span>${esc(o.title)}</span>${warning ? '<span class="tag">Check classification</span>' : current}</button>`;
    }).join("");
    const chosenTitle = S.choice?.title || "None selected";
    return `<section class="sec"><div class="sec-h">Edit mapping</div>
      <div class="picker"><div class="pf"><input id="pick-q" type="search" aria-label="Search categories or lines" placeholder="Search categories or lines" autocomplete="off"></div><div class="popts">${opts || '<div class="popt faint">No category or line matches.</div>'}</div></div>
      <div id="edit-placement">${placementHtml()}</div>
      <label class="lbl" for="edit-subcategory">Subcategory</label>
      <input id="edit-subcategory" type="text" value="${esc(r.mapping.subcategory || "")}" maxlength="512" placeholder="Use the chart description" autocomplete="off">
      <label class="lbl" for="edit-note">Reason for change (required)</label>
      <textarea id="edit-note" class="textarea" maxlength="500" placeholder="Add a note for the next review."></textarea>
      <div class="change">Selected <b id="edit-chosen">${esc(chosenTitle)}</b></div></section>`;
  }

  function placementHtml() {
    const sections = S.choice?.sections;
    if (!sections?.length) return "";
    const options = sections.map((section) => `<option value="${section}" ${S.section === section ? "selected" : ""}>
      ${section[0].toUpperCase() + section.slice(1)}</option>`).join("");
    return `<label class="lbl" for="edit-section">Statement section</label>
      <select id="edit-section"><option value="">Choose a section</option>${options}</select>`;
  }

  function selectEditOption(option, row) {
    S.choice = option;
    S.sectionChanged = false;
    const currentSection = option?.line_id === row.mapping.category_id ? row.mapping.section : null;
    S.section = currentSection || option?.default_section || null;
  }

  let linesSeq = 0;
  async function fetchLines(code, q) {
    // Searches overlap while the reviewer types; only the newest reply may be shown.
    const seq = ++linesSeq;
    const options = await api("GET", `/api/accounts/${encodeURIComponent(code)}/lines?include_categories=true&q=${encodeURIComponent(q || "")}`);
    return seq === linesSeq ? options : null;
  }

  async function openEdit(q) {
    const r = rowByCode(S.focus);
    if (!r || S.signed) return;
    const options = await fetchLines(r.code, q);
    if (options === null || S.focus !== r.code || S.view !== "queue") return;
    S.options = options;
    const keepLine = !r.mapping.chart_based || r.mapping.state === "manual";
    const current = (keepLine && r.line_id) || r.mapping.category_id;
    selectEditOption(options.find((option) => option.line_id === current), r);
    S.editing = true;
    await renderPanel();
    if ($("pick-q")) { $("pick-q").value = q || ""; $("pick-q").focus(); }
  }

  function closeEdit() {
    S.editing = false; S.options = []; S.choice = null; S.section = null;
    renderPanel();
  }

  function rerenderEdit(focusNote) {
    for (const option of $("panel").querySelectorAll("[data-line]")) {
      const selected = option.dataset.line === S.choice?.line_id;
      option.classList.toggle("chosen", selected);
      option.setAttribute("aria-pressed", selected);
    }
    const target = $("edit-chosen");
    if (target) {
      target.textContent = S.choice?.title || "None selected";
    }
    $("edit-placement").innerHTML = placementHtml();
    if (focusNote) ($("edit-section") || $("edit-note"))?.focus();
  }

  // ---------- decisions ----------
  async function decide(code, action, extra) {
    const body = Object.assign({ action }, extra || {});
    const reply = await api("POST", `/api/accounts/${encodeURIComponent(code)}/decision`, body);
    S.rows = S.rows.map((r) => (r.code === code ? reply.row : r));
    S.counts = queueCounts(S.rows);
    renderProgress(reply.mapping_progress);
    const messages = { approve: "Mapping confirmed", correct: "Mapping saved", reset: "Automatic mapping restored" };
    if (messages[action]) toast(messages[action], true);
    if (reply.warnings?.length) toast(reply.warnings.join(" · "));
    await refreshView();
  }

  async function act(action) {
    const r = rowByCode(S.focus);
    if (!r) return;
    if (S.editing || S.signed) return;
    if (action === "approve" && (r.mapping.state !== "needs_review" || !r.line_id || r.status === "rejected")) return;
    if (action === "skip") { moveFocus(1, false); return render(); }
    await decide(r.code, action);
    moveFocus(1, false);
    render();
  }

  async function saveEdit() {
    if (!S.editing || S.saving) return;
    const r = rowByCode(S.focus);
    const note = ($("edit-note") ? $("edit-note").value : "").trim();
    const subcategory = $("edit-subcategory")?.value.trim() || null;
    if (!r || !S.choice) { toast("Choose a category or line first."); return; }
    if (S.choice.sections.length && !S.section) {
      toast("Choose a statement section.");
      $("edit-section").focus();
      return;
    }
    if (!note) { toast("Enter a reason for this change."); $("edit-note").focus(); return; }
    S.saving = true;
    try {
      // Leave an inferred section automatic unless the auditor explicitly picks a section.
      const section = S.sectionChanged || S.section !== S.choice.default_section ? S.section : null;
      await decide(r.code, "correct", { line_id: S.choice.line_id, subcategory, section, note });
      S.editing = false; S.options = []; S.choice = null; S.section = null;
      if (S.focus === r.code && S.view === "queue") moveFocus(1, false);
      render();
    } finally {
      S.saving = false;
    }
  }

  async function bulk() {
    if (S.signed) return;
    const codes = [...S.selected].filter((c) => {
      const row = rowByCode(c);
      return row?.mapping.state === "needs_review" && row.line_id && row.status !== "rejected";
    });
    if (!codes.length) { toast("Select mappings that are ready to confirm."); return; }
    const reply = await api("POST", "/api/decisions/bulk", { codes, action: "approve" });
    S.selected.clear();
    const queue = await api("GET", queuePath());
    S.rows = queue.rows;
    S.counts = queueCounts(S.rows);
    renderProgress(reply.mapping_progress);
    toast(reply.applied + " mappings confirmed", true);
    render();
    await refreshView();
  }

  async function copyTsv() {
    // Preserve the three-column TSV used by account review.
    const lines = [...S.selected].map(rowByCode).filter(Boolean)
      .map((r) => [r.code, r.name, r.mapping.detailed_line || r.mapping.category].join("\t"));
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

  // ---------- statement views ----------
  function setView(view) {
    S.view = view;
    document.body.classList.toggle("statement-open", view === "balance" || view === "income");
    document.body.classList.toggle("ai-open", view === "ai");
    for (const tab of ["queue", "balance", "income", "ai"]) {
      const button = $("nav-" + tab);
      button.classList.toggle("active", view === tab);
      if (view === tab) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    }
    $("queue-view").classList.toggle("hidden", view !== "queue");
    $("panel").classList.toggle("hidden", view !== "queue");
    $("statement-view").classList.toggle("hidden", view !== "balance" && view !== "income");
    $("ai-view").classList.toggle("hidden", view !== "ai");
    renderSelbar();
  }

  function showQueue() {
    setView("queue");
    render();
  }

  function issuePrompt() {
    const progress = S.progress || {};
    const issues = [progress.blocker, progress.accounting_warning].filter(Boolean);
    const placement = S.rows.filter((row) => row.mapping.placement_required)
      .map((row) => `${row.code} (${row.name})`);
    if (placement.length) issues.push("Statement section is still needed for: " + placement.join(", "));
    if (progress.needs_review) issues.push(`${progress.needs_review} accounts need mapping review`);
    if (progress.unmapped) issues.push(`${progress.unmapped} accounts are unmapped`);
    return "Help me understand and resolve the current statement issue. The app reports: " +
      (issues.join("; ") || "Review the current workbook warnings") +
      ". Ask me the specific accountant question needed. If my answer supports a category or statement-section mapping, show a proposed change for me to apply. Do not change any mapping or accounting treatment without my confirmation.";
  }

  async function showAI(prompt = null) {
    if (prompt) S.aiInitialPrompt = prompt;
    setView("ai");
    if (!S.aiStatus) {
      $("ai-config-message").textContent = "Checking Claude setup…";
      try { S.aiStatus = await api("GET", "/api/ai-review/status"); }
      catch (error) { S.aiStatus = { available: false, model: "Claude", message: error.message, context_scope: "" }; }
    }
    renderAI();
    if (S.aiConsent && S.aiInitialPrompt) {
      const initial = S.aiInitialPrompt;
      S.aiInitialPrompt = null;
      await sendAI(initial);
    }
  }

  function renderAI() {
    if (!S.aiStatus) return;
    $("ai-model").textContent = S.aiStatus.model.replace(/-([0-9]+)-([0-9]+)/, " $1.$2").replace(/^claude-/, "Claude ");
    $("ai-config-message").textContent = "No workbook details are sent just by opening this tab." +
      (S.aiStatus.available ? "" : " Claude setup: " + S.aiStatus.message);
    $("ai-scope").textContent = S.aiStatus.context_scope;
    $("ai-disclosure").classList.toggle("hidden", S.aiConsent);
    $("ai-chat").classList.toggle("hidden", !S.aiConsent);
    $("ai-consent").disabled = !S.aiStatus.available || S.aiBusy;
    $("ai-start").disabled = !S.aiStatus.available || !$("ai-consent").checked || S.aiBusy;
    $("ai-send").disabled = S.aiBusy;
    $("ai-check-issues").disabled = S.aiBusy;
    $("ai-message").disabled = S.aiBusy;
    const messages = $("ai-messages");
    messages.innerHTML = S.aiTurns.map((turn) => `
      <div class="ai-turn ${turn.role === "user" ? "ai-turn--user" : ""}">
        <span class="ai-turn-label">${turn.role === "user" ? "You" : "AI Review"}</span>
        <p class="ai-turn-text">${esc(turn.text)}</p>
        ${turn.questions?.length ? `<ul class="ai-questions">${turn.questions.map((q) => `<li>${esc(q)}</li>`).join("")}</ul>` : ""}
      </div>`).join("");
    if (S.aiBusy) {
      const pending = document.createElement("div");
      pending.className = "ai-turn ai-turn--waiting";
      pending.textContent = "Thinking…";
      messages.append(pending);
    }
    messages.scrollTop = messages.scrollHeight;
    $("ai-proposals").innerHTML = S.aiProposals.map((p) => `
      <div class="ai-proposal"><div class="ai-proposal-copy">
        <strong>${esc(p.account_code)} · ${esc(p.account_name)}</strong>
        <p>${esc(p.category)}${p.section ? ` · ${esc(p.section)}` : ""}${p.subcategory ? ` · ${esc(p.subcategory)}` : ""}</p>
        <p>${esc(p.reason)}</p></div>
        <button class="btn btn-accent" type="button" data-ai-proposal="${esc(p.proposal_id)}">Apply suggestion</button>
      </div>`).join("");
  }

  async function sendAI(message) {
    const text = message.trim();
    if (!text || S.aiBusy || !S.aiConsent) return;
    S.aiTurns.push({ role: "user", text });
    S.aiBusy = true;
    renderAI();
    try {
      const reply = await api("POST", "/api/ai-review/chat", { consent: true, message: text });
      S.aiTurns.push({ role: "assistant", text: reply.answer, questions: reply.follow_up_questions });
      S.aiProposals = reply.mapping_proposals || [];
    } finally {
      S.aiBusy = false;
      renderAI();
    }
  }

  async function applyAIProposal(proposalId) {
    const applied = await api("POST", "/api/ai-review/apply/" + encodeURIComponent(proposalId));
    const code = applied.row.code;
    S.aiProposals = S.aiProposals.filter((p) => p.proposal_id !== proposalId);
    S.aiTurns.push({
      role: "assistant",
      text: `Applied the mapping for ${code}. It is saved in this company's mapping history, and statement totals have been recalculated.`,
    });
    await loadQueue();
    toast(`Mapping updated for ${code}`, true);
    renderAI();
  }

  let statementRequest = 0;
  async function showStatement(view) {
    if (!statementsReady()) return;
    const request = ++statementRequest;
    setView(view);
    $("statement-view").textContent = "Loading statement…";
    try {
      const data = await api("GET", "/api/statements");
      if (request !== statementRequest || S.view !== view) return;
      renderStatement(data, view);
    } catch (error) {
      if (request !== statementRequest || S.view !== view) return;
      await loadQueue();
      if (statementsReady()) $("statement-view").textContent = "The statement could not be loaded. Select the tab to try again.";
      throw error;
    }
  }

  function renderStatement(data, view) {
    const title = view === "balance" ? "Balance Sheet" : "Income Statement";
    const value = (amount) => esc(moneyText(amount, data.decimal_places));
    const total = (label, figure, id, emphasis = false) =>
      `<div id="${id}" class="statement-total ${emphasis ? "emphasis" : ""}"><span>${label}</span><strong class="n">${value(figure.amount)}</strong></div>`;
    const accountRows = (accounts) => `<div class="statement-accounts"><table>
      <thead><tr><th scope="col">Code</th><th scope="col">Account</th><th scope="col">Balance</th></tr></thead>
      <tbody>${accounts.map((account) => `<tr><td>${esc(account.code)}</td><td>${esc(account.name)}</td><td class="n">${value(account.amount)}</td></tr>`).join("")}</tbody>
      </table></div>`;
    const groups = (section) => data.groups.filter((group) => group.section === section).map((group) => `
      <details class="statement-group" data-group="${esc(group.id)}">
        <summary><span>${esc(group.title)}</span><strong class="n">${value(group.amount)}</strong></summary>
        ${group.subcategories.map((subcategory) => `<details class="statement-subcategory">
          <summary><span>${esc(subcategory.title)}</span><strong class="n">${value(subcategory.amount)}</strong></summary>
          ${accountRows(subcategory.accounts)}
        </details>`).join("")}
      </details>`).join("");
    const result = data.groups.some((group) => group.section === "income" || group.section === "expenses")
      ? total("Current-year result", data.profit, "current-year-result") : "";
    const balanced = isZero(data.reconciliation.amount);
    const reconciliation = `<div id="reconciliation" role="status" class="statement-reconciliation ${balanced ? "balanced" : "out-of-balance"}">
      <span><strong>${balanced ? "Balanced" : "Out of balance"}</strong> · Reconciliation difference</span>
      <strong class="n">${value(data.reconciliation.amount)}</strong>
    </div>`;
    const accountingWarning = data.accounting_warning
      ? `<div class="statement-accounting-warning" role="note"><strong>Accounting warning</strong><p>${esc(data.accounting_warning)}</p><button class="btn" type="button" id="statement-ai-help">Ask AI Review</button></div>`
      : "";
    const balance = `
      <section class="statement-section"><h2>Assets</h2>
        ${groups("assets")}${total("Total assets", data.total_assets, "total-assets", true)}
      </section>
      <section class="statement-section"><h2>Liabilities</h2>
        ${groups("liabilities")}${total("Total liabilities", data.total_liabilities, "total-liabilities")}
        <h2>Equity</h2>
        ${groups("equity")}${result}${total("Total equity", data.total_equity, "total-equity")}
        ${total("Total liabilities and equity", data.total_liabilities_and_equity, "total-liabilities-equity", true)}
      </section>${accountingWarning}${reconciliation}`;
    const profitLabel = data.profit.amount.startsWith("-") && !isZero(data.profit.amount) ? "Net loss" : "Net profit";
    const incomeGroups = groups("income") + groups("expenses");
    const income = `${accountingWarning}<section class="statement-section" aria-label="Income statement totals">
      ${incomeGroups || '<p class="note">No revenue or expense accounts have a mapped closing balance.</p>'}
      ${total(profitLabel, data.profit, "net-result", true)}
    </section>`;
    const e = S.engagement;
    const period = view === "balance" ? "As of " + e.period_end : e.period_start + " to " + e.period_end;
    $("statement-view").innerHTML = `<article class="statement">
      <header class="statement-header"><div><p>${esc(e.entity)}</p><h1>${title}</h1>
        <p>${esc(period)} <span class="statement-currency">${esc(data.currency)}</span></p></div>
        <button id="export-statements" class="btn btn-accent" type="button">Export to Excel</button>
      </header>
      ${view === "balance" ? balance : income}
    </article>`;
    $("sb-left").textContent = title;
  }

  async function refreshView() {
    if (S.view === "balance" || S.view === "income") await showStatement(S.view);
  }

  async function downloadStatements(button) {
    button.disabled = true;
    try {
      const response = await api("GET", "/api/statements/export", undefined, { download: true });
      const file = response.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/)?.[1];
      const url = URL.createObjectURL(await response.blob());
      const link = document.createElement("a");
      link.href = url;
      link.download = file || "Financial statements.xlsx";
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } finally {
      button.disabled = false;
    }
  }

  // ---------- events ----------
  document.addEventListener("click", guarded(async (ev) => {
    const t = ev.target.closest("button:not(.chk), .row");
    if (!t) return;
    if (t.id === "nav-queue") return showQueue();
    if (t.id === "nav-balance") return showStatement("balance");
    if (t.id === "nav-income") return showStatement("income");
    if (t.id === "nav-ai") return showAI();
    if (t.id === "review-ai-issue" || t.id === "statement-ai-help") return showAI(issuePrompt());
    if (t.id === "ai-start") {
      if (!$("ai-consent").checked || !S.aiStatus?.available) return;
      S.aiConsent = true;
      renderAI();
      const initial = S.aiInitialPrompt || "Review this workbook. Summarize the most important findings and ask me what context is missing.";
      S.aiInitialPrompt = null;
      return sendAI(initial);
    }
    if (t.id === "ai-check-issues") {
      return sendAI(
        "Review this workbook for possible issues with the account mappings, unusual balances, " +
        "and statement checks. Prioritize the findings, cite the account codes or totals that " +
        "support them, and tell me what to verify. Distinguish confirmed issues from possibilities."
      );
    }
    if (t.dataset.aiProposal) return applyAIProposal(t.dataset.aiProposal);
    if (t.id === "export-statements") return downloadStatements(t);
    if (t.id === "sel-approve") return bulk();
    if (t.id === "sel-copy") return copyTsv();
    if (t.id === "sel-clear") { S.selected.clear(); S.anchor = null; return render(); }
    if (t.dataset.tab) {
      S.tab = t.dataset.tab;
      S.focus = null; S.selected.clear(); S.anchor = null; S.editing = false;
      if (S.tab === "placement") { S.filter = ""; $("filter").value = ""; }
      return render();
    }
    if (t.dataset.line) {
      if (t.dataset.line !== S.choice?.line_id) {
        selectEditOption(S.options.find((option) => option.line_id === t.dataset.line), rowByCode(S.focus));
      }
      return rerenderEdit(true);
    }
    if (t.dataset.act) {
      const act_ = t.dataset.act;
      if (act_ === "edit") return openEdit("");
      if (act_ === "cancel-edit") return closeEdit();
      if (act_ === "save-edit") return saveEdit();
      return act(act_);
    }
    if (t.classList.contains("row")) {
      const code = t.dataset.code;
      if (S.focus !== code) S.editing = false;
      if (ev.shiftKey) { S.anchor = S.anchor || S.focus; S.focus = code; moveFocus(0, true); }
      else if (ev.ctrlKey || ev.metaKey) { if (S.selected.has(code)) S.selected.delete(code); else S.selected.add(code); S.focus = code; }
      else if (ev.target.closest(".chk")) { if (S.selected.has(code)) S.selected.delete(code); else S.selected.add(code); S.anchor = code; }
      else { S.focus = code; S.editing = false; }
      render();
    }
  }));

  $("include-dormant").addEventListener("change", guarded(async () => {
    S.selected.clear(); S.anchor = null; S.editing = false;
    await loadQueue();
  }));

  $("filter").addEventListener("input", (ev) => { S.filter = ev.target.value; S.selected.clear(); S.editing = false; S.anchor = null; render(); });

  $("ai-consent").addEventListener("change", () => renderAI());
  $("ai-form").addEventListener("submit", guarded(async (ev) => {
    ev.preventDefault();
    const input = $("ai-message");
    const text = input.value;
    if (!text.trim() || S.aiBusy || !S.aiConsent) return;
    await sendAI(text);
    input.value = "";
  }));

  document.addEventListener("change", (ev) => {
    if (ev.target.id === "edit-section") {
      S.section = ev.target.value || null;
      S.sectionChanged = true;
    }
  });

  document.addEventListener("input", guarded(async (ev) => {
    if (ev.target.id === "pick-q") {
      const q = ev.target.value;
      const code = S.focus;
      const options = await fetchLines(code, q);
      if (options === null || !S.editing || S.focus !== code) return;
      S.options = options;
      await renderPanel();
      const input = $("pick-q");
      if (input) { input.value = q; input.focus(); input.setSelectionRange(q.length, q.length); }
    }
  }));

  document.addEventListener("keydown", guarded(async (ev) => {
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
        const i = S.options.findIndex((o) => o.line_id === S.choice?.line_id);
        const j = Math.min(S.options.length - 1, Math.max(0, i + (ev.key === "ArrowDown" ? 1 : -1)));
        if (S.options[j]) { selectEditOption(S.options[j], rowByCode(S.focus)); rerenderEdit(false); }
      }
      if (ev.target.id === "edit-note" && ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); return saveEdit(); }
      return;
    }
    if (S.view !== "queue" || S.editing) return;
    if (ev.key === "/") { ev.preventDefault(); return $("filter").focus(); }
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault();
      if (!ev.shiftKey) S.anchor = null;
      moveFocus(ev.key === "ArrowDown" ? 1 : -1, ev.shiftKey);
      return render();
    }
    const k = ev.key.toLowerCase();
    if (k === "a") return S.selected.size ? bulk() : act("approve");
    if (k === "s") return act("skip");
    if (k === "e") { ev.preventDefault(); return openEdit(""); }
    if (k === "c" && (ev.ctrlKey || ev.metaKey) && S.selected.size) { ev.preventDefault(); return copyTsv(); }
  }));

  // ---------- start ----------
  guarded(loadQueue)();
})();
