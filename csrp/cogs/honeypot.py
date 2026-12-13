"""Honeypot: a trap channel that real members are told never to type in. Spam bots and hacked accounts post in
every channel, so anything sent there gets the sender removed automatically (soft-ban by default: banned and
unbanned straight away, which deletes their recent spam everywhere but lets a real person rejoin).

/setup honeypot creates the channel and posts the warning panel (or use /setup channel honeypot + /panel send honeypot).
"""
from __future__ import annotations

import datetime
import time

import discord
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg

ACTIONS = {"softban": "soft-banned (spam deleted, can rejoin)", "ban": "banned", "kick": "kicked", "timeout": "timed out"}


class Honeypot(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.register_panel("honeypot", "honeypot", self.panel, "Honeypot warning (trap channel)")

    async def panel(self) -> ui.Panel:
        action = str(cfg("honeypot", "action", default="softban"))
        p = ui.Panel("honeypot", accent_color=0xF5AA1E)
        p.title(f"{ui.e('honeypot')} Do NOT type here", 2)
        p.quote("This channel is a **trap for spam bots and hacked accounts**. They post in every channel they can see, "
                "so anything sent here is treated as spam.")
        p.text(f"### {ui.e('notype')} What happens\n"
               f"Any message here is deleted and the sender is **{ACTIONS.get(action, action)} automatically** — "
               "no warning, no exceptions.\n"
               f"### {ui.e('bee')} Why it's here\n"
               "Hacked Discord accounts spread scam links (fake Nitro, \"free Robux\", crypto). This catches them before "
               "they reach anyone, and cleans up what they already sent.")
        p.text("-# Please just ignore this channel. If you were removed by mistake, your account may be hacked: "
               "change your password, turn on 2FA, then rejoin.")
        return p

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None or not isinstance(message.author, discord.Member):
            return
        if not cfg("honeypot", "enabled", default=True) or message.channel.id != await self.bot.channel_id("honeypot"):
            return
        member = message.author
        if member.guild_permissions.administrator or member.id == message.guild.owner_id or await self.bot.is_staff(member):
            return            # staff can post (e.g. to test) without getting caught
        content = message.content[:500]
        try:
            await message.delete()
        except discord.HTTPException:
            pass
        action = str(cfg("honeypot", "action", default="softban"))
        invite = cfg("moderation", "rejoin_invite", default="")
        dm = ui.card(f"{ui.e('honeypot')} You were removed from {ui.brand()}", banner="honeypot_hit", footer=True, ok=False)
        dm.text("You sent a message in our **honeypot** channel, a trap for spam bots and hacked accounts.\n"
                "If that wasn't you, **your account is probably hacked**: change your password, turn on two-factor "
                "authentication and log out of all devices."
                + (f"\nAfter that you can rejoin: {invite}" if invite and action in ("softban", "kick") else ""))
        try:
            view, files = dm.build(timeout=None)
            await member.send(view=view, files=files)
            dmed = True
        except discord.HTTPException:
            dmed = False
        done = ACTIONS.get(action, action)
        try:
            if action == "ban":
                await member.ban(reason="Honeypot: posted in the trap channel", delete_message_seconds=86400)
            elif action == "kick":
                await member.kick(reason="Honeypot: posted in the trap channel")
            elif action == "timeout":
                await member.timeout(datetime.timedelta(hours=float(cfg("honeypot", "timeout_hours", default=24))),
                                     reason="Honeypot: posted in the trap channel")
            else:   # softban: deletes their messages from the last day everywhere, then lets them rejoin
                await member.ban(reason="Honeypot soft-ban: posted in the trap channel", delete_message_seconds=86400)
                await message.guild.unban(member, reason="Honeypot soft-ban (unban)")
        except discord.Forbidden:
            done = "NOT removed — I'm missing Ban / Kick / Timeout permission or my role is too low"
        await self.bot.db.execute("INSERT INTO mod_cases(user_id, mod_id, action, reason, at) VALUES(?,?,?,?,?)",
                                  (member.id, self.bot.user.id if self.bot.user else 0, f"honeypot-{action}",
                                   "Posted in the honeypot channel", time.time()))
        count = int(await self.bot.db.get("honeypot:caught", 0) or 0) + 1
        await self.bot.db.set("honeypot:caught", count)
        ch = (await self.bot.channel("security") or await self.bot.channel("mod_logs") or await self.bot.channel("log_moderation")
              or await self.bot.channel("bot_logs"))
        if ch:
            p = ui.Panel("honeypot_hit", accent_color=0xF5AA1E)
            p.thumb_section(f"### {ui.e('honeypot')} Honeypot triggered\n**Member:** {member.mention} · `{member}` · `{member.id}`\n"
                            f"**Result:** {done}\n**Account age:** <t:{int(member.created_at.timestamp())}:R>\n"
                            f"**DM sent:** {'yes' if dmed else 'no'} · **Caught so far:** {count}", member.display_avatar.url)
            if content:
                p.quote(f"**Message:** {discord.utils.escape_mentions(content)}")
            view, files = p.build()
            try:
                await ch.send(view=view, files=files, allowed_mentions=discord.AllowedMentions.none())
            except discord.HTTPException:
                pass


async def setup(bot: CSRPBot):
    await bot.add_cog(Honeypot(bot))
