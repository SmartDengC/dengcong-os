from typing import Protocol
from pydantic import BaseModel

class KnowledgeUnavailable(RuntimeError):
    """Retrieval failed while the source was unavailable."""


class KnowledgeChunk(BaseModel):
    text: str
    source_id: str
    chunk_id: str | None = None
    score: float | None = None
    filename: str | None = None
    document_version_id: str | None = None
    page_number: int | str | None = None
    heading: str | None = None
    line_start: int | None = None
    line_end: int | None = None
    source_url: str | None = None

class KnowledgeProvider(Protocol):
    async def search(self, query: str, top_k: int = 5, knowledge_base_id: str | None = None) -> list[KnowledgeChunk]: ...
