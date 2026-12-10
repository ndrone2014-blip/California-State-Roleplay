"""Bootstrap settings (.env) and server content (config.toml).

.env        -> secrets and IDs: bot token, guild ID, ER:LC server key, AI keys
config.toml -> everything you want to word or tune: branding, prices, rules, application questions, economy...
Channels and roles are NOT in files: set them in Discord with /setup (stored in the database).
"""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    load_dotenv = None

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
BANNERS = ASSETS / "banners"
FONTS = ASSETS / "fonts"

if load_dotenv is not None:
    # ".env" is the usual name; "env.txt" also works (easier to make on Windows/phones).
    for _name in (".env", "env.txt", ".env.txt"):
        if (ROOT / _name).exists():
            load_dotenv(ROOT / _name)
            break


def _s(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _i(name: str, default: int = 0) -> int:
    try:
        return int(_s(name) or default)
    except ValueError:
        return default


def _ids(name: str) -> set[int]:
    return {int(x) for x in _s(name).replace(" ", "").split(",") if x.isdigit()}


# AI providers that work with the OpenAI chat format. Order = the order they are tried in.
# (name, base_url, default model, env key, env model)
AI_PROVIDERS = [
    ("groq", "https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", "GROQ_API_KEY", "GROQ_MODEL"),
    ("cerebras", "https://api.cerebras.ai/v1", "llama3.1-8b", "CEREBRAS_API_KEY", "CEREBRAS_MODEL"),
    ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-2.5-flash", "GEMINI_API_KEY", "GEMINI_MODEL"),
    ("openrouter", "https://openrouter.ai/api/v1", "openrouter/free", "OPENROUTER_API_KEY", "OPENROUTER_MODEL"),
    ("mistral", "https://api.mistral.ai/v1", "mistral-small-latest", "MISTRAL_API_KEY", "MISTRAL_MODEL"),
    ("github", "https://models.github.ai/inference", "openai/gpt-4.1-mini", "GITHUB_MODELS_TOKEN", "GITHUB_MODELS_MODEL"),
]


@dataclass
class Settings:
    token: str = field(default_factory=lambda: _s("DISCORD_TOKEN"))
    guild_id: int = field(default_factory=lambda: _i("GUILD_ID"))
    owner_ids: set = field(default_factory=lambda: _ids("OWNER_IDS"))
    erlc_server_key: str = field(default_factory=lambda: _s("ERLC_SERVER_KEY"))
    erlc_global_key: str = field(default_factory=lambda: _s("ERLC_GLOBAL_KEY"))
    erlc_base_url: str = field(default_factory=lambda: _s("ERLC_BASE_URL", "https://api.erlc.gg"))
    database_path: Path = field(default_factory=lambda: ROOT / (_s("DATABASE_PATH") or "data/csrp.db"))
    log_level: str = field(default_factory=lambda: _s("LOG_LEVEL", "INFO").upper())
    ai: list = field(default_factory=lambda: [
        {"name": n, "base_url": url, "model": _s(me) or model, "key": _s(ke)}
        for n, url, model, ke, me in AI_PROVIDERS if _s(ke)
    ] + ([{"name": "ollama", "base_url": _s("OLLAMA_BASE_URL").rstrip("/") + "/v1", "model": _s("OLLAMA_MODEL", "llama3.1"),
           "key": ""}] if _s("OLLAMA_BASE_URL") else []))


def load_config() -> dict:
    for name in ("config.toml", "config.example.toml"):
        path = ROOT / name
        if path.exists():
            with path.open("rb") as f:
                return tomllib.load(f)
    raise SystemExit("config.toml is missing. Copy config.example.toml to config.toml.")


settings = Settings()
config = load_config()


def cfg(*path, default=None):
    """cfg("economy", "daily_amount", default=500)"""
    node = config
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node
