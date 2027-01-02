"""Knowledge source configuration and deployment-owned read boundaries."""
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_STATE = Path(__file__).resolve().parents[2] / "private" / "knowledge"
GITHUB_URL = re.compile(r"https://github\.com/([a-zA-Z0-9-]{1,39})/([a-zA-Z0-9_.-]{1,100})/?")
TOKEN_KEY = re.compile(r"^[a-z0-9-]{1,39}/[a-z0-9_.-]{1,100}$")
PRIVATE_FILENAMES = {"credentials", "credential", "secret", "secrets", "password", "passwords", "token", "tokens"}
UNREADABLE_CREDENTIALS = "已保存的知识库凭据无法读取，当前仍使用环境变量。"
PROXY_ERROR = "GitHub 代理须为 HTTP(S) 地址，或设为 direct 使用直连。"


class SourceError(ValueError):
    """A source or sync error with a message safe to show in the workbench."""


class SourceBusy(SourceError):
    pass


def state_path() -> Path:
    override = os.getenv("DENGCONG_KNOWLEDGE_STATE_DIR", "").strip()
    return Path(override) if override else DEFAULT_STATE


def allowed_name(name: str) -> bool:
    return (
        bool(name) and not name.startswith(".") and "\\" not in name
        and all(ch.isprintable() for ch in name)
        and Path(name.casefold()).stem not in PRIVATE_FILENAMES
    )


def relative_parts(path: str) -> tuple[str, ...]:
    parts = tuple(path.split("/")) if path else ()
    if any(not allowed_name(part) for part in parts):
        raise SourceError("请选择知识源范围内的普通子目录。")
    return parts


def local_root() -> Path:
    value = os.getenv("DENGCONG_KNOWLEDGE_LOCAL_ROOT", "").strip()
    if not value or not Path(value).is_absolute():
        raise SourceError("请先在部署配置中设置服务器知识目录。")
    try:
        root = Path(value).resolve(strict=True)
        cache = state_path().resolve()
        if root == Path(root.anchor) or root == Path.home().resolve() or cache.is_relative_to(root):
            raise SourceError("请使用独立的文档目录，与知识缓存和用户主目录分开。")
        if root.is_dir():
            return root
    except (OSError, RuntimeError):
        pass
    raise SourceError("服务器知识目录不存在或不可读。")


def repository(value: str) -> str:
    match = GITHUB_URL.fullmatch(value)
    if match:
        owner, repo = match.groups()
        repo = repo.removesuffix(".git")
        if repo and not repo.startswith("."):
            return f"{owner}/{repo}".lower()
    raise SourceError("请输入 https://github.com/所有者/仓库 格式的地址。")


class SourceConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True, frozen=True)
    kind: Literal["local", "github"]
    directory: str = Field("", max_length=1024)
    url: str = Field("", max_length=160)
    branch: str = Field("", max_length=250)
    subdirectory: str = Field("", max_length=500)

    @model_validator(mode="after")
    def validate_fields(self):
        if self.kind == "local":
            if self.url or self.branch or self.subdirectory:
                raise SourceError("服务器目录只需要填写目录路径。")
        else:
            if self.directory:
                raise SourceError("GitHub 知识源只需要填写仓库、分支和子目录。")
            repository(self.url)
            relative_parts(self.subdirectory)
            if self.branch and (
                any(not allowed_name(part) for part in self.branch.split("/"))
                or any(ch.isspace() or ch in "~^:?*[@" for ch in self.branch)
                or ".." in self.branch
            ):
                raise SourceError("请输入有效的 GitHub 分支。")
        return self

    def normalized(self):
        if self.kind == "github":
            return self.model_copy(update={"url": f"https://github.com/{repository(self.url)}"})
        root = local_root()
        path = Path(self.directory)
        if path.is_absolute():
            if not path.is_relative_to(root):
                raise SourceError("目录必须位于部署允许的服务器知识目录内。")
            path = path.relative_to(root)
        directory = "" if path == Path(".") else path.as_posix()
        relative_parts(directory)
        return self.model_copy(update={"directory": directory})


