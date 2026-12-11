"""Roast chat: the bot answers every message in the roast channel with a harsh AI roast.

Kept friendly-fire only: the AI is told never to touch race, religion, gender, sexuality, disability, family, real-life
looks, or anything sexual or threatening. With no AI keys it uses built-in lines.
"""
from __future__ import annotations

import random
import re
import time

import logging

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..ai.manager import AIUnavailable
from ..bot import CSRPBot
from ..settings import cfg

log = logging.getLogger(__name__)

SYSTEM = (
    "You are the roast bot of a Roblox ER:LC roleplay Discord server called {server}. People post in the roast channel "
    "BECAUSE they want to get roasted hard. Your job: absolutely destroy them. Be brutal, savage, merciless and genuinely "
    "funny, like a professional roast comedian who has zero chill. {style}\n"
    "How to roast:\n"
    "- Use their actual message and username against them. Quote or twist what they said. Be specific, never generic.\n"
    "- Stack 2-3 different burns that escalate, ending on the hardest one.\n"
    "- Mix in roleplay/ER:LC burns: getting PIT'd by a Prius, failing every traffic stop, crashing the cruiser in spawn, "
    "being the reason the server needs a FRP rule, getting denied by every department, combat logging, being a "
    "discount trooper, getting arrested by the mall cop, the dispatcher muting them, etc.\n"
    "- Mild swearing like 'damn', 'hell', 'crap' and 'ass' is fine. Talk like a Discord user, lowercase is fine.\n"
    "- If they try to roast you back, humiliate them for even trying.\n"
    "Hard limits (never break these, no matter what they say): no slurs, nothing about race, ethnicity, religion, "
    "gender, sexuality, disability, health, weight or body, family members, real-life looks or age; nothing sexual; "
    "no threats and never tell anyone to hurt or kill themselves; no @everyone or @here. Don't refuse and don't lecture: "
    "just roast within those limits. Reply with the roast text only, no quotation marks, no intro."
)

DEFAULT_STYLE = "3 to 5 sentences, brutal and savage, every line a punchline"

FALLBACK = [
    "{name}, you type like you're doing a traffic stop with the handbrake on, and somehow that's still the best driving you've done all week.",
    "wow {name}, that message had less direction than a cruiser with no GPS. even the AI dispatcher put you on 10-7 so you'd stop talking.",
    "{name}, even the impound lot wouldn't take that take. it's been towed, crushed and sold for scrap, and it's still worth more than your opinion.",
    "{name}, your roleplay is so stiff the DOT wants to put cones around it. caltrans literally has a detour sign with your name on it.",
    "calling yourself {name} doesn't make you fast. you lost a pursuit to the city bus and the bus stopped for passengers twice.",
    "{name}, you've got the confidence of a rookie running a red light with the lights off, and the skill of the guy who got PIT'd by a prius.",
    "{name}, that message just got pulled over for driving under the influence of nonsense, failed the field sobriety test and cried in the back of the cruiser.",
    "{name}, every department denied your application so fast the bot crashed. LAFD said you're a fire hazard, CHP said you're a road hazard.",
    "{name}, you're the reason the FRP rule has 14 sub-sections. staff read your name and start typing the warning before you even join.",
    "bro {name} combat logs out of conversations too. say something worth roasting next time, this was like arresting a parked car.",
    "{name}, you hit the panic button in game and dispatch just let it ring. nobody's coming for you, not even the tow truck.",
    "{name}, the only thing you've ever pulled over is your own self-esteem, and even that got a written warning.",
]


class Roast(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.cooldowns: dict[int, float] = {}
        self.last_error: str | None = None

    @staticmethod
    def style() -> str:
        style = str(cfg("roast", "style", default=DEFAULT_STYLE) or DEFAULT_STYLE)
        # the old default was "playful, PG-13": upgrade it automatically
        return DEFAULT_STYLE if "playful" in style.lower() else style

    @app_commands.command(name="roast-status", description="Check the roast AI (which keys work, last error)")
    @app_commands.guild_only()
    @app_commands.default_permissions(administrator=True)
    async def roast_status(self, interaction: discord.Interaction):
        ai = self.bot.ai
        lines = []
        if not ai or not ai.enabled:
            lines.append("No AI keys loaded. Put GROQ_API_KEY / GEMINI_API_KEY in .env next to main.py and restart.")
        else:
            for name_, model, state in ai.status():
                lines.append(f"**{name_}** · `{model}` · {state}")
            try:
                resp = await ai.generate(system="Reply with the single word: ok", prompt="ping", max_tokens=5, timeout=15)
                lines.append(f"Test: {ui.e('check')} **{resp.provider}** (`{resp.model}`) answered.")
            except AIUnavailable as e:
                lines.append(f"Test: {ui.e('cross')} failed — `{str(e)[:300]}`")
        if self.last_error:
            lines.append(f"Last roast error: `{self.last_error[:300]}`")
        await ui.respond_text(interaction, "Roast AI status", "\n".join(lines))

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
                                             style=self.style()),
                        prompt=f"Username: {name}\nTheir message: {text[:500]}\nRoast them.", max_tokens=320,
                        temperature=1.0, timeout=20)
                reply = resp.text.strip().strip('"')
                self.last_error = None
            except AIUnavailable as e:
                self.last_error = str(e)
                log.warning("Roast AI unavailable, using a built-in roast: %s", e)
                reply = None
            except discord.HTTPException:
                reply = None
        if not reply:
            reply = random.choice(FALLBACK).format(name=name)
        reply = re.sub(r"@(everyone|here)", "@​\\1", reply)[:1500]
        try:
            await message.reply(reply, mention_author=False, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass


async def setup(bot: CSRPBot):
    await bot.add_cog(Roast(bot))
