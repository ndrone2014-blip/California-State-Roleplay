"""Assistance tickets: category dropdown -> private channel, claim, close with transcript."""
from __future__ import annotations

import asyncio
import io
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg


def categories() -> dict[str, dict]:
    return {c["key"]: c for c in cfg("tickets", "categories", default=[]) if c.get("key")}


class ReasonModal(discord.ui.Modal):
    reason = discord.ui.TextInput(label="How can we help?", style=discord.TextStyle.paragraph, max_length=800)

    def __init__(self, cog: "Tickets", key: str):
        super().__init__(title=categories().get(key, {}).get("name", "Support")[:45])
        self.cog, self.key = cog, key

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.open_ticket(interaction, self.key, str(self.reason.value))


class CloseModal(discord.ui.Modal, title="Close ticket"):
    reason = discord.ui.TextInput(label="Reason", required=False, max_length=300)

    def __init__(self, cog: "Tickets"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.close(interaction, str(self.reason.value or ""))


class Tickets(commands.Cog):
    ticket = app_commands.Group(name="ticket", description="Support ticket tools", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("ticket", self.on_component)
        bot.register_panel("assistance", "assistance", self.panel, "Assistance tickets")

    async def panel(self) -> ui.Panel:
        p = ui.Panel("assistance")
        rt = cfg("tickets", "response_time", default="")
        intro = cfg("tickets", "intro", default="Need assistance? Open a ticket below.").strip()
        p.quote(f"{ui.e('info')} " + intro + (f" Our usual response time is `{rt}`." if rt else ""))
        cats = categories()
        p.text(f"**{ui.e('info')} Categories:**\n" + "\n".join(
            f"{ui.emo(c.get('emoji')) or ui.e('dot')} `{c['name']}` - {c.get('description', '')}" for c in cats.values()))
        p.sep()
        opts = [ui.option(c["name"], k, c.get("emoji"), c.get("description")) for k, c in cats.items()][:25]
        if opts:
            p.select(discord.ui.Select(custom_id=ui.cid("ticket", "open"), placeholder="Select a ticket category", options=opts))
        return p

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "open":
            key = ((interaction.data or {}).get("values") or [""])[0]
            await interaction.response.send_modal(ReasonModal(self, key))
        elif action == "claim":
            await self.claim(interaction)
        elif action == "close":
            row = await self.row(interaction.channel_id)
            if not row:
                return await ui.respond_text(interaction, "Not a ticket", ok=False)
            if not (await self.can_handle(interaction.user, row) or interaction.user.id == row["user_id"]):
                return await ui.respond_text(interaction, "Not allowed", ok=False)
            await interaction.response.send_modal(CloseModal(self))

    async def row(self, channel_id: Optional[int]) -> Optional[dict]:
        return await self.bot.db.one("SELECT * FROM tickets WHERE channel_id = ? AND status = 'open'", (channel_id,))

    async def can_handle(self, member, row: dict) -> bool:
        role_key = categories().get(row["category"], {}).get("role", "support")
        return await self.bot.has_role(member, role_key, "staff", "management")

    async def open_ticket(self, interaction: discord.Interaction, key: str, reason: str) -> None:
        cat = categories().get(key)
        guild = interaction.guild
        if not cat or guild is None:
            return await ui.respond_text(interaction, "Unknown category", ok=False)
        existing = await self.bot.db.one("SELECT channel_id FROM tickets WHERE user_id = ? AND category = ? AND status = 'open'",
                                         (interaction.user.id, key))
        if existing and guild.get_channel(existing["channel_id"]):
            return await ui.respond_text(interaction, "You already have a ticket", f"<#{existing['channel_id']}>", ok=False)
        await interaction.response.defer(ephemeral=True, thinking=True)
        parent = await self.bot.channel("ticket_category")
        handler_role = await self.bot.role(cat.get("role", "support"))
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True, attach_files=True, read_message_history=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, manage_channels=True, read_message_history=True),
        }
        if handler_role:
            overwrites[handler_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        for k in ("management", "senior_high_rank"):
            r = await self.bot.role(k)
            if r:
                overwrites[r] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_message_history=True)
        number = (await self.bot.db.one("SELECT COALESCE(MAX(id), 0) + 1 AS n FROM tickets"))["n"]
        name = f"{key}-{number:04d}-{interaction.user.name}"[:90]
        try:
            channel = await guild.create_text_channel(name, category=parent if isinstance(parent, discord.CategoryChannel) else None,
                                                      overwrites=overwrites, topic=f"{cat['name']} ticket for {interaction.user} ({interaction.user.id})")
        except discord.Forbidden:
            return await ui.respond_text(interaction, "Missing permissions", "I need Manage Channels to open tickets.", ok=False)
        await self.bot.db.execute("INSERT INTO tickets(channel_id, user_id, category, created_at) VALUES(?,?,?,?)",
                                  (channel.id, interaction.user.id, key, time.time()))
        p = ui.Panel("assistance")
        p.text(f"{interaction.user.mention}" + (f" {handler_role.mention}" if handler_role else ""))
        p.title(f"{ui.emo(cat.get('emoji')) or ''} {cat['name']}", 3)
        p.quote(f"Thanks for reaching out! A member of our team will be with you shortly. Please don't ping staff.\n\n**Reason:** {reason}")
        p.buttons(ui.button("Claim", ui.cid("ticket", "claim"), style=discord.ButtonStyle.success, emoji="csrp:check"),
                  ui.button("Close", ui.cid("ticket", "close"), style=discord.ButtonStyle.danger, emoji="csrp:lock"))
        view, files = p.build()
        await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(users=True, roles=True))
        await ui.respond_text(interaction, "Ticket opened", channel.mention, ok=True)

    async def claim(self, interaction: discord.Interaction) -> None:
        row = await self.row(interaction.channel_id)
        if not row:
            return await ui.respond_text(interaction, "Not a ticket", ok=False)
        if not await self.can_handle(interaction.user, row):
            return await ui.respond_text(interaction, "Not allowed", "Only the support team can claim tickets.", ok=False)
        if row["claimed_by"]:
            return await ui.respond_text(interaction, "Already claimed", f"Claimed by <@{row['claimed_by']}>.", ok=False)
        await self.bot.db.execute("UPDATE tickets SET claimed_by = ? WHERE id = ?", (interaction.user.id, row["id"]))
        await interaction.response.send_message(f"🙋 {interaction.user.mention} has claimed this ticket and will assist you.",
                                                allowed_mentions=discord.AllowedMentions.none())

    async def close(self, interaction: discord.Interaction, reason: str) -> None:
        row = await self.row(interaction.channel_id)
        channel = interaction.channel
        if not row or not isinstance(channel, discord.TextChannel):
            return await ui.respond_text(interaction, "Not a ticket", ok=False)
        await interaction.response.send_message("🔒 Closing this ticket in 5 seconds…")
        lines = []
        async for m in channel.history(limit=1000, oldest_first=True):
            text = m.content or ""
            if m.components and not text:
                text = "[panel]"
            if m.attachments:
                text += " " + " ".join(a.url for a in m.attachments)
            lines.append(f"[{m.created_at:%Y-%m-%d %H:%M}] {m.author} : {text}")
        transcript = discord.File(io.BytesIO("\n".join(lines).encode("utf-8")), filename=f"transcript-{channel.name}.txt")
        await self.bot.db.execute("UPDATE tickets SET status = 'closed', closed_at = ?, closed_by = ?, reason = ? WHERE id = ?",
                                  (time.time(), interaction.user.id, reason, row["id"]))
        cat = categories().get(row["category"], {"name": row["category"]})
        log_channel = await self.bot.channel("ticket_logs")
        claimed = f"<@{row['claimed_by']}>" if row["claimed_by"] else "nobody"
        info = ui.card(f"{ui.e('lock')} Ticket closed — {cat['name']}", banner="assistance", footer=True, lines=[
            f"**Opened by:** <@{row['user_id']}>", f"**Claimed by:** {claimed}",
            f"**Closed by:** {interaction.user.mention}", f"**Reason:** {reason or 'none'}",
            f"**Opened:** <t:{int(row['created_at'])}:f>"])
        if log_channel:
            view, files = info.build()
            try:
                await log_channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
                await log_channel.send(file=transcript)
            except discord.HTTPException:
                pass
        member = interaction.guild.get_member(row["user_id"]) if interaction.guild else None
        if member:
            try:
                view, files = ui.card(f"Your ticket in {ui.brand()} was closed", f"**Reason:** {reason or 'none'}").build()
                await member.send(view=view, files=files)
            except discord.HTTPException:
                pass
        await asyncio.sleep(5)
        try:
            await channel.delete(reason=f"Ticket closed by {interaction.user}")
        except discord.HTTPException:
            pass

    # ---------------------------------------------------------------- commands
    @ticket.command(name="add", description="Add a member to this ticket")
    async def add(self, interaction: discord.Interaction, member: discord.Member):
        row = await self.row(interaction.channel_id)
        if not row or not await self.can_handle(interaction.user, row):
            return await ui.respond_text(interaction, "Not allowed here", ok=False)
        await interaction.channel.set_permissions(member, view_channel=True, send_messages=True, read_message_history=True)
        await interaction.response.send_message(f"➕ Added {member.mention} to the ticket.")

    @ticket.command(name="remove", description="Remove a member from this ticket")
    async def remove(self, interaction: discord.Interaction, member: discord.Member):
        row = await self.row(interaction.channel_id)
        if not row or not await self.can_handle(interaction.user, row):
            return await ui.respond_text(interaction, "Not allowed here", ok=False)
        await interaction.channel.set_permissions(member, overwrite=None)
        await interaction.response.send_message(f"➖ Removed {member.mention} from the ticket.")

    @ticket.command(name="close", description="Close this ticket")
    async def close_cmd(self, interaction: discord.Interaction, reason: Optional[str] = None):
        row = await self.row(interaction.channel_id)
        if not row or not (await self.can_handle(interaction.user, row) or interaction.user.id == row["user_id"]):
            return await ui.respond_text(interaction, "Not allowed here", ok=False)
        await self.close(interaction, reason or "")


async def setup(bot: CSRPBot):
    await bot.add_cog(Tickets(bot))
