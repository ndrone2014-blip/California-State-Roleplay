"""Regulations panel: pick ER:LC Rules, Discord Rules, Discord TOS… and the rules open privately (only you see them)."""
from __future__ import annotations

import discord
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg


PAGE_CHARS = 3300


def sections() -> dict[str, dict]:
    return {r.get("key") or f"s{i}": r for i, r in enumerate(cfg("regulations", default=[]))}


def pages(text: str, limit: int = PAGE_CHARS) -> list[str]:
    """Split long rules into pages at blank lines (then at line breaks) so nothing is cut mid-rule."""
    text = (text or "").strip()
    if len(text) <= limit:
        return [text]
    out, cur = [], ""
    for block in text.split("\n\n"):
        parts = [block] if len(block) <= limit else block.split("\n")
        for part in parts:
            sep = "\n\n" if part is block else "\n"
            if cur and len(cur) + len(sep) + len(part) > limit:
                out.append(cur)
                cur = part
            else:
                cur = f"{cur}{sep}{part}" if cur else part
    if cur:
        out.append(cur)
    return out


class Regulations(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("regs", self.on_component)
        bot.register_panel("regulations", "regulations", self.panel, "Regulations")
        bot.register_panel("staff_rules", "staff_rules", self.staff_rules_panel, "Staff rules (staff channel)")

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

    def section_panel(self, key: str, page: int = 0) -> ui.Panel:
        r = sections()[key]
        chunks = pages(r.get("text", ""))
        page = max(0, min(page, len(chunks) - 1))
        p = ui.Panel(r.get("banner") or "regulations")
        p.title(f"{ui.emo(r.get('emoji')) or ''} {r.get('name', key)}".strip())
        if r.get("updated"):
            p.text(f"-# Last updated: {r['updated']}")
        p.quote(chunks[page])
        if len(chunks) > 1:
            p.buttons(ui.button("Previous", ui.cid("regs", "page", key, page - 1), emoji="csrp:up", disabled=page == 0),
                      ui.button(f"Page {page + 1}/{len(chunks)}", ui.cid("regs", "noop", key), disabled=True),
                      ui.button("Next", ui.cid("regs", "page", key, page + 1), emoji="csrp:down", disabled=page >= len(chunks) - 1))
        foot = r.get("footer") or cfg("regulations_panel", "footer", default="")
        if foot:
            p.text(f"-# {foot}")
        p.sep()
        p.select(self._select("View another category"))
        return p

    async def staff_rules_panel(self) -> ui.Panel:
        key = cfg("regulations_panel", "staff_rules_key", default="staff")
        if key not in sections():
            p = ui.Panel("staff_rules")
            p.text("Add a `[[regulations]]` section with `key = \"staff\"` to config.toml.")
            return p
        r = sections()[key]
        p = ui.Panel("staff_rules")
        p.title(f"{ui.e('staff')} {r.get('name', 'Staff Rules')}", 2)
        p.quote(cfg("regulations_panel", "staff_intro", default=(
            "Every member of the staff team represents the server. These rules apply on top of the normal regulations, "
            "on duty and off duty. Breaking them leads to an infraction, demotion or removal from the team.")))
        p.text(f"**{len(pages(r.get('text', '')))} page(s).** Press the button to read them privately.")
        p.buttons(ui.button("Read the Staff Rules", ui.cid("regs", "btn", key), style=discord.ButtonStyle.primary, emoji="csrp:staff"))
        return p

    async def show_chooser(self, interaction: discord.Interaction) -> None:
        """Private copy of the panel (used by the Information panel's Regulations button)."""
        await ui.respond(interaction, await self.panel())

    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        page = 0
        if action == "open":
            key = ((interaction.data or {}).get("values") or [""])[0]
        elif action == "btn" and len(args) > 1:
            key = args[1]
        elif action == "page" and len(args) > 2:
            key, page = args[1], int(args[2]) if args[2].lstrip("-").isdigit() else 0
        else:
            return await interaction.response.defer()
        if key not in sections():
            return await ui.respond_text(interaction, "Not found", "That regulation was removed. Ask staff to re-post the panel.", ok=False)
        r = sections()[key]
        if r.get("staff_only") and not await self.bot.is_staff(interaction.user):
            return await ui.respond_text(interaction, "Staff only", "Only staff members can read this section.", ok=False)
        panel = self.section_panel(key, page)
        if action == "page":
            # flip the page in place (the message is the member's own private copy)
            view, files = panel.build(timeout=600)
            return await interaction.response.edit_message(view=view, attachments=files)
        await ui.respond(interaction, panel)


async def setup(bot: CSRPBot):
    await bot.add_cog(Regulations(bot))
