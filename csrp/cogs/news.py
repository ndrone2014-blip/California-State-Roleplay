"""LA News: AI-written newspaper front pages about the server's police, fire and emergency response.

/news write  — the AI writes an edition (from recent dispatch calls + an optional topic), you get a private preview
               with Post / Rewrite / Cancel. Nothing is posted until staff press Post.
/news post   — write your own edition (headline + story, optional photo).
Optional: [news] auto_hours in config.toml posts an AI edition automatically every N hours.
Stories are fictional roleplay news: no real people, no graphic violence, no deaths, nothing political.
"""
from __future__ import annotations

import asyncio
import datetime
import json
import logging
import random
import re
import secrets
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import newspaper, ui
from ..ai.manager import AIUnavailable
from ..bot import CSRPBot, staff_only
from ..settings import cfg

log = logging.getLogger(__name__)

SYSTEM = """You are the editor of "{masthead}", the in-character newspaper of {server}, a Roblox ER:LC police
roleplay server set in Los Angeles, California. Write ONE front page about police, fire, EMS, highway patrol, Caltrans
or 911 dispatch response in the city. The events are fictional roleplay events in the game.

Rules (always follow):
- Family friendly, like a real local newspaper: no deaths, no gore, no weapons details, no drugs, no sexual content,
  no politics or religion, no real-world tragedies, no real people, no real brands or real news outlets.
- Keep everyone safe in the story: "no injuries were reported" / "minor injuries" at most.
- Only use the departments LAPD, CHP (California Highway Patrol), LAFD, Caltrans and the {agency}. Use invented
  character names only if needed (first initial + last name, e.g. "Officer J. Ramirez").
- Write like a real newspaper: past tense, third person, clear and calm. Don't mention Roblox, ER:LC, Discord or "roleplay".

Return ONLY a JSON object with these keys:
"headline": 4-9 words, the main story;
"brief_title": 1-2 words for the side box, e.g. "CITY BRIEF", "ON PATROL", "SAFETY FIRST";
"brief": the main story, 90-130 words, 2 paragraphs separated by \\n;
"caption": a one-line photo caption, max 12 words;
"side_headline": 3-7 words, a second, smaller story;
"side_story": 45-75 words."""

BLOCK = re.compile(r"\b(kill(ed|ing|s)?|dead|death|died|murder\w*|suicid\w*|corpse|blood\w*|gore|rape\w*|sex\w*|nazi\w*|"
                   r"terror\w*|bomb\w*|overdos\w*|cocaine|heroin|meth|fentanyl|roblox|discord|er:lc)\b", re.I)

FALLBACK = [
    dict(headline="Officers Keep City Streets Safe Overnight", brief_title="ON PATROL",
         brief="Patrol units across Los Angeles answered a busy run of calls overnight, from traffic collisions to noise "
               "complaints, while the {agency} kept every unit moving.\nCommand staff thanked residents for calling "
               "911 quickly and clearly, which helped units arrive within minutes. No serious injuries were reported.",
         caption="Units on patrol downtown.", side_headline="Caltrans Clears Freeway Debris",
         side_story="Caltrans crews cleared debris from two freeway lanes in under an hour, with CHP units directing "
                    "traffic around the work zone. Drivers are reminded to slow down and move over for road crews."),
    dict(headline="Firefighters Praised for Quick Response", brief_title="CITY BRIEF",
         brief="LAFD crews were on scene within minutes of a reported kitchen fire downtown, keeping the flames to a "
               "single room.\nThe fire captain credited working smoke alarms and a fast 911 call. Nobody was hurt and the "
               "building reopened later the same day.",
         caption="LAFD crews outside the downtown building.", side_headline="CHP Reminds Drivers to Buckle Up",
         side_story="The California Highway Patrol is reminding drivers that seat belts save lives. Officers will be "
                    "running extra safety patrols on the freeways this week."),
]


