"""The bot: one server, Components V2 panels, persistent buttons routed by custom ID."""
from __future__ import annotations

import logging
import traceback
from typing import Awaitable, Callable, Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from . import ui
from .ai.manager import AIManager
from .db import Database
from .erlc.client import ERLCClient
from .settings import ASSETS, cfg, settings

log = logging.getLogger("csrp")

COGS = [
    "setup", "information", "verification", "sessions", "applications", "tickets", "marketplace",
    "economy", "levels", "challenge", "roast", "dispatch", "erlc_tools", "moderation", "shifts",
    "welcome", "help", "regulations", "roleplay", "staff", "giveaways", "suggestions", "departments",
    "logs", "antiping", "boosters", "events", "partnerships", "rpinfo", "voice", "news",
    "erlc_events", "maintenance", "appeals", "staff_tools", "community",
    "security", "session_tools", "rp_tools", "honeypot", "life", "erlc_plus", "crews", "guard",
]

# Channel and role keys used by /setup. key -> description
CHANNEL_KEYS = {
    "welcome": "Welcome messages for new members",
    "information": "Information / dashboard panel",
    "verification": "Verification panel",
    "sessions": "Sessions panel (live ER:LC status, start-ups, votes)",
    "applications": "Applications panel",
    "application_reviews": "Where staff review submitted applications",
    "assistance": "Support ticket panel",
    "ticket_category": "Category where ticket channels are created",
    "ticket_logs": "Ticket transcripts and logs",
    "marketplace": "Marketplace panel",
    "economy": "Economy / crypto market channel",
    "level_up": "Level-up announcements",
    "leaderboard": "Message challenge leaderboard",
    "roast": "AI roast chat",
    "dispatch": "Dispatch channel: report emergencies / talk to dispatch in plain English",
    "dispatch_board": "Incident cards (CAD) for units",
    "unit_board": "Live unit status board",
    "bolo": "BOLO announcements",
    "erlc_logs": "ER:LC join / kill / command logs",
    "mod_logs": "Moderation logs",
    "shift_logs": "Staff shift logs",
    "session_logs": "Session start-up / shutdown log",
    "bot_logs": "General bot logs (verifications, applications, economy admin)",
    "regulations": "Regulations panel (ER:LC rules, Discord rules, TOS…)",
    "records": "Arrest / citation / warning records log",
    "vehicles": "Vehicle registration log",
    "staff_updates": "Staff promotions, demotions and infractions",
    "loa": "Leave-of-absence requests (staff review)",
    "giveaways": "Giveaways",
    "suggestions": "Suggestions (members post here, the bot turns them into votes)",
    "stats_players": "Voice channel renamed to the live player count",
    "stats_members": "Voice channel renamed to the member count",
    "staff_team": "Live staff team list panel",
    "departments": "Departments panel (profiles + Apply buttons)",
    "goodbye": "Goodbye messages when members leave (can be the welcome channel)",
    "boosters": "Booster perks panel (and boost thank-you messages)",
    "events": "Public event announcements (/event create)",
    "partnerships": "Partnership panel (rules + Apply) and accepted partner ads",
    "partnership_reviews": "Where the partnership team reviews partnership forms",
    "shifts": "Staff shift panel and shift leaderboard",
    "staff_rules": "Staff rules panel (a staff-only channel)",
    "application_results": "Accepted / denied application results (members are also DMed)",
    "dashboard": "Dashboard panel (if not set, it goes in the information channel)",
    "partner_ads": "Accepted partners are advertised here (if not set: the partnerships channel)",
    "roleplay_info": "Roleplay Information panel (10-codes, regulations, CAD, callsigns...)",
    "news": "California Daily News: real LA & California news, posted daily",
    "erlc_joins": "Someone joined the ER:LC server (player card with avatar)",
    "erlc_leaves": "Someone left the ER:LC server",
    "erlc_detections": "Automatic RDM / team kill / spawn kill / NLR / combat log alerts",
    "modcalls": "In-game mod calls with Claim / Done buttons (staff channel)",
    "priority": "Priority & peacetime panel (live)",
    "priority_requests": "Where staff approve priority requests (optional, defaults to the mod calls channel)",
    "vehicle_alerts": "Restricted / banned vehicle alerts (optional, defaults to the detections channel)",
    "player_alerts": "'We need players!' alerts (optional, defaults to the sessions channel)",
    "status": "Bot & server status panel (live)",
    "erlc_kill_logs": "In-game kill logs (optional, defaults to erlc_logs)",
    "erlc_command_logs": "In-game command logs (optional, defaults to erlc_logs)",
    "heists": "Heist announcements (optional)",
    "appeals": "Ban appeals to review (Accept & unban / Deny)",
    "rosters": "Live department rosters panel",
    "trainings": "Department trainings with sign-ups",
    "server_stats": "Server stats panel (members, sessions, busiest hours)",
    "birthdays": "Happy birthday messages",
    "backups": "Daily database backups (private staff channel!)",
    "security": "Raid and alt-account alerts (falls back to mod logs)",
    "invites": "Who invited who + invite rewards (optional)",
    "milestones": "Member milestone celebrations (falls back to announcements / welcome)",
    "announcements": "Server announcements channel (used for milestones)",
    "session_schedule": "Session schedule panel (next 7 days, RSVPs)",
    "warrants": "Warrants issued / served (falls back to the dispatch board)",
    "court": "Court cases (judges take cases, verdicts)",
    "businesses": "Business directory panel",
    "honeypot": "Honeypot trap channel: anyone who types there is removed (/setup honeypot)",
}
ROLE_KEYS = {
    "verified": "Given after Roblox verification",
    "unverified": "Removed after verification (optional)",
    "session_ping": "Pinged when a session starts (Session Notification)",
    "modcall_ping": "Pinged for new in-game mod calls (optional, defaults to the staff role)",
    "staff": "Staff team: moderation, sessions, dispatch control",
    "management": "Management: reviews applications, economy admin",
    "support": "Answers General Support tickets",
    "high_rank": "Answers High Rank Support tickets",
    "senior_high_rank": "Answers Senior High Rank Support tickets",
    "dispatch_unit": "Allowed to register as a unit (optional; empty = anyone verified)",
    "member": "Given to every new member on join (optional)",
    "loa": "Given while a staff member is on leave of absence",
    "giveaway_ping": "Pinged when a giveaway starts (optional)",
    "leo": "Law enforcement (can file arrests/citations; optional)",
    "partnership_team": "Handles Partnership tickets",
    "department_heads": "Handles Department tickets (department command staff)",
    "event_ping": "Pinged when a public event is announced (optional)",
    "partner_ping": "Pinged when a new partner is posted (optional)",
    "news_ping": "Pinged when a new California Daily News edition is posted (optional)",
    "detection_ping": "Pinged on in-game detections (RDM, combat log...) (optional)",
    "staff_of_week": "Given to the Staff of the Week (optional)",
    "birthday": "Given for the day on someone's birthday (optional)",
    "judge": "Can take court cases and give verdicts",
    "business_owner": "Given to members who own a business (optional)",
    "booster_perks": "Extra role given to boosters for in-game perks (optional; boosters already have Discord's booster role)",
}

