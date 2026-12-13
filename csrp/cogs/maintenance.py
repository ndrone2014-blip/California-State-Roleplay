"""/setup-doctor health check and daily database backups (DMed to the owners + optional backups channel)."""
from __future__ import annotations

import asyncio
import datetime
import io
import logging
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import ui
from ..bot import CHANNEL_KEYS, ROLE_KEYS, CSRPBot, management_only
from ..settings import cfg, settings

log = logging.getLogger(__name__)
OK, WARN, BAD = "✅", "⚠️", "❌"
# roles the bot gives or takes, so its own role must be above them
ASSIGNED_ROLES = ("verified", "unverified", "member", "session_ping", "booster_perks", "staff_of_week", "birthday", "giveaway_ping",
                  "event_ping", "news_ping", "partner_ping", "loa")
PERMS = {"manage_roles": "Manage Roles", "manage_channels": "Manage Channels", "moderate_members": "Timeout Members",
         "kick_members": "Kick Members", "ban_members": "Ban Members", "view_audit_log": "View Audit Log",
         "manage_guild": "Manage Server (invite tracking)", "manage_nicknames": "Manage Nicknames",
         "manage_events": "Manage Events", "manage_messages": "Manage Messages", "embed_links": "Embed Links",
         "attach_files": "Attach Files", "connect": "Connect (voice)", "speak": "Speak (voice)"}


