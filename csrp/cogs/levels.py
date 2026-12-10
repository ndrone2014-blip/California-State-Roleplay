"""Levels: XP for chatting, level-up cards, rank cards, role rewards."""
from __future__ import annotations

import random
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import images, ui
from ..bot import CSRPBot, management_only
from ..settings import cfg


def xp_for_next(level: int) -> int:
    return 5 * level * level + 50 * level + 100


def level_from_xp(total: int) -> tuple[int, int, int]:
    """total XP -> (level, xp into this level, xp needed for the next level)"""
    level = 0
    while total >= xp_for_next(level):
        total -= xp_for_next(level)
        level += 1
    return level, total, xp_for_next(level)


class Levels(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None or not isinstance(message.author, discord.Member):
            return
        if message.channel.id in set(cfg("levels", "ignored_channels", default=[])):
            return
        if (message.content or "").startswith(cfg("bot", "prefix", default="-")):
            return
        uid = message.author.id
        row = await self.bot.db.one("SELECT * FROM levels WHERE user_id = ?", (uid,)) or {"xp": 0, "level": 0, "last_xp_at": 0, "messages": 0}
        now = time.time()
        if now - (row["last_xp_at"] or 0) < float(cfg("levels", "cooldown_seconds", default=60)):
            await self.bot.db.execute("INSERT INTO levels(user_id, messages) VALUES(?, 1) ON CONFLICT(user_id) DO UPDATE SET messages = messages + 1", (uid,))
            return
        gain = random.randint(int(cfg("levels", "xp_min", default=15)), int(cfg("levels", "xp_max", default=25)))
        total = row["xp"] + gain
        new_level = level_from_xp(total)[0]
        await self.bot.db.execute(
            "INSERT INTO levels(user_id, xp, level, messages, last_xp_at) VALUES(?,?,?,1,?) ON CONFLICT(user_id) DO UPDATE SET "
            "xp = excluded.xp, level = excluded.level, messages = levels.messages + 1, last_xp_at = excluded.last_xp_at",
            (uid, total, new_level, now))
        if new_level > row["level"]:
            await self.level_up(message.author, row["level"], new_level, message.channel)

    async def level_up(self, member: discord.Member, old: int, new: int, fallback) -> None:
        channel = await self.bot.channel("level_up") or fallback
        try:
            avatar = await member.display_avatar.replace(size=128, format="png").read()
        except discord.HTTPException:
            avatar = None
        card = images.level_up_card(avatar, member.display_name, old, new)
        try:
            await channel.send(f"{member.mention} Congratulations you have leveled up to level {new}!",
                               file=discord.File(card, filename="level_up.png"),
                               allowed_mentions=discord.AllowedMentions(users=True))
        except discord.HTTPException:
            pass
        rewards = await self.bot.db.get("levelroles", {})
        give = [member.guild.get_role(int(rid)) for lv, rid in rewards.items() if int(lv) <= new]
        give = [r for r in give if r and r not in member.roles]
        if give:
            try:
                await member.add_roles(*give, reason=f"Reached level {new}")
            except discord.Forbidden:
                pass

    @commands.hybrid_command(name="rank", aliases=["level", "xp"], description="Your level and XP")
    async def rank(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        member = member or ctx.author
        row = await self.bot.db.one("SELECT * FROM levels WHERE user_id = ?", (member.id,)) or {"xp": 0, "messages": 0}
        level, into, need = level_from_xp(row["xp"])
        pos = (await self.bot.db.one("SELECT COUNT(*) + 1 AS r FROM levels WHERE xp > ?", (row["xp"],)))["r"]
        try:
            avatar = await member.display_avatar.replace(size=256, format="png").read()
        except discord.HTTPException:
            avatar = None
        card = images.rank_card(avatar, member.display_name, level, into, need, pos, row["messages"])
        await ctx.reply(file=discord.File(card, filename="rank.png"), mention_author=False)

    @commands.hybrid_command(name="levels", aliases=["top", "leveltop"], description="Level leaderboard")
    async def levels(self, ctx: commands.Context):
        rows = await self.bot.db.all("SELECT user_id, xp, level FROM levels ORDER BY xp DESC LIMIT 10")
        medals = ["👑", "🥈", "🥉"]
        lines = [f"{medals[i] if i < 3 else f'`{i + 1}.`'} <@{r['user_id']}> — Level **{r['level']}** ({r['xp']:,} XP)"
                 for i, r in enumerate(rows)]
        p = ui.Panel("levels", footer=False)
        p.title("Level leaderboard", 3)
        p.text("\n".join(lines) or "Nobody has XP yet.")
        view, files = p.build(timeout=300)
        await ctx.reply(view=view, files=files, mention_author=False)

    @app_commands.command(name="setlevel", description="Set a member's level (management)")
    @management_only()
    async def setlevel(self, interaction: discord.Interaction, member: discord.Member, level: app_commands.Range[int, 0, 500]):
        total = sum(xp_for_next(i) for i in range(level))
        await self.bot.db.execute("INSERT INTO levels(user_id, xp, level) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                                  "xp = excluded.xp, level = excluded.level", (member.id, total, level))
        await ui.respond_text(interaction, "Level set", f"{member.mention} is now level **{level}**.", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Levels(bot))
