"""California life: jobs, education, the store, fishing / hunting / mining / digging, food & energy, cars, houses
with rent income, a player-to-player market, slots and lottery tickets. All prefix commands (`-fish`, `-store`, …),
so none of them use a slash-command slot. `-commands` shows every command.

Money lives in the Economy cog (wallet / bank). Items live in the `inventory` table, life stats in `life`,
player market listings in `market_listings`. Every money + item move happens inside one database transaction.
"""
from __future__ import annotations

import datetime
import random
import re
import time
from typing import Optional

import discord
from discord.ext import commands

from .. import ui
from ..bot import CSRPBot
from ..settings import cfg
from ..util import parse_amount

MAX_ENERGY = 100
ENERGY_REGEN_MINUTES = 3          # +1 energy every 3 minutes (2 with a home)

# ---------------------------------------------------------------- items
# cat: tool / food / vehicle / property / education / misc / fish / hunt / mine / dig
# price: store price (None = not sold in the store) · value: what the game pays when you -sell it
ITEMS: dict[str, dict] = {
    # tools
    "fishing_rod": dict(name="Fishing Rod", emoji="🎣", cat="tool", price=1_500, value=600, desc="Lets you `-fish`."),
    "hunting_bow": dict(name="Hunting Bow", emoji="🏹", cat="tool", price=3_000, value=1_200, desc="Lets you `-hunt`."),
    "pickaxe": dict(name="Pickaxe", emoji="⛏️", cat="tool", price=2_500, value=1_000, desc="Lets you `-mine`."),
    "shovel": dict(name="Shovel", emoji="🪏", cat="tool", price=1_200, value=480, desc="Lets you `-dig`."),
    "laptop": dict(name="Laptop", emoji="💻", cat="tool", price=4_000, value=1_600, desc="Needed for office jobs."),
    "phone": dict(name="Smartphone", emoji="📱", cat="tool", price=1_000, value=400, desc="Doubles what you find with `-search`."),
    # food (energy)
    "coffee": dict(name="Coffee", emoji="☕", cat="food", price=25, value=5, energy=15, desc="+15 energy."),
    "taco": dict(name="Street Taco", emoji="🌮", cat="food", price=40, value=8, energy=20, desc="+20 energy."),
    "burger": dict(name="Burger", emoji="🍔", cat="food", price=60, value=12, energy=30, desc="+30 energy."),
    "pizza": dict(name="Pizza", emoji="🍕", cat="food", price=90, value=18, energy=40, desc="+40 energy."),
    "sushi": dict(name="Sushi Platter", emoji="🍣", cat="food", price=180, value=36, energy=60, desc="+60 energy."),
    "energy_drink": dict(name="Energy Drink", emoji="⚡", cat="food", price=250, value=50, energy=100,
                         desc="Full energy and your next `-work` has no wait."),
    # vehicles (work bonus %)
    "bicycle": dict(name="Bicycle", emoji="🚲", cat="vehicle", price=3_000, value=1_500, bonus=5, desc="+5% work pay."),
    "motorcycle": dict(name="Motorcycle", emoji="🏍️", cat="vehicle", price=18_000, value=9_000, bonus=10, desc="+10% work pay."),
    "sedan": dict(name="Used Sedan", emoji="🚗", cat="vehicle", price=15_000, value=7_500, bonus=10, car=True, desc="+10% work pay. Counts as a car."),
    "pickup": dict(name="Pickup Truck", emoji="🛻", cat="vehicle", price=35_000, value=17_500, bonus=15, car=True,
                   desc="+15% work pay. Counts as a car."),
    "sports_car": dict(name="Sports Car", emoji="🏎️", cat="vehicle", price=120_000, value=60_000, bonus=25, car=True,
                       desc="+25% work pay. Counts as a car."),
    # ER:LC dealership (count as cars; owning some unlocks driving them in game — see [vehicle_checks])
    "dealer_camion": dict(name="Chevlon Camion", emoji="🚙", cat="dealership", price=40_000, value=20_000, bonus=15, car=True,
                          desc="+15% work pay. ER:LC's big SUV."),
    "dealer_prancer": dict(name="Bullhorn Prancer", emoji="🚘", cat="dealership", price=55_000, value=27_500, bonus=18, car=True,
                           desc="+18% work pay. A classic muscle sedan."),
    "dealer_stallion": dict(name="Falcon Stallion 350", emoji="🐎", cat="dealership", price=70_000, value=35_000, bonus=20, car=True,
                            desc="+20% work pay. Pony car power."),
    "dealer_determinator": dict(name="Bullhorn Determinator", emoji="🏁", cat="dealership", price=95_000, value=47_500, bonus=22,
                                car=True, desc="+22% work pay."),
    "dealer_corbeta": dict(name="Chevlon Corbeta", emoji="🏎️", cat="dealership", price=180_000, value=90_000, bonus=30, car=True,
                           desc="+30% work pay. Owning it lets you drive the Corbeta in game without the Booster role."),
    # property (rent income per day, collected with -collect)
    "apartment": dict(name="Apartment", emoji="🏢", cat="property", price=75_000, value=50_000, income=1_000,
                      desc="+1,000/day rent. Faster energy."),
    "food_truck": dict(name="Food Truck", emoji="🚚", cat="property", price=150_000, value=100_000, income=2_500, desc="+2,500/day."),
    "house": dict(name="House in the Valley", emoji="🏡", cat="property", price=250_000, value=170_000, income=3_500,
                  desc="+3,500/day rent. Faster energy."),
    "beach_house": dict(name="Malibu Beach House", emoji="🏖️", cat="property", price=750_000, value=500_000, income=9_000,
                        desc="+9,000/day rent. Faster energy."),
    "mansion": dict(name="Beverly Hills Mansion", emoji="🏰", cat="property", price=2_500_000, value=1_700_000, income=25_000,
                    desc="+25,000/day rent. Faster energy."),
    # education (needed for jobs)
    "ged": dict(name="GED Diploma", emoji="📜", cat="education", price=2_000, value=0, desc="Unlocks Mechanic."),
    "cdl": dict(name="Commercial Driver's License", emoji="🪪", cat="education", price=6_000, value=0, desc="Unlocks Tow Truck Driver."),
    "ems_cert": dict(name="EMT Certification", emoji="🩺", cat="education", price=8_000, value=0, desc="Unlocks EMT."),
    "fire_academy": dict(name="Fire Academy", emoji="🧯", cat="education", price=12_000, value=0, desc="Unlocks Firefighter."),
    "police_academy": dict(name="Police Academy", emoji="🎖️", cat="education", price=12_000, value=0, desc="Unlocks Police Officer."),
    "cs_degree": dict(name="Computer Science Degree", emoji="🎓", cat="education", price=45_000, value=0, desc="Unlocks Software Developer."),
    "law_degree": dict(name="Law Degree", emoji="⚖️", cat="education", price=60_000, value=0, desc="Unlocks Lawyer."),
    "medical_degree": dict(name="Medical Degree", emoji="🧬", cat="education", price=90_000, value=0, desc="Unlocks Doctor."),
    "pilot_license": dict(name="Pilot License", emoji="🛩️", cat="education", price=120_000, value=0, desc="Unlocks Airline Pilot."),
    # misc
    "lottery_ticket": dict(name="Lottery Ticket", emoji="🎟️", cat="misc", price=250, value=0,
                           desc="`-use lottery` for a chance at the 100,000 jackpot."),
    "mystery_box": dict(name="Mystery Box", emoji="🎁", cat="misc", price=2_500, value=0, desc="`-use box`: a random item or cash."),
    # heist gear (used by -heist, see -crew)
    "ski_mask": dict(name="Ski Mask", emoji="🎭", cat="gear", price=500, value=200, desc="+5% heist success when the leader has one."),
    "lockpick": dict(name="Lockpick Set", emoji="🔓", cat="gear", price=900, value=300, desc="Needed for a store heist. Used up."),
    "drill": dict(name="Thermal Drill", emoji="🛠️", cat="gear", price=6_000, value=2_000, desc="Needed for jewelry and bank heists. Used up."),
    "hacking_kit": dict(name="Hacking Kit", emoji="💾", cat="gear", price=12_000, value=4_000, desc="Needed for bank and casino heists. Used up."),
    # catches (sold with -sell / -sellall)
    "boot": dict(name="Old Boot", emoji="👢", cat="fish", price=None, value=5),
    "seaweed": dict(name="Seaweed", emoji="🌿", cat="fish", price=None, value=10),
    "sardine": dict(name="Sardine", emoji="🐟", cat="fish", price=None, value=45),
    "bass": dict(name="Calico Bass", emoji="🐟", cat="fish", price=None, value=90),
    "tropical_fish": dict(name="Garibaldi", emoji="🐠", cat="fish", price=None, value=160),
    "crab": dict(name="Dungeness Crab", emoji="🦀", cat="fish", price=None, value=190),
    "pufferfish": dict(name="Pufferfish", emoji="🐡", cat="fish", price=None, value=240),
    "lobster": dict(name="Spiny Lobster", emoji="🦞", cat="fish", price=None, value=420),
    "octopus": dict(name="Octopus", emoji="🐙", cat="fish", price=None, value=650),
    "shark": dict(name="Leopard Shark", emoji="🦈", cat="fish", price=None, value=1_600),
    "golden_fish": dict(name="Golden Fish", emoji="✨", cat="fish", price=None, value=10_000),
    "rabbit": dict(name="Rabbit", emoji="🐇", cat="hunt", price=None, value=120),
    "duck": dict(name="Duck", emoji="🦆", cat="hunt", price=None, value=160),
    "turkey": dict(name="Wild Turkey", emoji="🦃", cat="hunt", price=None, value=320),
    "deer": dict(name="Deer", emoji="🦌", cat="hunt", price=None, value=750),
    "boar": dict(name="Wild Boar", emoji="🐗", cat="hunt", price=None, value=950),
    "grizzly": dict(name="California Grizzly", emoji="🐻", cat="hunt", price=None, value=4_000),
    "stone": dict(name="Stone", emoji="🪨", cat="mine", price=None, value=15),
    "coal": dict(name="Coal", emoji="⚫", cat="mine", price=None, value=60),
    "iron": dict(name="Iron Ore", emoji="🔩", cat="mine", price=None, value=130),
    "gold": dict(name="Gold Nugget", emoji="🟡", cat="mine", price=None, value=450),
    "emerald": dict(name="Emerald", emoji="💚", cat="mine", price=None, value=1_200),
    "diamond": dict(name="Diamond", emoji="💎", cat="mine", price=None, value=2_500),
    "worm": dict(name="Worm", emoji="🪱", cat="dig", price=None, value=5),
    "bottle": dict(name="Old Bottle", emoji="🍾", cat="dig", price=None, value=25),
    "old_coin": dict(name="Gold Rush Coin", emoji="🪙", cat="dig", price=None, value=180),
    "fossil": dict(name="Fossil", emoji="🦴", cat="dig", price=None, value=800),
    "ring": dict(name="Lost Ring", emoji="💍", cat="dig", price=None, value=1_100),
    "treasure": dict(name="Treasure Chest", emoji="🧰", cat="dig", price=None, value=3_000),
}

