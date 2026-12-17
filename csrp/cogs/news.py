"""California Daily News: real Los Angeles & California news as a newspaper front page.

The bot reads the RSS feeds of local LA newsrooms and Google News (no API key needed), picks the newest Los Angeles stories
and (when an AI key is set) writes a short summary of them in its own words. Every edition links to the original articles.

/news            — staff get a private preview with Post / Next stories / Write my own / Cancel. Nothing posts until "Post".
[news] auto_hours posts a new edition automatically every N hours (default: once a day).
"""
from __future__ import annotations

import asyncio
import datetime
import email.utils
import html
import json
import logging
import re
import secrets
import time
import xml.etree.ElementTree as ET
from typing import Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import newspaper, ui
from ..ai.manager import AIUnavailable
from ..bot import CSRPBot, staff_only
from ..settings import cfg

log = logging.getLogger(__name__)

DEFAULT_FEEDS = [
    "https://news.google.com/rss/search?q=%22Los+Angeles%22+when:2d&hl=en-US&gl=US&ceid=US:en",
    "https://ktla.com/feed/",
    "https://abc7.com/feed/",
    "https://www.latimes.com/california/rss2.0.xml",
    "https://news.google.com/rss/search?q=California+when:2d&hl=en-US&gl=US&ceid=US:en",
]

# Los Angeles stories are preferred; California stories fill the rest of the page.
LA_WORDS = re.compile(r"\b(los angeles|l\.a\.|la county|lapd|lafd|hollywood|santa monica|long beach|pasadena|burbank|glendale|"
                      r"malibu|compton|inglewood|torrance|downtown la|san fernando|valley|venice|culver city|socal|"
                      r"southern california|metro|dodgers|lakers|clippers|rams|chargers|kings|galaxy|lafc|caltrans)\b", re.I)
CA_WORDS = re.compile(r"\b(california|calif\.|sacramento|san diego|san francisco|bay area|orange county|newsom|chp|cal fire)\b", re.I)
# stories the server's front page skips (it's a community for all ages)
SKIP = re.compile(r"\b(murder\w*|suicid\w*|rape\w*|sexual\w*|sex|molest\w*|corpse|dismember\w*|decapitat\w*|child abuse|"
                  r"porn\w*|overdos\w*|massacre)\b", re.I)

SYSTEM = """You are the editor of "{masthead}", a newspaper front page posted in a Discord community for all ages.
Summarise REAL news stories from Los Angeles and California using ONLY the facts in the headlines and snippets provided.
Rules:
- Write in your own words, past tense, calm and neutral like a wire report. Do not copy sentences from the snippets.
- Never invent names, numbers, quotes or details that are not in the material. If something is unclear, leave it out.
- No opinions, no politics commentary, no graphic details.
Return ONLY a JSON object:
"headline": 4-10 words for the first story;
"brief_title": 1-2 words for the side box, e.g. "LOS ANGELES", "CALIFORNIA", "SOCAL";
"brief": the first story, 70-120 words, 2 short paragraphs separated by \\n;
"caption": one line, max 12 words, describing the first story;
"side_headline": 3-8 words for the second story;
"side_story": the second story, 40-70 words."""


def strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", html.unescape(text or ""))
    return re.sub(r"\s+", " ", text).strip()


def parse_feed(xml_text: str) -> list[dict]:
    """RSS 2.0 / Atom items -> [{title, link, source, summary, ts}]."""
    out = []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return out
    channel_title = strip_html(root.findtext("channel/title") or "")
    for it in root.iter():
        tag = it.tag.split("}")[-1]
        if tag not in ("item", "entry"):
            continue
        get = {c.tag.split("}")[-1]: c for c in it}
        title = strip_html(get["title"].text if "title" in get else "")
        link = ""
        if "link" in get:
            link = (get["link"].text or get["link"].get("href") or "").strip()
        source = strip_html(get["source"].text) if "source" in get and get["source"].text else ""
        if not source and " - " in title and "news.google" in link:
            title, source = title.rsplit(" - ", 1)
        source = source or channel_title.split(" - ")[0].split("|")[0].strip()
        desc = get.get("description") if get.get("description") is not None else get.get("summary")
        summary = strip_html(desc.text if desc is not None and desc.text else "")
        if summary.startswith(title[:40]):
            summary = ""       # Google News repeats the title in the description
        ts = 0.0
        for key in ("pubDate", "published", "updated"):
            if key in get and get[key].text:
                try:
                    ts = email.utils.parsedate_to_datetime(get[key].text).timestamp()
                except (TypeError, ValueError):
                    try:
                        ts = datetime.datetime.fromisoformat(get[key].text.replace("Z", "+00:00")).timestamp()
                    except ValueError:
                        ts = 0.0
                break
        if title and link.startswith("http"):
            out.append({"title": title[:200], "link": link, "source": source[:60] or "News", "summary": summary[:400], "ts": ts})
    return out


