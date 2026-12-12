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
        bot.register_panel("dashboard", "dashboard", self.dashboard_panel, "Dashboard / welcome")

    async def information_panel(self) -> ui.Panel:
        p = ui.Panel("information")
        p.title(f"{ui.e('logo')} " + cfg("information", "title", default=f"Welcome to {ui.brand()}"))
        p.text(cfg("information", "intro", default="Tap a channel below to jump straight to it."))
        lines = []
        for link in cfg("information", "links", default=[]):
            cid = link.get("channel_id") or await self.bot.channel_id(link.get("key", ""))
            if cid:
                lines.append(f"{ui.emo(link.get('emoji')) or ui.e('pin')} <#{cid}>: {link.get('text', '')}")
        if lines:
            p.text("\n".join(lines))
        p.sep()
        selfroles = await self.bot.db.get("selfroles", [])
        if selfroles:
            p.title(f"{ui.e('bell')} Self Roles")
            p.text(cfg("information", "self_roles_text", default="Pick roles to be notified about updates and events."))
            options = [ui.option(s["label"], str(s["role_id"]), s.get("emoji"), s.get("description")) for s in selfroles]
            p.select(discord.ui.Select(custom_id=ui.cid("info", "selfroles"), placeholder="Self-Roles", min_values=0,
                                       max_values=len(options), options=options))
            p.sep()
        p.buttons(
            ui.button("Regulations", ui.cid("info", "regulations"), emoji="csrp:rules"),
            ui.button("Other servers", ui.cid("info", "servers"), emoji="csrp:link") if cfg("other_servers", default=[]) else None,
            ui.link_button("WL group", cfg("information", "whitelist_group_url", default=""), emoji="csrp:link"),
        )
        return p

    async def dashboard_panel(self) -> ui.Panel:
        g = self.bot.guild
        p = ui.Panel("dashboard")
        p.title(f"{ui.e('logo')} Welcome to {ui.brand()}", 2)
        p.text(cfg("dashboard", "text", default=f"Welcome to **{ui.brand()}**!").strip())
        story = str(cfg("dashboard", "story", default="")).strip()
        if story:
            p.sep()
            p.text(f"### {ui.e('palm')} {cfg('dashboard', 'story_title', default='Why we made this server')}")
            p.quote(story)
        offers = cfg("dashboard", "offers", default=[])
        if offers:
            p.sep()
            p.text(f"### {ui.e('star')} What we offer\n" + "\n".join(
                f"{ui.emo(o.get('emoji')) or ui.e('check')} **{o.get('name', '')}** — {o.get('text', '')}" for o in offers))
        p.sep()
        stats = [f"{ui.e('game')} **Server code:** `{cfg('erlc', 'join_code', default='CALRPX')}`"]
        if g:
            stats.append(f"{ui.e('members')} **Members:** {g.member_count:,}")
            if g.premium_subscription_count:
                stats.append(f"{ui.e('boost')} **Boosts:** {g.premium_subscription_count} (level {g.premium_tier})")
            stats.append(f"{ui.e('calendar')} **Founded:** <t:{int(g.created_at.timestamp())}:D>")
        snap = self.bot.erlc_snap
        if snap is not None:
            players = snap.current_players or len(snap.players)
            stats.append(f"{ui.e('live') if players else ui.e('offair')} **In game now:** {players} players")
        p.text(f"### {ui.e('info')} Server Information\n" + "\n".join(stats))
        links = []
        for key, label in (("regulations", "Regulations"), ("sessions", "Sessions"), ("departments", "Departments"),
                           ("applications", "Applications"), ("assistance", "Support")):
            cid = await self.bot.channel_id(key)
            if cid:
                links.append(f"<#{cid}> {label}")
        if links:
            p.text("**Quick links:** " + " · ".join(links))
        p.buttons(
            ui.button("Regulations", ui.cid("info", "regulations"), emoji="csrp:rules"),
            ui.link_button("In Game Map", cfg("information", "in_game_map_url", default=""), emoji="csrp:pin"),
            ui.link_button("Quick-Join", ui.quick_join_url(), emoji="csrp:game"),
            ui.button("Staff Team", ui.cid("info", "staff"), emoji="csrp:staff"),
            ui.button("Server Tour", ui.cid("tour", "start"), emoji="csrp:info"),
        )
        foot = cfg("dashboard", "footer", default="")
        if foot:
            p.text(f"-# {foot}")
        return p

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "regulations":
            regs = self.bot.get_cog("Regulations")
            if regs:
                await regs.show_chooser(interaction)
        elif action == "servers":
            lines = [f"**{s.get('name')}**" + (f" — {s['invite']}" if s.get("invite") else "") for s in cfg("other_servers", default=[])]
            await ui.respond_text(interaction, "Our other servers", "\n".join(lines) or "None yet.")
        elif action == "staff":
            staff = self.bot.get_cog("Staff")
            if staff and hasattr(staff, "team_panel"):
                return await ui.respond(interaction, await staff.team_panel())
            await ui.respond_text(interaction, "Staff team", "Ask in a ticket.")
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