class News(commands.Cog):
    news = app_commands.Group(name="news", description="LA News front pages", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.drafts: dict[str, dict] = {}
        bot.route("news", self.on_component)
        self.auto.start()

    def cog_unload(self) -> None:
        self.auto.cancel()

    # ---------------------------------------------------------------- writing
    def base(self) -> dict:
        return {"masthead": cfg("news", "masthead", default="Los Angeles Daily Report"),
                "corner": cfg("erlc", "join_code", default="CALRPX"),
                "date": datetime.datetime.now().strftime("%d %b, %Y").lstrip("0"),
                "edition_label": cfg("news", "edition_label", default="Limited edition")}

    async def recent_calls(self) -> str:
        since = time.time() - 48 * 3600
        rows = await self.bot.db.all("SELECT nature, location, priority FROM incidents WHERE created_at >= ? ORDER BY id DESC LIMIT 15",
                                     (since,))
        if not rows:
            return "No recent dispatch calls on file."
        return "Recent 911 / dispatch calls in the city (use 1-2 of them as inspiration, change details freely):\n" + "\n".join(
            f"- {r['nature']} at {r['location'] or 'unknown location'} ({r['priority']} priority)" for r in rows)

    @staticmethod
    def clean(data: dict) -> Optional[dict]:
        keys = ("headline", "brief_title", "brief", "caption", "side_headline", "side_story")
        out = {k: str(data.get(k) or "").strip() for k in keys}
        if not out["headline"] or len(out["brief"]) < 60:
            return None
        if any(BLOCK.search(v) for v in out.values()):
            return None
        out["headline"] = out["headline"][:90]
        out["brief_title"] = (out["brief_title"] or "CITY BRIEF")[:22]
        out["brief"] = out["brief"][:1100]
        out["caption"] = out["caption"][:110]
        out["side_headline"] = out["side_headline"][:70]
        out["side_story"] = out["side_story"][:600]
        return out

    async def ai_edition(self, topic: str = "") -> tuple[dict, bool]:
        """Returns (edition, written_by_ai)."""
        base = self.base()
        if self.bot.ai and self.bot.ai.enabled:
            system = SYSTEM.format(masthead=base["masthead"], server=ui.brand(),
                                   agency=cfg("dispatch", "agency", default="California Dispatch"))
            prompt = await self.recent_calls()
            if topic:
                prompt += f"\n\nThe editor wants today's main story to be about: {topic[:300]}"
            for _ in range(2):
                try:
                    resp = await self.bot.ai.generate(system=system, prompt=prompt, max_tokens=900, temperature=0.9,
                                                      json_mode=True, timeout=30)
                    text = resp.text
                    m = re.search(r"\{.*\}", text, re.S)
                    data = json.loads(m.group(0) if m else text)
                    ed = self.clean(data)
                    if ed:
                        return {**base, **ed}, True
                except (AIUnavailable, json.JSONDecodeError, ValueError) as e:
                    log.warning("News AI failed: %s", e)
                    if isinstance(e, AIUnavailable):
                        break
        fb = dict(random.choice(FALLBACK))
        agency = cfg("dispatch", "agency", default="California Dispatch")
        fb = {k: v.replace("{agency}", agency) for k, v in fb.items()}
        return {**base, **fb}, False

    # ---------------------------------------------------------------- preview / post
    async def preview(self, interaction: discord.Interaction, ed: dict, photo: Optional[bytes], by_ai: bool, ping: bool,
                      topic: str = "") -> None:
        did = secrets.token_hex(4)
        self.drafts[did] = {"ed": ed, "photo": photo, "ping": ping, "topic": topic, "at": time.time(),
                            "by": interaction.user.id}
        for k in [k for k, v in self.drafts.items() if time.time() - v["at"] > 3600]:
            self.drafts.pop(k, None)
        img = await asyncio.to_thread(newspaper.render, ed, photo)
        p = ui.Panel("news")
        p.title(f"{ui.e('rules')} Preview — {ed['headline']}", 3)
        p.text("-# Only you can see this. " + ("Written by the AI from recent dispatch calls." if by_ai
                                                else "The AI wasn't available, so this is a built-in story."))
        p.image(discord.File(img, filename="news.png"))
        p.buttons(ui.button("Post", ui.cid("news", "post", did), style=discord.ButtonStyle.success, emoji="csrp:check"),
                  ui.button("Rewrite", ui.cid("news", "rewrite", did), emoji="csrp:up"),
                  ui.button("Cancel", ui.cid("news", "cancel", did), style=discord.ButtonStyle.danger, emoji="csrp:cross"))
        await ui.respond(interaction, p)

    async def publish(self, ed: dict, photo: Optional[bytes], ping: bool, by: Optional[discord.abc.User]) -> Optional[discord.Message]:
        channel = await self.bot.channel("news")
        if channel is None:
            return None
        img = await asyncio.to_thread(newspaper.render, ed, photo)
        p = ui.Panel(None, footer=False, accent_color=ui.banner_color("news"))
        p.image(discord.File(img, filename="la-news.png"))
        view, files = p.build()
        role = await self.bot.role("news_ping") if ping else None
        if role:
            await channel.send(role.mention, allowed_mentions=discord.AllowedMentions(roles=True))
        msg = await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        await self.bot.log_to("bot_logs", ui.card("📰 LA News posted", lines=[f"**Headline:** {ed['headline']}",
                                                                              f"**By:** {by.mention if by else 'auto'}",
                                                                              f"**Post:** {msg.jump_url}"]))
        return msg

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        if len(args) < 2:
            return
        action, did = args[0], args[1]
        draft = self.drafts.get(did)
        if draft is None:
            return await ui.respond_text(interaction, "Draft expired", "Run `/news write` again.", ok=False)
        if not await self.bot.is_staff(interaction.user):
            return await ui.respond_text(interaction, "Staff only", ok=False)
        if action == "cancel":
            self.drafts.pop(did, None)
            return await ui.respond_text(interaction, "Cancelled", "The draft was thrown away.")
        if action == "rewrite":
            await interaction.response.defer(ephemeral=True, thinking=True)
            ed, by_ai = await self.ai_edition(draft["topic"])
            self.drafts.pop(did, None)
            return await self.preview(interaction, ed, draft["photo"], by_ai, draft["ping"], draft["topic"])
        if action == "post":
            await interaction.response.defer(ephemeral=True, thinking=True)
            self.drafts.pop(did, None)
            msg = await self.publish(draft["ed"], draft["photo"], draft["ping"], interaction.user)
            if msg is None:
                return await ui.respond_text(interaction, "No news channel", "Set it with `/setup channel news` (or `/setup auto`).", ok=False)
            await ui.respond_text(interaction, "Posted", msg.jump_url, ok=True)

    # ---------------------------------------------------------------- commands
    @news.command(name="write", description="The AI writes an LA News front page (you approve it first)")
    @app_commands.describe(topic="Optional: what the main story should be about", photo="Optional photo for the front page",
                           ping="Ping the news role when posted")
    @staff_only()
    async def write(self, interaction: discord.Interaction, topic: Optional[str] = None,
                    photo: Optional[discord.Attachment] = None, ping: bool = True):
        await interaction.response.defer(ephemeral=True, thinking=True)
        pic = await photo.read() if photo and (photo.content_type or "").startswith("image/") else None
        ed, by_ai = await self.ai_edition(topic or "")
        await self.preview(interaction, ed, pic, by_ai, ping, topic or "")

    @news.command(name="post", description="Write your own LA News front page")
    @app_commands.describe(headline="Main headline", story="Main story (use \\n for a new paragraph)",
                           side_headline="Second story headline", side_story="Second story text", photo="Front page photo",
                           box_title="Title of the black box (default CITY BRIEF)")
    @staff_only()
    async def post(self, interaction: discord.Interaction, headline: app_commands.Range[str, 3, 90],
                   story: app_commands.Range[str, 20, 1100], side_headline: Optional[str] = None,
                   side_story: Optional[str] = None, photo: Optional[discord.Attachment] = None,
                   box_title: Optional[str] = None, ping: bool = True):
        await interaction.response.defer(ephemeral=True, thinking=True)
        pic = await photo.read() if photo and (photo.content_type or "").startswith("image/") else None
        ed = {**self.base(), "headline": headline, "brief_title": (box_title or "CITY BRIEF")[:22],
              "brief": story.replace("\\n", "\n"), "caption": "", "side_headline": (side_headline or "")[:70],
              "side_story": (side_story or "").replace("\\n", "\n")[:600]}
        await self.preview(interaction, ed, pic, False, ping)

    @tasks.loop(minutes=30)
    async def auto(self) -> None:
        hours = float(cfg("news", "auto_hours", default=0) or 0)
        if hours <= 0:
            return
        last = float(await self.bot.db.get("news:last_auto", 0) or 0)
        if time.time() - last < hours * 3600:
            return
        await self.bot.db.set("news:last_auto", time.time())
        ed, by_ai = await self.ai_edition()
        if by_ai or cfg("news", "auto_post_fallback", default=False):
            await self.publish(ed, None, bool(cfg("news", "auto_ping", default=False)), None)

    @auto.before_loop
    async def _wait(self) -> None:
        await self.bot.wait_until_ready()


async def setup(bot: CSRPBot):
    await bot.add_cog(News(bot))