def credentials_path() -> Path:
    override = os.getenv("DENGCONG_KNOWLEDGE_CREDENTIALS_PATH", "").strip()
    return Path(override) if override else state_path() / "credentials.json"


def github_token(repo: str) -> str | None:
    return github_access(repo)["token"]


def github_access(repo: str) -> dict:
    key = repo.strip().lower()
    data, error = _read_credentials()
    if error is None and isinstance(data, dict):
        tokens = data.get("tokens")
        raw = tokens.get(key) if isinstance(tokens, dict) else None
        if isinstance(raw, str) and _valid_token(raw.strip()):
            token = raw.strip()
            return {"token": token, "source": "ui", "hint": _mask(token), "error": None}
    token = _env_github_token(key)
    if token:
        return {"token": token, "source": "env", "hint": _mask(token), "error": error}
    return {"token": None, "source": "unconfigured", "hint": None, "error": error}


def public_github_access(repo: str) -> dict:
    access = github_access(repo)
    return {"configured": access["token"] is not None, "source": access["source"], "hint": access["hint"]}


def credentials_problem() -> str | None:
    _data, error = _read_credentials()
    return error


def store_github_token(repo: str, token: str = "", *, clear: bool = False) -> None:
    key = repo.strip().lower()
    if not TOKEN_KEY.fullmatch(key):
        raise SourceError("请输入 https://github.com/所有者/仓库 格式的地址。")
    typed = token.strip()
    if clear and typed:
        raise SourceError("不能同时填写新令牌并清除已保存令牌。")
    if typed and not _valid_token(typed):
        raise SourceError("GitHub 令牌不能包含空白或不可打印字符。")
    if not typed and not clear:
        return

    def update(payload: dict) -> None:
        tokens = payload.setdefault("tokens", {})
        if clear:
            tokens.pop(key, None)
        else:
            tokens[key] = typed

    _mutate_credentials(update)


def drop_github_token(repo: str) -> None:
    store_github_token(repo, clear=True)


def save_github_proxy(choice: str, url: str = "") -> None:
    if choice not in {"env", "direct", "url"}:
        raise SourceError("请选择跟随环境变量、直连或指定 HTTP(S) 代理。")
    cleaned = _proxy_url(url) if choice == "url" else ""

    def update(payload: dict) -> None:
        if choice == "env":
            payload.pop("proxy", None)
        elif choice == "direct":
            payload["proxy"] = "direct"
        else:
            payload["proxy"] = cleaned

    _mutate_credentials(update)


def github_proxy() -> str | None:
    choice, url, error = _overlay_proxy()
    if error is None and choice == "direct":
        return None
    if error is None and choice == "url":
        return _proxy_url(url)
    return _env_proxy()


def github_proxy_view() -> dict:
    choice, url, error = _overlay_proxy()
    problem = error
    effective = None
    try:
        effective = github_proxy()
    except SourceError as exc:
        problem = str(exc)
    if error is None and choice == "direct":
        ui_choice, source, shown = "direct", "ui", ""
    elif error is None and choice == "url":
        ui_choice, source = "url", "ui"
        try:
            shown = _proxy_url(url)
        except SourceError as exc:
            problem = str(exc)
            shown = ""
    else:
        ui_choice, shown = "env", ""
        source = _env_proxy_source()
    return {
        "choice": ui_choice,
        "url": shown,
        "source": source,
        "effective": _display_proxy(effective),
        "error": problem,
    }


def _env_github_token(repo: str) -> str | None:
    filename = os.getenv("DENGCONG_KNOWLEDGE_GITHUB_TOKENS_FILE", "").strip()
    if filename:
        try:
            with Path(filename).open(encoding="utf-8") as file:
                if os.fstat(file.fileno()).st_mode & 0o077:
                    raise OSError
                tokens = json.load(file)
            token = tokens.get(repo) if isinstance(tokens, dict) else None
            if isinstance(token, str) and _valid_token(token.strip()):
                return token.strip()
        except (OSError, UnicodeError, ValueError):
            pass
    binding = os.getenv("DENGCONG_KNOWLEDGE_GITHUB_REPOSITORY", "").strip().lower()
    env = os.getenv("DENGCONG_KNOWLEDGE_GITHUB_TOKEN", "").strip()
    if binding == repo and _valid_token(env):
        return env
    return None


