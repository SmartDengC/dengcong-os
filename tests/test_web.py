import asyncio
import hashlib
import json
import logging
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine, func, select
from starlette.testclient import TestClient

from app.application import Services
from app.cognition.service import SkillMetadata, SkillSnapshot
from app.cognition.store import PublicationStore
from app.evaluation.store import EvaluationStore
from app.evolution.models import DecisionRun
from app.evolution.store import EvolutionStore
from app.knowledge.provider import KnowledgeChunk
from app.knowledge.supermew import KnowledgeUnavailable
from app.memory.service import Memory, MemoryStore
from app.web.operations import WebOperation, migrate
from app.web.security import WebConfig
from app.web.server import create_app

TOKEN = "4ZgbxQY5xKMBRJWvnNTZWeTo8N8efqqPYZT7XyQR2WI"
ORIGIN = "http://127.0.0.1:8765"
ROOT = Path(__file__).resolve().parents[1]
SOURCES = {
    "cognition": {"status": "empty", "items": [], "version": {
        "content_sha256": "a" * 64, "git_commit": "b" * 40, "matches_git_commit": True, "source_mode": "legacy",
    }},
    "memory": {"status": "empty", "items": []},
    "knowledge": {"status": "skipped", "items": []},
}


class MockKnowledge:
    async def search(self, query, limit):
        if query == "unavailable":
            raise KnowledgeUnavailable("sensitive internal config")
        return [] if query == "empty" else [KnowledgeChunk(text="<img src=x onerror=alert(1)>", source_id="mock-1")]


class MockDecider:
    def __init__(self):
        self.calls = []

    async def __call__(self, request, model):
        self.calls.append(request.question)
        if request.question == "failure":
            raise RuntimeError("private database password and payload")
        return {"mode": request.mode, "is_simulation": request.mode == "twin", "sources": SOURCES,
                "judgment": {"conclusion": "<script>不会执行</script>", "rationale": ["测试证据"], "alternatives": [],
                             "risks": [], "uncertainties": ["信息有限"], "evidence_ids": [], "confidence": "medium"}}


@pytest.fixture
def web(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'http.sqlite'}")
    MemoryStore(engine).initialize()
    EvolutionStore(engine).initialize()
    PublicationStore(engine).migrate()
    EvaluationStore(engine).migrate("隔离测试")
    migrate(engine)
    migrate(engine)
    for flag in ("WEB", "MODEL_CONTEXT", "EVOLUTION", "FEEDBACK"):
        monkeypatch.setenv(f"DENGCONG_ENABLE_{flag}", "1")
    monkeypatch.setenv("DENGCONG_COGNITION_MODE", "legacy")
    model = MockDecider()
    config = WebConfig("127.0.0.1", 8765, hashlib.sha256(TOKEN.encode()).digest(), 30)
    now = [0.0]
    services = Services(engine_factory=lambda: engine, model_factory=object, knowledge_factory=MockKnowledge,
                        decider=model, snapshot_loader=lambda: SkillSnapshot(
                            metadata=SkillMetadata(name="fixture", description="test"), sections=[],
                            content_sha256="a" * 64,
                        ))
    app = create_app(config, services=services, clock=lambda: now[0])
    with TestClient(app, base_url=ORIGIN, client=("127.0.0.1", 5555)) as client:
        yield client, model, engine, now, services, config
    engine.dispose()


def login(client, token=TOKEN):
    challenge = client.get("/api/v1/auth/challenge").json()["csrf_token"]
    return client.post("/api/v1/auth/login", json={"token": token},
                       headers={"Origin": ORIGIN, "X-CSRF-Token": challenge})


def auth_headers(client):
    response = login(client)
    assert response.status_code == 200, response.text
    return {"Origin": ORIGIN, "X-CSRF-Token": response.json()["csrf_token"]}


def decision(**kwargs):
    return {"question": "是否采用成熟方案？", "mode": "assistant", "include_knowledge": False,
            "authorize_model": True, **kwargs}


def save_request(**kwargs):
    values = {"save_run": True, "authorize_save": True, "request_id": str(uuid4()), **kwargs}
    return decision(**values)


