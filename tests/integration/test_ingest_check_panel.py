"""The ingest-check findings travel with the upload reply, and a decision is logged only."""

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from auditor_ai.mapping.llm import LLMError, LLMErrorKind, LLMReply, LLMRequest, LLMUsage
from auditor_ai.web import upload
from auditor_ai.web.app import TOKEN_HEADER

HEADERS = {TOKEN_HEADER: "upload-token", "Origin": "http://testserver"}
TRIAL_BALANCE = b"""Code,Name,Debit,Credit
224001,Industrial machinery,100,0
101001,Share capital,0,100
411123,Customer without a balance,0,0
"""


class WordingClient:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def complete(self, request: LLMRequest) -> LLMReply:
        self.sent.append(request.user)
        reply = {"explanations": [{"id": "IC-01", "text": "Both sides agree."}]}
        return LLMReply(text=json.dumps(reply), model="fake", usage=LLMUsage())


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("AUDITOR_AI_PRIVATE_DATA_DIR", str(tmp_path))
    return TestClient(upload.upload_app("upload-token"))


def post_upload(client: TestClient, **extra: Any) -> dict[str, Any]:
    reply = client.post(
        "/upload",
        params={"filename": "detail.csv", "currency": "USD", "year": 2025, **extra},
        headers=HEADERS,
        content=TRIAL_BALANCE,
    )
    assert reply.status_code == 200, reply.text
    return dict(reply.json())


@pytest.mark.integration
def test_upload_returns_the_findings_without_a_model(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(upload, "make_llm_client", lambda: pytest.fail("no backend is selected"))
    data = post_upload(client, explain_checks=True)
    findings = {f["id"]: f for f in data["findings"]}
    assert list(findings) == ["IC-01", "IC-02", "IC-03", "IC-04", "IC-05", "IC-06"]
    assert findings["IC-01"]["severity"] == "ok"
    assert findings["IC-04"]["accounts"] == ["411123"]
    assert findings["IC-06"]["severity"] == "warning"
    assert all(f["explanation"] is None for f in findings.values())


@pytest.mark.integration
def test_a_decision_is_logged_and_changes_no_data(client: TestClient) -> None:
    data = post_upload(client)
    route, token = data["url"].split("#token=")
    review = {TOKEN_HEADER: token}
    before = client.get(route + "api/queue", headers=review).json()
    reply = client.post(
        f"/findings/{data['session']}/IC-04", params={"decision": "reject"}, headers=HEADERS
    )
    assert reply.status_code == 200, reply.text
    (logged,) = reply.json()["decisions"]
    assert (logged["finding"], logged["decision"]) == ("IC-04", "reject")
    assert client.get(route + "api/queue", headers=review).json() == before
    assert len(client.app.state.finding_decisions) == 1  # type: ignore[attr-defined]


@pytest.mark.integration
def test_a_decision_needs_the_token_a_known_finding_and_a_known_word(client: TestClient) -> None:
    session = post_upload(client)["session"]
    path = f"/findings/{session}/IC-01"
    assert client.post(path, params={"decision": "accept"}).status_code == 401
    assert client.post(path, params={"decision": "apply"}, headers=HEADERS).status_code == 422
    unknown = client.post(
        f"/findings/{session}/IC-99", params={"decision": "accept"}, headers=HEADERS
    )
    assert unknown.status_code == 404
    other = client.post("/findings/nobody/IC-01", params={"decision": "accept"}, headers=HEADERS)
    assert other.status_code == 404


@pytest.mark.integration
def test_the_model_adds_wording_only_and_is_sent_no_account(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "local")
    fake = WordingClient()
    monkeypatch.setattr(upload, "make_llm_client", lambda: fake)
    findings = {f["id"]: f for f in post_upload(client, explain_checks=True)["findings"]}
    assert findings["IC-01"]["explanation"] == "Both sides agree."
    assert findings["IC-04"]["explanation"] is None
    assert "411123" not in fake.sent[0]
    assert "Customer" not in fake.sent[0]


@pytest.mark.integration
def test_a_model_that_is_not_available_leaves_the_findings(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUDITOR_AI_LLM_BACKEND", "local")

    def unavailable() -> Any:
        raise LLMError(LLMErrorKind.CONNECTION)

    monkeypatch.setattr(upload, "make_llm_client", unavailable)
    findings = post_upload(client, explain_checks=True)["findings"]
    assert len(findings) == 6
    assert all(f["explanation"] is None for f in findings)
