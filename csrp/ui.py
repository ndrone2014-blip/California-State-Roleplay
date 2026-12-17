"""Components V2 builders: every panel is one container with a banner on top and the footer strip at the bottom,
the same layout as the example screenshots.

    p = Panel("sessions")
    p.title("California State Roleplay Sessions")
    p.quote("Welcome to ...")
    p.buttons(link_button("Quick-Join", url))
    view, files = p.build()
    await channel.send(view=view, files=files)
"""
from __future__ import annotations

from typing import Iterable, Optional

import discord

from .settings import BANNERS, cfg

# Custom-ID prefix for every persistent component. The bot routes "csrp:<area>:..." to the cog that owns <area>.
PREFIX = "csrp"


# Custom CSRP emojis (assets/emojis). Filled at start-up by CSRPBot.sync_emojis(): name -> "<:csrp_name:id>".
EMOJIS: dict[str, str] = {}
FALLBACK = {
    "logo": "🌴", "star": "⭐", "palm": "🌴", "siren": "🚨", "police": "🚓", "fire": "🚒", "ems": "🚑", "online": "🟢",
    "offline": "🔴", "idle": "🟠", "check": "✅", "cross": "❌", "bell": "🔔", "clock": "⏰", "people": "👤", "queue": "⏳",
    "staff": "🪪", "rules": "📜", "application": "📋", "ticket": "🎫", "money": "💵", "coin": "🪙", "chart_up": "📈",
    "chart_down": "📉", "megaphone": "📣", "gavel": "🔨", "shield": "🛡️", "pin": "📍", "car": "🚗", "radio": "📻",
    "gift": "🎁", "crown": "👑", "lock": "🔒", "info": "ℹ️", "warning": "⚠️", "link": "🔗", "up": "⬆️", "down": "⬇️",
    "game": "🎮", "dot": "•", "code": "🔟",
    "calendar": "📅", "boost": "💎", "welcome": "👋", "goodbye": "🚪", "stopwatch": "⏱️", "swat": "🛡️", "speed": "🏎️",
    "target": "🎯", "noping": "🔕", "members": "👥", "partner": "🤝", "trophy": "🏆", "log": "🗂️",
    "honeypot": "🍯", "bee": "🐝", "notype": "🚫",
    "live": "🟢", "offair": "🔴", "siren_live": "🚨",
}


def e(name: str) -> str:
    """Custom emoji by name (falls back to a normal emoji until the custom ones are uploaded)."""
    return EMOJIS.get(name) or FALLBACK.get(name, "")


def emo(value: Optional[str]) -> Optional[str]:
    """Resolve config emoji values: "csrp:siren" -> custom emoji, anything else is used as-is."""
    if not value:
        return None
    if value.startswith("csrp:"):
        return e(value[5:]) or None
    return value


def option(label: str, value: str, emoji: Optional[str] = None, description: Optional[str] = None) -> discord.SelectOption:
    return discord.SelectOption(label=label[:100], value=value[:100], emoji=emo(emoji), description=(description or "")[:100] or None)


def cid(*parts) -> str:
    return ":".join([PREFIX, *[str(p) for p in parts]])[:100]


def accent() -> Optional[int]:
    raw = str(cfg("branding", "accent_color", default="") or "").lstrip("#")
    try:
        return int(raw, 16) if raw else None
    except ValueError:
        return None


def quick_join_url() -> str:
    """ER:LC moved Quick-Join links to erlc.gg (the old policeroleplay.community links expired)."""
    code = str(cfg("erlc", "join_code", default="") or "").strip()
    url = str(cfg("erlc", "quick_join_url", default="") or "").strip()
    if not url or "policeroleplay.community" in url:
        url = f"https://erlc.gg/join/{code}" if code else ""
    return url


