"""Suggestions: post in the suggestions channel (or /suggest) -> vote card with Upvote / Downvote; staff approve or deny."""
from __future__ import annotations

import json
import time

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot

STATUS = {"open": (0x5865F2, "Open for votes"), "approved": (0x3BA55D, "Approved"), "denied": (0xED4245, "Denied"),
          "implemented": (0xF7C846, "Implemented")}


class ReasonModal(discord.ui.Modal):
    reason = discord.ui.TextInput(label="Reason (shown on the suggestion)", required=False, max_length=300)

    def __init__(self, cog: "Suggestions", sid: int, status: str):
        super().__init__(title=f"Mark as {status}")
        self.cog, self.sid, self.status = cog, sid, status

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.bot.db.execute("UPDATE suggestions SET status = ?, reviewer_id = ?, reason = ? WHERE id = ?",
                                      (self.status, interaction.user.id, str(self.reason.value or ""), self.sid))
        await self.cog.refresh(self.sid)
        await ui.respond_text(interaction, f"Suggestion {self.status}", f"#{self.sid}", ok=True)


class Suggestions(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("sug", self.on_component)

    def panel(self, s: dict) -> ui.Panel:
        up, down = json.loads(s["up"]), json.loads(s["down"])
        color, label = STATUS[s["status"]]
        p = ui.Panel(None, footer=False, accent_color=color)
        p.text(f"### {ui.e('megaphone')} Suggestion #{s['id']}\n-# by <@{s['user_id']}> • <t:{int(s['at'])}:R>")
        p.quote(s["text"])
        total = len(up) + len(down)
        pct = round(100 * len(up) / total) if total else 0
        p.text(f"{ui.e('up')} **{len(up)}**   {ui.e('down')} **{len(down)}**   `{ui.progress_bar(len(up), total or 1)}` {pct}%\n"
               f"**Status:** {label}" + (f" by <@{s['reviewer_id']}>" if s["reviewer_id"] else "") + (f"\n> {s['reason']}" if s["reason"] else ""))
        sid = s["id"]
        if s["status"] == "open":
            p.buttons(ui.button("Upvote", ui.cid("sug", "up", sid), style=discord.ButtonStyle.success, emoji="csrp:up"),
                      ui.button("Downvote", ui.cid("sug", "down", sid), style=discord.ButtonStyle.danger, emoji="csrp:down"),
                      ui.button("Approve", ui.cid("sug", "approved", sid), emoji="csrp:check"),
                      ui.button("Deny", ui.cid("sug", "denied", sid), emoji="csrp:cross"))
        elif s["status"] == "approved":
            p.buttons(ui.button("Mark implemented", ui.cid("sug", "implemented", sid), emoji="csrp:star"))
        return p

    async def create(self, member: discord.abc.User, text: str):
        channel = await self.bot.channel("suggestions")
        if channel is None:
            return None
        sid = await self.bot.db.execute("INSERT INTO suggestions(user_id, text, channel_id, at) VALUES(?,?,?,?)",
                                        (member.id, text[:1500], channel.id, time.time()))
        s = await self.bot.db.one("SELECT * FROM suggestions WHERE id = ?", (sid,))
        view, files = self.panel(s).build()
        msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        await self.bot.db.execute("UPDATE suggestions SET message_id = ? WHERE id = ?", (msg.id, sid))
        try:
            await msg.create_thread(name=f"Suggestion #{sid} discussion", auto_archive_duration=10080)
        except discord.HTTPException:
            pass
        return msg

    async def refresh(self, sid: int) -> None:
        s = await self.bot.db.one("SELECT * FROM suggestions WHERE id = ?", (sid,))
        ch = self.bot.get_channel(s["channel_id"]) if s else None
        if ch:
            view, _ = self.panel(s).build()
            try:
                await ch.get_partial_message(s["message_id"]).edit(view=view)
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return
        if message.channel.id != await self.bot.channel_id("suggestions"):
            return
        text = (message.content or "").strip()
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        if len(text) >= 10:
            await self.create(message.author, text)

    @app_commands.command(name="suggest", description="Make a suggestion for the server")
    async def suggest(self, interaction: discord.Interaction, suggestion: app_commands.Range[str, 10, 1500]):
        msg = await self.create(interaction.user, suggestion)
        if msg is None:
            return await ui.respond_text(interaction, "Suggestions are off", "Staff need to set the suggestions channel.", ok=False)
        await ui.respond_text(interaction, "Suggestion posted", msg.jump_url, ok=True)

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        if len(args) < 2:
            return
        action, sid = args[0], int(args[1])
        s = await self.bot.db.one("SELECT * FROM suggestions WHERE id = ?", (sid,))
        if not s:
            return
        if action in {"up", "down"}:
            if s["status"] != "open":
                return await ui.respond_text(interaction, "Voting closed", ok=False)
            up, down = set(json.loads(s["up"])), set(json.loads(s["down"]))
            uid = interaction.user.id
            mine, other = (up, down) if action == "up" else (down, up)
            other.discard(uid)
            if uid in mine:
                mine.discard(uid)
            else:
                mine.add(uid)
            await self.bot.db.execute("UPDATE suggestions SET up = ?, down = ? WHERE id = ?", (json.dumps(list(up)), json.dumps(list(down)), sid))
            await interaction.response.defer()
            await self.refresh(sid)
        elif action in {"approved", "denied", "implemented"}:
            if not await self.bot.is_staff(interaction.user):
                return await ui.respond_text(interaction, "Not allowed", "Only staff can review suggestions.", ok=False)
            await interaction.response.send_modal(ReasonModal(self, sid, action))


async def setup(bot: CSRPBot):
    await bot.add_cog(Suggestions(bot))
