"""Safety and growth: raid protection, alt detection, invite tracking with rewards, member milestones."""
from __future__ import annotations

import datetime
import difflib
import time
from collections import deque
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, management_only
from ..settings import cfg

DEFAULT_MILESTONES = [25, 50, 75, 100, 150, 200, 250, 300, 400, 500, 750, 1000, 1500, 2000, 2500, 5000]


def similar(a: str, b: str) -> float:
    a, b = a.lower(), b.lower()
    return difflib.SequenceMatcher(None, a, b).ratio() if a and b else 0.0


class Security(commands.Cog):
    raid = app_commands.Group(name="raid", description="Raid protection", guild_only=True)
    invites_group = app_commands.Group(name="invites", description="Invite tracking and rewards", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.recent_joins: deque = deque(maxlen=200)       # (ts, member_id)
        self.raid_until = 0.0
        self.invite_cache: dict[str, tuple[int, Optional[int]]] = {}   # code -> (uses, inviter id)
        self.recent_bans: deque = deque(maxlen=50)         # (ts, user name, display name)

    # ================================================================ helpers
    async def alert_channel(self):
        return (await self.bot.channel("security") or await self.bot.channel("mod_logs")
                or await self.bot.channel("log_moderation") or await self.bot.channel("bot_logs"))

    async def post(self, banner: str, color: int, text: str, ping: bool = True, thumb: Optional[str] = None) -> None:
        ch = await self.alert_channel()
        if ch is None:
            return
        p = ui.Panel(banner, accent_color=color)
        if thumb:
            p.thumb_section(text, thumb)
        else:
            p.text(text)
        view, files = p.build()
        role = await self.bot.role("management") if ping else None
        try:
            if role:
                await ch.send(role.mention, allowed_mentions=discord.AllowedMentions(roles=True), delete_after=600)
            await ch.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException:
            pass

    def mine(self, guild: Optional[discord.Guild]) -> bool:
        return guild is not None and self.bot.guild is not None and guild.id == self.bot.guild.id

    # ================================================================ invites cache
    async def cache_invites(self) -> None:
        g = self.bot.guild
        if g is None:
            return
        try:
            self.invite_cache = {i.code: (i.uses or 0, i.inviter.id if i.inviter else None) for i in await g.invites()}
            if g.vanity_url_code:
                try:
                    v = await g.vanity_invite()
                    self.invite_cache["vanity"] = (v.uses or 0, None) if v else (0, None)
                except discord.HTTPException:
                    pass
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        await self.cache_invites()

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite) -> None:
        self.invite_cache[invite.code] = (invite.uses or 0, invite.inviter.id if invite.inviter else None)

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite) -> None:
        self.invite_cache.pop(invite.code, None)

    async def find_inviter(self, guild: discord.Guild) -> tuple[Optional[int], Optional[str]]:
        try:
            now = {i.code: i for i in await guild.invites()}
        except discord.HTTPException:
            return None, None
        found = None
        for code, inv in now.items():
            if (inv.uses or 0) > self.invite_cache.get(code, (0, None))[0]:
                found = inv
                break
        if found is None:   # a one-use invite disappears after it is used
            gone = [c for c in self.invite_cache if c not in now and c != "vanity"]
            if len(gone) == 1:
                uses, inviter = self.invite_cache[gone[0]]
                self.invite_cache = {c: (i.uses or 0, i.inviter.id if i.inviter else None) for c, i in now.items()}
                return inviter, gone[0]
        self.invite_cache = {c: (i.uses or 0, i.inviter.id if i.inviter else None) for c, i in now.items()}
        if found:
            return (found.inviter.id if found.inviter else None), found.code
        return None, None

    async def invite_count(self, uid: int) -> int:
        row = await self.bot.db.one("SELECT COUNT(*) AS n FROM invites WHERE inviter_id = ? AND left_at IS NULL", (uid,))
        return int((row or {}).get("n", 0))

    async def check_rewards(self, inviter: discord.Member) -> None:
        count = await self.invite_count(inviter.id)
        for r in await self.bot.db.get("invites:rewards", []):
            role = inviter.guild.get_role(int(r["role"]))
            if role and count >= int(r["count"]) and role not in inviter.roles:
                try:
                    await inviter.add_roles(role, reason=f"Invited {count} members")
                    ch = await self.bot.channel("invites")
                    if ch:
                        p = ui.Panel("invites", accent_color=0x57F287)
                        p.thumb_section(f"### {ui.e('trophy')} Invite reward unlocked!\n{inviter.mention} invited **{count}** members "
                                        f"and earned {role.mention}! 🎉", inviter.display_avatar.url)
                        view, files = p.build()
                        await ch.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(users=True))
                except discord.Forbidden:
                    pass

    # ================================================================ joins
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if not self.mine(member.guild) or member.bot:
            return
        now = time.time()
        await self.raid_check(member, now)
        await self.alt_check(member, now)
        # invites
        inviter_id, code = await self.find_inviter(member.guild)
        rejoin = await self.bot.db.one("SELECT * FROM invites WHERE user_id = ?", (member.id,))
        if inviter_id and inviter_id != member.id:
            await self.bot.db.execute("INSERT INTO invites(user_id, inviter_id, code, at, left_at) VALUES(?,?,?,?,NULL) "
                                      "ON CONFLICT(user_id) DO UPDATE SET inviter_id = excluded.inviter_id, code = excluded.code, "
                                      "at = excluded.at, left_at = NULL", (member.id, inviter_id, code, now))
            inviter = member.guild.get_member(inviter_id)
            ch = await self.bot.channel("invites")
            if ch and cfg("invites", "announce", default=True):
                count = await self.invite_count(inviter_id)
                p = ui.Panel("invites", accent_color=0x5865F2)
                p.text(f"{ui.e('welcome')} {member.mention} joined — invited by <@{inviter_id}> "
                       f"(**{count}** invite{'s' if count != 1 else ''})" + (" · rejoined" if rejoin else ""))
                view, files = p.build()
                try:
                    await ch.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
                except discord.HTTPException:
                    pass
            if inviter and not rejoin:
                await self.check_rewards(inviter)
        elif rejoin:
            await self.bot.db.execute("UPDATE invites SET left_at = NULL WHERE user_id = ?", (member.id,))
        await self.milestone(member.guild)

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        if self.mine(member.guild):
            await self.bot.db.execute("UPDATE invites SET left_at = ? WHERE user_id = ?", (time.time(), member.id))

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User) -> None:
        if self.mine(guild):
            self.recent_bans.append((time.time(), user.name, getattr(user, "global_name", None) or user.name, user.id))

    # ================================================================ raid protection
    async def raid_check(self, member: discord.Member, now: float) -> None:
        if not cfg("raid", "enabled", default=True):
            return
        self.recent_joins.append((now, member.id))
        window = float(cfg("raid", "seconds", default=60))
        limit = int(cfg("raid", "joins", default=8))
        count = sum(1 for ts, _ in self.recent_joins if now - ts <= window)
        if now < self.raid_until:
            await self.raid_action(member)
            self.raid_until = now + float(cfg("raid", "lock_minutes", default=10)) * 60   # keep going while joins continue
            return
        if count >= limit:
            self.raid_until = now + float(cfg("raid", "lock_minutes", default=10)) * 60
            self.bot.dispatch("csrp_raid", True)
            ids = [mid for ts, mid in self.recent_joins if now - ts <= window]
            await self.post("raid", 0xED4245,
                            f"### {ui.e('siren')} Possible raid!\n**{count}** members joined in {int(window)} seconds.\n"
                            f"Raid mode is **on** for {int(float(cfg('raid', 'lock_minutes', default=10)))} minutes: new accounts "
                            f"younger than {int(float(cfg('raid', 'min_account_days', default=7)))} days are "
                            f"{'kicked' if cfg('raid', 'kick_new_accounts', default=True) else 'flagged'}.\n"
                            f"**Recent joins:** {' '.join(f'<@{i}>' for i in ids[:30])}\n"
                            "-# `/raid off` to end it early · `/raid kick-recent` to kick everyone who joined in the last few minutes.")
            for mid in ids:
                m = member.guild.get_member(mid)
                if m:
                    await self.raid_action(m)

    async def raid_action(self, member: discord.Member) -> None:
        age_days = (discord.utils.utcnow() - member.created_at).days
        if age_days >= float(cfg("raid", "min_account_days", default=7)) or not cfg("raid", "kick_new_accounts", default=True):
            return
        try:
            await member.send(f"**{ui.brand()}** is protecting itself from a raid right now and your account is very new. "
                              "Please try joining again in a little while.")
        except discord.HTTPException:
            pass
        try:
            await member.kick(reason="Raid protection: new account during a join raid")
        except discord.Forbidden:
            pass

    @raid.command(name="status", description="Raid protection status")
    @management_only()
    async def raid_status(self, interaction: discord.Interaction):
        on = time.time() < self.raid_until
        await ui.respond(interaction, ui.card(f"{ui.e('shield')} Raid protection", banner="raid", lines=[
            f"**Raid mode:** {'ON until <t:' + str(int(self.raid_until)) + ':t>' if on else 'off'}",
            f"**Triggers at:** {cfg('raid', 'joins', default=8)} joins in {cfg('raid', 'seconds', default=60)}s",
            f"**During a raid:** accounts younger than {cfg('raid', 'min_account_days', default=7)} days are "
            + ("kicked" if cfg("raid", "kick_new_accounts", default=True) else "only flagged"),
            f"**Alerts go to:** {(await self.alert_channel()).mention if await self.alert_channel() else 'not set (`/setup channel security`)'}"]))

    @raid.command(name="on", description="Turn raid mode on now")
    @management_only()
    async def raid_on(self, interaction: discord.Interaction, minutes: app_commands.Range[int, 1, 240] = 15):
        self.raid_until = time.time() + minutes * 60
        self.bot.dispatch("csrp_raid", True)
        await ui.respond_text(interaction, "Raid mode on", f"New accounts are blocked for {minutes} minutes and the verification "
                                                          "level is raised.", ok=True)

    @raid.command(name="off", description="Turn raid mode off")
    @management_only()
    async def raid_off(self, interaction: discord.Interaction):
        self.raid_until = 0
        await ui.respond_text(interaction, "Raid mode off", ok=True)

    @raid.command(name="lockdown", description="Lock every public channel (nobody but staff can talk) until /raid unlock")
    @management_only()
    async def lockdown(self, interaction: discord.Interaction):
        guard = self.bot.get_cog("Guard")
        if guard is None:
            return await ui.respond_text(interaction, "Not available", ok=False)
        await interaction.response.defer(ephemeral=True, thinking=True)
        n = await guard.lockdown(True, f"Lockdown by {interaction.user}")
        await guard.report(f"{ui.e('lock')} Server locked down", [f"**By:** {interaction.user.mention}", f"**Channels locked:** {n}",
                                                                   "`/raid unlock` opens them again."], buttons=False)
        await ui.respond_text(interaction, "Locked down", f"{n} channels locked. Use `/raid unlock` when it's safe.", ok=True)

    @raid.command(name="unlock", description="Open the channels that /raid lockdown locked")
    @management_only()
    async def unlock(self, interaction: discord.Interaction):
        guard = self.bot.get_cog("Guard")
        if guard is None:
            return await ui.respond_text(interaction, "Not available", ok=False)
        await interaction.response.defer(ephemeral=True, thinking=True)
        n = await guard.lockdown(False, f"Unlocked by {interaction.user}")
        await guard.report(f"{ui.e('check')} Lockdown lifted", [f"**By:** {interaction.user.mention}", f"**Channels unlocked:** {n}"],
                           buttons=False, color=0x3BA55D)
        await ui.respond_text(interaction, "Unlocked", f"{n} channels are open again.", ok=True)

    @raid.command(name="kick-recent", description="Kick everyone who joined in the last N minutes (raid clean-up)")
    @management_only()
    async def kick_recent(self, interaction: discord.Interaction, minutes: app_commands.Range[int, 1, 60] = 5):
        await interaction.response.defer(ephemeral=True, thinking=True)
        cutoff = discord.utils.utcnow() - datetime.timedelta(minutes=minutes)
        kicked = 0
        for m in interaction.guild.members:
            if m.joined_at and m.joined_at >= cutoff and not m.bot and not await self.bot.is_staff(m):
                try:
                    await m.kick(reason=f"Raid clean-up by {interaction.user}")
                    kicked += 1
                except discord.HTTPException:
                    pass
        await ui.respond_text(interaction, "Raid clean-up", f"Kicked {kicked} member(s) who joined in the last {minutes} minutes.", ok=True)

    # ================================================================ alt detection
    async def alt_check(self, member: discord.Member, now: float) -> None:
        if not cfg("alts", "enabled", default=True):
            return
        age = discord.utils.utcnow() - member.created_at
        max_days = float(cfg("alts", "new_account_days", default=14))
        if age.days >= max_days:
            return
        reasons = []
        # name looks like someone banned recently (or anyone on the ban list)
        best, best_name = 0.0, ""
        names = [(n, d) for _, n, d, _ in self.recent_bans]
        if not names:
            try:
                async for entry in member.guild.bans(limit=200):
                    names.append((entry.user.name, entry.user.global_name or entry.user.name))
            except discord.HTTPException:
                pass
        for n, dname in names:
            for cand in (member.name, member.display_name):
                for other in (n, dname):
                    r = similar(cand, other)
                    if r > best:
                        best, best_name = r, other
        threshold = float(cfg("alts", "name_similarity", default=0.8))
        if best >= threshold:
            reasons.append(f"name is {int(best * 100)}% like banned user **{best_name}**")
        banned_recently = [b for b in self.recent_bans if now - b[0] <= float(cfg("alts", "after_ban_hours", default=24)) * 3600]
        if banned_recently:
            reasons.append(f"joined soon after {len(banned_recently)} ban(s) in the last "
                           f"{int(float(cfg('alts', 'after_ban_hours', default=24)))}h (last banned: **{banned_recently[-1][1]}**)")
        if member.avatar is None:
            reasons.append("no profile picture")
        if age.days < 1:
            reasons.append("account made today")
        score = (2 if best >= threshold else 0) + (1 if banned_recently else 0) + (1 if member.avatar is None else 0) + (1 if age.days < 1 else 0)
        if score < int(cfg("alts", "min_score", default=2)):
            return
        await self.post("alt", 0xFAA61A,
                        f"### {ui.e('warning')} Possible alt account\n{member.mention} · `{member}` · `{member.id}`\n"
                        f"**Account age:** <t:{int(member.created_at.timestamp())}:R>\n**Why:** " + "; ".join(reasons)
                        + "\n-# Just a warning: check before acting.", ping=False, thumb=member.display_avatar.url)

    # ================================================================ invites commands
    @invites_group.command(name="count", description="How many people someone invited")
    async def inv_count(self, interaction: discord.Interaction, member: Optional[discord.Member] = None):
        m = member or interaction.user
        active = await self.invite_count(m.id)
        left = (await self.bot.db.one("SELECT COUNT(*) AS n FROM invites WHERE inviter_id = ? AND left_at IS NOT NULL", (m.id,)) or {}).get("n", 0)
        by = await self.bot.db.one("SELECT inviter_id FROM invites WHERE user_id = ?", (m.id,))
        await ui.respond(interaction, ui.card(f"{ui.e('members')} Invites — {m.display_name}", banner="invites", lines=[
            f"**Invited:** {active} (still here) · {left} left", f"**Invited by:** {'<@' + str(by['inviter_id']) + '>' if by else 'unknown'}"]))

    @invites_group.command(name="leaderboard", description="Top inviters")
    async def inv_lb(self, interaction: discord.Interaction):
        rows = await self.bot.db.all("SELECT inviter_id, COUNT(*) AS n FROM invites WHERE left_at IS NULL GROUP BY inviter_id "
                                     "ORDER BY n DESC LIMIT 10")
        medals = ["🥇", "🥈", "🥉"]
        lines = [f"{medals[i] if i < 3 else f'`{i + 1}.`'} <@{r['inviter_id']}> — **{r['n']}** invite{'s' if r['n'] != 1 else ''}"
                 for i, r in enumerate(rows)]
        rewards = await self.bot.db.get("invites:rewards", [])
        p = ui.card(f"{ui.e('trophy')} Invite Leaderboard", "\n".join(lines) or "No invites tracked yet.", banner="invites")
        if rewards:
            p.text("**Rewards:** " + " · ".join(f"{r['count']} invites → <@&{r['role']}>" for r in sorted(rewards, key=lambda x: x["count"])))
        await ui.respond(interaction, p, ephemeral=False)

    @invites_group.command(name="reward", description="Give a role at a number of invites (or remove it)")
    @management_only()
    async def inv_reward(self, interaction: discord.Interaction, invites: app_commands.Range[int, 1, 1000], role: discord.Role,
                         remove: bool = False):
        rewards = [r for r in await self.bot.db.get("invites:rewards", []) if int(r["role"]) != role.id]
        if not remove:
            rewards.append({"count": invites, "role": role.id})
        await self.bot.db.set("invites:rewards", rewards)
        await ui.respond_text(interaction, "Invite rewards updated", "\n".join(
            f"{r['count']} invites → <@&{r['role']}>" for r in sorted(rewards, key=lambda x: x["count"])) or "No rewards.", ok=True)

    # ================================================================ milestones
    async def milestone(self, guild: discord.Guild) -> None:
        count = guild.member_count or 0
        marks = cfg("milestones", "members", default=DEFAULT_MILESTONES) or DEFAULT_MILESTONES
        reached = set(await self.bot.db.get("milestones:reached", []))
        hit = [m for m in marks if count >= m and m not in reached]
        if not hit:
            return
        await self.bot.db.set("milestones:reached", sorted(reached | set(hit)))
        top = max(hit)
        if len(hit) > 1 and not reached:      # first run on an older server: remember, don't spam
            return
        ch = await self.bot.channel("milestones") or await self.bot.channel("announcements") or await self.bot.channel("welcome")
        if ch is None:
            return
        p = ui.Panel("milestone", accent_color=0xF1C40F)
        p.title(f"🎉 {top:,} Members!", 1)
        p.quote(f"**{ui.brand()}** just reached **{top:,} members!** Thank you to every single one of you for being part of "
                "the community. Keep inviting your friends — the next milestone is "
                f"**{min([m for m in marks if m > top], default=top * 2):,}**.")
        p.text(f"{ui.e('game')} Join us in game: `{cfg('erlc', 'join_code', default='CALRPX')}`")
        view, files = p.build()
        try:
            await ch.send(view=view, files=files)
        except discord.HTTPException:
            pass


async def setup(bot: CSRPBot):
    await bot.add_cog(Security(bot))