def test_authentication_and_session_lifecycle(web):
    client, _, _, now, services, config = web
    assert client.get("/health/live").json() == {"status": "ok"}
    for route in ("/health/ready", "/api/v1/system/status", "/api/v1/decisions", "/api/v1/evaluation/runs"):
        assert client.get(route).status_code == 401
    assert login(client, "incorrect").status_code == 401
    signed = login(client)
    assert "HttpOnly" in signed.headers["set-cookie"] and "SameSite=strict" in signed.headers["set-cookie"]
    assert "Secure" not in signed.headers["set-cookie"] and TOKEN not in signed.text
    csrf = signed.json()["csrf_token"]
    assert client.get("/api/v1/system/status").status_code == 200
    now[0] = 31
    assert client.get("/api/v1/auth/session").status_code == 401
    headers = auth_headers(client)
    stale = client.cookies["dcos_session"]
    assert client.post("/api/v1/auth/logout", json={}, headers=headers).json() == {"signed_out": True}
    client.cookies.set("dcos_session", stale)
    assert client.get("/api/v1/auth/session").status_code == 401
    with TestClient(create_app(config, services=services), base_url=ORIGIN, client=("127.0.0.1", 4444)) as restarted:
        restarted.cookies.set("dcos_session", stale)
        assert restarted.get("/api/v1/auth/session").status_code == 401


def test_host_origin_csrf_size_and_no_governance_routes(web):
    client, model, _, _, _, _ = web
    previously = client.get("/health/live", headers={"Host": "attacker.invalid:8765"})
    assert previously.status_code == 400
    assert client.get("/health/live", headers={"Origin": "https://cross-site.invalid"}).status_code == 403
    assert client.get("/health/live", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/api/v1/auth/login", json={"token": TOKEN}, headers={"Origin": ORIGIN}).status_code == 403
    headers = auth_headers(client)
    for invalid in ({}, {"Origin": ORIGIN}, {**headers, "Origin": "http://localhost:8765"}):
        assert client.post("/api/v1/decisions", json=decision(), headers=invalid).status_code == 403
    assert client.post("/api/v1/decisions", content="x", headers=headers).status_code == 415
    assert client.post("/api/v1/decisions", json=decision(question="x" * 33000), headers=headers).status_code == 413
    assert client.post("/api/v1/decisions", json=decision(publish=True), headers=headers).status_code == 400
    assert client.get("/static/..%2f..%2f.env").status_code == 404
    assert client.get("/api/v1/decisions?limit=100").status_code == 400
    assert client.get("/api/v1/decisions/../../.env").status_code == 404
    for name in ("approve", "publish", "rollback", "recover", "bootstrap", "export", "label", "reveal", "execute"):
        assert client.post(f"/api/v1/{name}", json={}, headers=headers).status_code == 404
    assert model.calls == []
    response = client.get("/health/live")
    assert response.headers["cache-control"] == "no-store"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_decisions_save_feedback_receipts_and_safe_logs(web, caplog, monkeypatch):
    client, model, engine, _, _, _ = web
    headers = auth_headers(client)
    caplog.set_level(logging.INFO, logger="dengcong.web")
    private = "private-question-canary-M82"
    result = client.post("/api/v1/decisions", json=decision(question=private, mode="twin"), headers=headers)
    assert result.status_code == 200 and result.json()["is_simulation"] and "run_id" not in result.json()
    assert result.json()["sources"]["knowledge"]["status"] == "skipped"
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(DecisionRun)) == 0
    assert client.post("/api/v1/decisions", json=save_request(authorize_save=False), headers=headers).status_code == 403
    saved = save_request()
    first = client.post("/api/v1/decisions", json=saved, headers=headers)
    replay = client.post("/api/v1/decisions", json=saved, headers=headers)
    assert first.status_code == 200 and first.json() == replay.json() and len(model.calls) == 2
    run_id = first.json()["run_id"]
    assert len(client.get("/api/v1/decisions").json()["runs"]) == 1
    assert client.get(f"/api/v1/decisions/{run_id}").json() == first.json()
    assert client.post("/api/v1/decisions", json={**saved, "question": "different"}, headers=headers).status_code == 409
    fb = {"title": "测试", "feedback": "private-feedback-text", "occurred_on": "2026-12-01",
          "confirmed": True, "run_id": run_id, "request_id": str(uuid4())}
    monkeypatch.setenv("DENGCONG_ENABLE_FEEDBACK", "0")
    assert client.post("/api/v1/feedback", json=fb, headers=headers).status_code == 403
    monkeypatch.setenv("DENGCONG_ENABLE_FEEDBACK", "1")
    assert client.post("/api/v1/feedback", json={**fb, "run_id": str(uuid4())}, headers=headers).status_code == 404
    assert client.post("/api/v1/feedback", json={**fb, "confirmed": False}, headers=headers).status_code == 403
    feedback = client.post("/api/v1/feedback", json=fb, headers=headers)
    assert feedback.status_code == 200 and feedback.json()["status"] == "pending_review"
    assert client.post("/api/v1/feedback", json=fb, headers=headers).json() == feedback.json()
    assert client.post("/api/v1/feedback", json={**fb, "feedback": "different"}, headers=headers).status_code == 409
    failed = save_request(question="failure")
    response = client.post("/api/v1/decisions", json=failed, headers=headers)
    assert response.status_code == 503 and "private database" not in response.text
    assert client.post("/api/v1/decisions", json=failed, headers=headers).status_code == 409
    assert len(model.calls) == 3
    assert not any(value in caplog.text for value in (private, fb["feedback"], TOKEN, "private database"))
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(WebOperation)) == 3
        assert connection.scalar(select(func.count()).select_from(Memory)) == 1


