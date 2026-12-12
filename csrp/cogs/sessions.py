"""Sessions: live panel (players, queue, staff, status), start-up / shutdown / boost announcements and votes."""
from __future__ import annotations

import asyncio
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, staff_only
from ..settings import cfg
from ..util import fmt_duration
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
        manual = await self.bot.db.get("session:state", {"status": "offline"})
        if st["online"]:
            since = manual.get("at") if manual.get("status") == "online" else None
            host = manual.get("by") if manual.get("status") == "online" else None
            p.text(f"## {ui.e('live')} Session Active\n"
                   + (f"Started <t:{int(since)}:R>" if since else "The server is up and running")
                   + (f" · hosted by <@{host}>" if host else "") + " — hop in!")
        else:
            last = manual.get("at")
            p.text(f"## {ui.e('offair')} No Active Session\n"
                   + (f"Last session ended <t:{int(last)}:R>. " if last and manual.get("status") == "offline" else "")
                   + "Turn on **Session Notification** to be pinged at the next start-up.")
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
        p.buttons(status, ui.link_button("Quick-Join", ui.quick_join_url(), emoji="csrp:link"))
        vote_btn = None
        if votes and not st["online"]:
            vote_btn = ui.button(f"Vote for start-up ({len(votes.get('voters', []))}/{votes.get('needed')})",
                                 ui.cid("session", "vote"), style=discord.ButtonStyle.primary, emoji="csrp:check")
        p.buttons(ui.button("Session Notification", ui.cid("session", "ping"), emoji="csrp:bell"), vote_btn,
                  ui.button("Spot Alert", ui.cid("spot", "toggle"), emoji="csrp:queue") if cfg("spot_alerts", "enabled", default=True)
                  else None)
        if st["live"]:
            p.text(f"-# Updated <t:{int(time.time())}:R>")
        return p

    @commands.Cog.listener()
    async def on_erlc_snapshot(self, snap) -> None:
        st = await self.state()
        # update when the count changes, and every 5 minutes anyway (Discord drops the status after reconnects)
        if st["players"] != getattr(self, "_last_players", object()) or time.time() - getattr(self, "_last_presence", 0) > 300:
            self._last_players = st["players"]
            self._last_presence = time.time()
            try:
                await self._presence(st)
            except discord.HTTPException:
                pass
        if st["players"]:
            state = await self.bot.db.get("session:state", {})
            if state.get("status") == "online" and st["players"] > (state.get("peak") or 0):
                state["peak"] = st["players"]
                await self.bot.db.set("session:state", state)
        sig = (st["online"], st["players"], st["queue"], st["staff"])
        # refresh when something changed, and at most every 30 s (each edit re-uploads the banner)
        if sig == self.last_sig or time.time() - self.last_refresh < 30:
            return
        was_online = self.last_sig[0] if self.last_sig else None
        self.last_sig, self.last_refresh = sig, time.time()
        await self.bot.refresh_panel("sessions")
        if was_online is True and not st["online"]:
            ended = await self.bot.db.get("session:state", {}) or {}
            await self.bot.db.set("session:state", {"status": "offline", "at": time.time()})
            if ended.get("status") == "online":
                self.bot.dispatch("session_ended", ended, None)

    async def _presence(self, st: Optional[dict] = None) -> None:
        """Watching "California State Roleplay | 12 in-game" (the real ER:LC player count)."""
        st = st or await self.state()
        base = cfg("bot", "status", default=ui.brand())
        players = st["players"] if st.get("live") else (None)
        if players is None:
            players = 0
        fmt = str(cfg("bot", "status_format", default="{base} | {players} in-game"))
        name = fmt.format(base=base, players=players, max=st.get("max") or "?", queue=st.get("queue") or 0)
        await self.bot.change_presence(activity=discord.Activity(type=discord.ActivityType.watching, name=name[:128]))

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        try:
            await asyncio.sleep(2)   # after the bot's own start-up work
            await self._presence()
        except discord.HTTPException:
            pass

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
        state = await self.bot.db.get("session:state", {})
        banner = {"startup": "session_started", "shutdown": "session_ended", "boost": "sessions"}.get(kind, "sessions")
        color = {"startup": 0x3BA55D, "shutdown": 0xED4245, "boost": 0xFAA61A}.get(kind)
        p = ui.Panel(banner, accent_color=color)
        mentions = []
        if ping and kind in {"startup", "boost"}:
            mentions.append(ping.mention)
        if ping_voters:
            votes = await self.bot.db.get("session:votes", None) or {}
            mentions += [f"<@{uid}>" for uid in votes.get("voters", [])]
        if mentions:
            p.text(" ".join(mentions)[:1900])
        now = int(time.time())
        if kind == "startup":
            p.text(f"## {ui.e('live')} Session Started\n**Status:** {ui.e('online')} Online · **Host:** {by.mention} · <t:{now}:R>")
        elif kind == "shutdown":
            started = state.get("at") if state.get("status") == "online" else None
            dur = fmt_duration(now - started) if started else None
            p.text(f"## {ui.e('offair')} Session Ended\n**Status:** {ui.e('offline')} Offline · **Ended by:** {by.mention} · <t:{now}:R>")
        else:
            p.text(f"## {ui.e('siren_live')} Session Boost\n**Status:** {ui.e('online')} Online · we need more players!")
        p.quote(text)
        if kind != "shutdown":
            p.title(f"{ui.e('game')} Game Information", 3)
            st = await self.state()
            p.quote(f"**Server Name:** {cfg('erlc', 'server_name', default=ui.brand())}\n"
                    + (f"**Server Owner:** {cfg('erlc', 'owner')}\n" if cfg("erlc", "owner", default="") else "")
                    + f"**Join Code:** `{cfg('erlc', 'join_code', default='')}`"
                    + (f"\n**Players:** {st['players']}" + (f"/{st['max']}" if st["max"] else "") if st["live"] else ""))
            if kind == "startup":
                p.text(f"### {ui.e('rules')} Before you join\n"
                       f"{ui.e('check')} Read the regulations in {ui.ch(await self.bot.channel_id('regulations'))}\n"
                       f"{ui.e('check')} Use a realistic name and stay in character\n"
                       f"{ui.e('check')} Follow staff instructions and use `!mod` / a ticket for help")
        else:
            p.title(f"{ui.e('chart_up')} Session Summary", 3)
            lines = [f"**Duration:** {dur}" if dur else "", f"**Peak players:** {state.get('peak')}" if state.get("peak") else "",
                     f"**Host:** <@{state['by']}>" if state.get("by") else ""]
            p.quote("\n".join(x for x in lines if x) or "Thanks for playing!")
        p.text(f"-# {ui.brand()} · {kind.title()} <t:{now}:f>")
        p.sep()
        p.buttons(ui.link_button("Quick Join", ui.quick_join_url(), emoji="csrp:link") if kind != "shutdown" else None,
                  ui.button("Session Notification", ui.cid("session", "ping"), emoji="csrp:bell"))
        view, files = p.build()
        msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(roles=True, users=True))
        if kind == "shutdown":
            await self._close_startup_card(channel, state, by, now)
        await self.bot.db.execute("INSERT INTO sessions_log(kind, by_id, at, note) VALUES(?,?,?,?)", (kind, by.id, time.time(), text[:300]))
        await self.bot.log_to("session_logs", ui.card(f"{ui.e('clock')} Session {kind}", banner=banner, footer=True,
                                                      lines=[f"**By:** {by.mention}", f"**Message:** {msg.jump_url}"]))
        return msg

    async def _close_startup_card(self, channel, state: dict, by: discord.Member, now: int) -> None:
        """Turn the start-up message from green to red so old announcements never look live."""
        ref = state.get("message_id")
        if not ref:
            return
        started = state.get("at")
        p = ui.Panel("session_ended", accent_color=0xED4245)
        p.text(f"## {ui.e('offair')} This session has ended\n"
               + (f"Ran from <t:{int(started)}:t> to <t:{now}:t> ({fmt_duration(now - started)}). " if started else "")
               + f"Ended by {by.mention}.")
        p.buttons(ui.button("Session Notification", ui.cid("session", "ping"), emoji="csrp:bell"))
        view, files = p.build()
        try:
            await channel.get_partial_message(int(ref)).edit(view=view, attachments=files)
        except discord.HTTPException:
            pass

    @session.command(name="startup", description="Announce a server start-up (pings Session Notification)")
    @staff_only()
    async def startup(self, interaction: discord.Interaction, message: Optional[str] = None):
        await interaction.response.defer(ephemeral=True, thinking=True)
        msg = await self.announce("startup", message or cfg("sessions", "startup_text", default="A server start-up has been initiated!"),
                                  interaction.user, ping_voters=True)
        await self.bot.db.set("session:state", {"status": "online", "by": interaction.user.id, "at": time.time(),
                                                "message_id": msg.id if msg else None, "peak": 0})
        await self.bot.db.delete("session:votes")
        await self.bot.refresh_panel("sessions")
        self.bot.dispatch("session_started", interaction.user)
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
        ended = await self.bot.db.get("session:state", {}) or {}
        msg = await self.announce("shutdown", message or cfg("sessions", "shutdown_text", default="The server has been shut down."),
                                  interaction.user)
        await self.bot.db.set("session:state", {"status": "offline", "by": interaction.user.id, "at": time.time()})
        if ended.get("status") == "online":
            self.bot.dispatch("session_ended", ended, interaction.user)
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
            p = ui.Panel("session_vote", accent_color=0x5865F2)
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
