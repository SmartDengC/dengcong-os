"""Retrieve decision and experience candidates without exposing feedback."""
from collections.abc import Sequence
from typing import Literal

from app.memory.service import MemoryStore

MemoryKind = Literal["decision", "experience"]
EVIDENCE_KINDS: tuple[MemoryKind, ...] = ("decision", "experience")


def search_candidates(store: MemoryStore, terms: Sequence[str], *, per_group_limit: int,
                      kinds: Sequence[MemoryKind] = EVIDENCE_KINDS) -> list[dict]:
    """Limit each term/kind independently. Repeated hits keep their first position."""
    if any(kind not in EVIDENCE_KINDS for kind in kinds):
        raise ValueError("Only decisions and experiences are evidence candidates")
    groups = list(dict.fromkeys((term, kind) for term in terms for kind in kinds))
    return store.search_groups(groups, per_group_limit)
