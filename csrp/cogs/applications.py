"""Applications: pick a form from the dropdown, answer in pop-up forms, staff accept/deny with a reason, result by DM."""
from __future__ import annotations

import json
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, management_only
from ..settings import cfg


def forms() -> dict[str, dict]:
    return {f["key"]: f for f in cfg("applications", "forms", default=[]) if f.get("key")}


class QuestionModal(discord.ui.Modal):
    def __init__(self, cog: "Applications", form: dict, page: int):
        suffix = f" ({page + 1}/2)" if len(form["questions"]) > 5 else ""
        super().__init__(title=form["name"][:45 - len(suffix)] + suffix, timeout=1800)
        self.cog, self.form, self.page = cog, form, page
        self.inputs: list[discord.ui.TextInput] = []
        for q in form["questions"][page * 5:page * 5 + 5]:
            long = q.get("style") == "long"
            ti = discord.ui.TextInput(label=q["label"][:45], style=discord.TextStyle.paragraph if long else discord.TextStyle.short,
                                      max_length=1000 if long else 200, required=q.get("required", True),
                                      placeholder=(q.get("placeholder") or None))
            self.inputs.append(ti)
            self.add_item(ti)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.page_done(interaction, self.form, self.page, [str(i.value) for i in self.inputs])


class DecisionModal(discord.ui.Modal):
    reason = discord.ui.TextInput(label="Reason / feedback (sent to the applicant)", style=discord.TextStyle.paragraph,
                                  required=False, max_length=900)

    def __init__(self, cog: "Applications", app_id: int, accept: bool):
        super().__init__(title="Accept application" if accept else "Deny application")
        self.cog, self.app_id, self.accept = cog, app_id, accept

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.decide(interaction, self.app_id, self.accept, str(self.reason.value or ""))


