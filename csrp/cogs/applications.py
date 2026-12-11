"""Applications in DMs.

Pick a form (Applications panel dropdown or a department's Apply button) -> the bot DMs the applicant one question at
a time -> they review their answers and press Submit -> command staff get a review card (with the full transcript as
a file) and Accept / Deny with a reason -> the applicant gets the result by DM (and the role on acceptance).
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, management_only
from ..settings import cfg

log = logging.getLogger(__name__)
TEXT_BUDGET = 3300   # Discord allows 4000 characters of text per message; leave room for headings


def forms() -> dict[str, dict]:
    return {f["key"]: f for f in cfg("applications", "forms", default=[]) if f.get("key")}


def question_text(q: dict) -> str:
    return q.get("q") or q.get("label") or "Question"


class DecisionModal(discord.ui.Modal):
    reason = discord.ui.TextInput(label="Reason / feedback (sent to the applicant)", style=discord.TextStyle.paragraph,
                                  required=False, max_length=900)

    def __init__(self, cog: "Applications", app_id: int, accept: bool):
        super().__init__(title="Accept application" if accept else "Deny application")
        self.cog, self.app_id, self.accept = cog, app_id, accept

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.decide(interaction, self.app_id, self.accept, str(self.reason.value or ""))


class Applications(commands.Cog):
    apps = app_commands.Group(name="applications", description="Manage applications", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.active: dict[int, str] = {}         # user -> form key while the DM interview runs
        self.drafts: dict[int, dict] = {}        # user -> {"form", "qa", "at"} waiting for Submit
        bot.route("app", self.on_component)
        bot.register_panel("applications", "applications", self.panel, "Applications")

    # ================================================================ panel
    async def panel(self) -> ui.Panel:
        p = ui.Panel("applications")
        p.title(f"{ui.e('application')} Applications")
        p.quote(cfg("applications", "intro", default="Apply to join our team."))
        req = cfg("applications", "requirements", default="")
        if req:
            p.text("**Requirements**")
            p.quote(req)
        lines = []
        for k, f in forms().items():
            closed = await self.bot.db.get(f"app:closed:{k}", False)
            lines.append(f"{ui.emo(f.get('emoji')) or ui.e('dot')} **{f['name']}** — {f.get('description', '')}"
                         + (" *(closed)*" if closed else ""))
        if lines:
            p.text("\n".join(lines))
        foot = cfg("applications", "footer", default="")
        if foot:
            p.text(f"-# {foot}")
        opts = [ui.option(f["name"], k, f.get("emoji"), f.get("description")) for k, f in forms().items()][:25]
        if opts:
            p.select(discord.ui.Select(custom_id=ui.cid("app", "choose"), placeholder="Choose form", options=opts))
        return p

    # ================================================================ buttons / selects
    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "choose":
            await self.start(interaction, ((interaction.data or {}).get("values") or [""])[0])
        elif action == "start" and len(args) > 1:
            await self.start(interaction, args[1])
        elif action == "dm" and len(args) > 1:
            await self.dm_action(interaction, args[1])
        elif action in {"accept", "deny"} and len(args) > 1:
            if not await self.bot.is_management(interaction.user):
                return await ui.respond_text(interaction, "Not allowed", "Only management can review applications.", ok=False)
            await interaction.response.send_modal(DecisionModal(self, int(args[1]), action == "accept"))

    # ================================================================ eligibility + start
    async def eligibility(self, user: discord.abc.User, key: str) -> Optional[str]:
        form = forms().get(key)
        if not form or not form.get("questions"):
            return "That form doesn't exist anymore."
        if await self.bot.db.get(f"app:closed:{key}", False):
            return f"**{form['name']}** applications are closed right now."
        if await self.bot.db.get(f"app:blacklist:{user.id}", False):
            return "You are blacklisted from applying."
        if user.id in self.active:
            return "You already have an application running in your DMs. Finish it, or type `cancel` there."
        if await self.bot.db.one("SELECT id FROM applications WHERE user_id = ? AND form = ? AND status = 'pending'", (user.id, key)):
            return "Your application for this is still being reviewed. Please be patient."
        hours = float(cfg("applications", "cooldown_hours", default=48))
        last = await self.bot.db.one("SELECT reviewed_at FROM applications WHERE user_id = ? AND form = ? AND status = 'denied' "
                                     "ORDER BY id DESC LIMIT 1", (user.id, key))
        if last and last["reviewed_at"] and time.time() - last["reviewed_at"] < hours * 3600:
            return f"You can apply again <t:{int(last['reviewed_at'] + hours * 3600)}:R>."
        if cfg("applications", "require_verified", default=True):
            verified = await self.bot.db.one("SELECT 1 FROM verifications WHERE user_id = ?", (user.id,))
            if not verified and not await self.bot.has_role(user, "verified", admin_ok=False):
                return "You need to verify your Roblox account first (Verification panel)."
        return None

    async def start(self, interaction: discord.Interaction, key: str) -> None:
        problem = await self.eligibility(interaction.user, key)
        if problem:
            return await ui.respond_text(interaction, "Can't start this application", problem, ok=False)
        form = forms()[key]
        await interaction.response.defer(ephemeral=True, thinking=True)
        mins = int(cfg("applications", "question_timeout_minutes", default=15))
        intro = ui.card(f"{ui.emo(form.get('emoji')) or ''} {form['name']} Application",
                        f"Welcome to the **{form['name']}** application for **{ui.brand()}**.",
                        banner="applications", footer=True, lines=[
                            f"**Questions:** {len(form['questions'])}",
                            "Reply to each question **in this DM**. Give detailed, realistic answers.",
                            f"You have **{mins} minutes** per question. Type `cancel` at any time to stop.",
                            "At the end you can review your answers before submitting."])
        try:
            view, files = intro.build()
            dm = await interaction.user.send(view=view, files=files)
        except (discord.Forbidden, discord.HTTPException):
            return await ui.respond_text(interaction, "Your DMs are closed",
                                         "Open **User Settings → Privacy & Safety** (or this server's Privacy Settings) and allow "
                                         "direct messages from server members, then try again.", ok=False)
        self.active[interaction.user.id] = key
        p = ui.card(f"{ui.e('check')} Check your DMs!", f"Your **{form['name']}** application has started in your DMs.", ok=True)
        p.buttons(ui.link_button("Open DMs", dm.jump_url, emoji="csrp:link"))
        await ui.respond(interaction, p)
        asyncio.create_task(self.interview(interaction.user, form))

    # ================================================================ the DM interview
    async def interview(self, user: discord.abc.User, form: dict) -> None:
        qa: list[dict] = []
        total = len(form["questions"])
        try:
            for i, q in enumerate(form["questions"], 1):
                answer = await self.ask(user, q, i, total)
                if answer is None:
                    return
                qa.append({"section": q.get("section", ""), "q": question_text(q), "a": answer})
            self.drafts[user.id] = {"form": form["key"], "qa": qa, "at": time.time()}
            await self.send_summary(user, form, qa)
        except Exception:
            log.exception("Application interview failed for %s", user)
        finally:
            self.active.pop(user.id, None)

    async def ask(self, user: discord.abc.User, q: dict, i: int, total: int) -> Optional[str]:
        kind = q.get("type", "short")
        min_long = int(cfg("applications", "min_long_chars", default=60))
        hint = {"long": f"Answer in detail (at least {min_long} characters).", "yesno": "Answer **yes** or **no**.",
                "short": "Short answer."}.get(kind, "")
        p = ui.Panel(None, footer=False, accent_color=0x8FBDEC)
        bar = ui.progress_bar(i - 1, total, 12)
        p.text(f"-# Question {i} of {total}" + (f" · {q['section']}" if q.get("section") else "") + f"  `{bar}`\n"
               f"### {question_text(q)}\n-# {hint} Type `cancel` to stop.")
        view, files = p.build()
        await user.send(view=view, files=files)
        timeout = int(cfg("applications", "question_timeout_minutes", default=15)) * 60

        def check(m: discord.Message) -> bool:
            return m.author.id == user.id and m.guild is None and not m.author.bot

        while True:
            try:
                msg = await self.bot.wait_for("message", check=check, timeout=timeout)
            except asyncio.TimeoutError:
                await user.send(f"{ui.e('clock')} Your application timed out. You can start again from the Applications panel.")
                return None
            text = (msg.content or "").strip()
            if text.lower() in {"cancel", "stop", "quit"}:
                await user.send(f"{ui.e('cross')} Application cancelled. Nothing was submitted.")
                return None
            if kind == "yesno":
                if re.match(r"^(y|yes|yeah|yep|n|no|nope)\b", text.lower()):
                    return "Yes" if text.lower().startswith("y") else "No"
                await user.send("Please answer **yes** or **no**.")
                continue
            if not text:
                await user.send("Please type your answer as a message.")
                continue
            if kind == "long" and len(text) < min_long:
                await user.send(f"That's a bit short — please give more detail (at least {min_long} characters, you wrote {len(text)}).")
                continue
            if len(text) > 1800:
                await user.send("That's too long for one answer — please keep it under 1,800 characters.")
                continue
            return text

    async def send_summary(self, user: discord.abc.User, form: dict, qa: list[dict]) -> None:
        """Every question and answer in full. Long applications are split over several messages; the buttons
        are on the last one."""
        blocks = []
        for n, item in enumerate(qa, 1):
            answer = "\n".join(f"> {line}" if line.strip() else ">" for line in item["a"].splitlines()) or "> -"
            blocks.append(f"**{n}. {item['q']}**\n{answer}")
        pages, cur = [], ""
        for b in blocks:
            if cur and len(cur) + len(b) + 2 > TEXT_BUDGET - 300:
                pages.append(cur)
                cur = b
            else:
                cur = f"{cur}\n\n{b}" if cur else b
        pages.append(cur)
        for i, page in enumerate(pages):
            last = i == len(pages) - 1
            p = ui.Panel("applications" if i == 0 else None, footer=last, accent_color=ui.banner_color("applications"))
            if i == 0:
                p.title(f"{ui.e('application')} Review your {form['name']} application", 3)
            if len(pages) > 1:
                p.text(f"-# Part {i + 1} of {len(pages)}")
            p.text(page)
            if last:
                p.text("-# Press **Submit** to send it to the team, **Restart** to answer again, or **Cancel**. This expires in 30 minutes.")
                p.buttons(ui.button("Submit", ui.cid("app", "dm", "submit"), style=discord.ButtonStyle.success, emoji="csrp:check"),
                          ui.button("Restart", ui.cid("app", "dm", "restart"), emoji="csrp:up"),
                          ui.button("Cancel", ui.cid("app", "dm", "cancel"), style=discord.ButtonStyle.danger, emoji="csrp:cross"))
            view, files = p.build(timeout=1800)
            await user.send(view=view, files=files)

    async def dm_action(self, interaction: discord.Interaction, action: str) -> None:
        draft = self.drafts.get(interaction.user.id)
        if not draft or time.time() - draft["at"] > 1800:
            self.drafts.pop(interaction.user.id, None)
            return await ui.respond_text(interaction, "Expired", "Start a new application from the Applications panel.", ok=False)
        form = forms().get(draft["form"])
        if action == "cancel":
            self.drafts.pop(interaction.user.id, None)
            return await ui.respond_text(interaction, "Application cancelled", "Nothing was submitted.", ephemeral=False)
        if action == "restart":
            self.drafts.pop(interaction.user.id, None)
            if interaction.user.id in self.active or not form:
                return await ui.respond_text(interaction, "Can't restart", "Start again from the Applications panel.", ok=False)
            self.active[interaction.user.id] = form["key"]
            await ui.respond_text(interaction, "Restarting", "Let's go through the questions again.", ephemeral=False)
            asyncio.create_task(self.interview(interaction.user, form))
            return
        if action == "submit" and form:
            self.drafts.pop(interaction.user.id, None)
            await interaction.response.defer()
            app_id = await self.submit(interaction.user, form, draft["qa"])
            await ui.respond_text(interaction, f"{ui.e('check')} Application submitted!",
                                  f"Your **{form['name']}** application (#{app_id}) was sent to the team. You'll get the result here in your DMs.",
                                  ok=True, ephemeral=False)

    # ================================================================ staff review
    async def submit(self, user: discord.abc.User, form: dict, qa: list[dict]) -> int:
        app_id = await self.bot.db.execute("INSERT INTO applications(user_id, form, answers, created_at) VALUES(?,?,?,?)",
                                           (user.id, form["key"], json.dumps(qa), time.time()))
        channel = await self.bot.channel("application_reviews")
        if channel is not None:
            p = await self.review_panel(app_id, form, user, qa, "pending")
            view, files = p.build()
            msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
            await self.bot.db.execute("UPDATE applications SET message_id = ?, channel_id = ? WHERE id = ?", (msg.id, channel.id, app_id))
        return app_id

    @staticmethod
    def transcript(app_id: int, form: dict, user: discord.abc.User, qa: list[dict]) -> discord.File:
        lines = [f"{form['name']} application #{app_id}", f"Applicant: {user} ({user.id})", "=" * 60, ""]
        for n, item in enumerate(qa, 1):
            lines += [f"{n}. [{item.get('section') or 'Question'}] {item['q']}", item["a"], ""]
        return discord.File(io.BytesIO("\n".join(lines).encode("utf-8")), filename=f"application-{app_id}.txt")

    async def review_panel(self, app_id: int, form: dict, user: discord.abc.User, qa: list[dict], status: str,
                           reviewer: Optional[discord.abc.User] = None, reason: str = "") -> ui.Panel:
        color = {"pending": 0x5865F2, "accepted": 0x3BA55D, "denied": 0xED4245}[status]
        roblox = await self.bot.db.one("SELECT roblox_name, roblox_id FROM verifications WHERE user_id = ?", (user.id,))
        past = await self.bot.db.one("SELECT COUNT(*) AS n FROM applications WHERE user_id = ? AND id != ?", (user.id, app_id))
        g = self.bot.guild
        member = g.get_member(user.id) if g else None
        p = ui.Panel("applications", accent_color=color)
        info = [f"**Applicant:** {user.mention} (`{user.id}`)",
                f"**Roblox:** [{roblox['roblox_name']}](https://www.roblox.com/users/{roblox['roblox_id']}/profile)" if roblox else "**Roblox:** not verified",
                f"**Account created:** <t:{int(user.created_at.timestamp())}:R>",
                f"**Joined server:** <t:{int(member.joined_at.timestamp())}:R>" if member and member.joined_at else "",
                f"**Previous applications:** {past['n']}"]
        p.thumb_section(f"### {ui.emo(form.get('emoji')) or ''} {form['name']} — Application #{app_id}\n" + "\n".join(x for x in info if x),
                        user.display_avatar.url)
        p.sep()
        # full questions; answers share what's left (the .txt transcript always has everything)
        budget = TEXT_BUDGET - 800 - sum(len(item["q"]) + 12 for item in qa)
        per = max(40, budget // max(1, len(qa)))
        p.text("\n".join(f"**{n}. {item['q']}**\n> {item['a'][:per].replace(chr(10), ' ')}{'…' if len(item['a']) > per else ''}"
                         for n, item in enumerate(qa, 1))[:TEXT_BUDGET - 800])
        if any(len(item["a"]) > per for item in qa):
            p.text("-# Some answers are shortened here. The full application is in the attached .txt file.")
        p.file(self.transcript(app_id, form, user, qa))
        p.sep()
        if status == "pending":
            p.buttons(ui.button("Accept", ui.cid("app", "accept", app_id), style=discord.ButtonStyle.success, emoji="csrp:check"),
                      ui.button("Deny", ui.cid("app", "deny", app_id), style=discord.ButtonStyle.danger, emoji="csrp:cross"))
        else:
            p.text(f"**{status.title()}** by {reviewer.mention if reviewer else 'staff'} • <t:{int(time.time())}:f>"
                   + (f"\n> {reason[:500]}" if reason else ""))
        return p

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
        if row["message_id"] and row["channel_id"] and (channel := self.bot.get_channel(row["channel_id"])):
            p = await self.review_panel(app_id, form, user, json.loads(row["answers"]), status, interaction.user, reason)
            view, files = p.build()
            try:
                await channel.get_partial_message(row["message_id"]).edit(view=view, attachments=files)
            except discord.HTTPException:
                pass
        note = ""
        if accept and member and form.get("accept_role"):
            role = guild.get_role(int(form["accept_role"])) if str(form["accept_role"]).isdigit() else await self.bot.role(form["accept_role"])
            if role:
                try:
                    await member.add_roles(role, reason=f"Application #{app_id} accepted")
                except discord.Forbidden:
                    note = " (couldn't give the role: my role is too low)"
        if accept:
            body = (f"Congratulations! Your **{form['name']}** application for **{ui.brand()}** has been **accepted**.\n"
                    "A member of the team will contact you about your next steps (training / onboarding).")
        else:
            hours = int(cfg("applications", "cooldown_hours", default=48))
            body = (f"Thank you for applying. Unfortunately your **{form['name']}** application for **{ui.brand()}** was **denied**.\n"
                    f"You can apply again in {hours} hours.")
        dm = ui.card(f"{ui.e('check') if accept else ui.e('cross')} Application {status}", body, ok=accept, banner="applications",
                     footer=True, lines=[f"**Feedback:** {reason}"] if reason else [])
        try:
            view, files = dm.build()
            await user.send(view=view, files=files)
        except (discord.Forbidden, discord.HTTPException):
            note += " (their DMs are closed)"
        await self.post_result(user, form, app_id, accept, interaction.user, reason)
        await ui.respond_text(interaction, f"Application {status}", f"#{app_id} for {user.mention}{note}", ok=True)
        await self.bot.log_to("application_logs", ui.card(f"Application {status}", lines=[
            f"**Form:** {form['name']}", f"**Applicant:** {user.mention}", f"**Reviewer:** {interaction.user.mention}"]))

    async def post_result(self, user: discord.abc.User, form: dict, app_id: int, accept: bool,
                          reviewer: discord.abc.User, reason: str) -> None:
        """Results channel (e.g. #staff-app-results), as well as the DM."""
        channel = await self.bot.channel("application_results")
        if channel is None:
            return
        status = "Accepted" if accept else "Denied"
        p = ui.Panel("results", accent_color=0x3BA55D if accept else 0xED4245)
        p.thumb_section(f"### {ui.e('check') if accept else ui.e('cross')} {form['name']} Application {status}\n"
                        f"**Applicant:** {user.mention}\n**Reviewed by:** {reviewer.mention}\n"
                        f"**Application:** #{app_id} · <t:{int(time.time())}:R>", user.display_avatar.url)
        if reason and cfg("applications", "results_show_reason", default=True):
            p.quote(f"**{'Note' if accept else 'Reason'}:** {reason[:800]}")
        p.text("Congratulations and welcome to the team!" if accept
               else f"Better luck next time — you can apply again in {int(cfg('applications', 'cooldown_hours', default=48))} hours.")
        view, files = p.build()
        try:
            await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(users=[user]))
        except discord.HTTPException:
            pass

    # ================================================================ commands
    @app_commands.command(name="apply", description="Start an application in your DMs")
    async def apply(self, interaction: discord.Interaction, form: str):
        await self.start(interaction, form)

    @apply.autocomplete("form")
    async def _apply_forms(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f["name"], value=k) for k, f in forms().items() if current.lower() in f["name"].lower()][:25]

    @apps.command(name="toggle", description="Open or close a form")
    @management_only()
    async def toggle(self, interaction: discord.Interaction, form: str):
        if form not in forms():
            return await ui.respond_text(interaction, "Unknown form", ", ".join(forms()), ok=False)
        closed = not await self.bot.db.get(f"app:closed:{form}", False)
        await self.bot.db.set(f"app:closed:{form}", closed)
        await self.bot.refresh_panel("applications")
        await ui.respond_text(interaction, "Form closed" if closed else "Form opened", forms()[form]["name"], ok=True)

    @toggle.autocomplete("form")
    async def _forms(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f["name"], value=k) for k, f in forms().items() if current.lower() in f["name"].lower()][:25]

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
