"""Regulations panel: pick ER:LC Rules, Discord Rules, Discord TOS… and the rules open privately (only you see them)."""
from __future__ import annotations

import discord
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg


def sections() -> dict[str, dict]:
    return {r.get("key") or f"s{i}": r for i, r in enumerate(cfg("regulations", default=[]))}


class Regulations(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("regs", self.on_component)
        bot.register_panel("regulations", "regulations", self.panel, "Regulations")

    def _select(self, placeholder: str = "Select a regulation") -> discord.ui.Select:
        opts = [ui.option(r.get("name", k), k, r.get("emoji"), r.get("description")) for k, r in sections().items()][:25]
        return discord.ui.Select(custom_id=ui.cid("regs", "open"), placeholder=placeholder, options=opts)

    async def panel(self) -> ui.Panel:
        p = ui.Panel("regulations")
        p.title(f"{ui.e('logo')} {cfg('regulations_panel', 'title', default='Server Regulations')}")
        p.quote(cfg("regulations_panel", "intro", default="Choose a category below."))
        p.text("**Categories:**\n" + "\n".join(
            f"{ui.emo(r.get('emoji')) or ui.e('dot')} `{r.get('name', k)}` - {r.get('description', '')}" for k, r in sections().items()))
        p.sep()
        if sections():
            p.select(self._select())
            p.buttons(*[ui.button(r.get("name", k)[:80], ui.cid("regs", "btn", k), emoji=r.get("emoji"))
                        for k, r in list(sections().items())[:5]])
        foot = cfg("regulations_panel", "footer", default="")
        if foot:
            p.text(f"-# {foot}")
        return p

    def section_panel(self, key: str) -> ui.Panel:
        r = sections()[key]
        p = ui.Panel("regulations")
        p.title(f"{ui.emo(r.get('emoji')) or ''} {r.get('name', key)}".strip())
        p.quote(r.get("text", ""))
        foot = cfg("regulations_panel", "footer", default="")
        if foot:
            p.text(f"-# {foot}")
        p.sep()
        p.select(self._select("View another category"))
        return p

    async def show_chooser(self, interaction: discord.Interaction) -> None:
        """Private copy of the panel (used by the Information panel's Regulations button)."""
        await ui.respond(interaction, await self.panel())

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "open":
            key = ((interaction.data or {}).get("values") or [""])[0]
        elif action == "btn" and len(args) > 1:
            key = args[1]
        else:
            return
        if key not in sections():
            return await ui.respond_text(interaction, "Not found", "That regulation was removed. Ask staff to re-post the panel.", ok=False)
        await ui.respond(interaction, self.section_panel(key))


async def setup(bot: CSRPBot):
    await bot.add_cog(Regulations(bot))
