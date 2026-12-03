/* The review page. Plain JavaScript, no framework, no build step, no external URL.
   Works under Content-Security-Policy "default-src 'self'": no inline script, no inline
   style attribute (widths are set through the CSSOM), no inline event handler.
   The key comes from the fragment and is sent as X-Review-Token; it never goes in a URL.
   Every word on screen follows the UI rules in CLAUDE.md: accounting words, a reason per
   account, errors that say what happened and what to do. The raw score and the raw flags
   stay in the API; the page shows the words the server derived. */
"use strict";

(function () {
  const $ = (id) => document.getElementById(id);
  const esc = (s) => String(s == null ? "" : s)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

  // One entry per tab: which statuses it shows. "To check" holds both waiting statuses.
  const TABS = [
    { id: "check", label: "To check", statuses: ["needs_review", "proposed"] },
    { id: "auto", label: "Accepted automatically", statuses: ["auto_passed"] },
    { id: "approved", label: "Approved", statuses: ["approved"] },
    { id: "rejected", label: "Rejected", statuses: ["rejected"] },
    { id: "none", label: "No suggestion yet", statuses: ["unproposed"] },
    null,
    { id: "all", label: "All", statuses: null },
    // Accounts with a zero balance, set aside: a read-only list, shown only when there are some.
    { id: "zero", label: "Zero balance", statuses: [], aside: true },
  ];
  const STATUS_WORDS = {
    needs_review: "To check", proposed: "To check", auto_passed: "Accepted automatically",
    approved: "Approved", rejected: "Rejected", unproposed: "No suggestion yet",
  };
  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December"];
  const STARTERS = ["What changed most since the last signed period?",
    "Which balances look unusual, and what should be checked?", "Which checks are not OK yet?"];
  const EXPLANATION_HEADINGS = { ai: "AI's explanation", last: "Last year", note: "Note" };
  const CONNECTION_LOST = "This window has lost its connection to the review. If the review was closed, " +
    "decisions not yet signed off are lost. Press Retry to reconnect.";
  const CONNECTION_SAVED = "This window has lost its connection to the review. Your decisions are saved. " +
    "Press Retry to reconnect.";
  const RESTARTED = "This window is no longer connected to the review. Close it and open the review " +
    "again from its desktop shortcut.";
  const QUEUE_GUIDE = "Check each account's statement line: approve what is right, change what is not.";
  const IMPORT_GUIDE = "Import this period's trial balance: choose the file your accounting program exported, then check it.";
  // An engagement with no trial balance yet: what each other section says, with one button to Data.
  const NEEDS_IMPORT = {
    "nav-overview": ["Overview", "Import the trial balance first. The overview of this engagement is shown once its accounts are read."],
    "nav-issues": ["Issues", "Import the trial balance first. The checks before sign-off are run on its accounts."],
    "nav-ask": ["Queries", "Import the trial balance first. Questions are answered from its figures."],
    "nav-release": ["Financial statements", "Import the trial balance first. The statements are built from its accounts."],
  };

  // ---------- key ----------
  // The key comes in the address fragment. It is kept for this tab only, so a page opened again
  // without the fragment (the address typed over, a bookmark) still works; a key in the fragment
  // always wins over a kept one, and a tab with neither shows the blocker.
  const KEY_NAME = "auditor-ai-run-key";
  function keptKey() {
    try { return (sessionStorage.getItem(KEY_NAME) || "").trim(); } catch (err) { return ""; }
  }
  function keepKey(value) {
    try { sessionStorage.setItem(KEY_NAME, value); return true; } catch (err) { return false; }
  }
  const fragmentKey = (new URLSearchParams(location.hash.replace(/^#/, "")).get("token") || "").trim();
  const token = fragmentKey || keptKey();
  // The fragment leaves the address only once the key is kept, or a reload would lose it.
  if (fragmentKey && keepKey(fragmentKey)) {
    try { history.replaceState(null, "", location.pathname + location.search); } catch (err) { /* keep the address as it is */ }
  }
  if (!token) {
    $("blocker").classList.remove("hidden");
    return;
  }

  // ---------- state ----------
  const S = {
    ready: false, engagement: null, rows: [], counts: {}, tab: "check", filter: "",
    focus: null, selected: new Set(), anchor: null, editing: false, view: "queue",
    options: [], chosen: null, release: null, signed: false, saved: null, notice: "", clients: [],
    answers: [], asking: null, record: null, importing: null, setAside: [],
    home: { clients: [], folder: "" }, openClient: null, open: null, preparedBy: "",
  };

  // ---------- api ----------
  function serverGone() {
    // A review opened from the start screen is saved after every decision; one started with the
    // file on the command line is not, and the banner must not promise what is not true.
    if (S.engagement && S.engagement.saved_as_you_go) showOffline(CONNECTION_SAVED, true);
    else showOffline(CONNECTION_LOST, true);
    return new Error("Connection lost.");
  }

  function showOffline(text, retry) {
    $("offline-text").textContent = text;
    $("offline-retry").classList.toggle("hidden", !retry);
    $("offline").classList.remove("hidden");
  }

  function hideOffline() {
    $("offline").classList.add("hidden");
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
    hideOffline();
    const text = await response.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch (err) { data = null; }
    if (response.status === 401) {
      showOffline(RESTARTED, false);
      throw new Error(RESTARTED);
    }
    if (!response.ok) {
      const message = data && data.message ? data.message : "That could not be done. Nothing was changed. Reload the page and try again.";
      const error = new Error(message);
      // The decision counts but could not be written to the disk: the list must show it.
      if (data) error.kept = data.kept === true;
      throw error;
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
      try { await fn(...args); } catch (err) {
        toast(err.message || String(err));
        if (err.kept) await loadQueue();
      }
    };
  }

  // ---------- data ----------
  async function loadQueue() {
    const [engagement, queue] = await Promise.all([api("GET", "/api/engagement"), api("GET", "/api/queue")]);
    S.engagement = engagement;
    S.counts = engagement.counts;
    S.rows = queue.rows;
    S.signed = engagement.signed;
    // The zero-balance accounts never change: read once, only when there are some.
    S.setAside = engagement.set_aside_count ? (await api("GET", "/api/set-aside")).rows : [];
    if (!S.setAside.length && S.tab === "zero") S.tab = "check";
    renderHeader();
    render();
  }

  function tabStatuses(tabId) {
    const tab = TABS.find((t) => t && t.id === tabId);
    return tab ? tab.statuses : null;
  }

  function groupRows(rows) {
    // The pinned accounts first (each needs its own decision), then one group per statement
    // line in the taxonomy's order; a group holds the accounts the page may approve together.
    const pinned = rows.filter((r) => r.pinned);
    const groups = [];
    const byLine = new Map();
    for (const r of rows.filter((r) => !r.pinned)) {
      if (!byLine.has(r.line_id)) {
        byLine.set(r.line_id, { line_id: r.line_id, title: r.line_title, order: r.line_order, rows: [] });
        groups.push(byLine.get(r.line_id));
      }
      byLine.get(r.line_id).rows.push(r);
    }
    groups.sort((a, b) => (a.order - b.order) || a.title.localeCompare(b.title));
    for (const g of groups) g.rows.sort((a, b) => a.code.localeCompare(b.code));
    return { pinned, groups };
  }

  function visibleRows() {
    const q = S.filter.trim().toLowerCase();
    const statuses = tabStatuses(S.tab);
    const rows = S.rows.filter((r) => (statuses === null || statuses.includes(r.status)) &&
      (!q || r.code.toLowerCase().includes(q) || r.name.toLowerCase().includes(q)));
    if (S.tab !== "check") return rows;
    const { pinned, groups } = groupRows(rows);
    return pinned.concat(...groups.map((g) => g.rows)); // the order the grid shows
  }

  function rowByCode(code) { return S.rows.find((r) => r.code === code) || null; }

  function amountText(a) {
    const zero = (s) => /^-?0(\.0+)?$/.test(s);
    if (!zero(a.debit) && zero(a.credit)) return `Dr ${a.debit}`;
    if (zero(a.debit) && !zero(a.credit)) return `Cr ${a.credit}`;
    return `Dr ${a.debit} / Cr ${a.credit}`;
  }

  function certaintyHtml(r) {
    if (r.certainty === null) return "";
    const cls = r.certainty === "Sure" ? "sure" : r.certainty === "Fairly sure" ? "fairly" : "unsure";
    return `<span class="cert ${cls}"><i></i>${esc(r.certainty)}</span>`;
  }

  // ---------- header, tabs, status bar ----------
  function renderHeader() {
    const e = S.engagement;
    $("eng-entity").textContent = e.entity;
    $("eng-period").textContent = `${e.period_start} to ${e.period_end}`;
    $("eng-ccy").innerHTML = e.currencies.map((c) => `<span>${esc(c)}</span>`).join("");
    $("eng-file").textContent = e.file_name;
    $("reviewer").textContent = e.reviewer;
    $("avatar").textContent = initials(e.reviewer);
    document.title = `Review: ${e.entity}`;
    $("ai-banner").innerHTML = aiBannerHtml(e);
    $("ai-banner").classList.toggle("hidden", !e.ai_message);
    $("set-aside-note").textContent = e.set_aside_note || "";
    $("set-aside-note").classList.toggle("hidden", !e.set_aside_note);
    // Before the sign-off, an engagement opened from Home can take another file.
    $("tb-replace").classList.toggle("hidden", e.signed || !e.saved_as_you_go);
  }

  function initials(name) {
    return name.split(/\s+/).map((w) => w[0] || "").join("").slice(0, 2).toUpperCase() || "?";
  }

  function showEngagement() {
    // An open engagement with no trial balance yet: the navy workspace, in Data, where the
    // file is imported. The client comes from the engagement, entered once; the period is
    // not set until the file is imported.
    const e = S.open;
    S.ready = false;
    showScreen(null);
    $("eng-entity").textContent = e.entity;
    $("eng-period").textContent = periodWords(e);
    $("eng-ccy").innerHTML = e.currency ? `<span>${esc(e.currency)}</span>` : ""; // read at the import
    $("eng-file").textContent = "";
    $("reviewer").textContent = e.prepared_by;
    $("avatar").textContent = initials(e.prepared_by);
    document.title = `Review: ${e.entity}`;
    openView("import");
    markNav("nav-queue");
    $("guide").textContent = IMPORT_GUIDE;
    $("nav-badge").classList.add("hidden"); // nothing to check before a file is imported
    $("sb-left").textContent = "No trial balance imported yet";
    $("sb-right").textContent = "";
  }

  function showNeedsImport(navId) {
    // A section of an engagement with no trial balance: one sentence and the way to Data.
    // No empty table and no error.
    const [title, text] = NEEDS_IMPORT[navId];
    openView("empty");
    markNav(navId);
    $("empty-title").textContent = title;
    $("empty-text").textContent = text;
    $("guide").textContent = "Nothing to show here yet: this engagement has no trial balance.";
  }

  function showFileBox() {
    // Back to where the file is chosen: the Data section of the open engagement.
    if (S.open) return showEngagement();
    return showHome();
  }

  function aiBannerHtml(e) {
    // The AI gave no answer for some accounts: say so, with the one action (Try again asks
    // only about those accounts). A plain button: the panel beside it holds the primary one.
    if (!e.ai_message) return "";
    return `<span>${esc(e.ai_message)}</span><button class="btn" id="ai-retry" type="button">Try again</button>`;
  }

  function tabCount(tab) {
    const total = Object.values(S.counts).reduce((a, b) => a + b, 0);
    if (tab.aside) return S.setAside.length;
    if (tab.statuses === null) return total;
    return tab.statuses.reduce((n, s) => n + (S.counts[s] || 0), 0);
  }

  function renderTabs() {
    $("tabs").innerHTML = TABS.filter((t) => !(t && t.aside && !S.setAside.length)).map((t) => t === null ? '<span class="tab-sep"></span>' :
      `<button class="tab ${t.id === S.tab ? "active" : ""}" type="button" data-tab="${t.id}">${esc(t.label)} <b>${tabCount(t)}</b></button>`).join("");
    // The count beside "Accounts" is what is still to check, redrawn with every change.
    const waiting = (S.counts.needs_review || 0) + (S.counts.proposed || 0);
    $("nav-badge").textContent = waiting;
    $("nav-badge").classList.toggle("hidden", waiting === 0);
  }

  function renderStatus(visible) {
    const sel = S.selected.size ? ` · ${S.selected.size} selected` : "";
    const total = Object.values(S.counts).reduce((a, b) => a + b, 0);
    $("sb-left").textContent = `${visible.length} of ${total} account${total === 1 ? "" : "s"} shown${sel}`;
    const c = S.counts;
    $("sb-right").textContent = S.signed ? "Signed off" :
      `${c.auto_passed || 0} accepted automatically · ${c.approved || 0} approved · ${c.unproposed || 0} with no suggestion yet`;
  }

  // ---------- grid ----------
  function rowHtml(r) {
    const amounts = r.amounts.map((a) => `<span class="amt"><span class="n">${esc(amountText(a))}</span><span class="ccy">${esc(a.currency)}</span></span>`).join("");
    // For a client signed off before: a line that changed is a reason to look; one that is
    // the same is not, and is said in the detail panel only.
    const mark = r.period_mark === "Changed since last period" ? [`<span class="why changed">${esc(r.period_mark)}</span>`] : [];
    const why = mark.concat(r.reasons.map((t) => `<span class="why ${t.startsWith("Breaks a rule") ? "hard" : ""}">${esc(t)}</span>`)).join('<span class="sep">·</span>');
    return `<div class="row ${r.code === S.focus ? "focused" : ""} ${S.selected.has(r.code) ? "selected" : ""}" data-code="${esc(r.code)}" tabindex="-1">
      <div class="cell c"><span class="chk"></span></div>
      <div class="cell code">${esc(r.code)}</div>
      <div class="cell name" title="${esc(r.name)}">${esc(r.name)}</div>
      <div class="cell r"><span class="amts">${amounts}</span></div>
      <div class="cell line ${r.line_title === null ? "faint" : ""}" title="${esc(r.line_title || "")}">${r.line_title === null ? "No suggestion yet" : esc(r.line_title)}</div>
      <div class="cell whys" title="${esc((mark.length ? [r.period_mark] : []).concat(r.reasons).join("; "))}">${why}</div>
    </div>`;
  }

  function zeroRowsHtml(list) {
    // The accounts set aside, read-only: no checkbox, nothing to click, one string built at once
    // (a trial balance of thousands of accounts must not freeze the page).
    const parts = new Array(list.length);
    for (let i = 0; i < list.length; i++) {
      const r = list[i];
      const amounts = r.amounts.map((a) => `<span class="amt"><span class="n">${esc(amountText(a))}</span><span class="ccy">${esc(a.currency)}</span></span>`).join("");
      parts[i] = `<div class="zrow" data-code="${esc(r.code)}"><div class="cell c"></div><div class="cell code">${esc(r.code)}</div>` +
        `<div class="cell name" title="${esc(r.name)}">${esc(r.name)}</div><div class="cell r"><span class="amts">${amounts}</span></div>` +
        `<div class="cell line faint">Not needed</div><div class="cell whys"><span class="why">${esc(r.reason)}</span></div></div>`;
    }
    return parts.join("");
  }

  function renderZero() {
    // The Zero balance tab: the same columns, read-only. The filter still finds an account.
    const q = S.filter.trim().toLowerCase();
    const list = S.setAside.filter((r) => !q || r.code.toLowerCase().includes(q) || r.name.toLowerCase().includes(q));
    S.focus = null;
    S.selected.clear();
    $("rows").innerHTML = list.length ? zeroRowsHtml(list)
      : `<div class="empty-state"><div class="card"><h2>No account matches what you typed.</h2></div></div>`;
    $("select-all").classList.remove("on");
    $("sb-left").textContent = `${list.length} of ${S.setAside.length} account${S.setAside.length === 1 ? "" : "s"} shown`;
    $("sb-right").textContent = "Set aside: they change no figure";
    renderSelbar();
    renderPanel();
  }

  function groupedHtml(visible) {
    const { pinned, groups } = groupRows(visible);
    let html = "";
    if (pinned.length) {
      html += `<div class="ghdr pinned-h"><span class="t">Check these one by one</span><span class="n">${pinned.length}</span></div>`;
      html += pinned.map(rowHtml).join("");
    }
    for (const g of groups) {
      const n = g.rows.length;
      const approve = S.signed ? "" : `<button class="btn btn-sm" type="button" data-group="${esc(g.line_id)}" data-title="${esc(g.title)}">Approve group (${n})</button>`;
      html += `<div class="ghdr"><span class="t">${esc(g.title)}</span><span class="n">${n} account${n === 1 ? "" : "s"}</span>${approve}</div>`;
      html += g.rows.map(rowHtml).join("");
    }
    return html;
  }

  async function approveGroup(lineId, title) {
    const codes = groupRows(visibleRows()).groups.filter((g) => g.line_id === lineId).flatMap((g) => g.rows.map((r) => r.code));
    if (!codes.length) { toast("Nothing left to approve under this line."); return; }
    const reply = await api("POST", `/api/lines/${encodeURIComponent(lineId)}/approve`, { codes });
    S.counts = reply.counts;
    const queue = await api("GET", "/api/queue");
    S.rows = queue.rows;
    S.selected.clear();
    toast(`${reply.applied} account${reply.applied === 1 ? "" : "s"} approved under ${title}`, true);
    render();
  }

  function applyBars(root) {
    root.querySelectorAll("i[data-width]").forEach((i) => { i.style.width = `${i.dataset.width}%`; });
  }

  function emptyText() {
    const tab = TABS.find((t) => t && t.id === S.tab);
    if (S.filter) return "No account matches what you typed.";
    if (S.tab === "check") {
      // "Nothing left" only when it is true: an account with no suggestion is still to do.
      const open = S.counts.unproposed || 0;
      if (open === 1) return "1 account still has no suggestion. Choose its line under No suggestion yet.";
      if (open > 1) return `${open} accounts still have no suggestion. Choose their lines under No suggestion yet.`;
      return "Nothing left to check here.";
    }
    return `No account is under "${tab ? tab.label : ""}".`;
  }

  function render() {
    renderTabs();
    if (S.tab === "zero") return renderZero();
    const visible = visibleRows();
    if (S.focus && !visible.some((r) => r.code === S.focus)) S.focus = visible.length ? visible[0].code : null;
    if (!S.focus && visible.length) S.focus = visible[0].code;
    const rows = $("rows");
    if (visible.length) {
      rows.innerHTML = S.tab === "check" ? groupedHtml(visible) : visible.map(rowHtml).join("");
      const focused = rows.querySelector(".row.focused");
      if (focused) focused.scrollIntoView({ block: "nearest" });
    } else {
      // Under the empty list: why nothing was suggested, or, once every account has a line,
      // what comes next (the accountant should not have to hunt for it).
      const nothingOpen = S.tab === "check" && !S.filter && !(S.counts.unproposed || 0);
      const why = S.engagement && S.engagement.empty_message && !S.filter ? `<p>${esc(S.engagement.empty_message)}</p>`
        : nothingOpen && !S.signed ? "<p>Next: open Financial statements, at the top, to read the statements and sign.</p>" : "";
      rows.innerHTML = `<div class="empty-state"><div class="card"><h2>${esc(emptyText())}</h2>${why}</div></div>`;
    }
    $("select-all").classList.toggle("on", visible.length > 0 && visible.every((r) => S.selected.has(r.code)));
    renderStatus(visible);
    renderSelbar();
    renderPanel();
  }

  function renderSelbar() {
    $("selbar").classList.toggle("hidden", S.selected.size === 0 || S.view !== "queue");
    $("sel-count").textContent = S.selected.size;
  }

  // ---------- panel ----------
  function explanationHeading(r) {
    if (r.source === "human") return EXPLANATION_HEADINGS.note;
    if (r.source === "prior_year") return EXPLANATION_HEADINGS.last;
    return EXPLANATION_HEADINGS.ai;
  }

  function historyLine(e) {
    const when = esc(e.at.replace("T", " ").slice(0, 16));
    let what = esc(e.label);
    if (e.old_line_title || e.new_line_title) {
      what += e.action === "correct" && e.old_line_title
        ? ` from ${esc(e.old_line_title)} to ${esc(e.new_line_title)}`
        : ` · ${esc(e.new_line_title || e.old_line_title)}`;
    }
    if (e.note) what += ` · ${esc(e.note)}`;
    return `<li><span class="t">${when}</span><span class="w">${esc(e.who)}</span><span>${what}</span></li>`;
  }

  async function renderPanel() {
    const panel = $("panel");
    const r = S.focus ? rowByCode(S.focus) : null;
    if (!r) {
      panel.innerHTML = '<div class="p-head"><div class="p-title"><span class="nm">No account selected</span></div></div>';
      return;
    }
    let detail = { events: [] };
    try { detail = await api("GET", `/api/accounts/${encodeURIComponent(r.code)}`); } catch (err) { toast(err.message); }
    if (S.focus !== r.code) return; // the focus moved while loading
    const amounts = r.amounts.map((a) => `<span class="amt"><span class="n">${esc(amountText(a))}</span><span class="ccy">${esc(a.currency)}</span></span>`).join('<span class="sep">·</span>');
    const head = `<div class="p-head">
      <div class="p-title"><span class="code">${esc(r.code)}</span><span class="nm" title="${esc(r.name)}">${esc(r.name)}</span><span class="chip st-${esc(r.status)}">${esc(STATUS_WORDS[r.status] || r.status)}</span></div>
      <div class="p-sub">${amounts}<span class="sep">·</span><span>${r.line_title === null ? "No suggestion yet" : `Goes to <b>${esc(r.line_title)}</b>`}</span></div>
    </div>`;
    const source = `<section class="sec"><div class="sec-h">From the trial balance</div>
      <div class="raw">${r.amounts.map((a) => `<div class="cellrow"><span class="hdr">${esc(a.currency)}</span><span class="val">debit ${esc(a.debit)}</span><span class="val">credit ${esc(a.credit)}</span></div>`).join("")}</div></section>`;
    const reasons = r.reasons.length
      ? `<ul class="flist">${r.reasons.map((t) => { const hard = t.startsWith("Breaks a rule"); return `<li class="${hard ? "hard" : ""}"><span class="f ${hard ? "hard" : ""}"></span><span>${esc(t)}</span></li>`; }).join("")}</ul>`
      : '<div class="note">Nothing to check: this line was accepted.</div>';
    const suggestion = `<section class="sec"><div class="sec-h">Suggested line <span class="right">${certaintyHtml(r)}</span></div>
      <dl class="kv"><dt>Goes to</dt><dd>${r.line_title === null ? "No suggestion yet" : esc(r.line_title)}</dd><dt>From</dt><dd>${esc(r.suggested_by)}</dd>${r.period_mark ? `<dt>Last period</dt><dd>${esc(r.period_mark)}</dd>` : ""}</dl>
      ${r.why_not_automatic ? `<p class="note">${esc(r.why_not_automatic)}</p>` : ""}
      ${r.explanation ? `<div class="lbl">${esc(explanationHeading(r))}</div><p class="reason">${esc(r.explanation)}</p>` : ""}
      ${r.abstain_reason ? `<div class="lbl">The AI did not suggest a line</div><p class="reason">${esc(r.abstain_reason)}</p>` : ""}
      <div class="lbl">Why this needs your check</div>${reasons}</section>`;
    const hist = `<section class="sec"><div class="sec-h">History <span class="right">${detail.events.length} ${detail.events.length === 1 ? "entry" : "entries"}</span></div>
      ${detail.events.length ? `<ul class="hist">${detail.events.map(historyLine).join("")}</ul>` : '<div class="note">Nothing yet.</div>'}</section>`;
    const edit = S.editing ? editHtml(r) : "";
    const canAct = !S.signed;
    const blocked = saveBlocked(r, S.chosen);
    const foot = S.editing
      ? `<button class="btn btn-accent" type="button" data-act="save-edit" ${blocked ? "disabled" : ""}>Save</button><button class="btn" type="button" data-act="cancel-edit">Cancel <kbd>Esc</kbd></button><span class="hint">${esc(blocked || "Saving approves this account under your name.")}</span>`
      : `<button class="btn btn-accent" type="button" data-act="approve" ${canAct && r.line_id !== null ? "" : "disabled"}>Approve <kbd>A</kbd></button><button class="btn btn-danger-outline" type="button" data-act="reject" ${canAct && r.line_id !== null ? "" : "disabled"}>Reject <kbd>R</kbd></button><button class="btn" type="button" data-act="edit" ${canAct ? "" : "disabled"}>Change line <kbd>E</kbd></button><button class="btn" type="button" data-act="skip" ${canAct ? "" : "disabled"}>Later <kbd>S</kbd></button><span class="hint">${S.signed ? "Signed off: nothing can be changed" : ""}</span>`;
    panel.innerHTML = `${head}<div class="p-body">${source}${S.editing ? edit : suggestion}${S.editing ? "" : hist}</div><div class="p-foot">${foot}</div>`;
    applyBars(panel);
    if (S.editing) {
      const q = panel.querySelector("#pick-q");
      if (q) q.focus();
    }
  }

  function editHtml(r) {
    const opts = S.options.map((o) => {
      const chosen = o.line_id === S.chosen;
      const bad = o.reason !== null;
      return `<button class="popt ${chosen ? "chosen" : ""} ${bad ? "violates" : ""}" type="button" data-line="${esc(o.line_id)}" title="${esc(bad ? o.reason : o.title)}"><span class="rad"></span><span>${esc(o.title)}</span>${o.line_id === r.line_id ? '<span class="tag">current</span>' : bad ? `<span class="tag">${esc(o.reason)}</span>` : ""}</button>`;
    }).join("");
    const chosen = S.options.find((o) => o.line_id === S.chosen);
    const chosenHtml = chosen ? `<b>${esc(chosen.title)}</b>` : '<span class="faint">No line chosen yet</span>';
    return `<section class="sec"><div class="sec-h">Choose the statement line</div>
      <div class="picker"><div class="pf"><input id="pick-q" type="search" placeholder="Type to find a line" autocomplete="off"><kbd>↑↓</kbd></div><div class="popts">${opts || '<div class="popt faint">No line matches.</div>'}</div></div>
      <div class="lbl">Why <span class="req">· required, 1 to 500 characters</span></div>
      <textarea id="edit-note" class="textarea" maxlength="500" placeholder="Why this line? Kept with the decision."></textarea>
      <div class="change"><div class="l">What will be recorded</div><div><b>${esc(S.engagement.reviewer)}</b> changes <span class="old">${esc(r.line_title || "no suggestion")}</span><span class="arrow">→</span>${chosenHtml}</div></div></section>`;
  }

  function keptChoice(options, chosen) {
    // Nothing is ever chosen for the accountant: the picker opens with no line, and a choice
    // survives a search only while its line is still listed.
    return options.some((o) => o.line_id === chosen) ? chosen : null;
  }

  function saveBlocked(r, chosen) {
    // Why Save is off, in words; null when it may be pressed.
    if (!chosen) return "Choose a line above to save.";
    if (chosen === r.line_id) return "This is the line the account already has.";
    return null;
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
    S.chosen = keptChoice(S.options, S.chosen);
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
    // Re-draw the picker without losing the note already typed or the search text.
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
  const ACTION_WORDS = { approve: "approved", reject: "rejected", correct: "changed", skip: "left for later" };

  async function decide(code, action, extra) {
    const body = Object.assign({ action }, extra || {});
    const reply = await api("POST", `/api/accounts/${encodeURIComponent(code)}/decision`, body);
    S.counts = reply.counts;
    S.rows = S.rows.map((r) => (r.code === code ? reply.row : r));
    const overrode = reply.warnings && reply.warnings.length ? ". Recorded as a departure from the chart of accounts" : "";
    const line = action === "skip" || !reply.row.line_title ? "" : `: ${reply.row.line_title}`;
    toast(`${code} ${ACTION_WORDS[action]}${line}${overrode}`, !overrode);
    if (S.engagement.ai_missing) {
      // A line chosen by hand is one account fewer for "Try again": keep the count true.
      S.engagement = await api("GET", "/api/engagement");
      renderHeader();
    }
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
    if (!r || !S.chosen) { toast("Choose a line first."); return; }
    if (S.chosen === r.line_id) { toast(saveBlocked(r, S.chosen)); return; } // nothing to change, nothing sent
    if (!note) { toast("Write a short note saying why, then save."); $("edit-note").focus(); return; }
    await decide(r.code, "correct", { line_id: S.chosen, note });
    S.editing = false; S.options = []; S.chosen = null;
    moveFocus(1, false);
    render();
  }

  async function bulk(action) {
    const codes = [...S.selected].filter((c) => { const r = rowByCode(c); return r && r.line_id !== null; });
    if (!codes.length) { toast("None of the selected accounts has a suggested line."); return; }
    const reply = await api("POST", "/api/decisions/bulk", { codes, action });
    S.counts = reply.counts;
    S.selected.clear();
    const queue = await api("GET", "/api/queue");
    S.rows = queue.rows;
    toast(`${reply.applied} account${reply.applied === 1 ? "" : "s"} ${ACTION_WORDS[action]}`, true);
    render();
  }

  async function copyTsv() {
    // Three columns, code / name / line, so a paste into a sheet lines up.
    const lines = [...S.selected].map(rowByCode).filter(Boolean)
      .map((r) => [r.code, r.name, r.line_title || ""].join("\t"));
    const text = lines.join("\n");
    try {
      await navigator.clipboard.writeText(text);
      toast(`${lines.length} row${lines.length === 1 ? "" : "s"} copied`, true);
    } catch (err) {
      toast("Copying is blocked in this browser. Select the rows and press Ctrl+C.");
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

  function toggleSelectAll() {
    const visible = visibleRows();
    const all = visible.length > 0 && visible.every((r) => S.selected.has(r.code));
    if (all) visible.forEach((r) => S.selected.delete(r.code));
    else visible.forEach((r) => S.selected.add(r.code));
    S.anchor = null;
    render();
  }

  // ---------- statements and sign-off ----------
  function markNav(id) {
    // One section of the top bar is the current one.
    for (const nav of ["nav-overview", "nav-queue", "nav-issues", "nav-ask", "nav-release"]) $(nav).classList.toggle("active", nav === id);
  }

  function openDocument(id) {
    // The Document Map and the Issues section both open a part of the same page.
    const part = $(id);
    if (!part) return;
    part.scrollIntoView({ block: "start" });
    for (const entry of document.querySelectorAll(".docmap [data-doc]")) entry.classList.toggle("active", entry.dataset.doc === id);
  }

  async function showIssues() {
    // The checks that must be OK before the sign-off, and the large changes since last period.
    await showRelease();
    markNav("nav-issues");
    openDocument("doc-checks");
  }

  function openView(name) {
    // One part of the engagement fills the page; the account tabs belong to Data only.
    S.view = name;
    document.body.classList.toggle("on-release", name !== "queue");
    $("queue-view").classList.toggle("hidden", name !== "queue");
    $("panel").classList.toggle("hidden", name !== "queue");
    $("release-view").classList.toggle("hidden", name !== "release");
    $("ask-view").classList.toggle("hidden", name !== "ask");
    $("overview-view").classList.toggle("hidden", name !== "overview");
    $("import-view").classList.toggle("hidden", name !== "import");
    $("empty-view").classList.toggle("hidden", name !== "empty");
  }

  async function showRelease() {
    openView("release");
    markNav("nav-release");
    renderSelbar();
    await loadRelease();
  }

  function showQueue() {
    openView("queue");
    markNav("nav-queue");
    $("guide").textContent = QUEUE_GUIDE;
    render();
  }

  // ---------- overview: this engagement, the firm's signed periods ----------
  function historyHtml(clients) {
    // The firm's signed periods, client by client, newest first; each opens read-only.
    if (!clients.length) return '<div class="note">No period has been signed off on this computer yet.</div>';
    return clients.map((c) => `<section class="hist-client"><h3>${esc(c.entity || c.client_id)} <span class="note">${esc(c.client_id)}</span></h3><ul class="hist-periods">${c.periods.map((p) => periodLineHtml(c.client_id, p)).join("")}</ul></section>`).join("");
  }

  function periodLineHtml(clientId, p) {
    // One signed period: when it ended, who signed it, the button that opens it read-only,
    // and "Save a copy": the period as one file the firm can keep or take to another computer.
    return p.readable
      ? `<li><span>Period ending ${esc(longDate(p.period_end))}</span><span class="note">Signed by ${esc(p.signed_by)} on ${esc(longDate(p.signed_on))}</span><span class="acts"><button class="btn" type="button" data-client="${esc(clientId)}" data-period="${esc(p.period_end)}">Open</button><button class="btn" type="button" data-save-client="${esc(clientId)}" data-save-period="${esc(p.period_end)}">Save a copy</button></span></li>`
      : `<li><span>Period ending ${esc(longDate(p.period_end))}</span><span class="note warn">Its saved files cannot be read. They were not changed.</span></li>`;
  }

  // ---------- home: the firm's clients, their signed periods, the open engagement ----------
  function homeClientsHtml(clients, opened, canStart) {
    // The client signed off most recently first. "Open" lists that client's signed periods
    // under its row, newest first; each period opens read-only. "Start next period" opens
    // the New engagement dialog for that client (not offered while an engagement is open).
    if (!clients.length) return '<p class="home-none">No period has been signed off on this computer yet. Start with New engagement.</p>';
    const rows = clients.map((c) => {
      const open = c.client_id === opened;
      const periods = open ? `<tr class="home-periods"><td colspan="5"><ul class="hist-periods">${c.periods.map((p) => periodLineHtml(c.client_id, p)).join("")}</ul></td></tr>` : "";
      const signedBy = c.signed_by ? esc(c.signed_by) : '<span class="faint">Its saved files cannot be read</span>';
      return `<tr><td>${esc(c.entity || c.client_id)}</td><td class="code">${esc(c.client_id)}</td><td>${esc(longDate(c.latest_period_end))}</td><td>${signedBy}</td>` +
        `<td class="acts"><button class="btn" type="button" data-home-client="${esc(c.client_id)}" aria-expanded="${open}">${open ? "Close" : "Open"}</button>` +
        `${canStart ? `<button class="btn" type="button" data-next-client="${esc(c.client_id)}">Start next period</button>` : ""}</td></tr>${periods}`;
    }).join("");
    return `<table class="home-table"><thead><tr><th>Client</th><th>Client code</th><th>Latest signed period</th><th>Signed by</th><th></th></tr></thead><tbody>${rows}</tbody></table>`;
  }

  function renderHome() {
    // One primary button: New engagement, or Continue while an engagement is open (only one
    // engagement is open at a time, so a new one waits for that one).
    const waiting = Boolean(S.saved);
    $("start-notice").textContent = S.notice || "";
    $("start-notice").classList.toggle("hidden", !S.notice || waiting);
    $("home-open").innerHTML = waiting ? unfinishedHtml(S.saved, S.notice, false) : "";
    $("home-open").classList.toggle("hidden", !waiting);
    $("new-engagement").disabled = waiting;
    $("new-engagement").classList.toggle("btn-accent", !waiting);
    $("new-engagement-note").classList.toggle("hidden", !waiting);
    $("home-clients").innerHTML = homeClientsHtml(S.home.clients, S.openClient, !waiting);
    // Where the firm's signed periods are kept on this computer, to back up or to copy.
    $("home-folder").textContent = S.home.folder || "";
    $("home-files").classList.toggle("hidden", !S.home.folder);
  }

  async function saveCopy(client, period) {
    // One signed period as one file, named by the server from the client code and the date.
    const path = `/api/history/${encodeURIComponent(client)}/${encodeURIComponent(period)}/file`;
    await download(path, `${client}-${period}.auditorai`, "engagement file");
  }

  async function openEngagementFile(file) {
    // A signed period saved on another computer. The file goes to the server as it is; the
    // server checks every part of it before anything is kept, and says what happened.
    let response;
    try {
      response = await fetch("/api/engagement-file", {
        method: "POST",
        headers: { "X-Review-Token": token, "Content-Type": "application/octet-stream" },
        body: file,
      });
    } catch (err) {
      throw serverGone();
    }
    const data = await response.json().catch(() => null);
    if (!response.ok) throw new Error((data && data.message) || "The file could not be opened. Nothing was changed.");
    S.home = await api("GET", "/api/home");
    S.openClient = data.client_id; // its client is opened, so the period is in view
    renderHome();
    toast(data.message, true);
  }

  async function copyFolder() {
    try {
      await navigator.clipboard.writeText($("home-folder").textContent);
      toast("Folder path copied.", true);
    } catch (err) {
      toast("Copying is blocked in this browser. Select the folder path and press Ctrl+C.");
    }
  }

  function showHome() {
    renderHome();
    showScreen("home");
  }

  function overviewHtml(e, clients) {
    const c = e.counts;
    const fact = (label, value) => `<tr><th>${esc(label)}</th><td>${esc(value)}</td></tr>`;
    const waiting = (c.needs_review || 0) + (c.proposed || 0);
    return `<section class="ov-part"><h3>This engagement</h3><table class="ov-facts"><tbody>
      ${fact("Client", `${e.entity} (${e.client_id})`)}${fact("Period", `${longDate(e.period_start)} to ${longDate(e.period_end)}`)}
      ${fact("Trial balance", e.file_name)}${fact("Reviewer", e.reviewer)}
      ${fact("Accounts to check", waiting)}${fact("Accounts with no suggestion yet", c.unproposed || 0)}
      ${fact("Accounts approved", c.approved || 0)}${fact("Accounts accepted automatically", c.auto_passed || 0)}
      ${fact("State", e.signed ? "Signed off" : "Not signed yet")}</tbody></table></section>
      <section class="ov-part"><h3>Clients and signed periods</h3>${historyHtml(clients)}</section>`;
  }

  async function showOverview() {
    openView("overview");
    markNav("nav-overview");
    renderSelbar();
    $("guide").textContent = "Where this engagement stands, and every period your firm has signed off. A signed period opens read-only.";
    const [engagement, clients] = await Promise.all([api("GET", "/api/engagement"), api("GET", "/api/history")]);
    $("overview-body").innerHTML = overviewHtml(engagement, clients);
  }

  function archiveHtml(a) {
    // A signed period read back from this computer, drawn by the same function as the open
    // statements. Read-only: there is no button here that changes anything.
    const head = `<div class="archive-head"><div><h2>${esc(a.entity)} · period ending ${esc(longDate(a.period_end))}</h2><div class="note">Signed by ${esc(a.signed_by)} on ${esc(longDate(a.signed_on))}. Read-only: a signed period is never changed.</div></div><button class="btn" id="archive-close" type="button">Close</button></div>`;
    return head + (a.note ? `<div class="note warn">${esc(a.note)}</div>` : statementsHtml(a));
  }

  async function openArchive(client, period) {
    const signed = await api("GET", `/api/history/${encodeURIComponent(client)}/${encodeURIComponent(period)}`);
    $("archive-card").innerHTML = archiveHtml(signed);
    $("archive").classList.remove("hidden");
    $("archive").scrollTop = 0;
  }

  // ---------- questions about the figures ----------
  function showAsk() {
    openView("ask");
    markNav("nav-ask");
    renderSelbar();
    $("guide").textContent = "Ask about this engagement's figures. Every figure shown is looked up from the trial balance and the statements; the AI only words the answer, and it cannot change anything.";
    renderAsk();
    $("ask-input").focus();
  }

  function tableHtml(t) {
    // A lookup's figures, printed as sent: nothing is added up or rounded here.
    const head = t.columns.map((c) => `<th>${esc(c)}</th>`).join("");
    const body = t.rows.map((r) => `<tr>${r.map((cell) => `<td>${esc(cell)}</td>`).join("")}</tr>`).join("");
    return `<figure class="ask-table"><figcaption>${esc(t.title)}</figcaption><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></figure>`;
  }

  function answerHtml(a) {
    // The wording is the AI's only when the server says every figure in it was looked up;
    // otherwise the sentence says why there is none, and the figures stand alone.
    const plain = a.status !== "answered";
    const left = a.problems.length ? `<div class="note warn">Left out because the figures do not support it: ${esc(a.problems.join(", "))}</div>` : "";
    const steps = a.steps.length ? `<details class="ask-steps"><summary>How this was worked out</summary><ol>${a.steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol></details>` : "";
    const suggestion = plain ? "" : '<div class="note">A suggestion to check against the figures below. You decide.</div>';
    return `<article class="ask-card"><h3>${esc(a.question)}</h3>
      <div class="ask-meta"><span class="chip st-auto_passed">${esc(a.answered_by)}</span><span class="note">${esc(a.worded_by)} · ${esc(a.took)}</span></div>
      <p class="ask-text${plain ? " plain" : ""}">${esc(a.text)}</p>${suggestion}${left}${a.tables.map(tableHtml).join("")}${steps}</article>`;
  }

  function recordHtml(record) {
    // Every step with the program's own names, for whoever supports this program.
    if (!record) return '<button class="btn" id="ask-record-button" type="button">Show the technical record</button>';
    if (!record.length) return '<div class="note">No question has been asked in this review yet.</div>';
    const cell = (text) => `<td>${esc(text)}</td>`;
    const rows = record.map((r) => `<tr>${cell(r.at)}${cell(r.agent)}${cell(r.tool)}${cell(r.input)}${cell(r.output)}${cell(r.error ? `${r.status}: ${r.error}` : r.status)}</tr>`).join("");
    return `<figure class="ask-table"><figcaption>Technical record of this review's questions (${esc(record[0].engagement)})</figcaption><table><thead><tr><th>Time</th><th>Who</th><th>What</th><th>Input</th><th>Result</th><th>Status</th></tr></thead><tbody>${rows}</tbody></table></figure>`;
  }

  function renderAsk() {
    const waiting = S.asking ? `<article class="ask-card"><h3>${esc(S.asking)}</h3><p class="ask-text plain">Looking up the figures… On this computer the AI can take a few minutes to word an answer. Keep this window open.</p></article>` : "";
    $("ask-answers").innerHTML = waiting + S.answers.map(answerHtml).join("");
    $("ask-starters").innerHTML = STARTERS.map((q) => `<button class="btn" type="button" data-ask="${esc(q)}">${esc(q)}</button>`).join("");
    $("ask-record").innerHTML = recordHtml(S.record);
    $("ask-button").disabled = Boolean(S.asking);
  }

  async function askQuestion(text) {
    const question = (text || "").trim();
    if (!question) { toast("Type a question first."); return; }
    if (S.asking) return;
    S.asking = question;
    renderAsk();
    try {
      S.answers.unshift(await api("POST", "/api/ask", { question }));
      $("ask-input").value = "";
      if (S.record) S.record = await api("GET", "/api/ask/record");
    } finally {
      S.asking = null;
      renderAsk();
    }
  }

  async function showRecord() {
    S.record = await api("GET", "/api/ask/record");
    renderAsk();
  }

  async function loadRelease() {
    [S.release, S.statements] = await Promise.all([api("GET", "/api/release"), api("GET", "/api/statements")]);
    renderRelease();
  }

  function statementsHtml(st) {
    // The statements as the server built them. The same function draws the draft before the
    // sign-off and the signed statements after it, so what is signed is what was on screen.
    // Every amount is printed as it was sent: nothing is added up or rounded here.
    if (!st.ready) {
      const waiting = st.blocked_by.map((b) => esc(b.title)).join("; ");
      return `<div class="note warn">The statements appear here once every check below is OK. Still waiting for: ${waiting}. Each check below lists the accounts involved.</div>`;
    }
    // Last period's signed amounts stand beside this period's when the server sent them.
    const compared = Boolean(st.prior_period_end);
    const was = (value) => compared ? `<span class="a p">${esc(value)}</span>` : "";
    const account = (a) => `<li><span class="code">${esc(a.code)}</span><span>${esc(a.name)}</span><span class="a">${esc(a.amount)}</span>${was("")}</li>`;
    const row = (r) => `<details class="fs-row${r.total ? " total" : ""}"><summary><span>${esc(r.title)}</span><span class="a">${esc(r.amount)}</span>${was(r.prior)}</summary><ul class="fs-accounts">${r.accounts.map(account).join("")}</ul></details>`;
    const figure = (f) => `<div class="fs-row figure"><span>${esc(f.title)}</span><span class="a">${esc(f.amount)}</span>${was(f.prior)}</div>`;
    const columns = st.period_end ? `<div class="fs-cols"><span></span><span class="a">${esc(longDate(st.period_end))}</span>${was(longDate(st.prior_period_end))}</div>` : "";
    const tables = st.statements.map((s, i) => `<section class="fs-doc" id="doc-statement-${i}"><h4>${esc(s.title)}</h4><div class="fs${compared ? " compared" : ""}">${columns}${s.rows.map(row).join("")}${s.figures.map(figure).join("")}</div></section>`).join("");
    const mark = st.signed ? '<span class="chip st-approved">Signed</span>' : '<span class="chip st-needs_review">Draft, not signed yet</span>';
    const note = st.comparison_note ? `<div class="note warn">${esc(st.comparison_note)}</div>` : "";
    return `<div class="fs-head">${mark}<span class="note">Amounts in ${esc(st.currency)}. Open a line to see the accounts in it.</span></div>${note}${tables}`;
  }

  function longDate(iso) {
    // 2025-12-31 as "31 December 2025". Text only: no amount is touched here.
    const parts = /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso || "");
    if (!parts) return iso || "";
    return `${parseInt(parts[3], 10)} ${MONTHS[parseInt(parts[2], 10) - 1]} ${parts[1]}`;
  }

  function documentMapHtml(rel, st) {
    // The parts of this engagement's statements, in reading order; each opens its part.
    const failing = rel.gates.filter((g) => !g.passed).length;
    const waiting = rel.moves.filter((m) => !m.acknowledged).length;
    const open = failing + waiting;
    const status = open
      ? `<button class="docmap-status" type="button" data-doc="doc-checks">To settle before sign-off: ${open}</button>`
      : '<div class="docmap-status ok">Every check is OK</div>';
    const entry = (id, title) => `<li><button type="button" data-doc="${id}">${esc(title)}</button></li>`;
    const statements = st.ready ? st.statements.map((s, i) => entry(`doc-statement-${i}`, s.title)).join("") : entry("doc-statements", "Statements");
    return `<aside class="docmap" aria-label="Document Map"><div class="docmap-title">Document Map</div>${status}<ul>${statements}${entry("doc-checks", "Checks before sign-off")}${entry("doc-moves", "Large changes since last year")}${entry("doc-signoff", S.signed || rel.signed ? "Signed results" : "Sign-off")}</ul></aside>`;
  }

  function renderRelease() {
    const rel = S.release;
    const view = $("release-view");
    $("nav-dot").classList.toggle("ready", rel.ready);
    const open = rel.gates.filter((g) => !g.passed).length + rel.moves.filter((m) => !m.acknowledged).length;
    $("nav-issues-badge").textContent = open;
    $("nav-issues-badge").classList.toggle("hidden", open === 0);
    const gates = `<ul class="gates">${rel.gates.map((g) => `<li><span class="chip ${g.passed ? "st-approved" : "st-rejected"}">${g.passed ? "OK" : "Not yet"}</span><div><div>${esc(g.title)}</div>${g.plain.length ? `<div class="details">${esc(g.plain.join("\n"))}</div>` : ""}</div></li>`).join("")}</ul>`;
    const moves = rel.moves.length ? `<ul class="moves">${rel.moves.map((m) => `<li><span class="detail">${esc(m.text)}</span>${m.acknowledged ? '<span class="chip st-approved">Acknowledged</span>' : `<button class="btn" type="button" data-ack="${esc(m.line_id)}" ${S.signed ? "disabled" : ""}>Acknowledge</button>`}</li>`).join("")}</ul>` : '<div class="note">No large change since last year, or no signed prior year to compare with.</div>';
    const exportAgain = S.exportError
      ? `<div class="note warn">The Excel file could not be written. Your sign-off is saved. If the file is open in Excel, close it, then press Retry.</div><div><button class="btn" id="so-retry" type="button">Retry</button></div>`
      : "";
    // Before the sign-off: the draft statements, the checks, then the sign-off box (its button
    // is the one primary button). After it: the result first, with Download Excel as the one
    // primary button, then the same statements and checks, now signed.
    const done = S.signed || rel.signed;
    if (S.view === "release") {
      // The one sentence at the top says what to do now, so it changes once signed.
      $("guide").textContent = done
        ? "These statements are signed off. Download the Excel file to use them."
        : "Read the statements, then the checks below them. Every check must be OK, and each large change since last year acknowledged, before you sign off.";
    }
    // An engagement opened from Home is left for Home once signed: no restart for the next one.
    const another = S.engagement.saved_as_you_go ? '<button class="btn" id="so-new" type="button">Go to Home</button>' : "";
    const result = done
      ? `<div class="locked">Signed off. Your decisions and the statements are saved; nothing can be changed now.</div>${exportAgain}<div class="actions-left"><button class="btn btn-accent" id="so-download" type="button">Download Excel</button><button class="btn" id="so-summary" type="button">Download run summary</button>${another}</div><div class="note">The run summary is a small text file for whoever supports this program: counts, times, versions and the result of each check; no account, amount or client name.</div>`
      : "";
    const signoff = done ? "" : `<h3>Sign-off</h3><div class="signoff">
          <label>Type your name to sign: <input id="so-name" type="text" autocomplete="off"></label>
          <label><input id="so-confirm" type="checkbox"> I have read the statements and every check above, and I sign off these statements.</label>
          <div><button class="btn btn-accent" id="so-button" type="button" ${rel.ready ? "" : "disabled"}>Sign off and save</button> ${rel.ready ? "" : '<span class="note">Available when every check is OK.</span>'}</div>
        </div>`;
    view.innerHTML = `${documentMapHtml(rel, S.statements)}<div class="doc">
      <h2>${esc(S.engagement.entity)} · period ending ${esc(longDate(S.engagement.period_end))}</h2>${done ? `<section id="doc-signoff">${result}</section>` : ""}
      <section id="doc-statements"><h3>Statements</h3>${statementsHtml(S.statements)}</section>
      <section id="doc-checks"><h3>Checks before sign-off</h3>${gates}</section>
      <section id="doc-moves"><h3>Large changes since last year</h3>${moves}</section>${done ? "" : `<section id="doc-signoff">${signoff}</section>`}</div>`;
  }

  async function signOff() {
    const name = ($("so-name") ? $("so-name").value : "").trim();
    const confirm = $("so-confirm") ? $("so-confirm").checked : false;
    if (!confirm) { toast("Tick the confirmation box first."); return; }
    const reply = await api("POST", "/api/sign-off", { reviewer: name, confirm: true });
    S.signed = true;
    S.signedAs = name;
    S.exportError = reply.export_error || null;
    if (S.exportError) toast("Signed off. The Excel file could not be written; see below.");
    else toast("Signed off.", true);
    await loadRelease();
    $("release-view").scrollTop = 0; // the result and its downloads are at the top
    await loadQueue();
    $("sb-right").textContent = "Signed off";
  }

  async function download(path, fallbackName, what) {
    // A file of the signed review (the Excel statements, the run summary), fetched with the
    // key and saved by the browser under the name the server gives it.
    let response;
    try {
      response = await fetch(path, { headers: { "X-Review-Token": token } });
    } catch (err) {
      throw serverGone();
    }
    if (!response.ok) {
      const data = await response.json().catch(() => null);
      throw new Error((data && data.message) || `The ${what} could not be prepared. Try again; if it happens twice, ask for help.`);
    }
    const match = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") || "");
    const blob = await response.blob();
    const link = document.createElement("a");
    link.href = URL.createObjectURL(blob);
    link.download = match ? match[1] : fallbackName;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(link.href), 10000);
    toast(`${what.charAt(0).toUpperCase()}${what.slice(1)} downloaded.`, true);
  }

  async function exportAgain() {
    // The sign-off is saved; the same request writes the Excel file again.
    const reply = await api("POST", "/api/sign-off", { reviewer: S.signedAs, confirm: true });
    S.exportError = reply.export_error || null;
    if (S.exportError) { toast("The Excel file could not be written. Close it in Excel and try again."); }
    else { toast("Excel file written.", true); }
    renderRelease();
  }

  // ---------- help ----------
  function toggleHelp(show) {
    $("help").classList.toggle("hidden", !show);
  }

  // ---------- events ----------
  document.addEventListener("click", guarded(async (ev) => {
    const t = ev.target.closest("button, .row, #select-all");
    if (!t) return;
    if (t.id === "check-again") return refreshStatus();
    if (t.id === "ai-retry") { await api("POST", "/api/suggestions/retry"); return refreshStatus(); }
    if (t.id === "try-again") return showFileBox();
    if (t.id === "cf-back") return showFileBox();
    if (t.id === "new-engagement") return openDialog(null);
    if (t.dataset.nextClient) return openDialog(t.dataset.nextClient);
    if (t.id === "start-cancel") return showHome();
    // Home, from an open engagement: it stays on this computer as it is and waits on Home.
    if (t.id === "go-home") { await api("POST", "/api/engagement/close"); return location.reload(); }
    if (t.dataset.homeClient) { S.openClient = S.openClient === t.dataset.homeClient ? null : t.dataset.homeClient; return renderHome(); }
    if (t.id === "cf-import") return importNow();
    if (t.dataset.periodEnd) return choosePeriod(t.dataset.periodStart, t.dataset.periodEnd);
    if (t.dataset.change) return changePart(t.dataset.change);
    if (t.dataset.currency) return chooseCurrency(t.dataset.currency);
    if (t.id === "without-last") { await api("POST", "/api/upload/continue-without-last-period"); return refreshStatus(); }
    if (t.id === "saved-continue") return continueSaved();
    if (t.id === "saved-discard") return showUnfinished(true);
    if (t.id === "saved-keep") return showHome();
    if (t.id === "saved-discard-yes") return discardSaved();
    if (t.id === "offline-retry") return refreshStatus();
    if (t.id === "help-button") return toggleHelp($("help").classList.contains("hidden"));
    if (t.id === "help-close") return toggleHelp(false);
    if (t.id === "select-all") return toggleSelectAll();
    // An engagement with no trial balance yet: Data is where the file is imported, and
    // every other section says to import it first.
    if (!S.ready && t.id === "nav-queue") return showEngagement();
    if (!S.ready && NEEDS_IMPORT[t.id]) return showNeedsImport(t.id);
    if (t.id === "empty-go") return showEngagement();
    if (t.id === "tb-replace") return showScreen("replace");
    if (t.id === "replace-keep") return showScreen(null);
    // The review of the current file is thrown away on the server; the page loads again
    // from nothing, on the import panel of the same engagement.
    if (t.id === "replace-yes") { await api("POST", "/api/trial-balance/replace", { confirm: true }); return location.reload(); }
    if (t.id === "nav-queue") return showQueue();
    if (t.id === "nav-release") return showRelease();
    if (t.id === "nav-issues") return showIssues();
    if (t.id === "nav-ask") return showAsk();
    if (t.id === "nav-overview") return showOverview();
    if (t.id === "archive-close") return $("archive").classList.add("hidden");
    if (t.dataset.client && t.dataset.period) return openArchive(t.dataset.client, t.dataset.period);
    if (t.dataset.saveClient && t.dataset.savePeriod) return saveCopy(t.dataset.saveClient, t.dataset.savePeriod);
    if (t.id === "copy-folder") return copyFolder();
    if (t.id === "open-file") return $("open-file-input").click();
    if (t.id === "ask-record-button") return showRecord();
    if (t.dataset.ask) return askQuestion(t.dataset.ask);
    if (t.dataset.doc) return openDocument(t.dataset.doc);
    if (t.id === "sel-approve") return bulk("approve");
    if (t.id === "sel-reject") return bulk("reject");
    if (t.id === "sel-copy") return copyTsv();
    if (t.id === "sel-clear") { S.selected.clear(); S.anchor = null; return render(); }
    if (t.id === "so-button") return signOff();
    if (t.id === "so-retry") return exportAgain();
    if (t.id === "so-download") return download("/api/workbook", "statements.xlsx", "Excel file");
    if (t.id === "so-summary") return download("/api/run-summary", "run-summary.txt", "run summary");
    // The page is loaded again from nothing, so no line of the signed review stays on screen.
    if (t.id === "so-new") { await api("POST", "/api/new"); return location.reload(); }
    if (t.dataset.group) return approveGroup(t.dataset.group, t.dataset.title);
    if (t.dataset.tab) { S.tab = t.dataset.tab; S.focus = null; S.selected.clear(); S.anchor = null; S.editing = false; return render(); }
    if (t.dataset.ack) { await api("POST", "/api/release/acknowledge", { line_id: t.dataset.ack }); return loadRelease(); }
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
  $("ask-form").addEventListener("submit", guarded(async (ev) => { ev.preventDefault(); await askQuestion($("ask-input").value); }));

  document.addEventListener("input", guarded(async (ev) => {
    if (ev.target.id === "pick-q") {
      const q = ev.target.value;
      const options = await fetchLines(S.focus, q);
      if (options === null) return; // a newer keystroke's search replaced this one
      S.options = options;
      S.chosen = keptChoice(S.options, S.chosen);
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
      if (!$("help").classList.contains("hidden")) { toggleHelp(false); return; }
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
    if (ev.key === "?") { ev.preventDefault(); return toggleHelp($("help").classList.contains("hidden")); }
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
  const NO_FILE_YET = "Excel (.xlsx or .xls) or CSV";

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

  function previewRequest(file, fields) {
    // The same file, sent to be looked at: nothing is imported and nothing is kept. How the
    // amounts are read goes with it, so the columns are proven as they will be imported.
    const request = uploadRequest(file, fields);
    request.url = request.url.replace("/api/upload?", "/api/upload/preview?");
    return request;
  }

  function workingText(status) {
    return status.total ? `Classifying accounts, ${status.done} of ${status.total}` : "Reading the file…";
  }

  function failedHtml(status) {
    if (status.can_continue_without_last_period) {
      // Last period's choices exist and cannot be read. Stopping is the default (the primary
      // button); going on without them is the accountant's own click.
      return `<h1>Last period's choices could not be read</h1><p class="lead">${esc(status.message)}</p>` +
        '<div class="actions"><button class="btn" id="without-last" type="button">Continue without them</button>' +
        '<button class="btn btn-accent" id="try-again" type="button">Stop</button></div>';
    }
    const rows = status.problems && status.problems.length
      ? `<ul class="problems">${status.problems.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>` : "";
    return `<h1>The file could not be used</h1><p class="lead">${esc(status.message)}</p>${rows}` +
      '<div class="actions"><button class="btn btn-accent" id="try-again" type="button">Try another file</button></div>';
  }

  function showScreen(which) {
    // "home", "start", "working", "failed", "unfinished", "setup", "confirm", "replace", or
    // null for the engagement itself. Two dialogs ("start", "unfinished") open over Home;
    // "replace" opens over the engagement.
    for (const id of ["start", "working", "failed", "unfinished", "setup", "confirm", "replace"]) $(id).classList.toggle("hidden", id !== which);
    $("home").classList.toggle("hidden", !["home", "start", "unfinished"].includes(which));
  }

  function setupHtml(problems) {
    // What is missing on this computer before a trial balance can be reviewed, in the
    // server's own sentences (each names the step of the setup guide). One action: check again.
    return `<h1>Before you start</h1><p class="lead">Something on this computer needs attention first.</p>` +
      `<ul class="problems plain">${problems.map((p) => `<li>${esc(p)}</li>`).join("")}</ul>` +
      '<div class="actions"><button class="btn btn-accent" id="check-again" type="button">Check again</button></div>';
  }

  function unfinishedHtml(saved, notice, asking) {
    // The engagement a closed window left open, as Home shows it above the clients: continue
    // it (the one primary button) or discard it. Discarding asks once, here in the page: a
    // browser dialog would show the address.
    const which = `${esc(saved.entity)}, ${esc(periodWords(saved)).replace(/^P/, "p")}`;
    const empty = saved.has_trial_balance === false;
    if (asking) {
      const lost = empty ? "No trial balance was imported in it, so no decision is lost." : "The decisions made in it will be lost.";
      return `<h1>Discard this engagement?</h1><p class="lead">${which}. ${lost}</p>` +
        '<div class="actions"><button class="btn" id="saved-keep" type="button">No, keep it</button>' +
        '<button class="btn btn-danger-outline" id="saved-discard-yes" type="button">Yes, discard it</button></div>';
    }
    const told = notice ? `<p class="notice" role="alert">${esc(notice)}</p>` : "";
    const state = empty ? "No trial balance has been imported in it yet." : "Every decision made so far is saved.";
    return `<h2>Open engagement</h2><p class="lead">${which}. ${state} Continue it, or discard it to start another.</p>${told}` +
      '<div class="actions"><button class="btn btn-accent" id="saved-continue" type="button">Continue</button>' +
      '<button class="btn" id="saved-discard" type="button">Discard</button></div>';
  }

  function showUnfinished(asking) {
    // The open engagement lives on Home; only the question before discarding is a dialog.
    if (!asking) return showHome();
    $("unfinished-card").innerHTML = unfinishedHtml(S.saved, S.notice, true);
    showScreen("unfinished");
  }

  const DIALOG_LEAD = "Enter the client and its year end once. The currency is read from the trial balance when you import it.";
  const YEAR_END_PROBLEM = "The year end is not a date the program can use. Type the day, the month and the year, for example 31/12/2025, or the year alone.";

  function dialogValues(client, preparedBy) {
    // What the New engagement dialog opens with. For a client signed off before ("Start next
    // period"): its name and its code, and one sentence naming the period that follows its
    // last signed one, as the server worked it out. Otherwise nothing but the remembered name.
    // The year end is asked here, once (ADR 0018); the currency is read from the file.
    if (!client) return { known: "", entity: "", code: "", yearEnd: "", preparedBy, lead: DIALOG_LEAD };
    return {
      known: client.client_id, entity: client.entity, code: client.client_id, preparedBy,
      yearEnd: shortDate(client.next_period_end),
      lead: `The next period for this client: ${longDate(client.next_period_start)} to ${longDate(client.next_period_end)}.`,
    };
  }

  function codeFrom(name) {
    // A client code suggested from the name: "Cedar Stores S.A.R.L." becomes cedar-stores-s-a-r-l.
    // Letters without accents, digits and hyphens, at most 64; empty for a name with none
    // (an Arabic name): the accountant types the code then.
    return name.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").toLowerCase()
      .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 64).replace(/-+$/, "");
  }

  function lockCode(known) {
    // A client signed off before keeps its code: a code retyped with one different character
    // would be a new client to the program, and last period's choices would be lost.
    $("f-client").readOnly = known;
    $("f-client-note").classList.toggle("hidden", !known);
  }

  function openDialog(clientId) {
    // The New engagement dialog, over Home. While an engagement is open, Home alone: nothing
    // new starts over it.
    if (S.saved) return showHome();
    const client = clientId ? S.home.clients.find((c) => c.client_id === clientId) : null;
    const v = dialogValues(client || null, S.preparedBy);
    $("f-known").innerHTML = knownOptionsHtml(S.clients);
    $("f-known").value = v.known;
    $("f-entity").value = v.entity;
    $("f-client").value = v.code;
    S.codeTyped = Boolean(v.known); // a new client's code follows its name until it is typed
    $("eng-lead").textContent = v.lead;
    S.nextFor = v.known; // "Start next period" for this client; "" for a plain new engagement
    S.nextEnd = v.yearEnd; // the year end that follows the last signed period, as filled in
    $("f-year-end").value = v.yearEnd;
    $("f-reviewer").value = v.preparedBy;
    lockCode(Boolean(v.known));
    $("eng-problem").classList.add("hidden");
    showScreen("start");
  }

  async function createEngagement(ev) {
    // The engagement is created on the server, once, before any file is imported. What the
    // server refuses is said in the dialog, beside what was typed.
    ev.preventDefault();
    const known = $("f-known").value;
    const typed = $("f-year-end").value.trim();
    const end = typedDate(typed, "to", { first_year: 1990, last_year: new Date().getFullYear() + 1 });
    if (!end) {
      $("eng-problem").textContent = YEAR_END_PROBLEM;
      $("eng-problem").classList.remove("hidden");
      return;
    }
    // "Start next period" with the year end left as filled in: the server works the period out.
    const next = Boolean(known) && known === S.nextFor && typed === S.nextEnd;
    const body = {
      known_client: known || null,
      client_code: known ? "" : $("f-client").value.trim(),
      entity: $("f-entity").value.trim(),
      next_period: next,
      prepared_by: $("f-reviewer").value.trim(),
    };
    if (!next) body.period_end = end;
    $("eng-create").disabled = true;
    try {
      await api("POST", "/api/engagement/open", body);
    } catch (err) {
      $("eng-problem").textContent = err.message || String(err);
      $("eng-problem").classList.remove("hidden");
      return;
    } finally {
      $("eng-create").disabled = false;
    }
    await refreshStatus();
  }

  function knownOptionsHtml(clients) {
    // The clients signed off before. The first entry, "New client", changes no field: nothing
    // is chosen for the accountant.
    const label = (c) => `${c.entity ? `${c.entity} (${c.client_id})` : c.client_id}, last signed off for the year ending ${c.period_end}`;
    return '<option value="">New client</option>' +
      clients.map((c) => `<option value="${esc(c.client_id)}" data-entity="${esc(c.entity)}">${esc(label(c))}</option>`).join("");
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
    if (status.app_name) {
      $("brand").textContent = status.app_name;
      $("home-brand").textContent = status.app_name;
    }
    S.saved = status.saved || null;
    S.notice = status.notice || "";
    S.clients = status.clients || [];
    S.open = status.engagement || null;
    S.preparedBy = status.prepared_by || "";
    $("go-home").classList.toggle("hidden", !status.has_home);
    if (status.setup && status.setup.length) {
      // Before anything else: nothing can be reviewed until this computer is ready.
      $("setup-card").innerHTML = setupHtml(status.setup);
      showScreen("setup");
    } else if (status.phase === "ready") {
      showScreen(null);
      S.ready = true;
      if (S.view === "import") { openView("queue"); markNav("nav-queue"); $("guide").textContent = QUEUE_GUIDE; }
      await loadQueue();
    } else if (status.phase === "working") {
      showWorking(status);
      statusTimer = setTimeout(guarded(refreshStatus), 1500);
    } else if (status.phase === "failed") {
      showFailed(status);
    } else if (S.open) {
      showEngagement();
    } else {
      // No engagement is open: the firm's home, with its clients and their signed periods.
      S.home = await api("GET", "/api/home");
      showHome();
    }
  }

  async function continueSaved() {
    // Whatever the answer, the status says what to show next: the review, or why not.
    try { await api("POST", "/api/saved-review/continue"); } finally { await refreshStatus(); }
  }

  async function discardSaved() {
    await api("POST", "/api/saved-review/discard", { confirm: true });
    await refreshStatus();
  }

  function chosenFile() {
    const input = $("f-file");
    return input.files && input.files[0] ? input.files[0] : null;
  }

  function formFields() {
    // Only how the file is read. The client and the preparer are the open engagement's: the
    // server takes them from it, never from here. The period and the currency are read from
    // the file, confirmed on the next screen and sent with the import.
    const fields = {
      number_format: $("f-format").value,
      encoding: $("f-cp1256").checked ? "cp1256" : "utf-8",
      detect_parent_accounts: $("f-parents").checked ? "true" : "false",
    };
    return fields;
  }

  async function startUpload(ev) {
    ev.preventDefault();
    const file = chosenFile();
    if (!file) { toast("Choose the trial balance file first."); return; }
    // First the file is only looked at: the next screen shows its worksheets and columns
    // for the accountant to confirm. Nothing is imported before that.
    const fields = formFields();
    $("toast").classList.add("hidden"); // an earlier message is about an earlier attempt
    $("start-button").disabled = true;
    showWorking({ done: 0, total: 0 });
    let reply;
    try {
      reply = await sendFile(previewRequest(file, fields));
    } finally {
      $("start-button").disabled = false;
    }
    if (!reply.ok) { showFailed(refusal(reply.data)); return; }
    const preview = reply.data;
    const named = preview.chosen ? preview.chosen.name : preview.suggested;
    const first = named === null ? null : preview.sheets.find((s) => s.name === named) || null;
    S.importing = { file, fields, preview };
    startSheet(first);
    showConfirm();
    // The file does not say its period: the cursor waits where the year is typed. Else its
    // currency, if that is asked.
    if (first && !S.importing.period.to) $("cf-to").focus();
    else if ($("cf-currency")) $("cf-currency").focus();
  }

  function startSheet(sheet) {
    // Everything the screen states for one worksheet, from what the server read and proved.
    const I = S.importing;
    const reading = readingOf(I.preview, sheet);
    I.choice = sheetChoice(sheet, reading);
    I.period = sheetPeriod(I.preview, sheet);
    I.money = sheetCurrency(I.preview, sheet);
    I.summaryAnswer = null; // "all": they are summary rows; "none": they are accounts
    I.checked = null; // the check of columns chosen by hand, and the one on its way
    I.checking = null;
    I.open = openParts(I.preview, sheet, reading, I.period, I.money);
  }

  function readingOf(preview, sheet) {
    const i = sheet && preview.readings ? preview.sheets.indexOf(sheet) : -1;
    return i >= 0 ? preview.readings[i] : null;
  }

  function shownReading(I) {
    // The reading the screen states: the server's own, or, for columns the accountant chose,
    // the check of those columns once it has come back (null while it is on its way).
    const sheet = I.preview.sheets.find((s) => s.name === I.choice.sheet) || null;
    if (!I.choice.edited) return readingOf(I.preview, sheet);
    return I.checked && I.checked.key === checkKey(I) ? I.checked.reading : null;
  }

  function checkFields(I) {
    // What the server reads the file with: the columns chosen and the currency confirmed.
    const fields = importFields(I.preview, I.choice);
    if (I.money && I.money.value && !(I.money.from_column && I.choice.cols.currency !== undefined)) {
      fields.confirmed_currency = I.money.value;
    }
    return fields;
  }

  function checkKey(I) {
    return JSON.stringify(checkFields(I));
  }

  async function checkColumns() {
    // Columns chosen by hand are read by the server as the import will read them, before the
    // import: the screen then shows their control totals and the rows that may be summary
    // accounts, and the import is tied to them (F-04). A later change wins over an earlier reply.
    const I = S.importing;
    if (!I || !I.choice.edited || importProblem(I.choice)) return;
    const key = checkKey(I);
    if (I.checked && I.checked.key === key && !I.checked.retry) { I.checking = null; return; } // a reply in flight is for other columns: dropped
    if (I.checking === key) return;
    I.checking = key;
    const request = uploadRequest(I.file, Object.assign({}, I.fields, checkFields(I)));
    request.url = request.url.replace("/api/upload?", "/api/upload/columns?");
    let reply;
    try {
      reply = await sendFile(request);
    } catch (err) {
      if (S.importing === I && I.checking === key) I.checking = null;
      throw err;
    }
    // Dropped: another file, other columns since, or the accountant left this screen.
    if (S.importing !== I || I.checking !== key || $("confirm").classList.contains("hidden")) return;
    I.checking = null;
    const said = refusal(reply.data);
    const reading = reply.ok ? reply.data
      : { proven: false, summary: null, notes: [], questions: said.problems.length ? said.problems : [said.message] };
    // A refusal that names what to fix in the file (422) stands until something changes; any
    // other failure is asked again the next time these fields are checked.
    I.checked = { key, reading: Object.assign({ byHand: true }, reading), retry: !reply.ok && reply.status !== 422 };
    I.summaryAnswer = null; // the rows asked about are those of the columns now chosen
    const focused = document.activeElement && document.activeElement.id;
    showConfirm();
    const again = focused && $("confirm-card").querySelector(`#${focused}`);
    if (again) again.focus(); // the accountant may be typing the period or the currency
  }

  function sheetCurrency(preview, sheet) {
    const i = sheet && preview.currencies ? preview.sheets.indexOf(sheet) : -1;
    if (i < 0) return null;
    return Object.assign({}, preview.currencies[i]);
  }

  function openParts(preview, sheet, reading, period, money) {
    // A part of the screen is open (its controls shown) when it holds a question; else it
    // is one line with Change. Nothing proven is asked again.
    const proven = Boolean(reading && (reading.proven || reading.summary));
    return {
      sheet: Boolean(preview.workbook) && !(sheet && proven),
      period: !period.to || period.choices.length > 0,
      currency: Boolean(money) && (money.ask || (!money.value && !money.from_column)),
      columns: !proven,
    };
  }

  // ---------- the import screen: the worksheet, the column titles and the columns ----------
  // Nothing here is decided for the accountant: the server says what it recognised, the screen
  // shows it with the first rows of the file, and the import is told only what was confirmed.
  const FIELD_WORDS = { code: "Account code", name: "Account name", debit: "Debit", credit: "Credit", balance: "Balance", currency: "Currency" };
  const KIND_WORDS = { table: "Looks like a trial balance", partial: "Some column titles recognised", other: "No trial balance table found", empty: "Empty", too_large: "Too large to read" };

  function columnLetter(index) {
    // 0 is A, 25 is Z, 26 is AA: the letters Excel shows above the columns.
    let n = index + 1;
    let out = "";
    while (n > 0) {
      out = String.fromCharCode(65 + ((n - 1) % 26)) + out;
      n = Math.floor((n - 1) / 26);
    }
    return out;
  }

  function sheetChoice(sheet, reading) {
    // Where the screen starts for one worksheet: what the server read on it by its content
    // and proved (or this client's layout of last time, proved again); failing that, the
    // layout confirmed at this client's last import of a file with the same titles, or what
    // was recognised on it, to confirm or correct. No worksheet (null) when the accountant
    // must choose one first.
    const read = reading && reading.columns && reading.header_row ? reading : null;
    const kept = !read && sheet && sheet.remembered ? sheet.remembered : null;
    const cols = read ? read.columns : kept ? kept.columns : sheet ? sheet.columns : {};
    const headerRow = read ? read.header_row : kept ? kept.header_row : sheet && sheet.header_row ? sheet.header_row : null;
    return {
      sheet: sheet ? sheet.name : null,
      headerRow,
      amounts: cols.balance === undefined ? "dc" : "balance",
      cols: Object.assign({}, cols),
      sign: read ? read.balance_sign || null : kept ? kept.balance_sign : null,
      remembered: read ? Boolean(read.remembered) : Boolean(kept),
      edited: false,
    };
  }

  function amountFields(choice) {
    return choice.amounts === "balance" ? ["balance"] : ["debit", "credit"];
  }

  function importProblem(choice) {
    // What is still to choose before the file can be imported, as one sentence; "" when nothing.
    if (choice.sheet === null) return "Choose the worksheet that holds the trial balance.";
    if (!choice.headerRow) return "Choose the row that holds the column titles.";
    const needed = ["code", "name"].concat(amountFields(choice));
    const missing = needed.filter((f) => choice.cols[f] === undefined);
    if (missing.length) return `Choose the column for: ${missing.map((f) => FIELD_WORDS[f]).join(", ")}.`;
    // The code and the name may share one column: each cell is then a code and a name.
    const used = needed.concat(choice.cols.currency === undefined ? [] : ["currency"])
      .filter((f) => !(f === "name" && choice.cols.name === choice.cols.code)).map((f) => choice.cols[f]);
    if (new Set(used).size !== used.length) return "The same column is chosen twice. Each column can be used once.";
    if (choice.amounts === "balance" && !choice.sign) return "Choose whether a positive amount is a debit or a credit.";
    return "";
  }

  function importFields(preview, choice) {
    // What the import is told: the worksheet, the row of the titles and each column, exactly
    // as confirmed on the screen.
    const fields = { header_row: String(choice.headerRow) };
    if (preview.workbook) fields.sheet = choice.sheet;
    for (const f of ["code", "name", "currency"].concat(amountFields(choice))) {
      if (choice.cols[f] !== undefined) fields[`col_${f}`] = String(choice.cols[f]);
    }
    if (choice.amounts === "balance") fields.balance_sign = choice.sign;
    return fields;
  }

  function sheetsHtml(preview, choice) {
    // One line per worksheet, in the workbook's order, with what it holds. An empty one, or
    // one too large to read, cannot be chosen.
    const lines = preview.sheets.map((s, i) => {
      const off = s.kind === "empty" || s.kind === "too_large";
      const words = KIND_WORDS[s.kind] + (s.hidden ? " · Hidden in the workbook" : "");
      return `<label class="cf-sheet${off ? " off" : ""}"><input type="radio" name="cf-sheet" value="${i}"${s.name === choice.sheet ? " checked" : ""}${off ? " disabled" : ""}>` +
        `<b>${esc(s.label)}</b><span class="cf-kind k-${s.kind}">${esc(words)}</span></label>`;
    });
    return `<h2>Worksheet</h2><div class="cf-sheets" role="radiogroup" aria-label="Worksheet">${lines.join("")}</div>`;
  }

  function columnsHtml(sheet, choice, currency) {
    // The row of the column titles, how the amounts are laid out, and one list per field
    // offering every column by its letter and its title.
    // The titles the server read for its own row (two title rows combined); for another
    // row the accountant chose, that row's cells.
    const header = sheet.rows.find((r) => r.number === choice.headerRow);
    const titles = choice.headerRow === sheet.header_row && (sheet.titles || []).length ? sheet.titles : header ? header.cells : [];
    const rowOptions = sheet.rows.map((r) => `<option value="${r.number}"${r.number === choice.headerRow ? " selected" : ""}>Row ${r.number}</option>`).join("");
    const columnOptions = (field) => Array.from({ length: sheet.width }, (_, i) =>
      `<option value="${i}"${choice.cols[field] === i ? " selected" : ""}>${esc(columnLetter(i) + (titles[i] ? ` · ${titles[i]}` : ""))}</option>`).join("");
    const pick = (field, none) => `<label>${FIELD_WORDS[field]}<select data-col="${field}"><option value="">${esc(none)}</option>${columnOptions(field)}</select></label>`;
    const radio = (name, value, chosen, words) => `<label><input type="radio" name="${name}" value="${value}"${chosen === value ? " checked" : ""}>${words}</label>`;
    const sign = choice.amounts !== "balance" ? "" : '<div class="cf-choice" role="radiogroup" aria-label="Sign of the balance">' +
      radio("cf-sign", "debit_positive", choice.sign, "A positive amount is a debit") +
      radio("cf-sign", "credit_positive", choice.sign, "A positive amount is a credit") + "</div>";
    return "<h2>Columns</h2>" +
      `<div class="fields"><label>Column titles are on<select id="cf-header"><option value="">Choose the row</option>${rowOptions}</select></label></div>` +
      '<div class="cf-choice" role="radiogroup" aria-label="Amounts">' +
      radio("cf-amounts", "dc", choice.amounts, "A debit column and a credit column") +
      radio("cf-amounts", "balance", choice.amounts, "One balance column") + "</div>" +
      `<div class="fields">${pick("code", "Choose the column")}${pick("name", "Choose the column")}` +
      amountFields(choice).map((f) => pick(f, "Choose the column")).join("") +
      `${pick("currency", `Not in the file (${currency} is used)`)}</div>${sign}`;
  }

  function notesHtml(sheet, choice) {
    // What the screen must say about its pre-filled choice: read as at the last import, or
    // why a column was left for the accountant.
    const lines = choice.remembered
      ? ["Read the same way as this client's last import. Check the columns before importing."]
      : sheet.messages || [];
    return lines.map((m) => `<p class="cf-note" role="note">${esc(m)}</p>`).join("");
  }

  function previewHtml(sheet, choice) {
    // The first rows of the worksheet exactly as they are in the file. The row of the titles
    // is marked, the rows above it are greyed (they are not read), and each chosen column
    // carries the name of what it will be read as.
    const read = {};
    for (const f of ["code", "name", "currency"].concat(amountFields(choice))) {
      const c = choice.cols[f];
      if (c !== undefined) read[c] = read[c] ? `${read[c]} and name` : FIELD_WORDS[f];
    }
    const letters = Array.from({ length: sheet.width }, (_, i) =>
      `<th>${columnLetter(i)}${read[i] ? `<span>${esc(read[i])}</span>` : ""}</th>`).join("");
    const rows = sheet.rows.map((r) => {
      const kind = r.number === choice.headerRow ? "hd" : (choice.headerRow && r.number < choice.headerRow ? "sk" : "");
      return `<tr class="${kind}"><th>${r.number}</th>${r.cells.map((c, i) => `<td${read[i] ? ' class="m"' : ""}>${esc(c)}</td>`).join("")}</tr>`;
    }).join("");
    return '<h2>The first rows of this worksheet</h2><div class="cf-preview">' +
      `<table class="pv"><thead><tr><th></th>${letters}</tr></thead><tbody>${rows}</tbody></table></div>` +
      '<p class="note">Shown as they are in your file, which is not changed. Rows above the column titles are not read.</p>';
  }

  // ---------- the period on the import screen ----------
  // The server reads the period from the file and the screen shows it filled in; it is typed
  // here when the file does not say. Two plain text fields, no calendar: a year alone is
  // enough. The server reads what is sent the same way and checks it again.
  function isoDate(y, m, d, rules) {
    // A real calendar day in a year the program accepts, as 2022-12-31; otherwise null.
    const t = new Date(Date.UTC(y, m - 1, d));
    if (t.getUTCFullYear() !== y || t.getUTCMonth() !== m - 1 || t.getUTCDate() !== d) return null;
    if (y < rules.first_year || y > rules.last_year) return null;
    return t.toISOString().slice(0, 10);
  }

  function typedDate(text, field, rules) {
    // One typed date, day first: 31122022, 311222, 31/12/2022, 31-12-22, 31.12.2022. A year
    // alone is its first day in From and its last day in To. null when it is not a date.
    const s = text.trim();
    let m = /^(\d{4})$/.exec(s);
    if (m) return field === "from" ? isoDate(Number(m[1]), 1, 1, rules) : isoDate(Number(m[1]), 12, 31, rules);
    m = /^(\d{4})-(\d{1,2})-(\d{1,2})$/.exec(s);
    if (m) return isoDate(Number(m[1]), Number(m[2]), Number(m[3]), rules);
    m = /^(\d{2})(\d{2})(\d{4}|\d{2})$/.exec(s) || /^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4}|\d{2})$/.exec(s);
    if (!m) return null;
    let year = Number(m[3]);
    if (m[3].length === 2) year = 2000 + year <= rules.last_year ? 2000 + year : 1900 + year;
    return isoDate(year, Number(m[2]), Number(m[1]), rules);
  }

  function shortDate(iso) {
    // 2022-12-31 as 31/12/2022, the way the two fields show a date.
    return `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}`;
  }

  function defaultStart(end, signedEnds) {
    // The start of a period typed by its end alone: the day after the client's last signed
    // period before it, when that makes a period of one year or less; otherwise 1 January.
    const earlier = signedEnds.filter((d) => d < end);
    if (earlier.length) {
      const day = new Date(`${earlier[earlier.length - 1]}T00:00:00Z`);
      day.setUTCDate(day.getUTCDate() + 1);
      const start = day.toISOString().slice(0, 10);
      day.setUTCFullYear(day.getUTCFullYear() + 1);
      if (start < end && end < day.toISOString().slice(0, 10)) return start;
    }
    return `${end.slice(0, 4)}-01-01`;
  }

  function sheetPeriod(preview, sheet) {
    // What the screen opens with for one worksheet: the period the server read, as text in
    // the two fields, the line saying where it came from, and the two periods to pick
    // between when the file and the engagement disagree.
    const p = sheet ? preview.periods[preview.sheets.indexOf(sheet)] : null;
    return {
      from: p && p.start ? shortDate(p.start) : "",
      to: p && p.end ? shortDate(p.end) : "",
      note: p ? p.note : "",
      choices: p ? p.choices : [],
      typed: false,
    };
  }

  function badDate(which, example, rules) {
    return `The ${which} of the period is not a date the program can use. Type the day, the month and the year, for example ${example}, with a year from ${rules.first_year} to ${rules.last_year}.`;
  }

  function periodCheck(period, rules) {
    // The two fields as dates, and what is wrong in a sentence, if anything. A year alone
    // in To is that whole year; an end with no start gets its start.
    const typedFrom = period.from.trim();
    const typedTo = period.to.trim();
    const to = typedDate(typedTo, "to", rules);
    let from = typedDate(typedFrom, "from", rules);
    if (to && /^\d{4}$/.test(typedTo)) from = `${to.slice(0, 4)}-01-01`;
    else if (to && !typedFrom) from = defaultStart(to, rules.signed_ends);
    const out = { from, to, fromProblem: "", toProblem: "", problem: "" };
    if (typedFrom && !from) out.fromProblem = badDate("start", "01/01/2022", rules);
    if (typedTo && !to) out.toProblem = badDate("end", "31/12/2022", rules);
    if (!typedTo && period.typed) out.problem = "Type the end of the period, or only its year.";
    else if (from && to && from >= to) out.problem = "The period must start before it ends. Check the two dates.";
    else if (to && rules.signed_ends.includes(to)) out.problem = `The period ending ${longDate(to)} is already signed off for this client. Open it from Home to read it, or choose another period.`;
    out.ok = Boolean(from && to && !out.fromProblem && !out.toProblem && !out.problem);
    return out;
  }

  function periodHtml(period, rules) {
    // One row, "Period": From and To as plain text fields, each with its date in words
    // beside it once it is one (a swapped day and month is then seen before the import).
    const c = periodCheck(period, rules);
    const field = (id, label, hint, value, iso, problem) =>
      `<label>${label}<input id="cf-${id}" type="text" autocomplete="off" maxlength="40" placeholder="${hint}" value="${esc(value)}">` +
      `<span class="cf-words" id="cf-${id}-words">${iso && !problem ? esc(longDate(iso)) : ""}</span>` +
      `<span class="cf-bad" id="cf-${id}-problem" role="alert">${esc(problem)}</span></label>`;
    const choices = period.choices.map((p) =>
      `<button class="btn" type="button" data-period-start="${esc(p.start)}" data-period-end="${esc(p.end)}">Use ${esc(longDate(p.start))} to ${esc(longDate(p.end))}</button>`).join("");
    return `<h2>Period</h2><p class="cf-from-file" id="cf-period-note" role="note">${esc(period.note)}</p>` +
      (choices ? `<div class="cf-choice" id="cf-period-choices">${choices}</div>` : "") +
      `<div class="fields cf-period">${field("from", "From", "dd/mm/yyyy", period.from, c.from, c.fromProblem)}` +
      `${field("to", "To", "dd/mm/yyyy or the year", period.to, c.to, c.toProblem)}</div>` +
      `<p class="cf-wrong" id="cf-period-problem" role="status">${esc(c.problem)}</p>`;
  }

  function patchPeriod() {
    // The period row after a keystroke: the dates in words, what is wrong, and the import
    // button. The fields are not redrawn, so the cursor stays where it is.
    const I = S.importing;
    const c = periodCheck(I.period, I.preview.period_rules);
    for (const [id, iso, problem] of [["from", c.from, c.fromProblem], ["to", c.to, c.toProblem]]) {
      $(`cf-${id}-words`).textContent = iso && !problem ? longDate(iso) : "";
      $(`cf-${id}-problem`).textContent = problem;
    }
    $("cf-period-problem").textContent = c.problem;
    $("cf-import").disabled = Boolean(importBlocked(I));
  }

  function separated(digits) {
    // 31122022 as 31/12/2022, from the fifth digit on: four digits may be a year alone.
    return digits.length > 4 ? `${digits.slice(0, 2)}/${digits.slice(2, 4)}/${digits.slice(4)}` : digits;
  }

  function typePeriod(ev) {
    // A keystroke in From or To. Digits typed one after the other get their separators.
    // A date typed with its own separators (1/2/2022, 31-12-22) is left exactly as typed.
    const input = ev.target;
    const I = S.importing;
    if (I && input.id === "cf-currency") { typeCurrency(input); return; }
    if (!I || !["cf-from", "cf-to"].includes(input.id)) return;
    const v = input.value;
    const digits = v.replace(/\//g, "");
    const adding = typeof ev.inputType === "string" && ev.inputType.startsWith("insert");
    const ours = v === digits || v === separated(digits.slice(0, -1)) + digits.slice(-1);
    if (adding && ours && /^\d{5,8}$/.test(digits) && input.selectionStart === v.length) {
      input.value = separated(digits);
    }
    I.period[input.id === "cf-from" ? "from" : "to"] = input.value;
    I.period.typed = true;
    patchPeriod();
  }

  function commitPeriod() {
    // Leaving a field, or Enter: what was typed is written out in full. A year alone in To
    // becomes the whole year; an end typed alone gets its start. True when the period can
    // be imported as it now stands.
    const I = S.importing;
    if (!I) return false;
    const c = periodCheck(I.period, I.preview.period_rules);
    if (!$("cf-to")) return c.ok; // stated on one line: already a whole period
    if (c.to) I.period.to = shortDate(c.to);
    if (c.from) I.period.from = shortDate(c.from);
    $("cf-from").value = I.period.from;
    $("cf-to").value = I.period.to;
    patchPeriod();
    return c.ok;
  }

  function choosePeriod(start, end) {
    // One of the two periods offered when the file and the engagement disagree.
    const I = S.importing;
    I.period.from = shortDate(start);
    I.period.to = shortDate(end);
    showConfirm();
    $("cf-import").focus();
  }

  function periodWords(e) {
    // The period in the top bar and on Home; an engagement gets its period at the import.
    return e.period_start && e.period_end ? `${e.period_start} to ${e.period_end}` : "Period not set yet";
  }

  const ALL_OPEN = { open: { sheet: true, period: true, currency: false, columns: true }, money: null, reading: null };
  const BAD_CURRENCY = "This currency is not one the program knows. Type its three-letter code, for example LBP or USD.";

  function lineHtml(part, what, value, how) {
    // One thing that was read, stated: what it is, its value, how it was found, and Change.
    return `<div class="cf-line" id="cf-line-${part}"><span class="cf-what">${esc(what)}</span>` +
      `<span class="cf-value">${esc(value)}</span><span class="cf-how">${esc(how)}</span>` +
      `<button class="btn cf-change" type="button" data-change="${part}">Change</button></div>`;
  }

  function currencyCheck(money, choice, preview) {
    // The currency as it will be imported, and what is wrong with it, if anything.
    if (!money) return { ok: true, problem: "" };
    if (money.from_column && choice.cols.currency !== undefined) return { ok: true, problem: "" };
    const code = (money.value || "").trim().toUpperCase();
    if (!code) return { ok: false, problem: "" };
    const known = (preview.known_currencies || []).includes(code);
    return { ok: known, problem: known ? "" : BAD_CURRENCY };
  }

  function currencyHtml(money, choice, preview) {
    const c = currencyCheck(money, choice, preview);
    const choices = (money.choices || []).map((code) =>
      `<button class="btn" type="button" data-currency="${esc(code)}">Use ${esc(code)}</button>`).join("");
    return `<h2>Currency</h2><p class="cf-from-file" id="cf-currency-note" role="note">${esc(money.note)}</p>` +
      (choices ? `<div class="cf-choice">${choices}</div>` : "") +
      '<div class="fields cf-period"><label>Currency<input id="cf-currency" type="text" autocomplete="off" maxlength="8" ' +
      `placeholder="LBP or USD" value="${esc(money.value || "")}"></label></div>` +
      `<p class="cf-wrong" id="cf-currency-problem" role="status">${esc(c.problem)}</p>`;
  }

  function columnsWords(sheet, choice) {
    // "Account code A · Account name B · Debit F (DB Bal LL) · Credit G (CR Bal LL)".
    const titles = choice.headerRow === sheet.header_row && (sheet.titles || []).length ? sheet.titles
      : ((sheet.rows.find((r) => r.number === choice.headerRow) || {}).cells || []);
    const fields = ["code", "name"].concat(amountFields(choice)).concat(choice.cols.currency === undefined ? [] : ["currency"]);
    const seen = new Set();
    return fields.filter((f) => choice.cols[f] !== undefined).map((f) => {
      const c = choice.cols[f];
      const both = f === "code" && choice.cols.name === c;
      if (f === "name" && seen.has(c)) return null;
      seen.add(c);
      const title = titles[c] ? ` (${titles[c]})` : "";
      return `${both ? "Account code and name" : FIELD_WORDS[f]} ${columnLetter(c)}${title}`;
    }).filter(Boolean).join(" · ");
  }

  function grouped(amount) {
    // "900000.5" as "900,000.5": the figure is the file's own, only easier to read.
    const [whole, decimals] = String(amount).split(".");
    return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",") + (decimals === undefined ? "" : `.${decimals}`);
  }

  function readAs(reading, choice, answer) {
    // What the file imports to as the screen stands: the accounts and their control totals.
    // Null when that is not known: columns the accountant changed and not yet checked, a
    // question not answered.
    if (!reading || (choice.edited && !reading.byHand)) return null;
    if (reading.summary) return answer === "all" ? reading.summary.set_aside : answer === "none" ? reading.summary.kept : null;
    return reading.proven ? reading : null;
  }

  function totalsHtml(read) {
    // The control totals the accountant compares with the client's own trial balance.
    // Importing sends them back: the import is refused if it reads anything else.
    if (!read || read.adds_up === false || read.total_debit == null) return "";
    return `<p class="cf-totals" id="cf-totals"><b>Control totals:</b> ${read.accounts} accounts · total debits ${esc(grouped(read.total_debit))} · ` +
      `total credits ${esc(grouped(read.total_credit))}. Compare them with the client's trial balance. Importing confirms them.</p>`;
  }

  function proofHtml(reading, choice, answer) {
    // What was checked: for the columns the server read, or for those the accountant chose
    // once the server has read them.
    if (choice.edited && !reading && !importProblem(choice)) {
      return '<p class="cf-proof" id="cf-proof" role="status">Reading the file with the columns you chose…</p>';
    }
    if (!reading || !(reading.proven || reading.summary)) return "";
    const read = readAs(reading, choice, answer);
    if (!read || read.adds_up === false) return "";
    const parts = [`${read.accounts} accounts read`, "debits equal credits"];
    if (reading.summary_accounts) parts.push(`${reading.summary_accounts} summary accounts left out as confirmed`);
    if (reading.summary && answer === "all") parts.push(`${reading.summary.candidates.length} summary rows left out, as you said`);
    if (reading.summary && answer === "none") parts.push(`${reading.summary.candidates.length} rows imported as accounts, as you said`);
    if (reading.balance_agrees) parts.push("the balance column agrees with the debit and credit read");
    if (read.totals_checked) parts.push("the totals row equals the accounts");
    return `<p class="cf-proof" id="cf-proof"><b>Checked:</b> ${esc(parts.join("; "))}.</p>` + totalsHtml(read);
  }

  function summaryHtml(reading, choice, answer) {
    // Rows that may be totals of the accounts under them. The program never decides: the
    // accountant says, and the answer is recorded with the import.
    const radio = (value, words) => `<label><input type="radio" name="cf-summary" value="${value}"${answer === value ? " checked" : ""}>${words}</label>`;
    const choices = '<div class="cf-choice" role="radiogroup" aria-label="Summary rows">' +
      radio("all", "They are summary rows. Leave them out.") + radio("none", "They are accounts. Import them.") + "</div>";
    if (!reading || !reading.summary) return ""; // columns chosen by hand: asked once they are read
    const asked = reading.summary;
    const n = asked.candidates.length;
    const what = (c) => c.heading ? "no amount" : c.equals ? "equals the accounts under it" : "does not equal the accounts under it";
    const rows = asked.candidates.map((c) => `<li>Row ${c.row} · ${esc(c.code)} · ${what(c)}</li>`).join("");
    const without = asked.set_aside.totals_checked && !asked.kept.totals_checked;
    const withThem = asked.kept.totals_checked && !asked.set_aside.totals_checked;
    const corroborates = without ? "The totals row of your file equals the accounts without these rows."
      : withThem ? "The totals row of your file equals the accounts with these rows." : "";
    const read = readAs(reading, choice, answer);
    const wrong = read && read.adds_up === false ? "Read this way, debits do not equal credits. Choose the other answer, or check the file." : "";
    return "<h2>Summary rows</h2>" +
      `<p class="cf-wrong" id="cf-summary-ask" role="alert">${n} ${n === 1 ? "row" : "rows"} may be totals of the accounts under them. Imported as accounts, their amounts would be counted twice. Say what they are.</p>` +
      `<details class="cf-rows"><summary>Show the ${n} ${n === 1 ? "row" : "rows"}</summary><ul>${rows}</ul></details>` +
      (corroborates ? `<p class="cf-note" id="cf-summary-totals" role="note">${corroborates}</p>` : "") + choices +
      `<p class="cf-wrong" id="cf-summary-problem" role="status">${wrong}</p>`;
  }

  function questionsHtml(reading, choice, sheet) {
    // What did not add up, or could not be decided, for the columns as the server read them.
    // A sentence the worksheet's own notes already say is not said twice.
    if (!reading || (choice.edited && !reading.byHand) || !reading.questions.length || reading.summary) return "";
    const said = new Set((sheet && sheet.messages) || []);
    return reading.questions.filter((q) => !said.has(q)).map((q) => `<p class="cf-wrong" role="alert">${esc(q)}</p>`).join("");
  }

  function sheetPart(preview, choice, view) {
    const chosen = preview.chosen || { name: preview.suggested, note: "" };
    const sheet = preview.sheets.find((s) => s.name === choice.sheet) || null;
    if (view.open.sheet || !sheet) {
      const asked = chosen.name === null && chosen.note ? `<p class="cf-wrong" role="alert">${esc(chosen.note)}</p>` : "";
      return sheetsHtml(preview, choice) + asked;
    }
    const how = chosen.note || (preview.sheets.length > 1 ? "The worksheet whose figures add up" : "The only worksheet");
    return lineHtml("sheet", "Worksheet", sheet.label, how);
  }

  function periodPart(period, preview, view) {
    const c = periodCheck(period, preview.period_rules);
    if (view.open.period || !c.ok) return periodHtml(period, preview.period_rules);
    return lineHtml("period", "Period", `${longDate(c.from)} to ${longDate(c.to)}`, period.note);
  }

  function currencyPart(money, choice, preview, view) {
    if (!money) return "";
    if (view.open.currency || !currencyCheck(money, choice, preview).ok) return currencyHtml(money, choice, preview);
    const value = money.from_column && choice.cols.currency !== undefined ? `Column ${columnLetter(choice.cols.currency)}` : money.value;
    return lineHtml("currency", "Currency", value, money.note);
  }

  function columnsPart(sheet, choice, money, view) {
    const reading = view.reading;
    const label = money && money.value ? money.value : "the currency above";
    if (view.open.columns) {
      return questionsHtml(reading, choice, sheet) + notesHtml(sheet, choice) + columnsHtml(sheet, choice, money ? label : view.currency) + previewHtml(sheet, choice);
    }
    const how = reading && reading.notes.length ? reading.notes.join(" ") : "Found by what each column holds";
    return lineHtml("columns", "Columns", columnsWords(sheet, choice), how);
  }

  function importBlocked(I) {
    // Why the import button is off, or "" when it is on. Columns whose figures did not add up
    // keep it off until something is changed: the import would be refused for the same reason.
    const period = periodCheck(I.period, I.preview.period_rules);
    const money = currencyCheck(I.money, I.choice, I.preview);
    // Columns chosen by hand wait for the server to read them: the import is tied to what it read.
    const reading = "reading" in I ? I.reading : shownReading(I);
    const checking = Boolean(I.choice.edited && !reading);
    const asked = Boolean(reading && reading.summary);
    const failed = Boolean(reading && !reading.proven && !reading.summary && reading.questions && reading.questions.length);
    const read = readAs(reading, I.choice, I.summaryAnswer);
    const unanswered = asked && !I.summaryAnswer;
    const wrong = asked && read && read.adds_up === false;
    return importProblem(I.choice) || (!period.ok ? "period" : "") || (!money.ok ? "currency" : "") ||
      (checking ? "checking" : "") || (failed || wrong ? "figures" : "") || (unanswered ? "summary" : "");
  }

  function confirmHtml(preview, choice, fileName, currency, period, view) {
    // What was read from the file, stated part by part. A part that holds a question shows
    // its controls; a part that was proven is one line with Change. With no ``view`` (an
    // earlier caller), every part is shown open.
    const v = Object.assign({ currency }, view || ALL_OPEN);
    const sheet = preview.sheets.find((s) => s.name === choice.sheet) || null;
    const problem = importProblem(choice);
    const blocked = importBlocked({ preview, choice, period, money: v.money, summaryAnswer: v.summaryAnswer || null, reading: v.reading || null });
    const off = Boolean(blocked) || !sheet;
    return "<h1>Check the file before importing</h1>" +
      '<p class="lead">This is what was read from your file. Check it, change what is wrong, then import. This only says where the figures are in your file. ' +
      "Which statement line each account goes to is checked on the next screen.</p>" +
      `<p class="cf-file">${esc(fileName)}</p>` +
      (preview.workbook ? sheetPart(preview, choice, v) : "") +
      (sheet ? periodPart(period, preview, v) + currencyPart(v.money, choice, preview, v) + columnsPart(sheet, choice, v.money, v) +
        summaryHtml(v.reading, choice, v.summaryAnswer || null) + proofHtml(v.reading, choice, v.summaryAnswer || null) : "") +
      (problem ? `<p class="cf-todo" role="status">${esc(problem)}</p>` : "") +
      '<div class="actions"><button class="btn" id="cf-back" type="button">Back</button>' +
      `<button class="btn btn-accent" id="cf-import" type="button"${off ? " disabled" : ""}>Import trial balance</button></div>`;
  }

  function showConfirm() {
    const I = S.importing;
    const view = { open: I.open, money: I.money, summaryAnswer: I.summaryAnswer, reading: shownReading(I) };
    $("confirm-card").innerHTML = confirmHtml(I.preview, I.choice, I.file.name, I.money && I.money.value, I.period, view);
    showScreen("confirm");
  }

  function changePart(part) {
    // "Change" on one line: that part's controls are shown, its first one in focus.
    const I = S.importing;
    I.open[part] = true;
    showConfirm();
    const first = { sheet: 'input[name="cf-sheet"]:checked', period: "#cf-to", currency: "#cf-currency", columns: "#cf-header" }[part];
    const control = $("confirm-card").querySelector(first) || $("confirm-card").querySelector('input[name="cf-sheet"]');
    if (control) control.focus();
  }

  function chooseCurrency(code) {
    // One of the two currencies offered when the titles and the engagement disagree.
    S.importing.money.value = code;
    showConfirm();
    $("cf-import").focus();
    if (S.importing.choice.edited) guarded(checkColumns)(); // the currency is part of the check
  }

  function typeCurrency(input) {
    const I = S.importing;
    I.money.value = input.value.trim().toUpperCase();
    $("cf-currency-problem").textContent = input.value.trim() ? currencyCheck(I.money, I.choice, I.preview).problem : "";
    $("cf-import").disabled = Boolean(importBlocked(I));
    // A typed currency is part of the check (not when the file's own currency column is read):
    // what was checked no longer holds until the server has read the file again.
    if (I.choice.edited && !(I.money.from_column && I.choice.cols.currency !== undefined)) {
      for (const id of ["cf-proof", "cf-totals"]) { const stale = $(id); if (stale) stale.remove(); }
    }
  }

  function changeImport(target) {
    // One change on the import screen. Choosing another worksheet starts again from what was
    // recognised on that one; nothing chosen for the first carries over.
    const I = S.importing;
    if (!I) return;
    const choice = I.choice;
    if (target.id === "cf-from" || target.id === "cf-to") { commitPeriod(); return; }
    if (target.id === "cf-currency") {
      if (choice.edited && currencyCheck(I.money, choice, I.preview).ok) guarded(checkColumns)();
      return;
    }
    if (target.name === "cf-summary") {
      I.summaryAnswer = target.value;
      showConfirm();
      const again = $("confirm-card").querySelector(`[name="cf-summary"][value="${target.value}"]`);
      if (again) again.focus();
      return;
    }
    if (target.name === "cf-sheet") {
      startSheet(I.preview.sheets[Number(target.value)]);
      I.open.sheet = true; // the list stays in view after a choice made in it
    }
    else if (target.id === "cf-header") choice.headerRow = target.value ? Number(target.value) : null;
    else if (target.name === "cf-amounts") choice.amounts = target.value;
    else if (target.name === "cf-sign") choice.sign = target.value;
    else if (target.dataset.col && target.value === "") delete choice.cols[target.dataset.col];
    else if (target.dataset.col) choice.cols[target.dataset.col] = Number(target.value);
    else return;
    if (target.name !== "cf-sheet") choice.edited = true; // what was proven no longer applies
    const again = target.id ? `#${target.id}` : target.dataset.col ? `[data-col="${target.dataset.col}"]` : `[name="${target.name}"][value="${target.value}"]`;
    showConfirm();
    const control = $("confirm-card").querySelector(again);
    if (control) control.focus();
    if (choice.edited) guarded(checkColumns)(); // the server reads the file with these columns
  }

  async function sendFile(request) {
    // The file to the server (to look at it, or to import it); the answer and whether it was accepted.
    let response;
    try {
      response = await fetch(request.url, request.init);
    } catch (err) {
      showFileBox();
      throw serverGone();
    }
    const data = await response.json().catch(() => null);
    return { ok: response.ok, status: response.status, data };
  }

  function refusal(data) {
    return { message: (data && data.message) || "The file could not be used.", problems: (data && data.problems) || [] };
  }

  async function importNow() {
    const I = S.importing;
    if (!I) return;
    const periodOk = commitPeriod();
    if (!periodOk || importBlocked(I)) return;
    const period = { period_from: I.period.from, period_to: I.period.to };
    if (I.money && I.money.value && !(I.money.from_column && I.choice.cols.currency !== undefined)) {
      period.confirmed_currency = I.money.value;
    }
    // The answer about summary rows, and what the accountant saw and approved: the number
    // of accounts and the control totals. The import is refused if it reads anything else.
    const read = readAs(shownReading(I), I.choice, I.summaryAnswer);
    if (I.summaryAnswer) period.summary_accounts = I.summaryAnswer;
    if (read) {
      period.approved_accounts = String(read.accounts);
      if (read.total_debit != null) { // null: rows in several currencies, no one total
        period.approved_total_debit = read.total_debit;
        period.approved_total_credit = read.total_credit;
      }
    }
    showWorking({ done: 0, total: 0 });
    const reply = await sendFile(uploadRequest(I.file, Object.assign({}, I.fields, importFields(I.preview, I.choice), period)));
    if (!reply.ok) { showFailed(refusal(reply.data)); return; }
    S.importing = null;
    await refreshStatus();
  }

  $("start-form").addEventListener("submit", guarded(startUpload));
  $("confirm-card").addEventListener("change", (ev) => changeImport(ev.target));
  $("confirm-card").addEventListener("input", typePeriod);
  $("confirm-card").addEventListener("keydown", guarded(async (ev) => {
    // Enter in From, To or Currency does what the import button does, once all is right.
    if (ev.key !== "Enter" || !["cf-from", "cf-to", "cf-currency"].includes(ev.target.id)) return;
    ev.preventDefault();
    const I = S.importing;
    // Columns chosen by hand and not yet read, or read and failed for a reason that may pass
    // (a lost connection): first the check, then Enter again. A currency the page itself
    // refuses is not sent.
    const unread = I && I.choice.edited && currencyCheck(I.money, I.choice, I.preview).ok &&
      (!shownReading(I) || (I.checked && I.checked.retry && I.checked.key === checkKey(I)));
    if (unread) { await checkColumns(); return; }
    await importNow();
  }));
  $("engagement-form").addEventListener("submit", guarded(createEngagement));
  $("open-file-input").addEventListener("change", guarded(async (ev) => {
    const file = ev.target.files && ev.target.files[0];
    ev.target.value = ""; // the same file can be chosen again
    if (file) await openEngagementFile(file);
  }));
  $("f-known").addEventListener("change", (ev) => {
    const chosen = ev.target.selectedOptions[0];
    lockCode(Boolean(chosen && chosen.value));
    // Another client than the one "Start next period" was clicked for: a plain new engagement.
    if (!chosen || chosen.value !== S.nextFor) { S.nextFor = ""; $("eng-lead").textContent = DIALOG_LEAD; }
    if (!chosen || !chosen.value) return; // "New client": what was typed stays as it is
    $("f-client").value = chosen.value;
    if (chosen.dataset.entity) $("f-entity").value = chosen.dataset.entity;
  });
  $("f-entity").addEventListener("input", () => {
    // A new client's code is suggested from its name while the code has not been typed.
    if ($("f-known").value || S.codeTyped) return;
    $("f-client").value = codeFrom($("f-entity").value);
  });
  $("f-client").addEventListener("input", () => { S.codeTyped = true; });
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
