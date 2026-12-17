"""HTTP layer: three routes, and one dispatcher that every tool call goes through.

Order of checks for POST /tools/<name>, the same for every tool:
1. the body is a JSON object with caller_id, role and args   -> else invalid_request
2. the tool exists                                          -> else not_found
3. the caller exists as that role                           -> else forbidden
4. the role may call this tool                              -> else forbidden
5. args match the tool's schema                             -> else invalid_request
6. the handler, which asks app.policy before touching data
Every response is HTTP 200 with the {ok, data} / {ok, error} envelope.
"""

import json
import logging
import os
import time
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from app import clock, policy
from app.errors import ToolError, ok
from app.store import Store
from app.tools import REGISTRY, Context

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("ALCOVIA_DATA_DIR", ROOT / "data"))
LOG_PATH = Path(os.environ.get("ALCOVIA_ACTIONS_LOG", ROOT / "actions_log.jsonl"))

log = logging.getLogger("alcovia")


def create_app(data_dir: Path = DATA_DIR, log_path: Path = LOG_PATH) -> FastAPI:
    store = Store(data_dir, log_path)
    app = FastAPI(title="Alcovia assistant tools", version="0.1.0", docs_url=None, redoc_url=None)
    app.state.store = store

    @app.get("/tools")
    def list_tools() -> dict:
        return {
            "tools": [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema()}
                for t in REGISTRY.values()
            ]
        }

    @app.post("/reset")
    def reset() -> dict:
        store.reset()
        return ok({"reset": True})

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "now": clock.iso_ist(clock.now())}

    @app.post("/tools/{tool_name}")
    async def call_tool(tool_name: str, request: Request) -> JSONResponse:
        started = time.perf_counter()
        body = await request.body()
        try:
            envelope = dispatch(store, tool_name, body)
        except Exception:  # never let a stack trace or raw data reach the caller
            log.exception("unhandled error in %s", tool_name)
            envelope = ToolError("invalid_request", "The request could not be processed.").to_envelope()
        log.info(
            "tool=%s ok=%s code=%s ms=%.1f",
            tool_name,
            envelope["ok"],
            envelope.get("error", {}).get("code", "-"),
            (time.perf_counter() - started) * 1000,
        )
        return JSONResponse(envelope)

    return app


def dispatch(store: Store, tool_name: str, body: bytes) -> dict:
    try:
        with store.lock:
            return ok(_run(store, tool_name, body))
    except ToolError as err:
        return err.to_envelope()


def _run(store: Store, tool_name: str, body: bytes) -> dict:
    request = _parse_body(body)
    tool = REGISTRY.get(tool_name)
    if tool is None:
        raise ToolError("not_found", f"There is no tool called {tool_name!r}. GET /tools lists the tools.")
    caller = policy.resolve_caller(store.data, request["caller_id"], request["role"])
    policy.require_tool_role(caller, tool.name)
    try:
        args = tool.args_model.model_validate_json(json.dumps(request["args"]))
    except ValidationError as err:
        raise ToolError("invalid_request", describe_validation_error(err)) from None
    ctx = Context(store=store, ds=store.data, caller=caller, now=clock.now())
    return tool.handler(ctx, args)


def _parse_body(body: bytes) -> dict:
    try:
        payload = json.loads(body or b"null")
    except (ValueError, UnicodeDecodeError):
        raise ToolError("invalid_request", "The request body must be JSON.") from None
    if not isinstance(payload, dict):
        raise ToolError("invalid_request", "The request body must be a JSON object with caller_id, role and args.")
    caller_id, role, args = payload.get("caller_id"), payload.get("role"), payload.get("args", {})
    if not isinstance(caller_id, str) or not caller_id.strip():
        raise ToolError("invalid_request", "caller_id is required and must be a non-empty string.")
    if role not in policy.ROLES:
        raise ToolError("invalid_request", "role must be one of: teen, parent, coach.")
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise ToolError("invalid_request", "args must be a JSON object.")
    return {"caller_id": caller_id, "role": role, "args": args}


_MESSAGES = {
    "missing": "is required",
    "extra_forbidden": "is not an argument of this tool",
    "string_type": "must be a string",
    "string_too_short": "is too short",
    "string_too_long": "is too long",
    "literal_error": "must be one of: {expected}",
    "enum": "must be one of: {expected}",
    "json_invalid": "is not valid JSON",
}


def describe_validation_error(err: ValidationError) -> str:
    """Name the field and the rule it broke, never the value that was sent."""
    parts = []
    for e in err.errors(include_url=False, include_input=False):
        field = ".".join(str(p) for p in e["loc"]) or "args"
        field = "from" if field == "from_" else field
        template = _MESSAGES.get(e["type"])
        if template:
            text = template.format(**(e.get("ctx") or {}))
            if e["type"] == "string_too_short" and e.get("ctx", {}).get("min_length") == 1:
                text = "must not be empty"
            elif e["type"] in ("string_too_short", "string_too_long") and e.get("ctx"):
                limit = e["ctx"].get("min_length", e["ctx"].get("max_length"))
                text = f"{text} (limit {limit} characters)"
        elif e["type"] == "value_error":
            text = str(e.get("ctx", {}).get("error", "is not valid"))
        else:
            text = "has the wrong type or format"
        parts.append(f"{field}: {text}")
    return "Invalid arguments. " + "; ".join(parts) + "."


def run() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(create_app(), host=host, port=port)


if __name__ == "__main__":
    run()
