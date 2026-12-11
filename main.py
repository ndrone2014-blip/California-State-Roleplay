"""California State Roleplay bot — start with:  python main.py"""
from __future__ import annotations

import asyncio
import logging
import sys
from logging.handlers import RotatingFileHandler

from csrp.settings import ROOT, settings


class _HideVoiceNotices(logging.Filter):
    """This bot never joins voice channels, so discord.py's "PyNaCl / davey is not installed,
    voice will NOT be supported" notices are noise. Hide only those two."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "voice will NOT be supported" not in record.getMessage()


def setup_logging() -> None:
    (ROOT / "logs").mkdir(exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.setLevel(settings.log_level)
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    file = RotatingFileHandler(ROOT / "logs" / "bot.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    file.setFormatter(fmt)
    for h in (console, file):
        h.addFilter(_HideVoiceNotices())
        root.addHandler(h)
    logging.getLogger("discord.http").setLevel(logging.WARNING)


async def run() -> None:
    from csrp.bot import CSRPBot
    from csrp.settings import ENV_FILE, ENV_NAMES, ROOT as BOT_ROOT
    log = logging.getLogger("csrp")
    if ENV_FILE is not None:
        log.info("Loaded secrets from %s", ENV_FILE.relative_to(BOT_ROOT))
    if not settings.token:
        where = (f"{ENV_FILE.relative_to(BOT_ROOT)} was found but has no DISCORD_TOKEN= line (or it is empty)"
                 if ENV_FILE else f"no secrets file was found in {BOT_ROOT} (looked for {', '.join(ENV_NAMES)})")
        raise SystemExit(
            "DISCORD_TOKEN is missing: " + where + ".\n"
            "Fix: in your host's File Manager, create a file named .env in the SAME folder as main.py with the line\n"
            "  DISCORD_TOKEN=your-new-token\n"
            "(plus GUILD_ID, OWNER_IDS, ERLC_SERVER_KEY, AI keys). Or set DISCORD_TOKEN as a startup/environment variable.\n"
            "Never put the token on GitHub.")
    if settings.token.count(".") != 2:
        log.warning("DISCORD_TOKEN doesn't look like a bot token (it should have two dots). Copy it again from the "
                    "Developer Portal → Bot → Reset Token.")
    bot = CSRPBot()
    async with bot:
        await bot.start(settings.token)


if __name__ == "__main__":
    setup_logging()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
