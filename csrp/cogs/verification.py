"""Roblox verification with several systems, and automatic verification.

Members press Begin Verification and pick how to verify:
  * Bloxlink / RoVer / Melonly / Dock (or any other bot): the panel shows that bot's steps, then Check
  * Roblox code (built in, no other bot): put a code in the Roblox profile "About" section

Automatic verification (no buttons needed) happens when a member joins, gets a verified role from another bot,
or presses Begin / Check:
  * linked before in this server (our own database)
  * Bloxlink knows them (BLOXLINK_API_KEY in .env — free "Server API key" from the Bloxlink dashboard)
  * RoVer knows them (ROVER_API_KEY in .env — free API key from the RoVer dashboard)
  * Melonly / Dock / any bot already gave them the verified role
/setup verify-sync checks everyone who isn't verified yet.
"""
from __future__ import annotations

import asyncio
import logging
import os
import secrets
import time
from typing import Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, staff_only
from ..settings import cfg

log = logging.getLogger(__name__)
# words only: Roblox often hides numbers in profiles as "####", which broke codes like "palm bear 1234"
WORDS = ["palm", "bear", "coast", "sunset", "golden", "pacific", "valley", "sierra", "harbor", "canyon", "mesa", "redwood",
         "surf", "orange", "desert", "cable", "bridge", "summit", "poppy", "condor", "marina", "breeze", "lagoon", "ridge"]

# These only show up as choices once their API key is in .env (they need setting up first)
NEEDS_KEY = {"bloxlink": "BLOXLINK_API_KEY", "rover": "ROVER_API_KEY"}

# key -> (name, website, command members run, emoji)
PROVIDERS = {
    "bloxlink": ("Bloxlink", "https://blox.link", "/verify", "csrp:link"),
    "rover": ("RoVer", "https://rover.link", "/verify", "csrp:link"),
    "melonly": ("Melonly", "https://melonly.xyz", "/verify", "csrp:link"),
    "dock": ("Dock", "", "/verify", "csrp:link"),
    "builtin": ("Roblox code", "", "", "csrp:shield"),
}


