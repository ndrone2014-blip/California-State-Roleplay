"""More ER:LC features, all driven by the shared ER:LC poll (the `erlc_snapshot` event from erlc_tools):

• Live Map — "Live Map" button on the dashboard: everyone in game as a dot on the official ER:LC map, coloured by team.
• Mod calls — in-game mod calls posted to a staff channel with Claim / Done; response times on a leaderboard (-modcalls).
• Priority & peacetime — a live panel staff control with buttons (start / end priority, cooldown, peacetime on/off).
• Vehicle checks — restricted or banned cars ([vehicle_checks] in config.toml) driven by players without the role or
  the matching economy car → alert with Kick / PM / Handled.
• Low player alerts — "We need players!" when the server has fewer than N players for a while.
• Paychecks — verified players earn economy money for time in game (more while on duty as Police / Sheriff / Fire / DOT).
• Status panel — bot, ER:LC API, AI, news, database and backups at a glance, refreshed every 5 minutes.
"""
from __future__ import annotations

import asyncio
import datetime
import logging
import secrets
import time
from pathlib import Path
from typing import Optional

import aiohttp
import discord
from discord.ext import commands, tasks

from .. import livemap, ui
from ..bot import CSRPBot
from ..erlc.client import ERLCError
from ..settings import ROOT, cfg, settings

log = logging.getLogger(__name__)
MAPS = ROOT / "data" / "maps"
ON_DUTY = {"police", "sheriff", "fire", "dot"}


def split_player(raw) -> tuple[str, Optional[int]]:
    name, _, rid = str(raw or "").partition(":")
    return name, int(rid) if rid.isdigit() else None


