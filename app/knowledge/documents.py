"""Bounded UTF-8 document readers and provenance-preserving chunking."""
import hashlib
import os
import re
import stat
from contextlib import ExitStack, contextmanager
from pathlib import PurePosixPath
from time import monotonic
from urllib.parse import quote

from app.knowledge.config import SourceError, allowed_name, local_root, relative_parts
from app.knowledge.provider import KnowledgeChunk

MAX_FILE_BYTES = 1024 * 1024
MAX_TEXT_BYTES = 32 * 1024 * 1024
MAX_DOCUMENTS = 2000
MAX_ENTRIES = 20_000
MAX_CHUNK = 1400
HEADLINE = re.compile(r"^ {0,3}#{1,6}[ \t]+")
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def check_deadline(deadline: float, message: str = "同步超时，请缩小文档范围后重试。") -> None:
    if monotonic() >= deadline:
        raise SourceError(message)


def text_document(path: str) -> bool:
    return PurePosixPath(path).suffix.lower() in {".md", ".markdown", ".txt"}


@contextmanager
def local_directory(directory: str):
    try:
        with ExitStack() as stack:
            folder = os.open(local_root(), DIR_FLAGS)
            stack.callback(os.close, folder)
            for part in relative_parts(directory):
                folder = os.open(part, DIR_FLAGS, dir_fd=folder)
                stack.callback(os.close, folder)
            yield folder
    except OSError:
        raise SourceError("目录不存在、不可读或同步时发生变化。") from None


def local_files(directory: str, deadline: float):
    entries = 0
    supported = unsupported = False

    def walk(folder: int, prefix: str, depth: int):
        nonlocal entries, supported, unsupported
        if depth > 24:
            raise SourceError("文档目录层级超过限制。")
        with os.scandir(folder) as children:
            for child in children:
                check_deadline(deadline)
                entries += 1
                if entries > MAX_ENTRIES:
                    raise SourceError("目录条目超过限制，请选择更小的子目录。")
                if not allowed_name(child.name):
                    continue
                path = f"{prefix}/{child.name}" if prefix else child.name
                if child.is_dir(follow_symlinks=False):
                    fd = os.open(child.name, DIR_FLAGS, dir_fd=folder)
                    try:
                        yield from walk(fd, path, depth + 1)
                    finally:
                        os.close(fd)
                elif child.is_file(follow_symlinks=False):
                    if not text_document(path):
                        unsupported = True
                        continue
                    fd = os.open(child.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
                    with os.fdopen(fd, "rb") as file:
                        info = os.fstat(file.fileno())
                        if stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
                            supported = True
                            yield path, file.read(MAX_FILE_BYTES + 1)

    with local_directory(directory) as folder:
        yield from walk(folder, "", 0)
    if unsupported and not supported:
        raise SourceError("所选目录包含文件，但没有支持的 Markdown 或文本格式。")


def content_hash(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sections(text: str, markdown: bool):
    heading = None
    lines = []
    start = 1
    fence = None
    for number, line in enumerate(text.splitlines(), 1):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})", line) if markdown else None
        if marker:
            token = marker.group(1)
            if fence is None:
                fence = token
            elif token.startswith(fence) and not line[marker.end():].strip():
                fence = None
        heading_match = HEADLINE.match(line) if markdown and not fence else None
        if heading_match or not line.strip():
            if lines:
                yield heading, start, lines
                lines = []
            if heading_match:
                title = line[heading_match.end():].strip()
                without_hashes = title.rstrip("#")
                if without_hashes.endswith((" ", "\t")):
                    title = without_hashes.rstrip()
                heading = title[:250] or None
            else:
                continue
        if not lines:
            start = number
        lines.append(line)
    if lines:
        yield heading, start, lines


def _fragments(lines: list[str], start: int):
    buffer = []
    size = 0
    for number, line in enumerate(lines, start):
        for offset in range(0, len(line), MAX_CHUNK):
            piece = line[offset:offset + MAX_CHUNK]
            if buffer and size + len(piece) + 1 > MAX_CHUNK:
                yield "\n".join(buffer), first, last
                buffer, size = [], 0
            if not buffer:
                first = number
            buffer.append(piece)
            size += len(piece) + 1
            last = number
    if buffer:
        yield "\n".join(buffer), first, last


def document_chunks(files, identity: str, deadline: float, *, link: str | None = None):
    chunks = []
    files_seen = set()
    total_bytes = 0
    documents = 0
    for path, data in files:
        check_deadline(deadline)
        if path in files_seen:
            raise SourceError("知识源包含重复的文档路径。")
        files_seen.add(path)
        total_bytes += len(data)
        if len(files_seen) > MAX_DOCUMENTS or total_bytes > MAX_TEXT_BYTES:
            raise SourceError("文档超过 2,000 篇或 32 MiB，请缩小同步范围。")
        if len(data) > MAX_FILE_BYTES:
            raise SourceError("有文档超过 1 MiB，请移出同步目录或拆分后重试。")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeError:
            raise SourceError("有文档无法按 UTF-8 读取。请转换编码后重试。") from None
        if "\0" in text:
            raise SourceError("有文档包含非文本内容。")
        if not text.strip():
            continue
        documents += 1
        version = content_hash(data)
        source_id = content_hash(f"{identity}\n{path}".encode("utf-8"))
        source_url = f"{link}/{quote(path, safe='/')}" if link else None
        for heading, start, lines in _sections(text, not path.lower().endswith(".txt")):
            for index, (body, first, last) in enumerate(_fragments(lines, start)):
                check_deadline(deadline)
                if len(chunks) >= 50_000:
                    raise SourceError("文档片段数超过限制，请缩小同步范围。")
                chunk_id = content_hash(f"{source_id}:{version}:{first}:{index}".encode())
                chunks.append(KnowledgeChunk(
                    text=body, filename=path, source_id=source_id, chunk_id=chunk_id,
                    document_version_id=version, heading=heading, line_start=first, line_end=last,
                    source_url=f"{source_url}#L{first}-L{last}" if source_url else None,
                ))
    chunks.sort(key=lambda chunk: (chunk.filename, chunk.line_start))
    return documents, chunks