STORE_CATS = {
    "tool": ("🧰", "Tools", "Gear for fishing, hunting, mining, digging and work"),
    "food": ("🍔", "Food & Drinks", "Restore your energy"),
    "vehicle": ("🚗", "Vehicles", "Earn more at work; some jobs need a car"),
    "property": ("🏡", "Real Estate", "Earn rent every day with -collect"),
    "education": ("🎓", "Education", "Unlock better jobs"),
    "dealership": ("🚙", "ER:LC Dealership", "Liberty County cars — more work pay, some unlock in-game use"),
    "gear": ("🎭", "Heist Gear", "Masks, lockpicks, drills and hacking kits for -heist"),
    "misc": ("🎁", "Extras", "Lottery tickets and mystery boxes"),
}

# activity -> (tool, energy, cooldown seconds, [(item or None, weight)])
ACTIVITIES = {
    "fish": ("fishing_rod", 10, 30, [(None, 12), ("boot", 10), ("seaweed", 10), ("sardine", 22), ("bass", 18),
                                     ("tropical_fish", 10), ("crab", 8), ("pufferfish", 6), ("lobster", 4), ("octopus", 2.5),
                                     ("shark", 1), ("golden_fish", 0.15)]),
    "hunt": ("hunting_bow", 15, 45, [(None, 25), ("rabbit", 28), ("duck", 20), ("turkey", 12), ("deer", 8), ("boar", 5),
                                     ("grizzly", 0.8)]),
    "mine": ("pickaxe", 15, 40, [(None, 8), ("stone", 35), ("coal", 25), ("iron", 18), ("gold", 8), ("emerald", 3),
                                 ("diamond", 1.2)]),
    "dig": ("shovel", 10, 30, [(None, 20), ("worm", 25), ("bottle", 22), ("old_coin", 12), ("fossil", 4), ("ring", 3),
                               ("treasure", 0.8)]),
}
PLACES = {"fish": ["Santa Monica Pier", "Malibu Lagoon", "Long Beach Harbor", "Lake Castaic", "Redondo Beach"],
          "hunt": ["Angeles National Forest", "the San Gabriel Mountains", "Big Bear", "the Santa Monica Mountains"],
          "mine": ["an old Gold Rush mine", "the Mojave Desert", "a quarry near Palmdale", "the Sierra foothills"],
          "dig": ["Venice Beach", "your backyard", "Griffith Park", "a vacant lot in Downtown LA", "Huntington Beach"]}

# ---------------------------------------------------------------- jobs
# needs: every item listed (a list inside means "any one of these")
JOBS: dict[str, dict] = {
    "fast_food": dict(name="Fast Food Worker", emoji="🍔", pay=(150, 300), needs=[],
                      lines=["flipped burgers during the lunch rush", "ran the drive-thru on Sunset Blvd"]),
    "clerk": dict(name="Gas Station Clerk", emoji="⛽", pay=(170, 330), needs=[],
                  lines=["worked the night shift at the gas station", "restocked the coolers and ran the register"]),
    "delivery": dict(name="Delivery Driver", emoji="📦", pay=(250, 460), needs=[["bicycle", "motorcycle", "car"]],
                     lines=["delivered packages across Los Angeles", "made 30 food deliveries in Hollywood"]),
    "taxi": dict(name="Taxi Driver", emoji="🚕", pay=(300, 560), needs=[["car"]],
                 lines=["drove tourists from LAX to Santa Monica", "picked up fares outside the Crypto.com Arena"]),
    "mechanic": dict(name="Mechanic", emoji="🔧", pay=(350, 650), needs=["ged"],
                     lines=["replaced a transmission", "fixed three cars with check-engine lights"]),
    "tow": dict(name="Tow Truck Driver", emoji="🚛", pay=(380, 680), needs=["cdl", "pickup"],
                lines=["cleared a crash off the 405", "towed illegally parked cars downtown"]),
    "emt": dict(name="EMT", emoji="🚑", pay=(450, 820), needs=["ems_cert"],
                lines=["answered medical calls all shift", "helped a patient at a crash on the 101"]),
    "firefighter": dict(name="Firefighter", emoji="🚒", pay=(550, 950), needs=["fire_academy"],
                        lines=["knocked down a brush fire in the hills", "ran fire inspections downtown"]),
    "police": dict(name="Police Officer", emoji="🚓", pay=(550, 950), needs=["police_academy"],
                   lines=["patrolled South LA", "handled traffic stops on the PCH", "took reports at the station"]),
    "developer": dict(name="Software Developer", emoji="💻", pay=(800, 1_400), needs=["cs_degree", "laptop"],
                      lines=["shipped a new app feature in Playa Vista", "fixed a bug that took down the website"]),
    "lawyer": dict(name="Lawyer", emoji="⚖️", pay=(1_000, 1_800), needs=["law_degree"],
                   lines=["won a case at the LA Superior Court", "wrote contracts for a Hollywood studio"]),
    "doctor": dict(name="Doctor", emoji="🩺", pay=(1_200, 2_200), needs=["medical_degree"],
                   lines=["saw patients at Cedars-Sinai", "worked a double in the emergency room"]),
    "pilot": dict(name="Airline Pilot", emoji="✈️", pay=(1_500, 2_600), needs=["pilot_license"],
                  lines=["flew LAX to New York and back", "landed safely through Santa Ana winds"]),
}
RANKS = ["Trainee", "Junior", "Associate", "Senior", "Lead", "Supervisor", "Manager", "Director"]


