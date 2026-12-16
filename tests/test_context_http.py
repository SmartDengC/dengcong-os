import asyncio
import hashlib
import json

from starlette.testclient import TestClient

TOKEN_A = "a" * 43
TOKEN_B = "b" * 43
TOKEN_NO_SCOPE = "c" * 43
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


def write_credentials(path, clients):
    new = path.with_suffix(".new")
    new.write_text(json.dumps([
        {"client_id": name, "token_sha256": hashlib.sha256(token.encode()).hexdigest(), "scopes": scopes}
        for name, token, scopes in clients
    ]))
    new.replace(path)


def call(client, token, method, params=None):
    headers = {**HEADERS, "Authorization": f"Bearer {token}"} if token else HEADERS
    return client.post("/mcp", headers=headers,
                       json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def test_remote_auth_scope_rate_limit_and_independent_revocation(tmp_path, caplog):
    from app.context.http import HttpLimits, create_http_app

    path = tmp_path / "credentials.json"
    clients = [("a", TOKEN_A, ["cognition:read"]), ("b", TOKEN_B, ["cognition:read"]),
               ("no-scope", TOKEN_NO_SCOPE, ["memory:read"])]
    write_credentials(path, clients)
    app = create_http_app("https://context.example.com/mcp", path, limits=HttpLimits(requests_per_minute=3))
    caplog.set_level("INFO", logger="dengcong.context.audit")
    with TestClient(app, base_url="https://context.example.com") as client:
        assert call(client, None, "tools/list").status_code == 401
        assert client.post("/mcp", headers={**HEADERS, "Cookie": "__Secure-dcos_session=synthetic-session"},
                           json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
        assert call(client, "wrong", "tools/list").status_code == 401
        assert call(client, TOKEN_NO_SCOPE, "tools/list").status_code == 403
        listed = call(client, TOKEN_A, "tools/list")
        assert listed.status_code == 200
        assert {tool["name"] for tool in listed.json()["result"]["tools"]} == {
            "get_personal_context", "get_cognition_version",
        }
        assert call(client, TOKEN_A, "tools/call", {"name": "record_feedback", "arguments": {}}).json()["result"]["isError"]
        query = {"name": "get_personal_context", "arguments": {"task": "private query", "include_memory": True}}
        first = call(client, TOKEN_A, "tools/call", query).json()["result"]["structuredContent"]
        assert first["sources"]["memory"]["status"] == "unauthorized"
        assert call(client, TOKEN_A, "tools/list").status_code == 429
        assert call(client, TOKEN_B, "tools/list").status_code == 200
        write_credentials(path, clients[1:])
        assert call(client, TOKEN_A, "tools/list").status_code == 401
        assert call(client, TOKEN_B, "tools/list").status_code == 200
    assert "get_personal_context" in caplog.text
    assert TOKEN_A not in caplog.text and "private query" not in caplog.text


def test_remote_rejects_oversize_and_foreign_origin(tmp_path):
    from app.context.http import HttpLimits, create_http_app

    path = tmp_path / "credentials.json"
    write_credentials(path, [("a", TOKEN_A, ["cognition:read"])])
    app = create_http_app("https://context.example.com/mcp", path, limits=HttpLimits(max_request_bytes=1024))
    auth = {**HEADERS, "Authorization": f"Bearer {TOKEN_A}"}
    with TestClient(app, base_url="https://context.example.com") as client:
        assert client.post("/mcp", headers=auth, content=b"x" * 1025).status_code == 413
        assert client.post("/mcp", headers=auth, content=iter([b"x" * 600] * 2)).status_code == 413
        assert client.post("/mcp", headers={**auth, "Origin": "https://other.example.com"}, json={}).status_code == 403
        assert client.post("/mcp", headers={**auth, "Host": "other.example.com"}, json={}).status_code == 421
        invalid_limit = call(client, TOKEN_A, "tools/call", {
            "name": "get_personal_context", "arguments": {"task": "RAG", "limit": 21},
        })
        assert invalid_limit.json()["result"]["isError"]


def test_remote_enforces_request_deadline(tmp_path, monkeypatch):
    from app.application import Services
    from app.context.http import HttpLimits, create_http_app

    class SlowKnowledge:
        async def search(self, query, top_k):
            await asyncio.sleep(2)
            raise AssertionError("Timed-out retrieval should have been cancelled")

    monkeypatch.setenv("DENGCONG_COGNITION_MODE", "legacy")
    path = tmp_path / "credentials.json"
    write_credentials(path, [("a", TOKEN_A, ["cognition:read", "knowledge:read"])])
    app = create_http_app("https://context.example.com/mcp", path, Services(knowledge_factory=SlowKnowledge),
                          limits=HttpLimits(request_timeout=0.1))
    with TestClient(app, base_url="https://context.example.com") as client:
        response = call(client, TOKEN_A, "tools/call", {
            "name": "get_personal_context", "arguments": {"task": "RAG", "include_knowledge": True},
        })
        assert response.status_code == 504


def test_remote_bounds_serialized_evidence_and_separates_full_scope(tmp_path, monkeypatch):
    from app.application import Services
    from app.cognition.service import parse_skill_bytes
    from app.context.http import create_http_app

    raw = "---\nname: Fixture\ndescription: Context limit\n---\n"
    raw += "".join(f"## RAG {index}\n{'RAG 证据' * 420}\n" for index in range(20))
    snapshot = parse_skill_bytes(raw.encode())
    snapshot.source_mode = "managed"
    snapshot.git_commit = "a" * 40
    snapshot.matches_git_commit = True
    snapshot.version_id = "f8db4afe-9b1b-40f0-a875-c2cde21caef1"
    snapshot.version_number = 1

    class Publication:
        def current(self):
            return self

        def snapshot(self):
            return snapshot

    monkeypatch.setenv("DENGCONG_COGNITION_MODE", "managed")
    path = tmp_path / "credentials.json"
    write_credentials(path, [("a", TOKEN_A, ["cognition:read", "evidence:full"]), ("b", TOKEN_B, ["cognition:read"])])
    app = create_http_app("https://context.example.com/mcp", path, Services(publication_factory=Publication))
    query = {"name": "get_personal_context", "arguments": {"task": "RAG", "limit": 20, "include_full_evidence": True}}
    with TestClient(app, base_url="https://context.example.com") as client:
        full_response = call(client, TOKEN_A, "tools/call", query)
        full = full_response.json()["result"]["structuredContent"]
        limited = call(client, TOKEN_B, "tools/call", query).json()["result"]["structuredContent"]
    assert {"code": "response_truncated", "source": None} in full["warnings"]
    assert {"code": "unauthorized", "source": "full_evidence"} in limited["warnings"]
    assert len(full["sources"]["cognition"]["items"][0]["text"]) == 1800
    assert len(limited["sources"]["cognition"]["items"][0]["text"]) == 500
    assert len(full_response.content) <= 32_768


def test_wire_budget_keeps_both_authorized_sources_in_recovery(tmp_path, monkeypatch):
    from datetime import date

    from sqlalchemy import create_engine

    from app.application import Services
    from app.cognition.service import RecoveryRequired
    from app.context.http import create_http_app
    from app.knowledge.provider import KnowledgeChunk
    from app.memory.service import MemoryStore

    engine = create_engine(f"sqlite:///{tmp_path / 'memory.sqlite'}")
    memory = MemoryStore(engine)
    memory.initialize()
    text = "RAG " + "\x01" * 1796
    memory.add(kind="experience", title="RAG", body=text, source="fixture", occurred_on=date(2026, 12, 9))

    class Knowledge:
        async def search(self, query, top_k):
            return [KnowledgeChunk(text=text, source_id="doc")]

    def unavailable():
        raise RecoveryRequired("Fixture recovery")

    path = tmp_path / "credentials.json"
    scopes = ["cognition:read", "memory:read", "knowledge:read", "evidence:full"]
    write_credentials(path, [("a", TOKEN_A, scopes)])
    monkeypatch.setenv("DENGCONG_COGNITION_MODE", "managed")
    application = Services(publication_factory=unavailable, knowledge_factory=Knowledge,
                           engine_factory=lambda: engine)
    app = create_http_app("https://context.example.com/mcp", path, application)
    query = {"name": "get_personal_context", "arguments": {
        "task": "RAG", "include_memory": True, "include_knowledge": True, "include_full_evidence": True,
    }}
    with TestClient(app, base_url="https://context.example.com") as client:
        response = call(client, TOKEN_A, "tools/call", query)
    result = response.json()["result"]["structuredContent"]
    assert result["sources"]["memory"]["items"] and result["sources"]["knowledge"]["items"]
    assert result["sources"]["cognition"]["status"] == "recovery_required"
    assert len(response.content) <= 32_768
    engine.dispose()
