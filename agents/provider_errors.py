"""Classify SDK provider failures, independently of authorization to retry."""

import asyncio
import re

_API_ERROR_RE = re.compile(r"API Error:?\s*(\d{3})", re.IGNORECASE)
_RETRYABLE_STATUS = frozenset(
    {401, 403, 404, 408, 409, 425, 429, 500, 502, 503, 504, 529}
)
_PROVIDER_PHRASES = (
    "not a valid model",
    "invalid model",
    "model not found",
    "unknown model",
    "rate limit",
    "too many requests",
    "overloaded",
    "service unavailable",
)


def _provider_error_status(exc: BaseException) -> int | None:
    data = getattr(exc, "data", None)
    if isinstance(data, dict):
        for key in ("api_error_status", "status", "status_code", "code"):
            value = data.get(key)
            if isinstance(value, int) and 100 <= value <= 999:
                return value
    match = _API_ERROR_RE.search(str(exc))
    return int(match.group(1)) if match else None


def is_provider_error(exc: BaseException) -> bool:
    """True when ``exc`` looks like a provider/model failure worth one
    retry on the fallback session (auth, missing/invalid model,
    rate-limit, overload, upstream 5xx)."""
    if isinstance(exc, asyncio.CancelledError):
        return False
    text = str(exc).lower()
    status = _provider_error_status(exc)
    if status in _RETRYABLE_STATUS:
        return True
    if status == 400 and "model" in text:
        return True
    return any(phrase in text for phrase in _PROVIDER_PHRASES)
