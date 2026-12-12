"""Roleplay Information panel: a "Select a Resource" dropdown (10-codes & radio, department-wide regulations, dispatch
& CAD, unwhitelisted information, callsigns...). Each resource opens privately with Previous / Next pages."""
from __future__ import annotations

import discord
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg
from .regulations import pages


def resources() -> dict[str, dict]:
    return {r.get("key") or f"r{i}": r for i, r in enumerate(cfg("roleplay_info", default=[])) if r.get("text")}


class RoleplayInfo(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("rpinfo", self.on_component)
        bot.register_panel("roleplay_info", "roleplay_info", self.panel, "Roleplay information (10-codes, CAD, callsigns...)")

    def _select(self, placeholder: str = "Select a Resource") -> discord.ui.Select:
        opts = [ui.option(r.get("name", k), k, r.get("emoji"), r.get("description"))
                for k, r in list(resources().items())[:25]]
        return discord.ui.Select(custom_id=ui.cid("rpinfo", "open"), placeholder=placeholder, options=opts or
                                 [discord.SelectOption(label="Nothing here yet", value="none")])

    async def panel(self) -> ui.Panel:
        p = ui.Panel("rpinfo")
        p.title(f"{ui.e('logo')} Roleplay Information", 2)
        p.quote(str(cfg("roleplay_info_panel", "intro", default=(
            f"Welcome to **{ui.brand()}!** Here you can find important roleplay information, including **10-codes, radio "
            "codes, dispatch & CAD information, department-wide regulations, callsigns, unwhitelisted information and "
            "more.** Review these resources to understand our expectations and prepare for your next session."))).strip())
        p.select(self._select())
        return p

    def section(self, key: str, page: int = 0) -> ui.Panel:
        r = resources()[key]
        chunks = pages(r.get("text", ""))
        page = max(0, min(page, len(chunks) - 1))
        p = ui.Panel("rpinfo")
        p.title(f"{ui.emo(r.get('emoji')) or ''} {r.get('name', key)}".strip(), 2)
        if r.get("description"):
            p.text(f"-# {r['description']}")
        p.quote(chunks[page])
        if len(chunks) > 1:
            p.buttons(ui.button("Previous", ui.cid("rpinfo", "page", key, page - 1), emoji="csrp:up", disabled=page == 0),
                      ui.button(f"Page {page + 1}/{len(chunks)}", ui.cid("rpinfo", "noop", key), disabled=True),
                      ui.button("Next", ui.cid("rpinfo", "page", key, page + 1), emoji="csrp:down", disabled=page >= len(chunks) - 1))
        p.sep()
        p.select(self._select("View another resource"))
        return p

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        page = 0
        if action == "open":
            key = ((interaction.data or {}).get("values") or [""])[0]
        elif action == "page" and len(args) > 2:
            key, page = args[1], int(args[2]) if args[2].lstrip("-").isdigit() else 0
        else:
            return await interaction.response.defer()
        if key not in resources():
            return await ui.respond_text(interaction, "Not found", "That resource was removed. Ask staff to re-post the panel.", ok=False)
        panel = self.section(key, page)
        if action == "page":
            view, files = panel.build(timeout=600)
            return await interaction.response.edit_message(view=view, attachments=files)
        await ui.respond(interaction, panel)


async def setup(bot: CSRPBot):
    await bot.add_cog(RoleplayInfo(bot))
