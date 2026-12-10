"""Information panel (channel links, self-roles, regulations) and Dashboard panel."""
from __future__ import annotations

import discord
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg


class Information(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("info", self.on_component)
        bot.register_panel("information", "information", self.information_panel, "Information & self roles")
        bot.register_panel("dashboard", "information", self.dashboard_panel, "Dashboard / welcome")

    async def information_panel(self) -> ui.Panel:
        p = ui.Panel("information")
        p.title(cfg("information", "title", default=f"Welcome to {ui.brand()}"))
        p.text(cfg("information", "intro", default="Tap a channel below to jump straight to it."))
        lines = []
        for link in cfg("information", "links", default=[]):
            cid = link.get("channel_id") or await self.bot.channel_id(link.get("key", ""))
            if cid:
                lines.append(f"• <#{cid}>: {link.get('text', '')}")
        if lines:
            p.text("\n".join(lines))
        p.sep()
        selfroles = await self.bot.db.get("selfroles", [])
        if selfroles:
            p.title("Self Roles")
            p.text(cfg("information", "self_roles_text", default="Pick roles to be notified about updates and events."))
            options = [discord.SelectOption(label=s["label"], value=str(s["role_id"]), emoji=s.get("emoji") or None,
                                            description=s.get("description") or None) for s in selfroles]
            p.select(discord.ui.Select(custom_id=ui.cid("info", "selfroles"), placeholder="Self-Roles", min_values=0,
                                       max_values=len(options), options=options))
            p.sep()
        p.buttons(
            ui.button("Regulations", ui.cid("info", "regulations"), emoji="📜"),
            ui.button("Other servers", ui.cid("info", "servers"), emoji="🌐") if cfg("other_servers", default=[]) else None,
            ui.link_button("WL group", cfg("information", "whitelist_group_url", default=""), emoji="🔗"),
        )
        return p

    async def dashboard_panel(self) -> ui.Panel:
        p = ui.Panel("dashboard")
        p.text(cfg("dashboard", "text", default=f"Welcome to **{ui.brand()}**!"))
        p.buttons(
            ui.button("Regulations", ui.cid("info", "regulations"), emoji="📜"),
            ui.link_button("In Game Map", cfg("information", "in_game_map_url", default=""), emoji="🗺️"),
            ui.link_button("Quick-Join", cfg("erlc", "quick_join_url", default=""), emoji="🎮"),
        )
        return p

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "regulations":
            p = ui.Panel("regulations", footer=False)
            for i, sec in enumerate(cfg("regulations", default=[])):
                if i:
                    p.sep()
                p.title(sec.get("title", "Regulations"), 3)
                p.text(sec.get("text", ""))
            await ui.respond(interaction, p)
        elif action == "servers":
            lines = [f"**{s.get('name')}**" + (f" — {s['invite']}" if s.get("invite") else "") for s in cfg("other_servers", default=[])]
            await ui.respond_text(interaction, "Our other servers", "\n".join(lines) or "None yet.")
        elif action == "selfroles":
            await self.apply_selfroles(interaction)

    async def apply_selfroles(self, interaction: discord.Interaction) -> None:
        member = interaction.user
        if not isinstance(member, discord.Member):
            return
        chosen = {int(v) for v in (interaction.data or {}).get("values", [])}
        offered = {int(s["role_id"]) for s in await self.bot.db.get("selfroles", [])}
        add = [r for r in (member.guild.get_role(i) for i in chosen & offered) if r and r not in member.roles]
        remove = [r for r in (member.guild.get_role(i) for i in offered - chosen) if r and r in member.roles]
        try:
            if add:
                await member.add_roles(*add, reason="Self roles")
            if remove:
                await member.remove_roles(*remove, reason="Self roles")
        except discord.Forbidden:
            return await ui.respond_text(interaction, "Couldn't update roles",
                                         "My role must be above the self roles in Server Settings → Roles.", ok=False)
        lines = [f"➕ {r.mention}" for r in add] + [f"➖ {r.mention}" for r in remove]
        await ui.respond_text(interaction, "Self roles updated", "\n".join(lines) or "No changes.", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Information(bot))
