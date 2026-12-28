"""Domain error hierarchy. Mapped to RFC 9457 problem+json at the API edge."""


class DomainError(Exception):
    code = "internal.error"
    status_hint = 500

    def __init__(self, detail: str = "") -> None:
        super().__init__(detail)
        self.detail = detail


class ConfigurationError(DomainError):
    code = "config.invalid"
    status_hint = 500


class MigrationGuardError(DomainError):
    """Raised when the migration target is not the approved database."""

    code = "migration.guard_failed"
    status_hint = 500


class NotFoundError(DomainError):
    code = "not_found"
    status_hint = 404


class PermissionRequiredError(DomainError):
    code = "permission.required"
    status_hint = 403


class StarterOnlyError(PermissionRequiredError):
    """The run acts with its starter's own account: no permission lets someone else take this step."""

    code = "run.starter_only"


class ConflictError(DomainError):
    code = "conflict"
    status_hint = 409


class DuplicateTitleError(ConflictError):
    """Another Knowledge document of the project already has this title."""

    code = "knowledge.duplicate_title"


class TooManyRequestsError(DomainError):
    code = "rate.limited"
    status_hint = 429

    def __init__(self, detail: str = "", retry_after: int = 1) -> None:
        super().__init__(detail)
        self.retry_after = retry_after


class PreconditionFailedError(DomainError):
    code = "precondition.failed"
    status_hint = 412


class ValidationFailedError(DomainError):
    code = "validation.failed"
    status_hint = 422


class PayloadTooLargeError(DomainError):
    code = "payload.too_large"
    status_hint = 413


class UnsupportedMediaTypeError(DomainError):
    code = "media_type.unsupported"
    status_hint = 415
