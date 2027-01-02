"""Model endpoint configuration shared by the agent runtime and workbench operations."""
from __future__ import annotations

import ipaddress
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from app.runtime_settings import flag

ModelProtocol = Literal["openai", "anthropic"]
DEFAULT_READ_TIMEOUT_SECONDS = 60
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "private" / "llm-config.json"
REQUIRED_SUFFIX = {"openai": "/chat/completions", "anthropic": "/messages"}


@dataclass(frozen=True)
class ModelSettings:
    source: Literal["ui", "env", "unconfigured"]
    protocol: ModelProtocol
    endpoint: str
    api_key: str
    model: str
    read_timeout_seconds: int = DEFAULT_READ_TIMEOUT_SECONDS
    allow_http: bool = False
    updated_at: str | None = None


def config_path() -> Path:
    override = os.getenv("DENGCONG_LLM_CONFIG_PATH", "").strip()
    return Path(override) if override else DEFAULT_CONFIG_PATH


def _validate_protocol(protocol: str) -> ModelProtocol:
    if protocol not in REQUIRED_SUFFIX:
        raise ValueError("Unsupported model protocol; choose openai or anthropic")
    return protocol  # type: ignore[return-value]


def is_loopback_or_private_host(hostname: str) -> bool:
    host = hostname.lower().strip("[]")
    if host in {"localhost", "127.0.0.1", "::1"}:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or address.is_private


def validate_endpoint(endpoint: str, protocol: ModelProtocol = "openai", *, allow_http: bool = False) -> tuple[str, str]:
    protocol = _validate_protocol(protocol)
    value = endpoint.strip()
    if not value or len(value) > 1024 or any(not ch.isprintable() or ch.isspace() for ch in value):
        raise ValueError("Configure a valid model endpoint URL")
    try:
        url = urlsplit(value)
        port = url.port
    except ValueError:
        raise ValueError("Configure a valid model endpoint URL") from None
    scheme = url.scheme.lower()
    if scheme not in {"http", "https"}:
        raise ValueError("Model endpoint must use HTTP or HTTPS")
    if port is not None and not 1 <= port <= 65535:
        raise ValueError("Model endpoint port must be between 1 and 65535")
    if not url.hostname or url.username is not None or url.password is not None or url.query or url.fragment:
        raise ValueError("Configure a clean model endpoint URL without credentials, query, or fragment")
    suffix = REQUIRED_SUFFIX[protocol]
    if not url.path.endswith(suffix):
        if protocol == "anthropic":
            raise ValueError("Configure full Anthropic endpoint ending in /messages")
        raise ValueError("Configure full DENGCONG_LLM_URL ending in /chat/completions")
    if scheme == "http" and not (
        allow_http or is_loopback_or_private_host(url.hostname) or os.getenv("DENGCONG_ALLOW_HTTP") == "1"
    ):
        raise ValueError(
            "LLM endpoint must use HTTPS, loopback HTTP, or private HTTP; "
            "set DENGCONG_ALLOW_HTTP=1 or allow HTTP explicitly"
        )
    return value, scheme


def endpoint_origin(endpoint: str) -> str | None:
    try:
        url = urlsplit(endpoint.strip())
        scheme = url.scheme.lower()
        if scheme not in {"http", "https"} or not url.hostname:
            return None
        port = url.port
    except ValueError:
        return None
    host = f"[{url.hostname.lower()}]" if ":" in url.hostname else url.hostname.lower()
    default_port = 443 if scheme == "https" else 80
    authority = host if port in (None, default_port) else f"{host}:{port}"
    return f"{scheme}://{authority}"


def is_deepseek_web_search_supported(endpoint: str, protocol: ModelProtocol) -> bool:
    if protocol != "openai":
        return False
    try:
        url = urlsplit(endpoint.strip())
    except ValueError:
        return False
    return url.scheme.lower() == "https" and url.netloc.lower() in {"api.deepseek.com", "api.deepseek.com:443"}


def validate_timeout(seconds: int | str) -> int:
    try:
        value = int(seconds)
    except (TypeError, ValueError):
        raise ValueError("Configure DENGCONG_LLM_READ_TIMEOUT_SECONDS as an integer from 10 to 240") from None
    if not 10 <= value <= 240:
        raise ValueError("Configure DENGCONG_LLM_READ_TIMEOUT_SECONDS as an integer from 10 to 240")
    return value


def validate_model_name(model: str) -> str:
    value = model.strip()
    if not value or len(value) > 160 or any(not ch.isprintable() for ch in value):
        raise ValueError("Configure a valid model ID (1-160 printable characters)")
    return value


def mask_api_key(key: str) -> str | None:
    stripped = key.strip()
    if not stripped:
        return None
    if len(stripped) >= 10:
        return f"{stripped[:3]}••••{stripped[-4:]}"
    return "已配置"


