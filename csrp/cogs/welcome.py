"""Welcome new members with a banner card and give join roles."""
from __future__ import annotations

import discord
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg


class Welcome(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot:
            return
        roles = [r for r in [await self.bot.role("member"), await self.bot.role("unverified")] if r]
        if roles:
            try:
                await member.add_roles(*roles, reason="Joined the server")
            except discord.Forbidden:
                pass
        if not cfg("welcome", "enabled", default=True):
            return
        channel = await self.bot.channel("welcome")
        if channel is None:
            return
        text = cfg("welcome", "text", default="Welcome {mention}!").format(
            mention=member.mention, name=member.display_name, count=member.guild.member_count,
            verification=ui.ch(await self.bot.channel_id("verification")), server=ui.brand())
        p = ui.Panel("welcome")
        p.thumb_section(text, member.display_avatar.url)
        p.buttons(ui.link_button("Quick-Join", cfg("erlc", "quick_join_url", default=""), emoji="🎮"))
        view, files = p.build()
        try:
            await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(users=True))
        except discord.HTTPException:
            pass


async def setup(bot: CSRPBot):
    await bot.add_cog(Welcome(bot))
