"""Roleplay tools: roleplay ID cards, warrants, court cases, player businesses and the callsign registry."""
from __future__ import annotations

import asyncio
import json
import random
import re
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import images, ui
from ..bot import CSRPBot, staff_only
from ..settings import cfg
from ..util import parse_when
from .economy import NotEnough

BUSINESS_KINDS = ["Car Dealership", "Tow Company", "Mechanic Shop", "Restaurant", "Gas Station", "Security Company", "Taxi Company",
                  "Real Estate", "Convenience Store", "Clothing Store", "Gym", "News Station", "Other"]
VERDICTS = ["Guilty", "Not guilty", "Dismissed", "Plea deal"]


def money(n: int) -> str:
    return ui.money(n)


# ===================================================================== ID card form
class IDModal(discord.ui.Modal, title="Create your roleplay ID"):
    first = discord.ui.TextInput(label="First name (character)", max_length=20)
    last = discord.ui.TextInput(label="Last name (character)", max_length=20)
    dob = discord.ui.TextInput(label="Date of birth (MM/DD/YYYY)", max_length=10, placeholder="04/18/1996")
    height = discord.ui.TextInput(label="Height", max_length=8, placeholder="5'11\"")
    address = discord.ui.TextInput(label="Address (in game)", max_length=40, placeholder="1420 Sunset Blvd, Los Angeles")

    def __init__(self, cog: "RPTools", sex: str, license_class: str):
        super().__init__()
        self.cog, self.sex, self.license_class = cog, sex, license_class

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.save_id(interaction, self)


