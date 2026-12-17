"""Moderation: warn, timeout, kick, ban, unban, purge, slowmode.

Every action gets a case number, is logged to mod_logs, and the member gets a DM card with the case, the reason and how
to appeal. Kicks and bans DM *before* the action (afterwards the bot can no longer reach them). Warnings can trigger an
automatic timeout (config: [moderation] auto_timeout_warnings).
"""
from __future__ import annotations

import time
from datetime import timedelta
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, staff_only
from ..settings import cfg
from ..util import fmt_duration

DURATIONS = [app_commands.Choice(name=n, value=v) for n, v in [
    ("5 minutes", 300), ("15 minutes", 900), ("1 hour", 3600), ("6 hours", 21600), ("12 hours", 43200), ("1 day", 86400),
    ("3 days", 259200), ("1 week", 604800)]]
ACTION = {  # verb shown to the member, emoji, colour
    "warn": ("warned", "warning", 0xFAA61A), "timeout": ("timed out", "clock", 0xF47B20), "kick": ("kicked", "gavel", 0xED4245),
    "ban": ("banned", "gavel", 0xA12D2F), "unban": ("unbanned", "check", 0x3BA55D), "untimeout": ("un-timed out", "check", 0x3BA55D),
}


class Moderation(commands.Cog):
    mod = app_commands.Group(name="mod", description="Moderation: warn, timeout, kick, ban, purge…", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot

    # ================================================================ shared
    async def case(self, action: str, target: discord.abc.User, mod: discord.abc.User, reason: str, duration: Optional[int] = None) -> int:
        return await self.bot.db.execute("INSERT INTO mod_cases(user_id, mod_id, action, reason, duration, at) VALUES(?,?,?,?,?,?)",
                                         (target.id, mod.id, action, reason[:500], duration, time.time()))

    def dm_card(self, action: str, case_id: int, reason: str, mod: discord.abc.User, extra: list[str]) -> ui.Panel:
        verb, icon, color = ACTION[action]
        lines = [f"**Case:** #{case_id}", f"**Reason:** {reason or 'No reason given'}"]
        if cfg("moderation", "show_moderator", default=True):
            lines.append(f"**Moderator:** {mod}")
        lines += extra
        p = ui.Panel("warning" if action == "warn" else "moderation", accent_color=color)
        p.title(f"{ui.e(icon)} You have been {verb} in {ui.brand()}", 3)
        p.quote("\n".join(x for x in lines if x))
        appeal = cfg("moderation", "appeal_text", default="")
        if action == "ban" and cfg("appeals", "enabled", default=True):
            p.text("**Think this ban was a mistake?** Press **Appeal this ban** below. Be honest and explain what happened.")
            p.buttons(ui.button("Appeal this ban", ui.cid("appeal", "start", case_id), style=discord.ButtonStyle.primary,
                                emoji="csrp:rules"))
        elif appeal and action in {"warn", "timeout", "kick", "ban"}:
            p.text(f"**How to appeal**\n{appeal}")
        p.text(f"-# <t:{int(time.time())}:f>")
        return p

    async def dm(self, target: discord.abc.User, card: ui.Panel) -> bool:
        try:
            view, files = card.build(timeout=None)
            await target.send(view=view, files=files)
            return True
        except (discord.Forbidden, discord.HTTPException):
            return False

    async def log(self, action: str, case_id: int, target: discord.abc.User, mod: discord.abc.User, reason: str,
                  extra: list[str], dm_ok: Optional[bool]) -> None:
        _, icon, color = ACTION[action]
        p = ui.Panel("moderation", accent_color=color)
        p.thumb_section(f"### {ui.e(icon)} {action.title()} · Case #{case_id}\n"
                        f"**Member:** {target.mention} (`{target.id}`)\n**Moderator:** {mod.mention}",
                        target.display_avatar.url)
        p.quote("\n".join([f"**Reason:** {reason or 'No reason given'}"] + extra
                          + ([f"**DM sent:** {'yes' if dm_ok else 'no (DMs closed)'}"] if dm_ok is not None else [])))
        await self.bot.log_to("mod_logs", p)

    def can_act(self, mod: discord.Member, target: discord.Member) -> Optional[str]:
        if target.id == mod.id:
            return "You can't do that to yourself."
        if target.bot:
            return "You can't do that to a bot."
        if target.id == mod.guild.owner_id:
            return "You can't do that to the server owner."
        if target.top_role >= mod.top_role and mod.id != mod.guild.owner_id:
            return "That member's role is equal to or higher than yours."
        if target.top_role >= mod.guild.me.top_role:
            return "That member's role is higher than mine. Move my role up in Server Settings → Roles."
        return None

    async def done(self, interaction: discord.Interaction, title: str, body: str, dm_ok: Optional[bool]) -> None:
        note = "" if dm_ok is None else ("\n-# They were notified by DM." if dm_ok else "\n-# Their DMs are closed, so they weren't notified.")
        await ui.respond_text(interaction, title, body + note, ok=True)

    # ================================================================ commands
    @mod.command(name="warn", description="Warn a member (they get a DM)")
    @staff_only()
    async def warn(self, interaction: discord.Interaction, member: discord.Member, reason: str):
        if (err := self.can_act(interaction.user, member)):
            return await ui.respond_text(interaction, "Can't do that", err, ok=False)
        await self.bot.db.execute("INSERT INTO warnings(user_id, mod_id, reason, at) VALUES(?,?,?,?)",
                                  (member.id, interaction.user.id, reason[:500], time.time()))
        count = (await self.bot.db.one("SELECT COUNT(*) AS n FROM warnings WHERE user_id = ?", (member.id,)))["n"]
        cid = await self.case("warn", member, interaction.user, reason)
        threshold = int(cfg("moderation", "auto_timeout_warnings", default=3) or 0)
        auto = bool(threshold) and count % threshold == 0
        mins = int(cfg("moderation", "auto_timeout_minutes", default=60))
        extra = [f"**Total warnings:** {count}"]
        if auto:
            extra.append(f"**Automatic timeout:** {fmt_duration(mins * 60)} ({count} warnings)")
        dm_ok = await self.dm(member, self.dm_card("warn", cid, reason, interaction.user, extra))
        if auto:
            try:
                await member.timeout(timedelta(minutes=mins), reason=f"Automatic: {count} warnings")
                await self.case("timeout", member, self.bot.user, f"Automatic: {count} warnings", mins * 60)
            except discord.HTTPException:
                extra.append("**Automatic timeout:** failed (missing permission)")
        await self.log("warn", cid, member, interaction.user, reason, extra, dm_ok)
        await self.done(interaction, "Member warned", f"{member.mention} — case #{cid}, {count} warning(s) total.", dm_ok)

    @mod.command(name="warnings", description="A member's warnings")
    @staff_only()
    async def warnings(self, interaction: discord.Interaction, member: discord.Member):
        rows = await self.bot.db.all("SELECT * FROM warnings WHERE user_id = ? ORDER BY id DESC LIMIT 20", (member.id,))
        lines = [f"`#{r['id']}` <t:{int(r['at'])}:d> by <@{r['mod_id']}> — {r['reason']}" for r in rows]
        await ui.respond(interaction, ui.card(f"{ui.e('warning')} Warnings — {member.display_name}", "\n".join(lines) or "No warnings. ✅",
                                              banner="moderation", footer=True))

    @mod.command(name="delwarn", description="Delete a warning by its number")
    @staff_only()
    async def delwarn(self, interaction: discord.Interaction, warning_id: int):
        row = await self.bot.db.one("SELECT * FROM warnings WHERE id = ?", (warning_id,))
        if not row:
            return await ui.respond_text(interaction, "Not found", ok=False)
        await self.bot.db.execute("DELETE FROM warnings WHERE id = ?", (warning_id,))
        await ui.respond_text(interaction, "Warning deleted", f"`#{warning_id}` for <@{row['user_id']}>", ok=True)

    @mod.command(name="timeout", description="Time a member out (they get a DM)")
    @staff_only()
    @app_commands.choices(duration=DURATIONS)
    async def timeout(self, interaction: discord.Interaction, member: discord.Member, duration: int, reason: Optional[str] = None):
        if (err := self.can_act(interaction.user, member)):
            return await ui.respond_text(interaction, "Can't do that", err, ok=False)
        reason = reason or "No reason given"
        await member.timeout(timedelta(seconds=duration), reason=reason)
        cid = await self.case("timeout", member, interaction.user, reason, duration)
        extra = [f"**Duration:** {fmt_duration(duration)}", f"**Ends:** <t:{int(time.time() + duration)}:R>"]
        dm_ok = await self.dm(member, self.dm_card("timeout", cid, reason, interaction.user, extra))
        await self.log("timeout", cid, member, interaction.user, reason, extra, dm_ok)
        await self.done(interaction, "Member timed out", f"{member.mention} for {fmt_duration(duration)} — case #{cid}.", dm_ok)

    @mod.command(name="untimeout", description="Remove a timeout")
    @staff_only()
    async def untimeout(self, interaction: discord.Interaction, member: discord.Member, reason: Optional[str] = None):
        reason = reason or "No reason given"
        await member.timeout(None, reason=reason)
        cid = await self.case("untimeout", member, interaction.user, reason)
        dm_ok = await self.dm(member, self.dm_card("untimeout", cid, reason, interaction.user, []))
        await self.log("untimeout", cid, member, interaction.user, reason, [], dm_ok)
        await self.done(interaction, "Timeout removed", f"{member.mention} — case #{cid}.", dm_ok)

    @mod.command(name="kick", description="Kick a member (they get a DM first)")
    @staff_only()
    async def kick(self, interaction: discord.Interaction, member: discord.Member, reason: Optional[str] = None):
        if (err := self.can_act(interaction.user, member)):
            return await ui.respond_text(interaction, "Can't do that", err, ok=False)
        reason = reason or "No reason given"
        cid = await self.case("kick", member, interaction.user, reason)
        invite = cfg("moderation", "rejoin_invite", default="")
        dm_ok = await self.dm(member, self.dm_card("kick", cid, reason, interaction.user, [f"**Rejoin:** {invite}"] if invite else []))
        await member.kick(reason=f"Case #{cid}: {reason}")
        await self.log("kick", cid, member, interaction.user, reason, [], dm_ok)
        await self.done(interaction, "Member kicked", f"{member} — case #{cid}.", dm_ok)

    @mod.command(name="ban", description="Ban a member (they get a DM first)")
    @staff_only()
    async def ban(self, interaction: discord.Interaction, member: discord.Member, reason: Optional[str] = None,
                  delete_messages_days: app_commands.Range[int, 0, 7] = 0):
        if (err := self.can_act(interaction.user, member)):
            return await ui.respond_text(interaction, "Can't do that", err, ok=False)
        reason = reason or "No reason given"
        cid = await self.case("ban", member, interaction.user, reason)
        dm_ok = await self.dm(member, self.dm_card("ban", cid, reason, interaction.user, ["**Duration:** permanent"]))
        await member.ban(reason=f"Case #{cid}: {reason}", delete_message_seconds=delete_messages_days * 86400)
        await self.log("ban", cid, member, interaction.user, reason, [], dm_ok)
        await self.done(interaction, "Member banned", f"{member} — case #{cid}.", dm_ok)

    @mod.command(name="unban", description="Unban a user by ID")
    @staff_only()
    async def unban(self, interaction: discord.Interaction, user_id: str, reason: Optional[str] = None):
        if not user_id.strip().isdigit():
            return await ui.respond_text(interaction, "Invalid ID", "Paste the user's numeric ID.", ok=False)
        try:
            user = await self.bot.fetch_user(int(user_id))
            await interaction.guild.unban(user, reason=reason)
        except discord.NotFound:
            return await ui.respond_text(interaction, "Not banned", "That user isn't banned (or doesn't exist).", ok=False)
        reason = reason or "No reason given"
        cid = await self.case("unban", user, interaction.user, reason)
        invite = cfg("moderation", "rejoin_invite", default="")
        dm_ok = await self.dm(user, self.dm_card("unban", cid, reason, interaction.user, [f"**Rejoin:** {invite}"] if invite else []))
        await self.log("unban", cid, user, interaction.user, reason, [], dm_ok)
        await self.done(interaction, "User unbanned", f"{user} — case #{cid}.", dm_ok)

    @mod.command(name="case", description="Look up a moderation case")
    @staff_only()
    async def case_cmd(self, interaction: discord.Interaction, case_id: int):
        r = await self.bot.db.one("SELECT * FROM mod_cases WHERE id = ?", (case_id,))
        if not r:
            return await ui.respond_text(interaction, "Not found", f"No case #{case_id}.", ok=False)
        icon = ACTION.get(r["action"], ACTION["warn"])[1]
        await ui.respond(interaction, ui.card(f"{ui.e(icon)} Case #{case_id} — {r['action'].title()}", banner="moderation", footer=True,
                                              lines=[f"**Member:** <@{r['user_id']}> (`{r['user_id']}`)", f"**Moderator:** <@{r['mod_id']}>",
                                                     f"**Reason:** {r['reason']}",
                                                     f"**Duration:** {fmt_duration(r['duration'])}" if r["duration"] else "",
                                                     f"**When:** <t:{int(r['at'])}:f>"]))

    @mod.command(name="history", description="A member's moderation history")
    @staff_only()
    async def modlogs(self, interaction: discord.Interaction, member: discord.User):
        rows = await self.bot.db.all("SELECT * FROM mod_cases WHERE user_id = ? ORDER BY id DESC LIMIT 20", (member.id,))
        lines = [f"`#{r['id']}` **{r['action']}** <t:{int(r['at'])}:d> by <@{r['mod_id']}> — {r['reason'][:80]}" for r in rows]
        await ui.respond(interaction, ui.card(f"{ui.e('gavel')} Mod history — {member}", "\n".join(lines) or "Clean record. ✅",
                                              banner="moderation", footer=True))

    @mod.command(name="purge", description="Delete recent messages in this channel")
    @staff_only()
    async def purge(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100], member: Optional[discord.Member] = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        deleted = await interaction.channel.purge(limit=amount, check=(lambda m: m.author.id == member.id) if member else None)
        await self.bot.log_to("mod_logs", ui.card(f"{ui.e('gavel')} Purge", banner="moderation", footer=True, lines=[
            f"**Channel:** {interaction.channel.mention}", f"**Messages:** {len(deleted)}", f"**By:** {interaction.user.mention}",
            f"**Only from:** {member.mention}" if member else ""]))
        await ui.respond_text(interaction, "Messages deleted", f"{len(deleted)} message(s).", ok=True)

    @mod.command(name="slowmode", description="Set slowmode for this channel (0 = off)")
    @staff_only()
    async def slowmode(self, interaction: discord.Interaction, seconds: app_commands.Range[int, 0, 21600]):
        await interaction.channel.edit(slowmode_delay=seconds)
        await ui.respond_text(interaction, "Slowmode updated", f"{seconds}s" if seconds else "Off", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Moderation(bot))
