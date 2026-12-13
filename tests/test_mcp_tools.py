import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from sqlalchemy import create_engine, select

from app.evolution.models import DecisionRun
from app.evolution.store import EvolutionStore
from app.memory.service import MemoryStore


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_TOOLS = [
    "assist_decision",
    "compare_evaluation_runs",
    "get_evaluation_report",
    "get_cognition_version",
    "get_cognition_version_detail",
    "get_cognition_proposal",
    "get_personal_context",
    "get_profile",
    "list_cognition_proposals",
    "list_cognition_versions",
    "list_evaluation_runs",
    "preview_cognition_publication",
    "propose_cognition_update",
    "record_feedback",
    "search_cognition",
    "search_decisions",
    "search_knowledge",
    "search_memory",
    "simulate_decision",
]
JUDGMENT = {
    "conclusion": "先用 Python 验证原型。",
    "rationale": ["历史项目完成了 Python 原型。"],
    "alternatives": ["用 Java 实现。"],
    "risks": ["需要验证生产集成成本。"],
    "uncertainties": ["部署环境仍待确认。"],
    "evidence_ids": ["M1"],
    "confidence": "medium",
}
SOURCES = {
    "cognition": {"status": "empty", "items": [], "version": None},
    "memory": {
        "status": "ok",
        "items": [
            {
                "id": "M1",
                "kind": "memory",
                "text": "历史项目使用 Python。",
                "source": {"id": "DEC-0001"},
                "truncated": False,
            },
        ],
        "version": None,
    },
    "knowledge": {"status": "skipped", "items": [], "version": None},
}


@asynccontextmanager
async def _session(args, env=None):
    server = StdioServerParameters(command=sys.executable, args=args, cwd=ROOT, env=env)
    async with asyncio.timeout(20), stdio_client(server) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            yield session


def test_stdio_preserves_existing_tools_and_adds_personal_context():
    async def check():
        async with _session(["-m", "app.mcp_server"]) as session:
            result = await session.list_tools()
            assert sorted(tool.name for tool in result.tools) == sorted(EXPECTED_TOOLS)
            for tool in result.tools:
                if tool.name in {"assist_decision", "simulate_decision"}:
                    assert tool.input_schema["required"] == ["question"]
                    assert set(tool.input_schema["properties"]) == {
                        "question", "keywords", "include_knowledge", "save_run",
                    }

    asyncio.run(check())


def test_readonly_stdio_only_exposes_context_and_version():
    async def check():
        async with _session(["-m", "app.context_mcp_server"], {"DENGCONG_COGNITION_MODE": "legacy"}) as session:
            assert {tool.name for tool in (await session.list_tools()).tools} == {
                "get_personal_context", "get_cognition_version",
            }
            result = await session.call_tool("get_personal_context", {"task": "Find a rule", "include_memory": True})
            assert not result.is_error
            assert result.structured_content["version"] is None
            assert result.structured_content["sources"]["memory"]["status"] == "unauthorized"

    asyncio.run(check())


def test_stdio_calls_both_decision_tools_with_mock_data():
    async def check():
        # Install the mocks in the child process that runs the MCP server.
        entry = 'import runpy, sys; runpy.run_path(sys.argv[1])["_run_mock_server"]()'
        async with _session(["-c", entry, str(Path(__file__).resolve())]) as session:
            cases = [
                (
                    "assist_decision",
                    {
                        "question": "原型选什么语言？",
                        "keywords": ["Python", "Java"],
                        "include_knowledge": False,
                    },
                    "assistant",
                    False,
                ),
                ("simulate_decision", {"question": "我会选什么语言？"}, "twin", True),
            ]
            for tool, arguments, mode, is_simulation in cases:
                result = await session.call_tool(tool, arguments)
                assert not result.is_error, result.content
                assert result.structured_content == {
                    "mode": mode,
                    "is_simulation": is_simulation,
                    "judgment": JUDGMENT,
                    "sources": SOURCES,
                }
            disabled = await session.call_tool("assist_decision", {"question": "x", "save_run": True})
            assert disabled.is_error and "Evolution writes disabled" in disabled.content[0].text
            disabled = await session.call_tool("record_feedback", {
                "title": "x", "feedback": "x", "occurred_on": "2026-12-07",
            })
            assert disabled.is_error
            disabled = await session.call_tool("propose_cognition_update", {"feedback_id": "x"})
            assert disabled.is_error and "Evolution writes disabled" in disabled.content[0].text

    asyncio.run(check())


def _run_mock_server():
    model = object()

    async def decide(request, supplied_model):
        assert supplied_model is model
        if request.question == "原型选什么语言？":
            assert request.mode == "assistant"
            assert request.keywords == ["Python", "Java"]
            assert request.include_knowledge is False
        else:
            assert request.question == "我会选什么语言？"
            assert request.mode == "twin"
            assert request.keywords == []
            assert request.include_knowledge is True
        return {
            "mode": request.mode,
            "is_simulation": request.mode == "twin",
            "judgment": JUDGMENT,
            "sources": SOURCES,
        }

    with (
        patch("app.agent.graph.decide", new=decide),
        patch("app.agent.service.ChatModel.from_env", return_value=model),
    ):
        from app.mcp_server import main

        main()