class Maintenance(commands.Cog):
    backups_group = app_commands.Group(name="backups", description="Database backups", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.backups.start()

    def cog_unload(self) -> None:
        self.backups.cancel()

    # ================================================================ doctor
    async def checks(self) -> dict[str, list[str]]:
        g = self.bot.guild
        out: dict[str, list[str]] = {"Server": [], "Permissions": [], "Channels": [], "Roles": [], "Services": [], "Tips": []}
        if g is None:
            out["Server"].append(f"{BAD} The bot isn't in any server.")
            return out
        out["Server"].append(f"{OK if settings.guild_id == g.id else WARN} Server: **{g.name}**"
                             + ("" if settings.guild_id == g.id else f" — `GUILD_ID` in .env is {settings.guild_id or 'empty'}, should be `{g.id}`"))
        me = g.me
        intents = self.bot.intents
        out["Server"].append(f"{OK if intents.members and intents.message_content else BAD} Members + Message Content intents"
                             + ("" if intents.members and intents.message_content else " — turn them on in the Developer Portal"))
        missing = [label for attr, label in PERMS.items() if not getattr(me.guild_permissions, attr, False)]
        out["Permissions"].append(f"{OK} Administrator" if me.guild_permissions.administrator else
                                  (f"{WARN} Missing: " + ", ".join(missing) if missing else f"{OK} All needed permissions"))
        # channels
        unset, gone, blind = [], [], []
        for key in CHANNEL_KEYS:
            cid = await self.bot.db.get(f"channel:{key}")
            if not cid:
                unset.append(key)
                continue
            ch = g.get_channel(int(cid))
            if ch is None:
                gone.append(key)
            elif isinstance(ch, discord.TextChannel):
                perms = ch.permissions_for(me)
                if not (perms.view_channel and perms.send_messages):
                    blind.append(f"{key} ({ch.mention})")
        out["Channels"].append(f"{OK} {len(CHANNEL_KEYS) - len(unset) - len(gone)} of {len(CHANNEL_KEYS)} channels set")
        if gone:
            out["Channels"].append(f"{BAD} Deleted channels still set: " + ", ".join(f"`{k}`" for k in gone))
        if blind:
            out["Channels"].append(f"{BAD} I can't see or talk in: " + ", ".join(blind))
        if unset:
            out["Channels"].append(f"{WARN} Not set: " + ", ".join(f"`{k}`" for k in unset[:40])
                                   + "\n-# Run `/setup auto`, then `/setup channel` for the rest. Unused features can stay empty.")
        # roles
        unset_r, gone_r, above = [], [], []
        for key in ROLE_KEYS:
            rid = await self.bot.db.get(f"role:{key}")
            if not rid:
                unset_r.append(key)
                continue
            role = g.get_role(int(rid))
            if role is None:
                gone_r.append(key)
            elif key in ASSIGNED_ROLES and role >= me.top_role:
                above.append(f"{role.mention}")
        out["Roles"].append(f"{OK} {len(ROLE_KEYS) - len(unset_r) - len(gone_r)} of {len(ROLE_KEYS)} roles set")
        if above:
            out["Roles"].append(f"{BAD} My role must be **above**: " + ", ".join(above) + " (Server Settings → Roles → drag me up)")
        if gone_r:
            out["Roles"].append(f"{BAD} Deleted roles still set: " + ", ".join(f"`{k}`" for k in gone_r))
        important = [k for k in ("staff", "management", "verified", "session_ping") if k in unset_r]
        if important:
            out["Roles"].append(f"{WARN} Important roles not set: " + ", ".join(f"`{k}`" for k in important))
        # services
        ai = self.bot.ai
        if ai and ai.enabled:
            try:
                resp = await ai.generate(system="Reply with: ok", prompt="ping", max_tokens=5, timeout=12)
                out["Services"].append(f"{OK} AI working ({resp.provider}, `{resp.model}`)")
            except Exception as e:   # noqa: BLE001
                out["Services"].append(f"{BAD} AI keys set but not answering: `{str(e)[:150]}`")
        else:
            out["Services"].append(f"{WARN} No AI keys — roasts, news and smart dispatch use built-in text")
        if not self.bot.erlc:
            out["Services"].append(f"{WARN} No `ERLC_SERVER_KEY` — live player count, joins/leaves and detections are off")
        elif self.bot.erlc_error:
            out["Services"].append(f"{BAD} ER:LC: {self.bot.erlc_error}")
        else:
            snap = self.bot.erlc_snap
            out["Services"].append(f"{OK} ER:LC connected" + (f" · {snap.current_players or len(snap.players)} in game" if snap else ""))
        try:
            import nacl  # noqa: F401
            nacl_ok = True
        except ImportError:
            nacl_ok = False
        from .voice import edge_tts, ffmpeg_path
        voice_bits = [("PyNaCl", nacl_ok), ("ffmpeg", bool(ffmpeg_path())), ("edge-tts", edge_tts is not None)]
        missing_v = [n for n, ok_ in voice_bits if not ok_]
        out["Services"].append(f"{OK} Voice radio ready" if not missing_v else f"{WARN} Voice radio missing: {', '.join(missing_v)}")
        import os
        links = [n for n, k in (("Bloxlink", "BLOXLINK_API_KEY"), ("RoVer", "ROVER_API_KEY")) if os.environ.get(k, "").strip()]
        out["Services"].append(f"{OK if links else WARN} Auto-verify keys: " + (", ".join(links) if links else
                               "none — add BLOXLINK_API_KEY / ROVER_API_KEY to .env to auto-verify linked members"))
        custom = sum(1 for v in ui.EMOJIS.values() if str(v).startswith("<"))
        out["Services"].append(f"{OK if custom else WARN} {custom} custom emojis loaded" + ("" if custom else " — run `/setup emojis`"))
        # panels that were never posted (or whose message/channel is gone)
        unposted = []
        for name, (ckey, _, label) in self.bot.panels.items():
            ref = await self.bot.db.get(f"panel:{name}")
            if not ref or g.get_channel(int(ref[0])) is None:
                unposted.append(name)
        if unposted:
            out.setdefault("Tips", []).append(f"{WARN} Panels not posted yet: " + ", ".join(f"`{n}`" for n in unposted[:30])
                                              + "\n-# Post one with `/panel send`, or all with `/panel send-all`.")
        if not await self.bot.db.get("channel:honeypot"):
            out.setdefault("Tips", []).append(f"{WARN} No honeypot yet — `/setup honeypot` catches spam bots and hacked accounts.")
        db_path = Path(self.bot.db.conn.execute("PRAGMA database_list").fetchone()[2])
        size = db_path.stat().st_size / 1024 if db_path.exists() else 0
        last = await self.bot.db.get("backup:last", 0)
        out["Services"].append(f"{OK} Database {size:.0f} KB · last backup "
                               + (f"<t:{int(last)}:R>" if last else "never (`/backups now`)"))
        return out

    @app_commands.command(name="setup-doctor", description="Health check: channels, roles, permissions, AI, ER:LC, voice")
    @app_commands.guild_only()
    @management_only()
    async def doctor(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        res = await self.checks()
        problems = sum(line.count(BAD) for lines in res.values() for line in lines)
        warns = sum(line.count(WARN) for lines in res.values() for line in lines)
        p = ui.Panel("doctor", accent_color=0xED4245 if problems else (0xFAA61A if warns else 0x3BA55D))
        p.title(f"{ui.e('shield')} Health Check", 2)
        p.text(f"**{problems}** problem(s) · **{warns}** warning(s)" if problems or warns else "Everything looks good!")
        for section, lines in res.items():
            if lines:
                p.text(f"### {section}\n" + "\n".join(lines)[:900])
        await ui.respond(interaction, p)

    # ================================================================ backups
    def make_backup(self) -> discord.File:
        """A consistent copy of the database (sqlite backup API), zipped."""
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M")
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "csrp.db"
            dest = sqlite3.connect(str(copy))
            try:
                self.bot.db.conn.backup(dest)
            finally:
                dest.close()
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
                z.write(copy, "csrp.db")
                z.writestr("README.txt", "California State Roleplay bot backup.\nTo restore: stop the bot, put csrp.db in the "
                                         "data/ folder (replace the old one), start the bot.\n")
        buf.seek(0)
        return discord.File(buf, filename=f"csrp-backup_{stamp}.zip")

    async def send_backup(self, reason: str) -> int:
        sent = 0
        targets = await self.targets()
        if not targets:
            return 0
        f = await asyncio.to_thread(self.make_backup)
        file_bytes, name = f.fp.read(), f.filename
        for target in targets:
            p = ui.card(f"{ui.e('log')} Database backup", banner="backup", footer=True, lines=[
                f"**Reason:** {reason}", f"**Time:** <t:{int(time.time())}:f>", f"**Size:** {len(file_bytes) / 1024:.0f} KB",
                "-# Keep this file private: it has your server's bot data (tickets, economy, shifts…)."])
            p.file(discord.File(io.BytesIO(file_bytes), filename=name))
            view, files = p.build(timeout=None)
            try:
                await target.send(view=view, files=files)
                sent += 1
            except discord.HTTPException as e:
                log.warning("Backup to %s failed: %s", target, e)
        await self.bot.db.set("backup:last", time.time())
        return sent

    async def targets(self) -> list:
        out = []
        ch = await self.bot.channel("backups")
        if ch:
            out.append(ch)
        if cfg("backups", "dm_owners", default=True):
            for uid in settings.owner_ids:
                user = self.bot.get_user(uid)
                if user is None:
                    try:
                        user = await self.bot.fetch_user(uid)
                    except discord.HTTPException:
                        continue
                out.append(user)
        return out

    @tasks.loop(minutes=30)
    async def backups(self) -> None:
        hours = float(cfg("backups", "every_hours", default=24) or 0)
        if hours <= 0:
            return
        last = float(await self.bot.db.get("backup:last", 0) or 0)
        if time.time() - last >= hours * 3600:
            n = await self.send_backup("automatic daily backup")
            log.info("Automatic backup sent to %d place(s)", n)

    @backups.before_loop
    async def _wait(self) -> None:
        await self.bot.wait_until_ready()
        await asyncio.sleep(60)

    @backups_group.command(name="now", description="Send a database backup now (to the owners' DMs and the backups channel)")
    @management_only()
    async def now(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        n = await self.send_backup(f"requested by {interaction.user}")
        if n == 0:
            return await ui.respond_text(interaction, "Nowhere to send it",
                                         "Put your user ID in `OWNER_IDS` in .env, or set `/setup channel backups`.", ok=False)
        await ui.respond_text(interaction, "Backup sent", f"Sent to {n} place(s).", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Maintenance(bot))
