"""Message Challenge: a live leaderboard of real messages with prize milestones."""
from __future__ import annotations

import re
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import ui
from ..bot import CSRPBot, management_only
from ..settings import cfg


def prizes() -> list[dict]:
    return sorted(cfg("challenge", "prizes", default=[]), key=lambda p: int(p["at"]))


def looks_like_spam(text: str) -> bool:
    t = re.sub(r"<a?:\w+:\d+>|<@!?\d+>|https?://\S+", "", text.lower()).strip()
    letters = re.sub(r"[^a-z]", "", t)
    if len(letters) < 3:
        return True
    if len(set(letters)) <= 2:                       # "aaaaaa", "hahahaha"
        return True
    if re.search(r"[bcdfghjklmnpqrstvwxz]{6,}", letters):   # keyboard mash "sdfghjk"
        return True
    return False


class Challenge(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.dirty = False
        bot.register_panel("leaderboard", "leaderboard", self.panel, "Message challenge leaderboard (live)")
        self.refresher.start()

    def cog_unload(self):
        self.refresher.cancel()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None or await self.bot.db.get("challenge:paused", False):
            return
        text = (message.content or "").strip()
        if len(text) < int(cfg("challenge", "min_length", default=5)) or looks_like_spam(text):
            return
        if text.startswith(cfg("bot", "prefix", default="-")):
            return
        uid = message.author.id
        row = await self.bot.db.one("SELECT * FROM challenge WHERE user_id = ?", (uid,)) or {"count": 0, "prize_index": 0, "last_at": 0, "last_text": ""}
        now = time.time()
        if now - (row["last_at"] or 0) < float(cfg("challenge", "min_gap_seconds", default=8)):
            return
        if text.lower() == (row["last_text"] or "").lower():
            return
        count = row["count"] + 1
        await self.bot.db.execute(
            "INSERT INTO challenge(user_id, count, prize_index, last_at, last_text) VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
            "count = excluded.count, last_at = excluded.last_at, last_text = excluded.last_text",
            (uid, count, row["prize_index"], now, text[:200]))
        await self.bot.db.execute("INSERT OR IGNORE INTO challenge_msgs(message_id, user_id) VALUES(?,?)", (message.id, uid))
        self.dirty = True
        plist = prizes()
        idx = row["prize_index"]
        if idx < len(plist) and count >= int(plist[idx]["at"]):
            await self.award(message.author, plist[idx], idx, last=idx == len(plist) - 1)

    @commands.Cog.listener()
    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        row = await self.bot.db.one("SELECT user_id FROM challenge_msgs WHERE message_id = ?", (payload.message_id,))
        if row:
            await self.bot.db.execute("DELETE FROM challenge_msgs WHERE message_id = ?", (payload.message_id,))
            await self.bot.db.execute("UPDATE challenge SET count = MAX(count - 1, 0) WHERE user_id = ?", (row["user_id"],))
            self.dirty = True

    async def award(self, member: discord.Member, prize: dict, idx: int, last: bool) -> None:
        await self.bot.db.execute("INSERT INTO challenge_winners(user_id, prize, at) VALUES(?,?,?)", (member.id, prize["prize"], time.time()))
        if last:   # after the final prize the counter starts again from 0
            await self.bot.db.execute("UPDATE challenge SET count = 0, prize_index = 0 WHERE user_id = ?", (member.id,))
        else:
            await self.bot.db.execute("UPDATE challenge SET prize_index = ? WHERE user_id = ?", (idx + 1, member.id))
        try:
            view, files = ui.card("🏆 You won a prize!", f"You reached **{int(prize['at']):,} messages** in {ui.brand()} and won "
                                  f"**{prize['prize']}**. Contact a member of staff to claim it.", ok=True).build()
            await member.send(view=view, files=files)
        except discord.HTTPException:
            pass
        await self.bot.log_to("bot_logs", ui.card("Message challenge prize", ok=True, lines=[
            f"**Winner:** {member.mention}", f"**Milestone:** {int(prize['at']):,} messages", f"**Prize:** {prize['prize']}"]))
        self.dirty = True

    @tasks.loop(seconds=60)
    async def refresher(self):
        if self.dirty:
            self.dirty = False
            await self.bot.refresh_panel("leaderboard")

    @refresher.before_loop
    async def _ready(self):
        await self.bot.wait_until_ready()

    async def panel(self) -> ui.Panel:
        goal = int(cfg("challenge", "goal", default=10000))
        rows = await self.bot.db.all("SELECT user_id, count FROM challenge WHERE count > 0 ORDER BY count DESC LIMIT 10")
        marks = ["♛", "◆", "▲"]
        lines = []
        for i, r in enumerate(rows):
            tag = marks[i] if i < 3 else f"`{i + 1}.`"
            lines.append(f"{tag} <@{r['user_id']}> — **{r['count']:,}** / {goal:,} `{ui.progress_bar(r['count'], goal)}`")
        winners = await self.bot.db.all("SELECT * FROM challenge_winners ORDER BY id DESC LIMIT 3")
        p = ui.Panel("leaderboard")
        p.title(f"{ui.e('crown')} – {cfg('challenge', 'title', default='Message Challenge')}")
        p.text(cfg("challenge", "text", default="Chat normally and climb the leaderboard."))
        p.sep()
        p.text("### Top 10\n" + ("\n".join(lines) or "No messages counted yet. Start chatting!"))
        p.sep()
        p.text(f"### {ui.e('gift')} Prizes\n" + "\n".join(f"{ui.e('star')} **{int(x['at']):,} messages:** {x['prize']}" for x in prizes()))
        if winners:
            p.text(f"### {ui.e('crown')} Latest winners\n" + "\n".join(f"<@{w['user_id']}> — {w['prize']} (<t:{int(w['at'])}:R>)" for w in winners))
        p.sep()
        p.text(f"### {ui.e('rules')} Rules\n"
               "• Real messages only: no spam, no repeats, no keyboard-mashing.\n"
               f"• Messages must be {cfg('challenge', 'min_length', default=5)}+ characters and at least "
               f"{cfg('challenge', 'min_gap_seconds', default=8)}s apart. Deleted messages don't count.\n"
               "• When you win, contact a member of staff to claim your prize. After the final prize your counter starts again from 0.")
        p.text(f"-# Updated <t:{int(time.time())}:R>")
        return p

    challenge = app_commands.Group(name="challenge", description="Message challenge admin", guild_only=True)

    @challenge.command(name="reset", description="Reset the whole message challenge (management)")
    @management_only()
    async def reset(self, interaction: discord.Interaction):
        await self.bot.db.execute("DELETE FROM challenge")
        await self.bot.db.execute("DELETE FROM challenge_msgs")
        self.dirty = True
        await ui.respond_text(interaction, "Challenge reset", "Every counter is back to 0.", ok=True)

    @challenge.command(name="pause", description="Pause or resume counting (management)")
    @management_only()
    async def pause(self, interaction: discord.Interaction):
        paused = not await self.bot.db.get("challenge:paused", False)
        await self.bot.db.set("challenge:paused", paused)
        await ui.respond_text(interaction, "Challenge paused" if paused else "Challenge resumed", ok=True)

    @challenge.command(name="set", description="Set a member's message count (management)")
    @management_only()
    async def set_count(self, interaction: discord.Interaction, member: discord.Member, count: app_commands.Range[int, 0, 1_000_000]):
        idx = sum(1 for x in prizes() if int(x["at"]) <= count)
        await self.bot.db.execute("INSERT INTO challenge(user_id, count, prize_index) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                                  "count = excluded.count, prize_index = excluded.prize_index", (member.id, count, idx))
        self.dirty = True
        await ui.respond_text(interaction, "Count set", f"{member.mention}: **{count:,}** messages.", ok=True)

    @commands.hybrid_command(name="messages", aliases=["msgs"], description="Your message challenge progress")
    async def messages(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        member = member or ctx.author
        row = await self.bot.db.one("SELECT * FROM challenge WHERE user_id = ?", (member.id,)) or {"count": 0, "prize_index": 0}
        plist = prizes()
        nxt = plist[row["prize_index"]] if row["prize_index"] < len(plist) else None
        p = ui.card(f"{ui.e('crown')} {member.display_name}'s messages", banner="leaderboard", footer=True, lines=[
            f"**Counted:** {row['count']:,}",
            f"**Next prize:** {nxt['prize']} at {int(nxt['at']):,} ({max(0, int(nxt['at']) - row['count']):,} to go)" if nxt else "All prizes won!"])
        view, files = p.build(timeout=300)
        await ctx.reply(view=view, files=files, mention_author=False)


async def setup(bot: CSRPBot):
    await bot.add_cog(Challenge(bot))
