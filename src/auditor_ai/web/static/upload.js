"use strict";
const byId = id => document.getElementById(id);
const drop = byId("drop");
const fields = {code:"Account code", name:"Account name", debit:"Debit", credit:"Credit", currency:"Currency"};
const status = byId("status");
const TOKEN_KEY = "auditor-ai-token";
const SIGNIN = {
  failed:"Sign-in did not finish. Try again.",
  refused:"Only a verified Google account can sign in.",
  unavailable:"The sign-in service is unavailable. Try again shortly.",
};
// The Google round trip comes back to "/" without the fragment, so this tab keeps the token.
function readToken() {
  const fromHash = new URLSearchParams(location.hash.slice(1)).get("token");
  try {
    if (fromHash) sessionStorage.setItem(TOKEN_KEY, fromHash);
    return fromHash || sessionStorage.getItem(TOKEN_KEY);
  } catch (error) { return fromHash; }
}
const token = readToken();
let workbook;
let sheets = [];
let busy = false;
let account = null;
let firmId = null;

function element(tag, text) {
  const item = document.createElement(tag);
  item.textContent = text;
  return item;
}

async function send(path, file, parameters = {}) {
  if (!token) throw new Error("Open the full address printed in PowerShell.");
  const query = new URLSearchParams({filename:file.name, ...parameters});
  const response = await fetch(path + "?" + query, {
    method:"POST", headers:{"X-Review-Token":token}, body:file
  });
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check the workbook settings.");
  return data;
}

function refreshSelection() {
  const all = sheets.length && sheets.every(sheet => sheet.toggle.checked);
  byId("select-all").textContent = all ? "Clear selection" : "Select all";
  byId("import").disabled = busy || !sheets.some(sheet => sheet.toggle.checked);
}

function showPreview(container, preview, sheet) {
  container.replaceChildren();
  const csv = /\.csv$/i.test(workbook.name);
  const header = element("input", "");
  header.type = "number";
  header.min = "1";
  header.value = String((preview.header ?? 0) + 1);
  header.disabled = csv;
  const headerLabel = element("label", "Header row");
  headerLabel.append(header);
  container.append(headerLabel);
  if (preview.header === null) {
    container.append(element("p", "Choose the header row and assign the four required columns."));
  }
  if (preview.account_tree) {
    container.append(element("p", "Detected LBP closing balances. Rows marked * are account rollups."));
  }

  const controls = Object.entries(fields).map(([key, name]) => {
    const label = element("label", name);
    const select = element("select", "");
    select.disabled = csv;
    label.append(select);
    container.append(label);
    return {key, select};
  });
  const table = element("table", "");
  const grid = element("div", "");
  grid.className = "preview-grid";
  grid.append(table);
  container.append(grid);
  function draw() {
    const row = Number(header.value) - 1;
    const headers = preview.rows[row] || [];
    for (const {key, select} of controls) {
      const selected = select.value || String(preview.columns[key] ?? "");
      select.replaceChildren(new Option(key === "currency" ? "Use workbook setting" : "Choose a column", ""));
      for (let column = 0; column < preview.width; column++) {
        select.append(new Option("Column " + (column + 1) + " · " + (headers[column] || "(blank)"), column));
      }
      select.value = selected;
    }
    table.replaceChildren();
    preview.rows.slice(Math.max(row, 0), Math.max(row, 0) + 6).forEach((cells, index) => {
      const line = table.insertRow();
      line.append(element("th", String(row + index + 1)));
      cells.forEach(value => line.append(element(index === 0 ? "th" : "td", value)));
    });
  }
  header.addEventListener("change", draw);
  draw();
  sheet.layout = () => {
    const row = Number(header.value) - 1;
    const columns = Object.fromEntries(controls.filter(({select}) => select.value !== "")
      .map(({key, select}) => [key, Number(select.value)]));
    if (!Number.isInteger(row) || row < 0 || Object.keys(fields).slice(0, 4).some(key => !(key in columns))
      || new Set(Object.values(columns)).size !== Object.values(columns).length) {
      throw new Error("Choose a header row and a different column for each required field.");
    }
    return csv ? "" : JSON.stringify([row, columns]);
  };
}

