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

ENV_NAMES = (".env", "env.txt", ".env.txt", "env", ".env.env", "env.env")
ENV_FILE: Path | None = None       # the file the secrets were loaded from (shown in the start-up log)


def _find_env() -> Path | None:
    """Find the secrets file next to main.py, or one folder down. Unzipping a ZIP on a host often puts
    everything in a "California-State-Roleplay" sub-folder while the host keeps running the old copy."""
    for name in ENV_NAMES:
        if (ROOT / name).is_file():
            return ROOT / name
    for sub in sorted(p for p in ROOT.iterdir() if p.is_dir() and not p.name.startswith((".", "_")) and p.name not in
                      ("csrp", "assets", "data", "logs", "tests", "tools", "venv", ".venv", "node_modules")):
        for name in ENV_NAMES:
            if (sub / name).is_file():
                return sub / name
    return None


def _read_env(path: Path) -> None:
    """Load KEY=value lines (works even if python-dotenv is missing). Real environment variables win."""
    if load_dotenv is not None:
        load_dotenv(path, override=False, encoding="utf-8-sig")
        return
    for line in path.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


ENV_FILE = _find_env()
if ENV_FILE is not None:
    _read_env(ENV_FILE)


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
    ("groq", "https://api.groq.com/openai/v1", "openai/gpt-oss-120b", "GROQ_API_KEY", "GROQ_MODEL"),
    ("cerebras", "https://api.cerebras.ai/v1", "llama3.1-8b", "CEREBRAS_API_KEY", "CEREBRAS_MODEL"),
    ("gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-flash-latest", "GEMINI_API_KEY", "GEMINI_MODEL"),
    ("openrouter", "https://openrouter.ai/api/v1", "openrouter/free", "OPENROUTER_API_KEY", "OPENROUTER_MODEL"),
    ("mistral", "https://api.mistral.ai/v1", "mistral-small-latest", "MISTRAL_API_KEY", "MISTRAL_MODEL"),
    ("github", "https://models.github.ai/inference", "openai/gpt-4.1-mini", "GITHUB_MODELS_TOKEN", "GITHUB_MODELS_MODEL"),
]


@dataclass
class Settings:
    # DISCORD_TOKEN is the name to use; BOT_TOKEN / TOKEN also work (some hosts have a "TOKEN" startup variable)
    token: str = field(default_factory=lambda: (_s("DISCORD_TOKEN") or _s("BOT_TOKEN") or _s("TOKEN")).strip('"').strip("'"))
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


def _merge(base: dict, override: dict) -> dict:
    """override wins; tables are merged key by key so a new setting in config.example.toml still has a value."""
    out = dict(base)
    for k, v in override.items():
        out[k] = _merge(base[k], v) if isinstance(v, dict) and isinstance(base.get(k), dict) else v
    return out


# [[regulations]] and [[departments]] are matched by "key". Sections missing from your config.toml are added from
# config.example.toml, and the built-in rule texts are kept up to date: a section in your config.toml only replaces
# the built-in one when it has  custom = true  (set the text to "" with custom = true to hide a section).
KEYED_LISTS = ("regulations", "departments", "roleplay_info")


def load_config() -> dict:
    example_path, user_path = ROOT / "config.example.toml", ROOT / "config.toml"
    example: dict = {}
    if example_path.exists():
        with example_path.open("rb") as f:
            example = tomllib.load(f)
    if not user_path.exists():
        if example:
            return example
        raise SystemExit("config.toml is missing. Copy config.example.toml to config.toml.")
    with user_path.open("rb") as f:
        user = tomllib.load(f)
    merged = _merge(example, user)
    for name in KEYED_LISTS:
        mine, theirs = user.get(name), example.get(name)
        if isinstance(mine, list) and isinstance(theirs, list):
            custom = {str(x.get("key")): x for x in mine if isinstance(x, dict) and x.get("custom")}
            extra = [x for x in mine if isinstance(x, dict) and str(x.get("key")) not in {str(t.get("key")) for t in theirs}]
            out = [custom.get(str(t.get("key")), t) for t in theirs] + extra
            merged[name] = [x for x in out if not (x.get("custom") and x.get("text") == "")]
    return merged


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
