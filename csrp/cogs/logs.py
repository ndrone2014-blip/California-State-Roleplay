"""Detailed server logging. `/logs setup` creates a private "CSRP Logs" category with one channel per log type and
routes every event to its own channel: messages, members, roles, channels, moderation, voice, invites, server,
tickets, applications, sessions, shifts and the bot itself."""
from __future__ import annotations

import asyncio
import datetime
import io
import logging
import re
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands, tasks

from .. import ui
from ..bot import CSRPBot, management_only
from ..settings import ROOT, cfg

IMAGE_CACHE = ROOT / "data" / "deleted_images"

log = logging.getLogger(__name__)

# key -> (channel name, what goes there)
LOG_TYPES: dict[str, tuple[str, str]] = {
    "messages": ("message-logs", "Edited and deleted messages, bulk deletes"),
    "members": ("member-logs", "Joins (account age, invite used) and leaves (roles they had)"),
    "roles": ("role-logs", "Roles added/removed from members, role created/edited/deleted"),
    "names": ("name-logs", "Nickname and username changes"),
    "channels": ("channel-logs", "Channels and threads created, edited or deleted"),
    "moderation": ("moderation-logs", "Bans, unbans, kicks, timeouts, warnings, anti-ping"),
    "voice": ("voice-logs", "Voice joins, leaves, moves, server mutes"),
    "invites": ("invite-logs", "Invites created and deleted"),
    "server": ("server-logs", "Server settings, emojis, stickers, boosts"),
    "tickets": ("ticket-logs", "Ticket transcripts and actions"),
    "applications": ("application-logs", "Applications submitted, accepted, denied"),
    "sessions": ("session-logs", "Session start-ups, shutdowns, votes"),
    "shifts": ("shift-logs", "Staff clock in / out"),
    "bot": ("bot-logs", "Verification, economy admin, partnerships, events and other bot actions"),
    "security": ("security-logs", "Scam links, spam, raids, lockdowns, anti-nuke, bots added, admin permissions"),
    "integrations": ("integration-logs", "Webhooks, bots and apps added or removed, AutoMod actions"),
    "threads": ("thread-logs", "Threads and forum posts created, archived or deleted"),
}
# existing /setup channel keys that are filled in by /logs setup (if they are still empty)
LEGACY = {"mod_logs": "moderation", "ticket_logs": "tickets", "session_logs": "sessions", "shift_logs": "shifts",
          "bot_logs": "bot"}

GREEN, RED, AMBER, BLUE = 0x3BA55D, 0xED4245, 0xFAA61A, 0x5865F2


def cut(text: Optional[str], n: int = 900) -> str:
    text = (text or "").strip()
    if not text:
        return "*(no text)*"
    return text if len(text) <= n else text[:n] + "…"


def who(u: discord.abc.User) -> str:
    return f"{u.mention} · `{u}` · `{u.id}`"


