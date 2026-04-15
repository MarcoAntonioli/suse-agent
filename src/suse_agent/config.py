from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv


def _require(var: str) -> str:
    val = os.getenv(var)
    if not val:
        raise RuntimeError(f"Missing required environment variable: {var}")
    return val


@dataclass(frozen=True)
class OciConfig:
    base_url: str
    compartment_id: str
    profile_name: str
    model: str


@dataclass(frozen=True)
class KeycloakConfig:
    base_url: str
    realm: str
    scopes: str
    callback_port: int = 18923

    @property
    def redirect_uri(self) -> str:
        return f"http://localhost:{self.callback_port}/callback"

    @property
    def well_known_url(self) -> str:
        return f"{self.base_url}/realms/{self.realm}/.well-known/openid-configuration"


@dataclass(frozen=True)
class McpConfig:
    endpoint: str


@dataclass(frozen=True)
class Settings:
    oci: OciConfig
    keycloak: KeycloakConfig
    mcp: McpConfig
    token_cache_dir: Path

    @staticmethod
    def load(env_file: str | Path | None = None) -> Settings:
        load_dotenv(env_file or ".env")

        return Settings(
            oci=OciConfig(
                base_url=_require("OCI_GENAI_BASE_URL"),
                compartment_id=_require("OCI_COMPARTMENT_ID"),
                profile_name=os.getenv("OCI_PROFILE_NAME", "DEFAULT"),
                model=_require("OCI_MODEL"),
            ),
            keycloak=KeycloakConfig(
                base_url=_require("KEYCLOAK_BASE_URL"),
                realm=_require("KEYCLOAK_REALM"),
                scopes=os.getenv("KEYCLOAK_SCOPES", "openid mcp:read mcp:write offline_access"),
            ),
            mcp=McpConfig(
                endpoint=_require("MCP_ENDPOINT"),
            ),
            token_cache_dir=Path(
                os.getenv("TOKEN_CACHE_DIR", "~/.suse-agent")
            ).expanduser(),
        )
