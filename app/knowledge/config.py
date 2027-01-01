"""Knowledge source configuration and deployment-owned read boundaries."""
import json
import os
import re
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator

DEFAULT_STATE = Path(__file__).resolve().parents[2] / "private" / "knowledge"
GITHUB_URL = re.compile(r"https://github\.com/([a-zA-Z0-9-]{1,39})/([a-zA-Z0-9_.-]{1,100})/?")
PRIVATE_FILENAMES = {"credentials", "credential", "secret", "secrets", "password", "passwords", "token", "tokens"}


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


def github_token(repo: str) -> str | None:
    filename = os.getenv("DENGCONG_KNOWLEDGE_GITHUB_TOKENS_FILE", "").strip()
    if filename:
        try:
            with Path(filename).open() as file:
                if os.fstat(file.fileno()).st_mode & 0o077:
                    raise OSError
                tokens = json.load(file)
            token = tokens.get(repo) if isinstance(tokens, dict) else None
            if isinstance(token, str) and token.strip():
                return token.strip()
        except (OSError, ValueError):
            pass
    binding = os.getenv("DENGCONG_KNOWLEDGE_GITHUB_REPOSITORY", "").strip().lower()
    return (os.getenv("DENGCONG_KNOWLEDGE_GITHUB_TOKEN", "").strip() or None) if binding == repo else None


def github_proxy() -> str | None:
    explicit = os.getenv("DENGCONG_KNOWLEDGE_GITHUB_PROXY", "").strip()
    if explicit == "direct":
        return None
    value = explicit or os.getenv("https_proxy") or os.getenv("HTTPS_PROXY", "")
    if not value:
        return None
    try:
        parsed = urlsplit(value)
        if parsed.scheme in {"http", "https"} and parsed.hostname:
            return value
    except ValueError:
        pass
    if explicit:
        raise SourceError("GitHub 代理须为 HTTP(S) 地址，或设为 direct 使用直连。")
    return None
