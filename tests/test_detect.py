"""In-game detection tests:  python -m unittest discover -s tests"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from csrp.erlc.detect import Detector, team_kind  # noqa: E402

TEAMS = {"cop1": "Police", "cop2": "Sheriff", "civ1": "Civilian", "civ2": "Civilian", "civ3": "Civilian", "fire1": "Fire"}


class DetectTests(unittest.TestCase):
    def test_team_kinds(self):
        self.assertEqual(team_kind("Police"), "leo")
        self.assertEqual(team_kind("Sheriff"), "leo")
        self.assertEqual(team_kind("Fire"), "noncombat")
        self.assertEqual(team_kind("DOT"), "noncombat")
        self.assertEqual(team_kind("Civilian"), "civ")

    def test_mass_rdm(self):
        d = Detector()
        out = []
        for i, v in enumerate(["civ2", "civ3", "cop1"]):
            out += d.kill(1000 + i * 20, "civ1", 1, v, None, TEAMS)
        self.assertEqual([a.kind for a in out], ["rdm"])
        self.assertEqual(out[0].victims, ["civ2", "civ3", "cop1"])
        # spread out over a long time: no alert
        d2 = Detector()
        out2 = []
        for i, v in enumerate(["civ2", "civ3", "cop1"]):
            out2 += d2.kill(1000 + i * 600, "civ1", 1, v, None, TEAMS)
        self.assertFalse([a for a in out2 if a.kind == "rdm"])

    def test_spawn_kill_and_cooldown(self):
        d = Detector()
        d.join("civ2", 1000)
        self.assertIn("spawn_kill", [a.kind for a in d.kill(1010, "civ1", 1, "civ2", 2, TEAMS)])
        d.join("civ3", 1020)
        self.assertNotIn("spawn_kill", [a.kind for a in d.kill(1025, "civ1", 1, "civ3", 3, TEAMS)])  # cooldown

    def test_team_kills(self):
        d = Detector()
        self.assertIn("team_kill", [a.kind for a in d.kill(1000, "cop1", 1, "cop2", 2, TEAMS)])
        self.assertIn("team_kill", [a.kind for a in d.kill(1000, "fire1", 3, "civ1", 4, TEAMS)])
        self.assertNotIn("team_kill", [a.kind for a in d.kill(1000, "cop2", 2, "civ2", 5, TEAMS)])

    def test_nlr_revenge(self):
        d = Detector()
        d.kill(1000, "civ1", 1, "civ2", 2, TEAMS)
        self.assertIn("nlr", [a.kind for a in d.kill(1200, "civ2", 2, "civ1", 1, TEAMS)])
        d2 = Detector()
        d2.kill(1000, "civ1", 1, "civ2", 2, TEAMS)
        self.assertNotIn("nlr", [a.kind for a in d2.kill(1000 + 900, "civ2", 2, "civ1", 1, TEAMS)])

    def test_combat_log(self):
        d = Detector()
        self.assertEqual([a.kind for a in d.leave(1000, "civ1", 1, wanted_stars=2)], ["combat_log"])
        d2 = Detector()
        d2.kill(1000, "civ1", 1, "civ2", 2, TEAMS)
        self.assertEqual([a.kind for a in d2.leave(1030, "civ1", 1)], ["combat_log"])
        self.assertEqual(d2.leave(5000, "civ3", 3), [])


if __name__ == "__main__":
    unittest.main()
