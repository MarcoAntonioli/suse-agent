"""Tests for the autonomous patch-management workflow."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

from suse_agent.workflow import run_workflow


def _make_ai_message(content: str) -> MagicMock:
    """Create a mock AI message with the given content."""
    msg = MagicMock()
    msg.type = "ai"
    msg.content = content
    return msg


def _make_tool_message() -> MagicMock:
    """Create a mock tool message (should be filtered out)."""
    msg = MagicMock()
    msg.type = "tool"
    msg.content = "tool output"
    return msg


def _fake_agent(
    inventory_content: str = "System table here.",
    updates_content: str = "2 critical patches found.",
    install_content: str = "Patches scheduled.",
) -> AsyncMock:
    """Build a mock agent that returns canned responses for three calls."""
    agent = AsyncMock()

    inventory_result: dict[str, Any] = {
        "messages": [_make_tool_message(), _make_ai_message(inventory_content)],
    }
    updates_result: dict[str, Any] = {
        "messages": [_make_ai_message(updates_content)],
    }
    install_result: dict[str, Any] = {
        "messages": [_make_ai_message(install_content)],
    }
    agent.ainvoke = AsyncMock(
        side_effect=[inventory_result, updates_result, install_result],
    )
    return agent


async def test_workflow_confirmed() -> None:
    """User confirms → all 3 agent calls run (inventory, updates, install)."""
    agent = _fake_agent()
    console = MagicMock()

    await run_workflow(agent, console=console, confirm=lambda: True)

    assert agent.ainvoke.await_count == 3


async def test_workflow_declined() -> None:
    """User declines → install step is skipped, agent called twice (inventory + updates)."""
    agent = _fake_agent()
    console = MagicMock()

    await run_workflow(agent, console=console, confirm=lambda: False)

    assert agent.ainvoke.await_count == 2


async def test_workflow_no_inventory_response() -> None:
    """Agent returns no AI messages on inventory → exits early, no confirmation."""
    agent = AsyncMock()
    agent.ainvoke = AsyncMock(
        return_value={"messages": [_make_tool_message()]},
    )
    console = MagicMock()
    confirm_called = False

    def no_confirm() -> bool:
        nonlocal confirm_called
        confirm_called = True
        return True

    await run_workflow(agent, console=console, confirm=no_confirm)

    assert agent.ainvoke.await_count == 1
    assert not confirm_called


async def test_workflow_no_updates_response() -> None:
    """Agent returns no AI messages on updates step → exits before confirmation."""
    inventory_result: dict[str, Any] = {
        "messages": [_make_ai_message("System table.")],
    }
    empty_result: dict[str, Any] = {
        "messages": [_make_tool_message()],
    }
    agent = AsyncMock()
    agent.ainvoke = AsyncMock(side_effect=[inventory_result, empty_result])
    console = MagicMock()
    confirm_called = False

    def no_confirm() -> bool:
        nonlocal confirm_called
        confirm_called = True
        return True

    await run_workflow(agent, console=console, confirm=no_confirm)

    assert agent.ainvoke.await_count == 2
    assert not confirm_called


async def test_workflow_inventory_error() -> None:
    """Agent raises during inventory → error is printed, no crash."""
    agent = AsyncMock()
    agent.ainvoke = AsyncMock(side_effect=RuntimeError("connection lost"))
    console = MagicMock()

    await run_workflow(agent, console=console, confirm=lambda: True)

    agent.ainvoke.assert_awaited_once()
    error_calls = [c for c in console.print.call_args_list if "Error" in str(c)]
    assert len(error_calls) > 0


async def test_workflow_updates_error() -> None:
    """Agent raises during updates check → error is printed, no crash."""
    inventory_result: dict[str, Any] = {
        "messages": [_make_ai_message("System table.")],
    }
    agent = AsyncMock()
    agent.ainvoke = AsyncMock(
        side_effect=[inventory_result, RuntimeError("timeout")],
    )
    console = MagicMock()

    await run_workflow(agent, console=console, confirm=lambda: True)

    assert agent.ainvoke.await_count == 2
    error_calls = [c for c in console.print.call_args_list if "Error" in str(c)]
    assert len(error_calls) > 0


async def test_workflow_install_error() -> None:
    """Agent raises during install → error is printed, no crash."""
    inventory_result: dict[str, Any] = {
        "messages": [_make_ai_message("System table.")],
    }
    updates_result: dict[str, Any] = {
        "messages": [_make_ai_message("2 critical patches.")],
    }
    agent = AsyncMock()
    agent.ainvoke = AsyncMock(
        side_effect=[inventory_result, updates_result, RuntimeError("timeout")],
    )
    console = MagicMock()

    await run_workflow(agent, console=console, confirm=lambda: True)

    assert agent.ainvoke.await_count == 3
    error_calls = [c for c in console.print.call_args_list if "Error" in str(c)]
    assert len(error_calls) > 0
