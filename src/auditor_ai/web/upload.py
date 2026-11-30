"""Local workbook upload and review launcher."""

import argparse
import getpass
import hashlib
import io
import secrets
import tempfile
import webbrowser
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Annotated, TextIO

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from auditor_ai import cli
from auditor_ai.config import get_settings
from auditor_ai.ingest import ENGLISH, IngestError, load_trial_balance
from auditor_ai.ingest.reader import MAX_FILE_BYTES
from auditor_ai.mapping import PromptError, SavedMappingsError
from auditor_ai.taxonomy import TaxonomyError
from auditor_ai.web import server
from auditor_ai.web.app import SECURITY_HEADERS, TOKEN_HEADER, create_app

STATIC = Path(__file__).parent / "static"
SAMPLE = STATIC / "Sample Trial Balance.xlsx"


def upload_app(token: str) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

    @app.get("/")
    def home() -> HTMLResponse:
        return HTMLResponse(
            (STATIC / "upload.html").read_text(encoding="utf8"), headers=SECURITY_HEADERS
        )

    @app.get("/sample")
    def sample() -> FileResponse:
        return FileResponse(SAMPLE, filename=SAMPLE.name)

    @app.post("/upload")
    async def upload(  # noqa: PLR0913 (workbook options from the form)
        request: Request,
        *,
        filename: str,
        currency: str = "",
        sheet: str = "",
        year: Annotated[int | None, Query(ge=1900, le=9999)] = None,
        synthetic: bool = False,
        entity: str = "",
        reviewer: str = "",
    ) -> dict[str, str]:
        if not secrets.compare_digest(
            request.headers.get(TOKEN_HEADER, "").encode(), token.encode()
        ):
            raise HTTPException(401, "Reopen the address printed in the terminal.")
        if request.headers.get("origin", "").removeprefix("http://") != request.headers.get("host"):
            raise HTTPException(403, "Invalid origin")
        name = Path(filename).name
        if Path(name).suffix.lower() not in {".xls", ".xlsx", ".xlsm", ".csv"}:
            raise HTTPException(400, "Choose an Excel workbook or CSV file.")
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_FILE_BYTES:
                raise HTTPException(413, "The workbook exceeds 10 MB.")
            body.extend(chunk)
        example = body == SAMPLE.read_bytes()
        period = year or (2025 if example else datetime.now(UTC).year)
        settings = get_settings()
        session_id = secrets.token_hex(12)
        entity_name = entity.strip() or Path(name).stem
        client = hashlib.sha256(entity_name.casefold().encode()).hexdigest()[:24]
        args = argparse.Namespace(
            file=Path(name),
            entity=entity_name,
            client="upload-" + client,
            reviewer=reviewer.strip() or getpass.getuser(),
            period_start=date(period, 1, 1),
            period_end=date(period, 12, 31),
            currency=currency.strip().upper() or ("USD" if example else None),
            sheet=sheet.strip() or None,
            encoding="utf-8",
            number_format=ENGLISH.name,
            no_parent_detection=False,
            mappings=None,
            agent=settings.llm_backend == "local"
            or (settings.llm_backend == "anthropic" and (example or synthetic)),
        )

        def prepare() -> tuple[FastAPI, str]:
            with tempfile.TemporaryDirectory() as folder:
                source = Path(folder) / ("input" + Path(name).suffix)
                source.write_bytes(body)
                result = load_trial_balance(
                    source,
                    entity=args.entity,
                    period_start=args.period_start,
                    period_end=args.period_end,
                    options=cli._options(args),
                )
            export_dir = settings.private_data_dir / "exports"
            export_dir.mkdir(parents=True, exist_ok=True)
            args.export = export_dir / (session_id + ".xlsx")
            state = cli.prepare_browser_review(args, result, cli._context(), io.StringIO())
            return create_app(state), state.token

        try:
            review, review_token = await run_in_threadpool(prepare)
        except (
            IngestError,
            cli.UsageError,
            SavedMappingsError,
            PromptError,
            TaxonomyError,
            ValueError,
        ) as exc:
            raise HTTPException(422, str(exc)) from exc
        route = "/reviews/" + session_id
        app.mount(route, review)
        return {"url": route + "/#token=" + review_token}

    app.mount("/static", StaticFiles(directory=STATIC))
    return app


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
