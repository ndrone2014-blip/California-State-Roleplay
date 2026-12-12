"""Ban appeals. Banned members get an "Appeal this ban" button in their ban DM (they can't see the server any more).
The appeal goes to the appeals channel with Accept (unban + DM with the invite) / Deny (reason, DM)."""
from __future__ import annotations

import json
import time

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, management_only
from ..settings import cfg


class AppealModal(discord.ui.Modal, title="Ban Appeal"):
    what = discord.ui.TextInput(label="Why were you banned?", style=discord.TextStyle.paragraph, max_length=800)
    why = discord.ui.TextInput(label="Why should we unban you?", style=discord.TextStyle.paragraph, max_length=1200)
    change = discord.ui.TextInput(label="What will you do differently?", style=discord.TextStyle.paragraph, max_length=800)
    roblox = discord.ui.TextInput(label="Your Roblox username", max_length=40, required=False)
    extra = discord.ui.TextInput(label="Anything else? (evidence links, etc.)", style=discord.TextStyle.paragraph,
                                 max_length=600, required=False)

    def __init__(self, cog: "Appeals", case_id: int):
        super().__init__()
        self.cog, self.case_id = cog, case_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.submit(interaction, self)


class DecideModal(discord.ui.Modal):
    note = discord.ui.TextInput(label="Message to the member", style=discord.TextStyle.paragraph, max_length=800, required=False)

    def __init__(self, cog: "Appeals", appeal_id: int, accept: bool):
        super().__init__(title="Accept appeal (unban)" if accept else "Deny appeal")
        self.cog, self.appeal_id, self.accept = cog, appeal_id, accept

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.decide(interaction, self.appeal_id, self.accept, str(self.note.value or "").strip())


