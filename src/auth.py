"""OAuth2 authentication for the SUSE MCP server.

Handles Dynamic Client Registration (DCR), Authorization Code + PKCE flow,
token exchange, and refresh token caching.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Event, Thread
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import httpx

from suse_agent.config import KeycloakConfig

TOKEN_CACHE_FILENAME = "tokens.json"


# ── PKCE helpers ──────────────────────────────────────────────────────────────


def _generate_pkce_pair() -> tuple[str, str]:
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
            body = (
                f"<h2>Authentication failed: {_CallbackHandler.error}</h2>"
                "<p>You can close this tab.</p>"
            )
        else:
            body = (
                "<h2>Authentication successful!</h2>"
                "<p>You can close this tab and return to the terminal.</p>"
            )
        self.wfile.write(body.encode())
        _CallbackHandler.done_event.set()

    def log_message(self, format: str, *args: Any) -> None:
        pass


def _wait_for_callback(port: int) -> tuple[str | None, str | None, str | None]:
    done = Event()
    _CallbackHandler.done_event = done
    _CallbackHandler.auth_code = None
    _CallbackHandler.state_received = None
    _CallbackHandler.error = None

    server = HTTPServer(("127.0.0.1", port), _CallbackHandler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    done.wait(timeout=120)
    server.shutdown()
    return (
        _CallbackHandler.auth_code,
        _CallbackHandler.state_received,
        _CallbackHandler.error,
    )


# ── Token cache ───────────────────────────────────────────────────────────────


def _load_cached_tokens(cache_dir: Path) -> dict[str, Any] | None:
    path = cache_dir / TOKEN_CACHE_FILENAME
    if not path.exists():
        return None
    try:
        data: dict[str, Any] = json.loads(path.read_text())
        return data
    except (json.JSONDecodeError, OSError):
        return None


def _save_cached_tokens(cache_dir: Path, data: dict[str, Any]) -> None:
    cache_dir.mkdir(parents=True, exist_ok=True)
    path = cache_dir / TOKEN_CACHE_FILENAME
    path.write_text(json.dumps(data, indent=2))
    path.chmod(0o600)


# ── OpenID Discovery ─────────────────────────────────────────────────────────


async def _discover(
    client: httpx.AsyncClient, config: KeycloakConfig
) -> dict[str, Any]:
    resp = await client.get(config.well_known_url)
    resp.raise_for_status()
    result: dict[str, Any] = resp.json()
    return result


# ── Dynamic Client Registration ──────────────────────────────────────────────


async def _register_client(
    client: httpx.AsyncClient,
    registration_endpoint: str,
    redirect_uri: str,
) -> dict[str, Any]:
    payload = {
        "client_name": "suse-mcp-agent",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "redirect_uris": [redirect_uri],
        "token_endpoint_auth_method": "client_secret_basic",
    }
    resp = await client.post(registration_endpoint, json=payload)
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"DCR failed ({resp.status_code}): {resp.text}")
    result: dict[str, Any] = resp.json()
    return result


# ── Token refresh ─────────────────────────────────────────────────────────────


async def _refresh_access_token(
    client: httpx.AsyncClient,
    token_endpoint: str,
    client_id: str,
    client_secret: str,
    refresh_token: str,
) -> dict[str, Any] | None:
    data = {
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "client_id": client_id,
        "client_secret": client_secret,
    }
    resp = await client.post(token_endpoint, data=data)
    if resp.status_code != 200:
        return None
    result: dict[str, Any] = resp.json()
    return result


# ── Authorization Code + PKCE ─────────────────────────────────────────────────


async def _authorize_and_exchange(
    client: httpx.AsyncClient,
    authorization_endpoint: str,
    token_endpoint: str,
    client_id: str,
    client_secret: str,
    config: KeycloakConfig,
) -> dict[str, Any]:
    state = secrets.token_urlsafe(32)
    code_verifier, code_challenge = _generate_pkce_pair()

    params = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": config.redirect_uri,
        "scope": config.scopes,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    auth_url = f"{authorization_endpoint}?{urlencode(params)}"

    print("Opening browser for Keycloak login...")
    webbrowser.open(auth_url)
    print(f"Waiting for callback on {config.redirect_uri} ...")

    auth_code, state_received, error = _wait_for_callback(config.callback_port)

    if error:
        raise RuntimeError(f"OAuth2 authorization error: {error}")
    if not auth_code:
        raise RuntimeError("No authorization code received (timeout after 120s)")
    if state_received != state:
        raise RuntimeError("OAuth2 state mismatch — possible CSRF attack")

    data = {
        "grant_type": "authorization_code",
        "code": auth_code,
        "redirect_uri": config.redirect_uri,
        "client_id": client_id,
        "client_secret": client_secret,
        "code_verifier": code_verifier,
    }
    resp = await client.post(token_endpoint, data=data)
    if resp.status_code != 200:
        raise RuntimeError(f"Token exchange failed ({resp.status_code}): {resp.text}")
    result: dict[str, Any] = resp.json()
    return result


# ── Public API ────────────────────────────────────────────────────────────────


async def obtain_access_token(
    config: KeycloakConfig,
    cache_dir: Path,
) -> str:
    """Obtain a valid access token for the MCP server.

    Tries cached refresh token first. Falls back to browser-based
    Authorization Code + PKCE flow if no valid cache exists.
    """
    async with httpx.AsyncClient(timeout=30.0) as client:
        oidc = await _discover(client, config)
        token_endpoint: str = oidc["token_endpoint"]
        registration_endpoint: str = oidc["registration_endpoint"]

        # Try cached tokens first
        cached = _load_cached_tokens(cache_dir)
        if cached and cached.get("refresh_token") and cached.get("client_id"):
            token_resp = await _refresh_access_token(
                client,
                token_endpoint,
                cached["client_id"],
                cached.get("client_secret", ""),
                cached["refresh_token"],
            )
            if token_resp and token_resp.get("access_token"):
                # Update cache with new tokens
                cached.update(
                    {
                        "access_token": token_resp["access_token"],
                        "refresh_token": token_resp.get(
                            "refresh_token", cached["refresh_token"]
                        ),
                    }
                )
                _save_cached_tokens(cache_dir, cached)
                print("Authenticated using cached refresh token.")
                return token_resp["access_token"]
            else:
                print("Cached refresh token expired. Re-authenticating...")

        # Full auth flow: DCR → Auth Code + PKCE → Token
        dcr = await _register_client(client, registration_endpoint, config.redirect_uri)
        client_id: str = dcr["client_id"]
        client_secret: str = dcr.get("client_secret", "")

        token_resp = await _authorize_and_exchange(
            client,
            oidc["authorization_endpoint"],
            token_endpoint,
            client_id,
            client_secret,
            config,
        )

        # Cache for next time
        _save_cached_tokens(
            cache_dir,
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "access_token": token_resp["access_token"],
                "refresh_token": token_resp.get("refresh_token"),
            },
        )

        return token_resp["access_token"]
