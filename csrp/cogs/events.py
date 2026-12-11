"""Public events: /event create posts an event card with RSVP buttons (Going / Maybe / Can't go), optional Discord
scheduled event, a reminder that pings everyone who is going, and /event start · end · cancel · list."""
from __future__ import annotations

import datetime
import logging
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import ui
from ..bot import CSRPBot, staff_only
from ..settings import cfg
from ..util import fmt_duration, parse_when

log = logging.getLogger(__name__)
RSVP = {"going": ("Going", "csrp:check", discord.ButtonStyle.success),
        "maybe": ("Maybe", "csrp:idle", discord.ButtonStyle.secondary),
        "no": ("Can't go", "csrp:cross", discord.ButtonStyle.secondary)}
STATUS = {"scheduled": ("offair", "Scheduled"), "live": ("live", "Happening now"), "ended": ("offline", "Ended"),
          "cancelled": ("cross", "Cancelled")}
TYPES = ["Community event", "Holiday event", "Giveaway event", "Car meet", "Training", "Large scale RP", "Department event", "Other"]


class EventModal(discord.ui.Modal, title="Create a public event"):
    name = discord.ui.TextInput(label="Event name", max_length=80, placeholder="Christmas Car Meet")
    when = discord.ui.TextInput(label="When? (your server timezone)", max_length=40,
                                placeholder="2026-12-24 19:00  ·  7:30 pm  ·  in 2h")
    location = discord.ui.TextInput(label="Location", max_length=100, placeholder="In game — Downtown parking garage")
    description = discord.ui.TextInput(label="Details", style=discord.TextStyle.paragraph, max_length=1500,
                                       placeholder="What's happening, rules, prizes, what to bring…")
    extra = discord.ui.TextInput(label="Requirements / prizes (optional)", style=discord.TextStyle.paragraph,
                                 max_length=500, required=False)

    def __init__(self, cog: "Events", kind: str, ping: bool, image: Optional[str]):
        super().__init__()
        self.cog, self.kind, self.ping, self.image = cog, kind, ping, image

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.create(interaction, self)


