"""Authenticated workbench API and static shell."""
import asyncio
import json
import logging
import os
import re
from contextlib import suppress
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from time import monotonic
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, ValidationError
from sqlalchemy.exc import SQLAlchemyError
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route

from app.agent.config import public_model_config, reset_ui_config, save_ui_config
from app.runtime_settings import flag, public_view, reset_ui, save_ui
from app.agent.service import InvalidModelAnswer, ModelReadTimeout, Request as DecisionRequest, model_read_timeout_seconds
from app.application import services as default_services
from app.cognition.errors import (
    PublicationConflict, PublicationError, PublicationNotFound, PublicationUnavailable, RecoveryRequired, ReviewRequired,
)
from app.cognition.review import StaleBaseline
from app.cognition.store import reviewed_data_digest
from app.evaluation.models import EvaluationError, check_text
from app.evolution.models import ProposalStatus
from app.evolution.service import _redact, require_evolution, safe_text
from app.evolution.store import EvolutionError
from app.knowledge.config import UNREADABLE_CREDENTIALS, SourceBusy, SourceConfig, SourceError, save_github_proxy
from app.knowledge.provider import KnowledgeUnavailable
from app.knowledge.snapshot import DEFAULT_SOURCE, KnowledgeStore
from app.ops.health import status
from app.time_format import format_timestamps
from app.web.dev_sync import dev_sync_status, sync_prod_to_dev
from app.web.operations import Journal, delete_question, list_questions, record_question, update_question
from app.web.security import Security, WebConfig, WebError, forbidden
from app.web.speech import MAX_SPEECH_TEXT, synthesize_mimo

SC = StringConstraints
Text = Annotated[str, SC(strip_whitespace=True, min_length=1, max_length=2000)]
STATIC = Path(__file__).with_name("static")
PYMOLD_DIR = STATIC / "pymold"
PYMOLD_MEDIA_TYPES = {
    ".html": "text/html",
    ".js": "text/javascript",
    ".css": "text/css",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}
LOGGER = logging.getLogger("dengcong.web")
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self' data:; connect-src 'self'; media-src blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
PYMOLD_CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
              "font-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
SECURITY_HEADERS = {
    "Cache-Control": "no-store", "Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer", "X-Frame-Options": "DENY", "Cross-Origin-Resource-Policy": "same-origin",
}
MAX_RESPONSE = 1_048_576
MAX_DECISION_DRAFTS = 32
DECISION_DRAFT_SECONDS = 900


@dataclass(frozen=True)
class DecisionDraft:
    owner: str
    expires: float
    request: DecisionRequest
    result: dict


