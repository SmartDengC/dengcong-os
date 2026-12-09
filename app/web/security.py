"""Loopback configuration, local session capabilities, and bounded rate limits."""
import hashlib
import hmac
import ipaddress
import os
import re
import secrets
import time
from collections import deque
from dataclasses import dataclass, field


class WebError(Exception):
    def __init__(self, status: int, code: str, message: str, *, retryable: bool = False):
        self.status, self.code, self.message, self.retryable = status, code, message, retryable


def forbidden() -> WebError:
    return WebError(403, "forbidden", "请求来源、权限或确认信息无效。")


@dataclass(frozen=True)
class WebConfig:
    host: str
    port: int
    token_hash: bytes = field(repr=False)
    session_seconds: int = 1800

    def __post_init__(self):
        if self.host not in {"127.0.0.1", "::1"} or not 1 <= self.port <= 65535:
            raise ValueError("Web requires a literal loopback bind and a valid port")
        if len(self.token_hash) != 32 or not 30 <= self.session_seconds <= 3600:
            raise ValueError("Invalid Web authentication configuration")

    @classmethod
    def from_env(cls):
        if os.getenv("DENGCONG_ENABLE_WEB") != "1":
            raise ValueError("Web is disabled; set DENGCONG_ENABLE_WEB=1")
        token = os.getenv("DENGCONG_WEB_ACCESS_TOKEN", "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token) or len(set(token)) < 16:
            raise ValueError("Configure a randomly generated URL-safe Web access token")
        try:
            port = int(os.getenv("DENGCONG_WEB_PORT", "8765"))
        except ValueError:
            raise ValueError("Invalid Web port") from None
        return cls(os.getenv("DENGCONG_WEB_HOST", "127.0.0.1"), port, hashlib.sha256(token.encode()).digest())

    @property
    def authority(self):
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"

    @property
    def origin(self):
        return f"http://{self.authority}"


SESSION = "dcos_session"
CHALLENGE = "dcos_challenge"


@dataclass(frozen=True)
class Ticket:
    csrf: str
    expires: float


class Security:
    def __init__(self, config: WebConfig, clock=time.monotonic):
        self.config = config
        self.clock = clock
        self.sessions: dict[str, Ticket] = {}
        self.challenges: dict[str, Ticket] = {}
        self.login_attempts = deque()
        self.model_attempts = deque()
        self.knowledge_attempts = deque()

    def _clean(self, items):
        now = self.clock()
        for key in [key for key, value in items.items() if value.expires <= now]:
            del items[key]

    def _issue(self, items, seconds, limit):
        self._clean(items)
        if len(items) >= limit:
            raise WebError(429, "rate_limited", "本地会话上限已达到，请稍后重试。", retryable=True)
        key = secrets.token_urlsafe(32)
        ticket = Ticket(secrets.token_urlsafe(32), self.clock() + seconds)
        items[key] = ticket
        return key, ticket

    def challenge(self):
        return self._issue(self.challenges, 90, 64)

    def _rate(self, attempts: deque, *, window: int, count: int):
        cutoff = self.clock() - window
        while attempts and attempts[0] <= cutoff:
            attempts.popleft()
        if len(attempts) >= count:
            raise WebError(429, "rate_limited", "请求过于频繁，请稍后重试。", retryable=True)
        attempts.append(self.clock())

    def login(self, request, token, challenge):
        self._rate(self.login_attempts, window=60, count=6)
        self._clean(self.challenges)
        entry = self.challenges.pop(challenge or "", None)
        if entry is None or not self.csrf(request, entry):
            raise forbidden()
        valid = hmac.compare_digest(hashlib.sha256(token.encode()).digest(), self.config.token_hash)
        if not valid:
            raise WebError(401, "invalid_credentials", "访问口令无效。")
        self.sessions.pop(request.cookies.get(SESSION, ""), None)
        return self._issue(self.sessions, self.config.session_seconds, 16)

    def get_session(self, key):
        self._clean(self.sessions)
        return self.sessions.get(key or "")

    def logout(self, key):
        self.sessions.pop(key or "", None)

    def csrf(self, request, ticket):
        signatures = request.headers.getlist("x-csrf-token")
        return (len(signatures) == 1 and signatures[0].isascii()
                and hmac.compare_digest(signatures[0], ticket.csrf))

    def validate_transport(self, request):
        authority = self.config.authority
        hosts = request.headers.getlist("host")
        if hosts != [authority]:
            raise WebError(400, "invalid_host", "仅允许配置的本地地址。")
        if request.client is not None:
            try:
                local = ipaddress.ip_address(request.client.host).is_loopback
            except ValueError:
                local = False
            if not local:
                raise forbidden()
        if request.headers.get("sec-fetch-site") == "cross-site":
            raise forbidden()
        origins = request.headers.getlist("origin")
        if origins and origins != [self.config.origin]:
            raise forbidden()
        if request.method not in {"GET", "HEAD", "POST"}:
            raise WebError(405, "method_not_allowed", "此方法不可用。")
        if request.method == "POST":
            if origins != [self.config.origin]:
                raise forbidden()
            types = request.headers.getlist("content-type")
            if len(types) != 1 or not re.fullmatch(r"application/json(?:;\s*charset=utf-8)?", types[0], re.I):
                raise WebError(415, "unsupported_media_type", "仅允许 JSON 请求。")
            if request.headers.getlist("content-encoding"):
                raise WebError(415, "unsupported_media_type", "不接受压缩请求体。")
            sizes = request.headers.getlist("content-length")
            if len(sizes) > 1 or sizes and not re.fullmatch(r"[0-9]{1,8}", sizes[0]):
                raise WebError(400, "invalid_body", "请求长度无效。")
            if sizes and int(sizes[0]) > 32768:
                raise WebError(413, "body_too_large", "请求体超过上限。")

    def model_call(self):
        self._rate(self.model_attempts, window=3600, count=30)

    def knowledge_call(self):
        self._rate(self.knowledge_attempts, window=60, count=20)
