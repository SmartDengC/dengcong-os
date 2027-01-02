"""Workbench overlay for runtime flags and MiMo speech. Environment values remain the fallback."""
from __future__ import annotations

import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "private" / "runtime-settings.json"
FLAGS = (
    "model_context",
    "feedback",
    "evolution",
    "evaluation_model_calls",
)
FLAG_ENV = {
    "model_context": "DENGCONG_ENABLE_MODEL_CONTEXT",
    "feedback": "DENGCONG_ENABLE_FEEDBACK",
    "evolution": "DENGCONG_ENABLE_EVOLUTION",
    "evaluation_model_calls": "DENGCONG_ENABLE_EVALUATION_MODEL_CALLS",
}
VOICE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
DEFAULT_VOICE = "mimo_default"
UNREADABLE = "已保存的运行配置无法读取，当前仍使用环境变量。"


def settings_path() -> Path:
    override = os.getenv("DENGCONG_RUNTIME_SETTINGS_PATH", "").strip()
    return Path(override) if override else DEFAULT_PATH


def flag(name: str) -> bool:
    if name not in FLAG_ENV:
        raise KeyError(name)
    data, error = _read()
    flags = data.get("flags") if isinstance(data, dict) and not error else None
    if isinstance(flags, dict) and isinstance(flags.get(name), bool):
        return flags[name]
    return os.getenv(FLAG_ENV[name]) == "1"


def tts_settings() -> tuple[str, str]:
    """Return the effective MiMo API key and voice. The key may be empty."""
    data, error = _read()
    key, _source = _api_key(None if error else data)
    voice, _voice_source = _voice(None if error else data)
    return key, voice


def analysis_hourly_calls() -> int:
    """Return the live hourly analysis limit. A missing overlay field falls back to the environment."""
    data, error = _read()
    calls, _source = _hourly_calls(None if error else data)
    return calls


def public_view() -> dict:
    path = settings_path()
    exists = path.is_file()
    data, error = _read()
    usable = None if error else data
    flags = {}
    for name in FLAGS:
        enabled, source = _flag_value(usable, name)
        flags[name] = {"enabled": enabled, "source": source}
    key, key_source = _api_key(usable)
    voice, voice_source = _voice(usable)
    calls, calls_source = _hourly_calls(usable)
    updated_at = usable.get("updated_at") if isinstance(usable, dict) and isinstance(usable.get("updated_at"), str) else None
    return {
        "flags": flags,
        "tts": {
            "api_key_configured": bool(key),
            "api_key_hint": _mask(key),
            "api_key_source": key_source,
            "voice": voice,
            "voice_source": voice_source,
        },
        "analysis": {"hourly_calls": calls, "source": calls_source},
        "governance_enabled": _governance_enabled(),
        "config_file_exists": exists,
        "updated_at": updated_at,
        "error": error,
    }


def save_ui(*, flags: dict[str, bool], voice: str, api_key: str = "", clear_api_key: bool = False,
            hourly_calls: int) -> dict:
    selected = {name: flags[name] for name in FLAGS}
    if any(not isinstance(value, bool) for value in selected.values()):
        raise ValueError("Runtime flags must be booleans")
    if selected["evaluation_model_calls"] and not selected["model_context"]:
        raise ValueError("Evaluation model calls require model context")
    cleaned_voice = validate_voice(voice)
    typed_key = api_key.strip() if api_key else ""
    if clear_api_key and typed_key:
        raise ValueError("Cannot clear and replace the API key in one save")
    if typed_key and not _valid_key(typed_key):
        raise ValueError("Configure a valid API key without whitespace")
    calls = validate_hourly_calls(hourly_calls)
    current, _error = _read()
    stored_key, stored_source = _api_key(current if isinstance(current, dict) else None)
    if clear_api_key or stored_source != "ui":
        kept = ""
    else:
        kept = stored_key
    key = typed_key or ("" if clear_api_key else kept)
    payload = {
        "flags": selected,
        "tts": {"voice": cleaned_voice},
        "analysis": {"hourly_calls": calls},
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    if key:
        payload["tts"]["api_key"] = key
    _write(payload)
    return public_view()


def reset_ui() -> dict:
    settings_path().unlink(missing_ok=True)
    return public_view()


def validate_hourly_calls(value: int) -> int:
    if type(value) is not int or not 3 <= value <= 300:
        raise ValueError("Hourly analysis calls must be an integer from 3 to 300")
    return value


def validate_voice(voice: str) -> str:
    value = voice.strip() or DEFAULT_VOICE
    if not VOICE.fullmatch(value):
        raise ValueError("Configure a MiMo voice of 1–64 letters, digits, underscores, or hyphens")
    return value


def _hourly_calls(data: dict | None) -> tuple[int, str]:
    analysis = data.get("analysis") if isinstance(data, dict) else None
    if isinstance(analysis, dict):
        raw = analysis.get("hourly_calls")
        if type(raw) is int and 3 <= raw <= 300:
            return raw, "ui"
    raw = os.getenv("DENGCONG_WEB_ANALYSIS_HOURLY_CALLS", "").strip()
    if not raw:
        return 30, "default"
    try:
        value = int(raw)
    except ValueError:
        return 30, "default"
    if 3 <= value <= 300:
        return value, "env"
    return 30, "default"


def _flag_value(data: dict | None, name: str) -> tuple[bool, str]:
    flags = data.get("flags") if isinstance(data, dict) else None
    if isinstance(flags, dict) and isinstance(flags.get(name), bool):
        return flags[name], "ui"
    return os.getenv(FLAG_ENV[name]) == "1", "env"


def _api_key(data: dict | None) -> tuple[str, str]:
    tts = data.get("tts") if isinstance(data, dict) else None
    if isinstance(tts, dict) and "api_key" in tts:
        raw = tts.get("api_key")
        if isinstance(raw, str) and _valid_key(raw.strip()):
            return raw.strip(), "ui"
    env = os.getenv("DENGCONG_MIMO_TTS_API_KEY", "").strip()
    if _valid_key(env):
        return env, "env"
    return "", "unconfigured"


def _voice(data: dict | None) -> tuple[str, str]:
    tts = data.get("tts") if isinstance(data, dict) else None
    if isinstance(tts, dict) and isinstance(tts.get("voice"), str) and VOICE.fullmatch(tts["voice"].strip()):
        return tts["voice"].strip(), "ui"
    env = os.getenv("DENGCONG_MIMO_TTS_VOICE", "").strip()
    if VOICE.fullmatch(env):
        return env, "env"
    return DEFAULT_VOICE, "default"


def _valid_key(key: str) -> bool:
    return bool(key) and len(key) <= 512 and all(ch.isprintable() and not ch.isspace() for ch in key)


def _mask(key: str) -> str | None:
    if not key:
        return None
    if len(key) >= 10:
        return f"{key[:3]}••••{key[-4:]}"
    return "已配置"


def _governance_enabled() -> bool:
    return os.getenv("DENGCONG_ENABLE_WEB_GOVERNANCE") == "1"


def _read() -> tuple[dict | None, str | None]:
    path = settings_path()
    if not path.is_file():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None, UNREADABLE
    if not isinstance(data, dict):
        return None, UNREADABLE
    return data, None


def _write(payload: dict) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.name == "private":
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    fd, tmp_name = tempfile.mkstemp(prefix=".runtime-settings-", suffix=".tmp", dir=path.parent)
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