def test_knowledge_semantics_and_rate_limit(web):
    client, model, _, _, _, _ = web
    for _ in range(6):
        assert login(client, "incorrect").status_code == 401
    assert login(client).status_code == 429
    web[3][0] = 61
    headers = auth_headers(client)
    assert client.post("/api/v1/knowledge/search", json={"query": "empty"}, headers=headers).json()["matches"] == []
    assert client.post("/api/v1/knowledge/search", json={"query": "unavailable"}, headers=headers).status_code == 503
    assert "<img" in client.post("/api/v1/knowledge/search", json={"query": "chunk"}, headers=headers).json()["matches"][0]["text"]
    assert model.calls == []


def test_web_start_requires_opt_in_token_and_literal_loopback(monkeypatch):
    monkeypatch.delenv("DENGCONG_ENABLE_WEB", raising=False)
    with pytest.raises(ValueError, match="disabled"):
        create_app()
    monkeypatch.setenv("DENGCONG_ENABLE_WEB", "1")
    monkeypatch.setenv("DENGCONG_WEB_ACCESS_TOKEN", "weak")
    with pytest.raises(ValueError, match="randomly"):
        create_app()
    monkeypatch.setenv("DENGCONG_WEB_ACCESS_TOKEN", TOKEN)
    monkeypatch.setenv("DENGCONG_WEB_HOST", "0.0.0.0")
    with pytest.raises(ValueError, match="loopback"):
        create_app()


def test_concurrent_replay_claims_only_one_model_call(web):
    _, model, engine, _, services, config = web

    async def run():
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed(request, fixture):
            entered.set()
            await release.wait()
            return await model(request, fixture)

        app = create_app(config, services=replace(services, decider=delayed))
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 2222))
        async with httpx.AsyncClient(transport=transport, base_url=ORIGIN) as client:
            nonce = (await client.get("/api/v1/auth/challenge")).json()["csrf_token"]
            auth = await client.post("/api/v1/auth/login", json={"token": TOKEN},
                                     headers={"Origin": ORIGIN, "X-CSRF-Token": nonce})
            headers = {"Origin": ORIGIN, "X-CSRF-Token": auth.json()["csrf_token"]}
            payload = save_request()
            first = asyncio.create_task(client.post("/api/v1/decisions", json=payload, headers=headers))
            await asyncio.wait_for(entered.wait(), 8)
            replay = await client.post("/api/v1/decisions", json=payload, headers=headers)
            assert replay.status_code == 409
            release.set()
            assert (await first).status_code == 200
            assert (await client.post("/api/v1/decisions", json=payload, headers=headers)).status_code == 200

    asyncio.run(run())
    assert len(model.calls) == 1
    with engine.connect() as connection:
        assert connection.scalar(select(func.count()).select_from(DecisionRun)) == 1


