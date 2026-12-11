"""Staff management: promotions, demotions, infractions, leave of absence (LOA) and a live staff-team panel."""
from __future__ import annotations

import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import ui
from ..bot import CSRPBot, management_only, staff_only
from ..settings import cfg

INFRACTIONS = ["Warning", "Strike", "Suspension", "Demotion", "Termination", "Blacklist"]


class LOADecision(discord.ui.Modal):
    note = discord.ui.TextInput(label="Note to the staff member (optional)", required=False, max_length=300)

    def __init__(self, cog: "Staff", loa_id: int, approve: bool):
        super().__init__(title="Approve LOA" if approve else "Deny LOA")
        self.cog, self.loa_id, self.approve = cog, loa_id, approve

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.decide_loa(interaction, self.loa_id, self.approve, str(self.note.value or ""))


class Staff(commands.Cog):
    staff = app_commands.Group(name="staff", description="Staff team management", guild_only=True)
    loa = app_commands.Group(name="loa", description="Leave of absence", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("loa", self.on_component)
        bot.register_panel("staff_team", "staff_team", self.team_panel, "Staff team list (live)")
        self.loop.start()

    def cog_unload(self):
        self.loop.cancel()

    # ---------------------------------------------------------------- staff updates
    async def announce(self, title: str, member: discord.Member, lines: list[str], color: int, dm: bool = True) -> None:
        low = title.lower()
        banner = "promotion" if "promot" in low else "infraction" if ("infraction" in low or "demot" in low) else "staff"
        p = ui.Panel(banner, accent_color=color)
        p.thumb_section(f"### {title}\n{member.mention}", member.display_avatar.url)
        p.quote("\n".join(lines))
        p.text(f"-# <t:{int(time.time())}:f>")
        await self.bot.log_to("staff_updates", p)
        if dm:
            try:
                view, files = ui.card(f"{title} — {ui.brand()}", lines=lines).build()
                await member.send(view=view, files=files)
            except discord.HTTPException:
                pass

    @staff.command(name="promote", description="Promote a staff member (gives the new role, optionally removes the old one)")
    @management_only()
    async def promote(self, interaction: discord.Interaction, member: discord.Member, new_role: discord.Role, reason: str,
                      old_role: Optional[discord.Role] = None):
        try:
            await member.add_roles(new_role, reason=f"Promoted by {interaction.user}: {reason}")
            if old_role and old_role in member.roles:
                await member.remove_roles(old_role, reason="Promotion")
        except discord.Forbidden:
            return await ui.respond_text(interaction, "Missing permissions", "My role must be above that role.", ok=False)
        await self.bot.db.execute("INSERT INTO staff_changes(user_id, kind, role_id, reason, by_id, at) VALUES(?,?,?,?,?,?)",
                                  (member.id, "promotion", new_role.id, reason, interaction.user.id, time.time()))
        await self.announce(f"{ui.e('up')} Staff Promotion", member, [
            f"**New rank:** {new_role.mention}" + (f" (from {old_role.mention})" if old_role else ""),
            f"**Reason:** {reason}", f"**Approved by:** {interaction.user.mention}"], 0x3BA55D)
        await ui.respond_text(interaction, "Promoted", f"{member.mention} → {new_role.mention}", ok=True)

    @staff.command(name="demote", description="Demote a staff member")
    @management_only()
    async def demote(self, interaction: discord.Interaction, member: discord.Member, remove_role: discord.Role, reason: str,
                     new_role: Optional[discord.Role] = None):
        try:
            if remove_role in member.roles:
                await member.remove_roles(remove_role, reason=f"Demoted by {interaction.user}: {reason}")
            if new_role:
                await member.add_roles(new_role, reason="Demotion")
        except discord.Forbidden:
            return await ui.respond_text(interaction, "Missing permissions", "My role must be above that role.", ok=False)
        await self.bot.db.execute("INSERT INTO staff_changes(user_id, kind, role_id, reason, by_id, at) VALUES(?,?,?,?,?,?)",
                                  (member.id, "demotion", remove_role.id, reason, interaction.user.id, time.time()))
        await self.announce(f"{ui.e('down')} Staff Demotion", member, [
            f"**Removed:** {remove_role.mention}" + (f" · **New rank:** {new_role.mention}" if new_role else ""),
            f"**Reason:** {reason}", f"**Issued by:** {interaction.user.mention}"], 0xED4245)
        await ui.respond_text(interaction, "Demoted", member.mention, ok=True)

    @staff.command(name="infract", description="Give a staff member an infraction")
    @management_only()
    @app_commands.choices(kind=[app_commands.Choice(name=k, value=k) for k in INFRACTIONS])
    async def infract(self, interaction: discord.Interaction, member: discord.Member, kind: str, reason: str):
        iid = await self.bot.db.execute("INSERT INTO infractions(user_id, kind, reason, by_id, at) VALUES(?,?,?,?,?)",
                                        (member.id, kind, reason[:500], interaction.user.id, time.time()))
        active = (await self.bot.db.one("SELECT COUNT(*) AS n FROM infractions WHERE user_id = ? AND active = 1", (member.id,)))["n"]
        await self.announce(f"{ui.e('gavel')} Staff Infraction #{iid}", member, [
            f"**Type:** {kind}", f"**Reason:** {reason}", f"**Issued by:** {interaction.user.mention}",
            f"**Active infractions:** {active}"], 0xFAA61A)
        await ui.respond_text(interaction, "Infraction issued", f"#{iid} {kind} for {member.mention}", ok=True)

    @staff.command(name="infractions", description="A staff member's infractions")
    @staff_only()
    async def infractions(self, interaction: discord.Interaction, member: discord.Member):
        rows = await self.bot.db.all("SELECT * FROM infractions WHERE user_id = ? ORDER BY id DESC LIMIT 20", (member.id,))
        await ui.respond_text(interaction, f"{ui.e('gavel')} Infractions — {member.display_name}", "\n".join(
            f"{'' if r['active'] else '~~'}`#{r['id']}` **{r['kind']}** <t:{int(r['at'])}:d> — {r['reason']}{'' if r['active'] else '~~'}"
            for r in rows) or "None. ✅")

    @staff.command(name="revoke", description="Revoke an infraction")
    @management_only()
    async def revoke(self, interaction: discord.Interaction, infraction_id: int):
        await self.bot.db.execute("UPDATE infractions SET active = 0 WHERE id = ?", (infraction_id,))
        await ui.respond_text(interaction, "Infraction revoked", f"#{infraction_id}", ok=True)

    @staff.command(name="profile", description="A staff member's profile: shifts, infractions, history")
    @staff_only()
    async def profile(self, interaction: discord.Interaction, member: Optional[discord.Member] = None):
        member = member or interaction.user
        week = time.time() - 7 * 86400
        shift = await self.bot.db.one("SELECT COALESCE(SUM(COALESCE(end, strftime('%s','now')) - start - break_s), 0) AS t, "
                                      "COUNT(*) AS n FROM shifts WHERE user_id = ? AND start >= ?", (member.id, week))
        inf = (await self.bot.db.one("SELECT COUNT(*) AS n FROM infractions WHERE user_id = ? AND active = 1", (member.id,)))["n"]
        changes = await self.bot.db.all("SELECT * FROM staff_changes WHERE user_id = ? ORDER BY id DESC LIMIT 5", (member.id,))
        on_loa = await self.bot.db.one("SELECT end FROM loa WHERE user_id = ? AND status = 'approved' AND end > ?", (member.id, time.time()))
        p = ui.Panel("staff")
        t = int(shift["t"] or 0)
        p.thumb_section(f"### {ui.e('staff')} {member.display_name}\n"
                        f"**Top role:** {member.top_role.mention}\n**Joined:** <t:{int(member.joined_at.timestamp())}:R>",
                        member.display_avatar.url)
        loa_text = f"until <t:{int(on_loa['end'])}:d>" if on_loa else "no"
        p.quote(f"**Shifts (7 days):** {shift['n']} · {t // 3600}h {t % 3600 // 60}m\n**Active infractions:** {inf}\n"
                f"**LOA:** {loa_text}")
        if changes:
            p.text("**History**\n" + "\n".join(f"<t:{int(c['at'])}:d> {c['kind'].title()} <@&{c['role_id']}> — {c['reason']}" for c in changes))
        await ui.respond(interaction, p)

    # ---------------------------------------------------------------- LOA
    @loa.command(name="request", description="Request a leave of absence")
    @staff_only()
    async def loa_request(self, interaction: discord.Interaction, days: app_commands.Range[int, 1, 60], reason: str):
        if await self.bot.db.one("SELECT 1 FROM loa WHERE user_id = ? AND status IN ('pending','approved') AND end > ?",
                                 (interaction.user.id, time.time())):
            return await ui.respond_text(interaction, "Already requested", "You already have a pending or active LOA.", ok=False)
        start, end = time.time(), time.time() + days * 86400
        lid = await self.bot.db.execute("INSERT INTO loa(user_id, start, end, reason) VALUES(?,?,?,?)",
                                        (interaction.user.id, start, end, reason[:500]))
        channel = await self.bot.channel("loa")
        if channel:
            p = self.loa_panel(lid, interaction.user, start, end, reason, "pending")
            view, files = p.build()
            msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
            await self.bot.db.execute("UPDATE loa SET message_id = ?, channel_id = ? WHERE id = ?", (msg.id, channel.id, lid))
        await ui.respond_text(interaction, "LOA requested", f"{days} day(s). Management will review it.", ok=True)

    def loa_panel(self, lid: int, member, start: float, end: float, reason: str, status: str, reviewer=None, note: str = "") -> ui.Panel:
        color = {"pending": 0x5865F2, "approved": 0x3BA55D, "denied": 0xED4245, "ended": 0x4F545C}[status]
        p = ui.Panel("loa", accent_color=color)
        p.text(f"### {ui.e('clock')} Leave of Absence #{lid}")
        p.quote(f"**Staff:** {member.mention}\n**From:** <t:{int(start)}:D>\n**Until:** <t:{int(end)}:D>\n**Reason:** {reason}")
        if status == "pending":
            p.buttons(ui.button("Approve", ui.cid("loa", "approve", lid), style=discord.ButtonStyle.success, emoji="csrp:check"),
                      ui.button("Deny", ui.cid("loa", "deny", lid), style=discord.ButtonStyle.danger, emoji="csrp:cross"))
        else:
            p.text(f"**{status.title()}**" + (f" by {reviewer.mention}" if reviewer else "") + (f"\n> {note}" if note else ""))
        return p

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        if len(args) < 2 or args[0] not in {"approve", "deny"}:
            return
        if not await self.bot.is_management(interaction.user):
            return await ui.respond_text(interaction, "Not allowed", "Only management can review LOAs.", ok=False)
        await interaction.response.send_modal(LOADecision(self, int(args[1]), args[0] == "approve"))

    async def decide_loa(self, interaction: discord.Interaction, lid: int, approve: bool, note: str) -> None:
        row = await self.bot.db.one("SELECT * FROM loa WHERE id = ?", (lid,))
        if not row or row["status"] != "pending":
            return await ui.respond_text(interaction, "Already reviewed", ok=False)
        status = "approved" if approve else "denied"
        await self.bot.db.execute("UPDATE loa SET status = ?, reviewer_id = ? WHERE id = ?", (status, interaction.user.id, lid))
        member = interaction.guild.get_member(row["user_id"])
        await interaction.response.defer(ephemeral=True)
        if approve and member and (role := await self.bot.role("loa")):
            try:
                await member.add_roles(role, reason=f"LOA #{lid} approved")
            except discord.Forbidden:
                pass
        if member and row["channel_id"] and (ch := self.bot.get_channel(row["channel_id"])):
            view, _ = self.loa_panel(lid, member, row["start"], row["end"], row["reason"], status, interaction.user, note).build()
            try:
                await ch.get_partial_message(row["message_id"]).edit(view=view)
            except discord.HTTPException:
                pass
        if member:
            try:
                view, files = ui.card(f"Your LOA was {status}", (f"Until <t:{int(row['end'])}:D>." if approve else "")
                                      + (f"\n> {note}" if note else ""), ok=approve).build()
                await member.send(view=view, files=files)
            except discord.HTTPException:
                pass
        await ui.respond_text(interaction, f"LOA {status}", f"#{lid}", ok=True)

    @loa.command(name="end", description="End your LOA early")
    async def loa_end(self, interaction: discord.Interaction):
        row = await self.bot.db.one("SELECT * FROM loa WHERE user_id = ? AND status = 'approved' AND end > ?",
                                    (interaction.user.id, time.time()))
        if not row:
            return await ui.respond_text(interaction, "No active LOA", ok=False)
        await self.finish(row)
        await ui.respond_text(interaction, "Welcome back!", "Your LOA has ended.", ok=True)

    @loa.command(name="list", description="Who is on LOA")
    @staff_only()
    async def loa_list(self, interaction: discord.Interaction):
        rows = await self.bot.db.all("SELECT * FROM loa WHERE status = 'approved' AND end > ? ORDER BY end", (time.time(),))
        await ui.respond_text(interaction, f"{ui.e('clock')} On LOA — {len(rows)}", "\n".join(
            f"<@{r['user_id']}> until <t:{int(r['end'])}:D> — {r['reason'][:80]}" for r in rows) or "Nobody is on LOA.")

    async def finish(self, row: dict) -> None:
        await self.bot.db.execute("UPDATE loa SET status = 'ended', end = MIN(end, ?) WHERE id = ?", (time.time(), row["id"]))
        g = self.bot.guild
        member = g.get_member(row["user_id"]) if g else None
        role = await self.bot.role("loa")
        if member and role and role in member.roles:
            try:
                await member.remove_roles(role, reason="LOA ended")
            except discord.Forbidden:
                pass

    # ---------------------------------------------------------------- staff team panel
    async def team_panel(self) -> ui.Panel:
        g = self.bot.guild
        p = ui.Panel("staff")
        p.title(f"{ui.e('staff')} {ui.brand()} Staff Team")
        groups = cfg("staff_team", "roles", default=[]) or [{"key": "management", "title": "Management"},
                                                              {"key": "staff", "title": "Staff Team"}]
        shown: set[int] = set()
        for grp in groups:
            role = g.get_role(int(grp["role_id"])) if g and grp.get("role_id") else await self.bot.role(grp.get("key", ""))
            if role is None:
                continue
            members = [m for m in role.members if not m.bot and m.id not in shown]
            shown.update(m.id for m in members)
            on_loa = {r["user_id"] for r in await self.bot.db.all("SELECT user_id FROM loa WHERE status = 'approved' AND end > ?", (time.time(),))}
            p.text(f"**{grp.get('title', role.name)}** ({len(members)})\n" + ("\n".join(
                f"{ui.e('dot')} {m.mention}" + (f" {ui.e('clock')} *LOA*" if m.id in on_loa else "") for m in members[:40]) or "*vacant*"))
        p.text(f"-# Updated <t:{int(time.time())}:R>")
        return p

    @tasks.loop(minutes=15)
    async def loop(self):
        for row in await self.bot.db.all("SELECT * FROM loa WHERE status = 'approved' AND end <= ?", (time.time(),)):
            await self.finish(row)
            g = self.bot.guild
            m = g.get_member(row["user_id"]) if g else None
            if m:
                try:
                    view, files = ui.card("Your LOA has ended", f"Welcome back to the {ui.brand()} team!", ok=True).build()
                    await m.send(view=view, files=files)
                except discord.HTTPException:
                    pass
        await self.bot.refresh_panel("staff_team")

    @loop.before_loop
    async def _ready(self):
        await self.bot.wait_until_ready()


async def setup(bot: CSRPBot):
    await bot.add_cog(Staff(bot))
