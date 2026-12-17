"""/setup (channels, roles, self-roles, level rewards) and /panel send."""
from __future__ import annotations

import asyncio
import re
import unicodedata
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import ui
from ..bot import CHANNEL_KEYS, ROLE_KEYS, CSRPBot
from ..settings import ASSETS



# channel name (emojis and "|" removed) -> /setup key. The first channel that matches wins.
AUTO_CHANNELS: dict[str, list[str]] = {
    "verification": ["verify", "verification", "verify-here"],
    "welcome": ["welcome", "welcomes", "arrivals"],
    "goodbye": ["goodbye", "goodbyes", "leaves", "departures"],
    "dashboard": ["dashboard"],
    "modcalls": ["mod-calls", "modcalls", "mod-call", "staff-calls"],
    "priority": ["priority", "priority-status", "peacetime"],
    "priority_requests": ["priority-requests", "priority-request"],
    "vehicle_alerts": ["vehicle-alerts", "vehicle-checks", "restricted-vehicles"],
    "player_alerts": ["player-alerts", "players-needed", "need-players"],
    "status": ["status", "bot-status", "server-status"],
    "erlc_kill_logs": ["kill-logs", "killlogs", "erlc-kill-logs"],
    "erlc_command_logs": ["command-logs", "commandlogs", "erlc-command-logs"],
    "heists": ["heists", "heist", "crime-news"],
    "information": ["information", "info", "server-info"],
    "sessions": ["sessions", "session", "ssu", "session-status"],
    "regulations": ["regulations", "rules", "server-rules"],
    "boosters": ["booster-perks", "boosters", "boost-perks", "booster"],
    "applications": ["applications", "apply"],
    "application_results": ["staff-app-results", "app-results", "application-results", "results"],
    "application_reviews": ["application-reviews", "app-reviews", "applications-review"],
    "giveaways": ["giveaways", "giveaway"],
    "assistance": ["support", "assistance", "tickets", "help-desk"],
    "events": ["public-events", "events", "event"],
    "marketplace": ["marketplace", "shop", "store"],
    "roast": ["roast-chat", "roast", "roasts"],
    "partnerships": ["partnership-apply", "partnership-info", "partnerships", "partner"],
    "partner_ads": ["partner-ads", "partners", "partnership-announcements"],
    "partnership_reviews": ["partnership-reviews", "partner-reviews"],
    "staff_rules": ["staff-rules"],
    "shifts": ["staff-shifts", "shifts", "shift"],
    "staff_updates": ["staff-updates", "promotions", "staff-announcements"],
    "ticket_logs": ["ticket-logs", "ticket-transcripts", "transcripts"],
    "level_up": ["level-ups", "levels", "level-up", "leveling", "cmds", "bot-commands", "commands"],
    "leaderboard": ["leaderboard", "message-leaderboard"],
    "suggestions": ["suggestions", "suggest"],
    "economy": ["economy", "crypto", "market"],
    "dispatch": ["dispatch", "911", "dispatch-chat"],
    "dispatch_board": ["dispatch-board", "cad", "incidents"],
    "unit_board": ["unit-board", "units", "unit-status"],
    "bolo": ["bolo", "bolos"],
    "departments": ["departments", "department-info"],
    "staff_team": ["staff-team", "staff-list"],
    "loa": ["loa", "leave-of-absence", "loa-requests"],
    "records": ["records", "arrest-records", "arrests"],
    "vehicles": ["vehicles", "vehicle-registration"],
    "erlc_logs": ["erlc-logs", "ingame-logs", "game-logs", "kill-logs"],
    "mod_logs": ["mod-logs", "moderation-logs"],
    "shift_logs": ["shift-logs"],
    "session_logs": ["session-logs"],
    "bot_logs": ["bot-logs", "logs"],
    "roleplay_info": ["roleplay-info", "rp-info", "roleplay-information", "rp-information"],
    "news": ["la-news", "news", "los-angeles-news", "newspaper"],
    "erlc_joins": ["erlc-joins", "join-logs", "game-joins", "in-game-joins", "player-joins", "joins"],
    "erlc_leaves": ["erlc-leaves", "leave-logs", "game-leaves", "in-game-leaves", "player-leaves", "leaves"],
    "erlc_detections": ["detections", "erlc-detections", "rdm-logs", "rdm-alerts", "game-alerts", "anticheat", "rdm"],
    "appeals": ["appeals", "ban-appeals", "appeal-reviews"],
    "rosters": ["rosters", "roster", "department-roster", "department-rosters"],
    "trainings": ["trainings", "training", "training-schedule"],
    "server_stats": ["server-stats", "stats", "statistics"],
    "birthdays": ["birthdays", "birthday"],
    "backups": ["backups", "bot-backups"],
    "security": ["security", "security-alerts", "raid-alerts", "alerts"],
    "invites": ["invites", "invite-logs", "invite-tracker"],
    "milestones": ["milestones"],
    "announcements": ["announcements", "announcement", "news-and-updates"],
    "session_schedule": ["session-schedule", "schedule", "sessions-schedule"],
    "warrants": ["warrants", "warrant"],
    "court": ["court", "courthouse", "court-cases"],
    "businesses": ["businesses", "business", "business-directory"],
    "honeypot": ["honeypot", "do-not-type", "dont-type", "do-not-talk", "trap"],
}