# Default accent colour (the bar on the left of a panel) for each banner, when a panel doesn't choose its own.
# Override any of them in config.toml:  [branding.colors]  sessions = "5B9BD5"
BANNER_COLORS = {
    "dashboard": 0x6FA8DC, "information": 0x6FA8DC, "about": 0x6FA8DC, "sessions": 0x5B9BD5, "session_vote": 0x5865F2,
    "regulations": 0xE5B13A, "staff_rules": 0x9B59B6, "verification": 0x3BA55D, "applications": 0x5865F2,
    "departments": 0x3498DB, "tickets": 0x4FA3F7, "assistance": 0x4FA3F7, "marketplace": 0xF39C12, "economy": 0x2ECC71,
    "market": 0x2ECC71, "leaderboard": 0xF1C40F, "levels": 0xF1C40F, "challenge": 0xF1C40F, "giveaways": 0xE74C3C, "giveaway": 0xE74C3C,
    "events": 0xF1C40F, "partnerships": 0x1ABC9C, "staff": 0x9B59B6, "staff_team": 0x9B59B6, "shifts": 0x8E6CDB,
    "promotion": 0x3BA55D, "infraction": 0xED4245, "warning": 0xFAA61A, "moderation": 0xED4245, "logs": 0x95A5A6,
    "dispatch": 0xE74C3C, "welcome": 0x57F287, "goodbye": 0xED4245, "roast": 0xE67E22, "suggestions": 0x5DADE2,
    "loa": 0x9B59B6, "roleplay": 0x3498DB, "records": 0x3498DB, "erlc": 0x5B9BD5, "boosters": 0xF47FFF,
}


def banner_color(banner: Optional[str]) -> Optional[int]:
    if not banner:
        return accent()
    raw = str(cfg("branding", "colors", banner, default="") or "").lstrip("#")
    if raw:
        try:
            return int(raw, 16)
        except ValueError:
            pass
    return accent() if accent() is not None else BANNER_COLORS.get(banner)


def brand() -> str:
    return cfg("branding", "server_name", default="California State Roleplay")


def current_theme() -> Optional[str]:
    """Holiday theme in use right now (None = normal banners). See csrp/themes.py."""
    from . import themes
    return themes.current(str(cfg("theme", "mode", default="auto")), float(cfg("events", "utc_offset_hours", default=-8)))


def banner_file(key: str) -> Optional[discord.File]:
    from . import themes
    path = BANNERS / f"{key}.png"
    if not path.exists():
        return None
    return discord.File(themes.themed_path(path, current_theme()), filename=f"{key}.png")


def quote(text: str) -> str:
    return "\n".join("> " + line if line.strip() else ">" for line in text.strip().splitlines())


def money(n: float | int) -> str:
    sym = cfg("economy", "currency_symbol", default="💵")
    return f"{sym} {int(round(n)):,}"


