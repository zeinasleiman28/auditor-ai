"use strict";
const byId = id => document.getElementById(id);
const drop = byId("drop");
let busy = false;
async function openFile(file) {
  if (!file || busy) return;
  const token = new URLSearchParams(location.hash.slice(1)).get("token");
  const status = byId("status");
  if (!token) { status.textContent = "Open the full address printed in PowerShell."; return; }
  busy = true;
  byId("file").disabled = true;
  status.textContent = "Checking workbook and preparing account mappings…";
  try {
    const query = new URLSearchParams({filename:file.name, synthetic:byId("synthetic").checked});
    for (const key of ["currency","sheet","year","entity","reviewer"]) {
      if (byId(key).value.trim()) query.set(key, byId(key).value.trim());
    }
    const response = await fetch("/upload?" + query, {method:"POST",headers:{"X-Review-Token":token},body:file});
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Check the workbook settings and select your file again.");
    location.assign(data.url);
  } catch (error) { status.textContent = error.message; }
  finally { busy = false; byId("file").disabled = false; byId("file").value = ""; }
}
byId("file").onchange = event => openFile(event.target.files[0]);
drop.ondragover = event => { event.preventDefault(); drop.classList.add("active"); };
drop.ondragleave = () => drop.classList.remove("active");
drop.ondrop = event => { event.preventDefault(); drop.classList.remove("active"); openFile(event.dataTransfer.files[0]); };
