"""Server stats panel (with a busiest-hours chart) and birthdays."""
from __future__ import annotations

import asyncio
import calendar
import datetime
import time
from collections import Counter
import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import images, ui
from ..bot import CSRPBot, management_only
from ..settings import cfg
from .shifts import hms, week_start

MONTHS = [app_commands.Choice(name=calendar.month_name[i], value=i) for i in range(1, 13)]


def local_now() -> datetime.datetime:
    off = float(cfg("events", "utc_offset_hours", default=-8))
    return datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=off)


class Community(commands.Cog):
    birthday = app_commands.Group(name="birthday", description="Birthdays", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.pending: Counter = Counter()        # UTC hour -> messages not saved yet
        self.pending_days: Counter = Counter()   # YYYYMMDD -> messages
        bot.register_panel("server_stats", "server_stats", self.stats_panel, "Server stats (refreshes every 30 min)")
        self.flush.start()
        self.refresh.start()
        self.birthdays.start()

    def cog_unload(self) -> None:
        for t in (self.flush, self.refresh, self.birthdays):
            t.cancel()

    # ================================================================ activity tracking
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return
        now = datetime.datetime.now(datetime.timezone.utc)
        self.pending[now.hour] += 1
        self.pending_days[now.strftime("%Y%m%d")] += 1

    @tasks.loop(minutes=5)
    async def flush(self) -> None:
        hours, days = dict(self.pending), dict(self.pending_days)
        self.pending.clear()
        self.pending_days.clear()
        for h, n in hours.items():
            await self.bot.db.execute("INSERT INTO activity(hour, messages) VALUES(?, ?) ON CONFLICT(hour) DO UPDATE SET "
                                      "messages = messages + excluded.messages", (h, n))
        for d, n in days.items():
            key = f"msgs:{d}"
            await self.bot.db.set(key, int(await self.bot.db.get(key, 0) or 0) + n)

    # ================================================================ stats panel
    async def numbers(self) -> dict:
        g = self.bot.guild
        ws = week_start()
        since = time.time() - 7 * 86400
        msgs = 0
        for i in range(7):
            day = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=i)).strftime("%Y%m%d")
            msgs += int(await self.bot.db.get(f"msgs:{day}", 0) or 0)
        msgs += sum(self.pending_days.values())
        one = self.bot.db.one
        sessions = (await one("SELECT COUNT(*) AS n FROM sessions_log WHERE kind = 'startup' AND at >= ?", (since,)) or {}).get("n", 0)
        t_open = (await one("SELECT COUNT(*) AS n FROM tickets WHERE created_at >= ?", (since,)) or {}).get("n", 0)
        t_closed = (await one("SELECT COUNT(*) AS n FROM tickets WHERE closed_at >= ?", (since,)) or {}).get("n", 0)
        calls = (await one("SELECT COUNT(*) AS n FROM incidents WHERE created_at >= ?", (since,)) or {}).get("n", 0)
        top_chat = await self.bot.db.all("SELECT user_id, messages FROM levels ORDER BY messages DESC LIMIT 3")
        top_staff = await self.bot.db.all(
            "SELECT user_id, SUM(COALESCE(end, strftime('%s','now')) - start - break_s) AS t FROM shifts WHERE start >= ? "
            "GROUP BY user_id ORDER BY t DESC LIMIT 3", (ws,))
        new = sum(1 for m in g.members if m.joined_at and m.joined_at.timestamp() >= since) if g else 0
        hours = [0] * 24
        for r in await self.bot.db.all("SELECT hour, messages FROM activity"):
            hours[int(r["hour"]) % 24] = int(r["messages"])
        for h, n in self.pending.items():
            hours[h] += n
        snap = self.bot.erlc_snap
        return {"members": g.member_count if g else 0, "new": new, "boosts": g.premium_subscription_count if g else 0,
                "msgs": msgs, "sessions": sessions, "t_open": t_open, "t_closed": t_closed, "calls": calls,
                "top_chat": top_chat, "top_staff": top_staff, "hours": hours,
                "players": (snap.current_players or len(snap.players)) if snap else None,
                "peak": (await self.bot.db.get("session:state", {}) or {}).get("peak")}

    async def stats_panel(self) -> ui.Panel:
        n = await self.numbers()
        p = ui.Panel("server_stats")
        p.title(f"{ui.e('chart_up')} {ui.brand()} Stats", 2)
        p.text(f"### {ui.e('members')} Community\n"
               f"**Members:** {n['members']:,} (+{n['new']} this week) · **Boosts:** {n['boosts']}\n"
               f"**Messages this week:** {n['msgs']:,}")
        p.text(f"### {ui.e('game')} Roleplay\n"
               f"**In game now:** {n['players'] if n['players'] is not None else '—'}"
               + (f" · **Session peak:** {n['peak']}" if n["peak"] else "") + "\n"
               f"**Sessions this week:** {n['sessions']} · **911 calls this week:** {n['calls']}\n"
               f"**Tickets this week:** {n['t_open']} opened · {n['t_closed']} closed")
        medals = ["🥇", "🥈", "🥉"]
        if n["top_chat"]:
            p.text(f"### {ui.e('megaphone')} Top chatters (all time)\n" + "\n".join(
                f"{medals[i]} <@{r['user_id']}> — {r['messages']:,} messages" for i, r in enumerate(n["top_chat"])))
        if n["top_staff"]:
            p.text(f"### {ui.e('stopwatch')} Top staff this week\n" + "\n".join(
                f"{medals[i]} <@{r['user_id']}> — {hms(r['t'] or 0)} on shift" for i, r in enumerate(n["top_staff"])))
        chart = await asyncio.to_thread(images.activity_chart, n["hours"], float(cfg("events", "utc_offset_hours", default=-8)),
                                        "Busiest hours (server time)")
        p.image(discord.File(chart, filename="activity.png"))
        p.text(f"-# Updated <t:{int(time.time())}:R> · refreshes every 30 minutes")
        return p

    @tasks.loop(minutes=30)
    async def refresh(self) -> None:
        await self.bot.refresh_panel("server_stats")

    @app_commands.command(name="serverstats", description="Server stats: members, sessions, busiest hours, top staff")
    @app_commands.guild_only()
    async def serverstats(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        await ui.respond(interaction, await self.stats_panel())

    # ================================================================ birthdays
    @birthday.command(name="set", description="Set your birthday (no year needed)")
    @app_commands.choices(month=MONTHS)
    async def bday_set(self, interaction: discord.Interaction, month: app_commands.Choice[int], day: app_commands.Range[int, 1, 31]):
        if day > calendar.monthrange(2024, month.value)[1]:
            return await ui.respond_text(interaction, "That date doesn't exist", f"{month.name} doesn't have {day} days.", ok=False)
        await self.bot.db.execute("INSERT INTO birthdays(user_id, month, day) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                                  "month = excluded.month, day = excluded.day", (interaction.user.id, month.value, day))
        await ui.respond_text(interaction, "Birthday saved", f"{ui.e('gift')} **{month.name} {day}**. We'll celebrate with you!", ok=True)

    @birthday.command(name="remove", description="Remove your birthday")
    async def bday_remove(self, interaction: discord.Interaction):
        await self.bot.db.execute("DELETE FROM birthdays WHERE user_id = ?", (interaction.user.id,))
        await ui.respond_text(interaction, "Removed", "Your birthday was removed.", ok=True)

    @birthday.command(name="upcoming", description="Upcoming birthdays")
    async def bday_upcoming(self, interaction: discord.Interaction):
        today = local_now().date()
        rows = await self.bot.db.all("SELECT * FROM birthdays")
        g = self.bot.guild

        def next_date(r) -> datetime.date:
            for year in (today.year, today.year + 1):
                try:
                    d = datetime.date(year, r["month"], r["day"])
                except ValueError:
                    d = datetime.date(year, 3, 1)      # Feb 29 in a normal year
                if d >= today:
                    return d
            return today
        rows = [r for r in rows if g is None or g.get_member(r["user_id"])]
        rows.sort(key=next_date)
        lines = [f"**{calendar.month_abbr[r['month']]} {r['day']}** — <@{r['user_id']}>"
                 + (" 🎂 today!" if next_date(r) == today else "") for r in rows[:15]]
        await ui.respond(interaction, ui.card(f"{ui.e('gift')} Upcoming birthdays", "\n".join(lines) or "No birthdays saved yet. `/birthday set`!",
                                              banner="birthday"))

    @tasks.loop(minutes=20)
    async def birthdays(self) -> None:
        now = local_now()
        if now.hour < int(cfg("birthdays", "post_hour", default=9)):
            return
        g = self.bot.guild
        channel = await self.bot.channel("birthdays") or await self.bot.channel("general")
        role = await self.bot.role("birthday")
        stamp = int(now.strftime("%Y%m%d"))
        rows = await self.bot.db.all("SELECT * FROM birthdays WHERE month = ? AND day = ? AND last_wished < ?", (now.month, now.day, stamp))
        if now.month == 2 and now.day == 28 and not calendar.isleap(now.year):
            rows += await self.bot.db.all("SELECT * FROM birthdays WHERE month = 2 AND day = 29 AND last_wished < ?", (stamp,))
        for r in rows:
            await self.bot.db.execute("UPDATE birthdays SET last_wished = ? WHERE user_id = ?", (stamp, r["user_id"]))
            member = g.get_member(r["user_id"]) if g else None
            if member is None:
                continue
            if channel:
                p = ui.Panel("birthday", accent_color=0xF47FFF)
                p.thumb_section(f"### 🎂 Happy Birthday, {member.mention}!\nEveryone at **{ui.brand()}** hopes you have an amazing day! 🎉",
                                member.display_avatar.url)
                if cfg("birthdays", "gift", default=0):
                    p.text(f"{ui.e('gift')} A birthday gift of {ui.money(int(cfg('birthdays', 'gift', default=0)))} was added to your wallet.")
                view, files = p.build()
                try:
                    await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(users=True))
                except discord.HTTPException:
                    pass
            gift = int(cfg("birthdays", "gift", default=0) or 0)
            if gift:
                await self.bot.db.execute("INSERT INTO economy(user_id, wallet) VALUES(?, ?) ON CONFLICT(user_id) DO UPDATE SET "
                                          "wallet = wallet + excluded.wallet", (member.id, gift))
            if role:
                try:
                    await member.add_roles(role, reason="Birthday")
                except discord.Forbidden:
                    pass
        # take the birthday role off the next day
        if role and g:
            today = {(r["user_id"]) for r in await self.bot.db.all("SELECT user_id FROM birthdays WHERE month = ? AND day = ?",
                                                                    (now.month, now.day))}
            for m in list(role.members):
                if m.id not in today:
                    try:
                        await m.remove_roles(role, reason="Birthday over")
                    except discord.Forbidden:
                        pass

    @birthday.command(name="set-for", description="Set someone else's birthday (management)")
    @management_only()
    @app_commands.choices(month=MONTHS)
    async def bday_set_for(self, interaction: discord.Interaction, member: discord.Member, month: app_commands.Choice[int],
                           day: app_commands.Range[int, 1, 31]):
        await self.bot.db.execute("INSERT INTO birthdays(user_id, month, day) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                                  "month = excluded.month, day = excluded.day", (member.id, month.value, day))
        await ui.respond_text(interaction, "Saved", f"{member.mention}: {month.name} {day}.", ok=True)

    @refresh.before_loop
    async def _wait_refresh(self) -> None:
        await self.bot.wait_until_ready()

    @birthdays.before_loop
    async def _wait_birthdays(self) -> None:
        await self.bot.wait_until_ready()

    @flush.before_loop
    async def _wait_flush(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: CSRPBot):
    await bot.add_cog(Community(bot))
