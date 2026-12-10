"""Incidents, units and BOLOs (storage + rules). The Discord side lives in csrp/cogs/dispatch.py."""
from __future__ import annotations

import json
import time
from typing import Optional

from ..db import Database
from . import nlu
from .phrases import PRIORITY_RANK

FAMILY = {"Traffic collision": "collision", "Multi-vehicle collision": "collision", "Robbery": "robbery",
          "Major robbery": "robbery", "Armed subject": "weapon", "Shots fired / shooting": "weapon"}


class DispatchService:
    def __init__(self, db: Database):
        self.db = db

    # ---------------------------------------------------------------- incidents
    async def create(self, *, source: str, nature: str, category: Optional[str], location: Optional[str], description: str,
                     caller: str, caller_id: Optional[int], priority: str, kinds: set[str], created_by: Optional[int],
                     erlc_key: Optional[str] = None) -> dict:
        iid = await self.db.execute(
            "INSERT INTO incidents(source, nature, category, location, description, caller, caller_id, priority, kinds, status, "
            "erlc_key, created_by, created_at) VALUES(?,?,?,?,?,?,?,?,?, 'pending', ?,?,?)",
            (source, nature[:120], category, (location or None) and location[:150], description[:1500], caller[:100], caller_id,
             priority, json.dumps(sorted(kinds)), erlc_key, created_by, time.time()))
        return await self.get(iid)

    async def get(self, iid: int) -> Optional[dict]:
        row = await self.db.one("SELECT * FROM incidents WHERE id = ?", (iid,))
        if row:
            row["kinds"] = json.loads(row["kinds"] or "[]")
            row["notes"] = json.loads(row["notes"] or "[]")
        return row

    async def by_erlc_key(self, key: str) -> Optional[dict]:
        row = await self.db.one("SELECT id FROM incidents WHERE erlc_key = ?", (key,))
        return await self.get(row["id"]) if row else None

    async def active(self) -> list[dict]:
        rows = await self.db.all("SELECT id FROM incidents WHERE status != 'closed' ORDER BY id DESC LIMIT 50")
        out = [await self.get(r["id"]) for r in rows]
        return sorted([i for i in out if i], key=lambda i: (-PRIORITY_RANK.get(i["priority"] or "routine", 1), i["id"]))

    async def add_note(self, iid: int, author: str, text: str) -> None:
        inc = await self.get(iid)
        if not inc:
            return
        notes = inc["notes"] + [{"by": author[:60], "text": text[:500], "at": time.time()}]
        await self.db.execute("UPDATE incidents SET notes = ? WHERE id = ?", (json.dumps(notes[-15:]), iid))

    async def update(self, iid: int, **fields) -> None:
        allowed = {"location", "nature", "priority", "description", "message_id", "status"}
        sets = {k: v for k, v in fields.items() if k in allowed}
        if sets:
            await self.db.execute(f"UPDATE incidents SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ?", (*sets.values(), iid))

    async def close(self, iid: int, by: Optional[int]) -> list[int]:
        """Close an incident; units on it are cleared back to available. Returns the cleared unit user IDs."""
        await self.db.execute("UPDATE incidents SET status = 'closed', closed_at = ?, closed_by = ? WHERE id = ?", (time.time(), by, iid))
        units = await self.db.all("SELECT user_id FROM units WHERE incident_id = ?", (iid,))
        await self.db.execute("UPDATE units SET incident_id = NULL, status = '10-8', updated_at = ? WHERE incident_id = ?", (time.time(), iid))
        return [u["user_id"] for u in units]

    async def find_duplicate(self, category: Optional[str], location: Optional[str], window_s: int = 1800) -> Optional[dict]:
        if not location or not category:
            return None    # never merge on location alone: two emergencies can happen at one place
        want = FAMILY.get(category, category)
        for inc in await self.active():
            if time.time() - inc["created_at"] > window_s:
                continue
            have = FAMILY.get(inc.get("category") or "", inc.get("category"))
            if have and want != have:
                continue
            if nlu.locations_match(location, inc.get("location")):
                return inc
        return None

    # ---------------------------------------------------------------- units
    async def unit(self, user_id: int) -> Optional[dict]:
        return await self.db.one("SELECT * FROM units WHERE user_id = ?", (user_id,))

    async def units(self) -> list[dict]:
        return await self.db.all("SELECT * FROM units ORDER BY department, callsign")

    async def units_on(self, iid: int) -> list[dict]:
        return await self.db.all("SELECT * FROM units WHERE incident_id = ? ORDER BY callsign", (iid,))

    async def register(self, user_id: int, callsign: str, department: str) -> dict:
        await self.db.execute("INSERT INTO units(user_id, callsign, department, status, updated_at) VALUES(?,?,?, '10-7', ?) "
                              "ON CONFLICT(user_id) DO UPDATE SET callsign = excluded.callsign, department = excluded.department",
                              (user_id, callsign.upper()[:20], department[:40], time.time()))
        return await self.unit(user_id)

    async def unregister(self, user_id: int) -> None:
        await self.db.execute("DELETE FROM units WHERE user_id = ?", (user_id,))

    async def set_status(self, user_id: int, code: str) -> Optional[int]:
        """Returns the incident the unit was cleared from (10-8 / 10-7 clear the unit), if any."""
        unit = await self.unit(user_id)
        if not unit:
            return None
        cleared = None
        if code in {"10-8", "10-7"} and unit["incident_id"]:
            cleared = unit["incident_id"]
            await self.db.execute("UPDATE units SET incident_id = NULL WHERE user_id = ?", (user_id,))
            await self._sync_status(cleared)
        await self.db.execute("UPDATE units SET status = ?, updated_at = ? WHERE user_id = ?", (code, time.time(), user_id))
        return cleared

    async def attach(self, user_id: int, iid: int) -> Optional[int]:
        """Attach a unit; returns the incident it was moved off (if any)."""
        unit = await self.unit(user_id)
        if not unit:
            return None
        previous = unit["incident_id"] if unit["incident_id"] and unit["incident_id"] != iid else None
        await self.db.execute("UPDATE units SET incident_id = ?, status = '10-97', updated_at = ? WHERE user_id = ?", (iid, time.time(), user_id))
        await self.db.execute("UPDATE incidents SET status = 'active' WHERE id = ? AND status = 'pending'", (iid,))
        if previous:
            await self._sync_status(previous)
        return previous

    async def detach(self, user_id: int) -> Optional[int]:
        unit = await self.unit(user_id)
        if not unit or not unit["incident_id"]:
            return None
        iid = unit["incident_id"]
        await self.db.execute("UPDATE units SET incident_id = NULL, status = '10-8', updated_at = ? WHERE user_id = ?", (time.time(), user_id))
        await self._sync_status(iid)
        return iid

    async def _sync_status(self, iid: int) -> None:
        left = await self.db.one("SELECT COUNT(*) AS n FROM units WHERE incident_id = ?", (iid,))
        if left["n"] == 0:
            await self.db.execute("UPDATE incidents SET status = 'pending' WHERE id = ? AND status = 'active'", (iid,))

    # ---------------------------------------------------------------- BOLOs
    async def add_bolo(self, kind: str, subject: str, reason: str, plate: str, by: int) -> dict:
        bid = await self.db.execute("INSERT INTO bolos(kind, subject, reason, plate, by_id, created_at) VALUES(?,?,?,?,?,?)",
                                    (kind, subject[:200], reason[:500], plate[:20], by, time.time()))
        return await self.db.one("SELECT * FROM bolos WHERE id = ?", (bid,))

    async def bolos(self) -> list[dict]:
        return await self.db.all("SELECT * FROM bolos WHERE active = 1 ORDER BY id DESC LIMIT 25")

    async def clear_bolo(self, bid: int) -> bool:
        row = await self.db.one("SELECT id FROM bolos WHERE id = ? AND active = 1", (bid,))
        if row:
            await self.db.execute("UPDATE bolos SET active = 0 WHERE id = ?", (bid,))
        return bool(row)
