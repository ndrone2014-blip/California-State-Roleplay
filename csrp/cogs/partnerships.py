"""Partnerships: a panel with the partnership rules and requirements (25+ members), an Apply form, a review card for
the partnership team (Accept / Deny with a reason), DMs with the result and an automatic partner post."""
from __future__ import annotations

import re
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, management_only
from ..settings import cfg

INVITE_RE = re.compile(r"(?:https?://)?(?:www\.)?(?:discord\.gg|discord(?:app)?\.com/invite)/([A-Za-z0-9-]{2,32})")

DEFAULT_RULES = """
**1.** Your server must have **{min} or more human members** (bots do not count).
**2.** Your server must follow Discord's Terms of Service and Community Guidelines, and the Roblox Terms of Use.
**3.** No NSFW, hate, raiding, scam, leak or "free Robux" servers. Servers that copy another server's assets are denied.
**4.** You must have a partnership channel and post our advertisement within **24 hours** of being accepted.
**5.** A representative from your server must stay in our Discord. If they leave, the partnership ends.
**6.** We may ping `@here` / a partner ping only when you do the same for us. Pings must be agreed in the ticket first.
**7.** Do not DM-advertise our members. Advertising outside the partnerships channel ends the partnership.
**8.** Partnerships are reviewed every 30 days. Servers that drop below {min} members or go inactive are removed.
**9.** Your server must have its own active staff team and clear rules.
**10.** The partnership team has the final say and may end a partnership at any time.
"""


