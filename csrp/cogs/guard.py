"""AutoGuard: scam links, spam and server protection.

Messages (and edits) are scanned for:
  • scam / phishing links — a public phishing domain list (updated every 12 hours) + the bot's own list,
    look-alike domains (dlscord.gift, steamcommunlty.com…), punycode tricks, IP-grabber links
  • compromised-account spam — "@everyone free nitro" + a link, "I'm quitting CS2 and giving away my skins" + a link…
  • invite links to other Discord servers, link shorteners that hide where they go
  • dangerous files (.exe, .scr, .bat, .apk, .jar…)
  • spam: message floods, the same message over and over, mass mentions
  • a "message raid": lots of brand-new accounts posting at the same time → raid mode turns on
Anti-nuke (from the audit log): one person deleting channels/roles, banning or kicking a lot, creating webhooks in bulk →
their roles are removed and the owners are alerted. Bots added to the server and new Administrator permissions are reported.
During a raid the server's verification level is raised automatically, and /raid lockdown locks every public channel.

Staff, members with Manage Messages and bots are never filtered. Everything is configurable in [guard].
"""
from __future__ import annotations

import asyncio
import datetime
import difflib
import json
import logging
import re
import time
from collections import defaultdict, deque
from typing import Optional
from urllib.parse import urlsplit

import aiohttp
import discord
from discord.ext import commands, tasks

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg, settings

log = logging.getLogger(__name__)

URL_RE = re.compile(r"(?:https?://|hxxps?://|www\.)[^\s<>()\"'`|]+", re.I)
BARE_RE = re.compile(r"(?<![@\w.])((?:[a-z0-9-]+\.)+(?:gift|gifts|gg|com|net|org|ru|xyz|link|co|io|me|ly|click|site|online|shop|"
                     r"store|app|top|info|pw|cc|su|tk|ml|ga|cf|gq|live|fun|club|icu|codes|zone|pro))\b(?:/[^\s<>]*)?", re.I)
INVITE_RE = re.compile(r"(?:discord(?:app)?\.com/invite|discord\.gg|dsc\.gg|discord\.me|invite\.gg|discord\.io)/([\w-]{2,})", re.I)

OFFICIAL = {
    "discord.com", "discordapp.com", "discord.gg", "discord.media", "discordapp.net", "discord.new", "discord.gift", "discordstatus.com",
    "roblox.com", "rbxcdn.com", "rbx.com", "steamcommunity.com", "steampowered.com", "steamstatic.com", "youtube.com", "youtu.be",
    "tenor.com", "giphy.com", "google.com", "imgur.com", "twitter.com", "x.com", "tiktok.com", "twitch.tv", "reddit.com", "redd.it",
    "medal.tv", "streamable.com", "gyazo.com", "erlc.gg", "policeroleplay.community", "melonly.xyz", "bloxlink.com", "rover.link",
    "github.com", "githubusercontent.com", "wikipedia.org", "spotify.com", "instagram.com", "facebook.com", "linktr.ee",
    "microsoft.com", "apple.com", "amazon.com", "latimes.com", "ktla.com", "abc7.com", "ca.gov", "lapdonline.org", "claude.ai",
    "steamdb.info", "rolimons.com", "top.gg", "discord.me", "disboard.org", "discordbotlist.com", "nitrotype.com",
}
BRANDS = ["discord", "discordapp", "steamcommunity", "steampowered", "roblox"]
IP_LOGGERS = {
    "grabify.link", "iplogger.org", "iplogger.com", "iplogger.ru", "iplogger.co", "2no.co", "yip.su", "iplis.ru", "blasze.com",
    "blasze.tk", "ps3cfw.com", "bmwforum.co", "leancoding.co", "quickmessage.us", "spottyfly.com", "stopify.co", "yoütu.be",
    "curiouscat.club", "catsnthings.fun", "catsnthing.com", "joinmy.site", "fortnitechat.site", "fortnight.space", "freegiftcards.co",
    "headshot.monster", "gamingfun.me", "partpicker.shop", "sportshub.bar", "trulove.guru", "otherhalf.life", "screenshare.host",
    "lovebird.guru", "shrekis.life", "gaming-at-my.best", "progaming.monster", "iplogger.info", "ipgrabber.ru", "ipgraber.ru",
}
BUILTIN_SCAMS = {
    "discord-nitro.gift", "discordnitro.gift", "discord-gift.com", "dlscord.gift", "discorde.gift", "discordgift.site",
    "dlscord-nitro.com", "steamcommunlty.com", "steamcomminuty.com", "stearncommunity.com", "steamcommunity.ru",
    "discord-airdrop.com", "nitro-discord.com", "free-nitro.ru", "discordapp.gift", "discord-app.gift", "robloxx.com",
}
SHORTENERS = {"bit.ly", "tinyurl.com", "cutt.ly", "is.gd", "t.ly", "rb.gy", "shorturl.at", "ow.ly", "rebrand.ly", "tiny.cc",
              "s.id", "v.gd", "goo.su", "clck.ru", "qptr.ru", "u.to", "linkr.it", "bl.ink", "short.io", "adf.ly", "shorte.st"}