def test_feedback_index_and_analysis_write_gate(web):
    client, _, _, _, _, _ = web
    assert client.get("/api/v1/feedback").status_code == 401
    headers = auth_headers(client)
    assert client.get("/api/v1/feedback").json()["feedback"] == []
    run = client.post("/api/v1/decisions", headers=headers, json=decision(
        save_run=True, authorize_save=True, request_id=str(uuid4()),
    )).json()
    feedback = client.post("/api/v1/feedback", headers=headers, json={
        "title": "发布实验", "feedback": "先验证受管版本", "occurred_on": "2026-12-11",
        "request_id": str(uuid4()), "run_id": run["run_id"], "confirmed": True,
    }).json()
    rows = client.get("/api/v1/feedback?q=发布&status=unanalysed").json()["feedback"]
    assert [item["id"] for item in rows] == [feedback["id"]]
    detail = client.get(f"/api/v1/feedback/{feedback['id']}").json()
    assert detail["decision"]["run_id"] == run["run_id"]
    assert detail["feedback"]["status"] == feedback["status"]
    assert client.post(f"/api/v1/feedback/{feedback['id']}/analyses", headers=headers, json={
        "request_id": str(uuid4()), "authorize_model": True,
    }).status_code == 403


def test_decision_reports_model_read_timeout(web):
    from app.agent.service import ChatModel

    _, _, _, _, services, config = web

    def slow(request):
        raise httpx.ReadTimeout("private upstream response", request=request)

    async def predict(request, model):
        return await model.generate("system", "payload")

    model = ChatModel("https://example.test/v1/chat/completions", "fake", "test",
                      transport=httpx.MockTransport(slow))
    services = replace(services, decider=predict, model_factory=lambda: model)
    with TestClient(create_app(config, services=services), base_url=ORIGIN, client=("127.0.0.1", 5555)) as client:
        response = client.post("/api/v1/decisions", headers=auth_headers(client), json=decision())
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_timeout"
    assert "private upstream response" not in response.text


@pytest.mark.parametrize("credential", ["Ab3k%z", "自定义治理口令", "Xy19-6Kf2!tV98Lb40@Z", TOKEN[::-1]])
def test_governance_passphrase_configuration(monkeypatch, credential):
    monkeypatch.setenv("DENGCONG_ENABLE_WEB", "1")
    monkeypatch.setenv("DENGCONG_WEB_ACCESS_TOKEN", TOKEN)
    monkeypatch.setenv("DENGCONG_ENABLE_WEB_GOVERNANCE", "1")
    monkeypatch.setenv("DENGCONG_WEB_GOVERNANCE_TOKEN", credential)
    assert WebConfig.from_env().governance_hash == hashlib.sha256(credential.encode()).digest()
    monkeypatch.setenv("DENGCONG_WEB_GOVERNANCE_TOKEN", credential[:5])
    with pytest.raises(ValueError, match="governance passphrase"):
        WebConfig.from_env()


def test_save_generated_decision_without_regenerating(web):
    client, model, _, now, _, _ = web
    headers = auth_headers(client)
    generated = client.post("/api/v1/decisions", json=decision(question="原始自测问题", prepare_save=True),
                            headers=headers)
    assert generated.status_code == 200
    draft = generated.json()["draft_id"]
    assert client.get("/api/v1/decisions").json()["runs"] == []
    path = f"/api/v1/decisions/drafts/{draft}/save"
    assert client.post(path, json={"authorize_save": False}, headers=headers).status_code == 403
    assert client.post(path, json={"authorize_save": True, "question": "被替换的问题"}, headers=headers).status_code == 400
    original_cookie = client.cookies["dcos_session"]
    client.cookies.clear()
    another = auth_headers(client)
    assert client.post(path, json={"authorize_save": True}, headers=another).status_code == 404
    client.cookies.clear()
    client.cookies.set("dcos_session", original_cookie)
    saved = client.post(path, json={"authorize_save": True}, headers=headers)
    assert saved.status_code == 200
    record = saved.json()
    assert record["inputs"]["question"] == "原始自测问题"
    assert record["judgment"]["conclusion"] == generated.json()["judgment"]["conclusion"]
    assert client.post(path, json={"authorize_save": True}, headers=headers).json() == record
    assert model.calls == ["原始自测问题"]
    assert len(client.get("/api/v1/decisions").json()["runs"]) == 1
    feedback = client.post("/api/v1/feedback", json={
        "title": "自测", "feedback": "已完成第一题", "occurred_on": "2026-12-12",
        "confirmed": True, "run_id": record["run_id"], "request_id": str(uuid4()),
    }, headers=headers)
    assert feedback.status_code == 200
    assert feedback.json()["details"]["run_id"] == record["run_id"]
    now[0] = 31
    assert client.post(path, json={"authorize_save": True}, headers=headers).status_code == 401
