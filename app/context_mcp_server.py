"""Two-tool, read-only MCP server for personal context."""

import argparse
import logging
from collections.abc import Callable
from time import monotonic
from typing import Annotated

from mcp.server import MCPServer
from mcp.types import CallToolResult, TextContent, ToolAnnotations

from app.application import Services, services
from app.context.models import ContextRequest, ContextResult, Keywords, Limit, Purpose, Task, VersionResult
from app.context.policy import ClientPolicy

AUDIT = logging.getLogger("dengcong.context.audit")
READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True)


def _tool_result(result: ContextResult | VersionResult) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=result.model_dump_json())],
                          structured_content=result.model_dump(mode="json"))


def register_context_tools(server: MCPServer, application: Services, principal: Callable[[], ClientPolicy], *,
                           include_version: bool = True, audit: bool = False) -> None:
    @server.tool(annotations=READ_ONLY)
    async def get_personal_context(task: Task, keywords: Keywords | None = None, purpose: Purpose | None = None,
                                   include_memory: bool = False, include_knowledge: bool = False,
                                   include_full_evidence: bool = False, limit: Limit = 5
                                   ) -> Annotated[CallToolResult, ContextResult]:
        """Read task-relevant verified cognition and any requested, authorized supporting evidence."""
        started = monotonic()
        client = principal()
        request = ContextRequest(task=task, keywords=keywords or [], purpose=purpose, include_memory=include_memory,
                                 include_knowledge=include_knowledge, include_full_evidence=include_full_evidence,
                                 limit=limit)
        result = ContextResult.model_validate(await application.get_personal_context(request, client))
        if audit:
            AUDIT.info("client=%s tool=get_personal_context version=%s statuses=%s elapsed_ms=%d", client.client_id,
                       result.version.version_id if result.version else "-",
                       ",".join(f"{name}:{source.status}" for name, source in result.sources.items()),
                       (monotonic() - started) * 1000)
        return _tool_result(result)

    if include_version:
        @server.tool(annotations=READ_ONLY)
        async def get_cognition_version() -> Annotated[CallToolResult, VersionResult]:
            """Read metadata for the current verified managed cognition version."""
            started = monotonic()
            client = principal()
            result = VersionResult.model_validate(await application.get_managed_cognition_version(client))
            if audit:
                AUDIT.info("client=%s tool=get_cognition_version version=%s status=%s elapsed_ms=%d", client.client_id,
                           result.version.version_id if result.version else "-", result.status,
                           (monotonic() - started) * 1000)
            return _tool_result(result)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport", choices=("stdio", "streamable-http"), default="stdio")
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    if args.transport == "streamable-http":
        from app.context.http import serve_http

        serve_http(args.port)
        return
    server = MCPServer("DengCong OS Context")
    register_context_tools(server, services, lambda: ClientPolicy("readonly-stdio"))
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
