"""Loopback transport, workbench sessions, and bounded rate limits."""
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


PUBLIC_ORIGIN = re.compile(
    r"https://(?P<host>\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(?::(?P<port>[0-9]{1,5}))?"
)
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
SESSION = "dcos_session"
CHALLENGE = "dcos_challenge"


def public_https_origin(value: str) -> str:
    error = "DENGCONG_WEB_PUBLIC_ORIGIN must be an HTTPS origin with a valid host and optional port"
    match = PUBLIC_ORIGIN.fullmatch(value)
    if match is None:
        raise ValueError(error)
    port = int(match["port"]) if match["port"] else 443
    if not 1 <= port <= 65535:
        raise ValueError(error)
    host = match["host"].lower()
    if host.startswith("["):
        try:
            host = f"[{ipaddress.IPv6Address(host[1:-1])}]"
        except ValueError:
            raise ValueError(error) from None
    else:
        name = host.removesuffix(".")
        try:
            host = str(ipaddress.IPv4Address(name))
        except ValueError:
            labels = name.split(".")
            # Browsers interpret numeric endings as IPv4, including legacy number formats.
            if (len(name) > 253 or any(not DNS_LABEL.fullmatch(label) for label in labels)
                    or re.fullmatch(r"[0-9]+|0x[0-9a-f]*", labels[-1])):
                raise ValueError(error) from None
    authority = host if port == 443 else f"{host}:{port}"
    return f"https://{authority}"


@dataclass(frozen=True)
class WebConfig:
    host: str
    port: int
    token_hash: bytes = field(repr=False)
    session_seconds: int = 1800
    governance_hash: bytes | None = field(default=None, repr=False)
    analysis_hourly_calls: int = 30
    access_mode: str = "local"
    public_origin: str = ""

    def __post_init__(self):
        if self.host not in {"127.0.0.1", "::1"} or not 1 <= self.port <= 65535:
            raise ValueError("Web requires a literal loopback bind and a valid port")
        if len(self.token_hash) != 32 or not 30 <= self.session_seconds <= 3600:
            raise ValueError("Invalid Web authentication configuration")
        if self.governance_hash is not None and (
            len(self.governance_hash) != 32 or hmac.compare_digest(self.governance_hash, self.token_hash)
        ):
            raise ValueError("Web governance requires an independent credential")
        if not 3 <= self.analysis_hourly_calls <= 300:
            raise ValueError("Invalid hourly Web analysis call limit")
        if self.access_mode not in {"local", "reverse_proxy"}:
            raise ValueError("DENGCONG_WEB_ACCESS_MODE must be local or reverse_proxy")
        if self.reverse_proxy:
            object.__setattr__(self, "public_origin", public_https_origin(self.public_origin))

    @classmethod
    def from_env(cls):
        if os.getenv("DENGCONG_ENABLE_WEB") != "1":
            raise ValueError("Web is disabled; set DENGCONG_ENABLE_WEB=1")
        token = os.getenv("DENGCONG_WEB_ACCESS_TOKEN", "")
        password = os.getenv("DENGCONG_WEB_ACCESS_PASSWORD", "")
        if token and password:
            raise ValueError("Set only one of DENGCONG_WEB_ACCESS_PASSWORD and DENGCONG_WEB_ACCESS_TOKEN")
        if password:
            # The login input's maxlength counts UTF-16 code units.
            if (not 8 <= len(password) <= 20 or not password.isprintable() or password != password.strip()
                    or len(password.encode("utf-16-le")) > 40):
                raise ValueError("Use a printable Web login password of 8–20 characters without outer whitespace")
        elif not re.fullmatch(r"[A-Za-z0-9_-]{43,128}", token) or len(set(token)) < 16:
            raise ValueError("Configure a randomly generated URL-safe Web access token")
        try:
            port = int(os.getenv("DENGCONG_WEB_PORT", "8765"))
            calls = int(os.getenv("DENGCONG_WEB_ANALYSIS_HOURLY_CALLS", "30"))
        except ValueError:
            raise ValueError("Invalid Web port or analysis limit") from None
        governance = None
        if os.getenv("DENGCONG_ENABLE_WEB_GOVERNANCE") == "1":
            credential = os.getenv("DENGCONG_WEB_GOVERNANCE_TOKEN", "")
            short_passphrase = 8 <= len(credential) <= 20 and credential.isprintable() and credential == credential.strip()
            long_token = re.fullmatch(r"[A-Za-z0-9_-]{43,128}", credential) and len(set(credential)) >= 16
            if not (short_passphrase or long_token):
                raise ValueError("Configure an independent Web governance passphrase (8–20 characters) or long token")
            governance = hashlib.sha256(credential.encode()).digest()
        return cls(os.getenv("DENGCONG_WEB_HOST", "127.0.0.1"), port,
                   hashlib.sha256((password or token).encode()).digest(),
                   governance_hash=governance, analysis_hourly_calls=calls,
                   access_mode=os.getenv("DENGCONG_WEB_ACCESS_MODE", "local"),
                   public_origin=os.getenv("DENGCONG_WEB_PUBLIC_ORIGIN", ""))

    @property
    def reverse_proxy(self):
        return self.access_mode == "reverse_proxy"

    @property
    def authority(self):
        if self.reverse_proxy:
            return self.public_origin.removeprefix("https://")
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"

    @property
    def origin(self):
        return self.public_origin if self.reverse_proxy else f"http://{self.authority}"

    @property
    def session_cookie(self):
        return f"__Secure-{SESSION}" if self.reverse_proxy else SESSION

    @property
    def challenge_cookie(self):
        return f"__Secure-{CHALLENGE}" if self.reverse_proxy else CHALLENGE


