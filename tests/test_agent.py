import asyncio
import json
import pytest
import httpx
from app.agent.service import Request, Evidence, SourceResult, validate_answer, ChatModel, safe_source, prompt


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
