"""Unit tests for the JSON log: the allow-list drops every key that is not a metric, the header
keys are always there, the handler is installed once, and the web layer installs none."""

import json
import logging
import re
from pathlib import Path

import pytest

from auditor_ai.config import Settings, get_settings
from auditor_ai.observability import ALLOWED_KEYS, get_logger, log_failure
from auditor_ai.observability.log import HEADER_KEYS, LOGGER_NAME, JsonFormatter, StderrHandler
from auditor_ai.observability.metrics import BATCH_FIELDS, RUN_FIELDS

ACCOUNT_KEYS = ("code", "name", "debit", "credit", "client_id", "reason", "rationale", "file_name")


def record(**extra: object) -> logging.LogRecord:
    rec = logging.LogRecord(LOGGER_NAME, logging.INFO, __file__, 1, "batch", None, None)
    for key, value in extra.items():
        setattr(rec, key, value)
    return rec


def test_the_formatter_drops_every_key_that_is_not_allowed() -> None:
    line = JsonFormatter().format(
        record(
            trace_id="t" * 32,
            span_id="s" * 32,
            latency_s=0.5,
            code="512",
            name="Bank",
            debit="12345.67",
            client_id="acme",
            reason="looks like cash",
        )
    )
    data = json.loads(line)
    assert data["trace_id"] == "t" * 32
    assert data["latency_s"] == 0.5
    for key in ("code", "name", "debit", "client_id", "reason"):
        assert key not in data
    for value in ("512", "Bank", "12345", "acme", "looks like cash"):
        assert value not in line


def test_a_line_is_one_json_object_with_the_header_keys_first() -> None:
    line = JsonFormatter().format(record(trace_id="t" * 32))
    data = json.loads(line)
    assert list(data)[:5] == list(HEADER_KEYS)
    assert data["event"] == "batch"
    assert data["level"] == "INFO"
    assert data["span_id"] is None  # absent on the record, still a key
    assert data["ts"].endswith("+00:00")
    assert set(data) <= ALLOWED_KEYS


def test_allowed_keys_are_exactly_the_header_and_the_metrics_fields() -> None:
    assert frozenset(HEADER_KEYS) | frozenset(BATCH_FIELDS) | frozenset(RUN_FIELDS) == ALLOWED_KEYS
    assert "batches" not in ALLOWED_KEYS
    assert "started_at" not in ALLOWED_KEYS
    assert not set(ACCOUNT_KEYS) & ALLOWED_KEYS


def test_get_logger_installs_one_stderr_handler_at_the_settings_level(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("AUDITOR_AI_LOG_LEVEL", raising=False)  # not a developer's .env value
    monkeypatch.setitem(Settings.model_config, "env_file", None)
    get_settings.cache_clear()
    before = logging.getLogger(LOGGER_NAME).level
    try:
        logger = get_logger()
        again = get_logger()
        assert again is logger
        assert [type(h) for h in logger.handlers].count(StderrHandler) == 1
        assert logger.propagate is False
        assert logger.level == logging.WARNING  # the default: an ordinary run logs nothing
        logger.info("run_summary", extra={"trace_id": "t" * 32})
        assert capsys.readouterr().err == ""
        monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "INFO")
        get_settings.cache_clear()
        logger = get_logger()
        logger.info("run_summary", extra={"trace_id": "t" * 32, "tool_failures": 0})
    finally:
        get_settings.cache_clear()
        logging.getLogger(LOGGER_NAME).setLevel(before)
    err = capsys.readouterr().err
    assert err.count("\n") == 1
    data = json.loads(err)
    assert (data["event"], data["tool_failures"]) == ("run_summary", 0)


def test_the_default_log_level_is_warning() -> None:
    assert Settings(_env_file=None).log_level == "WARNING"


