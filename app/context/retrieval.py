import re

from app.cognition.service import SkillSnapshot
from app.context.models import ContextRequest
from app.knowledge.provider import KnowledgeChunk
from app.memory.service import MemoryStore
from app.retrieval.evidence import Evidence, Source
from app.retrieval.memory import search_candidates

EXCERPT_CHARS = 500
MAX_EVIDENCE_CHARS = 1800
MAX_RESPONSE_BYTES = 16_384
MAX_MCP_RESULT_BYTES = 32_768


def query_terms(request: ContextRequest) -> list[str]:
    terms = request.keywords or [word[:250] for word in request.task.split()[:8]]
    return list(dict.fromkeys(term.casefold() for term in terms))


def relevance(heading: str, text: str, terms: list[str]) -> int:
    heading, text = heading.casefold(), text.casefold()
    return sum(3 * heading.count(term) + text.count(term) for term in terms)


def evidence(kind: Source, item_id: str, text: str, source: dict, terms: list[str], full: bool) -> Evidence:
    cap = MAX_EVIDENCE_CHARS if full else EXCERPT_CHARS
    start = 0
    if len(text) > cap and not full:
        first = min((match.start() for term in terms if (match := re.search(re.escape(term), text, re.IGNORECASE))),
                    default=0)
        start = min(max(0, first - cap // 3), len(text) - cap)
    return Evidence(id=item_id, kind=kind, text=text[start:start + cap], source=source, truncated=len(text) > cap)


def cognition(snapshot: SkillSnapshot, terms: list[str], limit: int, full: bool) -> list[Evidence]:
    scored = [(relevance(section.heading, section.content, terms), index, section)
              for index, section in enumerate(snapshot.sections)]
    items = []
    seen = set()
    for score, index, section in sorted(scored, key=lambda item: -item[0]):
        identity = (section.heading, section.content)
        if not score:
            break
        if identity in seen:
            continue
        seen.add(identity)
        source = {"heading": section.heading[:250]}
        refs = section.published_rule_refs or []
        if refs:
            source["published_rule_ids"] = [ref["rule_id"] for ref in refs[:20]]
        items.append(evidence("cognition", f"C{index + 1}", section.content, source, terms, full))
        if len(items) == limit:
            break
    return items


def memory(store: MemoryStore, terms: list[str], limit: int, full: bool) -> list[Evidence]:
    # casefold() can expand a keyword beyond the store's input limit.
    records = search_candidates(store, [term[:250] for term in terms], per_group_limit=limit)
    ranked = sorted(records, key=lambda row: (relevance(row["title"], row["body"], terms), row["occurred_on"]),
                    reverse=True)
    return [evidence("memory", f"M{index}", row["body"],
                     {"id": row["id"], "title": row["title"], "kind": row["kind"], "occurred_on": row["occurred_on"]},
                     terms, full) for index, row in enumerate(ranked[:limit], 1)]


def knowledge(chunks: list[KnowledgeChunk], terms: list[str], limit: int, full: bool) -> list[Evidence]:
    items = []
    seen = set()
    for chunk in chunks:
        identity = (chunk.source_id, chunk.document_version_id, chunk.chunk_id or chunk.text)
        if identity in seen:
            continue
        seen.add(identity)
        source = {key: getattr(chunk, key)[:250] for key in ("source_id", "document_version_id", "chunk_id")
                  if getattr(chunk, key)}
        if chunk.line_start is not None:
            source.update(chunk.model_dump(
                include={"filename", "heading", "line_start", "line_end", "source_url"}, exclude_none=True,
            ))
        items.append(evidence("knowledge", f"K{len(items) + 1}", chunk.text, source, terms, full))
        if len(items) == limit:
            break
    return items
