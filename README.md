<p align="center"><img src="assets/banners/csrp_stripes.png" alt="California State Roleplay" width="720"></p>

# California State Roleplay — Discord Bot

An all-in-one ER:LC bot built for **one server: California State Roleplay**. Every panel is a modern Components V2 container with a CSRP banner on top and the *"Experience More in California"* strip at the bottom.

**Includes the dispatch system from Hive Dispatch | ERLC** (text dispatch, 911 calls, units, BOLOs; no website and no voice).

---

## Features

| Area | What it does |
|---|---|
| 🚨 **Dispatch** | People describe emergencies in plain English in the dispatch channel. The dispatcher understands spelling mistakes, slang and 10-codes, asks for a missing location, merges duplicate calls and posts an **incident card** with Respond / Clear me / Add info / Close buttons. `/911` form. **In-game ER:LC 911 calls appear automatically** and close when the call ends. Units: `/dispatch unit register`, status by command or by typing (`10-8`, `show me en route to 4`, `on scene`, `clear`, `requesting backup`, `10-99`). Live **unit status board**, BOLOs, backup requests, reminders for calls nobody took. AI is optional. |
| 🗓️ **Sessions** | Live panel with a pulsing **green circle when a session is active** and a **red circle when there is none**, player count, queue, staff in game, Quick-Join, Session Notification toggle. `/session startup` posts its own **Session Started** card (host, game info, before-you-join checklist); `/session shutdown` posts **Session Ended** with duration and peak players and turns the old start-up card red. `boost`, `vote`. |
| 🎮 **ER:LC tools** | `/erlc status`, `players`, `player` (team, callsign, postal, wanted stars, records, linked Discord), `wanted`, `staff`, `command`, `announce`, `kick`, `ban`. Join / leave / kill / command / mod-call logs. **Rotating in-game announcements** while the server is online. **Live stat voice channels** (players in game, member count). |
| 📝 **Applications (in DMs)** | **Staff, LAPD, CHP, LAFD, Caltrans and Communications** forms with detailed knowledge and **scenario questions**. The bot asks one question at a time **in DMs** (answer-length checks, yes/no questions, `cancel`, time limits), then the applicant reviews and submits. Staff get a review card with the applicant's Roblox account, account age, previous applications and the **full transcript file**, and Accept / Deny with feedback; the result and role arrive by DM. Cooldowns, blacklist, open/close forms, `/apply`. |
| 🏛️ **Departments** | Professional profiles for LAPD, CHP, LAFD, Caltrans and Communications: overview, motto, divisions, chain of command, requirements, and an **Apply** button that starts the DM application. |
| 🎫 **Tickets** | 9 categories (General, Player Report, Staff Report, Ban Appeal, Department, Partnerships, Purchases, Bot Issue, Management), each with its own questions and handler role. **Urgency** (Low / Normal / High / Urgent, shown in the channel name; Urgent pings management), **Claim / Unclaim**, **Request close** (the other side confirms, auto-closes after 24 h with no answer), **Close** with reason, transcript file in the log, DM summary with a **1–5 star rating**, `/ticket stats`. |
| 🛒 **Marketplace** | Pricing and TOS buttons, Purchase opens a ticket. |
| ✅ **Verification** | Members pick **Melonly, Dock** or the built-in **Roblox code** check (**Bloxlink** and **RoVer** appear once their API key is in .env). **Automatic verification:** members already linked with Bloxlink/RoVer (API keys in .env), verified here before, or given the verified role by another bot are verified instantly — on join, on Begin Verification, or with `/setup verify-sync` for everyone. `/verify-me`, `/whois`, `/unverify`. |
| 📜 **Regulations** | Long, detailed rules in sections: **ER:LC Rules (40+ rules), Discord Rules, Discord TOS, Roblox TOS, Department Guidelines, Staff Rules, Partnership Rules, Punishment Guide**. They open privately with **Previous / Next** pages. A separate **Staff Rules** panel for the staff channel. |
| 🌴 **Custom emojis** | 54 clean, background-free CSRP emojis plus **3 animated** ones (green/red session circles, siren) (logo, siren, police, fire, EMS, palm, star, money…) used across every panel. The bot uploads them itself on start-up as *application emojis* (no server slots used). `/setup emojis` also adds them to your server for members. Preview: `assets/emoji_sheet.png`. |
| ℹ️ **Information & dashboard** | Dashboard with **why we made the server**, what we offer, live server info (members, boosts, players in game, code **CALRPX**) and quick links. Information panel with channel links and Self-Roles. |
| 🚔 **Roleplay records** | `/record arrest`, `citation`, `warning`, `lookup` on Roblox players. Citations are **paid automatically from the player's economy money** if they're verified. Vehicle registration, plate lookups that flag **stolen** vehicles and **BOLO** matches. |
| 👔 **Staff management** | Promotions, demotions and infractions posted with a banner card and DMed; staff profiles; **LOA** requests with approve/deny and automatic role removal when they end; live **staff team list** panel (shows who's on LOA). |
| 🎁 **Giveaways** | Enter button, timer, role requirement, auto-end, reroll. |
| 💡 **Suggestions** | Messages in the suggestions channel become vote cards (upvote/downvote with %), a discussion thread, staff approve/deny/implemented. |
| 💵 **Economy & Life** | A whole California life with the `-` prefix (no slash commands): **jobs** from Fast Food Worker to Airline Pilot with promotions, **education** that unlocks jobs, a **store** (tools, food, cars, real estate, degrees, lottery tickets, mystery boxes), **`-fish` `-hunt` `-mine` `-dig` `-search` `-beg`**, **energy** (food and `-sleep`), houses that pay **rent** (`-collect`), a **player market** (`-market sell/buy`), `-slots`, inventory, profiles, wallet & bank, `-daily` streaks, `-crime`, `-rob`, `-pay`. `-commands` lists everything. Every money and item move is validated in one database transaction. |
| 📈 **Crypto market** | BTC, ETH, SOL, LTC, XRP, DOGE; prices move every 5 minutes; live market panel; `-crypto`, `-buy btc 5k`, `-sell btc all`, `-chart` (generated picture), `portfolio` with profit/loss. |
| ⭐ **Levels** | XP for chatting, black **level-up cards** (`2 → 3`), rank cards, leaderboard, role rewards. |
| 🏆 **Message challenge** | Live leaderboard with progress bars, prize milestones, latest winners, anti-spam rules (5+ characters, 8 s apart, no repeats/mashing, deleted messages don't count). |
| 🔥 **Roast chat** | Playful AI roasts in a roast channel (kept PG-13, never about who someone is). Built-in lines if no AI key. |
| 🛡️ **Moderation & staff** | Warn, timeout, kick, ban and unban all **DM the member** (kicks and bans DM *before* the action) with a **case number**, the reason, the moderator and how to appeal. All under one `/mod` command (`/mod warn`, `/mod ban`, `/mod case`, `/mod history`, `/mod purge`…). Automatic timeout every 3rd warning. In-game `/erlc kick` and `/erlc ban` DM verified players too. Staff **shifts** with breaks and a leaderboard. |
| 👋 **Welcome & goodbye** | Welcome card (member number, getting-started steps, new-account flag) and goodbye card, join roles, `/setup test`. |
| 💎 **Booster perks** | Panel with in-game perks (SWAT access, fast cars, big guns, liveries, priority queue…), live boost status, **Check my perks** (adds an optional perks role), thank-you message for new boosters, perks role removed when the boost ends. |
| 📅 **Events** | `/event create` opens a form (name, time in your timezone, location, details, prizes) and posts an event card with **Going / Maybe / Can't go** buttons, live attendance, a Discord scheduled event, and a reminder ping before it starts. `/event start · end · cancel · list · attendees`. |
| 🤝 **Partnerships** | Panel with requirements and **partnership rules (25+ members)**, an application form that checks the invite and **real member count**, a review card with Accept / Deny + reason, DM to the applicant, automatic partner post, alert when a partner rep leaves. |
| ⏱️ **Staff shifts** | Shift panel with **Start / Break / End / My Stats** buttons and who's on shift now, live **shift leaderboard** panel (week + all time), weekly **quota** with progress bars, `/shift quota · adjust · force-end`. |
| 🗂️ **Detailed logging** | `/logs setup` creates a private **CSRP Logs** category with 17 channels (new: security, integrations, threads) and routes every event to its own one: messages (edits, deletes with **who deleted it** and **copies of deleted images**, bulk deletes as a file), members (account age, **invite used**), roles, names, channels, moderation (bans, kicks, timeouts from the audit log), voice, invites, server, tickets, applications, sessions, shifts, bot, **security**, **webhooks / bots / apps / Discord AutoMod**, **threads**, avatar changes and exact channel permission changes. `/logs route` to move any type. |
| 📰 **California Daily News** | Real news from Los Angeles and California (KTLA, ABC7, LA Times, Google News feeds — no key needed), summarised by the AI on an old-paper front page with links to the full stories. Posts automatically once a day; `/news` shows staff a preview with **Post / Next stories / Write my own / Cancel**. |
| 📘 **Roleplay Information** | "Select a Resource" panel: 10-codes & radio codes (plus Miranda rights, phonetic alphabet), department-wide regulations, dispatch & CAD, callsigns, unwhitelisted info, civilian guidelines. |
| 📻 **Radio dispatcher** | `/voice join` puts the dispatcher in a voice channel: it reads out new 911 calls, backup requests, priority traffic and broadcasts with radio chirps (free edge-tts voice + ffmpeg). `/voice leave · say · status`. Rejoins after restarts. |
| 🗣️ **Dispatch like Hive Dispatch** | Ask dispatch in plain English: "highest priority call", "active calls", "available units", "any BOLOs", "what's on 5", "radio check", "note on 5: …", "10-11 traffic stop at Main and 5th" (creates the call and puts you 10-23). |
| 🎮 **ER:LC joins & leaves** | Every player who joins or leaves the in-game server gets a card (Roblox avatar, profile link, their Discord if verified, players in game) in the channels you pick, with **PLAYER JOINED / PLAYER LEFT** banners. |
| 🚨 **In-game detections** | Automatic alerts in their own channel: **mass RDM**, **spawn kills**, **team kills** (LEO on LEO, Fire/DOT killing), **NLR revenge kills**, **combat logging** (leaving while wanted or right after a kill). Each alert has its own banner and **Kick in game / Handled** buttons. `/detections recent · settings`. VDM can't be told apart from RDM (the ER:LC API doesn't say if a car was used). |
| 🩺 **Health check** | `/setup doctor` lists every problem: channels/roles not set or deleted, missing permissions, role order, intents, AI keys, ER:LC, voice, emojis, last backup. |
| 💾 **Backups** | The database is zipped and DMed to `OWNER_IDS` (and the backups channel) every day. `/backups now`. |
| ⚖️ **Ban appeals** | Ban DMs have an **Appeal this ban** button → form → appeals channel with **Accept & unban / Deny** → the member gets the answer by DM. 14-day wait after a denial. `/appeals list · send-link`. |
| 👮 **Rosters & trainings** | Live department roster panel (rank from role names, callsign from nicknames). `/training schedule` with sign-ups + reminder, `/training pass` gives the department role. |
| 🏆 **Staff of the Week, strikes, activity check** | Every Monday: Staff of the Week (shift time + tickets + moderation), and a list of staff under the shift quota (LOA skipped, optional auto-strike). `/strike add · remove · list`, management alerted at 3 strikes. |
| 📊 **Server stats, birthdays, daily streaks** | Stats panel with a busiest-hours chart. `/birthday set` → birthday message, gift money and a role for the day. `-daily` streaks with bonuses. |
| 🧱 **AutoGuard** | Blocks **scam & phishing links** (a public scam-domain list updated every 12 h + look-alikes like `dlscord.gift`, `rob1ox.com`, punycode tricks), **IP grabbers**, "@everyone free nitro" hacked-account spam, invite links to other servers, link shorteners, dangerous files (.exe/.scr/.apk…), message floods, copy-paste spam and mass mentions. Hacked accounts are timed out 24 h (or soft-banned) and get a DM to secure their account; staff get an alert with **Ban / Kick / Remove timeout**. **Anti-nuke:** anyone mass-deleting channels/roles, mass-banning or making webhooks has their roles removed (with a **Restore roles** button), and owners get a DM. New bots and Administrator grants are reported. |
| 🛡️ **Raid protection & alt alerts** | 8+ joins in 60 s turns on raid mode: staff are alerted and brand-new accounts are kicked with a DM. `/raid status · on · off · lockdown · unlock · kick-recent`. During a raid the verification level goes up to High automatically (and back after), and a "message raid" (5+ brand-new accounts posting at once) also triggers raid mode. New accounts that look like a banned user (name, no avatar, joined right after a ban) are flagged. |
| 📈 **Invites & milestones** | Tracks who invited who (even one-use invites), `/invites leaderboard`, reward roles at N invites, and a celebration post at 25 / 50 / 100… members. |
| 🗓️ **Session schedule, spot alerts, session report** | Weekly schedule panel with RSVPs and reminders (`/schedule add`), a **Spot Alert** button so boosters & staff get a DM when the full server has room, and an automatic report when a session ends (length, peak, players, 911 calls, arrests, detections, staff on duty). |
| 🪪 **Roleplay extras** | Roleplay **ID cards** (picture, `/rp id create · show · lookup`), **warrants**, **court cases** with judges and verdicts (convictions go on the record), player **businesses** with daily income, upgrades and employees, and a **callsign registry** that sets nicknames. |
| 🎄 **Holiday themes** | Every banner and the footer change by date: snow & lights (Christmas, Dec 1–30), confetti (New Year), hearts (Valentine's), fireworks (4th of July), bats (Halloween), leaves (Thanksgiving). Posted panels are re-drawn when a holiday starts or ends. `/setup theme` to force one or turn it off. |
| 👋 **Welcome DM tour** | New members get a 7-page tour in their DMs (verify → rules → sessions & join code → departments → support → fun stuff) with Back / Next buttons. Also on the **Server Tour** button on the dashboard and welcome card. |
| 🍯 **Honeypot** | `/setup honeypot` makes a "do not type" trap channel at the top with a warning panel. Spam bots and hacked accounts that post there are removed automatically (soft-ban by default: their spam from the last day is deleted everywhere, real people can rejoin), DMed what happened, and logged with a TRAP TRIGGERED card. It also catches the same link or message posted in 3+ channels within 15 seconds. Staff are never caught. |
| 🔕 **Anti-ping** | Pinging the owner (or protected members/roles) gives a warning; **3 warnings = 2-minute timeout**. The warning shows an animation of the cursor turning the reply **@ ON** toggle off and **deletes itself after 5 seconds**. Bypass roles, `/antiping protect · protect-role · bypass · view · reset`. |
| 🗺️ **Live Map** | **Live Map** button on the dashboard: everyone in game drawn on the **official ER:LC map** (snow map in winter) — red Fire/EMS, blue Police, green Sheriff, orange DOT, white Civilians, gold ring for staff, ★ for wanted players — zoomed in around the action, plus who's where (street + postal). Refresh / Whole map buttons. The official 5355 × 5355 map is stored in full quality as tiles, so zoomed-in views are as sharp as the real map while the bot still fits a 128 MB host. `[map]` in config: who can see it, hide civilians. |
| 🚨 **Mod calls** | In-game mod calls appear in the mod calls channel with the caller, their Discord and location, and **Claim / Done** buttons. Claiming PMs the player in game; calls answered in game update by themselves. `-modcalls` leaderboard with average response time. |
| 🕊️ **Priority & peacetime** | Live panel: peacetime on/off, priority **Ready / Active / Cooldown** with a countdown. Members press **Request priority**, staff approve it; ending it starts the cooldown; everything is announced in game. |
| 🚗 **Vehicle checks** | Rules in `[vehicle_checks]`: banned cars (Strugatti Ettore) and restricted cars (Booster / VIP / owning the car in the economy dealership). Players in a car they can't use get an in-game PM, and staff get an alert with **Kick in game / Handled**. |
| 📉 **Player alerts & paychecks** | "We need players!" with a Quick-Join button when the server stays under 8 players. Verified players earn economy money for every 10 minutes in game (double on duty) — `-paycheck`. |
| 🏴 **Crews, heists, quests, achievements** | `-crew` with a crew bank and leaderboard; `-heist store/jewelry/bank/casino` opens a 60-second lobby — enough crew members + gear = a payout split between everyone (or a fine). 3 daily quests (`-quests`), 16 achievements with cash rewards (`-achievements`), and an **ER:LC dealership** (`-dealership`) whose cars boost pay — the Corbeta also unlocks driving it in game. |
| 📊 **Status panel & separate logs** | A live Bot & Server Status panel (bot, ER:LC, AI, news, database, backups). In-game kill logs and command logs can each have their own channel. |
| 🎫 **Ticket AI & reminders** | In General Support, Department, Partnership, Purchase and Bot tickets the AI assistant answers right away from your rules and server info. It stops the moment staff claim the ticket or type in it (or the member presses **Talk to staff**). If a ticket goes quiet for 30 minutes, staff are pinged again — every 30 minutes until it's closed (Management after 3 reminders). |
| 🚫 **Banned vehicles & weapons** | A Regulations section listing banned and restricted ER:LC cars and guns (edit it in `config.toml`). |
| 🖼️ **Banners** | Every panel banner matches the CSRP logo: dark night sky, mountains and palm trees, the badge on the right (`tools/make_banners.py`). Buttons in a row are padded to the same width so panels look even. |

All commands: `/help` (or `-help`) in Discord — it's built from the bot's real commands, so it always lists everything. The bot uses only ~40 slash commands: related commands are grouped (`/mod …`, `/dispatch …`, `/rp …`, `/setup …`) and the economy uses the `-` prefix.

---

## Setup (Windows PC)

### 1. Create the bot
1. Go to <https://discord.com/developers/applications> → **New Application** → name it (e.g. *California State Systems*).
2. **Bot** tab → **Reset Token** → copy it. Upload `assets/logo_avatar.png` as the avatar and `assets/banners/csrp_stripes.png` as the banner.
3. On the Bot tab turn on **Server Members Intent** and **Message Content Intent**.
4. **OAuth2 → URL Generator**: scopes `bot` + `applications.commands`, permission `Administrator` → open the link and add the bot to your server.
5. Server Settings → Roles: drag the bot's role **above** every role it should give (verified, self roles, level rewards, session ping).

### 2. Install and run
1. Install **Python 3.11 or newer** from <https://www.python.org/downloads/> (tick *Add Python to PATH*).
2. Download this repo (`git clone https://github.com/ndrone2014-blip/California-State-Roleplay`).
3. Double-click **`setup.bat`**. It installs everything and creates `.env` and `config.toml`.
4. Open `.env` (or save an `env.txt` — the bot reads either) and fill in `DISCORD_TOKEN`, `GUILD_ID` (right-click your server → Copy Server ID) and `OWNER_IDS`. Add `ERLC_SERVER_KEY` for live sessions and in-game 911 calls, and any free AI key (optional).
5. Double-click **`start.bat`**. It restarts the bot automatically if it ever stops.

### 3. Configure in Discord
**Fastest:** run `/setup auto` — it matches your channel names (`verify`, `sessions`, `staff-app-results`, `booster-perks`, `partner-ads`, `staff-shifts`…) and fills every channel that says *not set*. Then `/logs setup` for the log channels and `/panel send-all`.

Auto-verify members already linked with Bloxlink or RoVer: put `BLOXLINK_API_KEY` / `ROVER_API_KEY` in `.env`, then run `/setup verify-sync` once.

Set single channels with `/setup channel` and roles with `/setup role`. Check everything with `/setup view`. `/setup ai-status` tests the AI keys.

| Channel key | Use |
|---|---|
| `information` | Information / dashboard panel |
| `verification` | Verification panel |
| `sessions` | Sessions panel + start-up announcements |
| `applications` / `application_reviews` | Applications panel / where staff review them |
| `assistance` / `ticket_category` / `ticket_logs` | Ticket panel / category for ticket channels / transcripts |
| `marketplace` | Marketplace panel |
| `economy` | Live crypto market panel |
| `level_up` | Level-up cards |
| `leaderboard` | Message challenge leaderboard |
| `roast` | Roast chat |
| `dispatch` / `dispatch_board` / `unit_board` / `bolo` | Talk to dispatch / incident cards / live unit board / BOLOs |
| `regulations` | Regulations panel |
| `records` / `vehicles` | Arrest/citation/warning log / vehicle registrations |
| `staff_updates` / `loa` / `staff_team` | Promotions & infractions / LOA requests / live staff list |
| `giveaways` / `suggestions` | Giveaways / suggestions |
| `stats_players` / `stats_members` | **Voice** channels renamed to live numbers |
| `erlc_logs`, `mod_logs`, `shift_logs`, `session_logs`, `bot_logs` | Logs (or just run **`/logs setup`** to create them all) |
| `welcome` / `goodbye` | Welcome / goodbye cards (goodbye falls back to the welcome channel) |
| `application_results` | Accepted / denied application results (the applicant is DMed too) |
| `dashboard` | Dashboard panel (falls back to `information`) |
| `partner_ads` | Accepted partner advertisements |
| `boosters` / `events` / `partnerships` / `partnership_reviews` | Booster perks / event posts / partnership panel and partner posts / partnership review cards |
| `shifts` / `staff_rules` | Shift panel + shift leaderboard / Staff Rules panel |

| Role key | Use |
|---|---|
| `verified` / `unverified` | Given / removed on verification |
| `session_ping` | Session Notification pings |
| `staff`, `management` | Staff commands / applications, economy admin |
| `support`, `high_rank`, `senior_high_rank` | Who sees each ticket category |
| `dispatch_unit` | Who may register as a unit (optional) and gets priority-traffic pings |
| `member` | Given to everyone on join (optional) |
| `loa` | Given while staff are on leave of absence |
| `leo` | Can file arrests/citations (registered units and staff can too) |
| `giveaway_ping` / `event_ping` / `partner_ping` | Pinged for giveaways / events / new partners (optional) |
| `partnership_team` | Reviews partnership applications |
| `booster_perks` | Extra role for boosters' in-game perks (optional) |

Then add self roles with `/setup selfrole-add`, level rewards with `/setup levelrole`, and post every panel with **`/panel send-all`** (or one at a time with `/panel send`).

---

## Customising

* **Text, prices, rules, application questions, ticket categories, economy numbers, coins, prizes, dispatch codes:** edit `config.toml`, restart, then `/panel send <name>` again.
* **Banners:** light-blue style like the reference panels (preview: `assets/banner_sheet.png`), made from your logo by `python tools/make_banners.py` (add `--dark` for a black version). Add a title in the `TITLES` list to create a new one.
* **Emojis:** drawn by `python tools/make_emojis.py` into `assets/emojis/`. Use them in `config.toml` as `emoji = "csrp:siren"`. Animated ones (`.gif`) are uploaded too. When the pictures change, bump `assets/emojis/VERSION` and the bot replaces them all on the next start.
* **Updating:** `git pull`, then restart. `config.toml`, `.env` and `data/` are never overwritten.

Data is stored in `data/csrp.db` (SQLite) — back this file up.

---

## Tests

```
python -m unittest discover -s tests -v
```
35 automated checks: the dispatch brain (911 reports, follow-up questions, duplicate calls, unit status, attach/clear, backup, 10-codes), money/XP/spam helpers, database upgrades, config limits (Discord text and form limits), event time parsing, rule pages, and that every banner, emoji and button handler exists. They need no Discord connection.

---

<sub>Developed by Drone Hive Studios | Developer @ndrone40 · Dispatch engine ported from Hive Dispatch | ERLC · Poppins font (SIL Open Font License) in `assets/fonts`.</sub>
