"""Autonomous patch-management workflow.

Sends pre-crafted prompts to the LangGraph agent so it drives the MCP
tool calls without manual intervention.  The only interactive step is
the confirmation gate before installing patches.
"""

from __future__ import annotations

from typing import Any

from rich.console import Console
from rich.markdown import Markdown

console = Console()

DISCOVERY_PROMPT = """\
Run the following steps and present the results:

1. **System inventory** -- Call list_systems, then call get_system_details for \
every system returned. Present a concise table with columns: \
System Name, ID, Installed OS, Hostname, CPU.

2. **Update check** -- Call check_all_systems_for_updates. For any system that \
has pending updates, call get_system_updates to retrieve the detailed patch \
list including advisory names, severity, CVE numbers, and affected packages.

3. **Summary** -- Print available updates grouped by system:
   - For patches with severity "important" or "critical": list each one in \
detail with advisory name, severity, CVE numbers, and affected packages.
   - For all other patches (moderate, low, etc.): just print a one-line count \
per system (e.g. "12 additional lower-severity patches").

IMPORTANT: Do NOT install or schedule any updates. Only report what you find.\
"""

INSTALL_PROMPT = (
    "The user has confirmed: go ahead and schedule the installation of all "
    "patches marked with severity 'important' or 'critical' on the affected "
    "systems.  Use schedule_pending_updates_to_system or "
    "schedule_specific_update as appropriate.  Report what was scheduled "
    "and on which systems."
)


async def run_workflow(agent: Any) -> None:
    """Execute the autonomous discover-and-patch workflow."""

    # ── Steps 1-3: discover systems, check updates, summarise ────────
    with console.status(
        "[bold]Discovering systems and checking for updates...[/bold]"
    ):
        result = await agent.ainvoke(
            {"messages": [{"role": "user", "content": DISCOVERY_PROMPT}]},
        )

    ai_messages = [m for m in result["messages"] if m.type == "ai" and m.content]
    if ai_messages:
        console.print()
        console.print(Markdown(ai_messages[-1].content))
        console.print()
    else:
        console.print("\n[dim](no response from agent)[/dim]\n")
        return

    # ── Step 4: ask user for confirmation ────────────────────────────
    console.rule()
    try:
        answer = input(
            "Install important/critical patches on affected systems? [y/N] "
        ).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print("\nAborted.")
        return

    if answer not in ("y", "yes"):
        console.print("[dim]Skipped -- no patches were scheduled.[/dim]")
        return

    # ── Step 5: install with full conversation context ───────────────
    messages = result["messages"] + [
        {"role": "user", "content": INSTALL_PROMPT},
    ]
    with console.status("[bold]Scheduling patch installations...[/bold]"):
        result = await agent.ainvoke({"messages": messages})

    ai_messages = [m for m in result["messages"] if m.type == "ai" and m.content]
    if ai_messages:
        console.print()
        console.print(Markdown(ai_messages[-1].content))
        console.print()
    else:
        console.print("\n[dim](no patches were scheduled)[/dim]\n")
