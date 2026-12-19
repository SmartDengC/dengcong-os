import asyncio
import json
from datetime import date, datetime, timezone

import httpx
import pytest
from sqlalchemy import create_engine, event

from app.agent.service import ChatModel
from app.cognition.service import SnapshotChanged
from app.memory.service import Memory, MemoryStore
from app.ops import performance
from app.retrieval.memory import search_candidates
from test_publication import backend, bootstrap, candidate, local_postgres, publish_and_activate, workspace, REASON


@pytest.mark.parametrize("backend", ["sqlite", "postgresql"], indirect=True)
def test_group_query_matches_ordered_literal_search(backend, tmp_path):
    engine = create_engine(backend or f"sqlite:///{tmp_path / 'replay.db'}")
    store = MemoryStore(engine)
    store.initialize()
    terms = ["SQL", "中文", "100%", "a_b", "/_", "a/b", "空", "空白"]
    with engine.begin() as db:
        db.execute(Memory.__table__.insert(), [
            dict(id=f"{i:03d}", kind=("feedback", "experience", "decision")[i % 3],
                 title=("SQL", "sql", "中文", "100%", "100X", "a_b", "a-b", "/_", "a/b", "空白")[i % 10],
                 body="中文" if i % 5 == 0 else "text", source="test", status="test",
                 occurred_on=date(2026, 1, 1), created_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
                 details={"i": i}) for i in range(120)])
    queries = []

    @event.listens_for(engine, "before_cursor_execute")
    def count(*args):
        queries.append(1)

    for words in (terms, terms[::-1], ["100%", "a_b"], ["未命中"], ["SQL", "SQL"]):
        expected = {}
        for term in words:
            for kind in ("decision", "experience"):
                for row in store.search(term, limit=2, kind=kind):
                    expected[row["id"]] = row
        queries.clear()
        assert search_candidates(store, words, per_group_limit=2) == list(expected.values())
        assert len(queries) == 1
    engine.dispose()


def test_git_reader_is_request_local_and_rechecks_head(workspace, monkeypatch):
    service, evolution, source = workspace
    initial = bootstrap(service, source)
    publish_and_activate(service, service.preview(candidate(evolution, initial)["proposal_id"]), REASON)
    original = service.repo._read_object
    calls = []

    def read(oid):
        calls.append(oid)
        return original(oid)

    monkeypatch.setattr(service.repo, "_read_object", read)
    assert len(service.versions()) == 2
    assert len(calls) == len(set(calls)) == 2
    service.versions()
    assert calls[:2] == calls[2:]
    current = service.repo.head()
    heads = iter([current, current, initial.commit])
    monkeypatch.setattr(service.repo, "head", lambda **kwargs: next(heads))
    with pytest.raises(SnapshotChanged):
        service.versions()


def test_provider_usage_counts_only_reported_values(monkeypatch, capsys):
    metrics = performance.Performance()
    monkeypatch.setattr(performance, "metrics", metrics)
    usages = iter([None, {"prompt_tokens": 0, "total_tokens": 11, "completion_tokens": "private"}])

    def respond(_):
        return httpx.Response(200, json={"choices": [{"message": {"content": "private reply"}}],
                                         "usage": next(usages)})

    model = ChatModel("https://example.test/chat/completions", "private key", "example",
                      transport=httpx.MockTransport(respond))
    for i in range(2):
        assert asyncio.run(model.generate("private", "问题")) == "private reply"
        if not i:
            assert metrics.snapshot()["total_tokens"] is None
    report = metrics.snapshot()
    assert report["input_chars"] == 18 and report["responses"] == 2
    assert report["total_tokens"] == 11 and report["total_tokens_reported"] == 1
    assert report["prompt_tokens"] == 0 and report["completion_tokens"] is None
    assert report["latency"]["model"]["samples"] == 2
    metrics.emit()
    assert "private" not in capsys.readouterr().err