Handler = Callable[[discord.Interaction, list[str]], Awaitable[None]]


class CSRPBot(commands.Bot):
    def __init__(self) -> None:
        intents = discord.Intents.default()
        intents.members = True
        intents.message_content = True
        prefix = cfg("bot", "prefix", default="-")
        super().__init__(command_prefix=commands.when_mentioned_or(prefix), intents=intents, help_command=None,
                         case_insensitive=True, allowed_mentions=discord.AllowedMentions(everyone=False, roles=True, users=True))
        self.db = Database(settings.database_path)
        self.http_session: Optional[aiohttp.ClientSession] = None
        self.ai: Optional[AIManager] = None
        self.erlc: Optional[ERLCClient] = None
        self.routes: dict[str, Handler] = {}
        self.panels: dict[str, tuple] = {}
        # Latest ER:LC state, filled by the erlc_tools poller (shared by sessions, dispatch and logs).
        self.erlc_snap = None            # ServerSnapshot or None
        self.erlc_online: Optional[bool] = None
        self.erlc_error: str = ""

    # ------------------------------------------------------------------ startup
    async def setup_hook(self) -> None:
        self.http_session = aiohttp.ClientSession()
        await self.sync_emojis()
        self.ai = AIManager(settings.ai, lambda: self.http_session)
        if settings.erlc_server_key:
            self.erlc = ERLCClient(settings.erlc_server_key, self.http_session, settings.erlc_base_url, settings.erlc_global_key)
        for name in COGS:
            try:
                await self.load_extension(f"csrp.cogs.{name}")
            except Exception:
                log.exception("Failed to load cog %s", name)
        self.tree.on_error = self.on_app_command_error
        self._synced = False
        log.info("Loaded %d slash commands (%s)", len(self.tree.get_commands()),
                 ", ".join(sorted(c.name for c in self.tree.get_commands())))

    async def sync_commands(self) -> list[str]:
        """Register the slash commands in every server the bot is in (instant), so a missing or wrong
        GUILD_ID can't leave the server without commands. Returns a line per server for logs / -sync."""
        report = []
        for g in self.guilds:
            try:
                self.tree.copy_global_to(guild=g)
                synced = await self.tree.sync(guild=g)
                report.append(f"{g.name}: {len(synced)} commands")
                log.info("Synced %d slash commands to %s (%s)", len(synced), g.name, g.id)
            except discord.Forbidden:
                report.append(f"{g.name}: missing access — re-invite the bot with the applications.commands scope")
                log.error("No permission to add slash commands in %s. Re-invite the bot with the bot + "
                          "applications.commands scopes.", g.name)
            except discord.HTTPException as e:
                report.append(f"{g.name}: failed ({e.status}) {e.text[:200]}")
                log.error("Slash command sync failed in %s: %s %s", g.name, e.status, e.text)
        if not self.guilds:
            report.append("The bot isn't in any server yet — invite it first.")
            log.warning("The bot is not in any server: invite it, then restart or run -sync.")
        return report

    async def sync_emojis(self, *, replace: bool = False) -> int:
        """Upload assets/emojis/*.png and *.gif (animated) as application emojis (csrp_<name>) so every panel can use them.
        Application emojis belong to the bot, work in any channel and use none of the server's emoji slots."""
        folder = ASSETS / "emojis"
        if not folder.exists():
            return 0
        try:
            existing = {em.name: em for em in await self.fetch_application_emojis()}
        except discord.HTTPException as e:
            log.warning("Could not load application emojis: %s", e)
            return 0
        # When the pictures change (assets/emojis/VERSION is bumped) every emoji is replaced automatically.
        version_file = folder / "VERSION"
        version = version_file.read_text().strip() if version_file.exists() else "1"
        auto = False
        if not replace and await self.db.get("emoji_version") != version:
            replace = auto = True
        # the logo emoji is kept on automatic refreshes: its ID may be used in the bot's bio / About Me
        keep = {"csrp_logo"} if auto else set()
        made = 0
        files = sorted([*folder.glob("*.png"), *folder.glob("*.gif")])
        for img in files:
            name = f"csrp_{img.stem}"[:32]
            em = existing.get(name)
            try:
                if em is not None and replace and name not in keep:
                    await em.delete()
                    em = None
                if em is None:
                    em = await self.create_application_emoji(name=name, image=img.read_bytes())
                    made += 1
                ui.EMOJIS[img.stem] = str(em)
            except discord.HTTPException as e:
                log.warning("Could not upload emoji %s: %s", name, e)
        # remove holiday-hat emojis left over from older versions
        for old_name, old in existing.items():
            if old_name.endswith(("_xmas", "_spooky")):
                try:
                    await old.delete()
                except discord.HTTPException:
                    pass
        await self.db.set("emoji_version", version)
        if made:
            log.info("Uploaded %d custom emojis", made)
        return made

    async def close(self) -> None:
        if self.http_session:
            await self.http_session.close()
        await super().close()

    async def on_ready(self) -> None:
        log.info("Logged in as %s (%s)", self.user, self.user.id if self.user else "?")
        if not getattr(self, "_synced", True):
            self._synced = True
            await self.sync_commands()
        if not settings.guild_id:
            if self.guild:
                log.info("Running in %s (%s). Tip: put GUILD_ID=%s in .env to lock the bot to this server.",
                         self.guild.name, self.guild.id, self.guild.id)
        elif self.get_guild(settings.guild_id) is None:
            log.error("GUILD_ID (%s) doesn't match a server the bot is in — using %s instead. Fix GUILD_ID in .env.",
                      settings.guild_id, self.guilds[0].name if self.guilds else "none")
        others = [g.name for g in self.guilds if g.id != settings.guild_id]
        if settings.guild_id and others:
            log.warning("This bot is built for one server; it is also in: %s", ", ".join(others))
        sessions = self.get_cog("Sessions")
        if sessions is None:
            await self.change_presence(activity=discord.Activity(
                type=discord.ActivityType.watching, name=f'{cfg("bot", "status", default="California State Roleplay")} | 0 in-game'))

    async def on_guild_join(self, guild: discord.Guild) -> None:
        if not settings.guild_id or self.get_guild(settings.guild_id) is None:
            await self.sync_commands()
            return
        # One-server bot: leave any other server it gets added to (only once the real server is confirmed).
        if settings.guild_id and guild.id != settings.guild_id and self.get_guild(settings.guild_id) is not None:
            log.warning("Leaving %s: this bot only runs in California State Roleplay", guild.name)
            await guild.leave()

    # ------------------------------------------------------------------ server objects
    @property
    def guild(self) -> Optional[discord.Guild]:
        g = self.get_guild(settings.guild_id) if settings.guild_id else None
        return g or (self.guilds[0] if self.guilds else None)

    async def channel(self, key: str):
        cid = await self.db.get(f"channel:{key}")
        g = self.guild
        return g.get_channel(int(cid)) if cid and g else None

    async def channel_id(self, key: str) -> Optional[int]:
        cid = await self.db.get(f"channel:{key}")
        return int(cid) if cid else None

    async def role(self, key: str) -> Optional[discord.Role]:
        rid = await self.db.get(f"role:{key}")
        g = self.guild
        return g.get_role(int(rid)) if rid and g else None

    async def has_role(self, member: discord.abc.User, *keys: str, admin_ok: bool = True) -> bool:
        if not isinstance(member, discord.Member):
            return False
        if admin_ok and (member.guild_permissions.administrator or member.id in settings.owner_ids):
            return True
        ids = {r.id for r in member.roles}
        for k in keys:
            rid = await self.db.get(f"role:{k}")
            if rid and int(rid) in ids:
                return True
        return False

    async def is_staff(self, member) -> bool:
        return await self.has_role(member, "staff", "management", "high_rank", "senior_high_rank")

    async def is_management(self, member) -> bool:
        return await self.has_role(member, "management", "senior_high_rank")

    # old log keys -> the matching channel created by /logs setup (used when the old key isn't set)
    LOG_FALLBACK = {"mod_logs": "log_moderation", "ticket_logs": "log_tickets", "session_logs": "log_sessions",
                    "shift_logs": "log_shifts", "bot_logs": "log_bot", "application_logs": "log_applications"}

    async def log_to(self, key: str, panel: ui.Panel) -> Optional[discord.Message]:
        channel = await self.channel(key)
        if channel is None and key in self.LOG_FALLBACK:
            channel = await self.channel(self.LOG_FALLBACK[key])
        if channel is None and key == "application_logs":
            channel = await self.channel("bot_logs")
        if channel is None:
            return None
        try:
            view, files = panel.build()
            return await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as e:
            log.warning("Could not log to %s: %s", key, e)
            return None

    # ------------------------------------------------------------------ panels (/panel send <name>)
    def register_panel(self, name: str, channel_key: str, builder: Callable[[], Awaitable[ui.Panel]], label: str) -> None:
        self.panels[name] = (channel_key, builder, label)

    async def send_panel(self, name: str, channel=None) -> discord.Message:
        channel_key, builder, _ = self.panels[name]
        channel = channel or await self.channel(channel_key)
        if channel is None and channel_key == "dashboard":
            channel = await self.channel("information")
        if channel is None:
            raise LookupError(f"No channel set for `{channel_key}`. Use /setup channel first, or pick a channel.")
        panel = await builder()
        view, files = panel.build()
        msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        await self.db.set(f"panel:{name}", [channel.id, msg.id])
        return msg

    async def refresh_panel(self, name: str) -> bool:
        """Edit the posted panel in place (live panels: sessions, leaderboard, unit board, market)."""
        ref = await self.db.get(f"panel:{name}")
        g = self.guild
        if not ref or g is None or name not in self.panels:
            return False
        channel = g.get_channel(int(ref[0]))
        if channel is None:
            return False
        panel = await self.panels[name][1]()
        view, files = panel.build()
        try:
            await channel.get_partial_message(int(ref[1])).edit(view=view, attachments=files)
            return True
        except discord.NotFound:
            await self.db.delete(f"panel:{name}")
            return False
        except discord.HTTPException as e:
            log.warning("Could not refresh panel %s: %s", name, e)
            return False

    # ------------------------------------------------------------------ persistent component routing
    def route(self, area: str, handler: Handler) -> None:
        self.routes[area] = handler

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type not in (discord.InteractionType.component, discord.InteractionType.modal_submit):
            return
        custom_id = (interaction.data or {}).get("custom_id", "")
        parts = custom_id.split(":")
        if len(parts) < 2 or parts[0] != ui.PREFIX:
            return
        handler = self.routes.get(parts[1])
        if handler is None:
            return
        try:
            await handler(interaction, parts[2:])
        except Exception:
            log.exception("Component %s failed", custom_id)
            try:
                await ui.respond_text(interaction, "Something went wrong", "That action failed. It was logged for the developers.",
                                      ok=False)
            except discord.HTTPException:
                pass

    # ------------------------------------------------------------------ errors
    async def on_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        if isinstance(error, app_commands.CheckFailure):
            msg = "You don't have permission to use this command."
        elif isinstance(error, app_commands.CommandOnCooldown):
            msg = f"Slow down! Try again in {error.retry_after:.0f}s."
        else:
            msg = "That command failed. It was logged."
            log.error("Slash command error: %s", "".join(traceback.format_exception(error)))
        try:
            await ui.respond_text(interaction, "Unable to do that", msg, ok=False)
        except discord.HTTPException:
            pass

    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError) -> None:
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.CommandOnCooldown):
            await ctx.reply(f"⏳ Slow down! Try again in **{error.retry_after:.0f}s**.", mention_author=False, delete_after=8)
            return
        if isinstance(error, (commands.MissingRequiredArgument, commands.BadArgument)):
            usage = f"{ctx.clean_prefix}{ctx.command.qualified_name} {ctx.command.signature}" if ctx.command else ""
            await ctx.reply(f"❌ {error}\nUsage: `{usage}`", mention_author=False)
            return
        if isinstance(error, commands.CheckFailure):
            await ctx.reply("❌ You don't have permission to use this.", mention_author=False)
            return
        log.error("Command error: %s", "".join(traceback.format_exception(error)))
        await ctx.reply("⚠️ That command failed. It was logged.", mention_author=False)


def staff_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        return await interaction.client.is_staff(interaction.user)
    return app_commands.check(predicate)


def management_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        return await interaction.client.is_management(interaction.user)
    return app_commands.check(predicate)
