"""The one error type every tool raises, and how it becomes the response envelope."""

from typing import Literal

ErrorCode = Literal["forbidden", "not_found", "invalid_request", "needs_clarification"]


class ToolError(Exception):
    """A refusal or failure that the calling model should read.

    `message` is written for the model and must never contain data the caller may not see.
    `suggested_tool` names the tool the model could reasonably call next; it is folded into
    the message so the wire format stays exactly as the brief defines it.
    """

    def __init__(self, code: ErrorCode, message: str, suggested_tool: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.suggested_tool = suggested_tool

    def to_envelope(self) -> dict:
        message = self.message
        if self.suggested_tool:
            message = f"{message} Suggested next tool: {self.suggested_tool}."
        return {"ok": False, "error": {"code": self.code, "message": message}}


def ok(data: dict) -> dict:
    return {"ok": True, "data": data}
