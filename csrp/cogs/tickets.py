"""Support tickets.

Category -> urgency -> short form -> private channel with a ticket card: Claim / Unclaim, Request close, Close,
and a staff-only urgency switcher. Close requests auto-close after a while if nobody answers. On close the opener gets
a DM summary with a 1-5 star rating, and a transcript goes to the ticket log.
"""
from __future__ import annotations

import asyncio
import io
import json
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import ui
from ..bot import CSRPBot, staff_only
from ..settings import cfg
from ..util import fmt_duration

URGENCY = {
    "low": ("🟢", "Low", "No rush — general questions", 0x3BA55D),
    "normal": ("🟡", "Normal", "Needs an answer today", 0xFAA61A),
    "high": ("🟠", "High", "Affecting you right now", 0xF47B20),
    "urgent": ("🔴", "Urgent", "Serious issue — staff are pinged", 0xED4245),
}


def categories() -> dict[str, dict]:
    return {c["key"]: c for c in cfg("tickets", "categories", default=[]) if c.get("key")}


def urgency_options() -> list[discord.SelectOption]:
    return [discord.SelectOption(label=n, value=k, emoji=d, description=desc) for k, (d, n, desc, _) in URGENCY.items()]


class TicketModal(discord.ui.Modal):
    def __init__(self, cog: "Tickets", key: str, urgency: str):
        cat = categories().get(key, {"name": "Support"})
        super().__init__(title=f"{cat['name']}"[:45], timeout=900)
        self.cog, self.key, self.urgency = cog, key, urgency
        self.subject = discord.ui.TextInput(label="Subject", placeholder="A short summary of your issue", max_length=100)
        self.details = discord.ui.TextInput(label="Details", style=discord.TextStyle.paragraph, max_length=1000,
                                            placeholder="Explain what you need help with")
        self.add_item(self.subject)
        self.add_item(self.details)
        self.extra: list[tuple[str, discord.ui.TextInput]] = []
        for f in (cat.get("fields") or [])[:3]:
            long = f.get("style") == "long"
            ti = discord.ui.TextInput(label=f["label"][:45], required=f.get("required", True), max_length=500 if long else 150,
                                      style=discord.TextStyle.paragraph if long else discord.TextStyle.short)
            self.extra.append((f["label"], ti))
            self.add_item(ti)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        fields = {label: str(ti.value) for label, ti in self.extra if str(ti.value).strip()}
        await self.cog.open_ticket(interaction, self.key, self.urgency, str(self.subject.value), str(self.details.value), fields)


