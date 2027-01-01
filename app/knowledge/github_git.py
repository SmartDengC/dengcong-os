"""Batch-fetch identified public GitHub blobs without a persistent checkout."""
import os
import subprocess
import tempfile
from io import BytesIO
from time import monotonic

from app.knowledge.config import SourceError, github_proxy
from app.knowledge.documents import MAX_FILE_BYTES, MAX_TEXT_BYTES, check_deadline


def git_blobs(repo: str, ids: list[str], deadline: float) -> dict[str, bytes]:
    if not ids:
        return {}
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
    }
    proxy = github_proxy()
    if proxy:
        env["https_proxy"] = proxy
    with tempfile.TemporaryDirectory(prefix="dcos-github-") as directory:
        def git(*args, data=None):
            message = "GitHub 批量下载文档超时，请检查网络或选择更小的文档目录。"
            check_deadline(deadline, message)
            try:
                result = subprocess.run(
                    ["git", "-C", directory, "-c", "protocol.allow=never",
                     "-c", "protocol.https.allow=always", *args],
                    env=env, input=data, capture_output=True, timeout=max(0.1, deadline - monotonic()),
                    check=False,
                )
            except subprocess.TimeoutExpired:
                raise SourceError(message) from None
            except OSError:
                raise SourceError("本机 Git 不可用。") from None
            if result.returncode:
                raise SourceError("GitHub 批量下载文档失败。")
            return result.stdout

        git("init", "--bare", "--template=")
        git("fetch", "--no-tags", "--no-write-fetch-head", "--recurse-submodules=no",
            f"https://github.com/{repo}.git", *ids)
        response = git("cat-file", "--batch", data=("\n".join(ids) + "\n").encode("ascii"))
    if len(response) > MAX_TEXT_BYTES + 100 * len(ids):
        raise SourceError("GitHub 文档超过大小限制。")
    files = {}
    stream = BytesIO(response)
    for expected in ids:
        header = stream.readline(100).split()
        if len(header) != 3 or header[:2] != [expected.encode("ascii"), b"blob"] or not header[2].isdigit():
            raise SourceError("GitHub 返回了无效的文档对象。")
        size = int(header[2])
        if size > MAX_FILE_BYTES:
            raise SourceError("有 GitHub 文档超过 1 MiB。")
        data = stream.read(size)
        if len(data) != size or stream.read(1) != b"\n":
            raise SourceError("GitHub 返回了不完整的文档内容。")
        files[expected] = data
    return files