def clean_name(name: str) -> str:
    """'📜 | staff-rules' -> 'staff-rules'"""
    name = unicodedata.normalize("NFKC", name).lower()
    name = re.sub(r"[^a-z0-9\- ]", "", name).strip(" -")
    return re.sub(r"[ \-]+", "-", name)


def _choices(keys: dict, current: str) -> list[app_commands.Choice[str]]:
    cur = current.lower()
    return [app_commands.Choice(name=f"{k} — {v}"[:100], value=k) for k, v in keys.items()
            if cur in k or cur in v.lower()][:25]


@app_commands.default_permissions(administrator=True)
class Setup(commands.GroupCog, group_name="setup", group_description="Configure the bot for California State Roleplay"):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.theme_watch.start()

    async def cog_load(self) -> None:
        from .. import themes
        themes.OVERRIDE = await self.bot.db.get("theme:mode") or None

    def cog_unload(self) -> None:
        self.theme_watch.cancel()

    async def refresh_all_panels(self) -> int:
        n = 0
        for name in list(self.bot.panels):
            try:
                if await self.bot.refresh_panel(name):
                    n += 1
            except Exception:   # noqa: BLE001 - one broken panel must not stop the rest
                pass
            await asyncio.sleep(1.5)
        return n

    @tasks.loop(minutes=30)
    async def theme_watch(self) -> None:
        """When a holiday starts or ends, every posted panel is re-drawn with the new banners."""
        from .. import themes
        now = ui.current_theme() or "none"
        art = str(themes.VERSION)      # bumped when the banner artwork changes -> every posted panel gets the new banners
        if await self.bot.db.get("theme:last") != now or await self.bot.db.get("banners:version") != art:
            await self.bot.db.set("theme:last", now)
            await self.bot.db.set("banners:version", art)
            await self.refresh_all_panels()

    @theme_watch.before_loop
    async def _theme_wait(self) -> None:
        await self.bot.wait_until_ready()
        await asyncio.sleep(30)

    @app_commands.command(name="verify-sync", description="Verify everyone who is linked with Bloxlink/RoVer or already has the verified role")
    async def verify_sync(self, interaction: discord.Interaction):
        cog = self.bot.get_cog("Verification")
        if cog is None:
            return await ui.respond_text(interaction, "Verification is off", ok=False)
        await interaction.response.defer(ephemeral=True, thinking=True)
        checked, done = await cog.sync_all()
        await ui.respond_text(interaction, "Verification sync done", f"Checked **{checked}** unverified member(s), verified **{done}**."
                              + ("\n-# Add `BLOXLINK_API_KEY` / `ROVER_API_KEY` to .env to find more links." if done < checked else ""),
                              ok=True)

    @app_commands.command(name="honeypot", description="Create the honeypot trap channel and post its warning")
    async def honeypot(self, interaction: discord.Interaction, existing_channel: Optional[discord.TextChannel] = None):
        g = interaction.guild
        await interaction.response.defer(ephemeral=True, thinking=True)
        ch = existing_channel
        if ch is None:
            try:
                ch = await g.create_text_channel("🍯・do-not-type", position=0, reason="Honeypot trap channel",
                                                 topic="Trap for spam bots and hacked accounts. Do NOT type here.",
                                                 overwrites={g.me: discord.PermissionOverwrite(view_channel=True, send_messages=True,
                                                                                              manage_messages=True)})
            except discord.Forbidden:
                return await ui.respond_text(interaction, "Missing permission", "I need **Manage Channels**.", ok=False)
        await self.bot.db.set("channel:honeypot", ch.id)
        try:
            await self.bot.send_panel("honeypot", ch)
        except Exception:   # noqa: BLE001
            pass
        me = g.me.guild_permissions
        warn = "" if (me.ban_members or me.administrator) else "\n⚠️ Give me **Ban Members** so I can remove spammers."
        await ui.respond_text(interaction, "Honeypot ready", f"{ch.mention} is the trap. Anyone who isn't staff and types there is "
                              f"removed automatically (`[honeypot] action` in config.toml: softban / ban / kick / timeout).{warn}\n"
                              "-# Keep it visible to everyone near the top: bots post in the first channels they see.", ok=True)

    @app_commands.command(name="theme", description="Holiday banners: automatic by date, off, or force one")
    @app_commands.choices(theme=[app_commands.Choice(name=n, value=v) for v, n in (
        ("auto", "Automatic (by date)"), ("off", "Off (normal banners)"), ("christmas", "Christmas"), ("newyear", "New Year"),
        ("valentines", "Valentine's Day"), ("july4", "4th of July"), ("halloween", "Halloween"), ("thanksgiving", "Thanksgiving"))])
    async def theme(self, interaction: discord.Interaction, theme: app_commands.Choice[str]):
        from .. import themes
        await interaction.response.defer(ephemeral=True, thinking=True)
        if theme.value == "auto":
            await self.bot.db.delete("theme:mode")
            themes.OVERRIDE = None
        else:
            await self.bot.db.set("theme:mode", theme.value)
            themes.OVERRIDE = theme.value
        now = ui.current_theme()
        await self.bot.db.set("theme:last", now or "none")
        n = await self.refresh_all_panels()
        dates = ("\n**Automatic dates:** Christmas Dec 1–30 · New Year Dec 31–Jan 3 · Valentine's Feb 7–14 · 4th of July Jul 1–7 · "
                 "Halloween Oct 15–31 · Thanksgiving Nov 20–30")
        await ui.respond_text(interaction, "Theme updated", f"**Now showing:** {themes.NAMES.get(now, 'normal banners')}\n"
                              f"Re-drew {n} posted panel(s) with the new banners." + dates, ok=True)

    # -------- tools that live in other modules (kept under /setup so they don't use extra slash-command slots)
    @app_commands.command(name="doctor", description="Health check: channels, roles, permissions, AI, ER:LC, voice")
    async def doctor(self, interaction: discord.Interaction):
        cog = self.bot.get_cog("Maintenance")
        if cog is None:
            return await ui.respond_text(interaction, "Not loaded", "The maintenance module isn't loaded.", ok=False)
        await cog.doctor(interaction)

    @app_commands.command(name="test", description="Preview the welcome / goodbye / DM tour or the boost thank-you message")
    @app_commands.choices(what=[app_commands.Choice(name="Welcome, goodbye & DM tour", value="welcome"),
                                app_commands.Choice(name="Server boost thank-you", value="boost")])
    async def test(self, interaction: discord.Interaction, what: app_commands.Choice[str]):
        cog = self.bot.get_cog("Welcome" if what.value == "welcome" else "Boosters")
        if cog is None:
            return await ui.respond_text(interaction, "Not loaded", ok=False)
        await (cog.welcome_test(interaction) if what.value == "welcome" else cog.boost_test(interaction))

    @app_commands.command(name="ai-status", description="Check the AI keys (roasts, tickets, news, dispatch)")
    async def ai_status(self, interaction: discord.Interaction):
        cog = self.bot.get_cog("Roast")
        if cog is None:
            return await ui.respond_text(interaction, "Not loaded", ok=False)
        await cog.roast_status(interaction)

    @app_commands.command(name="channel", description="Set the channel used for a feature")
    @app_commands.describe(key="Start typing: dispatch, sessions, roast, regulations…")
    async def channel(self, interaction: discord.Interaction, key: str, channel: discord.abc.GuildChannel):
        if key not in CHANNEL_KEYS:
            return await ui.respond_text(interaction, "Unknown key", "Pick a key from the list.", ok=False)
        if key == "ticket_category" and not isinstance(channel, discord.CategoryChannel):
            return await ui.respond_text(interaction, "Pick a category", "`ticket_category` must be a channel category.", ok=False)
        if key.startswith("stats_") and not isinstance(channel, discord.VoiceChannel):
            return await ui.respond_text(interaction, "Pick a voice channel", "Stats channels must be voice channels.", ok=False)
        await self.bot.db.set(f"channel:{key}", channel.id)
        await ui.respond_text(interaction, "Channel saved", f"**{key}** → {channel.mention}", ok=True)

    @channel.autocomplete("key")
    async def _channel_keys(self, interaction: discord.Interaction, current: str):
        return _choices(CHANNEL_KEYS, current)

    @app_commands.command(name="auto", description="Set every channel automatically by matching your channel names")
    @app_commands.describe(overwrite="Also replace channels that are already set (default: only fill the ones that say 'not set')")
    async def auto(self, interaction: discord.Interaction, overwrite: bool = False):
        g = interaction.guild
        by_name: dict[str, discord.abc.GuildChannel] = {}
        for ch in sorted(g.text_channels + list(g.voice_channels), key=lambda c: c.position):
            by_name.setdefault(clean_name(ch.name), ch)
        done, kept, missing = [], [], []
        for key, names in AUTO_CHANNELS.items():
            current = await self.bot.db.get(f"channel:{key}")
            if current and g.get_channel(int(current)) and not overwrite:
                kept.append(key)
                continue
            match = next((by_name[n] for n in names if n in by_name), None)
            if match is None:
                missing.append(key)
                continue
            await self.bot.db.set(f"channel:{key}", match.id)
            done.append(f"**{key}** → {match.mention}")
        # ticket category: a category with "ticket" in its name
        if overwrite or not await self.bot.db.get("channel:ticket_category"):
            cat = next((c for c in g.categories if "ticket" in clean_name(c.name)), None)
            if cat:
                await self.bot.db.set("channel:ticket_category", cat.id)
                done.append(f"**ticket_category** → {cat.name}")
        p = ui.card(f"{ui.e('check')} Auto setup", banner="dashboard", footer=True, ok=True)
        p.text("**Set:**\n" + ("\n".join(done) or "-# nothing new"))
        if kept:
            p.text(f"-# Already set (kept): {', '.join(kept)}")
        if missing:
            p.text("**No matching channel found for:** " + ", ".join(f"`{k}`" for k in missing)
                   + "\n-# Make a channel with one of those names, or use `/setup channel`. Log channels: `/logs setup`.")
        p.text("-# Then post everything with `/panel send-all`.")
        await ui.respond(interaction, p)

    @app_commands.command(name="role", description="Set the role used for a feature")
    async def role(self, interaction: discord.Interaction, key: str, role: discord.Role):
        if key not in ROLE_KEYS:
            return await ui.respond_text(interaction, "Unknown key", "Pick a key from the list.", ok=False)
        await self.bot.db.set(f"role:{key}", role.id)
        await ui.respond_text(interaction, "Role saved", f"**{key}** → {role.mention}", ok=True)

    @role.autocomplete("key")
    async def _role_keys(self, interaction: discord.Interaction, current: str):
        return _choices(ROLE_KEYS, current)

    @app_commands.command(name="emojis", description="Add the CSRP custom emojis to this server so members can use them too")
    @app_commands.choices(which=[app_commands.Choice(name="Core set (logo, siren, police, fire, EMS, star, palm…)", value="core"),
                                 app_commands.Choice(name="All of them", value="all")])
    async def emojis(self, interaction: discord.Interaction, which: str = "core"):
        await interaction.response.defer(ephemeral=True, thinking=True)
        folder = ASSETS / "emojis"
        core = ["logo", "star", "palm", "siren", "police", "fire", "ems", "check", "cross", "staff", "money", "gavel", "car", "radio"]
        names = core if which == "core" else sorted(p.stem for p in folder.glob("*.png"))
        have = {em.name for em in interaction.guild.emojis}
        added, failed = [], []
        for n in names:
            path = folder / f"{n}.png"
            ename = f"csrp_{n}"
            if ename in have or not path.exists():
                continue
            try:
                em = await interaction.guild.create_custom_emoji(name=ename, image=path.read_bytes(), reason="CSRP emoji set")
                added.append(str(em))
            except discord.HTTPException as e:
                failed.append(f"{n} ({e.text or e.status})")
                if e.code == 30008:   # maximum number of emojis reached
                    break
        await ui.respond_text(interaction, "Server emojis", (f"Added: {' '.join(added)}" if added else "Nothing new to add.")
                              + (f"\nFailed: {', '.join(failed)}" if failed else ""), ok=not failed)

    @app_commands.command(name="emojis-refresh", description="Re-upload the bot's custom emojis after editing assets/emojis")
    async def emojis_refresh(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        n = await self.bot.sync_emojis(replace=True)
        await ui.respond_text(interaction, "Emojis refreshed", f"Re-uploaded {n} emojis. Run `/panel send-all` to update the panels.",
                              ok=True)

    @app_commands.command(name="clear", description="Remove a channel or role setting")
    @app_commands.describe(key="A channel or role key, e.g. roast or session_ping")
    async def clear(self, interaction: discord.Interaction, key: str):
        await self.bot.db.delete(f"channel:{key}")
        await self.bot.db.delete(f"role:{key}")
        await ui.respond_text(interaction, "Cleared", f"`{key}` is no longer set.", ok=True)

    @app_commands.command(name="view", description="Show everything that is configured")
    async def view(self, interaction: discord.Interaction):
        lines_c = []
        for k in CHANNEL_KEYS:
            cid = await self.bot.db.get(f"channel:{k}")
            lines_c.append(f"`{k}` {ui.ch(cid)}")
        lines_r = []
        for k in ROLE_KEYS:
            rid = await self.bot.db.get(f"role:{k}")
            lines_r.append(f"`{k}` {f'<@&{rid}>' if rid else '`not set`'}")
        selfroles = await self.bot.db.get("selfroles", [])
        levelroles = await self.bot.db.get("levelroles", {})
        p = ui.Panel("dashboard")
        p.title(f"{ui.e('lock')} Bot configuration")
        p.text("**Channels**\n" + "\n".join(lines_c))
        p.sep()
        p.text("**Roles**\n" + "\n".join(lines_r))
        p.sep()
        p.text("**Self roles**\n" + ("\n".join(f"{s.get('emoji') or '•'} <@&{s['role_id']}> — {s['label']}" for s in selfroles) or "None"))
        p.text("**Level rewards**\n" + ("\n".join(f"Level {lv}: <@&{rid}>" for lv, rid in sorted(levelroles.items(), key=lambda x: int(x[0])))
                                       or "None"))
        ai = self.bot.ai.status() if self.bot.ai else []
        p.sep()
        p.text("**Services**\n"
               f"ER:LC API: {'✅ server key set' if self.bot.erlc else '❌ no ERLC_SERVER_KEY in .env'}\n"
               f"AI: {', '.join(f'{n} ({s})' for n, _, s in ai) or '❌ no AI keys in .env (dispatch still works without AI)'}")
        await ui.respond(interaction, p)

    @app_commands.command(name="selfrole-add", description="Add a role to the Self-Roles dropdown")
    async def selfrole_add(self, interaction: discord.Interaction, role: discord.Role, label: str,
                           emoji: Optional[str] = None, description: Optional[str] = None):
        roles = await self.bot.db.get("selfroles", [])
        if len(roles) >= 25:
            return await ui.respond_text(interaction, "Too many", "The dropdown holds 25 roles at most.", ok=False)
        roles = [r for r in roles if r["role_id"] != role.id] + [
            {"role_id": role.id, "label": label[:80], "emoji": emoji, "description": (description or "")[:100]}]
        await self.bot.db.set("selfroles", roles)
        await ui.respond_text(interaction, "Self role added", f"{role.mention} is now in the Self-Roles dropdown. "
                              "Run `/panel send information` again to refresh the panel.", ok=True)

    @app_commands.command(name="selfrole-remove", description="Remove a role from the Self-Roles dropdown")
    async def selfrole_remove(self, interaction: discord.Interaction, role: discord.Role):
        roles = [r for r in await self.bot.db.get("selfroles", []) if r["role_id"] != role.id]
        await self.bot.db.set("selfroles", roles)
        await ui.respond_text(interaction, "Self role removed", role.mention, ok=True)

    @app_commands.command(name="levelrole", description="Give a role when members reach a level (role empty = remove)")
    async def levelrole(self, interaction: discord.Interaction, level: app_commands.Range[int, 1, 500],
                        role: Optional[discord.Role] = None):
        roles = await self.bot.db.get("levelroles", {})
        if role is None:
            roles.pop(str(level), None)
        else:
            roles[str(level)] = role.id
        await self.bot.db.set("levelroles", roles)
        await ui.respond_text(interaction, "Level reward saved",
                              f"Level **{level}** → {role.mention if role else 'no role'}", ok=True)


class Panels(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot

    panel = app_commands.Group(name="panel", description="Post the bot's panels", default_permissions=discord.Permissions(administrator=True))

    @panel.command(name="send", description="Post a panel (to its /setup channel, or the channel you pick)")
    async def send(self, interaction: discord.Interaction, name: str, channel: Optional[discord.TextChannel] = None):
        if name not in self.bot.panels:
            return await ui.respond_text(interaction, "Unknown panel", f"Choose one of: {', '.join(self.bot.panels)}", ok=False)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            msg = await self.bot.send_panel(name, channel)
        except LookupError as e:
            return await ui.respond_text(interaction, "Channel not set", str(e), ok=False)
        except discord.Forbidden:
            return await ui.respond_text(interaction, "Missing permissions", "I can't post in that channel.", ok=False)
        await ui.respond_text(interaction, "Panel posted", f"**{self.bot.panels[name][2]}** → {msg.jump_url}", ok=True)

    @send.autocomplete("name")
    async def _names(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f"{n} — {v[2]}"[:100], value=n) for n, v in self.bot.panels.items()
                if current.lower() in n][:25]

    @panel.command(name="send-all", description="Post every panel to its /setup channel")
    async def send_all(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        done, skipped = [], []
        for name in self.bot.panels:
            try:
                await self.bot.send_panel(name)
                done.append(name)
            except (LookupError, discord.HTTPException):
                skipped.append(name)
        await ui.respond_text(interaction, "Panels posted",
                              f"Posted: {', '.join(done) or 'none'}\nSkipped (no channel set): {', '.join(skipped) or 'none'}", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Setup(bot))
    await bot.add_cog(Panels(bot))
