import asyncio
import base64
import hashlib
import json
import logging
from dataclasses import replace
from http.cookies import SimpleCookie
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
from app.web.operations import WebOperation, WebQuestion, WebSchema, list_questions, migrate
from app.web.security import WebConfig
from app.web.server import create_app
from app.web import speech

TOKEN = "4ZgbxQY5xKMBRJWvnNTZWeTo8N8efqqPYZT7XyQR2WI"
ORIGIN = "http://127.0.0.1:8765"
PUBLIC_ORIGIN = "https://ai.vdcc.cn:8443"
PROXY_HEADERS = {"X-Forwarded-Proto": "https"}
CROSS_SITE_NAVIGATION = {
    "Sec-Fetch-Site": "cross-site",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Dest": "document",
}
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
        sources = dict(SOURCES)
        evidence_ids = []
        if request.enable_web_search:
            sources["web_search"] = {"status": "ok", "items": [
                {"id": "W1", "kind": "web_search", "text": "公开发布记录", "source": {
                    "title": "发布记录", "url": "https://example.test/releases", "date": "2026-12-19",
                    "raw_provider_data": "should not be saved",
                }},
                {"id": "W2", "kind": "web_search", "text": "未引用的网页", "source": {
                    "title": "其他网页", "url": "https://example.test/other",
                }},
            ]}
            evidence_ids = ["W1"]
        return {"mode": request.mode, "is_simulation": request.mode == "twin", "sources": sources,
                "judgment": {"conclusion": "<script>不会执行</script>", "rationale": ["测试证据"], "alternatives": [],
                             "risks": [], "uncertainties": ["信息有限"], "evidence_ids": evidence_ids,
                             "confidence": "medium"}}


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
                       headers={"Origin": str(client.base_url).rstrip("/"), "X-CSRF-Token": challenge})


def auth_headers(client):
    response = login(client)
    assert response.status_code == 200, response.text
    return {"Origin": str(client.base_url).rstrip("/"), "X-CSRF-Token": response.json()["csrf_token"]}


def test_mimo_speech_requires_opt_in_and_returns_audio(web, monkeypatch):
    client, *_ = web
    path = "/api/v1/speech/mimo"
    question = "第一条建议。\n第二条建议。"
    consent = {"text": question, "authorize_mimo": True}
    mp3 = b"ID3mock-audio"
    upstream = []
    upstream_status = 200

    def handler(request):
        assert str(request.url) == "https://api.xiaomimimo.com/v1/chat/completions"
        assert request.headers["api-key"] == "fake-mimo-key"
        upstream.append(json.loads(request.content))
        if upstream_status != 200:
            return httpx.Response(upstream_status, json={"error": "sensitive upstream details"})
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {
            "audio": {"data": base64.b64encode(mp3).decode()},
        }}]})

    original_client = httpx.AsyncClient

    def client_with_mock_transport(**kwargs):
        return original_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(speech.httpx, "AsyncClient", client_with_mock_transport)
    monkeypatch.delenv("DENGCONG_MIMO_TTS_API_KEY", raising=False)
    assert client.post(path, json=consent, headers={"Origin": ORIGIN}).status_code == 401
    headers = auth_headers(client)
    assert client.post(path, json=consent, headers={"Origin": ORIGIN}).status_code == 403
    assert client.post(path, json={"text": question}, headers=headers).status_code == 403
    assert client.post(path, json={**consent, "text": "文" * 1201}, headers=headers).status_code == 400
    assert client.post(path, json=consent, headers=headers).json()["error"]["code"] == "tts_not_configured"
    assert upstream == []

    monkeypatch.setenv("DENGCONG_MIMO_TTS_API_KEY", "fake-mimo-key")
    monkeypatch.setenv("DENGCONG_MIMO_TTS_VOICE", "茉莉")
    response = client.post(path, json=consent, headers=headers)
    assert response.status_code == 200 and response.content == mp3
    assert response.headers["content-type"] == "audio/mpeg"
    assert response.headers["cache-control"] == "no-store"
    assert "media-src blob:" in client.get("/").headers["content-security-policy"]
    assert upstream == [{
        "model": "mimo-v2.5-tts",
        "messages": [{"role": "assistant", "content": question}],
        "audio": {"format": "mp3", "voice": "茉莉"},
        "stream": False,
    }]

    upstream_status = 401
    failure = client.post(path, json=consent, headers=headers)
    assert failure.status_code == 503 and failure.json()["error"]["code"] == "tts_access_denied"
    assert "sensitive upstream details" not in failure.text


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


