class AppError(Exception):
    """Base exception for all Night Watch API errors."""

    status_code: int = 400
    error_code: str = "INVALID_FIELD"

    def __init__(self, detail: str = ""):
        super().__init__(detail or self.error_code)


class BadRequestError(AppError):
    status_code = 400


class MalformedJsonError(BadRequestError):
    error_code = "MALFORMED_JSON"


class MissingFieldError(BadRequestError):
    error_code = "MISSING_FIELD"


class InvalidFieldError(BadRequestError):
    error_code = "INVALID_FIELD"


class UnknownTypeError(BadRequestError):
    error_code = "UNKNOWN_TYPE"


class UnknownSessionError(BadRequestError):
    error_code = "UNKNOWN_SESSION"


class UnknownAccountError(BadRequestError):
    error_code = "UNKNOWN_ACCOUNT"


class ConflictError(AppError):
    status_code = 409


class PayloadMismatchError(ConflictError):
    error_code = "PAYLOAD_MISMATCH"


class StaleSeqError(ConflictError):
    error_code = "STALE_SEQ"


class CompilationFailedError(AppError):
    status_code = 422
    error_code = "COMPILATION_FAILED"
