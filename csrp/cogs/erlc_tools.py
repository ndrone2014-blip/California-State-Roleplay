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
EXTRA_FLAGS = {"Queue": True, "Staff": True, "JoinLogs": True, "KillLogs": True, "CommandLogs": True, "ModCalls": True,
               "Vehicles": True}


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
        self.auto_index = 0
        self.last_auto = time.time()
        interval = max(10, int(cfg("erlc", "poll_seconds", default=20)))
        self.poll.change_interval(seconds=interval)
        if bot.erlc:
            self.poll.start()
        self.stats.start()

    def cog_unload(self):
        self.poll.cancel()
        self.stats.cancel()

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
        await self.auto_message()

    async def auto_message(self) -> None:
        """Rotating in-game announcements while the server is online ([erlc] auto_messages in config.toml)."""
        msgs = cfg("erlc", "auto_messages", default=[])
        minutes = float(cfg("erlc", "auto_message_minutes", default=0) or 0)
        if not msgs or minutes <= 0 or not self.bot.erlc_online or time.time() - self.last_auto < minutes * 60:
            return
        self.last_auto = time.time()
        text = msgs[self.auto_index % len(msgs)].replace("{code}", cfg("erlc", "join_code", default="CALRPX"))
        self.auto_index += 1
        try:
            await self.bot.erlc.run_command(f":m {text}", max_wait=2)
        except ERLCError as e:
            log.info("Auto message skipped: %s", e.friendly())

    # ---------------------------------------------------------------- stats channels
    @tasks.loop(minutes=10)
    async def stats(self):
        """Voice channels renamed to live numbers (Discord allows 2 renames per 10 minutes per channel)."""
        g = self.bot.guild
        if g is None:
            return
        snap = self.bot.erlc_snap
        names = {
            "stats_members": f"👥 Members: {g.member_count:,}",
            "stats_players": (f"🎮 In game: {snap.current_players or len(snap.players)}/{snap.max_players or '?'}" if snap
                              else f"🎮 Server: {'offline' if self.bot.erlc else cfg('erlc', 'join_code', default='CALRPX')}"),
        }
        for key, name in names.items():
            ch = await self.bot.channel(key)
            if isinstance(ch, discord.VoiceChannel) and ch.name != name:
                try:
                    await ch.edit(name=name[:100], reason="Live stats")
                except discord.HTTPException:
                    pass

    @stats.before_loop
    async def _stats_ready(self):
        await self.bot.wait_until_ready()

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
        # kill logs and command logs can have their own channels (/setup channel erlc_kill_logs / erlc_command_logs)
        routes = {"KillLogs": "erlc_kill_logs", "CommandLogs": "erlc_command_logs"}
        lines: list[tuple[float, str, str]] = []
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
                        lines.append((ts, f"<t:{int(ts)}:T> " + fmt(e), routes.get(key, "erlc_logs")))
            self.seen[key] = newest
        self.baseline_done = True   # first poll after start-up only records what already happened
        if not lines:
            return
        lines.sort()
        by_channel: dict[int, tuple] = {}
        for _, line, key in lines:
            channel = await self.bot.channel(key) or await self.bot.channel("erlc_logs")
            if channel is not None:
                by_channel.setdefault(channel.id, (channel, []))[1].append(line)
        for channel, chan_lines in by_channel.values():
            chunk: list[str] = []
            for line in chan_lines:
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
        p = ui.card(f"{ui.e('logo')} " + (snap.name or cfg("erlc", "server_name", default="Server")), banner="sessions", footer=True, lines=[
            f"**Players:** {snap.current_players or len(snap.players)}/{snap.max_players or '?'}",
            f"**In queue:** {len(queue) if isinstance(queue, list) else 'n/a'}",
            f"**Staff in game:** {len(staff_in_game(snap))}",
            f"**Join code:** `{snap.join_key or cfg('erlc', 'join_code', default='')}`",
            "**Teams:** " + (", ".join(f"{k} {v}" for k, v in sorted(teams.items())) or "none"),
        ], ok=True)
        p.buttons(ui.link_button("Quick-Join", ui.quick_join_url(), emoji="csrp:game"))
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

    @erlc.command(name="player", description="Look up a player in the server (team, callsign, location, wanted level)")
    async def player(self, interaction: discord.Interaction, name: str):
        if (msg := self._need_key()):
            return await ui.respond_text(interaction, "ER:LC not connected", msg, ok=False)
        snap = self.bot.erlc_snap
        found = [pl for pl in (snap.players if snap else []) if name.lower() in pl.name.lower()]
        if not found:
            return await ui.respond_text(interaction, "Not in game", f"No player matching **{name}** is in the server.", ok=False)
        pl = found[0]
        loc = pl.location
        where = ", ".join(x for x in [f"{loc.building} {loc.street}".strip() if loc and loc.street else None,
                                       f"postal {loc.postal}" if loc and loc.postal else None] if x) or "unknown"
        records = (await self.bot.db.one("SELECT COUNT(*) AS n FROM records WHERE player = ? COLLATE NOCASE", (pl.name,)))["n"]
        linked = await self.bot.db.one("SELECT user_id FROM verifications WHERE roblox_id = ?", (pl.roblox_id,)) if pl.roblox_id else None
        p = ui.card(f"{ui.e('people')} {pl.name}", banner="sessions", footer=True, lines=[
            f"**Discord:** <@{linked['user_id']}>" if linked else "**Discord:** not verified",
            f"**Team:** {pl.team or 'Civilian'}" + (f" · **Callsign:** `{pl.callsign}`" if pl.callsign else ""),
            f"**Location:** {where}",
            f"**Wanted:** {'⭐' * (pl.wanted_stars or 0) or 'no'}",
            f"**Permission:** {pl.permission or 'Normal'}",
            f"**Records on file:** {records}",
        ])
        if pl.roblox_id:
            p.buttons(ui.link_button("Roblox profile", f"https://www.roblox.com/users/{pl.roblox_id}/profile", emoji="csrp:link"))
        await ui.respond(interaction, p)

    @erlc.command(name="wanted", description="Players with wanted stars right now")
    async def wanted(self, interaction: discord.Interaction):
        snap = self.bot.erlc_snap
        rows = sorted([pl for pl in (snap.players if snap else []) if (pl.wanted_stars or 0) > 0],
                      key=lambda x: -(x.wanted_stars or 0))
        await ui.respond_text(interaction, f"{ui.e('siren')} Wanted — {len(rows)}", "\n".join(
            f"{'⭐' * pl.wanted_stars} **{pl.name}**" + (f" near postal {pl.location.postal}" if pl.location and pl.location.postal else "")
            for pl in rows) or "Nobody is wanted right now.")

    @erlc.command(name="staff", description="Staff in the server right now")
    async def staff_online(self, interaction: discord.Interaction):
        rows = staff_in_game(self.bot.erlc_snap)
        await ui.respond_text(interaction, f"{ui.e('staff')} Staff in game — {len(rows)}", "\n".join(
            f"**{pl.name}** — {pl.permission}" for pl in rows) or "No staff in game.")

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
        await self.notify_player(player, "kicked from the in-game server", reason, interaction.user)

    @erlc.command(name="ban", description="Ban a player from the private server (staff)")
    @staff_only()
    async def ban(self, interaction: discord.Interaction, player: str, reason: Optional[str] = None):
        await self.run_cmd.callback(self, interaction, f":ban {player}")
        await self.notify_player(player, "banned from the in-game server", reason, interaction.user)

    async def notify_player(self, roblox_name: str, what: str, reason: Optional[str], mod: discord.abc.User) -> None:
        """DM the player's Discord account when their Roblox account is verified here."""
        row = await self.bot.db.one("SELECT user_id FROM verifications WHERE roblox_name = ? COLLATE NOCASE", (roblox_name.strip(),))
        g = self.bot.guild
        member = g.get_member(row["user_id"]) if row and g else None
        if not member:
            return
        p = ui.card(f"{ui.e('gavel')} You were {what}", f"**{ui.brand()}** · Roblox account **{roblox_name}**", ok=False,
                    banner="moderation", footer=True, lines=[f"**Reason:** {reason or 'No reason given'}",
                                                             f"**Moderator:** {mod}" if cfg("moderation", "show_moderator", default=True) else "",
                                                             cfg("moderation", "appeal_text", default="")])
        try:
            view, files = p.build()
            await member.send(view=view, files=files)
        except discord.HTTPException:
            pass


async def setup(bot: CSRPBot):
    await bot.add_cog(ERLCTools(bot))
