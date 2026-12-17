"""The tool registry: name, description, argument model and handler for each tool."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.data import Dataset
from app.policy import Caller
from app.store import Store


class Args(BaseModel):
    """Base for every tool's arguments: unknown keys, wrong types and blank strings are rejected."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


@dataclass(frozen=True)
class Context:
    store: Store
    ds: Dataset
    caller: Caller
    now: datetime


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args_model: type[Args]
    handler: Callable[[Context, Args], dict]
    is_action: bool = False

    def input_schema(self) -> dict:
        return _clean_schema(self.args_model.model_json_schema())


def _clean_schema(node):
    """Make pydantic's schema read cleanly: drop titles, collapse `X or null` to X."""
    if isinstance(node, dict):
        if "anyOf" in node:
            options = [o for o in node["anyOf"] if o.get("type") != "null"]
            if len(options) == 1:
                merged = {**{k: v for k, v in node.items() if k != "anyOf"}, **options[0]}
                return _clean_schema(merged)
        return {k: _clean_schema(v) for k, v in node.items() if k != "title" and not (k == "default" and v is None)}
    if isinstance(node, list):
        return [_clean_schema(v) for v in node]
    return node
