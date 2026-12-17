"""Department rosters, trainings, staff of the week, strikes and weekly activity checks."""
from __future__ import annotations

import re
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import ui
from ..bot import CSRPBot, management_only, staff_only
from ..settings import cfg
from ..util import parse_when
from .shifts import hms, week_start

CALLSIGN = re.compile(r"\b(\d{1,2}[A-Z]{1,2}-\d{1,3}|[A-Z]{1,3}-\d{1,3}|\d{2}-[A-Z0-9]{1,3}|(?:Engine|Truck|Rescue|Battalion|Medic) ?\d{1,3})\b",
                      re.I)


def departments() -> dict[str, dict]:
    return {d["key"]: d for d in cfg("departments", default=[]) if d.get("key")}


def dept_choices() -> list[app_commands.Choice[str]]:
    return [app_commands.Choice(name=d.get("short") or k.upper(), value=k) for k, d in list(departments().items())[:25]]


def callsign_of(member: discord.Member) -> str:
    m = CALLSIGN.search(member.display_name)
    return m.group(1).upper() if m else ""


class StaffTools(commands.Cog):
    roster = app_commands.Group(name="roster", description="Department rosters", guild_only=True)
    training = app_commands.Group(name="training", description="Department trainings", guild_only=True)
    strike = app_commands.Group(name="strike", description="Staff strikes", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.roster_dirty = True
        bot.route("training", self.on_training)
        bot.register_panel("rosters", "rosters", self.roster_panel, "Department rosters (live)")
        self.loop.start()

    def cog_unload(self) -> None:
        self.loop.cancel()

    # ================================================================ rosters
    async def dept_role(self, key: str) -> Optional[discord.Role]:
        g = self.bot.guild
        rid = await self.bot.db.get(f"roster:role:{key}")
        if rid and g and (r := g.get_role(int(rid))):
            return r
        d = departments().get(key, {})
        short = (d.get("short") or key).lower()
        if g:   # fall back to a role named after the department ("LAPD", "LAPD Member"...)
            for r in g.roles:
                if r.name.lower() == short or r.name.lower().startswith(short + " ") or r.name.lower() == d.get("name", "").lower():
                    return r
        return None

    def rank_of(self, member: discord.Member, ranks: list[str]) -> tuple[int, str]:
        names = [r.name.lower() for r in member.roles]
        for i, rank in enumerate(ranks):
            rl = rank.lower()
            if any(n == rl or n.endswith(" " + rl) or n.endswith("| " + rl) for n in names):
                return i, rank
        return len(ranks), ""

    async def roster_panel(self) -> ui.Panel:
        p = ui.Panel("roster")
        p.title(f"{ui.e('police')} Department Rosters", 2)
        p.quote("Live list of every department member, sorted by rank. Updates automatically when roles change.")
        budget = 3300
        for key, d in departments().items():
            role = await self.dept_role(key)
            short = d.get("short") or key.upper()
            if role is None:
                p.text(f"### {ui.emo(d.get('emoji')) or ''} {short}\n-# No role set (`/roster set-role`).")
                continue
            ranks = d.get("ranks") or []
            members = sorted(role.members, key=lambda m: (self.rank_of(m, ranks)[0], m.display_name.lower()))
            lines = []
            for m in members:
                _, rank = self.rank_of(m, ranks)
                cs = callsign_of(m)
                lines.append(f"{'`' + cs + '` ' if cs else ''}{m.mention}" + (f" — {rank}" if rank else ""))
            block = "\n".join(lines[:30]) + (f"\n-# +{len(lines) - 30} more" if len(lines) > 30 else "")
            text = f"### {ui.emo(d.get('emoji')) or ''} {d.get('name', short)} — {len(members)}\n" + (block or "-# No members yet.")
            if len(text) > budget:
                text = text[:max(100, budget)] + "…"
            budget -= len(text)
            p.text(text)
            if budget < 200:
                break
        p.text(f"-# Updated <t:{int(time.time())}:R>")
        return p

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if before.roles != after.roles or before.nick != after.nick:
            self.roster_dirty = True

    @roster.command(name="set-role", description="Which role means someone is in a department")
    @management_only()
    @app_commands.choices(department=dept_choices())
    async def roster_role(self, interaction: discord.Interaction, department: app_commands.Choice[str], role: discord.Role):
        await self.bot.db.set(f"roster:role:{department.value}", role.id)
        self.roster_dirty = True
        await ui.respond_text(interaction, "Roster role set", f"**{department.name}** = {role.mention}. Rank roles are matched by name "
                              "(e.g. a role called `Sergeant` or `LAPD | Sergeant`).", ok=True)

    @roster.command(name="view", description="Show one department's roster")
    @app_commands.choices(department=dept_choices())
    async def roster_view(self, interaction: discord.Interaction, department: app_commands.Choice[str]):
        d = departments()[department.value]
        role = await self.dept_role(department.value)
        if role is None:
            return await ui.respond_text(interaction, "No role", "Management: `/roster set-role`.", ok=False)
        ranks = d.get("ranks") or []
        members = sorted(role.members, key=lambda m: (self.rank_of(m, ranks)[0], m.display_name.lower()))
        lines = [f"{'`' + callsign_of(m) + '` ' if callsign_of(m) else ''}{m.mention} — {self.rank_of(m, ranks)[1] or 'Member'}"
                 for m in members[:60]]
        await ui.respond(interaction, ui.card(f"{d.get('name')} — {len(members)}", "\n".join(lines) or "No members.", banner="roster"))

    # ================================================================ trainings
    async def training_card(self, t: dict) -> ui.Panel:
        d = departments().get(t["department"], {})
        signups = await self.bot.db.all("SELECT user_id FROM training_signups WHERE training_id = ?", (t["id"],))
        status = {"scheduled": ("offair", "Scheduled"), "live": ("live", "Happening now"), "done": ("offline", "Finished"),
                  "cancelled": ("cross", "Cancelled")}.get(t["status"], ("offair", t["status"]))
        p = ui.Panel("training")
        p.title(f"{ui.emo(d.get('emoji')) or ui.e('police')} {d.get('short', t['department'].upper())} Training — {t['title']}", 2)
        p.text(f"{ui.e(status[0])} **{status[1]}**")
        p.quote(f"**When:** <t:{int(t['starts'])}:F> (<t:{int(t['starts'])}:R>)\n**Host:** <@{t['host_id']}>\n"
                f"**Department:** {d.get('name', t['department'])}" + (f"\n**Notes:** {t['notes']}" if t.get("notes") else ""))
        p.text(f"### {ui.e('members')} Signed up — {len(signups)}\n" + (" ".join(f"<@{r['user_id']}>" for r in signups[:40]) or "-# Nobody yet."))
        if t["status"] in ("scheduled", "live"):
            p.buttons(ui.button("Sign up", ui.cid("training", "join", t["id"]), style=discord.ButtonStyle.success, emoji="csrp:check"),
                      ui.button("Leave", ui.cid("training", "leave", t["id"]), emoji="csrp:cross"))
        p.text(f"-# Training #{t['id']} · you'll be pinged {int(cfg('trainings', 'reminder_minutes', default=15))} min before it starts")
        return p

    async def refresh_training(self, t: dict) -> None:
        g = self.bot.guild
        ch = g.get_channel(int(t["channel_id"])) if g and t.get("channel_id") else None
        if ch and t.get("message_id"):
            view, files = (await self.training_card(t)).build()
            try:
                await ch.get_partial_message(int(t["message_id"])).edit(view=view, attachments=files)
            except discord.HTTPException:
                pass

    async def on_training(self, interaction: discord.Interaction, args: list[str]) -> None:
        if len(args) < 2 or not args[1].isdigit():
            return
        t = await self.bot.db.one("SELECT * FROM trainings WHERE id = ?", (int(args[1]),))
        if not t or t["status"] not in ("scheduled", "live"):
            return await ui.respond_text(interaction, "Closed", "This training isn't taking sign-ups.", ok=False)
        if args[0] == "join":
            await self.bot.db.execute("INSERT OR IGNORE INTO training_signups(training_id, user_id) VALUES(?,?)", (t["id"], interaction.user.id))
            await ui.respond_text(interaction, "Signed up", f"See you <t:{int(t['starts'])}:R>!", ok=True)
        else:
            await self.bot.db.execute("DELETE FROM training_signups WHERE training_id = ? AND user_id = ?", (t["id"], interaction.user.id))
            await ui.respond_text(interaction, "Removed", "You left the training.")
        await self.refresh_training(t)

    @training.command(name="schedule", description="Schedule a department training with sign-ups")
    @app_commands.describe(when="e.g. 2026-12-20 19:00, 7:30 pm, in 2h", title="e.g. Patrol basics, Pursuit & PIT, Radio")
    @app_commands.choices(department=dept_choices())
    @staff_only()
    async def schedule(self, interaction: discord.Interaction, department: app_commands.Choice[str], when: str,
                       title: app_commands.Range[str, 3, 60], notes: Optional[str] = None):
        starts = parse_when(when, time.time(), float(cfg("events", "utc_offset_hours", default=-8)))
        if starts is None:
            return await ui.respond_text(interaction, "Couldn't read the time", "Use `2026-12-20 19:00`, `7:30 pm` or `in 2h`.", ok=False)
        channel = await self.bot.channel("trainings")
        if channel is None:
            return await ui.respond_text(interaction, "No trainings channel", "Set it with `/setup channel trainings`.", ok=False)
        tid = await self.bot.db.execute("INSERT INTO trainings(department, title, starts, host_id, channel_id, notes) VALUES(?,?,?,?,?,?)",
                                        (department.value, title, starts, interaction.user.id, channel.id, (notes or "")[:300]))
        t = await self.bot.db.one("SELECT * FROM trainings WHERE id = ?", (tid,))
        role = await self.dept_role(department.value)
        view, files = (await self.training_card(t)).build()
        if role and cfg("trainings", "ping_department", default=False):
            await channel.send(role.mention, allowed_mentions=discord.AllowedMentions(roles=True), delete_after=3600)
        msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        await self.bot.db.execute("UPDATE trainings SET message_id = ? WHERE id = ?", (msg.id, tid))
        await ui.respond_text(interaction, "Training posted", msg.jump_url, ok=True)

    @training.command(name="end", description="Mark a training as finished (or cancelled)")
    @staff_only()
    async def end(self, interaction: discord.Interaction, training_id: int, cancelled: bool = False):
        t = await self.bot.db.one("SELECT * FROM trainings WHERE id = ?", (training_id,))
        if not t:
            return await ui.respond_text(interaction, "Not found", ok=False)
        t["status"] = "cancelled" if cancelled else "done"
        await self.bot.db.execute("UPDATE trainings SET status = ? WHERE id = ?", (t["status"], training_id))
        await self.refresh_training(t)
        await ui.respond_text(interaction, "Updated", f"Training #{training_id} {t['status']}.", ok=True)

    @training.command(name="pass", description="Pass someone on a training (gives the department role)")
    @app_commands.choices(department=dept_choices())
    @staff_only()
    async def pass_(self, interaction: discord.Interaction, member: discord.Member, department: app_commands.Choice[str],
                    note: Optional[str] = None, extra_role: Optional[discord.Role] = None):
        await self._result(interaction, member, department, True, note, extra_role)

    @training.command(name="fail", description="Record a failed training")
    @app_commands.choices(department=dept_choices())
    @staff_only()
    async def fail(self, interaction: discord.Interaction, member: discord.Member, department: app_commands.Choice[str],
                   note: Optional[str] = None):
        await self._result(interaction, member, department, False, note, None)

    async def _result(self, interaction, member, department, passed, note, extra_role) -> None:
        await self.bot.db.execute("INSERT INTO training_results(user_id, department, passed, by_id, note, at) VALUES(?,?,?,?,?,?)",
                                  (member.id, department.value, int(passed), interaction.user.id, note or "", time.time()))
        given = []
        if passed:
            for role in [await self.dept_role(department.value), extra_role]:
                if role and role not in member.roles:
                    try:
                        await member.add_roles(role, reason=f"Passed {department.name} training")
                        given.append(role.mention)
                    except discord.Forbidden:
                        pass
        p = ui.card(f"{department.name} training {'passed' if passed else 'not passed'}", banner="training", footer=True, ok=passed)
        p.text(f"{member.mention} {'passed' if passed else 'did not pass'} the **{department.name}** training."
               + (f"\n**Roles:** {' '.join(given)}" if given else "") + (f"\n**Note:** {note}" if note else ""))
        try:
            view, files = p.build(timeout=None)
            await member.send(view=view, files=files)
        except discord.HTTPException:
            pass
        await self.bot.log_to("staff_updates" if passed else "bot_logs", p)
        self.roster_dirty = True
        await ui.respond_text(interaction, "Recorded", f"{member.mention}: {'passed' if passed else 'failed'}.", ok=passed)

    # ================================================================ strikes
    async def active_strikes(self, uid: int) -> list[dict]:
        days = float(cfg("strikes", "expire_days", default=60))
        return await self.bot.db.all("SELECT * FROM strikes WHERE user_id = ? AND active = 1 AND at >= ? ORDER BY id",
                                     (uid, time.time() - days * 86400))

    async def add_strike(self, member: discord.Member, by: Optional[discord.abc.User], reason: str) -> int:
        await self.bot.db.execute("INSERT INTO strikes(user_id, by_id, reason, at) VALUES(?,?,?,?)",
                                  (member.id, by.id if by else 0, reason[:300], time.time()))
        n = len(await self.active_strikes(member.id))
        limit = int(cfg("strikes", "limit", default=3))
        p = ui.card(f"Staff strike {n}/{limit}", banner="strikes", footer=True, ok=False)
        p.text(f"You received a staff strike in **{ui.brand()}**.\n**Reason:** {reason}\n"
               f"Strikes expire after {int(float(cfg('strikes', 'expire_days', default=60)))} days. At {limit} strikes, management reviews your position.")
        try:
            view, files = p.build(timeout=None)
            await member.send(view=view, files=files)
        except discord.HTTPException:
            pass
        await self.bot.log_to("staff_updates", ui.card(f"{ui.e('warning')} Staff strike", banner="strikes", lines=[
            f"**Staff:** {member.mention}", f"**Strikes:** {n}/{limit}", f"**Reason:** {reason}", f"**By:** {by.mention if by else 'automatic'}"]))
        if n >= limit:
            role = await self.bot.role("management")
            ch = await self.bot.channel("staff_updates") or await self.bot.channel("bot_logs")
            if ch:
                await ch.send(f"{role.mention if role else ''} ⚠️ {member.mention} has reached **{n} strikes**. Management review needed.",
                              allowed_mentions=discord.AllowedMentions(roles=True))
        return n

    @strike.command(name="add", description="Give a staff member a strike")
    @management_only()
    async def strike_add(self, interaction: discord.Interaction, member: discord.Member, reason: str):
        n = await self.add_strike(member, interaction.user, reason)
        await ui.respond_text(interaction, "Strike given", f"{member.mention} now has {n} active strike(s).", ok=True)

    @strike.command(name="remove", description="Remove a strike by its number")
    @management_only()
    async def strike_remove(self, interaction: discord.Interaction, strike_id: int):
        await self.bot.db.execute("UPDATE strikes SET active = 0 WHERE id = ?", (strike_id,))
        await ui.respond_text(interaction, "Strike removed", f"#{strike_id}", ok=True)

    @strike.command(name="list", description="A staff member's active strikes")
    @staff_only()
    async def strike_list(self, interaction: discord.Interaction, member: discord.Member):
        rows = await self.active_strikes(member.id)
        await ui.respond(interaction, ui.card(f"Strikes — {member.display_name} ({len(rows)})", banner="strikes", lines=[
            f"`#{r['id']}` <t:{int(r['at'])}:d> — {r['reason']} (by {'<@' + str(r['by_id']) + '>' if r['by_id'] else 'automatic'})"
            for r in rows] or ["No active strikes."]))

    # ================================================================ weekly jobs
    async def shift_seconds(self, uid: int, since: float, until: float) -> float:
        row = await self.bot.db.one("SELECT SUM(COALESCE(end, ?) - start - break_s) AS t FROM shifts WHERE user_id = ? AND start >= ? AND start < ?",
                                    (until, uid, since, until))
        return float((row or {}).get("t") or 0)

    async def staff_of_week(self, since: float, until: float) -> Optional[tuple[discord.Member, dict]]:
        staff = await self.bot.role("staff")
        if staff is None:
            return None
        best = None
        for m in staff.members:
            if m.bot:
                continue
            secs = await self.shift_seconds(m.id, since, until)
            tickets = (await self.bot.db.one("SELECT COUNT(*) AS n FROM tickets WHERE closed_by = ? AND closed_at >= ? AND closed_at < ?",
                                             (m.id, since, until)) or {}).get("n", 0)
            cases = (await self.bot.db.one("SELECT COUNT(*) AS n FROM mod_cases WHERE mod_id = ? AND at >= ? AND at < ?",
                                           (m.id, since, until)) or {}).get("n", 0)
            score = secs / 3600 * 10 + tickets * 4 + cases * 2
            if score > 0 and (best is None or score > best[1]["score"]):
                best = (m, {"score": score, "secs": secs, "tickets": tickets, "cases": cases})
        return best

    async def weekly(self) -> None:
        """Runs once each week after the Monday reset: staff of the week + activity check for the week that ended."""
        until = week_start()
        since = until - 7 * 86400
        channel = await self.bot.channel("staff_updates")
        # staff of the week
        if cfg("staff_of_week", "enabled", default=True):
            best = await self.staff_of_week(since, until)
            if best and channel:
                m, s = best
                p = ui.Panel("staff_week", accent_color=0xF1C40F)
                p.thumb_section(f"### {ui.e('trophy')} Staff of the Week\nCongratulations {m.mention}! 🎉\n"
                                f"**Time on shift:** {hms(s['secs'])}\n**Tickets closed:** {s['tickets']}\n**Moderation actions:** {s['cases']}",
                                m.display_avatar.url)
                p.text("-# Picked automatically from shift time, tickets and moderation. Thank you for your hard work!")
                view, files = p.build()
                await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(users=True))
                role = await self.bot.role("staff_of_week")
                if role:
                    for old in list(role.members):
                        if old.id != m.id:
                            try:
                                await old.remove_roles(role, reason="Staff of the week ended")
                            except discord.Forbidden:
                                pass
                    try:
                        await m.add_roles(role, reason="Staff of the week")
                    except discord.Forbidden:
                        pass
        # activity check
        quota = float(cfg("shifts", "weekly_quota_hours", default=3)) * 3600
        staff = await self.bot.role("staff")
        if quota > 0 and staff and cfg("activity_check", "enabled", default=True):
            loa = await self.bot.role("loa")
            missed = []
            for m in staff.members:
                if m.bot or (loa and loa in m.roles):
                    continue
                secs = await self.shift_seconds(m.id, since, until)
                if secs < quota:
                    missed.append((m, secs))
            if missed and channel:
                p = ui.Panel("activity", accent_color=0xFAA61A)
                p.title(f"{ui.e('stopwatch')} Weekly Activity Check", 3)
                p.text(f"These staff members didn't reach the **{hms(quota)}** quota last week:\n"
                       + "\n".join(f"{m.mention} — {hms(s)}" for m, s in missed[:40]))
                p.text("-# On LOA? You're skipped. Submit an LOA with `/staff loa request` if you'll be away.")
                view, files = p.build()
                await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(users=True))
            if cfg("activity_check", "auto_strike", default=False):
                for m, _ in missed:
                    await self.add_strike(m, None, "Missed the weekly shift quota")

    @tasks.loop(minutes=5)
    async def loop(self) -> None:
        if self.roster_dirty:
            self.roster_dirty = False
            await self.bot.refresh_panel("rosters")
        # training reminders
        mins = float(cfg("trainings", "reminder_minutes", default=15))
        for t in await self.bot.db.all("SELECT * FROM trainings WHERE status = 'scheduled' AND reminded = 0 AND starts <= ?",
                                       (time.time() + mins * 60,)):
            await self.bot.db.execute("UPDATE trainings SET reminded = 1 WHERE id = ?", (t["id"],))
            users = await self.bot.db.all("SELECT user_id FROM training_signups WHERE training_id = ?", (t["id"],))
            g = self.bot.guild
            ch = g.get_channel(int(t["channel_id"])) if g and t.get("channel_id") else None
            if ch and users:
                await ch.send(f"{ui.e('bell')} **{t['title']}** training starts <t:{int(t['starts'])}:R>! "
                              + " ".join(f"<@{u['user_id']}>" for u in users)[:1800],
                              allowed_mentions=discord.AllowedMentions(users=True), delete_after=7200)
        # weekly jobs (once per week, after Monday 00:00 UTC)
        ws = week_start()
        if float(await self.bot.db.get("weekly:last", 0) or 0) < ws:
            await self.bot.db.set("weekly:last", ws)
            if await self.bot.db.get("weekly:started"):
                await self.weekly()
            else:
                await self.bot.db.set("weekly:started", True)   # first run: don't judge a week the bot wasn't tracking

    @loop.before_loop
    async def _wait(self) -> None:
        await self.bot.wait_until_ready()

    @app_commands.command(name="staff-week", description="Preview who'd be Staff of the Week right now (management)")
    @app_commands.guild_only()
    @management_only()
    async def staff_week(self, interaction: discord.Interaction):
        best = await self.staff_of_week(week_start(), time.time())
        if not best:
            return await ui.respond_text(interaction, "Nobody yet", "No shifts, tickets or moderation this week.")
        m, s = best
        await ui.respond(interaction, ui.card(f"{ui.e('trophy')} Leading this week", banner="staff_week", lines=[
            f"{m.mention}", f"**Shift:** {hms(s['secs'])} · **Tickets:** {s['tickets']} · **Mod actions:** {s['cases']}",
            "-# Posted automatically every Monday in the staff updates channel."]))


async def setup(bot: CSRPBot):
    await bot.add_cog(StaffTools(bot))