BAD_FILES = (".exe", ".scr", ".bat", ".cmd", ".msi", ".vbs", ".vbe", ".js", ".jse", ".jar", ".ps1", ".apk", ".lnk", ".com",
             ".pif", ".hta", ".dll", ".cpl", ".reg", ".wsf", ".sys", ".dmg", ".pkg")
SCAM_TEXT = re.compile(
    r"(free\s*(discord\s*)?nitro|nitro\s*(for\s*)?free|\bnitro\s*gift|steam\s*gift|\$\s*\d+\s*(steam|gift|for free)|free\s*robux|"
    r"robux\s*(generator|giveaway)|(leaving|quitting|stopped playing).{0,50}(giving away|give away|gift)|giving away my (skins|inventory)|"
    r"\bairdrop\b|claim (your|the|a) (reward|prize|nitro|gift)|crypto\s*(giveaway|doubler)|double your (crypto|btc|money)|"
    r"onlyfans|\bnudes\b|18\+\s*(server|content)|accidentally reported|i reported you by accident|"
    r"(test|try) my (new )?game|beta test.{0,30}(game|my)|nsfw\s*server)", re.I)
DEFAULT_LISTS = ["https://raw.githubusercontent.com/nikolaischunk/discord-phishing-links/main/domain-list.json"]


def host_of(url: str) -> str:
    url = url.strip().rstrip(".,!?;:*_~>)")
    url = re.sub(r"^hxxp", "http", url, flags=re.I)
    if not re.match(r"^[a-z]+://", url, re.I):
        url = "http://" + url
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def base_domain(host: str) -> str:
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "net", "gov") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def is_official(host: str, extra: set[str]) -> bool:
    return any(host == d or host.endswith("." + d) for d in OFFICIAL | extra)


def check_link(host: str, phishing: set[str], allow: set[str]) -> Optional[tuple[str, str]]:
    """(severity, reason) for one link host, or None when it is fine. severity: scam / suspicious."""
    if not host or "." not in host:
        return None
    dom = base_domain(host)
    if is_official(host, allow):
        return None
    if host in phishing or dom in phishing or host in BUILTIN_SCAMS or dom in BUILTIN_SCAMS:
        return "scam", f"known scam / phishing site (`{dom}`)"
    if host in IP_LOGGERS or dom in IP_LOGGERS or "grabify" in host or "iplogger" in host:
        return "scam", f"IP-grabber link (`{dom}`)"
    if "xn--" in host:
        return "suspicious", f"disguised (punycode) domain (`{host}`)"
    label = dom.split(".")[0]
    if "nitro" in host and any(w in host for w in ("gift", "free", "claim", "discord", "promo")):
        return "scam", f"fake Discord Nitro site (`{dom}`)"
    for brand in BRANDS:
        if brand in label and label != brand:
            return "scam", f"fake {brand.title()} site (`{dom}`)"
        if len(label) >= 5 and difflib.SequenceMatcher(None, label, brand).ratio() >= 0.82:
            return "scam", f"look-alike of {brand.title()} (`{dom}`)"
    if dom in SHORTENERS:
        return "suspicious", f"shortened link that hides where it goes (`{dom}`)"
    return None


def find_links(text: str) -> list[str]:
    hosts = []
    for m in URL_RE.finditer(text or ""):
        hosts.append(host_of(m.group(0)))
    for m in BARE_RE.finditer(text or ""):
        hosts.append(host_of(m.group(0)))
    return [h for h in dict.fromkeys(hosts) if h]