class PartnerModal(discord.ui.Modal, title="Partnership Application"):
    server = discord.ui.TextInput(label="Server name", max_length=80)
    invite = discord.ui.TextInput(label="Permanent Discord invite", max_length=100, placeholder="https://discord.gg/yourserver")
    members = discord.ui.TextInput(label="Member count (humans)", max_length=8, placeholder="e.g. 140")
    about = discord.ui.TextInput(label="About your server", style=discord.TextStyle.paragraph, max_length=1000,
                                 placeholder="What is your server about? ER:LC roleplay, community, game…")
    extra = discord.ui.TextInput(label="Representative, ping type, anything else", style=discord.TextStyle.paragraph,
                                 max_length=500, required=False,
                                 placeholder="Rep: @name · We can do @here pings · Our ad is ready")

    def __init__(self, cog: "Partnerships"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.submit(interaction, self)


class DecisionModal(discord.ui.Modal):
    note = discord.ui.TextInput(label="Reason / note for the applicant", style=discord.TextStyle.paragraph, max_length=800,
                                required=False)

    def __init__(self, cog: "Partnerships", pid: int, accept: bool):
        super().__init__(title="Accept partnership" if accept else "Deny partnership")
        self.cog, self.pid, self.accept = cog, pid, accept

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.decide(interaction, self.pid, self.accept, str(self.note.value or "").strip())


class Partnerships(commands.Cog):
    partner = app_commands.Group(name="partnership", description="Partnership applications", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("partner", self.on_component)
        bot.register_panel("partnerships", "partnerships", self.panel, "Partnerships (rules + apply)")

    @staticmethod
    def min_members() -> int:
        return int(cfg("partnerships", "min_members", default=25))

    def rules(self) -> str:
        return cfg("partnerships", "rules", default=DEFAULT_RULES).strip().replace("{min}", str(self.min_members()))

    async def panel(self) -> ui.Panel:
        p = ui.Panel("partnerships")
        p.title(f"{ui.e('partner')} {ui.brand()} Partnerships", 2)
        p.quote(cfg("partnerships", "intro", default=(
            f"Partnering with **{ui.brand()}** means both communities advertise each other and grow together. "
            "We're looking for active, well-run servers that share our standards for respectful, realistic roleplay.")))
        p.text(f"### {ui.e('check')} Requirements\n"
               f"{ui.e('members')} At least **{self.min_members()}+ members**\n"
               f"{ui.e('shield')} Follows Discord ToS and Roblox ToS\n"
               f"{ui.e('staff')} An active staff team and a partnership channel\n"
               f"{ui.e('people')} One representative who stays in our server")
        p.sep()
        p.text(f"### {ui.e('rules')} Partnership Rules\n{self.rules()}")
        p.sep()
        p.text(f"### {ui.e('info')} How to apply\nPress **Apply for Partnership**, fill in the form, and the partnership "
               "team will review it — you'll get the result in your DMs.")
        count = await self.bot.db.one("SELECT COUNT(*) AS n FROM partnerships WHERE status = 'accepted'")
        p.buttons(ui.button("Apply for Partnership", ui.cid("partner", "apply"), style=discord.ButtonStyle.primary, emoji="csrp:partner"),
                  ui.button(f"Our partners ({(count or {}).get('n', 0)})", ui.cid("partner", "list"), emoji="csrp:link"))
        return p

    # ---------------------------------------------------------------- apply
    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "apply":
            pending = await self.bot.db.one("SELECT id FROM partnerships WHERE user_id = ? AND status = 'pending'", (interaction.user.id,))
            if pending:
                return await ui.respond_text(interaction, "Already pending",
                                             f"Your application #{pending['id']} is still being reviewed.", ok=False)
            await interaction.response.send_modal(PartnerModal(self))
        elif action == "list":
            rows = await self.bot.db.all("SELECT * FROM partnerships WHERE status = 'accepted' ORDER BY decided DESC LIMIT 20")
            lines = [f"{ui.e('partner')} **{r['server_name']}** — {r['invite']}" for r in rows]
            await ui.respond_text(interaction, "Our partners", "\n".join(lines) or "No partners yet.")
        elif action in ("accept", "deny") and len(args) > 1:
            if not await self.bot.has_role(interaction.user, "partnership_team", "management", "senior_high_rank"):
                return await ui.respond_text(interaction, "Partnership team only", ok=False)
            await interaction.response.send_modal(DecisionModal(self, int(args[1]), action == "accept"))

    async def submit(self, interaction: discord.Interaction, m: PartnerModal) -> None:
        digits = re.sub(r"[^\d]", "", str(m.members.value))
        members = int(digits) if digits else 0
        invite = str(m.invite.value).strip()
        if not INVITE_RE.search(invite):
            return await ui.respond_text(interaction, "Invalid invite", "Please give a full Discord invite like `https://discord.gg/abc`.", ok=False)
        await interaction.response.defer(ephemeral=True, thinking=True)
        # check the invite with Discord for the real member count when possible
        real: Optional[int] = None
        try:
            inv = await self.bot.fetch_invite(invite, with_counts=True)
            real = inv.approximate_member_count
            if inv.guild and self.bot.guild and inv.guild.id == self.bot.guild.id:
                return await ui.respond_text(interaction, "That's our server", "Use your own server's invite.", ok=False)
        except discord.HTTPException:
            return await ui.respond_text(interaction, "Invite doesn't work", "That invite is invalid or expired. Use a permanent invite.",
                                         ok=False)
        count = real if real is not None else members
        if count < self.min_members():
            return await ui.respond_text(interaction, "Not enough members",
                                         f"Partners need **{self.min_members()}+ members**. Your server has about **{count}**. "
                                         "You're welcome to apply again once you've grown!", ok=False)
        pid = await self.bot.db.execute(
            "INSERT INTO partnerships(user_id, server_name, invite, members, description, extra, created) VALUES(?,?,?,?,?,?,?)",
            (interaction.user.id, str(m.server.value).strip(), invite, count, str(m.about.value).strip(),
             str(m.extra.value or "").strip(), time.time()))
        channel = await self.bot.channel("partnership_reviews") or await self.bot.channel("application_reviews")
        if channel:
            team = await self.bot.role("partnership_team")
            p = ui.Panel("partnerships")
            p.title(f"{ui.e('partner')} Partnership Application #{pid}", 3)
            p.thumb_section(f"**Applicant:** {interaction.user.mention} (`{interaction.user.id}`)\n"
                            f"**Server:** {m.server.value}\n**Invite:** {invite}\n"
                            f"**Members:** {count}" + (" (checked)" if real is not None else " (stated)")
                            + f" · claimed {members}", interaction.user.display_avatar.url)
            p.text(f"**About**\n{ui.quote(str(m.about.value))}")
            if str(m.extra.value or "").strip():
                p.text(f"**Extra**\n{ui.quote(str(m.extra.value))}")
            p.buttons(ui.button("Accept", ui.cid("partner", "accept", pid), style=discord.ButtonStyle.success, emoji="csrp:check"),
                      ui.button("Deny", ui.cid("partner", "deny", pid), style=discord.ButtonStyle.danger, emoji="csrp:cross"))
            view, files = p.build()
            if team:
                await channel.send(f"{team.mention} new partnership application", allowed_mentions=discord.AllowedMentions(roles=True))
            msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
            await self.bot.db.execute("UPDATE partnerships SET review_message_id = ? WHERE id = ?", (msg.id, pid))
        await ui.respond_text(interaction, "Application sent",
                              f"Application **#{pid}** for **{m.server.value}** is with the partnership team. You'll get the result by DM.",
                              ok=True)

    async def decide(self, interaction: discord.Interaction, pid: int, accept: bool, note: str) -> None:
        row = await self.bot.db.one("SELECT * FROM partnerships WHERE id = ?", (pid,))
        if not row or row["status"] != "pending":
            return await ui.respond_text(interaction, "Already decided", ok=False)
        status = "accepted" if accept else "denied"
        await self.bot.db.execute("UPDATE partnerships SET status = ?, reviewer_id = ?, note = ?, decided = ? WHERE id = ?",
                                  (status, interaction.user.id, note, time.time(), pid))
        # DM the applicant
        user = self.bot.get_user(row["user_id"]) or await self.bot.fetch_user(row["user_id"])
        dm = ui.card(f"{ui.e('partner')} Partnership {status}", banner="partnerships", footer=True, ok=accept)
        dm.text(f"Your partnership application for **{row['server_name']}** with **{ui.brand()}** was **{status}**.")
        if note:
            dm.quote(note)
        if accept:
            dm.text("Please post our advertisement in your partnership channel within 24 hours and keep a representative in our server.")
        dmed = True
        try:
            view, files = dm.build()
            await user.send(view=view, files=files)
        except discord.HTTPException:
            dmed = False
        # partner post
        if accept:
            channel = await self.bot.channel("partner_ads") or await self.bot.channel("partnerships")
            if channel:
                ping = await self.bot.role("partner_ping")
                p = ui.Panel("partnerships")
                p.title(f"{ui.e('partner')} New Partner: {row['server_name']}", 2)
                p.quote(row["description"])
                p.text(f"{ui.e('members')} **Members:** {row['members']}+\n{ui.e('people')} **Representative:** <@{row['user_id']}>")
                p.buttons(ui.link_button("Join server", row["invite"] if row["invite"].startswith("http") else f"https://{row['invite']}",
                                         emoji="csrp:link"))
                view, files = p.build()
                await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
                if ping:
                    await channel.send(ping.mention, allowed_mentions=discord.AllowedMentions(roles=True), delete_after=60)
        # update the review card
        try:
            done = ui.card(f"Partnership #{pid} {status}", ok=accept, lines=[
                f"**Server:** {row['server_name']} · {row['invite']}", f"**Members:** {row['members']}",
                f"**Applicant:** <@{row['user_id']}>", f"**Reviewer:** {interaction.user.mention}",
                f"**Note:** {note or 'none'}", "" if dmed else "⚠️ Applicant's DMs are closed."])
            view, files = done.build()
            if interaction.message:
                await interaction.message.edit(view=view, attachments=files)
        except discord.HTTPException:
            pass
        await self.bot.log_to("bot_logs", ui.card(f"Partnership {status}", lines=[f"**Server:** {row['server_name']}",
                                                                                 f"**Reviewer:** {interaction.user.mention}"]))
        await ui.respond_text(interaction, f"Partnership {status}", row["server_name"], ok=True)

    # ---------------------------------------------------------------- commands
    @partner.command(name="list", description="All partners")
    async def list_cmd(self, interaction: discord.Interaction):
        rows = await self.bot.db.all("SELECT * FROM partnerships WHERE status = 'accepted' ORDER BY decided DESC")
        lines = [f"`#{r['id']}` **{r['server_name']}** — {r['members']} members — {r['invite']} — rep <@{r['user_id']}>" for r in rows]
        await ui.respond_text(interaction, f"Partners — {len(rows)}", "\n".join(lines)[:3800] or "No partners yet.")

    @partner.command(name="end", description="End a partnership (management)")
    @management_only()
    async def end(self, interaction: discord.Interaction, partnership_id: int, reason: Optional[str] = None):
        row = await self.bot.db.one("SELECT * FROM partnerships WHERE id = ?", (partnership_id,))
        if not row:
            return await ui.respond_text(interaction, "Not found", ok=False)
        await self.bot.db.execute("UPDATE partnerships SET status = 'ended', note = ? WHERE id = ?", (reason or "", partnership_id))
        await self.bot.log_to("bot_logs", ui.card("Partnership ended", lines=[f"**Server:** {row['server_name']}",
                                                                             f"**By:** {interaction.user.mention}", f"**Reason:** {reason or 'none'}"]))
        await ui.respond_text(interaction, "Partnership ended", row["server_name"], ok=True)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        """Rule 5: tell the partnership team when a partner's representative leaves."""
        rows = await self.bot.db.all("SELECT * FROM partnerships WHERE user_id = ? AND status = 'accepted'", (member.id,))
        for r in rows:
            await self.bot.log_to("bot_logs", ui.card(f"{ui.e('warning')} Partner representative left", ok=False, lines=[
                f"**Server:** {r['server_name']} (#{r['id']})", f"**Rep:** {member} (`{member.id}`)",
                "Run `/partnership end` if the partnership should end."]))


async def setup(bot: CSRPBot):
    await bot.add_cog(Partnerships(bot))
