"""Publication failures shared by CLI, Web and managed readers."""


class PublicationError(ValueError):
    """Safe, actionable publication or managed cognition error."""


class PublicationConflict(PublicationError):
    """The requested transition conflicts with current state."""


class ReviewRequired(PublicationConflict):
    """Approval is missing or no longer binds the reviewed content."""


class SnapshotChanged(PublicationConflict):
    """The active reference moved while it was being verified."""


class RecoveryRequired(PublicationError):
    """The managed Git version and publication ledger need reconciliation."""


class PublicationNotFound(PublicationError):
    """The requested version or operation is not available."""


class PublicationUnavailable(PublicationError):
    """A transient dependency failure may be retried."""
