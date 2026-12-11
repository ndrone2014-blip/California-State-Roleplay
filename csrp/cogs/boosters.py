"""Booster perks panel: what boosting gives you in game and in Discord, with a private "Claim / check my perks" button."""
from __future__ import annotations

import discord
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg

DEFAULT_PERKS = [
    {"emoji": "csrp:swat", "name": "SWAT access", "text": "Use the SWAT team and SWAT vehicles in game (training still required)."},
    {"emoji": "csrp:speed", "name": "Fast cars", "text": "Drive the high-performance and supercar civilian vehicles."},
    {"emoji": "csrp:target", "name": "Big guns", "text": "Carry the rifles and heavier weapons that are locked for normal civilians."},
    {"emoji": "csrp:car", "name": "Custom liveries & plates", "text": "Run a custom livery and a personalised licence plate."},
    {"emoji": "csrp:queue", "name": "Priority queue", "text": "Skip ahead in the server queue when the server is full."},
    {"emoji": "csrp:crown", "name": "Booster role & colour", "text": "A pink Booster role, shown above members in the list."},
    {"emoji": "csrp:megaphone", "name": "Image & embed perms", "text": "Post images, GIFs and links in general chat."},
    {"emoji": "csrp:gift", "name": "Booster giveaways", "text": "Entry into booster-only giveaways and double entries in events."},
]


def perks() -> list[dict]:
    return cfg("boosters", "perks", default=DEFAULT_PERKS) or DEFAULT_PERKS


class Boosters(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("boost", self.on_component)
        bot.register_panel("boosters", "boosters", self.panel, "Booster perks")

    async def panel(self) -> ui.Panel:
        g = self.bot.guild
        p = ui.Panel("boosters", accent_color=0xF47FFF)
        p.title(f"{ui.e('boost')} Booster Perks", 2)
        p.quote(cfg("boosters", "intro", default=(
            f"Boosting **{ui.brand()}** keeps the server running and unlocks better perks for everyone, "
            "from a custom vanity link to more emoji slots and higher quality streams. As a thank you, every booster "
            "gets the perks below for as long as they keep boosting.")))
        p.text(f"### {ui.e('game')} In-Game Perks\n" + "\n".join(
            f"{ui.emo(x.get('emoji')) or ui.e('star')} **{x.get('name')}** — {x.get('text', '')}" for x in perks()))
        if g:
            p.sep()
            p.text(f"### {ui.e('chart_up')} Server Boost Status\n"
                   f"**Boosts:** {g.premium_subscription_count} · **Level:** {g.premium_tier} · "
                   f"**Boosters:** {len(g.premium_subscribers)}\n"
                   + (f"{ui.progress_bar(g.premium_subscription_count, (2, 7, 14, 14)[min(g.premium_tier, 3)])} "
                      f"next level at {(2, 7, 14, 14)[min(g.premium_tier, 3)]} boosts" if g.premium_tier < 3 else "**Max level reached!**"))
        p.sep()
        p.text(f"### {ui.e('info')} How to claim\n"
               "**1.** Boost the server (Server name → **Server Boost**).\n"
               "**2.** Press **Check my perks** below — the booster role is added automatically.\n"
               "**3.** In game, perks are active once a staff member sees your Booster role. Open a ticket if something is missing.")
        p.buttons(ui.button("Check my perks", ui.cid("boost", "check"), style=discord.ButtonStyle.primary, emoji="csrp:boost"),
                  ui.button("Boosters list", ui.cid("boost", "list"), emoji="csrp:members"))
        p.text("-# Perks end when your boost ends. Abusing a perk (for example SWAT gear outside of roleplay) removes it.")
        return p

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        member = interaction.user
        if not isinstance(member, discord.Member):
            return
        if action == "list":
            subs = member.guild.premium_subscribers
            lines = [f"{ui.e('boost')} {m.mention} — since <t:{int(m.premium_since.timestamp())}:D>" for m in subs[:40] if m.premium_since]
            return await ui.respond_text(interaction, f"Boosters — {len(subs)}", "\n".join(lines) or "No boosters yet. Be the first!")
        if member.premium_since is None:
            return await ui.respond_text(interaction, "You're not boosting yet",
                                         "Boost the server, then press this button again to unlock your perks.", ok=False)
        extra = await self.bot.role("booster_perks")
        note = ""
        if extra and extra not in member.roles:
            try:
                await member.add_roles(extra, reason="Booster perks")
                note = f"\nAdded {extra.mention}."
            except discord.Forbidden:
                note = "\nI couldn't add the booster perks role — tell a staff member."
        await ui.respond_text(interaction, f"{ui.e('boost')} Perks active",
                              f"Thank you for boosting since <t:{int(member.premium_since.timestamp())}:D>! "
                              f"All booster perks are unlocked for you.{note}", ok=True)

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        """Thank new boosters and remove the perks role when a boost ends."""
        if self.bot.guild is None or after.guild.id != self.bot.guild.id:
            return
        extra = await self.bot.role("booster_perks")
        if before.premium_since is None and after.premium_since is not None:
            if extra:
                try:
                    await after.add_roles(extra, reason="Started boosting")
                except discord.Forbidden:
                    pass
            channel = await self.bot.channel("boosters")
            if channel is not None and cfg("boosters", "thank_you", default=True):
                p = ui.Panel("boosters", accent_color=0xF47FFF)
                p.thumb_section(f"### {ui.e('boost')} Thank you for boosting!\n{after.mention} just boosted **{ui.brand()}**! "
                                f"We now have **{after.guild.premium_subscription_count}** boosts.\n"
                                "Your booster perks are unlocked — check them out below.", after.display_avatar.url)
                p.buttons(ui.button("Check my perks", ui.cid("boost", "check"), emoji="csrp:boost"))
                view, files = p.build()
                try:
                    await channel.send(view=view, files=files, allowed_mentions=discord.AllowedMentions(users=True))
                except discord.HTTPException:
                    pass
        elif before.premium_since is not None and after.premium_since is None and extra and extra in after.roles:
            try:
                await after.remove_roles(extra, reason="Boost ended")
            except discord.Forbidden:
                pass


async def setup(bot: CSRPBot):
    await bot.add_cog(Boosters(bot))
