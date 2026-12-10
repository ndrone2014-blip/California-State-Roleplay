"""/setup (channels, roles, self-roles, level rewards) and /panel send."""
from __future__ import annotations

from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CHANNEL_KEYS, ROLE_KEYS, CSRPBot

CHANNEL_CHOICES = [app_commands.Choice(name=f"{k} — {v}"[:100], value=k) for k, v in CHANNEL_KEYS.items()]
ROLE_CHOICES = [app_commands.Choice(name=f"{k} — {v}"[:100], value=k) for k, v in ROLE_KEYS.items()]


@app_commands.default_permissions(administrator=True)
class Setup(commands.GroupCog, group_name="setup", group_description="Configure the bot for California State Roleplay"):
    def __init__(self, bot: CSRPBot):
        self.bot = bot

    @app_commands.command(name="channel", description="Set the channel used for a feature")
    @app_commands.choices(key=CHANNEL_CHOICES)
    async def channel(self, interaction: discord.Interaction, key: app_commands.Choice[str],
                      channel: discord.abc.GuildChannel):
        if key.value == "ticket_category" and not isinstance(channel, discord.CategoryChannel):
            return await ui.respond_text(interaction, "Pick a category", "`ticket_category` must be a channel category.", ok=False)
        await self.bot.db.set(f"channel:{key.value}", channel.id)
        await ui.respond_text(interaction, "Channel saved", f"**{key.value}** → {channel.mention}", ok=True)

    @app_commands.command(name="role", description="Set the role used for a feature")
    @app_commands.choices(key=ROLE_CHOICES)
    async def role(self, interaction: discord.Interaction, key: app_commands.Choice[str], role: discord.Role):
        await self.bot.db.set(f"role:{key.value}", role.id)
        await ui.respond_text(interaction, "Role saved", f"**{key.value}** → {role.mention}", ok=True)

    @app_commands.command(name="clear", description="Remove a channel or role setting")
    @app_commands.describe(key="A channel or role key, e.g. roast or session_ping")
    async def clear(self, interaction: discord.Interaction, key: str):
        await self.bot.db.delete(f"channel:{key}")
        await self.bot.db.delete(f"role:{key}")
        await ui.respond_text(interaction, "Cleared", f"`{key}` is no longer set.", ok=True)

    @app_commands.command(name="view", description="Show everything that is configured")
    async def view(self, interaction: discord.Interaction):
        lines_c = []
        for k in CHANNEL_KEYS:
            cid = await self.bot.db.get(f"channel:{k}")
            lines_c.append(f"`{k}` {ui.ch(cid)}")
        lines_r = []
        for k in ROLE_KEYS:
            rid = await self.bot.db.get(f"role:{k}")
            lines_r.append(f"`{k}` {f'<@&{rid}>' if rid else '`not set`'}")
        selfroles = await self.bot.db.get("selfroles", [])
        levelroles = await self.bot.db.get("levelroles", {})
        p = ui.Panel("dashboard", footer=False)
        p.title("Bot configuration")
        p.text("**Channels**\n" + "\n".join(lines_c))
        p.sep()
        p.text("**Roles**\n" + "\n".join(lines_r))
        p.sep()
        p.text("**Self roles**\n" + ("\n".join(f"{s.get('emoji') or '•'} <@&{s['role_id']}> — {s['label']}" for s in selfroles) or "None"))
        p.text("**Level rewards**\n" + ("\n".join(f"Level {lv}: <@&{rid}>" for lv, rid in sorted(levelroles.items(), key=lambda x: int(x[0])))
                                       or "None"))
        ai = self.bot.ai.status() if self.bot.ai else []
        p.sep()
        p.text("**Services**\n"
               f"ER:LC API: {'✅ server key set' if self.bot.erlc else '❌ no ERLC_SERVER_KEY in .env'}\n"
               f"AI: {', '.join(f'{n} ({s})' for n, _, s in ai) or '❌ no AI keys in .env (dispatch still works without AI)'}")
        await ui.respond(interaction, p)

    @app_commands.command(name="selfrole-add", description="Add a role to the Self-Roles dropdown")
    async def selfrole_add(self, interaction: discord.Interaction, role: discord.Role, label: str,
                           emoji: Optional[str] = None, description: Optional[str] = None):
        roles = await self.bot.db.get("selfroles", [])
        if len(roles) >= 25:
            return await ui.respond_text(interaction, "Too many", "The dropdown holds 25 roles at most.", ok=False)
        roles = [r for r in roles if r["role_id"] != role.id] + [
            {"role_id": role.id, "label": label[:80], "emoji": emoji, "description": (description or "")[:100]}]
        await self.bot.db.set("selfroles", roles)
        await ui.respond_text(interaction, "Self role added", f"{role.mention} is now in the Self-Roles dropdown. "
                              "Run `/panel send information` again to refresh the panel.", ok=True)

    @app_commands.command(name="selfrole-remove", description="Remove a role from the Self-Roles dropdown")
    async def selfrole_remove(self, interaction: discord.Interaction, role: discord.Role):
        roles = [r for r in await self.bot.db.get("selfroles", []) if r["role_id"] != role.id]
        await self.bot.db.set("selfroles", roles)
        await ui.respond_text(interaction, "Self role removed", role.mention, ok=True)

    @app_commands.command(name="levelrole", description="Give a role when members reach a level (role empty = remove)")
    async def levelrole(self, interaction: discord.Interaction, level: app_commands.Range[int, 1, 500],
                        role: Optional[discord.Role] = None):
        roles = await self.bot.db.get("levelroles", {})
        if role is None:
            roles.pop(str(level), None)
        else:
            roles[str(level)] = role.id
        await self.bot.db.set("levelroles", roles)
        await ui.respond_text(interaction, "Level reward saved",
                              f"Level **{level}** → {role.mention if role else 'no role'}", ok=True)


class Panels(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot

    panel = app_commands.Group(name="panel", description="Post the bot's panels", default_permissions=discord.Permissions(administrator=True))

    @panel.command(name="send", description="Post a panel (to its /setup channel, or the channel you pick)")
    async def send(self, interaction: discord.Interaction, name: str, channel: Optional[discord.TextChannel] = None):
        if name not in self.bot.panels:
            return await ui.respond_text(interaction, "Unknown panel", f"Choose one of: {', '.join(self.bot.panels)}", ok=False)
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            msg = await self.bot.send_panel(name, channel)
        except LookupError as e:
            return await ui.respond_text(interaction, "Channel not set", str(e), ok=False)
        except discord.Forbidden:
            return await ui.respond_text(interaction, "Missing permissions", "I can't post in that channel.", ok=False)
        await ui.respond_text(interaction, "Panel posted", f"**{self.bot.panels[name][2]}** → {msg.jump_url}", ok=True)

    @send.autocomplete("name")
    async def _names(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f"{n} — {v[2]}"[:100], value=n) for n, v in self.bot.panels.items()
                if current.lower() in n][:25]

    @panel.command(name="send-all", description="Post every panel to its /setup channel")
    async def send_all(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True, thinking=True)
        done, skipped = [], []
        for name in self.bot.panels:
            try:
                await self.bot.send_panel(name)
                done.append(name)
            except (LookupError, discord.HTTPException):
                skipped.append(name)
        await ui.respond_text(interaction, "Panels posted",
                              f"Posted: {', '.join(done) or 'none'}\nSkipped (no channel set): {', '.join(skipped) or 'none'}", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Setup(bot))
    await bot.add_cog(Panels(bot))