class ServerLogs(commands.Cog):
    logs = app_commands.Group(name="logs", description="Server logging channels", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.invites: dict[str, int] = {}
        self.cleanup.start()

    def cog_unload(self) -> None:
        self.cleanup.cancel()

    # ---------------------------------------------------------------- keeping deleted images
    # Discord removes a deleted message's pictures, so small images are copied when they're posted and kept for a day.
    @commands.Cog.listener("on_message")
    async def keep_images(self, message: discord.Message) -> None:
        if (not message.attachments or message.author.bot or not self.mine(message.guild)
                or not cfg("logs", "keep_deleted_images", default=True)):
            return
        max_kb = int(cfg("logs", "max_image_kb", default=2048))
        for i, a in enumerate(message.attachments[:4]):
            if not (a.content_type or "").startswith("image/") or a.size > max_kb * 1024:
                continue
            try:
                data = await a.read()
            except discord.HTTPException:
                continue
            IMAGE_CACHE.mkdir(parents=True, exist_ok=True)
            safe = re.sub(r"[^\w.-]", "_", a.filename)[-60:]
            await asyncio.to_thread((IMAGE_CACHE / f"{message.id}_{i}_{safe}").write_bytes, data)

    def kept_images(self, message_id: int) -> list[discord.File]:
        if not IMAGE_CACHE.exists():
            return []
        out = []
        for path in sorted(IMAGE_CACHE.glob(f"{message_id}_*")):
            out.append(discord.File(path, filename=path.name.split("_", 2)[-1]))
        return out[:4]

    @tasks.loop(minutes=30)
    async def cleanup(self) -> None:
        """Delete kept images after 24 hours and keep the folder under [logs] image_cache_mb."""
        if not IMAGE_CACHE.exists():
            return
        files = sorted(IMAGE_CACHE.iterdir(), key=lambda p: p.stat().st_mtime)
        cap = int(cfg("logs", "image_cache_mb", default=40)) * 1024 * 1024
        total = sum(p.stat().st_size for p in files)
        for p in files:
            if time.time() - p.stat().st_mtime > 86400 or total > cap:
                total -= p.stat().st_size
                p.unlink(missing_ok=True)

    # ---------------------------------------------------------------- sending
    async def channel_for(self, kind: str):
        return await self.bot.channel(f"log_{kind}")

    async def send(self, kind: str, panel: ui.Panel, files: Optional[list[discord.File]] = None) -> None:
        channel = await self.channel_for(kind)
        if channel is None:
            return
        for f in files or []:
            if f.filename.lower().endswith((".png", ".jpg", ".jpeg", ".gif", ".webp")):
                panel.image(f)
            else:
                panel.file(f)
        try:
            view, fs = panel.build()
            await channel.send(view=view, files=fs, allowed_mentions=discord.AllowedMentions.none())
        except discord.HTTPException as e:
            log.debug("log %s failed: %s", kind, e)

    def entry(self, title: str, color: int, lines: list[str], thumb: Optional[str] = None) -> ui.Panel:
        p = ui.Panel(None, footer=False, accent_color=color)
        head = f"### {title}"
        body = "\n".join(ln for ln in lines if ln)
        if thumb:
            p.thumb_section(head + "\n" + body, thumb)
        else:
            p.text(head + "\n" + body)
        p.text(f"-# <t:{int(time.time())}:F>")
        return p

    async def audit(self, guild: discord.Guild, action: discord.AuditLogAction, target_id: int) -> Optional[discord.AuditLogEntry]:
        """Most recent audit-log entry for this target (needs View Audit Log)."""
        try:
            async for e in guild.audit_logs(limit=6, action=action):
                if getattr(e.target, "id", None) == target_id and (discord.utils.utcnow() - e.created_at).total_seconds() < 15:
                    return e
        except discord.HTTPException:
            pass
        return None

    def mine(self, guild: Optional[discord.Guild]) -> bool:
        return guild is not None and self.bot.guild is not None and guild.id == self.bot.guild.id

    # ---------------------------------------------------------------- commands
    @logs.command(name="setup", description="Create the private log category and one channel per log type")
    @management_only()
    async def setup_cmd(self, interaction: discord.Interaction):
        g = interaction.guild
        await interaction.response.defer(ephemeral=True, thinking=True)
        overwrites = {g.default_role: discord.PermissionOverwrite(view_channel=False),
                      g.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, embed_links=True, attach_files=True)}
        for key in ("management", "senior_high_rank", "staff"):
            role = await self.bot.role(key)
            if role:
                overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=False, read_message_history=True)
        made, kept = [], []
        try:
            cat_id = await self.bot.db.get("channel:log_category")
            category = g.get_channel(int(cat_id)) if cat_id else None
            if not isinstance(category, discord.CategoryChannel):
                category = await g.create_category("📁 CSRP Logs", overwrites=overwrites, reason="CSRP logging setup")
                await self.bot.db.set("channel:log_category", category.id)
            for key, (name, topic) in LOG_TYPES.items():
                ch = await self.channel_for(key)
                if ch is None:
                    ch = await g.create_text_channel(name, category=category, topic=topic, reason="CSRP logging setup")
                    await self.bot.db.set(f"channel:log_{key}", ch.id)
                    made.append(ch.mention)
                else:
                    kept.append(ch.mention)
            for legacy, key in LEGACY.items():
                if not await self.bot.db.get(f"channel:{legacy}"):
                    await self.bot.db.set(f"channel:{legacy}", await self.bot.db.get(f"channel:log_{key}"))
        except discord.Forbidden:
            return await ui.respond_text(interaction, "Missing permissions",
                                         "I need **Manage Channels** and **Manage Roles** to create the log channels.", ok=False)
        await self.cache_invites()
        p = ui.card(f"{ui.e('log')} Logging is set up", banner="logs", footer=True, ok=True)
        if made:
            p.text("**Created:** " + " ".join(made))
        if kept:
            p.text("**Already set:** " + " ".join(kept))
        p.text("-# For full details give me **View Audit Log** and **Manage Server** (invite tracking).")
        await ui.respond(interaction, p)

    @logs.command(name="view", description="Which channel each log type goes to")
    @management_only()
    async def view(self, interaction: discord.Interaction):
        lines = []
        for key, (_, topic) in LOG_TYPES.items():
            lines.append(f"**{key}** → {ui.ch(await self.bot.channel_id(f'log_{key}'))}\n-# {topic}")
        p = ui.Panel("logs")
        p.title(f"{ui.e('log')} Server Logs", 3)
        p.text("\n".join(lines))
        await ui.respond(interaction, p)

    @logs.command(name="route", description="Send one log type to a channel of your choice")
    @management_only()
    @app_commands.choices(kind=[app_commands.Choice(name=k, value=k) for k in LOG_TYPES])
    async def route(self, interaction: discord.Interaction, kind: app_commands.Choice[str], channel: discord.TextChannel):
        await self.bot.db.set(f"channel:log_{kind.value}", channel.id)
        await ui.respond_text(interaction, "Log route saved", f"**{kind.value}** logs now go to {channel.mention}.", ok=True)

    @logs.command(name="disable", description="Stop one log type")
    @management_only()
    @app_commands.choices(kind=[app_commands.Choice(name=k, value=k) for k in LOG_TYPES])
    async def disable(self, interaction: discord.Interaction, kind: app_commands.Choice[str]):
        await self.bot.db.delete(f"channel:log_{kind.value}")
        await ui.respond_text(interaction, "Log disabled", f"**{kind.value}** logs are off.", ok=True)

    # ---------------------------------------------------------------- invites
    async def cache_invites(self) -> None:
        g = self.bot.guild
        if g is None:
            return
        try:
            self.invites = {i.code: i.uses or 0 for i in await g.invites()}
        except discord.HTTPException:
            self.invites = {}

    @commands.Cog.listener()
    async def on_ready(self) -> None:
        await self.cache_invites()

    @commands.Cog.listener()
    async def on_invite_create(self, invite: discord.Invite) -> None:
        if not self.mine(invite.guild):
            return
        self.invites[invite.code] = invite.uses or 0
        exp = f"<t:{int(invite.expires_at.timestamp())}:R>" if invite.expires_at else "never"
        await self.send("invites", self.entry(f"{ui.e('link')} Invite created", GREEN, [
            f"**By:** {who(invite.inviter) if invite.inviter else 'unknown'}", f"**Code:** `{invite.code}`",
            f"**Channel:** {invite.channel.mention if invite.channel else '?'}",
            f"**Max uses:** {invite.max_uses or '∞'} · **Expires:** {exp}"]))

    @commands.Cog.listener()
    async def on_invite_delete(self, invite: discord.Invite) -> None:
        if not self.mine(invite.guild):
            return
        self.invites.pop(invite.code, None)
        await self.send("invites", self.entry(f"{ui.e('link')} Invite deleted", RED, [f"**Code:** `{invite.code}`"]))

    # ---------------------------------------------------------------- members
    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        if not self.mine(member.guild):
            return
        used = None
        try:
            now = {i.code: i for i in await member.guild.invites()}
            for code, inv in now.items():
                if (inv.uses or 0) > self.invites.get(code, 0):
                    used = inv
                    break
            self.invites = {c: i.uses or 0 for c, i in now.items()}
        except discord.HTTPException:
            pass
        age = discord.utils.utcnow() - member.created_at
        warn = f" {ui.e('warning')} **new account**" if age < datetime.timedelta(days=7) else ""
        await self.send("members", self.entry(f"{ui.e('welcome')} Member joined", GREEN, [
            f"**Member:** {who(member)}",
            f"**Account created:** <t:{int(member.created_at.timestamp())}:R>{warn}",
            f"**Invite:** `{used.code}` by {used.inviter.mention if used.inviter else '?'} ({used.uses} uses)" if used else "",
            f"**Member count:** {member.guild.member_count}"], member.display_avatar.url))

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        if not self.mine(member.guild):
            return
        roles = [r.mention for r in reversed(member.roles) if not r.is_default()][:25]
        joined = f"<t:{int(member.joined_at.timestamp())}:R>" if member.joined_at else "?"
        await self.send("members", self.entry(f"{ui.e('goodbye')} Member left", RED, [
            f"**Member:** {who(member)}", f"**Joined:** {joined}", f"**Roles:** {' '.join(roles) or 'none'}",
            f"**Member count:** {member.guild.member_count}"], member.display_avatar.url))
        kick = await self.audit(member.guild, discord.AuditLogAction.kick, member.id)
        if kick:
            await self.send("moderation", self.entry(f"{ui.e('gavel')} Member kicked", AMBER, [
                f"**Member:** {who(member)}", f"**By:** {kick.user.mention if kick.user else '?'}", f"**Reason:** {kick.reason or 'none'}"]))

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if not self.mine(after.guild):
            return
        if before.nick != after.nick:
            await self.send("names", self.entry(f"{ui.e('people')} Nickname changed", BLUE, [
                f"**Member:** {who(after)}", f"**Before:** `{before.nick or before.name}`", f"**After:** `{after.nick or after.name}`"]))
        added = [r for r in after.roles if r not in before.roles]
        removed = [r for r in before.roles if r not in after.roles]
        if added or removed:
            entry = await self.audit(after.guild, discord.AuditLogAction.member_role_update, after.id)
            await self.send("roles", self.entry(f"{ui.e('shield')} Member roles updated", BLUE, [
                f"**Member:** {who(after)}",
                ("**Added:** " + " ".join(r.mention for r in added)) if added else "",
                ("**Removed:** " + " ".join(r.mention for r in removed)) if removed else "",
                f"**By:** {entry.user.mention}" if entry and entry.user else ""]))
        if before.timed_out_until != after.timed_out_until:
            entry = await self.audit(after.guild, discord.AuditLogAction.member_update, after.id)
            if after.timed_out_until and after.timed_out_until > discord.utils.utcnow():
                await self.send("moderation", self.entry(f"{ui.e('clock')} Member timed out", AMBER, [
                    f"**Member:** {who(after)}", f"**Until:** <t:{int(after.timed_out_until.timestamp())}:f>",
                    f"**By:** {entry.user.mention if entry and entry.user else '?'}", f"**Reason:** {entry.reason if entry and entry.reason else 'none'}"]))
            else:
                await self.send("moderation", self.entry(f"{ui.e('clock')} Timeout removed", GREEN, [f"**Member:** {who(after)}"]))
        if before.premium_since is None and after.premium_since is not None:
            await self.send("server", self.entry(f"{ui.e('boost')} New server boost", 0xF47FFF, [f"**Booster:** {who(after)}",
                                                  f"**Boosts:** {after.guild.premium_subscription_count}"]))

    @commands.Cog.listener()
    async def on_user_update(self, before: discord.User, after: discord.User) -> None:
        g = self.bot.guild
        if g is None or g.get_member(after.id) is None:
            return
        if before.avatar != after.avatar:
            await self.send("names", self.entry(f"{ui.e('people')} Avatar changed", BLUE, [f"**User:** {after.mention} · `{after.id}`"],
                                                after.display_avatar.url))
        if before.name != after.name or before.global_name != after.global_name:
            await self.send("names", self.entry(f"{ui.e('people')} Username changed", BLUE, [
                f"**User:** {after.mention} · `{after.id}`", f"**Before:** `{before.name}` ({before.global_name or '-'})",
                f"**After:** `{after.name}` ({after.global_name or '-'})"]))

    @commands.Cog.listener()
    async def on_member_ban(self, guild: discord.Guild, user: discord.User) -> None:
        if not self.mine(guild):
            return
        e = await self.audit(guild, discord.AuditLogAction.ban, user.id)
        await self.send("moderation", self.entry(f"{ui.e('gavel')} Member banned", RED, [
            f"**User:** {who(user)}", f"**By:** {e.user.mention if e and e.user else '?'}", f"**Reason:** {e.reason if e and e.reason else 'none'}"],
            user.display_avatar.url))

    @commands.Cog.listener()
    async def on_member_unban(self, guild: discord.Guild, user: discord.User) -> None:
        if not self.mine(guild):
            return
        e = await self.audit(guild, discord.AuditLogAction.unban, user.id)
        await self.send("moderation", self.entry(f"{ui.e('check')} Member unbanned", GREEN, [
            f"**User:** {who(user)}", f"**By:** {e.user.mention if e and e.user else '?'}"]))

    # ---------------------------------------------------------------- messages
    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message) -> None:
        if not self.mine(message.guild) or message.author.bot:
            return
        if message.channel.id in {await self.bot.channel_id(f"log_{k}") for k in LOG_TYPES}:
            return
        att = "\n".join(f"`{a.filename}`" for a in message.attachments[:5])
        by = None
        try:   # deleted by a moderator? (deleting your own message isn't in the audit log)
            async for e in message.guild.audit_logs(limit=5, action=discord.AuditLogAction.message_delete):
                if (getattr(e.target, "id", None) == message.author.id and getattr(e.extra, "channel", None)
                        and e.extra.channel.id == message.channel.id
                        and (discord.utils.utcnow() - e.created_at).total_seconds() < 20):
                    by = e.user
                    break
        except discord.HTTPException:
            pass
        reply = ""
        if message.reference and isinstance(message.reference.resolved, discord.Message):
            reply = f"**Replying to:** {message.reference.resolved.author.mention}"
        files = self.kept_images(message.id)
        await self.send("messages", self.entry(f"{ui.e('cross')} Message deleted", RED, [
            f"**Author:** {who(message.author)}", f"**Channel:** {message.channel.mention}",
            f"**Deleted by:** {by.mention + ' (moderator)' if by else 'the author or a bot'}",
            f"**Sent:** <t:{int(message.created_at.timestamp())}:R>", reply, f"**Content:**\n{ui.quote(cut(message.content))}",
            f"**Attachments:** {att}" + (" — copies below" if files else "") if att else ""]), files)

    @commands.Cog.listener()
    async def on_bulk_message_delete(self, messages: list[discord.Message]) -> None:
        if not messages or not self.mine(messages[0].guild):
            return
        lines = [f"[{m.created_at:%Y-%m-%d %H:%M}] {m.author} ({m.author.id}): {m.content}" for m in sorted(messages, key=lambda m: m.id)]
        f = discord.File(io.BytesIO("\n".join(lines).encode()), filename="deleted-messages.txt")
        await self.send("messages", self.entry(f"{ui.e('cross')} Bulk delete", RED, [
            f"**Channel:** {messages[0].channel.mention}", f"**Messages:** {len(messages)}"]), [f])

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if not self.mine(after.guild) or after.author.bot or before.content == after.content:
            return
        await self.send("messages", self.entry(f"{ui.e('rules')} Message edited", AMBER, [
            f"**Author:** {who(after.author)}", f"**Channel:** {after.channel.mention} · [jump]({after.jump_url})",
            f"**Before:**\n{ui.quote(cut(before.content, 700))}", f"**After:**\n{ui.quote(cut(after.content, 700))}"]))

    # ---------------------------------------------------------------- channels / roles / server
    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        if self.mine(channel.guild):
            e = await self.audit(channel.guild, discord.AuditLogAction.channel_create, channel.id)
            await self.send("channels", self.entry(f"{ui.e('check')} Channel created", GREEN, [
                f"**Channel:** {channel.mention} (`{channel.name}`)", f"**Type:** {channel.type}",
                f"**By:** {e.user.mention}" if e and e.user else ""]))

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        if self.mine(channel.guild):
            e = await self.audit(channel.guild, discord.AuditLogAction.channel_delete, channel.id)
            await self.send("channels", self.entry(f"{ui.e('cross')} Channel deleted", RED, [
                f"**Channel:** `#{channel.name}` (`{channel.id}`)", f"**Type:** {channel.type}",
                f"**By:** {e.user.mention}" if e and e.user else ""]))

    @commands.Cog.listener()
    async def on_guild_channel_update(self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel) -> None:
        if not self.mine(after.guild):
            return
        changes = []
        if before.name != after.name:
            changes.append(f"**Name:** `{before.name}` → `{after.name}`")
        if getattr(before, "topic", None) != getattr(after, "topic", None):
            changes.append(f"**Topic:** {cut(getattr(before, 'topic', ''), 200)} → {cut(getattr(after, 'topic', ''), 200)}")
        if getattr(before, "slowmode_delay", 0) != getattr(after, "slowmode_delay", 0):
            changes.append(f"**Slowmode:** {before.slowmode_delay}s → {after.slowmode_delay}s")
        if before.overwrites != after.overwrites:
            for target in set(before.overwrites) | set(after.overwrites):
                b, a = before.overwrites.get(target), after.overwrites.get(target)
                if b == a:
                    continue
                name = getattr(target, "mention", str(target))
                bd, ad = dict(b or discord.PermissionOverwrite()), dict(a or discord.PermissionOverwrite())
                diffs = []
                for perm in sorted(set(bd) | set(ad)):
                    if bd.get(perm) != ad.get(perm):
                        sign = {True: "✅", False: "❌", None: "➖"}
                        diffs.append(f"`{perm}` {sign[bd.get(perm)]}→{sign[ad.get(perm)]}")
                if diffs:
                    changes.append(f"**Permissions for {name}:** " + ", ".join(diffs[:12]))
        if changes:
            await self.send("channels", self.entry(f"{ui.e('rules')} Channel updated", AMBER, [f"**Channel:** {after.mention}", *changes]))

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role) -> None:
        if self.mine(role.guild):
            await self.send("roles", self.entry(f"{ui.e('check')} Role created", GREEN, [f"**Role:** {role.mention} (`{role.name}`)"]))

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        if self.mine(role.guild):
            await self.send("roles", self.entry(f"{ui.e('cross')} Role deleted", RED, [f"**Role:** `{role.name}` (`{role.id}`)"]))

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role) -> None:
        if not self.mine(after.guild):
            return
        changes = []
        if before.name != after.name:
            changes.append(f"**Name:** `{before.name}` → `{after.name}`")
        if before.colour != after.colour:
            changes.append(f"**Colour:** `{before.colour}` → `{after.colour}`")
        if before.permissions != after.permissions:
            gained = [p for p, v in after.permissions if v and not getattr(before.permissions, p)]
            lost = [p for p, v in before.permissions if v and not getattr(after.permissions, p)]
            if gained:
                changes.append("**Permissions added:** " + ", ".join(f"`{p}`" for p in gained))
            if lost:
                changes.append("**Permissions removed:** " + ", ".join(f"`{p}`" for p in lost))
        if before.hoist != after.hoist or before.mentionable != after.mentionable:
            changes.append(f"**Hoisted:** {after.hoist} · **Mentionable:** {after.mentionable}")
        if changes:
            await self.send("roles", self.entry(f"{ui.e('rules')} Role updated", AMBER, [f"**Role:** {after.mention}", *changes]))

    @commands.Cog.listener()
    async def on_guild_update(self, before: discord.Guild, after: discord.Guild) -> None:
        if not self.mine(after):
            return
        changes = []
        if before.name != after.name:
            changes.append(f"**Name:** `{before.name}` → `{after.name}`")
        if before.icon != after.icon:
            changes.append("**Server icon changed**")
        if before.verification_level != after.verification_level:
            changes.append(f"**Verification level:** {before.verification_level} → {after.verification_level}")
        if before.premium_tier != after.premium_tier:
            changes.append(f"**Boost level:** {before.premium_tier} → {after.premium_tier}")
        if changes:
            await self.send("server", self.entry(f"{ui.e('logo')} Server updated", BLUE, changes))

    @commands.Cog.listener()
    async def on_guild_emojis_update(self, guild: discord.Guild, before, after) -> None:
        if not self.mine(guild):
            return
        added = [str(e) for e in after if e not in before]
        removed = [f"`:{e.name}:`" for e in before if e not in after]
        if added or removed:
            await self.send("server", self.entry(f"{ui.e('star')} Emojis updated", BLUE, [
                ("**Added:** " + " ".join(added)) if added else "", ("**Removed:** " + " ".join(removed)) if removed else ""]))

    # ---------------------------------------------------------------- threads
    @commands.Cog.listener()
    async def on_thread_create(self, thread: discord.Thread) -> None:
        if self.mine(thread.guild):
            await self.send("threads", self.entry(f"{ui.e('check')} Thread created", GREEN, [
                f"**Thread:** {thread.mention} (`{thread.name}`)", f"**In:** {thread.parent.mention if thread.parent else '?'}",
                f"**By:** {f'<@{thread.owner_id}>' if thread.owner_id else '?'}"]))

    @commands.Cog.listener()
    async def on_thread_delete(self, thread: discord.Thread) -> None:
        if self.mine(thread.guild):
            await self.send("threads", self.entry(f"{ui.e('cross')} Thread deleted", RED, [
                f"**Thread:** `{thread.name}`", f"**In:** {thread.parent.mention if thread.parent else '?'}"]))

    @commands.Cog.listener()
    async def on_thread_update(self, before: discord.Thread, after: discord.Thread) -> None:
        if not self.mine(after.guild):
            return
        changes = []
        if before.name != after.name:
            changes.append(f"**Name:** `{before.name}` → `{after.name}`")
        if before.archived != after.archived:
            changes.append("**Archived**" if after.archived else "**Re-opened**")
        if before.locked != after.locked:
            changes.append("**Locked**" if after.locked else "**Unlocked**")
        if changes:
            await self.send("threads", self.entry(f"{ui.e('rules')} Thread updated", AMBER, [f"**Thread:** {after.mention}", *changes]))

    # ---------------------------------------------------------------- webhooks, bots, apps, AutoMod
    @commands.Cog.listener()
    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry) -> None:
        if not self.mine(entry.guild):
            return
        A = discord.AuditLogAction
        names = {A.webhook_create: ("Webhook created", GREEN), A.webhook_delete: ("Webhook deleted", RED),
                 A.webhook_update: ("Webhook edited", AMBER), A.bot_add: ("Bot added", AMBER),
                 A.integration_create: ("App / integration added", AMBER), A.integration_delete: ("App / integration removed", RED),
                 A.sticker_create: ("Sticker added", GREEN), A.sticker_delete: ("Sticker removed", RED),
                 A.member_prune: ("Members pruned", RED), A.guild_update: (None, 0)}
        if entry.action not in names or names[entry.action][0] is None:
            return
        title, colour = names[entry.action]
        kind = "server" if entry.action in (A.sticker_create, A.sticker_delete, A.member_prune) else "integrations"
        target = entry.target
        tname = getattr(target, "name", None) or getattr(target, "mention", None) or str(target or "")
        extra = ""
        if entry.action == A.member_prune and entry.extra:
            extra = f"**Removed:** {getattr(entry.extra, 'members_removed', '?')} members inactive for {getattr(entry.extra, 'delete_member_days', '?')} days"
        ch = getattr(getattr(entry, "after", None), "channel", None)
        await self.send(kind, self.entry(f"{ui.e('warning')} {title}", colour, [
            f"**What:** `{tname}`" if tname else "", f"**Channel:** {ch.mention}" if ch else "",
            f"**By:** {who(entry.user)}" if entry.user else "", extra, f"**Reason:** {entry.reason}" if entry.reason else ""]))

    @commands.Cog.listener()
    async def on_automod_action(self, execution: discord.AutoModAction) -> None:
        if not self.mine(execution.guild):
            return
        await self.send("integrations", self.entry(f"{ui.e('shield')} Discord AutoMod", AMBER, [
            f"**Member:** <@{execution.user_id}> · `{execution.user_id}`",
            f"**Channel:** <#{execution.channel_id}>" if execution.channel_id else "",
            f"**Action:** {execution.action.type.name.replace('_', ' ')}",
            f"**Matched:** `{execution.matched_keyword or execution.matched_content or '?'}`",
            f"**Message:**\n{ui.quote(cut(execution.content, 500))}" if execution.content else ""]))

    # ---------------------------------------------------------------- voice
    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState) -> None:
        if not self.mine(member.guild) or member.bot:
            return
        if before.channel != after.channel:
            if before.channel is None:
                title, color, line = f"{ui.e('online')} Joined voice", GREEN, f"**Channel:** {after.channel.mention}"
            elif after.channel is None:
                title, color, line = f"{ui.e('offline')} Left voice", RED, f"**Channel:** {before.channel.mention}"
            else:
                title, color, line = f"{ui.e('idle')} Moved voice", AMBER, f"**From:** {before.channel.mention} → **To:** {after.channel.mention}"
            await self.send("voice", self.entry(title, color, [f"**Member:** {who(member)}", line]))
        elif before.mute != after.mute or before.deaf != after.deaf:
            await self.send("voice", self.entry(f"{ui.e('radio')} Server voice state", AMBER, [
                f"**Member:** {who(member)}", f"**Server muted:** {after.mute} · **Server deafened:** {after.deaf}"]))


async def setup(bot: CSRPBot):
    await bot.add_cog(ServerLogs(bot))
