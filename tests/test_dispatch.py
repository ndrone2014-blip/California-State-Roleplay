"""Dispatch tests. Run from the repo root:  python -m unittest discover -s tests -v"""
from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from csrp.db import Database  # noqa: E402
from csrp.dispatch.engine import DispatchEngine  # noqa: E402
from csrp.dispatch.service import DispatchService  # noqa: E402
from csrp.settings import cfg  # noqa: E402

CODES = {s["code"]: s for s in cfg("dispatch", "status_codes", default=[])}
CIV, OFFICER, OFFICER2 = 111, 222, 333


def run(coro):
    return asyncio.run(coro)


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(Path(self.tmp.name) / "t.db")
        self.svc = DispatchService(self.db)
        self.eng = DispatchEngine(self.svc, lambda: CODES)

    def tearDown(self):
        self.db.conn.close()
        self.tmp.cleanup()

    async def say(self, uid, text, name="Caller"):
        return await self.eng.handle(uid, name, text)

    # ------------------------------------------------------------ questions & self-initiated (Hive style)
    def test_queries_and_notes(self):
        async def go():
            await self.svc.register(OFFICER, "1L-24", "LAPD")
            await self.svc.set_status(OFFICER, "10-8")
            self.assertIn("No active calls", (await self.say(OFFICER, "highest priority call?")).reply)
            await self.say(CIV, "shots fired at the gas station on Main Street")
            await self.say(CIV, "car crash at the hospital")
            high = (await self.say(OFFICER, "what's the highest priority call")).reply
            self.assertIn("Highest priority is incident", high)
            self.assertIn("2 active calls", (await self.say(OFFICER, "any active calls")).reply)
            self.assertIn("1L-24", (await self.say(OFFICER, "available units?")).reply)
            self.assertIn("loud and clear", (await self.say(OFFICER, "radio check")).reply)
            out = await self.say(OFFICER, "note on 1: suspect fled on foot")
            self.assertIn("note added to incident #1", out.reply)
            self.assertIn("suspect fled on foot", (await self.say(OFFICER, "what's on 1")).reply)
            self.assertIn("No active BOLOs", (await self.say(OFFICER, "any bolos")).reply)
        run(go())

    def test_self_initiated_traffic_stop(self):
        async def go():
            await self.svc.register(OFFICER, "1L-24", "LAPD")
            out = await self.say(OFFICER, "10-11 traffic stop at Main and 5th")
            self.assertIsNotNone(out.created)
            self.assertEqual(out.created["nature"], "Traffic stop")
            self.assertIn("Main and 5th", out.reply)
            unit = await self.svc.unit(OFFICER)
            self.assertEqual(unit["status"], "10-23")
            self.assertEqual(unit["incident_id"], out.created["id"])
        run(go())

    # ------------------------------------------------------------ civilians
    def test_full_report_creates_incident(self):
        out = run(self.say(CIV, "car crash at the gas station, someone is hurt"))
        self.assertIsNotNone(out.created)
        self.assertEqual(out.created["location"], "Gas Station")
        self.assertEqual(out.created["priority"], "high")          # injuries raise priority
        self.assertIn("ems", out.created["kinds"])
        self.assertIn("#1", out.reply)

    def test_missing_location_asks_then_completes(self):
        async def flow():
            first = await self.say(CIV, "there's been a car crash")
            second = await self.say(CIV, "near the bank on main street")
            return first, second
        first, second = run(flow())
        self.assertIsNone(first.created)
        self.assertIn("location", first.reply.lower())
        self.assertIsNotNone(second.created)
        self.assertIn("Bank", second.created["location"])

    def test_small_talk_is_ignored(self):
        out = run(self.say(CIV, "hey guys whats up"))
        self.assertEqual(out.reply, "")
        self.assertIsNone(out.created)

    def test_duplicate_is_merged(self):
        async def flow():
            a = await self.say(CIV, "shots fired at the bank")
            b = await self.say(444, "someone is shooting near the bank")
            return a, b
        a, b = run(flow())
        self.assertIsNotNone(a.created)
        self.assertIsNone(b.created)
        self.assertEqual(b.merged_into, a.created["id"])
        notes = run(self.svc.get(a.created["id"]))["notes"]
        self.assertEqual(len(notes), 1)

    def test_shooting_is_critical(self):
        out = run(self.say(CIV, "shots fired at the jewelry store"))
        self.assertEqual(out.created["priority"], "critical")

    def test_spelling_mistakes_understood(self):
        out = run(self.say(CIV, "theres a acident on main st postal 214"))
        self.assertIsNotNone(out.created)
        self.assertIn("collision", out.created["nature"].lower())

    # ------------------------------------------------------------ units
    def register(self, uid=OFFICER, cs="1A-12"):
        return run(self.svc.register(uid, cs, "LAPD"))

    def test_status_change(self):
        self.register()
        out = run(self.say(OFFICER, "10-8"))
        self.assertIn("10-8", out.reply)
        self.assertEqual(run(self.svc.unit(OFFICER))["status"], "10-8")

    def test_ten_code_number_is_not_an_incident(self):
        """'show me 10-23' must set a status, not attach to incident #10."""
        self.register()
        self.assertIsNone(self.eng.incident_ref("show me going to 10-23"))
        self.assertEqual(self.eng.incident_ref("en route to 4"), 4)
        self.assertEqual(self.eng.incident_ref("attach to #12"), 12)
        self.assertEqual(self.eng.incident_ref("responding to call 7"), 7)

    def test_attach_on_scene_and_clear(self):
        self.register()
        inc = run(self.say(CIV, "fight at the gas station")).created
        out = run(self.say(OFFICER, f"show me en route to {inc['id']}"))
        self.assertIn(inc["id"], out.refresh)
        unit = run(self.svc.unit(OFFICER))
        self.assertEqual(unit["incident_id"], inc["id"])
        self.assertEqual(unit["status"], "10-97")
        self.assertEqual(run(self.svc.get(inc["id"]))["status"], "active")
        run(self.say(OFFICER, "10-23 on scene"))
        unit = run(self.svc.unit(OFFICER))
        self.assertEqual(unit["status"], "10-23")
        self.assertEqual(unit["incident_id"], inc["id"])           # on scene keeps the call
        out = run(self.say(OFFICER, "clear"))
        unit = run(self.svc.unit(OFFICER))
        self.assertIsNone(unit["incident_id"])
        self.assertEqual(unit["status"], "10-8")
        self.assertEqual(run(self.svc.get(inc["id"]))["status"], "pending")

    def test_attach_closed_incident_refused(self):
        self.register()
        inc = run(self.say(CIV, "fight at the gas station")).created
        run(self.svc.close(inc["id"], None))
        out = run(self.say(OFFICER, f"attach {inc['id']}"))
        self.assertIn("isn't an active call", out.reply)

    def test_backup_and_panic(self):
        self.register()
        out = run(self.say(OFFICER, "requesting backup"))
        self.assertEqual(out.backup["urgency"], "routine")
        out = run(self.say(OFFICER, "10-99"))
        self.assertEqual(out.backup["urgency"], "emergency")
        self.assertEqual(run(self.svc.unit(OFFICER))["status"], "10-99")

    def test_close_frees_units(self):
        self.register(OFFICER, "1A-12")
        self.register(OFFICER2, "2B-4")
        inc = run(self.say(CIV, "robbery at the bank")).created
        run(self.say(OFFICER, f"en route to {inc['id']}"))
        run(self.say(OFFICER2, f"attach {inc['id']}"))
        cleared = run(self.svc.close(inc["id"], None))
        self.assertCountEqual(cleared, [OFFICER, OFFICER2])
        self.assertEqual(run(self.svc.unit(OFFICER))["status"], "10-8")

    def test_registered_unit_can_still_report(self):
        self.register()
        out = run(self.say(OFFICER, "vehicle fire at the gas station"))
        self.assertIsNotNone(out.created)

    def test_unclear_unit_traffic(self):
        self.register()
        out = run(self.say(OFFICER, "backup maybe later idk"))   # 'backup' -> request
        self.assertIsNotNone(out.backup)

    def test_ai_fallback_used_when_local_fails(self):
        async def fake_ai(text):
            return {"is_emergency": True, "nature": "Suspicious package", "location": "City Hall", "priority": "high",
                    "departments": ["law"]}
        self.eng.ai_parse = fake_ai
        out = run(self.say(CIV, "there's a weird box left outside city hall"))
        self.assertIsNotNone(out.created)


if __name__ == "__main__":
    unittest.main()
