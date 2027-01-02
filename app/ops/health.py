"""Read-only diagnostics. Provider constructors do not send requests."""
import os
from datetime import datetime, timezone

from sqlalchemy import inspect, select, func

from app.application import services as default_services
from app.cognition.publication import cognition_mode
from app.evaluation.models import Run
from app.knowledge.local import LocalKnowledgeProvider
from app.knowledge.provider import KnowledgeUnavailable
from app.knowledge.snapshot import KnowledgeStore
from app.runtime_settings import flag
from app.web.operations import SCHEMA_REVISION, WebOperation


def status(services=default_services) -> dict:
    overlay_flags = {"model_context", "feedback", "evolution", "evaluation_model_calls"}
    flags = {
        name: flag(name) if name in overlay_flags else os.getenv(f"DENGCONG_ENABLE_{name.upper()}") == "1"
        for name in (
            "web", "model_context", "feedback", "evolution", "publication", "skill_export",
            "evaluation", "evaluation_model_calls", "web_governance",
        )
    }
    checks = {}
    pending = None
    try:
        with services.engine_factory().connect() as connection:
            connection.exec_driver_sql("SELECT 1")
            tables = set(inspect(connection).get_table_names())
            checks["database"] = {"status": "ok", "dialect": connection.dialect.name}
            core = {"personal_memory", "decision_runs", "cognition_proposals", "cognition_review_events"}
            checks["core_schema"] = {"status": "ok" if core.issubset(tables) else "unavailable"}
            for key, table in (
                ("publication_schema", "cognition_schema_revision"),
                ("evaluation_schema", "evaluation_schema_revision"), ("web_schema", "web_schema_revision"),
            ):
                revision = connection.exec_driver_sql(f"SELECT MAX(revision) FROM {table}").scalar() if table in tables else None
                expected_revision = {"web_schema": SCHEMA_REVISION, "publication_schema": 2}.get(key, 1)
                checks[key] = {"status": "ok" if revision == expected_revision else "unavailable", "revision": revision}
            pending = {
                "evaluation": connection.scalar(select(func.count()).select_from(Run).where(
                    Run.status.in_(("prepared", "running")),
                )) if Run.__tablename__ in tables else None,
                "web": connection.scalar(select(func.count()).select_from(WebOperation).where(
                    WebOperation.state == "pending",
                )) if WebOperation.__tablename__ in tables else None,
            }
    except Exception:
        checks["database"] = {"status": "unavailable"}
        for name in ("core_schema", "publication_schema", "evaluation_schema", "web_schema"):
            checks[name] = {"status": "unavailable"}

    version = None
    try:
        if cognition_mode() == "managed":
            managed = services.publication_factory().doctor()
            checks["cognition"] = {"status": managed["status"]}
            if managed["status"] == "ok":
                version = {name: managed[name] for name in (
                    "source_mode", "version_id", "version_number", "git_commit", "content_sha256",
                )}
        else:
            version = services.get_cognition_version()
            checks["cognition"] = {"status": "ok"}
    except Exception:
        checks["cognition"] = {"status": "unavailable"}

    checks["model"] = {"status": "not_configured"}
    if flags["model_context"]:
        try:
            services.model_factory()
            checks["model"] = {"status": "not_tested"}
        except Exception:
            checks["model"] = {"status": "unavailable"}
    checks["knowledge"] = {"status": "not_configured"}
    try:
        store = KnowledgeStore()
        if store.active():
            provider = services.knowledge_factory()
            if isinstance(provider, LocalKnowledgeProvider):
                snapshots = provider.snapshots
                ready = [snapshot for source_id, snapshot in snapshots.items() if provider.store.usable(snapshot, source_id)]
                first = next(iter(snapshots.values()))
                checks["knowledge"] = {
                    "status": "ok" if len(ready) == len(snapshots) else "degraded" if ready else "unavailable",
                    "provider": "multiple" if len(snapshots) > 1 else first.config.kind,
                    "revision": first.revision if len(snapshots) == 1 else None,
                    "sources": len(snapshots), "documents": sum(snapshot.documents for snapshot in ready),
                }
            else:
                checks["knowledge"] = {"status": "not_tested", "provider": getattr(provider, "provider", "custom")}
    except (KnowledgeUnavailable, ValueError, OSError):
        checks["knowledge"] = {"status": "unavailable"}

    required = ["database", "core_schema", "web_schema", "evaluation_schema", "cognition"]
    if version and version["source_mode"] == "managed":
        required.append("publication_schema")
    ready = all(checks[name]["status"] == "ok" for name in required)
    return {
        "milestone": "V1.1", "observed_at": datetime.now(timezone.utc).isoformat(),
        "status": "ok" if ready and all(check["status"] == "ok" for check in checks.values()) else "degraded",
        "ready": ready, "version": version, "checks": checks, "capabilities": flags, "pending_operations": pending,
    }


def backup_manifest(services=default_services) -> dict:
    snapshot = status(services)
    pending = snapshot["pending_operations"]
    if (not snapshot["ready"] or not snapshot["version"] or snapshot["version"]["source_mode"] != "managed"
            or pending != {"evaluation": 0, "web": 0}):
        raise ValueError("Require managed cognition, an initialized database, and no unresolved writes")
    inventory = services.publication_factory().backup_inventory()
    if inventory["active_version_id"] != snapshot["version"]["version_id"]:
        raise ValueError("Cognition changed during backup")
    return {
        "format": 2, "inventory": inventory, "observed_at": snapshot["observed_at"],
        "version": {field: snapshot["version"][field] for field in ("version_id", "git_commit", "content_sha256")},
        "schema": {name: snapshot["checks"][name]["revision"]
                   for name in ("publication_schema", "evaluation_schema", "web_schema")},
    }
