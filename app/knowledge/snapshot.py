"""File-backed configuration and atomic publication of locally searchable documents."""
import fcntl
import hashlib
import os
import tempfile
from contextlib import ExitStack, closing, contextmanager
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from time import monotonic
from uuid import uuid4

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.knowledge.config import (
    SourceBusy, SourceConfig, SourceError, credentials_problem, drop_github_token, github_proxy, github_proxy_view,
    local_root, public_github_access, repository, state_path, store_github_token,
)
from app.knowledge.documents import check_deadline, document_chunks, local_directory, local_files
from app.knowledge.github import GitHubSource
from app.knowledge.provider import KnowledgeChunk, KnowledgeUnavailable

SYNC_SECONDS = 24
GITHUB_SYNC_SECONDS = 120
DEFAULT_SOURCE = "default"
MAX_SOURCES = 8
MAX_SNAPSHOT_BYTES = 80 * 1024 * 1024


class ActiveSnapshot(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config: SourceConfig
    snapshot_id: str
    revision: str
    documents: int
    chunks: int
    synced_at: str


class SourceEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config: SourceConfig
    config_revision: str | None = None
    active: ActiveSnapshot | None = None
    error: str | None = None


class SourceState(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sources: dict[str, SourceEntry] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def read_single_source(cls, value):
        if isinstance(value, dict) and "config" in value and "sources" not in value:
            return {"sources": {DEFAULT_SOURCE: value} if value["config"] else {}}
        return value


def synced_at() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _repo_used(state: SourceState, repo: str) -> bool:
    return any(entry.config.kind == "github" and repository(entry.config.url) == repo for entry in state.sources.values())


def _atomic_write(path: Path, data: bytes) -> None:
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temp = Path(file.name)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _read_corpus(stream) -> tuple[KnowledgeChunk, ...]:
    return tuple(KnowledgeChunk.model_validate_json(line) for line in stream)


@lru_cache(maxsize=2)
def _cached_corpus(path: Path) -> tuple[KnowledgeChunk, ...]:
    with path.open("rb") as file:
        return _read_corpus(file)


class KnowledgeStore:
    def __init__(self, directory: Path | None = None, *, transport=None):
        self.directory = directory if directory is not None else state_path()
        self.state_file = self.directory / "state.json"
        self.transport = transport

    @contextmanager
    def _lock(self, name: str, *, nonblocking: bool = False):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(self.directory / name, os.O_CREAT | os.O_RDWR, 0o600)
        with os.fdopen(fd, "rb") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
            except BlockingIOError:
                raise SourceBusy("知识同步正在进行，请稍后查看。") from None
            yield

    def _state(self) -> SourceState:
        try:
            return SourceState.model_validate_json(self.state_file.read_bytes())
        except FileNotFoundError:
            return SourceState()
        except (OSError, ValidationError):
            raise KnowledgeUnavailable("知识源配置无法读取。") from None

    def _set_state(self, state: SourceState):
        # Single default sources retain the previous on-disk format during rollout.
        if set(state.sources) == {DEFAULT_SOURCE}:
            data = state.sources[DEFAULT_SOURCE].model_dump_json()
        else:
            data = state.model_dump_json()
        _atomic_write(self.state_file, data.encode())

    def active_sources(self) -> dict[str, ActiveSnapshot]:
        return {key: entry.active for key, entry in self._state().sources.items() if entry.active}

    def active(self) -> ActiveSnapshot | None:
        return next(iter(self.active_sources().values()), None)

    def _corpus_path(self, active: ActiveSnapshot) -> Path:
        if len(active.snapshot_id) != 32 or any(ch not in "0123456789abcdef" for ch in active.snapshot_id):
            raise KnowledgeUnavailable("知识快照版本无效。")
        return self.directory / f"documents-{active.snapshot_id}.jsonl"

    def status(self):
        state = self._state()
        syncing = False
        if self.directory.is_dir():
            try:
                with self._lock("sync.lock", nonblocking=True):
                    pass
            except SourceBusy:
                syncing = True
        sources = []
        for key, entry in state.sources.items():
            item = {"id": key, **entry.model_dump(exclude={"config_revision"}), "github_authenticated": False}
            if entry.config.kind == "github":
                access = public_github_access(repository(entry.config.url))
                item["github_authenticated"] = access["configured"]
                item["github_token"] = access
            sources.append(item)
        first = next((item for item in sources if item["id"] == DEFAULT_SOURCE), sources[0] if sources else {})
        return {
            "sources": sources,
            "config": first.get("config"), "active": first.get("active"), "error": first.get("error"),
            "github_authenticated": first.get("github_authenticated", False), "syncing": syncing,
            "local_available": bool(os.getenv("DENGCONG_KNOWLEDGE_LOCAL_ROOT", "").strip()),
            "github_proxy": github_proxy_view(),
            "credentials_error": credentials_problem(),
        }

    def save(self, config: SourceConfig, source_id: str = DEFAULT_SOURCE, *, add: bool = False,
             github_token: str = "", clear_github_token: bool = False):
        config = config.normalized()
        typed_token = github_token.strip()
        if config.kind != "github" and (typed_token or clear_github_token):
            raise SourceError("服务器目录不使用 GitHub 令牌。")
        if typed_token and clear_github_token:
            raise SourceError("不能同时填写新令牌并清除已保存令牌。")
        if config.kind == "local":
            with local_directory(config.directory):
                pass
        repo = repository(config.url) if config.kind == "github" else None
        with self._lock("state.lock"):
            state = self._state()
            if add and not state.sources:
                source_id = DEFAULT_SOURCE
            elif add:
                source_id = uuid4().hex
            existing = state.sources.get(source_id)
            if existing is None and not add and source_id != DEFAULT_SOURCE:
                raise SourceError("找不到此知识源，请刷新设置后重试。")
            if any(key != source_id and entry.config == config for key, entry in state.sources.items()):
                raise SourceError("此知识源已配置。")
            if existing is None and len(state.sources) >= MAX_SOURCES:
                raise SourceError(f"最多可配置 {MAX_SOURCES} 个知识源。")
            previous_repo = repository(existing.config.url) if existing and existing.config.kind == "github" else None
            if existing is None or config != existing.config:
                state.sources[source_id] = SourceEntry(
                    config=config, config_revision=uuid4().hex, active=existing.active if existing else None,
                )
                self._set_state(state)
            if repo and (typed_token or clear_github_token):
                store_github_token(repo, typed_token, clear=clear_github_token)
            if previous_repo and previous_repo != repo and not _repo_used(state, previous_repo):
                drop_github_token(previous_repo)
        return {**self.status(), "saved_source_id": source_id}

    def _clean_snapshots(self, state: SourceState):
        active_paths = {self._corpus_path(entry.active) for entry in state.sources.values() if entry.active}
        for path in self.directory.glob("documents-*.jsonl"):
            if path not in active_paths:
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass

    def remove(self, source_id: str):
        with self._lock("state.lock"):
            state = self._state()
            if source_id not in state.sources:
                raise SourceError("找不到此知识源。")
            removed = state.sources.pop(source_id)
            repo = repository(removed.config.url) if removed.config.kind == "github" else None
            if repo and not _repo_used(state, repo):
                drop_github_token(repo)
            self._set_state(state)
            self._clean_snapshots(state)
        return self.status()

    def _collect(self, config: SourceConfig, active: ActiveSnapshot | None, deadline: float):
        if config.kind == "local":
            identity = f"local:{local_root()}:{config.directory}"
            with closing(local_files(config.directory, deadline)) as files:
                count, chunks = document_chunks(files, identity, deadline)
            return None, count, chunks
        options = {
            "timeout": httpx.Timeout(10, connect=5), "follow_redirects": False, "trust_env": False,
            "limits": httpx.Limits(max_connections=12, max_keepalive_connections=12),
        }
        with ExitStack() as stack:
            client = stack.enter_context(httpx.Client(**options, transport=self.transport))
            proxy = github_proxy() if self.transport is None else None
            raw_client = stack.enter_context(httpx.Client(**options, proxy=proxy)) if proxy else client
            source = GitHubSource(client, config, deadline, raw_client=raw_client, batch_public=self.transport is None)
            revision, tree = source.revision()
            if active and config == active.config and revision == active.revision and self._corpus_path(active).is_file():
                return revision, None, None
            link = f"{config.url}/blob/{revision}"
            with closing(source.files(revision, tree)) as files:
                count, chunks = document_chunks(files, config.url, deadline, link=link)
            return revision, count, chunks

    def _publish(self, source_id: str, started: SourceEntry, deadline: float):
        config, active = started.config, started.active
        revision, count, chunks = self._collect(config, active, deadline)
        rows = None
        if chunks is None:
            new = active.model_copy(update={"synced_at": synced_at()})
        else:
            if not chunks and (active is None or config != active.config):
                raise SourceError("所选目录没有可检索的 UTF-8 Markdown 或文本文件。")
            rows = bytearray()
            for chunk in chunks:
                check_deadline(deadline)
                rows.extend(chunk.model_dump_json(exclude_none=True).encode())
                rows.append(10)
                if len(rows) > MAX_SNAPSHOT_BYTES:
                    raise SourceError("文本快照超过大小限制，请缩小文档范围。")
            new = ActiveSnapshot(
                config=config, snapshot_id=uuid4().hex, revision=revision or hashlib.sha256(rows).hexdigest(),
                documents=count, chunks=len(chunks), synced_at=synced_at(),
            )
            if active and config == active.config and active.revision == new.revision and self._corpus_path(active).is_file():
                new.snapshot_id = active.snapshot_id

        with self._lock("state.lock"):
            state = self._state()
            entry = state.sources.get(source_id)
            if entry is None or entry.config_revision != started.config_revision:
                raise SourceError("知识源设置已更新，请按新设置重新同步。")
            if rows is not None and (not active or new.snapshot_id != active.snapshot_id):
                _atomic_write(self._corpus_path(new), rows)
            entry.active, entry.error = new, None
            self._set_state(state)
            self._clean_snapshots(state)

    def sync(self, config: SourceConfig, source_id: str = DEFAULT_SOURCE):
        config = config.normalized()
        with self._lock("sync.lock", nonblocking=True):
            started = self._state().sources.get(source_id)
            if started is None or config != started.config:
                raise SourceError("知识源设置已更新，请保存当前设置后同步。")
            try:
                budget = GITHUB_SYNC_SECONDS if config.kind == "github" else SYNC_SECONDS
                self._publish(source_id, started, monotonic() + budget)
            except (SourceError, OSError, httpx.HTTPError) as error:
                message = str(error) if isinstance(error, SourceError) else "无法读取或同步知识源，请检查连接和文件权限。"
                with self._lock("state.lock"):
                    state = self._state()
                    entry = state.sources.get(source_id)
                    if entry and entry.config_revision == started.config_revision:
                        entry.error = message
                        self._set_state(state)
                raise SourceError(message) from None
        return self.status()

    def corpus(self, active: ActiveSnapshot, source_id: str = DEFAULT_SOURCE):
        try:
            try:
                return active, _cached_corpus(self._corpus_path(active))
            except FileNotFoundError:
                # The generation may have changed between reading state and opening the file.
                with self._lock("state.lock"):
                    active = self.active_sources().get(source_id)
                    if active is None:
                        raise KnowledgeUnavailable("知识源尚未同步。")
                    file = self._corpus_path(active).open("rb")
                with file:
                    return active, _read_corpus(file)
        except (OSError, ValidationError):
            raise KnowledgeUnavailable("知识快照无法读取，请重新同步。") from None

    def usable(self, active: ActiveSnapshot, source_id: str = DEFAULT_SOURCE) -> bool:
        if self._corpus_path(active).is_file():
            return True
        current = self.active_sources().get(source_id)
        return bool(current and self._corpus_path(current).is_file())
