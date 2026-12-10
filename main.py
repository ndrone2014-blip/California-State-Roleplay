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
    if not settings.token:
        raise SystemExit("DISCORD_TOKEN is missing. Copy .env.example to .env and fill it in.")
    bot = CSRPBot()
    async with bot:
        await bot.start(settings.token)


if __name__ == "__main__":
    setup_logging()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