class ERLCPlus(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("live", self.on_component)
        bot.register_panel("priority", "priority", self.priority_panel, "Priority & peacetime (live)")
        bot.register_panel("status", "status", self.status_panel, "Bot & server status (live)")
        self.started = time.time()
        self.modcalls_seen = 0.0
        self.modcalls_ready = False
        self.low_since: Optional[float] = None
        self.last_seen: dict[int, float] = {}       # discord id -> last time seen in game (for paychecks)
        self.alerted: dict[str, float] = {}         # "player|vehicle" -> time of the last alert
        self.roblox_to_discord: dict[int, int] = {}
        self.links_at = 0.0
        self.map_lock = asyncio.Lock()
        self.map_failed_at = 0.0
        self.minute.start()

    def cog_unload(self) -> None:
        self.minute.cancel()

    # ================================================================ shared helpers
    async def discord_for(self, roblox_id: Optional[int]) -> Optional[int]:
        if time.time() - self.links_at > 300:
            rows = await self.bot.db.all("SELECT user_id, roblox_id FROM verifications")
            self.roblox_to_discord = {int(r["roblox_id"]): int(r["user_id"]) for r in rows if r["roblox_id"]}
            self.links_at = time.time()
        return self.roblox_to_discord.get(int(roblox_id)) if roblox_id else None

    def find_player(self, snap, name: str):
        name = (name or "").lower()
        return next((p for p in (snap.players if snap else []) if (p.name or "").lower() == name), None)

    @staticmethod
    def where(p) -> str:
        loc = getattr(p, "location", None)
        if not loc:
            return "unknown location"
        bits = [b for b in (f"{loc.building} " if loc.building else "", loc.street or "") if b]
        place = "".join(bits).strip() or "somewhere"
        return f"{place}" + (f" (postal {loc.postal})" if loc.postal else "")

    async def staff_only(self, interaction: discord.Interaction) -> bool:
        if await self.bot.is_staff(interaction.user):
            return True
        await ui.respond_text(interaction, "Staff only", "Only staff members can use this.", ok=False)
        return False

    @commands.Cog.listener()
    async def on_erlc_snapshot(self, snap) -> None:
        if snap is None:
            self.low_since = None
            return
        for job in (self.mod_calls, self.vehicle_check, self.low_players, self.paychecks):
            try:
                await job(snap)
            except Exception:   # noqa: BLE001 - one feature must never break the others
                log.exception("ER:LC extra feature %s failed", job.__name__)

    # ================================================================ live map
    def map_variant(self) -> str:
        # official maps: https://api.erlc.gg/maps → summer / spring / fall / snow, each blank or with postals
        style = str(cfg("map", "style", default="summer")).lower()
        if style == "auto":
            style = {12: "snow", 1: "snow", 2: "snow", 3: "spring", 4: "spring", 5: "spring", 9: "fall", 10: "fall",
                     11: "fall"}.get(datetime.date.today().month, "summer")
        if style not in ("summer", "spring", "fall", "snow"):
            style = "summer"
        return f"{style}_{'postals' if cfg('map', 'postals', default=False) else 'blank'}"

    async def map_file(self) -> Optional[Path]:
        """Folder with the official map, full quality (downloaded once, stored as tiles + overview in data/maps)."""
        variant = self.map_variant()
        dst = MAPS / f"{variant}-hq"
        if (dst / "info.txt").exists():
            return dst
        if time.time() - self.map_failed_at < 600:
            return None
        async with self.map_lock:
            if (dst / "info.txt").exists():
                return dst
            MAPS.mkdir(parents=True, exist_ok=True)
            for old in MAPS.glob("*.jpg"):          # maps cached by older versions of the bot
                old.unlink(missing_ok=True)
            tmp = MAPS / "download.png"
            url = f"https://api.erlc.gg/maps/{variant}.png"
            session = self.bot.http_session
            try:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=180)) as r:
                    if r.status != 200:
                        log.warning("Map download failed: HTTP %s", r.status)
                        self.map_failed_at = time.time()
                        return None
                    with open(tmp, "wb") as f:
                        async for chunk in r.content.iter_chunked(1 << 16):
                            f.write(chunk)
                await asyncio.to_thread(livemap.prepare_map, tmp, dst)
                log.info("Live map cached: %s", dst.name)
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, OSError) as e:
                log.warning("Map download failed: %s", e)
                self.map_failed_at = time.time()
                return None
            finally:
                tmp.unlink(missing_ok=True)
        return dst if (dst / "info.txt").exists() else None

    async def can_see_map(self, member) -> bool:
        who = str(cfg("map", "who_can_see", default="everyone")).lower()
        if who == "staff":
            return await self.bot.is_staff(member)
        if who == "verified":
            row = await self.bot.db.one("SELECT 1 FROM verifications WHERE user_id = ?", (member.id,))
            return bool(row) or await self.bot.is_staff(member)
        return True

    async def map_panel(self, zoom: bool = True) -> ui.Panel:
        snap = self.bot.erlc_snap
        p = ui.Panel("live_map")
        p.title(f"{ui.e('pin')} Live Map", 2)
        if not snap or not snap.players:
            p.quote("Nobody is in game right now, or the ER:LC server is offline. Check back when a session is running!")
            p.buttons(ui.link_button("Join the server", ui.quick_join_url(), emoji="csrp:game"))
            return p
        players = []
        for pl in snap.players:
            loc = pl.location
            players.append({"x": loc.x if loc else None, "z": loc.z if loc else None, "team": pl.team,
                            "label": pl.callsign or pl.name, "staff": (pl.permission or "Normal") != "Normal",
                            "wanted": pl.wanted_stars or 0})
        path = await self.map_file()
        hide_civ = bool(cfg("map", "hide_civilians", default=False))
        shown = [x for x in players if not (hide_civ and livemap.team_key(x["team"]) == "civilian")]

        def draw():
            source = livemap.MapSource(path) if path else None
            return livemap.render(source, shown, units_per_pixel=float(cfg("map", "units_per_pixel", default=1.0)),
                                  offset=(float(cfg("map", "offset_x", default=0)), float(cfg("map", "offset_z", default=0))),
                                  zoom=zoom, title=f"{ui.brand()} · Live Map")
        img = await asyncio.to_thread(draw)
        p.image(discord.File(img, filename="live-map.jpg"))
        groups: dict[str, list[str]] = {}
        for pl in snap.players:
            key = livemap.team_key(pl.team)
            if key == "civilian":
                continue
            groups.setdefault(key, []).append(f"`{pl.callsign or '—'}` {pl.name} · {self.where(pl)}")
        lines = [f"**{livemap.TEAMS[k][1]}**\n" + "\n".join(v[:8]) for k, v in groups.items()]
        civ = sum(1 for pl in snap.players if livemap.team_key(pl.team) == "civilian")
        lines.append(f"**Civilians:** {civ}" + (" (hidden on the map)" if hide_civ else ""))
        p.text("\n".join(lines)[:2500])
        p.text(f"-# Updated <t:{int(time.time())}:R> · red = Fire/EMS · blue = Police · green = Sheriff · orange = DOT · "
               "white = Civilian · gold ring = staff · ★ = wanted")
        p.buttons(ui.button("Refresh", ui.cid("live", "map", "z" if zoom else "f"), emoji="csrp:up"),
                  ui.button("Whole map" if zoom else "Zoom in", ui.cid("live", "map", "f" if zoom else "z"), emoji="csrp:pin"))
        return p

    # ================================================================ mod calls
    async def mod_calls(self, snap) -> None:
        calls = (snap.raw or {}).get("ModCalls")
        if not isinstance(calls, list):
            return
        pending = await self.bot.db.get("modcalls:open", {}) or {}
        changed = False
        for c in sorted((c for c in calls if isinstance(c, dict)), key=lambda c: float(c.get("Timestamp") or 0)):
            ts = float(c.get("Timestamp") or 0)
            caller, caller_id = split_player(c.get("Caller"))
            key = f"{caller}|{int(ts)}"
            mod = split_player(c.get("Moderator"))[0] if c.get("Moderator") else ""
            if ts > self.modcalls_seen:
                self.modcalls_seen = ts
                if self.modcalls_ready:
                    await self.post_modcall(snap, key, caller, caller_id, ts)
                    pending = await self.bot.db.get("modcalls:open", {}) or {}
            if mod and key in pending and not pending[key].get("done"):
                pending[key].update(done=True, by_ingame=mod, done_at=time.time())
                changed = True
                await self.update_modcall(pending[key])
        self.modcalls_ready = True
        if changed:
            await self.bot.db.set("modcalls:open", self.trim(pending))

    @staticmethod
    def trim(pending: dict) -> dict:
        return dict(sorted(pending.items(), key=lambda kv: kv[1].get("ts", 0))[-60:])

    async def post_modcall(self, snap, key: str, caller: str, caller_id: Optional[int], ts: float) -> None:
        channel = await self.bot.channel("modcalls")
        if channel is None:
            return
        cid = secrets.token_hex(4)
        entry = {"id": cid, "key": key, "caller": caller, "caller_id": caller_id, "ts": ts, "channel": channel.id}
        entry["where"] = self.where(self.find_player(snap, caller)) if self.find_player(snap, caller) else "unknown location"
        uid = await self.discord_for(caller_id)
        entry["discord"] = uid
        view, files = self.modcall_card(entry).build()
        role = await self.bot.role("modcall_ping") or await self.bot.role("staff")
        content = role.mention if role and cfg("modcalls", "ping", default=True) else None
        msg = None
        if content:
            msg = await channel.send(content=content, allowed_mentions=discord.AllowedMentions(roles=True))
        card = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        entry["message"] = card.id
        entry["ping_message"] = msg.id if msg else None
        pending = await self.bot.db.get("modcalls:open", {}) or {}
        pending[key] = entry
        await self.bot.db.set("modcalls:open", self.trim(pending))
        await self.bot.db.set(f"modcall:{cid}", key)

    def modcall_card(self, e: dict) -> ui.Panel:
        done, claimed = e.get("done"), e.get("claimed_by")
        colour = 0x3BA55D if done else (0xFAA61A if claimed else 0xED4245)
        p = ui.Panel("modcall", accent_color=colour)
        p.title(f"{ui.e('siren')} Mod call from {e['caller']}", 3)
        lines = [f"**Player:** {e['caller']}" + (f" · <@{e['discord']}>" if e.get("discord") else ""),
                 f"**Where:** {e.get('where', 'unknown')}", f"**Called:** <t:{int(e['ts'])}:R>"]
        if done:
            by = f"<@{e['done_by']}>" if e.get("done_by") else f"**{e.get('by_ingame', 'a moderator')}** (in game)"
            took = int((e.get("done_at") or time.time()) - e["ts"])
            lines.append(f"**Status:** {ui.e('check')} Handled by {by} in {took // 60}m {took % 60}s")
        elif claimed:
            lines.append(f"**Status:** 🟡 Claimed by <@{claimed}> <t:{int(e['claimed_at'])}:R>")
        else:
            lines.append("**Status:** 🔴 Waiting for a staff member")
        p.quote("\n".join(lines))
        if not done:
            p.buttons(ui.button("Claim", ui.cid("live", "mc", e["id"], "claim"), style=discord.ButtonStyle.success, emoji="csrp:check")
                      if not claimed else None,
                      ui.button("Done", ui.cid("live", "mc", e["id"], "done"), style=discord.ButtonStyle.primary, emoji="csrp:check"))
        return p

    async def update_modcall(self, e: dict) -> None:
        ch = self.bot.get_channel(e.get("channel") or 0)
        if not ch or not e.get("message"):
            return
        view, _ = self.modcall_card(e).build()
        try:
            await ch.get_partial_message(e["message"]).edit(view=view)
        except discord.HTTPException:
            pass

    async def modcall_action(self, interaction: discord.Interaction, cid: str, action: str) -> None:
        if not await self.staff_only(interaction):
            return
        key = await self.bot.db.get(f"modcall:{cid}")
        pending = await self.bot.db.get("modcalls:open", {}) or {}
        e = pending.get(key or "")
        if not e or e.get("done"):
            return await ui.respond_text(interaction, "Already handled", ok=False)
        if action == "claim":
            if e.get("claimed_by"):
                return await ui.respond_text(interaction, "Already claimed", f"<@{e['claimed_by']}> has it.", ok=False)
            e.update(claimed_by=interaction.user.id, claimed_at=time.time())
            if self.bot.erlc and cfg("modcalls", "pm_player", default=True):
                try:
                    await self.bot.erlc.run_command(f":pm {e['caller']} A staff member ({interaction.user.display_name}) is on the way!",
                                                    max_wait=2)
                except ERLCError:
                    pass
        else:
            e.update(done=True, done_by=interaction.user.id, done_at=time.time())
            stats = await self.bot.db.get("modcalls:stats", {}) or {}
            week = datetime.date.today().isocalendar()[1]
            s = stats.get(str(interaction.user.id), {"n": 0, "secs": 0, "week": week, "wn": 0})
            if s.get("week") != week:
                s.update(week=week, wn=0)
            s["n"] += 1
            s["wn"] += 1
            s["secs"] += int(e["done_at"] - e["ts"])
            stats[str(interaction.user.id)] = s
            await self.bot.db.set("modcalls:stats", stats)
        pending[key] = e
        await self.bot.db.set("modcalls:open", pending)
        view, files = self.modcall_card(e).build()
        await interaction.response.edit_message(view=view, attachments=files)

    @commands.command(name="modcalls", description="Mod call leaderboard (staff)")
    async def modcalls_cmd(self, ctx: commands.Context):
        if not await self.bot.is_staff(ctx.author):
            raise commands.CheckFailure()
        stats = await self.bot.db.get("modcalls:stats", {}) or {}
        week = datetime.date.today().isocalendar()[1]
        rows = sorted(stats.items(), key=lambda kv: -kv[1]["n"])[:15]
        lines = [f"`{i + 1}.` <@{uid}> — **{s['n']}** calls · avg {s['secs'] // max(1, s['n']) // 60}m · this week "
                 f"{s['wn'] if s.get('week') == week else 0}" for i, (uid, s) in enumerate(rows)]
        view, files = ui.card(f"{ui.e('siren')} Mod call leaderboard", "\n".join(lines) or "No mod calls handled yet.",
                              banner="modcall", footer=True).build()
        await ctx.reply(view=view, files=files, mention_author=False, allowed_mentions=discord.AllowedMentions.none())

    # ================================================================ priority & peacetime
    async def pstate(self) -> dict:
        st = await self.bot.db.get("priority:state", {}) or {}
        st.setdefault("peacetime", False)
        st.setdefault("status", "ready")
        if st["status"] == "cooldown" and time.time() >= float(st.get("until") or 0):
            st["status"] = "ready"
            await self.bot.db.set("priority:state", st)
        return st

    async def priority_panel(self) -> ui.Panel:
        st = await self.pstate()
        p = ui.Panel("priority")
        p.title(f"{ui.e('siren')} Priority & Peacetime", 2)
        pt = "🟢 **ON** — no violent crimes, robberies or pursuits." if st["peacetime"] else "🔴 **OFF** — normal roleplay."
        if st["status"] == "active":
            pr = (f"🔴 **ACTIVE** — {st.get('kind', 'Priority')} at {st.get('where', 'unknown')}\n"
                  f"-# Started by <@{st.get('by')}> <t:{int(st.get('since', time.time()))}:R>. No other priorities until it ends.")
        elif st["status"] == "cooldown":
            pr = f"🟡 **COOLDOWN** — the next priority can start <t:{int(st['until'])}:R>."
        else:
            pr = "🟢 **READY** — a priority can be requested."
        p.quote(f"**Peacetime:** {pt}\n\n**Priority:** {pr}")
        p.text(cfg("priority", "info", default="A **priority** is a big scene: a bank or jewelry robbery, a hostage situation or a "
                                                "large pursuit. Only one runs at a time, followed by a cooldown. Ask for one with "
                                                "**Request priority** — staff approve it."))
        p.sep()
        p.buttons(ui.button("Request priority", ui.cid("live", "pr", "request"), style=discord.ButtonStyle.primary, emoji="csrp:megaphone"),
                  ui.button("End priority", ui.cid("live", "pr", "end"), style=discord.ButtonStyle.danger, emoji="csrp:cross"),
                  ui.button("Peacetime off" if st["peacetime"] else "Peacetime on", ui.cid("live", "pr", "peace"), emoji="csrp:shield"),
                  ui.button("Reset cooldown", ui.cid("live", "pr", "reset"), emoji="csrp:clock"))
        p.text("-# Ending a priority, peacetime and cooldowns are staff-only buttons.")
        return p

    async def announce(self, text: str) -> None:
        if self.bot.erlc and cfg("priority", "announce_in_game", default=True):
            try:
                await self.bot.erlc.run_command(f":m {text}", max_wait=2)
            except ERLCError:
                pass
        await self.bot.log_to("session_logs", ui.card("Priority / peacetime", text))

    async def priority_action(self, interaction: discord.Interaction, action: str, extra: list[str]) -> None:
        st = await self.pstate()
        if action == "request":
            if st["status"] != "ready":
                return await ui.respond_text(interaction, "Not available", "A priority is active or on cooldown right now.", ok=False)
            if st["peacetime"]:
                return await ui.respond_text(interaction, "Peacetime is on", "No priorities during peacetime.", ok=False)
            return await interaction.response.send_modal(PriorityRequest(self))
        if action == "approve" and len(extra) >= 1:
            if not await self.staff_only(interaction):
                return
            req = await self.bot.db.get(f"priority:req:{extra[0]}")
            if not req or st["status"] != "ready":
                return await ui.respond_text(interaction, "Can't start it", "It was handled already, or another priority is running.", ok=False)
            await self.bot.db.delete(f"priority:req:{extra[0]}")
            st.update(status="active", kind=req["kind"], where=req["where"], by=req["by"], since=time.time())
            await self.bot.db.set("priority:state", st)
            await self.announce(f"PRIORITY ACTIVE: {req['kind']} at {req['where']}. No other priorities until it ends.")
            await interaction.response.edit_message(content=f"✅ Approved by {interaction.user.mention}: **{req['kind']}** "
                                                            f"at {req['where']} (requested by <@{req['by']}>).", view=None)
            return await self.bot.refresh_panel("priority")
        if action == "deny" and len(extra) >= 1:
            if not await self.staff_only(interaction):
                return
            req = await self.bot.db.get(f"priority:req:{extra[0]}")
            await self.bot.db.delete(f"priority:req:{extra[0]}")
            await interaction.response.edit_message(content=f"❌ Denied by {interaction.user.mention}"
                                                            + (f" (requested by <@{req['by']}>)." if req else "."), view=None)
            return
        if not await self.staff_only(interaction):
            return
        if action == "end":
            if st["status"] != "active":
                return await ui.respond_text(interaction, "No active priority", ok=False)
            mins = float(cfg("priority", "cooldown_minutes", default=20))
            st.update(status="cooldown", until=time.time() + mins * 60)
            await self.announce(f"Priority over. Cooldown: {int(mins)} minutes.")
        elif action == "peace":
            st["peacetime"] = not st["peacetime"]
            await self.announce("PEACETIME ON: no violent crimes, robberies or pursuits." if st["peacetime"]
                                else "Peacetime is OFF. Normal roleplay resumes.")
        elif action == "reset":
            st.update(status="ready", until=0)
            await self.announce("Priority cooldown reset: a priority can be requested.")
        await self.bot.db.set("priority:state", st)
        await ui.respond_text(interaction, "Updated", "The priority panel was updated.", ok=True)
        await self.bot.refresh_panel("priority")

    # ================================================================ vehicle checks
    async def vehicle_check(self, snap) -> None:
        if not cfg("vehicle_checks", "enabled", default=True):
            return
        vehicles = (snap.raw or {}).get("Vehicles")
        rules = cfg("vehicle_checks", "rules", default=[]) or []
        if not isinstance(vehicles, list) or not rules:
            return
        g = self.bot.guild
        life = self.bot.get_cog("Life")
        now = time.time()
        for v in vehicles:
            if not isinstance(v, dict):
                continue
            car, owner = str(v.get("Name") or ""), str(v.get("Owner") or "")
            rule = next((r for r in rules if any(s.lower() in car.lower() for s in r.get("vehicles", []))), None)
            if not rule or not owner:
                continue
            key = f"{owner.lower()}|{car.lower()}"
            if now - self.alerted.get(key, 0) < float(cfg("vehicle_checks", "repeat_minutes", default=20)) * 60:
                continue
            player = self.find_player(snap, owner)
            if player and (player.permission or "Normal") != "Normal":
                continue      # in-game staff are never flagged
            uid = await self.discord_for(player.roblox_id if player else None)
            member = g.get_member(uid) if g and uid else None
            allowed = False
            if member is not None:
                if await self.bot.is_staff(member):
                    continue
                if rule.get("boosters") and member.premium_since:
                    allowed = True
                for rk in rule.get("roles", []):
                    role = await self.bot.role(rk) if not str(rk).isdigit() else g.get_role(int(rk))
                    if role and role in member.roles:
                        allowed = True
                if life and any(await life.has(member.id, it) for it in rule.get("items", [])):
                    allowed = True
            elif not rule.get("roles") and not rule.get("items") and not rule.get("boosters"):
                allowed = False        # banned for everyone
            elif not cfg("vehicle_checks", "alert_unverified", default=True):
                continue
            if allowed:
                continue
            self.alerted[key] = now
            await self.vehicle_alert(rule, car, owner, member, player)

    async def vehicle_alert(self, rule: dict, car: str, owner: str, member, player) -> None:
        channel = await self.bot.channel("vehicle_alerts") or await self.bot.channel("erlc_detections")
        banned = not (rule.get("roles") or rule.get("items") or rule.get("boosters"))
        if cfg("vehicle_checks", "pm_player", default=True) and self.bot.erlc:
            msg = (f"{car} is not allowed on this server. Please despawn it." if banned
                   else f"{car} needs the {rule.get('name', 'right')} role. Please despawn it or get the role in our Discord.")
            try:
                await self.bot.erlc.run_command(f":pm {owner} {msg}", max_wait=2)
            except ERLCError:
                pass
        if channel is None:
            return
        aid = secrets.token_hex(4)
        await self.bot.db.set(f"vehalert:{aid}", {"player": owner, "car": car})
        p = ui.Panel("vehicle_alert", accent_color=0xED4245 if banned else 0xFAA61A)
        p.title(f"{ui.e('warning')} {'Banned' if banned else 'Restricted'} vehicle: {car}", 3)
        why = "This vehicle is banned for everyone." if banned else (
            "Needs: " + ", ".join(filter(None, ["Server Booster" if rule.get("boosters") else "",
                                                ", ".join(f"`{r}` role" for r in rule.get("roles", [])),
                                                ", ".join(f"the `{i}` car from the economy dealership" for i in rule.get("items", []))])))
        p.quote(f"**Player:** {owner}" + (f" · {member.mention}" if member else " · not verified") + f"\n**Rule:** {rule.get('name', '—')}\n"
                f"**Why:** {why}\n**Where:** {self.where(player) if player else 'unknown'}")
        p.text("-# The player was sent an in-game PM asking them to despawn it.")
        p.buttons(ui.button("Kick in game", ui.cid("live", "veh", aid, "kick"), style=discord.ButtonStyle.danger, emoji="csrp:gavel"),
                  ui.button("Handled", ui.cid("live", "veh", aid, "ok"), style=discord.ButtonStyle.success, emoji="csrp:check"))
        view, files = p.build()
        try:
            await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    async def vehicle_action(self, interaction: discord.Interaction, aid: str, action: str) -> None:
        if not await self.staff_only(interaction):
            return
        row = await self.bot.db.get(f"vehalert:{aid}")
        if not row:
            return await ui.respond_text(interaction, "Already handled", ok=False)
        await self.bot.db.delete(f"vehalert:{aid}")
        if action == "kick" and self.bot.erlc:
            try:
                await self.bot.erlc.run_command(f":kick {row['player']} Restricted vehicle: {row['car']}")
            except ERLCError as e:
                return await ui.respond_text(interaction, "Kick failed", e.friendly(), ok=False)
        verb = "kicked" if action == "kick" else "marked as handled"
        view, files = ui.card(f"{ui.e('check')} {row['player']} — {verb}", f"By {interaction.user.mention} · {row['car']}", ok=True).build()
        await interaction.response.edit_message(view=view, attachments=files)

    # ================================================================ low player alerts
    async def low_players(self, snap) -> None:
        threshold = int(cfg("low_players", "threshold", default=8))
        n = snap.current_players or len(snap.players)
        if threshold <= 0 or n == 0 or n >= threshold:
            self.low_since = None
            return
        self.low_since = self.low_since or time.time()
        if time.time() - self.low_since < float(cfg("low_players", "after_minutes", default=10)) * 60:
            return
        last = float(await self.bot.db.get("lowplayers:last", 0) or 0)
        if time.time() - last < float(cfg("low_players", "cooldown_minutes", default=90)) * 60:
            return
        channel = await self.bot.channel("player_alerts") or await self.bot.channel("sessions")
        if channel is None:
            return
        await self.bot.db.set("lowplayers:last", time.time())
        p = ui.Panel("players_needed")
        p.title(f"{ui.e('megaphone')} We need players!", 2)
        p.quote(f"Only **{n}** {'person is' if n == 1 else 'people are'} in the server right now. Hop in and help us fill it up!\n"
                f"**Join code:** `{cfg('erlc', 'join_code', default='CALRPX')}`")
        p.buttons(ui.link_button("Quick-Join", ui.quick_join_url(), emoji="csrp:game"))
        role = await self.bot.role(cfg("low_players", "ping_role", default="session_ping"))
        view, files = p.build()
        if role:
            await channel.send(role.mention, allowed_mentions=discord.AllowedMentions(roles=True))
        await channel.send(view=view, files=files)

    # ================================================================ paychecks
    async def paychecks(self, snap) -> None:
        if not cfg("paychecks", "enabled", default=True):
            return
        eco = self.bot.get_cog("Economy")
        if eco is None:
            return
        every = float(cfg("paychecks", "every_minutes", default=10)) * 60
        poll = max(10, int(cfg("erlc", "poll_seconds", default=20)))
        now = time.time()
        seen: set[int] = set()
        for pl in snap.players:
            uid = await self.discord_for(pl.roblox_id)
            if not uid:
                continue
            seen.add(uid)
            gap = min(now - self.last_seen.get(uid, now), poll * 2)
            self.last_seen[uid] = now
            if gap <= 0:
                continue
            st = await self.bot.db.get(f"pay:{uid}", {}) or {}
            st["pending"] = st.get("pending", 0) + gap
            st["total"] = st.get("total", 0) + gap
            if st["pending"] >= every:
                st["pending"] -= every
                duty = livemap.team_key(pl.team) in ON_DUTY
                amount = int(cfg("paychecks", "on_duty" if duty else "civilian", default=120 if duty else 60))
                await eco.change(uid, wallet=amount)
                st["earned"] = st.get("earned", 0) + amount
                st["last"] = amount
            await self.bot.db.set(f"pay:{uid}", st)
        for uid in [u for u in self.last_seen if u not in seen]:
            self.last_seen.pop(uid, None)

    @commands.command(name="paycheck", aliases=["playtime", "ingame"], description="Money and time you earned by playing in game")
    async def paycheck(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        member = member or ctx.author
        st = await self.bot.db.get(f"pay:{member.id}", {}) or {}
        every = int(cfg("paychecks", "every_minutes", default=10))
        hours = st.get("total", 0) / 3600
        lines = [f"**Time in game:** {hours:.1f} hours", f"**Earned from paychecks:** {ui.money(st.get('earned', 0))}",
                 f"**Pay:** {ui.money(cfg('paychecks', 'civilian', default=60))} every {every} min as a civilian, "
                 f"{ui.money(cfg('paychecks', 'on_duty', default=120))} on duty (Police, Sheriff, Fire, DOT)"]
        row = await self.bot.db.one("SELECT 1 FROM verifications WHERE user_id = ?", (member.id,))
        if not row:
            lines.append("⚠️ Verify your Roblox account to get paychecks.")
        view, files = ui.card(f"💵 {member.display_name}'s paychecks", lines=lines).build()
        await ctx.reply(view=view, files=files, mention_author=False)

    # ================================================================ status panel
    async def status_panel(self) -> ui.Panel:
        p = ui.Panel("status")
        p.title(f"{ui.e('chart_up')} Bot & Server Status", 2)
        ok, warn, bad = "🟢", "🟡", "🔴"
        lines = [f"{ok} **Discord bot** — online · {round(self.bot.latency * 1000)} ms · up since <t:{int(self.started)}:R>"]
        snap = self.bot.erlc_snap
        if not self.bot.erlc:
            lines.append(f"{bad} **ER:LC API** — no server key set")
        elif snap is not None:
            lines.append(f"{ok} **ER:LC server** — online · {snap.current_players or len(snap.players)}/{snap.max_players or '?'} players")
        elif getattr(self.bot, "erlc_error", ""):
            lines.append(f"{bad} **ER:LC API** — {self.bot.erlc_error[:120]}")
        else:
            lines.append(f"{warn} **ER:LC server** — offline (no session running)")
        ai = self.bot.ai.status() if self.bot.ai else []
        ready = sum(1 for _, _, s in ai if s == "ready")
        lines.append(f"{ok if ready else (warn if ai else bad)} **AI** — " +
                     (f"{ready}/{len(ai)} providers ready" if ai else "no AI keys (tickets, news and roasts use simple mode)"))
        news = self.bot.get_cog("News")
        if news is not None:
            at, items = news.cache
            lines.append(f"{ok if items else warn} **California Daily News** — " +
                         (f"{len(items)} stories loaded <t:{int(at)}:R>" if items else "feeds not loaded yet"))
        db = Path(settings.database_path)
        size = f" · {db.stat().st_size / 1e6:.1f} MB" if db and db.exists() else ""
        backup = await self.bot.db.get("backup:last")
        lines.append(f"{ok} **Database**{size}" + (f" · last backup <t:{int(backup)}:R>" if backup else " · no backup yet"))
        lines.append(f"{ok if self.bot.erlc_snap else warn} **Live map** — " + ("available" if self.bot.erlc_snap else "waiting for a session"))
        p.quote("\n".join(lines))
        p.text(f"-# Updated <t:{int(time.time())}:R> · refreshes every 5 minutes")
        return p

    @tasks.loop(minutes=1)
    async def minute(self) -> None:
        st = await self.bot.db.get("priority:state", {}) or {}
        if st.get("status") == "cooldown" and time.time() >= float(st.get("until") or 0):
            await self.pstate()
            await self.announce("Priority cooldown is over: a priority can be requested.")
            await self.bot.refresh_panel("priority")
        if int(time.time() // 60) % 5 == 0:
            try:
                await self.bot.refresh_panel("status")
            except Exception:   # noqa: BLE001
                pass

    @minute.before_loop
    async def _ready(self) -> None:
        await self.bot.wait_until_ready()

    # ================================================================ buttons
    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "map":
            if not await self.can_see_map(interaction.user):
                return await ui.respond_text(interaction, "Not available", "The live map is limited to "
                                             + str(cfg("map", "who_can_see", default="staff")) + " members.", ok=False)
            start = "z" if cfg("map", "start_zoomed", default=False) else "f"
            zoom = (args[1] if len(args) > 1 else start) != "f"
            from_map = len(args) > 1
            await interaction.response.defer(ephemeral=True, thinking=not from_map)
            panel = await self.map_panel(zoom)
            view, files = panel.build(timeout=600)
            if from_map:
                return await interaction.edit_original_response(view=view, attachments=files)
            return await interaction.followup.send(view=view, files=files, ephemeral=True)
        if action == "mc" and len(args) >= 3:
            return await self.modcall_action(interaction, args[1], args[2])
        if action == "pr" and len(args) >= 2:
            return await self.priority_action(interaction, args[1], args[2:])
        if action == "veh" and len(args) >= 3:
            return await self.vehicle_action(interaction, args[1], args[2])
        await interaction.response.defer()


class PriorityRequest(discord.ui.Modal, title="Request a priority"):
    kind = discord.ui.TextInput(label="What is it?", placeholder="e.g. Bank robbery, Jewelry store robbery, Hostage", max_length=60)
    where = discord.ui.TextInput(label="Where?", placeholder="e.g. Liberty County Bank, postal 210", max_length=80)
    who = discord.ui.TextInput(label="Who's involved? (Roblox usernames)", style=discord.TextStyle.paragraph, max_length=300,
                               required=False)

    def __init__(self, cog: ERLCPlus):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        rid = secrets.token_hex(4)
        await self.cog.bot.db.set(f"priority:req:{rid}", {"kind": str(self.kind.value), "where": str(self.where.value),
                                                          "by": interaction.user.id, "at": time.time()})
        channel = await self.cog.bot.channel("priority_requests") or await self.cog.bot.channel("modcalls") or interaction.channel
        role = await self.cog.bot.role("staff")
        view = discord.ui.View(timeout=None)
        view.add_item(ui.button("Approve", ui.cid("live", "pr", "approve", rid), style=discord.ButtonStyle.success, emoji="csrp:check"))
        view.add_item(ui.button("Deny", ui.cid("live", "pr", "deny", rid), style=discord.ButtonStyle.danger, emoji="csrp:cross"))
        text = (f"{role.mention if role else ''} 📣 **Priority request** from {interaction.user.mention}\n"
                f"**What:** {self.kind.value}\n**Where:** {self.where.value}\n**Who:** {self.who.value or '—'}")
        try:
            await channel.send(text, view=view, allowed_mentions=discord.AllowedMentions(roles=True))
        except discord.HTTPException:
            return await ui.respond_text(interaction, "Couldn't send", "Ask staff to set the priority requests channel.", ok=False)
        await ui.respond_text(interaction, "Request sent", "Staff will approve or deny it shortly.", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(ERLCPlus(bot))