function addSheet(name, selected) {
  const wrapper = element("div", "");
  wrapper.className = "worksheet";
  const label = element("label", "");
  const toggle = element("input", "");
  toggle.type = "checkbox";
  toggle.checked = selected;
  label.append(toggle, document.createTextNode(" " + name));
  const details = element("details", "");
  details.append(element("summary", "Preview and columns"));
  const content = element("div", "");
  details.append(content);
  wrapper.append(label, details);
  byId("worksheets").append(wrapper);
  const sheet = {name, toggle};
  sheet.preview = async () => {
    if (sheet.layout) return;
    if (!sheet.loading) {
      const file = workbook;
      content.textContent = "Reading worksheet…";
      sheet.loading = send("/inspect", file, {sheet:name}).then(preview => {
        if (file === workbook) showPreview(content, preview, sheet);
      }).catch(error => {
        content.textContent = error.message;
        throw error;
      }).finally(() => { sheet.loading = null; });
    }
    await sheet.loading;
  };
  toggle.addEventListener("change", refreshSelection);
  details.addEventListener("toggle", () => {
    if (details.open) sheet.preview().catch(() => {});
  });
  return sheet;
}

async function openFile(file) {
  if (!file || busy) return;
  workbook = file;
  busy = true;
  byId("file").disabled = true;
  byId("selection").hidden = byId("import").hidden = true;
  byId("worksheets").replaceChildren();
  byId("results").replaceChildren();
  status.textContent = "Reading workbook…";
  try {
    const data = await send("/inspect", file);
    sheets = data.sheets.map(name => addSheet(name, data.sheets.length === 1));
    if (!sheets.length) throw new Error("This workbook has no worksheets.");
    byId("selected-file").textContent = file.name;
    byId("selection").hidden = byId("import").hidden = false;
    status.textContent = "";
  } catch (error) { status.textContent = error.message; }
  finally {
    busy = byId("file").disabled = false;
    byId("file").value = "";
    refreshSelection();
  }
}

byId("select-all").onclick = () => {
  const check = !sheets.every(sheet => sheet.toggle.checked);
  for (const sheet of sheets) sheet.toggle.checked = check;
  refreshSelection();
};

byId("import").onclick = async () => {
  if (busy) return;
  const selected = sheets.filter(sheet => sheet.toggle.checked);
  const params = {
    chart_map:byId("chart-map").checked,
    synthetic:byId("synthetic").checked,
    separate:sheets.length > 1,
  };
  for (const key of ["currency","year","entity","company_id","reviewer"]) {
    if (byId(key).value.trim()) params[key] = byId(key).value.trim();
  }
  if (firmId) params.firm_id = firmId;
  busy = byId("file").disabled = true;
  refreshSelection();
  const results = byId("results");
  results.replaceChildren();
  try {
    for (const sheet of selected) {
      status.textContent = "Checking " + sheet.name + "…";
      const result = element("li", sheet.name + " — ");
      results.append(result);
      try {
        await sheet.preview();
        const data = await send("/upload", workbook, {...params, sheet:sheet.name, layout:sheet.layout()});
        const link = element("a", "Open review");
        link.href = data.url;
        result.append(link);
        if (data.warning) result.append(element("p", data.warning));
      } catch (error) { result.append(document.createTextNode(error.message)); }
    }
    status.textContent = "";
  } finally {
    busy = byId("file").disabled = false;
    refreshSelection();
  }
};

byId("file").onchange = event => openFile(event.target.files[0]);
drop.ondragover = event => { event.preventDefault(); drop.classList.add("active"); };
drop.ondragleave = () => drop.classList.remove("active");
drop.ondrop = event => { event.preventDefault(); drop.classList.remove("active"); openFile(event.dataTransfer.files[0]); };

// --- Sign-in and audit firms (ADR 0009). With sign-in off, /account is 404 and none of this shows.