class Guard(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("guard", self.on_component)
        self.phishing: set[str] = set()
        self.recent: dict[int, deque] = defaultdict(lambda: deque(maxlen=12))     # user -> (ts, text, channel)
        self.strikes: dict[int, deque] = defaultdict(lambda: deque(maxlen=10))    # user -> ts of suspicious hits
        self.new_posters: deque = deque(maxlen=50)                                 # (ts, user id) of brand-new accounts posting
        self.nuke: dict[tuple[int, str], deque] = defaultdict(lambda: deque(maxlen=30))
        self.quarantined: dict[int, float] = {}
        self.raised_level: Optional[int] = None
        self.lists.start()
        self.watch.start()

    def cog_unload(self) -> None:
        self.lists.cancel()
        self.watch.cancel()

    def g(self, key: str, default=None):
        return cfg("guard", key, default=default)

    # ================================================================ phishing list
    @tasks.loop(hours=12)
    async def lists(self) -> None:
        found: set[str] = set()
        for url in self.g("phishing_lists", DEFAULT_LISTS) or []:
            try:
                async with self.bot.http_session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as r:
                    if r.status != 200:
                        continue
                    text = await r.text()
            except (aiohttp.ClientError, asyncio.TimeoutError):
                continue
            try:
                data = json.loads(text)
                items = data.get("domains", []) if isinstance(data, dict) else data
            except json.JSONDecodeError:
                items = text.split()
            found |= {str(d).strip().lower() for d in items if isinstance(d, str) and "." in d}
        if found:
            self.phishing = found - {d for d in found if is_official(d, set())}
            log.info("Scam link list loaded: %d domains", len(self.phishing))

    @lists.before_loop
    async def _lists_wait(self) -> None:
        await self.bot.wait_until_ready()

    # ================================================================ helpers
    async def exempt(self, message: discord.Message) -> bool:
        a = message.author
        if a.bot or not isinstance(a, discord.Member) or a.id in settings.owner_ids:
            return True
        if a.guild_permissions.manage_messages or a.guild_permissions.administrator:
            return True
        return await self.bot.is_staff(a)

    async def security_channel(self):
        return (await self.bot.channel("log_security") or await self.bot.channel("security")
                or await self.bot.channel("mod_logs") or await self.bot.channel("log_moderation"))

    async def report(self, title: str, lines: list[str], member: Optional[discord.abc.User] = None, *, color: int = 0xED4245,
                     buttons: bool = True, ping: bool = False) -> None:
        ch = await self.security_channel()
        if ch is None:
            return
        p = ui.Panel(None, footer=False, accent_color=color)
        body = f"### {title}\n" + "\n".join(x for x in lines if x)
        if member is not None:
            p.thumb_section(body, member.display_avatar.url)
        else:
            p.text(body)
        p.text(f"-# <t:{int(time.time())}:F>")
        if buttons and member is not None:
            p.buttons(ui.button("Ban", ui.cid("guard", "ban", member.id), style=discord.ButtonStyle.danger, emoji="csrp:gavel"),
                      ui.button("Kick", ui.cid("guard", "kick", member.id), emoji="csrp:cross"),
                      ui.button("Remove timeout", ui.cid("guard", "untimeout", member.id), emoji="csrp:clock"))
        view, files = p.build()
        content = None
        if ping:
            role = await self.bot.role("management")
            content = role.mention if role else None
        try:
            if content:
                await ch.send(content, allowed_mentions=discord.AllowedMentions(roles=True))
            await ch.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    async def punish(self, message: discord.Message, severity: str, reason: str, *, minutes: Optional[float] = None) -> None:
        m: discord.Member = message.author
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        action = "deleted"
        if severity == "scam":
            mode = str(self.g("scam_action", "timeout")).lower()
            if mode in ("ban", "softban", "kick"):
                await self.dm(m, f"Your message in **{ui.brand()}** had a scam link ({reason}). Your account may be hacked — "
                                 "change your Discord password and turn on 2FA. "
                              + ("You can rejoin once it's safe." if mode != "ban" else "You were banned; appeal through staff."))
            try:
                if mode == "ban":
                    await m.ban(reason=f"AutoGuard: {reason}", delete_message_seconds=3600)
                    action = "banned"
                elif mode == "softban":
                    await m.ban(reason=f"AutoGuard soft-ban: {reason}", delete_message_seconds=3600)
                    await m.guild.unban(m, reason="AutoGuard soft-ban (messages removed)")
                    action = "soft-banned (kicked + last hour of messages removed)"
                elif mode == "kick":
                    await m.kick(reason=f"AutoGuard: {reason}")
                    action = "kicked"
                else:
                    mins = float(self.g("scam_timeout_minutes", 1440))
                    await m.timeout(datetime.timedelta(minutes=mins), reason=f"AutoGuard: {reason}")
                    action = f"timed out for {int(mins // 60)}h" if mins >= 60 else f"timed out for {int(mins)}m"
                    await self.dm(m, f"Your message in **{ui.brand()}** was removed: {reason}. If your account was hacked, change your "
                                     "password and turn on 2FA, then contact staff to remove the timeout.")
            except discord.HTTPException:
                action += " (I couldn't punish them — check my role position)"
        else:
            self.strikes[m.id].append(time.time())
            hits = sum(1 for t in self.strikes[m.id] if time.time() - t < 3600)
            if minutes or hits >= int(self.g("strikes_for_timeout", 3)):
                mins = minutes or float(self.g("spam_timeout_minutes", 10))
                try:
                    await m.timeout(datetime.timedelta(minutes=mins), reason=f"AutoGuard: {reason}")
                    action = f"deleted + timed out for {int(mins)}m"
                except discord.HTTPException:
                    pass
            try:
                await message.channel.send(f"{m.mention} ⚠️ {reason}. Your message was removed.", delete_after=8,
                                           allowed_mentions=discord.AllowedMentions(users=True))
            except discord.HTTPException:
                pass
        age = (discord.utils.utcnow() - m.created_at).days
        await self.report(f"{ui.e('shield')} {'Scam blocked' if severity == 'scam' else 'Message blocked'} — {reason}", [
            f"**Member:** {m.mention} · `{m}` · `{m.id}`", f"**Account age:** {age} day(s)", f"**Channel:** {message.channel.mention}",
            f"**Action:** {action}", f"**Message:**\n{ui.quote((message.content or '*(no text)*')[:700])}",
            ("**Files:** " + ", ".join(a.filename for a in message.attachments[:5])) if message.attachments else ""], m,
            color=0xED4245 if severity == "scam" else 0xFAA61A)

    @staticmethod
    async def dm(member: discord.abc.User, text: str) -> None:
        try:
            await member.send(text)
        except discord.HTTPException:
            pass

    # ================================================================ message scanning
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if not message.guild or self.bot.guild is None or message.guild.id != self.bot.guild.id:
            return
        if not self.g("enabled", True) or await self.exempt(message):
            return
        await self.scan(message)

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if after.guild and before.content != after.content and self.g("enabled", True) and not await self.exempt(after):
            await self.scan(after, edited=True)

    async def scan(self, message: discord.Message, *, edited: bool = False) -> None:
        text = message.content or ""
        allow = {str(d).lower() for d in self.g("allowed_domains", []) or []}
        # 1. links
        hosts = find_links(text)
        worst: Optional[tuple[str, str]] = None
        for h in hosts:
            res = check_link(h, self.phishing, allow)
            if res and (worst is None or res[0] == "scam"):
                worst = res
                if res[0] == "scam":
                    break
        if hosts and not worst and SCAM_TEXT.search(text):
            worst = ("scam", "scam message with a link")
        if hosts and not worst and ("@everyone" in text or "@here" in text) and not message.author.guild_permissions.mention_everyone:
            worst = ("scam", "@everyone ping with a link (hacked account pattern)")
        if worst:
            return await self.punish(message, *worst)
        # 2. invites to other servers
        if self.g("block_invites", True):
            channel_ok = {await self.bot.channel_id(k) for k in self.g("invite_channels", ["partnerships", "partner_ads"]) or []}
            if message.channel.id not in channel_ok:
                for code in INVITE_RE.findall(text):
                    if not await self.own_invite(code):
                        return await self.punish(message, "suspicious", "invite links to other servers aren't allowed")
        # 3. dangerous files
        for a in message.attachments:
            if a.filename.lower().endswith(BAD_FILES):
                return await self.punish(message, "scam" if self.g("bad_files_are_scams", True) else "suspicious",
                                         f"dangerous file `{a.filename}`")
        if edited:
            return
        # 4. mass mentions
        mentions = len({u.id for u in message.mentions if not u.bot}) + len(message.role_mentions)
        if mentions >= int(self.g("max_mentions", 6)):
            return await self.punish(message, "suspicious", f"mass mention ({mentions} people/roles)",
                                     minutes=float(self.g("spam_timeout_minutes", 10)))
        # 5. floods and copy-paste spam
        now = time.time()
        hist = self.recent[message.author.id]
        hist.append((now, text.strip().lower(), message.channel.id))
        burst = [h for h in hist if now - h[0] <= float(self.g("flood_seconds", 7))]
        same = [h for h in hist if now - h[0] <= 30 and len(text) >= 6 and h[1] == text.strip().lower()]
        if len(burst) >= int(self.g("flood_messages", 6)):
            hist.clear()
            return await self.punish(message, "suspicious", "sending messages too fast", minutes=float(self.g("spam_timeout_minutes", 10)))
        if len(same) >= int(self.g("repeat_messages", 4)):
            hist.clear()
            return await self.punish(message, "suspicious", "sending the same message again and again",
                                     minutes=float(self.g("spam_timeout_minutes", 10)))
        # 6. message raid: many brand-new accounts talking at once
        m = message.author
        fresh = (discord.utils.utcnow() - m.created_at).days < 7 or (m.joined_at and (discord.utils.utcnow() - m.joined_at).total_seconds() < 900)
        if fresh:
            self.new_posters.append((now, m.id))
            ids = {uid for ts, uid in self.new_posters if now - ts <= 20}
            if len(ids) >= int(self.g("message_raid_accounts", 5)):
                self.new_posters.clear()
                await self.start_raid(f"{len(ids)} brand-new accounts started posting within 20 seconds", ids)

    async def own_invite(self, code: str) -> bool:
        if code.lower() in {str(c).lower() for c in self.g("allowed_invites", []) or []}:
            return True
        try:
            inv = await self.bot.fetch_invite(code, with_counts=False)
            return bool(inv.guild and self.bot.guild and inv.guild.id == self.bot.guild.id)
        except discord.HTTPException:
            return False

    # ================================================================ raids
    async def start_raid(self, why: str, ids: set[int]) -> None:
        sec = self.bot.get_cog("Security")
        minutes = float(cfg("raid", "lock_minutes", default=10))
        if sec is not None:
            sec.raid_until = max(sec.raid_until, time.time() + minutes * 60)
        g = self.bot.guild
        for uid in ids:
            mem = g.get_member(uid) if g else None
            if mem and not await self.bot.is_staff(mem):
                try:
                    await mem.timeout(datetime.timedelta(minutes=30), reason="AutoGuard: message raid")
                except discord.HTTPException:
                    pass
        await self.report(f"{ui.e('siren')} Message raid — raid mode ON", [
            f"**Why:** {why}", f"**Accounts (timed out 30 min):** {' '.join(f'<@{i}>' for i in list(ids)[:25])}",
            f"Raid mode is on for {int(minutes)} minutes. `/raid lockdown` locks every public channel, `/raid off` ends it."],
            buttons=False, ping=True)
        self.bot.dispatch("csrp_raid", True)

    @commands.Cog.listener()
    async def on_csrp_raid(self, started: bool) -> None:
        """Raise the server's verification level while a raid is going on (restored afterwards)."""
        g = self.bot.guild
        if not started or g is None or not self.g("raise_verification", True) or self.raised_level is not None:
            return
        if g.verification_level >= discord.VerificationLevel.high:
            return
        try:
            self.raised_level = g.verification_level.value
            await g.edit(verification_level=discord.VerificationLevel.high, reason="AutoGuard: raid in progress")
            await self.report(f"{ui.e('shield')} Verification level raised", [
                "New members must have been in Discord 10 minutes and verified their email. It goes back when the raid ends."],
                buttons=False, color=0xFAA61A)
        except discord.HTTPException:
            self.raised_level = None
        if self.g("auto_lockdown", False):
            await self.lockdown(True, "AutoGuard: raid")

    @tasks.loop(minutes=1)
    async def watch(self) -> None:
        sec = self.bot.get_cog("Security")
        g = self.bot.guild
        raid_on = sec is not None and time.time() < sec.raid_until
        if not raid_on and self.raised_level is not None and g is not None:
            try:
                await g.edit(verification_level=discord.VerificationLevel(self.raised_level), reason="AutoGuard: raid over")
            except (discord.HTTPException, ValueError):
                pass
            self.raised_level = None
            await self.report(f"{ui.e('check')} Raid over", ["The verification level is back to normal."], buttons=False,
                              color=0x3BA55D)
            if self.g("auto_lockdown", False) and await self.bot.db.get("lockdown:channels"):
                await self.lockdown(False, "AutoGuard: raid over")

    @watch.before_loop
    async def _watch_wait(self) -> None:
        await self.bot.wait_until_ready()

    async def lockdown(self, on: bool, reason: str) -> int:
        """Lock (or unlock) every channel where @everyone can talk. Returns how many channels changed."""
        g = self.bot.guild
        if g is None:
            return 0
        everyone = g.default_role
        changed = 0
        if on:
            saved = {}
            for ch in g.text_channels:
                if not ch.permissions_for(everyone).send_messages:
                    continue
                ow = ch.overwrites_for(everyone)
                saved[str(ch.id)] = ow.send_messages
                ow.send_messages = False
                try:
                    await ch.set_permissions(everyone, overwrite=ow, reason=reason)
                    changed += 1
                except discord.HTTPException:
                    saved.pop(str(ch.id), None)
                await asyncio.sleep(0.4)
            await self.bot.db.set("lockdown:channels", saved)
        else:
            saved = await self.bot.db.get("lockdown:channels", {}) or {}
            for cid, before in saved.items():
                ch = g.get_channel(int(cid))
                if ch is None:
                    continue
                ow = ch.overwrites_for(everyone)
                ow.send_messages = before
                try:
                    await ch.set_permissions(everyone, overwrite=None if ow.is_empty() else ow, reason=reason)
                    changed += 1
                except discord.HTTPException:
                    pass
                await asyncio.sleep(0.4)
            await self.bot.db.delete("lockdown:channels")
        return changed

    # ================================================================ anti-nuke
    LIMITS = {
        discord.AuditLogAction.channel_delete: ("deleted channels", 3),
        discord.AuditLogAction.role_delete: ("deleted roles", 3),
        discord.AuditLogAction.ban: ("banned members", 5),
        discord.AuditLogAction.kick: ("kicked members", 6),
        discord.AuditLogAction.member_prune: ("pruned members", 1),
        discord.AuditLogAction.webhook_create: ("created webhooks", 3),
        discord.AuditLogAction.channel_create: ("created channels", 8),
        discord.AuditLogAction.role_create: ("created roles", 8),
    }

    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry) -> None:
        g = self.bot.guild
        if g is None or entry.guild.id != g.id or not self.g("anti_nuke", True):
            return
        actor = entry.user
        if actor is None or actor.id == self.bot.user.id:
            return
        trusted = actor.id in settings.owner_ids or actor.id == g.owner_id or actor.id in {int(x) for x in self.g("trusted_ids", []) or []}
        if entry.action == discord.AuditLogAction.bot_add:
            bot_user = entry.target
            await self.report(f"{ui.e('warning')} A bot was added", [
                f"**Bot:** {getattr(bot_user, 'mention', '?')} · `{bot_user}`", f"**Added by:** {actor.mention} · `{actor}`",
                "-# Bots can see and do a lot. Make sure you trust it."], buttons=False, color=0xFAA61A, ping=not trusted)
            if not trusted and self.g("kick_unapproved_bots", False):
                mem = g.get_member(getattr(bot_user, "id", 0))
                if mem:
                    try:
                        await mem.kick(reason="AutoGuard: bot added by someone who isn't an owner")
                    except discord.HTTPException:
                        pass
            return
        if entry.action in (discord.AuditLogAction.role_update, discord.AuditLogAction.role_create):
            after = getattr(entry.after, "permissions", None)
            before = getattr(entry.before, "permissions", None)
            if after and after.administrator and not (before and before.administrator) and not trusted:
                await self.report(f"{ui.e('warning')} Administrator permission given to a role", [
                    f"**Role:** {getattr(entry.target, 'mention', entry.target)}", f"**By:** {actor.mention} · `{actor}`"],
                    buttons=False, ping=True)
        if entry.action == discord.AuditLogAction.member_role_update and not trusted:
            added = getattr(entry.after, "roles", None) or []
            if any(getattr(r, "permissions", discord.Permissions.none()).administrator for r in added):
                await self.report(f"{ui.e('warning')} Someone was given an Administrator role", [
                    f"**Member:** {getattr(entry.target, 'mention', entry.target)}", f"**By:** {actor.mention} · `{actor}`"],
                    buttons=False, ping=True)
        if trusted or entry.action not in self.LIMITS:
            return
        what, limit = self.LIMITS[entry.action]
        limit = int(self.g(f"limit_{entry.action.name}", limit))
        q = self.nuke[(actor.id, entry.action.name)]
        q.append(time.time())
        recent = sum(1 for t in q if time.time() - t <= 60)
        if recent >= limit and time.time() - self.quarantined.get(actor.id, 0) > 300:
            self.quarantined[actor.id] = time.time()
            await self.quarantine(actor, f"{what}: {recent} in 1 minute")

    async def quarantine(self, actor: discord.abc.User, why: str) -> None:
        g = self.bot.guild
        mem = g.get_member(actor.id) if g else None
        removed, result = [], "I couldn't change their roles (their highest role is above mine)."
        if mem is not None:
            if mem.bot:
                try:
                    await mem.kick(reason=f"AutoGuard anti-nuke: {why}")
                    result = "The bot was kicked."
                except discord.HTTPException:
                    pass
            else:
                me = g.me
                removable = [r for r in mem.roles if not r.is_default() and not r.managed and r < me.top_role]
                try:
                    if removable:
                        await mem.remove_roles(*removable, reason=f"AutoGuard anti-nuke: {why}")
                        removed = removable
                    await mem.timeout(datetime.timedelta(hours=1), reason=f"AutoGuard anti-nuke: {why}")
                    result = "Their roles were removed and they were timed out for 1 hour."
                except discord.HTTPException:
                    pass
                await self.bot.db.set(f"quarantine:{mem.id}", [r.id for r in removed])
        await self.report(f"{ui.e('siren')} ANTI-NUKE: possible server attack", [
            f"**Who:** {actor.mention} · `{actor}` · `{actor.id}`", f"**What:** {why}", f"**Done:** {result}",
            ("**Roles removed:** " + " ".join(r.mention for r in removed)) if removed else "",
            "-# If this was a mistake, press **Restore roles**."], buttons=False, ping=True)
        ch = await self.security_channel()
        if ch and removed:
            view = discord.ui.View(timeout=None)
            view.add_item(ui.button("Restore roles", ui.cid("guard", "restore", actor.id), style=discord.ButtonStyle.success,
                                    emoji="csrp:check"))
            try:
                await ch.send(f"Restore {actor.mention}'s roles:", view=view, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass
        for oid in settings.owner_ids:
            user = self.bot.get_user(oid)
            if user:
                await self.dm(user, f"🚨 **{ui.brand()}** anti-nuke: {actor} ({actor.id}) {why}. {result}")

    # ================================================================ buttons
    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        if len(args) < 2 or not args[1].isdigit():
            return await interaction.response.defer()
        action, uid = args[0], int(args[1])
        if action == "restore":
            if not await self.bot.is_management(interaction.user):
                return await ui.respond_text(interaction, "Management only", ok=False)
        elif not await self.bot.is_staff(interaction.user):
            return await ui.respond_text(interaction, "Staff only", ok=False)
        g = interaction.guild
        mem = g.get_member(uid) if g else None
        try:
            if action == "ban":
                await g.ban(discord.Object(uid), reason=f"AutoGuard alert — banned by {interaction.user}", delete_message_seconds=3600)
                text = f"<@{uid}> was banned by {interaction.user.mention}."
            elif action == "kick" and mem:
                await mem.kick(reason=f"AutoGuard alert — kicked by {interaction.user}")
                text = f"<@{uid}> was kicked by {interaction.user.mention}."
            elif action == "untimeout" and mem:
                await mem.timeout(None, reason=f"AutoGuard — timeout removed by {interaction.user}")
                text = f"<@{uid}>'s timeout was removed by {interaction.user.mention}."
            elif action == "restore" and mem:
                ids = await self.bot.db.get(f"quarantine:{uid}", []) or []
                roles = [r for r in (g.get_role(i) for i in ids) if r]
                await mem.add_roles(*roles, reason=f"AutoGuard — restored by {interaction.user}")
                await mem.timeout(None)
                await self.bot.db.delete(f"quarantine:{uid}")
                text = f"<@{uid}>'s roles were restored by {interaction.user.mention}."
            else:
                text = "They're not in the server anymore."
        except discord.HTTPException as e:
            text = f"That didn't work: {e.text or e}"
        await ui.respond_text(interaction, "AutoGuard", text, ok=True, ephemeral=False)


async def setup(bot: CSRPBot):
    await bot.add_cog(Guard(bot))
