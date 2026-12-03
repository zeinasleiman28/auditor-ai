"""The page's static files: self-contained, CSP-clean, and shipped in the wheel."""

import json
import re
import shutil
import subprocess
import zipfile
from importlib import resources
from pathlib import Path
from typing import Any

import pytest

STATIC = Path(str(resources.files("auditor_ai.web") / "static"))
FILES = ("index.html", "app.css", "app.js")


def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def test_index_references_only_the_two_assets() -> None:
    html = read("index.html")
    refs = re.findall(r'\b(?:href|src)="([^"]*)"', html)
    assert sorted(refs) == ["./static/app.js", "/static/app.css"]
    scripts = re.findall(r"<script\b[^>]*>", html)
    assert scripts == ['<script src="./static/app.js">']  # no inline script
    assert "<style" not in html


@pytest.mark.parametrize("name", FILES)
def test_no_external_url_in_any_file(name: str) -> None:
    text = read(name)
    assert "http://" not in text
    assert "https://" not in text


UPLOAD_FILES = ("upload.html", "upload.css", "upload.js")


def test_the_upload_page_references_only_its_own_routes() -> None:
    html = read("upload.html")
    refs = re.findall(r'\b(?:href|src)="([^"]*)"', html)
    assert sorted(refs) == ["/auth/login", "/sample", "/static/upload.css", "/static/upload.js"]
    assert re.findall(r"<script\b[^>]*>", html) == ['<script src="/static/upload.js">']
    assert "<style" not in html
    assert re.search(r"\son[a-z]+=", html, re.IGNORECASE) is None


@pytest.mark.parametrize("name", UPLOAD_FILES)
def test_no_external_url_in_the_upload_page(name: str) -> None:
    assert "http://" not in read(name)
    assert "https://" not in read(name)


def test_the_upload_script_writes_text_never_html() -> None:
    """Firm names, emails and sheet names come from other people: shown as text only."""
    js = read("upload.js")
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert sink not in js


def test_index_has_no_inline_handlers_or_styles() -> None:
    html = read("index.html")
    assert re.search(r"\son[a-z]+=", html, re.IGNORECASE) is None
    assert re.search(r"\sstyle=", html, re.IGNORECASE) is None


def test_the_script_does_not_set_inline_styles() -> None:
    js = read("app.js")
    assert 'style="' not in js  # a style attribute in markup is blocked by the CSP


def js_function(name: str) -> str:
    """The source of one top-level function of app.js (two-space indented, closed by ``  }``)."""
    match = re.search(
        rf"\n  (?:async )?function {name}\([^)]*\) \{{\n(?:.*\n)*?  \}}\n", read("app.js")
    )
    assert match is not None, f"app.js has no function {name}"
    return match.group(0)


def run_node(tmp_path: Path, script: str) -> Any:
    """Run ``script`` under node and parse the JSON it prints; skipped when node is absent."""
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    path = tmp_path / "probe.js"
    path.write_text('"use strict";\n' + script, encoding="utf-8")
    completed = subprocess.run(  # noqa: S603 (fixed executable, a file this test wrote)
        [node, str(path)], check=False, capture_output=True, text=True, timeout=30
    )
    assert completed.returncode == 0, completed.stderr
    return json.loads(completed.stdout)


def test_move_focus_after_the_anchor_is_filtered_out(tmp_path: Path) -> None:
    """Shift+Arrow with an anchor the filter removed must extend from the focused row, not
    throw (Codex audit: ``visible[-1].code`` was a TypeError)."""
    script = f"""
const S = {{ focus: "B", anchor: "A", selected: new Set() }};
const visibleRows = () => [{{ code: "B" }}, {{ code: "C" }}];
{js_function("moveFocus")}
moveFocus(1, true);
console.log(JSON.stringify({{ focus: S.focus, anchor: S.anchor, selected: [...S.selected] }}));
"""
    result = run_node(tmp_path, script)
    assert result == {"focus": "C", "anchor": "B", "selected": ["B", "C"]}


def test_a_stale_lines_reply_is_discarded(tmp_path: Path) -> None:
    """Two line searches in flight: the reply to the older one arrives last and must be
    dropped (null), the newest one wins."""
    script = f"""
const pending = [];
const api = (method, path) => new Promise((resolve) => pending.push({{ path, resolve }}));
let linesSeq = 0;
{js_function("fetchLines")}
(async () => {{
  const first = fetchLines("512", "a");
  const second = fetchLines("512", "ab");
  pending[1].resolve([{{ line_id: "for-ab" }}]);
  pending[0].resolve([{{ line_id: "for-a" }}]);
  console.log(JSON.stringify(await Promise.all([first, second])));
}})();
"""
    assert run_node(tmp_path, script) == [None, [{"line_id": "for-ab"}]]


def test_the_filter_input_resets_the_selection_anchor() -> None:
    js = read("app.js")
    handler = re.search(r'\$\("filter"\)\.addEventListener\("input", [^\n]*', js)
    assert handler is not None
    assert "S.anchor = null" in handler.group(0)


def test_the_three_files_ship_in_the_wheel(tmp_path: Path) -> None:
    uv = shutil.which("uv")
    assert uv is not None, "uv is needed to build the wheel"
    completed = subprocess.run(  # noqa: S603 (fixed executable, fixed arguments)
        [uv, "build", "--wheel", "--out-dir", str(tmp_path)],
        check=False,
        capture_output=True,
        text=True,
        cwd=STATIC.parents[3],
    )
    assert completed.returncode == 0, completed.stderr
    wheels = list(tmp_path.glob("*.whl"))
    assert len(wheels) == 1
    names = set(zipfile.ZipFile(wheels[0]).namelist())
    for name in FILES:
        assert f"auditor_ai/web/static/{name}" in names


def test_the_empty_state_explains_the_current_view() -> None:
    render = js_function("render")
    assert "empty-state" in render
    assert "No accounts match this view." in render
