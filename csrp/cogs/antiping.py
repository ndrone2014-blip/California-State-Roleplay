"""Anti-ping: pinging a protected person (the owner by default) gives a warning; the 3rd warning is a 2-minute timeout.

Reply-pings count too. The warning is a reply with an animation showing how to turn the reply "@ ON" toggle off,
and it deletes itself after a few seconds. (Discord only allows "only you can see this" messages for slash commands
and buttons, so a self-deleting reply is the closest a bot can get for a normal message.)
"""
from __future__ import annotations

import datetime
import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, management_only
from ..settings import ASSETS, cfg, settings


class AntiPing(commands.Cog):
    antiping = app_commands.Group(name="antiping", description="Stop people pinging the owner / protected staff", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot

    # ---------------------------------------------------------------- settings
    async def protected_ids(self, guild: discord.Guild) -> set[int]:
        ids = {int(i) for i in await self.bot.db.get("antiping:protected", [])}
        if cfg("antiping", "protect_owner", default=True) and guild.owner_id:
            ids.add(guild.owner_id)
        ids |= {int(i) for i in cfg("antiping", "protected_user_ids", default=[]) if str(i).isdigit()}
        return ids

    async def protected_roles(self) -> set[int]:
        return {int(i) for i in await self.bot.db.get("antiping:protected_roles", [])}

    async def bypass_roles(self) -> set[int]:
        return {int(i) for i in await self.bot.db.get("antiping:bypass", [])}

    @staticmethod
    def limit() -> int:
        return int(cfg("antiping", "warnings_before_timeout", default=3))

    @staticmethod
    def timeout_minutes() -> int:
        return int(cfg("antiping", "timeout_minutes", default=2))

    # ---------------------------------------------------------------- listener
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if (message.author.bot or not message.guild or not isinstance(message.author, discord.Member)
                or not cfg("antiping", "enabled", default=True)):
            return
        author = message.author
        if cfg("antiping", "admins_bypass", default=True) and (
                author.guild_permissions.administrator or author.id in settings.owner_ids or author.id == message.guild.owner_id):
            return
        author_roles = {r.id for r in author.roles}
        if author_roles & await self.bypass_roles():
            return
        protected = await self.protected_ids(message.guild)
        proles = await self.protected_roles()
        # people who are protected themselves (e.g. Management) can ping each other
        if cfg("antiping", "protected_can_ping_each_other", default=True) and (author.id in protected or author_roles & proles):
            return
        hit: Optional[discord.Member] = None
        hit_role: Optional[discord.Role] = None
        for m in message.mentions:
            if m.id == author.id or m.bot:
                continue
            # mentions are sometimes plain users (not cached as members): look the member up so their roles count
            member = m if isinstance(m, discord.Member) else message.guild.get_member(m.id)
            if member is None:
                try:
                    member = await message.guild.fetch_member(m.id)
                except discord.HTTPException:
                    member = None
            if m.id in protected or (member is not None and {r.id for r in member.roles} & proles):
                hit = member or m
                break
        if hit is None:
            # pinging the protected role itself (e.g. @Management) counts too
            hit_role = next((r for r in message.role_mentions if r.id in proles), None)
            if hit_role is None:
                return
        target_name = hit.display_name if hit is not None else hit_role.name
        target_mention = hit.mention if hit is not None else hit_role.mention
        key = f"antiping:warn:{author.id}"
        data = await self.bot.db.get(key, {"count": 0, "at": 0})
        reset_h = float(cfg("antiping", "reset_hours", default=24))
        if time.time() - data.get("at", 0) > reset_h * 3600:
            data = {"count": 0, "at": 0}
        data["count"] += 1
        data["at"] = time.time()
        lim = self.limit()
        timed_out = data["count"] >= lim
        if timed_out:
            data["count"] = 0
        await self.bot.db.set(key, data)

        if timed_out:
            mins = self.timeout_minutes()
            try:
                await author.timeout(datetime.timedelta(minutes=mins), reason=f"Anti-ping: pinged {target_name} {lim} times")
                title = f"{ui.e('noping')} Timed out for {mins} minute{'s' if mins != 1 else ''}"
                body = f"{author.mention}, you pinged **{target_name}** {lim} times. Please don't ping them."
            except discord.Forbidden:
                title, body = f"{ui.e('noping')} Please stop pinging", f"{author.mention}, that was warning {lim}/{lim}."
        else:
            title = f"{ui.e('noping')} Please don't ping {target_name}"
            body = (f"{author.mention}, this is warning **{data['count']}/{lim}**. "
                    f"At {lim} warnings you'll be timed out for {self.timeout_minutes()} minutes.")
        p = ui.Panel(None, footer=False, accent_color=0xED4245)
        p.text(f"### {title}\n{body}")
        if message.reference is not None and message.type == discord.MessageType.reply:
            p.text("-# Replying? Turn the **@ ON** toggle **off** before you send, like this:")
        else:
            p.text("-# Need help? Open a ticket instead of pinging. If you reply, turn the **@ ON** toggle off:")
        gif = ASSETS / "antiping.gif"
        if gif.exists():
            p.image(discord.File(gif, filename="antiping.gif"))
        view, files = p.build()
        try:
            await message.reply(view=view, files=files, mention_author=True,
                                delete_after=float(cfg("antiping", "delete_after_seconds", default=5)))
        except discord.HTTPException:
            pass
        logs = self.bot.get_cog("ServerLogs")
        if logs:
            await logs.send("moderation", ui.card(f"{ui.e('noping')} Anti-ping", ok=False, lines=[
                f"**Member:** {author.mention} (`{author.id}`)", f"**Pinged:** {target_mention}",
                f"**Result:** {'timeout ' + str(self.timeout_minutes()) + ' min' if timed_out else 'warning ' + str(data['count']) + '/' + str(lim)}",
                f"**Message:** {message.jump_url}"]))

    # ---------------------------------------------------------------- commands
    @antiping.command(name="protect", description="Protect a member from pings")
    @management_only()
    async def protect(self, interaction: discord.Interaction, member: discord.Member):
        ids = set(await self.bot.db.get("antiping:protected", []))
        ids.add(member.id)
        await self.bot.db.set("antiping:protected", sorted(ids))
        await ui.respond_text(interaction, "Protected", f"Pinging {member.mention} now gives a warning.", ok=True)

    @antiping.command(name="unprotect", description="Stop protecting a member")
    @management_only()
    async def unprotect(self, interaction: discord.Interaction, member: discord.Member):
        ids = set(await self.bot.db.get("antiping:protected", []))
        ids.discard(member.id)
        await self.bot.db.set("antiping:protected", sorted(ids))
        await ui.respond_text(interaction, "Removed", f"{member.mention} is no longer protected.", ok=True)

    @antiping.command(name="protect-role", description="Protect everyone with a role (e.g. Management)")
    @management_only()
    async def protect_role(self, interaction: discord.Interaction, role: discord.Role, remove: bool = False):
        ids = set(await self.bot.db.get("antiping:protected_roles", []))
        (ids.discard if remove else ids.add)(role.id)
        await self.bot.db.set("antiping:protected_roles", sorted(ids))
        await ui.respond_text(interaction, "Updated", f"{role.mention} {'removed' if remove else 'protected'}.", ok=True)

    @antiping.command(name="bypass", description="Let a role ping protected members without warnings")
    @management_only()
    async def bypass(self, interaction: discord.Interaction, role: discord.Role, remove: bool = False):
        ids = set(await self.bot.db.get("antiping:bypass", []))
        (ids.discard if remove else ids.add)(role.id)
        await self.bot.db.set("antiping:bypass", sorted(ids))
        await ui.respond_text(interaction, "Bypass updated", f"{role.mention} {'can no longer' if remove else 'can now'} ping protected members.",
                              ok=True)

    @antiping.command(name="view", description="Show anti-ping settings")
    @management_only()
    async def view(self, interaction: discord.Interaction):
        g = interaction.guild
        prot = ", ".join(f"<@{i}>" for i in await self.protected_ids(g)) or "none"
        proles = ", ".join(f"<@&{i}>" for i in await self.protected_roles()) or "none"
        byp = ", ".join(f"<@&{i}>" for i in await self.bypass_roles()) or "none (admins always bypass)"
        await ui.respond(interaction, ui.card(f"{ui.e('noping')} Anti-ping", lines=[
            f"**Enabled:** {'yes' if cfg('antiping', 'enabled', default=True) else 'no'}",
            f"**Protected members:** {prot}", f"**Protected roles:** {proles}", f"**Bypass roles:** {byp}",
            f"**Rule:** {self.limit()} warnings → {self.timeout_minutes()} min timeout (resets after "
            f"{cfg('antiping', 'reset_hours', default=24)}h)",
            f"**Warning deletes after:** {cfg('antiping', 'delete_after_seconds', default=5)}s"]))

    @antiping.command(name="check", description="Would pinging this member give a warning? (and does this pinger bypass?)")
    @management_only()
    async def check(self, interaction: discord.Interaction, target: discord.Member, pinger: Optional[discord.Member] = None):
        g = interaction.guild
        protected, proles, byp = await self.protected_ids(g), await self.protected_roles(), await self.bypass_roles()
        why = []
        if target.id in protected:
            why.append("they are a protected member" + (" (server owner)" if target.id == g.owner_id else ""))
        roles = [r.mention for r in target.roles if r.id in proles]
        if roles:
            why.append("they have protected role " + ", ".join(roles))
        lines = [f"**{target.mention} protected:** {'yes — ' + '; '.join(why) if why else 'no'}"]
        if pinger:
            reasons = []
            if pinger.guild_permissions.administrator or pinger.id in settings.owner_ids or pinger.id == g.owner_id:
                reasons.append("is an admin / owner (admins always bypass)")
            if {r.id for r in pinger.roles} & byp:
                reasons.append("has a bypass role")
            if pinger.id in protected or {r.id for r in pinger.roles} & proles:
                reasons.append("is protected too (protected people can ping each other)")
            lines.append(f"**{pinger.mention} bypasses:** {'yes — ' + '; '.join(reasons) if reasons else 'no, they would get a warning'}")
        lines.append("-# Test with an account that has no admin, staff or protected roles.")
        await ui.respond_text(interaction, "Anti-ping check", "\n".join(lines))

    @antiping.command(name="reset", description="Clear a member's anti-ping warnings")
    @management_only()
    async def reset(self, interaction: discord.Interaction, member: discord.Member):
        await self.bot.db.delete(f"antiping:warn:{member.id}")
        await ui.respond_text(interaction, "Warnings cleared", member.mention, ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(AntiPing(bot))
