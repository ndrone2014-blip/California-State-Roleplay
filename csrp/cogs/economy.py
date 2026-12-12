"""Economy: wallet & bank, jobs, crime, robbing, paying, and a crypto market whose prices move every 5 minutes.

Every command works as a slash command and with the prefix, e.g. `-bal`, `-dep all`, `-buy doge 5k`, `-sell btc all`.
All money moves are validated and atomic: amounts must be positive and you can never move more than you have.
"""
from __future__ import annotations

import math
import random
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import images, ui
from ..bot import CSRPBot, management_only
from ..settings import cfg
from ..util import parse_amount

TICK_SECONDS = 300
MAX_BAL = int(cfg("economy", "max_balance", default=1_000_000_000_000))


def coins() -> dict[str, dict]:
    return {c["symbol"].upper(): c for c in cfg("economy", "coins", default=[])}


class NotEnough(Exception):
    pass


def fmt_price(v: float) -> str:
    return f"{v:,.2f}" if v >= 1 else f"{v:.4f}"


class Economy(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.register_panel("market", "economy", self.market_panel, "Crypto market (live)")
        self.ticker.start()

    def cog_unload(self):
        self.ticker.cancel()

    # ---------------------------------------------------------------- storage helpers
    async def account(self, user_id: int) -> dict:
        row = await self.bot.db.one("SELECT * FROM economy WHERE user_id = ?", (user_id,))
        if row:
            return row
        start = int(cfg("economy", "start_balance", default=1000))
        await self.bot.db.execute("INSERT OR IGNORE INTO economy(user_id, wallet) VALUES(?, ?)", (user_id, start))
        return await self.bot.db.one("SELECT * FROM economy WHERE user_id = ?", (user_id,))

    async def change(self, user_id: int, *, wallet: int = 0, bank: int = 0, stamp: Optional[str] = None) -> dict:
        """Atomically add (or subtract) money. Raises NotEnough instead of going below zero."""
        await self.account(user_id)

        def work(conn):
            row = conn.execute("SELECT wallet, bank FROM economy WHERE user_id = ?", (user_id,)).fetchone()
            w, b = row["wallet"] + wallet, row["bank"] + bank
            if w < 0 or b < 0:
                raise NotEnough()
            w, b = min(w, MAX_BAL), min(b, MAX_BAL)
            if stamp:
                conn.execute(f"UPDATE economy SET wallet = ?, bank = ?, {stamp} = ? WHERE user_id = ?", (w, b, time.time(), user_id))
            else:
                conn.execute("UPDATE economy SET wallet = ?, bank = ? WHERE user_id = ?", (w, b, user_id))
            return {"wallet": w, "bank": b}
        return await self.bot.db.transaction(work)

    async def transfer(self, src: int, dst: int, amount: int) -> None:
        await self.account(src)
        await self.account(dst)

        def work(conn):
            w = conn.execute("SELECT wallet FROM economy WHERE user_id = ?", (src,)).fetchone()["wallet"]
            if amount <= 0 or amount > w:
                raise NotEnough()
            conn.execute("UPDATE economy SET wallet = wallet - ? WHERE user_id = ?", (amount, src))
            conn.execute("UPDATE economy SET wallet = MIN(wallet + ?, ?) WHERE user_id = ?", (amount, MAX_BAL, dst))
        await self.bot.db.transaction(work)

    async def reply(self, ctx: commands.Context, panel: ui.Panel) -> None:
        view, files = panel.build(timeout=300)
        await ctx.reply(view=view, files=files, mention_author=False)

    async def cooldown_left(self, ctx: commands.Context, field: str, minutes: float) -> Optional[int]:
        acc = await self.account(ctx.author.id)
        ready = (acc.get(field) or 0) + minutes * 60
        return int(ready) if ready > time.time() else None

    async def err(self, ctx: commands.Context, title: str, body: str) -> None:
        await self.reply(ctx, ui.card(title, body, ok=False))

    # ---------------------------------------------------------------- wallet & bank
    @commands.hybrid_command(name="balance", aliases=["bal", "money", "wallet"], description="Check your (or someone's) balance")
    async def balance(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        member = member or ctx.author
        acc = await self.account(member.id)
        worth = await self.crypto_value(member.id)
        rank = (await self.bot.db.one("SELECT COUNT(*) + 1 AS r FROM economy WHERE wallet + bank > ?",
                                      (acc["wallet"] + acc["bank"],)))["r"]
        p = ui.card(f"{ui.e('money')} {member.display_name}'s Balance", banner="economy", footer=True, lines=[
            f"**Wallet:** {ui.money(acc['wallet'])}", f"**Bank:** {ui.money(acc['bank'])}",
            f"**Crypto:** {ui.money(worth)}", f"**Net worth:** {ui.money(acc['wallet'] + acc['bank'] + worth)}  ·  Rank **#{rank}**"])
        await self.reply(ctx, p)

    @commands.hybrid_command(name="deposit", aliases=["dep"], description="Move money from your wallet to the bank")
    @app_commands.describe(amount="Amount, e.g. 500, 10k, half, all")
    async def deposit(self, ctx: commands.Context, amount: str):
        acc = await self.account(ctx.author.id)
        try:
            n = parse_amount(amount, acc["wallet"])
        except ValueError as e:
            return await self.err(ctx, "Invalid amount", str(e))
        if n <= 0 or n > acc["wallet"]:
            return await self.err(ctx, "Not enough money", f"You only have {ui.money(acc['wallet'])} in your wallet.")
        new = await self.change(ctx.author.id, wallet=-n, bank=n)
        await self.reply(ctx, ui.card("🏛️ Deposit", f"You deposited {ui.money(n)}.", lines=[
            f"**Wallet:** {ui.money(new['wallet'])}", f"**Bank:** {ui.money(new['bank'])}"]))

    @commands.hybrid_command(name="withdraw", aliases=["with"], description="Move money from the bank to your wallet")
    @app_commands.describe(amount="Amount, e.g. 500, 10k, half, all")
    async def withdraw(self, ctx: commands.Context, amount: str):
        acc = await self.account(ctx.author.id)
        try:
            n = parse_amount(amount, acc["bank"])
        except ValueError as e:
            return await self.err(ctx, "Invalid amount", str(e))
        if n <= 0 or n > acc["bank"]:
            return await self.err(ctx, "Not enough money", f"You only have {ui.money(acc['bank'])} in the bank.")
        new = await self.change(ctx.author.id, wallet=n, bank=-n)
        await self.reply(ctx, ui.card("🏛️ Withdrawal", f"You withdrew {ui.money(n)}.", lines=[
            f"**Wallet:** {ui.money(new['wallet'])}", f"**Bank:** {ui.money(new['bank'])}"]))

    @commands.hybrid_command(name="pay", aliases=["give", "send"], description="Give money from your wallet to someone")
    async def pay(self, ctx: commands.Context, member: discord.Member, amount: str):
        if member.bot or member.id == ctx.author.id:
            return await self.err(ctx, "Invalid member", "You can't pay yourself or a bot.")
        acc = await self.account(ctx.author.id)
        try:
            n = parse_amount(amount, acc["wallet"])
            await self.transfer(ctx.author.id, member.id, n)
        except ValueError as e:
            return await self.err(ctx, "Invalid amount", str(e))
        except NotEnough:
            return await self.err(ctx, "Not enough money", f"You only have {ui.money(acc['wallet'])} in your wallet.")
        await self.reply(ctx, ui.card("💸 Payment sent", f"{ctx.author.mention} paid {member.mention} {ui.money(n)}.", ok=True))

    # ---------------------------------------------------------------- earning
    async def _claim(self, ctx: commands.Context, field: str, hours: float, amount: int, title: str) -> None:
        left = await self.cooldown_left(ctx, field, hours * 60)
        if left:
            return await self.err(ctx, "Already claimed", f"Come back <t:{left}:R>.")
        new = await self.change(ctx.author.id, wallet=amount, stamp=field)
        await self.reply(ctx, ui.card(title, f"You received {ui.money(amount)}!", ok=True, lines=[f"**Wallet:** {ui.money(new['wallet'])}"]))

    @commands.hybrid_command(name="daily", description="Claim your daily reward (keep your streak for bonus money)")
    async def daily(self, ctx: commands.Context):
        left = await self.cooldown_left(ctx, "last_daily", 24 * 60)
        if left:
            st = await self.bot.db.get(f"daily:streak:{ctx.author.id}", {"n": 0, "at": 0})
            return await self.err(ctx, "Already claimed", f"Come back <t:{left}:R>. Your streak: **{st.get('n', 0)} day(s)** 🔥")
        key = f"daily:streak:{ctx.author.id}"
        st = await self.bot.db.get(key, {"n": 0, "at": 0})
        grace = float(cfg("economy", "streak_grace_hours", default=48)) * 3600
        streak = st.get("n", 0) + 1 if time.time() - st.get("at", 0) <= grace else 1
        await self.bot.db.set(key, {"n": streak, "at": time.time()})
        base = int(cfg("economy", "daily_amount", default=1500))
        per = int(cfg("economy", "streak_bonus", default=150))
        cap = int(cfg("economy", "streak_max_days", default=14))
        bonus = per * (min(streak, cap) - 1)
        week_bonus = int(cfg("economy", "streak_week_bonus", default=2500)) if streak % 7 == 0 else 0
        total = base + bonus + week_bonus
        new = await self.change(ctx.author.id, wallet=total, stamp="last_daily")
        best_key = f"daily:best:{ctx.author.id}"
        best = max(int(await self.bot.db.get(best_key, 0) or 0), streak)
        await self.bot.db.set(best_key, best)
        lines = [f"**Daily:** {ui.money(base)}", f"**Streak bonus:** {ui.money(bonus)} ({streak} day{'s' if streak != 1 else ''} 🔥)"]
        if week_bonus:
            lines.append(f"**7-day streak bonus:** {ui.money(week_bonus)} 🎉")
        lines += [f"**Total:** {ui.money(total)}", f"**Wallet:** {ui.money(new['wallet'])}",
                  f"**Best streak:** {best} days", "-# Claim again within 48 hours to keep your streak."]
        p = ui.card("🎁 Daily reward", banner="daily", ok=True, lines=lines)
        p.text(ui.progress_bar(min(streak, cap), cap) + f" {min(streak, cap)}/{cap} days to the max bonus")
        await self.reply(ctx, p)

    @commands.hybrid_command(name="weekly", description="Claim your weekly reward")
    async def weekly(self, ctx: commands.Context):
        await self._claim(ctx, "last_weekly", 24 * 7, int(cfg("economy", "weekly_amount", default=7500)), "📅 Weekly reward")

    @commands.hybrid_command(name="work", description="Work a shift for money")
    async def work(self, ctx: commands.Context):
        left = await self.cooldown_left(ctx, "last_work", float(cfg("economy", "work_cooldown_minutes", default=30)))
        if left:
            return await self.err(ctx, "You're tired", f"You can work again <t:{left}:R>.")
        n = random.randint(int(cfg("economy", "work_min", default=150)), int(cfg("economy", "work_max", default=600)))
        job = random.choice(cfg("economy", "jobs", default=["worked a shift"]))
        new = await self.change(ctx.author.id, wallet=n, stamp="last_work")
        await self.reply(ctx, ui.card("💼 Work", f"You {job} and earned {ui.money(n)}.", ok=True,
                                      lines=[f"**Wallet:** {ui.money(new['wallet'])}"]))

    @commands.hybrid_command(name="crime", description="Commit a (roleplay) crime: big reward, big risk")
    async def crime(self, ctx: commands.Context):
        left = await self.cooldown_left(ctx, "last_crime", float(cfg("economy", "crime_cooldown_minutes", default=60)))
        if left:
            return await self.err(ctx, "Lay low", f"The heat is on. Try again <t:{left}:R>.")
        acc = await self.account(ctx.author.id)
        lo, hi = int(cfg("economy", "crime_min", default=300)), int(cfg("economy", "crime_max", default=1500))
        if random.random() < float(cfg("economy", "crime_fail_chance", default=0.45)):
            fine = min(acc["wallet"], random.randint(lo, hi) // 2)
            new = await self.change(ctx.author.id, wallet=-fine, stamp="last_crime")
            return await self.reply(ctx, ui.card("🚔 Busted!", random.choice([
                "CHP caught you speeding away from the scene.", "A deputy spotted you on the cameras.",
                "The getaway driver left without you."]) + f" You paid a {ui.money(fine)} fine.", ok=False,
                lines=[f"**Wallet:** {ui.money(new['wallet'])}"]))
        n = random.randint(lo, hi)
        new = await self.change(ctx.author.id, wallet=n, stamp="last_crime")
        await self.reply(ctx, ui.card("🕶️ Crime", random.choice([
            "You pulled off a heist at the jewelry store", "You hot-wired a car and sold the parts",
            "You ran an underground street race"]) + f" and got away with {ui.money(n)}.", ok=True,
            lines=[f"**Wallet:** {ui.money(new['wallet'])}"]))

    @commands.hybrid_command(name="rob", description="Try to rob someone's wallet")
    async def rob(self, ctx: commands.Context, member: discord.Member):
        if member.bot or member.id == ctx.author.id:
            return await self.err(ctx, "Invalid target", "Pick another member.")
        left = await self.cooldown_left(ctx, "last_rob", float(cfg("economy", "rob_cooldown_minutes", default=120)))
        if left:
            return await self.err(ctx, "Too soon", f"You can rob again <t:{left}:R>.")
        me, them = await self.account(ctx.author.id), await self.account(member.id)
        if them["wallet"] < 500:
            return await self.err(ctx, "Not worth it", f"{member.display_name} has less than {ui.money(500)} on them.")
        if me["wallet"] < 250:
            return await self.err(ctx, "Too broke", f"You need {ui.money(250)} in your wallet to attempt a robbery.")
        await self.change(ctx.author.id, stamp="last_rob")
        if random.random() < float(cfg("economy", "rob_success_chance", default=0.4)):
            n = int(them["wallet"] * random.uniform(0.1, 0.35))
            try:
                await self.transfer(member.id, ctx.author.id, n)
            except NotEnough:
                return await self.err(ctx, "They got away", "Their wallet was empty by the time you got there.")
            return await self.reply(ctx, ui.card("🦹 Robbery", f"You robbed {member.mention} and took {ui.money(n)}!", ok=True))
        fine = max(1, int(me["wallet"] * 0.15))
        try:
            await self.transfer(ctx.author.id, member.id, fine)
        except NotEnough:
            fine = 0
        await self.reply(ctx, ui.card("🚨 Caught!", f"{member.mention} caught you. You paid them {ui.money(fine)}.", ok=False))

    @commands.hybrid_command(name="coinflip", aliases=["cf"], description="Bet on heads or tails")
    @app_commands.describe(amount="How much to bet", side="heads or tails")
    async def coinflip(self, ctx: commands.Context, amount: str, side: str = "heads"):
        side = side.lower() if side.lower() in {"heads", "tails", "h", "t"} else "heads"
        side = {"h": "heads", "t": "tails"}.get(side, side)
        acc = await self.account(ctx.author.id)
        try:
            n = parse_amount(amount, acc["wallet"])
        except ValueError as e:
            return await self.err(ctx, "Invalid amount", str(e))
        if n <= 0 or n > acc["wallet"]:
            return await self.err(ctx, "Not enough money", f"You only have {ui.money(acc['wallet'])} in your wallet.")
        n = min(n, 250_000)
        result = random.choice(["heads", "tails"])
        won = result == side
        new = await self.change(ctx.author.id, wallet=n if won else -n)
        await self.reply(ctx, ui.card(f"🪙 It landed on {result}!", f"You {'won' if won else 'lost'} {ui.money(n)}.", ok=won,
                                      lines=[f"**Wallet:** {ui.money(new['wallet'])}"]))

    @commands.hybrid_command(name="rich", aliases=["baltop", "lb"], description="The richest members")
    async def rich(self, ctx: commands.Context):
        rows = await self.bot.db.all("SELECT user_id, wallet + bank AS total FROM economy ORDER BY total DESC LIMIT 10")
        medals = [ui.e("crown"), "🥈", "🥉"]
        lines = [f"{medals[i] if i < 3 else f'`{i + 1}.`'} <@{r['user_id']}> — {ui.money(r['total'])}" for i, r in enumerate(rows)]
        p = ui.Panel("economy")
        p.title(f"{ui.e('crown')} Richest members", 3)
        p.text("\n".join(lines) or "Nobody has money yet.")
        await self.reply(ctx, p)

    # ---------------------------------------------------------------- crypto market
    async def prices(self) -> dict[str, float]:
        rows = await self.bot.db.all("SELECT symbol, price FROM crypto_prices")
        have = {r["symbol"]: r["price"] for r in rows}
        for sym, c in coins().items():
            if sym not in have:
                have[sym] = float(c.get("start", 1))
                await self.bot.db.execute("INSERT OR REPLACE INTO crypto_prices(symbol, price, updated_at) VALUES(?,?,?)",
                                          (sym, have[sym], time.time()))
                await self.bot.db.execute("INSERT INTO crypto_history(symbol, ts, price) VALUES(?,?,?)", (sym, time.time(), have[sym]))
        return {s: have[s] for s in coins()}

    async def change_24h(self, symbol: str, price: float) -> float:
        row = await self.bot.db.one("SELECT price FROM crypto_history WHERE symbol = ? AND ts <= ? ORDER BY ts DESC LIMIT 1",
                                    (symbol, time.time() - 86400))
        row = row or await self.bot.db.one("SELECT price FROM crypto_history WHERE symbol = ? ORDER BY ts ASC LIMIT 1", (symbol,))
        base = row["price"] if row else price
        return (price - base) / base * 100 if base else 0.0

    @tasks.loop(seconds=TICK_SECONDS)
    async def ticker(self):
        prices = await self.prices()
        now = time.time()
        for sym, price in prices.items():
            c = coins()[sym]
            vol = float(c.get("volatility", 0.02))
            start = float(c.get("start", price))
            drift = 0.02 * math.log(start / price) if price > 0 else 0     # gentle pull back towards the start price
            shock = random.gauss(0, vol)
            if random.random() < 0.01:                                       # rare big news event
                shock += random.choice([-1, 1]) * vol * 6
            new = max(start * 0.02, price * math.exp(drift + shock))
            await self.bot.db.execute("UPDATE crypto_prices SET price = ?, updated_at = ? WHERE symbol = ?", (new, now, sym))
            await self.bot.db.execute("INSERT INTO crypto_history(symbol, ts, price) VALUES(?,?,?)", (sym, now, new))
        await self.bot.db.execute("DELETE FROM crypto_history WHERE ts < ?", (now - 7 * 86400,))
        await self.bot.db.set("crypto:next_tick", now + TICK_SECONDS)
        await self.bot.refresh_panel("market")

    @ticker.before_loop
    async def _ready(self):
        await self.bot.wait_until_ready()

    async def market_panel(self) -> ui.Panel:
        prices = await self.prices()
        lines = []
        for sym, price in prices.items():
            c = coins()[sym]
            ch = await self.change_24h(sym, price)
            arrow = ui.e("chart_up") if ch >= 0 else ui.e("chart_down")
            lines.append(f"{c.get('emoji', '•')} **{sym}** · {c.get('name', sym)} · {cfg('economy', 'currency_symbol', default='💵')} **{fmt_price(price)}** · "
                         f"{arrow} **{ch:+.2f}%**")
        nxt = await self.bot.db.get("crypto:next_tick", time.time() + TICK_SECONDS)
        p = ui.Panel("market")
        p.title(f"{ui.e('coin')} {ui.brand()} Crypto Market", 3)
        p.text("\n".join(lines))
        prefix = cfg("bot", "prefix", default="-")
        p.text(f"-# Prices move every 5 minutes, next <t:{int(nxt)}:R>. Changes are over the last 24 hours.\n"
               f"`{prefix}buy <coin> <amount>` · `{prefix}sell <coin> <amount>` · `{prefix}chart <coin>` · `{prefix}portfolio`")
        return p

    @commands.hybrid_command(name="market", aliases=["crypto", "prices"], description="Crypto market prices")
    async def market(self, ctx: commands.Context):
        await self.reply(ctx, await self.market_panel())

    def _coin(self, raw: str) -> Optional[str]:
        raw = (raw or "").upper()
        if raw in coins():
            return raw
        for sym, c in coins().items():
            if c.get("name", "").upper() == raw:
                return sym
        return None

    @commands.hybrid_command(name="buy", description="Buy crypto with money from your wallet")
    @app_commands.describe(coin="BTC, ETH, SOL, LTC, XRP, DOGE…", amount="How much money to spend: 500, 10k, half, all")
    async def buy(self, ctx: commands.Context, coin: str, amount: str):
        sym = self._coin(coin)
        if not sym:
            return await self.err(ctx, "Unknown coin", "Choose one of: " + ", ".join(coins()))
        acc = await self.account(ctx.author.id)
        try:
            spend = parse_amount(amount, acc["wallet"])
        except ValueError as e:
            return await self.err(ctx, "Invalid amount", str(e))
        if spend <= 0 or spend > acc["wallet"]:
            return await self.err(ctx, "Not enough money", f"You only have {ui.money(acc['wallet'])} in your wallet.")
        price = (await self.prices())[sym]
        qty = spend / price
        uid = ctx.author.id

        def work(conn):
            w = conn.execute("SELECT wallet FROM economy WHERE user_id = ?", (uid,)).fetchone()["wallet"]
            if spend > w:
                raise NotEnough()
            conn.execute("UPDATE economy SET wallet = wallet - ? WHERE user_id = ?", (spend, uid))
            conn.execute("INSERT INTO holdings(user_id, symbol, amount, spent) VALUES(?,?,?,?) ON CONFLICT(user_id, symbol) "
                         "DO UPDATE SET amount = amount + excluded.amount, spent = spent + excluded.spent", (uid, sym, qty, spend))
            return w - spend
        try:
            left = await self.bot.db.transaction(work)
        except NotEnough:
            return await self.err(ctx, "Not enough money", "Your wallet changed. Try again.")
        await self.reply(ctx, ui.card(f"🛒 Bought {sym}", f"You bought **{qty:,.6f} {sym}** for {ui.money(spend)} "
                                      f"at {fmt_price(price)} each.", ok=True, lines=[f"**Wallet:** {ui.money(left)}"]))

    @commands.hybrid_command(name="sell", description="Sell crypto for money")
    @app_commands.describe(coin="BTC, ETH, SOL, LTC, XRP, DOGE…", amount="How many coins to sell, or 'all' / 'half'")
    async def sell(self, ctx: commands.Context, coin: str, amount: str = "all"):
        sym = self._coin(coin)
        if not sym:
            return await self.err(ctx, "Unknown coin", "Choose one of: " + ", ".join(coins()))
        row = await self.bot.db.one("SELECT * FROM holdings WHERE user_id = ? AND symbol = ?", (ctx.author.id, sym))
        owned = row["amount"] if row else 0.0
        s = amount.strip().lower()
        try:
            if s in {"all", "max"}:
                qty = owned
            elif s == "half":
                qty = owned / 2
            else:
                qty = float(s.replace(",", ""))
        except ValueError:
            return await self.err(ctx, "Invalid amount", "Enter how many coins to sell, e.g. `0.5`, `half` or `all`.")
        if not math.isfinite(qty) or qty <= 0 or qty > owned + 1e-12:
            return await self.err(ctx, "Not enough coins", f"You own **{owned:,.6f} {sym}**.")
        qty = min(qty, owned)
        price = (await self.prices())[sym]
        value = int(qty * price)
        uid = ctx.author.id

        def work(conn):
            r = conn.execute("SELECT amount, spent FROM holdings WHERE user_id = ? AND symbol = ?", (uid, sym)).fetchone()
            if not r or qty > r["amount"] + 1e-12:
                raise NotEnough()
            frac = qty / r["amount"] if r["amount"] else 1
            remaining = r["amount"] - qty
            if remaining < 1e-9:
                conn.execute("DELETE FROM holdings WHERE user_id = ? AND symbol = ?", (uid, sym))
            else:
                conn.execute("UPDATE holdings SET amount = ?, spent = ? WHERE user_id = ? AND symbol = ?",
                             (remaining, int(r["spent"] * (1 - frac)), uid, sym))
            conn.execute("UPDATE economy SET wallet = MIN(wallet + ?, ?) WHERE user_id = ?", (value, MAX_BAL, uid))
            return int(r["spent"] * frac)
        await self.account(uid)
        try:
            cost = await self.bot.db.transaction(work)
        except NotEnough:
            return await self.err(ctx, "Not enough coins", "Try again.")
        profit = value - cost
        await self.reply(ctx, ui.card(f"💱 Sold {sym}", f"You sold **{qty:,.6f} {sym}** for {ui.money(value)}.",
                                      ok=profit >= 0, lines=[f"**Profit:** {'+' if profit >= 0 else '-'}{ui.money(abs(profit))}"]))

    @commands.hybrid_command(name="portfolio", aliases=["pf", "holdings"], description="Your crypto holdings")
    async def portfolio(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        member = member or ctx.author
        rows = await self.bot.db.all("SELECT * FROM holdings WHERE user_id = ? AND amount > 0", (member.id,))
        prices = await self.prices()
        total = spent = 0
        lines = []
        for r in rows:
            if r["symbol"] not in prices:
                continue
            value = r["amount"] * prices[r["symbol"]]
            total += value
            spent += r["spent"]
            pl = value - r["spent"]
            lines.append(f"{coins()[r['symbol']].get('emoji', '•')} **{r['symbol']}** {r['amount']:,.6f} — {ui.money(value)} "
                         f"({'+' if pl >= 0 else '-'}{ui.money(abs(pl))})")
        p = ui.card(f"{ui.e('chart_up')} {member.display_name}'s Portfolio", "\n".join(lines) or "No crypto yet. Try `buy doge 1k`.",
                    banner="market", footer=True,
                    lines=[f"**Value:** {ui.money(total)}", f"**Profit/loss:** {'+' if total >= spent else '-'}{ui.money(abs(total - spent))}"]
                    if lines else [])
        await self.reply(ctx, p)

    @commands.hybrid_command(name="chart", description="24-hour price chart for a coin")
    async def chart(self, ctx: commands.Context, coin: str):
        sym = self._coin(coin)
        if not sym:
            return await self.err(ctx, "Unknown coin", "Choose one of: " + ", ".join(coins()))
        await self.prices()
        rows = await self.bot.db.all("SELECT ts, price FROM crypto_history WHERE symbol = ? AND ts >= ? ORDER BY ts",
                                     (sym, time.time() - 86400))
        buf = images.price_chart(sym, coins()[sym].get("name", sym), [(r["ts"], r["price"]) for r in rows])
        p = ui.Panel(None, footer=False)
        p.text(f"### {coins()[sym].get('emoji', '')} {sym} chart")
        p.image(discord.File(buf, filename=f"{sym.lower()}_chart.png"))
        await self.reply(ctx, p)

    async def crypto_value(self, user_id: int) -> int:
        rows = await self.bot.db.all("SELECT symbol, amount FROM holdings WHERE user_id = ?", (user_id,))
        if not rows:
            return 0
        prices = await self.prices()
        return int(sum(r["amount"] * prices.get(r["symbol"], 0) for r in rows))

    # ---------------------------------------------------------------- admin
    eco = app_commands.Group(name="economy", description="Economy administration", guild_only=True)

    @eco.command(name="give", description="Add money to a member's wallet (management)")
    @management_only()
    async def give(self, interaction: discord.Interaction, member: discord.Member, amount: app_commands.Range[int, 1, 1_000_000_000]):
        new = await self.change(member.id, wallet=amount)
        await ui.respond_text(interaction, "Money added", f"{member.mention} +{ui.money(amount)} → {ui.money(new['wallet'])}", ok=True)
        await self.bot.log_to("bot_logs", ui.card("Economy: give", lines=[f"**By:** {interaction.user.mention}",
                                                                          f"**To:** {member.mention}", f"**Amount:** {ui.money(amount)}"]))

    @eco.command(name="take", description="Remove money from a member's wallet (management)")
    @management_only()
    async def take(self, interaction: discord.Interaction, member: discord.Member, amount: app_commands.Range[int, 1, 1_000_000_000_000]):
        acc = await self.account(member.id)
        n = min(amount, acc["wallet"])
        new = await self.change(member.id, wallet=-n)
        await ui.respond_text(interaction, "Money removed", f"{member.mention} -{ui.money(n)} → {ui.money(new['wallet'])}", ok=True)
        await self.bot.log_to("bot_logs", ui.card("Economy: take", lines=[f"**By:** {interaction.user.mention}",
                                                                          f"**From:** {member.mention}", f"**Amount:** {ui.money(n)}"]))

    @eco.command(name="reset", description="Reset a member's money and crypto (management)")
    @management_only()
    async def reset(self, interaction: discord.Interaction, member: discord.Member):
        await self.bot.db.execute("DELETE FROM economy WHERE user_id = ?", (member.id,))
        await self.bot.db.execute("DELETE FROM holdings WHERE user_id = ?", (member.id,))
        await ui.respond_text(interaction, "Economy reset", f"{member.mention} starts fresh.", ok=True)
        await self.bot.log_to("bot_logs", ui.card("Economy: reset", lines=[f"**By:** {interaction.user.mention}", f"**Member:** {member.mention}"]))


async def setup(bot: CSRPBot):
    await bot.add_cog(Economy(bot))
