"""Dispatch (from Hive Dispatch | ERLC, text version for one server).

* Dispatch channel: anyone describes an emergency in plain English ("car crash at the gas station, someone's hurt");
  the dispatcher understands it locally (spelling mistakes, slang, 10-codes), asks for anything missing, merges
  duplicate reports and posts an incident card to the board. Registered units talk to dispatch the same way:
  "10-8", "show me en route to 4", "on scene", "clear", "requesting backup".
* /911 opens a form. In-game ER:LC 911 calls are picked up automatically when ERLC_SERVER_KEY is set.
* Incident cards have Respond / Clear / Note / Close buttons; the unit board updates live; BOLOs; backup requests.
* AI is optional: it only helps when the local understanding cannot read a message.
"""
from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import ui
from ..ai.base import extract_json
from ..ai.manager import AIUnavailable
from ..bot import CSRPBot, staff_only
from ..dispatch import nlu, phrases
from ..dispatch.phrases import KIND_LABEL, PRIORITY_COLOR, PRIORITY_EMOJI, PRIORITY_LABEL, PRIORITY_RANK
from ..dispatch.service import DispatchService
from ..settings import cfg

log = logging.getLogger(__name__)

STATUS_WORDS = {
    "10-8": ["10-8", "10 8", "available", "in service", "back in service", "show me available"],
    "10-7": ["10-7", "10 7", "out of service", "off duty", "end of watch"],
    "10-6": ["10-6", "10 6", "busy"],
    "10-97": ["10-97", "10 97", "en route", "enroute", "on my way", "responding"],
    "10-23": ["10-23", "10 23", "on scene", "arrived", "on location"],
    "10-15": ["10-15", "10 15", "transporting", "in custody"],
    "10-99": ["10-99", "10 99", "officer down", "officer needs help", "panic", "shots fired at me"],
}
TEAM_KINDS = {"police": {"law"}, "sheriff": {"law"}, "fire": {"fire", "ems"}, "ems": {"ems"}, "dot": {"dot"}}
AI_PARSE = (
    "You read messages sent to a roleplay 911 dispatcher (Roblox ER:LC, California). Return ONLY JSON: "
    '{"is_emergency": true|false, "nature": "short nature of call or null", "location": "location or null", '
    '"priority": "low|routine|medium|high|critical", "departments": ["law","fire","ems"]}. Never invent a location.'
)


KIND_EMOJI = {"law": "police", "fire": "fire", "ems": "ems", "special": "shield", "dot": "car"}


def kind_label(k: str) -> str:
    return f"{ui.e(KIND_EMOJI.get(k, 'dot'))} {KIND_LABEL.get(k, k).split(' ', 1)[-1]}"


def status_codes() -> dict[str, dict]:
    return {s["code"]: s for s in cfg("dispatch", "status_codes", default=[])}


def status_label(code: str) -> str:
    s = status_codes().get(code)
    return f"{ui.emo(s.get('emoji')) or ''} {code} {s.get('label', '')}".strip() if s else code


class NoteModal(discord.ui.Modal, title="Add information"):
    note = discord.ui.TextInput(label="New information", style=discord.TextStyle.paragraph, max_length=500)

    def __init__(self, cog: "Dispatch", iid: int):
        super().__init__()
        self.cog, self.iid = cog, iid

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.svc.add_note(self.iid, interaction.user.display_name, str(self.note.value))
        await self.cog.refresh_card(self.iid)
        await ui.respond_text(interaction, "Note added", f"Incident #{self.iid} updated.", ok=True)


