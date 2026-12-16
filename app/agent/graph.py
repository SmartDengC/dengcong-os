"""LangGraph read-only decision workflow with injectable sources and model."""
import asyncio
import json
from functools import partial
from typing import TypedDict
from langgraph.graph import START, END, StateGraph
from app.agent.service import (Request, SourceResult, Model, cognition, memory, knowledge, web_search,
                               safe_source, prompt, validate_answer)
from app.cognition.publication import cognition_mode, get_active_snapshot

class State(TypedDict, total=False):
    request: Request
    cognition: SourceResult
    memory: SourceResult
    knowledge: SourceResult
    web_search: SourceResult
    output: dict


def build_graph(model: Model, *, cognition_fn=cognition, memory_fn=memory, knowledge_fn=knowledge,
                synthesize_fn=None):
    async def collect_cognition(state: State):
        return {'cognition':await safe_source(cognition_fn,state['request'],threaded=True)}
    async def collect_memory(state: State):
        return {'memory':await safe_source(memory_fn,state['request'],threaded=True)}
    async def collect_knowledge(state: State):
        return {'knowledge':await safe_source(knowledge_fn,state['request'])}
    async def collect_web_search(state: State):
        request = state['request']
        if not request.enable_web_search:
            return {'web_search': SourceResult(status='skipped')}
        try:
            result = await web_search(request, model)
            return {'web_search': result}
        except Exception:
            return {'web_search': SourceResult(status='unavailable')}
    async def synthesize(state: State):
        request = state['request']
        sources = {k:state[k] for k in ('cognition','memory','knowledge','web_search')}
        if synthesize_fn is not None:
            return {'output': await synthesize_fn(model, request, sources)}
        payload = json.dumps({'question':request.question,'mode':request.mode,'sources':{k:v.model_dump() for k,v in sources.items()}},ensure_ascii=False)
        raw = await model.generate(prompt(request.mode),payload)
        judgment = validate_answer(raw,sources,request.mode)
        return {'output': {'mode':request.mode,'is_simulation':request.mode=='twin',
                           'judgment':judgment.model_dump(),'sources':{k:v.model_dump() for k,v in sources.items()}}}
    builder = StateGraph(State)
    builder.add_node('cognition',collect_cognition)
    builder.add_node('memory',collect_memory)
    builder.add_node('knowledge',collect_knowledge)
    builder.add_node('web_search',collect_web_search)
    builder.add_node('synthesize',synthesize)
    for name in ('cognition','memory','knowledge','web_search'):
        builder.add_edge(START,name)
    builder.add_edge(['cognition','memory','knowledge','web_search'],'synthesize')
    builder.add_edge('synthesize',END)
    return builder.compile()


async def decide(request: Request, model: Model) -> dict:
    request.terms() # Fail on invalid input before any I/O.
    cognition_reader = cognition
    if cognition_mode() == 'managed':
        snapshot = await asyncio.to_thread(get_active_snapshot)
        cognition_reader = partial(cognition, snapshot=snapshot)
    result = await build_graph(model, cognition_fn=cognition_reader).ainvoke({'request':request})
    return result['output']
