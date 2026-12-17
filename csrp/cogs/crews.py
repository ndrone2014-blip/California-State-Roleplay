"""Crews & heists (prefix commands).

-crew create <name> starts a crew (costs [crews] create_cost). The owner invites members, there is a shared crew bank,
and crews run heists together: -heist <store|jewelry|bank|casino> opens a 60-second lobby with a Join button for crew
members. Enough members + the right gear (from -store gear) = a chance at a big payout, split between everyone.
"""
from __future__ import annotations

import asyncio
import random
import re
import secrets
import time
from typing import Optional

import discord
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg
from ..util import parse_amount

# target -> settings
HEISTS = {
    "store": dict(name="Convenience Store", emoji="🏪", min=2, gear=["lockpick"], pay=(8_000, 16_000), chance=0.70, energy=20),
    "jewelry": dict(name="Rodeo Drive Jewelry Store", emoji="💍", min=3, gear=["drill"], pay=(25_000, 45_000), chance=0.55, energy=30),
    "bank": dict(name="Downtown LA Bank", emoji="🏦", min=4, gear=["drill", "hacking_kit"], pay=(60_000, 120_000), chance=0.45, energy=40),
    "casino": dict(name="Hollywood Park Casino", emoji="🎰", min=5, gear=["hacking_kit", "car"], pay=(120_000, 220_000), chance=0.35,
                   energy=45),
}
LOBBY_SECONDS = 60


