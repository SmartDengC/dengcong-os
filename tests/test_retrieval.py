"""Live retrieval shares data access, with separate decision and Context policies."""
import asyncio
import json
from dataclasses import replace
from datetime import date
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine

from app.agent.service import Evidence as AgentEvidence, Request
from app.application import Services
from app.cognition.service import PublicationError, SkillMetadata, SkillSection, SkillSnapshot
from app.context.models import ContextRequest
from app.context.policy import ClientPolicy
from app.knowledge.provider import KnowledgeChunk
from app.memory.service import MemoryStore
from app.retrieval.evidence import Evidence
from app.retrieval.memory import search_candidates


def test_candidates_preserve_group_limits_and_first_hit_order():
    store = Mock()
    store.search_groups.return_value = [{"id": key} for key in "abc"]
    assert search_candidates(store, ["one", "two", "one"], per_group_limit=1) == [
        {"id": "a"}, {"id": "b"}, {"id": "c"},
    ]
    store.search_groups.assert_called_once_with([
        ("one", "decision"), ("one", "experience"), ("two", "decision"), ("two", "experience"),
    ], 1)
    with pytest.raises(ValueError):
        search_candidates(store, ["one"], kinds=["feedback"], per_group_limit=1)
    assert store.search_groups.call_count == 1


@pytest.fixture
def sources(tmp_path, monkeypatch):
    monkeypatch.setenv("DENGCONG_COGNITION_MODE", "managed")
    monkeypatch.delenv("DENGCONG_DATABASE_URL", raising=False)
    monkeypatch.delenv("DENGCONG_COGNITION_REPO", raising=False)
    snapshot = SkillSnapshot(
        metadata=SkillMetadata(name="fixture", description="fixture"),
        sections=[SkillSection(heading="RAG", content="RAG guidance")],
        content_sha256="1" * 64, git_commit="2" * 40, matches_git_commit=True,
        source_mode="managed", version_id="pinned", version_number=7,
    )
    engine = create_engine(f"sqlite:///{tmp_path / 'sources.sqlite'}")
    store = MemoryStore(engine)
    store.initialize()
    for kind, title, body in (
        ("decision", "Decision", "RAG SQL"),
        ("experience", "RAG SQL", "RAG " * 180),
        ("feedback", "RAG SQL", "excluded feedback"),
    ):
        store.add(record_id=kind, kind=kind, title=title, body=body, source="local-only",
                  occurred_on=date(2026, 1, 1), details={"options": ["x"], "selected": "x"})

    class Knowledge:
        async def search(self, query, top_k):
            return [KnowledgeChunk(text=query, source_id="fixture", filename="private-name")]

    class Model:
        async def generate(self, system, payload):
            assert "excluded feedback" not in payload
            ids = [item["id"] for group in json.loads(payload)["sources"].values() for item in group["items"]]
            return json.dumps(dict(conclusion="ok", rationale=[], alternatives=[], risks=[],
                                   uncertainties=[], evidence_ids=ids, confidence="high"))

    loader = Mock(return_value=snapshot)
    try:
        yield Services(engine_factory=Mock(return_value=engine), knowledge_factory=Mock(side_effect=Knowledge),
                       snapshot_loader=loader, model_factory=Mock(side_effect=Model),
                       publication_factory=lambda: SimpleNamespace(current=lambda: SimpleNamespace(snapshot=loader)))
    finally:
        engine.dispose()


def test_live_readers_keep_separate_order_fields_and_budgets(sources):
    assert AgentEvidence is Evidence
    decision = asyncio.run(sources.predict(Request(question="RAG SQL", keywords=["RAG", "SQL"], mode="twin")))
    sources.snapshot_loader.assert_called_once_with()
    items = decision["sources"]
    assert items["cognition"]["version"]["version_id"] == "pinned"
    assert [row["source"]["id"] for row in items["memory"]["items"]] == ["decision", "experience"]
    assert "details" in json.loads(items["memory"]["items"][0]["text"])
    assert items["knowledge"]["items"][0]["source"]["filename"] == "private-name"

    request = ContextRequest(task="RAG SQL", include_memory=True, include_knowledge=True, include_full_evidence=True)
    client = ClientPolicy("reader", frozenset({"cognition:read", "memory:read", "knowledge:read"}))
    result = asyncio.run(sources.get_personal_context(request, client))
    assert result["version"]["version_id"] == "pinned"
    rows = result["sources"]["memory"]["items"]
    assert [(row["id"], row["source"]["id"]) for row in rows] == [("M1", "experience"), ("M2", "decision")]
    assert rows[0]["truncated"] and len(rows[0]["text"]) == 500
    assert rows[1]["text"] == "RAG SQL"
    assert set(rows[1]["source"]) == {"id", "kind", "title", "occurred_on"}
    assert result["sources"]["knowledge"]["items"][0]["source"] == {"source_id": "fixture"}
    assert sources.model_factory.call_count == 1


def test_unrequested_and_unauthorized_sources_stay_lazy(sources):
    request = ContextRequest(task="RAG", include_memory=True, include_knowledge=True)
    result = asyncio.run(sources.get_personal_context(request, ClientPolicy("reader")))
    for kind in ("memory", "knowledge"):
        assert result["sources"][kind]["status"] == "unauthorized"
    sources.engine_factory.assert_not_called()
    sources.model_factory.assert_not_called()
    query = Request(question="RAG", mode="assistant", include_knowledge=False)
    assert asyncio.run(sources.predict(query))["sources"]["knowledge"]["status"] == "skipped"
    sources.knowledge_factory.assert_not_called()


def test_managed_snapshot_failure_stops_live_graph(sources):
    invalid = sources.snapshot_loader.return_value.model_copy(update={"matches_git_commit": False})
    model = Mock()
    services = replace(sources, snapshot_loader=lambda: invalid, model_factory=lambda: model)
    with pytest.raises(PublicationError):
        asyncio.run(services.predict(Request(question="RAG", mode="assistant")))
    model.generate.assert_not_called()
    services.engine_factory.assert_not_called()
    services.knowledge_factory.assert_not_called()


@pytest.mark.parametrize("count", [1, 4, 8, 0])
def test_entrypoint_replay_preserves_query_and_order(sources, count):
    words = ["RAG", "SQL", "索引", "缓存", "版本", "模型", "权限", "评估"][:count]
    question = "如何在不改变当前生效认知的情况下评估新版本" * 20
    if not words:
        MemoryStore(sources.engine_factory()).add(
            record_id="long", kind="experience", title="长问题", body=question[:250],
            source="fixture", occurred_on=date(2026, 1, 1),
        )
    query = Request(question=question, keywords=words, include_knowledge=False, mode="assistant")
    agent = asyncio.run(sources.predict(query))["sources"]["memory"]["items"]
    context = asyncio.run(sources.get_personal_context(
        ContextRequest(task=question, keywords=words, include_memory=True),
        ClientPolicy("reader", frozenset({"cognition:read", "memory:read"})),
    ))["sources"]["memory"]["items"]
    assert [item["source"]["id"] for item in agent] == (["decision", "experience"] if words else ["long"])
    assert [item["source"]["id"] for item in context] == (["experience", "decision"] if words else ["long"])
    sources.knowledge_factory.assert_not_called()
