"""Thin MCP server exposing two read-only tools over the canonical financials.

Run:  python -m src.globalfs.mcp_server   (or wire into .mcp.json).

The two tools are pure wrappers around src.globalfs.query — there is NO
ingestion via MCP and no writes. The tool implementations are defined
unconditionally so they can be introspected (and unit-tested) without the
`mcp` SDK installed or a server running; the FastMCP registration only happens
when the SDK is importable.
"""
from __future__ import annotations

import pandas as pd

from src.globalfs import query

# The two read-only tools. Defined as plain functions first so tool_names()
# and the implementations are available even when the mcp SDK is absent.


def _records(df: pd.DataFrame) -> list[dict]:
    """DataFrame -> JSON-safe records.

    to_dict("records") preserves float NaN/pd.NA, which json.dumps emits as
    bare `NaN` — invalid JSON per RFC 8259, so strict MCP clients reject the
    whole response. Nearly every real entity has absent canonical fields, so
    sanitize: NA -> None, numpy scalars -> Python natives.
    """
    safe = df.astype(object).where(df.notna(), None)
    return [
        {k: (v.item() if hasattr(v, "item") else v) for k, v in rec.items()}
        for rec in safe.to_dict("records")
    ]


def get_financials(company: str, market: str, years=None) -> list[dict]:
    """Return one entity's canonical rows (match entity_id or name substring)."""
    return _records(query.get_financials(company, market, years))


def screen(filters: dict) -> list[dict]:
    """Filter the canonical table with the DSL {col__gte/lte/gt/lt: value}."""
    return _records(query.screen(filters))


_TOOLS = [get_financials, screen]


def tool_names() -> list[str]:
    """Names of the tools this server exposes (for introspection/tests)."""
    return [t.__name__ for t in _TOOLS]


def _build():
    """Construct the FastMCP server with the two tools registered."""
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("globalfs")
    for tool in _TOOLS:
        mcp.tool()(tool)
    return mcp


if __name__ == "__main__":
    try:
        _server = _build()
    except ImportError as exc:  # pragma: no cover - requires mcp SDK
        raise SystemExit(
            "mcp SDK not installed; add `mcp>=1.0` (environment.yml) to run "
            "the server."
        ) from exc
    _server.run()
