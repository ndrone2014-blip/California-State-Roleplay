"""Marketplace panel: Pricing and TOS buttons, Purchase opens a ticket."""
from __future__ import annotations

import discord
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg


class Marketplace(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("market", self.on_component)
        bot.register_panel("marketplace", "marketplace", self.panel, "Marketplace")

    async def panel(self) -> ui.Panel:
        p = ui.Panel("marketplace")
        p.quote(cfg("marketplace", "intro", default="Welcome to the marketplace."))
        p.sep()
        p.buttons(ui.button("Pricing", ui.cid("market", "pricing"), emoji="csrp:money"),
                  ui.button("TOS", ui.cid("market", "tos"), emoji="csrp:rules"),
                  ui.button("Purchase", ui.cid("market", "buy"), style=discord.ButtonStyle.success, emoji="csrp:ticket"))
        return p

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "pricing":
            await ui.respond(interaction, ui.card(f"{ui.e('money')} Pricing", cfg("marketplace", "pricing", default="Ask staff for prices."),
                                                  banner="marketplace"))
        elif action == "tos":
            await ui.respond(interaction, ui.card(f"{ui.e('rules')} Terms of Service", cfg("marketplace", "tos", default="All sales are final.")))
        elif action == "buy":
            tickets = self.bot.get_cog("Tickets")
            key = cfg("marketplace", "purchase_ticket", default="general")
            if tickets is None:
                return await ui.respond_text(interaction, "Unavailable", "Tickets are not enabled.", ok=False)
            from .tickets import ReasonModal
            await interaction.response.send_modal(ReasonModal(tickets, key))


async def setup(bot: CSRPBot):
    await bot.add_cog(Marketplace(bot))