def test_stdio_evolution_tools_persist_only_explicit_writes(tmp_path):
    url = f"sqlite:///{tmp_path / 'mcp.sqlite'}"
    engine = create_engine(url)
    MemoryStore(engine).initialize()
    store = EvolutionStore(engine)
    store.initialize()
    skill = tmp_path / "protocol-cognition.md"
    old_rule = "优先复用成熟方案以提高交付效率。"
    skill.write_text(f"---\nname: test\ndescription: fixture\n---\n## 效率原则\n{old_rule}\n", encoding="utf-8")

    async def check():
        entry = 'import runpy, sys; runpy.run_path(sys.argv[1])["_run_evolution_server"]()'
        env = {
            "DENGCONG_DATABASE_URL": url, "DENGCONG_SKILL_PATH": str(skill),
            "DENGCONG_ENABLE_EVOLUTION": "1", "DENGCONG_ENABLE_FEEDBACK": "1",
        }
        async with _session(["-c", entry, str(Path(__file__).resolve())], env) as session:
            async def call(name, arguments):
                response = await session.call_tool(name, arguments)
                assert not response.is_error, response.content
                if response.structured_content is not None:
                    return response.structured_content
                return json.loads(response.content[0].text)

            read_only = await call("assist_decision", {"question": "原型怎么做？"})
            assert read_only["mode"] == "assistant" and "run_id" not in read_only
            saved = await call("simulate_decision", {
                "question": "我会如何学习底层原理？", "keywords": ["效率"], "save_run": True,
            })
            assert saved["is_simulation"] is True
            run_id = saved["run_id"]
            assert store.get_run(run_id)["inputs"]["keywords"] == ["效率"]

            failed = await session.call_tool("assist_decision", {"question": "model failure", "save_run": True})
            assert failed.is_error
            with engine.connect() as connection:
                assert connection.scalars(select(DecisionRun.id)).all() == [run_id]

            arguments = {
                "title": "反馈", "feedback": "学习底层原理时可接受较慢的原型。", "occurred_on": "2026-12-07",
            }
            legacy = await call("record_feedback", arguments)
            assert legacy["status"] == "pending_review" and legacy["details"] == {}
            linked = {**arguments, "run_id": run_id, "feedback_type": "exception", "request_id": "mcp-first"}
            feedback = await call("record_feedback", linked)
            assert feedback["source"] == "mcp_client_unverified" and feedback["details"]["run_id"] == run_id
            assert await call("record_feedback", linked) == feedback
            bad_run = await session.call_tool("record_feedback", {**linked, "run_id": "missing"})
            assert bad_run.is_error

            result = await call("propose_cognition_update", {"feedback_id": feedback["id"]})
            assert result["status"] == "pending_review" and result["effective"] is False
            assert result["run_id"] == run_id and result["candidate"]["old_rule"] == old_rule
            assert result["evidence_refs"][0]["source"]["feedback_id"] == feedback["id"]
            assert result["evidence_refs"][2]["source"]["run_id"] == run_id
            assert result["evidence_refs"][2]["source"]["id"] == "DEC-0001"
            listed = await call("list_cognition_proposals", {"status": "pending_review", "limit": 1})
            assert [row["proposal_id"] for row in listed["proposals"]] == [result["proposal_id"]]
            detail = await call("get_cognition_proposal", {"proposal_id": result["proposal_id"]})
            assert detail == {**result, "review_events": []}
            over_limit = await session.call_tool("list_cognition_proposals", {"limit": 51})
            assert over_limit.is_error

    asyncio.run(check())


def _run_evolution_server():
    class Model:
        async def generate(self, system, payload):
            data = json.loads(payload)
            assert data["evidence"]["F1"]["source"]["identity_verified"] is False
            if "Analyze the feedback" in system:
                return json.dumps({"assessment": "学习目标可以构成例外。", "conditions": [], "uncertainties": []})
            return json.dumps({
                "outcome": "candidate", "proposal_type": "exception", "target_heading": "效率原则",
                "old_rule": "优先复用成熟方案以提高交付效率。", "proposed_rule": "允许在学习场景实现小原型。",
                "conditions": ["学习底层原理"], "rationale": "补充适用范围。", "evidence_ids": ["F1", "C1", "R1"],
                "confidence": "medium", "uncertainties": ["未验证其他项目。"],
            })

    async def decide(request, model):
        assert isinstance(model, Model)
        if request.question == "model failure":
            raise RuntimeError("fixture model unavailable")
        return {
            "mode": request.mode, "is_simulation": request.mode == "twin", "judgment": JUDGMENT, "sources": SOURCES,
        }

    with (
        patch("app.agent.graph.decide", new=decide),
        patch("app.agent.service.ChatModel.from_env", return_value=Model()),
    ):
        from app.mcp_server import main

        main()
