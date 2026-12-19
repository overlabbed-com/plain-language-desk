"""Typed service errors shared by HTTP and MCP layers."""

from __future__ import annotations

from typing import Any


class DeskError(Exception):
    """An error with a stable API code and HTTP status mapping."""

    def __init__(self, code: str, message: str, status_code: int = 500,
                 details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}


class UpstreamError(DeskError):
    def __init__(self, message: str = "The inference endpoint did not return a valid response.",
                 code: str = "upstream_error", details: dict[str, Any] | None = None):
        super().__init__(code, message, 502, details)


class DeadlineError(DeskError):
    def __init__(self, message: str = "The request exceeded its overall deadline."):
        super().__init__("deadline_exceeded", message, 504)


class ConfigError(DeskError):
    def __init__(self, code: str, message: str):
        super().__init__(code, message, 503)
