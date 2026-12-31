"""Read-only HTTP adapter for the proposed SuperMew retrieval contract.

Set the endpoint only after confirming or deploying that contract.
"""
import os
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.knowledge.provider import KnowledgeChunk


class KnowledgeUnavailable(RuntimeError):
    """Retrieval failed; not equivalent to an empty knowledge base."""


class _Document(BaseModel):
    model_config = ConfigDict(extra="ignore")
    text: str = Field(min_length=1)
    filename: str = Field(min_length=1)
    chunk_id: str | None = None
    document_id: str | None = None
    document_version_id: str | None = None
    page_number: int | str | None = None
    score: float | None = None
    rerank_score: float | None = None


class _Result(BaseModel):
    docs: list[_Document]
    meta: dict = Field(default_factory=dict)


class SuperMewProvider:
    def __init__(self, endpoint: str, token: str, knowledge_base_id: str,
                 *, transport: httpx.AsyncBaseTransport | None = None, allow_http: bool = False):
        url = urlsplit(endpoint)
        if not url.hostname or url.username or url.password or url.fragment or url.query:
            raise ValueError("Invalid SuperMew endpoint")
        if url.scheme != "https" and not (
            url.scheme == "http" and (allow_http or url.hostname in {"127.0.0.1", "localhost", "::1"})
        ):
            raise ValueError("Use HTTPS, a loopback SSH tunnel, or DENGCONG_ALLOW_HTTP=1 for SuperMew")
        if not token.strip() or not knowledge_base_id.strip():
            raise ValueError("SuperMew token and knowledge base ID are required")
        self.endpoint = endpoint
        self._token = token
        self.knowledge_base_id = knowledge_base_id
        self._transport = transport

    @classmethod
    def from_env(cls):
        return cls(os.getenv("SUPERMEW_RETRIEVE_URL", ""),
                   os.getenv("SUPERMEW_TOKEN", ""),
                   os.getenv("SUPERMEW_KNOWLEDGE_BASE_ID", ""),
                   allow_http=os.getenv("DENGCONG_ALLOW_HTTP") == "1")

    async def search(self, query: str, top_k: int = 5,
                     knowledge_base_id: str | None = None) -> list[KnowledgeChunk]:
        query = query.strip()
        if not query or len(query) > 4000 or not 1 <= top_k <= 20:
            raise ValueError("Query must contain 1–4000 characters and top_k must be 1–20")
        if knowledge_base_id is not None and knowledge_base_id != self.knowledge_base_id:
            raise ValueError("Requested knowledge base is not configured")
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(45, connect=5),
                                         follow_redirects=False, trust_env=False,
                                         transport=self._transport) as client:
                response = await client.post(self.endpoint,
                    headers={"Authorization": f"Bearer {self._token}"},
                    json={"query": query, "top_k": top_k,
                          "knowledge_base_id": self.knowledge_base_id})
                response.raise_for_status()
                result = _Result.model_validate(response.json())
        except httpx.HTTPStatusError as exc:
            raise KnowledgeUnavailable(f"SuperMew returned HTTP {exc.response.status_code}") from None
        except httpx.RequestError:
            raise KnowledgeUnavailable("SuperMew network or timeout error") from None
        except (ValidationError, ValueError):
            raise KnowledgeUnavailable("SuperMew response does not match the retrieval contract") from None
        if result.meta.get("retrieval_degraded_code"):
            raise KnowledgeUnavailable("SuperMew reported degraded retrieval")
        return [KnowledgeChunk(text=d.text, source_id=d.document_id or d.filename,
                               filename=d.filename, chunk_id=d.chunk_id,
                               document_version_id=d.document_version_id,
                               page_number=d.page_number,
                               score=d.rerank_score if d.rerank_score is not None else d.score)
                for d in result.docs[:top_k]]
