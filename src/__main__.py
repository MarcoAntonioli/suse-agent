"""CLI entry point for the SUSE Multi-Linux Manager agent.

Usage:
    uv run python -m suse_agent            # interactive mode
    uv run python -m suse_agent --auto     # autonomous patch workflow
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from langchain_mcp_adapters.client import MultiServerMCPClient

from suse_agent.agent import build_agent, build_llm
from suse_agent.auth import obtain_access_token
from suse_agent.config import Settings
from suse_agent.mcp_client import build_mcp_client_config
from suse_agent.workflow import run_workflow


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="SUSE Multi-Linux Manager Agent",
    )
    parser.add_argument(
        "--auto", "-a",
        action="store_true",
        help="Run the autonomous patch-management workflow instead of "
             "the interactive chat",
    )
    return parser.parse_args()


async def _run(auto: bool) -> None:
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

    if auto:
        # Autonomous workflow: discover → summarise → confirm → install
        await run_workflow(agent)
        return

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
    args = _parse_args()
    try:
        asyncio.run(_run(auto=args.auto))
    except KeyboardInterrupt:
        print("\nGoodbye.")
        sys.exit(0)


if __name__ == "__main__":
    main()
