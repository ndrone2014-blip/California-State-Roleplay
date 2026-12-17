"""Offline tests for the life economy data and the news feed parser (no Discord needed)."""
import re
import unittest
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent


def load(path: str, start: str, end: str, extra: dict) -> dict:
    src = (ROOT / path).read_text(encoding="utf-8")
    ns = {"re": re, "Optional": Optional, **extra}
    exec(src[src.index(start):src.index(end)], ns)
    return ns


class LifeTests(unittest.TestCase):
    ns = load("csrp/cogs/life.py", "MAX_ENERGY = 100", "class Life", {})

    def test_item_lookup(self):
        fi = self.ns["find_item"]
        self.assertEqual(fi("fishing rod"), "fishing_rod")
        self.assertEqual(fi("lottery"), "lottery_ticket")
        self.assertEqual(fi("Beach House"), "beach_house")
        self.assertIsNone(fi("btc"))
        self.assertIsNone(fi("a"))

    def test_jobs_and_activities_use_real_items(self):
        items = self.ns["ITEMS"]
        for job in self.ns["JOBS"].values():
            for need in job["needs"]:
                for key in need if isinstance(need, list) else [need]:
                    self.assertTrue(key == "car" or key in items, key)
        for tool, _, _, table in self.ns["ACTIVITIES"].values():
            self.assertIn(tool, items)
            for key, weight in table:
                self.assertTrue(key is None or key in items)
                self.assertGreater(weight, 0)

    def test_store_items_have_prices_and_sell_for_less(self):
        for key, it in self.ns["ITEMS"].items():
            if it.get("price"):
                self.assertLessEqual(it["value"], it["price"], key)

    def test_promotions(self):
        self.assertEqual(self.ns["rank_of"](0), ("Trainee", 0))
        self.assertEqual(self.ns["rank_of"](10)[0], "Junior")


class NewsTests(unittest.TestCase):
    import datetime
    import email.utils
    import html
    import time
    import xml.etree.ElementTree as ET
    ns = load("csrp/cogs/news.py", "LA_WORDS =", "class News",
              {"html": html, "email": email, "datetime": datetime, "time": time, "ET": ET})

    def test_parse_rss_and_google_news_titles(self):
        rss = ("<?xml version='1.0'?><rss><channel><title>KTLA</title>"
               "<item><title>LAPD opens new station in Hollywood</title><link>https://ktla.com/a</link>"
               "<description>&lt;p&gt;The Los Angeles Police Department opened a station.&lt;/p&gt;</description>"
               "<pubDate>Thu, 17 Dec 2026 18:00:00 GMT</pubDate></item>"
               "<item><title>Storm hits Bay Area - SF Chronicle</title><link>https://news.google.com/x</link>"
               "<description>Storm hits Bay Area</description></item></channel></rss>")
        items = self.ns["parse_feed"](rss)
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["source"], "KTLA")
        self.assertNotIn("<p>", items[0]["summary"])
        self.assertEqual(items[1]["title"], "Storm hits Bay Area")
        self.assertEqual(items[1]["source"], "SF Chronicle")
        self.assertGreater(self.ns["score"](items[0]), self.ns["score"](items[1]))

    def test_bad_feed_is_ignored(self):
        self.assertEqual(self.ns["parse_feed"]("not xml"), [])


if __name__ == "__main__":
    unittest.main()