class CallModal(discord.ui.Modal, title="911 — What's your emergency?"):
    emergency = discord.ui.TextInput(label="What is happening?", placeholder="e.g. Two cars crashed, one person is hurt", max_length=300)
    location = discord.ui.TextInput(label="Where? (street, landmark or postal)", placeholder="e.g. Gas station on Main St, postal 214",
                                    max_length=150)
    details = discord.ui.TextInput(label="Anything else? (suspects, vehicles, weapons)", style=discord.TextStyle.paragraph,
                                   required=False, max_length=600)

    def __init__(self, cog: "Dispatch"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        text = f"{self.emergency.value} at {self.location.value}. {self.details.value or ''}".strip()
        inc, merged = await self.cog.report(interaction.user, text, location=str(self.location.value), source="discord")
        await ui.respond_text(interaction, f"{ui.e('siren')} 911 call received", phrases.duplicate(inc) if merged else phrases.call_received(inc), ok=True)


class Dispatch(commands.Cog):
    unit = app_commands.Group(name="unit", description="Your unit: register, status, attach", guild_only=True)
    incident = app_commands.Group(name="incident", description="View and manage incidents", guild_only=True)
    bolo = app_commands.Group(name="bolo", description="Be-on-the-lookout notices", guild_only=True)
    dispatch = app_commands.Group(name="dispatch", description="Dispatch control", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.svc = DispatchService(bot.db)
        self.pending: dict[int, dict] = {}            # caller -> partial report awaiting location / nature
        self.erlc_responders: dict[str, tuple] = {}   # erlc key -> responders shown on the card
        self.reminded: dict[int, float] = {}
        self.board_dirty = True
        self.started = time.time()
        bot.route("dispatch", self.on_component)
        bot.register_panel("unit_board", "unit_board", self.board_panel, "Unit status board (live)")
        bot.register_panel("dispatch", "dispatch", self.dispatch_panel, "Dispatch channel instructions")
        self.housekeeping.start()

    def cog_unload(self):
        self.housekeeping.cancel()

    @property
    def agency(self) -> str:
        return cfg("dispatch", "agency", default="Dispatch")

    # ================================================================ cards & panels
    async def incident_panel(self, inc: dict) -> ui.Panel:
        prio = inc.get("priority") or "routine"
        closed = inc["status"] == "closed"
        p = ui.Panel("dispatch", accent_color=0x4F545C if closed else PRIORITY_COLOR.get(prio))
        src = {"erlc": f"{ui.e('game')} In-game 911", "discord": f"{ui.e('siren')} 911 call",
               "officer": f"{ui.e('police')} Officer report", "manual": f"{ui.e('radio')} Manual"}.get(inc["source"], inc["source"])
        p.text(f"### {PRIORITY_EMOJI.get(prio, '')} Incident #{inc['id']} — {inc.get('nature') or 'Call for service'}\n"
               f"-# {src} • <t:{int(inc['created_at'])}:R>" + (" • **CLOSED**" if closed else ""))
        lines = [f"**Priority:** {PRIORITY_LABEL.get(prio, prio)}",
                 f"**Location:** {inc.get('location') or '*unknown — ask the caller*'}",
                 f"**Caller:** {inc.get('caller') or 'Anonymous'}"]
        if inc.get("kinds"):
            lines.append("**Recommended:** " + ", ".join(kind_label(k) for k in inc["kinds"]))
        p.quote("\n".join(lines))
        if inc.get("description"):
            p.text(f"**Details**\n{inc['description'][:900]}")
        if inc.get("notes"):
            p.text("**Updates**\n" + "\n".join(f"• <t:{int(n['at'])}:t> **{n['by']}:** {n['text']}" for n in inc["notes"][-6:]))
        units = await self.svc.units_on(inc["id"])
        responders = self.erlc_responders.get(inc.get("erlc_key") or "", ())
        unit_text = ", ".join(f"`{u['callsign']}` <@{u['user_id']}> ({u['status']})" for u in units)
        if responders:
            unit_text += ("\n" if unit_text else "") + "In game: " + ", ".join(responders)
        p.text(f"**Units:** {unit_text or '*none yet — awaiting a unit*'}")
        if not closed:
            iid = inc["id"]
            p.buttons(ui.button("Respond", ui.cid("dispatch", "respond", iid), style=discord.ButtonStyle.success, emoji="csrp:police"),
                      ui.button("Clear me", ui.cid("dispatch", "clear", iid), emoji="csrp:down"),
                      ui.button("Add info", ui.cid("dispatch", "note", iid), emoji="csrp:radio"),
                      ui.button("Close", ui.cid("dispatch", "close", iid), style=discord.ButtonStyle.danger, emoji="csrp:cross"))
        return p

    async def post_card(self, inc: dict) -> None:
        channel = await self.bot.channel("dispatch_board") or await self.bot.channel("dispatch")
        if channel is None:
            return
        panel = await self.incident_panel(inc)
        ping = ""
        if PRIORITY_RANK.get(inc.get("priority") or "", 0) >= PRIORITY_RANK["critical"]:
            role = await self.bot.role("dispatch_unit")
            ping = role.mention if role else ""
        if ping:
            panel.items.insert(0, discord.ui.TextDisplay(f"{ping} **Priority traffic.** {phrases.broadcast(inc, self.agency)}"))
        else:
            panel.items.insert(0, discord.ui.TextDisplay(f"-# {ui.e('radio')} {phrases.broadcast(inc, self.agency)}"))
        view, files = panel.build()
        try:
            msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(roles=True))
            await self.svc.update(inc["id"], message_id=msg.id)
        except discord.HTTPException as e:
            log.warning("Could not post incident card: %s", e)
        self.board_dirty = True

    async def refresh_card(self, iid: int) -> None:
        inc = await self.svc.get(iid)
        if not inc or not inc.get("message_id"):
            return
        channel = await self.bot.channel("dispatch_board") or await self.bot.channel("dispatch")
        if channel is None:
            return
        view, _ = (await self.incident_panel(inc)).build()
        try:
            await channel.get_partial_message(inc["message_id"]).edit(view=view)
        except discord.HTTPException:
            pass
        self.board_dirty = True

    async def board_panel(self) -> ui.Panel:
        units = await self.svc.units()
        active = await self.svc.active()
        p = ui.Panel("dispatch")
        p.title(f"{ui.e('radio')} Unit Status Board", 2)
        by_dept: dict[str, list[str]] = {}
        for u in units:
            inc = f" → #{u['incident_id']}" if u["incident_id"] else ""
            by_dept.setdefault(u["department"] or "Units", []).append(f"{status_label(u['status'])} · `{u['callsign']}` <@{u['user_id']}>{inc}")
        if by_dept:
            for dept, rows in sorted(by_dept.items()):
                p.text(f"**{dept}** ({len(rows)})\n" + "\n".join(rows))
        else:
            p.text("No units registered. Use `/unit register` to sign on.")
        p.sep()
        if active:
            p.text("**Active incidents**\n" + "\n".join(
                f"{PRIORITY_EMOJI.get(i['priority'] or '', '')} **#{i['id']}** {i['nature']} — {i.get('location') or 'unknown'}"
                f" ({'awaiting unit' if i['status'] == 'pending' else 'units on scene/en route'})" for i in active[:15]))
        else:
            p.text(f"**Active incidents**\nNo active incidents. {ui.e('palm')}")
        bolos = await self.svc.bolos()
        if bolos:
            p.text("**BOLOs**\n" + "\n".join(f"{ui.e('warning')} #{b['id']} {b['subject']}" + (f" `{b['plate']}`" if b["plate"] else "") for b in bolos[:8]))
        available = sum(1 for u in units if u["status"] == "10-8")
        p.text(f"-# {available} available · {len(units)} registered · updated <t:{int(time.time())}:R>")
        return p

    async def dispatch_panel(self) -> ui.Panel:
        p = ui.Panel("dispatch")
        p.title(f"{ui.e('siren')} {self.agency}", 2)
        p.quote("**Civilians:** describe your emergency here in plain English — what is happening and where.\n"
                "*\"Car crash at the gas station on Main, someone is hurt\"*\n\n"
                "**Units:** register with `/unit register`, then talk to dispatch here:\n"
                "`10-8` · `show me en route to 4` · `on scene` · `clear` · `requesting backup` · `10-99`")
        p.buttons(ui.button("Call 911", ui.cid("dispatch", "call"), style=discord.ButtonStyle.danger, emoji="csrp:siren"),
                  ui.button("Active calls", ui.cid("dispatch", "calls"), emoji="csrp:radio"))
        return p

    # ================================================================ reports (civilians)
    async def report(self, member: discord.abc.User, text: str, *, location: Optional[str] = None, source: str = "discord",
                     analysis: Optional[nlu.Analysis] = None) -> tuple[dict, bool]:
        a = analysis or nlu.analyze(text)
        loc = location or a.location
        category = a.category
        nature = a.nature or (text[:60] if not a.incident_type else "Call for service")
        priority = a.incident_type.priority if a.incident_type else "medium"
        kinds = a.kinds()
        caller = getattr(member, "display_name", str(member))
        dup = await self.svc.find_duplicate(category, loc)
        if dup:
            await self.svc.add_note(dup["id"], f"Caller {caller}", text[:500])
            await self.refresh_card(dup["id"])
            return dup, True
        if a.injuries and PRIORITY_RANK.get(priority, 0) < PRIORITY_RANK["high"]:
            priority = "high"
        inc = await self.svc.create(source=source, nature=nature, category=category, location=loc, description=text,
                                    caller=caller, caller_id=member.id, priority=priority, kinds=kinds, created_by=member.id)
        await self.post_card(inc)
        return inc, False

    async def ai_parse(self, text: str) -> Optional[dict]:
        if not (self.bot.ai and self.bot.ai.enabled):
            return None
        try:
            resp = await asyncio.wait_for(self.bot.ai.generate(system=AI_PARSE, prompt=text[:600], max_tokens=200,
                                                               temperature=0.1, json_mode=True, timeout=6), 6.5)
            return extract_json(resp.text)
        except (AIUnavailable, asyncio.TimeoutError, Exception):
            return None

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None or not isinstance(message.author, discord.Member):
            return
        if message.channel.id != await self.bot.channel_id("dispatch"):
            return
        text = (message.content or "").strip()
        if not text or text.startswith((cfg("bot", "prefix", default="-"), "//", "!")) or len(text) > 1500:
            return
        async with message.channel.typing():
            reply = await self.handle_text(message.author, text)
        if reply:
            try:
                await message.reply(reply, mention_author=False, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    async def handle_text(self, member: discord.Member, text: str) -> str:
        unit = await self.svc.unit(member.id)
        if unit and (nlu.looks_like_officer_request(text) or self._status_in(text) or re.search(r"\b(clear|detach|attach|backup)\b", text, re.I)):
            return await self.officer_traffic(member, unit, text)
        # civilian report, possibly finishing an earlier one
        pend = self.pending.pop(member.id, None)
        if pend and time.time() - pend["at"] < 180:
            text = f"{pend['text']}. {text}"
        a = nlu.analyze(text)
        if a.incident_type is None:
            ai = await self.ai_parse(text)
            if ai and ai.get("is_emergency") and ai.get("nature"):
                prio = ai.get("priority") if ai.get("priority") in PRIORITY_RANK else "medium"
                loc = ai.get("location") or a.location
                if not loc:
                    self.pending[member.id] = {"text": text, "at": time.time()}
                    return f"Copy, {str(ai['nature']).lower()}. What is the location? A street, landmark or postal works."
                kinds = {k for k in ai.get("departments") or [] if k in KIND_LABEL} or {"law"}
                inc = await self.svc.create(source="discord", nature=str(ai["nature"])[:80], category=None, location=str(loc)[:150],
                                            description=text, caller=member.display_name, caller_id=member.id, priority=prio,
                                            kinds=kinds, created_by=member.id)
                await self.post_card(inc)
                return phrases.call_received(inc)
        question = a.follow_up()
        if question and len(text) < 400:
            if a.incident_type is None and not a.location and not pend and not re.search(r"\b(911|help|emergency|report)\b", text, re.I):
                return ""      # small talk in the dispatch channel: stay quiet
            self.pending[member.id] = {"text": text, "at": time.time()}
            return question
        inc, merged = await self.report(member, text, analysis=a)
        return phrases.duplicate(inc) if merged else phrases.call_received(inc)

    # ================================================================ unit traffic
    def _status_in(self, text: str) -> Optional[str]:
        t = text.lower()
        for code, words in STATUS_WORDS.items():
            if code in status_codes() and any(re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", t) for w in words):
                return code
        return None

    async def officer_traffic(self, member: discord.Member, unit: dict, text: str) -> str:
        t = text.lower()
        cs = unit["callsign"]
        num = re.search(r"(?:incident|call|#|to|attach)\s*#?\s*(\d{1,6})\b", t)
        code = self._status_in(t)
        if re.search(r"\b(backup|10-78|10-32)\b", t) or code == "10-99":
            await self.request_backup(member, unit, "emergency" if code == "10-99" or "emergency" in t else "routine", text)
            if code == "10-99":
                await self.svc.set_status(member.id, "10-99")
                self.board_dirty = True
            return f"Copy {cs}, backup requested{' — priority traffic' if code == '10-99' else ''}. Units are being notified."
        if num and (code in {None, "10-97", "10-23"} or "attach" in t):
            inc = await self.svc.get(int(num.group(1)))
            if not inc or inc["status"] == "closed":
                return f"{cs}, incident #{num.group(1)} isn't an active call."
            prev = await self.svc.attach(member.id, inc["id"])
            if code == "10-23":
                await self.svc.set_status(member.id, "10-23")
            await self.refresh_card(inc["id"])
            if prev:
                await self.refresh_card(prev)
            return phrases.ack_attach(cs, inc)
        if re.search(r"\b(clear|detach)\b", t) and code not in {"10-8", "10-7"}:
            iid = await self.svc.detach(member.id)
            if iid:
                await self.refresh_card(iid)
            self.board_dirty = True
            return f"Copy {cs}, clear" + (f" of incident #{iid}" if iid else "") + ", showing you 10-8."
        if code:
            cleared = await self.svc.set_status(member.id, code)
            if cleared:
                await self.refresh_card(cleared)
            elif unit["incident_id"]:
                await self.refresh_card(unit["incident_id"])
            self.board_dirty = True
            s = status_codes().get(code, {})
            return phrases.ack_status(cs, code, s.get("label", ""))
        return phrases.ask_again()

    async def request_backup(self, member: discord.Member, unit: dict, urgency: str, text: str = "") -> None:
        channel = await self.bot.channel("dispatch_board") or await self.bot.channel("dispatch")
        if channel is None:
            return
        inc = await self.svc.get(unit["incident_id"]) if unit.get("incident_id") else None
        where = f" on incident #{inc['id']}, {inc.get('location') or 'location unknown'}" if inc else ""
        role = await self.bot.role("dispatch_unit")
        p = ui.Panel("dispatch", accent_color=0xED4245 if urgency == "emergency" else 0xFAA61A)
        p.text(f"{role.mention + ' ' if role and urgency == 'emergency' else ''}### {ui.e('siren') + ' EMERGENCY ' if urgency == 'emergency' else ui.e('megaphone') + ' '}"
               f"Backup requested\n`{unit['callsign']}` {member.mention} is requesting {'emergency ' if urgency == 'emergency' else ''}"
               f"backup{where}." + (f"\n> {text[:300]}" if text else ""))
        if inc:
            p.buttons(ui.button("Respond", ui.cid("dispatch", "respond", inc["id"]), style=discord.ButtonStyle.success, emoji="csrp:police"))
        view, files = p.build()
        await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(roles=True, users=False))

    # ================================================================ buttons
    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "call":
            return await interaction.response.send_modal(CallModal(self))
        if action == "calls":
            return await ui.respond(interaction, await self.calls_panel())
        if len(args) < 2 or not args[1].isdigit():
            return
        iid = int(args[1])
        inc = await self.svc.get(iid)
        if not inc or inc["status"] == "closed":
            return await ui.respond_text(interaction, "Incident closed", f"#{iid} is no longer active.", ok=False)
        unit = await self.svc.unit(interaction.user.id)
        if action == "respond":
            if not unit:
                return await ui.respond_text(interaction, "Register first", "Use `/unit register` to sign on as a unit.", ok=False)
            prev = await self.svc.attach(interaction.user.id, iid)
            await interaction.response.defer()
            await self.refresh_card(iid)
            if prev:
                await self.refresh_card(prev)
        elif action == "clear":
            if not unit or unit["incident_id"] != iid:
                return await ui.respond_text(interaction, "Not attached", "You aren't on this incident.", ok=False)
            await self.svc.detach(interaction.user.id)
            await interaction.response.defer()
            await self.refresh_card(iid)
        elif action == "note":
            await interaction.response.send_modal(NoteModal(self, iid))
        elif action == "close":
            if not (await self.bot.is_staff(interaction.user) or (unit and unit["incident_id"] == iid)
                    or interaction.user.id == inc.get("created_by")):
                return await ui.respond_text(interaction, "Not allowed", "Only attached units or staff can close incidents.", ok=False)
            await self.svc.close(iid, interaction.user.id)
            await interaction.response.defer()
            await self.refresh_card(iid)

    async def calls_panel(self) -> ui.Panel:
        active = await self.svc.active()
        p = ui.card(f"{ui.e('radio')} Active incidents — {len(active)}", banner="dispatch", footer=True)
        for i in active[:15]:
            units = await self.svc.units_on(i["id"])
            p.text(f"{PRIORITY_EMOJI.get(i['priority'] or '', '')} **#{i['id']} {i['nature']}** — {i.get('location') or 'unknown'}\n"
                   f"-# {', '.join(u['callsign'] for u in units) or 'no units'} • <t:{int(i['created_at'])}:R>")
        if not active:
            p.text("No active incidents.")
        return p

    # ================================================================ ER:LC 911 calls
    @commands.Cog.listener()
    async def on_erlc_snapshot(self, snap) -> None:
        if snap is None or not snap.emergency_calls_present:
            return
        live_keys = set()
        for call in snap.emergency_calls:
            key = f"{call.call_number}:{call.started_at}"
            live_keys.add(key)
            if time.time() - call.started_at > 900 and key not in self.erlc_responders:
                inc = await self.svc.by_erlc_key(key)
                if inc is None:
                    continue     # old call from before the bot started: ignore
            inc = await self.svc.by_erlc_key(key)
            responders = tuple(sorted(p.name for p in (snap.player_by_id(r) for r in call.responders) if p))
            if inc is None:
                caller = snap.player_by_id(call.caller_id)
                text = call.description or ""
                a = nlu.analyze(text) if text else None
                kinds = TEAM_KINDS.get((call.team or "").lower(), {"law"}) | (a.kinds() if a and a.incident_type else set())
                inc = await self.svc.create(
                    source="erlc", nature=(a.nature if a and a.nature else f"{call.team or 'Emergency'} 911 call"),
                    category=a.category if a else None, location=call.position_descriptor or (a.location if a else None),
                    description=text or "No description given in game.", caller=caller.name if caller else "In-game caller",
                    caller_id=None, priority=a.incident_type.priority if a and a.incident_type else "medium", kinds=kinds,
                    created_by=None, erlc_key=key)
                self.erlc_responders[key] = responders
                await self.post_card(inc)
            elif responders != self.erlc_responders.get(key):
                self.erlc_responders[key] = responders
                if responders and inc["status"] == "pending":
                    await self.svc.update(inc["id"], status="active")
                await self.refresh_card(inc["id"])
        if cfg("dispatch", "close_erlc_calls_when_gone", default=True):
            for inc in await self.svc.active():
                if inc["source"] == "erlc" and inc.get("erlc_key") and inc["erlc_key"] not in live_keys:
                    await self.svc.add_note(inc["id"], "System", "Call ended in game.")
                    await self.svc.close(inc["id"], None)
                    self.erlc_responders.pop(inc["erlc_key"], None)
                    await self.refresh_card(inc["id"])

    # ================================================================ background
    @tasks.loop(seconds=20)
    async def housekeeping(self):
        if self.board_dirty:
            self.board_dirty = False
            await self.bot.refresh_panel("unit_board")
        minutes = float(cfg("dispatch", "repeat_unassigned_minutes", default=3))
        if minutes <= 0:
            return
        channel = await self.bot.channel("dispatch_board")
        if channel is None:
            return
        for inc in await self.svc.active():
            if inc["status"] != "pending" or self.erlc_responders.get(inc.get("erlc_key") or ""):
                continue
            last = self.reminded.get(inc["id"], inc["created_at"])
            if time.time() - last < minutes * 60 or time.time() - inc["created_at"] > minutes * 60 * 3.5:
                continue
            self.reminded[inc["id"]] = time.time()
            link = f" https://discord.com/channels/{channel.guild.id}/{channel.id}/{inc['message_id']}" if inc.get("message_id") else ""
            try:
                await channel.send(f"📻 {phrases.pick('repeat', ['Dispatch repeating,', 'Still holding,', 'Second call,'])} incident "
                                   f"**#{inc['id']}** ({inc['nature']}, {inc.get('location') or 'location unknown'}) is still awaiting a unit."
                                   f"{link}", delete_after=minutes * 60, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass

    @housekeeping.before_loop
    async def _ready(self):
        await self.bot.wait_until_ready()

    # ================================================================ commands
    @app_commands.command(name="911", description="Call 911 (roleplay)")
    async def call911(self, interaction: discord.Interaction):
        await interaction.response.send_modal(CallModal(self))

    @app_commands.command(name="calls", description="Active incidents")
    async def calls(self, interaction: discord.Interaction):
        await ui.respond(interaction, await self.calls_panel())

    @unit.command(name="register", description="Sign on as a unit with your callsign and department")
    @app_commands.describe(callsign="e.g. 1A-12, E-4, CHP-21", department="Your department")
    async def unit_register(self, interaction: discord.Interaction, callsign: app_commands.Range[str, 1, 16], department: str):
        role = await self.bot.role("dispatch_unit")
        if role and not await self.bot.has_role(interaction.user, "dispatch_unit", "staff"):
            return await ui.respond_text(interaction, "Not allowed", f"You need {role.mention} to register as a unit.", ok=False)
        u = await self.svc.register(interaction.user.id, callsign, department)
        self.board_dirty = True
        await ui.respond_text(interaction, "Unit registered", f"`{u['callsign']}` · {u['department']} · {status_label(u['status'])}\n"
                              "Go on duty with `/unit status 10-8` or type `10-8` in the dispatch channel.", ok=True)

    @unit_register.autocomplete("department")
    async def _depts(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=d, value=d) for d in cfg("dispatch", "departments", default=[]) if current.lower() in d.lower()][:25]

    @unit.command(name="status", description="Set your status (10-8 available, 10-97 en route, 10-23 on scene…)")
    async def unit_status(self, interaction: discord.Interaction, status: str):
        unit = await self.svc.unit(interaction.user.id)
        if not unit:
            return await ui.respond_text(interaction, "Register first", "Use `/unit register`.", ok=False)
        if status not in status_codes():
            return await ui.respond_text(interaction, "Unknown status", ", ".join(status_codes()), ok=False)
        if status == "10-99":
            await self.request_backup(interaction.user, unit, "emergency")
        cleared = await self.svc.set_status(interaction.user.id, status)
        for iid in {cleared, unit["incident_id"]} - {None}:
            await self.refresh_card(iid)
        self.board_dirty = True
        await ui.respond_text(interaction, "Status updated", phrases.ack_status(unit["callsign"], status,
                              status_codes()[status].get("label", "")), ok=True)

    @unit_status.autocomplete("status")
    async def _codes(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f"{c} — {s.get('label', '')}", value=c) for c, s in status_codes().items()
                if current.lower() in f"{c} {s.get('label', '')}".lower()][:25]

    @unit.command(name="attach", description="Attach yourself to an incident")
    async def unit_attach(self, interaction: discord.Interaction, incident: int):
        unit = await self.svc.unit(interaction.user.id)
        inc = await self.svc.get(incident)
        if not unit:
            return await ui.respond_text(interaction, "Register first", "Use `/unit register`.", ok=False)
        if not inc or inc["status"] == "closed":
            return await ui.respond_text(interaction, "Not active", f"Incident #{incident} isn't active.", ok=False)
        prev = await self.svc.attach(interaction.user.id, incident)
        await self.refresh_card(incident)
        if prev:
            await self.refresh_card(prev)
        await ui.respond_text(interaction, "Attached", phrases.ack_attach(unit["callsign"], inc), ok=True)

    @unit.command(name="signoff", description="Remove your unit registration")
    async def unit_signoff(self, interaction: discord.Interaction):
        unit = await self.svc.unit(interaction.user.id)
        if unit and unit["incident_id"]:
            await self.svc.detach(interaction.user.id)
            await self.refresh_card(unit["incident_id"])
        await self.svc.unregister(interaction.user.id)
        self.board_dirty = True
        await ui.respond_text(interaction, "Signed off", "Your unit was removed from the board.", ok=True)

    @unit.command(name="board", description="Show the unit status board")
    async def unit_board(self, interaction: discord.Interaction):
        await ui.respond(interaction, await self.board_panel())

    @app_commands.command(name="backup", description="Request backup")
    @app_commands.choices(urgency=[app_commands.Choice(name="Routine", value="routine"),
                                   app_commands.Choice(name="Emergency (10-99)", value="emergency")])
    async def backup(self, interaction: discord.Interaction, urgency: str = "routine", details: Optional[str] = None):
        unit = await self.svc.unit(interaction.user.id)
        if not unit:
            return await ui.respond_text(interaction, "Register first", "Use `/unit register`.", ok=False)
        await self.request_backup(interaction.user, unit, urgency, details or "")
        await ui.respond_text(interaction, "Backup requested", "Units have been notified.", ok=True)

    @incident.command(name="create", description="Create an incident (officer report)")
    async def incident_create(self, interaction: discord.Interaction, nature: str, location: str, details: Optional[str] = None):
        a = nlu.analyze(f"{nature} at {location}. {details or ''}")
        inc = await self.svc.create(source="officer", nature=nature[:80], category=a.category, location=location,
                                    description=details or "", caller=interaction.user.display_name, caller_id=interaction.user.id,
                                    priority=a.incident_type.priority if a.incident_type else "medium", kinds=a.kinds(),
                                    created_by=interaction.user.id)
        await self.post_card(inc)
        await ui.respond_text(interaction, "Incident created", f"#{inc['id']} {inc['nature']} — {location}", ok=True)

    @incident.command(name="view", description="View an incident")
    async def incident_view(self, interaction: discord.Interaction, incident: int):
        inc = await self.svc.get(incident)
        if not inc:
            return await ui.respond_text(interaction, "Not found", f"No incident #{incident}.", ok=False)
        await ui.respond(interaction, await self.incident_panel(inc))

    @incident.command(name="update", description="Change an incident's location, nature or priority")
    @app_commands.choices(priority=[app_commands.Choice(name=PRIORITY_LABEL[p], value=p) for p in phrases.PRIORITIES])
    async def incident_update(self, interaction: discord.Interaction, incident: int, location: Optional[str] = None,
                              nature: Optional[str] = None, priority: Optional[str] = None):
        inc = await self.svc.get(incident)
        if not inc or inc["status"] == "closed":
            return await ui.respond_text(interaction, "Not active", f"Incident #{incident} isn't active.", ok=False)
        await self.svc.update(incident, **{k: v for k, v in {"location": location, "nature": nature, "priority": priority}.items() if v})
        await self.svc.add_note(incident, interaction.user.display_name, "Updated " + ", ".join(
            f"{k}: {v}" for k, v in {"location": location, "nature": nature, "priority": priority}.items() if v))
        await self.refresh_card(incident)
        await ui.respond_text(interaction, "Incident updated", f"#{incident}", ok=True)

    @incident.command(name="close", description="Close an incident")
    async def incident_close(self, interaction: discord.Interaction, incident: int):
        inc = await self.svc.get(incident)
        unit = await self.svc.unit(interaction.user.id)
        if not inc or inc["status"] == "closed":
            return await ui.respond_text(interaction, "Not active", f"Incident #{incident} isn't active.", ok=False)
        if not (await self.bot.is_staff(interaction.user) or (unit and unit["incident_id"] == incident)):
            return await ui.respond_text(interaction, "Not allowed", "Only attached units or staff can close incidents.", ok=False)
        await self.svc.close(incident, interaction.user.id)
        await self.refresh_card(incident)
        await ui.respond_text(interaction, "Incident closed", f"#{incident}", ok=True)

    @dispatch.command(name="clear-all", description="Close every active incident (staff)")
    @staff_only()
    async def clear_all(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        active = await self.svc.active()
        for inc in active:
            await self.svc.close(inc["id"], interaction.user.id)
            await self.refresh_card(inc["id"])
        await ui.respond_text(interaction, "All incidents closed", f"{len(active)} closed.", ok=True)

    @dispatch.command(name="broadcast", description="Broadcast a message to all units (staff)")
    @staff_only()
    async def broadcast(self, interaction: discord.Interaction, message: str):
        channel = await self.bot.channel("dispatch_board") or await self.bot.channel("dispatch")
        if channel is None:
            return await ui.respond_text(interaction, "Not set up", "Set the dispatch_board channel with /setup.", ok=False)
        role = await self.bot.role("dispatch_unit")
        p = ui.Panel("dispatch", accent_color=0x5865F2)
        p.text(f"{role.mention if role else ''}\n### {ui.e('radio')} {self.agency} broadcast\n> {message}\n-# From {interaction.user.mention}")
        view, files = p.build()
        await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(roles=True))
        await ui.respond_text(interaction, "Broadcast sent", ok=True)

    @bolo.command(name="add", description="Issue a BOLO")
    @app_commands.choices(kind=[app_commands.Choice(name="Person", value="person"), app_commands.Choice(name="Vehicle", value="vehicle")])
    async def bolo_add(self, interaction: discord.Interaction, kind: str, subject: str, reason: str, plate: Optional[str] = None):
        if not (await self.svc.unit(interaction.user.id) or await self.bot.is_staff(interaction.user)):
            return await ui.respond_text(interaction, "Not allowed", "Only units and staff can issue BOLOs.", ok=False)
        b = await self.svc.add_bolo(kind, subject, reason, plate or "", interaction.user.id)
        channel = await self.bot.channel("bolo") or await self.bot.channel("dispatch_board")
        if channel:
            p = ui.Panel("dispatch", accent_color=0xFAA61A)
            p.text(f"### {ui.e('warning')} BOLO #{b['id']} — {'Vehicle' if kind == 'vehicle' else 'Person'}\n**Subject:** {subject}"
                   + (f"\n**Plate:** `{plate}`" if plate else "") + f"\n**Reason:** {reason}\n-# Issued by {interaction.user.mention}")
            view, files = p.build()
            msg = await channel.send(view=view, files=files)
            await self.bot.db.execute("UPDATE bolos SET message_id = ? WHERE id = ?", (msg.id, b["id"]))
        self.board_dirty = True
        await ui.respond_text(interaction, "BOLO issued", f"#{b['id']} {subject}", ok=True)

    @bolo.command(name="list", description="Active BOLOs")
    async def bolo_list(self, interaction: discord.Interaction):
        rows = await self.svc.bolos()
        await ui.respond_text(interaction, f"Active BOLOs — {len(rows)}", "\n".join(
            f"{ui.e('warning')} **#{b['id']}** {b['subject']}" + (f" `{b['plate']}`" if b["plate"] else "") + f" — {b['reason']}" for b in rows) or "None.")

    @bolo.command(name="clear", description="Cancel a BOLO")
    async def bolo_clear(self, interaction: discord.Interaction, bolo_id: int):
        if not (await self.svc.unit(interaction.user.id) or await self.bot.is_staff(interaction.user)):
            return await ui.respond_text(interaction, "Not allowed", ok=False)
        ok = await self.svc.clear_bolo(bolo_id)
        self.board_dirty = True
        await ui.respond_text(interaction, "BOLO cancelled" if ok else "Not found", f"#{bolo_id}", ok=ok)


async def setup(bot: CSRPBot):
    await bot.add_cog(Dispatch(bot))