class Panel:
    def __init__(self, banner: Optional[str] = None, *, footer: bool = True, accent_color: Optional[int] = None):
        self.banner = banner
        self.footer = footer and (BANNERS / "footer.png").exists()
        self.items: list[discord.ui.Item] = []
        self.accent = accent_color if accent_color is not None else banner_color(banner)
        self.extra_files: list[discord.File] = []

    # -------------------------------------------------------------- content
    def text(self, content: str) -> "Panel":
        content = content.strip()
        while content:   # TextDisplay limit is 4000 characters
            self.items.append(discord.ui.TextDisplay(content[:3900]))
            content = content[3900:]
        return self

    def title(self, text: str, level: int = 2) -> "Panel":
        return self.text(f"{'#' * level} {text}")

    def quote(self, text: str) -> "Panel":
        return self.text(quote(text))

    def sep(self, *, visible: bool = True, large: bool = False) -> "Panel":
        self.items.append(discord.ui.Separator(visible=visible, spacing=discord.SeparatorSpacing.large if large
                                               else discord.SeparatorSpacing.small))
        return self

    def section(self, text: str, accessory: discord.ui.Item) -> "Panel":
        self.items.append(discord.ui.Section(discord.ui.TextDisplay(text), accessory=accessory))
        return self

    def thumb_section(self, text: str, url: str) -> "Panel":
        return self.section(text, discord.ui.Thumbnail(url))

    def buttons(self, *buttons: discord.ui.Item) -> "Panel":
        """Add buttons in tidy rows: rows are split evenly (max 4 a row) and every button gets the same width."""
        buttons = [b for b in buttons if b is not None]
        if not buttons:
            return self
        even_widths(buttons)
        n = len(buttons)
        rows = -(-n // 4)
        per = -(-n // rows)
        for i in range(0, n, per):
            self.items.append(discord.ui.ActionRow(*buttons[i:i + per]))
        return self

    def select(self, select: discord.ui.Select) -> "Panel":
        self.items.append(discord.ui.ActionRow(select))
        return self

    def image(self, file: discord.File) -> "Panel":
        self.extra_files.append(file)
        self.items.append(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{file.filename}")))
        return self

    def file(self, file: discord.File) -> "Panel":
        """Attach a downloadable file (e.g. a transcript) shown inside the container."""
        self.extra_files.append(file)
        self.items.append(discord.ui.File(f"attachment://{file.filename}"))
        return self

    # -------------------------------------------------------------- output
    def build(self, *, timeout: Optional[float] = None) -> tuple[discord.ui.LayoutView, list[discord.File]]:
        files: list[discord.File] = []
        children: list[discord.ui.Item] = []
        if self.banner:
            f = banner_file(self.banner)
            if f:
                files.append(f)
                children.append(discord.ui.MediaGallery(discord.MediaGalleryItem(f"attachment://{f.filename}")))
                children.append(discord.ui.Separator(spacing=discord.SeparatorSpacing.small))
        children.extend(self.items)
        files.extend(self.extra_files)
        if self.footer:
            f = banner_file("footer")
            files.append(f)
            children.append(discord.ui.MediaGallery(discord.MediaGalleryItem("attachment://footer.png")))
        view = discord.ui.LayoutView(timeout=timeout)
        view.add_item(discord.ui.Container(*children, accent_colour=self.accent))
        return view, files


def card(title: str, body: str = "", *, banner: Optional[str] = None, footer: bool = False, ok: Optional[bool] = None,
         lines: Iterable[str] = ()) -> Panel:
    """Small response card (no banner by default), like the economy 'Withdrawal' card."""
    color = None
    if ok is True:
        color = 0x3BA55D
    elif ok is False:
        color = 0xED4245
    p = Panel(banner, footer=footer, accent_color=color)
    p.text(f"### {title}" + (f"\n{body}" if body else ""))
    lines = [ln for ln in lines if ln]
    if lines:
        p.quote("\n".join(lines))
    return p


async def respond(interaction: discord.Interaction, panel: Panel, *, ephemeral: bool = True) -> None:
    view, files = panel.build(timeout=600)
    if interaction.response.is_done():
        await interaction.followup.send(view=view, files=files, ephemeral=ephemeral)
    else:
        await interaction.response.send_message(view=view, files=files, ephemeral=ephemeral)


async def respond_text(interaction: discord.Interaction, title: str, body: str = "", *, ok: Optional[bool] = None,
                       ephemeral: bool = True) -> None:
    await respond(interaction, card(title, body, ok=ok), ephemeral=ephemeral)


# ---------------------------------------------------------------- equal button widths
# Discord sizes every button to its label, so a row of "Rules" next to "Staff Applications" looks uneven.
# Labels are padded on both sides with blank characters so every button in a group is about the same width.
_PAD = "\u2800"          # braille blank: Discord keeps it (normal spaces are trimmed)
_PAD_W = 0.55            # its width, in "em"
_NARROW = set("iljI.,:;'|!") 
_WIDE = set("mwMWOQGD@%")


def _label_width(text: str) -> float:
    w = 0.0
    for c in text:
        if c in _NARROW:
            w += 0.28
        elif c in _WIDE:
            w += 0.82
        elif c.isupper() or c.isdigit():
            w += 0.64
        elif c == " ":
            w += 0.27
        else:
            w += 0.53
    return w


def _button_width(b: discord.ui.Button) -> float:
    w = _label_width((b.label or "").strip(_PAD))
    if b.emoji:
        w += 1.6
    if b.style == discord.ButtonStyle.link:
        w += 1.2      # Discord adds the "opens a link" arrow
    return w


def even_widths(buttons: list, max_pad: int = 10) -> None:
    btns = [b for b in buttons if isinstance(b, discord.ui.Button) and (b.label or "").strip()]
    if len(btns) < 2:
        return
    target = max(_button_width(b) for b in btns)
    for b in btns:
        label = (b.label or "").strip(_PAD)
        each = min(max_pad, int(round((target - _button_width(b)) / (2 * _PAD_W))))
        if each > 0:
            label = _PAD * each + label + _PAD * each
        b.label = label[:80]


def link_button(label: str, url: str, emoji: Optional[str] = None) -> Optional[discord.ui.Button]:
    if not url:
        return None
    return discord.ui.Button(style=discord.ButtonStyle.link, label=label, url=url, emoji=emo(emoji))


def button(label: str, custom_id: str, *, style: discord.ButtonStyle = discord.ButtonStyle.secondary,
           emoji: Optional[str] = None, disabled: bool = False) -> discord.ui.Button:
    return discord.ui.Button(style=style, label=label, custom_id=custom_id, emoji=emo(emoji), disabled=disabled)


def ch(channel_id: Optional[int]) -> str:
    return f"<#{channel_id}>" if channel_id else "`not set`"


def progress_bar(value: float, total: float, width: int = 10) -> str:
    filled = 0 if total <= 0 else max(0, min(width, round(width * value / total)))
    return "█" * filled + "░" * (width - filled)
