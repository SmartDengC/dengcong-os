"""Read only supported documents at a commit-pinned GitHub revision."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from time import sleep
from urllib.parse import quote

import httpx

from app.knowledge.config import SourceConfig, SourceError, github_token, relative_parts, repository
from app.knowledge.documents import MAX_DOCUMENTS, MAX_ENTRIES, MAX_FILE_BYTES, MAX_TEXT_BYTES, check_deadline, text_document
from app.knowledge.github_git import git_blobs

GIT_SHA = re.compile(r"[0-9a-f]{40}")
DOWNLOAD_WORKERS = 12


class GitHubSource:
    def __init__(self, client: httpx.Client, config: SourceConfig, deadline: float, *,
                 raw_client: httpx.Client | None = None, batch_public: bool = True):
        self.client = client
        self.raw_client = raw_client or client
        self.batch_public = batch_public
        self.repo = repository(config.url)
        self.config = config
        self.deadline = deadline
        self.base = f"https://api.github.com/repos/{self.repo}"
        self.headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        self.token = github_token(self.repo)
        if self.token:
            self.headers["Authorization"] = f"Bearer {self.token}"

    @staticmethod
    def _check_status(response: httpx.Response):
        if response.status_code in {403, 429}:
            raise SourceError("GitHub 拒绝请求或限制访问频率，请检查权限后重试。")
        if response.status_code in {401, 404}:
            raise SourceError("GitHub 仓库、分支或文档不可访问，请检查地址和读取权限。")
        if response.status_code != 200:
            raise SourceError("GitHub 下载失败，请稍后重试。")

    def _read(self, url: str, headers: dict, limit: int, phase: str, *, client=None) -> bytes:
        client = client or self.client
        timeout_message = f"GitHub {phase}超时，请检查网络或选择更小的文档目录后重试。"
        check_deadline(self.deadline, timeout_message)
        for delay in (0, 0.15, 0.45):
            if delay:
                sleep(delay)
            check_deadline(self.deadline, timeout_message)
            data = BytesIO()
            try:
                with client.stream("GET", url, headers=headers) as response:
                    if response.status_code in {502, 503, 504}:
                        continue
                    self._check_status(response)
                    for block in response.iter_bytes():
                        check_deadline(self.deadline, timeout_message)
                        if data.tell() + len(block) > limit:
                            raise SourceError(f"GitHub {phase}超过大小限制，请缩小文档范围。")
                        data.write(block)
                return data.getvalue()
            except httpx.TransportError:
                check_deadline(self.deadline, timeout_message)
        raise SourceError(f"GitHub {phase}失败，重试后仍无法完成，请检查网络。")

    def _api_json(self, path: str) -> dict:
        data = self._read(f"{self.base}{path}", self.headers, 8 * 1024 * 1024, "读取文档清单")
        try:
            result = json.loads(data)
            if isinstance(result, dict):
                return result
        except (UnicodeError, ValueError):
            pass
        raise SourceError("GitHub 返回了无法识别的仓库信息。")

    def revision(self) -> tuple[str, str]:
        branch = self.config.branch or self._api_json("").get("default_branch")
        if not isinstance(branch, str) or not branch:
            raise SourceError("无法确定 GitHub 仓库的默认分支。")
        result = self._api_json(f"/commits/{quote(branch, safe='')}")
        commit = result.get("commit")
        tree = commit.get("tree") if isinstance(commit, dict) else None
        tree_sha = tree.get("sha") if isinstance(tree, dict) else None
        revision = result.get("sha")
        if not all(isinstance(value, str) and GIT_SHA.fullmatch(value) for value in (revision, tree_sha)):
            raise SourceError("无法确定 GitHub 分支的提交版本或目录。")
        return revision, tree_sha

    def _tree(self, sha: str, *, recursive: bool = False) -> list:
        response = self._api_json(f"/git/trees/{sha}" + ("?recursive=1" if recursive else ""))
        entries = response.get("tree")
        if response.get("truncated") or not isinstance(entries, list) or len(entries) > MAX_ENTRIES:
            raise SourceError("GitHub 文档清单超过范围限制，请选择更小的文档子目录。")
        if any(not isinstance(entry, dict) for entry in entries):
            raise SourceError("GitHub 文档清单格式无效。")
        return entries

    def _documents(self, tree: str) -> list[tuple[str, str]]:
        selected = relative_parts(self.config.subdirectory)
        for part in selected:
            match = next((entry.get("sha") for entry in self._tree(tree)
                          if entry.get("type") == "tree" and entry.get("path") == part), None)
            if not isinstance(match, str) or not GIT_SHA.fullmatch(match):
                raise SourceError("GitHub 仓库中没有找到指定的文档子目录。")
            tree = match
        documents = []
        unsupported = False
        total_size = 0
        for entry in self._tree(tree, recursive=True):
            if entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}:
                continue
            name, sha, size = entry.get("path"), entry.get("sha"), entry.get("size")
            if not isinstance(name, str):
                raise SourceError("GitHub 文档清单格式无效。")
            try:
                parts = relative_parts(name)
            except SourceError:
                continue
            if not parts or not text_document(name):
                unsupported = True
                continue
            if not isinstance(sha, str) or not GIT_SHA.fullmatch(sha) or type(size) is not int or size < 0:
                raise SourceError("GitHub 文档清单格式无效。")
            if size > MAX_FILE_BYTES:
                raise SourceError("有 GitHub 文档超过 1 MiB，请缩小文档范围或拆分后重试。")
            total_size += size
            documents.append(("/".join((*selected, *parts)), sha))
            if len(documents) > MAX_DOCUMENTS or total_size > MAX_TEXT_BYTES:
                raise SourceError("GitHub 文档超过 2,000 篇或 32 MiB，请缩小同步范围。")
        if unsupported and not documents:
            raise SourceError("所选目录包含文件，但没有支持的 Markdown 或文本格式。")
        return sorted(documents)

    def files(self, revision: str, tree: str):
        documents = self._documents(tree)

        if not self.token and self.batch_public and documents:
            try:
                blobs = git_blobs(self.repo, sorted({sha for _, sha in documents}), self.deadline)
            except SourceError:
                # Some hosts lack Git or restrict fetching a set of blob IDs.
                check_deadline(self.deadline, "GitHub 下载文档超时，请选择更小的文档目录后重试。")
            else:
                for path, sha in documents:
                    yield path, blobs[sha]
                return

        def fetch(document):
            path, sha = document
            if self.token:
                url = f"{self.base}/git/blobs/{sha}"
                headers = {**self.headers, "Accept": "application/vnd.github.raw+json"}
                client = self.client
            else:
                url = f"https://raw.githubusercontent.com/{self.repo}/{revision}/{quote(path)}"
                headers = {}
                client = self.raw_client
            return path, self._read(url, headers, MAX_FILE_BYTES, "下载文档", client=client)

        with ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS) as workers:
            for start in range(0, len(documents), DOWNLOAD_WORKERS):
                yield from workers.map(fetch, documents[start:start + DOWNLOAD_WORKERS])
