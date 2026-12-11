"""Welcome and goodbye messages (banner cards with the member's avatar), plus join roles."""
from __future__ import annotations

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, management_only
from ..settings import cfg


def ordinal(n: int) -> str:
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n:,}{suffix}"


class Welcome(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot

    async def fmt(self, text: str, member: discord.abc.User, guild: discord.Guild) -> str:
        count = guild.member_count or 0
        return text.format(mention=member.mention, name=getattr(member, "display_name", member.name), user=member.name,
                           count=count, ordinal=ordinal(count), server=ui.brand(),
                           verification=ui.ch(await self.bot.channel_id("verification")),
                           regulations=ui.ch(await self.bot.channel_id("regulations")),
                           sessions=ui.ch(await self.bot.channel_id("sessions")),
                           assistance=ui.ch(await self.bot.channel_id("assistance")),
                           code=cfg("erlc", "join_code", default="CALRPX"))

    async def welcome_panel(self, member: discord.Member) -> ui.Panel:
        g = member.guild
        text = await self.fmt(cfg("welcome", "text", default=(
            "### {mention} Welcome to {server}!\nYou are our **{ordinal}** member. We're glad you're here!")), member, g)
        p = ui.Panel("welcome")
        p.thumb_section(text, member.display_avatar.url)
        steps = await self.fmt(cfg("welcome", "steps", default=(
            "**1.** Verify your Roblox account in {verification}\n"
            "**2.** Read the rules in {regulations}\n"
            "**3.** Join a session in {sessions} — code `{code}`\n"
            "**4.** Need help? Open a ticket in {assistance}")), member, g)
        p.sep()
        p.text(f"### {ui.e('info')} Getting started\n{steps}")
        age = discord.utils.utcnow() - member.created_at
        p.text(f"-# Account created <t:{int(member.created_at.timestamp())}:R>"
               + (f" {ui.e('warning')} new account" if age.days < 7 else ""))
        p.buttons(ui.link_button("Quick-Join", cfg("erlc", "quick_join_url", default=""), emoji="csrp:game"))
        return p

    async def goodbye_panel(self, member: discord.Member) -> ui.Panel:
        g = member.guild
        text = await self.fmt(cfg("welcome", "goodbye_text", default=(
            "### Goodbye, {name}!\n**{user}** has left **{server}**. We hope to see you again soon!\n"
            "We now have **{count}** members.")), member, g)
        p = ui.Panel("goodbye")
        p.thumb_section(text, member.display_avatar.url)
        if member.joined_at:
            p.text(f"-# Joined <t:{int(member.joined_at.timestamp())}:R>")
        return p

    async def post(self, key: str, panel: ui.Panel, mention: bool) -> None:
        channel = await self.bot.channel(key)
        if channel is None and key == "goodbye":
            channel = await self.bot.channel("welcome")
        if channel is None:
            return
        view, files = panel.build()
        try:
            await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(users=mention))
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot or self.bot.guild is None or member.guild.id != self.bot.guild.id:
            return
        roles = [r for r in [await self.bot.role("member"), await self.bot.role("unverified")] if r]
        if roles:
            try:
                await member.add_roles(*roles, reason="Joined the server")
            except discord.Forbidden:
                pass
        if cfg("welcome", "enabled", default=True):
            await self.post("welcome", await self.welcome_panel(member), True)
        if cfg("welcome", "dm", default=False):
            try:
                view, files = (await self.welcome_panel(member)).build()
                await member.send(view=view, files=files)
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        if member.bot or self.bot.guild is None or member.guild.id != self.bot.guild.id:
            return
        if cfg("welcome", "goodbye_enabled", default=True):
            await self.post("goodbye", await self.goodbye_panel(member), False)

    @app_commands.command(name="welcome-test", description="Preview the welcome and goodbye messages (management)")
    @app_commands.guild_only()
    @management_only()
    async def welcome_test(self, interaction: discord.Interaction):
        await ui.respond(interaction, await self.welcome_panel(interaction.user))
        await ui.respond(interaction, await self.goodbye_panel(interaction.user))


async def setup(bot: CSRPBot):
    await bot.add_cog(Welcome(bot))
