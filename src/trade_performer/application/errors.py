"""Typed errors shared by use cases (TIP Section 7). `message` is written for the user."""


class AppError(Exception):
    code = "ERROR"

    def __init__(self, message: str, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.code = code or type(self).code


class ImportRejected(AppError):
    code = "UNSUPPORTED_FORMAT"


class RepeatImport(AppError):
    code = "REPEAT_IMPORT"


class InvalidEntry(AppError):
    """Something that a person typed or chose cannot be used. The message says what to change."""
    code = "INVALID_ENTRY"


class NotFound(AppError):
    code = "NOT_FOUND"


class DatabaseUnavailable(AppError):
    code = "DATABASE_UNAVAILABLE"


class DataUnavailable(AppError):
    code = "DATA_UNAVAILABLE"

    def __init__(self, message: str, reasons: list[str] | None = None, code: str | None = None):
        super().__init__(message, code)
        self.reasons = reasons or []


class WrongSession(AppError):
    code = "WRONG_SESSION"


class FeatureDisabled(AppError):
    code = "FEATURE_DISABLED"


class MaintainerOnly(AppError):
    code = "MAINTAINER_ONLY"


class IndexProblem(AppError):
    code = "INDEX_UNAVAILABLE"


class LlmUnavailable(AppError):
    code = "LLM_UNAVAILABLE"


class BudgetReached(AppError):
    code = "BUDGET_REACHED"
