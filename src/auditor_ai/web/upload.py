"""Local workbook upload and review launcher."""

import argparse
import getpass
import hashlib
import io
import json
import secrets
import tempfile
import webbrowser
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, Any, Literal, TextIO

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from auditor_ai import cli
from auditor_ai.config import get_settings
from auditor_ai.ingest import ENGLISH, IngestError, IngestNote, load_trial_balance
from auditor_ai.ingest.checks import Finding, explain, run_checks
from auditor_ai.ingest.headers import (
    OPTIONAL_FIELDS,
    REQUIRED_FIELDS,
    HeaderError,
    HeaderMap,
    find_header,
)
from auditor_ai.ingest.reader import (
    MAX_COLUMNS,
    MAX_FILE_BYTES,
    RawSheet,
    ReadError,
    read_excel,
    worksheet_names,
)
from auditor_ai.mapping import PromptError, SavedMappingsError
from auditor_ai.mapping.factory import make_llm_client
from auditor_ai.mapping.llm import LLMError
from auditor_ai.taxonomy import TaxonomyError
from auditor_ai.web import server
from auditor_ai.web.app import SECURITY_HEADERS, TOKEN_HEADER, create_app

STATIC = Path(__file__).parent / "static"
SAMPLE = STATIC / "Sample Trial Balance.xlsx"


def sheet_preview(raw: RawSheet, header: HeaderMap | None) -> dict[str, Any]:
    start = header.row_index if header else 0
    end = min(len(raw.rows), start + 6) if header else 20
    return {
        "header": header.row_index if header else None,
        "columns": dict(header.columns) if header else {},
        "width": max((len(row.cells) for row in raw.rows), default=0),
        "rows": [
            [str(cell)[:180] if cell is not None else "" for cell in row.cells]
            for row in raw.rows[:end]
        ],
        "account_tree": bool(header and header.ll_account_tree),
    }