async function api(method, path, body) {
  if (!token) throw new Error("Open the full address printed in PowerShell.");
  const init = {method, headers:{"X-Review-Token":token}};
  if (body !== undefined) {
    init.headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const response = await fetch(path, init);
  if (response.status === 204) return null;
  let data = null;
  try { data = await response.json(); } catch (error) { data = null; }
  if (!response.ok) {
    const detail = data && data.detail;
    const message = typeof detail === "string" ? detail
      : Array.isArray(detail) && detail.length ? String(detail[0].msg).replace(/^Value error, /, "")
      : "Request refused (" + response.status + ").";
    const error = new Error(message);
    error.status = response.status;
    throw error;
  }
  return data;
}

function button(text, secondary) {
  const item = element("button", text);
  item.type = "button";
  if (secondary) item.className = "secondary";
  return item;
}

async function act(task, message, roster) {
  const note = byId("account-status");
  note.textContent = "";
  try {
    await task();
    note.textContent = message;
  } catch (error) { note.textContent = error.message; }
  await loadAccount();
  if (roster && byId("members").open) loadRoster().catch(error => { note.textContent = error.message; });
}

function renderInvitations(list) {
  const box = byId("invitations");
  box.replaceChildren();
  for (const item of list) {
    const row = element("p", item.firm_name + " (" + item.invited_by + ") invited you. ");
    row.className = "invitation";
    const accept = button("Accept");
    const decline = button("Decline", true);
    accept.onclick = () => act(async () => {
      firmId = (await api("POST", "/invitations/" + item.id + "/accept")).id;
    }, "You joined " + item.firm_name + ".");
    decline.onclick = () => act(() => api("POST", "/invitations/" + item.id + "/decline"), "Invitation declined.");
    row.append(accept, " ", decline);
    box.append(row);
  }
}

function selectedFirm() {
  return account && account.firms.find(firm => firm.id === firmId);
}

function render(data) {
  account = data;
  byId("signin").hidden = data.signed_in;
  byId("account").hidden = !data.signed_in;
  if (!data.signed_in) {
    byId("workspace").hidden = true;
    return;
  }
  byId("who").textContent = data.email;
  byId("reviewer-field").hidden = true;  // the review records the signed-in email
  renderInvitations(data.invitations);
  if (!selectedFirm()) firmId = data.firms.length ? data.firms[0].id : null;
  const select = byId("firm");
  select.replaceChildren(...data.firms.map(firm =>
    new Option(firm.name + (firm.role === "owner" ? " (owner)" : ""), firm.id)));
  if (firmId) select.value = firmId;
  byId("firm-row").hidden = !data.firms.length;
  byId("no-firm").hidden = data.firms.length > 0;
  byId("workspace").hidden = !firmId;
  const owner = Boolean(selectedFirm() && selectedFirm().role === "owner");
  byId("members").hidden = !owner;
  if (!owner) byId("members").open = false;
}

async function loadAccount() {
  try {
    render(await api("GET", "/account"));
  } catch (error) {
    if (error.status === 404) byId("workspace").hidden = false;  // sign-in is off
    else byId("notice").textContent = error.message;
  }
}

async function loadRoster() {
  const id = firmId;
  const roster = await api("GET", "/firms/" + id + "/roster");
  if (id !== firmId) return;
  byId("member-list").replaceChildren(...roster.members.map(member => {
    const item = element("li", member.email + " · " + member.role + " ");
    if (member.role !== "owner") {
      const remove = button("Remove", true);
      remove.onclick = () => {
        if (!confirm("Remove " + member.email + " from this firm?")) return;
        act(() => api("DELETE", "/firms/" + id + "/members/" + member.user_id), member.email + " was removed.", true);
      };
      item.append(remove);
    }
    return item;
  }));
  byId("pending-list").replaceChildren(...roster.invitations.map(invitation => {
    const item = element("li", invitation.email + " ");
    const cancel = button("Cancel", true);
    cancel.onclick = () => act(() => api("DELETE", "/firms/" + id + "/invitations/" + invitation.id), "Invitation cancelled.", true);
    item.append(cancel);
    return item;
  }));
}

byId("firm").onchange = event => {
  firmId = event.target.value;
  byId("members").open = false;
  render(account);
};
byId("members").addEventListener("toggle", () => {
  if (byId("members").open) loadRoster().catch(error => { byId("account-status").textContent = error.message; });
});
byId("create-firm").onclick = () => act(async () => {
  firmId = (await api("POST", "/firms", {name:byId("firm-name").value})).id;
  byId("firm-name").value = "";
  byId("create").open = false;
}, "Firm created. You are its owner.");
byId("invite").onclick = () => act(async () => {
  await api("POST", "/firms/" + firmId + "/invitations", {email:byId("invite-email").value});
  byId("invite-email").value = "";
}, "Invitation saved. Ask your colleague to sign in with that Google account.", true);
byId("signout").onclick = () => act(() => api("POST", "/auth/logout"), "Signed out.");

const outcome = new URLSearchParams(location.search).get("signin");
if (outcome) {
  byId("signin-status").textContent = Object.hasOwn(SIGNIN, outcome) ? SIGNIN[outcome] : SIGNIN.failed;
  history.replaceState(null, "", "/");
}
loadAccount();