class Crews(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.lobbies: dict[str, dict] = {}
        bot.route("crew", self.on_component)

    @property
    def life(self):
        return self.bot.get_cog("Life")

    @property
    def eco(self):
        return self.bot.get_cog("Economy")

    async def my_crew(self, uid: int) -> Optional[dict]:
        return await self.bot.db.one("SELECT c.* FROM crew_members m JOIN crews c ON c.id = m.crew_id WHERE m.user_id = ?", (uid,))

    async def members(self, crew_id: int) -> list[int]:
        return [r["user_id"] for r in await self.bot.db.all("SELECT user_id FROM crew_members WHERE crew_id = ? ORDER BY joined_at",
                                                              (crew_id,))]

    async def say(self, ctx: commands.Context, title: str, body: str = "", *, ok: Optional[bool] = None, lines=(),
                  banner: Optional[str] = None) -> None:
        view, files = ui.card(title, body, ok=ok, lines=lines, banner=banner, footer=bool(banner)).build(timeout=300)
        await ctx.reply(view=view, files=files, mention_author=False, allowed_mentions=discord.AllowedMentions.none())

    # ================================================================ crew commands
    @commands.group(name="crew", aliases=["gang", "crews"], invoke_without_command=True, description="Your crew")
    async def crew(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        member = member or ctx.author
        c = await self.my_crew(member.id)
        if not c:
            return await self.say(ctx, "🏴 No crew", f"{'You are' if member == ctx.author else member.display_name + ' is'} not in a crew. "
                                  f"Start one with `-crew create <name>` ({ui.money(cfg('crews', 'create_cost', default=25000))}) "
                                  "or ask a crew owner to `-crew invite` you.")
        ids = await self.members(c["id"])
        p = ui.Panel("crews")
        p.title(f"🏴 [{c['tag']}] {c['name']}", 2)
        p.quote(f"**Owner:** <@{c['owner_id']}>\n**Crew bank:** {ui.money(c['bank'])}\n"
                f"**Heists:** {c['wins']} won / {c['heists']} total\n**Members ({len(ids)}/{cfg('crews', 'max_members', default=12)}):** "
                + ", ".join(f"<@{i}>" for i in ids))
        p.text("-# `-heist <store|jewelry|bank|casino>` · `-crew deposit <amount>` · `-crew invite @member` · `-crew top`")
        view, files = p.build(timeout=300)
        await ctx.reply(view=view, files=files, mention_author=False, allowed_mentions=discord.AllowedMentions.none())

    @crew.command(name="create", aliases=["start", "new"])
    async def create(self, ctx: commands.Context, *, name: str = ""):
        name = re.sub(r"[^\w '\-]", "", name).strip()[:32]
        if len(name) < 3:
            return await self.say(ctx, "Pick a name", "`-crew create <name>` — 3 to 32 letters.", ok=False)
        if await self.my_crew(ctx.author.id):
            return await self.say(ctx, "Already in a crew", "Leave your crew first with `-crew leave`.", ok=False)
        if await self.bot.db.one("SELECT 1 FROM crews WHERE name = ?", (name,)):
            return await self.say(ctx, "Name taken", "Another crew already uses that name.", ok=False)
        cost = int(cfg("crews", "create_cost", default=25000))
        if await self.life.trade(ctx.author.id, money=-cost) is None:
            return await self.say(ctx, "Not enough money", f"Starting a crew costs {ui.money(cost)} from your wallet.", ok=False)
        tag = "".join(w[0] for w in name.split()[:4]).upper() if len(name.split()) > 1 else name[:4].upper()
        cid = await self.bot.db.execute("INSERT INTO crews(name, tag, owner_id, created_at) VALUES(?,?,?,?)",
                                        (name, tag, ctx.author.id, time.time()))
        await self.bot.db.execute("INSERT INTO crew_members(user_id, crew_id, joined_at) VALUES(?,?,?)", (ctx.author.id, cid, time.time()))
        await self.say(ctx, f"🏴 [{tag}] {name} is born!", "Invite people with `-crew invite @member`, then run heists together.",
                       ok=True, banner="crews")
        await self.life.track(ctx, "crew")

    @crew.command(name="invite")
    async def invite(self, ctx: commands.Context, member: discord.Member):
        c = await self.my_crew(ctx.author.id)
        if not c or c["owner_id"] != ctx.author.id:
            return await self.say(ctx, "Owner only", "Only the crew owner can invite people.", ok=False)
        if member.bot or await self.my_crew(member.id):
            return await self.say(ctx, "Can't invite", f"{member.display_name} is already in a crew.", ok=False)
        if len(await self.members(c["id"])) >= int(cfg("crews", "max_members", default=12)):
            return await self.say(ctx, "Crew is full", ok=False)
        await self.bot.db.set(f"crewinv:{member.id}", {"crew": c["id"], "at": time.time()})
        await ctx.reply(f"📨 {member.mention}, you've been invited to **[{c['tag']}] {c['name']}**! "
                        f"Type `-crew join {c['name']}` within 24 hours to accept.", mention_author=False,
                        allowed_mentions=discord.AllowedMentions(users=True))

    @crew.command(name="join", aliases=["accept"])
    async def join(self, ctx: commands.Context, *, name: str = ""):
        inv = await self.bot.db.get(f"crewinv:{ctx.author.id}")
        if not inv or time.time() - inv["at"] > 86400:
            return await self.say(ctx, "No invite", "Ask a crew owner to `-crew invite` you.", ok=False)
        c = await self.bot.db.one("SELECT * FROM crews WHERE id = ?", (inv["crew"],))
        if not c or (name and name.lower() != c["name"].lower()):
            return await self.say(ctx, "No invite for that crew", f"You were invited to **{c['name'] if c else 'a crew that closed'}**.",
                                  ok=False)
        if await self.my_crew(ctx.author.id):
            return await self.say(ctx, "Already in a crew", ok=False)
        await self.bot.db.execute("INSERT INTO crew_members(user_id, crew_id, joined_at) VALUES(?,?,?)", (ctx.author.id, c["id"], time.time()))
        await self.bot.db.delete(f"crewinv:{ctx.author.id}")
        await self.say(ctx, f"🏴 Welcome to [{c['tag']}] {c['name']}!", "Use `-crew` to see your crew.", ok=True)

    @crew.command(name="leave")
    async def leave(self, ctx: commands.Context):
        c = await self.my_crew(ctx.author.id)
        if not c:
            return await self.say(ctx, "Not in a crew", ok=False)
        await self.bot.db.execute("DELETE FROM crew_members WHERE user_id = ?", (ctx.author.id,))
        rest = await self.members(c["id"])
        if not rest:
            await self.bot.db.execute("DELETE FROM crews WHERE id = ?", (c["id"],))
            if c["bank"]:
                await self.life.trade(ctx.author.id, money=c["bank"])
            return await self.say(ctx, "Crew closed", f"You were the last member, so **{c['name']}** closed. The crew bank "
                                  f"({ui.money(c['bank'])}) went to you.")
        if c["owner_id"] == ctx.author.id:
            await self.bot.db.execute("UPDATE crews SET owner_id = ? WHERE id = ?", (rest[0], c["id"]))
            return await self.say(ctx, "You left", f"<@{rest[0]}> is the new owner of **{c['name']}**.")
        await self.say(ctx, "You left", f"You left **{c['name']}**.")

    @crew.command(name="kick", aliases=["remove"])
    async def kick(self, ctx: commands.Context, member: discord.Member):
        c = await self.my_crew(ctx.author.id)
        if not c or c["owner_id"] != ctx.author.id:
            return await self.say(ctx, "Owner only", ok=False)
        if member.id == ctx.author.id or member.id not in await self.members(c["id"]):
            return await self.say(ctx, "Not in your crew", ok=False)
        await self.bot.db.execute("DELETE FROM crew_members WHERE user_id = ?", (member.id,))
        await self.say(ctx, "Removed", f"{member.mention} was removed from **{c['name']}**.", ok=True)

    @crew.command(name="disband")
    async def disband(self, ctx: commands.Context):
        c = await self.my_crew(ctx.author.id)
        if not c or c["owner_id"] != ctx.author.id:
            return await self.say(ctx, "Owner only", ok=False)
        await self.bot.db.execute("DELETE FROM crew_members WHERE crew_id = ?", (c["id"],))
        await self.bot.db.execute("DELETE FROM crews WHERE id = ?", (c["id"],))
        if c["bank"]:
            await self.life.trade(ctx.author.id, money=c["bank"])
        await self.say(ctx, "Crew disbanded", f"**{c['name']}** is no more. The crew bank ({ui.money(c['bank'])}) went to you.")

    @crew.command(name="deposit", aliases=["dep"])
    async def deposit(self, ctx: commands.Context, amount: str):
        c = await self.my_crew(ctx.author.id)
        if not c:
            return await self.say(ctx, "Not in a crew", ok=False)
        acc = await self.eco.account(ctx.author.id)
        try:
            n = parse_amount(amount, acc["wallet"])
        except ValueError as e:
            return await self.say(ctx, "Invalid amount", str(e), ok=False)
        if n <= 0 or await self.life.trade(ctx.author.id, money=-n) is None:
            return await self.say(ctx, "Not enough money", f"You have {ui.money(acc['wallet'])} in your wallet.", ok=False)
        await self.bot.db.execute("UPDATE crews SET bank = bank + ? WHERE id = ?", (n, c["id"]))
        await self.say(ctx, "🏦 Deposited", f"You put {ui.money(n)} in the **{c['name']}** crew bank.", ok=True)

    @crew.command(name="withdraw", aliases=["with"])
    async def withdraw(self, ctx: commands.Context, amount: str):
        c = await self.my_crew(ctx.author.id)
        if not c or c["owner_id"] != ctx.author.id:
            return await self.say(ctx, "Owner only", "Only the crew owner can take money out.", ok=False)
        try:
            n = parse_amount(amount, c["bank"])
        except ValueError as e:
            return await self.say(ctx, "Invalid amount", str(e), ok=False)

        def work(conn):
            bank = conn.execute("SELECT bank FROM crews WHERE id = ?", (c["id"],)).fetchone()["bank"]
            if n <= 0 or n > bank:
                return False
            conn.execute("UPDATE crews SET bank = bank - ? WHERE id = ?", (n, c["id"]))
            return True
        if not await self.bot.db.transaction(work):
            return await self.say(ctx, "Not enough in the crew bank", f"It has {ui.money(c['bank'])}.", ok=False)
        await self.life.trade(ctx.author.id, money=n)
        await self.say(ctx, "🏦 Withdrawn", f"You took {ui.money(n)} from the crew bank.", ok=True)

    @crew.command(name="top", aliases=["leaderboard", "lb"])
    async def top(self, ctx: commands.Context):
        rows = await self.bot.db.all("SELECT c.*, (SELECT COUNT(*) FROM crew_members m WHERE m.crew_id = c.id) AS n FROM crews c "
                                     "ORDER BY wins DESC, bank DESC LIMIT 10")
        p = ui.Panel("crews")
        p.title("🏴 Top Crews", 2)
        p.text("\n".join(f"`{i + 1}.` **[{r['tag']}] {r['name']}** — {r['wins']} heists won · {ui.money(r['bank'])} · {r['n']} members"
                         for i, r in enumerate(rows)) or "No crews yet. Start one with `-crew create <name>`.")
        view, files = p.build(timeout=300)
        await ctx.reply(view=view, files=files, mention_author=False)

    # ================================================================ heists
    @commands.command(name="heist", aliases=["rob-bank"], description="Start a heist with your crew")
    async def heist(self, ctx: commands.Context, target: str = ""):
        target = target.lower().strip()
        if target not in HEISTS:
            p = ui.Panel("heist")
            p.title("🎭 Heists", 2)
            p.quote("Heists need a crew (`-crew`). The leader needs the gear, every member needs energy. "
                    "More people than the minimum = better odds.")
            p.text("\n".join(f"{h['emoji']} **{h['name']}** — `-heist {k}`\n-# {h['min']}+ crew members · gear: "
                             f"{', '.join(self.gear_name(g) for g in h['gear'])} · pays {ui.money(h['pay'][0])}–{ui.money(h['pay'][1])} · "
                             f"{int(h['chance'] * 100)}% base success" for k, h in HEISTS.items()))
            view, files = p.build(timeout=300)
            return await ctx.reply(view=view, files=files, mention_author=False)
        c = await self.my_crew(ctx.author.id)
        if not c:
            return await self.say(ctx, "You need a crew", "Start one with `-crew create <name>` or get invited.", ok=False)
        h = HEISTS[target]
        if any(lb["crew"] == c["id"] for lb in self.lobbies.values()):
            return await self.say(ctx, "Already planning one", "Your crew already has a heist lobby open.", ok=False)
        last = float(await self.bot.db.get(f"heist:last:{c['id']}", 0) or 0)
        cd = float(cfg("crews", "heist_cooldown_hours", default=2)) * 3600
        if time.time() - last < cd:
            return await self.say(ctx, "Lay low", f"The cops are still looking for your crew. Next heist <t:{int(last + cd)}:R>.", ok=False)
        items = await self.life.inv(ctx.author.id)
        missing = [g for g in h["gear"] if not self.has_gear(items, g)]
        if missing:
            return await self.say(ctx, "Missing gear", "You need: " + ", ".join(f"**{self.gear_name(g)}**" for g in missing)
                                  + " (`-store gear`).", ok=False)
        if len(await self.members(c["id"])) < h["min"]:
            return await self.say(ctx, "Not enough members", f"A {h['name']} heist needs {h['min']} crew members. Invite more!", ok=False)
        hid = secrets.token_hex(4)
        lobby = {"crew": c["id"], "target": target, "leader": ctx.author.id, "members": {ctx.author.id}, "ends": time.time() + LOBBY_SECONDS,
                 "channel": ctx.channel.id, "message": None}
        self.lobbies[hid] = lobby
        view, files = self.lobby_view(hid, c, with_files=True)
        msg = await ctx.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        lobby["message"] = msg.id
        asyncio.create_task(self.run_heist(hid, c, ctx))

    @staticmethod
    def has_gear(items: dict, g: str) -> bool:
        from .life import ITEMS
        if g == "car":
            return any(q > 0 and ITEMS[k].get("car") for k, q in items.items() if k in ITEMS)
        return bool(items.get(g))

    @staticmethod
    def gear_name(g: str) -> str:
        from .life import ITEMS
        return "a getaway car" if g == "car" else ITEMS[g]["name"]

    def lobby_view(self, hid: str, crew: dict, closed: bool = False, lb: Optional[dict] = None,
                   with_files: bool = False):
        lb = lb or self.lobbies.get(hid) or {}
        h = HEISTS[lb.get("target", "store")]
        p = ui.Panel("heist")
        p.title(f"{h['emoji']} [{crew['tag']}] is planning a heist: {h['name']}", 3)
        p.quote(f"**Crew members:** press **Join heist** before <t:{int(lb.get('ends', time.time()))}:T>.\n"
                f"**Needed:** {h['min']}+ people · {h['energy']} energy each\n"
                f"**In:** " + (", ".join(f"<@{u}>" for u in lb.get("members", [])) or "nobody yet"))
        if not closed:
            p.buttons(ui.button("Join heist", ui.cid("crew", "join", hid), style=discord.ButtonStyle.danger, emoji="csrp:siren"))
        view, files = p.build(timeout=None)
        return (view, files) if with_files else view

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        if len(args) < 2 or args[0] != "join":
            return await interaction.response.defer()
        lb = self.lobbies.get(args[1])
        if not lb or time.time() > lb["ends"]:
            return await ui.respond_text(interaction, "Too late", "This heist already started.", ok=False)
        c = await self.my_crew(interaction.user.id)
        if not c or c["id"] != lb["crew"]:
            return await ui.respond_text(interaction, "Crew only", "Only members of this crew can join.", ok=False)
        if interaction.user.id in lb["members"]:
            return await ui.respond_text(interaction, "You're in", "Wait for the timer.", ok=True)
        need = HEISTS[lb["target"]]["energy"]
        row = await self.life.life(interaction.user.id)
        if row["energy"] < need:
            return await ui.respond_text(interaction, "Too tired", f"You need {need} energy (you have {row['energy']}). Eat something!",
                                         ok=False)
        lb["members"].add(interaction.user.id)
        await interaction.response.edit_message(view=self.lobby_view(args[1], c))

    async def run_heist(self, hid: str, crew: dict, ctx: commands.Context) -> None:
        await asyncio.sleep(LOBBY_SECONDS)
        lb = self.lobbies.pop(hid, None)
        if not lb:
            return
        h = HEISTS[lb["target"]]
        channel = self.bot.get_channel(lb["channel"])
        try:
            if channel and lb["message"]:
                await channel.get_partial_message(lb["message"]).edit(view=self.lobby_view(hid, crew, closed=True, lb=lb))
        except discord.HTTPException:
            pass
        members = []
        for uid in lb["members"]:
            if await self.life.use_energy(uid, h["energy"]) is not None:
                members.append(uid)
        if len(members) < h["min"]:
            return await self.result(channel, crew, h, f"Only {len(members)} rested crew member(s) showed up — "
                                                       f"a {h['name']} needs {h['min']}. Heist called off.", None)
        used = {g: -1 for g in h["gear"] if g != "car"}
        if used and await self.life.trade(lb["leader"], items=used) is None:
            return await self.result(channel, crew, h, "The leader's gear went missing. Heist called off.", None)
        await self.bot.db.set(f"heist:last:{crew['id']}", time.time())
        chance = h["chance"] + 0.05 * (len(members) - h["min"])
        if await self.life.has(lb["leader"], "ski_mask"):
            chance += 0.05
        chance = min(0.9, chance)
        won = random.random() < chance
        await self.bot.db.execute("UPDATE crews SET heists = heists + 1, wins = wins + ? WHERE id = ?", (1 if won else 0, crew["id"]))
        if won:
            total = random.randint(*h["pay"])
            cut = int(total * 0.10)
            share = (total - cut) // len(members)
            await self.bot.db.execute("UPDATE crews SET bank = bank + ? WHERE id = ?", (cut, crew["id"]))
            for uid in members:
                await self.life.trade(uid, money=share)
                stats = await self.life.stat_add(uid, "heists_won", 1)
                await self.life.check_achievements(uid, stats)
            text = (f"{', '.join(f'<@{u}>' for u in members)} pulled it off! **{ui.money(total)}** taken — "
                    f"{ui.money(share)} each, {ui.money(cut)} to the crew bank. ({int(chance * 100)}% odds)")
        else:
            fines = []
            for uid in members:
                acc = await self.eco.account(uid)
                fine = min(5_000, int(acc["wallet"] * 0.10))
                if fine:
                    await self.life.trade(uid, money=-fine)
                fines.append(fine)
            text = (f"Busted! LAPD and CHP were waiting. Everyone paid a fine (up to {ui.money(max(fines or [0]))}) "
                    f"and the gear was seized. ({int(chance * 100)}% odds)")
        await self.result(channel, crew, h, text, won)

    async def result(self, channel, crew: dict, h: dict, text: str, won: Optional[bool]) -> None:
        title = f"{h['emoji']} {h['name']}: " + ("SUCCESS 💰" if won else "BUSTED 🚔" if won is False else "called off")
        view, files = ui.card(title, f"**[{crew['tag']}] {crew['name']}** — {text}", ok=won, banner="heist", footer=True).build()
        targets = [channel]
        if won is not None and (feed := await self.bot.channel("heists")) and feed != channel:
            targets.append(feed)
        for ch in targets:
            if ch:
                try:
                    await ch.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(users=True))
                except discord.HTTPException:
                    pass


async def setup(bot: CSRPBot):
    await bot.add_cog(Crews(bot))
