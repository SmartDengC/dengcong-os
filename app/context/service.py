import asyncio
from collections.abc import Callable
import json
from threading import BoundedSemaphore

from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError

from app.cognition.service import PublicationError, RecoveryRequired, SkillSnapshot, SnapshotChanged
from app.context import retrieval
from app.context.models import ContextRequest, ContextResult, ContextWarning, EvidenceResult, Source, VersionInfo, VersionResult
from app.context.policy import COGNITION_READ, ClientPolicy
from app.knowledge.provider import KnowledgeProvider, KnowledgeUnavailable
from app.memory.service import MemoryStore
from app.ops.performance import measure, timed

_READ_SLOTS = BoundedSemaphore(8)


async def _read(function, *args):
    if not _READ_SLOTS.acquire(blocking=False):
        raise TimeoutError("Context read capacity is exhausted")

    # A caller can time out while its database or Git operation is still running.
    def run():
        try:
            return function(*args)
        finally:
            _READ_SLOTS.release()

    return await asyncio.shield(asyncio.to_thread(run))


def _exceeds_response_budget(result: ContextResult) -> bool:
    encoded = result.model_dump_json()
    size = len(encoded.encode())
    if size > retrieval.MAX_RESPONSE_BYTES:
        return True
    # The MCP tool also includes a compact JSON text block for older clients.
    return size + len(json.dumps(encoded, ensure_ascii=False).encode()) + 512 > retrieval.MAX_MCP_RESULT_BYTES


class ContextService:
    def __init__(self, snapshot_loader: Callable[[], SkillSnapshot], engine_factory: Callable[[], Engine],
                 knowledge_factory: Callable[[], KnowledgeProvider], *, source_timeout: float = 8):
        self.snapshot_loader = snapshot_loader
        self.engine_factory = engine_factory
        self.knowledge_factory = knowledge_factory
        self.source_timeout = source_timeout

    async def _snapshot(self) -> tuple[VersionResult, SkillSnapshot | None]:
        try:
            async with asyncio.timeout(self.source_timeout):
                try:
                    snapshot = await _read(self.snapshot_loader)
                except SnapshotChanged:
                    snapshot = await _read(self.snapshot_loader)
            if snapshot.source_mode != "managed" or not snapshot.matches_git_commit:
                raise PublicationError("Verified managed cognition is required")
            version = VersionInfo(version_id=snapshot.version_id, version_number=snapshot.version_number,
                                  git_commit=snapshot.git_commit, content_sha256=snapshot.content_sha256)
            return VersionResult(status="ok", version=version), snapshot
        except RecoveryRequired:
            return VersionResult(status="recovery_required"), None
        except (OSError, SQLAlchemyError, TimeoutError, ValueError):
            return VersionResult(status="unavailable"), None

    @staticmethod
    def _authorize(client: ClientPolicy) -> None:
        if COGNITION_READ not in client.scopes:
            raise PermissionError("Formal cognition access requires cognition:read")

    async def version(self, client: ClientPolicy) -> VersionResult:
        self._authorize(client)
        result, _ = await self._snapshot()
        return result

    def _memory(self, terms: list[str], limit: int, full: bool):
        return retrieval.memory(MemoryStore(self.engine_factory()), terms, limit, full)

    async def _optional(self, source: Source, requested: bool, client: ClientPolicy, request: ContextRequest,
                        terms: list[str], full: bool) -> EvidenceResult:
        status = client.optional_status(source, requested)
        if status != "ok":
            return EvidenceResult(status=status)
        try:
            with measure("context." + source):
                async with asyncio.timeout(self.source_timeout):
                    if source == "memory":
                        items = await _read(self._memory, terms, request.limit, full)
                    else:
                        query = " ".join(request.keywords) if request.keywords else request.task
                        provider = await _read(self.knowledge_factory)
                        chunks = await provider.search(query, request.limit)
                        items = retrieval.knowledge(chunks, terms, request.limit, full)
            return EvidenceResult(status="ok" if items else "empty", items=items)
        except (KnowledgeUnavailable, OSError, SQLAlchemyError, TimeoutError, ValueError):
            return EvidenceResult(status="unavailable")

    @timed("context")
    async def query(self, request: ContextRequest, client: ClientPolicy) -> ContextResult:
        self._authorize(client)
        terms = retrieval.query_terms(request)
        full = request.include_full_evidence and "evidence:full" in client.scopes
        with measure("context.cognition"):
            version, snapshot = await self._snapshot()
            if snapshot is None:
                cognition = EvidenceResult(status=version.status)
            else:
                items = retrieval.cognition(snapshot, terms, request.limit, full)
                cognition = EvidenceResult(status="ok" if items else "empty", items=items)

        memory, knowledge = await asyncio.gather(
            self._optional("memory", request.include_memory, client, request, terms, full),
            self._optional("knowledge", request.include_knowledge, client, request, terms, full),
        )
        sources = {"cognition": cognition, "memory": memory, "knowledge": knowledge}
        warnings = [ContextWarning(code=result.status, source=source) for source, result in sources.items()
                    if result.status in {"unavailable", "recovery_required", "unauthorized"}]
        if request.include_full_evidence and not full:
            warnings.append(ContextWarning(code="unauthorized", source="full_evidence"))

        result = ContextResult(version=version.version, sources=sources, warnings=warnings)
        if _exceeds_response_budget(result):
            result.warnings.append(ContextWarning(code="response_truncated"))
            while _exceeds_response_budget(result):
                largest = max(result.sources.values(), key=lambda value: len(value.items))
                if len(largest.items) > 1:
                    largest.items.pop()
                else:
                    # Keep one item from each matching source, even in recovery.
                    item = max((item for source in result.sources.values() for item in source.items),
                               key=lambda value: len(value.text))
                    item.text = item.text[:len(item.text) // 2]
                    item.truncated = True
        return result