def _overlay_proxy() -> tuple[str, str, str | None]:
    data, error = _read_credentials()
    if error is not None or not isinstance(data, dict) or "proxy" not in data:
        return "absent", "", error
    raw = data.get("proxy")
    if raw == "direct":
        return "direct", "", None
    if isinstance(raw, str) and raw.strip():
        return "url", raw.strip(), None
    return "absent", "", None


def _env_proxy() -> str | None:
    explicit = os.getenv("DENGCONG_KNOWLEDGE_GITHUB_PROXY", "").strip()
    if explicit == "direct":
        return None
    value = (explicit or os.getenv("https_proxy") or os.getenv("HTTPS_PROXY", "")).strip()
    if not value:
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme in {"http", "https"} and parsed.hostname:
            return value
    except ValueError:
        pass
    if explicit:
        raise SourceError(PROXY_ERROR)
    return None


def _env_proxy_source() -> str:
    if os.getenv("DENGCONG_KNOWLEDGE_GITHUB_PROXY", "").strip():
        return "env"
    if (os.getenv("https_proxy") or os.getenv("HTTPS_PROXY") or "").strip():
        return "env"
    return "default"


def _proxy_url(value: str) -> str:
    text = value.strip()
    if not text or len(text) > 300 or any(ch.isspace() for ch in text):
        raise SourceError(PROXY_ERROR)
    parsed = urlsplit(text)
    if parsed.username or parsed.password:
        raise SourceError("GitHub 代理地址不要包含账号或密码。")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise SourceError(PROXY_ERROR)
    return text


def _display_proxy(value: str | None) -> str | None:
    if not value:
        return None
    parsed = urlsplit(value)
    if parsed.username or parsed.password:
        host = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
        return f"{parsed.scheme}://***@{host}{port}"
    return value


def _valid_token(token: str) -> bool:
    return bool(token) and len(token) <= 512 and all("!" <= ch <= "~" for ch in token)


def _mask(token: str) -> str:
    if len(token) >= 10:
        return f"{token[:3]}••••{token[-4:]}"
    return "已配置"


def _read_credentials() -> tuple[dict | None, str | None]:
    path = credentials_path()
    if not path.exists():
        return {}, None
    try:
        with path.open(encoding="utf-8") as file:
            if os.fstat(file.fileno()).st_mode & 0o077:
                return None, UNREADABLE_CREDENTIALS
            data = json.load(file)
    except (OSError, UnicodeError, ValueError):
        return None, UNREADABLE_CREDENTIALS
    if not isinstance(data, dict):
        return None, UNREADABLE_CREDENTIALS
    return data, None


def _clean_credentials(data: dict) -> dict:
    tokens_in = data.get("tokens")
    tokens = {}
    if isinstance(tokens_in, dict):
        for key, value in tokens_in.items():
            if isinstance(key, str) and TOKEN_KEY.fullmatch(key) and isinstance(value, str) and _valid_token(value.strip()):
                tokens[key] = value.strip()
    payload = {"tokens": tokens}
    proxy = data.get("proxy")
    if isinstance(proxy, str) and proxy.strip():
        payload["proxy"] = proxy.strip()
    return payload


def _compact(payload: dict) -> dict:
    compact = {}
    tokens = payload.get("tokens") or {}
    if tokens:
        compact["tokens"] = tokens
    proxy = payload.get("proxy")
    if isinstance(proxy, str) and proxy.strip():
        compact["proxy"] = proxy.strip()
    return compact


def _mutate_credentials(update) -> None:
    data, error = _read_credentials()
    if error:
        raise SourceError(UNREADABLE_CREDENTIALS)
    payload = _clean_credentials(data or {})
    before = _compact(payload)
    update(payload)
    after = _compact(_clean_credentials(payload))
    if before == after:
        return
    path = credentials_path()
    if not after:
        path.unlink(missing_ok=True)
        return
    _write_credentials(after)


def _write_credentials(payload: dict) -> None:
    path = credentials_path()
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".credentials-", suffix=".tmp", dir=path.parent)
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
