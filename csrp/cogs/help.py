"""/help, /about and /ping."""
from __future__ import annotations

import time

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg

SECTIONS = [
    ("csrp:siren Dispatch", "`/911` call 911 · `/calls` active incidents · `/unit register` · `/unit status` · `/unit attach` · "
                   "`/backup` · `/bolo add` · `/incident view|update|close`\nOr just type in the dispatch channel."),
    ("csrp:money Economy", "`{p}bal` · `{p}dep` · `{p}with` · `{p}pay` · `{p}daily` · `{p}weekly` · `{p}work` · `{p}crime` · `{p}rob` · "
                  "`{p}cf` · `{p}rich`"),
    ("csrp:chart_up Crypto", "`{p}market` · `{p}buy <coin> <amount>` · `{p}sell <coin> <amount>` · `{p}chart <coin>` · `{p}portfolio`"),
    ("csrp:star Levels & challenge", "`{p}rank` · `{p}levels` · `{p}messages`"),
    ("csrp:game ER:LC", "`/erlc status` · `/erlc players` · `/erlc player` · `/erlc wanted` · `/erlc staff` · staff: `/erlc command` · "
                       "`/erlc announce` · `/erlc kick` · `/erlc ban`"),
    ("csrp:gavel Roleplay records", "`/record arrest` · `/record citation` · `/record warning` · `/record lookup` · "
                                    "`/vehicle register` · `/vehicle lookup` · `/vehicle stolen` · `/vehicle list`"),
    ("csrp:application Applications", "`/apply` — LAPD, CHP, LAFD, Caltrans, Communications or Staff. The questions are asked in your DMs."),
    ("csrp:megaphone Community", "`/suggest` · giveaways (`/giveaway start|end|reroll`) · Regulations & Departments panels · `/whois`"),
    ("csrp:calendar Events", "`/event list` · staff: `/event create` (RSVP buttons + reminder + Discord event) · `/event start|end|cancel` · "
                             "`/event attendees`"),
    ("csrp:radio Dispatch radio", "Dispatch channel: 911 calls, `10-8`, `10-11 traffic stop at …`, `highest priority call`, `active calls`, "
                                  "`available units`, `note on 5: …` · staff: `/voice join` · `/voice leave` · `/voice say` · `/voice status`"),
    ("csrp:rules LA News", "staff: `/news write` (AI front page, you approve it) · `/news post` (write your own)"),
    ("csrp:partner Partnerships", "Partnerships panel → **Apply** (25+ members) · `/partnership list` · management: `/partnership end`"),
    ("csrp:clock Sessions (staff)", "`/session startup` · `/session shutdown` · `/session boost` · `/session vote` · `/session history`"),
    ("csrp:stopwatch Shifts", "Shift panel buttons or `/shift start|break|end|stats` · `/shift leaderboard` · `/shift active` · "
                             "management: `/shift quota|adjust|force-end|reset`"),
    ("csrp:shield Staff", "`/warn` · `/warnings` · `/timeout` · `/kick` · `/ban` · `/purge` · "
                         "`/case` · `/modlogs` · `/ticket add|remove|rename|close|stats` · `/loa request|end|list` · `/staff profile|infractions`"),
    ("csrp:crown Management", "`/staff promote` · `/staff demote` · `/staff infract` · `/staff revoke` · LOA approvals"),
    ("csrp:lock Admin", "`/setup channel` · `/setup role` · `/setup view` · `/setup selfrole-add` · `/setup levelrole` · "
                "`/setup emojis` · `/panel send` · `/panel send-all` · `/applications toggle` · `/economy give|take|reset` · `/challenge reset`"),
    ("csrp:log Logs & anti-ping", "`/logs setup` (creates every log channel) · `/logs view|route|disable` · "
                                  "`/antiping protect|unprotect|protect-role|bypass|view|reset` · `/welcome-test`"),
]


class Help(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.started = time.time()

    @app_commands.command(name="help", description="Everything the bot can do")
    async def help(self, interaction: discord.Interaction):
        prefix = cfg("bot", "prefix", default="-")
        p = ui.Panel("dashboard")
        p.title(f"{ui.e('logo')} {ui.brand()} — Commands", 2)
        for title, body in SECTIONS:
            icon, _, name = title.partition(" ")
            p.text(f"**{ui.emo(icon)} {name}**\n{body.format(p=prefix)}")
        p.text(f"-# {cfg('branding', 'credit', default='')}")
        await ui.respond(interaction, p)

    @app_commands.command(name="about", description="About this bot")
    async def about(self, interaction: discord.Interaction):
        ai = ", ".join(n for n, _, _ in self.bot.ai.status()) if self.bot.ai else ""
        p = ui.card(f"{ui.brand()} Bot", lines=[
            f"**Uptime:** since <t:{int(self.started)}:R>",
            f"**Latency:** {round(self.bot.latency * 1000)} ms",
            f"**ER:LC:** {'connected' if self.bot.erlc else 'not configured'}",
            f"**AI:** {ai or 'local only (no AI keys)'}",
            cfg("branding", "credit", default=""),
        ], banner="dashboard")
        await ui.respond(interaction, p)

    @app_commands.command(name="ping", description="Check the bot's latency")
    async def ping(self, interaction: discord.Interaction):
        await ui.respond_text(interaction, "🏓 Pong!", f"{round(self.bot.latency * 1000)} ms", ok=True)


class Sync(commands.Cog):
    """Type -sync (or @Bot sync) as an admin to re-register the slash commands right away."""

    def __init__(self, bot: CSRPBot):
        self.bot = bot

    @commands.command(name="sync")
    @commands.guild_only()
    async def sync(self, ctx: commands.Context):
        if not await self.bot.has_role(ctx.author, "management"):
            return await ctx.reply("❌ Only admins can sync commands.", mention_author=False)
        msg = await ctx.reply("⏳ Syncing slash commands…", mention_author=False)
        report = await self.bot.sync_commands()
        await msg.edit(content="✅ Slash commands synced:\n" + "\n".join(f"• {r}" for r in report)
                       + "\n-# If they still don't show, fully close and reopen Discord (Ctrl+R on PC).")


async def setup(bot: CSRPBot):
    await bot.add_cog(Sync(bot))
    await bot.add_cog(Help(bot))
