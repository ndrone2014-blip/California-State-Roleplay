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
        if author.guild_permissions.administrator or author.id in settings.owner_ids:
            return
        if {r.id for r in author.roles} & await self.bypass_roles():
            return
        protected = await self.protected_ids(message.guild)
        proles = await self.protected_roles()
        hit: Optional[discord.Member] = None
        for m in message.mentions:
            if not isinstance(m, discord.Member) or m.id == author.id:
                continue
            if m.id in protected or ({r.id for r in m.roles} & proles):
                hit = m
                break
        if hit is None:
            return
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
                await author.timeout(datetime.timedelta(minutes=mins), reason=f"Anti-ping: pinged {hit} {lim} times")
                title = f"{ui.e('noping')} Timed out for {mins} minute{'s' if mins != 1 else ''}"
                body = f"{author.mention}, you pinged **{hit.display_name}** {lim} times. Please don't ping them."
            except discord.Forbidden:
                title, body = f"{ui.e('noping')} Please stop pinging", f"{author.mention}, that was warning {lim}/{lim}."
        else:
            title = f"{ui.e('noping')} Please don't ping {hit.display_name}"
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
                f"**Member:** {author.mention} (`{author.id}`)", f"**Pinged:** {hit.mention}",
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

    @antiping.command(name="reset", description="Clear a member's anti-ping warnings")
    @management_only()
    async def reset(self, interaction: discord.Interaction, member: discord.Member):
        await self.bot.db.delete(f"antiping:warn:{member.id}")
        await ui.respond_text(interaction, "Warnings cleared", member.mention, ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(AntiPing(bot))