def test_web_custom_password_login_and_rotation(monkeypatch):
    monkeypatch.setenv("DENGCONG_ENABLE_WEB", "1")
    monkeypatch.setenv("DENGCONG_ENABLE_WEB_GOVERNANCE", "0")
    monkeypatch.delenv("DENGCONG_WEB_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("DENGCONG_WEB_ACCESS_PASSWORD", "测试登录密码7!")
    with pytest.raises(ValueError, match="9–128"):
        WebConfig.from_env()

    password = "测试登录密码78!"
    new_password = "Updated test password !"
    monkeypatch.setenv("DENGCONG_WEB_ACCESS_PASSWORD", password)
    with TestClient(create_app(), base_url=ORIGIN, client=("127.0.0.1", 5555)) as client:
        assert login(client, password + "?").status_code == 401
        assert login(client, password).status_code == 200
        cookies = dict(client.cookies)

    monkeypatch.setenv("DENGCONG_WEB_ACCESS_PASSWORD", new_password)
    with TestClient(create_app(), base_url=ORIGIN, client=("127.0.0.1", 5555), cookies=cookies) as client:
        assert client.get("/api/v1/auth/session").status_code == 401
        assert login(client, password).status_code == 401
        assert login(client, new_password).status_code == 200

    monkeypatch.setenv("DENGCONG_WEB_ACCESS_TOKEN", TOKEN)
    with pytest.raises(ValueError, match="Set only one"):
        WebConfig.from_env()

    monkeypatch.delenv("DENGCONG_WEB_ACCESS_TOKEN")
    monkeypatch.setenv("DENGCONG_ENABLE_WEB_GOVERNANCE", "1")
    monkeypatch.setenv("DENGCONG_WEB_GOVERNANCE_TOKEN", password)
    monkeypatch.setenv("DENGCONG_WEB_ACCESS_PASSWORD", password)
    with pytest.raises(ValueError, match="independent credential"):
        WebConfig.from_env()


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


@pytest.mark.parametrize("origin", [
    None, "", "http://ai.vdcc.cn:8443", "https://*.vdcc.cn", "https://u:p@ai.vdcc.cn",
    "https://ai.vdcc.cn/", "https://ai.vdcc.cn/path", "https://ai.vdcc.cn?",
    "https://ai.vdcc.cn#x", "https://ai.vdcc.cn\n:8443", "https://ai.vdcc.cn\x7f",
    "https:// ai.vdcc.cn", "https://ai.vdcc.cn:", "https://ai.vdcc.cn:0", "https://ai.vdcc.cn:65536",
    "https://ai.vdcc.cn:-1", "https://ai.vdcc.cn:abc", "https://[::1", "https:///empty",
    "https://a..vdcc.cn", "https://-a.vdcc.cn", "https://a%2eexample.com", "https://256.1.2.3",
])
def test_invalid_proxy_origin_refuses_start(monkeypatch, origin):
    monkeypatch.setenv("DENGCONG_ENABLE_WEB", "1")
    monkeypatch.setenv("DENGCONG_WEB_ACCESS_TOKEN", TOKEN)
    monkeypatch.setenv("DENGCONG_WEB_HOST", "127.0.0.1")
    monkeypatch.setenv("DENGCONG_WEB_ACCESS_MODE", "reverse_proxy")
    if origin is None:
        monkeypatch.delenv("DENGCONG_WEB_PUBLIC_ORIGIN", raising=False)
    else:
        monkeypatch.setenv("DENGCONG_WEB_PUBLIC_ORIGIN", origin)
    with pytest.raises(ValueError, match="DENGCONG_WEB_PUBLIC_ORIGIN"):
        create_app()


def test_proxy_configuration_from_env(monkeypatch):
    monkeypatch.setenv("DENGCONG_ENABLE_WEB", "1")
    monkeypatch.setenv("DENGCONG_WEB_ACCESS_TOKEN", TOKEN)
    monkeypatch.setenv("DENGCONG_WEB_HOST", "127.0.0.1")
    monkeypatch.setenv("DENGCONG_WEB_PORT", "8765")
    monkeypatch.delenv("DENGCONG_WEB_ACCESS_MODE", raising=False)
    monkeypatch.setenv("DENGCONG_WEB_PUBLIC_ORIGIN", PUBLIC_ORIGIN)
    assert WebConfig.from_env().origin == ORIGIN
    monkeypatch.setenv("DENGCONG_WEB_ACCESS_MODE", "unknown")
    with pytest.raises(ValueError, match="DENGCONG_WEB_ACCESS_MODE"):
        create_app()
    monkeypatch.setenv("DENGCONG_WEB_ACCESS_MODE", "reverse_proxy")
    config = WebConfig.from_env()
    assert (config.host, config.port, config.origin, config.authority) == (
        "127.0.0.1", 8765, PUBLIC_ORIGIN, "ai.vdcc.cn:8443",
    )
    for configured, expected in [
        ("https://Example.COM:443", "https://example.com"),
        ("https://[0:0:0:0:0:0:0:1]:8443", "https://[::1]:8443"),
        ("https://192.0.2.1", "https://192.0.2.1"),
    ]:
        monkeypatch.setenv("DENGCONG_WEB_PUBLIC_ORIGIN", configured)
        assert WebConfig.from_env().origin == expected
    monkeypatch.setenv("DENGCONG_WEB_HOST", "0.0.0.0")
    with pytest.raises(ValueError, match="loopback"):
        create_app()


@pytest.fixture
def proxy_web(web):
    _, model, _, now, services, local_config = web
    config = replace(local_config, access_mode="reverse_proxy", public_origin=PUBLIC_ORIGIN)
    app = create_app(config, services=services, clock=lambda: now[0])
    with TestClient(app, base_url=PUBLIC_ORIGIN, client=("127.0.0.1", 5555), headers=PROXY_HEADERS) as client:
        yield client, app, model, now


def assert_proxy_cookie(response, name, path, max_age):
    cookies = SimpleCookie()
    for value in response.headers.get_list("set-cookie"):
        cookies.load(value)
    cookie = cookies[name]
    assert cookie["secure"] and cookie["httponly"]
    assert cookie["samesite"] == "strict" and cookie["domain"] == ""
    assert cookie["path"] == path and cookie["max-age"] == str(max_age)


def test_proxy_authentication_and_cookie_lifecycle(proxy_web):
    client, _, model, now = proxy_web
    assert client.get("/").status_code == 200
    for path in ("workbench.js", "workspace.js", "api.js", "ui.js", "decisions.js", "governance.js", "evaluation.js",
                 "read-aloud.js", "questions.js", "model-config.js",
                 "workbench.css", "favicon.svg"):
        asset = client.get(f"/static/{path}")
        assert asset.status_code == 200
        if path.endswith(".js"):
            assert asset.headers["content-type"].startswith("text/javascript")
            assert "script-src 'self'" in asset.headers["content-security-policy"]
    assert client.get("/static/server.py").status_code == 401
    for path in ("/api/v1/auth/session", "/api/v1/cognition/current", "/api/v1/decisions"):
        assert client.get(path).status_code == 401
    challenge_name, session_name = "__Secure-dcos_challenge", "__Secure-dcos_session"
    challenge = client.get("/api/v1/auth/challenge")
    assert_proxy_cookie(challenge, challenge_name, "/api/v1/auth", 90)
    assert "cookie" not in client.build_request("GET", "/api/v1/decisions").headers
    now[0] = 90
    csrf = challenge.json()["csrf_token"]
    assert client.post("/api/v1/auth/login", json={"token": TOKEN}, headers={
        "Origin": PUBLIC_ORIGIN, "X-CSRF-Token": csrf,
    }).status_code == 403
    signed = login(client)
    assert signed.status_code == 200
    assert_proxy_cookie(signed, challenge_name, "/api/v1/auth", 0)
    assert_proxy_cookie(signed, session_name, "/api/v1", 30)
    assert challenge_name not in client.cookies
    for path in ("/", "/static/workbench.js", "/mcp", "https://ai.vdcc.cn/mcp"):
        assert "cookie" not in client.build_request("GET", path).headers
    assert "cookie" not in client.build_request("GET", "http://ai.vdcc.cn:8443/api/v1/auth/session").headers
    session = client.get("/api/v1/auth/session")
    assert session.json() == signed.json()
    assert "access-control-allow-origin" not in session.headers
    headers = {"Origin": PUBLIC_ORIGIN, "X-CSRF-Token": session.json()["csrf_token"]}
    draft = client.post("/api/v1/decisions", json=decision(prepare_save=True), headers=headers)
    assert draft.status_code == 200
    draft_id = draft.json()["draft_id"]
    assert client.post(f"/api/v1/decisions/drafts/{draft_id}/save", json={"authorize_save": True},
                       headers=headers).status_code == 200
    assert len(model.calls) == 1
    assert len(client.get("/api/v1/decisions").json()["runs"]) == 1
    now[0] = 120
    assert client.get("/api/v1/auth/session").status_code == 401
    headers = auth_headers(client)
    old_session = client.cookies[session_name]
    assert client.get("/api/v1/auth/session", headers={"Cookie": f"dcos_session={old_session}"}).status_code == 401
    signed_out = client.post("/api/v1/auth/logout", json={}, headers=headers)
    assert signed_out.json() == {"signed_out": True}
    assert_proxy_cookie(signed_out, session_name, "/api/v1", 0)
    assert session_name not in client.cookies
    assert client.get("/api/v1/auth/session", headers={"Cookie": f"{session_name}={old_session}"}).status_code == 401


def test_proxy_transport_rejects_wrong_headers(proxy_web):
    client, _, model, _ = proxy_web
    assert client.get("/", headers={"Origin": PUBLIC_ORIGIN}).status_code == 200
    for host in ("ai.vdcc.cn", "attacker.invalid:8443", "127.0.0.1:8765", "ai.vdcc.cn:8443, ai.vdcc.cn:8443"):
        assert client.get("/", headers={"Host": host, "X-Forwarded-Host": "ai.vdcc.cn:8443"}).status_code == 400
    host = ("Host", "ai.vdcc.cn:8443")
    assert client.get("/", headers=[host, host]).status_code == 400
    for proto in ("http", "https, https", ""):
        assert client.get("/", headers={"X-Forwarded-Proto": proto}).status_code == 403
    forwarded = [("X-Forwarded-Proto", "https")] * 2
    assert client.get("/", headers=forwarded).status_code == 403
    assert client.get("/", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    for origin in (ORIGIN, "https://ai.vdcc.cn", "null"):
        assert client.get("/", headers={"Origin": origin}).status_code == 403
    assert client.get("/", headers=[("Origin", PUBLIC_ORIGIN)] * 2).status_code == 403
    csrf = auth_headers(client)["X-CSRF-Token"]
    for headers in (
        {"X-CSRF-Token": csrf}, {"Origin": PUBLIC_ORIGIN},
        {"Origin": ORIGIN, "X-CSRF-Token": csrf, "X-Forwarded-Host": "127.0.0.1:8765"},
        [("Origin", PUBLIC_ORIGIN), ("X-CSRF-Token", csrf), ("X-CSRF-Token", csrf)],
    ):
        assert client.post("/api/v1/decisions", json=decision(), headers=headers).status_code == 403
    headers = {"Origin": PUBLIC_ORIGIN, "X-CSRF-Token": csrf}
    assert client.post("/api/v1/decisions", content="x", headers=headers).status_code == 415
    assert client.post("/api/v1/decisions", content=iter([b"x" * 17000] * 2),
                       headers={**headers, "Content-Type": "application/json"}).status_code == 413
    assert model.calls == []


def test_proxy_cross_site_navigation_serves_public_shell(proxy_web):
    client, _, _, _ = proxy_web
    response = client.get("/", headers=CROSS_SITE_NAVIGATION)
    assert response.status_code == 200
    assert response.content == (ROOT / "app/web/static/index.html").read_bytes()
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-frame-options"] == "DENY"
    assert "set-cookie" not in response.headers


def test_proxy_cross_site_navigation_rejects_other_methods_and_paths(proxy_web):
    client, _, model, _ = proxy_web
    for method, path in (
        ("HEAD", "/"), ("POST", "/"), ("GET", f"{PUBLIC_ORIGIN}//"),
        ("GET", "/static/workbench.js"), ("GET", "/api/v1/auth/challenge"),
        ("GET", "/mcp"),
    ):
        assert client.request(method, path, headers=CROSS_SITE_NAVIGATION).status_code == 403
    authenticated = {**auth_headers(client), **CROSS_SITE_NAVIGATION}
    assert client.get("/api/v1/decisions", headers=authenticated).status_code == 403
    assert client.post("/api/v1/decisions", headers=authenticated, json=decision()).status_code == 403
    assert model.calls == []


def test_proxy_cross_site_navigation_requires_unambiguous_headers(proxy_web):
    client, _, _, _ = proxy_web
    for header, value in (
        ("Sec-Fetch-Mode", "cors"), ("Sec-Fetch-Dest", "iframe"),
        ("Sec-Fetch-Mode", "navigate, navigate"), ("Sec-Fetch-Dest", "document, document"),
        ("Sec-Fetch-Site", "cross-site, cross-site"),
        ("Origin", "https://external.example"), ("X-Forwarded-Proto", "http"),
    ):
        assert client.get("/", headers={**CROSS_SITE_NAVIGATION, header: value}).status_code == 403
    for header in ("Sec-Fetch-Mode", "Sec-Fetch-Dest"):
        incomplete = {key: value for key, value in CROSS_SITE_NAVIGATION.items() if key != header}
        assert client.get("/", headers=incomplete).status_code == 403
    for header in [
        *CROSS_SITE_NAVIGATION.items(), ("X-Forwarded-Proto", "https"),
        ("Origin", PUBLIC_ORIGIN), ("Host", "ai.vdcc.cn:8443"),
    ]:
        status = 400 if header[0] == "Host" else 403
        assert client.get("/", headers=[*CROSS_SITE_NAVIGATION.items(), header, header]).status_code == status
    assert client.get("/", headers={**CROSS_SITE_NAVIGATION, "Host": "external.example:8443"}).status_code == 400


def test_local_cross_site_navigation_remains_forbidden(web):
    client, *_ = web
    assert client.get("/", headers=CROSS_SITE_NAVIGATION).status_code == 403


@pytest.mark.parametrize(("peer", "protocol", "expected"), [
    (None, "https", 403), (("192.0.2.1", 5555), "https", 403),
    (("127.0.0.1", 5555), None, 403), (("::1", 5555), "https", 200),
])
def test_proxy_requires_immediate_loopback_and_https(proxy_web, peer, protocol, expected):
    _, app, _, _ = proxy_web

    async def check():
        transport = httpx.ASGITransport(app=app, client=peer)
        async with httpx.AsyncClient(transport=transport, base_url=PUBLIC_ORIGIN) as client:
            headers = {
                "Forwarded": "for=127.0.0.1;proto=https;host=ai.vdcc.cn:8443",
                "X-Forwarded-For": "127.0.0.1",
                "X-Forwarded-Host": "ai.vdcc.cn:8443",
            }
            if protocol:
                headers["X-Forwarded-Proto"] = protocol
            assert (await client.get("/", headers=headers)).status_code == expected
            assert (await client.get("/", headers={**headers, **CROSS_SITE_NAVIGATION})).status_code == expected

    asyncio.run(check())


def test_proxy_login_limit_is_global_and_recovers(proxy_web):
    client, app, _, now = proxy_web
    for _ in range(6):
        assert login(client, "invalid-test-token").status_code == 401
    with TestClient(app, base_url=PUBLIC_ORIGIN, client=("::1", 7777), headers={
        **PROXY_HEADERS, "X-Forwarded-For": "192.0.2.1",
    }) as other:
        assert login(other).status_code == 429
        now[0] = 60
        assert login(other).status_code == 200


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


def test_question_history_keeps_submission_when_model_times_out(web):
    from app.agent.service import ChatModel

    _, _, engine, _, services, config = web
    submission_id = str(uuid4())
    payload = decision(submission_id=submission_id)

    def slow(request):
        assert list_questions(engine, 20, 0)["questions"][0]["id"] == submission_id
        raise httpx.ReadTimeout("private upstream response", request=request)

    async def predict(request, model):
        return await model.generate("system", "payload")

    model = ChatModel("https://example.test/v1/chat/completions", "fake", "test",
                      transport=httpx.MockTransport(slow))
    services = replace(services, decider=predict, model_factory=lambda: model)
    with TestClient(create_app(config, services=services), base_url=ORIGIN, client=("127.0.0.1", 5555)) as client:
        response = client.post("/api/v1/decisions", headers=auth_headers(client), json=payload)
        assert client.get("/api/v1/questions").json()["questions"][0]["question"] == payload["question"]
        assert client.get("/api/v1/decisions").json()["runs"] == []
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "model_timeout"
    assert "private upstream response" not in response.text


def test_question_history_authentication_pagination_and_independent_delete(web):
    client, model, engine, _, services, config = web
    question_id = str(uuid4())
    delete_path = f"/api/v1/questions/{question_id}/delete"
    assert client.get("/api/v1/questions").status_code == 401
    assert client.post(delete_path, json={}, headers={"Origin": ORIGIN}).status_code == 401
    headers = auth_headers(client)
    legacy = client.post("/api/v1/decisions", json=save_request(), headers=headers)
    assert legacy.status_code == 200
    assert client.get("/api/v1/questions").json() == {"questions": [], "next_offset": None}

    rejected = decision(submission_id=question_id, authorize_model=False)
    assert client.post("/api/v1/decisions", json=rejected, headers=headers).status_code == 403
    saved = save_request(submission_id=question_id, question="合成问题一")
    run = client.post("/api/v1/decisions", json=saved, headers=headers)
    assert run.status_code == 200
    draft = decision(submission_id=str(uuid4()), question="合成问题二")
    assert client.post("/api/v1/decisions", json=draft, headers=headers).status_code == 200
    for payload in (saved, draft):
        replay = client.post("/api/v1/decisions", json=payload, headers=headers)
        assert replay.status_code == 409 and replay.json()["error"]["code"] == "submission_already_received"
    assert len(model.calls) == 3

    with TestClient(create_app(config, services=services), base_url=ORIGIN, client=("127.0.0.1", 5555)) as reopened:
        fresh_headers = auth_headers(reopened)
        first = reopened.get("/api/v1/questions?limit=1")
        assert first.headers["cache-control"] == "no-store"
        assert first.json()["questions"][0]["question"] == draft["question"]
        assert first.json()["next_offset"] == 1
        second = reopened.get("/api/v1/questions?limit=1&offset=1").json()
        assert second["questions"][0]["question"] == saved["question"] and second["next_offset"] is None
        edit_path = f"/api/v1/questions/{question_id}/edit"
        updated = {"question": "修改后的 Search_100% 问题"}
        assert reopened.post(edit_path, json=updated, headers={"Origin": ORIGIN}).status_code == 403
        assert reopened.post(edit_path, json={"question": " "}, headers=fresh_headers).status_code == 400
        assert reopened.post(edit_path, json=updated, headers=fresh_headers).json() == {"updated": True}
        matches = reopened.get("/api/v1/questions", params={"q": "search_100%", "limit": 100}).json()
        assert [item["question"] for item in matches["questions"]] == [updated["question"]]
        assert reopened.get("/api/v1/questions", params={"q": "Search_%"}).json()["questions"] == []
        assert reopened.get("/api/v1/questions?limit=101").status_code == 400
        assert reopened.post(delete_path, json={}, headers={"Origin": ORIGIN}).status_code == 403
        assert reopened.post(delete_path, json={}, headers=fresh_headers).json() == {"deleted": True}
        assert reopened.post(edit_path, json=updated, headers=fresh_headers).status_code == 404
        assert reopened.post("/api/v1/decisions", json=saved, headers=fresh_headers).status_code == 409
        assert [item["id"] for item in reopened.get("/api/v1/questions").json()["questions"]] == [draft["submission_id"]]
        run_id = run.json()["run_id"]
        assert reopened.get(f"/api/v1/decisions/{run_id}").json() == run.json()

    with engine.connect() as connection:
        assert connection.scalar(select(WebQuestion.question).where(WebQuestion.id == question_id)) is None


def test_question_history_migrates_web_revision_two(web):
    client, _, engine, _, _, _ = web
    with engine.begin() as connection:
        WebQuestion.__table__.drop(connection)
        connection.execute(WebSchema.__table__.delete().where(WebSchema.revision == 3))
    headers = auth_headers(client)
    pending = decision(submission_id=str(uuid4()))
    assert client.post("/api/v1/decisions", json=pending, headers=headers).json()["error"]["code"] == "migration_required"
    migrate(engine)
    migrate(engine)
    with engine.connect() as connection:
        assert set(connection.scalars(select(WebSchema.revision))) == {1, 2, 3}
    assert client.get("/api/v1/questions").json() == {"questions": [], "next_offset": None}
    assert client.post("/api/v1/decisions", json=pending, headers=headers).status_code == 200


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


@pytest.mark.parametrize("web_search", [False, True])
def test_save_generated_decision_without_regenerating(web, web_search):
    client, model, _, now, _, _ = web
    headers = auth_headers(client)
    generated = client.post("/api/v1/decisions", json=decision(question="原始自测问题", prepare_save=True,
                                                               enable_web_search=web_search),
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
    if web_search:
        assert record["judgment"]["evidence_ids"] == ["W1"]
        [evidence] = record["sources"]["web_search"]["items"]
        assert evidence["id"] == "W1" and evidence["kind"] == "web_search"
        assert evidence["source"] == {
            "title": "发布记录", "url": "https://example.test/releases", "date": "2026-12-19",
        }
        assert client.get(f"/api/v1/decisions/{record['run_id']}").json() == record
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


def test_publication_errors_ignore_message_text():
    from app.cognition.errors import (
        PublicationConflict, PublicationError, PublicationNotFound, PublicationUnavailable,
        RecoveryRequired, ReviewRequired,
    )
    from app.web.server import domain_error

    for error, status, code, retry in (
        (ReviewRequired, 409, "review_required", False),
        (PublicationConflict, 409, "conflict", False),
        (RecoveryRequired, 503, "recovery_required", False),
        (PublicationNotFound, 404, "not_found", False),
        (PublicationUnavailable, 503, "dependency_unavailable", True),
        (PublicationError, 503, "publication_error", False),
    ):
        for message in ("not found disabled baseline failed", "文案已变化"):
            result = domain_error(error(message))
            assert (result.status, result.code, result.retryable) == (status, code, retry)
            assert message not in result.message


def test_model_config_endpoints(web, tmp_path, monkeypatch):
    client, _, _, _, _, _ = web
    cfg_file = tmp_path / "llm-config.json"
    monkeypatch.setenv("DENGCONG_LLM_CONFIG_PATH", str(cfg_file))
    assert client.get("/api/v1/system/model-config").status_code == 401
    headers = auth_headers(client)

    initial = client.get("/api/v1/system/model-config")
    assert initial.status_code == 200
    assert "api_key" not in initial.json()

    # Reject wrong path suffix for Anthropic
    bad_suffix = client.post("/api/v1/system/model-config", json={
        "protocol": "anthropic",
        "endpoint": "https://api.anthropic.com/v1/chat/completions",
        "model": "claude-sonnet-4-5",
        "api_key": "sk-ant-secret1234",
        "read_timeout_seconds": 60,
        "allow_http": False,
    }, headers=headers)
    assert bad_suffix.status_code == 400
    assert "/messages" in bad_suffix.json()["error"]["message"]

    # Reject public HTTP without explicit confirmation
    bad_http = client.post("/api/v1/system/model-config", json={
        "protocol": "openai",
        "endpoint": "http://gateway.example.test/v1/chat/completions",
        "model": "gpt-4.1",
        "api_key": "sk-secret1234",
        "read_timeout_seconds": 60,
        "allow_http": False,
    }, headers=headers)
    assert bad_http.status_code == 400
    assert bad_http.json()["error"]["code"] == "http_confirmation_required"

    # Save valid Anthropic HTTP config with explicit confirmation
    saved = client.post("/api/v1/system/model-config", json={
        "protocol": "anthropic",
        "endpoint": "http://gateway.example.test/v1/messages",
        "model": "claude-sonnet-4-5",
        "api_key": "sk-ant-secret1234",
        "read_timeout_seconds": 90,
        "allow_http": True,
    }, headers=headers)
    assert saved.status_code == 200
    data = saved.json()
    assert data["source"] == "ui"
    assert data["protocol"] == "anthropic"
    assert data["scheme"] == "http"
    assert data["api_key_configured"] is True
    assert "secret1234" not in json.dumps(data)

    # Reset removes UI override
    reset = client.post("/api/v1/system/model-config/reset", json={}, headers=headers)
    assert reset.status_code == 200
    assert reset.json()["config_file_exists"] is False


def test_model_config_test_endpoint(tmp_path, monkeypatch):
    from app.agent.service import ChatModel

    engine = create_engine(f"sqlite:///{tmp_path / 'model-test.sqlite'}")
    MemoryStore(engine).initialize()
    EvolutionStore(engine).initialize()
    PublicationStore(engine).migrate()
    EvaluationStore(engine).migrate("隔离测试")
    migrate(engine)
    monkeypatch.setenv("DENGCONG_ENABLE_WEB", "1")
    monkeypatch.setenv("DENGCONG_ENABLE_MODEL_CONTEXT", "1")

    def handler(_request):
        return httpx.Response(200, json={"content": [{"type": "text", "text": "OK"}]})

    model = ChatModel(
        "https://api.anthropic.com/v1/messages", "sk-ant-test", "claude-sonnet-4-5",
        protocol="anthropic", transport=httpx.MockTransport(handler),
    )
    services = Services(engine_factory=lambda: engine, model_factory=lambda: model)
    config = WebConfig("127.0.0.1", 8765, hashlib.sha256(TOKEN.encode()).digest(), 30)
    with TestClient(create_app(config, services=services), base_url=ORIGIN, client=("127.0.0.1", 5555)) as client:
        headers = auth_headers(client)
        assert client.post("/api/v1/system/model-config/test", json={"authorize_test": False}, headers=headers).status_code == 403
        res = client.post("/api/v1/system/model-config/test", json={"authorize_test": True}, headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert body["protocol"] == "anthropic"
        assert body["model"] == "claude-sonnet-4-5"
    engine.dispose()