class Events(commands.Cog):
    event = app_commands.Group(name="event", description="Public events with RSVPs", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("event", self.on_component)
        self.reminders.start()

    def cog_unload(self) -> None:
        self.reminders.cancel()

    # ---------------------------------------------------------------- card
    async def counts(self, event_id: int) -> dict[str, list[int]]:
        rows = await self.bot.db.all("SELECT user_id, status FROM event_rsvps WHERE event_id = ?", (event_id,))
        out: dict[str, list[int]] = {k: [] for k in RSVP}
        for r in rows:
            out.setdefault(r["status"], []).append(r["user_id"])
        return out

    async def card(self, ev: dict) -> ui.Panel:
        c = await self.counts(ev["id"])
        status_emoji, status_text = STATUS.get(ev["status"], STATUS["scheduled"])
        p = ui.Panel("events")
        p.title(f"{ui.e('calendar')} {ev['title']}", 2)
        p.text(f"{ui.e(status_emoji)} **{status_text}**" + (f" · {ev.get('extra_kind') or ''}" if ev.get("extra_kind") else ""))
        p.quote(ev["description"] or "")
        p.sep()
        when = int(ev["starts"])
        p.text(f"### {ui.e('info')} Event Information\n"
               f"{ui.e('clock')} **When:** <t:{when}:F> (<t:{when}:R>)\n"
               f"{ui.e('pin')} **Where:** {ev['location'] or 'In game'}\n"
               f"{ui.e('crown')} **Host:** <@{ev['host_id']}>\n"
               f"{ui.e('game')} **Join code:** `{cfg('erlc', 'join_code', default='CALRPX')}`")
        if ev.get("image_url"):
            p.items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(ev["image_url"])))
        going = c.get("going", [])
        p.sep()
        p.text(f"### {ui.e('members')} Attendance\n"
               f"{ui.e('check')} **Going:** {len(going)} · {ui.e('idle')} **Maybe:** {len(c.get('maybe', []))} · "
               f"{ui.e('cross')} **Can't go:** {len(c.get('no', []))}"
               + (f"\n-# {' '.join(f'<@{u}>' for u in going[:15])}{' …' if len(going) > 15 else ''}" if going else ""))
        if ev["status"] in ("scheduled", "live"):
            p.buttons(*[ui.button(label, ui.cid("event", "rsvp", ev["id"], key), style=style, emoji=emoji)
                        for key, (label, emoji, style) in RSVP.items()],
                      ui.link_button("Quick-Join", cfg("erlc", "quick_join_url", default=""), emoji="csrp:link"))
        p.text(f"-# Event #{ev['id']} · Press Going to get a reminder before it starts.")
        return p

    async def refresh(self, ev: dict) -> None:
        g = self.bot.guild
        channel = g.get_channel(int(ev["channel_id"])) if g and ev.get("channel_id") else None
        if channel is None or not ev.get("message_id"):
            return
        view, files = (await self.card(ev)).build()
        try:
            await channel.get_partial_message(int(ev["message_id"])).edit(view=view, attachments=files)
        except discord.HTTPException as e:
            log.debug("event refresh failed: %s", e)

    async def get(self, event_id: int) -> Optional[dict]:
        return await self.bot.db.one("SELECT * FROM events WHERE id = ?", (event_id,))

    # ---------------------------------------------------------------- create
    @event.command(name="create", description="Post a public event with RSVP buttons and a reminder")
    @staff_only()
    @app_commands.describe(kind="Type of event", ping="Ping the event role", image="Optional poster image",
                           discord_event="Also create a Discord scheduled event (shows in the server's Events list)")
    @app_commands.choices(kind=[app_commands.Choice(name=t, value=t) for t in TYPES])
    async def create_cmd(self, interaction: discord.Interaction, kind: Optional[app_commands.Choice[str]] = None,
                         ping: bool = True, image: Optional[discord.Attachment] = None, discord_event: bool = True):
        url = image.url if image and (image.content_type or "").startswith("image/") else None
        modal = EventModal(self, kind.value if kind else "Community event", ping, url)
        modal.discord_event = discord_event
        await interaction.response.send_modal(modal)

    async def create(self, interaction: discord.Interaction, m: EventModal) -> None:
        now = time.time()
        starts = parse_when(str(m.when.value), now, float(cfg("events", "utc_offset_hours", default=-8)))
        if starts is None or starts < now - 60:
            return await ui.respond_text(interaction, "I couldn't read that time",
                                         "Use `2026-12-24 19:00`, `7:30 pm`, `in 2h`, or a Discord timestamp.", ok=False)
        channel = await self.bot.channel("events")
        if channel is None:
            return await ui.respond_text(interaction, "No events channel", "Set it with `/setup channel events`.", ok=False)
        await interaction.response.defer(ephemeral=True, thinking=True)
        desc = str(m.description.value).strip()
        if str(m.extra.value or "").strip():
            desc += f"\n\n**Requirements / prizes**\n{m.extra.value.strip()}"
        event_id = await self.bot.db.execute(
            "INSERT INTO events(title, description, location, host_id, starts, channel_id, image_url, created) VALUES(?,?,?,?,?,?,?,?)",
            (str(m.name.value).strip(), desc, str(m.location.value).strip(), interaction.user.id, starts, channel.id, m.image, now))
        ev = await self.get(event_id)
        ev["extra_kind"] = m.kind
        role = await self.bot.role("event_ping") if m.ping else None
        view, files = (await self.card(ev)).build()
        msg = await channel.send(content=None, view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        if role:
            await channel.send(f"{role.mention} a new event has been posted: **{ev['title']}** <t:{int(starts)}:R>",
                               allowed_mentions=discord.AllowedMentions(roles=True), delete_after=86400)
        await self.bot.db.execute("UPDATE events SET message_id = ? WHERE id = ?", (msg.id, event_id))
        note = ""
        if getattr(m, "discord_event", True):
            try:
                start_dt = datetime.datetime.fromtimestamp(max(starts, now + 120), datetime.timezone.utc)
                sched = await interaction.guild.create_scheduled_event(
                    name=ev["title"][:100], start_time=start_dt, end_time=start_dt + datetime.timedelta(hours=2),
                    entity_type=discord.EntityType.external, location=(ev["location"] or "In game")[:100],
                    privacy_level=discord.PrivacyLevel.guild_only, description=desc[:1000])
                await self.bot.db.execute("UPDATE events SET discord_event_id = ? WHERE id = ?", (sched.id, event_id))
                note = "\nAlso added to the server's **Events** list."
            except discord.HTTPException:
                note = "\n-# Couldn't add it to the Events list (I need **Manage Events**)."
        await self.bot.log_to("bot_logs", ui.card(f"{ui.e('calendar')} Event created", lines=[
            f"**Event:** #{event_id} {ev['title']}", f"**Host:** {interaction.user.mention}", f"**Starts:** <t:{int(starts)}:F>",
            f"**Post:** {msg.jump_url}"]))
        await ui.respond_text(interaction, "Event posted", f"{msg.jump_url}{note}", ok=True)

    # ---------------------------------------------------------------- RSVP
    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        if len(args) < 3 or args[0] != "rsvp":
            return
        ev = await self.get(int(args[1]))
        status = args[2]
        if not ev or ev["status"] not in ("scheduled", "live") or status not in RSVP:
            return await ui.respond_text(interaction, "Event closed", "This event is no longer taking RSVPs.", ok=False)
        cur = await self.bot.db.one("SELECT status FROM event_rsvps WHERE event_id = ? AND user_id = ?", (ev["id"], interaction.user.id))
        if cur and cur["status"] == status:
            await self.bot.db.execute("DELETE FROM event_rsvps WHERE event_id = ? AND user_id = ?", (ev["id"], interaction.user.id))
            msg = "Your RSVP was removed."
        else:
            await self.bot.db.execute("INSERT INTO event_rsvps(event_id, user_id, status) VALUES(?,?,?) "
                                      "ON CONFLICT(event_id, user_id) DO UPDATE SET status = excluded.status",
                                      (ev["id"], interaction.user.id, status))
            msg = {"going": f"See you there! You'll be reminded {cfg('events', 'reminder_minutes', default=15)} minutes before it starts.",
                   "maybe": "Marked as maybe. You'll still get the reminder ping.", "no": "Thanks for letting us know."}[status]
        await ui.respond_text(interaction, f"{RSVP[status][0]} — {ev['title']}", msg, ok=True)
        await self.refresh(ev)

    # ---------------------------------------------------------------- reminders
    @tasks.loop(minutes=1)
    async def reminders(self) -> None:
        mins = float(cfg("events", "reminder_minutes", default=15))
        now = time.time()
        rows = await self.bot.db.all("SELECT * FROM events WHERE status = 'scheduled' AND reminded = 0 AND starts <= ?", (now + mins * 60,))
        for ev in rows:
            await self.bot.db.execute("UPDATE events SET reminded = 1 WHERE id = ?", (ev["id"],))
            c = await self.counts(ev["id"])
            users = c.get("going", []) + c.get("maybe", [])
            g = self.bot.guild
            channel = g.get_channel(int(ev["channel_id"])) if g else None
            if channel is None:
                continue
            p = ui.Panel("events")
            p.title(f"{ui.e('bell')} Starting soon: {ev['title']}", 3)
            p.quote(f"The event starts <t:{int(ev['starts'])}:R> at **{ev['location'] or 'in game'}**.\n"
                    f"Join code: `{cfg('erlc', 'join_code', default='CALRPX')}`")
            p.buttons(ui.link_button("Quick-Join", cfg("erlc", "quick_join_url", default=""), emoji="csrp:link"))
            view, files = p.build()
            try:
                await channel.send(view=view, files=files)
                if users:
                    await channel.send(" ".join(f"<@{u}>" for u in users)[:1900], delete_after=3600,
                                       allowed_mentions=discord.AllowedMentions(users=True))
            except discord.HTTPException:
                pass

    @reminders.before_loop
    async def _wait(self) -> None:
        await self.bot.wait_until_ready()

    # ---------------------------------------------------------------- manage
    async def _set_status(self, interaction: discord.Interaction, event_id: int, status: str) -> Optional[dict]:
        ev = await self.get(event_id)
        if not ev:
            await ui.respond_text(interaction, "Not found", f"No event #{event_id}.", ok=False)
            return None
        await self.bot.db.execute("UPDATE events SET status = ? WHERE id = ?", (status, event_id))
        ev["status"] = status
        await self.refresh(ev)
        if ev.get("discord_event_id") and interaction.guild:
            try:
                sched = await interaction.guild.fetch_scheduled_event(int(ev["discord_event_id"]))
                if status == "live":
                    await sched.start()
                elif status == "ended":
                    await sched.end()
                elif status == "cancelled":
                    await sched.cancel()
            except discord.HTTPException:
                pass
        return ev

    @event.command(name="start", description="Mark an event as happening now")
    @staff_only()
    async def start(self, interaction: discord.Interaction, event_id: int):
        ev = await self._set_status(interaction, event_id, "live")
        if ev:
            await ui.respond_text(interaction, "Event is live", ev["title"], ok=True)

    @event.command(name="end", description="Mark an event as ended")
    @staff_only()
    async def end(self, interaction: discord.Interaction, event_id: int):
        ev = await self._set_status(interaction, event_id, "ended")
        if ev:
            going = len((await self.counts(event_id)).get("going", []))
            await ui.respond_text(interaction, "Event ended", f"{ev['title']} · {going} RSVP'd going · "
                                  f"ran {fmt_duration(max(60, time.time() - ev['starts']))}", ok=True)

    @event.command(name="cancel", description="Cancel an event (the card shows Cancelled)")
    @staff_only()
    async def cancel(self, interaction: discord.Interaction, event_id: int, reason: Optional[str] = None):
        ev = await self._set_status(interaction, event_id, "cancelled")
        if ev:
            if reason:
                await self.bot.db.execute("UPDATE events SET description = description || ? WHERE id = ?",
                                          (f"\n\n**Cancelled:** {reason}", event_id))
                await self.refresh(await self.get(event_id))
            await ui.respond_text(interaction, "Event cancelled", ev["title"], ok=True)

    @event.command(name="list", description="Upcoming events")
    async def list_cmd(self, interaction: discord.Interaction):
        rows = await self.bot.db.all("SELECT * FROM events WHERE status IN ('scheduled','live') ORDER BY starts LIMIT 10")
        lines = [f"`#{r['id']}` **{r['title']}** — <t:{int(r['starts'])}:F> (<t:{int(r['starts'])}:R>)" for r in rows]
        p = ui.Panel("events")
        p.title(f"{ui.e('calendar')} Upcoming Events", 3)
        p.text("\n".join(lines) or "No upcoming events. Check back soon!")
        await ui.respond(interaction, p)

    @event.command(name="attendees", description="Who RSVP'd to an event")
    @staff_only()
    async def attendees(self, interaction: discord.Interaction, event_id: int):
        c = await self.counts(event_id)
        p = ui.card(f"Event #{event_id} RSVPs")
        for key, (label, emoji, _) in RSVP.items():
            p.text(f"**{ui.emo(emoji)} {label} ({len(c.get(key, []))})**\n" + (" ".join(f"<@{u}>" for u in c.get(key, [])[:60]) or "-# none"))
        await ui.respond(interaction, p)


async def setup(bot: CSRPBot):
    await bot.add_cog(Events(bot))
