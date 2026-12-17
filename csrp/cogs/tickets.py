"""Support tickets.

Category -> urgency -> short form -> private channel with a ticket card: Claim / Unclaim, Request close, Close,
and a staff-only urgency switcher. Close requests auto-close after a while if nobody answers. On close the opener gets
a DM summary with a 1-5 star rating, and a transcript goes to the ticket log.

AI assistant: in question categories the bot answers the member's questions itself (using the server's rules, info and
channels, e.g. "where do I apply?" → #applications) until a staff member claims the ticket, up to 25 answers per ticket.
"Talk to staff" hands over at any time.
Inactivity: when nobody has talked for `inactive_ping_minutes`, staff are pinged again — repeating until the ticket is closed.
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

import logging
import re

from .. import ui
from ..ai.manager import AIUnavailable
from ..bot import CSRPBot, staff_only
from ..settings import cfg
from ..util import fmt_duration

log = logging.getLogger(__name__)
AI_BY_DEFAULT = {"general", "general_support", "support", "questions", "question", "department", "partnership", "purchase", "bot"}

AI_SYSTEM = """You are the support assistant for {server}, a Roblox ER:LC (Emergency Response: Liberty County) roleplay community.
You are answering inside a private support ticket ({category}). Be friendly, short and professional (2-6 sentences, Discord markdown).
Rules for you:
- Only use the server information below. If the answer is not there, or the member needs a decision (unbans, refunds, reports,
  role changes, punishments, purchases), say a staff member will help them shortly. Never invent rules, prices, links or promises.
- Never claim to be a human. Never ask for passwords, Roblox cookies or personal information.
- Don't ping anyone. Don't repeat the whole rulebook; quote only what helps.
- If the member says thanks / it's solved, tell them they can press **Request close**.
- When the answer is a place in the Discord (apply for staff, rules, sessions, support, verify…), point them to the right
  channel from the CHANNELS list and write the channel exactly as given there, like <#123456789> — Discord turns it into
  a clickable channel. Pick the channel whose name fits best (e.g. "apply" → the applications channel).
- Don't sign your messages and don't say you are an AI or an assistant.

