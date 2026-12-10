"""Moderation: warn, timeout, kick, ban, purge, slowmode — every action is logged and the member is DMed."""
from __future__ import annotations

import time
from datetime import timedelta
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, staff_only

DURATIONS = [app_commands.Choice(name=n, value=v) for n, v in [
    ("5 minutes", 300), ("15 minutes", 900), ("1 hour", 3600), ("6 hours", 21600), ("1 day", 86400), ("1 week", 604800)]]


class Moderation(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot

    async def _log(self, action: str, target: discord.abc.User, mod: discord.abc.User, reason: str, extra: str = "") -> None:
        await self.bot.log_to("mod_logs", ui.card(f"{ui.e('gavel')} {action}", banner="moderation", footer=True, lines=[
            f"**Member:** {target.mention} (`{target.id}`)", f"**Moderator:** {mod.mention}", f"**Reason:** {reason or 'none'}", extra]))

    async def _dm(self, target: discord.abc.User, action: str, reason: str) -> None:
        try:
            view, files = ui.card(f"You were {action} in {ui.brand()}", f"**Reason:** {reason or 'none'}", ok=False,
                                  banner="moderation", footer=True).build()
            await target.send(view=view, files=files)
        except discord.HTTPException:
            pass

    def _can_act(self, mod: discord.Member, target: discord.Member) -> Optional[str]:
        if target.id == mod.id:
            return "You can't do that to yourself."
        if target.top_role >= mod.top_role and mod.id != mod.guild.owner_id:
            return "That member's role is equal to or higher than yours."
        if target.top_role >= mod.guild.me.top_role:
            return "That member's role is higher than mine."
        return None

    @app_commands.command(name="warn", description="Warn a member")
    @staff_only()
    async def warn(self, interaction: discord.Interaction, member: discord.Member, reason: str):
        await self.bot.db.execute("INSERT INTO warnings(user_id, mod_id, reason, at) VALUES(?,?,?,?)",
                                  (member.id, interaction.user.id, reason[:500], time.time()))
        count = (await self.bot.db.one("SELECT COUNT(*) AS n FROM warnings WHERE user_id = ?", (member.id,)))["n"]
        await self._dm(member, "warned", reason)
        await self._log("Warn", member, interaction.user, reason, f"**Total warnings:** {count}")
        await ui.respond_text(interaction, "Member warned", f"{member.mention} now has **{count}** warning(s).", ok=True)

    @app_commands.command(name="warnings", description="A member's warnings")
    @staff_only()
    async def warnings(self, interaction: discord.Interaction, member: discord.Member):
        rows = await self.bot.db.all("SELECT * FROM warnings WHERE user_id = ? ORDER BY id DESC LIMIT 20", (member.id,))
        lines = [f"`#{r['id']}` <t:{int(r['at'])}:d> by <@{r['mod_id']}> — {r['reason']}" for r in rows]
        await ui.respond_text(interaction, f"Warnings — {member.display_name}", "\n".join(lines) or "No warnings. ✅")

    @app_commands.command(name="delwarn", description="Delete a warning by its number")
    @staff_only()
    async def delwarn(self, interaction: discord.Interaction, warning_id: int):
        row = await self.bot.db.one("SELECT * FROM warnings WHERE id = ?", (warning_id,))
        if not row:
            return await ui.respond_text(interaction, "Not found", ok=False)
        await self.bot.db.execute("DELETE FROM warnings WHERE id = ?", (warning_id,))
        await ui.respond_text(interaction, "Warning deleted", f"`#{warning_id}` for <@{row['user_id']}>", ok=True)

    @app_commands.command(name="timeout", description="Time a member out")
    @staff_only()
    @app_commands.choices(duration=DURATIONS)
    async def timeout(self, interaction: discord.Interaction, member: discord.Member, duration: int, reason: Optional[str] = None):
        if (err := self._can_act(interaction.user, member)):
            return await ui.respond_text(interaction, "Can't do that", err, ok=False)
        await member.timeout(timedelta(seconds=duration), reason=reason)
        await self._dm(member, "timed out", reason or "")
        await self._log("Timeout", member, interaction.user, reason or "", f"**Until:** <t:{int(time.time() + duration)}:f>")
        await ui.respond_text(interaction, "Member timed out", f"{member.mention} until <t:{int(time.time() + duration)}:R>.", ok=True)

    @app_commands.command(name="untimeout", description="Remove a timeout")
    @staff_only()
    async def untimeout(self, interaction: discord.Interaction, member: discord.Member):
        await member.timeout(None)
        await self._log("Timeout removed", member, interaction.user, "")
        await ui.respond_text(interaction, "Timeout removed", member.mention, ok=True)

    @app_commands.command(name="kick", description="Kick a member")
    @staff_only()
    async def kick(self, interaction: discord.Interaction, member: discord.Member, reason: Optional[str] = None):
        if (err := self._can_act(interaction.user, member)):
            return await ui.respond_text(interaction, "Can't do that", err, ok=False)
        await self._dm(member, "kicked", reason or "")
        await member.kick(reason=reason)
        await self._log("Kick", member, interaction.user, reason or "")
        await ui.respond_text(interaction, "Member kicked", str(member), ok=True)

    @app_commands.command(name="ban", description="Ban a member")
    @staff_only()
    async def ban(self, interaction: discord.Interaction, member: discord.Member, reason: Optional[str] = None,
                  delete_messages_days: app_commands.Range[int, 0, 7] = 0):
        if (err := self._can_act(interaction.user, member)):
            return await ui.respond_text(interaction, "Can't do that", err, ok=False)
        await self._dm(member, "banned", reason or "")
        await member.ban(reason=reason, delete_message_seconds=delete_messages_days * 86400)
        await self._log("Ban", member, interaction.user, reason or "")
        await ui.respond_text(interaction, "Member banned", str(member), ok=True)

    @app_commands.command(name="unban", description="Unban a user by ID")
    @staff_only()
    async def unban(self, interaction: discord.Interaction, user_id: str, reason: Optional[str] = None):
        if not user_id.isdigit():
            return await ui.respond_text(interaction, "Invalid ID", ok=False)
        user = await self.bot.fetch_user(int(user_id))
        try:
            await interaction.guild.unban(user, reason=reason)
        except discord.NotFound:
            return await ui.respond_text(interaction, "Not banned", ok=False)
        await self._log("Unban", user, interaction.user, reason or "")
        await ui.respond_text(interaction, "User unbanned", str(user), ok=True)

    @app_commands.command(name="purge", description="Delete recent messages in this channel")
    @staff_only()
    async def purge(self, interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100], member: Optional[discord.Member] = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        deleted = await interaction.channel.purge(limit=amount, check=(lambda m: m.author.id == member.id) if member else None)
        await self._log("Purge", member or interaction.user, interaction.user, f"{len(deleted)} messages in {interaction.channel.mention}")
        await ui.respond_text(interaction, "Messages deleted", f"{len(deleted)} message(s).", ok=True)

    @app_commands.command(name="slowmode", description="Set slowmode for this channel (0 = off)")
    @staff_only()
    async def slowmode(self, interaction: discord.Interaction, seconds: app_commands.Range[int, 0, 21600]):
        await interaction.channel.edit(slowmode_delay=seconds)
        await ui.respond_text(interaction, "Slowmode updated", f"{seconds}s" if seconds else "Off", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Moderation(bot))
