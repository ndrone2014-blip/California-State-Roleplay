"""Roblox verification with a profile code (free, no API keys).

1. Begin Verification -> enter Roblox username
2. Put the code in the Roblox profile "About" section
3. Check -> verified role, nickname, unverified role removed
"""
from __future__ import annotations

import logging
import secrets
import time
from typing import Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot, staff_only
from ..settings import cfg

log = logging.getLogger(__name__)
WORDS = ["palm", "bear", "coast", "sunset", "golden", "pacific", "valley", "sierra", "harbor", "canyon", "mesa", "redwood"]


class UsernameModal(discord.ui.Modal, title="Roblox Verification"):
    username = discord.ui.TextInput(label="Your Roblox username", min_length=3, max_length=20, placeholder="e.g. Builderman")

    def __init__(self, cog: "Verification"):
        super().__init__()
        self.cog = cog

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.cog.start(interaction, str(self.username.value).strip())


class Verification(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        self.pending: dict[int, dict] = {}
        bot.route("verify", self.on_component)
        bot.register_panel("verification", "verification", self.panel, "Verification")

    @staticmethod
    def provider() -> str:
        return str(cfg("verification", "provider", default="melonly")).lower()

    async def panel(self) -> ui.Panel:
        p = ui.Panel("verification")
        p.title(f"{ui.e('shield')} Verification Panel", 3)
        if self.provider() == "melonly":
            p.text(cfg("verification", "melonly_text", default=(
                f"At **{ui.brand()}**, we use **Melonly** to verify users. Verifying links your Roblox account to your "
                "Discord account so we know who is who in game, keeps alts and ban evaders out, and unlocks the rest of the server.")))
            p.sep()
            p.text(f"### {ui.e('info')} Why verify?\n"
                   f"{ui.e('check')} Access to every channel, sessions and applications\n"
                   f"{ui.e('people')} Your nickname is synced to your Roblox username\n"
                   f"{ui.e('shield')} Protects the community from alts and ban evaders")
            p.sep()
            p.text("To verify, click **Begin Verification** and follow the steps:")
        else:
            p.text(cfg("verification", "text", default="Verify your Roblox account to access the server."))
            p.sep()
            p.text("Verify using the button here:")
        p.buttons(ui.button("Begin Verification", ui.cid("verify", "begin"), style=discord.ButtonStyle.secondary, emoji="csrp:check"))
        p.text("-# Having trouble? Open a General Support ticket and a staff member will verify you manually.")
        return p

    async def melonly_steps(self, interaction: discord.Interaction) -> None:
        verified = await self.bot.role("verified")
        member = interaction.user
        if verified and isinstance(member, discord.Member) and verified in member.roles:
            return await ui.respond_text(interaction, "You're already verified", f"You have {verified.mention}. Enjoy the server!", ok=True)
        url = cfg("verification", "melonly_url", default="https://melonly.xyz")
        cmd = cfg("verification", "melonly_command", default="/verify")
        ch = ui.ch(await self.bot.channel_id("verification"))
        p = ui.card(f"{ui.e('shield')} Verify with Melonly", banner="verification", footer=True)
        p.text(f"**1.** Open **Melonly** and sign in with Discord.\n"
               f"**2.** Click your avatar (top right) → **Manage Linked Roblox Account** → **Link Roblox Account**, "
               f"pick your account and press **Continue**.\n"
               f"**3.** Come back here and run Melonly's **`{cmd}`** command in {ch} (or press Melonly's Verify button).\n"
               f"**4.** Melonly gives you the verified role and sets your nickname. Press **Check** to confirm.")
        p.text("-# You must be 13 or older to use Discord and Melonly. Already linked to Melonly before? You may be verified automatically.")
        p.buttons(ui.link_button("Open Melonly", url, emoji="csrp:link"),
                  ui.button("Check", ui.cid("verify", "melonly_check"), style=discord.ButtonStyle.success, emoji="csrp:check"))
        await ui.respond(interaction, p)

    async def melonly_check(self, interaction: discord.Interaction) -> None:
        verified = await self.bot.role("verified")
        member = interaction.guild.get_member(interaction.user.id) if interaction.guild else None
        if verified is None:
            return await ui.respond_text(interaction, "Ask a staff member",
                                         "The verified role isn't set yet (`/setup role verified`).", ok=False)
        if member and verified in member.roles:
            unverified = await self.bot.role("unverified")
            if unverified and unverified in member.roles:
                try:
                    await member.remove_roles(unverified, reason="Verified with Melonly")
                except discord.Forbidden:
                    pass
            await self.bot.log_to("bot_logs", ui.card(f"{ui.e('shield')} Member verified (Melonly)", ok=True,
                                                      lines=[f"**Member:** {member.mention}", f"**Nickname:** {member.display_name}"]))
            return await ui.respond_text(interaction, "You're verified!", f"Welcome to **{ui.brand()}**, {member.mention}!", ok=True)
        await ui.respond_text(interaction, "Not verified yet",
                              f"Melonly hasn't given you {verified.mention} yet. Finish the steps, run Melonly's "
                              f"`{cfg('verification', 'melonly_command', default='/verify')}` command, then press **Check** again.", ok=False)

    # ---------------------------------------------------------------- Roblox API
    async def _lookup(self, username: str) -> Optional[dict]:
        url = "https://users.roblox.com/v1/usernames/users"
        async with self.bot.http_session.post(url, json={"usernames": [username], "excludeBannedUsers": True},
                                              timeout=aiohttp.ClientTimeout(total=10)) as r:
            data = await r.json(content_type=None)
        users = (data or {}).get("data") or []
        return users[0] if users else None

    async def _profile(self, roblox_id: int) -> dict:
        async with self.bot.http_session.get(f"https://users.roblox.com/v1/users/{roblox_id}",
                                             timeout=aiohttp.ClientTimeout(total=10)) as r:
            return await r.json(content_type=None) or {}

    # ---------------------------------------------------------------- flow
    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        if action == "begin" and self.provider() == "melonly":
            return await self.melonly_steps(interaction)
        if action == "melonly_check":
            return await self.melonly_check(interaction)
        if action == "begin":
            row = await self.bot.db.one("SELECT * FROM verifications WHERE user_id = ?", (interaction.user.id,))
            if row and not (len(args) > 1 and args[1] == "again"):
                p = ui.card("You're already verified", f"Linked to **{row['roblox_name']}** (`{row['roblox_id']}`).", ok=True)
                p.buttons(ui.button("Re-sync roles", ui.cid("verify", "resync")),
                          ui.button("Link a different account", ui.cid("verify", "begin", "again")))
                return await ui.respond(interaction, p)
            await interaction.response.send_modal(UsernameModal(self))
        elif action == "check":
            await self.check(interaction)
        elif action == "resync":
            row = await self.bot.db.one("SELECT * FROM verifications WHERE user_id = ?", (interaction.user.id,))
            if row:
                await self.apply(interaction.user, row["roblox_name"])
            await ui.respond_text(interaction, "Roles re-synced", ok=True)
        elif action == "cancel":
            self.pending.pop(interaction.user.id, None)
            await ui.respond_text(interaction, "Verification cancelled")

    async def start(self, interaction: discord.Interaction, username: str) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            user = await self._lookup(username)
        except (aiohttp.ClientError, TimeoutError):
            return await ui.respond_text(interaction, "Roblox is not responding", "Try again in a minute.", ok=False)
        if not user:
            return await ui.respond_text(interaction, "User not found", f"No Roblox user called **{username}**.", ok=False)
        taken = await self.bot.db.one("SELECT user_id FROM verifications WHERE roblox_id = ? AND user_id != ?",
                                      (user["id"], interaction.user.id))
        if taken:
            return await ui.respond_text(interaction, "Already linked",
                                         "That Roblox account is linked to another Discord member. Open a ticket if this is wrong.", ok=False)
        code = " ".join(secrets.choice(WORDS) for _ in range(4)) + f" {secrets.randbelow(9000) + 1000}"
        self.pending[interaction.user.id] = {"id": user["id"], "name": user["name"], "code": code, "expires": time.time() + 900}
        p = ui.card(f"{ui.e('shield')} Almost done!", f"Roblox account: **{user['name']}**", banner="verification", footer=True)
        p.text(f"**1.** Open your Roblox profile → **About** and paste this code:\n```\n{code}\n```"
               "**2.** Save, then press **Check**. You have 15 minutes. You can remove the code afterwards.")
        p.buttons(ui.link_button("Open profile", f"https://www.roblox.com/users/{user['id']}/profile"),
                  ui.button("Check", ui.cid("verify", "check"), style=discord.ButtonStyle.success, emoji="csrp:shield"),
                  ui.button("Cancel", ui.cid("verify", "cancel"), style=discord.ButtonStyle.danger))
        await ui.respond(interaction, p)

    async def check(self, interaction: discord.Interaction) -> None:
        pend = self.pending.get(interaction.user.id)
        if not pend or pend["expires"] < time.time():
            self.pending.pop(interaction.user.id, None)
            return await ui.respond_text(interaction, "Expired", "Press **Begin Verification** again.", ok=False)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            profile = await self._profile(pend["id"])
        except (aiohttp.ClientError, TimeoutError):
            return await ui.respond_text(interaction, "Roblox is not responding", "Try again in a minute.", ok=False)
        if pend["code"].lower() not in (profile.get("description") or "").lower():
            return await ui.respond_text(interaction, "Code not found",
                                         "I couldn't find the code in your About section yet. Roblox can take a few seconds "
                                         "to update — save it and press **Check** again.", ok=False)
        self.pending.pop(interaction.user.id, None)
        await self.bot.db.execute(
            "INSERT INTO verifications(user_id, roblox_id, roblox_name, verified_at) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET roblox_id=excluded.roblox_id, roblox_name=excluded.roblox_name, verified_at=excluded.verified_at",
            (interaction.user.id, pend["id"], pend["name"], time.time()))
        problems = await self.apply(interaction.user, pend["name"])
        await ui.respond(interaction, ui.card(f"{ui.e('check')} You're verified!", f"Welcome to {ui.brand()}, **{pend['name']}**."
                                              + (f"\n-# {problems}" if problems else ""), ok=True, banner="verification", footer=True))
        await self.bot.log_to("bot_logs", ui.card("Member verified", lines=[
            f"**Member:** {interaction.user.mention}", f"**Roblox:** [{pend['name']}](https://www.roblox.com/users/{pend['id']}/profile)"]))

    async def apply(self, member: discord.abc.User, roblox_name: str) -> str:
        if not isinstance(member, discord.Member):
            return ""
        problems = []
        verified = await self.bot.role("verified")
        unverified = await self.bot.role("unverified")
        try:
            if verified and verified not in member.roles:
                await member.add_roles(verified, reason="Roblox verification")
            if unverified and unverified in member.roles:
                await member.remove_roles(unverified, reason="Roblox verification")
        except discord.Forbidden:
            problems.append("I couldn't change your roles (my role is too low).")
        if cfg("verification", "set_nickname", default=True) and member.id != member.guild.owner_id:
            try:
                if member.nick != roblox_name:
                    await member.edit(nick=roblox_name[:32], reason="Roblox verification")
            except discord.Forbidden:
                problems.append("I couldn't change your nickname.")
        return " ".join(problems)

    # ---------------------------------------------------------------- commands
    @app_commands.command(name="verify", description="Link your Roblox account")
    async def verify_cmd(self, interaction: discord.Interaction):
        await interaction.response.send_modal(UsernameModal(self))

    @app_commands.command(name="whois", description="Show a member's linked Roblox account")
    async def whois(self, interaction: discord.Interaction, member: Optional[discord.Member] = None):
        member = member or interaction.user
        row = await self.bot.db.one("SELECT * FROM verifications WHERE user_id = ?", (member.id,))
        if not row:
            return await ui.respond_text(interaction, "Not verified", f"{member.mention} hasn't linked a Roblox account.")
        p = ui.card(f"{member.display_name}", lines=[
            f"**Roblox:** [{row['roblox_name']}](https://www.roblox.com/users/{row['roblox_id']}/profile)",
            f"**Roblox ID:** `{row['roblox_id']}`", f"**Verified:** <t:{int(row['verified_at'])}:R>"])
        await ui.respond(interaction, p)

    @app_commands.command(name="unverify", description="Remove a member's Roblox link (staff)")
    @staff_only()
    async def unverify(self, interaction: discord.Interaction, member: discord.Member):
        await self.bot.db.execute("DELETE FROM verifications WHERE user_id = ?", (member.id,))
        verified = await self.bot.role("verified")
        if verified and verified in member.roles:
            try:
                await member.remove_roles(verified, reason=f"Unverified by {interaction.user}")
            except discord.Forbidden:
                pass
        await ui.respond_text(interaction, "Unverified", f"{member.mention}'s Roblox link was removed.", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Verification(bot))