class Body(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Login(Body):
    token: Annotated[str, SC(min_length=1, max_length=128)]


class Decide(Body):
    question: Text
    mode: Literal["assistant", "twin"]
    keywords: list[Annotated[str, SC(strip_whitespace=True, min_length=1, max_length=250)]] = Field(
        default_factory=list, max_length=8,
    )
    include_knowledge: bool = True
    enable_web_search: bool = False
    authorize_model: bool = False
    save_run: bool = False
    prepare_save: bool = False
    authorize_save: bool = False
    request_id: UUID | None = None
    submission_id: UUID | None = None


class SaveDecisionDraft(Body):
    authorize_save: bool = False


class EditQuestion(Body):
    question: Text


class Speech(Body):
    text: Annotated[str, SC(strip_whitespace=True, min_length=1, max_length=MAX_SPEECH_TEXT)]
    authorize_mimo: bool = False


class Feedback(Body):
    title: Annotated[str, SC(strip_whitespace=True, min_length=1, max_length=250)]
    feedback: Text
    occurred_on: Annotated[str, SC(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    run_id: UUID
    request_id: UUID
    confirmed: bool = False


class Knowledge(Body):
    query: Text
    top_k: int = Field(5, ge=1, le=10)


class ModelConfigUpdate(Body):
    protocol: Literal["openai", "anthropic"]
    endpoint: Annotated[str, SC(strip_whitespace=True, min_length=1, max_length=1024)]
    model: Annotated[str, SC(strip_whitespace=True, min_length=1, max_length=160)]
    api_key: Annotated[str, SC(strip_whitespace=True, max_length=512)] = ""
    read_timeout_seconds: int = Field(60, ge=10, le=240)
    allow_http: bool = False


class ModelConfigTest(Body):
    authorize_test: bool = False


class DevSyncRequest(Body):
    confirmed: bool = False


class RuntimeFlagsUpdate(Body):
    model_context: bool
    feedback: bool
    evolution: bool
    evaluation_model_calls: bool


class RuntimeSpeechUpdate(Body):
    voice: Annotated[str, SC(strip_whitespace=True, max_length=64)] = ""
    api_key: Annotated[str, SC(max_length=512)] = ""
    clear_api_key: bool = False


class RuntimeSettingsUpdate(Body):
    flags: RuntimeFlagsUpdate
    tts: RuntimeSpeechUpdate
    analysis_hourly_calls: int
    confirm_enable: bool = False


class KnowledgeSourceWrite(Body):
    kind: Literal["local", "github"]
    directory: Annotated[str, SC(strip_whitespace=True, max_length=1024)] = ""
    url: Annotated[str, SC(strip_whitespace=True, max_length=160)] = ""
    branch: Annotated[str, SC(strip_whitespace=True, max_length=250)] = ""
    subdirectory: Annotated[str, SC(strip_whitespace=True, max_length=500)] = ""
    github_token: Annotated[str, SC(max_length=512)] = ""
    clear_github_token: bool = False

    def source_config(self) -> SourceConfig:
        return SourceConfig.model_validate(self.model_dump(
            include={"kind", "directory", "url", "branch", "subdirectory"},
        ))


class GitHubProxyUpdate(Body):
    choice: Literal["env", "direct", "url"]
    url: Annotated[str, SC(strip_whitespace=True, max_length=300)] = ""


def invalid() -> WebError:
    return WebError(400, "invalid_input", "请求参数或格式无效。")


async def body(request, schema):
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 32768:
            raise WebError(413, "body_too_large", "请求体超过上限。")
        data.extend(chunk)
    try:
        return schema.model_validate_json(bytes(data))
    except ValidationError:
        raise invalid() from None


def number(request, name, default, low, high):
    values = request.query_params.getlist(name)
    if not values:
        return default
    if len(values) != 1 or not re.fullmatch(r"[0-9]{1,8}", values[0]) or not low <= int(values[0]) <= high:
        raise invalid()
    return int(values[0])


def parameter(request, name, *, max_length=250, required=True):
    values = request.query_params.getlist(name)
    if not values and not required:
        return None
    if len(values) != 1 or not 1 <= len(values[0].strip()) <= max_length:
        raise invalid()
    value = values[0].strip()
    check_text(value)
    return value


def identifier(value):
    try:
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise invalid() from None


def safe_payload(value):
    if isinstance(value, str):
        return "".join(char for char in _redact(value) if char.isprintable() or char in "\n\t")
    if isinstance(value, list):
        return [safe_payload(item) for item in value]
    if isinstance(value, dict):
        return {safe_payload(key): safe_payload(item) for key, item in value.items()}
    return value


def output(value, status_code=200):
    try:
        result = JSONResponse(safe_payload(format_timestamps(value)), status_code=status_code)
    except (TypeError, ValueError):
        raise WebError(503, "invalid_response", "依赖返回了无法展示的数据。") from None
    if len(result.body) > MAX_RESPONSE:
        raise WebError(503, "response_limit", "结果超过展示上限，请缩小查询范围。")
    return result


def domain_error(error):
    if isinstance(error, WebError):
        return error
    if isinstance(error, HTTPException):
        return WebError(error.status_code, "not_found" if error.status_code == 404 else "method_not_allowed",
                        "该接口不可用。")
    if isinstance(error, KnowledgeUnavailable):
        return WebError(503, "knowledge_unavailable", "知识源当前不可用，请检查配置和同步状态。", retryable=True)
    if isinstance(error, InvalidModelAnswer):
        return WebError(503, "model_invalid_output", "模型结果未通过格式或证据校验。")
    if isinstance(error, ModelReadTimeout):
        return WebError(503, "model_timeout", "模型响应超过读取时限。", retryable=True)
    if isinstance(error, ValidationError):
        return invalid()
    if isinstance(error, PublicationNotFound):
        return WebError(404, "not_found", "未找到指定记录。")
    if isinstance(error, StaleBaseline):
        return WebError(409, "stale_baseline", "认知基线已变化，请重新分析。")
    if isinstance(error, ReviewRequired):
        return WebError(409, "review_required", "候选内容或审批依据无效，请重新审核。")
    if isinstance(error, PublicationConflict):
        return WebError(409, "conflict", "记录或计划已变化，请刷新后重试。")
    if isinstance(error, RecoveryRequired):
        return WebError(503, "recovery_required", "受管认知需要核对。请打开发布恢复。")
    if isinstance(error, PublicationUnavailable):
        return WebError(503, "dependency_unavailable", "所需依赖暂不可用。", retryable=True)
    if isinstance(error, PublicationError):
        return WebError(503, "publication_error", "请检查认知发布配置与版本完整性。")
    if isinstance(error, (EvaluationError, EvolutionError, ValueError)):
        message = str(error).casefold()
        if "not found" in message or "not on the managed ancestry" in message:
            return WebError(404, "not_found", "未找到指定记录。")
        if "disabled" in message or "authorization" in message:
            return forbidden()
        if "different content" in message or "baseline" in message or "not approved" in message:
            return WebError(409, "conflict", "记录状态或基线已变化。")
        if any(word in message for word in ("already been", "only pending", "changed after", "review it again",
                                            "already running", "no longer matches")):
            return WebError(409, "conflict", "记录或计划已变化，请刷新后重试。")
        if any(phrase in message for phrase in ("for snapshotting", "invalid evidence reference", "cited missing evidence")):
            return WebError(503, "model_invalid_output", "模型结果未通过证据校验。")
        if any(word in message for word in (
            "unavailable", "configuration", "migration", "failed", "configure",
        )):
            return WebError(503, "dependency_unavailable", "所需依赖暂不可用。", retryable=True)
        return invalid()
    if isinstance(error, (TimeoutError, RuntimeError, SQLAlchemyError)):
        return WebError(503, "dependency_unavailable", "依赖超时或暂不可用。", retryable=True)
    return WebError(500, "internal_error", "请求未能完成。")


async def until_disconnect(request, awaitable):
    async def disconnected():
        while not await request.is_disconnected():
            await asyncio.sleep(0.1)

    work = asyncio.create_task(awaitable)
    gone = asyncio.create_task(disconnected())
    try:
        done, _ = await asyncio.wait((work, gone), return_when=asyncio.FIRST_COMPLETED)
        if work in done:
            return work.result()
        raise WebError(499, "client_disconnected", "请求已断开。")
    finally:
        for task in (work, gone):
            if not task.done():
                task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task


STATIC_FILES = {
    "/": ("index.html", "text/html"),
    "/history": ("index.html", "text/html"),
    "/static/workbench.css": ("workbench.css", "text/css"),
    "/static/favicon.svg": ("favicon.svg", "image/svg+xml"),
    **{f"/static/{name}.js": (f"{name}.js", "text/javascript") for name in (
        "workbench", "workspace", "api", "ui", "decisions", "evaluation",
        "read-aloud", "model-config", "runtime-settings",
    )},
}
PUBLIC = {*STATIC_FILES, "/health/live", "/api/v1/auth/challenge", "/api/v1/auth/login"}


def _pymold_assets() -> dict[str, tuple[Path, str]]:
    assets: dict[str, tuple[Path, str]] = {}
    if not PYMOLD_DIR.is_dir():
        return assets
    root = PYMOLD_DIR.resolve()
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        media_type = PYMOLD_MEDIA_TYPES.get(path.suffix.lower())
        if media_type is None:
            continue
        try:
            rel = path.resolve().relative_to(root).as_posix()
        except ValueError:
            continue
        assets[f"/static/pymold/{rel}"] = (path, media_type)
    return assets


async def static_asset(request):
    filename, media_type = STATIC_FILES[request.url.path]
    return FileResponse(STATIC / filename, media_type=media_type)


async def pymold_asset(request):
    entry = request.app.state.pymold_assets.get(request.url.path)
    if entry is None:
        raise WebError(503, "frontend_unavailable", "新版决策历史前端资源尚未构建。")
    path, media_type = entry
    return FileResponse(path, media_type=media_type)


class Boundary(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        request_id = str(uuid4())
        started = monotonic()
        error_code = None
        try:
            security = request.app.state.security
            security.validate_transport(request)
            public_paths = getattr(request.app.state, "public_paths", PUBLIC)
            if request.url.path not in public_paths:
                session_key = request.cookies.get(security.config.session_cookie)
                ticket = security.get_session(session_key)
                if ticket is None:
                    raise WebError(401, "authentication_required", "请先登录工作台。")
                if request.method == "POST" and not security.csrf(request, ticket):
                    raise forbidden()
                request.state.session_key = session_key
                request.state.ticket = ticket
            response = await call_next(request)
        except Exception as error:
            failure = domain_error(error)
            error_code = failure.code
            response = JSONResponse({"error": {
                "code": failure.code, "message": failure.message, "request_id": request_id,
                "retryable": failure.retryable,
            }}, status_code=failure.status)
        response.headers.update(SECURITY_HEADERS)
        if request.url.path.startswith("/static/pymold/"):
            response.headers["Content-Security-Policy"] = PYMOLD_CSP
            if request.url.path.startswith("/static/pymold/assets/") and response.status_code == 200:
                response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
        response.headers["X-Request-ID"] = request_id
        route = request.scope.get("endpoint")
        LOGGER.info(json.dumps({
            "request_id": request_id, "operation": getattr(route, "__name__", "unmatched"),
            "duration_ms": round((monotonic() - started) * 1000), "status": response.status_code,
            "error_code": error_code,
        }))
        return response


async def http_error(_request, error):
    raise error


def create_app(config: WebConfig | None = None, *, services=default_services, clock=monotonic):
    from app.web.governance_routes import governance_routes

    config = config or WebConfig.from_env()
    security = Security(config, clock)
    cookie_flags = {"secure": config.reverse_proxy, "httponly": True, "samesite": "strict"}
    session_cookie = {"key": config.session_cookie, "path": "/api/v1" if config.reverse_proxy else "/", **cookie_flags}
    challenge_cookie = {"key": config.challenge_cookie, "path": "/api/v1/auth", **cookie_flags}
    paid = asyncio.Lock()
    speech_in_flight = asyncio.Lock()
    dev_sync_in_flight = asyncio.Lock()
    drafts: dict[str, DecisionDraft] = {}

    def clear_drafts(owner):
        for draft_id, draft in tuple(drafts.items()):
            if draft.owner == owner:
                drafts.pop(draft_id)

    async def live(_request):
        return output({"status": "ok"})

    async def system_status(_request):
        return output(await asyncio.to_thread(status, services))

    def model_config_error(error: ValueError) -> WebError:
        text = str(error).casefold()
        if "/messages" in text:
            return WebError(400, "invalid_model_endpoint", "Anthropic 协议接口地址需以 /messages 结尾。")
        if "/chat/completions" in text:
            return WebError(400, "invalid_model_endpoint", "OpenAI 协议接口地址需以 /chat/completions 结尾。")
        if "http or https" in text:
            return WebError(400, "invalid_model_endpoint", "接口地址仅支持 HTTP 或 HTTPS 协议。")
        if "allow_http" in text or "allow http" in text:
            return WebError(400, "http_confirmation_required", "使用非内网 HTTP 地址前，请勾选确认可信网络环境。")
        if "api key is required" in text:
            return WebError(400, "api_key_required", "新增或更换接口域名时，请填写 API Key。")
        if "api key" in text:
            return WebError(400, "invalid_api_key", "API Key 不能包含空白或不可打印字符。")
        if "model id" in text:
            return WebError(400, "invalid_model_id", "模型名称需为 1–160 个可打印字符。")
        if "timeout" in text or "10 to 240" in text:
            return WebError(400, "invalid_timeout", "读取超时需为 10–240 秒之间的整数。")
        if "protocol" in text:
            return WebError(400, "invalid_protocol", "协议仅支持 OpenAI 或 Anthropic。")
        return WebError(400, "invalid_model_config", "请检查协议、接口地址、模型名称和 API Key。")

    async def get_model_config(_request):
        return output(await asyncio.to_thread(public_model_config))

    async def update_model_config(request):
        data = await body(request, ModelConfigUpdate)
        try:
            saved = await asyncio.to_thread(
                save_ui_config,
                protocol=data.protocol,
                endpoint=data.endpoint,
                model=data.model,
                api_key=data.api_key,
                read_timeout_seconds=data.read_timeout_seconds,
                allow_http=data.allow_http,
            )
        except ValueError as error:
            raise model_config_error(error) from None
        return output(saved)

    async def reset_model_config(request):
        await body(request, Body)
        return output(await asyncio.to_thread(reset_ui_config))

    def apply_governance(view: dict) -> dict:
        view["governance_enabled"] = (
            security.config.governance_hash is not None
            and os.getenv("DENGCONG_ENABLE_WEB_GOVERNANCE") == "1"
        )
        return view

    def runtime_settings_error(error: ValueError) -> WebError:
        text = str(error).casefold()
        if "model context" in text:
            return WebError(400, "model_context_required", "评估模型调用需要同时打开模型上下文。")
        if "voice" in text:
            return WebError(400, "invalid_voice", "音色仅支持字母、数字、下划线和短横线，最长 64 个字符。")
        if "api key" in text:
            return WebError(400, "invalid_api_key", "朗读密钥不能包含空白或不可打印字符。")
        if "clear" in text:
            return WebError(400, "invalid_tts_key", "不能同时填写新密钥并清除已保存密钥。")
        if "hourly" in text:
            return WebError(400, "invalid_analysis_limit", "分析每小时调用上限须为 3 到 300 的整数。")
        return WebError(400, "invalid_runtime_settings", "请检查开关和朗读配置。")

    async def get_runtime_settings(_request):
        return output(apply_governance(await asyncio.to_thread(public_view)))

    async def update_runtime_settings(request):
        data = await body(request, RuntimeSettingsUpdate)
        current = apply_governance(await asyncio.to_thread(public_view))
        enabling = [
            name for name in ("model_context", "feedback", "evolution", "evaluation_model_calls")
            if getattr(data.flags, name) and not current["flags"][name]["enabled"]
        ]
        if enabling:
            if current["governance_enabled"]:
                security.require_review(request.state.session_key)
            elif not data.confirm_enable:
                raise WebError(400, "confirmation_required", "打开模型、反馈、进化或评估调用前，请勾选确认。")
        try:
            saved = await asyncio.to_thread(
                save_ui,
                flags=data.flags.model_dump(),
                voice=data.tts.voice,
                api_key=data.tts.api_key,
                clear_api_key=data.tts.clear_api_key,
                hourly_calls=data.analysis_hourly_calls,
            )
        except ValueError as error:
            raise runtime_settings_error(error) from None
        return output(apply_governance(saved))

    async def reset_runtime_settings(request):
        await body(request, Body)
        return output(apply_governance(await asyncio.to_thread(reset_ui)))

    async def test_model_config(request):
        data = await body(request, ModelConfigTest)
        if not data.authorize_test or not flag("model_context"):
            raise forbidden()
        if paid.locked():
            raise WebError(429, "model_busy", "已有模型请求在运行，请稍后重试。", retryable=True)
        try:
            model = await asyncio.to_thread(services.model_factory)
        except ValueError:
            raise WebError(400, "model_not_configured", "当前模型配置不完整，请先保存有效配置。") from None
        started = monotonic()
        async with paid:
            security.model_call()
            try:
                await until_disconnect(
                    request,
                    asyncio.wait_for(
                        model.generate("Respond with OK only.", "ping"),
                        timeout=getattr(model, "read_timeout_seconds", 60),
                    ),
                )
            except (TimeoutError, ModelReadTimeout):
                raise WebError(503, "model_timeout", "连接测试超时，请检查接口地址、网络或超时设置。", retryable=True) from None
            except RuntimeError:
                raise WebError(503, "model_test_failed", "模型连接测试失败，请核对协议、地址、模型名称和 API Key。", retryable=True) from None
        return output({
            "ok": True,
            "protocol": getattr(model, "protocol", "openai"),
            "model": getattr(model, "model", ""),
            "latency_ms": round((monotonic() - started) * 1000),
        })

    async def get_dev_sync(_request):
        return output(await asyncio.to_thread(dev_sync_status))

    async def run_dev_sync(request):
        data = await body(request, DevSyncRequest)
        if not data.confirmed or not dev_sync_status()["enabled"]:
            raise forbidden()
        if dev_sync_in_flight.locked():
            raise WebError(429, "sync_busy", "已有数据同步任务在执行，请稍候。", retryable=True)
        async with dev_sync_in_flight:
            return output(await asyncio.to_thread(sync_prod_to_dev, services))

    async def speak(request):
        data = await body(request, Speech)
        if not data.authorize_mimo:
            raise forbidden()
        check_text(data.text)
        if speech_in_flight.locked():
            raise WebError(429, "tts_busy", "已有 MiMo 朗读正在生成，请稍后重试。", retryable=True)
        async with speech_in_flight:
            security.speech_call()
            audio = await until_disconnect(request, synthesize_mimo(data.text))
        return Response(audio, media_type="audio/mpeg")

    async def ready(_request):
        result = await asyncio.to_thread(status, services)
        return output(result, 200 if result["ready"] else 503)

    async def challenge(_request):
        key, ticket = security.challenge()
        response = output({"csrf_token": ticket.csrf})
        response.set_cookie(value=key, max_age=90, **challenge_cookie)
        return response

    async def login(request):
        value = await body(request, Login)
        previous = request.cookies.get(config.session_cookie)
        key, ticket = security.login(request, value.token, request.cookies.get(config.challenge_cookie))
        clear_drafts(previous)
        response = output({"csrf_token": ticket.csrf})
        response.delete_cookie(**challenge_cookie)
        response.set_cookie(value=key, max_age=config.session_seconds, **session_cookie)
        return response

    async def session(request):
        return output({"csrf_token": request.state.ticket.csrf})

    async def logout(request):
        await body(request, Body)
        owner = request.state.session_key
        security.logout(owner)
        clear_drafts(owner)
        response = output({"signed_out": True})
        response.delete_cookie(**session_cookie)
        return response

    async def decisions(request):
        return output(await asyncio.to_thread(
            services.list_decision_runs, number(request, "limit", 20, 1, 50), number(request, "offset", 0, 0, 10000),
        ))

    async def decision_detail(request):
        return output(await asyncio.to_thread(services.get_run, identifier(request.path_params["id"])))

    async def questions(request):
        limit = number(request, "limit", 20, 1, 100)
        offset = number(request, "offset", 0, 0, 99_999_999)
        query = parameter(request, "q", required=False)
        date_values = request.query_params.getlist("date")
        created_on = None
        if date_values:
            if len(date_values) != 1 or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date_values[0]):
                raise invalid()
            try:
                created_on = date.fromisoformat(date_values[0])
            except ValueError:
                raise invalid() from None
        return output(await asyncio.to_thread(
            lambda: list_questions(services.engine_factory(), limit, offset, query, created_on=created_on),
        ))

    async def edit_question(request):
        data = await body(request, EditQuestion)
        check_text(data.question)
        question_id = identifier(request.path_params["id"])
        await asyncio.to_thread(lambda: update_question(services.engine_factory(), question_id, data.question))
        return output({"updated": True})

    async def remove_question(request):
        await body(request, Body)
        question_id = identifier(request.path_params["id"])
        await asyncio.to_thread(lambda: delete_question(services.engine_factory(), question_id))
        return output({"deleted": True})

    async def decide(request):
        data = await body(request, Decide)
        if not data.authorize_model or not flag("model_context"):
            raise forbidden()
        check_text(data.question)
        check_text(data.keywords)
        normalized = DecisionRequest(question=data.question, keywords=data.keywords, mode=data.mode,
                                     include_knowledge=data.include_knowledge, enable_web_search=data.enable_web_search)
        normalized.terms()
        # Evidence collection finishes before model synthesis starts.
        evidence_allowance = 60 if normalized.include_knowledge else 10
        request_timeout = max(80, model_read_timeout_seconds() + evidence_allowance)
        journal = None
        operation_id = str(data.request_id) if data.request_id else None
        if data.save_run:
            if not data.authorize_save or operation_id is None:
                raise forbidden()
            require_evolution()
        if data.submission_id is not None:
            await asyncio.to_thread(lambda: record_question(
                services.engine_factory(), str(data.submission_id), safe_text(normalized.question, 2000),
            ))
        if data.save_run:
            journal = await asyncio.to_thread(Journal, services)
            existing = await asyncio.to_thread(journal.reserve, operation_id, "decision", normalized.model_dump(mode="json"))
            if existing:
                return output(await asyncio.to_thread(services.get_run, existing))
        try:
            if paid.locked():
                raise WebError(429, "model_busy", "已有决策在运行，请稍后重试。", retryable=True)
            async with paid:
                security.model_call()
                try:
                    result = await until_disconnect(
                        request, asyncio.wait_for(services.predict(normalized), timeout=request_timeout),
                    )
                except TimeoutError:
                    raise WebError(503, "model_timeout", "模型调用超时，请先检查历史再发起新决策。") from None
        except Exception as error:
            if journal and not (isinstance(error, WebError) and error.code == "client_disconnected"):
                await asyncio.to_thread(journal.reject, operation_id)
            raise
        if journal:
            try:
                result = await asyncio.to_thread(journal.save, operation_id, normalized, result)
            except EvolutionError:
                await asyncio.to_thread(journal.reject, operation_id)
                raise
        elif data.prepare_save:
            owner = request.state.session_key
            ticket = security.get_session(owner)
            if ticket is not None:
                now = clock()
                expires = min(now + DECISION_DRAFT_SECONDS, ticket.expires)
                draft_id = str(uuid4())
                response = output({**result, "draft_id": draft_id})
                if len(drafts) >= MAX_DECISION_DRAFTS:
                    drafts.pop(next(iter(drafts)))
                drafts[draft_id] = DecisionDraft(owner, expires, normalized, result)
                asyncio.get_running_loop().call_later(expires - now, drafts.pop, draft_id, None)
                return response
        return output(result)

    async def save_decision_draft(request):
        data = await body(request, SaveDecisionDraft)
        if not data.authorize_save:
            raise forbidden()
        require_evolution()
        draft_id = identifier(request.path_params["id"])
        draft = drafts.get(draft_id)
        if draft is not None and draft.expires <= clock():
            drafts.pop(draft_id)
            draft = None
        if draft is None or draft.owner != request.state.session_key:
            raise WebError(404, "decision_draft_unavailable", "本次未保存结果已不可用。")
        journal = await asyncio.to_thread(Journal, services)
        return output(await asyncio.to_thread(journal.save_draft, draft_id, draft.request, draft.result))

    async def feedback(request):
        data = await body(request, Feedback)
        if not data.confirmed or not flag("feedback"):
            raise forbidden()
        require_evolution()
        check_text(data.title)
        check_text(data.feedback)
        payload = data.model_dump(mode="json", exclude={"request_id", "confirmed"})
        await asyncio.to_thread(services.get_run, payload["run_id"])
        journal = await asyncio.to_thread(Journal, services)
        key = str(data.request_id)
        existing = await asyncio.to_thread(journal.reserve, key, "feedback", payload)
        if existing:
            return output(await asyncio.to_thread(journal.get_feedback, existing))
        try:
            row = await asyncio.to_thread(journal.feedback, key, payload)
        except (EvolutionError, ValueError):
            await asyncio.to_thread(journal.reject, key)
            raise
        return output(row)

    async def knowledge(request):
        data = await body(request, Knowledge)
        check_text(data.query)
        security.knowledge_call()
        try:
            result = await until_disconnect(
                request,
                asyncio.wait_for(services.search_knowledge(data.query, data.top_k, include_context=True), timeout=50),
            )
        except (ValueError, KnowledgeUnavailable, TimeoutError):
            raise domain_error(KnowledgeUnavailable()) from None
        return output(result)

    async def get_knowledge_source(_request):
        return output(await asyncio.to_thread(KnowledgeStore().status))

    def knowledge_source_key(request):
        key = request.path_params.get("source_id", DEFAULT_SOURCE)
        if key != DEFAULT_SOURCE and not re.fullmatch(r"[a-f0-9]{32}", key):
            raise invalid()
        return key

    async def save_knowledge_source(request, *, add=False):
        data = await body(request, KnowledgeSourceWrite)
        try:
            config = data.source_config()
        except ValidationError:
            raise WebError(400, "invalid_knowledge_source", "请检查知识源地址、分支和目录。") from None
        try:
            return output(await asyncio.to_thread(
                KnowledgeStore().save, config, knowledge_source_key(request), add=add,
                github_token=data.github_token, clear_github_token=data.clear_github_token,
            ))
        except SourceError as error:
            raise WebError(400, "invalid_knowledge_source", str(error)) from None
        except OSError:
            raise WebError(503, "knowledge_source_unavailable", "知识配置无法保存，请检查存储权限。") from None

    async def update_knowledge_source(request):
        return await save_knowledge_source(request)

    async def add_knowledge_source(request):
        return await save_knowledge_source(request, add=True)

    async def remove_knowledge_source(request):
        await body(request, Body)
        try:
            return output(await asyncio.to_thread(KnowledgeStore().remove, knowledge_source_key(request)))
        except SourceError as error:
            if str(error) == UNREADABLE_CREDENTIALS:
                raise WebError(400, "knowledge_credentials_unreadable", str(error)) from None
            raise WebError(404, "knowledge_source_not_found", str(error)) from None

    async def update_github_proxy(request):
        data = await body(request, GitHubProxyUpdate)
        try:
            await asyncio.to_thread(save_github_proxy, data.choice, data.url)
            return output(await asyncio.to_thread(KnowledgeStore().status))
        except SourceError as error:
            raise WebError(400, "invalid_github_proxy", str(error)) from None
        except OSError:
            raise WebError(503, "knowledge_source_unavailable", "知识配置无法保存，请检查存储权限。") from None

    async def sync_knowledge_source(request):
        data = await body(request, SourceConfig)
        try:
            return output(await asyncio.to_thread(KnowledgeStore().sync, data, knowledge_source_key(request)))
        except SourceBusy as error:
            raise WebError(409, "knowledge_sync_busy", str(error), retryable=True) from None
        except SourceError as error:
            raise WebError(400, "knowledge_sync_failed", str(error), retryable=True) from None
        except OSError:
            raise WebError(503, "knowledge_source_unavailable", "知识源存储不可用，请检查存储权限。") from None

    async def memory(request):
        kind = parameter(request, "kind", max_length=20, required=False)
        if kind not in {None, "experience", "decision", "feedback"}:
            raise invalid()
        return output(await asyncio.to_thread(services.search_memory, parameter(request, "query"),
                                              number(request, "limit", 10, 1, 20), kind=kind))

    async def current(_request):
        return output(await asyncio.to_thread(services.get_cognition_version))

    async def cognition(request):
        return output(await asyncio.to_thread(services.search_cognition, parameter(request, "query"),
                                              number(request, "limit", 5, 1, 20)))

    async def versions(request):
        return output(await asyncio.to_thread(services.list_cognition_versions, number(request, "limit", 20, 1, 50)))

    async def version(request):
        return output(await asyncio.to_thread(services.get_cognition_version_detail, identifier(request.path_params["id"])))

    async def proposals(request):
        raw = parameter(request, "status", max_length=48, required=False)
        proposal_status = TypeAdapter(ProposalStatus).validate_python(raw) if raw else None
        result = await asyncio.to_thread(services.list_cognition_proposals, proposal_status,
                                         number(request, "limit", 10, 1, 50))
        fields = ("proposal_id", "status", "effective", "effective_status", "created_at", "reviewed_at")
        return output({"proposals": [{name: row[name] for name in fields if name in row}
                                     for row in result["proposals"]]})

    async def proposal(request):
        value = await asyncio.to_thread(services.get_cognition_proposal, identifier(request.path_params["id"]))
        return output({**value, "proposal_digest": reviewed_data_digest(value)})

    async def preview(request):
        return output(await asyncio.to_thread(services.preview_cognition_publication, identifier(request.path_params["id"])))

    async def evaluations(request):
        return output(await asyncio.to_thread(services.list_evaluation_runs, number(request, "limit", 20, 1, 50)))

    async def report(request):
        return output(await asyncio.to_thread(services.get_evaluation_report, identifier(request.path_params["id"])))

    async def compare(request):
        return output(await asyncio.to_thread(services.compare_evaluation_runs,
                                              identifier(parameter(request, "a")), identifier(parameter(request, "b"))))

    pymold_assets = _pymold_assets()
    routes = [Route(path, static_asset, methods=["GET"]) for path in STATIC_FILES]
    routes.extend(
        Route(path, pymold_asset, methods=["GET"])
        for path in pymold_assets
    )
    routes.extend(Route(path, endpoint, methods=[method]) for method, path, endpoint in (
        ("GET", "/health/live", live), ("GET", "/health/ready", ready),
        ("GET", "/api/v1/auth/challenge", challenge), ("POST", "/api/v1/auth/login", login),
        ("GET", "/api/v1/auth/session", session), ("POST", "/api/v1/auth/logout", logout),
        ("GET", "/api/v1/system/status", system_status),
        ("GET", "/api/v1/system/model-config", get_model_config),
        ("POST", "/api/v1/system/model-config", update_model_config),
        ("POST", "/api/v1/system/model-config/reset", reset_model_config),
        ("POST", "/api/v1/system/model-config/test", test_model_config),
        ("GET", "/api/v1/system/runtime-settings", get_runtime_settings),
        ("POST", "/api/v1/system/runtime-settings", update_runtime_settings),
        ("POST", "/api/v1/system/runtime-settings/reset", reset_runtime_settings),
        ("GET", "/api/v1/system/dev-sync", get_dev_sync),
        ("POST", "/api/v1/system/dev-sync", run_dev_sync),
        ("POST", "/api/v1/speech/mimo", speak),
        ("GET", "/api/v1/decisions", decisions), ("GET", "/api/v1/decisions/{id}", decision_detail),
        ("POST", "/api/v1/decisions", decide), ("POST", "/api/v1/decisions/drafts/{id}/save", save_decision_draft),
        ("GET", "/api/v1/questions", questions), ("POST", "/api/v1/questions/{id}/edit", edit_question),
        ("POST", "/api/v1/questions/{id}/delete", remove_question),
        ("POST", "/api/v1/feedback", feedback),
        ("GET", "/api/v1/memory", memory), ("POST", "/api/v1/knowledge/search", knowledge),
        ("GET", "/api/v1/knowledge/source", get_knowledge_source),
        ("POST", "/api/v1/knowledge/source", update_knowledge_source),
        ("POST", "/api/v1/knowledge/source/sync", sync_knowledge_source),
        ("POST", "/api/v1/knowledge/source/add", add_knowledge_source),
        ("POST", "/api/v1/knowledge/source/{source_id}", update_knowledge_source),
        ("POST", "/api/v1/knowledge/source/{source_id}/sync", sync_knowledge_source),
        ("POST", "/api/v1/knowledge/source/{source_id}/remove", remove_knowledge_source),
        ("POST", "/api/v1/knowledge/github-proxy", update_github_proxy),
        ("GET", "/api/v1/cognition/current", current), ("GET", "/api/v1/cognition/search", cognition),
        ("GET", "/api/v1/cognition/versions", versions), ("GET", "/api/v1/cognition/versions/{id}", version),
        ("GET", "/api/v1/cognition/proposals", proposals), ("GET", "/api/v1/cognition/proposals/{id}", proposal),
        ("GET", "/api/v1/cognition/proposals/{id}/preview", preview),
        ("GET", "/api/v1/evaluation/runs", evaluations), ("GET", "/api/v1/evaluation/runs/{id}/report", report),
        ("GET", "/api/v1/evaluation/compare", compare),
    ))
    extra_routes, lifespan = governance_routes(services, security)
    app = Starlette(debug=False, routes=routes + extra_routes, lifespan=lifespan,
                    exception_handlers={HTTPException: http_error})
    app.router.redirect_slashes = False
    app.state.security = security
    app.state.pymold_assets = pymold_assets
    app.state.public_paths = PUBLIC | set(pymold_assets)
    app.add_middleware(Boundary)
    return app
