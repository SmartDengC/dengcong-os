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


def test_anthropic_model_mock():
    def handler(req):
        assert req.url.path == "/v1/messages"
        assert req.headers["x-api-key"] == "sk-ant-test"
        assert req.headers["anthropic-version"] == "2023-06-01"
        body = json.loads(req.content)
        assert body["model"] == "claude-sonnet-4-5"
        assert body["system"] == "system"
        assert body["messages"] == [{"role": "user", "content": "payload"}]
        assert body["max_tokens"] == 4096
        return httpx.Response(200, json={
            "content": [{"type": "text", "text": answer()}],
            "usage": {"input_tokens": 12, "output_tokens": 34},
        })

    model = ChatModel(
        "https://api.anthropic.com/v1/messages", "sk-ant-test", "claude-sonnet-4-5",
        protocol="anthropic", transport=httpx.MockTransport(handler),
    )
    assert asyncio.run(model.generate("system", "payload")) == answer()


def test_model_config_persistence_and_http_support(tmp_path, monkeypatch):
    from app.agent.config import public_model_config, reset_ui_config, save_ui_config

    cfg_file = tmp_path / "private" / "llm-config.json"
    monkeypatch.setenv("DENGCONG_LLM_CONFIG_PATH", str(cfg_file))
    monkeypatch.setenv("DENGCONG_ENABLE_MODEL_CONTEXT", "1")
    monkeypatch.delenv("DENGCONG_LLM_URL", raising=False)
    monkeypatch.delenv("DENGCONG_LLM_API_KEY", raising=False)
    monkeypatch.delenv("DENGCONG_LLM_MODEL", raising=False)

    assert public_model_config()["source"] == "unconfigured"

    # Public HTTP requires explicit allow_http=True
    with pytest.raises(ValueError, match="allow_http|allow HTTP"):
        save_ui_config(
            protocol="openai",
            endpoint="http://public.example.test/v1/chat/completions",
            model="test-model",
            api_key="sk-1234567890abcdef",
            allow_http=False,
        )

    saved = save_ui_config(
        protocol="anthropic",
        endpoint="http://public.example.test/v1/messages",
        model="claude-sonnet-4-5",
        api_key="sk-ant-1234567890",
        read_timeout_seconds=90,
        allow_http=True,
    )
    assert saved["source"] == "ui"
    assert saved["protocol"] == "anthropic"
    assert saved["scheme"] == "http"
    assert saved["api_key_configured"] is True
    assert "1234567890" not in json.dumps(saved)
    assert saved["api_key_hint"] == "sk-••••7890"
    assert (cfg_file.stat().st_mode & 0o777) == 0o600

    # Same-origin update keeps existing key when omitted
    updated = save_ui_config(
        protocol="openai",
        endpoint="http://public.example.test/v1/chat/completions",
        model="gpt-4.1",
        api_key="",
        read_timeout_seconds=45,
        allow_http=True,
    )
    assert updated["model"] == "gpt-4.1"
    assert updated["api_key_configured"] is True

    # Changing origin requires entering a new key
    with pytest.raises(ValueError, match="API key is required"):
        save_ui_config(
            protocol="openai",
            endpoint="https://other.example.test/v1/chat/completions",
            model="gpt-4.1",
            api_key="",
        )

    model = ChatModel.from_env()
    assert model.protocol == "openai"
    assert model.endpoint == "http://public.example.test/v1/chat/completions"
    assert model.read_timeout_seconds == 45

    assert reset_ui_config()["source"] == "unconfigured"
    assert not cfg_file.exists()
