"""Authenticated, stateless Streamable HTTP transport for the context tools."""

import asyncio
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
from time import monotonic
from typing import Annotated
from urllib.parse import urlsplit

from mcp.server import MCPServer
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.application import Services, services
from app.context.policy import COGNITION_READ, KNOWN_SCOPES, ClientPolicy
from app.context_mcp_server import AUDIT, register_context_tools

TOKEN = re.compile(r"[A-Za-z0-9_-]{43,128}")
MAX_CREDENTIAL_FILE_BYTES = 32_768


class Credential(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    client_id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,64}$")]
    token_sha256: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
    scopes: frozenset[str] = frozenset({COGNITION_READ})


CREDENTIALS = TypeAdapter(Annotated[list[Credential], Field(max_length=64)])


class FileTokenVerifier:
    def __init__(self, path: Path):
        self.path = path
        self._stamp: tuple[int, ...] | None = None
        self._clients: dict[str, Credential] = {}
        self._reload()

    @staticmethod
    def _file_stamp(stat: os.stat_result) -> tuple[int, ...]:
        return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size

    def _reload(self) -> None:
        if self._file_stamp(self.path.stat()) == self._stamp:
            return
        with self.path.open("rb") as config:
            stamp = self._file_stamp(os.fstat(config.fileno()))
            data = config.read(MAX_CREDENTIAL_FILE_BYTES + 1)
        if len(data) > MAX_CREDENTIAL_FILE_BYTES:
            raise ValueError("Context credential file exceeds its size limit")
        clients = CREDENTIALS.validate_json(data)
        if len({entry.client_id for entry in clients}) != len(clients) or len({entry.token_sha256 for entry in clients}) != len(clients):
            raise ValueError("Context credential identities and token digests must be unique")
        if any(entry.scopes - KNOWN_SCOPES for entry in clients):
            raise ValueError("Context credential file contains unknown scopes")
        self._clients = {entry.token_sha256: entry for entry in clients}
        self._stamp = stamp

    async def verify_token(self, token: str) -> AccessToken | None:
        if not TOKEN.fullmatch(token):
            return None
        self._reload()
        entry = self._clients.get(sha256(token.encode("ascii")).hexdigest())
        if entry is None:
            return None
        return AccessToken(token=token, client_id=entry.client_id, scopes=sorted(entry.scopes))


@dataclass(frozen=True)
class HttpLimits:
    requests_per_minute: int = 60
    max_request_bytes: int = 16_384
    max_in_flight: int = 8
    request_timeout: float = 20


class HttpAdmission:
    def __init__(self, app: ASGIApp, verifier: FileTokenVerifier, host: str, origin: str, limits: HttpLimits):
        self.app, self.verifier, self.host, self.origin, self.limits = app, verifier, host, origin, limits
        self._window = -1
        self._counts: dict[str, int] = {}
        self._in_flight = 0

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if scope["path"] != "/mcp":
            await JSONResponse({"error": "not_found"}, status_code=404)(scope, receive, send)
            return
        started = monotonic()
        client_id = "-"
        status = 500
        sent = False

        async def track(message: Message) -> None:
            nonlocal status, sent
            if message["type"] == "http.response.start":
                status, sent = message["status"], True
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        async def reject(code: int, error: str, headers: dict | None = None) -> None:
            await JSONResponse({"error": error}, status_code=code, headers=headers)(scope, receive, track)

        try:
            headers = Headers(scope=scope)
            host = headers.getlist("host")
            if len(host) != 1 or host[0].lower() != self.host:
                await reject(421, "invalid_host")
                return
            origins = headers.getlist("origin")
            if origins and origins != [self.origin]:
                await reject(403, "invalid_origin")
                return
            auth = headers.getlist("authorization")
            credential = auth[0].split() if len(auth) == 1 else []
            try:
                token = await self.verifier.verify_token(credential[1]) if len(credential) == 2 and credential[0].lower() == "bearer" else None
            except (OSError, ValueError):
                await reject(503, "credentials_unavailable")
                return
            if token is None:
                await reject(401, "invalid_token", {"WWW-Authenticate": 'Bearer realm="dengcong-context"'})
                return
            client_id = token.client_id
            if COGNITION_READ not in token.scopes:
                await reject(403, "insufficient_scope")
                return

            window = int(started // 60)
            if window != self._window:
                self._window = window
                self._counts.clear()
            count = self._counts.get(client_id, 0)
            if count >= self.limits.requests_per_minute or self._in_flight >= self.limits.max_in_flight:
                await reject(429, "rate_limited", {"Retry-After": str(60 - int(started % 60) if count >= self.limits.requests_per_minute else 1)})
                return
            self._counts[client_id] = count + 1
            self._in_flight += 1
            try:
                async with asyncio.timeout(self.limits.request_timeout):
                    await self.app(scope, receive, track)
            except TimeoutError:
                if sent:
                    raise
                await reject(504, "request_timeout")
            finally:
                self._in_flight -= 1
        finally:
            AUDIT.info("client=%s transport=streamable-http status=%d elapsed_ms=%d", client_id, status,
                       (monotonic() - started) * 1000)


def create_http_app(public_url: str, credential_file: Path, application: Services = services, *,
                    limits: HttpLimits = HttpLimits()) -> ASGIApp:
    endpoint = urlsplit(public_url)
    local = endpoint.hostname == "127.0.0.1" and endpoint.scheme == "http"
    if ((endpoint.scheme != "https" and not local) or not endpoint.hostname or endpoint.path != "/mcp"
            or endpoint.query or endpoint.fragment or endpoint.username is not None or "*" in endpoint.netloc):
        raise ValueError("Context public URL must be an HTTPS /mcp URL or a loopback HTTP /mcp URL")
    host = endpoint.netloc.lower()
    origin = f"{endpoint.scheme}://{host}"
    verifier = FileTokenVerifier(credential_file)
    server = MCPServer("DengCong OS Context", token_verifier=verifier,
                       auth=AuthSettings(issuer_url=origin, resource_server_url=None, required_scopes=[COGNITION_READ]))

    def principal() -> ClientPolicy:
        token = get_access_token()
        if token is None or COGNITION_READ not in token.scopes:
            raise PermissionError("Context credentials required")
        return ClientPolicy(token.client_id, frozenset(token.scopes))

    register_context_tools(server, application, principal, audit=True)
    app = server.streamable_http_app(json_response=True, stateless_http=True,
                                    max_request_body_size=limits.max_request_bytes,
                                    transport_security=TransportSecuritySettings(allowed_hosts=[host], allowed_origins=[origin]))
    return HttpAdmission(app, verifier, host, origin, limits)


def serve_http(port: int) -> None:
    import logging
    import uvicorn

    if not 1 <= port <= 65535:
        raise SystemExit("Context port must be between 1 and 65535")
    public_url = os.environ.get("DENGCONG_CONTEXT_PUBLIC_URL", f"http://127.0.0.1:{port}/mcp")
    filename = os.environ.get("DENGCONG_CONTEXT_CREDENTIALS_FILE")
    if not filename:
        raise SystemExit("Configure DENGCONG_CONTEXT_CREDENTIALS_FILE before starting remote context MCP")
    try:
        app = create_http_app(public_url, Path(filename))
    except (OSError, ValueError):
        raise SystemExit("Context public URL or credential file is invalid") from None
    logging.basicConfig(level=logging.INFO)
    uvicorn.run(app, host="127.0.0.1", port=port, access_log=False, limit_concurrency=64,
                timeout_keep_alive=5, timeout_graceful_shutdown=25)
