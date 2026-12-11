"""Staff shifts: a shift panel with Start / Break / End buttons, a live leaderboard panel, weekly quota and history."""
from __future__ import annotations

import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import ui
from ..bot import CSRPBot, management_only, staff_only
from ..settings import cfg

MEDALS = ["🥇", "🥈", "🥉"]


def hms(seconds: float) -> str:
    s = int(max(0, seconds))
    return f"{s // 3600}h {s % 3600 // 60:02d}m"


def week_start() -> float:
    """Shift weeks start on Monday 00:00 UTC."""
    now = time.time()
    days = (time.gmtime(now).tm_wday)
    return now - days * 86400 - (now % 86400)


class Shifts(commands.Cog):
    shift = app_commands.Group(name="shift", description="Staff shift tracking", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("shift", self.on_component)
        bot.register_panel("shifts", "shifts", self.panel, "Staff shifts (Start / Break / End)")
        bot.register_panel("shift_leaderboard", "shifts", self.leaderboard_panel, "Shift leaderboard (live)")
        self.refresher.start()

    def cog_unload(self) -> None:
        self.refresher.cancel()

    # ---------------------------------------------------------------- data
    async def current(self, uid: int):
        return await self.bot.db.one("SELECT * FROM shifts WHERE user_id = ? AND end IS NULL ORDER BY id DESC LIMIT 1", (uid,))

    async def totals(self, since: float, limit: int = 15) -> list[dict]:
        return await self.bot.db.all(
            "SELECT user_id, COUNT(*) AS n, SUM(COALESCE(end, strftime('%s','now')) - start - break_s "
            " - CASE WHEN break_start IS NOT NULL THEN strftime('%s','now') - break_start ELSE 0 END) AS t "
            "FROM shifts WHERE start >= ? GROUP BY user_id ORDER BY t DESC LIMIT ?", (since, limit))

    async def user_total(self, uid: int, since: float) -> float:
        row = await self.bot.db.one(
            "SELECT SUM(COALESCE(end, strftime('%s','now')) - start - break_s) AS t FROM shifts WHERE user_id = ? AND start >= ?",
            (uid, since))
        return float((row or {}).get("t") or 0)

    @staticmethod
    def quota() -> float:
        return float(cfg("shifts", "weekly_quota_hours", default=3)) * 3600

    # ---------------------------------------------------------------- panels
    async def panel(self) -> ui.Panel:
        active = await self.bot.db.all("SELECT * FROM shifts WHERE end IS NULL ORDER BY start")
        p = ui.Panel("shifts")
        p.title(f"{ui.e('stopwatch')} Staff Shift Panel", 2)
        p.quote(cfg("shifts", "intro", default=(
            "Clock in before you moderate or host, take a break when you step away, and clock out when you're done. "
            "Your time counts toward the weekly quota and the shift leaderboard.")))
        q = self.quota()
        p.text(f"### {ui.e('info')} How it works\n"
               f"{ui.e('online')} **Start Shift** clocks you in.\n"
               f"{ui.e('idle')} **Break** pauses your time; press it again to come back.\n"
               f"{ui.e('offline')} **End Shift** clocks you out and logs your time.\n"
               f"{ui.e('chart_up')} **My Stats** shows your week and your quota."
               + (f"\n\n**Weekly quota:** `{hms(q)}` (resets every Monday 00:00 UTC)" if q else ""))
        p.sep()
        lines = [f"{ui.e('idle') if r['break_start'] else ui.e('online')} <@{r['user_id']}> · since <t:{int(r['start'])}:R>"
                 + (" · on break" if r["break_start"] else "") for r in active[:20]]
        p.text(f"### {ui.e('live') if active else ui.e('offair')} On Shift Now — {len(active)}\n"
               + ("\n".join(lines) or "-# Nobody is on shift right now."))
        p.sep()
        p.buttons(ui.button("Start Shift", ui.cid("shift", "start"), style=discord.ButtonStyle.success, emoji="csrp:online"),
                  ui.button("Break", ui.cid("shift", "break"), emoji="csrp:idle"),
                  ui.button("End Shift", ui.cid("shift", "end"), style=discord.ButtonStyle.danger, emoji="csrp:offline"),
                  ui.button("My Stats", ui.cid("shift", "stats"), emoji="csrp:chart_up"))
        p.text(f"-# Updated <t:{int(time.time())}:R>")
        return p

    async def leaderboard_panel(self) -> ui.Panel:
        ws = week_start()
        rows = await self.totals(ws)
        p = ui.Panel("leaderboard")
        p.title(f"{ui.e('trophy')} Shift Leaderboard", 2)
        p.quote(f"Most time on shift this week. The week started <t:{int(ws)}:R> and resets every Monday.")
        q = self.quota()
        lines = []
        for i, r in enumerate(rows):
            rank = MEDALS[i] if i < 3 else f"`{i + 1}.`"
            met = f" {ui.e('check')}" if q and (r["t"] or 0) >= q else ""
            lines.append(f"{rank} <@{r['user_id']}> — **{hms(r['t'] or 0)}** · {r['n']} shift{'s' if r['n'] != 1 else ''}{met}")
        p.text("\n".join(lines) or "-# No shifts logged this week yet.")
        if q:
            p.text(f"-# {ui.e('check')} = weekly quota of {hms(q)} met")
        alltime = await self.totals(0, 3)
        if alltime:
            p.sep()
            p.text(f"### {ui.e('crown')} All-time\n" + "\n".join(
                f"{MEDALS[i]} <@{r['user_id']}> — {hms(r['t'] or 0)}" for i, r in enumerate(alltime)))
        p.text(f"-# Updated <t:{int(time.time())}:R>")
        return p

    @tasks.loop(minutes=5)
    async def refresher(self) -> None:
        await self.bot.refresh_panel("shift_leaderboard")

    @refresher.before_loop
    async def _wait(self) -> None:
        await self.bot.wait_until_ready()

    # ---------------------------------------------------------------- actions (shared by buttons and commands)
    async def do_start(self, member: discord.Member) -> tuple[str, str, Optional[bool]]:
        if await self.current(member.id):
            return "Already on shift", "Use **End Shift** first.", False
        now = time.time()
        await self.bot.db.execute("INSERT INTO shifts(user_id, start) VALUES(?, ?)", (member.id, now))
        await self.bot.log_to("shift_logs", ui.card(f"{ui.e('online')} Shift started", banner="shifts", footer=True, ok=True,
                                                    lines=[f"**Staff:** {member.mention}", f"**Started:** <t:{int(now)}:t>"]))
        await self.bot.refresh_panel("shifts")
        return "Shift started", f"Clocked in <t:{int(now)}:t>. Have a good shift!", True

    async def do_break(self, member: discord.Member) -> tuple[str, str, Optional[bool]]:
        row = await self.current(member.id)
        if not row:
            return "Not on shift", "Press **Start Shift** first.", False
        if row["break_start"]:
            took = time.time() - row["break_start"]
            await self.bot.db.execute("UPDATE shifts SET break_s = break_s + ?, break_start = NULL WHERE id = ?", (took, row["id"]))
            await self.bot.refresh_panel("shifts")
            return "Break ended", f"Welcome back! Your break lasted **{hms(took)}**.", True
        await self.bot.db.execute("UPDATE shifts SET break_start = ? WHERE id = ?", (time.time(), row["id"]))
        await self.bot.refresh_panel("shifts")
        return "On break", "Your time is paused. Press **Break** again to come back.", None

    async def do_end(self, member: discord.Member) -> tuple[str, str, Optional[bool]]:
        row = await self.current(member.id)
        if not row:
            return "Not on shift", "You aren't clocked in.", False
        now = time.time()
        brk = row["break_s"] + ((now - row["break_start"]) if row["break_start"] else 0)
        await self.bot.db.execute("UPDATE shifts SET end = ?, break_s = ?, break_start = NULL WHERE id = ?", (now, brk, row["id"]))
        worked = now - row["start"] - brk
        week = await self.user_total(member.id, week_start())
        q = self.quota()
        await self.bot.log_to("shift_logs", ui.card(f"{ui.e('offline')} Shift ended", banner="shifts", footer=True, lines=[
            f"**Staff:** {member.mention}", f"**Worked:** {hms(worked)}", f"**Breaks:** {hms(brk)}",
            f"**This week:** {hms(week)}" + (f" / {hms(q)}" if q else "")]))
        await self.bot.refresh_panel("shifts")
        await self.bot.refresh_panel("shift_leaderboard")
        body = f"You worked **{hms(worked)}** (breaks {hms(brk)}).\nThis week: **{hms(week)}**"
        if q:
            body += f" / {hms(q)} {ui.progress_bar(week, q)}"
        return "Shift ended", body, True

    async def stats(self, member: discord.Member) -> ui.Panel:
        ws = week_start()
        week = await self.user_total(member.id, ws)
        total = await self.user_total(member.id, 0)
        count = await self.bot.db.one("SELECT COUNT(*) AS n FROM shifts WHERE user_id = ?", (member.id,))
        cur = await self.current(member.id)
        q = self.quota()
        p = ui.card(f"{ui.e('chart_up')} Shift stats — {member.display_name}")
        lines = [f"**This week:** {hms(week)}" + (f" / {hms(q)}  {ui.progress_bar(week, q)}" if q else ""),
                 f"**All time:** {hms(total)} over {(count or {}).get('n', 0)} shifts",
                 "**Status:** " + ("on break" if cur and cur["break_start"] else f"on shift since <t:{int(cur['start'])}:R>" if cur
                                    else "off shift")]
        if q:
            lines.append(f"**Quota:** {'met ' + ui.e('check') if week >= q else hms(q - week) + ' left'}")
        p.quote("\n".join(lines))
        return p

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        member = interaction.user
        if not isinstance(member, discord.Member) or not await self.bot.is_staff(member):
            return await ui.respond_text(interaction, "Staff only", "Only staff members can clock in.", ok=False)
        if action == "stats":
            return await ui.respond(interaction, await self.stats(member))
        fn = {"start": self.do_start, "break": self.do_break, "end": self.do_end}.get(action)
        if fn:
            await self.reply(interaction, await fn(member))

    @staticmethod
    async def reply(interaction: discord.Interaction, result: tuple[str, str, Optional[bool]]) -> None:
        title, body, ok = result
        await ui.respond_text(interaction, title, body, ok=ok)

    # ---------------------------------------------------------------- commands
    @shift.command(name="start", description="Start your shift")
    @staff_only()
    async def start(self, interaction: discord.Interaction):
        await self.reply(interaction, await self.do_start(interaction.user))

    @shift.command(name="break", description="Start or end a break")
    @staff_only()
    async def brk(self, interaction: discord.Interaction):
        await self.reply(interaction, await self.do_break(interaction.user))

    @shift.command(name="end", description="End your shift")
    @staff_only()
    async def end(self, interaction: discord.Interaction):
        await self.reply(interaction, await self.do_end(interaction.user))

    @shift.command(name="stats", description="Your (or another staff member's) shift time and quota")
    @staff_only()
    async def stats_cmd(self, interaction: discord.Interaction, member: Optional[discord.Member] = None):
        await ui.respond(interaction, await self.stats(member or interaction.user))

    @shift.command(name="leaderboard", description="Most time on shift this week")
    async def leaderboard(self, interaction: discord.Interaction):
        await ui.respond(interaction, await self.leaderboard_panel(), ephemeral=False)

    @shift.command(name="active", description="Who is on shift right now")
    async def active(self, interaction: discord.Interaction):
        rows = await self.bot.db.all("SELECT * FROM shifts WHERE end IS NULL ORDER BY start")
        lines = [f"<@{r['user_id']}> — since <t:{int(r['start'])}:R>{' (on break)' if r['break_start'] else ''}" for r in rows]
        await ui.respond_text(interaction, f"On shift — {len(rows)}", "\n".join(lines) or "Nobody is on shift.")

    @shift.command(name="quota", description="Who has / hasn't met the weekly quota (management)")
    @management_only()
    async def quota_cmd(self, interaction: discord.Interaction):
        q = self.quota()
        staff = await self.bot.role("staff")
        if not q or staff is None:
            return await ui.respond_text(interaction, "Quota", "Set `[shifts] weekly_quota_hours` in config.toml and the `staff` role.")
        ws = week_start()
        met, missing = [], []
        for m in staff.members[:80]:
            t = await self.user_total(m.id, ws)
            (met if t >= q else missing).append(f"{m.mention} — {hms(t)}")
        p = ui.card(f"{ui.e('stopwatch')} Weekly quota ({hms(q)})")
        p.text(f"**{ui.e('check')} Met ({len(met)})**\n" + ("\n".join(met) or "-# nobody yet"))
        p.text(f"**{ui.e('cross')} Not met ({len(missing)})**\n" + ("\n".join(missing) or "-# everyone met it"))
        await ui.respond(interaction, p)

    @shift.command(name="force-end", description="Clock a staff member out (management)")
    @management_only()
    async def force_end(self, interaction: discord.Interaction, member: discord.Member):
        await self.reply(interaction, await self.do_end(member))

    @shift.command(name="adjust", description="Add or remove shift minutes for a staff member (management)")
    @management_only()
    async def adjust(self, interaction: discord.Interaction, member: discord.Member, minutes: app_commands.Range[int, -6000, 6000]):
        now = time.time()
        # stored as a closed shift of the given length (negative = a "break" that subtracts time)
        if minutes >= 0:
            await self.bot.db.execute("INSERT INTO shifts(user_id, start, end, break_s) VALUES(?,?,?,0)", (member.id, now - minutes * 60, now))
        else:
            await self.bot.db.execute("INSERT INTO shifts(user_id, start, end, break_s) VALUES(?,?,?,?)", (member.id, now, now, -minutes * 60))
        await self.bot.log_to("shift_logs", ui.card("Shift time adjusted", lines=[f"**Staff:** {member.mention}", f"**Change:** {minutes:+d} min",
                                                                             f"**By:** {interaction.user.mention}"]))
        await ui.respond_text(interaction, "Adjusted", f"{member.mention}: {minutes:+d} minutes.", ok=True)

    @shift.command(name="reset", description="Delete all shift records (management)")
    @management_only()
    async def reset(self, interaction: discord.Interaction):
        await self.bot.db.execute("DELETE FROM shifts")
        await self.bot.refresh_panel("shift_leaderboard")
        await ui.respond_text(interaction, "Shifts reset", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Shifts(bot))
