"""Roleplay records: arrests, citations and warnings on Roblox players, plus vehicle registration.

Citations are paid automatically from the player's economy money when their Roblox account is verified here.
Plates are checked against vehicle registrations and active BOLOs.
"""
from __future__ import annotations

import time
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg

KIND = {"arrest": ("gavel", "Arrest", 0xED4245), "citation": ("ticket", "Citation", 0xFAA61A), "warning": ("warning", "Warning", 0x5865F2)}


class Roleplay(commands.Cog):
    record = app_commands.Group(name="record", description="Arrest, citation and warning records", guild_only=True)
    vehicle = app_commands.Group(name="vehicle", description="Vehicle registration", guild_only=True)

    def __init__(self, bot: CSRPBot):
        self.bot = bot

    async def is_leo(self, member) -> bool:
        if await self.bot.has_role(member, "leo", "dispatch_unit", "staff", "management"):
            return True
        return bool(await self.bot.db.one("SELECT 1 FROM units WHERE user_id = ?", (member.id,)))

    async def member_for(self, roblox_name: str) -> Optional[int]:
        row = await self.bot.db.one("SELECT user_id FROM verifications WHERE roblox_name = ? COLLATE NOCASE", (roblox_name,))
        return row["user_id"] if row else None

    async def _file(self, interaction: discord.Interaction, kind: str, player: str, details: str, amount: int = 0) -> None:
        if not await self.is_leo(interaction.user):
            return await ui.respond_text(interaction, "Not allowed", "Only law enforcement can file records.", ok=False)
        player = player.strip().lstrip("@")
        paid_note = ""
        paid = 0
        uid = await self.member_for(player)
        if kind == "citation" and amount > 0 and uid:
            eco = self.bot.get_cog("Economy")
            if eco:
                acc = await eco.account(uid)
                from_bank = min(acc["bank"], amount)
                from_wallet = min(acc["wallet"], amount - from_bank)
                if from_bank or from_wallet:
                    await eco.change(uid, wallet=-from_wallet, bank=-from_bank)
                paid = from_bank + from_wallet
                paid_note = f"{ui.money(paid)} paid from their account" + (" (in full)" if paid == amount else f", {ui.money(amount - paid)} unpaid")
        rid = await self.bot.db.execute("INSERT INTO records(kind, player, details, amount, officer_id, at, paid) VALUES(?,?,?,?,?,?,?)",
                                        (kind, player[:40], details[:900], amount, interaction.user.id, time.time(), paid))
        icon, label, color = KIND[kind]
        count = (await self.bot.db.one("SELECT COUNT(*) AS n FROM records WHERE player = ? COLLATE NOCASE", (player,)))["n"]
        lines = [f"**Player:** {player}" + (f" (<@{uid}>)" if uid else ""), f"**Officer:** {interaction.user.mention}",
                 f"**{'Charges' if kind == 'arrest' else 'Violation' if kind == 'citation' else 'Reason'}:** {details}"]
        if kind == "citation":
            lines.append(f"**Fine:** {ui.money(amount)}" + (f" — {paid_note}" if paid_note else ""))
        lines.append(f"**Total records:** {count}")
        card = ui.Panel("records", accent_color=color)
        card.text(f"### {ui.e(icon)} {label} #{rid}")
        card.quote("\n".join(lines))
        card.text(f"-# <t:{int(time.time())}:f>")
        await self.bot.log_to("records", card)
        await ui.respond(interaction, card, ephemeral=False)
        if uid and interaction.guild and (m := interaction.guild.get_member(uid)):
            try:
                view, files = ui.card(f"{ui.e(icon)} You received a {label.lower()} in {ui.brand()}", lines=lines[2:]).build()
                await m.send(view=view, files=files)
            except discord.HTTPException:
                pass

    @record.command(name="arrest", description="Log an arrest")
    async def arrest(self, interaction: discord.Interaction, player: str, charges: str):
        await self._file(interaction, "arrest", player, charges)

    @record.command(name="citation", description="Write a citation (fine is taken from their economy money if verified)")
    async def citation(self, interaction: discord.Interaction, player: str, violation: str,
                       fine: app_commands.Range[int, 0, 100_000] = 0):
        await self._file(interaction, "citation", player, violation, fine or int(cfg("roleplay", "default_fine", default=500)))

    @record.command(name="warning", description="Log a verbal/written warning")
    async def warning(self, interaction: discord.Interaction, player: str, reason: str):
        await self._file(interaction, "warning", player, reason)

    @record.command(name="lookup", description="A player's criminal record")
    async def lookup(self, interaction: discord.Interaction, player: str):
        rows = await self.bot.db.all("SELECT * FROM records WHERE player = ? COLLATE NOCASE ORDER BY id DESC LIMIT 15", (player.strip(),))
        if not rows:
            return await ui.respond_text(interaction, f"{ui.e('check')} Clean record", f"No records for **{player}**.")
        totals = {k: sum(1 for r in rows if r["kind"] == k) for k in KIND}
        p = ui.card(f"{ui.e('gavel')} Record — {player}", banner="records", footer=True, body=" · ".join(f"{KIND[k][1]}s: **{n}**" for k, n in totals.items()))
        p.text("\n".join(f"{ui.e(KIND[r['kind']][0])} `#{r['id']}` <t:{int(r['at'])}:d> {r['details'][:120]}"
                         + (f" ({ui.money(r['amount'])})" if r["amount"] else "") + f" — <@{r['officer_id']}>" for r in rows))
        await ui.respond(interaction, p)

    @record.command(name="remove", description="Delete a record (staff)")
    async def remove(self, interaction: discord.Interaction, record_id: int):
        if not await self.bot.is_staff(interaction.user):
            return await ui.respond_text(interaction, "Not allowed", ok=False)
        await self.bot.db.execute("DELETE FROM records WHERE id = ?", (record_id,))
        await ui.respond_text(interaction, "Record removed", f"#{record_id}", ok=True)

    # ---------------------------------------------------------------- vehicles
    @vehicle.command(name="register", description="Register your roleplay vehicle")
    async def v_register(self, interaction: discord.Interaction, plate: app_commands.Range[str, 2, 10], model: str, color: str):
        plate = plate.upper().replace(" ", "")
        row = await self.bot.db.one("SELECT owner_id FROM vehicles WHERE plate = ?", (plate,))
        if row and row["owner_id"] != interaction.user.id:
            return await ui.respond_text(interaction, "Plate taken", f"`{plate}` is registered to someone else.", ok=False)
        n = (await self.bot.db.one("SELECT COUNT(*) AS n FROM vehicles WHERE owner_id = ?", (interaction.user.id,)))["n"]
        if not row and n >= int(cfg("roleplay", "max_vehicles", default=10)):
            return await ui.respond_text(interaction, "Garage full", "Remove a vehicle first with `/vehicle remove`.", ok=False)
        await self.bot.db.execute("INSERT INTO vehicles(plate, owner_id, model, color, registered_at) VALUES(?,?,?,?,?) "
                                  "ON CONFLICT(plate) DO UPDATE SET model = excluded.model, color = excluded.color",
                                  (plate, interaction.user.id, model[:60], color[:30], time.time()))
        await self.bot.log_to("vehicles", ui.card(f"{ui.e('car')} Vehicle registered", banner="vehicles", footer=True, lines=[
            f"**Owner:** {interaction.user.mention}", f"**Plate:** `{plate}`", f"**Vehicle:** {color} {model}"]))
        await ui.respond_text(interaction, f"{ui.e('car')} Vehicle registered", f"`{plate}` — {color} {model}", ok=True)

    @vehicle.command(name="lookup", description="Run a plate")
    async def v_lookup(self, interaction: discord.Interaction, plate: str):
        plate = plate.upper().replace(" ", "")
        row = await self.bot.db.one("SELECT * FROM vehicles WHERE plate = ?", (plate,))
        bolo = await self.bot.db.one("SELECT * FROM bolos WHERE active = 1 AND plate = ? COLLATE NOCASE", (plate,))
        lines = []
        if row:
            owner = await self.bot.db.one("SELECT roblox_name FROM verifications WHERE user_id = ?", (row["owner_id"],))
            lines += [f"**Registered owner:** <@{row['owner_id']}>" + (f" ({owner['roblox_name']})" if owner else ""),
                      f"**Vehicle:** {row['color']} {row['model']}", f"**Status:** {'🚩 REPORTED STOLEN' if row['stolen'] else 'Valid'}"]
            if owner:
                n = (await self.bot.db.one("SELECT COUNT(*) AS n FROM records WHERE player = ? COLLATE NOCASE", (owner["roblox_name"],)))["n"]
                lines.append(f"**Owner records:** {n}")
        else:
            lines.append("**No registration on file** — unregistered vehicle.")
        if bolo:
            lines.append(f"{ui.e('warning')} **ACTIVE BOLO #{bolo['id']}:** {bolo['subject']} — {bolo['reason']}")
        flagged = bool(bolo) or bool(row and row["stolen"])
        await ui.respond(interaction, ui.card(f"{ui.e('car')} Plate `{plate}`", lines=lines, ok=False if flagged else None,
                                              banner="vehicles", footer=True))

    @vehicle.command(name="list", description="Vehicles registered to you (or someone)")
    async def v_list(self, interaction: discord.Interaction, member: Optional[discord.Member] = None):
        member = member or interaction.user
        rows = await self.bot.db.all("SELECT * FROM vehicles WHERE owner_id = ? ORDER BY registered_at", (member.id,))
        await ui.respond_text(interaction, f"{ui.e('car')} {member.display_name}'s garage", "\n".join(
            f"`{r['plate']}` — {r['color']} {r['model']}{' 🚩 stolen' if r['stolen'] else ''}" for r in rows) or "No vehicles.")

    @vehicle.command(name="remove", description="Remove one of your vehicles")
    async def v_remove(self, interaction: discord.Interaction, plate: str):
        plate = plate.upper().replace(" ", "")
        row = await self.bot.db.one("SELECT owner_id FROM vehicles WHERE plate = ?", (plate,))
        if not row or (row["owner_id"] != interaction.user.id and not await self.bot.is_staff(interaction.user)):
            return await ui.respond_text(interaction, "Not found", f"You don't own `{plate}`.", ok=False)
        await self.bot.db.execute("DELETE FROM vehicles WHERE plate = ?", (plate,))
        await ui.respond_text(interaction, "Vehicle removed", f"`{plate}`", ok=True)

    @vehicle.command(name="stolen", description="Report your vehicle stolen (or recovered)")
    async def v_stolen(self, interaction: discord.Interaction, plate: str):
        plate = plate.upper().replace(" ", "")
        row = await self.bot.db.one("SELECT * FROM vehicles WHERE plate = ?", (plate,))
        if not row or row["owner_id"] != interaction.user.id:
            return await ui.respond_text(interaction, "Not found", f"You don't own `{plate}`.", ok=False)
        stolen = 0 if row["stolen"] else 1
        await self.bot.db.execute("UPDATE vehicles SET stolen = ? WHERE plate = ?", (stolen, plate))
        await ui.respond_text(interaction, "Reported stolen 🚩" if stolen else "Vehicle recovered",
                              f"`{plate}` — officers running this plate will see it.", ok=True)


async def setup(bot: CSRPBot):
    await bot.add_cog(Roleplay(bot))
