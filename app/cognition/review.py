"""Managed reviews share the publication lock, including the caller's audit writes."""
from contextlib import contextmanager
from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.cognition.publication import PublicationService
from app.cognition.errors import PublicationConflict
from app.evolution.store import EvolutionStore, ReviewAction


class StaleBaseline(PublicationConflict):
    """The version shown at confirmation is no longer active."""


@dataclass(frozen=True)
class ManagedReview:
    publication: PublicationService
    session: Session

    def record(self, store: EvolutionStore, target: str, action: ReviewAction, reason: str,
               digest: str, *, web_baseline_id: str | None = None) -> dict:
        baseline = self.publication._current(self.session)
        if web_baseline_id is not None and str(baseline.manifest.version_id) != web_baseline_id:
            raise StaleBaseline("Proposal baseline changed; reanalysis is required")
        return store.review(
            target, action, reason, current_cognition_hash=baseline.manifest.content_sha256,
            current_git_commit=baseline.commit, reviewed_digest=digest, session=self.session,
            web_owner=web_baseline_id is not None,
        )


@contextmanager
def managed_review(publication: PublicationService):
    with publication.store.lock() as connection, publication.store.tx(connection) as session:
        yield ManagedReview(publication, session)
