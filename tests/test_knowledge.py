import asyncio
import json
import httpx
import pytest
from app.knowledge.supermew import SuperMewProvider, KnowledgeUnavailable


def provider(handler):
    return SuperMewProvider('https://example.test/retrieve', 'test-token', 'kb1',
                            transport=httpx.MockTransport(handler))


def test_retrieval_and_provenance():
    def handler(request):
        assert request.headers['authorization'] == 'Bearer test-token'
        assert json.loads(request.content) == {'query': 'RAG', 'top_k': 5, 'knowledge_base_id': 'kb1'}
        return httpx.Response(200, json={'docs': [{'text': 'example', 'filename': 'rag.pdf', 'document_id': 'd1', 'page_number': 3, 'chunk_id': 'c1', 'rerank_score': .8}]})
    item = asyncio.run(provider(handler).search(' RAG '))[0]
    assert (item.source_id, item.filename, item.page_number, item.score) == ('d1','rag.pdf',3,.8)


def test_empty_is_valid():
    assert asyncio.run(provider(lambda _: httpx.Response(200, json={'docs': []})).search('RAG')) == []


@pytest.mark.parametrize('status', [401, 403, 404, 503])
def test_http_failure(status):
    with pytest.raises(KnowledgeUnavailable, match=str(status)):
        asyncio.run(provider(lambda _: httpx.Response(status)).search('RAG'))


def test_bad_contract():
    with pytest.raises(KnowledgeUnavailable):
        asyncio.run(provider(lambda _: httpx.Response(200, json={'answer':'not chunks'})).search('RAG'))


def test_scope_and_transport_safety():
    with pytest.raises(ValueError):
        SuperMewProvider('http://example.test/retrieve', 'secret', 'kb1')
    with pytest.raises(ValueError):
        asyncio.run(provider(lambda _: pytest.fail('unexpected request')).search('RAG', knowledge_base_id='other'))


def test_degraded_not_empty():
    with pytest.raises(KnowledgeUnavailable):
        asyncio.run(provider(lambda _: httpx.Response(200, json={'docs':[], 'meta':{'retrieval_degraded_code':'DEGRADED'}})).search('RAG'))
