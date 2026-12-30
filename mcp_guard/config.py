"""Gateway configuration, loaded from one YAML file and checked at startup."""

import os
import re
from pathlib import Path
from typing import Annotated, Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

# "__" separates the server name from the tool name, so a server name cannot contain it.
ServerName = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+([_-][a-z0-9]+)*$", max_length=40)]
AgentName = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$", max_length=64)]
KeyHash = Annotated[str, StringConstraints(pattern=r"^sha256:[0-9a-f]{64}$")]

_VARIABLE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class ConfigError(Exception):
    """The configuration file cannot be used."""


class Strict(BaseModel):
    # A misspelled option must stop the gateway, not silently weaken a policy.
    # hide_input_in_errors keeps secret values out of validation messages.
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)


class ServerConfig(Strict):
    """An upstream MCP server: a local command (stdio) or a URL (Streamable HTTP)."""

    command: str | None = None
    args: list[str] = []
    env: dict[str, str] = {}
    cwd: str | None = None
    url: str | None = None
    headers: dict[str, str] = {}
    timeout_seconds: float = Field(default=30, gt=0, le=600)

    @model_validator(mode="after")
    def one_transport(self) -> "ServerConfig":
        if (self.command is None) == (self.url is None):
            raise ValueError("set exactly one of 'command' or 'url'")
        if self.url is not None and (self.args or self.env or self.cwd):
            raise ValueError("'args', 'env' and 'cwd' only apply to a 'command' server")
        if self.command is not None and self.headers:
            raise ValueError("'headers' only apply to a 'url' server")
        return self


class RateLimit(Strict):
    per_minute: int = Field(default=60, gt=0)
    burst: int | None = Field(default=None, gt=0)


class AgentConfig(Strict):
    key_hash: KeyHash
    # Patterns such as "notes__read_note" or "notes__*". Empty means no tools.
    allow: list[str] = []
    # Checked first, so it wins over `allow`.
    deny: list[str] = []
    rate_limit: RateLimit = RateLimit()


class GatewayConfig(Strict):
    servers: dict[ServerName, ServerConfig]
    agents: dict[AgentName, AgentConfig]
    audit_db: str = "audit.db"
    # Turns on the read-only dashboard. Without it the dashboard does not exist.
    admin_key_hash: KeyHash | None = None
    # Host header values accepted by the MCP endpoint (DNS rebinding protection).
    allowed_hosts: list[str] = ["127.0.0.1:*", "localhost:*"]

    @model_validator(mode="after")
    def unique_keys(self) -> "GatewayConfig":
        hashes = [agent.key_hash for agent in self.agents.values()]
        if len(set(hashes)) != len(hashes):
            raise ValueError("two agents share the same key_hash")
        if self.admin_key_hash in hashes:
            raise ValueError("admin_key_hash must not be the key of an agent")
        return self


def _expand(value: Any) -> Any:
    """Replace ${NAME} with the environment variable, so secrets stay out of the file."""
    if isinstance(value, dict):
        return {key: _expand(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_expand(item) for item in value]
    if not isinstance(value, str):
        return value

    def lookup(match: re.Match[str]) -> str:
        name = match[1]
        if name not in os.environ:
            raise ConfigError(f"environment variable {name} is not set")
        return os.environ[name]

    return _VARIABLE.sub(lookup, value)


def load_config(path: str | Path) -> GatewayConfig:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path} is not valid YAML") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} is empty or not a mapping")
    try:
        return GatewayConfig.model_validate(_expand(raw))
    except ValueError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
