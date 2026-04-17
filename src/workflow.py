"""Autonomous patch-management workflow.

Sends pre-crafted prompts to the LangGraph agent so it drives the MCP
tool calls without manual intervention.  The only interactive step is
the confirmation gate before installing patches.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from langgraph.graph.state import CompiledStateGraph
from rich.console import Console
from rich.markdown import Markdown

INVENTORY_PROMPT = (
    "Call list_systems, then call get_system_details for every system returned. "
    "Present a concise table with columns: System Name, ID, Installed OS, "
    "Hostname, CPU."
)

UPDATES_PROMPT = (
    "Now check for available updates on all the systems listed above. "
    "Call check_all_systems_for_updates. For any system that has pending updates, "
    "call get_system_updates to retrieve the detailed patch list.\n"
    "\n"
    "Print a compact summary:\n"
    "- Start with a one-line total per system (e.g. 'server1: 25 pending patches').\n"
    "- Then list ONLY patches with severity 'critical' or 'important': show "
    "advisory name, severity, and affected packages. For CVEs, show only the "
    "first identifier and add '+N more' if there are additional ones "
    "(e.g. 'CVE-2026-1234 +3 more').\n"
    "- Show at most 5 advisories per system. If there are more, add a line like "
    "'... and 8 more important/critical advisories'.\n"
    "- Do NOT list moderate, low, or other patches individually -- just include "
    "them in the per-system total count.\n"
    "\n"
    "Keep the output short. Do NOT install or schedule any updates."
)

INSTALL_PROMPT = (
    "The user has confirmed: go ahead and schedule the installation of all "
    "patches marked with severity 'important' or 'critical' on the affected "
    "systems.  Use schedule_pending_updates_to_system or "
    "schedule_specific_update as appropriate.  Report what was scheduled "
    "and on which systems."
)


def _last_ai_content(result: dict[str, Any]) -> str | None:
    """Extract the content of the last AI message with text."""
    ai_messages = [m for m in result["messages"] if m.type == "ai" and m.content]
    return ai_messages[-1].content if ai_messages else None


def _default_confirm() -> bool:
    """Prompt the user for install confirmation via stdin."""
    try:
        answer = (
            input("Install important/critical patches on affected systems? [y/N] ")
            .strip()
            .lower()
        )
    except (EOFError, KeyboardInterrupt):
        print("\nAborted.")
        return False
    return answer in ("y", "yes")


async def run_workflow(
    agent: CompiledStateGraph,
    *,
    console: Console | None = None,
    confirm: Callable[[], bool] | None = None,
) -> None:
    """Execute the autonomous discover-and-patch workflow."""
    console = console or Console()
    confirm = confirm or _default_confirm

    # ── Step 1: system inventory ────────────────────────────────
    try:
        with console.status("[bold]Discovering managed systems...[/bold]"):
            result = await agent.ainvoke(
                {"messages": [{"role": "user", "content": INVENTORY_PROMPT}]},
            )
    except Exception as exc:
        console.print(f"\n[bold red]Error during inventory:[/bold red] {exc}\n")
        return

    content = _last_ai_content(result)
    if content:
        console.print()
        console.print(Markdown(content))
        console.print()
    else:
        console.print("\n[dim](no response from agent)[/dim]\n")
        return

    # ── Step 2: check for updates ───────────────────────────────
    messages = result["messages"] + [
        {"role": "user", "content": UPDATES_PROMPT},
    ]
    try:
        with console.status("[bold]Checking for available updates...[/bold]"):
            result = await agent.ainvoke({"messages": messages})
    except Exception as exc:
        console.print(f"\n[bold red]Error checking updates:[/bold red] {exc}\n")
        return

    content = _last_ai_content(result)
    if content:
        console.print()
        console.print(Markdown(content))
        console.print()
    else:
        console.print("\n[dim](no updates found)[/dim]\n")
        return

    # ── Step 3: ask user for confirmation ────────────────────────
    console.rule()
    if not confirm():
        console.print("[dim]Skipped -- no patches were scheduled.[/dim]")
        return

    # ── Step 4: install with full conversation context ─────────────
    messages = result["messages"] + [
        {"role": "user", "content": INSTALL_PROMPT},
    ]
    try:
        with console.status("[bold]Scheduling patch installations...[/bold]"):
            result = await agent.ainvoke({"messages": messages})
    except Exception as exc:
        console.print(f"\n[bold red]Error scheduling patches:[/bold red] {exc}\n")
        return

    content = _last_ai_content(result)
    if content:
        console.print()
        console.print(Markdown(content))
        console.print()
    else:
        console.print("\n[dim](no patches were scheduled)[/dim]\n")
