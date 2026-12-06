from typing import Protocol
from pydantic import BaseModel

class KnowledgeChunk(BaseModel):
    text: str
    source_id: str
    chunk_id: str | None = None
    score: float | None = None

class KnowledgeProvider(Protocol):
    async def search(self, query: str, top_k: int = 5, knowledge_base_id: str | None = None) -> list[KnowledgeChunk]: ...
