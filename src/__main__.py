"""CLI entry point for the SUSE Multi-Linux Manager agent.

Usage:
    uv run python -m suse_agent
    # or, after install:
    suse-agent
"""

from __future__ import annotations

import asyncio
import sys

from langchain_mcp_adapters.client import MultiServerMCPClient

from suse_agent.agent import build_agent, build_llm
from suse_agent.auth import obtain_access_token
from suse_agent.config import Settings
from suse_agent.mcp_client import build_mcp_client_config


async def _run() -> None:
    settings = Settings.load()

    # Step 1: Authenticate with Keycloak
    print("Authenticating with Keycloak...")
    access_token = await obtain_access_token(
        settings.keycloak,
        settings.token_cache_dir,
    )
    print("✓ Authenticated\n")

    # Step 2: Connect to MCP server and discover tools
    print("Connecting to MCP server...")
    mcp_config = build_mcp_client_config(settings.mcp, access_token)

    mcp_client = MultiServerMCPClient(mcp_config)
    tools = await mcp_client.get_tools()
    print(f"✓ Connected — {len(tools)} tools available\n")

    # Step 3: Build the LangGraph agent
    llm = build_llm(settings.oci)
    agent = build_agent(llm, tools)

    # Step 4: Interactive chat loop
    print("=" * 60)
    print("SUSE Multi-Linux Manager Agent")
    print("Type your questions below. Press Ctrl+C or type 'exit' to quit.")
    print("=" * 60)
    print()

    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye.")
            break

        if not user_input:
            continue
        if user_input.lower() in ("exit", "quit", "q"):
            print("Goodbye.")
            break

        try:
            result = await agent.ainvoke(
                {"messages": [{"role": "user", "content": user_input}]},
            )
            ai_messages = [
                m for m in result["messages"] if m.type == "ai" and m.content
            ]
            if ai_messages:
                print(f"\nAssistant: {ai_messages[-1].content}\n")
            else:
                print("\nAssistant: (no response)\n")
        except Exception as exc:
            print(f"\nError: {exc}\n")


def main() -> None:
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        print("\nGoodbye.")
        sys.exit(0)


if __name__ == "__main__":
    main()
