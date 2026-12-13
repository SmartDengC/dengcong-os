from dataclasses import dataclass

from app.context.models import Status

COGNITION_READ = "cognition:read"
OPTIONAL_SCOPES = frozenset({"memory:read", "knowledge:read", "evidence:full"})
KNOWN_SCOPES = OPTIONAL_SCOPES | {COGNITION_READ}


@dataclass(frozen=True)
class ClientPolicy:
    client_id: str
    scopes: frozenset[str] = frozenset({COGNITION_READ})

    def optional_status(self, source: str, requested: bool) -> Status:
        if not requested:
            return "skipped"
        return "ok" if f"{source}:read" in self.scopes else "unauthorized"


TRUSTED_STDIO = ClientPolicy("trusted-stdio", KNOWN_SCOPES)
