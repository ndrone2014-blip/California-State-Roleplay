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


# Welcome DM tour: (banner, title, text). {verification} {regulations} {sessions} {assistance} {code} {departments}
# {applications} {events} {boosters} {roleplay_info} {server} are filled in. Override the pages in config.toml [[tour]].
TOUR = [
    ("welcome", "Welcome to {server}!",
     "Hey {name}! Thanks for joining **{server}**, the most realistic California server in ER:LC.\n"
     "This quick tour shows you everything you need in about a minute. Press **Next** to start."),
    ("verification", "Step 1 · Verify",
     "Verify your Roblox account in {verification}. It links your Discord to your Roblox account and unlocks the rest "
     "of the server.\n-# Takes about 30 seconds."),
    ("regulations", "Step 2 · Read the rules",
     "Open {regulations} and read the **ER:LC Rules** and **Discord Rules**. They open privately with Previous / Next "
     "pages.\n**Most important:** serious roleplay, no RDM / VDM, follow staff, and don't ping the owner."),
    ("sessions", "Step 3 · Join a session",
     "Sessions are announced in {sessions}. Turn on **Session Notification** there to get pinged at every start-up.\n"
     "**Join code:** `{code}` — or press **Quick Join** on the sessions panel."),
    ("departments", "Step 4 · Join a department",
     "Want to be LAPD, CHP, LAFD, Caltrans or a dispatcher? Read about each one in {departments} and apply in "
     "{applications}. Applications happen in your DMs.\n-# 10-codes, callsigns and more are in {roleplay_info}."),
    ("tickets", "Step 5 · Need help?",
     "Open a ticket in {assistance} for questions, reports or appeals. Staff answer fast.\n"
     "In game, use `!mod` to call a moderator."),
    ("events", "Step 6 · Have fun",
     "Check {events} for events and giveaways, earn money with `/daily` and `/work`, and boost the server for perks in "
     "{boosters}.\n\n**That's it — see you in game!** 🌴"),
]


class Welcome(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("tour", self.on_tour)

    # ---------------------------------------------------------------- DM tour
    @staticmethod
    def tour_pages() -> list[tuple[str, str, str]]:
        custom = cfg("tour", "pages", default=[]) or []
        pages = [(p.get("banner", "welcome"), p.get("title", ""), p.get("text", "")) for p in custom if p.get("text")]
        return pages or TOUR

    async def tour_panel(self, user: discord.abc.User, page: int) -> ui.Panel:
        pages = self.tour_pages()
        page = max(0, min(page, len(pages) - 1))
        banner, title, text = pages[page]
        ch = self.bot.channel_id
        fill = {"name": getattr(user, "display_name", user.name), "server": ui.brand(),
                "code": cfg("erlc", "join_code", default="CALRPX")}
        for key in ("verification", "regulations", "sessions", "assistance", "departments", "applications", "events", "boosters",
                    "roleplay_info"):
            cid = await ch(key)
            fill[key] = f"<#{cid}>" if cid else f"the **{key.replace('_', ' ')}** channel"
        try:
            body = text.format(**fill)
            title = title.format(**fill)
        except (KeyError, IndexError):
            body = text
        p = ui.Panel(banner if (ui.BANNERS / f"{banner}.png").exists() else "welcome")
        p.title(title, 2)
        p.text(body)
        p.text(f"-# {ui.progress_bar(page + 1, len(pages), len(pages))} {page + 1}/{len(pages)}")
        buttons = [ui.button("Back", ui.cid("tour", "page", page - 1), emoji="csrp:up", disabled=page == 0)]
        if page < len(pages) - 1:
            buttons.append(ui.button("Next", ui.cid("tour", "page", page + 1), style=discord.ButtonStyle.primary, emoji="csrp:down"))
        else:
            buttons.append(ui.link_button("Quick Join", ui.quick_join_url(), emoji="csrp:game"))
        p.buttons(*buttons)
        return p

    async def send_tour(self, member: discord.abc.User) -> bool:
        try:
            view, files = (await self.tour_panel(member, 0)).build(timeout=None)
            await member.send(view=view, files=files)
            return True
        except discord.HTTPException:
            return False

    async def on_tour(self, interaction: discord.Interaction, args: list[str]) -> None:
        if args and args[0] == "start":        # "Server Tour" button on a panel: show it privately
            return await ui.respond(interaction, await self.tour_panel(interaction.user, 0))
        if len(args) < 2 or args[0] != "page":
            return
        page = int(args[1]) if args[1].lstrip("-").isdigit() else 0
        view, files = (await self.tour_panel(interaction.user, page)).build(timeout=None)
        await interaction.response.edit_message(view=view, attachments=files)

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
        p.buttons(ui.link_button("Quick-Join", ui.quick_join_url(), emoji="csrp:game"),
                  ui.button("Server Tour", ui.cid("tour", "start"), emoji="csrp:info"))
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
        if cfg("tour", "enabled", default=True):
            await self.send_tour(member)
        elif cfg("welcome", "dm", default=False):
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
        sent = await self.send_tour(interaction.user)
        await ui.respond_text(interaction, "Welcome DM tour", "Sent to your DMs." if sent else "I couldn't DM you (DMs closed).", ok=sent)


async def setup(bot: CSRPBot):
    await bot.add_cog(Welcome(bot))
