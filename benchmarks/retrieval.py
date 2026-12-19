"""Offline, synthetic performance replay. Run with python -m benchmarks.retrieval."""
import argparse
from datetime import date, datetime, timezone
from pathlib import Path
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter
from uuid import uuid4

from sqlalchemy import create_engine, event

from app.cognition.repository import GitRepository, Manifest, digest
from app.memory.service import Memory, MemoryStore
from app.retrieval.memory import EVIDENCE_KINDS, search_candidates


def baseline(store, terms, limit):
    hits = {}
    for term in terms:
        for kind in EVIDENCE_KINDS:
            for row in store.search(term, limit, kind):
                hits[row["id"]] = row
    return list(hits.values())


def replay_memory(root):
    engine = create_engine(f"sqlite:///{root / 'replay.sqlite'}")
    store = MemoryStore(engine)
    store.initialize()
    words = ["检索", "排序", "策略", "证据", "反馈", "引用", "版本", "召回"]
    long_query = "如何在不切换正式版本的前提下独立评估新的认知规则" * 12
    with engine.begin() as connection:
        connection.execute(Memory.__table__.insert(), [
            dict(id=str(i), kind=("decision", "experience", "feedback")[i % 3], title=words[i % 8],
                 body=long_query if i == 0 else words[(i + 3) % 8] + "合成样本" * 30,
                 source="benchmark", status="fixture", occurred_on=date(2026, 1, i % 28 + 1),
                 created_at=datetime(2026, 1, 1, tzinfo=timezone.utc), details={})
            for i in range(480)])
    calls = 0

    @event.listens_for(engine, "before_cursor_execute")
    def count(*args):
        nonlocal calls
        calls += 1

    for name, terms in [("1", words[:1]), ("4", words[:4]), ("8", words), ("repeat", words[:1] * 4),
                        ("long", [long_query[:250]]), ("empty", ["无匹配"])]:
        expected = baseline(store, terms, 5)
        for label, run in (("before", lambda: baseline(store, terms, 5)),
                           ("after", lambda: search_candidates(store, terms, per_group_limit=5))):
            assert run() == expected
            times = []
            for _ in range(30):
                calls = 0
                start = perf_counter()
                actual = run()
                times.append((perf_counter() - start) * 1000)
                assert actual == expected
            print(name, label, "sql", calls, "hits", len(expected), "median/p95 ms",
                  round(median(times), 2), round(quantiles(times, n=100, method="inclusive")[94], 2))
    engine.dispose()


def replay_git(root):
    class CountedGit(GitRepository):
        calls = 0

        def git(self, *args, **kwargs):
            self.calls += 1
            return super().git(*args, **kwargs)

    repo = CountedGit(root / "versions.git")
    repo.initialize()
    versions = []
    raw = "---\nname: replay\ndescription: synthetic\n---\n## 策略\n合成规则\n".encode()
    for number in range(1, 51):
        previous = versions[-1] if versions else None
        manifest = Manifest(version_id=uuid4(), version_number=number, operation_id=uuid4(),
                            operation_type="rollback" if previous else "bootstrap",
                            parent_version_id=previous.manifest.version_id if previous else None,
                            parent_git_commit=previous.commit if previous else None,
                            content_sha256=digest(raw), proposal_id=None, proposal_digest=None, review_event_id=None,
                            rollback_target_version_id=versions[0].manifest.version_id if previous else None,
                            active_rule_refs=[], created_at=datetime.now(timezone.utc),
                            source_git_commit=None if previous else "1" * 40,
                            source_sha256=None if previous else digest(raw))
        versions.append(repo.build(manifest, raw))
    for size in (1, 20, 50):
        # Current version check followed by the requested newest-first history.
        sequence = [versions[-1], *reversed(versions[-size:])]
        for label, read in (("before", repo.read), ("after", repo.reader())):
            repo.calls = 0
            start = perf_counter()
            for expected in sequence:
                assert read(expected.commit) == expected
            print(size, label, "git", repo.calls, "ms", round((perf_counter() - start) * 1000, 2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--git", action="store_true", help="Replay 50 real temporary Git objects")
    with TemporaryDirectory() as directory:
        (replay_git if parser.parse_args().git else replay_memory)(Path(directory).resolve())
