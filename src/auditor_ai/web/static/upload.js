"use strict";
const byId = id => document.getElementById(id);
const drop = byId("drop");
const fields = {code:"Account code", name:"Account name", debit:"Debit", credit:"Credit", currency:"Currency"};
const status = byId("status");
const token = new URLSearchParams(location.hash.slice(1)).get("token");
let workbook;
let sheets = [];
let busy = false;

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

async function decide(session, finding, decision) {
  const query = new URLSearchParams({decision});
  const response = await fetch("/findings/" + session + "/" + finding + "?" + query, {
    method:"POST", headers:{"X-Review-Token":token}
  });
  if (!response.ok) throw new Error("The decision was not logged.");
  return response.json();
}

function showFindings(container, session, findings) {
  const panel = element("section", "");
  panel.className = "findings";
  panel.append(element("h3", "Import checks (proposals only; nothing is changed)"));
  for (const finding of findings) {
    const item = element("div", "");
    item.className = "finding " + finding.severity;
    const badge = element("span", finding.severity.toUpperCase());
    badge.className = "badge";
    const head = element("p", "");
    head.append(badge, document.createTextNode(" " + finding.id + " · " + finding.reason));
    item.append(head);
    if (finding.explanation) item.append(element("p", "Model wording: " + finding.explanation));
    const source = [];
    if (finding.reference) source.push(finding.reference);
    if (finding.sheet) source.push("Sheet " + finding.sheet);
    if (finding.rows.length) source.push("Row " + finding.rows.join(", "));
    if (finding.accounts.length) source.push("Accounts " + finding.accounts.join(", "));
    if (source.length) {
      const detail = element("p", source.join(" · "));
      detail.className = "source";
      item.append(detail);
    }
    const logged = element("span", "");
    const buttons = ["accept", "reject"].map(decision => {
      const button = element("button", decision === "accept" ? "Accept" : "Reject");
      button.type = "button";
      button.onclick = async () => {
        try {
          await decide(session, finding.id, decision);
          logged.textContent = " Logged: " + decision + "ed. No data was changed.";
        } catch (error) { logged.textContent = " " + error.message; }
      };
      return button;
    });
    item.append(...buttons, logged);
    panel.append(item);
  }
  container.append(panel);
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
    explain_checks:true,
  };
  for (const key of ["currency","year","entity","company_id","reviewer"]) {
    if (byId(key).value.trim()) params[key] = byId(key).value.trim();
  }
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
        if (data.findings) showFindings(result, data.session, data.findings);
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