class RPTools(commands.Cog):
    # one /rp command with sub-groups: /rp id, /rp warrant, /rp court, /rp business, /rp callsign
    rp = app_commands.Group(name="rp", description="Roleplay tools: IDs, warrants, court, businesses, callsigns", guild_only=True)
    id_group = app_commands.Group(name="id", description="Roleplay ID cards", parent=rp)
    warrant = app_commands.Group(name="warrant", description="Arrest warrants", parent=rp)
    court = app_commands.Group(name="court", description="Court cases", parent=rp)
    business = app_commands.Group(name="business", description="Player-owned roleplay businesses", parent=rp)
    callsign = app_commands.Group(name="callsign", description="Callsign registry", parent=rp)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("court", self.on_court)
        bot.register_panel("businesses", "businesses", self.business_panel, "Business directory")

    # ---------------------------------------------------------------- permissions
    async def is_leo(self, member) -> bool:
        return await self.bot.has_role(member, "leo", "staff", "management", "high_rank", "senior_high_rank")

    async def is_judge(self, member) -> bool:
        return await self.bot.has_role(member, "judge", "management", "senior_high_rank")

    # ================================================================ ID cards
    async def render_id(self, member: discord.abc.User, row: dict) -> discord.File:
        try:
            avatar = await member.display_avatar.replace(size=256, format="png").read()
        except discord.HTTPException:
            avatar = None
        exp_year = int(time.strftime("%Y", time.gmtime(row["created"]))) + 4
        data = {**row, "issued": time.strftime("%m/%d/%Y", time.gmtime(row["created"])),
                "exp": time.strftime(f"%m/%d/{exp_year}", time.gmtime(row["created"]))}
        buf = await asyncio.to_thread(images.id_card, data, avatar)
        return discord.File(buf, filename="id-card.png")

    @id_group.command(name="create", description="Create (or redo) your roleplay driver license")
    @app_commands.choices(sex=[app_commands.Choice(name=x, value=x) for x in ("M", "F", "X")],
                          license_class=[app_commands.Choice(name=f"Class {c}", value=c) for c in ("C", "M", "A", "B")])
    async def id_create(self, interaction: discord.Interaction, sex: Optional[app_commands.Choice[str]] = None,
                        license_class: Optional[app_commands.Choice[str]] = None):
        await interaction.response.send_modal(IDModal(self, sex.value if sex else "-", license_class.value if license_class else "C"))

    async def save_id(self, interaction: discord.Interaction, m: IDModal) -> None:
        dob = str(m.dob.value).strip()
        if not re.fullmatch(r"\d{1,2}/\d{1,2}/\d{4}", dob):
            return await ui.respond_text(interaction, "Date of birth", "Use MM/DD/YYYY, like 04/18/1996.", ok=False)
        old = await self.bot.db.one("SELECT number FROM id_cards WHERE user_id = ?", (interaction.user.id,))
        number = old["number"] if old else "D" + "".join(random.choices("0123456789", k=7))
        row = {"user_id": interaction.user.id, "first": str(m.first.value).strip(), "last": str(m.last.value).strip(), "dob": dob,
               "sex": m.sex, "height": str(m.height.value).strip(), "address": str(m.address.value).strip(),
               "license": m.license_class, "number": number, "created": time.time()}
        await self.bot.db.execute("INSERT OR REPLACE INTO id_cards(user_id, first, last, dob, sex, height, address, license, number, created) "
                                  "VALUES(?,?,?,?,?,?,?,?,?,?)", tuple(row.values()))
        await interaction.response.defer(ephemeral=True, thinking=True)
        p = ui.card(f"{ui.e('people')} ID created", banner="id_card", ok=True)
        p.image(await self.render_id(interaction.user, row))
        p.text("-# Show it to officers with `/rp id show`.")
        await ui.respond(interaction, p)

    @id_group.command(name="show", description="Show your ID (or look at someone's)")
    async def id_show(self, interaction: discord.Interaction, member: Optional[discord.Member] = None, public: bool = True):
        target = member or interaction.user
        row = await self.bot.db.one("SELECT * FROM id_cards WHERE user_id = ?", (target.id,))
        if not row:
            return await ui.respond_text(interaction, "No ID", f"{target.mention} hasn't made an ID yet (`/rp id create`).", ok=False)
        await interaction.response.defer(ephemeral=not public, thinking=True)
        warrants = await self.bot.db.all("SELECT id FROM warrants WHERE status = 'active' AND (lower(suspect) = lower(?) OR lower(suspect) = lower(?))",
                                         (f"{row['first']} {row['last']}", target.display_name))
        p = ui.Panel(None, footer=False, accent_color=ui.banner_color("id_card"))
        p.image(await self.render_id(target, row))
        if warrants and member is not None and await self.is_leo(interaction.user):
            p.text(f"{ui.e('siren')} **Active warrant(s):** " + ", ".join(f"#{w['id']}" for w in warrants))
        await ui.respond(interaction, p, ephemeral=not public)

    @id_group.command(name="lookup", description="Search IDs by character name (officers)")
    async def id_lookup(self, interaction: discord.Interaction, name: str):
        if not await self.is_leo(interaction.user):
            return await ui.respond_text(interaction, "Officers only", ok=False)
        rows = await self.bot.db.all("SELECT * FROM id_cards WHERE lower(first || ' ' || last) LIKE lower(?) LIMIT 10", (f"%{name}%",))
        lines = [f"**{r['first']} {r['last']}** · DL `{r['number']}` · DOB {r['dob']} · <@{r['user_id']}>" for r in rows]
        await ui.respond(interaction, ui.card("ID lookup", "\n".join(lines) or "No match.", banner="id_card"))

    # ================================================================ warrants
    async def warrant_post(self, w: dict, title: str, color: int) -> None:
        ch = await self.bot.channel("warrants") or await self.bot.channel("dispatch_board")
        if ch is None:
            return
        p = ui.Panel("warrant", accent_color=color)
        p.text(f"### {ui.e('gavel')} {title} · Warrant #{w['id']}\n**Suspect:** {w['suspect']}\n**Charges:** {w['charges']}"
               + (f"\n**Details:** {w['details']}" if w.get("details") else "") + f"\n**Issued by:** <@{w['issued_by']}> · <t:{int(w['at'])}:R>")
        view, files = p.build()
        try:
            await ch.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    @warrant.command(name="issue", description="Issue an arrest warrant (officers)")
    async def w_issue(self, interaction: discord.Interaction, suspect: str, charges: str, details: Optional[str] = None):
        if not await self.is_leo(interaction.user):
            return await ui.respond_text(interaction, "Officers only", ok=False)
        wid = await self.bot.db.execute("INSERT INTO warrants(suspect, charges, details, issued_by, at) VALUES(?,?,?,?,?)",
                                        (suspect[:60], charges[:300], (details or "")[:500], interaction.user.id, time.time()))
        w = await self.bot.db.one("SELECT * FROM warrants WHERE id = ?", (wid,))
        await self.warrant_post(w, "Arrest warrant issued", 0xED4245)
        await ui.respond_text(interaction, "Warrant issued", f"#{wid} for **{suspect}**.", ok=True)

    @warrant.command(name="check", description="Check a name for active warrants")
    async def w_check(self, interaction: discord.Interaction, name: str):
        rows = await self.bot.db.all("SELECT * FROM warrants WHERE status = 'active' AND lower(suspect) LIKE lower(?) ORDER BY id DESC",
                                     (f"%{name}%",))
        lines = [f"`#{r['id']}` **{r['suspect']}** — {r['charges']} (<t:{int(r['at'])}:R>)" for r in rows[:15]]
        await ui.respond(interaction, ui.card(f"Warrants — {name}", "\n".join(lines) or "No active warrants.", banner="warrant"))

    @warrant.command(name="list", description="All active warrants")
    async def w_list(self, interaction: discord.Interaction):
        rows = await self.bot.db.all("SELECT * FROM warrants WHERE status = 'active' ORDER BY id DESC LIMIT 20")
        await ui.respond(interaction, ui.card("Active warrants", "\n".join(
            f"`#{r['id']}` **{r['suspect']}** — {r['charges']}" for r in rows) or "None.", banner="warrant"))

    @warrant.command(name="serve", description="Mark a warrant as served (suspect arrested)")
    async def w_serve(self, interaction: discord.Interaction, warrant_id: int):
        await self._close_warrant(interaction, warrant_id, "served")

    @warrant.command(name="cancel", description="Cancel a warrant")
    async def w_cancel(self, interaction: discord.Interaction, warrant_id: int):
        await self._close_warrant(interaction, warrant_id, "cancelled")

    async def _close_warrant(self, interaction, wid: int, status: str) -> None:
        if not await self.is_leo(interaction.user):
            return await ui.respond_text(interaction, "Officers only", ok=False)
        w = await self.bot.db.one("SELECT * FROM warrants WHERE id = ?", (wid,))
        if not w or w["status"] != "active":
            return await ui.respond_text(interaction, "Not active", ok=False)
        await self.bot.db.execute("UPDATE warrants SET status = ?, closed_by = ?, closed_at = ? WHERE id = ?",
                                  (status, interaction.user.id, time.time(), wid))
        await self.warrant_post(w, f"Warrant {status}", 0x3BA55D if status == "served" else 0x99AAB5)
        await ui.respond_text(interaction, f"Warrant {status}", f"#{wid}", ok=True)

    # ================================================================ court
    async def case_panel(self, c: dict) -> ui.Panel:
        status = {"open": ("offair", "Waiting for a judge"), "assigned": ("idle", "Judge assigned"), "closed": ("offline", "Closed")}
        st = status.get(c["status"], ("offair", c["status"]))
        p = ui.Panel("court", accent_color=0x9B59B6)
        p.title(f"{ui.e('gavel')} The People v. {c['defendant']} — Case #{c['id']}", 3)
        p.text(f"{ui.e(st[0])} **{st[1]}**")
        p.quote(f"**Charges:** {c['charges']}\n**Filed by:** <@{c['filed_by']}>"
                + (f"\n**Defendant:** <@{c['defendant_id']}>" if c.get("defendant_id") else "")
                + (f"\n**Judge:** <@{c['judge_id']}>" if c.get("judge_id") else "")
                + (f"\n**Hearing:** <t:{int(c['hearing'])}:F> (<t:{int(c['hearing'])}:R>)" if c.get("hearing") else ""))
        if c["status"] == "closed":
            p.text(f"**Verdict:** {c['verdict']}" + (f"\n**Sentence:** {c['sentence']}" if c.get("sentence") else ""))
        elif not c.get("judge_id"):
            p.buttons(ui.button("Take this case", ui.cid("court", "take", c["id"]), style=discord.ButtonStyle.primary, emoji="csrp:gavel"))
        return p

    async def refresh_case(self, c: dict) -> None:
        ch = await self.bot.channel("court")
        if ch and c.get("message_id"):
            view, files = (await self.case_panel(c)).build()
            try:
                await ch.get_partial_message(int(c["message_id"])).edit(view=view, attachments=files)
            except discord.HTTPException:
                pass

    @court.command(name="file", description="File a court case against someone (officers)")
    async def c_file(self, interaction: discord.Interaction, defendant: str, charges: str, defendant_member: Optional[discord.Member] = None):
        if not await self.is_leo(interaction.user):
            return await ui.respond_text(interaction, "Officers only", "Only law enforcement and staff can file cases.", ok=False)
        ch = await self.bot.channel("court")
        if ch is None:
            return await ui.respond_text(interaction, "No court channel", "Set it with `/setup channel court`.", ok=False)
        cid = await self.bot.db.execute("INSERT INTO court_cases(defendant, defendant_id, charges, filed_by, created) VALUES(?,?,?,?,?)",
                                        (defendant[:60], defendant_member.id if defendant_member else None, charges[:400],
                                         interaction.user.id, time.time()))
        c = await self.bot.db.one("SELECT * FROM court_cases WHERE id = ?", (cid,))
        role = await self.bot.role("judge")
        view, files = (await self.case_panel(c)).build()
        if role:
            await ch.send(f"{role.mention} new case", allowed_mentions=discord.AllowedMentions(roles=True), delete_after=3600)
        msg = await ch.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        await self.bot.db.execute("UPDATE court_cases SET message_id = ? WHERE id = ?", (msg.id, cid))
        if defendant_member:
            try:
                await defendant_member.send(f"⚖️ A court case (#{cid}) was filed against your character **{defendant}** in **{ui.brand()}**: {charges}")
            except discord.HTTPException:
                pass
        await ui.respond_text(interaction, "Case filed", msg.jump_url, ok=True)

    async def on_court(self, interaction: discord.Interaction, args: list[str]) -> None:
        if len(args) < 2 or args[0] != "take" or not args[1].isdigit():
            return
        if not await self.is_judge(interaction.user):
            return await ui.respond_text(interaction, "Judges only", "You need the judge role.", ok=False)
        c = await self.bot.db.one("SELECT * FROM court_cases WHERE id = ?", (int(args[1]),))
        if not c or c["judge_id"]:
            return await ui.respond_text(interaction, "Already taken", ok=False)
        await self.bot.db.execute("UPDATE court_cases SET judge_id = ?, status = 'assigned' WHERE id = ?", (interaction.user.id, c["id"]))
        c.update(judge_id=interaction.user.id, status="assigned")
        await self.refresh_case(c)
        await ui.respond_text(interaction, "Case assigned", f"You're the judge on case #{c['id']}. Set a hearing with `/rp court hearing`.", ok=True)

    @court.command(name="hearing", description="Set the hearing time for a case (judges)")
    async def c_hearing(self, interaction: discord.Interaction, case_id: int, when: str):
        if not await self.is_judge(interaction.user):
            return await ui.respond_text(interaction, "Judges only", ok=False)
        ts = parse_when(when, time.time(), float(cfg("events", "utc_offset_hours", default=-8)))
        c = await self.bot.db.one("SELECT * FROM court_cases WHERE id = ?", (case_id,))
        if not c or ts is None:
            return await ui.respond_text(interaction, "Check the case number and time", ok=False)
        await self.bot.db.execute("UPDATE court_cases SET hearing = ?, judge_id = COALESCE(judge_id, ?), status = 'assigned' WHERE id = ?",
                                  (ts, interaction.user.id, case_id))
        c.update(hearing=ts, judge_id=c["judge_id"] or interaction.user.id, status="assigned")
        await self.refresh_case(c)
        await ui.respond_text(interaction, "Hearing set", f"<t:{int(ts)}:F>", ok=True)

    @court.command(name="verdict", description="Close a case with a verdict (judges)")
    @app_commands.choices(verdict=[app_commands.Choice(name=v, value=v) for v in VERDICTS])
    async def c_verdict(self, interaction: discord.Interaction, case_id: int, verdict: app_commands.Choice[str],
                        sentence: Optional[str] = None):
        if not await self.is_judge(interaction.user):
            return await ui.respond_text(interaction, "Judges only", ok=False)
        c = await self.bot.db.one("SELECT * FROM court_cases WHERE id = ?", (case_id,))
        if not c or c["status"] == "closed":
            return await ui.respond_text(interaction, "Not an open case", ok=False)
        await self.bot.db.execute("UPDATE court_cases SET status = 'closed', verdict = ?, sentence = ?, closed = ?, judge_id = "
                                  "COALESCE(judge_id, ?) WHERE id = ?", (verdict.value, sentence or "", time.time(), interaction.user.id, case_id))
        c.update(status="closed", verdict=verdict.value, sentence=sentence or "", judge_id=c["judge_id"] or interaction.user.id)
        if verdict.value in ("Guilty", "Plea deal"):
            await self.bot.db.execute("INSERT INTO records(kind, player, details, amount, officer_id, at) VALUES(?,?,?,?,?,?)",
                                      ("conviction", c["defendant"], f"Case #{case_id}: {c['charges']} — {sentence or verdict.value}",
                                       0, interaction.user.id, time.time()))
        await self.refresh_case(c)
        if c.get("defendant_id"):
            user = self.bot.get_user(c["defendant_id"])
            if user:
                try:
                    await user.send(f"⚖️ Case #{case_id} ({c['defendant']}): **{verdict.value}**" + (f" — {sentence}" if sentence else ""))
                except discord.HTTPException:
                    pass
        await ui.respond_text(interaction, "Verdict recorded", f"Case #{case_id}: {verdict.value}", ok=True)

    @court.command(name="list", description="Open court cases")
    async def c_list(self, interaction: discord.Interaction):
        rows = await self.bot.db.all("SELECT * FROM court_cases WHERE status != 'closed' ORDER BY id DESC LIMIT 15")
        await ui.respond(interaction, ui.card("Open court cases", "\n".join(
            f"`#{r['id']}` The People v. **{r['defendant']}** — {r['charges'][:80]}" + (f" · judge <@{r['judge_id']}>" if r["judge_id"] else "")
            for r in rows) or "No open cases.", banner="court"))

    # ================================================================ businesses
    @property
    def econ(self):
        return self.bot.get_cog("Economy")

    async def my_business(self, uid: int) -> Optional[dict]:
        return await self.bot.db.one("SELECT * FROM businesses WHERE owner_id = ?", (uid,))

    @staticmethod
    def income(b: dict) -> int:
        staff = len(json.loads(b.get("employees") or "[]"))
        base = int(cfg("businesses", "daily_income", default=1200))
        return int(base * (1 + 0.5 * (b["level"] - 1)) + staff * int(cfg("businesses", "per_employee", default=250)))

    @staticmethod
    def upgrade_cost(level: int) -> int:
        return int(cfg("businesses", "upgrade_cost", default=15000)) * level

    async def business_panel(self) -> ui.Panel:
        rows = await self.bot.db.all("SELECT * FROM businesses ORDER BY level DESC, earned DESC LIMIT 30")
        p = ui.Panel("business")
        p.title(f"{ui.e('money')} Business Directory", 2)
        p.quote(f"Player-owned businesses in **{ui.brand()}**. Open your own with `/rp business open` "
                f"({money(int(cfg('businesses', 'open_cost', default=25000)))}), hire friends and collect income every day.")
        lines = [f"**{r['name']}** · {r['kind']} · Lv {r['level']} · owner <@{r['owner_id']}>"
                 + (f" · {len(json.loads(r['employees'] or '[]'))} staff" if json.loads(r["employees"] or "[]") else "") for r in rows]
        p.text("\n".join(lines) or "-# No businesses yet. Be the first!")
        p.text(f"-# Updated <t:{int(time.time())}:R>")
        return p

    @business.command(name="open", description="Open your own roleplay business (costs in-game money)")
    @app_commands.choices(kind=[app_commands.Choice(name=k, value=k) for k in BUSINESS_KINDS])
    async def b_open(self, interaction: discord.Interaction, name: app_commands.Range[str, 3, 40], kind: app_commands.Choice[str],
                     description: Optional[app_commands.Range[str, 0, 200]] = None):
        if await self.my_business(interaction.user.id):
            return await ui.respond_text(interaction, "You already own one", "Close it first with `/rp business close`.", ok=False)
        if await self.bot.db.one("SELECT id FROM businesses WHERE lower(name) = lower(?)", (name,)):
            return await ui.respond_text(interaction, "Name taken", "Pick another business name.", ok=False)
        cost = int(cfg("businesses", "open_cost", default=25000))
        if self.econ is None:
            return await ui.respond_text(interaction, "Economy is off", ok=False)
        try:
            await self.econ.change(interaction.user.id, wallet=-cost)
        except NotEnough:
            return await ui.respond_text(interaction, "Not enough money", f"Opening a business costs {money(cost)} (in your wallet).", ok=False)
        bid = await self.bot.db.execute("INSERT INTO businesses(owner_id, name, kind, description, created, last_payout) VALUES(?,?,?,?,?,?)",
                                        (interaction.user.id, name, kind.value, description or "", time.time(), time.time()))
        role = await self.bot.role("business_owner")
        if role and isinstance(interaction.user, discord.Member):
            try:
                await interaction.user.add_roles(role, reason="Opened a business")
            except discord.Forbidden:
                pass
        await self.bot.refresh_panel("businesses")
        b = await self.bot.db.one("SELECT * FROM businesses WHERE id = ?", (bid,))
        await ui.respond(interaction, ui.card(f"{ui.e('money')} {name} is open!", banner="business", ok=True, lines=[
            f"**Type:** {kind.value}", f"**Paid:** {money(cost)}", f"**Income:** {money(self.income(b))} per day (`/rp business collect`)",
            "Hire people with `/rp business hire` and upgrade with `/rp business upgrade` to earn more."]), ephemeral=False)

    @business.command(name="collect", description="Collect your business income (once a day)")
    async def b_collect(self, interaction: discord.Interaction):
        b = await self.my_business(interaction.user.id)
        if not b:
            return await ui.respond_text(interaction, "No business", "Open one with `/rp business open`.", ok=False)
        wait = 86400 - (time.time() - (b["last_payout"] or 0))
        if wait > 0:
            return await ui.respond_text(interaction, "Not yet", f"You can collect again <t:{int(time.time() + wait)}:R>.", ok=False)
        days = min(3, int((time.time() - (b["last_payout"] or 0)) // 86400)) or 1     # up to 3 days stack
        amount = self.income(b) * days
        new = await self.econ.change(interaction.user.id, wallet=amount)
        await self.bot.db.execute("UPDATE businesses SET last_payout = ?, earned = earned + ? WHERE id = ?", (time.time(), amount, b["id"]))
        for emp in json.loads(b["employees"] or "[]"):         # employees get a small wage
            try:
                await self.econ.change(int(emp), wallet=int(cfg("businesses", "employee_wage", default=200)) * days)
            except NotEnough:
                pass
        await ui.respond(interaction, ui.card(f"{ui.e('money')} {b['name']} income", banner="business", ok=True, lines=[
            f"**Collected:** {money(amount)} ({days} day{'s' if days != 1 else ''})", f"**Wallet:** {money(new['wallet'])}",
            f"**Employees paid:** {len(json.loads(b['employees'] or '[]'))}"]))

    @business.command(name="upgrade", description="Upgrade your business for more income")
    async def b_upgrade(self, interaction: discord.Interaction):
        b = await self.my_business(interaction.user.id)
        if not b:
            return await ui.respond_text(interaction, "No business", ok=False)
        if b["level"] >= int(cfg("businesses", "max_level", default=5)):
            return await ui.respond_text(interaction, "Max level", "Your business is fully upgraded!", ok=False)
        cost = self.upgrade_cost(b["level"])
        try:
            await self.econ.change(interaction.user.id, wallet=-cost)
        except NotEnough:
            return await ui.respond_text(interaction, "Not enough money", f"Level {b['level'] + 1} costs {money(cost)}.", ok=False)
        await self.bot.db.execute("UPDATE businesses SET level = level + 1 WHERE id = ?", (b["id"],))
        b["level"] += 1
        await self.bot.refresh_panel("businesses")
        await ui.respond_text(interaction, f"Upgraded to level {b['level']}", f"New income: {money(self.income(b))} per day.", ok=True)

    @business.command(name="hire", description="Hire someone at your business")
    async def b_hire(self, interaction: discord.Interaction, member: discord.Member):
        b = await self.my_business(interaction.user.id)
        if not b or member.bot or member.id == interaction.user.id:
            return await ui.respond_text(interaction, "Can't hire them", ok=False)
        emps = json.loads(b["employees"] or "[]")
        if member.id in emps:
            return await ui.respond_text(interaction, "Already hired", ok=False)
        if len(emps) >= int(cfg("businesses", "max_employees", default=5)) + b["level"] - 1:
            return await ui.respond_text(interaction, "Business is full", "Upgrade to hire more people.", ok=False)
        emps.append(member.id)
        await self.bot.db.execute("UPDATE businesses SET employees = ? WHERE id = ?", (json.dumps(emps), b["id"]))
        await ui.respond_text(interaction, "Hired", f"{member.mention} now works at **{b['name']}**.", ok=True)

    @business.command(name="fire", description="Remove an employee")
    async def b_fire(self, interaction: discord.Interaction, member: discord.Member):
        b = await self.my_business(interaction.user.id)
        if not b:
            return await ui.respond_text(interaction, "No business", ok=False)
        emps = [e for e in json.loads(b["employees"] or "[]") if e != member.id]
        await self.bot.db.execute("UPDATE businesses SET employees = ? WHERE id = ?", (json.dumps(emps), b["id"]))
        await ui.respond_text(interaction, "Removed", f"{member.mention} no longer works at **{b['name']}**.", ok=True)

    @business.command(name="info", description="Look at a business")
    async def b_info(self, interaction: discord.Interaction, owner: Optional[discord.Member] = None):
        b = await self.my_business((owner or interaction.user).id)
        if not b:
            return await ui.respond_text(interaction, "No business", "They don't own a business.", ok=False)
        emps = json.loads(b["employees"] or "[]")
        await ui.respond(interaction, ui.card(f"{ui.e('money')} {b['name']}", banner="business", lines=[
            f"**Type:** {b['kind']} · **Level:** {b['level']}", f"**Owner:** <@{b['owner_id']}>",
            f"**Employees:** {' '.join(f'<@{e}>' for e in emps) or 'none'}", f"**Income:** {money(self.income(b))} per day",
            f"**Earned so far:** {money(b['earned'])}", f"**Opened:** <t:{int(b['created'])}:D>"]
            + ([f"> {b['description']}"] if b["description"] else [])))

    @business.command(name="close", description="Close your business (you get 25% of the opening cost back)")
    async def b_close(self, interaction: discord.Interaction):
        b = await self.my_business(interaction.user.id)
        if not b:
            return await ui.respond_text(interaction, "No business", ok=False)
        refund = int(cfg("businesses", "open_cost", default=25000)) // 4
        await self.bot.db.execute("DELETE FROM businesses WHERE id = ?", (b["id"],))
        await self.econ.change(interaction.user.id, wallet=refund)
        role = await self.bot.role("business_owner")
        if role and isinstance(interaction.user, discord.Member) and role in interaction.user.roles:
            try:
                await interaction.user.remove_roles(role, reason="Closed their business")
            except discord.Forbidden:
                pass
        await self.bot.refresh_panel("businesses")
        await ui.respond_text(interaction, "Business closed", f"**{b['name']}** closed. You got {money(refund)} back.", ok=True)

    @business.command(name="remove", description="Remove a business (staff)")
    @staff_only()
    async def b_remove(self, interaction: discord.Interaction, owner: discord.Member):
        await self.bot.db.execute("DELETE FROM businesses WHERE owner_id = ?", (owner.id,))
        await self.bot.refresh_panel("businesses")
        await ui.respond_text(interaction, "Removed", f"{owner.mention}'s business was removed.", ok=True)

    # ================================================================ callsigns
    @staticmethod
    def callsign_ok(cs: str) -> bool:
        pattern = str(cfg("callsigns", "pattern", default=r"^[A-Z0-9]{1,4}(-[A-Z0-9]{1,4})?$"))
        return bool(re.fullmatch(pattern, cs))

    async def set_nick(self, member: discord.Member, cs: Optional[str]) -> bool:
        base = re.sub(r"^\s*[A-Z0-9\-]{1,10}\s*\|\s*", "", member.display_name)
        nick = f"{cs} | {base}"[:32] if cs else base[:32]
        try:
            await member.edit(nick=nick, reason="Callsign registry")
            return True
        except discord.HTTPException:
            return False

    @callsign.command(name="request", description="Claim a callsign (sets your nickname)")
    @app_commands.choices(department=[app_commands.Choice(name=d.get("short") or d["key"].upper(), value=d["key"])
                                      for d in cfg("departments", default=[]) if d.get("key")][:25])
    async def cs_request(self, interaction: discord.Interaction, callsign: app_commands.Range[str, 1, 9],
                         department: app_commands.Choice[str]):
        cs = callsign.strip().upper()
        if not self.callsign_ok(cs):
            return await ui.respond_text(interaction, "Invalid callsign", "Use letters/numbers like `1L-24`, `84-12` or `CT-14`.", ok=False)
        taken = await self.bot.db.one("SELECT * FROM callsigns WHERE callsign = ?", (cs,))
        if taken and taken["user_id"] != interaction.user.id:
            return await ui.respond_text(interaction, "Taken", f"`{cs}` belongs to <@{taken['user_id']}>. Pick another one.", ok=False)
        await self.bot.db.execute("DELETE FROM callsigns WHERE user_id = ?", (interaction.user.id,))
        await self.bot.db.execute("INSERT OR REPLACE INTO callsigns(callsign, user_id, department, at) VALUES(?,?,?,?)",
                                  (cs, interaction.user.id, department.value, time.time()))
        nick = await self.set_nick(interaction.user, cs) if isinstance(interaction.user, discord.Member) else False
        await ui.respond_text(interaction, "Callsign registered", f"`{cs}` ({department.name}) is yours."
                              + ("" if nick else "\n-# I couldn't change your nickname — add the callsign yourself."), ok=True)

    @callsign.command(name="release", description="Give up your callsign")
    async def cs_release(self, interaction: discord.Interaction):
        await self.bot.db.execute("DELETE FROM callsigns WHERE user_id = ?", (interaction.user.id,))
        if isinstance(interaction.user, discord.Member):
            await self.set_nick(interaction.user, None)
        await ui.respond_text(interaction, "Released", "Your callsign is free again.", ok=True)

    @callsign.command(name="lookup", description="Who has a callsign")
    async def cs_lookup(self, interaction: discord.Interaction, callsign: str):
        row = await self.bot.db.one("SELECT * FROM callsigns WHERE callsign = ?", (callsign.strip().upper(),))
        await ui.respond_text(interaction, f"Callsign {callsign.upper()}",
                              f"<@{row['user_id']}> · {row['department'].upper()}" if row else "Free — claim it with `/rp callsign request`.")

    @callsign.command(name="list", description="All registered callsigns")
    async def cs_list(self, interaction: discord.Interaction, department: Optional[str] = None):
        if department:
            rows = await self.bot.db.all("SELECT * FROM callsigns WHERE lower(department) = lower(?) ORDER BY callsign", (department,))
        else:
            rows = await self.bot.db.all("SELECT * FROM callsigns ORDER BY department, callsign")
        await ui.respond(interaction, ui.card("Callsign registry", "\n".join(
            f"`{r['callsign']}` {r['department'].upper()} · <@{r['user_id']}>" for r in rows[:60]) or "No callsigns yet.", banner="callsign"))

    @callsign.command(name="assign", description="Give someone a callsign (staff)")
    @staff_only()
    async def cs_assign(self, interaction: discord.Interaction, member: discord.Member, callsign: str, department: str):
        cs = callsign.strip().upper()
        await self.bot.db.execute("DELETE FROM callsigns WHERE user_id = ? OR callsign = ?", (member.id, cs))
        await self.bot.db.execute("INSERT INTO callsigns(callsign, user_id, department, at) VALUES(?,?,?,?)",
                                  (cs, member.id, department.lower(), time.time()))
        await self.set_nick(member, cs)
        await ui.respond_text(interaction, "Assigned", f"{member.mention} is `{cs}`.", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(RPTools(bot))
