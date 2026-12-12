"""Session schedule (weekly calendar panel with RSVPs and reminders), spot alerts for boosters/staff when the server is
full, and an end-of-session report."""
from __future__ import annotations

import datetime
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import ui
from ..bot import CSRPBot, staff_only
from ..settings import cfg
from ..util import fmt_duration, parse_when


def local(ts: float) -> datetime.datetime:
    off = float(cfg("events", "utc_offset_hours", default=-8))
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc) + datetime.timedelta(hours=off)


class SessionTools(commands.Cog):
    schedule = app_commands.Group(name="schedule", description="Planned sessions", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.was_full = False
        bot.route("sched", self.on_schedule)
        bot.route("spot", self.on_spot)
        bot.register_panel("session_schedule", "session_schedule", self.panel, "Session schedule (next 7 days)")
        self.loop.start()

    def cog_unload(self) -> None:
        self.loop.cancel()

    # ================================================================ schedule
    async def upcoming(self, days: int = 7) -> list[dict]:
        now = time.time()
        return await self.bot.db.all("SELECT * FROM session_schedule WHERE status = 'scheduled' AND starts >= ? AND starts <= ? "
                                     "ORDER BY starts", (now - 3600, now + days * 86400))

    async def panel(self) -> ui.Panel:
        rows = await self.upcoming()
        p = ui.Panel("session_schedule")
        p.title(f"{ui.e('calendar')} Session Schedule", 2)
        p.quote("Planned sessions for the next 7 days. Pick a session below to get a ping when it starts, or turn on "
                "**Session Notification** to hear about every start-up.")
        by_day: dict[str, list[str]] = {}
        for r in rows:
            n = (await self.bot.db.one("SELECT COUNT(*) AS n FROM schedule_rsvps WHERE schedule_id = ?", (r["id"],)) or {}).get("n", 0)
            day = local(r["starts"]).strftime("%A, %b %-d")
            by_day.setdefault(day, []).append(
                f"{ui.e('clock')} <t:{int(r['starts'])}:t> (<t:{int(r['starts'])}:R>) · host <@{r['host_id']}>"
                + (f" · {r['note']}" if r["note"] else "") + f" · **{n}** going")
        if by_day:
            for day, lines in list(by_day.items())[:7]:
                p.text(f"### {day}\n" + "\n".join(lines))
        else:
            p.text("-# No sessions planned yet. Staff can add one with `/schedule add`.")
        if rows:
            opts = [discord.SelectOption(label=local(r["starts"]).strftime("%a %b %-d, %-I:%M %p")[:100], value=str(r["id"]),
                                         description=(r["note"] or "Session")[:100]) for r in rows[:25]]
            p.select(discord.ui.Select(custom_id=ui.cid("sched", "rsvp"), placeholder="I'll be there — remind me", options=opts))
        p.buttons(ui.button("Session Notification", ui.cid("session", "ping"), emoji="csrp:bell"),
                  ui.link_button("Quick Join", ui.quick_join_url(), emoji="csrp:link"))
        p.text(f"-# Times are shown in your own timezone · updated <t:{int(time.time())}:R>")
        return p

    async def on_schedule(self, interaction: discord.Interaction, args: list[str]) -> None:
        if not args or args[0] != "rsvp":
            return
        sid = int(((interaction.data or {}).get("values") or ["0"])[0])
        row = await self.bot.db.one("SELECT * FROM session_schedule WHERE id = ?", (sid,))
        if not row or row["status"] != "scheduled":
            return await ui.respond_text(interaction, "Not available", "That session isn't scheduled any more.", ok=False)
        have = await self.bot.db.one("SELECT 1 AS x FROM schedule_rsvps WHERE schedule_id = ? AND user_id = ?", (sid, interaction.user.id))
        if have:
            await self.bot.db.execute("DELETE FROM schedule_rsvps WHERE schedule_id = ? AND user_id = ?", (sid, interaction.user.id))
            await ui.respond_text(interaction, "Removed", "You won't be pinged for that session.")
        else:
            await self.bot.db.execute("INSERT INTO schedule_rsvps(schedule_id, user_id) VALUES(?,?)", (sid, interaction.user.id))
            await ui.respond_text(interaction, "You're in!", f"You'll be pinged when the <t:{int(row['starts'])}:F> session starts.", ok=True)
        await self.bot.refresh_panel("session_schedule")

    @schedule.command(name="add", description="Plan a session (shows on the schedule panel)")
    @app_commands.describe(when="e.g. 2026-12-20 19:00, 7:30 pm, in 2h (server time)", note="e.g. Holiday session, LEO training night")
    @staff_only()
    async def add(self, interaction: discord.Interaction, when: str, note: Optional[str] = None, host: Optional[discord.Member] = None):
        starts = parse_when(when, time.time(), float(cfg("events", "utc_offset_hours", default=-8)))
        if starts is None or starts < time.time():
            return await ui.respond_text(interaction, "Couldn't read the time", "Use `2026-12-20 19:00`, `7:30 pm` or `in 2h`.", ok=False)
        sid = await self.bot.db.execute("INSERT INTO session_schedule(starts, host_id, note) VALUES(?,?,?)",
                                        (starts, (host or interaction.user).id, (note or "")[:80]))
        await self.bot.refresh_panel("session_schedule")
        await ui.respond_text(interaction, "Session planned", f"#{sid} · <t:{int(starts)}:F>", ok=True)

    @schedule.command(name="remove", description="Cancel a planned session")
    @staff_only()
    async def remove(self, interaction: discord.Interaction, session_id: int):
        await self.bot.db.execute("UPDATE session_schedule SET status = 'cancelled' WHERE id = ?", (session_id,))
        await self.bot.refresh_panel("session_schedule")
        await ui.respond_text(interaction, "Cancelled", f"Session #{session_id} was removed from the schedule.", ok=True)

    @schedule.command(name="list", description="Planned sessions")
    async def list_cmd(self, interaction: discord.Interaction):
        rows = await self.upcoming(14)
        await ui.respond_text(interaction, "Planned sessions", "\n".join(
            f"`#{r['id']}` <t:{int(r['starts'])}:F> · <@{r['host_id']}>" + (f" · {r['note']}" if r["note"] else "") for r in rows)
            or "Nothing planned.")

    # ================================================================ spot alerts
    async def can_spot(self, member: discord.abc.User) -> bool:
        if not isinstance(member, discord.Member):
            return False
        if member.premium_since or await self.bot.is_staff(member):
            return True
        perks = await self.bot.role("booster_perks")
        return bool(perks and perks in member.roles)

    async def on_spot(self, interaction: discord.Interaction, args: list[str]) -> None:
        if not await self.can_spot(interaction.user):
            return await ui.respond_text(interaction, "Boosters & staff only", "Spot alerts are a booster perk. Boost the server to unlock them!",
                                         ok=False)
        waiting = set(await self.bot.db.get("spot:waiting", []))
        if interaction.user.id in waiting:
            waiting.discard(interaction.user.id)
            msg = "Spot alert **off**."
        else:
            waiting.add(interaction.user.id)
            msg = "Spot alert **on**: I'll DM you the moment a spot opens in the full server."
        await self.bot.db.set("spot:waiting", sorted(waiting))
        await ui.respond_text(interaction, "Spot alert", msg, ok=True)

    @commands.Cog.listener()
    async def on_erlc_snapshot(self, snap) -> None:
        if snap is None or not snap.max_players:
            return
        players = snap.current_players or len(snap.players)
        if players >= snap.max_players:
            self.was_full = True
            return
        if not self.was_full:
            return
        self.was_full = False
        waiting = await self.bot.db.get("spot:waiting", [])
        if not waiting:
            return
        await self.bot.db.set("spot:waiting", [])
        code = cfg("erlc", "join_code", default="CALRPX")
        for uid in waiting:
            user = self.bot.get_user(uid)
            if user is None:
                continue
            p = ui.card(f"{ui.e('queue')} A spot just opened!", banner="spot_open", footer=True, ok=True)
            p.text(f"**{ui.brand()}** has **{snap.max_players - players}** open spot(s) right now ({players}/{snap.max_players}).\n"
                   f"Join code: `{code}` — be quick!")
            p.buttons(ui.link_button("Quick Join", ui.quick_join_url(), emoji="csrp:link"))
            try:
                view, files = p.build(timeout=None)
                await user.send(view=view, files=files)
            except discord.HTTPException:
                pass

    # ================================================================ end-of-session report
    @commands.Cog.listener()
    async def on_session_ended(self, state: dict, by: Optional[discord.abc.User]) -> None:
        if not cfg("session_report", "enabled", default=True):
            return
        start = float(state.get("at") or time.time())
        end = time.time()
        one = self.bot.db.one
        calls = (await one("SELECT COUNT(*) AS n FROM incidents WHERE created_at >= ?", (start,)) or {}).get("n", 0)
        cases = (await one("SELECT COUNT(*) AS n FROM mod_cases WHERE at >= ?", (start,)) or {}).get("n", 0)
        records = await self.bot.db.all("SELECT kind, COUNT(*) AS n FROM records WHERE at >= ? GROUP BY kind", (start,))
        rec = {r["kind"]: r["n"] for r in records}
        alerts = (await one("SELECT COUNT(*) AS n FROM detections WHERE at >= ?", (start,)) or {}).get("n", 0)
        staff = await self.bot.db.all(
            "SELECT user_id, SUM(MIN(COALESCE(end, ?), ?) - MAX(start, ?)) AS t FROM shifts WHERE COALESCE(end, ?) > ? AND start < ? "
            "GROUP BY user_id ORDER BY t DESC LIMIT 5", (end, end, start, end, start, end))
        ev = self.bot.get_cog("ERLCEvents")
        sess = getattr(ev, "session", None) or {}
        unique = len(sess.get("players", ())) if sess and sess.get("since", end) <= start + 120 else None
        p = ui.Panel("session_report", accent_color=0x5B9BD5)
        p.title(f"{ui.e('chart_up')} Session Report", 2)
        p.text(f"**Host:** <@{state['by']}>" if state.get("by") else "**Host:** —")
        p.quote(f"**Started:** <t:{int(start)}:t> · **Ended:** <t:{int(end)}:t> · **Length:** {fmt_duration(max(60, end - start))}\n"
                f"**Peak players:** {state.get('peak') or '—'}" + (f" · **Different players:** {unique}" if unique else ""))
        p.text(f"### {ui.e('siren')} Activity\n"
               f"**911 calls:** {calls} · **Arrests:** {rec.get('arrest', 0)} · **Citations:** {rec.get('citation', 0)}\n"
               + (f"**Kills:** {sess.get('kills', 0)} · " if sess else "") + f"**Detections:** {alerts} · **Moderation actions:** {cases}")
        if staff:
            p.text(f"### {ui.e('staff')} Staff on duty\n" + "\n".join(
                f"<@{r['user_id']}> — {fmt_duration(max(60, r['t'] or 0))}" for r in staff if (r["t"] or 0) > 0) or "-# none")
        p.text("-# Thanks to everyone who played! See you next session.")
        key = "sessions" if cfg("session_report", "public", default=True) else "session_logs"
        ch = await self.bot.channel(key) or await self.bot.channel("session_logs")
        if ch:
            view, files = p.build()
            try:
                await ch.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    # ================================================================ loop: reminders
    @tasks.loop(minutes=1)
    async def loop(self) -> None:
        mins = float(cfg("session_schedule", "reminder_minutes", default=15))
        now = time.time()
        for r in await self.bot.db.all("SELECT * FROM session_schedule WHERE status = 'scheduled' AND reminded = 0 AND starts <= ?",
                                       (now + mins * 60,)):
            await self.bot.db.execute("UPDATE session_schedule SET reminded = 1 WHERE id = ?", (r["id"],))
            users = await self.bot.db.all("SELECT user_id FROM schedule_rsvps WHERE schedule_id = ?", (r["id"],))
            ch = await self.bot.channel("sessions")
            if ch is None:
                continue
            p = ui.Panel("session_schedule")
            p.title(f"{ui.e('bell')} Session starting soon", 3)
            p.quote(f"The planned session starts <t:{int(r['starts'])}:R>" + (f": **{r['note']}**" if r["note"] else "") +
                    f"\nHost: <@{r['host_id']}> · Join code: `{cfg('erlc', 'join_code', default='CALRPX')}`")
            p.buttons(ui.link_button("Quick Join", ui.quick_join_url(), emoji="csrp:link"))
            view, files = p.build()
            try:
                await ch.send(view=view, files=files)
                if users:
                    await ch.send(" ".join(f"<@{u['user_id']}>" for u in users)[:1900], delete_after=3600,
                                  allowed_mentions=discord.AllowedMentions(users=True))
            except discord.HTTPException:
                pass
        # finished sessions drop off the schedule
        await self.bot.db.execute("UPDATE session_schedule SET status = 'done' WHERE status = 'scheduled' AND starts < ?",
                                  (now - 3 * 3600,))
        if int(now) % 900 < 60:
            await self.bot.refresh_panel("session_schedule")

    @loop.before_loop
    async def _wait(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: CSRPBot):
    await bot.add_cog(SessionTools(bot))
