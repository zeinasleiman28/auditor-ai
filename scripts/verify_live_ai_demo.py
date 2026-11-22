"""Opt-in real Ollama/Chromium rehearsal. Synthetic fixtures only; never part of CI.

Run with the project's Python. No transport substitution, prompt changes, or model answers
are supplied here. References are opened only after each live proposal set is received.
Artifacts and isolated review state stay under the ignored out/live-ai-demo directory.
"""

# ruff: noqa: S101 -- this opt-in verification script deliberately uses test assertions.

import argparse
import ctypes
import json
import os
import socket
import subprocess
import sys
import time
from collections import Counter
from decimal import Decimal
from pathlib import Path
from typing import Any

import yaml
from openpyxl import load_workbook
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out" / "live-ai-demo"
MAX_REVIEW_WAIT_SECONDS = 1850


def api(page: Any, url: str, route: str) -> Any:
    base, _, token = url.partition("#token=")
    response = page.request.get(
        base.rstrip("/") + "/api/" + route, headers={"X-Review-Token": token}
    )
    assert response.ok, (route, response.status)
    return response.json()


def toast(page: Any, message: str) -> None:
    page.wait_for_function(
        "t => document.getElementById('toast').textContent.includes(t)", arg=message
    )


def start_program(folder: Path) -> tuple[subprocess.Popen[bytes], str]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = os.environ.copy()
    env.update(
        {
            "AUDITOR_AI_LLM_BACKEND": "local",
            "AUDITOR_AI_CLOUD_LLM_ENABLED": "false",
            "AUDITOR_AI_LOCAL_LLM_BASE_URL": "http://127.0.0.1:11434/v1",
            "AUDITOR_AI_LOCAL_LLM_API": "openai",
            "AUDITOR_AI_LOCAL_LLM_MODEL": "qwen2.5:7b-instruct",
            "AUDITOR_AI_LOCAL_LLM_TIMEOUT_SECONDS": "900",
            "AUDITOR_AI_LLM_BATCH_SIZE": "10",
            "AUDITOR_AI_LOG_LEVEL": "WARNING",
            "AUDITOR_AI_PRIVATE_DATA_DIR": str(folder / "state"),
        }
    )
    log = folder / "application.log"
    with log.open("wb") as stream:
        process = subprocess.Popen(  # noqa: S603 (fixed local project entry point)
            [
                sys.executable,
                "-u",
                "-m",
                "auditor_ai.cli",
                "serve",
                "--agent",
                "--no-browser",
                "--port",
                str(port),
            ],
            cwd=ROOT,
            env=env,
            stdout=stream,
            stderr=stream,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("Review queue: "):
                return process, line.removeprefix("Review queue: ")
        if process.poll() is not None:
            raise RuntimeError("application exited before start; inspect local application.log")
        time.sleep(0.2)
    process.terminate()
    raise RuntimeError("application did not start within 30 seconds")


def correct(page: Any, code: str, line: str) -> None:
    page.click('#tabs .tab[data-tab="all"]')
    page.click(f'#rows .row[data-code="{code}"]')
    page.wait_for_selector(f'#panel .p-title .code:text-is("{code}")')
    page.click('#panel button[data-act="edit"]')
    page.wait_for_selector("#pick-q")
    page.fill(
        "#edit-note", "Synthetic rehearsal: checked the account against reference classification"
    )
    page.click(f'#panel .popt[data-line="{line}"]')
    page.click('button[data-act="save-edit"]')
    toast(page, f"{code} changed")


def check_workbook(path: Path, reference: dict[str, Any]) -> dict[str, str]:
    book = load_workbook(path, data_only=True)
    mappings = {str(row[0]): row[2] for row in list(book["Mappings"].values)[1:]}
    assert mappings == reference["mappings"]
    values = {
        row[1]: Decimal(str(row[2]))
        for sheet in book.worksheets[1:3]
        for row in sheet.iter_rows(min_row=2, values_only=True)
        if row[1] and isinstance(row[2], (int, float))
    }
    expected = reference["figures"]
    checked = {
        "assets": values["sofp.assets"],
        "liabilities": values["sofp.liabilities"],
        "profit": values["pl.profit_loss"],
        "equity_including_profit": values["sofp.equity_including_profit"],
    }
    assert checked == {key: Decimal(value) for key, value in expected.items()}
    assert checked["assets"] == checked["liabilities"] + checked["equity_including_profit"]
    assert "Signed off by" in str(book["Cover"]["B6"].value)
    book.close()
    return {key: str(value) for key, value in checked.items()}


def rehearse(  # noqa: PLR0912, PLR0915 (linear browser rehearsal)
    browser: Any, name: str, resume: Path | None = None
) -> dict[str, Any]:
    folder = resume.resolve() if resume else OUT / (name + "-" + time.strftime("%Y%m%d-%H%M%S"))
    if resume is None:
        folder.mkdir(parents=True)
        process, url = start_program(folder)
    else:
        assert folder.resolve().is_relative_to(OUT.resolve())
        process, url = start_program(folder)
    page = browser.new_page(viewport={"width": 1400, "height": 1000})
    page.set_default_timeout(30_000)
    report: dict[str, Any] = (
        json.loads((folder / "results.json").read_text(encoding="utf-8"))
        if resume
        else {
            "fixture": name,
            "transport": "real local Ollama HTTP",
            "reference_sent_to_model": False,
        }
    )
    try:
        page.goto(url)
        if resume is not None:
            page.wait_for_selector("#saved-continue")
            page.click("#saved-continue")
        else:
            page.wait_for_selector("#start:not(.hidden)")
            page.set_input_files("#f-file", str(ROOT / "data" / "synthetic" / (name + ".csv")))
            for field, value in {
                "entity": "Synthetic local AI rehearsal",
                "client": name.replace("_", "-"),
                "start": "2025-01-01",
                "end": "2025-12-31",
                "currency": "USD",
                "reviewer": "Demo Accountant",
            }.items():
                page.fill("#f-" + field, value)
            page.click("#start-button")
            print(f"{name}: uploaded; waiting for real model", flush=True)
        began = time.perf_counter()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        while page.locator("#tabs .tab.active").count() == 0:
            page.wait_for_timeout(1500)
            status = api(page, url, "status")
            if status["phase"] in ("ready", "failed") or errors:
                page.wait_for_timeout(2000)
                if page.locator("#tabs .tab.active").count() == 0:
                    page.screenshot(path=str(folder / "transition-failure.png"), full_page=True)
                    report["browser_errors"] = errors
                    report["browser_text"] = page.locator("body").inner_text()
                    raise RuntimeError("Browser did not show completed review; inspect diagnostics")
            assert time.perf_counter() - began < MAX_REVIEW_WAIT_SECONDS
        if resume is None:
            report["upload_to_ready_seconds"] = round(time.perf_counter() - began, 3)
        report["browser_reopened_after_generation"] = resume is not None
        rows = api(page, url, "queue")["rows"]
        metrics = report["metrics"] if resume else api(page, url, "metrics")
        report["proposals_before_review"] = rows
        report["metrics"] = metrics
        report["model_request_seconds"] = round(sum(b["latency_s"] for b in metrics["batches"]), 3)
        report["sources"] = dict(Counter(row["source"] or "unresolved" for row in rows))
        report["engagement"] = api(page, url, "engagement")
        report["inconsistent_explanation_codes"] = [
            row["code"]
            for row in rows
            if any("explanation does not match" in flag for flag in row["flags"])
        ]
        page.screenshot(path=str(folder / "01-live-proposals.png"), full_page=True)
        # Only the observer opens the answer key, after the app/model have finished.
        reference = yaml.safe_load(
            (ROOT / "data" / "synthetic" / (name + ".truth.yaml")).read_text(encoding="utf-8")
        )
        expected = reference["mappings"]
        strict = [row["code"] for row in rows if row["line_id"] == expected[row["code"]]]
        acceptable = [
            row["code"]
            for row in rows
            if row["line_id"]
            in [expected[row["code"]], *reference.get("acceptable", {}).get(row["code"], [])]
        ]
        report.update(
            {
                "accounts": len(rows),
                "strict_correct": len(strict),
                "acceptable_correct": len(acceptable),
                "unresolved": [row["code"] for row in rows if row["line_id"] is None],
                "incorrect": [row["code"] for row in rows if row["code"] not in acceptable],
                "invalid_responses": [b for b in metrics["batches"] if b["outcome"] != "ok"],
            }
        )
        (folder / "results.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(
            f"{name}: {len(strict)}/{len(rows)} exact; {len(acceptable)}/{len(rows)} acceptable; "
            f"{report['upload_to_ready_seconds']} seconds; sources {report['sources']}",
            flush=True,
        )
        assert metrics["total_accounts"] == len(rows)
        assert all(row["source"] in (None, "agent") for row in rows)
        assert all(row["status"] not in ("auto_passed", "approved") for row in rows)
        corrections = []
        for row in rows:
            code = row["code"]
            if row["line_id"] != expected[code]:
                correct(page, code, expected[code])
                corrections.append(code)
            else:
                page.click('#tabs .tab[data-tab="all"]')
                page.click(f'#rows .row[data-code="{code}"]')
                page.wait_for_selector(f'#panel .p-title .code:text-is("{code}")')
                page.click('#panel button[data-act="approve"]')
                toast(page, f"{code} approved")
        if not corrections:
            # A valid presentation choice, explicitly reviewed then returned to the reference.
            alternate = "pl.other_expense_by_function"
            correct(page, "622", alternate)
            correct(page, "622", expected["622"])
            corrections.append("622")
            report["correction_note"] = (
                "All exact; demonstrated reviewed rent reclassification and return"
            )
        report["corrected_codes"] = corrections
        page.reload()
        page.wait_for_selector("#tabs .tab.active")
        after = api(page, url, "queue")["rows"]
        assert {row["code"]: row["line_id"] for row in after} == expected
        assert all(row["status"] == "approved" for row in after)
        assert list((folder / "state").rglob("*.json")) or list((folder / "state").rglob("*.yaml"))
        page.click("#nav-release")
        page.wait_for_selector("#so-button:not([disabled])")
        assert {chip.inner_text().strip() for chip in page.locator(".gates .chip").all()} == {"OK"}
        report["release_checks"] = api(page, url, "release")
        page.screenshot(path=str(folder / "02-checks.png"), full_page=True)
        page.fill("#so-name", "Demo Accountant")
        page.check("#so-confirm")
        page.click("#so-button")
        page.wait_for_selector("#release-view .locked")
        with page.expect_download() as download:
            page.click("#so-download")
        workbook = folder / "signed-statements.xlsx"
        download.value.save_as(str(workbook))
        report["verified_totals"] = check_workbook(workbook, reference)
        report["signed_workbook"] = str(workbook.relative_to(ROOT))
        report["workflow"] = "signed and reconciled"
        page.screenshot(path=str(folder / "03-signed.png"), full_page=True)
        print(f"{name}: signed Excel verified {report['verified_totals']}", flush=True)
        return report
    finally:
        (folder / "results.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        page.close()
        if process is not None:
            process.terminate()
            process.wait(timeout=20)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume-first", type=Path)
    parser.add_argument("--fixture", choices=("tb_small_usd", "tb_ar_mixed_usd"))
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    # Keep only this verification process awake; release the request when it finishes.
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            names = [args.fixture] if args.fixture else ["tb_small_usd", "tb_ar_mixed_usd"]
            results = [rehearse(browser, name, args.resume_first) for name in names]
            (OUT / "live-results.json").write_text(
                json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        finally:
            browser.close()
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
