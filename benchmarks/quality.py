"""Synthetic decision replay with a deterministic citation probe, no live model or data."""
import asyncio
import json
import os
from datetime import date
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from unittest.mock import patch

from sqlalchemy import create_engine

from app.agent.graph import decide
from app.agent.service import Request
from app.cognition.service import SkillMetadata, SkillSnapshot
from app.memory.service import MemoryStore
from app.ops import performance


class CitationProbe:
    """Cite only evidence still containing the expected marker at the tested budget."""

    def __init__(self, cap):
        self.cap = cap
        self.sizes = []

    async def generate(self, system, payload):
        data = json.loads(payload)
        rows = data["sources"]["memory"]["items"]
        for row in rows:
            if len(row["text"]) > self.cap:
                row["text"] = row["text"][:self.cap]
                row["truncated"] = True
        self.sizes.append(len(system) + len(json.dumps(data, ensure_ascii=False)))
        citations = [row["id"] for row in rows if data["question"] in row["text"]]
        return json.dumps(dict(conclusion="合成回放", rationale=[], alternatives=[], risks=[], uncertainties=[],
                               evidence_ids=citations, confidence="low"))


async def replay(root):
    engine = create_engine(f"sqlite:///{root / 'quality.db'}")
    store = MemoryStore(engine)
    store.initialize()
    snapshot = SkillSnapshot(metadata=SkillMetadata(name="test", description="synthetic"), sections=[],
                             content_sha256="0" * 64, git_commit="1" * 40, matches_git_commit=True,
                             source_mode="managed", version_id="synthetic", version_number=1)
    questions = [f"第{i:02d}组方案的适用条件是什么" for i in range(30)]
    for i, question in enumerate(questions):
        offset = (100, 700, 1300)[i % 3]
        store.add(record_id=str(i), kind="experience", title="合成记录", source="fixture",
                  body="甲" * offset + question + "乙" * (1550 - offset), occurred_on=date(2026, 1, 1))
    for cap in (1800, 900):
        probe = CitationProbe(cap)
        metrics = performance.Performance()
        hits = valid = 0
        with patch.object(performance, "metrics", metrics), patch.dict(os.environ, DENGCONG_COGNITION_MODE="managed"):
            for i, question in enumerate(questions):
                result = await decide(Request(question=question, mode="assistant", include_knowledge=False),
                                      probe, snapshot_loader=lambda: snapshot, engine_factory=lambda: engine)
                ids = result["judgment"]["evidence_ids"]
                evidence = {item["id"]: item["source"]["id"] for item in result["sources"]["memory"]["items"]}
                hits += any(evidence[key] == str(i) for key in ids)
                valid += len(ids)
        print(json.dumps(dict(cap=cap, cases=len(questions), marker_hits=hits, validated_citations=valid,
                              mean_input_chars=round(mean(probe.sizes)), timings=metrics.snapshot()["latency"])))
    engine.dispose()


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        asyncio.run(replay(Path(directory)))
