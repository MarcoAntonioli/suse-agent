"""
SUSE Multi-Linux Manager MCP Server — Connection Test

This script:
1. Discovers Keycloak OpenID endpoints
2. Registers a client via Dynamic Client Registration (DCR)
3. Obtains an access token using Authorization Code + PKCE flow
   (opens browser for login, captures callback on localhost)
4. Connects to the MCP server over Streamable HTTP
5. Lists all available tools
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import secrets
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Event, Thread
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamablehttp_client

# ── Configuration ──────────────────────────────────────────────────────────────

KEYCLOAK_BASE = "https://paper-satisfactory-house-governments.trycloudflare.com"
REALM = "uyuni-mcp"
MCP_ENDPOINT = "https://sail-scoring-disks-nose.trycloudflare.com/mcp"

SCOPES = "openid mcp:read mcp:write offline_access"
CALLBACK_PORT = 18923
REDIRECT_URI = f"http://localhost:{CALLBACK_PORT}/callback"


# ── PKCE helpers ───────────────────────────────────────────────────────────────


def generate_pkce_pair() -> tuple[str, str]:
    code_verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return code_verifier, code_challenge


# ── Local callback server ─────────────────────────────────────────────────────


class _CallbackHandler(BaseHTTPRequestHandler):
    auth_code: str | None = None
    state_received: str | None = None
    error: str | None = None
    done_event: Event

    def do_GET(self) -> None:
        qs = parse_qs(urlparse(self.path).query)
        if "error" in qs:
            _CallbackHandler.error = qs["error"][0]
        elif "code" in qs:
            _CallbackHandler.auth_code = qs["code"][0]
            _CallbackHandler.state_received = qs.get("state", [None])[0]

        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        if _CallbackHandler.error:
            body = f"<h2>Authentication failed: {_CallbackHandler.error}</h2><p>You can close this tab.</p>"
        else:
            body = "<h2>Authentication successful!</h2><p>You can close this tab and return to the terminal.</p>"
        self.wfile.write(body.encode())
        _CallbackHandler.done_event.set()

    def log_message(self, format: str, *args: Any) -> None:
        pass  # suppress HTTP log noise


def wait_for_callback() -> tuple[str | None, str | None, str | None]:
    done = Event()
    _CallbackHandler.done_event = done
    _CallbackHandler.auth_code = None
    _CallbackHandler.state_received = None
    _CallbackHandler.error = None

    server = HTTPServer(("127.0.0.1", CALLBACK_PORT), _CallbackHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    done.wait(timeout=120)
    server.shutdown()
    return (
        _CallbackHandler.auth_code,
        _CallbackHandler.state_received,
        _CallbackHandler.error,
    )


# ── Step 1: Discover OpenID Configuration ──────────────────────────────────────


async def discover_openid_config(client: httpx.AsyncClient) -> dict[str, Any]:
    url = f"{KEYCLOAK_BASE}/realms/{REALM}/.well-known/openid-configuration"
    print(f"[1/5] Discovering OpenID config from:\n      {url}")
    resp = await client.get(url)
    resp.raise_for_status()
    config: dict[str, Any] = resp.json()
    print(f"      ✓ Found {len(config)} configuration fields")
    print(f"      - Issuer: {config['issuer']}")
    print(f"      - Registration: {config.get('registration_endpoint', 'N/A')}")
    print(f"      - Token: {config['token_endpoint']}")
    print(f"      - Authorization: {config['authorization_endpoint']}")
    return config


# ── Step 2: Dynamic Client Registration ───────────────────────────────────────


async def register_client(
    client: httpx.AsyncClient, registration_endpoint: str
) -> dict[str, Any]:
    print(f"\n[2/5] Registering client via DCR at:\n      {registration_endpoint}")
    payload = {
        "client_name": "suse-mcp-test-agent",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "redirect_uris": [REDIRECT_URI],
        "token_endpoint_auth_method": "client_secret_basic",
    }
    resp = await client.post(registration_endpoint, json=payload)
    if resp.status_code not in (200, 201):
        print(f"      ✗ DCR failed: {resp.status_code}")
        print(f"        {resp.text}")
        sys.exit(1)

    dcr_resp: dict[str, Any] = resp.json()
    client_id = dcr_resp.get("client_id")
    client_secret = dcr_resp.get("client_secret")
    print(f"      ✓ Client registered successfully")
    print(f"      - client_id: {client_id}")
    print(
        f"      - client_secret: {client_secret[:8]}..."
        if client_secret
        else "      - client_secret: (none)"
    )
    return dcr_resp


# ── Step 3: Authorization Code + PKCE flow ────────────────────────────────────


async def authorize_and_get_token(
    http_client: httpx.AsyncClient,
    authorization_endpoint: str,
    token_endpoint: str,
    client_id: str,
    client_secret: str,
) -> dict[str, Any]:
    print(f"\n[3/5] Starting Authorization Code + PKCE flow")

    state = secrets.token_urlsafe(32)
    code_verifier, code_challenge = generate_pkce_pair()

    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPES,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    auth_url = f"{authorization_endpoint}?{urlencode(params)}"
    print(f"      Opening browser for login...")
    print(f"      URL: {auth_url[:120]}...")
    print(f"      (credentials: oracle-demo / change-me)")
    webbrowser.open(auth_url)

    print(
        f"      Waiting for callback on http://localhost:{CALLBACK_PORT}/callback ..."
    )
    auth_code, state_received, error = wait_for_callback()

    if error:
        print(f"      ✗ Auth error: {error}")
        sys.exit(1)
    if not auth_code:
        print(f"      ✗ No authorization code received (timeout?)")
        sys.exit(1)
    if state_received != state:
        print(f"      ✗ State mismatch — possible CSRF")
        sys.exit(1)

    print(f"      ✓ Authorization code received")

    # Exchange code for tokens
    print(f"      Exchanging code for tokens...")
    data = {
        "grant_type": "authorization_code",
        "code": auth_code,
        "redirect_uri": REDIRECT_URI,
        "client_id": client_id,
        "client_secret": client_secret,
        "code_verifier": code_verifier,
    }
    resp = await http_client.post(token_endpoint, data=data)
    if resp.status_code != 200:
        print(f"      ✗ Token exchange failed: {resp.status_code}")
        print(f"        {resp.text}")
        sys.exit(1)

    token_resp: dict[str, Any] = resp.json()
    access_token = token_resp.get("access_token", "")
    print(f"      ✓ Access token obtained ({len(access_token)} chars)")
    print(f"      - token_type: {token_resp.get('token_type')}")
    print(f"      - expires_in: {token_resp.get('expires_in')}s")
    print(f"      - scope: {token_resp.get('scope')}")
    if token_resp.get("refresh_token"):
        print(f"      - refresh_token: ✓ present")
    return token_resp


# ── Step 4 & 5: Connect to MCP Server and List Tools ─────────────────────────


async def connect_and_list_tools(access_token: str) -> None:
    print(f"\n[4/5] Connecting to MCP server at:\n      {MCP_ENDPOINT}")

    headers = {"Authorization": f"Bearer {access_token}"}

    async with streamablehttp_client(url=MCP_ENDPOINT, headers=headers) as (
        read_stream,
        write_stream,
        _get_session_id,
    ):
        async with ClientSession(read_stream, write_stream) as session:
            init_result = await session.initialize()
            print(f"      ✓ MCP session initialized")
            print(f"      - Protocol version: {init_result.protocolVersion}")
            print(
                f"      - Server: {init_result.serverInfo.name} v{init_result.serverInfo.version}"
            )

            if init_result.capabilities:
                caps = init_result.capabilities
                cap_list: list[str] = []
                if caps.tools:
                    cap_list.append("tools")
                if caps.resources:
                    cap_list.append("resources")
                if caps.prompts:
                    cap_list.append("prompts")
                print(
                    f"      - Capabilities: {', '.join(cap_list) if cap_list else 'none reported'}"
                )

            print(f"\n[5/5] Listing available tools...")
            tools_result = await session.list_tools()
            tools = tools_result.tools

            print(f"      ✓ Found {len(tools)} tools:\n")
            for i, tool in enumerate(tools, 1):
                params: list[str] = []
                if tool.inputSchema and "properties" in tool.inputSchema:
                    for pname, pschema in tool.inputSchema["properties"].items():
                        required = pname in tool.inputSchema.get("required", [])
                        ptype = pschema.get("type", "any")
                        marker = "*" if required else "?"
                        params.append(f"{pname}:{ptype}{marker}")
                param_str = f"({', '.join(params)})" if params else "()"
                print(f"      {i:2d}. {tool.name}{param_str}")
                if tool.description:
                    desc_line = tool.description.split("\n")[0][:100]
                    print(f"          └─ {desc_line}")

    print(f"\n{'='*60}")
    print("✓ Connection test complete — all steps passed!")
    print(f"{'='*60}")


async def connect_and_call_tool(
    access_token: str, tool_name: str = "list_systems"
) -> None:
    """Call a tool through the raw MCP session to test end-to-end auth."""
    print(f"\n[6/6] Calling tool '{tool_name}' via raw MCP session...")

    headers = {"Authorization": f"Bearer {access_token}"}

    async with streamablehttp_client(url=MCP_ENDPOINT, headers=headers) as (
        read_stream,
        write_stream,
        _get_session_id,
    ):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            try:
                result = await session.call_tool(tool_name, arguments={})
                print(f"      ✓ Tool call succeeded")
                for item in result.content[:3]:
                    text = getattr(item, "text", str(item))
                    print(f"      {text[:200]}")
                if len(result.content) > 3:
                    print(f"      ... and {len(result.content) - 3} more items")
            except Exception as exc:
                print(f"      ✗ Tool call failed: {exc}")


# ── Main ──────────────────────────────────────────────────────────────────────


async def main() -> None:
    print("=" * 60)
    print("SUSE Multi-Linux Manager MCP — Connection Test")
    print("=" * 60)
    print()

    async with httpx.AsyncClient(timeout=30.0, verify=True) as client:
        # Step 1: Discover
        oidc_config = await discover_openid_config(client)

        # Step 2: DCR
        registration_endpoint = oidc_config.get("registration_endpoint")
        if not registration_endpoint:
            print("      ✗ No registration_endpoint found — DCR not available")
            sys.exit(1)

        dcr_resp = await register_client(client, registration_endpoint)

        # Step 3: Auth Code + PKCE → Token
        token_resp = await authorize_and_get_token(
            client,
            oidc_config["authorization_endpoint"],
            oidc_config["token_endpoint"],
            dcr_resp["client_id"],
            dcr_resp.get("client_secret", ""),
        )

    # Step 4 & 5: MCP connection (uses its own transport)
    await connect_and_list_tools(token_resp["access_token"])

    # Step 6: Call a tool directly to test end-to-end auth
    await connect_and_call_tool(token_resp["access_token"])


if __name__ == "__main__":
    asyncio.run(main())
