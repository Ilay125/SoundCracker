"""Server settings, loaded from config/server.toml (see config/server.example.toml)."""

from __future__ import annotations

import os
import secrets
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]          # the TypeRacer/ directory
DEFAULT_CONFIG_PATH = ROOT / "config" / "server.toml"
EXAMPLE_CONFIG_PATH = ROOT / "config" / "server.example.toml"

PLACEHOLDER_MARK = "REPLACE"
EXAMPLE_INVITE_CODE = "CHANGE-ME-BEFORE-SHARING"
# Short codes are allowed because the operator may want something easy to say
# out loud. Guessing is slowed by the pause in auth.py; a longer code is safer.
MIN_INVITE_CODE_LENGTH = 4

DEFAULT_CONSENT = {
    "operator": "REPLACE: who runs this study (for example: two students at ...)",
    "contact": "REPLACE: how participants can reach you (for example: the group chat or an email address)",
    "access_statement": "Only the project members listed above can access the recordings and logs. "
                        "They are stored on a private computer and are not published.",
    "use_statement": "The recordings are used only to research recognising keyboard keys from their sound.",
    "deletion_statement": "To have your data deleted, send your participant ID (shown below and at the "
                          "end of the session), or the nickname you gave, to the contact above. "
                          "We delete all rounds for it.",
}


class ConfigError(RuntimeError):
    pass


@dataclass
class Invite:
    code: str
    label: str


@dataclass
class Settings:
    root: Path = ROOT
    host: str = "127.0.0.1"
    port: int = 8000
    data_dir: Path = ROOT / "data"
    frontend_dir: Path = ROOT / "frontend"
    serve_frontend: bool = True
    max_upload_bytes: int = 64 * 1024 * 1024
    max_round_seconds: float = 600.0
    trust_proxy_headers: bool = False
    dev_cors_origins: List[str] = field(default_factory=list)
    invites: List[Invite] = field(default_factory=list)
    consent: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_CONSENT))
    config_path: Optional[Path] = None

    @property
    def consent_has_placeholders(self) -> bool:
        return any(PLACEHOLDER_MARK in str(v) for v in self.consent.values())


def _resolve(path_text: str) -> Path:
    p = Path(path_text).expanduser()
    return p if p.is_absolute() else (ROOT / p)


def load_settings(path: Optional[Path] = None) -> Settings:
    """Load settings. Order: explicit path, $TYPERACER_CONFIG, config/server.toml."""
    if path is None:
        env = os.environ.get("TYPERACER_CONFIG")
        path = Path(env) if env else DEFAULT_CONFIG_PATH
    path = Path(path)
    if not path.exists():
        raise ConfigError(
            f"No server configuration at {path}.\n"
            "Create one with:  typeracer init-config\n"
            f"(or copy {EXAMPLE_CONFIG_PATH.name} to server.toml and edit it).")
    with open(path, "rb") as fh:
        raw: Dict[str, Any] = tomllib.load(fh)

    s = Settings(config_path=path)
    server = raw.get("server", {})
    s.host = str(server.get("host", s.host))
    s.port = int(server.get("port", s.port))
    if "data_dir" in server:
        s.data_dir = _resolve(str(server["data_dir"]))
    if "frontend_dir" in server:
        s.frontend_dir = _resolve(str(server["frontend_dir"]))
    s.serve_frontend = bool(server.get("serve_frontend", s.serve_frontend))
    s.max_upload_bytes = int(float(server.get("max_upload_mb", 64)) * 1024 * 1024)
    s.max_round_seconds = float(server.get("max_round_seconds", s.max_round_seconds))
    s.trust_proxy_headers = bool(server.get("trust_proxy_headers", s.trust_proxy_headers))
    s.dev_cors_origins = [str(o) for o in server.get("dev_cors_origins", [])]

    env_data = os.environ.get("TYPERACER_DATA_DIR")
    if env_data:
        s.data_dir = _resolve(env_data)

    for item in raw.get("invite", []):
        code = str(item.get("code", "")).strip()
        label = str(item.get("label", "")).strip() or "unlabelled"
        if code == EXAMPLE_INVITE_CODE:
            raise ConfigError(f"{path}: replace the example invite code before starting the server")
        if len(code) < MIN_INVITE_CODE_LENGTH:
            raise ConfigError(f"{path}: invite code for '{label}' must be at least "
                              f"{MIN_INVITE_CODE_LENGTH} characters (it has {len(code)})")
        if not (code.isascii() and code.isprintable()) or " " in code:
            # The browser sends the code in an HTTP header, which cannot carry these.
            raise ConfigError(f"{path}: invite code for '{label}' may only use English letters, "
                              "digits and symbols, with no spaces")
        s.invites.append(Invite(code=code, label=label))
    if not s.invites:
        raise ConfigError(f"{path}: add at least one [[invite]] entry; uploads require an invite code")
    if len({i.code for i in s.invites}) != len(s.invites):
        raise ConfigError(f"{path}: duplicate invite codes")

    consent = dict(DEFAULT_CONSENT)
    for key, value in raw.get("consent", {}).items():
        consent[str(key)] = str(value)
    s.consent = consent
    return s


def init_config(path: Path = DEFAULT_CONFIG_PATH) -> "tuple[Path, str]":
    """Create server.toml from the example with a fresh random invite code."""
    if path.exists():
        raise ConfigError(f"{path} already exists; edit it instead")
    text = EXAMPLE_CONFIG_PATH.read_text(encoding="utf-8")
    code = secrets.token_urlsafe(12)
    if EXAMPLE_INVITE_CODE not in text:
        raise ConfigError(f"{EXAMPLE_CONFIG_PATH} does not contain the example invite code")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text.replace(EXAMPLE_INVITE_CODE, code), encoding="utf-8")
    return path, code
