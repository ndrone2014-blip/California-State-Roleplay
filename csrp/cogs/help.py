"""/help — an interactive guide to EVERY command.

The list is built live from the bot's own commands (slash commands, their sub-commands and the `-` prefix commands),
so it can never be out of date: when a command is added or renamed, /help shows it automatically.
Also: `-help`, `-ping`, `-about`, and the admin-only `-sync`.
"""
from __future__ import annotations

import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg

# category key -> (emoji, title, short description, modules that belong to it)
CATEGORIES: dict[str, tuple[str, str, str, tuple[str, ...]]] = {
    "start": ("🌴", "Getting Started", "Verification, information, rules and the basics",
              ("information", "verification", "regulations", "rpinfo", "welcome", "help", "suggestions", "community")),
    "sessions": ("🚓", "Sessions & ER:LC", "Sessions, live map, mod calls, priority, vehicle checks and alerts",
                 ("sessions", "session_tools", "erlc_tools", "erlc_events", "erlc_plus")),
    "roleplay": ("🚨", "Dispatch & Roleplay", "911, units, records, IDs, warrants, court, news and radio",
                 ("dispatch", "roleplay", "rp_tools", "departments", "news", "voice")),
    "economy": ("💵", "Economy & Life", "Jobs, store, fishing, market, crypto — all with the - prefix",
                ("economy", "life", "crews", "levels", "challenge")),
    "community": ("🎉", "Community & Fun", "Events, giveaways, boosters, partnerships and roasts",
                  ("events", "giveaways", "boosters", "partnerships", "roast", "marketplace")),
    "support": ("🎫", "Support & Applications", "Tickets, applications and ban appeals",
                ("tickets", "applications", "appeals")),
    "staff": ("🛡️", "Staff & Moderation", "Moderation, shifts, LOA, rosters, trainings and security",
              ("moderation", "staff", "staff_tools", "shifts", "logs", "antiping", "security", "honeypot", "guard")),
    "admin": ("⚙️", "Admin & Setup", "Setting the bot up, panels, backups and health checks",
              ("setup", "maintenance")),
}
PAGE_CHARS = 2600


def module_of(cmd) -> str:
    mod = getattr(cmd, "module", None) or getattr(getattr(cmd, "callback", None), "__module__", "") or ""
    return mod.rsplit(".", 1)[-1]


