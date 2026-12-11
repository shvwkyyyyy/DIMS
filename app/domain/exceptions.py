class DIMSException(Exception):
    """Base domain/application exception mapped to HTTP status codes."""

    status_code: int = 400

    def __init__(self, detail: str, status_code: int | None = None) -> None:
        self.detail = detail
        if status_code is not None:
            self.status_code = status_code
        super().__init__(detail)


class NotFoundError(DIMSException):
    status_code = 404


class ValidationError(DIMSException):
    status_code = 400


class ConflictError(DIMSException):
    status_code = 409


class UnauthorizedError(DIMSException):
    status_code = 401


class ForbiddenError(DIMSException):
    status_code = 403


class InsufficientStockError(DIMSException):
    status_code = 409


class IdempotencyConflictError(DIMSException):
    status_code = 409


class TransactionRetryExhaustedError(DIMSException):
    status_code = 503