@dataclass(frozen=True)
class Ticket:
    csrf: str
    expires: float


@dataclass(frozen=True)
class Confirmation:
    session: str
    action: str
    target: str
    digest: str
    expires: float
    verified_at: float


class Security:
    def __init__(self, config: WebConfig, clock=time.monotonic):
        self.config = config
        self.clock = clock
        self.sessions: dict[str, Ticket] = {}
        self.challenges: dict[str, Ticket] = {}
        self.login_attempts = deque()
        self.model_attempts = deque()
        self.speech_attempts = deque()
        self.knowledge_attempts = deque()
        self.governance_attempts = deque()
        self.review_grants: dict[str, float] = {}
        self.confirmations: dict[str, Confirmation] = {}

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
        self.logout(request.cookies.get(self.config.session_cookie))
        return self._issue(self.sessions, self.config.session_seconds, 16)

    def get_session(self, key):
        self._clean(self.sessions)
        return self.sessions.get(key or "")

    def logout(self, key):
        self.sessions.pop(key or "", None)
        self.review_grants.pop(key or "", None)
        for token, entry in list(self.confirmations.items()):
            if entry.session == key:
                del self.confirmations[token]

    def require_governance(self):
        if self.config.governance_hash is None or os.getenv("DENGCONG_ENABLE_WEB_GOVERNANCE") != "1":
            raise forbidden()

    def verify_governance(self, session, credential, action, target, digest):
        self.require_governance()
        self._rate(self.governance_attempts, window=60, count=6)
        ticket = self.get_session(session)
        if ticket is None or not hmac.compare_digest(
            hashlib.sha256(credential.encode()).digest(), self.config.governance_hash,
        ):
            raise forbidden()
        now = self.clock()
        if action == "review":
            self.review_grants = {key: when for key, when in self.review_grants.items() if now - when < 300}
            self.review_grants[session] = now
            return {"verified": True, "expires_in": min(300, ticket.expires - now)}
        self._clean(self.confirmations)
        if len(self.confirmations) >= 64:
            raise WebError(429, "rate_limited", "未使用的确认已达到上限。", retryable=True)
        token = secrets.token_urlsafe(32)
        self.confirmations[token] = Confirmation(session, action, target, digest, min(ticket.expires, now + 120), now)
        return {"confirmation_token": token, "expires_in": min(120, ticket.expires - now)}

    def require_review(self, session):
        self.require_governance()
        when = self.review_grants.get(session)
        if when is None or self.clock() - when >= 300 or self.get_session(session) is None:
            raise WebError(403, "verification_required", "请先验证治理凭证。")
        return self.clock() - when

    def consume_confirmation(self, session, token, action, target, digest):
        self.require_governance()
        self._clean(self.confirmations)
        entry = self.confirmations.get(token)
        if (entry is None or self.get_session(session) is None
                or (entry.session, entry.action, entry.target, entry.digest) != (session, action, target, digest)):
            raise WebError(403, "verification_required", "确认已失效或与当前计划不符。")
        del self.confirmations[token]
        return self.clock() - entry.verified_at

    def csrf(self, request, ticket):
        signatures = request.headers.getlist("x-csrf-token")
        return (len(signatures) == 1 and signatures[0].isascii()
                and hmac.compare_digest(signatures[0], ticket.csrf))

    def validate_transport(self, request):
        if request.headers.getlist("host") != [self.config.authority]:
            raise WebError(400, "invalid_host", "仅允许配置的工作台地址。")
        if request.client is not None:
            try:
                local = ipaddress.ip_address(request.client.host).is_loopback
            except ValueError:
                local = False
            if not local:
                raise forbidden()
        elif self.config.reverse_proxy:
            raise forbidden()
        if self.config.reverse_proxy and request.headers.getlist("x-forwarded-proto") != ["https"]:
            raise forbidden()
        site = request.headers.getlist("sec-fetch-site")
        if len(site) > 1 or (site and "," in site[0]):
            raise forbidden()
        # External links may open only the public, static workbench shell.
        if site == ["cross-site"] and not (
            self.config.reverse_proxy
            and request.method == "GET"
            and request.url.path == "/"
            and request.headers.getlist("sec-fetch-mode") == ["navigate"]
            and request.headers.getlist("sec-fetch-dest") == ["document"]
        ):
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

    def speech_call(self):
        self._rate(self.speech_attempts, window=60, count=12)

    def knowledge_call(self):
        self._rate(self.knowledge_attempts, window=60, count=20)