def _load_ui_settings() -> ModelSettings | None:
    path = config_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("Saved model configuration file is unreadable or invalid") from None
    if not isinstance(data, dict):
        raise ValueError("Saved model configuration file is invalid")
    protocol = _validate_protocol(str(data.get("protocol", "")))
    endpoint = str(data.get("endpoint", "")).strip()
    api_key = str(data.get("api_key", "")).strip()
    model = str(data.get("model", "")).strip()
    allow_http = bool(data.get("allow_http", False))
    timeout = validate_timeout(data.get("read_timeout_seconds", DEFAULT_READ_TIMEOUT_SECONDS))
    updated_at = data.get("updated_at") if isinstance(data.get("updated_at"), str) else None
    if not api_key:
        raise ValueError("Saved model configuration is missing an API key")
    validate_endpoint(endpoint, protocol, allow_http=allow_http)
    model = validate_model_name(model)
    return ModelSettings(
        source="ui", protocol=protocol, endpoint=endpoint, api_key=api_key, model=model,
        read_timeout_seconds=timeout, allow_http=allow_http, updated_at=updated_at,
    )


def load_effective_settings() -> ModelSettings:
    ui = _load_ui_settings()
    if ui is not None:
        return ui
    raw_protocol = os.getenv("DENGCONG_LLM_PROTOCOL", "openai").strip().lower() or "openai"
    protocol: ModelProtocol = raw_protocol if raw_protocol in REQUIRED_SUFFIX else "openai"  # type: ignore[assignment]
    endpoint = os.getenv("DENGCONG_LLM_URL", "").strip()
    api_key = os.getenv("DENGCONG_LLM_API_KEY", "").strip()
    model = os.getenv("DENGCONG_LLM_MODEL", "").strip()
    try:
        timeout = validate_timeout(os.getenv("DENGCONG_LLM_READ_TIMEOUT_SECONDS", str(DEFAULT_READ_TIMEOUT_SECONDS)))
    except ValueError:
        timeout = DEFAULT_READ_TIMEOUT_SECONDS
    allow_http = os.getenv("DENGCONG_ALLOW_HTTP") == "1"
    source = "env" if any((endpoint, api_key, model)) else "unconfigured"
    return ModelSettings(
        source=source, protocol=protocol, endpoint=endpoint, api_key=api_key, model=model,
        read_timeout_seconds=timeout, allow_http=allow_http, updated_at=None,
    )


def public_model_config() -> dict:
    model_context_enabled = flag("model_context")
    file_exists = config_path().is_file()
    try:
        settings = load_effective_settings()
    except ValueError:
        return {
            "source": "ui" if file_exists else "env",
            "config_file_exists": file_exists,
            "protocol": "openai",
            "endpoint": "",
            "scheme": None,
            "model": "",
            "api_key_configured": False,
            "api_key_hint": None,
            "read_timeout_seconds": DEFAULT_READ_TIMEOUT_SECONDS,
            "allow_http": False,
            "model_context_enabled": model_context_enabled,
            "web_search_supported": False,
            "updated_at": None,
            "status": "unavailable",
        }
    scheme = None
    status = "not_configured"
    if settings.source != "unconfigured":
        try:
            _, scheme = validate_endpoint(settings.endpoint, settings.protocol, allow_http=settings.allow_http)
            if settings.api_key and settings.model:
                status = "not_tested"
            else:
                status = "unavailable"
        except ValueError:
            try:
                parsed_scheme = urlsplit(settings.endpoint).scheme.lower()
                scheme = parsed_scheme if parsed_scheme in {"http", "https"} else None
            except ValueError:
                scheme = None
            status = "unavailable"
    return {
        "source": settings.source,
        "config_file_exists": file_exists,
        "protocol": settings.protocol,
        "endpoint": settings.endpoint,
        "scheme": scheme,
        "model": settings.model,
        "api_key_configured": bool(settings.api_key),
        "api_key_hint": mask_api_key(settings.api_key),
        "read_timeout_seconds": settings.read_timeout_seconds,
        "allow_http": settings.allow_http,
        "model_context_enabled": model_context_enabled,
        "web_search_supported": is_deepseek_web_search_supported(settings.endpoint, settings.protocol),
        "updated_at": settings.updated_at,
        "status": status,
    }


def save_ui_config(*, protocol: str, endpoint: str, model: str, api_key: str | None = None,
                   read_timeout_seconds: int = DEFAULT_READ_TIMEOUT_SECONDS,
                   allow_http: bool = False) -> dict:
    validated_protocol = _validate_protocol(protocol)
    validated_timeout = validate_timeout(read_timeout_seconds)
    validated_model = validate_model_name(model)
    validated_endpoint, scheme = validate_endpoint(endpoint, validated_protocol, allow_http=allow_http)
    key = (api_key or "").strip()
    if key and (len(key) > 512 or any(not ch.isprintable() or ch.isspace() for ch in key)):
        raise ValueError("Configure a valid API key without whitespace")
    if not key:
        existing = None
        try:
            existing = load_effective_settings()
        except ValueError:
            existing = None
        new_origin = endpoint_origin(validated_endpoint)
        old_origin = endpoint_origin(existing.endpoint) if existing and existing.endpoint else None
        if existing and existing.api_key and new_origin and new_origin == old_origin:
            key = existing.api_key
        else:
            raise ValueError("API key is required when configuring a new model endpoint")
    payload = {
        "protocol": validated_protocol,
        "endpoint": validated_endpoint,
        "model": validated_model,
        "api_key": key,
        "read_timeout_seconds": validated_timeout,
        "allow_http": scheme == "http" and allow_http,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.name == "private":
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    fd, tmp_name = tempfile.mkstemp(prefix=".llm-config-", suffix=".tmp", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return public_model_config()


def reset_ui_config() -> dict:
    path = config_path()
    path.unlink(missing_ok=True)
    return public_model_config()
