"""MCP client module.

Connects to the SUSE Multi-Linux Manager MCP server over Streamable HTTP
and exposes tools as LangChain-compatible tools via langchain-mcp-adapters.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

from langchain_mcp_adapters.client import MultiServerMCPClient
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from suse_agent.config import McpConfig


@asynccontextmanager
async def mcp_session(
    config: McpConfig,
    access_token: str,
) -> AsyncGenerator[ClientSession, None]:
    """Open a raw MCP session (for debugging / inspection)."""
    headers = {"Authorization": f"Bearer {access_token}"}

    async with streamablehttp_client(url=config.endpoint, headers=headers) as (
        read_stream,
        write_stream,
        _get_session_id,
    ):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            yield session


def build_mcp_client_config(
    config: McpConfig,
    access_token: str,
) -> dict[str, Any]:
    """Build the connection config dict for MultiServerMCPClient."""
    return {
        "suse-mlm": {
            "url": config.endpoint,
            "transport": "streamable_http",
            "headers": {"Authorization": f"Bearer {access_token}"},
        },
    }
