"""LangGraph ReAct agent for SUSE Multi-Linux Manager.

Uses ChatOpenAI with OCI GenAI (via oci-openai) and MCP tools
exposed through langchain-mcp-adapters.
"""

from __future__ import annotations

import httpx
from langchain.agents import create_agent
from langchain_core.tools import BaseTool
from langchain_openai import ChatOpenAI
from langgraph.graph.state import CompiledStateGraph
from oci_openai import OciUserPrincipalAuth
from suse_agent.config import OciConfig

SYSTEM_PROMPT = (
    "You are a helpful system administration assistant for SUSE Multi-Linux Manager. "
    "You help users manage their Linux infrastructure by querying and acting on "
    "systems managed by the Multi-Linux Manager server.\n\n"
    "When answering:\n"
    "- Be concise but thorough.\n"
    "- Always list system names and IDs when referencing managed systems.\n"
    "- Present system inventories as a compact table (name, ID, OS, hostname, CPU).\n"
    "- When reporting patches/updates, include advisory names, severity, CVE numbers, and affected packages.\n"
    "- List important/critical patches in detail; summarise lower-severity ones as a count.\n"
    "- Before performing any write action (installing updates, rebooting, etc.), "
    "clearly state what you intend to do and ask for confirmation.\n"
)


def build_llm(config: OciConfig) -> ChatOpenAI:
    """Create a ChatOpenAI instance backed by OCI GenAI."""
    auth = OciUserPrincipalAuth(profile_name=config.profile_name)
    headers = {"CompartmentId": config.compartment_id}
    return ChatOpenAI(
        model=config.model,
        api_key="OCI",  # type: ignore[arg-type]
        base_url=config.base_url,
        http_client=httpx.Client(auth=auth, headers=headers),
        http_async_client=httpx.AsyncClient(auth=auth, headers=headers),
    )


def build_agent(llm: ChatOpenAI, tools: list[BaseTool]) -> CompiledStateGraph:
    """Create a LangGraph ReAct agent with the given LLM and tools."""
    return create_agent(
        model=llm,
        tools=tools,
        system_prompt=SYSTEM_PROMPT,
    )