SERVER INFORMATION
{knowledge}"""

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
        self.open_channels: set[int] = set()
        self.ai_busy: dict[int, float] = {}
        self.auto_close.start()
        self.inactivity.start()

    async def cog_load(self) -> None:
        try:
            rows = await self.bot.db.all("SELECT channel_id FROM tickets WHERE status = 'open'")
            self.open_channels = {r["channel_id"] for r in rows}
        except Exception:   # noqa: BLE001 - database not ready yet; filled as tickets open
            pass

    def cog_unload(self):
        self.auto_close.cancel()
        self.inactivity.cancel()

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
        elif action == "human":
            if not (staff or opener):
                return await ui.respond_text(interaction, "Not allowed", ok=False)
            await self.hand_over(interaction, row)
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
        ai_on = await self.ai_active(row)
        if ai_on:
            p.text(f"-# {ui.e('info')} You'll get an answer right away while you wait. When a staff member claims this ticket "
                   "they take over. Press **Talk to staff** if you'd rather wait for a person.")
        else:
            p.text("-# Thanks for reaching out! Please don't ping staff — they'll be with you shortly.")
        p.sep()
        claimed_now = bool(row.get("claimed_by"))
        p.buttons(ui.button("Unclaim" if claimed_now else "Claim", ui.cid("ticket", "claim"),
                            style=discord.ButtonStyle.secondary if claimed_now else discord.ButtonStyle.success, emoji="csrp:check"),
                  ui.button("Talk to staff", ui.cid("ticket", "human"), emoji="csrp:staff") if ai_on else None,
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
        self.open_channels.add(channel.id)
        await self.bot.db.set(f"ticket:last:{tid}", time.time())
        d, n, _, _ = URGENCY[urgency]
        await ui.respond_text(interaction, f"{ui.e('check')} Ticket opened", f"{channel.mention} — {d} {n} urgency.", ok=True)
        if await self.ai_active(row):
            asyncio.create_task(self.ai_reply(channel, row, f"Subject: {subject}\n{details}"))

    # ================================================================ actions
    async def claim(self, interaction: discord.Interaction, row: dict) -> None:
        if row["claimed_by"] and row["claimed_by"] != interaction.user.id and not await self.bot.is_management(interaction.user):
            return await ui.respond_text(interaction, "Already claimed", f"Claimed by <@{row['claimed_by']}>.", ok=False)
        new = None if row["claimed_by"] == interaction.user.id else interaction.user.id
        await self.bot.db.execute("UPDATE tickets SET claimed_by = ? WHERE id = ?", (new, row["id"]))
        if new:
            await self.bot.db.set(f"ticket:ai_off:{row['id']}", 1)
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
        self.open_channels.discard(row["channel_id"])
        for k in ("last", "pinged", "pings", "ai_off", "ai_count"):
            await self.bot.db.delete(f"ticket:{k}:{row['id']}")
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

    # ================================================================ AI assistant
    async def ai_active(self, row: dict) -> bool:
        if not cfg("tickets", "ai_assistant", default=True) or not (self.bot.ai and self.bot.ai.enabled):
            return False
        cat = categories().get(row["category"], {})
        # categories that are questions get the AI unless config.toml says ai = false (older config files don't have the line)
        if not cat.get("ai", row["category"] in AI_BY_DEFAULT or "general" in row["category"]) or row.get("claimed_by"):
            return False
        if await self.bot.db.get(f"ticket:ai_off:{row['id']}"):
            return False
        return int(await self.bot.db.get(f"ticket:ai_count:{row['id']}") or 0) < int(cfg("tickets", "ai_max_replies", default=25))

    async def channels_text(self, member: Optional[discord.Member]) -> str:
        """Every channel the member can see, grouped by category, as <#id> so the AI can point to them."""
        g = self.bot.guild
        if g is None:
            return ""
        lines = []
        for cat, chans in g.by_category():
            visible = [c for c in chans if isinstance(c, (discord.TextChannel, discord.ForumChannel))
                       and (member is None or c.permissions_for(member).view_channel)
                       and not c.name.startswith(("🟢", "🟡", "🟠", "🔴"))]       # skip other tickets
            if not visible:
                continue
            clean = lambda n: re.sub(r"[^\w\s\-&']", "", n).replace("|", " ").strip(" -")   # noqa: E731
            lines.append(f"[{clean(cat.name) if cat else 'No category'}] " + ", ".join(f"{clean(c.name)} = <#{c.id}>" for c in visible))
        # what each bot feature's channel is for (e.g. applications, verification, regulations)
        from ..bot import CHANNEL_KEYS
        known = []
        for key, desc in CHANNEL_KEYS.items():
            cid = await self.bot.channel_id(key)
            ch = g.get_channel(cid) if cid else None
            if ch and (member is None or ch.permissions_for(member).view_channel):
                known.append(f"{desc.split('(')[0].strip()}: <#{cid}>")
        return "CHANNELS (by category)\n" + "\n".join(lines) + ("\n\nWHAT CHANNELS ARE FOR\n" + "\n".join(known) if known else "")

    @staticmethod
    def knowledge() -> str:
        """What the ticket AI is allowed to know: server basics, rules, roleplay info and the ticket categories."""
        parts = [f"Server: {ui.brand()}. ER:LC private server join code: {cfg('erlc', 'join_code', default='')}."]
        sess = cfg("sessions", default={}) or {}
        if sess.get("schedule"):
            parts.append(f"Session times: {sess['schedule']}")
        extra = (cfg("tickets", "ai_extra_knowledge", default="") or "").strip()
        if extra:
            parts.append(extra)
        parts.append("Ticket categories: " + "; ".join(f"{c['name']} ({c.get('description', '')})" for c in categories().values()))
        for r in cfg("regulations", default=[]):
            if r.get("staff_only"):
                continue
            parts.append(f"## {r.get('name')}\n{(r.get('text') or '').strip()[:2200]}")
        for r in cfg("roleplay_info", default=[]):
            parts.append(f"## {r.get('name') or r.get('title') or r.get('key')}\n{(r.get('text') or '').strip()[:1200]}")
        for f in cfg("applications", "forms", default=[]):
            parts.append(f"Application form: {f.get('name')} — {f.get('description', '')}")
        text = re.sub(r"<a?:\w+:\d+>", "", "\n\n".join(parts))
        return text[:14000]

    async def ai_reply(self, channel: discord.TextChannel, row: dict, latest: str) -> None:
        if time.time() - self.ai_busy.get(channel.id, 0) < 6:
            return
        self.ai_busy[channel.id] = time.time()
        history = []
        try:
            async for m in channel.history(limit=14):
                if m.content and not m.content.startswith(("🔒", "🙋", "↩️", "➕", "➖")):
                    who = "Assistant" if m.author.id == self.bot.user.id else ("Member" if m.author.id == row["user_id"] else "Staff")
                    history.append(f"{who}: {m.content[:600]}")
        except discord.HTTPException:
            pass
        history.reverse()
        cat = categories().get(row["category"], {}).get("name", "Support")
        prompt = ("Conversation so far:\n" + "\n".join(history[-12:]) + f"\n\nMember's latest message:\n{latest[:1500]}\n\n"
                  "Write the assistant's reply.")
        try:
            async with channel.typing():
                member = channel.guild.get_member(row["user_id"])
                know = (await self.channels_text(member))[:5000] + "\n\n" + self.knowledge()
                resp = await self.bot.ai.generate(system=AI_SYSTEM.format(server=ui.brand(), category=cat, knowledge=know),
                                                  prompt=prompt, max_tokens=400, temperature=0.4, timeout=25)
        except (AIUnavailable, asyncio.TimeoutError, discord.HTTPException) as e:
            log.info("Ticket AI unavailable: %s", e)
            return
        text = re.sub(r"@(everyone|here)", "@\u200b\\1", (resp.text or "").strip())[:1800]
        fresh = await self.bot.db.one("SELECT * FROM tickets WHERE id = ?", (row["id"],))
        if not text or not fresh or fresh["status"] != "open" or not await self.ai_active(fresh):
            return   # staff took over while the AI was thinking
        count = int(await self.bot.db.get(f"ticket:ai_count:{row['id']}") or 0) + 1
        await self.bot.db.set(f"ticket:ai_count:{row['id']}", count)
        note = ""
        if count >= int(cfg("tickets", "ai_max_replies", default=25)):
            note = "\n-# A staff member will take over from here."
        try:
            await channel.send(f"{text}{note}", allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    async def hand_over(self, interaction: discord.Interaction, row: dict) -> None:
        await self.bot.db.set(f"ticket:ai_off:{row['id']}", 1)
        role = await self.bot.role(categories().get(row["category"], {}).get("role", "support"))
        mention = role.mention if role else "Support team"
        await interaction.response.send_message(
            f"👋 {mention}, {interaction.user.mention} would like to talk to a staff member. The AI assistant has stopped.",
            allowed_mentions=discord.AllowedMentions(roles=True))
        await self.refresh(row["id"])

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.channel.id not in self.open_channels or not message.guild:
            return
        row = await self.row(message.channel.id)
        if not row:
            return
        await self.bot.db.set(f"ticket:last:{row['id']}", time.time())
        await self.bot.db.delete(f"ticket:pings:{row['id']}")
        if message.author.id != row["user_id"]:
            return       # staff (or someone added) talking: the AI keeps helping until a staff member presses Claim
        if message.author.id == row["user_id"] and message.content and await self.ai_active(row):
            await self.ai_reply(message.channel, row, message.content)

    # ================================================================ inactivity reminders
    @tasks.loop(minutes=5)
    async def inactivity(self):
        minutes = float(cfg("tickets", "inactive_ping_minutes", default=30))
        if minutes <= 0 or self.bot.user is None:
            return
        now = time.time()
        for row in await self.bot.db.all("SELECT * FROM tickets WHERE status = 'open' AND close_requested_by IS NULL"):
            ch = self.bot.get_channel(row["channel_id"])
            if not isinstance(ch, discord.TextChannel):
                continue
            last = float(await self.bot.db.get(f"ticket:last:{row['id']}") or row["created_at"])
            pinged = float(await self.bot.db.get(f"ticket:pinged:{row['id']}") or 0)
            if now - max(last, pinged) < minutes * 60:
                continue
            count = int(await self.bot.db.get(f"ticket:pings:{row['id']}") or 0) + 1
            waiting = await self.waiting_on(ch, row)
            waited = fmt_duration(now - last)
            cat = categories().get(row["category"], {})
            pings: list[str] = []
            if waiting == "member" or waiting == "solved":
                pings.append(f"<@{row['user_id']}>")
            else:
                if row.get("claimed_by"):
                    pings.append(f"<@{row['claimed_by']}>")
                else:
                    role = await self.bot.role(cat.get("role", "support"))
                    if role:
                        pings.append(role.mention)
                if count >= int(cfg("tickets", "inactive_escalate_after", default=3)) and (mgmt := await self.bot.role("management")):
                    pings.append(mgmt.mention)
                pings.append(f"<@{row['user_id']}>")     # the member who opened it is told staff were reminded
            if waiting == "member":
                title, colour = f"{ui.e('bell')} Waiting for your reply", 0x4FA3F7
                body = (f"<@{row['user_id']}>, the support team is waiting for your answer. Please reply here so we can help you. "
                        "If everything is sorted, press **Request close** on the ticket card.")
            elif waiting == "solved":
                title, colour = f"{ui.e('check')} Is your issue solved?", 0x3BA55D
                body = (f"<@{row['user_id']}>, it looks like your question was answered. If you're all set, press **Request close** "
                        "on the ticket card — otherwise just reply here.")
            else:
                title, colour = f"{ui.e('clock')} Waiting for staff", 0xFAA61A
                who = f"<@{row['claimed_by']}>" if row.get("claimed_by") else "the support team"
                body = (f"<@{row['user_id']}> is waiting for a reply from {who}. Please take a look at this ticket.\n"
                        f"<@{row['user_id']}>, we've reminded the team — someone will be with you as soon as possible.")
            p = ui.Panel(None, footer=False, accent_color=colour)
            p.text(" ".join(pings) or "Support team")
            p.text(f"### {title}\n{body}")
            p.quote(f"**Ticket:** #{row['id']:04d} · {cat.get('name', row['category'])}\n"
                    f"**Quiet for:** {waited}\n**Reminder:** #{count}"
                    + (" · Management notified" if count >= int(cfg("tickets", "inactive_escalate_after", default=3))
                       and waiting == "staff" else ""))
            p.text(f"-# Reminders repeat every {int(minutes)} minutes until someone replies or the ticket is closed.")
            view, _ = p.build()
            try:
                await ch.send(view=view, allowed_mentions=discord.AllowedMentions(users=True, roles=True))
            except discord.HTTPException:
                continue
            await self.bot.db.set(f"ticket:pinged:{row['id']}", now)
            await self.bot.db.set(f"ticket:pings:{row['id']}", count)

    async def waiting_on(self, channel: discord.TextChannel, row: dict) -> str:
        """Who is the ticket waiting for? "staff", "member" or "solved".
        The AI reads the last messages when it's available; otherwise: whoever spoke last is waiting for the other side."""
        convo, last_human = [], None
        try:
            async for m in channel.history(limit=20):
                if m.author.bot and m.author.id != self.bot.user.id:
                    continue
                if m.author.id == self.bot.user.id:
                    if m.content and not m.content.startswith(("🔒", "🙋", "↩️", "➕", "➖", "👋", "⏰", "✅", "❌", "<@")):
                        convo.append(f"Assistant: {m.content[:400]}")
                        last_human = last_human or "assistant"
                    continue
                if not m.content:
                    continue
                who = "Member" if m.author.id == row["user_id"] else "Staff"
                convo.append(f"{who}: {m.content[:400]}")
                last_human = last_human or who.lower()
        except discord.HTTPException:
            pass
        convo.reverse()
        if self.bot.ai and self.bot.ai.enabled and convo:
            try:
                resp = await self.bot.ai.generate(
                    system=("You read a Discord support ticket between a Member and Staff (and an AI Assistant). Decide who must "
                            "act next. Answer with ONE word: STAFF (the member asked something or is waiting for help), MEMBER "
                            "(staff or the assistant asked the member a question or needs information from them), or SOLVED "
                            "(the member's problem looks fixed or they said thanks)."),
                    prompt="\n".join(convo[-14:]), max_tokens=5, temperature=0, timeout=15)
                word = (resp.text or "").strip().upper()
                for key in ("STAFF", "MEMBER", "SOLVED"):
                    if word.startswith(key):
                        return key.lower()
            except (AIUnavailable, asyncio.TimeoutError):
                pass
        if last_human in ("staff", "assistant"):
            return "member"
        return "staff"

    @inactivity.before_loop
    async def _ready_inactivity(self):
        await self.bot.wait_until_ready()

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
