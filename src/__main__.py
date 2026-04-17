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
from rich.console import Console
from rich.markdown import Markdown
from suse_agent.agent import build_agent, build_llm
from suse_agent.auth import obtain_access_token
from suse_agent.config import Settings
from suse_agent.mcp_client import build_mcp_client_config
from suse_agent.workflow import run_workflow

console = Console()


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="SUSE Multi-Linux Manager Agent",
    )
    parser.add_argument(
        "--auto",
        "-a",
        action="store_true",
        help="Run the autonomous patch-management workflow instead of "
        "the interactive chat",
    )
    return parser.parse_args()


async def _run(auto: bool) -> None:
    settings = Settings.load()

    # Step 1: Authenticate with Keycloak
    with console.status("[bold]Authenticating with Keycloak...[/bold]"):
        access_token = await obtain_access_token(
            settings.keycloak,
            settings.token_cache_dir,
        )
    console.print("[green]✓[/green] Authenticated\n")

    # Step 2: Connect to MCP server and discover tools
    with console.status("[bold]Connecting to MCP server...[/bold]"):
        mcp_config = build_mcp_client_config(settings.mcp, access_token)
        mcp_client = MultiServerMCPClient(mcp_config)
        tools = await mcp_client.get_tools()
    console.print(f"[green]✓[/green] Connected — {len(tools)} tools available\n")

    # Step 3: Build the LangGraph agent
    llm = build_llm(settings.oci)
    agent = build_agent(llm, tools)

    if auto:
        console.print()
        console.rule("[bold]SUSE Multi-Linux Manager Agent[/bold]")
        console.print()
        await run_workflow(agent, console=console)
        return

    # Step 4: Interactive chat loop
    console.rule("[bold]SUSE Multi-Linux Manager Agent[/bold]")
    console.print(
        "Type your questions below. Press Ctrl+C or type 'exit' to quit.\n",
        style="dim",
    )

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
            with console.status("[bold]Thinking...[/bold]"):
                result = await agent.ainvoke(
                    {"messages": [{"role": "user", "content": user_input}]},
                )
            ai_messages = [
                m for m in result["messages"] if m.type == "ai" and m.content
            ]
            if ai_messages:
                console.print()
                console.print(Markdown(ai_messages[-1].content))
                console.print()
            else:
                console.print("\n[dim](no response)[/dim]\n")
        except Exception as exc:
            console.print(f"\n[bold red]Error:[/bold red] {exc}\n")


def main() -> None:
    args = _parse_args()
    try:
        asyncio.run(_run(auto=args.auto))
    except KeyboardInterrupt:
        print("\nGoodbye.")
        sys.exit(0)


if __name__ == "__main__":
    main()
