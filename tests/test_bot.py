"""Logic + consistency tests (no Discord connection needed). Run:  python -m unittest discover -s tests -v

These catch the mistakes that would otherwise only show up live: a missing banner or emoji, a button nobody handles,
text over Discord's limits, a broken config, a bad database migration.
"""
from __future__ import annotations

import ast
import re
import sqlite3
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from csrp import util  # noqa: E402
from csrp.db import Database  # noqa: E402

CONFIG = tomllib.loads((ROOT / "config.example.toml").read_text(encoding="utf-8"))
CODE = {p: p.read_text(encoding="utf-8") for p in (ROOT / "csrp").rglob("*.py")}
ALL_CODE = "\n".join(CODE.values())
def bot_constant(name: str):
    """Read a constant (COGS, ROLE_KEYS...) from csrp/bot.py without importing discord."""
    tree = ast.parse((ROOT / "csrp" / "bot.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise KeyError(name)


BANNERS = {p.stem for p in (ROOT / "assets" / "banners").glob("*.png")}
EMOJIS = {p.stem for p in (ROOT / "assets" / "emojis").glob("*.png")} | {p.stem for p in (ROOT / "assets" / "emojis").glob("*.gif")}


class UtilTests(unittest.TestCase):
    def test_parse_amount(self):
        self.assertEqual(util.parse_amount("500", 1000), 500)
        self.assertEqual(util.parse_amount("10k", 0), 10_000)
        self.assertEqual(util.parse_amount("1.5m", 0), 1_500_000)
        self.assertEqual(util.parse_amount("all", 1234), 1234)
        self.assertEqual(util.parse_amount("half", 1001), 500)
        self.assertEqual(util.parse_amount("50%", 300), 150)
        self.assertEqual(util.parse_amount("2,500", 0), 2500)
        for bad in ["", "abc", "-5", "1e999", "five"]:
            with self.assertRaises(ValueError):
                util.parse_amount(bad, 100)

    def test_levels(self):
        self.assertEqual(util.level_from_xp(0), (0, 0, 100))
        self.assertEqual(util.level_from_xp(100)[0], 1)
        total = sum(util.xp_for_next(i) for i in range(10))
        self.assertEqual(util.level_from_xp(total)[0], 10)

    def test_spam(self):
        self.assertTrue(util.looks_like_spam("aaaaaaa"))
        self.assertTrue(util.looks_like_spam("sdfghjkl"))
        self.assertTrue(util.looks_like_spam("😂😂"))
        self.assertFalse(util.looks_like_spam("anyone up for a session tonight?"))

    def test_durations(self):
        self.assertEqual(util.parse_duration("1d 12h"), 129600)
        self.assertEqual(util.parse_duration("30m"), 1800)
        self.assertIsNone(util.parse_duration("soon"))
        self.assertEqual(util.fmt_duration(3600), "1h 0m")


class DatabaseTests(unittest.TestCase):
    def test_migrates_old_database(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "old.db"
            c = sqlite3.connect(path)
            c.execute("CREATE TABLE tickets (id INTEGER PRIMARY KEY AUTOINCREMENT, channel_id INTEGER, user_id INTEGER, category TEXT, "
                      "status TEXT DEFAULT 'open', claimed_by INTEGER, created_at REAL, closed_at REAL, closed_by INTEGER, reason TEXT)")
            c.execute("INSERT INTO tickets(channel_id, user_id, category, created_at) VALUES (1, 2, 'general', 0)")
            c.commit()
            c.close()
            db = Database(path)
            cols = {r[1] for r in db.conn.execute("PRAGMA table_info(tickets)")}
            self.assertTrue({"urgency", "subject", "fields", "rating", "message_id", "close_requested_by"} <= cols)
            self.assertEqual(db.conn.execute("SELECT urgency FROM tickets").fetchone()[0], "normal")
            db.conn.close()


class ConfigTests(unittest.TestCase):
    def test_application_forms(self):
        forms = CONFIG["applications"]["forms"]
        keys = [f["key"] for f in forms]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertTrue({"staff", "lapd", "chp", "lafd"} <= set(keys))
        for f in forms:
            self.assertLessEqual(len(f["questions"]), 25, f["key"])
            for q in f["questions"]:
                self.assertIn(q.get("type", "short"), {"short", "long", "yesno"}, q)
                self.assertTrue(q.get("q"), q)
                self.assertLess(len(q["q"]), 300)

    def test_departments_link_to_forms(self):
        forms = {f["key"] for f in CONFIG["applications"]["forms"]}
        for d in CONFIG["departments"]:
            self.assertIn(d["application"], forms, d["key"])
            size = len(d["overview"]) + sum(map(len, d["divisions"] + d["ranks"] + d["requirements"])) + 400
            self.assertLess(size, 3800, f"{d['key']} profile is too long for one Discord message")

    def test_ticket_categories(self):
        cats = CONFIG["tickets"]["categories"]
        self.assertLessEqual(len(cats), 25)
        names = {c["key"] for c in cats}
        self.assertTrue({"staff_report", "partnership", "department", "player_report", "ban_appeal"} <= names)
        self.assertIn(CONFIG["marketplace"]["purchase_ticket"], names)
        ROLE_KEYS = bot_constant("ROLE_KEYS")
        for c in cats:
            self.assertLessEqual(len(c.get("fields", [])), 3, c["key"])       # modal: subject + details + 3 = 5 max
            for f in c.get("fields", []):
                self.assertLessEqual(len(f["label"]), 45, f["label"])        # Discord modal label limit
            self.assertIn(c["role"], ROLE_KEYS, f"{c['key']} uses unknown role key {c['role']}")

    def test_regulations_fit(self):
        """Long sections are paged; every page must fit in one Components V2 message."""
        src = (ROOT / "csrp" / "cogs" / "regulations.py").read_text(encoding="utf-8")
        ns: dict = {}
        exec(src[src.index("PAGE_CHARS ="):src.index("def sections(")] + src[src.index("def pages("):src.index("class Regulations")], ns)
        for r in CONFIG["regulations"]:
            chunks = ns["pages"](r["text"])
            self.assertEqual("".join(chunks).replace("\n", ""), r["text"].strip().replace("\n", ""), r["key"])
            for c in chunks:
                self.assertLess(len(c) + 600, 4000, r["key"])
        self.assertIn("staff", {r["key"] for r in CONFIG["regulations"]})
        self.assertGreater(len(next(r for r in CONFIG["regulations"] if r["key"] == "erlc")["text"]), 4000)

    def test_partnership_minimum(self):
        self.assertGreaterEqual(CONFIG["partnerships"]["min_members"], 25)
        self.assertIn("25", next(r for r in CONFIG["regulations"] if r["key"] == "partnerships")["text"])

    def test_event_times(self):
        now = 1765000000.0
        self.assertEqual(util.parse_when("in 2h", now), now + 7200)
        self.assertEqual(util.parse_when("2026-12-20 19:00", now, -8), 1797822000.0)   # 19:00 PST = 03:00 UTC next day
        self.assertEqual(util.parse_when("<t:1700000000:F>", now), 1700000000.0)
        t = util.parse_when("7:30 pm", now, 0)
        self.assertTrue(now < t <= now + 86400)
        self.assertIsNone(util.parse_when("someday", now))
        self.assertIsNone(util.parse_when("25:00", now))

    def test_status_codes(self):
        codes = {s["code"] for s in CONFIG["dispatch"]["status_codes"]}
        self.assertTrue({"10-8", "10-7", "10-97", "10-23", "10-99"} <= codes)


class ConsistencyTests(unittest.TestCase):
    def test_every_banner_exists(self):
        used = set(re.findall(r'Panel\("([a-z_]+)"', ALL_CODE)) | set(re.findall(r'banner="([a-z_]+)"', ALL_CODE))
        missing = used - BANNERS
        self.assertFalse(missing, f"missing banner images: {missing}")

    def test_every_emoji_exists(self):
        text = ALL_CODE + (ROOT / "config.example.toml").read_text(encoding="utf-8")
        used = set(re.findall(r'csrp:([a-z_]+)"', text)) | set(re.findall(r"ui\.e\(['\"]([a-z_]+)['\"]\)", text))
        used |= set(re.findall(r'"csrp:([a-z_]+) ', text))
        missing = used - EMOJIS
        self.assertFalse(missing, f"missing emoji images: {missing}")

    def test_every_button_area_is_routed(self):
        areas = set(re.findall(r'ui\.cid\("([a-z]+)"', ALL_CODE))
        routed = set(re.findall(r'bot\.route\("([a-z]+)"', ALL_CODE))
        self.assertFalse(areas - routed, f"buttons with no handler: {areas - routed}")

    def test_every_cog_loads_from_a_file(self):
        COGS = bot_constant("COGS")
        for name in COGS:
            path = ROOT / "csrp" / "cogs" / f"{name}.py"
            self.assertTrue(path.exists(), name)
            self.assertIn("async def setup(bot", path.read_text(encoding="utf-8"), name)

    def test_custom_ids_short_enough(self):
        for m in re.finditer(r'ui\.cid\(([^)]*)\)', ALL_CODE):
            literal = "csrp:" + ":".join(re.findall(r'"([^"]*)"', m.group(1)))
            self.assertLess(len(literal), 80, literal)

    def test_slash_command_limits(self):
        top = set()
        for path, code in CODE.items():
            top |= set(re.findall(r'app_commands\.Group\(name="([\w-]+)"', code))
            top |= set(re.findall(r'group_name="([\w-]+)"', code))
            top |= set(re.findall(r'@app_commands\.command\(name="([\w-]+)"', code)) if "GroupCog" not in code else set()
            top |= set(re.findall(r'@commands\.hybrid_command\(name="([\w-]+)"', code))
            for m in re.finditer(r'description="([^"]*)"', code):
                self.assertLessEqual(len(m.group(1)), 100, f"{path.name}: {m.group(1)[:50]}")
        self.assertLess(len(top), 100, "Discord allows at most 100 slash commands")

    def test_animated_and_new_assets(self):
        for name in ("live", "offair", "siren_live"):
            self.assertTrue((ROOT / "assets" / "emojis" / f"{name}.gif").exists(), name)
        self.assertTrue((ROOT / "assets" / "antiping.gif").exists())
        self.assertTrue((ROOT / "assets" / "emojis" / "VERSION").exists())
        for name in ("session_started", "session_ended", "goodbye", "boosters", "events", "partnerships", "staff_rules", "logs"):
            self.assertIn(name, BANNERS)

    def test_newspaper_renders(self):
        from csrp import newspaper
        from PIL import Image
        ed = {"masthead": "Los Angeles Daily Report", "date": "12 Dec, 2026", "corner": "CALRPX",
              "headline": "CHP Pursuit Ends Safely on the Freeway", "brief": "Officers ended a pursuit. " * 15,
              "side_headline": "LAFD Saves Diner", "side_story": "Crews knocked down a kitchen fire. " * 5}
        img = Image.open(newspaper.render(ed))
        self.assertEqual(img.width, 1100)
        self.assertGreater(img.height, 700)

    def test_voice_news_rpinfo_assets(self):
        for name in ("radio_in.wav", "radio_out.wav", "priority.wav"):
            self.assertTrue((ROOT / "assets" / "sounds" / name).exists(), name)
        for name in ("news", "rpinfo", "boosted", "voice"):
            self.assertIn(name, BANNERS)
        src = (ROOT / "csrp" / "cogs" / "regulations.py").read_text(encoding="utf-8")
        ns: dict = {}
        exec(src[src.index("PAGE_CHARS ="):src.index("def sections(")] + src[src.index("def pages("):src.index("class Regulations")], ns)
        keys = [r["key"] for r in CONFIG["roleplay_info"]]
        self.assertIn("codes", keys)
        for r in CONFIG["roleplay_info"]:
            for c in ns["pages"](r["text"]):
                self.assertLess(len(c) + 600, 4000, r["key"])

    def test_new_feature_banners_and_chart(self):
        for name in ("player_joined", "player_left", "detection", "rdm", "combat_log", "team_kill", "appeals", "roster",
                     "training", "server_stats", "birthday", "staff_week", "strikes", "daily", "backup", "doctor", "activity"):
            self.assertIn(name, BANNERS)
        from csrp import images
        from PIL import Image
        self.assertEqual(Image.open(images.activity_chart(list(range(24)), -6)).size, (1000, 360))

    def test_roleplay_and_safety_assets(self):
        for name in ("session_schedule", "session_report", "spot_open", "invites", "milestone", "raid", "alt", "id_card",
                     "warrant", "court", "business", "callsign"):
            self.assertIn(name, BANNERS)
        from csrp import images
        from PIL import Image
        card = Image.open(images.id_card({"first": "Jordan", "last": "Ramirez", "number": "D1234567", "dob": "04/18/1996"}, None))
        self.assertEqual(card.size, (1012, 638))
        import difflib
        self.assertGreater(difflib.SequenceMatcher(None, "troll_king", "troll_king2").ratio(), 0.8)

    def test_holiday_themes(self):
        import datetime
        import tempfile
        from csrp import themes
        self.assertEqual(themes.theme_for(datetime.date(2026, 12, 12)), "christmas")
        self.assertEqual(themes.theme_for(datetime.date(2027, 1, 2)), "newyear")
        self.assertEqual(themes.theme_for(datetime.date(2026, 10, 31)), "halloween")
        self.assertEqual(themes.theme_for(datetime.date(2026, 7, 4)), "july4")
        self.assertIsNone(themes.theme_for(datetime.date(2026, 5, 5)))
        self.assertIsNone(themes.current("off", 0))
        self.assertEqual(themes.current("halloween", 0), "halloween")
        old = themes.CACHE
        themes.CACHE = Path(tempfile.mkdtemp())
        try:
            for th in themes.THEMES:
                for name in ("sessions", "footer"):
                    out = themes.themed_path(ROOT / "assets" / "banners" / f"{name}.png", th)
                    self.assertNotEqual(out.parent, ROOT / "assets" / "banners", th)
        finally:
            themes.CACHE = old

    def test_honeypot_assets_and_hidden_providers(self):
        self.assertIn("honeypot", BANNERS)
        self.assertIn("honeypot_hit", BANNERS)
        for name in ("honeypot", "bee", "notype"):
            self.assertIn(name, EMOJIS)
        src = (ROOT / "csrp" / "cogs" / "verification.py").read_text(encoding="utf-8")
        self.assertIn('NEEDS_KEY = {"bloxlink": "BLOXLINK_API_KEY", "rover": "ROVER_API_KEY"}', src)
        self.assertEqual(CONFIG["honeypot"]["action"], "softban")
        for name in ("check", "siren", "trophy", "members"):
            self.assertIn(f"{name}_xmas", EMOJIS)
            self.assertIn(f"{name}_spooky", EMOJIS)

    def test_python_syntax(self):
        for path, code in CODE.items():
            ast.parse(code, filename=str(path))


if __name__ == "__main__":
    unittest.main()