class Applications(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.drafts: dict[tuple[int, str], list[str]] = {}
        bot.route("app", self.on_component)
        bot.register_panel("applications", "applications", self.panel, "Applications")

    async def panel(self) -> ui.Panel:
        p = ui.Panel("applications")
        p.title("Applications")
        p.quote(cfg("applications", "intro", default="Apply to join our team."))
        req = cfg("applications", "requirements", default="")
        if req:
            p.text("**Requirements**")
            p.quote(req)
        foot = cfg("applications", "footer", default="")
        if foot:
            p.text(f"-# {foot}")
        opts = [discord.SelectOption(label=f["name"][:100], value=k, description=(f.get("description") or "")[:100] or None,
                                     emoji=f.get("emoji") or None) for k, f in forms().items()][:25]
        if opts:
            p.select(discord.ui.Select(custom_id=ui.cid("app", "choose"), placeholder="Choose form", options=opts))
        return p

    # ---------------------------------------------------------------- applicant
    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "choose":
            key = ((interaction.data or {}).get("values") or [""])[0]
            await self.open_form(interaction, key)
        elif action == "next" and len(args) > 1:
            form = forms().get(args[1])
            if form and (interaction.user.id, form["key"]) in self.drafts:
                await interaction.response.send_modal(QuestionModal(self, form, 1))
            else:
                await ui.respond_text(interaction, "Form expired", "Please start the application again.", ok=False)
        elif action in {"accept", "deny"} and len(args) > 1:
            if not await self.bot.is_management(interaction.user):
                return await ui.respond_text(interaction, "Not allowed", "Only management can review applications.", ok=False)
            await interaction.response.send_modal(DecisionModal(self, int(args[1]), action == "accept"))

    async def open_form(self, interaction: discord.Interaction, key: str) -> None:
        form = forms().get(key)
        if not form or not form.get("questions"):
            return await ui.respond_text(interaction, "Form unavailable", "That form doesn't exist anymore.", ok=False)
        if await self.bot.db.get(f"app:closed:{key}", False):
            return await ui.respond_text(interaction, "Applications closed", f"**{form['name']}** is closed right now.", ok=False)
        uid = interaction.user.id
        if await self.bot.db.one("SELECT id FROM applications WHERE user_id = ? AND form = ? AND status = 'pending'", (uid, key)):
            return await ui.respond_text(interaction, "Already submitted", "Your application is still being reviewed. Please be patient.", ok=False)
        hours = float(cfg("applications", "cooldown_hours", default=24))
        last = await self.bot.db.one("SELECT reviewed_at FROM applications WHERE user_id = ? AND form = ? AND status = 'denied' "
                                     "ORDER BY id DESC LIMIT 1", (uid, key))
        if last and last["reviewed_at"] and time.time() - last["reviewed_at"] < hours * 3600:
            return await ui.respond_text(interaction, "On cooldown",
                                         f"You can apply again <t:{int(last['reviewed_at'] + hours * 3600)}:R>.", ok=False)
        if await self.bot.db.get(f"app:blacklist:{uid}", False):
            return await ui.respond_text(interaction, "Blacklisted", "You are blacklisted from applying.", ok=False)
        await interaction.response.send_modal(QuestionModal(self, form, 0))

    async def page_done(self, interaction: discord.Interaction, form: dict, page: int, answers: list[str]) -> None:
        key = (interaction.user.id, form["key"])
        if page == 0:
            self.drafts[key] = answers
        else:
            self.drafts[key] = self.drafts.get(key, []) + answers
        if page == 0 and len(form["questions"]) > 5:
            p = ui.card("Page 1 saved", "Press **Continue** for the rest of the questions.")
            p.buttons(ui.button("Continue", ui.cid("app", "next", form["key"]), style=discord.ButtonStyle.primary, emoji="➡️"))
            return await ui.respond(interaction, p)
        await self.submit(interaction, form, self.drafts.pop(key, answers))

    async def submit(self, interaction: discord.Interaction, form: dict, answers: list[str]) -> None:
        qa = [{"q": q["label"], "a": a} for q, a in zip(form["questions"], answers, strict=False)]
        app_id = await self.bot.db.execute("INSERT INTO applications(user_id, form, answers, created_at) VALUES(?,?,?,?)",
                                           (interaction.user.id, form["key"], json.dumps(qa), time.time()))
        await ui.respond_text(interaction, "Application submitted! ✅",
                              f"Your **{form['name']}** (#{app_id}) was sent to the team. You'll get the outcome by DM.", ok=True)
        channel = await self.bot.channel("application_reviews")
        if channel is None:
            return
        p = self.review_panel(app_id, form, interaction.user, qa, "pending")
        view, files = p.build()
        msg = await channel.send(view=view, files=files)
        await self.bot.db.execute("UPDATE applications SET message_id = ?, channel_id = ? WHERE id = ?", (msg.id, channel.id, app_id))

    def review_panel(self, app_id: int, form: dict, user: discord.abc.User, qa: list[dict], status: str,
                     reviewer: Optional[discord.abc.User] = None, reason: str = "") -> ui.Panel:
        color = {"pending": 0x5865F2, "accepted": 0x3BA55D, "denied": 0xED4245}[status]
        p = ui.Panel(None, footer=False, accent_color=color)
        p.thumb_section(f"### {form['name']} #{app_id}\n**Applicant:** {user.mention} (`{user.id}`)\n"
                        f"**Account created:** <t:{int(user.created_at.timestamp())}:R>",
                        user.display_avatar.url)
        p.sep()
        for item in qa:
            p.text(f"**{item['q']}**\n{item['a'][:1000] or '*no answer*'}")
        p.sep()
        if status == "pending":
            p.buttons(ui.button("Accept", ui.cid("app", "accept", app_id), style=discord.ButtonStyle.success, emoji="✅"),
                      ui.button("Deny", ui.cid("app", "deny", app_id), style=discord.ButtonStyle.danger, emoji="✖️"))
        else:
            p.text(f"**{status.title()}** by {reviewer.mention if reviewer else 'staff'}" + (f"\n> {reason}" if reason else ""))
        return p

    # ---------------------------------------------------------------- staff
    async def decide(self, interaction: discord.Interaction, app_id: int, accept: bool, reason: str) -> None:
        row = await self.bot.db.one("SELECT * FROM applications WHERE id = ?", (app_id,))
        if not row or row["status"] != "pending":
            return await ui.respond_text(interaction, "Already reviewed", "Someone already reviewed this application.", ok=False)
        status = "accepted" if accept else "denied"
        await self.bot.db.execute("UPDATE applications SET status = ?, reviewer_id = ?, reason = ?, reviewed_at = ? WHERE id = ?",
                                  (status, interaction.user.id, reason, time.time(), app_id))
        form = forms().get(row["form"], {"name": row["form"], "key": row["form"], "questions": []})
        guild = interaction.guild
        member = guild.get_member(row["user_id"]) if guild else None
        user = member or await self.bot.fetch_user(row["user_id"])
        await interaction.response.defer(ephemeral=True)
        if row["message_id"] and row["channel_id"]:
            channel = self.bot.get_channel(row["channel_id"])
            if channel:
                p = self.review_panel(app_id, form, user, json.loads(row["answers"]), status, interaction.user, reason)
                view, files = p.build()
                try:
                    await channel.get_partial_message(row["message_id"]).edit(view=view, attachments=files)
                except discord.HTTPException:
                    pass
        note = ""
        if accept and member and form.get("accept_role"):
            role = guild.get_role(int(form["accept_role"]))
            if role:
                try:
                    await member.add_roles(role, reason=f"Application #{app_id} accepted")
                except discord.Forbidden:
                    note = " (couldn't give the role: my role is too low)"
        dm = ui.card(f"Your {form['name']} was {'accepted 🎉' if accept else 'denied'}",
                     f"**{ui.brand()}**" + (f"\n> {reason}" if reason else ""), ok=accept)
        try:
            view, files = dm.build()
            await user.send(view=view, files=files)
        except (discord.Forbidden, discord.HTTPException):
            note += " (their DMs are closed)"
        await ui.respond_text(interaction, f"Application {status}", f"#{app_id} for {user.mention}{note}", ok=True)

    # ---------------------------------------------------------------- commands
    apps = app_commands.Group(name="applications", description="Manage applications", guild_only=True)

    @apps.command(name="toggle", description="Open or close a form")
    @management_only()
    async def toggle(self, interaction: discord.Interaction, form: str):
        if form not in forms():
            return await ui.respond_text(interaction, "Unknown form", ", ".join(forms()), ok=False)
        closed = not await self.bot.db.get(f"app:closed:{form}", False)
        await self.bot.db.set(f"app:closed:{form}", closed)
        await ui.respond_text(interaction, "Form closed" if closed else "Form opened", forms()[form]["name"], ok=True)

    @toggle.autocomplete("form")
    async def _forms(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f["name"], value=k) for k, f in forms().items() if current.lower() in k][:25]

    @apps.command(name="blacklist", description="Block (or unblock) a member from applying")
    @management_only()
    async def blacklist(self, interaction: discord.Interaction, member: discord.Member):
        on = not await self.bot.db.get(f"app:blacklist:{member.id}", False)
        await self.bot.db.set(f"app:blacklist:{member.id}", on)
        await ui.respond_text(interaction, "Blacklisted" if on else "Removed from blacklist", member.mention, ok=True)

    @apps.command(name="history", description="A member's applications")
    @management_only()
    async def history(self, interaction: discord.Interaction, member: discord.Member):
        rows = await self.bot.db.all("SELECT * FROM applications WHERE user_id = ? ORDER BY id DESC LIMIT 15", (member.id,))
        lines = [f"#{r['id']} **{forms().get(r['form'], {}).get('name', r['form'])}** — {r['status']} <t:{int(r['created_at'])}:R>"
                 for r in rows]
        await ui.respond_text(interaction, f"Applications — {member.display_name}", "\n".join(lines) or "None.")


async def setup(bot: CSRPBot):
    await bot.add_cog(Applications(bot))
