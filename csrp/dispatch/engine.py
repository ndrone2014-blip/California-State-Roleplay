"""Dispatch brain (no Discord code, so it is unit-tested in tests/test_dispatch.py).

The Discord cog (csrp/cogs/dispatch.py) calls `handle()` with what someone typed and then carries out the
returned `Outcome`: post a new incident card, refresh changed cards, post a backup request, update the board.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Optional

from . import nlu, phrases
from .phrases import PRIORITY_RANK
from .service import DispatchService

STATUS_WORDS = {
    "10-8": ["10-8", "10 8", "available", "in service", "back in service"],
    "10-7": ["10-7", "10 7", "out of service", "off duty", "end of watch"],
    "10-6": ["10-6", "10 6", "busy"],
    "10-97": ["10-97", "10 97", "en route", "enroute", "on my way", "responding"],
    "10-23": ["10-23", "10 23", "on scene", "arrived", "on location"],
    "10-15": ["10-15", "10 15", "transporting", "in custody"],
    "10-99": ["10-99", "10 99", "officer down", "officer needs help", "panic"],
}
KNOWN_KINDS = {"law", "fire", "ems", "special", "dot"}
# "incident 4", "call #4", "#4", "en route to 4", "attach 4" — but never the "10" of a 10-code
INCIDENT_REF = re.compile(r"(?:incident|call|#|\bto|attach(?:ed)?(?: to)?)\s*#?\s*(\d{1,6})(?![\d-])")
CIVILIAN_HINTS = re.compile(r"\b(911|help|emergency|report|police|cops?|ambulance|fire|hurt|injured|shot|shooting|"
                            r"crash|accident|robbery|stolen|fight)\b", re.I)


RADIO_CHECK = re.compile(r"\bradio check\b|\bhow do you copy\b|\bhow copy\b")
NOTE = re.compile(r"\b(?:add (?:a )?)?note (?:on|to|for) (?:incident |call )?#?(\d{1,6})\s*[:,\-]?\s*(.{2,})", re.I)
HIGHEST = re.compile(r"\b(highest|top|most urgent|biggest)\b.{0,20}\b(priority|call|incident)\b|\bwhat'?s? the priority\b")
ACTIVE_CALLS = re.compile(r"\b(active|open|pending|current|any) (calls|incidents)\b|\bwhat calls\b|\bcalls (are )?(out|active|holding)\b|"
                          r"\bany calls\b|\bcalls holding\b")
AVAILABLE = re.compile(r"\b(available|free|10-8) units\b|\bunits? (available|free|10-8)\b|\bwho'?s? (available|10-8)\b")
BOLO_Q = re.compile(r"\b(any|active|current|list) bolos?\b|\bbolos? (out|active)\b")
WHATS_ON = re.compile(r"\b(?:what'?s?|what is|status of|info on|details on|update on) (?:on |at )?(?:incident |call )?#?(\d{1,6})\b")
SELF_INIT = re.compile(r"(?:\b10-11\b|\btraffic stop\b|\bself[- ]initiat\w*\b|\bshow me (?:out )?on (?:a )?stop\b)"
                       r"(?:.{0,30}?\b(?:at|on|near)\b\s*(?P<loc>[^.,!?]{2,60}))?", re.I)


@dataclass
class Outcome:
    reply: str = ""
    created: Optional[dict] = None          # new incident -> post a card
    merged_into: Optional[int] = None       # duplicate report merged into this incident
    refresh: list[int] = field(default_factory=list)   # incident cards to refresh
    backup: Optional[dict] = None           # {"urgency": "routine"|"emergency", "text": str, "incident_id": int|None}
    board_changed: bool = False


AIParse = Callable[[str], Awaitable[Optional[dict]]]


class DispatchEngine:
    def __init__(self, svc: DispatchService, status_codes: Callable[[], dict], ai_parse: Optional[AIParse] = None):
        self.svc = svc
        self.status_codes = status_codes
        self.ai_parse = ai_parse
        self.pending: dict[int, dict] = {}   # caller -> unfinished report (waiting for location / nature)

    # ---------------------------------------------------------------- parsing helpers
    def status_in(self, text: str) -> Optional[str]:
        t = text.lower()
        codes = self.status_codes()
        for code, words in STATUS_WORDS.items():
            if code in codes and any(re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", t) for w in words):
                return code
        return None

    @staticmethod
    def incident_ref(text: str) -> Optional[int]:
        m = INCIDENT_REF.search(text.lower())
        return int(m.group(1)) if m else None

    def is_unit_traffic(self, text: str) -> bool:
        return bool(nlu.looks_like_officer_request(text) or self.status_in(text)
                    or re.search(r"\b(clear|detach|attach|backup|10-78)\b", text, re.I))

    # ---------------------------------------------------------------- entry point
    async def handle(self, user_id: int, name: str, text: str) -> Outcome:
        text = (text or "").strip()
        if not text:
            return Outcome()
        unit = await self.svc.unit(user_id)
        asked = await self.query(user_id, name, text, unit)
        if asked is not None:
            return asked
        if unit and self.is_unit_traffic(text):
            return await self.unit_traffic(user_id, unit, text)
        return await self.civilian(user_id, name, text)

    # ---------------------------------------------------------------- questions, notes, self-initiated (Hive Dispatch style)
    async def query(self, user_id: int, name: str, text: str, unit: Optional[dict]) -> Optional[Outcome]:
        t = text.lower().strip(" ?!.")
        cs = unit["callsign"] if unit else name
        if RADIO_CHECK.search(t):
            return Outcome(reply=phrases.pick("radio", [f"{cs}, loud and clear.", f"Copy {cs}, you're 10-2, loud and clear.",
                                                        f"{cs}, reading you five by five, loud and clear."]))
        m = NOTE.search(text)
        if m:
            iid, note = int(m.group(1)), m.group(2).strip()
            inc = await self.svc.get(iid)
            if not inc or inc["status"] == "closed":
                return Outcome(reply=f"{cs}, incident #{iid} isn't an active call.")
            await self.svc.add_note(iid, cs, note)
            return Outcome(reply=f"Copy {cs}, note added to incident #{iid}.", refresh=[iid])
        if HIGHEST.search(t):
            active = await self.svc.active()
            if not active:
                return Outcome(reply="No active calls right now. All quiet.")
            inc = active[0]
            units = await self.svc.units_on(inc["id"])
            return Outcome(reply=f"Highest priority is incident #{inc['id']}, {phrases.PRIORITY_LABEL.get(inc['priority'], '')} "
                                 f"priority: {(inc.get('nature') or 'call for service').lower()} at {inc.get('location') or 'location unknown'}. "
                                 + (f"Units on it: {', '.join(u['callsign'] for u in units)}." if units else "No units assigned yet."))
        if ACTIVE_CALLS.search(t):
            active = await self.svc.active()
            if not active:
                return Outcome(reply="No active calls right now.")
            parts = [f"#{i['id']} {(i.get('nature') or 'call').lower()} at {i.get('location') or 'unknown'} "
                     f"({phrases.PRIORITY_LABEL.get(i['priority'], i['priority'])})" for i in active[:5]]
            more = f" and {len(active) - 5} more" if len(active) > 5 else ""
            return Outcome(reply=f"{len(active)} active call{'s' if len(active) != 1 else ''}: " + "; ".join(parts) + more + ".")
        if AVAILABLE.search(t):
            free = [u for u in await self.svc.units() if u.get("status") == "10-8"]
            if not free:
                return Outcome(reply="No units are showing available right now.")
            return Outcome(reply=f"{len(free)} unit{'s' if len(free) != 1 else ''} available: "
                                 + ", ".join(f"{u['callsign']} ({u.get('department') or 'unit'})" for u in free[:12]) + ".")
        if BOLO_Q.search(t):
            bolos = await self.svc.bolos()
            if not bolos:
                return Outcome(reply="No active BOLOs.")
            return Outcome(reply="Active BOLOs: " + "; ".join(
                f"#{b['id']} {b.get('subject') or b.get('kind')}" + (f" plate {b['plate']}" if b.get("plate") else "")
                + (f" — {b['reason']}" if b.get("reason") else "") for b in bolos[:5]) + ".")
        m = WHATS_ON.search(t)
        if m:
            inc = await self.svc.get(int(m.group(1)))
            if not inc:
                return Outcome(reply=f"No incident #{m.group(1)} on file.")
            units = await self.svc.units_on(inc["id"])
            last = inc["notes"][-1]["text"] if inc.get("notes") else ""
            return Outcome(reply=f"Incident #{inc['id']}: {(inc.get('nature') or 'call').lower()} at {inc.get('location') or 'unknown'}, "
                                 f"{phrases.PRIORITY_LABEL.get(inc['priority'], '')} priority, status {inc['status']}. "
                                 + (f"Units: {', '.join(u['callsign'] for u in units)}. " if units else "No units assigned. ")
                                 + (f"Latest note: {last}" if last else ""))
        if unit:
            m = SELF_INIT.search(text)
            if m:
                what = "Traffic stop" if re.search(r"10-11|traffic stop|stop", m.group(0), re.I) else "Self-initiated activity"
                loc = (m.group("loc") or "").strip(" .,") or nlu.analyze(text).location
                inc = await self.svc.create(source="unit", nature=what, category="self_initiated", location=loc, description=text,
                                            caller=cs, caller_id=user_id, priority="routine", kinds={"law"}, created_by=user_id)
                await self.svc.attach(user_id, inc["id"])
                await self.svc.set_status(user_id, "10-23")
                return Outcome(reply=f"Copy {cs}, {what.lower()}" + (f" at {loc}" if loc else "")
                                     + f", incident #{inc['id']}. Showing you 10-23. Advise if you need backup.",
                               created=inc, board_changed=True)
        return None

    # ---------------------------------------------------------------- civilians
    async def civilian(self, user_id: int, name: str, text: str) -> Outcome:
        pend = self.pending.pop(user_id, None)
        continuing = bool(pend and time.time() - pend["at"] < 180)
        if continuing:
            text = f"{pend['text']}. {text}"
        a = nlu.analyze(text)
        if a.incident_type is None and self.ai_parse is not None and len(text) >= 8:
            ai = await self.ai_parse(text)
            if ai and ai.get("is_emergency") and ai.get("nature"):
                loc = ai.get("location") or a.location
                if not loc:
                    self.pending[user_id] = {"text": text, "at": time.time()}
                    return Outcome(reply=f"Copy, {str(ai['nature']).lower()}. What is the location? A street, landmark or postal works.")
                prio = ai.get("priority") if ai.get("priority") in PRIORITY_RANK else "medium"
                kinds = {k for k in ai.get("departments") or [] if k in KNOWN_KINDS} or {"law"}
                inc = await self.svc.create(source="discord", nature=str(ai["nature"])[:80], category=None, location=str(loc)[:150],
                                            description=text, caller=name, caller_id=user_id, priority=prio, kinds=kinds,
                                            created_by=user_id)
                return Outcome(reply=phrases.call_received(inc), created=inc, board_changed=True)
        question = a.follow_up()
        if question:
            # Small talk in the dispatch channel (nothing emergency-like, not answering a question) gets no reply.
            if a.incident_type is None and not a.location and not continuing and not CIVILIAN_HINTS.search(text):
                return Outcome()
            if len(text) < 600:
                self.pending[user_id] = {"text": text, "at": time.time()}
                return Outcome(reply=question)
        return await self.report(user_id, name, text, analysis=a)

    async def report(self, user_id: int, name: str, text: str, *, location: Optional[str] = None,
                     analysis: Optional[nlu.Analysis] = None, source: str = "discord") -> Outcome:
        a = analysis or nlu.analyze(text)
        loc = location or a.location
        dup = await self.svc.find_duplicate(a.category, loc)
        if dup:
            await self.svc.add_note(dup["id"], f"Caller {name}", text[:500])
            return Outcome(reply=phrases.duplicate(dup), merged_into=dup["id"], refresh=[dup["id"]])
        priority = a.incident_type.priority if a.incident_type else "medium"
        if a.injuries and PRIORITY_RANK.get(priority, 0) < PRIORITY_RANK["high"]:
            priority = "high"
        nature = a.nature or (text[:60] if not a.incident_type else "Call for service")
        inc = await self.svc.create(source=source, nature=nature, category=a.category, location=loc, description=text,
                                    caller=name, caller_id=user_id, priority=priority, kinds=a.kinds(), created_by=user_id)
        return Outcome(reply=phrases.call_received(inc), created=inc, board_changed=True)

    # ---------------------------------------------------------------- units
    async def unit_traffic(self, user_id: int, unit: dict, text: str) -> Outcome:
        t = text.lower()
        cs = unit["callsign"]
        code = self.status_in(t)
        ref = self.incident_ref(t)
        out = Outcome(board_changed=True)
        if re.search(r"\b(backup|10-78|10-32)\b", t) or code == "10-99":
            emergency = code == "10-99" or "emergency" in t
            if code == "10-99":
                await self.svc.set_status(user_id, "10-99")
            out.backup = {"urgency": "emergency" if emergency else "routine", "text": text, "incident_id": unit.get("incident_id")}
            out.reply = f"Copy {cs}, backup requested{' — priority traffic, all units' if emergency else ''}. Units are being notified."
            if unit.get("incident_id"):
                out.refresh.append(unit["incident_id"])
            return out
        if ref is not None and (code in {None, "10-97", "10-23"} or "attach" in t):
            inc = await self.svc.get(ref)
            if not inc or inc["status"] == "closed":
                out.reply = f"{cs}, incident #{ref} isn't an active call."
                return out
            previous = await self.svc.attach(user_id, ref)
            if code == "10-23":
                await self.svc.set_status(user_id, "10-23")
            out.refresh = [ref] + ([previous] if previous else [])
            out.reply = phrases.ack_attach(cs, inc)
            return out
        if re.search(r"\b(clear|detach)\b", t) and code not in {"10-7"}:
            iid = await self.svc.detach(user_id)
            if iid is None and code != "10-8":
                await self.svc.set_status(user_id, "10-8")
            out.refresh = [iid] if iid else []
            out.reply = f"Copy {cs}, clear" + (f" of incident #{iid}" if iid else "") + ", showing you 10-8."
            return out
        if code:
            cleared = await self.svc.set_status(user_id, code)
            if cleared:
                out.refresh.append(cleared)
            elif unit.get("incident_id"):
                out.refresh.append(unit["incident_id"])
            out.reply = phrases.ack_status(cs, code, self.status_codes().get(code, {}).get("label", ""))
            return out
        out.board_changed = False
        out.reply = phrases.ask_again()
        return out
