"""The page's static files: self-contained, CSP-clean, and shipped in the wheel."""

import re
import shutil
import subprocess
import zipfile
from importlib import resources
from pathlib import Path

import pytest

STATIC = Path(str(resources.files("auditor_ai.web") / "static"))
FILES = ("index.html", "app.css", "app.js")


def read(name: str) -> str:
    return (STATIC / name).read_text(encoding="utf-8")


def test_index_references_only_the_two_assets() -> None:
    html = read("index.html")
    refs = re.findall(r'\b(?:href|src)="([^"]*)"', html)
    assert sorted(refs) == ["/static/app.css", "/static/app.js"]
    scripts = re.findall(r"<script\b[^>]*>", html)
    assert scripts == ['<script src="/static/app.js">']  # no inline script
    assert "<style" not in html


@pytest.mark.parametrize("name", FILES)
def test_no_external_url_in_any_file(name: str) -> None:
    text = read(name)
    assert "http://" not in text
    assert "https://" not in text


def test_index_has_no_inline_handlers_or_styles() -> None:
    html = read("index.html")
    assert re.search(r"\son[a-z]+=", html, re.IGNORECASE) is None
    assert re.search(r"\sstyle=", html, re.IGNORECASE) is None


def test_the_script_sets_widths_through_the_cssom_not_style_attributes() -> None:
    js = read("app.js")
    assert 'style="' not in js  # a style attribute in markup is blocked by the CSP
    assert ".style.width" in js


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