def upload_app(token: str) -> FastAPI:  # noqa: PLR0915 (local endpoint declarations)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    session_findings: dict[str, tuple[Finding, ...]] = {}
    finding_decisions: list[dict[str, str]] = []
    app.state.finding_decisions = finding_decisions

    @app.get("/")
    def home() -> HTMLResponse:
        return HTMLResponse(
            (STATIC / "upload.html").read_text(encoding="utf8"), headers=SECURITY_HEADERS
        )

    @app.get("/sample")
    def sample() -> FileResponse:
        return FileResponse(SAMPLE, filename=SAMPLE.name)

    def check_caller(request: Request) -> None:
        if not secrets.compare_digest(
            request.headers.get(TOKEN_HEADER, "").encode(), token.encode()
        ):
            raise HTTPException(401, "Reopen the address printed in the terminal.")
        if request.headers.get("origin", "").removeprefix("http://") != request.headers.get("host"):
            raise HTTPException(403, "Invalid origin")

    async def read_upload(request: Request, filename: str) -> tuple[str, bytes]:
        check_caller(request)
        name = Path(filename).name
        if Path(name).suffix.lower() not in {".xls", ".xlsx", ".xlsm", ".csv"}:
            raise HTTPException(400, "Choose an Excel workbook or CSV file.")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_FILE_BYTES:
                raise HTTPException(413, "The workbook exceeds 10 MB.")
            body.extend(chunk)
        return name, bytes(body)

    @app.post("/inspect")
    async def inspect_workbook(
        request: Request, filename: str, sheet: str | None = None
    ) -> dict[str, Any]:
        name, body = await read_upload(request, filename)

        def inspect() -> dict[str, Any]:
            with tempfile.TemporaryDirectory() as folder:
                source = Path(folder) / ("input" + Path(name).suffix)
                source.write_bytes(body)
                if source.suffix.lower() == ".csv":
                    from auditor_ai.ingest.loader import _read_csv_with_header  # noqa: PLC0415

                    if sheet is None:
                        return {"sheets": ["CSV"]}
                    raw, csv_header, _ = _read_csv_with_header(source, "utf-8")
                    return sheet_preview(raw, csv_header)
                if sheet is None:
                    return {"sheets": worksheet_names(source)}
                raw = read_excel(source, sheet)
                try:
                    header = find_header([row.cells for row in raw.rows])
                except HeaderError:
                    header = None
                return sheet_preview(raw, header)

        try:
            return await run_in_threadpool(inspect)
        except (ReadError, HeaderError) as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/upload")
    async def upload(  # noqa: PLR0913 (workbook options from the form)
        request: Request,
        *,
        filename: str,
        currency: str = "",
        sheet: str = "",
        year: Annotated[int | None, Query(ge=1900, le=9999)] = None,
        synthetic: bool = False,
        chart_map: bool = True,
        entity: str = "",
        company_id: Annotated[str, Query(max_length=64)] = "",
        reviewer: str = "",
        layout: str = "",
        separate: bool = False,
        explain_checks: bool = False,
    ) -> dict[str, Any]:
        name, body = await read_upload(request, filename)
        example = body == SAMPLE.read_bytes()
        period = year or (2025 if example else datetime.now(UTC).year)
        settings = get_settings()
        session_id = secrets.token_hex(12)
        entity_name = entity.strip() or Path(name).stem
        company_key = company_id.strip().casefold()
        client_key = "id\0" + company_key if company_key else entity_name.casefold()
        if separate and sheet:
            client_key += "\0" + sheet
        client = hashlib.sha256(client_key.encode()).hexdigest()[:24]
        args = argparse.Namespace(
            file=Path(name),
            entity=entity_name,
            client="upload-" + client,
            reviewer=reviewer.strip() or getpass.getuser(),
            period_start=date(period, 1, 1),
            period_end=date(period, 12, 31),
            currency=currency.strip().upper() or ("USD" if example else None),
            sheet=sheet or None,
            encoding="utf-8",
            number_format=ENGLISH.name,
            no_parent_detection=False,
            mappings=None,
            chart_map=chart_map,
            agent=not chart_map and synthetic and settings.llm_backend in {"local", "anthropic"},
        )

        def prepare() -> tuple[FastAPI, str, tuple[IngestNote, ...], tuple[Finding, ...]]:
            with tempfile.TemporaryDirectory() as folder:
                source = Path(folder) / ("input" + Path(name).suffix)
                source.write_bytes(body)
                options = cli._options(args)
                if layout:
                    if source.suffix.lower() == ".csv":
                        raise ValueError("Manual column mapping is available for Excel worksheets.")
                    options = replace(options, header=parse_layout(layout, source, options.sheet))
                result = load_trial_balance(
                    source,
                    entity=args.entity,
                    period_start=args.period_start,
                    period_end=args.period_end,
                    options=options,
                )
            export_dir = settings.private_data_dir / "exports"
            export_dir.mkdir(parents=True, exist_ok=True)
            args.export = export_dir / (session_id + ".xlsx")
            state = cli.prepare_browser_review(args, result, cli._context(), io.StringIO())
            findings = run_checks(result, sheet=args.sheet, manual_layout=bool(layout))
            if explain_checks and (
                settings.llm_backend == "local"
                or (settings.llm_backend == "anthropic" and synthetic)
            ):
                findings = explain_findings(findings)
            return create_app(state), state.token, result.notes, findings

        try:
            review, review_token, notes, findings = await run_in_threadpool(prepare)
        except (
            IngestError,
            ReadError,
            cli.UsageError,
            SavedMappingsError,
            PromptError,
            TaxonomyError,
            ValueError,
        ) as exc:
            raise HTTPException(422, str(exc)) from exc
        route = "/reviews/" + session_id
        app.mount(route, review)
        warning = next(
            (n.message for n in notes if n.message.startswith("Root gross balances")), ""
        )
        session_findings[session_id] = findings
        return {
            "url": route + "/#token=" + review_token,
            "warning": warning,
            "session": session_id,
            "findings": [f.model_dump(mode="json") for f in findings],
        }

    @app.post("/findings/{session}/{finding_id}")
    def decide(
        request: Request, session: str, finding_id: str, decision: Literal["accept", "reject"]
    ) -> dict[str, Any]:
        """Record what the reviewer said about one finding. Log only: nothing else changes."""
        check_caller(request)
        if finding_id not in {f.id for f in session_findings.get(session, ())}:
            raise HTTPException(404, "Unknown finding.")
        finding_decisions.append(
            {
                "at": datetime.now(UTC).isoformat(),
                "session": session,
                "finding": finding_id,
                "decision": decision,
            }
        )
        return {"decisions": [d for d in finding_decisions if d["session"] == session]}

    app.mount("/static", StaticFiles(directory=STATIC))
    return app


def explain_findings(findings: tuple[Finding, ...]) -> tuple[Finding, ...]:
    """Ask the configured model for wording only; without a model the findings stand."""
    try:
        return explain(findings, make_llm_client())
    except LLMError:
        return findings


def parse_layout(layout: str, source: Path, sheet: str | None) -> HeaderMap:
    try:
        row, columns = json.loads(layout)
        if type(row) is not int or row < 0 or not isinstance(columns, dict):
            raise ValueError
        if not set(REQUIRED_FIELDS) <= columns.keys() <= set(REQUIRED_FIELDS + OPTIONAL_FIELDS):
            raise ValueError
        if any(type(col) is not int or not 0 <= col < MAX_COLUMNS for col in columns.values()):
            raise ValueError
        if len(set(columns.values())) != len(columns):
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "Choose a header row and a different column for each required field."
        ) from exc
    raw = read_excel(source, sheet)
    if row < len(raw.rows):
        try:
            detected = find_header([raw.rows[row].cells])
        except HeaderError:
            pass
        else:
            if detected.columns == columns:
                return replace(detected, row_index=row)
    return HeaderMap(row, columns)


def launch(out: TextIO) -> int:
    config = server.ServeConfig("127.0.0.1", 8765, True)
    try:
        cli._check_port_is_free(config.host, config.port)
    except cli.UsageError as exc:
        print(str(exc), file=out)
        return cli.EXIT_USAGE
    token = secrets.token_urlsafe(32)
    url = server.start_url(config, token)
    print(f"Open Auditor AI: {url}", file=out, flush=True)
    app = upload_app(token)
    webbrowser.open(url)
    server.run(app, config)
    return 0
