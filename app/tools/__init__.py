from app.tools import actions, reads
from app.tools.registry import Context, Tool

REGISTRY: dict[str, Tool] = {t.name: t for t in reads.TOOLS + actions.TOOLS}

__all__ = ["REGISTRY", "Context", "Tool"]