class Appeals(commands.Cog):
    appeals = app_commands.Group(name="appeals", description="Ban appeals", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("appeal", self.on_component)

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "start":
            case_id = int(args[1]) if len(args) > 1 and args[1].isdigit() else 0
            uid = interaction.user.id
            if await self.bot.db.one("SELECT id FROM appeals WHERE user_id = ? AND status = 'pending'", (uid,)):
                return await ui.respond_text(interaction, "Already sent", "Your appeal is still being reviewed.", ok=False)
            last = await self.bot.db.one("SELECT decided FROM appeals WHERE user_id = ? AND status = 'denied' ORDER BY id DESC LIMIT 1", (uid,))
            wait = float(cfg("appeals", "cooldown_days", default=14)) * 86400
            if last and last["decided"] and time.time() - last["decided"] < wait:
                return await ui.respond_text(interaction, "Too soon", f"You can appeal again <t:{int(last['decided'] + wait)}:R>.", ok=False)
            return await interaction.response.send_modal(AppealModal(self, case_id))
        if action in ("accept", "deny") and len(args) > 1 and args[1].isdigit():
            if not await self.bot.is_management(interaction.user):
                return await ui.respond_text(interaction, "Management only", "Only management can decide appeals.", ok=False)
            await interaction.response.send_modal(DecideModal(self, int(args[1]), action == "accept"))

    async def submit(self, interaction: discord.Interaction, m: AppealModal) -> None:
        answers = {"Why were you banned?": m.what.value, "Why should we unban you?": m.why.value,
                   "What will you do differently?": m.change.value, "Roblox username": m.roblox.value or "-",
                   "Anything else?": m.extra.value or "-"}
        aid = await self.bot.db.execute("INSERT INTO appeals(user_id, case_id, answers, created) VALUES(?,?,?,?)",
                                        (interaction.user.id, m.case_id, json.dumps(answers), time.time()))
        case = await self.bot.db.one("SELECT * FROM mod_cases WHERE id = ?", (m.case_id,)) if m.case_id else None
        channel = await self.bot.channel("appeals")
        if channel is not None:
            p = ui.Panel("appeals", accent_color=0x5865F2)
            p.thumb_section(f"### {ui.e('rules')} Ban Appeal #{aid}\n**User:** {interaction.user.mention} · `{interaction.user}` · "
                            f"`{interaction.user.id}`\n"
                            + (f"**Case:** #{case['id']} · banned <t:{int(case['at'])}:R> by <@{case['mod_id']}>\n"
                               f"**Ban reason:** {case['reason']}" if case else "**Case:** unknown"),
                            interaction.user.display_avatar.url)
            p.text("\n".join(f"**{q}**\n> {str(a)[:700].replace(chr(10), ' ')}" for q, a in answers.items()))
            p.buttons(ui.button("Accept & unban", ui.cid("appeal", "accept", aid), style=discord.ButtonStyle.success, emoji="csrp:check"),
                      ui.button("Deny", ui.cid("appeal", "deny", aid), style=discord.ButtonStyle.danger, emoji="csrp:cross"))
            view, files = p.build()
            role = await self.bot.role("management")
            if role:
                await channel.send(f"{role.mention} new ban appeal", allowed_mentions=discord.AllowedMentions(roles=True))
            msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
            await self.bot.db.execute("UPDATE appeals SET message_id = ? WHERE id = ?", (msg.id, aid))
        await ui.respond_text(interaction, "Appeal sent", f"Appeal **#{aid}** was sent to the management team. "
                              "You'll get the answer here in your DMs.", ok=True)

    async def decide(self, interaction: discord.Interaction, aid: int, accept: bool, note: str) -> None:
        row = await self.bot.db.one("SELECT * FROM appeals WHERE id = ?", (aid,))
        if not row or row["status"] != "pending":
            return await ui.respond_text(interaction, "Already decided", ok=False)
        status = "accepted" if accept else "denied"
        await self.bot.db.execute("UPDATE appeals SET status = ?, reviewer_id = ?, note = ?, decided = ? WHERE id = ?",
                                  (status, interaction.user.id, note, time.time(), aid))
        user = self.bot.get_user(row["user_id"]) or await self.bot.fetch_user(row["user_id"])
        unbanned = ""
        if accept and interaction.guild:
            try:
                await interaction.guild.unban(user, reason=f"Appeal #{aid} accepted by {interaction.user}")
                await self.bot.db.execute("INSERT INTO mod_cases(user_id, mod_id, action, reason, at) VALUES(?,?,?,?,?)",
                                          (user.id, interaction.user.id, "unban", f"Appeal #{aid} accepted", time.time()))
            except discord.NotFound:
                unbanned = " (they weren't banned any more)"
            except discord.Forbidden:
                unbanned = " — ⚠️ I couldn't unban them (missing Ban Members permission)"
        dm = ui.card(f"Ban appeal {status}", banner="appeals", footer=True, ok=accept)
        dm.text(f"Your ban appeal for **{ui.brand()}** was **{status}**.")
        if note:
            dm.quote(note)
        invite = cfg("moderation", "rejoin_invite", default="")
        if accept:
            dm.text("You have been unbanned. Welcome back — please read the rules again before you play."
                    + (f"\n**Rejoin:** {invite}" if invite else ""))
        else:
            dm.text(f"You can appeal again in {int(float(cfg('appeals', 'cooldown_days', default=14)))} days.")
        try:
            view, files = dm.build(timeout=None)
            await user.send(view=view, files=files)
            dmed = True
        except discord.HTTPException:
            dmed = False
        done = ui.card(f"Appeal #{aid} {status}", ok=accept, lines=[
            f"**User:** <@{row['user_id']}>", f"**By:** {interaction.user.mention}", f"**Note:** {note or 'none'}",
            "" if dmed else "⚠️ Their DMs are closed."])
        try:
            if interaction.message:
                view, files = done.build()
                await interaction.message.edit(view=view, attachments=files)
        except discord.HTTPException:
            pass
        await self.bot.log_to("mod_logs", ui.card(f"Ban appeal {status}", lines=[f"**User:** <@{row['user_id']}>",
                                                                                 f"**By:** {interaction.user.mention}"]))
        await ui.respond_text(interaction, f"Appeal {status}", f"#{aid}{unbanned}", ok=accept)

    @appeals.command(name="list", description="Pending ban appeals")
    @management_only()
    async def list_cmd(self, interaction: discord.Interaction):
        rows = await self.bot.db.all("SELECT * FROM appeals WHERE status = 'pending' ORDER BY id")
        await ui.respond_text(interaction, f"Pending appeals — {len(rows)}",
                              "\n".join(f"`#{r['id']}` <@{r['user_id']}> · <t:{int(r['created'])}:R>" for r in rows) or "None.")

    @appeals.command(name="send-link", description="DM a banned user the appeal button (e.g. banned before this existed)")
    @management_only()
    async def send_link(self, interaction: discord.Interaction, user_id: str):
        if not user_id.strip().isdigit():
            return await ui.respond_text(interaction, "Invalid ID", ok=False)
        try:
            user = await self.bot.fetch_user(int(user_id))
        except discord.HTTPException:
            return await ui.respond_text(interaction, "User not found", ok=False)
        p = ui.card("Ban appeal", banner="appeals", footer=True)
        p.text(f"You can appeal your ban from **{ui.brand()}** with the button below.")
        p.buttons(ui.button("Appeal this ban", ui.cid("appeal", "start", 0), style=discord.ButtonStyle.primary, emoji="csrp:rules"))
        try:
            view, files = p.build(timeout=None)
            await user.send(view=view, files=files)
        except discord.HTTPException:
            return await ui.respond_text(interaction, "Couldn't DM them", "Their DMs are closed or we share no server.", ok=False)
        await ui.respond_text(interaction, "Sent", f"{user} got the appeal button.", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Appeals(bot))