def test_log_failure_writes_the_event_and_the_class_never_the_text(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The web layer's one way into the log (increment 6): an exception's text may hold a
    sheet name or a row, so only its class is written, at WARNING (shown by default)."""
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "WARNING")
    get_settings.cache_clear()
    log_failure("review_failed", RuntimeError("SENTINELSHEET 987654.321"))
    err = capsys.readouterr().err
    data = json.loads(err)
    assert (data["event"], data["level"]) == ("review_failed: RuntimeError", "WARNING")
    assert "SENTINELSHEET" not in err
    assert "987654" not in err
    assert set(data) <= ALLOWED_KEYS


def test_log_failure_can_add_the_frames_it_passed_through_but_still_not_the_text(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unexpected failure (the 500 path of the upload) logs where it happened: the frames
    as file, line and function; never a source line (a literal in code would be echoed, as the
    sentinel below shows), a value or the message."""
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "WARNING")
    get_settings.cache_clear()

    def deep_inside_the_pipeline() -> None:
        raise RuntimeError("SENTINELSHEET 987654.321")

    try:
        deep_inside_the_pipeline()
    except RuntimeError as exc:
        log_failure("read_failed", exc, with_traceback=True)
    err = capsys.readouterr().err
    data = json.loads(err)
    assert data["event"].startswith("read_failed: RuntimeError\n")
    assert "deep_inside_the_pipeline" in data["event"]
    assert 'File "' in data["event"]
    assert "SENTINELSHEET" not in err
    assert "987654" not in err
    assert set(data) <= ALLOWED_KEYS


@pytest.mark.parametrize(
    ("module", "file_name", "shown"),
    [
        ("auditor_ai.web.state", "state.py", "auditor_ai/web/state.py"),
        ("auditor_ai.web", "__init__.py", "auditor_ai/web/__init__.py"),
    ],
)
def test_log_failure_writes_package_relative_paths_never_the_machine_path(
    module: str,
    file_name: str,
    shown: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """On the firm's machine the project folder sits under the Windows user's name, which is
    personal data (increment 7, step 2). A frame of this package is written as its path below
    the package; any other frame as its module's name; the path on the machine never."""
    monkeypatch.setenv("AUDITOR_AI_LOG_LEVEL", "WARNING")
    get_settings.cache_clear()
    machine_path = "C:\\Users\\SENTINELUSER\\Desktop\\Ai Auditor\\src\\auditor_ai\\web\\"
    source = "def review():\n    raise RuntimeError('SENTINELSHEET 987654.321')\n"
    scope: dict[str, object] = {"__name__": module}
    exec(compile(source, machine_path + file_name, "exec"), scope)  # noqa: S102 (a literal above)
    try:
        scope["review"]()  # type: ignore[operator]
    except RuntimeError as exc:
        log_failure("review_failed", exc, with_traceback=True)
    err = capsys.readouterr().err
    event = json.loads(err)["event"]
    assert "SENTINELUSER" not in err
    assert "Users" not in err
    assert "\\" not in event
    assert f'File "{shown}", line 2, in review' in event
    # This test's own frame is outside the package: its module's name, the line, the function.
    here = "test_log_failure_writes_package_relative_paths_never_the_machine_path"
    assert re.search(rf'File "{re.escape(__name__)}", line \d+, in {here}', event)
    assert Path(__file__).name not in err
    assert "SENTINELSHEET" not in err


def test_the_web_layer_never_touches_the_logger() -> None:
    """Static: no module under ``web/`` names ``get_logger`` or ``logging``, so it cannot install
    a handler or emit a record, at import or in a route. (A runtime check would prove nothing:
    a route is never executed by importing the module.)"""
    web = Path(__file__).parents[2] / "src" / "auditor_ai" / "web"
    sources = {p.name: p.read_text(encoding="utf-8") for p in web.glob("*.py")}
    assert {"app.py", "server.py", "queue.py", "events.py"} <= set(sources)
    for name, text in sources.items():
        assert "get_logger" not in text, name
        assert "logging" not in text, name
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        assert logging.getLogger(name).handlers == []
