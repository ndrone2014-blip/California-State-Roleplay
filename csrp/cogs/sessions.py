"""Sessions: live panel (players, queue, staff, status), start-up / shutdown / boost announcements and votes."""
from __future__ import annotations

import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, staff_only
from ..settings import cfg
from .erlc_tools import staff_in_game


class Sessions(commands.Cog):
    session = app_commands.Group(name="session", description="Server start-ups, shutdowns and votes", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.last_sig: Optional[tuple] = None
        self.last_refresh = 0.0
        bot.route("session", self.on_component)
        bot.register_panel("sessions", "sessions", self.panel, "Sessions (live)")

    # ---------------------------------------------------------------- live state
    async def state(self) -> dict:
        snap = self.bot.erlc_snap
        manual = await self.bot.db.get("session:state", {"status": "offline"})
        if self.bot.erlc is not None and self.bot.erlc_online is not None:
            players = (snap.current_players or len(snap.players)) if snap else 0
            queue = (snap.raw or {}).get("Queue") if snap else None
            return {"online": bool(snap and players > 0), "players": players,
                    "max": snap.max_players if snap else None,
                    "queue": len(queue) if isinstance(queue, list) else 0, "staff": len(staff_in_game(snap)), "live": True}
        return {"online": manual.get("status") == "online", "players": None, "max": None, "queue": None, "staff": None, "live": False}

    async def panel(self) -> ui.Panel:
        st = await self.state()
        votes = await self.bot.db.get("session:votes", None)
        p = ui.Panel("sessions")
        p.title(f"{ui.brand()} Sessions", 1)
        p.quote(cfg("sessions", "intro", default="Welcome to our sessions."))
        p.sep()
        owner = cfg("erlc", "owner", default="")
        p.text(f"### {ui.e('game')} In-Game Information\n"
               f"Server Name: `{cfg('erlc', 'server_name', default=ui.brand())}`\n"
               f"Server Join Code: `{cfg('erlc', 'join_code', default='')}`" + (f"\nServer Owner: `{owner}`" if owner else ""))
        p.sep()

        def pill(text: str, key: str) -> discord.ui.Button:
            return ui.button(text, ui.cid("session", "noop", key), disabled=True)

        if st["live"]:
            p.section(f"### {ui.e('people')} Player Count:", pill(f"{st['players']} Players" + (f" / {st['max']}" if st["max"] else ""), "p"))
            p.section(f"### {ui.e('queue')} In-Queue:", pill(f"{st['queue']} In Queue", "q"))
            p.section(f"### {ui.e('staff')} Staff In-Game:", pill(f"{st['staff']} Staff", "s"))
        else:
            p.text("-# Live player counts appear here once `ERLC_SERVER_KEY` is set in `.env`.")
        status = ui.button("Status: Online" if st["online"] else "Status: Offline", ui.cid("session", "noop", "status"),
                           style=discord.ButtonStyle.success if st["online"] else discord.ButtonStyle.danger,
                           emoji="csrp:online" if st["online"] else "csrp:offline", disabled=True)
        p.buttons(status, ui.link_button("Quick-Join", cfg("erlc", "quick_join_url", default=""), emoji="csrp:link"))
        vote_btn = None
        if votes and not st["online"]:
            vote_btn = ui.button(f"Vote for start-up ({len(votes.get('voters', []))}/{votes.get('needed')})",
                                 ui.cid("session", "vote"), style=discord.ButtonStyle.primary, emoji="csrp:check")
        p.buttons(ui.button("Session Notification", ui.cid("session", "ping"), emoji="csrp:bell"), vote_btn)
        if st["live"]:
            p.text(f"-# Updated <t:{int(time.time())}:R>")
        return p

    @commands.Cog.listener()
    async def on_erlc_snapshot(self, snap) -> None:
        st = await self.state()
        if st["players"] != getattr(self, "_last_players", object()):
            self._last_players = st["players"]
            try:
                await self._presence(st)
            except discord.HTTPException:
                pass
        sig = (st["online"], st["players"], st["queue"], st["staff"])
        # refresh when something changed, and at most every 30 s (each edit re-uploads the banner)
        if sig == self.last_sig or time.time() - self.last_refresh < 30:
            return
        was_online = self.last_sig[0] if self.last_sig else None
        self.last_sig, self.last_refresh = sig, time.time()
        await self.bot.refresh_panel("sessions")
        if was_online is True and not st["online"]:
            await self.bot.db.set("session:state", {"status": "offline", "at": time.time()})

    async def _presence(self, st: dict) -> None:
        """Watching "California State Roleplay | 12 People in Game"."""
        base = cfg("bot", "status", default=ui.brand())
        name = f"{base} | {st['players'] or 0} People in Game" if st["live"] else base
        await self.bot.change_presence(activity=discord.Activity(type=discord.ActivityType.watching, name=name[:128]))

    # ---------------------------------------------------------------- buttons
    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "ping":
            role = await self.bot.role("session_ping")
            member = interaction.user
            if role is None or not isinstance(member, discord.Member):
                return await ui.respond_text(interaction, "Not set up", "Staff need to set the `session_ping` role with /setup.", ok=False)
            try:
                if role in member.roles:
                    await member.remove_roles(role, reason="Session notifications off")
                    return await ui.respond_text(interaction, "Notifications off", f"You will no longer get {role.mention} pings.")
                await member.add_roles(role, reason="Session notifications on")
                await ui.respond_text(interaction, "Notifications on", f"You'll be pinged with {role.mention} when a session starts.", ok=True)
            except discord.Forbidden:
                await ui.respond_text(interaction, "Missing permissions", "My role must be above the session role.", ok=False)
        elif action == "vote":
            await self.cast_vote(interaction)
        else:
            await interaction.response.defer()

    async def cast_vote(self, interaction: discord.Interaction) -> None:
        votes = await self.bot.db.get("session:votes", None)
        if not votes:
            return await ui.respond_text(interaction, "No vote running", "There is no start-up vote right now.")
        voters: list[int] = votes.setdefault("voters", [])
        if interaction.user.id in voters:
            voters.remove(interaction.user.id)
            msg = "Your vote was removed."
        else:
            voters.append(interaction.user.id)
            msg = "Thanks for voting! You'll be pinged when the session starts."
        await self.bot.db.set("session:votes", votes)
        await ui.respond_text(interaction, "Vote recorded", f"{msg}\n**{len(voters)}/{votes['needed']}** votes.", ok=True)
        await self.bot.refresh_panel("sessions")
        if len(voters) >= votes["needed"] and not votes.get("reached"):
            votes["reached"] = True
            await self.bot.db.set("session:votes", votes)
            staff = await self.bot.role("management") or await self.bot.role("staff")
            await self.bot.log_to("session_logs", ui.card("Start-up vote reached", ok=True, lines=[
                f"**Votes:** {len(voters)}/{votes['needed']}", "A staff member can now run `/session startup`."]))
            channel = await self.bot.channel("sessions")
            if channel and staff:
                await channel.send(f"{staff.mention} the start-up vote reached **{len(voters)}** votes!",
                                   allowed_mentions=discord.AllowedMentions(roles=True), delete_after=3600)

    # ---------------------------------------------------------------- announcements
    async def announce(self, kind: str, text: str, by: discord.Member, *, ping_voters: bool = False) -> Optional[discord.Message]:
        channel = await self.bot.channel("sessions")
        if channel is None:
            return None
        ping = await self.bot.role("session_ping")
        banner = "sessions"
        p = ui.Panel(banner)
        mentions = []
        if ping and kind in {"startup", "boost"}:
            mentions.append(ping.mention)
        if ping_voters:
            votes = await self.bot.db.get("session:votes", None) or {}
            mentions += [f"<@{uid}>" for uid in votes.get("voters", [])]
        if mentions:
            p.text(" ".join(mentions)[:1900])
        p.quote(text)
        if kind != "shutdown":
            p.title(f"{ui.e('game')} Game Information", 3)
            p.quote(f"**Server Name:** {cfg('erlc', 'server_name', default=ui.brand())}\n"
                    + (f"**Server Owner:** {cfg('erlc', 'owner')}\n" if cfg("erlc", "owner", default="") else "")
                    + f"**Join Code:** {cfg('erlc', 'join_code', default='')}")
        p.text(f"-# {kind.title()} by {by.mention} • <t:{int(time.time())}:f>")
        p.sep()
        p.buttons(ui.link_button("Quick Join", cfg("erlc", "quick_join_url", default=""), emoji="csrp:link") if kind != "shutdown" else None,
                  ui.button("Session Notification", ui.cid("session", "ping"), emoji="csrp:bell"))
        view, files = p.build()
        msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(roles=True, users=True))
        await self.bot.db.execute("INSERT INTO sessions_log(kind, by_id, at, note) VALUES(?,?,?,?)", (kind, by.id, time.time(), text[:300]))
        await self.bot.log_to("session_logs", ui.card(f"{ui.e('clock')} Session {kind}", banner="sessions", footer=True, lines=[f"**By:** {by.mention}", f"**Message:** {msg.jump_url}"]))
        return msg

    @session.command(name="startup", description="Announce a server start-up (pings Session Notification)")
    @staff_only()
    async def startup(self, interaction: discord.Interaction, message: Optional[str] = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        msg = await self.announce("startup", message or cfg("sessions", "startup_text", default="A server start-up has been initiated!"),
                                  interaction.user, ping_voters=True)
        await self.bot.db.set("session:state", {"status": "online", "by": interaction.user.id, "at": time.time()})
        await self.bot.db.delete("session:votes")
        await self.bot.refresh_panel("sessions")
        if self.bot.erlc:
            try:
                await self.bot.erlc.run_command(f":m {cfg('sessions', 'startup_ingame', default='Session started! Welcome to California State Roleplay.')}")
            except Exception:
                pass
        await ui.respond_text(interaction, "Start-up announced" if msg else "Sessions channel not set",
                              msg.jump_url if msg else "Use /setup channel sessions.", ok=bool(msg))

    @session.command(name="shutdown", description="Announce a server shutdown")
    @staff_only()
    async def shutdown(self, interaction: discord.Interaction, message: Optional[str] = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        msg = await self.announce("shutdown", message or cfg("sessions", "shutdown_text", default="The server has been shut down."),
                                  interaction.user)
        await self.bot.db.set("session:state", {"status": "offline", "by": interaction.user.id, "at": time.time()})
        await self.bot.refresh_panel("sessions")
        await ui.respond_text(interaction, "Shutdown announced" if msg else "Sessions channel not set",
                              msg.jump_url if msg else "Use /setup channel sessions.", ok=bool(msg))

    @session.command(name="boost", description="Low on players? Ping Session Notification to fill the server")
    @staff_only()
    @app_commands.checks.cooldown(1, 900)
    async def boost(self, interaction: discord.Interaction, message: Optional[str] = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        msg = await self.announce("boost", message or cfg("sessions", "boost_text", default="The server needs players!"), interaction.user)
        await ui.respond_text(interaction, "Session boost sent" if msg else "Sessions channel not set",
                              msg.jump_url if msg else "Use /setup channel sessions.", ok=bool(msg))

    @session.command(name="vote", description="Start a start-up vote (adds a Vote button to the sessions panel)")
    @staff_only()
    async def vote(self, interaction: discord.Interaction, votes_needed: Optional[app_commands.Range[int, 1, 50]] = None):
        needed = votes_needed or int(cfg("sessions", "votes_needed", default=5))
        await self.bot.db.set("session:votes", {"needed": needed, "voters": [], "by": interaction.user.id, "at": time.time()})
        await interaction.response.defer(ephemeral=True, thinking=True)
        channel = await self.bot.channel("sessions")
        ping = await self.bot.role("session_ping")
        if channel:
            p = ui.Panel("sessions")
            if ping:
                p.text(ping.mention)
            p.title(f"{ui.e('check')} Session Vote", 2)
            p.quote(f"A start-up vote has begun! We need **{needed}** votes to start a session.\n"
                    "Press **Vote** below — voters are pinged when the session starts.")
            p.buttons(ui.button("Vote", ui.cid("session", "vote"), style=discord.ButtonStyle.primary, emoji="csrp:check"))
            view, files = p.build()
            await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(roles=True))
        await self.bot.refresh_panel("sessions")
        await ui.respond_text(interaction, "Vote started", f"{needed} votes needed.", ok=True)

    @session.command(name="history", description="Recent start-ups and shutdowns")
    @staff_only()
    async def history(self, interaction: discord.Interaction):
        rows = await self.bot.db.all("SELECT * FROM sessions_log ORDER BY id DESC LIMIT 15")
        lines = [f"`{r['kind']:<8}` <@{r['by_id']}> <t:{int(r['at'])}:R>" for r in rows]
        await ui.respond_text(interaction, "Session history", "\n".join(lines) or "No sessions yet.")


async def setup(bot: CSRPBot):
    await bot.add_cog(Sessions(bot))
