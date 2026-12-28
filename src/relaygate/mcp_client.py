"""Async stdio MCP client wrapper that exposes sanitized tool schemas and injects trusted caller identity."""

from __future__ import annotations

import copy
import json
import os
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import anyio
from mcp import ClientSession, types
from mcp.client.stdio import StdioServerParameters, stdio_client

TRUSTED_CALLER_FIELDS = frozenset({"caller_account_id", "caller_role"})
DEFAULT_TIMEOUT_SECONDS = 30.0
_ALLOWED_CHILD_ENV_KEYS = ("AUTO_CREDIT_CAP_USD", "RELAYGATE_DB_PATH", "RELAYGATE_AUTO_SEED")


def build_server_env(db_path: Path | None = None) -> dict[str, str]:
    """Build a minimal allowlisted env override so secrets (e.g. ANTHROPIC_API_KEY) never leak to MCP subprocess."""
    env: dict[str, str] = {}
    for key in _ALLOWED_CHILD_ENV_KEYS:
        val = os.getenv(key)
        if val is not None:
            env[key] = val
    if db_path is not None:
        env["RELAYGATE_DB_PATH"] = str(db_path)
    return env


def sanitize_tool_schema_for_llm(
    name: str,
    description: str | None,
    input_schema: dict[str, Any],
) -> tuple[dict[str, Any], set[str]]:
    """Strip trusted caller identity fields so the LLM cannot spoof caller_account_id/caller_role."""
    schema = copy.deepcopy(input_schema or {"type": "object", "properties": {}})
    props = schema.get("properties", {})
    injected_fields: set[str] = set()
    if isinstance(props, dict):
        for field in list(props.keys()):
            if field in TRUSTED_CALLER_FIELDS:
                injected_fields.add(field)
                props.pop(field, None)
    required = schema.get("required")
    if isinstance(required, list):
        schema["required"] = [f for f in required if f not in TRUSTED_CALLER_FIELDS]
    tool_def = {
        "name": name,
        "description": description or "",
        "input_schema": schema,
    }
    return tool_def, injected_fields


def _extract_call_result_text(result: Any) -> str:
    parts: list[str] = []
    for block in getattr(result, "content", []) or []:
        text = getattr(block, "text", None)
        if text:
            parts.append(str(text))
    if parts:
        return "\n".join(parts)
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        if isinstance(structured, dict) and set(structured.keys()) == {"result"} and isinstance(structured["result"], str):
            return structured["result"]
        return json.dumps(structured, allow_nan=False)
    return "{}"


class RelayGateMCPClient:
    """Thin wrapper over a live stdio ClientSession with server-side caller injection and timeouts."""

    def __init__(
        self,
        session: ClientSession,
        read_timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._session = session
        self._timeout = read_timeout_seconds
        self._initialized = False
        self._tool_injected_fields: dict[str, set[str]] = {}
        self.anthropic_tools: list[dict[str, Any]] = []

    async def initialize(self) -> None:
        with anyio.fail_after(self._timeout):
            await self._session.initialize()
            self.anthropic_tools = []
            self._tool_injected_fields = {}
            cursor: str | None = None
            seen_names: set[str] = set()
            for _ in range(20):
                params = types.PaginatedRequestParams(cursor=cursor) if cursor else None
                tools_result = await self._session.list_tools(params=params)
                for tool in tools_result.tools:
                    if tool.name in seen_names:
                        raise ValueError(f"Duplicate MCP tool name returned by server: {tool.name!r}")
                    seen_names.add(tool.name)
                    tool_def, injected = sanitize_tool_schema_for_llm(
                        name=tool.name,
                        description=tool.description,
                        input_schema=dict(tool.input_schema or {}),
                    )
                    self.anthropic_tools.append(tool_def)
                    self._tool_injected_fields[tool.name] = injected
                cursor = getattr(tools_result, "next_cursor", None)
                if not cursor:
                    break
        self._initialized = True

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        caller_account_id: str,
        caller_role: str,
    ) -> tuple[str, Any, bool]:
        """Execute an MCP tool while unconditionally overriding trusted caller fields."""
        if not self._initialized:
            raise RuntimeError("RelayGateMCPClient.initialize() must be called before call_tool().")
        if name not in self._tool_injected_fields:
            raise ValueError(f"Unknown or unlisted MCP tool: {name!r}")

        safe_args = {k: v for k, v in arguments.items() if k not in TRUSTED_CALLER_FIELDS}
        injected = self._tool_injected_fields[name]
        if "caller_account_id" in injected:
            safe_args["caller_account_id"] = caller_account_id
        if "caller_role" in injected:
            safe_args["caller_role"] = caller_role

        result = await self._session.call_tool(
            name,
            safe_args,
            read_timeout_seconds=self._timeout,
        )
        raw_text = _extract_call_result_text(result)
        is_error = bool(getattr(result, "is_error", False))
        try:
            parsed: Any = json.loads(raw_text)
        except json.JSONDecodeError:
            parsed = {"raw": raw_text}
        return raw_text, parsed, is_error


@asynccontextmanager
async def connect_relaygate_mcp(
    db_path: Path | None = None,
    read_timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> AsyncIterator[RelayGateMCPClient]:
    """Launch the unified RelayGate stdio MCP server as a subprocess and yield a ready client."""
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "relaygate.mcp_server"],
        env=build_server_env(db_path=db_path),
    )
    async with stdio_client(params) as (read_stream, write_stream):
        async with ClientSession(
            read_stream,
            write_stream,
            read_timeout_seconds=read_timeout_seconds,
        ) as session:
            client = RelayGateMCPClient(session, read_timeout_seconds=read_timeout_seconds)
            await client.initialize()
            yield client
