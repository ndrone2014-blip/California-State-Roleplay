"""Giveaways with an Enter button, optional role requirement, auto-end, reroll."""
from __future__ import annotations

import json
import random
import re
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import ui
from ..bot import CSRPBot, staff_only


def parse_duration(text: str) -> Optional[int]:
    total = 0
    for n, unit in re.findall(r"(\d+)\s*([smhdw])", text.lower()):
        total += int(n) * {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}[unit]
    return total or None


class Giveaways(commands.Cog):
    giveaway = app_commands.Group(name="giveaway", description="Giveaways", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("gw", self.on_component)
        self.ticker.start()

    def cog_unload(self):
        self.ticker.cancel()

    def panel(self, g: dict) -> ui.Panel:
        entrants = json.loads(g["entrants"])
        p = ui.Panel("giveaway")
        p.title(f"{ui.e('gift')} {g['prize']}")
        if g["ended"]:
            winners = json.loads(g["winner_ids"])
            p.quote(f"**Winner{'s' if len(winners) != 1 else ''}:** {', '.join(f'<@{w}>' for w in winners) or 'nobody entered'}\n"
                    f"**Hosted by:** <@{g['host_id']}>\n**Entries:** {len(entrants)}\n**Ended:** <t:{int(g['ends_at'])}:R>")
        else:
            req = f"\n**Required role:** <@&{g['requirement_role']}>" if g["requirement_role"] else ""
            p.quote(f"Press **Enter** to join!\n**Ends:** <t:{int(g['ends_at'])}:R> (<t:{int(g['ends_at'])}:f>)\n"
                    f"**Winners:** {g['winners']}\n**Hosted by:** <@{g['host_id']}>{req}")
            p.buttons(ui.button(f"Enter ({len(entrants)})", ui.cid("gw", "enter", g["id"]), style=discord.ButtonStyle.success,
                                emoji="csrp:gift"))
        p.text(f"-# Giveaway #{g['id']}")
        return p

    async def refresh(self, gid: int) -> None:
        g = await self.bot.db.one("SELECT * FROM giveaways WHERE id = ?", (gid,))
        ch = self.bot.get_channel(g["channel_id"]) if g else None
        if not ch:
            return
        view, files = self.panel(g).build()
        try:
            await ch.get_partial_message(g["message_id"]).edit(view=view, attachments=files)
        except discord.HTTPException:
            pass

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        if len(args) < 2 or args[0] != "enter":
            return
        gid = int(args[1])
        g = await self.bot.db.one("SELECT * FROM giveaways WHERE id = ?", (gid,))
        if not g or g["ended"]:
            return await ui.respond_text(interaction, "Giveaway ended", ok=False)
        if g["requirement_role"] and not any(r.id == g["requirement_role"] for r in getattr(interaction.user, "roles", [])):
            return await ui.respond_text(interaction, "Requirement not met", f"You need <@&{g['requirement_role']}> to enter.", ok=False)
        entrants = json.loads(g["entrants"])
        if interaction.user.id in entrants:
            entrants.remove(interaction.user.id)
            msg = "You left the giveaway."
        else:
            entrants.append(interaction.user.id)
            msg = "You're entered! Good luck 🍀"
        await self.bot.db.execute("UPDATE giveaways SET entrants = ? WHERE id = ?", (json.dumps(entrants), gid))
        await ui.respond_text(interaction, g["prize"], msg, ok=True)
        await self.refresh(gid)

    async def end(self, gid: int, reroll: bool = False) -> list[int]:
        g = await self.bot.db.one("SELECT * FROM giveaways WHERE id = ?", (gid,))
        entrants = json.loads(g["entrants"])
        guild = self.bot.guild
        entrants = [e for e in entrants if guild is None or guild.get_member(e)]
        previous = set(json.loads(g["winner_ids"])) if reroll else set()
        pool = [e for e in entrants if e not in previous] or entrants
        winners = random.sample(pool, min(g["winners"], len(pool))) if pool else []
        await self.bot.db.execute("UPDATE giveaways SET ended = 1, winner_ids = ?, ends_at = MIN(ends_at, ?) WHERE id = ?",
                                  (json.dumps(winners), time.time(), gid))
        await self.refresh(gid)
        ch = self.bot.get_channel(g["channel_id"])
        if ch:
            text = (f"{ui.e('gift')} Congratulations {', '.join(f'<@{w}>' for w in winners)}! You won **{g['prize']}**. "
                    "Open a ticket to claim it." if winners else f"Nobody entered the **{g['prize']}** giveaway.")
            try:
                await ch.send(text, allowed_mentions=discord.AllowedMentions(users=True))
            except discord.HTTPException:
                pass
        return winners

    @tasks.loop(seconds=20)
    async def ticker(self):
        for g in await self.bot.db.all("SELECT id FROM giveaways WHERE ended = 0 AND ends_at <= ?", (time.time(),)):
            await self.end(g["id"])

    @ticker.before_loop
    async def _ready(self):
        await self.bot.wait_until_ready()

    @giveaway.command(name="start", description="Start a giveaway")
    @staff_only()
    @app_commands.describe(duration="e.g. 30m, 2h, 1d 12h", winners="How many winners")
    async def start(self, interaction: discord.Interaction, prize: str, duration: str,
                    winners: app_commands.Range[int, 1, 20] = 1, required_role: Optional[discord.Role] = None):
        secs = parse_duration(duration)
        if not secs or secs > 60 * 86400:
            return await ui.respond_text(interaction, "Invalid duration", "Use something like `30m`, `2h` or `1d 12h` (max 60 days).", ok=False)
        channel = await self.bot.channel("giveaways") or interaction.channel
        gid = await self.bot.db.execute("INSERT INTO giveaways(prize, winners, ends_at, host_id, channel_id, requirement_role) VALUES(?,?,?,?,?,?)",
                                        (prize[:200], winners, time.time() + secs, interaction.user.id, channel.id,
                                         required_role.id if required_role else None))
        g = await self.bot.db.one("SELECT * FROM giveaways WHERE id = ?", (gid,))
        p = self.panel(g)
        ping = await self.bot.role("giveaway_ping")
        if ping:
            p.items.insert(0, discord.ui.TextDisplay(ping.mention))
        view, files = p.build()
        msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(roles=True))
        await self.bot.db.execute("UPDATE giveaways SET message_id = ? WHERE id = ?", (msg.id, gid))
        await ui.respond_text(interaction, "Giveaway started", msg.jump_url, ok=True)

    @giveaway.command(name="end", description="End a giveaway now")
    @staff_only()
    async def end_cmd(self, interaction: discord.Interaction, giveaway_id: int):
        if not await self.bot.db.one("SELECT 1 FROM giveaways WHERE id = ? AND ended = 0", (giveaway_id,)):
            return await ui.respond_text(interaction, "Not running", ok=False)
        await interaction.response.defer(ephemeral=True)
        winners = await self.end(giveaway_id)
        await ui.respond_text(interaction, "Giveaway ended", ", ".join(f"<@{w}>" for w in winners) or "No entries.", ok=True)

    @giveaway.command(name="reroll", description="Pick new winners")
    @staff_only()
    async def reroll(self, interaction: discord.Interaction, giveaway_id: int):
        if not await self.bot.db.one("SELECT 1 FROM giveaways WHERE id = ? AND ended = 1", (giveaway_id,)):
            return await ui.respond_text(interaction, "Not ended", "End the giveaway first.", ok=False)
        await interaction.response.defer(ephemeral=True)
        winners = await self.end(giveaway_id, reroll=True)
        await ui.respond_text(interaction, "Rerolled", ", ".join(f"<@{w}>" for w in winners) or "No entries.", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Giveaways(bot))