class CloseModal(discord.ui.Modal, title="Close ticket"):
    reason = discord.ui.TextInput(label="Reason", required=False, max_length=300, placeholder="e.g. Resolved")

    def __init__(self, cog: "Tickets"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.close(interaction, str(self.reason.value or "") or "No reason given")


class Tickets(commands.Cog):
    ticket = app_commands.Group(name="ticket", description="Support ticket tools", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("ticket", self.on_component)
        bot.register_panel("assistance", "assistance", self.panel, "Assistance tickets")
        self.auto_close.start()

    def cog_unload(self):
        self.auto_close.cancel()

    # ================================================================ panel
    async def panel(self) -> ui.Panel:
        p = ui.Panel("assistance")
        rt = cfg("tickets", "response_time", default="")
        intro = cfg("tickets", "intro", default="Need assistance? Open a ticket below.").strip()
        p.quote(f"{ui.e('info')} " + intro + (f" Our usual response time is `{rt}`." if rt else ""))
        cats = categories()
        p.text(f"**{ui.e('ticket')} Categories:**\n" + "\n".join(
            f"{ui.emo(c.get('emoji')) or ui.e('dot')} `{c['name']}` - {c.get('description', '')}" for c in cats.values()))
        p.text("**Urgency levels:** " + " · ".join(f"{d} {n}" for d, n, _, _ in URGENCY.values()))
        p.sep()
        opts = [ui.option(c["name"], k, c.get("emoji"), c.get("description")) for k, c in cats.items()][:25]
        if opts:
            p.select(discord.ui.Select(custom_id=ui.cid("ticket", "open"), placeholder="Select a ticket category", options=opts))
        return p

    # ================================================================ routing
    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        values = (interaction.data or {}).get("values") or [""]
        if action == "open":
            return await self.ask_urgency(interaction, values[0])
        if action == "urg" and len(args) > 1:
            if values[0] not in URGENCY or args[1] not in categories():
                return
            return await interaction.response.send_modal(TicketModal(self, args[1], values[0]))
        if action == "rate" and len(args) > 2:
            return await self.rate(interaction, int(args[1]), int(args[2]))
        row = await self.row(interaction.channel_id)
        if not row:
            return await ui.respond_text(interaction, "Not an open ticket", "This ticket was already closed.", ok=False)
        staff = await self.can_handle(interaction.user, row)
        opener = interaction.user.id == row["user_id"]
        if action == "claim":
            if not staff:
                return await ui.respond_text(interaction, "Not allowed", "Only the support team can claim tickets.", ok=False)
            await self.claim(interaction, row)
        elif action == "reqclose":
            if not (staff or opener):
                return await ui.respond_text(interaction, "Not allowed", ok=False)
            await self.request_close(interaction, row, staff)
        elif action == "confirmclose":
            requester = row["close_requested_by"]
            if not requester:
                return await ui.respond_text(interaction, "No close request", "There is no open close request.", ok=False)
            # the other side confirms: staff asked -> opener confirms; opener asked -> staff confirm (staff can always close)
            if not (staff or (opener and requester != row["user_id"])):
                return await ui.respond_text(interaction, "Waiting for the other side", "The support team needs to confirm this.", ok=False)
            await self.close(interaction, "Resolved — close request accepted")
        elif action == "keepopen":
            if not (staff or opener):
                return await ui.respond_text(interaction, "Not allowed", ok=False)
            await self.bot.db.execute("UPDATE tickets SET close_requested_by = NULL WHERE id = ?", (row["id"],))
            await self.bot.db.delete(f"ticket:closereq:{row['id']}")
            await interaction.response.edit_message(content=f"↩️ {interaction.user.mention} kept the ticket open.", view=None)
        elif action == "close":
            if not (staff or opener):
                return await ui.respond_text(interaction, "Not allowed", ok=False)
            await interaction.response.send_modal(CloseModal(self))
        elif action == "seturg":
            if not staff:
                return await ui.respond_text(interaction, "Not allowed", "Only staff can change the urgency.", ok=False)
            await self.set_urgency(interaction, row, values[0])

    # ================================================================ helpers
    async def row(self, channel_id: Optional[int]) -> Optional[dict]:
        return await self.bot.db.one("SELECT * FROM tickets WHERE channel_id = ? AND status = 'open'", (channel_id,))

    async def can_handle(self, member, row: dict) -> bool:
        role_key = categories().get(row["category"], {}).get("role", "support")
        return await self.bot.has_role(member, role_key, "staff", "management", "senior_high_rank")

    @staticmethod
    def channel_name(key: str, number: int, urgency: str) -> str:
        return f"{URGENCY.get(urgency, URGENCY['normal'])[0]}・{key.replace('_', '-')}-{number:04d}"

    async def card(self, row: dict) -> ui.Panel:
        cat = categories().get(row["category"], {"name": row["category"]})
        dot, label, _, color = URGENCY.get(row.get("urgency") or "normal", URGENCY["normal"])
        p = ui.Panel("tickets", accent_color=color)
        p.title(f"{ui.emo(cat.get('emoji')) or ''} {cat['name']} · Ticket #{row['id']:04d}", 3)
        claimed = f"<@{row['claimed_by']}>" if row.get("claimed_by") else "*Unclaimed*"
        p.quote(f"**Opened by:** <@{row['user_id']}>\n**Urgency:** {dot} {label}\n**Subject:** {row.get('subject') or '—'}\n"
                f"**Claimed by:** {claimed}\n**Opened:** <t:{int(row['created_at'])}:R>")
        fields = json.loads(row.get("fields") or "{}")
        if fields.get("_details"):
            p.text(f"**Details**\n{fields['_details']}")
        extra = {k: v for k, v in fields.items() if not k.startswith("_")}
        if extra:
            p.text("\n".join(f"**{k}**\n{v}" for k, v in extra.items()))
        p.text("-# Thanks for reaching out! Please don't ping staff — they'll be with you shortly.")
        p.sep()
        claimed_now = bool(row.get("claimed_by"))
        p.buttons(ui.button("Unclaim" if claimed_now else "Claim", ui.cid("ticket", "claim"),
                            style=discord.ButtonStyle.secondary if claimed_now else discord.ButtonStyle.success, emoji="csrp:check"),
                  ui.button("Request close", ui.cid("ticket", "reqclose"), emoji="csrp:clock"),
                  ui.button("Close", ui.cid("ticket", "close"), style=discord.ButtonStyle.danger, emoji="csrp:lock"))
        p.select(discord.ui.Select(custom_id=ui.cid("ticket", "seturg"), placeholder="Change urgency (staff)", options=urgency_options()))
        return p

    async def refresh(self, row_id: int) -> None:
        row = await self.bot.db.one("SELECT * FROM tickets WHERE id = ?", (row_id,))
        if not row or not row.get("message_id"):
            return
        ch = self.bot.get_channel(row["channel_id"])
        if ch:
            view, _ = (await self.card(row)).build()
            try:
                await ch.get_partial_message(row["message_id"]).edit(view=view)
            except discord.HTTPException:
                pass

    # ================================================================ opening
    async def ask_urgency(self, interaction: discord.Interaction, key: str) -> None:
        cat = categories().get(key)
        if not cat:
            return await ui.respond_text(interaction, "Unknown category", ok=False)
        p = ui.card(f"{ui.emo(cat.get('emoji')) or ''} {cat['name']}", "How urgent is your issue?")
        p.select(discord.ui.Select(custom_id=ui.cid("ticket", "urg", key), placeholder="Choose an urgency", options=urgency_options()))
        await ui.respond(interaction, p)

    async def open_ticket(self, interaction: discord.Interaction, key: str, urgency: str, subject: str, details: str,
                          fields: dict) -> None:
        cat = categories().get(key)
        guild = interaction.guild
        if not cat or guild is None:
            return await ui.respond_text(interaction, "Unknown category", ok=False)
        mine = await self.bot.db.all("SELECT channel_id, category FROM tickets WHERE user_id = ? AND status = 'open'", (interaction.user.id,))
        mine = [r for r in mine if guild.get_channel(r["channel_id"])]
        same = next((r for r in mine if r["category"] == key), None)
        if same:
            return await ui.respond_text(interaction, "You already have this kind of ticket open", f"<#{same['channel_id']}>", ok=False)
        if len(mine) >= int(cfg("tickets", "max_open_per_user", default=3)):
            return await ui.respond_text(interaction, "Too many open tickets", "Please close one of your tickets first.", ok=False)
        await interaction.response.defer(ephemeral=True, thinking=True)
        parent = await self.bot.channel("ticket_category")
        handler_role = await self.bot.role(cat.get("role", "support"))
        allow = discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True, embed_links=True, read_message_history=True)
        overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False), interaction.user: allow,
                      guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True,
                                                            read_message_history=True, attach_files=True)}
        for r in [handler_role] + [await self.bot.role(k) for k in ("management", "senior_high_rank")]:
            if r:
                overwrites[r] = allow
        number = (await self.bot.db.one("SELECT COALESCE(MAX(id), 0) + 1 AS n FROM tickets"))["n"]
        try:
            channel = await guild.create_text_channel(
                self.channel_name(key, number, urgency), overwrites=overwrites,
                category=parent if isinstance(parent, discord.CategoryChannel) else None,
                topic=f"{cat['name']} • {subject[:80]} • opened by {interaction.user} ({interaction.user.id})")
        except discord.Forbidden:
            return await ui.respond_text(interaction, "Missing permissions", "I need Manage Channels to open tickets.", ok=False)
        fields = {"_details": details, **fields}
        tid = await self.bot.db.execute(
            "INSERT INTO tickets(channel_id, user_id, category, created_at, urgency, subject, fields) VALUES(?,?,?,?,?,?,?)",
            (channel.id, interaction.user.id, key, time.time(), urgency, subject[:100], json.dumps(fields)))
        row = await self.bot.db.one("SELECT * FROM tickets WHERE id = ?", (tid,))
        panel = await self.card(row)
        pings = [interaction.user.mention] + ([handler_role.mention] if handler_role else [])
        if urgency == "urgent" and (mgmt := await self.bot.role("management")):
            pings.append(mgmt.mention)
        panel.items.insert(0, discord.ui.TextDisplay(" ".join(pings)))
        view, files = panel.build()
        msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(users=True, roles=True))
        await self.bot.db.execute("UPDATE tickets SET message_id = ? WHERE id = ?", (msg.id, tid))
        try:
            await msg.pin()
        except discord.HTTPException:
            pass
        d, n, _, _ = URGENCY[urgency]
        await ui.respond_text(interaction, f"{ui.e('check')} Ticket opened", f"{channel.mention} — {d} {n} urgency.", ok=True)

    # ================================================================ actions
    async def claim(self, interaction: discord.Interaction, row: dict) -> None:
        if row["claimed_by"] and row["claimed_by"] != interaction.user.id and not await self.bot.is_management(interaction.user):
            return await ui.respond_text(interaction, "Already claimed", f"Claimed by <@{row['claimed_by']}>.", ok=False)
        new = None if row["claimed_by"] == interaction.user.id else interaction.user.id
        await self.bot.db.execute("UPDATE tickets SET claimed_by = ? WHERE id = ?", (new, row["id"]))
        text = (f"🙋 {interaction.user.mention} has claimed this ticket and will be assisting you." if new
                else f"↩️ {interaction.user.mention} unclaimed this ticket.")
        await interaction.response.send_message(text, allowed_mentions=discord.AllowedMentions.none())
        await self.refresh(row["id"])

    async def request_close(self, interaction: discord.Interaction, row: dict, by_staff: bool) -> None:
        await self.bot.db.execute("UPDATE tickets SET close_requested_by = ? WHERE id = ?", (interaction.user.id, row["id"]))
        await self.bot.db.set(f"ticket:closereq:{row['id']}", time.time())
        hours = int(cfg("tickets", "auto_close_hours", default=24))
        if by_staff:
            text = (f"<@{row['user_id']}>, {interaction.user.mention} has requested to close this ticket. "
                    "If your issue is resolved, press **Close ticket**."
                    + (f" It closes automatically in {hours}h if there's no answer." if hours else ""))
        else:
            who = f"<@{row['claimed_by']}>" if row["claimed_by"] else "Support team"
            text = f"{who}, {interaction.user.mention} would like to close this ticket. Staff can confirm below."
        view = discord.ui.View(timeout=None)
        view.add_item(ui.button("Close ticket", ui.cid("ticket", "confirmclose"), style=discord.ButtonStyle.success, emoji="csrp:check"))
        view.add_item(ui.button("Keep open", ui.cid("ticket", "keepopen"), emoji="csrp:cross"))
        await interaction.response.send_message(text, view=view, allowed_mentions=discord.AllowedMentions(users=True))

    async def set_urgency(self, interaction: discord.Interaction, row: dict, urgency: str) -> None:
        if urgency not in URGENCY:
            return
        await self.bot.db.execute("UPDATE tickets SET urgency = ? WHERE id = ?", (urgency, row["id"]))
        d, n, _, _ = URGENCY[urgency]
        await interaction.response.send_message(f"{d} Urgency changed to **{n}** by {interaction.user.mention}.",
                                                allowed_mentions=discord.AllowedMentions.none())
        await self.refresh(row["id"])
        try:   # Discord allows two renames per 10 minutes; skip quietly if limited
            await asyncio.wait_for(interaction.channel.edit(name=self.channel_name(row["category"], row["id"], urgency)), 5)
        except (discord.HTTPException, asyncio.TimeoutError):
            pass

    async def close(self, interaction: discord.Interaction, reason: str) -> None:
        row = await self.row(interaction.channel_id)
        channel = interaction.channel
        if not row or not isinstance(channel, discord.TextChannel):
            return await ui.respond_text(interaction, "Not a ticket", ok=False)
        if interaction.response.is_done():
            await channel.send("🔒 Closing this ticket in 5 seconds…")
        else:
            await interaction.response.send_message("🔒 Closing this ticket in 5 seconds…")
        await self.finish(row, channel, interaction.user, reason)

    async def finish(self, row: dict, channel: discord.TextChannel, closer: discord.abc.User, reason: str) -> None:
        lines = []
        async for m in channel.history(limit=2000, oldest_first=True):
            text = m.content or ("[panel]" if m.components else "")
            if m.attachments:
                text += " " + " ".join(a.url for a in m.attachments)
            lines.append(f"[{m.created_at:%Y-%m-%d %H:%M}] {m.author}: {text}")
        await self.bot.db.execute("UPDATE tickets SET status = 'closed', closed_at = ?, closed_by = ?, reason = ? WHERE id = ?",
                                  (time.time(), closer.id, reason, row["id"]))
        await self.bot.db.delete(f"ticket:closereq:{row['id']}")
        cat = categories().get(row["category"], {"name": row["category"]})
        d, n, _, _ = URGENCY.get(row.get("urgency") or "normal", URGENCY["normal"])
        claimed = f"<@{row['claimed_by']}>" if row["claimed_by"] else "nobody"
        summary = [f"**Ticket:** #{row['id']:04d} · {cat['name']}", f"**Subject:** {row.get('subject') or '—'}",
                   f"**Urgency:** {d} {n}", f"**Opened by:** <@{row['user_id']}>", f"**Claimed by:** {claimed}",
                   f"**Closed by:** {closer.mention}", f"**Reason:** {reason}",
                   f"**Open for:** {fmt_duration(time.time() - row['created_at'])}"]
        log_channel = await self.bot.channel("ticket_logs")
        if log_channel:
            p = ui.card(f"{ui.e('lock')} Ticket closed", banner="tickets", footer=True, lines=summary)
            p.file(discord.File(io.BytesIO("\n".join(lines).encode("utf-8")), filename=f"ticket-{row['id']:04d}.txt"))
            view, files = p.build()
            try:
                await log_channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass
        g = self.bot.guild
        member = g.get_member(row["user_id"]) if g else None
        if member:
            p = ui.card(f"{ui.e('lock')} Your ticket was closed", f"Your **{cat['name']}** ticket in **{ui.brand()}** has been closed.",
                        banner="tickets", footer=True, lines=[summary[0], summary[1], summary[4], summary[5], summary[6], summary[7]])
            p.text("**How was your support?** Rate it below:")
            p.buttons(*[ui.button("⭐" * i, ui.cid("ticket", "rate", row["id"], i)) for i in range(1, 6)])
            try:
                view, files = p.build(timeout=None)
                await member.send(view=view, files=files)
            except discord.HTTPException:
                pass
        await asyncio.sleep(5)
        try:
            await channel.delete(reason=f"Ticket closed by {closer}")
        except discord.HTTPException:
            pass

    async def rate(self, interaction: discord.Interaction, tid: int, stars: int) -> None:
        row = await self.bot.db.one("SELECT * FROM tickets WHERE id = ? AND user_id = ?", (tid, interaction.user.id))
        if not row:
            return await ui.respond_text(interaction, "Not your ticket", ok=False)
        if row.get("rating"):
            return await ui.respond_text(interaction, "Already rated", f"You gave this ticket {'⭐' * row['rating']}.")
        stars = max(1, min(5, stars))
        await self.bot.db.execute("UPDATE tickets SET rating = ? WHERE id = ?", (stars, tid))
        await ui.respond_text(interaction, "Thanks for your feedback!", "⭐" * stars, ok=True, ephemeral=False)
        handled = f"<@{row['claimed_by']}>" if row["claimed_by"] else "nobody"
        await self.bot.log_to("ticket_logs", ui.card(f"Ticket #{tid:04d} rated {'⭐' * stars}", lines=[
            f"**By:** <@{row['user_id']}>", f"**Handled by:** {handled}"]))

    @tasks.loop(minutes=15)
    async def auto_close(self):
        hours = float(cfg("tickets", "auto_close_hours", default=24))
        if hours <= 0 or self.bot.user is None:
            return
        for row in await self.bot.db.all("SELECT * FROM tickets WHERE status = 'open' AND close_requested_by IS NOT NULL"):
            at = await self.bot.db.get(f"ticket:closereq:{row['id']}")
            ch = self.bot.get_channel(row["channel_id"])
            if at and isinstance(ch, discord.TextChannel) and time.time() - at > hours * 3600:
                try:
                    await ch.send(f"⏰ No response to the close request for {int(hours)}h — closing this ticket.")
                except discord.HTTPException:
                    pass
                await self.finish(row, ch, self.bot.user, "Auto-closed — no response to close request")

    @auto_close.before_loop
    async def _ready(self):
        await self.bot.wait_until_ready()

    # ================================================================ commands
    @ticket.command(name="add", description="Add a member to this ticket")
    async def add(self, interaction: discord.Interaction, member: discord.Member):
        row = await self.row(interaction.channel_id)
        if not row or not await self.can_handle(interaction.user, row):
            return await ui.respond_text(interaction, "Not allowed here", ok=False)
        await interaction.channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True, attach_files=True)
        await interaction.response.send_message(f"➕ Added {member.mention} to the ticket.")

    @ticket.command(name="remove", description="Remove a member from this ticket")
    async def remove(self, interaction: discord.Interaction, member: discord.Member):
        row = await self.row(interaction.channel_id)
        if not row or not await self.can_handle(interaction.user, row):
            return await ui.respond_text(interaction, "Not allowed here", ok=False)
        await interaction.channel.set_permissions(member, overwrite=None)
        await interaction.response.send_message(f"➖ Removed {member.mention} from the ticket.")

    @ticket.command(name="rename", description="Rename this ticket channel")
    async def rename(self, interaction: discord.Interaction, name: app_commands.Range[str, 2, 80]):
        row = await self.row(interaction.channel_id)
        if not row or not await self.can_handle(interaction.user, row):
            return await ui.respond_text(interaction, "Not allowed here", ok=False)
        await interaction.channel.edit(name=name)
        await ui.respond_text(interaction, "Ticket renamed", name, ok=True)

    @ticket.command(name="close", description="Close this ticket")
    async def close_cmd(self, interaction: discord.Interaction, reason: Optional[str] = None):
        row = await self.row(interaction.channel_id)
        if not row or not (await self.can_handle(interaction.user, row) or interaction.user.id == row["user_id"]):
            return await ui.respond_text(interaction, "Not allowed here", ok=False)
        await self.close(interaction, reason or "No reason given")

    @ticket.command(name="stats", description="Ticket stats for the last 30 days (staff)")
    @staff_only()
    async def stats(self, interaction: discord.Interaction):
        since = time.time() - 30 * 86400
        total = (await self.bot.db.one("SELECT COUNT(*) AS n FROM tickets WHERE created_at >= ?", (since,)))["n"]
        open_n = (await self.bot.db.one("SELECT COUNT(*) AS n FROM tickets WHERE status = 'open'"))["n"]
        avg = (await self.bot.db.one("SELECT AVG(rating) AS r FROM tickets WHERE rating IS NOT NULL AND created_at >= ?", (since,)))["r"]
        top = await self.bot.db.all("SELECT claimed_by, COUNT(*) AS n FROM tickets WHERE claimed_by IS NOT NULL AND created_at >= ? "
                                    "GROUP BY claimed_by ORDER BY n DESC LIMIT 10", (since,))
        by_cat = await self.bot.db.all("SELECT category, COUNT(*) AS n FROM tickets WHERE created_at >= ? GROUP BY category ORDER BY n DESC",
                                       (since,))
        rating = f"{avg:.1f} ⭐" if avg else "no ratings yet"
        p = ui.card(f"{ui.e('ticket')} Ticket stats — 30 days", banner="tickets", footer=True, lines=[
            f"**Opened:** {total} · **Open now:** {open_n}", f"**Average rating:** {rating}"])
        if top:
            p.text("**Top staff**\n" + "\n".join(f"`{i + 1}.` <@{r['claimed_by']}> — {r['n']} tickets" for i, r in enumerate(top)))
        if by_cat:
            p.text("**By category**\n" + "\n".join(f"{categories().get(r['category'], {}).get('name', r['category'])}: {r['n']}" for r in by_cat))
        await ui.respond(interaction, p)


async def setup(bot: CSRPBot):
    await bot.add_cog(Tickets(bot))
