"""Staff shifts: start, break, end, and a weekly leaderboard."""
from __future__ import annotations

import time

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, management_only, staff_only


def hms(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}h {s % 3600 // 60}m"


class Shifts(commands.Cog):
    shift = app_commands.Group(name="shift", description="Staff shift tracking", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot

    async def current(self, uid: int):
        return await self.bot.db.one("SELECT * FROM shifts WHERE user_id = ? AND end IS NULL ORDER BY id DESC LIMIT 1", (uid,))

    @shift.command(name="start", description="Start your shift")
    @staff_only()
    async def start(self, interaction: discord.Interaction):
        if await self.current(interaction.user.id):
            return await ui.respond_text(interaction, "Already on shift", "End it with `/shift end`.", ok=False)
        await self.bot.db.execute("INSERT INTO shifts(user_id, start) VALUES(?, ?)", (interaction.user.id, time.time()))
        await self.bot.log_to("shift_logs", ui.card(f"{ui.e('online')} Shift started", f"{interaction.user.mention} <t:{int(time.time())}:t>", ok=True,
                                                    banner="shifts", footer=True))
        await ui.respond_text(interaction, "Shift started", "Have a good shift! 🚓", ok=True)

    @shift.command(name="break", description="Start or end a break")
    @staff_only()
    async def brk(self, interaction: discord.Interaction):
        row = await self.current(interaction.user.id)
        if not row:
            return await ui.respond_text(interaction, "Not on shift", ok=False)
        if row["break_start"]:
            await self.bot.db.execute("UPDATE shifts SET break_s = break_s + ?, break_start = NULL WHERE id = ?",
                                      (time.time() - row["break_start"], row["id"]))
            return await ui.respond_text(interaction, "Break ended", "Back on shift.", ok=True)
        await self.bot.db.execute("UPDATE shifts SET break_start = ? WHERE id = ?", (time.time(), row["id"]))
        await ui.respond_text(interaction, "On break", "Run `/shift break` again to come back.")

    @shift.command(name="end", description="End your shift")
    @staff_only()
    async def end(self, interaction: discord.Interaction):
        row = await self.current(interaction.user.id)
        if not row:
            return await ui.respond_text(interaction, "Not on shift", ok=False)
        now = time.time()
        brk = row["break_s"] + ((now - row["break_start"]) if row["break_start"] else 0)
        await self.bot.db.execute("UPDATE shifts SET end = ?, break_s = ?, break_start = NULL WHERE id = ?", (now, brk, row["id"]))
        worked = now - row["start"] - brk
        await self.bot.log_to("shift_logs", ui.card(f"{ui.e('offline')} Shift ended", banner="shifts", footer=True, lines=[f"**Staff:** {interaction.user.mention}",
                                                                            f"**Worked:** {hms(worked)}", f"**Breaks:** {hms(brk)}"]))
        await ui.respond_text(interaction, "Shift ended", f"You worked **{hms(worked)}**.", ok=True)

    @shift.command(name="leaderboard", description="Most time on shift in the last 7 days")
    async def leaderboard(self, interaction: discord.Interaction):
        since = time.time() - 7 * 86400
        rows = await self.bot.db.all(
            "SELECT user_id, SUM(COALESCE(end, strftime('%s','now')) - start - break_s) AS t FROM shifts WHERE start >= ? "
            "GROUP BY user_id ORDER BY t DESC LIMIT 15", (since,))
        lines = [f"`{i + 1}.` <@{r['user_id']}> — {hms(r['t'] or 0)}" for i, r in enumerate(rows)]
        p = ui.Panel("shifts")
        p.title("Shift leaderboard (7 days)", 3)
        p.text("\n".join(lines) or "No shifts yet.")
        await ui.respond(interaction, p, ephemeral=False)

    @shift.command(name="active", description="Who is on shift right now")
    async def active(self, interaction: discord.Interaction):
        rows = await self.bot.db.all("SELECT * FROM shifts WHERE end IS NULL ORDER BY start")
        lines = [f"<@{r['user_id']}> — since <t:{int(r['start'])}:R>{' (on break)' if r['break_start'] else ''}" for r in rows]
        await ui.respond_text(interaction, f"On shift — {len(rows)}", "\n".join(lines) or "Nobody is on shift.")

    @shift.command(name="reset", description="Delete all shift records (management)")
    @management_only()
    async def reset(self, interaction: discord.Interaction):
        await self.bot.db.execute("DELETE FROM shifts")
        await ui.respond_text(interaction, "Shifts reset", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Shifts(bot))
