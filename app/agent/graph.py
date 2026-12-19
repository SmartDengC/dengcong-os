"""LangGraph read-only decision workflow with injectable sources and model."""
import asyncio
import json
from collections.abc import Callable
from functools import partial
from typing import TypedDict
from langgraph.graph import START, END, StateGraph
from sqlalchemy.engine import Engine

from app.agent.service import (Request, SourceResult, Model, cognition, memory, knowledge, web_search,
                               safe_source, prompt, validate_answer)
from app.cognition.publication import cognition_mode, get_active_snapshot
from app.cognition.service import PublicationError, SkillSnapshot
from app.knowledge.provider import KnowledgeProvider
from app.knowledge.supermew import SuperMewProvider
from app.memory.service import MemoryStore, configured_engine
from app.ops.performance import measure, timed


class State(TypedDict, total=False):
    request: Request
    cognition: SourceResult
    memory: SourceResult
    knowledge: SourceResult
    web_search: SourceResult
    output: dict


def build_graph(model: Model, *, cognition_fn, memory_fn, knowledge_fn,
                web_search_fn=None, synthesize_fn=None):
    """Require explicit readers so an evaluation cannot fall back to live sources."""
    def reader(name, fn, *, threaded):
        async def collect(state: State):
            if synthesize_fn is not None:
                return {name: await safe_source(fn, state["request"], threaded=threaded)}
            with measure("decision." + name):
                return {name: await safe_source(fn, state["request"], threaded=threaded)}
        return collect

    async def collect_web_search(state: State):
        request = state["request"]
        if not request.enable_web_search:
            return {"web_search": SourceResult(status="skipped")}
        try:
            fn = web_search_fn or web_search
            result = await fn(request, model)
            return {"web_search": result}
        except Exception:
            return {"web_search": SourceResult(status="unavailable")}

    async def synthesize(state: State):
        request = state['request']
        sources = {k: state[k] for k in ('cognition', 'memory', 'knowledge', 'web_search')}
        if synthesize_fn is not None:
            return {'output': await synthesize_fn(model, request, sources)}
        payload = json.dumps({'question': request.question, 'mode': request.mode,
                              'sources': {k: v.model_dump() for k, v in sources.items()}}, ensure_ascii=False)
        raw = await model.generate(prompt(request.mode), payload)
        with measure("decision.validation"):
            judgment = validate_answer(raw, sources, request.mode)
        return {'output': {'mode': request.mode, 'is_simulation': request.mode == 'twin',
                           'judgment': judgment.model_dump(),
                           'sources': {k: v.model_dump() for k, v in sources.items()}}}
    builder = StateGraph(State)
    builder.add_node("cognition", reader("cognition", cognition_fn, threaded=True))
    builder.add_node("memory", reader("memory", memory_fn, threaded=True))
    builder.add_node("knowledge", reader("knowledge", knowledge_fn, threaded=False))
    builder.add_node("web_search", collect_web_search)
    builder.add_node('synthesize', synthesize)
    for name in ('cognition', 'memory', 'knowledge', 'web_search'):
        builder.add_edge(START, name)
    builder.add_edge(['cognition', 'memory', 'knowledge', 'web_search'], 'synthesize')
    builder.add_edge('synthesize', END)
    return builder.compile()


@timed("decision")
async def decide(request: Request, model: Model, *,
                 snapshot_loader: Callable[[], SkillSnapshot] = get_active_snapshot,
                 engine_factory: Callable[[], Engine] = configured_engine,
                 knowledge_factory: Callable[[], KnowledgeProvider] = SuperMewProvider.from_env) -> dict:
    request.terms()  # Reject invalid keywords before accessing any source.
    pinned = None
    if cognition_mode() == "managed":
        # Verification failures must stop the request before the model or optional readers run.
        with measure("decision.snapshot"):
            pinned = await asyncio.to_thread(snapshot_loader)
        if pinned.source_mode != "managed" or not pinned.matches_git_commit:
            raise PublicationError("Verified managed cognition is required")

    def read_cognition(query: Request) -> SourceResult:
        snapshot = pinned if pinned is not None else snapshot_loader()
        return cognition(query, snapshot=snapshot)

    def read_memory(query: Request) -> SourceResult:
        return memory(query, store=MemoryStore(engine_factory()))

    graph = build_graph(model, cognition_fn=read_cognition, memory_fn=read_memory,
                        knowledge_fn=partial(knowledge, provider_factory=knowledge_factory))
    result = await graph.ainvoke({"request": request})
    return result["output"]