class Help(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.started = time.time()
        bot.route("help", self.on_component)

    # ---------------------------------------------------------------- collecting commands
    def lines_for(self, key: str) -> list[str]:
        mods = CATEGORIES[key][3]
        prefix = cfg("bot", "prefix", default="-")
        slash, pref = [], []
        for cmd in self.bot.tree.get_commands():
            if isinstance(cmd, app_commands.ContextMenu):
                continue
            subs = [c for c in cmd.walk_commands() if isinstance(c, app_commands.Command)] if isinstance(cmd, app_commands.Group) else [cmd]
            for c in subs:
                if module_of(c) in mods or module_of(cmd) in mods:
                    slash.append(f"`/{c.qualified_name}` — {c.description}")
        for cmd in self.bot.walk_commands():
            if cmd.hidden or module_of(cmd) not in mods or cmd.name in ("sync",):
                continue
            alias = f" (`{prefix}{cmd.aliases[0]}`)" if cmd.aliases and not cmd.parent else ""
            desc = cmd.description or ((cmd.help or "").splitlines() or ["—"])[0]
            pref.append(f"`{prefix}{cmd.qualified_name}`{alias} — {desc}")
        out = []
        if slash:
            out.append("**Slash commands**")
            out += sorted(slash)
        if pref:
            out.append(f"**Prefix commands** (type them in chat, starting with `{prefix}`)")
            out += pref
        return out

    def pages_for(self, key: str) -> list[str]:
        pages, cur = [], ""
        for line in self.lines_for(key) or ["No commands here — this part works with buttons on its panel."]:
            if cur and len(cur) + len(line) + 1 > PAGE_CHARS:
                pages.append(cur)
                cur = ""
            cur += line + "\n"
        pages.append(cur)
        return pages

    def count(self) -> tuple[int, int]:
        top = [c for c in self.bot.tree.get_commands() if not isinstance(c, app_commands.ContextMenu)]
        return len(top), len([c for c in self.bot.walk_commands() if not c.hidden])

    # ---------------------------------------------------------------- panels
    def select(self, current: Optional[str] = None) -> discord.ui.Select:
        return discord.ui.Select(custom_id=ui.cid("help", "cat"), placeholder="Choose a category", options=[
            discord.SelectOption(label=title, value=k, emoji=emoji, description=desc[:100], default=k == current)
            for k, (emoji, title, desc, _) in CATEGORIES.items()])

    def home(self) -> ui.Panel:
        slash, prefix_n = self.count()
        prefix = cfg("bot", "prefix", default="-")
        p = ui.Panel("help")
        p.title(f"{ui.e('logo')} {ui.brand()} — Help Center", 2)
        p.quote(f"Welcome! Pick a category below to see **every command** with a short explanation.\n"
                f"Slash commands start with `/`. Economy and fun commands start with `{prefix}` — try `{prefix}commands`.")
        p.text("\n".join(f"{emoji} **{title}** — {desc}" for emoji, title, desc, _ in CATEGORIES.values()))
        ai = ", ".join(n for n, _, _ in self.bot.ai.status()) if self.bot.ai else ""
        p.text(f"-# {slash} slash commands · {prefix_n} prefix commands · latency {round(self.bot.latency * 1000)} ms · "
               f"online since <t:{int(self.started)}:R> · AI: {ai or 'off'} · ER:LC: {'connected' if self.bot.erlc else 'not set'}")
        credit = cfg("branding", "credit", default="")
        if credit:
            p.text(f"-# {credit}")
        p.sep()
        p.select(self.select())
        return p

    def category(self, key: str, page: int = 0) -> ui.Panel:
        emoji, title, desc, _ = CATEGORIES[key]
        pages = self.pages_for(key)
        page = max(0, min(page, len(pages) - 1))
        p = ui.Panel("help")
        p.title(f"{emoji} {title}", 2)
        p.quote(desc)
        p.text(pages[page])
        p.sep()
        p.select(self.select(key))
        p.buttons(ui.button("Home", ui.cid("help", "home"), emoji="csrp:info"),
                  ui.button("Previous", ui.cid("help", "page", key, page - 1), emoji="csrp:up", disabled=page == 0) if len(pages) > 1 else None,
                  ui.button("Next", ui.cid("help", "page", key, page + 1), emoji="csrp:down",
                            disabled=page >= len(pages) - 1) if len(pages) > 1 else None)
        return p

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "cat":
            panel = self.category(((interaction.data or {}).get("values") or ["start"])[0])
        elif action == "page" and len(args) > 2 and args[1] in CATEGORIES:
            panel = self.category(args[1], int(args[2]) if args[2].lstrip("-").isdigit() else 0)
        else:
            panel = self.home()
        view, files = panel.build(timeout=600)
        await interaction.response.edit_message(view=view, attachments=files)

    # ---------------------------------------------------------------- commands
    @app_commands.command(name="help", description="Every command the bot has, by category")
    async def help(self, interaction: discord.Interaction):
        await ui.respond(interaction, self.home())

    @commands.command(name="help", aliases=["h"], description="Every command the bot has, by category")
    async def help_prefix(self, ctx: commands.Context):
        view, files = self.home().build(timeout=600)
        await ctx.reply(view=view, files=files, mention_author=False)

    @commands.command(name="ping", description="Check the bot's latency")
    async def ping(self, ctx: commands.Context):
        await ctx.reply(f"🏓 Pong! **{round(self.bot.latency * 1000)} ms**", mention_author=False)

    @commands.command(name="about", aliases=["botinfo"], description="About this bot")
    async def about(self, ctx: commands.Context):
        ai = ", ".join(n for n, _, _ in self.bot.ai.status()) if self.bot.ai else ""
        p = ui.card(f"{ui.brand()} Bot", banner="about", footer=True, lines=[
            f"**Online since:** <t:{int(self.started)}:R>", f"**Latency:** {round(self.bot.latency * 1000)} ms",
            f"**ER:LC:** {'connected' if self.bot.erlc else 'not configured'}", f"**AI:** {ai or 'off (no AI keys)'}",
            cfg("branding", "credit", default="")])
        view, files = p.build(timeout=300)
        await ctx.reply(view=view, files=files, mention_author=False)


class Sync(commands.Cog):
    """Type -sync (or @Bot sync) as an admin to re-register the slash commands right away."""

    def __init__(self, bot: CSRPBot):
        self.bot = bot

    @commands.command(name="sync", hidden=True)
    @commands.guild_only()
    async def sync(self, ctx: commands.Context):
        if not await self.bot.has_role(ctx.author, "management"):
            return await ctx.reply("❌ Only admins can sync commands.", mention_author=False)
        msg = await ctx.reply("⏳ Syncing slash commands…", mention_author=False)
        report = await self.bot.sync_commands()
        await msg.edit(content="✅ Slash commands synced:\n" + "\n".join(f"• {r}" for r in report)
                       + "\n-# If they still don't show, fully close and reopen Discord (Ctrl+R on PC).")


async def setup(bot: CSRPBot):
    await bot.add_cog(Help(bot))
    await bot.add_cog(Sync(bot))
