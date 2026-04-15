# SUSE Multi-Linux Manager Agent

An AI-powered CLI agent that lets you manage Linux infrastructure through natural language, built on top of [SUSE Multi-Linux Manager](https://www.suse.com/products/multi-linux-manager/) and its [MCP server](https://github.com/uyuni-project/mcp-server-uyuni).

## What This Project Does

SUSE provides a **Multi-Linux Manager** product that manages fleets of Linux systems (SUSE, RHEL, Oracle Linux, Ubuntu) — handling patching, updates, reboots, and inventory. They also provide an **MCP server** (Model Context Protocol) that exposes the Manager's capabilities as machine-callable tools.

This project is the **agent client** that sits between a human operator and the MCP server. You type a question in plain English (e.g. "Which systems need security patches?"), and the agent:

1. Sends your question to an LLM (hosted on OCI GenAI)
2. The LLM decides which MCP tools to call (e.g. `check_all_systems_for_updates`)
3. The agent executes those tool calls against the MCP server
4. The MCP server queries the Multi-Linux Manager and returns results
5. The LLM reads the results and either calls more tools or formulates a human-readable answer
6. You see the final answer in your terminal

This replaces navigating the Manager's web UI or writing API scripts — you just ask.

## How It Answers the Customer Request

The customer (SUSE) provided:

| What they gave us | How we use it |
|---|---|
| **MCP endpoint URL** | Our agent connects to it over Streamable HTTP to call tools |
| **Keycloak IdP URLs** | Our agent authenticates via OAuth2 (DCR + Authorization Code + PKCE) to get a Bearer token |
| **Username / password** | Used to log in to Keycloak during the OAuth2 browser flow |
| **Required scopes** (`mcp:read`, `mcp:write`, `offline_access`) | Requested during OAuth2 authorization to get the right permissions |
| **Example prompts** | Validated against the 24 tools the MCP server exposes (see below) |

The customer's example prompts map to MCP tools like this:

| Example prompt | MCP tools the agent would call |
|---|---|
| "List all systems we are managing" | `list_systems` |
| "Print details about these systems including OS" | `get_system_details` (once per system) |
| "Any patches available? Print details." | `check_all_systems_for_updates` or `get_system_updates` per system |
| "Which patches are important security updates?" | The LLM filters the patch data by severity from the previous results |
| "Install important updates and schedule reboots" | `schedule_pending_updates_to_system` + `schedule_system_reboot` per system |

## Architecture

```
┌────────────┐     ┌──────────────────────────────────────┐     ┌─────────────┐
│            │     │          This Agent                   │     │             │
│   You      │────▶│                                      │     │  Keycloak   │
│  (terminal)│     │  __main__.py  ── orchestrates ──▶    │◀───▶│  (OAuth2)   │
│            │◀────│                                      │     │             │
└────────────┘     │  agent.py                            │     └─────────────┘
                   │    ├─ ChatOpenAI (OCI GenAI)         │
                   │    └─ LangGraph ReAct loop           │     ┌─────────────┐
                   │         │                            │     │  OCI GenAI  │
                   │         │ tool calls                 │◀───▶│  (LLM)      │
                   │         ▼                            │     └─────────────┘
                   │  mcp_client.py                       │
                   │    └─ MultiServerMCPClient           │     ┌─────────────┐
                   │         │                            │     │ SUSE MCP    │
                   │         │ Streamable HTTP + Bearer   │────▶│ Server      │
                   │         │                            │     │  (24 tools) │
                   └──────────────────────────────────────┘     └──────┬──────┘
                                                                       │
                                                                       │ JSON/HTTP API
                                                                       ▼
                                                                ┌─────────────┐
                                                                │ Multi-Linux │
                                                                │ Manager     │
                                                                │ Server      │
                                                                └──────┬──────┘
                                                                       │
                                                          ┌────────────┼────────────┐
                                                          ▼            ▼            ▼
                                                       SUSE LE     RHEL      Oracle Linux
                                                                   Ubuntu     ...
```

## How the MCP Is Called and Used

### What is MCP?

MCP (Model Context Protocol) is a standard protocol that lets LLMs call external tools. The SUSE MCP server wraps the Multi-Linux Manager's API into 24 callable tools with defined input schemas. The agent doesn't need to know the Manager's API — it just calls MCP tools by name.

### Connection flow

The MCP connection happens in `mcp_client.py` and `__main__.py`:

1. **`build_mcp_client_config()`** in `mcp_client.py` creates a config dict specifying:
   - The MCP server URL
   - Transport type: `streamable_http` (HTTP POST with optional SSE streaming)
   - Authorization header: `Bearer <access_token>` (obtained from Keycloak)

2. **`MultiServerMCPClient`** (from `langchain-mcp-adapters`) is initialized with that config. On entering the async context (`async with`), it:
   - Opens a Streamable HTTP connection to the MCP server
   - Sends an MCP `initialize` request to negotiate protocol version and capabilities
   - Calls `tools/list` to discover all 24 available tools and their input schemas

3. **`mcp_client.get_tools()`** returns the 24 MCP tools converted into LangChain `BaseTool` objects. Each tool knows its name, description, and parameter schema.

### How tools are called during a conversation

When you send a message, here's the exact sequence:

```
You: "List all managed systems"
      │
      ▼
__main__.py: agent.ainvoke({"messages": [{"role": "user", "content": "List all managed systems"}]})
      │
      ▼
agent.py (LangGraph ReAct loop):
      │
      ├─ Step 1: LLM receives your message + system prompt + list of 24 tool schemas
      │           LLM responds with: tool_call(name="list_systems", args={})
      │
      ├─ Step 2: LangGraph sees the tool_call, routes to the tool node
      │           The tool node calls MultiServerMCPClient which sends:
      │              POST https://.../mcp
      │              Body: {"jsonrpc": "2.0", "method": "tools/call",
      │                     "params": {"name": "list_systems", "arguments": {}}}
      │              Headers: Authorization: Bearer <token>
      │
      │           MCP server queries the Multi-Linux Manager API,
      │           returns: [{"name": "server1", "id": 1001}, ...]
      │
      ├─ Step 3: Tool result is added to message history
      │           LLM receives the tool result
      │           LLM decides: enough info → generate final answer
      │              (or: need more info → call another tool → repeat)
      │
      └─ Final: LLM returns a human-readable answer
                "Here are the 3 managed systems: ..."
```

The LLM can chain multiple tool calls. For example, "Print details about all systems" would cause the LLM to:
1. Call `list_systems` → gets system IDs
2. Call `get_system_details(system_identifier=1001)` → details for system 1
3. Call `get_system_details(system_identifier=1002)` → details for system 2
4. Call `get_system_details(system_identifier=1003)` → details for system 3
5. Combine all results into a formatted answer

The LLM decides which tools to call and in what order — that's the "agentic" part.

### Available MCP tools (24 total)

| Tool | What it does |
|------|-------------|
| `list_systems` | Lists all active managed systems (names and IDs) |
| `get_system_details` | Gets details of a system (OS, IPs, CPU, last boot, etc.) |
| `get_system_event_history` | Gets event/action history for a system |
| `get_system_event_details` | Gets details of a specific event |
| `find_systems_by_name` | Finds systems matching a hostname |
| `find_systems_by_ip` | Finds systems matching an IP address |
| `get_system_updates` | Checks pending updates for a system |
| `check_all_systems_for_updates` | Checks all systems for pending updates |
| `schedule_pending_updates_to_system` | Schedules all pending updates for a system |
| `schedule_specific_update` | Schedules a specific patch/erratum |
| `add_system` | Bootstraps and registers a new system |
| `remove_system` | Removes a system from management |
| `list_systems_needing_update_for_cve` | Finds systems affected by a CVE |
| `list_systems_needing_reboot` | Lists systems that need a reboot |
| `schedule_system_reboot` | Schedules a reboot |
| `list_all_scheduled_actions` | Lists scheduled/in-progress/completed actions |
| `cancel_action` | Cancels a scheduled action |
| `list_activation_keys` | Lists activation keys for bootstrapping |
| `get_unscheduled_errata` | Lists applicable unscheduled patches |
| `list_system_groups` | Lists system groups |
| `create_system_group` | Creates a new system group |
| `list_group_systems` | Lists systems in a group |
| `add_systems_to_group` | Adds systems to a group |
| `remove_systems_from_group` | Removes systems from a group |

## Project Structure

```
suse/
├── pyproject.toml                     # Dependencies and build config (managed by uv)
├── .env.example                       # Template — copy to .env and fill in values
├── .python-version                    # Python 3.12
├── src/suse_agent/
│   ├── __init__.py
│   ├── __main__.py                    # CLI entry point — orchestrates auth, MCP, agent, chat loop
│   ├── config.py                      # Loads .env, validates, exposes Settings dataclass
│   ├── auth.py                        # OAuth2: DCR + Auth Code + PKCE + refresh token cache
│   ├── mcp_client.py                  # MCP server connection config + raw session helper
│   └── agent.py                       # LLM (OCI GenAI via ChatOpenAI) + LangGraph ReAct agent
├── test_connection.py                 # Standalone script to verify MCP connectivity
└── AGENTS.md                          # Development rules
```

### What each file does

**`config.py`** — Reads environment variables from `.env` via `python-dotenv`. Groups them into typed, frozen dataclasses: `OciConfig` (LLM endpoint, model, compartment), `KeycloakConfig` (IdP URLs, realm, scopes), `McpConfig` (MCP endpoint). Fails fast with a clear error if a required variable is missing.

**`auth.py`** — Handles the full OAuth2 lifecycle:
- Discovers Keycloak endpoints via `.well-known/openid-configuration`
- Registers a new OAuth2 client via Dynamic Client Registration (DCR) — no pre-configured client ID needed
- Runs the Authorization Code + PKCE flow: opens a browser for Keycloak login, spins up a temporary local HTTP server on port 18923 to capture the callback, exchanges the auth code for tokens
- Caches the refresh token to `~/.suse-agent/tokens.json` (file permissions set to `0600`)
- On subsequent runs, silently refreshes the access token from cache — no browser needed until the refresh token expires

**`mcp_client.py`** — Two things:
- `build_mcp_client_config()` returns a dict that `MultiServerMCPClient` (from `langchain-mcp-adapters`) uses to connect to the MCP server over Streamable HTTP with the Bearer token
- `mcp_session()` is a lower-level async context manager for direct MCP access (useful for debugging/inspection)

**`agent.py`** — Two functions:
- `build_llm()` creates a `ChatOpenAI` instance pointed at OCI GenAI. Authentication to OCI is handled by injecting an `httpx.Client` with `OciUserPrincipalAuth` from `oci-openai`, which signs requests using your `~/.oci/config` profile
- `build_agent()` creates an agent via `create_agent` from `langchain.agents` — a ReAct (Reason + Act) loop that gives the LLM access to the MCP tools and a system prompt tuned for system administration

**`__main__.py`** — The orchestrator. Runs these steps in sequence:
1. `Settings.load()` — read config from `.env`
2. `obtain_access_token()` — authenticate with Keycloak (cached or browser)
3. `MultiServerMCPClient(config)` — connect to MCP, discover 24 tools
4. `build_llm()` + `build_agent()` — set up the LLM and agent
5. Enter an interactive `while True` loop: read input → `agent.ainvoke()` → print response

## How to Run

### Prerequisites

- **Python 3.12+**
- **[uv](https://docs.astral.sh/uv/)** — package manager
- **OCI CLI configured** — `~/.oci/config` with a valid profile (for LLM authentication)
- **A browser** — for the first-time Keycloak login

### Setup

```bash
# Clone and enter the project
cd /path/to/suse

# Copy the env template and fill in your values
cp .env.example .env
# Edit .env with your OCI compartment ID, model, region, etc.

# Install dependencies
uv sync
```

### Configure `.env`

Edit `.env` with your actual values:

```env
# OCI GenAI — adjust region and compartment
OCI_GENAI_BASE_URL=https://inference.generativeai.us-ashburn-1.oci.oraclecloud.com/20231130/actions/v1
OCI_COMPARTMENT_ID=ocid1.compartment.oc1..aaaaaaaaxxx
OCI_PROFILE_NAME=DEFAULT
OCI_MODEL=xai.grok-4-fast-non-reasoning

# SUSE MCP Server (provided by SUSE)
MCP_ENDPOINT=https://sail-scoring-disks-nose.trycloudflare.com/mcp

# Keycloak (provided by SUSE)
KEYCLOAK_BASE_URL=https://paper-satisfactory-house-governments.trycloudflare.com
KEYCLOAK_REALM=uyuni-mcp
```

### Run the agent

```bash
uv run python -m suse_agent
```

### First run

1. The agent will open your browser to a Keycloak login page
2. Log in with the credentials provided by SUSE
3. Grant consent for the requested scopes (`mcp:read`, `mcp:write`, `offline_access`)
4. The browser will show "Authentication successful!" — return to the terminal
5. The agent connects to the MCP server and starts the interactive chat

### Subsequent runs

The refresh token is cached in `~/.suse-agent/tokens.json`. The browser will not open again until the refresh token expires.

### Interactive session

```
============================================================
SUSE Multi-Linux Manager Agent
Type your questions below. Press Ctrl+C or type 'exit' to quit.
============================================================

You: List all the systems we are currently managing
Assistant: Here are the 3 managed systems:
  1. server1 (ID: 1001) — SUSE Linux Enterprise 15 SP5
  2. server2 (ID: 1002) — Oracle Linux 8.9
  3. server3 (ID: 1003) — Ubuntu 22.04

You: Are there any patches available for those systems?
Assistant: Yes, here are the pending patches:
  - server1: 25 pending (12 security, 13 enhancement)
  - server2: 44 pending (18 security, 26 bugfix)
  ...

You: exit
Goodbye.
```

### Test MCP connectivity only

To verify the MCP connection works without running the full agent:

```bash
uv run python test_connection.py
```

This runs through the full OAuth2 + MCP flow and lists all 24 available tools.

## Dependencies

| Package | Purpose |
|---------|---------|
| `mcp` | MCP protocol client (Streamable HTTP transport) |
| `langchain-openai` | `ChatOpenAI` wrapper — talks to OCI GenAI via the OpenAI-compatible API |
| `langchain-mcp-adapters` | Converts MCP tools into LangChain tools for LangGraph |
| `langgraph` | ReAct agent framework (reason + act loop) |
| `oci-openai` | OCI authentication signers for the OpenAI SDK (`OciUserPrincipalAuth`) |
| `httpx` | HTTP client (used for OAuth2 flows and injected into ChatOpenAI for OCI auth) |
| `python-dotenv` | Loads `.env` files |
