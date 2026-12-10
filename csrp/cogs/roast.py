"""Roast chat: the bot answers every message in the roast channel with a playful AI roast.

Kept friendly-fire only: the AI is told never to touch race, religion, gender, sexuality, disability, family, real-life
looks, or anything sexual or threatening. With no AI keys it uses built-in lines.
"""
from __future__ import annotations

import random
import re
import time

import discord
from discord.ext import commands

from ..ai.manager import AIUnavailable
from ..bot import CSRPBot
from ..settings import cfg

SYSTEM = (
    "You are the roast bot of a Roblox ER:LC roleplay Discord server called {server}. Someone posted in the roast channel; "
    "reply with a {style}. Roast only their message, their username/nickname, or their roleplay skills (bad driving, "
    "failing traffic stops, getting arrested, crashing patrol cars...). Never mention or hint at race, ethnicity, religion, "
    "gender, sexuality, disability, health, family members, real-life appearance or age, never anything sexual, violent or "
    "threatening, no slurs, no swearing stronger than 'dang'. Do not use @everyone or @here. Reply with the roast text only."
)

FALLBACK = [
    "{name}, you type like you're doing a traffic stop with the handbrake on.",
    "wow {name}, that message had less direction than a cruiser with no GPS.",
    "{name}, even the impound lot wouldn't take that take.",
    "{name}, your roleplay is so stiff the DOT wants to put cones around it.",
    "calling yourself {name} doesn't make you fast, you still lose pursuits to the bus.",
    "{name}, you've got the confidence of a rookie running a red light with lights off.",
    "{name}, that message just got pulled over for driving under the influence of nonsense.",
]


class Roast(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.cooldowns: dict[int, float] = {}

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return
        roast_id = await self.bot.channel_id("roast")
        if not roast_id or message.channel.id != roast_id:
            return
        text = (message.content or "").strip()
        if not text or text.startswith(cfg("bot", "prefix", default="-")):
            return
        now = time.time()
        if now - self.cooldowns.get(message.author.id, 0) < float(cfg("roast", "cooldown_seconds", default=8)):
            return
        self.cooldowns[message.author.id] = now
        name = message.author.display_name
        reply = None
        if self.bot.ai and self.bot.ai.enabled:
            try:
                async with message.channel.typing():
                    resp = await self.bot.ai.generate(
                        system=SYSTEM.format(server=cfg("branding", "server_name", default="California State Roleplay"),
                                             style=cfg("roast", "style", default="short, witty, playful roast")),
                        prompt=f"Username: {name}\nTheir message: {text[:500]}", max_tokens=160, temperature=0.9, timeout=12)
                reply = resp.text.strip().strip('"')
            except (AIUnavailable, discord.HTTPException):
                reply = None
        if not reply:
            reply = random.choice(FALLBACK).format(name=name)
        reply = re.sub(r"@(everyone|here)", "@​\\1", reply)[:900]
        try:
            await message.reply(reply, mention_author=False, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass


async def setup(bot: CSRPBot):
    await bot.add_cog(Roast(bot))