def norm(title: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", title.lower())[:60]


def score(item: dict) -> float:
    text = f"{item['title']} {item['summary']}"
    s = 3.0 if LA_WORDS.search(text) else 1.5 if CA_WORDS.search(text) else 0.0
    age_h = (time.time() - item["ts"]) / 3600 if item["ts"] else 24
    return s - min(age_h, 48) / 16


class News(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.drafts: dict[str, dict] = {}
        self.cache: tuple[float, list[dict]] = (0.0, [])
        bot.route("news", self.on_component)
        self.auto.start()

    def cog_unload(self) -> None:
        self.auto.cancel()

    # ---------------------------------------------------------------- reading the news
    async def fetch(self) -> list[dict]:
        if time.time() - self.cache[0] < 600 and self.cache[1]:
            return self.cache[1]
        feeds = cfg("news", "feeds", default=None) or DEFAULT_FEEDS
        session = self.bot.http_session or aiohttp.ClientSession()
        headers = {"User-Agent": "Mozilla/5.0 (compatible; CSRP-NewsBot/1.0)"}

        async def one(url: str) -> list[dict]:
            try:
                async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=12)) as r:
                    if r.status != 200:
                        return []
                    return parse_feed(await r.text(errors="ignore"))
            except (aiohttp.ClientError, asyncio.TimeoutError, UnicodeDecodeError):
                return []

        results = await asyncio.gather(*(one(u) for u in feeds))
        if session is not self.bot.http_session:
            await session.close()
        seen, items = set(), []
        for item in (i for group in results for i in group):
            key = norm(item["title"])
            if key in seen or SKIP.search(item["title"] + " " + item["summary"]):
                continue
            if item["ts"] and time.time() - item["ts"] > 3 * 86400:
                continue
            seen.add(key)
            items.append(item)
        items.sort(key=score, reverse=True)
        self.cache = (time.time(), items)
        return items

    async def pick(self, skip: int = 0) -> list[dict]:
        """The next two stories that weren't posted before."""
        posted = set(await self.bot.db.get("news:posted", []) or [])
        fresh = [i for i in await self.fetch() if norm(i["title"]) not in posted]
        return fresh[skip * 2: skip * 2 + 2]

    def base(self) -> dict:
        return {"masthead": cfg("news", "masthead", default="California Daily News"),
                "corner": cfg("erlc", "join_code", default="CALRPX"),
                "date": datetime.datetime.now().strftime("%d %b, %Y").lstrip("0"),
                "edition_label": cfg("news", "edition_label", default="Los Angeles edition")}

    @staticmethod
    def filled(ed: dict) -> dict:
        """Never leave the lower half of the page empty: fill it with a short note about the server."""
        if (ed.get("side_headline") or "").strip() and (ed.get("side_story") or "").strip():
            return ed
        code = cfg("erlc", "join_code", default="CALRPX")
        return {**ed, "side_headline": f"Patrol Los Angeles With {ui.brand()}"[:70],
                "side_story": (f"Want to live the California life yourself? Join our ER:LC private server with the code {code}. "
                               "Police, fire, highway patrol, Caltrans and civilian roleplay run every day, with a friendly "
                               "community and an active staff team.")}

    @staticmethod
    def clean(data: dict) -> Optional[dict]:
        keys = ("headline", "brief_title", "brief", "caption", "side_headline", "side_story")
        out = {k: str(data.get(k) or "").strip() for k in keys}
        if not out["headline"] or len(out["brief"]) < 40:
            return None
        out["headline"] = out["headline"][:90]
        out["brief_title"] = (out["brief_title"] or "LOS ANGELES")[:22]
        out["brief"] = out["brief"][:1100]
        out["caption"] = out["caption"][:110]
        out["side_headline"] = out["side_headline"][:70]
        out["side_story"] = out["side_story"][:600]
        return out

    async def edition(self, skip: int = 0) -> tuple[Optional[dict], list[dict]]:
        """(front page, the stories it is based on). Front page is None when no news could be loaded."""
        stories = await self.pick(skip)
        if not stories:
            return None, []
        base = self.base()
        if self.bot.ai and self.bot.ai.enabled:
            material = "\n\n".join(f"STORY {n + 1} ({s['source']}):\nHeadline: {s['title']}\nSnippet: {s['summary'] or '(none)'}"
                                   for n, s in enumerate(stories))
            try:
                resp = await self.bot.ai.generate(system=SYSTEM.format(masthead=base["masthead"]), prompt=material,
                                                  max_tokens=800, temperature=0.3, json_mode=True, timeout=30)
                m = re.search(r"\{.*\}", resp.text, re.S)
                ed = self.clean(json.loads(m.group(0) if m else resp.text))
                if ed:
                    if len(stories) < 2:
                        ed["side_headline"], ed["side_story"] = "", ""
                    return {**base, **ed}, stories
            except (AIUnavailable, json.JSONDecodeError, ValueError) as e:
                log.warning("News AI failed: %s", e)
        # no AI: headlines only (the full stories are linked under the page)
        first = stories[0]
        ed = {**base, "headline": first["title"][:90], "brief_title": "LOS ANGELES",
              "brief": (first["summary"] or f"Read the full story from {first['source']} using the link below.")[:400],
              "caption": f"Source: {first['source']}"[:110], "side_headline": "", "side_story": ""}
        if len(stories) > 1:
            ed["side_headline"] = stories[1]["title"][:70]
            ed["side_story"] = (stories[1]["summary"] or f"Full story from {stories[1]['source']} below.")[:300]
        return ed, stories

    # ---------------------------------------------------------------- preview / post
    @staticmethod
    def sources_text(stories: list[dict]) -> str:
        return "\n".join(f"{ui.e('link')} [{s['title'][:90]}]({s['link']}) — *{s['source']}*" for s in stories)

    async def preview(self, interaction: discord.Interaction, ed: dict, stories: list[dict], photo: Optional[bytes],
                      ping: bool, skip: int = 0) -> None:
        did = secrets.token_hex(4)
        self.drafts[did] = {"ed": ed, "stories": stories, "photo": photo, "ping": ping, "skip": skip, "at": time.time()}
        for k in [k for k, v in self.drafts.items() if time.time() - v["at"] > 3600]:
            self.drafts.pop(k, None)
        ed = self.filled(ed)
        img = await asyncio.to_thread(newspaper.render, ed, photo)
        p = ui.Panel("news")
        p.title(f"{ui.e('rules')} Preview — {ed['headline']}", 3)
        p.text("-# Only you can see this. Nothing is posted until you press **Post**.")
        p.image(discord.File(img, filename="news.png"))
        if stories:
            p.text("**Sources**\n" + self.sources_text(stories))
        p.buttons(ui.button("Post", ui.cid("news", "post", did), style=discord.ButtonStyle.success, emoji="csrp:check"),
                  ui.button("Next stories", ui.cid("news", "next", did), emoji="csrp:down"),
                  ui.button("Write my own", ui.cid("news", "own", did), emoji="csrp:rules"),
                  ui.button("Cancel", ui.cid("news", "cancel", did), style=discord.ButtonStyle.danger, emoji="csrp:cross"))
        await ui.respond(interaction, p)

    async def publish(self, ed: dict, stories: list[dict], photo: Optional[bytes], ping: bool,
                      by: Optional[discord.abc.User]) -> Optional[discord.Message]:
        channel = await self.bot.channel("news")
        if channel is None:
            return None
        ed = self.filled(ed)
        img = await asyncio.to_thread(newspaper.render, ed, photo)
        p = ui.Panel(None, footer=False, accent_color=ui.banner_color("news"))
        p.image(discord.File(img, filename="california-daily-news.png"))
        if stories:
            p.text("**Read the full stories**\n" + self.sources_text(stories))
            p.text("-# Real news from Los Angeles & California, summarised by our news bot. All rights belong to the original outlets.")
        view, files = p.build()
        role = await self.bot.role("news_ping") if ping else None
        if role:
            await channel.send(role.mention, allowed_mentions=discord.AllowedMentions(roles=True))
        msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        posted = list(await self.bot.db.get("news:posted", []) or [])
        posted = (posted + [norm(s["title"]) for s in stories])[-300:]
        await self.bot.db.set("news:posted", posted)
        await self.bot.log_to("bot_logs", ui.card("📰 California Daily News posted", lines=[
            f"**Headline:** {ed['headline']}", f"**By:** {by.mention if by else 'automatic edition'}", f"**Post:** {msg.jump_url}"]))
        return msg

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        if len(args) < 2:
            return
        action, did = args[0], args[1]
        draft = self.drafts.get(did)
        if draft is None:
            return await ui.respond_text(interaction, "Draft expired", "Run `/news` again.", ok=False)
        if not await self.bot.is_staff(interaction.user):
            return await ui.respond_text(interaction, "Staff only", ok=False)
        if action == "cancel":
            self.drafts.pop(did, None)
            return await ui.respond_text(interaction, "Cancelled", "The draft was thrown away.")
        if action == "own":
            return await interaction.response.send_modal(OwnStory(self, draft))
        if action == "next":
            await interaction.response.defer(ephemeral=True, thinking=True)
            ed, stories = await self.edition(draft["skip"] + 1)
            if ed is None:
                return await ui.respond_text(interaction, "No more stories", "That's all the fresh news right now.", ok=False)
            self.drafts.pop(did, None)
            return await self.preview(interaction, ed, stories, draft["photo"], draft["ping"], draft["skip"] + 1)
        if action == "post":
            await interaction.response.defer(ephemeral=True, thinking=True)
            self.drafts.pop(did, None)
            msg = await self.publish(draft["ed"], draft["stories"], draft["photo"], draft["ping"], interaction.user)
            if msg is None:
                return await ui.respond_text(interaction, "No news channel", "Set it with `/setup channel news`.", ok=False)
            await ui.respond_text(interaction, "Posted", msg.jump_url, ok=True)

    # ---------------------------------------------------------------- command
    @app_commands.command(name="news", description="California Daily News: preview today's LA news front page (staff)")
    @app_commands.describe(photo="Optional photo for the front page", ping="Ping the news role when posted")
    @app_commands.guild_only()
    @staff_only()
    async def news(self, interaction: discord.Interaction, photo: Optional[discord.Attachment] = None, ping: bool = True):
        await interaction.response.defer(ephemeral=True, thinking=True)
        pic = await photo.read() if photo and (photo.content_type or "").startswith("image/") else None
        ed, stories = await self.edition()
        if ed is None:
            ed = {**self.base(), "headline": "Write today's front page", "brief_title": "LOS ANGELES",
                  "brief": "The news feeds couldn't be reached right now. Press Write my own to make an edition yourself.",
                  "caption": "", "side_headline": "", "side_story": ""}
        await self.preview(interaction, ed, stories, pic, ping)

    @tasks.loop(minutes=30)
    async def auto(self) -> None:
        hours = float(cfg("news", "auto_hours", default=24) or 0)
        if hours <= 0 or await self.bot.channel("news") is None:
            return
        last = float(await self.bot.db.get("news:last_auto", 0) or 0)
        if time.time() - last < hours * 3600:
            return
        ed, stories = await self.edition()
        if ed is None:
            return       # try again in 30 minutes
        await self.bot.db.set("news:last_auto", time.time())
        await self.publish(ed, stories, None, bool(cfg("news", "auto_ping", default=False)), None)

    @auto.before_loop
    async def _wait(self) -> None:
        await self.bot.wait_until_ready()


class OwnStory(discord.ui.Modal, title="Write your own front page"):
    headline = discord.ui.TextInput(label="Headline", max_length=90)
    story = discord.ui.TextInput(label="Main story", style=discord.TextStyle.paragraph, min_length=20, max_length=1100)
    side_headline = discord.ui.TextInput(label="Second headline (optional)", required=False, max_length=70)
    side_story = discord.ui.TextInput(label="Second story (optional)", style=discord.TextStyle.paragraph, required=False,
                                      max_length=600)
    box_title = discord.ui.TextInput(label="Box title (default LOS ANGELES)", required=False, max_length=22)

    def __init__(self, cog: News, draft: dict):
        super().__init__()
        self.cog, self.draft = cog, draft

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        ed = {**self.cog.base(), "headline": str(self.headline.value), "brief_title": str(self.box_title.value or "LOS ANGELES"),
              "brief": str(self.story.value), "caption": "", "side_headline": str(self.side_headline.value or ""),
              "side_story": str(self.side_story.value or "")}
        await self.cog.preview(interaction, ed, [], self.draft["photo"], self.draft["ping"])


async def setup(bot: CSRPBot):
    await bot.add_cog(News(bot))
