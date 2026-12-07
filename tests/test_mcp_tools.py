import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


ROOT = Path(__file__).resolve().parents[1]
EXPECTED_TOOLS = [
    "assist_decision",
    "get_cognition_version",
    "get_profile",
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
async def _session(args):
    server = StdioServerParameters(command=sys.executable, args=args, cwd=ROOT)
    async with asyncio.timeout(20), stdio_client(server) as streams:
        async with ClientSession(*streams) as session:
            await session.initialize()
            yield session


def test_stdio_registers_all_nine_mcp_tools():
    async def check():
        async with _session(["-m", "app.mcp_server"]) as session:
            result = await session.list_tools()
            assert sorted(tool.name for tool in result.tools) == EXPECTED_TOOLS
            for tool in result.tools:
                if tool.name in {"assist_decision", "simulate_decision"}:
                    assert tool.input_schema["required"] == ["question"]
                    assert set(tool.input_schema["properties"]) == {
                        "question", "keywords", "include_knowledge",
                    }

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
