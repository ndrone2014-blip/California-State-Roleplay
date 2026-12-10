"""Departments panel: professional department profiles (overview, divisions, chain of command, requirements) that
open privately, each with an Apply button that starts its DM application."""
from __future__ import annotations

import discord
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg


def departments() -> dict[str, dict]:
    return {d["key"]: d for d in cfg("departments", default=[]) if d.get("key")}


class Departments(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("dept", self.on_component)
        bot.register_panel("departments", "departments", self.panel, "Departments")

    def _select(self, placeholder: str = "Select a department") -> discord.ui.Select:
        opts = [ui.option(f"{d['short']} — {d['name']}", k, d.get("emoji"), d.get("motto")) for k, d in departments().items()][:25]
        return discord.ui.Select(custom_id=ui.cid("dept", "open"), placeholder=placeholder, options=opts)

    async def panel(self) -> ui.Panel:
        p = ui.Panel("departments")
        p.title(f"{ui.e('logo')} {cfg('departments_panel', 'title', default='Departments')}")
        p.quote(cfg("departments_panel", "intro", default="Pick a department below to learn more and apply."))
        p.text("\n".join(f"{ui.emo(d.get('emoji')) or ui.e('dot')} **{d['short']}** · {d['name']}\n-# {d.get('motto', '')}"
                         for d in departments().values()))
        p.sep()
        if departments():
            p.select(self._select())
        return p

    def profile(self, key: str) -> ui.Panel:
        d = departments()[key]
        p = ui.Panel("departments")
        p.title(f"{ui.emo(d.get('emoji')) or ''} {d['name']} ({d['short']})".strip())
        if d.get("motto"):
            p.text(f"*“{d['motto']}”*")
        p.quote(d.get("overview", "").strip())
        if d.get("divisions"):
            p.text(f"**{ui.e('shield')} Divisions**\n" + " · ".join(d["divisions"]))
        if d.get("ranks"):
            p.text(f"**{ui.e('crown')} Chain of command**\n" + "\n".join(f"`{n:>2}` {r}" for n, r in enumerate(d["ranks"], 1)))
        if d.get("requirements"):
            p.text(f"**{ui.e('check')} Requirements**\n" + "\n".join(f"{ui.e('dot')} {r}" for r in d["requirements"]))
        p.sep()
        app = d.get("application")
        p.buttons(ui.button(f"Apply for {d['short']}", ui.cid("app", "start", app), style=discord.ButtonStyle.success,
                            emoji=d.get("emoji")) if app else None)
        p.select(self._select("View another department"))
        return p

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        if args and args[0] == "open":
            key = ((interaction.data or {}).get("values") or [""])[0]
            if key not in departments():
                return await ui.respond_text(interaction, "Not found", "That department was removed.", ok=False)
            await ui.respond(interaction, self.profile(key))


async def setup(bot: CSRPBot):
    await bot.add_cog(Departments(bot))
