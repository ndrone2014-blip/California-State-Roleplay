"""ER:LC live connection: one poller shared by every feature, in-game log feed and /erlc commands.

Every poll fires the custom event `erlc_snapshot` (listeners: sessions panel, dispatch 911 calls).
"""
from __future__ import annotations

import logging
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import ui
from ..bot import CSRPBot, staff_only
from ..erlc.client import ERLCError
from ..settings import cfg

log = logging.getLogger(__name__)
EXTRA_FLAGS = {"Queue": True, "Staff": True, "JoinLogs": True, "KillLogs": True, "CommandLogs": True, "ModCalls": True}


def split_player(raw) -> tuple[str, Optional[int]]:
    s = str(raw or "")
    name, _, rid = s.rpartition(":")
    if not name:
        return s, None
    return name, int(rid) if rid.isdigit() else None


def staff_in_game(snap) -> list:
    return [p for p in (snap.players if snap else []) if (p.permission or "Normal") != "Normal"]


class ERLCTools(commands.Cog):
    erlc = app_commands.Group(name="erlc", description="ER:LC private server tools", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.extras_ok_after = 0.0
        self.seen: dict[str, float] = {}     # section -> newest timestamp already posted
        self.baseline_done = False
        interval = max(10, int(cfg("erlc", "poll_seconds", default=20)))
        self.poll.change_interval(seconds=interval)
        if bot.erlc:
            self.poll.start()

    def cog_unload(self):
        self.poll.cancel()

    # ---------------------------------------------------------------- polling
    @tasks.loop(seconds=20)
    async def poll(self):
        client = self.bot.erlc
        flags = EXTRA_FLAGS if time.time() >= self.extras_ok_after else {}
        try:
            try:
                snap = await client.get_server(players=True, emergency_calls=True, **flags)
            except ERLCError as e:
                if flags and not e.server_empty and not e.fatal and not e.rate_limited:
                    self.extras_ok_after = time.time() + 900     # extra sections refused: carry on without them
                    snap = await client.get_server(players=True, emergency_calls=True)
                else:
                    raise
        except ERLCError as e:
            was = self.bot.erlc_online
            self.bot.erlc_online = False
            self.bot.erlc_snap = None
            self.bot.erlc_error = "" if e.server_empty else e.friendly()
            if not e.server_empty and was is not False:
                log.warning("ER:LC poll failed: %s", e.friendly())
            self.bot.dispatch("erlc_snapshot", None)
            if e.fatal:
                log.error("ER:LC server key rejected (%s). Polling paused; fix ERLC_SERVER_KEY and restart.", e.friendly())
                self.poll.cancel()
            return
        except Exception:
            log.exception("ER:LC poll crashed")
            return
        self.bot.erlc_online = (snap.current_players or len(snap.players)) > 0
        self.bot.erlc_snap = snap
        self.bot.erlc_error = ""
        self.bot.dispatch("erlc_snapshot", snap)
        try:
            await self.feed_logs(snap.raw or {})
        except Exception:
            log.exception("ER:LC log feed failed")

    @poll.before_loop
    async def _wait(self):
        await self.bot.wait_until_ready()

    # ---------------------------------------------------------------- log feed
    async def feed_logs(self, raw: dict) -> None:
        sections = {
            "JoinLogs": lambda e: f"{'📥' if e.get('Join') else '📤'} **{split_player(e.get('Player'))[0]}** "
                                  f"{'joined' if e.get('Join') else 'left'} the server",
            "KillLogs": lambda e: f"💀 **{split_player(e.get('Killer'))[0]}** killed **{split_player(e.get('Killed'))[0]}**",
            "CommandLogs": lambda e: f"⌨️ **{split_player(e.get('Player'))[0]}** ran `{str(e.get('Command') or '')[:200]}`",
            "ModCalls": lambda e: f"🚨 **{split_player(e.get('Caller'))[0]}** called a moderator"
                                  + (f" — answered by **{split_player(e.get('Moderator'))[0]}**" if e.get("Moderator") else ""),
        }
        lines: list[tuple[float, str]] = []
        for key, fmt in sections.items():
            entries = raw.get(key)
            if not isinstance(entries, list):
                continue
            newest = self.seen.get(key, 0.0)
            for e in entries:
                if not isinstance(e, dict):
                    continue
                try:
                    ts = float(e.get("Timestamp") or 0)
                except (TypeError, ValueError):
                    continue
                if ts > self.seen.get(key, 0.0):
                    newest = max(newest, ts)
                    if self.baseline_done:
                        lines.append((ts, f"<t:{int(ts)}:T> " + fmt(e)))
            self.seen[key] = newest
        self.baseline_done = True   # first poll after start-up only records what already happened
        if not lines:
            return
        lines.sort()
        channel = await self.bot.channel("erlc_logs")
        if channel is None:
            return
        chunk: list[str] = []
        for _, line in lines:
            if sum(len(x) + 1 for x in chunk) + len(line) > 3500:
                await self._post_logs(channel, chunk)
                chunk = []
            chunk.append(line)
        if chunk:
            await self._post_logs(channel, chunk)

    async def _post_logs(self, channel, lines: list[str]) -> None:
        p = ui.Panel(None, footer=False)
        p.text("**In-game logs**\n" + "\n".join(lines))
        view, files = p.build()
        try:
            await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as e:
            log.warning("Could not post ER:LC logs: %s", e)

    # ---------------------------------------------------------------- commands
    def _need_key(self) -> Optional[str]:
        return None if self.bot.erlc else "Add your server key as `ERLC_SERVER_KEY` in `.env` and restart the bot."

    @erlc.command(name="status", description="Live server status")
    async def status(self, interaction: discord.Interaction):
        if (msg := self._need_key()):
            return await ui.respond_text(interaction, "ER:LC not connected", msg, ok=False)
        snap = self.bot.erlc_snap
        if snap is None:
            return await ui.respond_text(interaction, "Server offline",
                                         self.bot.erlc_error or "Nobody is in the private server right now.", ok=False)
        teams: dict[str, int] = {}
        for p in snap.players:
            teams[p.team or "Civilian"] = teams.get(p.team or "Civilian", 0) + 1
        queue = (snap.raw or {}).get("Queue")
        p = ui.card(snap.name or cfg("erlc", "server_name", default="Server"), lines=[
            f"**Players:** {snap.current_players or len(snap.players)}/{snap.max_players or '?'}",
            f"**In queue:** {len(queue) if isinstance(queue, list) else 'n/a'}",
            f"**Staff in game:** {len(staff_in_game(snap))}",
            f"**Join code:** `{snap.join_key or cfg('erlc', 'join_code', default='')}`",
            "**Teams:** " + (", ".join(f"{k} {v}" for k, v in sorted(teams.items())) or "none"),
        ], ok=True)
        p.buttons(ui.link_button("Quick-Join", cfg("erlc", "quick_join_url", default=""), emoji="🎮"))
        await ui.respond(interaction, p, ephemeral=False)

    @erlc.command(name="players", description="Who is in the server right now")
    async def players(self, interaction: discord.Interaction):
        if (msg := self._need_key()):
            return await ui.respond_text(interaction, "ER:LC not connected", msg, ok=False)
        snap = self.bot.erlc_snap
        if not snap or not snap.players:
            return await ui.respond_text(interaction, "Nobody online", "The private server is empty.")
        by_team: dict[str, list[str]] = {}
        for pl in sorted(snap.players, key=lambda x: x.name.lower()):
            tag = f" `{pl.callsign}`" if pl.callsign else ""
            star = " ⭐" if (pl.permission or "Normal") != "Normal" else ""
            by_team.setdefault(pl.team or "Civilian", []).append(f"{pl.name}{tag}{star}")
        p = ui.card(f"Players online — {len(snap.players)}")
        for team, names in sorted(by_team.items()):
            p.text(f"**{team}** ({len(names)})\n" + ", ".join(names))
        await ui.respond(interaction, p)

    @erlc.command(name="command", description="Run an in-game command, e.g. :h Server restart in 5 (staff)")
    @staff_only()
    async def run_cmd(self, interaction: discord.Interaction, command: str):
        if (msg := self._need_key()):
            return await ui.respond_text(interaction, "ER:LC not connected", msg, ok=False)
        if not command.startswith(":"):
            command = ":" + command
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            await self.bot.erlc.run_command(command)
        except ERLCError as e:
            return await ui.respond_text(interaction, "Command failed", e.friendly(), ok=False)
        await ui.respond_text(interaction, "Command sent", f"`{command}`", ok=True)
        await self.bot.log_to("mod_logs", ui.card("In-game command", lines=[f"**By:** {interaction.user.mention}",
                                                                            f"**Command:** `{command[:300]}`"]))

    @erlc.command(name="announce", description="Send an in-game announcement (:m) (staff)")
    @staff_only()
    async def announce(self, interaction: discord.Interaction, message: str):
        await self.run_cmd.callback(self, interaction, f":m {message}")

    @erlc.command(name="kick", description="Kick a player from the private server (staff)")
    @staff_only()
    async def kick(self, interaction: discord.Interaction, player: str, reason: Optional[str] = None):
        await self.run_cmd.callback(self, interaction, f":kick {player}" + (f" {reason}" if reason else ""))

    @erlc.command(name="ban", description="Ban a player from the private server (staff)")
    @staff_only()
    async def ban(self, interaction: discord.Interaction, player: str):
        await self.run_cmd.callback(self, interaction, f":ban {player}")


async def setup(bot: CSRPBot):
    await bot.add_cog(ERLCTools(bot))
