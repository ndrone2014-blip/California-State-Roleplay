"""ER:LC join / leave messages and rule-break detections, each in its own channel with its own banner.

Channels (/setup channel or /setup auto):  erlc_joins · erlc_leaves · erlc_detections
Detections: mass RDM, spawn kills, team kills (LEO on LEO, Fire/DOT killing), NLR revenge kills, combat logging.
Staff get Kick / Handled buttons on every alert. Thresholds live in [detections] in config.toml.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, management_only, staff_only
from ..erlc.client import ERLCError
from ..erlc.detect import Alert, Detector
from ..settings import cfg
from .erlc_tools import split_player

log = logging.getLogger(__name__)

ALERT_STYLE = {   # kind -> (banner, title, colour)
    "rdm": ("rdm", "Possible mass RDM", 0xED4245),
    "spawn_kill": ("detection", "Spawn kill", 0xF47B20),
    "team_kill": ("team_kill", "Team kill", 0xF47B20),
    "nlr": ("detection", "NLR / revenge kill", 0xFAA61A),
    "combat_log": ("combat_log", "Possible combat log", 0xFAA61A),
}


class ERLCEvents(commands.Cog):
    detections = app_commands.Group(name="detections", description="In-game rule-break detections", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.seen: dict[str, float] = {}
        self.baseline = False
        self.players: dict[str, dict] = {}       # lowercase name -> {"team", "wanted", "id"} from the last snapshot
        self.avatars: dict[int, str] = {}
        self.detector = self.make_detector()
        self.session = {"players": set(), "joins": 0, "kills": 0, "alerts": 0, "since": time.time()}
        bot.route("detect", self.on_component)

    @commands.Cog.listener()
    async def on_session_started(self, _by) -> None:
        self.session = {"players": set(self.players), "joins": 0, "kills": 0, "alerts": 0, "since": time.time()}

    @staticmethod
    def make_detector() -> Detector:
        c = lambda k, d: float(cfg("detections", k, default=d))   # noqa: E731
        return Detector(rdm_kills=int(c("rdm_kills", 3)), rdm_window=c("rdm_minutes", 2) * 60,
                        spawn_seconds=c("spawn_kill_seconds", 20), nlr_seconds=c("nlr_minutes", 10) * 60,
                        combat_log_seconds=c("combat_log_seconds", 45), cooldown=c("cooldown_minutes", 3) * 60)

    # ---------------------------------------------------------------- helpers
    async def avatar(self, roblox_id: Optional[int]) -> Optional[str]:
        if not roblox_id:
            return None
        if roblox_id in self.avatars:
            return self.avatars[roblox_id]
        url = None
        try:
            async with self.bot.http_session.get(
                    "https://thumbnails.roblox.com/v1/users/avatar-headshot",
                    params={"userIds": str(roblox_id), "size": "150x150", "format": "Png"}, timeout=8) as r:
                if r.status == 200:
                    data = (await r.json()).get("data") or []
                    url = data[0].get("imageUrl") if data else None
        except Exception:   # noqa: BLE001 - avatars are decoration only
            url = None
        if url:
            self.avatars[roblox_id] = url
        return url

    async def discord_of(self, roblox_id: Optional[int]) -> str:
        if not roblox_id:
            return ""
        row = await self.bot.db.one("SELECT user_id FROM verifications WHERE roblox_id = ?", (roblox_id,))
        return f"<@{row['user_id']}>" if row else ""

    @staticmethod
    def profile(name: str, roblox_id: Optional[int]) -> str:
        return f"[{name}](https://www.roblox.com/users/{roblox_id}/profile)" if roblox_id else f"**{name}**"

    async def send(self, key: str, panel: ui.Panel, ping: Optional[discord.Role] = None) -> None:
        channel = await self.bot.channel(key)
        if channel is None:
            return
        view, files = panel.build()
        try:
            if ping:
                await channel.send(ping.mention, allowed_mentions=discord.AllowedMentions(roles=True), delete_after=300)
            await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as e:
            log.warning("ER:LC %s post failed: %s", key, e)

    # ---------------------------------------------------------------- feed
    @commands.Cog.listener()
    async def on_erlc_snapshot(self, snap) -> None:
        if snap is None:
            return
        raw = snap.raw or {}
        current = {p.name.lower(): {"team": p.team, "wanted": p.wanted_stars or 0, "id": p.roblox_id} for p in snap.players}
        known = {**self.players, **current}            # people who just left are still in the old list
        teams = {k: v["team"] for k, v in known.items() if v.get("team")}
        joins, leaves, alerts = [], [], []
        events: list[tuple[float, str, dict]] = []
        for section in ("JoinLogs", "KillLogs"):
            entries = raw.get(section)
            if not isinstance(entries, list):
                continue
            newest = self.seen.get(section, 0.0)
            for e in entries:
                if not isinstance(e, dict):
                    continue
                try:
                    ts = float(e.get("Timestamp") or 0)
                except (TypeError, ValueError):
                    continue
                if ts > self.seen.get(section, 0.0):
                    newest = max(newest, ts)
                    if self.baseline:
                        events.append((ts, section, e))
            self.seen[section] = newest
        self.baseline = True
        for ts, section, e in sorted(events, key=lambda x: x[0]):
            if section == "JoinLogs":
                name, rid = split_player(e.get("Player"))
                if e.get("Join"):
                    self.detector.join(name, ts)
                    joins.append((ts, name, rid))
                    self.session["players"].add(name.lower())
                    self.session["joins"] += 1
                else:
                    info = known.get(name.lower(), {})
                    leaves.append((ts, name, rid, info.get("team")))
                    alerts += self.detector.leave(ts, name, rid, int(info.get("wanted") or 0))
            else:
                killer, kid = split_player(e.get("Killer"))
                victim, vid = split_player(e.get("Killed"))
                alerts += self.detector.kill(ts, killer, kid, victim, vid, teams)
                self.session["kills"] += 1
        self.session["players"].update(current)
        self.session["alerts"] += len(alerts)
        self.players = current
        count = snap.current_players or len(snap.players)
        if joins and cfg("erlc_feed", "joins", default=True):
            await self.post_people("erlc_joins", "player_joined", f"{ui.e('welcome')} Player joined", joins, count, True)
        if leaves and cfg("erlc_feed", "leaves", default=True):
            await self.post_people("erlc_leaves", "player_left", f"{ui.e('goodbye')} Player left",
                                   [(t, n, r) for t, n, r, _ in leaves], count, False, {n: tm for _, n, _, tm in leaves})
        for a in alerts:
            await self.post_alert(a)

    async def post_people(self, key: str, banner: str, title: str, people: list, count: int, joined: bool,
                          teams: Optional[dict] = None) -> None:
        color = 0x57F287 if joined else 0xED4245
        p = ui.Panel(banner, accent_color=color)
        if len(people) == 1:
            ts, name, rid = people[0]
            disc = await self.discord_of(rid)
            lines = [f"### {title}", f"**Player:** {self.profile(name, rid)}" + (f" · {disc}" if disc else ""),
                     f"**Roblox ID:** `{rid or '?'}`"]
            if teams and teams.get(name):
                lines.append(f"**Last team:** {teams[name]}")
            lines.append(f"**{'Joined' if joined else 'Left'}:** <t:{int(ts)}:T> (<t:{int(ts)}:R>)")
            lines.append(f"**Players in game:** {count}")
            av = await self.avatar(rid)
            if av:
                p.thumb_section("\n".join(lines), av)
            else:
                p.text("\n".join(lines))
        else:
            rows = []
            for ts, name, rid in people[:25]:
                disc = await self.discord_of(rid)
                rows.append(f"<t:{int(ts)}:T> {self.profile(name, rid)}" + (f" · {disc}" if disc else ""))
            p.text(f"### {title} ×{len(people)}\n" + "\n".join(rows) + (f"\n-# +{len(people) - 25} more" if len(people) > 25 else ""))
            p.text(f"**Players in game:** {count}")
        await self.send(key, p)

    async def post_alert(self, a: Alert) -> None:
        banner, title, color = ALERT_STYLE.get(a.kind, ("detection", "Detection", 0xFAA61A))
        if not cfg("detections", a.kind, default=True):
            return
        did = await self.bot.db.execute("INSERT INTO detections(kind, player, roblox_id, details, at) VALUES(?,?,?,?,?)",
                                        (a.kind, a.player, a.roblox_id, json.dumps({"d": a.details, "v": a.victims}), time.time()))
        disc = await self.discord_of(a.roblox_id)
        lines = [f"### {ui.e('siren')} {title}", f"**Player:** {self.profile(a.player, a.roblox_id)}" + (f" · {disc}" if disc else ""),
                 f"**What happened:** {a.details}"]
        if a.victims:
            lines.append(f"**Victims:** {', '.join(a.victims[:10])}")
        lines.append(f"**When:** <t:{int(time.time())}:T> · Alert #{did}")
        p = ui.Panel(banner, accent_color=color)
        av = await self.avatar(a.roblox_id)
        if av:
            p.thumb_section("\n".join(lines), av)
        else:
            p.text("\n".join(lines))
        p.text("-# Automatic detection — check the situation (and any clips) before punishing.")
        p.buttons(ui.button("Kick in game", ui.cid("detect", "kick", did), style=discord.ButtonStyle.danger, emoji="csrp:gavel"),
                  ui.button("Handled", ui.cid("detect", "done", did), style=discord.ButtonStyle.success, emoji="csrp:check"))
        await self.send("erlc_detections", p, await self.bot.role("detection_ping"))

    # ---------------------------------------------------------------- buttons
    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        if len(args) < 2 or not args[1].isdigit():
            return
        if not await self.bot.is_staff(interaction.user):
            return await ui.respond_text(interaction, "Staff only", ok=False)
        row = await self.bot.db.one("SELECT * FROM detections WHERE id = ?", (int(args[1]),))
        if not row:
            return await ui.respond_text(interaction, "Not found", ok=False)
        if args[0] == "kick":
            if not self.bot.erlc:
                return await ui.respond_text(interaction, "No ER:LC key", "Add ERLC_SERVER_KEY to .env.", ok=False)
            try:
                await self.bot.erlc.run_command(f":kick {row['player']} Automatic detection: {row['kind'].replace('_', ' ')}")
            except ERLCError as e:
                return await ui.respond_text(interaction, "Kick failed", e.friendly(), ok=False)
            await self.bot.db.execute("UPDATE detections SET handled_by = ? WHERE id = ?", (interaction.user.id, row["id"]))
            await ui.respond_text(interaction, "Kicked", f"**{row['player']}** was kicked from the server.", ok=True)
            await self.bot.log_to("mod_logs", ui.card("In-game kick (detection)", lines=[
                f"**Player:** {row['player']}", f"**Alert:** #{row['id']} {row['kind']}", f"**By:** {interaction.user.mention}"]))
        elif args[0] == "done":
            await self.bot.db.execute("UPDATE detections SET handled_by = ? WHERE id = ?", (interaction.user.id, row["id"]))
            await ui.respond_text(interaction, "Marked as handled", f"Alert #{row['id']} by {interaction.user.mention}.", ok=True)

    # ---------------------------------------------------------------- commands
    @detections.command(name="recent", description="Recent automatic detections")
    @staff_only()
    async def recent(self, interaction: discord.Interaction, player: Optional[str] = None):
        if player:
            rows = await self.bot.db.all("SELECT * FROM detections WHERE lower(player) = lower(?) ORDER BY id DESC LIMIT 15", (player,))
        else:
            rows = await self.bot.db.all("SELECT * FROM detections ORDER BY id DESC LIMIT 15")
        lines = []
        for r in rows:
            d = json.loads(r["details"] or "{}").get("d", "")
            lines.append(f"`#{r['id']}` <t:{int(r['at'])}:R> **{r['player']}** — {ALERT_STYLE.get(r['kind'], ('', r['kind']))[1]}: {d}"
                         + (" ✅" if r["handled_by"] else ""))
        await ui.respond(interaction, ui.card(f"{ui.e('siren')} Detections", "\n".join(lines) or "No detections yet.", banner="detection"))

    @detections.command(name="settings", description="Detection thresholds (change them in config.toml [detections])")
    @management_only()
    async def settings_cmd(self, interaction: discord.Interaction):
        d = self.detector
        await ui.respond(interaction, ui.card(f"{ui.e('siren')} Detection settings", banner="detection", lines=[
            f"**Mass RDM:** {d.rdm_kills}+ kills within {int(d.rdm_window // 60)} min",
            f"**Spawn kill:** killed within {int(d.spawn_seconds)}s of joining",
            f"**NLR:** revenge kill within {int(d.nlr_seconds // 60)} min",
            f"**Combat log:** leaving while wanted, or within {int(d.combat_log_seconds)}s of a kill",
            "**Team kill:** LEO killing LEO, or Fire / DOT / EMS killing anyone",
            f"**Same alert again after:** {int(d.cooldown // 60)} min",
            f"**Channel:** {ui.ch(await self.bot.channel_id('erlc_detections'))}",
            "-# VDM can't be told apart from RDM: the ER:LC API doesn't say whether a kill was with a car."]))


async def setup(bot: CSRPBot):
    await bot.add_cog(ERLCEvents(bot))
