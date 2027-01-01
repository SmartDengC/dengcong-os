"""Lexical retrieval over the latest published document snapshot."""
import asyncio
import hashlib
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from threading import BoundedSemaphore
from time import monotonic

from app.knowledge.provider import KnowledgeChunk, KnowledgeUnavailable
from app.knowledge.snapshot import ActiveSnapshot, KnowledgeStore, legacy_configured, legacy_forced
from app.knowledge.supermew import SuperMewProvider

HAN = re.compile(r"[\u3400-\u9fff]+")
WORDS = re.compile(r"[^\W_]+", re.UNICODE)
SEARCH_SECONDS = 6
CONTEXT_MAX_LINES = 24
CONTEXT_MAX_CHARS = 3000
_HEADING_ONLY = re.compile(r"^ {0,3}#{1,6}[ \t]+[^\n]+$")
_LINE_RANGE = re.compile(r"#L\d+-L\d+$")
_SEARCH_SLOTS = BoundedSemaphore(4)


def _normalized(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _fallback_terms(query: str) -> tuple[str, ...]:
    terms = []
    for word in WORDS.findall(HAN.sub(" ", query)):
        if len(word) > 1:
            terms.append(word)
    for text in HAN.findall(query):
        terms.extend(text[index:index + 2] for index in range(len(text) - 1))
    return tuple(dict.fromkeys(terms))[:48]


@dataclass(frozen=True)
class SearchResult:
    provider: str
    revision: str
    matches: list[KnowledgeChunk]
    relaxed: bool
    unavailable_sources: int
    context: dict[str, dict] = field(default_factory=dict)


def _expand_chunk(
    chunks: tuple[KnowledgeChunk, ...],
    index: int,
    *,
    max_lines: int = CONTEXT_MAX_LINES,
    max_chars: int = CONTEXT_MAX_CHARS,
) -> dict:
    base = chunks[index]
    if base.line_start is None or base.line_end is None:
        return {}
    parts = [base.text]
    end_lines = [base.line_end]
    last_texts = [base.text]
    total_chars = len(base.text)
    for nxt in chunks[index + 1:]:
        if nxt.source_id != base.source_id or nxt.document_version_id != base.document_version_id:
            break
        if nxt.line_start is None or nxt.line_end is None:
            break
        prev_end = end_lines[-1]
        if nxt.line_start < prev_end:
            continue
        if nxt.line_start == prev_end:
            sep = ""
        elif nxt.line_start - prev_end >= 2:
            sep = "\n\n"
        else:
            sep = "\n"
        if nxt.line_end - base.line_start + 1 > max_lines:
            break
        if total_chars + len(sep) + len(nxt.text) > max_chars:
            break
        parts.append(sep + nxt.text)
        end_lines.append(nxt.line_end)
        last_texts.append(nxt.text)
        total_chars += len(sep) + len(nxt.text)
    while len(parts) > 1 and _HEADING_ONLY.match(last_texts[-1].strip()):
        parts.pop()
        end_lines.pop()
        last_texts.pop()
    if len(parts) == 1:
        return {}
    end_line = end_lines[-1]
    extra = {"context_text": "".join(parts), "context_line_end": end_line}
    if base.source_url and _LINE_RANGE.search(base.source_url):
        extra["context_source_url"] = _LINE_RANGE.sub(f"#L{base.line_start}-L{end_line}", base.source_url)
    return extra


def _rank(chunks: Iterable[KnowledgeChunk], query: str, keywords: tuple[str, ...], limit: int, deadline: float):
    strict = []
    relaxed = []
    phrase = _normalized(query)
    explicit = tuple(dict.fromkeys(_normalized(word) for word in keywords if word.strip()))
    terms = explicit or tuple(WORDS.findall(phrase)[:48])
    fallback = _fallback_terms(" ".join(explicit) if explicit else phrase)
    seen = set()
    for index, chunk in enumerate(chunks):
        if index % 32 == 0 and monotonic() >= deadline:
            raise KnowledgeUnavailable("知识检索超时，请缩小知识源范围或使用更明确的关键词。")
        if chunk.chunk_id in seen:
            continue
        seen.add(chunk.chunk_id)
        title = _normalized(f"{chunk.filename} {chunk.heading or ''}")
        body = _normalized(chunk.text)
        combined = f"{title} {body}"

        # Full phrases and explicit keywords take precedence over approximate matches.
        exact = phrase in title or phrase in body
        complete = bool(terms) and all(term in combined for term in terms)
        if exact or complete:
            score = 4 * (phrase in title) + 2 * (phrase in body) + sum(term in title for term in terms)
            strict.append((-int(exact), -score, index, chunk))
        elif not strict and len(fallback) > 1:
            coverage = sum(term in combined for term in fallback)
            if coverage >= min(len(fallback), max(2, (len(fallback) + 3) // 4)):
                relaxed.append((-coverage, -sum(term in title for term in fallback), index, chunk))

    ranked = sorted(strict or relaxed)
    results = []
    per_file = {}
    for _, _, _, chunk in ranked:
        count = per_file.get(chunk.source_id, 0)
        if count < 3:
            per_file[chunk.source_id] = count + 1
            results.append(chunk)
            if len(results) == limit:
                break
    return results, not strict and bool(relaxed)


class LocalKnowledgeProvider:
    def __init__(self, store: KnowledgeStore, snapshots: dict[str, ActiveSnapshot]):
        self.store = store
        self.snapshots = snapshots

    def _expand_matches(self, ready: dict[str, ActiveSnapshot], matches: list[KnowledgeChunk]) -> dict[str, dict]:
        remaining = {chunk.chunk_id for chunk in matches if chunk.chunk_id}
        if not remaining:
            return {}
        context = {}
        for source_id, snapshot in ready.items():
            if not remaining:
                break
            try:
                _, chunks = self.store.corpus(snapshot, source_id)
            except KnowledgeUnavailable:
                continue
            for index, chunk in enumerate(chunks):
                if chunk.chunk_id in remaining:
                    remaining.remove(chunk.chunk_id)
                    extra = _expand_chunk(chunks, index)
                    if extra:
                        context[chunk.chunk_id] = extra
                    if not remaining:
                        break
        return context

    def _search(
        self,
        query: str,
        top_k: int,
        keywords: tuple[str, ...],
        *,
        include_context: bool = False,
    ) -> SearchResult:
        if not _SEARCH_SLOTS.acquire(blocking=False):
            raise KnowledgeUnavailable("知识检索正在处理其他请求，请稍后重试。")
        ready = {}

        def documents():
            for source_id, snapshot in self.snapshots.items():
                try:
                    current, chunks = self.store.corpus(snapshot, source_id)
                except KnowledgeUnavailable:
                    continue
                ready[source_id] = current
                yield from chunks

        try:
            matches, relaxed = _rank(documents(), query, keywords, top_k, monotonic() + SEARCH_SECONDS)
            if not ready:
                raise KnowledgeUnavailable("知识快照无法读取，请重新同步。")
            context = self._expand_matches(ready, matches) if include_context else {}
            first = next(iter(ready.values()))
            if len(ready) == 1:
                provider, revision = first.config.kind, first.revision
            else:
                identity = "\n".join(f"{key}:{item.revision}" for key, item in sorted(ready.items()))
                provider, revision = "multiple", hashlib.sha256(identity.encode()).hexdigest()
            return SearchResult(provider, revision, matches, relaxed, len(self.snapshots) - len(ready), context)
        finally:
            _SEARCH_SLOTS.release()

    async def search_details(
        self,
        query: str,
        top_k: int = 5,
        *,
        keywords: tuple[str, ...] = (),
        include_context: bool = False,
    ) -> SearchResult:
        query = query.strip()
        if not query or len(query) > 4000 or not 1 <= top_k <= 20:
            raise ValueError("Query must contain 1–4000 characters and top_k must be 1–20")
        return await asyncio.to_thread(self._search, query, top_k, keywords, include_context=include_context)

    async def search(self, query: str, top_k: int = 5,
                     knowledge_base_id: str | None = None) -> list[KnowledgeChunk]:
        if knowledge_base_id is not None:
            raise ValueError("The file source does not support a knowledge base ID")
        return (await self.search_details(query, top_k)).matches


def configured_provider():
    if legacy_forced():
        return SuperMewProvider.from_env()
    store = KnowledgeStore()
    snapshots = store.active_sources()
    if snapshots:
        return LocalKnowledgeProvider(store, snapshots)
    if legacy_configured():
        return SuperMewProvider.from_env()
    raise KnowledgeUnavailable("请先配置并同步知识源。")