class UsernameModal(discord.ui.Modal, title="Roblox Verification"):
    username = discord.ui.TextInput(label="Your Roblox username", min_length=3, max_length=20, placeholder="e.g. Builderman")

    def __init__(self, cog: "Verification"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.start(interaction, str(self.username.value).strip())


class Verification(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.pending: dict[int, dict] = {}
        self.busy: set[int] = set()
        bot.route("verify", self.on_component)
        bot.register_panel("verification", "verification", self.panel, "Verification")

    # ================================================================ settings
    @staticmethod
    def enabled() -> list[str]:
        """Verification systems shown as buttons, in order. Old configs with one provider still work."""
        lst = cfg("verification", "providers", default=None)
        if not lst:
            one = str(cfg("verification", "provider", default="")).lower()
            lst = [one, "builtin"] if one and one != "builtin" else ["bloxlink", "rover", "melonly", "dock", "builtin"]
        out = []
        for p in lst:
            p = str(p).lower()
            if p in out:
                continue
            if p in NEEDS_KEY and not os.environ.get(NEEDS_KEY[p], "").strip():
                continue          # not set up yet: hidden until its API key is added
            out.append(p)
        return out or ["builtin"]

    @staticmethod
    def configured(key: str) -> bool:
        return key not in NEEDS_KEY or bool(os.environ.get(NEEDS_KEY[key], "").strip())

    @staticmethod
    def info(key: str) -> tuple[str, str, str, str]:
        name, url, command, emoji = PROVIDERS.get(key, (key.title(), "", "/verify", "csrp:link"))
        url = str(cfg("verification", "urls", key, default="") or "") or url
        if key == "dock":
            url = url or str(cfg("verification", "provider_url", default="") or "")
        name = str(cfg("verification", "names", key, default="") or "") or name
        command = str(cfg("verification", "commands", key, default="") or "") or command
        return name, url, command, emoji

    # ================================================================ panel
    async def panel(self) -> ui.Panel:
        names = [self.info(k)[0] for k in self.enabled() if k != "builtin"]
        p = ui.Panel("verification")
        p.title(f"{ui.e('shield')} Verification Panel", 3)
        text = str(cfg("verification", "provider_text", default="")).strip()
        if text:
            p.text(text.replace("{provider}", " / ".join(names) or "Roblox"))
        else:
            p.text(f"At **{ui.brand()}**, you verify your Roblox account to unlock the server. "
                   + (f"We support **{', '.join(names)}**" + (" and our own **Roblox code** check" if "builtin" in self.enabled() else "")
                      + ". " if names else "")
                   + "Verifying links your Roblox account to your Discord so we know who is who in game and keeps alts and "
                   "ban evaders out.")
        p.sep()
        auto = [self.info(k)[0] for k in NEEDS_KEY if k in self.enabled()]
        p.text(f"### {ui.e('info')} Good to know\n"
               + (f"{ui.e('check')} Linked with {' or '.join(auto)} before? You're verified **automatically** when you press the button.\n"
                  if auto else f"{ui.e('check')} Verified here before? You're verified **automatically** when you press the button.\n")
               + f"{ui.e('people')} Your nickname is synced to your Roblox username.")
        p.sep()
        p.text("To verify, click **Begin Verification** and pick a method:")
        p.buttons(ui.button("Begin Verification", ui.cid("verify", "begin"), style=discord.ButtonStyle.secondary, emoji="csrp:check"))
        p.text("-# Having trouble? Open a General Support ticket and a staff member will verify you manually.")
        return p

    async def chooser(self, interaction: discord.Interaction) -> None:
        p = ui.card(f"{ui.e('shield')} How do you want to verify?", banner="verification", footer=True)
        lines, buttons = [], []
        for key in self.enabled():
            name, url, command, emoji = self.info(key)
            if key == "builtin":
                lines.append(f"**{name}** — no other bot needed: put a short code in your Roblox profile.")
            else:
                lines.append(f"**{name}** — run `{command}` from the {name} bot, then press Check.")
            buttons.append(ui.button(name if key == "builtin" else f"Verify with {name}", ui.cid("verify", "use", key),
                                     style=discord.ButtonStyle.primary if key == self.enabled()[0] else discord.ButtonStyle.secondary,
                                     emoji=emoji))
        p.text("\n".join(lines))
        p.buttons(*buttons[:10])
        await ui.respond(interaction, p)

    async def provider_steps(self, interaction: discord.Interaction, key: str) -> None:
        name, url, command, _ = self.info(key)
        ch = ui.ch(await self.bot.channel_id("verification"))
        p = ui.card(f"{ui.e('shield')} Verify with {name}", banner="verification", footer=True)
        custom = str(cfg("verification", "steps", key, default="") or cfg("verification", "provider_steps", default="")).strip()
        if custom and (key != "builtin"):
            p.text(custom.replace("{provider}", name).replace("{command}", command).replace("{channel}", ch))
        else:
            p.text(f"**1.** Run **`{command}`** from the **{name}** bot here in {ch}.\n"
                   f"**2.** Follow {name}'s steps to link your Roblox account"
                   + (f" (press **Open {name}** if it asks you to sign in)" if url else "") + ".\n"
                   "**3.** Press **Check** below — I'll find your link and verify you.")
        buttons = [ui.button("Check", ui.cid("verify", "ext_check"), style=discord.ButtonStyle.success, emoji="csrp:check")]
        if url:
            buttons.insert(0, ui.link_button(f"Open {name}", url, emoji="csrp:link"))
        buttons.append(ui.button("Other methods", ui.cid("verify", "choose"), emoji="csrp:up"))
        p.buttons(*buttons)
        await ui.respond(interaction, p)

    # ================================================================ automatic verification
    async def api_lookup(self, member: discord.abc.User) -> Optional[tuple[int, str, str]]:
        """(roblox_id, roblox_name, source) from Bloxlink / RoVer when their API keys are set."""
        g = self.bot.guild
        if g is None or self.bot.http_session is None:
            return None
        checks = []
        bl = os.environ.get("BLOXLINK_API_KEY", "").strip()
        rv = os.environ.get("ROVER_API_KEY", "").strip()
        if bl and "bloxlink" in self.enabled():
            checks.append(("Bloxlink", f"https://api.blox.link/v4/public/guilds/{g.id}/discord-to-roblox/{member.id}",
                           {"Authorization": bl}, ("robloxID", "robloxId")))
        if rv and "rover" in self.enabled():
            checks.append(("RoVer", f"https://registry.rover.link/api/guilds/{g.id}/discord-to-roblox/{member.id}",
                           {"Authorization": f"Bearer {rv}"}, ("robloxId", "robloxID")))
        for source, url, headers, keys in checks:
            try:
                async with self.bot.http_session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=8)) as r:
                    if r.status != 200:
                        if r.status in (401, 403):
                            log.warning("%s API key was rejected (HTTP %s)", source, r.status)
                        continue
                    data = await r.json(content_type=None) or {}
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                continue
            rid = next((data.get(k) for k in keys if data.get(k)), None)
            if not rid:
                continue
            try:
                rid = int(rid)
            except (TypeError, ValueError):
                continue
            name = data.get("cachedUsername") or ((data.get("resolved") or {}).get("roblox") or {}).get("name")
            if not name:
                try:
                    name = (await self._profile(rid)).get("name")
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    name = None
            return rid, name or str(rid), source
        return None

    async def auto_verify(self, member: discord.Member, *, announce: bool = False) -> Optional[str]:
        """Try every automatic source. Returns the source name when the member is now verified."""
        if member.bot or member.id in self.busy:
            return None
        self.busy.add(member.id)
        try:
            verified = await self.bot.role("verified")
            row = await self.bot.db.one("SELECT * FROM verifications WHERE user_id = ?", (member.id,))
            found = None
            if row:
                found = (row["roblox_id"], row["roblox_name"], "a previous verification")
            else:
                found = await self.api_lookup(member)
            if found:
                rid, name, source = found
                taken = await self.bot.db.one("SELECT user_id FROM verifications WHERE roblox_id = ? AND user_id != ?", (rid, member.id))
                if taken:
                    return None
                await self.save(member, rid, name, source)
                await self.apply(member, name)
                await self.finished(member, name, rid, source, announce)
                return source
            other = self.other_bot_verified(member)
            if verified and other and verified not in member.roles:
                try:
                    await member.add_roles(verified, reason=f"Verified by another bot ({other.name})")
                except discord.Forbidden:
                    log.warning("Can't give the verified role: my role is below %s", verified.name)
            if (verified and verified in member.roles) or other:     # another bot (Melonly, Dock...) verified them
                unverified = await self.bot.role("unverified")
                if unverified and unverified in member.roles:
                    try:
                        await member.remove_roles(unverified, reason="Verified by another bot")
                    except discord.Forbidden:
                        pass
                # remember the Roblox account when the nickname is an exact Roblox username
                nick = (member.nick or "").split("|")[-1].strip()
                if nick and 3 <= len(nick) <= 20 and " " not in nick:
                    try:
                        user = await self._lookup(nick)
                    except (aiohttp.ClientError, asyncio.TimeoutError):
                        user = None
                    if user and user["name"].lower() == nick.lower() and not await self.bot.db.one(
                            "SELECT 1 AS x FROM verifications WHERE roblox_id = ?", (user["id"],)):
                        await self.save(member, user["id"], user["name"], "verified role + nickname")
                return "the verified role"
            return None
        finally:
            self.busy.discard(member.id)

    @staticmethod
    def other_bot_verified(member: discord.Member) -> Optional[discord.Role]:
        """A role another verification bot gives (any role with "verified" in its name, except "unverified"),
        or one listed in [verification] other_verified_roles (names or IDs)."""
        extra = {str(x).lower() for x in cfg("verification", "other_verified_roles", default=[]) or []}
        for r in member.roles:
            n = r.name.lower()
            if str(r.id) in extra or n in extra:
                return r
            if "verified" in n and "unverified" not in n and "not verified" not in n and "un-verified" not in n:
                return r
        return None

    async def save(self, member: discord.abc.User, rid: int, name: str, source: str) -> None:
        await self.bot.db.execute(
            "INSERT INTO verifications(user_id, roblox_id, roblox_name, verified_at) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET roblox_id=excluded.roblox_id, roblox_name=excluded.roblox_name, verified_at=excluded.verified_at",
            (member.id, rid, name, time.time()))

    async def finished(self, member: discord.Member, name: str, rid: int, source: str, announce: bool) -> None:
        await self.bot.log_to("bot_logs", ui.card(f"{ui.e('shield')} Member verified automatically", ok=True, lines=[
            f"**Member:** {member.mention}", f"**Roblox:** [{name}](https://www.roblox.com/users/{rid}/profile)", f"**Via:** {source}"]))
        if announce and cfg("verification", "dm_on_auto", default=True):
            p = ui.card(f"{ui.e('check')} You're verified!", banner="verification", footer=True, ok=True)
            p.text(f"Welcome to **{ui.brand()}**! You were verified automatically as **{name}** (via {source}).")
            try:
                view, files = p.build(timeout=None)
                await member.send(view=view, files=files)
            except discord.HTTPException:
                pass

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if member.bot or self.bot.guild is None or member.guild.id != self.bot.guild.id:
            return
        if not cfg("verification", "auto_on_join", default=True):
            return
        await asyncio.sleep(6)          # give other verification bots a moment to act first
        m = member.guild.get_member(member.id)
        if m:
            await self.auto_verify(m, announce=True)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        """Another bot (Melonly, Dock, Bloxlink...) just gave the verified role: finish the job."""
        if self.bot.guild is None or after.guild.id != self.bot.guild.id:
            return
        verified = await self.bot.role("verified")
        gained = (verified and verified in after.roles and verified not in before.roles) or (
            self.other_bot_verified(after) and not self.other_bot_verified(before))
        if gained:
            if not await self.bot.db.one("SELECT 1 AS x FROM verifications WHERE user_id = ?", (after.id,)):
                await self.auto_verify(after)

    async def sync_all(self) -> tuple[int, int]:
        """Check every member who isn't verified yet. Returns (checked, verified)."""
        g = self.bot.guild
        verified = await self.bot.role("verified")
        if g is None:
            return 0, 0
        checked = done = 0
        for m in g.members:
            if m.bot or (verified and verified in m.roles and await self.bot.db.one(
                    "SELECT 1 AS x FROM verifications WHERE user_id = ?", (m.id,))):
                continue
            checked += 1
            if await self.auto_verify(m):
                done += 1
            await asyncio.sleep(0.6)    # stay under the Bloxlink / RoVer rate limits
        return checked, done

    # ================================================================ older single-provider helpers (kept for old buttons)
    async def external_check(self, interaction: discord.Interaction) -> None:
        member = interaction.guild.get_member(interaction.user.id) if interaction.guild else None
        verified = await self.bot.role("verified")
        if member is None:
            return await ui.respond_text(interaction, "Use this in the server", ok=False)
        await interaction.response.defer(ephemeral=True, thinking=True)
        source = await self.auto_verify(member)
        if source:
            name = (await self.bot.db.one("SELECT roblox_name FROM verifications WHERE user_id = ?", (member.id,)) or {}).get("roblox_name")
            return await ui.respond_text(interaction, "You're verified!", f"Welcome to **{ui.brand()}**"
                                         + (f", **{name}**" if name else "") + f"! (via {source})", ok=True)
        if verified is None:
            log.warning("Verification: the 'verified' role isn't set — run /setup role verified")
            return await ui.respond_text(interaction, "Verification isn't set up yet",
                                         "Staff still need to pick the verified role (`/setup role verified`). Please open a ticket.", ok=False)
        await ui.respond_text(interaction, "Not verified yet",
                              "I couldn't find a link for you yet.\n**1.** Make sure you finished the other bot's `/verify` steps "
                              "(it gives you a **Verified** role).\n**2.** Press **Check** again.\n"
                              "**Still stuck?** Go back and pick **Roblox code** — it works without any other bot.", ok=False)

    async def _lookup(self, username: str) -> Optional[dict]:
        url = "https://users.roblox.com/v1/usernames/users"
        async with self.bot.http_session.post(url, json={"usernames": [username], "excludeBannedUsers": True},
                                              timeout=aiohttp.ClientTimeout(total=10)) as r:
            data = await r.json(content_type=None)
        users = (data or {}).get("data") or []
        return users[0] if users else None

    async def _profile(self, roblox_id: int) -> dict:
        async with self.bot.http_session.get(f"https://users.roblox.com/v1/users/{roblox_id}",
                                             timeout=aiohttp.ClientTimeout(total=10)) as r:
            return await r.json(content_type=None) or {}

    # ---------------------------------------------------------------- flow
    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "begin" and not (len(args) > 1 and args[1] == "again"):
            member = interaction.guild.get_member(interaction.user.id) if interaction.guild else None
            row = await self.bot.db.one("SELECT * FROM verifications WHERE user_id = ?", (interaction.user.id,))
            if row:
                if member:
                    await self.apply(member, row["roblox_name"])
                p = ui.card("You're already verified", f"Linked to **{row['roblox_name']}** (`{row['roblox_id']}`).", ok=True)
                p.buttons(ui.button("Re-sync roles", ui.cid("verify", "resync")),
                          ui.button("Link a different account", ui.cid("verify", "begin", "again")))
                return await ui.respond(interaction, p)
            if member is not None:
                await interaction.response.defer(ephemeral=True, thinking=True)
                source = await self.auto_verify(member)
                if source:
                    return await ui.respond_text(interaction, "You're verified!", f"Done automatically (via {source}). "
                                                 f"Welcome to **{ui.brand()}**!", ok=True)
            return await self.chooser(interaction)
        if action == "choose":
            return await self.chooser(interaction)
        if action == "use" and len(args) > 1:
            if args[1] == "builtin":
                return await interaction.response.send_modal(UsernameModal(self))
            return await self.provider_steps(interaction, args[1])
        if action in ("ext_check", "melonly_check"):
            return await self.external_check(interaction)
        if action == "begin":                  # "Link a different account"
            await interaction.response.send_modal(UsernameModal(self))
        elif action == "check":
            await self.check(interaction)
        elif action == "resync":
            row = await self.bot.db.one("SELECT * FROM verifications WHERE user_id = ?", (interaction.user.id,))
            if row:
                await self.apply(interaction.user, row["roblox_name"])
            await ui.respond_text(interaction, "Roles re-synced", ok=True)
        elif action == "cancel":
            self.pending.pop(interaction.user.id, None)
            await ui.respond_text(interaction, "Verification cancelled")

    async def start(self, interaction: discord.Interaction, username: str) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            user = await self._lookup(username)
        except (aiohttp.ClientError, TimeoutError):
            return await ui.respond_text(interaction, "Roblox is not responding", "Try again in a minute.", ok=False)
        if not user:
            return await ui.respond_text(interaction, "User not found", f"No Roblox user called **{username}**.", ok=False)
        taken = await self.bot.db.one("SELECT user_id FROM verifications WHERE roblox_id = ? AND user_id != ?",
                                      (user["id"], interaction.user.id))
        if taken:
            return await ui.respond_text(interaction, "Already linked",
                                         "That Roblox account is linked to another Discord member. Open a ticket if this is wrong.", ok=False)
        code = " ".join(secrets.choice(WORDS) for _ in range(5))
        self.pending[interaction.user.id] = {"id": user["id"], "name": user["name"], "code": code, "expires": time.time() + 900}
        p = ui.card(f"{ui.e('shield')} Almost done!", f"Roblox account: **{user['name']}**", banner="verification", footer=True)
        p.text(f"**1.** Open your Roblox profile → **About** (on PC: the pencil next to About) and paste these words:\n```\n{code}\n```"
               "**2.** Press **Save** on Roblox, wait a few seconds, then press **Check**. You have 15 minutes.\n"
               "-# You can delete the words from your profile afterwards.")
        p.buttons(ui.link_button("Open profile", f"https://www.roblox.com/users/{user['id']}/profile"),
                  ui.button("Check", ui.cid("verify", "check"), style=discord.ButtonStyle.success, emoji="csrp:shield"),
                  ui.button("Cancel", ui.cid("verify", "cancel"), style=discord.ButtonStyle.danger))
        await ui.respond(interaction, p)

    async def check(self, interaction: discord.Interaction) -> None:
        pend = self.pending.get(interaction.user.id)
        if not pend or pend["expires"] < time.time():
            self.pending.pop(interaction.user.id, None)
            return await ui.respond_text(interaction, "Expired", "Press **Begin Verification** again.", ok=False)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            profile = await self._profile(pend["id"])
        except (aiohttp.ClientError, TimeoutError):
            return await ui.respond_text(interaction, "Roblox is not responding", "Try again in a minute.", ok=False)
        about = " ".join((profile.get("description") or "").lower().split())
        if " ".join(pend["code"].lower().split()) not in about:
            seen = (profile.get("description") or "").strip()
            hint = (f"\n**Your About section right now:**\n> {seen[:150]}" if seen else
                    "\nYour About section looks **empty** — make sure you pressed **Save** on Roblox.")
            if "#" in seen:
                hint += "\nRoblox hid part of it with **###**. Press **Cancel**, start again and you'll get new words."
            return await ui.respond_text(interaction, "Code not found",
                                         f"I couldn't find **{pend['code']}** on **{pend['name']}**'s profile yet. Roblox can take up to a "
                                         "minute to update after you save." + hint, ok=False)
        self.pending.pop(interaction.user.id, None)
        await self.bot.db.execute(
            "INSERT INTO verifications(user_id, roblox_id, roblox_name, verified_at) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET roblox_id=excluded.roblox_id, roblox_name=excluded.roblox_name, verified_at=excluded.verified_at",
            (interaction.user.id, pend["id"], pend["name"], time.time()))
        problems = await self.apply(interaction.user, pend["name"])
        await ui.respond(interaction, ui.card(f"{ui.e('check')} You're verified!", f"Welcome to {ui.brand()}, **{pend['name']}**."
                                              + (f"\n-# {problems}" if problems else ""), ok=True, banner="verification", footer=True))
        await self.bot.log_to("bot_logs", ui.card("Member verified", lines=[
            f"**Member:** {interaction.user.mention}", f"**Roblox:** [{pend['name']}](https://www.roblox.com/users/{pend['id']}/profile)"]))

    async def apply(self, member: discord.abc.User, roblox_name: str) -> str:
        if not isinstance(member, discord.Member):
            return ""
        problems = []
        verified = await self.bot.role("verified")
        unverified = await self.bot.role("unverified")
        try:
            if verified and verified not in member.roles:
                await member.add_roles(verified, reason="Roblox verification")
            if unverified and unverified in member.roles:
                await member.remove_roles(unverified, reason="Roblox verification")
        except discord.Forbidden:
            problems.append("I couldn't change your roles (my role is too low).")
        if cfg("verification", "set_nickname", default=True) and member.id != member.guild.owner_id:
            try:
                if member.nick != roblox_name:
                    await member.edit(nick=roblox_name[:32], reason="Roblox verification")
            except discord.Forbidden:
                problems.append("I couldn't change your nickname.")
        return " ".join(problems)

    # ---------------------------------------------------------------- commands
    @app_commands.command(name="verify-me", description="Verify your Roblox account (automatic if you're linked with Bloxlink/RoVer)")
    @app_commands.guild_only()
    async def verify_cmd(self, interaction: discord.Interaction):
        await self.on_component(interaction, ["begin"])

    @app_commands.command(name="whois", description="Show a member's linked Roblox account")
    async def whois(self, interaction: discord.Interaction, member: Optional[discord.Member] = None):
        member = member or interaction.user
        row = await self.bot.db.one("SELECT * FROM verifications WHERE user_id = ?", (member.id,))
        if not row:
            return await ui.respond_text(interaction, "Not verified", f"{member.mention} hasn't linked a Roblox account.")
        p = ui.card(f"{member.display_name}", lines=[
            f"**Roblox:** [{row['roblox_name']}](https://www.roblox.com/users/{row['roblox_id']}/profile)",
            f"**Roblox ID:** `{row['roblox_id']}`", f"**Verified:** <t:{int(row['verified_at'])}:R>"])
        await ui.respond(interaction, p)

    @app_commands.command(name="unverify", description="Remove a member's Roblox link (staff)")
    @staff_only()
    async def unverify(self, interaction: discord.Interaction, member: discord.Member):
        await self.bot.db.execute("DELETE FROM verifications WHERE user_id = ?", (member.id,))
        verified = await self.bot.role("verified")
        if verified and verified in member.roles:
            try:
                await member.remove_roles(verified, reason=f"Unverified by {interaction.user}")
            except discord.Forbidden:
                pass
        await ui.respond_text(interaction, "Unverified", f"{member.mention}'s Roblox link was removed.", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Verification(bot))
