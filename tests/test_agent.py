import asyncio
import json
import pytest
import httpx
from app.agent.service import Request, Evidence, SourceResult, validate_answer, ChatModel, safe_source, prompt, web_search


def answer(ids=None):
    return json.dumps(dict(conclusion='Python',rationale=['依据'],alternatives=['Java'],risks=[],uncertainties=[],evidence_ids=ids or [],confidence='high'))


def test_unknown_citation():
    with pytest.raises(RuntimeError,match='unknown evidence'):
        validate_answer(answer(['M99']),{},'twin')


def test_twin_without_evidence_low_confidence():
    assert validate_answer(answer(),{},'twin').confidence=='low'


def test_partial_source_failure():
    sources={'memory':SourceResult(status='ok',items=[Evidence(id='M1',kind='memory',text='Python',source={'id':'DEC-0001'})]),'knowledge':SourceResult(status='unavailable')}
    assert validate_answer(answer(['M1']),sources,'assistant').confidence=='medium'


def test_prompt_modes_and_terms():
    assert 'critical decision assistant' in prompt('assistant')
    assert 'not impersonating' in prompt('twin')
    assert Request(question='如何选择',mode='assistant',keywords=['Python','Python','Java']).terms()==['Python','Java']


def test_model_mock():
    def handler(req):
        assert req.headers['Authorization']=='Bearer fake'
        assert json.loads(req.content)['model']=='test'
        return httpx.Response(200,json={'choices':[{'message':{'content':answer()}}]})
    model=ChatModel('https://example.test/v1/chat/completions','fake','test',transport=httpx.MockTransport(handler))
    assert asyncio.run(model.generate('system','payload'))==answer()


def test_model_opt_in(monkeypatch):
    monkeypatch.delenv('DENGCONG_ENABLE_MODEL_CONTEXT',raising=False)
    with pytest.raises(ValueError,match='disabled'):
        ChatModel.from_env()


def test_deepseek_search_supplies_evidence_to_decision():
    from app.agent.graph import build_graph

    question = "查找公开发布记录"
    source_url = "https://example.test/release"
    urls = []

    def handler(request):
        urls.append(str(request.url))
        body = json.loads(request.content)
        if request.url.path == "/v1/tools/search":
            assert request.headers["Authorization"] == "Bearer fake"
            assert body == {"query": question, "count": 5}
            return httpx.Response(200, json={"results": [
                {"title": "Release notes", "url": source_url, "summary": "The release is documented."},
                {"title": "Duplicate", "url": source_url},
                {"title": "Unsafe URL", "url": "javascript:alert(1)"},
            ]})
        sources = json.loads(body["messages"][1]["content"])["sources"]
        assert [item["id"] for item in sources["web_search"]["items"]] == ["W1"]
        return httpx.Response(200, json={"choices": [{"message": {"content": answer(["W1"])}}]})

    model = ChatModel("https://api.deepseek.com/chat/completions", "fake", "deepseek-flash",
                      transport=httpx.MockTransport(handler))

    def empty(_):
        return SourceResult(status="empty")

    async def knowledge(_):
        return empty(None)

    graph = build_graph(model, cognition_fn=empty, memory_fn=empty, knowledge_fn=knowledge)
    result = asyncio.run(graph.ainvoke({
        "request": Request(question=question, mode="assistant", enable_web_search=True),
    }))["output"]
    evidence = result["sources"]["web_search"]["items"][0]
    assert evidence["kind"] == "web_search"
    assert evidence["source"]["url"] == source_url
    assert result["judgment"]["evidence_ids"] == ["W1"]
    assert urls == ["https://api.deepseek.com/v1/tools/search", "https://api.deepseek.com/chat/completions"]


@pytest.mark.parametrize(("code", "body", "status", "details"), [
    (200, {"results": []}, "empty", None),
    (200, {"content": "I searched"}, "unavailable", {"error": "invalid_response"}),
    (402, {"error": "upstream details"}, "unavailable", {"http_status": 402}),
])
def test_deepseek_search_empty_and_failure(code, body, status, details):
    transport = httpx.MockTransport(lambda _: httpx.Response(code, json=body))
    model = ChatModel("https://api.deepseek.com/chat/completions", "fake", "deepseek-flash", transport=transport)
    request = Request(question="公开问题", mode="assistant", enable_web_search=True)
    result = asyncio.run(web_search(request, model))
    assert (result.status, result.items, result.version) == (status, [], details)


def test_web_search_does_not_send_requests_when_disabled_or_unsupported():
    def unexpected(_):
        pytest.fail("Search must not call an unconfigured endpoint")

    model = ChatModel("https://proxy.example.test/chat/completions", "fake", "test",
                      transport=httpx.MockTransport(unexpected))
    request = Request(question="公开问题", mode="assistant")
    assert asyncio.run(web_search(request, model)).status == "skipped"
    request.enable_web_search = True
    result = asyncio.run(web_search(request, model))
    assert result.status == "unavailable"
    assert result.version == {"error": "unsupported_provider"}


def test_source_exception_sanitized():
    def fails(_): raise RuntimeError('secret')
    result=asyncio.run(safe_source(fails,Request(question='test',mode='assistant'),threaded=True))
    assert result.status=='unavailable' and 'secret' not in result.model_dump_json()


@pytest.mark.parametrize('mode',['assistant','twin'])
def test_graph_integration(mode):
    pytest.importorskip('langgraph.graph')
    from app.agent.graph import build_graph
    def c(_): return SourceResult(status='empty')
    def m(_): return SourceResult(status='ok',items=[Evidence(id='M1',kind='memory',text='Python',source={'id':'DEC-0001'})])
    async def k(_): return SourceResult(status='unavailable')
    class Fake:
        async def generate(self,system,payload):
            assert json.loads(payload)['sources']['memory']['items'][0]['source']['id']=='DEC-0001'
            return answer(['M1'])
    result=asyncio.run(build_graph(Fake(),cognition_fn=c,memory_fn=m,knowledge_fn=k).ainvoke({'request':Request(question='Python Java',mode=mode)}))['output']
    assert result['is_simulation']==(mode=='twin')
    assert result['judgment']['evidence_ids']==['M1']
    assert result['judgment']['confidence']=='medium'


def test_model_read_timeout_uses_configured_budget(monkeypatch):
    from app.agent.service import ModelReadTimeout

    monkeypatch.setenv("DENGCONG_ENABLE_MODEL_CONTEXT", "1")
    monkeypatch.setenv("DENGCONG_LLM_URL", "https://example.test/v1/chat/completions")
    monkeypatch.setenv("DENGCONG_LLM_API_KEY", "fake")
    monkeypatch.setenv("DENGCONG_LLM_MODEL", "test")
    monkeypatch.setenv("DENGCONG_LLM_READ_TIMEOUT_SECONDS", "120")

    def handler(request):
        assert request.extensions["timeout"]["read"] == 120
        assert request.extensions["timeout"]["connect"] == 5
        raise httpx.ReadTimeout("private upstream response", request=request)

    model = ChatModel.from_env()
    model.transport = httpx.MockTransport(handler)
    with pytest.raises(ModelReadTimeout, match="120 seconds") as failure:
        asyncio.run(model.generate("system", "payload"))
    assert "private upstream response" not in str(failure.value)