def rank_of(shifts: int) -> tuple[str, int]:
    """(title, pay bonus %) — every 10 shifts is a promotion, +8% pay each."""
    lvl = min(len(RANKS) - 1, shifts // 10)
    return RANKS[lvl], lvl * 8


def find_item(raw: str) -> Optional[str]:
    q = re.sub(r"[^a-z0-9 ]", "", (raw or "").lower().replace("_", " ")).strip()
    if not q:
        return None
    for key, it in ITEMS.items():
        if q in (key.replace("_", " "), it["name"].lower()):
            return key
    if len(q) < 3:
        return None
    aliases = {"lottery": "lottery_ticket", "ticket": "lottery_ticket", "box": "mystery_box", "rod": "fishing_rod",
               "bow": "hunting_bow", "drink": "energy_drink", "car": "sedan", "truck": "pickup"}
    if q in aliases:
        return aliases[q]
    hits = [k for k, it in ITEMS.items() if q in k.replace("_", " ") or q in it["name"].lower()]
    return hits[0] if hits else None


def find_job(raw: str) -> Optional[str]:
    q = (raw or "").lower().strip()
    for key, j in JOBS.items():
        if q in (key, j["name"].lower()) or q.replace(" ", "_") == key:
            return key
    hits = [k for k, j in JOBS.items() if q and (q in k or q in j["name"].lower())]
    return hits[0] if hits else None


def label(key: str, qty: int = 1) -> str:
    it = ITEMS[key]
    return f"{it['emoji']} **{it['name']}**" + (f" ×{qty:,}" if qty != 1 else "")


def item_name(key: str) -> str:
    return "any car" if key == "car" else ITEMS[key]["name"]


def needs_text(needs: list) -> str:
    out = []
    for n in needs:
        out.append(" or ".join(item_name(x) for x in n) if isinstance(n, list) else item_name(n))
    return ", ".join(out) or "nothing"


def owns(items: dict, key: str) -> bool:
    if key == "car":
        return any(q > 0 and ITEMS[k].get("car") for k, q in items.items())
    return bool(items.get(key))


# ---------------------------------------------------------------- daily quests & achievements
# action -> (emoji, text with {n}, (min, max) target, reward per unit)
QUESTS = {
    "fish": ("🎣", "Go fishing {n} times", (3, 6), 220),
    "hunt": ("🏹", "Go hunting {n} times", (2, 4), 320),
    "mine": ("⛏️", "Go mining {n} times", (3, 6), 260),
    "dig": ("🪏", "Dig {n} times", (3, 6), 200),
    "work": ("💼", "Work {n} shifts", (2, 4), 450),
    "search": ("🔎", "Search {n} places", (3, 6), 120),
    "eat": ("🍔", "Eat or drink {n} times", (2, 3), 150),
    "sell": ("💰", "Sell items worth {n}", (1_500, 5_000), 0.35),
}
# key -> (emoji, name, how to get it, stat, amount needed, reward)
ACHIEVEMENTS = {
    "first_catch": ("🐟", "First Catch", "Go fishing once", "fish", 1, 500),
    "angler": ("🎣", "Master Angler", "Go fishing 100 times", "fish", 100, 15_000),
    "hunter": ("🦌", "Big Game Hunter", "Go hunting 50 times", "hunt", 50, 12_000),
    "miner": ("💎", "Gold Rush", "Go mining 100 times", "mine", 100, 15_000),
    "digger": ("🦴", "Archaeologist", "Dig 100 times", "dig", 100, 12_000),
    "golden": ("✨", "Golden Touch", "Catch the Golden Fish", "golden_fish", 1, 25_000),
    "treasure": ("🧰", "Treasure Hunter", "Dig up a Treasure Chest", "treasure", 1, 10_000),
    "worker": ("💼", "Hard Worker", "Work 100 shifts", "work", 100, 20_000),
    "director": ("👔", "Top of the Ladder", "Reach Director rank at a job", "director", 1, 30_000),
    "homeowner": ("🏡", "Homeowner", "Buy a home or property", "property", 1, 5_000),
    "collector": ("🚗", "Car Collector", "Own 3 different vehicles", "vehicles", 3, 10_000),
    "millionaire": ("💵", "Millionaire", "Reach a net worth of 1,000,000", "networth", 1_000_000, 50_000),
    "quest_master": ("📜", "Quest Master", "Finish 25 daily quests", "quests", 25, 20_000),
    "crew_founder": ("🏴", "Crew Founder", "Start a crew", "crew", 1, 5_000),
    "heist_master": ("🎭", "Mastermind", "Win 5 heists", "heists_won", 5, 40_000),
    "trader": ("🤝", "Market Mogul", "Sell 10 things on the player market", "market_sales", 10, 15_000),
}


class Life(commands.Cog):
    def __init__(self, bot: CSRPBot):
        self.bot = bot
        bot.route("life", self.on_component)

    # ================================================================ storage
    @property
    def eco(self):
        return self.bot.get_cog("Economy")

    async def life(self, uid: int) -> dict:
        await self.bot.db.execute("INSERT OR IGNORE INTO life(user_id, energy, energy_at) VALUES(?, ?, ?)", (uid, MAX_ENERGY, time.time()))
        row = await self.bot.db.one("SELECT * FROM life WHERE user_id = ?", (uid,))
        # regenerate energy since the last update
        regen = ENERGY_REGEN_MINUTES * 60 / (1.5 if await self.has_home(uid) else 1)
        gained = int((time.time() - (row["energy_at"] or time.time())) // regen)
        if gained > 0 and row["energy"] < MAX_ENERGY:
            row["energy"] = min(MAX_ENERGY, row["energy"] + gained)
            row["energy_at"] = time.time() if row["energy"] >= MAX_ENERGY else row["energy_at"] + gained * regen
            await self.bot.db.execute("UPDATE life SET energy = ?, energy_at = ? WHERE user_id = ?", (row["energy"], row["energy_at"], uid))
        elif row["energy"] >= MAX_ENERGY:
            await self.bot.db.execute("UPDATE life SET energy_at = ? WHERE user_id = ?", (time.time(), uid))
        return row

    async def inv(self, uid: int) -> dict[str, int]:
        rows = await self.bot.db.all("SELECT item, qty FROM inventory WHERE user_id = ? AND qty > 0", (uid,))
        return {r["item"]: r["qty"] for r in rows if r["item"] in ITEMS}

    async def has(self, uid: int, item: str) -> int:
        row = await self.bot.db.one("SELECT qty FROM inventory WHERE user_id = ? AND item = ?", (uid, item))
        return row["qty"] if row else 0

    async def has_home(self, uid: int) -> bool:
        row = await self.bot.db.one("SELECT COUNT(*) AS n FROM inventory WHERE user_id = ? AND qty > 0 AND item IN "
                                    "('apartment', 'house', 'beach_house', 'mansion')", (uid,))
        return bool(row and row["n"])

    async def add_item(self, uid: int, item: str, qty: int) -> None:
        def work(conn):
            conn.execute("INSERT INTO inventory(user_id, item, qty) VALUES(?, ?, ?) "
                         "ON CONFLICT(user_id, item) DO UPDATE SET qty = qty + excluded.qty", (uid, item, qty))
            conn.execute("DELETE FROM inventory WHERE user_id = ? AND qty <= 0", (uid,))
        await self.bot.db.transaction(work)

    async def trade(self, uid: int, *, money: int = 0, items: dict[str, int] | None = None) -> Optional[int]:
        """Atomically change wallet by `money` and items by `items` (negative = take). Returns the new wallet or None
        when the member doesn't have enough money or items (then nothing changes)."""
        await self.eco.account(uid)
        items = items or {}
        cap = int(cfg("economy", "max_balance", default=1_000_000_000_000))

        def work(conn):
            w = conn.execute("SELECT wallet FROM economy WHERE user_id = ?", (uid,)).fetchone()["wallet"] + money
            if w < 0:
                return None
            for item, q in items.items():
                if q < 0:
                    have = conn.execute("SELECT qty FROM inventory WHERE user_id = ? AND item = ?", (uid, item)).fetchone()
                    if not have or have["qty"] < -q:
                        return None
            conn.execute("UPDATE economy SET wallet = ? WHERE user_id = ?", (min(w, cap), uid))
            for item, q in items.items():
                conn.execute("INSERT INTO inventory(user_id, item, qty) VALUES(?, ?, ?) "
                             "ON CONFLICT(user_id, item) DO UPDATE SET qty = qty + excluded.qty", (uid, item, q))
            conn.execute("DELETE FROM inventory WHERE user_id = ? AND qty <= 0", (uid,))
            return min(w, cap)
        return await self.bot.db.transaction(work)

    async def use_energy(self, uid: int, amount: int) -> Optional[int]:
        """Spend energy. Returns energy left, or None if there isn't enough."""
        row = await self.life(uid)
        if row["energy"] < amount:
            return None
        left = row["energy"] - amount
        await self.bot.db.execute("UPDATE life SET energy = ?, energy_at = CASE WHEN energy >= ? THEN ? ELSE energy_at END "
                                  "WHERE user_id = ?", (left, MAX_ENERGY, time.time(), uid))
        return left

    async def cooldown(self, uid: int, action: str, seconds: float) -> Optional[int]:
        """None when ready (and starts the cooldown), else the unix time it's ready."""
        key = f"cd:{action}:{uid}"
        at = float(await self.bot.db.get(key, 0) or 0)
        if at + seconds > time.time():
            return int(at + seconds)
        await self.bot.db.set(key, time.time())
        return None

    # ================================================================ replies
    async def reply(self, ctx: commands.Context, panel: ui.Panel) -> None:
        view, files = panel.build(timeout=300)
        await ctx.reply(view=view, files=files, mention_author=False)

    async def say(self, ctx: commands.Context, title: str, body: str = "", *, ok: Optional[bool] = None, lines=None,
                  banner: Optional[str] = None) -> None:
        await self.reply(ctx, ui.card(title, body, ok=ok, lines=lines or (), banner=banner, footer=bool(banner)))

    async def tired(self, ctx: commands.Context, need: int) -> None:
        row = await self.life(ctx.author.id)
        await self.say(ctx, "😴 Too tired", f"You need **{need} energy** but only have **{row['energy']}**. "
                       "Eat something (`-eat burger`), `-sleep`, or wait a bit. Food is in the `-store`.", ok=False)

    # ================================================================ -commands
    def commands_panel(self, page: str = "life") -> ui.Panel:
        pages = {
            "life": ("🌴 Life & Jobs", [
                ("`-profile [@member]`", "Your job, energy, home, car and net worth"),
                ("`-jobs` · `-apply <job>` · `-quit`", "See jobs, get hired, quit your job"),
                ("`-work`", "Work a shift at your job (promotions every 10 shifts)"),
                ("`-energy` · `-sleep` · `-eat <food>`", "Energy is used by work and activities"),
                ("`-collect`", "Collect rent from your properties every day"),
                ("`-daily` · `-weekly`", "Free rewards (keep your daily streak!)"),
                ("`-quests` · `-achievements`", "3 new daily quests every day, and badges with cash rewards"),
                ("`-paycheck`", "Money you earn automatically by playing in our ER:LC server (verified players)"),
            ]),
            "crews": ("🏴 Crews & Heists", [
                ("`-crew` · `-crew create <name>`", "Your crew, or start one"),
                ("`-crew invite @member` · `-crew join <name>`", "Invite people · accept an invite"),
                ("`-crew leave` · `-crew kick @member` · `-crew disband`", "Leave, remove a member, close the crew"),
                ("`-crew deposit <amount>` · `-crew withdraw <amount>`", "The crew bank"),
                ("`-crew top`", "Best crews"),
                ("`-heist <store|jewelry|bank|casino>`", "Start a heist — crew members press Join (needs gear from `-store gear`)"),
            ]),
            "activities": ("🎣 Activities", [
                ("`-fish`", "Fish at the Santa Monica Pier and more (needs a Fishing Rod)"),
                ("`-hunt`", "Hunt in the Angeles Forest (needs a Hunting Bow)"),
                ("`-mine`", "Mine for gold and diamonds (needs a Pickaxe)"),
                ("`-dig`", "Dig for treasure and fossils (needs a Shovel)"),
                ("`-search`", "Search somewhere in LA for loose cash (no tool needed)"),
                ("`-beg`", "Ask strangers for spare change"),
                ("`-crime` · `-rob @member`", "Risky ways to make money"),
            ]),
            "shopping": ("🛒 Store & Market", [
                ("`-store [category]` · `-dealership`", "Tools, food, vehicles, ER:LC cars, real estate, education, heist gear"),
                ("`-buy <item> [amount]`", "Buy from the store (also crypto: `-buy btc 5k`)"),
                ("`-sell <item> [amount|all]`", "Sell items to the store (also crypto: `-sell btc all`)"),
                ("`-sellall [fish|hunt|mine|dig]`", "Sell all your catches at once"),
                ("`-inventory [@member]` · `-item <name>`", "Your items · info about an item"),
                ("`-use <item>` · `-giveitem @member <item> [amount]`", "Use or gift items"),
                ("`-market` · `-market sell <item> <amount> <price>`", "Player market: sell to other members"),
                ("`-market buy <id>` · `-market cancel <id>` · `-market mine`", "Buy, cancel, see your listings"),
            ]),
            "money": ("💵 Money, Bank & Crypto", [
                ("`-bal [@member]`", "Wallet, bank, crypto and net worth"),
                ("`-dep <amount>` · `-with <amount>`", "Deposit / withdraw (`all`, `half`, `10k`…)"),
                ("`-pay @member <amount>`", "Send money"),
                ("`-rich`", "Richest members"),
                ("`-crypto` · `-portfolio` · `-chart <coin>`", "Live crypto market (prices move every 5 minutes)"),
                ("`-coinflip <amount> [heads|tails]` · `-slots <amount>`", "Gamble (max 250k a bet)"),
            ]),
        }
        title, rows = pages.get(page, pages["life"])
        p = ui.Panel("economy")
        p.title(f"{ui.e('rules')} Economy Commands · {title}", 2)
        p.quote("Every economy command uses the **`-`** prefix. Pick a category below to see more.")
        p.text("\n".join(f"{cmd}\n-# {desc}" for cmd, desc in rows))
        p.sep()
        p.select(discord.ui.Select(custom_id=ui.cid("life", "cmds"), placeholder="Choose a category", options=[
            discord.SelectOption(label=t.split(" ", 1)[1], value=k, emoji=t.split(" ", 1)[0], default=k == page)
            for k, (t, _) in pages.items()]))
        return p

    @commands.command(name="commands", aliases=["cmds", "ecohelp", "economy", "econ"], description="Every economy command")
    async def commands_cmd(self, ctx: commands.Context):
        await self.reply(ctx, self.commands_panel())

    # ================================================================ profile / energy
    @commands.command(name="profile", aliases=["me", "stats"], description="Your life profile")
    async def profile(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        member = member or ctx.author
        row = await self.life(member.id)
        acc = await self.eco.account(member.id)
        items = await self.inv(member.id)
        job = JOBS.get(row["job"] or "")
        title, bonus = rank_of(row["shifts"] or 0)
        cars = [k for k in items if ITEMS[k]["cat"] in ("vehicle", "dealership")]
        homes = [k for k in items if ITEMS[k]["cat"] == "property"]
        degrees = [k for k in items if ITEMS[k]["cat"] == "education"]
        item_value = sum(ITEMS[k]["value"] * q for k, q in items.items())
        crypto = await self.eco.crypto_value(member.id)
        p = ui.Panel("profile")
        p.title(f"{ui.e('people')} {member.display_name}'s Life", 2)
        job_text = f"{job['emoji']} {title} {job['name']} (+{bonus}% pay)" if job else "Unemployed — see `-jobs`"
        p.quote(f"**Job:** {job_text}\n"
                f"**Shifts worked:** {row['shifts'] or 0:,}\n"
                f"**Energy:** {ui.progress_bar(row['energy'], MAX_ENERGY)} {row['energy']}/{MAX_ENERGY}")
        p.text(f"**Home:** {', '.join(label(k) for k in homes) or 'No home yet'}\n"
               f"**Vehicles:** {', '.join(label(k) for k in cars) or 'None'}\n"
               f"**Education:** {', '.join(ITEMS[k]['emoji'] + ' ' + ITEMS[k]['name'] for k in degrees) or 'None'}")
        p.text(f"**Wallet:** {ui.money(acc['wallet'])} · **Bank:** {ui.money(acc['bank'])}\n"
               f"**Items:** {ui.money(item_value)} · **Crypto:** {ui.money(crypto)}\n"
               f"**Net worth:** {ui.money(acc['wallet'] + acc['bank'] + item_value + crypto)}")
        badges = await self.bot.db.get(f"ach:{member.id}", []) or []
        crew = await self.bot.db.one("SELECT c.name, c.tag FROM crew_members m JOIN crews c ON c.id = m.crew_id WHERE m.user_id = ?",
                                     (member.id,))
        crew_text = f"[{crew['tag']}] {crew['name']}" if crew else "None — see `-crew`"
        p.text(f"**Crew:** {crew_text}\n"
               f"**Achievements:** {' '.join(ACHIEVEMENTS[k][0] for k in badges if k in ACHIEVEMENTS) or 'none yet — see `-achievements`'}")
        await self.reply(ctx, p)

    @commands.command(name="energy", description="How much energy you have")
    async def energy(self, ctx: commands.Context):
        row = await self.life(ctx.author.id)
        speed = "faster at home 🏡" if await self.has_home(ctx.author.id) else "buy a home to recover faster"
        await self.say(ctx, "⚡ Energy", f"{ui.progress_bar(row['energy'], MAX_ENERGY)} **{row['energy']}/{MAX_ENERGY}**\n"
                       f"-# +1 every {ENERGY_REGEN_MINUTES} minutes ({speed}). Eat food or `-sleep` to recover.")

    @commands.command(name="sleep", aliases=["rest"], description="Sleep to get your energy back (every 8 hours)")
    async def sleep(self, ctx: commands.Context):
        home = await self.has_home(ctx.author.id)
        wait = await self.cooldown(ctx.author.id, "sleep", 8 * 3600)
        if wait:
            return await self.say(ctx, "🛏️ Not tired yet", f"You can sleep again <t:{wait}:R>.", ok=False)
        gain = MAX_ENERGY if home else 60
        row = await self.life(ctx.author.id)
        new = min(MAX_ENERGY, row["energy"] + gain)
        await self.bot.db.execute("UPDATE life SET energy = ?, energy_at = ? WHERE user_id = ?", (new, time.time(), ctx.author.id))
        where = "in your own bed 🏡" if home else "on a friend's couch (buy a home for a full night's sleep)"
        await self.say(ctx, "😴 Good night", f"You slept {where}. Energy: **{new}/{MAX_ENERGY}**", ok=True)

    @commands.command(name="eat", aliases=["drink"], description="Eat food to restore energy")
    async def eat(self, ctx: commands.Context, *, food: str = ""):
        key = find_item(food)
        if not key or ITEMS[key]["cat"] != "food":
            mine = [k for k, q in (await self.inv(ctx.author.id)).items() if ITEMS[k]["cat"] == "food"]
            return await self.say(ctx, "What do you want to eat?", "Your food: " + (", ".join(label(k) for k in mine) or
                                  "none — buy some in `-store food`") + "\nUse `-eat <food>`.", ok=False)
        await self._use(ctx, key)

    # ================================================================ jobs
    @commands.command(name="jobs", description="All jobs and what you need for them")
    async def jobs(self, ctx: commands.Context):
        items = await self.inv(ctx.author.id)
        row = await self.life(ctx.author.id)
        p = ui.Panel("jobs")
        p.title(f"{ui.e('staff')} Jobs in Los Angeles", 2)
        p.quote("Get hired with `-apply <job>`, then `-work`. Every 10 shifts you get promoted (+8% pay). "
                "Better jobs need education or a vehicle from the `-store`.")
        lines = []
        for key, j in JOBS.items():
            ok = self.qualified(items, j["needs"])
            mark = "🟢" if row["job"] == key else ("✅" if ok else "🔒")
            lines.append(f"{mark} {j['emoji']} **{j['name']}** — {ui.money(j['pay'][0])}–{ui.money(j['pay'][1])} a shift\n"
                         f"-# Needs: {needs_text(j['needs'])} · `-apply {key}`")
        p.text("\n".join(lines[:7]))
        p.text("\n".join(lines[7:]))
        p.text("-# 🟢 your job · ✅ you can apply · 🔒 you need something first")
        await self.reply(ctx, p)

    @staticmethod
    def qualified(items: dict, needs: list) -> bool:
        return all((any(owns(items, x) for x in n) if isinstance(n, list) else owns(items, n)) for n in needs)

    @commands.command(name="apply", aliases=["hire", "getjob"], description="Apply for a job")
    async def apply(self, ctx: commands.Context, *, job: str = ""):
        key = find_job(job)
        if not key:
            return await self.say(ctx, "Which job?", "See every job with `-jobs`, then `-apply <job>`.", ok=False)
        j = JOBS[key]
        row = await self.life(ctx.author.id)
        if row["job"] == key:
            return await self.say(ctx, "Already hired", f"You already work as a {j['name']}. Use `-work`.", ok=False)
        if not self.qualified(await self.inv(ctx.author.id), j["needs"]):
            return await self.say(ctx, f"🔒 Not qualified for {j['name']}", f"You need: **{needs_text(j['needs'])}**. "
                                  "Get it in the `-store`.", ok=False)
        wait = await self.cooldown(ctx.author.id, "apply", 3600)
        if wait:
            return await self.say(ctx, "Too soon", f"You changed jobs recently. Try again <t:{wait}:R>.", ok=False)
        await self.bot.db.execute("UPDATE life SET job = ?, shifts = 0 WHERE user_id = ?", (key, ctx.author.id))
        await self.say(ctx, f"{j['emoji']} You're hired!", f"Welcome to the team, **Trainee {j['name']}**. Use `-work` to start "
                       "your first shift.", ok=True)

    @commands.command(name="quit", aliases=["resign"], description="Quit your job")
    async def quit_job(self, ctx: commands.Context):
        row = await self.life(ctx.author.id)
        if not row["job"]:
            return await self.say(ctx, "No job", "You're already unemployed.", ok=False)
        await self.bot.db.execute("UPDATE life SET job = NULL, shifts = 0 WHERE user_id = ?", (ctx.author.id,))
        await self.say(ctx, "👋 You quit", f"You left your job as {JOBS.get(row['job'], {}).get('name', 'worker')}.")

    @commands.command(name="work", aliases=["shift"], description="Work a shift at your job")
    async def work(self, ctx: commands.Context):
        uid = ctx.author.id
        row = await self.life(uid)
        minutes = float(cfg("economy", "work_cooldown_minutes", default=30))
        boosted = await self.bot.db.get(f"boost:work:{uid}")
        if not boosted:
            key = f"cd:work:{uid}"
            at = float(await self.bot.db.get(key, 0) or 0)
            if at + minutes * 60 > time.time():
                return await self.say(ctx, "⏰ Shift over", f"You can work again <t:{int(at + minutes * 60)}:R>. "
                                      "An ⚡ Energy Drink skips the wait.", ok=False)
        if await self.use_energy(uid, 20) is None:
            return await self.tired(ctx, 20)
        await self.bot.db.set(f"cd:work:{uid}", time.time())
        await self.bot.db.delete(f"boost:work:{uid}")
        job = JOBS.get(row["job"] or "")
        if not job:
            pay = random.randint(60, 160)
            await self.trade(uid, money=pay)
            await self.say(ctx, "🧹 Odd jobs", f"You don't have a job, so you mowed lawns and earned {ui.money(pay)}. "
                           "Get a real job with `-jobs`.", ok=True)
            return await self.track(ctx, "work")
        shifts = (row["shifts"] or 0) + 1
        title, bonus = rank_of(shifts)
        car = max((ITEMS[k].get("bonus", 0) for k in await self.inv(uid) if ITEMS[k]["cat"] in ("vehicle", "dealership")), default=0)
        base = random.randint(*job["pay"])
        pay = int(base * (1 + (bonus + car) / 100))
        await self.bot.db.execute("UPDATE life SET shifts = ? WHERE user_id = ?", (shifts, uid))
        wallet = await self.trade(uid, money=pay)
        lines = [f"**Pay:** {ui.money(pay)}" + (f" (+{bonus}% rank, +{car}% vehicle)" if bonus or car else ""),
                 f"**Wallet:** {ui.money(wallet or 0)}"]
        promoted = shifts % 10 == 0 and shifts // 10 < len(RANKS)
        if promoted:
            lines.append(f"🎉 **Promoted to {title} {job['name']}!** (+8% pay)")
        await self.say(ctx, f"{job['emoji']} {title} {job['name']}", f"You {random.choice(job['lines'])}.", ok=True, lines=lines)
        await self.track(ctx, "work")
        if promoted and title == RANKS[-1]:
            await self.track(ctx, "director")

    # ================================================================ activities
    async def activity(self, ctx: commands.Context, kind: str) -> None:
        uid = ctx.author.id
        tool, energy, cd, table = ACTIVITIES[kind]
        if not await self.has(uid, tool):
            return await self.say(ctx, f"You need a {ITEMS[tool]['name']}", f"Buy one with `-buy {tool}` "
                                  f"({ui.money(ITEMS[tool]['price'])}).", ok=False)
        wait = await self.cooldown(uid, kind, cd)
        if wait:
            return await self.say(ctx, "Slow down", f"You can {kind} again <t:{wait}:R>.", ok=False)
        if await self.use_energy(uid, energy) is None:
            await self.bot.db.delete(f"cd:{kind}:{uid}")
            return await self.tired(ctx, energy)
        place = random.choice(PLACES[kind])
        item = random.choices([i for i, _ in table], weights=[w for _, w in table])[0]
        verb = {"fish": "went fishing at", "hunt": "went hunting in", "mine": "went mining in", "dig": "dug around"}[kind]
        if item is None:
            text = f"You {verb} {place} but came back with nothing."
            got = None
        else:
            qty = 1 if ITEMS[item]["value"] >= 300 else random.randint(1, 3)
            await self.add_item(uid, item, qty)
            text = f"You {verb} {place} and got {label(item, qty)} (worth {ui.money(ITEMS[item]['value'] * qty)})!"
            got = item
        broke = random.random() < 0.03
        if broke:
            await self.add_item(uid, tool, -1)
            text += f"\n💥 Your {ITEMS[tool]['name']} broke! Buy a new one in the `-store`."
        rare = got and ITEMS[got]["value"] >= 1_000
        title = {"fish": "🎣 Fishing", "hunt": "🏹 Hunting", "mine": "⛏️ Mining", "dig": "🪏 Digging"}[kind]
        await self.say(ctx, title + (" — RARE FIND!" if rare else ""), text, ok=True if got else None,
                       lines=["-# Sell it with `-sell <item>` or `-sellall`, or list it on the `-market`."])
        await self.track(ctx, kind)
        if got in ("golden_fish", "treasure"):
            await self.track(ctx, got)

    @commands.command(name="fish", description="Go fishing (needs a Fishing Rod)")
    async def fish(self, ctx: commands.Context):
        await self.activity(ctx, "fish")

    @commands.command(name="hunt", description="Go hunting (needs a Hunting Bow)")
    async def hunt(self, ctx: commands.Context):
        await self.activity(ctx, "hunt")

    @commands.command(name="mine", description="Go mining (needs a Pickaxe)")
    async def mine(self, ctx: commands.Context):
        await self.activity(ctx, "mine")

    @commands.command(name="dig", description="Dig for treasure (needs a Shovel)")
    async def dig(self, ctx: commands.Context):
        await self.activity(ctx, "dig")

    @commands.command(name="search", description="Search somewhere in LA for loose cash")
    async def search(self, ctx: commands.Context):
        uid = ctx.author.id
        wait = await self.cooldown(uid, "search", 60)
        if wait:
            return await self.say(ctx, "Slow down", f"You can search again <t:{wait}:R>.", ok=False)
        if await self.use_energy(uid, 5) is None:
            return await self.tired(ctx, 5)
        spot = random.choice(["the couch cushions", "a parking lot in Koreatown", "under a bench at Echo Park",
                              "the Hollywood Walk of Fame", "a laundromat in Glendale", "the beach at Santa Monica",
                              "an old jacket", "the LA Metro station"])
        if random.random() < 0.25:
            await self.say(ctx, "🔎 Search", f"You searched {spot} and found nothing.")
            return await self.track(ctx, "search")
        n = random.randint(20, 180) * (2 if await self.has(uid, "phone") else 1)
        await self.trade(uid, money=n)
        await self.say(ctx, "🔎 Search", f"You searched {spot} and found {ui.money(n)}!", ok=True)
        await self.track(ctx, "search")

    @commands.command(name="beg", description="Ask strangers for spare change")
    async def beg(self, ctx: commands.Context):
        wait = await self.cooldown(ctx.author.id, "beg", 45)
        if wait:
            return await self.say(ctx, "Slow down", f"You can beg again <t:{wait}:R>.", ok=False)
        if random.random() < 0.35:
            return await self.say(ctx, "🙅 No luck", random.choice(["A tourist pretended not to see you.",
                                                                    "Someone gave you a flyer instead of money."]))
        n = random.randint(5, 75)
        await self.trade(ctx.author.id, money=n)
        who = random.choice(["A surfer", "A Dodgers fan", "A food truck owner", "A movie producer", "A tourist from Ohio"])
        await self.say(ctx, "🪙 Spare change", f"{who} gave you {ui.money(n)}.", ok=True)

    # ================================================================ store
    def store_panel(self, cat: str = "tool") -> ui.Panel:
        cat = cat if cat in STORE_CATS else "tool"
        emoji, name, desc = STORE_CATS[cat]
        p = ui.Panel("store")
        p.title(f"{emoji} California Store · {name}", 2)
        p.quote(f"{desc}. Buy with `-buy <item> [amount]`.")
        rows = [f"{it['emoji']} **{it['name']}** — {ui.money(it['price'])}\n-# {it.get('desc', '')} · `-buy {k}`"
                for k, it in ITEMS.items() if it["cat"] == cat and it.get("price")]
        p.text("\n".join(rows))
        p.sep()
        p.select(discord.ui.Select(custom_id=ui.cid("life", "store"), placeholder="Browse another section", options=[
            discord.SelectOption(label=n, value=k, emoji=e, description=d[:100], default=k == cat)
            for k, (e, n, d) in STORE_CATS.items()]))
        return p

    @commands.command(name="store", aliases=["shop"], description="The store")
    async def store(self, ctx: commands.Context, category: str = "tool"):
        q = category.lower().rstrip("s")
        cat = next((k for k, (_, n, _) in STORE_CATS.items() if q in (k, n.lower().rstrip("s")) or q in n.lower()), "tool")
        await self.reply(ctx, self.store_panel(cat))

    @commands.command(name="item", aliases=["iteminfo"], description="Info about an item")
    async def item(self, ctx: commands.Context, *, name: str = ""):
        key = find_item(name)
        if not key:
            return await self.say(ctx, "Unknown item", "Check the `-store` or your `-inventory`.", ok=False)
        it = ITEMS[key]
        lines = [f"**Category:** {it['cat'].title()}", f"**Store price:** {ui.money(it['price']) if it.get('price') else 'not sold'}",
                 f"**Sells for:** {ui.money(it['value'])}", f"**You own:** {await self.has(ctx.author.id, key):,}"]
        await self.say(ctx, f"{it['emoji']} {it['name']}", it.get("desc", ""), lines=lines)

    @commands.command(name="buy", aliases=["purchase"], description="Buy from the store (or crypto)")
    async def buy(self, ctx: commands.Context, *args: str):
        if not args:
            return await self.say(ctx, "Buy what?", "`-buy <item> [amount]` — see the `-store`. Crypto: `-buy btc 5k`.", ok=False)
        eco = self.eco
        coin = eco._coin(args[0]) if hasattr(eco, "_coin") else None
        if coin and len(args) >= 2:
            return await eco.buy.callback(eco, ctx, args[0], args[1])
        amount = 1
        if len(args) > 1 and re.fullmatch(r"\d+", args[-1]):
            amount, args = max(1, min(int(args[-1]), 1000)), args[:-1]
        key = find_item(" ".join(args))
        if not key or not ITEMS[key].get("price"):
            return await self.say(ctx, "Not in the store", "Check the `-store` for what you can buy.", ok=False)
        it = ITEMS[key]
        if it["cat"] == "education":
            amount = 1
            if await self.has(ctx.author.id, key):
                return await self.say(ctx, "Already done", f"You already have your {it['name']}.", ok=False)
        cost = it["price"] * amount
        wallet = await self.trade(ctx.author.id, money=-cost, items={key: amount})
        if wallet is None:
            acc = await self.eco.account(ctx.author.id)
            return await self.say(ctx, "Not enough money", f"{label(key, amount)} costs {ui.money(cost)}. You have "
                                  f"{ui.money(acc['wallet'])} in your wallet (`-with` to take money out of the bank).", ok=False)
        extra = ""
        if it["cat"] == "education":
            unlocked = [j["name"] for j in JOBS.values() if any(n == key for n in j["needs"])]
            extra = f"\n🎓 You graduated! This unlocks: **{', '.join(unlocked)}** — see `-jobs`." if unlocked else ""
        elif it["cat"] == "property":
            extra = f"\n🏡 It earns {ui.money(it['income'])} a day — use `-collect`."
        await self.say(ctx, "🛒 Purchased", f"You bought {label(key, amount)} for {ui.money(cost)}.{extra}", ok=True,
                       lines=[f"**Wallet:** {ui.money(wallet)}"])
        if it["cat"] in ("property", "vehicle", "dealership"):
            await self.track(ctx, "buy", 0)

    @commands.command(name="sell", description="Sell items to the store (or crypto)")
    async def sell(self, ctx: commands.Context, *args: str):
        if not args:
            return await self.say(ctx, "Sell what?", "`-sell <item> [amount|all]` · `-sellall` · crypto: `-sell btc all`", ok=False)
        eco = self.eco
        coin = eco._coin(args[0]) if hasattr(eco, "_coin") else None
        if coin:
            return await eco.sell.callback(eco, ctx, args[0], args[1] if len(args) > 1 else "all")
        amount_raw = "1"
        if len(args) > 1 and (re.fullmatch(r"\d+", args[-1]) or args[-1].lower() in ("all", "half")):
            amount_raw, args = args[-1], args[:-1]
        key = find_item(" ".join(args))
        if not key:
            return await self.say(ctx, "Unknown item", "Check your `-inventory`.", ok=False)
        have = await self.has(ctx.author.id, key)
        qty = parse_amount(amount_raw, have) if amount_raw.lower() in ("all", "half") else int(amount_raw)
        if have <= 0 or qty <= 0 or qty > have:
            return await self.say(ctx, "You don't have that", f"You own {have:,} {ITEMS[key]['name']}.", ok=False)
        if ITEMS[key]["value"] <= 0:
            return await self.say(ctx, "Can't sell that", f"{ITEMS[key]['name']} can't be sold.", ok=False)
        total = ITEMS[key]["value"] * qty
        wallet = await self.trade(ctx.author.id, money=total, items={key: -qty})
        if wallet is None:
            return await self.say(ctx, "Try again", "Your inventory changed.", ok=False)
        await self.say(ctx, "💰 Sold", f"You sold {label(key, qty)} for {ui.money(total)}.", ok=True,
                       lines=[f"**Wallet:** {ui.money(wallet)}"])
        await self.track(ctx, "sell", total)

    @commands.command(name="sellall", description="Sell all your catches (fish, hunt, mine, dig)")
    async def sellall(self, ctx: commands.Context, kind: str = ""):
        kinds = {kind.lower()} if kind.lower() in ("fish", "hunt", "mine", "dig") else {"fish", "hunt", "mine", "dig"}
        items = {k: q for k, q in (await self.inv(ctx.author.id)).items() if ITEMS[k]["cat"] in kinds}
        if not items:
            return await self.say(ctx, "Nothing to sell", "Go `-fish`, `-hunt`, `-mine` or `-dig` first.", ok=False)
        total = sum(ITEMS[k]["value"] * q for k, q in items.items())
        wallet = await self.trade(ctx.author.id, money=total, items={k: -q for k, q in items.items()})
        if wallet is None:
            return await self.say(ctx, "Try again", "Your inventory changed.", ok=False)
        await self.say(ctx, "💰 Sold everything", "\n".join(label(k, q) for k, q in items.items()), ok=True,
                       lines=[f"**Total:** {ui.money(total)}", f"**Wallet:** {ui.money(wallet)}"])
        await self.track(ctx, "sell", total)

    @commands.command(name="inventory", aliases=["inv", "items", "bag"], description="Your items")
    async def inventory(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        member = member or ctx.author
        items = await self.inv(member.id)
        p = ui.Panel("inventory")
        p.title(f"🎒 {member.display_name}'s Inventory", 2)
        if not items:
            p.quote("Empty! Visit the `-store`, or go `-fish`, `-hunt`, `-mine` and `-dig`.")
            return await self.reply(ctx, p)
        groups = {}
        for k, q in sorted(items.items(), key=lambda kv: -ITEMS[kv[0]]["value"] * kv[1]):
            groups.setdefault(ITEMS[k]["cat"], []).append(f"{label(k, q)} · {ui.money(ITEMS[k]['value'] * q)}")
        names = {"tool": "🧰 Tools", "food": "🍔 Food", "vehicle": "🚗 Vehicles", "dealership": "🚙 ER:LC Cars", "gear": "🎭 Heist Gear",
                 "property": "🏡 Real Estate",
                 "education": "🎓 Education", "misc": "🎁 Extras", "fish": "🐟 Fish", "hunt": "🦌 Hunting",
                 "mine": "⛏️ Mining", "dig": "🪏 Finds"}
        for cat, rows in groups.items():
            p.text(f"**{names.get(cat, cat)}**\n" + "\n".join(rows[:12]))
        p.text(f"-# Total value: {ui.money(sum(ITEMS[k]['value'] * q for k, q in items.items()))}")
        await self.reply(ctx, p)

    @commands.command(name="giveitem", aliases=["gift"], description="Give an item to someone")
    async def giveitem(self, ctx: commands.Context, member: discord.Member, *args: str):
        if member.bot or member.id == ctx.author.id:
            return await self.say(ctx, "Invalid member", "Pick someone else.", ok=False)
        qty = 1
        if args and re.fullmatch(r"\d+", args[-1]):
            qty, args = max(1, int(args[-1])), args[:-1]
        key = find_item(" ".join(args))
        if not key or ITEMS[key]["cat"] == "education":
            return await self.say(ctx, "Can't give that", "Pick an item from your `-inventory` (education can't be given).", ok=False)
        if await self.trade(ctx.author.id, items={key: -qty}) is None:
            return await self.say(ctx, "You don't have that", "Check your `-inventory`.", ok=False)
        await self.add_item(member.id, key, qty)
        await self.say(ctx, "🎁 Gift sent", f"{ctx.author.mention} gave {member.mention} {label(key, qty)}.", ok=True)

    # ================================================================ using items
    @commands.command(name="use", aliases=["open"], description="Use an item (food, lottery ticket, mystery box…)")
    async def use(self, ctx: commands.Context, *, name: str = ""):
        key = find_item(name)
        if not key:
            return await self.say(ctx, "Use what?", "`-use <item>` — e.g. `-use energy drink`, `-use lottery`, `-use box`.", ok=False)
        await self._use(ctx, key)

    async def _use(self, ctx: commands.Context, key: str) -> None:
        uid = ctx.author.id
        it = ITEMS[key]
        if it["cat"] == "food":
            if await self.trade(uid, items={key: -1}) is None:
                return await self.say(ctx, f"No {it['name']}", f"Buy one with `-buy {key}`.", ok=False)
            row = await self.life(uid)
            new = min(MAX_ENERGY, row["energy"] + it["energy"])
            await self.bot.db.execute("UPDATE life SET energy = ?, energy_at = ? WHERE user_id = ?", (new, time.time(), uid))
            extra = ""
            if key == "energy_drink":
                await self.bot.db.set(f"boost:work:{uid}", 1)
                extra = " Your next `-work` has no wait."
            await self.say(ctx, f"{it['emoji']} Yum!", f"You had a {it['name']}. Energy: **{new}/{MAX_ENERGY}**.{extra}", ok=True)
            return await self.track(ctx, "eat")
        if key == "lottery_ticket":
            if await self.trade(uid, items={key: -1}) is None:
                return await self.say(ctx, "No ticket", "Buy one with `-buy lottery`.", ok=False)
            roll = random.random()
            prize = 100_000 if roll < 0.004 else 10_000 if roll < 0.02 else 1_000 if roll < 0.10 else 300 if roll < 0.30 else 0
            if prize:
                await self.trade(uid, money=prize)
                title = "🎰 JACKPOT!!!" if prize == 100_000 else "🎟️ Winner!"
                return await self.say(ctx, title, f"You scratched your ticket and won {ui.money(prize)}!", ok=True)
            return await self.say(ctx, "🎟️ No luck", "Not a winner this time. Maybe the next one!")
        if key == "mystery_box":
            if await self.trade(uid, items={key: -1}) is None:
                return await self.say(ctx, "No box", "Buy one with `-buy box`.", ok=False)
            pool = [k for k, i in ITEMS.items() if i["cat"] in ("tool", "food", "fish", "mine", "dig") and i["value"] > 0]
            if random.random() < 0.35:
                n = random.randint(500, 6_000)
                await self.trade(uid, money=n)
                return await self.say(ctx, "🎁 Mystery Box", f"Inside was {ui.money(n)} in cash!", ok=True)
            got = random.choice(pool)
            await self.add_item(uid, got, 1)
            return await self.say(ctx, "🎁 Mystery Box", f"Inside was {label(got)}!", ok=True)
        hints = {"tool": "Tools are used automatically by `-fish`, `-hunt`, `-mine`, `-dig` and your job.",
                 "vehicle": "Your best vehicle boosts your `-work` pay automatically.",
                 "dealership": "Your best car boosts your `-work` pay, and some let you drive them in game.",
                 "gear": "Heist gear is used automatically by `-heist` (see `-crew`).",
                 "property": "Properties earn money every day — use `-collect`.",
                 "education": "Education unlocks jobs — see `-jobs`."}
        await self.say(ctx, it["emoji"] + " " + it["name"], hints.get(it["cat"], "This item can be sold with `-sell`."))

    # ================================================================ property income
    @commands.command(name="collect", aliases=["rent"], description="Collect rent from your properties")
    async def collect(self, ctx: commands.Context):
        uid = ctx.author.id
        props = {k: q for k, q in (await self.inv(uid)).items() if ITEMS[k]["cat"] == "property"}
        if not props:
            return await self.say(ctx, "No properties", "Buy one in `-store property` to earn rent every day.", ok=False)
        wait = await self.cooldown(uid, "collect", 24 * 3600)
        if wait:
            return await self.say(ctx, "Already collected", f"Your tenants pay again <t:{wait}:R>.", ok=False)
        total = sum(ITEMS[k]["income"] * q for k, q in props.items())
        wallet = await self.trade(uid, money=total)
        await self.say(ctx, "🏡 Rent collected", "\n".join(f"{label(k, q)} · {ui.money(ITEMS[k]['income'] * q)}" for k, q in props.items()),
                       ok=True, lines=[f"**Total:** {ui.money(total)}", f"**Wallet:** {ui.money(wallet or 0)}"])
        await self.track(ctx, "collect", 0)

    # ================================================================ slots
    @commands.command(name="slots", aliases=["slot"], description="Play the slot machine")
    async def slots(self, ctx: commands.Context, amount: str = ""):
        acc = await self.eco.account(ctx.author.id)
        try:
            bet = parse_amount(amount, acc["wallet"])
        except ValueError as e:
            return await self.say(ctx, "Invalid bet", f"{e} Example: `-slots 500`", ok=False)
        bet = min(bet, 250_000)
        if bet <= 0 or bet > acc["wallet"]:
            return await self.say(ctx, "Not enough money", f"You have {ui.money(acc['wallet'])} in your wallet.", ok=False)
        wait = await self.cooldown(ctx.author.id, "slots", 8)
        if wait:
            return await self.say(ctx, "Slow down", f"Spin again <t:{wait}:R>.", ok=False)
        reel = ["🍒", "🍋", "🍊", "🍇", "🔔", "⭐", "💎"]
        weights = [30, 25, 20, 12, 7, 4, 2]
        spin = random.choices(reel, weights=weights, k=3)
        if spin[0] == spin[1] == spin[2]:
            mult = {"💎": 25, "⭐": 12, "🔔": 8, "🍇": 5}.get(spin[0], 3)
        elif len(set(spin)) == 2:
            mult = 1.5
        else:
            mult = 0
        win = int(bet * mult) - bet
        wallet = await self.trade(ctx.author.id, money=win)
        if wallet is None:
            return await self.say(ctx, "Not enough money", "Your wallet changed.", ok=False)
        result = f"You won {ui.money(win)}!" if win > 0 else "You lost your bet." if win < 0 else "You got your bet back."
        await self.say(ctx, "🎰 Slots", f"**[ {' | '.join(spin)} ]**\n{result}", ok=win > 0,
                       lines=[f"**Wallet:** {ui.money(wallet)}"])

    # ================================================================ player market
    @commands.group(name="market", aliases=["mkt", "playermarket"], invoke_without_command=True,
                    description="Player market: buy and sell items with other members")
    async def market(self, ctx: commands.Context, page: int = 1):
        rows = await self.bot.db.all("SELECT * FROM market_listings ORDER BY id DESC LIMIT 60")
        rows = [r for r in rows if r["item"] in ITEMS]
        per = 12
        page = max(1, min(page, max(1, -(-len(rows) // per))))
        p = ui.Panel("player_market")
        p.title(f"{ui.e('money')} Player Market", 2)
        p.quote("Buy items from other members — often cheaper than the store, or rare catches you can't buy anywhere.\n"
                "`-market buy <id>` · `-market sell <item> <amount> <price>` · `-market cancel <id>` · `-market mine`")
        shown = rows[(page - 1) * per: page * per]
        p.text("\n".join(f"`#{r['id']}` {label(r['item'], r['qty'])} — **{ui.money(r['price'])}** · <@{r['seller_id']}>"
                         for r in shown) or "No listings yet. Be the first: `-market sell <item> <amount> <price>`")
        if len(rows) > per:
            p.text(f"-# Page {page} · `-market {page + 1}` for more")
        p.text(f"-# A {int(self.fee() * 100)}% market fee is taken from each sale.")
        await self.reply(ctx, p)

    @staticmethod
    def fee() -> float:
        return float(cfg("economy", "market_fee", default=0.05))

    @market.command(name="sell", aliases=["list"])
    async def market_sell(self, ctx: commands.Context, *args: str):
        if len(args) < 3 or not re.fullmatch(r"\d+", args[-2]):
            return await self.say(ctx, "How to sell", "`-market sell <item> <amount> <price>` — e.g. `-market sell shark 1 2500`", ok=False)
        try:
            price = parse_amount(args[-1], 10**12)
        except ValueError:
            return await self.say(ctx, "Invalid price", "Example: `-market sell diamond 2 6k`", ok=False)
        qty = int(args[-2])
        key = find_item(" ".join(args[:-2]))
        if not key or ITEMS[key]["cat"] == "education" or qty <= 0 or price <= 0:
            return await self.say(ctx, "Can't list that", "Pick an item from your `-inventory` (not education).", ok=False)
        mine = await self.bot.db.one("SELECT COUNT(*) AS n FROM market_listings WHERE seller_id = ?", (ctx.author.id,))
        if mine and mine["n"] >= 10:
            return await self.say(ctx, "Too many listings", "You can have 10 listings at once. `-market cancel <id>` one.", ok=False)
        if await self.trade(ctx.author.id, items={key: -qty}) is None:
            return await self.say(ctx, "You don't have that", "Check your `-inventory`.", ok=False)
        lid = await self.bot.db.execute("INSERT INTO market_listings(seller_id, item, qty, price, created_at) VALUES(?,?,?,?,?)",
                                        (ctx.author.id, key, qty, price, time.time()))
        await self.say(ctx, "📦 Listed", f"Listing `#{lid}`: {label(key, qty)} for {ui.money(price)}.", ok=True)

    @market.command(name="buy")
    async def market_buy(self, ctx: commands.Context, listing: int):
        buyer = ctx.author.id
        row = await self.bot.db.one("SELECT * FROM market_listings WHERE id = ?", (listing,))
        if not row:
            return await self.say(ctx, "Not found", "That listing is gone. See the `-market`.", ok=False)
        if row["seller_id"] == buyer:
            return await self.say(ctx, "That's yours", "Use `-market cancel` to take it back.", ok=False)
        await self.eco.account(buyer)
        await self.eco.account(row["seller_id"])
        fee = self.fee()

        def work(conn):
            r = conn.execute("SELECT * FROM market_listings WHERE id = ?", (listing,)).fetchone()
            if not r:
                return "gone"
            w = conn.execute("SELECT wallet FROM economy WHERE user_id = ?", (buyer,)).fetchone()["wallet"]
            if w < r["price"]:
                return "money"
            conn.execute("DELETE FROM market_listings WHERE id = ?", (listing,))
            conn.execute("UPDATE economy SET wallet = wallet - ? WHERE user_id = ?", (r["price"], buyer))
            conn.execute("UPDATE economy SET wallet = wallet + ? WHERE user_id = ?", (int(r["price"] * (1 - fee)), r["seller_id"]))
            conn.execute("INSERT INTO inventory(user_id, item, qty) VALUES(?, ?, ?) "
                         "ON CONFLICT(user_id, item) DO UPDATE SET qty = qty + excluded.qty", (buyer, r["item"], r["qty"]))
            return "ok"
        result = await self.bot.db.transaction(work)
        if result == "gone":
            return await self.say(ctx, "Too late", "Someone else bought it.", ok=False)
        if result == "money":
            return await self.say(ctx, "Not enough money", f"It costs {ui.money(row['price'])}. Withdraw with `-with`.", ok=False)
        await self.say(ctx, "🤝 Deal!", f"You bought {label(row['item'], row['qty'])} from <@{row['seller_id']}> "
                       f"for {ui.money(row['price'])}.", ok=True)
        await self.stat_add(row["seller_id"], "market_sales", 1)
        await self.check_achievements(row["seller_id"])
        seller = self.bot.get_user(row["seller_id"])
        if seller:
            try:
                await seller.send(f"🤝 Your market listing `#{listing}` ({ITEMS[row['item']]['name']} ×{row['qty']}) sold for "
                                  f"{ui.money(int(row['price'] * (1 - fee)))} after the fee.")
            except discord.HTTPException:
                pass

    @market.command(name="cancel", aliases=["remove"])
    async def market_cancel(self, ctx: commands.Context, listing: int):
        row = await self.bot.db.one("SELECT * FROM market_listings WHERE id = ?", (listing,))
        if not row or (row["seller_id"] != ctx.author.id and not await self.bot.is_staff(ctx.author)):
            return await self.say(ctx, "Not found", "You can only cancel your own listings.", ok=False)
        await self.bot.db.execute("DELETE FROM market_listings WHERE id = ?", (listing,))
        await self.add_item(row["seller_id"], row["item"], row["qty"])
        await self.say(ctx, "↩️ Listing cancelled", f"{label(row['item'], row['qty'])} went back to the seller's inventory.", ok=True)

    @market.command(name="mine", aliases=["my", "me"])
    async def market_mine(self, ctx: commands.Context):
        rows = await self.bot.db.all("SELECT * FROM market_listings WHERE seller_id = ? ORDER BY id DESC", (ctx.author.id,))
        await self.say(ctx, "📦 Your listings", "\n".join(f"`#{r['id']}` {label(r['item'], r['qty'])} — {ui.money(r['price'])}"
                                                          for r in rows if r["item"] in ITEMS) or "You have no listings.")

    # ================================================================ quests & achievements
    async def stat_add(self, uid: int, key: str, n: float = 1) -> dict:
        stats = await self.bot.db.get(f"lstats:{uid}", {}) or {}
        if n:
            stats[key] = stats.get(key, 0) + n
            await self.bot.db.set(f"lstats:{uid}", stats)
        return stats

    async def quest_state(self, uid: int) -> dict:
        day = datetime.date.today().isoformat()
        st = await self.bot.db.get(f"quests:{uid}", {}) or {}
        if st.get("day") != day:
            rnd = random.Random(f"{uid}:{day}")
            picks = rnd.sample(list(QUESTS), 3)
            qs = []
            for k in picks:
                lo, hi = QUESTS[k][2]
                target = rnd.randint(lo, hi) if k != "sell" else rnd.randrange(lo, hi + 1, 500)
                reward = int(target * QUESTS[k][3]) if k == "sell" else target * QUESTS[k][3]
                qs.append({"k": k, "target": target, "prog": 0, "reward": reward, "done": False})
            st = {"day": day, "list": qs, "bonus": False}
            await self.bot.db.set(f"quests:{uid}", st)
        return st

    async def track(self, ctx: commands.Context, action: str, n: float = 1) -> None:
        """Count an action for daily quests and achievements, pay rewards and tell the member."""
        uid = ctx.author.id
        stats = await self.stat_add(uid, action, n)
        msgs = []
        st = await self.quest_state(uid)
        changed = False
        for q in st["list"]:
            if q["k"] == action and not q["done"]:
                q["prog"] = min(q["target"], q["prog"] + n)
                changed = True
                if q["prog"] >= q["target"]:
                    q["done"] = True
                    await self.trade(uid, money=q["reward"])
                    stats = await self.stat_add(uid, "quests", 1)
                    goal = QUESTS[q["k"]][1].format(n=f"{q['target']:,}")
                    msgs.append(f"📜 **Quest complete:** {goal} — +{ui.money(q['reward'])}")
        if changed and all(q["done"] for q in st["list"]) and not st.get("bonus"):
            st["bonus"] = True
            bonus = int(cfg("economy", "quest_bonus", default=2500))
            await self.trade(uid, money=bonus)
            msgs.append(f"🎉 **All daily quests done!** Bonus +{ui.money(bonus)}")
        if changed:
            await self.bot.db.set(f"quests:{uid}", st)
        msgs += await self.check_achievements(uid, stats, check_worth=action in ("sell", "work", "collect", "buy"))
        if msgs:
            await self.say(ctx, "🏆 Nice!", "\n".join(msgs), ok=True)

    async def check_achievements(self, uid: int, stats: Optional[dict] = None, *, check_worth: bool = False) -> list[str]:
        have = set(await self.bot.db.get(f"ach:{uid}", []) or [])
        if len(have) >= len(ACHIEVEMENTS):
            return []
        stats = dict(stats if stats is not None else await self.bot.db.get(f"lstats:{uid}", {}) or {})
        items = await self.inv(uid)
        stats["property"] = sum(q for k, q in items.items() if ITEMS[k]["cat"] == "property")
        stats["vehicles"] = sum(1 for k in items if ITEMS[k]["cat"] in ("vehicle", "dealership"))
        if check_worth and "millionaire" not in have:
            acc = await self.eco.account(uid)
            stats["networth"] = (acc["wallet"] + acc["bank"] + sum(ITEMS[k]["value"] * q for k, q in items.items())
                                 + await self.eco.crypto_value(uid))
        out = []
        for key, (emoji, name, how, stat, need, reward) in ACHIEVEMENTS.items():
            if key not in have and stats.get(stat, 0) >= need:
                have.add(key)
                await self.trade(uid, money=reward)
                out.append(f"{emoji} **Achievement unlocked: {name}** — {how}. +{ui.money(reward)}")
        if out:
            await self.bot.db.set(f"ach:{uid}", sorted(have))
        return out

    @commands.command(name="quests", aliases=["quest", "dailies"], description="Your 3 daily quests")
    async def quests(self, ctx: commands.Context):
        st = await self.quest_state(ctx.author.id)
        p = ui.Panel("quests")
        p.title(f"📜 {ctx.author.display_name}'s Daily Quests", 2)
        rows = []
        for q in st["list"]:
            emoji, text, _, _ = QUESTS[q["k"]]
            mark = ui.e("check") if q["done"] else emoji
            goal = text.format(n=f"{q['target']:,}")
            rows.append(f"{mark} **{goal}** — {ui.money(q['reward'])}\n"
                        f"{ui.progress_bar(q['prog'], q['target'])} {int(q['prog']):,}/{q['target']:,}")
        p.text("\n".join(rows))
        tomorrow = int(datetime.datetime.combine(datetime.date.today() + datetime.timedelta(days=1), datetime.time()).timestamp())
        p.text(f"-# Finish all three for a {ui.money(cfg('economy', 'quest_bonus', default=2500))} bonus · new quests <t:{tomorrow}:R>")
        await self.reply(ctx, p)

    @commands.command(name="achievements", aliases=["badges", "ach"], description="Achievements you've unlocked")
    async def achievements(self, ctx: commands.Context, member: Optional[discord.Member] = None):
        member = member or ctx.author
        if member.id == ctx.author.id:
            msgs = await self.check_achievements(member.id, check_worth=True)
            if msgs:
                await self.say(ctx, "🏆 Nice!", "\n".join(msgs), ok=True)
        have = set(await self.bot.db.get(f"ach:{member.id}", []) or [])
        p = ui.Panel("achievements")
        p.title(f"🏆 {member.display_name}'s Achievements · {len(have)}/{len(ACHIEVEMENTS)}", 2)
        p.text("\n".join(f"{emoji if k in have else '🔒'} **{name}** — {how} · {ui.money(reward)}"
                         for k, (emoji, name, how, _, _, reward) in ACHIEVEMENTS.items()))
        await self.reply(ctx, p)

    @commands.command(name="dealership", aliases=["dealer", "cars"], description="Buy ER:LC cars")
    async def dealership(self, ctx: commands.Context):
        await self.reply(ctx, self.store_panel("dealership"))

    # ================================================================ components
    async def on_component(self, interaction: discord.Interaction, args: list[str]) -> None:
        action = args[0] if args else ""
        value = ((interaction.data or {}).get("values") or [""])[0]
        if action == "store":
            panel = self.store_panel(value)
        elif action == "cmds":
            panel = self.commands_panel(value)
        else:
            return await interaction.response.defer()
        view, files = panel.build(timeout=300)
        await interaction.response.edit_message(view=view, attachments=files)


async def setup(bot: CSRPBot):
    await bot.add_cog(Life(bot))
