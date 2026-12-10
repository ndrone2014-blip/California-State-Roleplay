"""Dispatcher wording (adapted from Hive Dispatch | ERLC). Every phrase is built only from stored incident facts,
and variants rotate so the dispatcher does not repeat the same sentence back-to-back."""
from __future__ import annotations

import random
from collections import defaultdict

PRIORITIES = ["low", "routine", "medium", "high", "critical"]
PRIORITY_RANK = {p: i for i, p in enumerate(PRIORITIES)}
PRIORITY_LABEL = {"low": "Low", "routine": "Routine", "medium": "Medium", "high": "High", "critical": "Critical"}
PRIORITY_EMOJI = {"low": "⚪", "routine": "🟢", "medium": "🟡", "high": "🟠", "critical": "🔴"}
PRIORITY_COLOR = {"low": 0x99AAB5, "routine": 0x3BA55D, "medium": 0xFAA61A, "high": 0xF47B20, "critical": 0xED4245}
KIND_LABEL = {"law": "🚓 Law enforcement", "fire": "🚒 Fire", "ems": "🚑 EMS", "special": "🛡️ SWAT", "dot": "🚧 DOT"}

_last: dict[str, int] = defaultdict(lambda: -1)


def pick(key: str, options: list[str]) -> str:
    if len(options) == 1:
        return options[0]
    choices = [i for i in range(len(options)) if i != _last[key]]
    i = random.choice(choices)
    _last[key] = i
    return options[i]


def _article(word: str) -> str:
    return "an" if word[:1].lower() in "aeiou" else "a"


def call_received(inc: dict) -> str:
    loc = inc.get("location") or "location unknown"
    nature = (inc.get("nature") or "call for service").lower()
    n = inc["id"]
    return pick("received", [
        f"Copy, 911 call received. Incident #{n}, {nature} at {loc}. Units are being notified.",
        f"Understood. I've opened incident #{n} for {_article(nature)} {nature} at {loc} and alerted available units.",
        f"10-4. Incident #{n} is entered: {nature}, {loc}. Stay on the line if anything changes.",
    ])


def duplicate(inc: dict) -> str:
    loc = inc.get("location") or "the same location"
    return pick("dup", [
        f"Copy, that matches active incident #{inc['id']} at {loc}. I've added your information to the call.",
        f"Already working that one: incident #{inc['id']}, {loc}. Your details were added to the call.",
    ])


def ack_status(callsign: str, code: str, label: str) -> str:
    return pick("ack_status", [f"{callsign}, copy, showing you {code}, {label}.", f"10-4 {callsign}, {code}, {label}.",
                               f"Copy {callsign}, you're {code}, {label}."])


def ack_attach(callsign: str, inc: dict) -> str:
    loc = inc.get("location") or "location unavailable"
    return pick("ack_attach", [f"{callsign}, copy, attached to incident {inc['id']}, {loc}.",
                               f"10-4 {callsign}, you're on incident {inc['id']}, {loc}.",
                               f"Copy {callsign}, showing you assigned to incident {inc['id']} at {loc}."])


def ask_again() -> str:
    return pick("say_again", ["Dispatch, say again? I didn't copy that.", "Unable to copy, repeat your traffic.",
                              "Say again? Give me the nature and the location."])


def broadcast(inc: dict, agency: str) -> str:
    loc = inc.get("location") or "a location not yet provided"
    nature = (inc.get("nature") or "a call for service").lower()
    prio = PRIORITY_LABEL.get(inc.get("priority") or "", "")
    opener = pick("bc", [f"{agency} to all units, incident {inc['id']}: {nature} at {loc}.",
                         f"All units, be advised, {_article(nature)} {nature} at {loc}. Incident {inc['id']}.",
                         f"Units in the area, respond to {nature}, location {loc}. Incident {inc['id']}."])
    return f"{opener} {prio} priority." if prio else opener
