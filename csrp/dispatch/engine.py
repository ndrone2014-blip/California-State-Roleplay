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
        if unit and self.is_unit_traffic(text):
            return await self.unit_traffic(user_id, unit, text)
        return await self.civilian(user_id, name, text)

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
