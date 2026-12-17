"""Generate the panel banners, footer strip and logo files from the CSRP artwork.

Run from the repository root:
    python tools/make_banners.py          # light-blue style (matches the reference panels)
    python tools/make_banners.py --dark   # black/charcoal style
Output goes to assets/banners/ and assets/ (logo files). Edit TITLES below to add or rename banners.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "assets" / "source"
OUT = ROOT / "assets" / "banners"
FONTS = ROOT / "assets" / "fonts"

# file name -> big title text
TITLES = {
    "information": "INFORMATION", "dashboard": "DASHBOARD", "sessions": "SESSIONS", "applications": "APPLICATIONS",
    "marketplace": "MARKETPLACE", "assistance": "ASSISTANCE", "verification": "VERIFICATION", "leaderboard": "LEADERBOARD",
    "economy": "ECONOMY", "market": "CRYPTO MARKET", "levels": "LEVELS", "dispatch": "DISPATCH", "welcome": "WELCOME",
    "regulations": "REGULATIONS", "staff": "STAFF", "moderation": "MODERATION", "shifts": "SHIFTS", "giveaway": "GIVEAWAY",
    "records": "RECORDS", "suggestions": "SUGGESTIONS", "vehicles": "VEHICLES", "loa": "LEAVE OF ABSENCE",
    "departments": "DEPARTMENTS", "tickets": "SUPPORT TICKET",
    "session_started": "SESSION STARTED", "session_ended": "SESSION ENDED", "session_vote": "SESSION VOTE",
    "goodbye": "GOODBYE", "boosters": "BOOSTER PERKS", "events": "EVENTS", "partnerships": "PARTNERSHIPS",
    "staff_rules": "STAFF RULES", "logs": "SERVER LOGS", "antiping": "NO PINGING", "about": "ABOUT US",
    "warning": "WARNING", "infraction": "INFRACTION", "promotion": "PROMOTION", "results": "APP RESULTS", "boosted": "SERVER BOOST", "news": "DAILY NEWS", "rpinfo": "ROLEPLAY INFO",
    "voice": "RADIO",
    "player_joined": "PLAYER JOINED", "player_left": "PLAYER LEFT", "detection": "DETECTION", "rdm": "RDM ALERT",
    "combat_log": "COMBAT LOG", "team_kill": "TEAM KILL", "appeals": "BAN APPEAL", "roster": "ROSTER", "training": "TRAINING",
    "server_stats": "SERVER STATS", "birthday": "BIRTHDAY", "staff_week": "STAFF OF THE WEEK", "strikes": "STAFF STRIKE",
    "daily": "DAILY REWARD", "backup": "BACKUP", "doctor": "HEALTH CHECK", "activity": "ACTIVITY CHECK",
    "session_schedule": "SESSION SCHEDULE", "session_report": "SESSION REPORT", "spot_open": "SPOT OPEN", "invites": "INVITES",
    "milestone": "MILESTONE", "raid": "RAID ALERT", "alt": "ALT ACCOUNT", "id_card": "ID CARD", "warrant": "WARRANT",
    "court": "COURT", "honeypot": "HONEYPOT", "honeypot_hit": "TRAP TRIGGERED", "business": "BUSINESS", "callsign": "CALLSIGNS",
    "roast": "ROAST CHAT", "banned_list": "BANNED LIST",
    "profile": "PROFILE", "jobs": "JOBS", "store": "STORE", "inventory": "INVENTORY", "player_market": "PLAYER MARKET",
    "commands": "COMMANDS", "help": "HELP CENTER",
    "live_map": "LIVE MAP", "modcall": "MOD CALL", "priority": "PRIORITY", "status": "SERVER STATUS",
    "vehicle_alert": "VEHICLE ALERT", "players_needed": "PLAYERS NEEDED", "crews": "CREWS", "heist": "HEIST",
    "quests": "DAILY QUESTS", "achievements": "ACHIEVEMENTS",
}
SUB_PLAIN, SUB_SCRIPT = "Experience More in", "California"
TAG_BOLD, TAG_LIGHT = "CALIFORNIA STATE", "ROLEPLAY"

W, H = 1600, 470
OUT_W = 1200            # saved width (Discord shows banners ~550 px wide, so this stays sharp and uploads fast)
RADIUS = 50
DARK = "--dark" in sys.argv

if DARK:
    SKY_TOP, SKY_BOT, SCENE, SCENE_ALPHA = (18, 19, 23), (44, 46, 53), (90, 94, 104), 70
    BAR_A, BAR_B = (22, 23, 27), (58, 61, 70)
else:
    SKY_TOP, SKY_BOT, SCENE, SCENE_ALPHA = (150, 196, 240), (205, 228, 250), (96, 140, 190), 170
    BAR_A, BAR_B = (122, 172, 228), (178, 210, 243)


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / name), size)


def poppins(size: int, style: str = "Bold") -> ImageFont.FreeTypeFont:
    return font(f"Poppins-{style}.ttf", size)


def script(size: int) -> ImageFont.FreeTypeFont:
    return font("TeXGyreChorus-MediumItalic.otf", size)


# ------------------------------------------------------------------ logo pieces
def badge_crop() -> Image.Image:
    return Image.open(SRC / "banner_stars.jpg").convert("L").crop((575, 18, 1112, 580))


def badge_white() -> Image.Image:
    """White badge lines on transparency."""
    src = badge_crop()
    alpha = src.point(lambda p: 0 if p < 40 else min(255, int((p - 40) * 1.35)))
    out = Image.new("RGBA", src.size, (255, 255, 255, 0))
    out.putalpha(alpha)
    return out


def badge_filled() -> Image.Image:
    """The full badge (black inside, white lines) cut out along its outer edge, like a sticker."""
    src = badge_crop()
    lines = src.point(lambda p: 255 if p > 60 else 0)
    flood = lines.copy()
    ImageDraw.floodfill(flood, (0, 0), 128)                      # everything outside the badge becomes 128
    inside = flood.point(lambda p: 0 if p == 128 else 255).filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(1))
    rgb = Image.merge("RGB", (src, src, src))
    out = rgb.convert("RGBA")
    out.putalpha(inside)
    return out


def scene() -> Image.Image:
    """California skyline + palms + mountains silhouette from the skyline banner, used as a blurred 'photo' backdrop."""
    src = Image.open(SRC / "banner_skyline.png").convert("L")
    mask = ImageChops.invert(src).point(lambda p: 255 if p > 70 else 0)
    ImageDraw.Draw(mask).rectangle((660, 0, 1330, src.size[1]), fill=0)     # drop the badge in the middle
    ImageDraw.Draw(mask).rectangle((0, 500, src.size[0], src.size[1]), fill=0)  # drop the stripes under the skyline
    return mask


def rounded_mask(size, radius) -> Image.Image:
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=radius, fill=255)
    return m


def vgradient(w: int, h: int, top, bot) -> Image.Image:
    g = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(g)
    for y in range(h):
        t = y / max(1, h - 1)
        d.line([(0, y), (w, y)], fill=tuple(int(a + (b - a) * t) for a, b in zip(top, bot, strict=False)))
    return g


def hgradient(w: int, h: int, left, right) -> Image.Image:
    g = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(g)
    for x in range(w):
        t = x / max(1, w - 1)
        d.line([(x, 0), (x, h)], fill=tuple(int(a + (b - a) * t) for a, b in zip(left, right, strict=False)))
    return g


def shadowed_text(img: Image.Image, xy, text: str, fnt, *, anchor="ls", blur=7, offset=(4, 5), alpha=110) -> None:
    sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).text((xy[0] + offset[0], xy[1] + offset[1]), text, font=fnt, fill=(10, 30, 60, alpha), anchor=anchor)
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(blur)))
    ImageDraw.Draw(img).text(xy, text, font=fnt, fill=(255, 255, 255), anchor=anchor)


# ------------------------------------------------------------------ banner (professional style)
# Dark navy, California gold accents, Montserrat (bundled in assets/fonts), the badge on a slanted panel.
SS = 2                                   # drawn at 2x, then scaled down = crisp edges
GOLD = (214, 170, 74)
JOIN_CODE = "CALRPX"
try:
    import tomllib
    for _p in (ROOT / "config.toml", ROOT / "config.example.toml"):
        if _p.exists():
            JOIN_CODE = tomllib.loads(_p.read_text(encoding="utf-8")).get("erlc", {}).get("join_code", JOIN_CODE) or JOIN_CODE
            break
except Exception:   # noqa: BLE001
    pass


def mont(size: int, weight: int = 800) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONTS / "Montserrat-Variable.ttf"), size)
    f.set_variation_by_axes([weight])
    return f


def tracked(d: ImageDraw.ImageDraw, xy, text: str, f, track: float, fill) -> float:
    """Letter-spaced text (baseline at xy). Returns the x after the last letter."""
    x, y = xy
    for ch in text:
        d.text((x, y), ch, font=f, fill=fill, anchor="ls")
        x += d.textlength(ch, font=f) + track
    return x


def tracked_width(d: ImageDraw.ImageDraw, text: str, f, track: float) -> float:
    return sum(d.textlength(c, font=f) for c in text) + track * (len(text) - 1)


def make_background(w: int, h: int) -> tuple[Image.Image, int, int]:
    img = Image.new("RGB", (w, h), (9, 11, 17))
    g = Image.linear_gradient("L").rotate(90).resize((w, h))
    img = Image.composite(Image.new("RGB", (w, h), (20, 26, 40)), img, g.point(lambda p: int(p * 0.9))).convert("RGBA")
    glow = Image.new("L", (w, h), 0)
    ImageDraw.Draw(glow).ellipse((w * 0.62, -h * 0.4, w * 1.12, h * 1.4), fill=140)
    glow = glow.filter(ImageFilter.GaussianBlur(160 * SS))
    img.alpha_composite(Image.merge("RGBA", (Image.new("L", (w, h), 38), Image.new("L", (w, h), 52), Image.new("L", (w, h), 84), glow)))
    tex = Image.new("L", (w, h), 0)
    td = ImageDraw.Draw(tex)
    for x in range(-h, w, 14 * SS):
        td.line((x, h, x + h, 0), fill=255, width=1)
    img.alpha_composite(Image.merge("RGBA", (Image.new("L", (w, h), 255),) * 3 + (tex.point(lambda p: int(p * 0.035)),)))
    px, slant = int(w * 0.63), int(h * 0.22)
    panel = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(panel).polygon([(px + slant, 0), (w, 0), (w, h), (px, h)], fill=(255, 255, 255, 10))
    img.alpha_composite(panel)
    d = ImageDraw.Draw(img)
    d.line((px + slant, 0, px, h), fill=GOLD + (200,), width=3 * SS)
    d.line((px + slant + 18 * SS, 0, px + 18 * SS, h), fill=GOLD + (60,), width=SS)
    return img, px, slant


def make_banner(title: str, logo_w: Image.Image, logo_f: Image.Image, sky=None) -> Image.Image:
    w, h = W * SS, H * SS
    img, px, slant = make_background(w, h)
    # badge on the right panel: soft shadow + faint warm glow
    th = int(h * 0.80)
    big = logo_f.resize((int(logo_f.width * th / logo_f.height), th), Image.LANCZOS)
    cx = px + slant // 2 + (w - px - slant // 2) // 2
    bx, by = cx - big.width // 2, (h - th) // 2
    a = big.getchannel("A")
    sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sh.paste(Image.new("RGBA", big.size, (0, 0, 0, 255)), (bx + 8 * SS, by + 14 * SS), a.point(lambda v: int(v * 0.75)))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(16 * SS)))
    gl = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gl.paste(Image.new("RGBA", big.size, (255, 236, 190, 255)), (bx, by), a.point(lambda v: int(v * 0.22)))
    img.alpha_composite(gl.filter(ImageFilter.GaussianBlur(26 * SS)))
    img.alpha_composite(big, (bx, by))
    d = ImageDraw.Draw(img)
    x0 = 86 * SS
    # title: as big as fits (max 136 px)
    maxw = px - x0 - 70 * SS
    size = 136 * SS
    while True:
        tf = mont(size, 900)
        if tracked_width(d, title, tf, SS) <= maxw or size < 64 * SS:
            break
        size -= 4 * SS
    hb = tf.getbbox("H")
    cap = hb[3] - hb[1]
    block = 24 * SS + 26 * SS + cap + 30 * SS + 8 * SS + 44 * SS + 26 * SS
    ey = (h - block) // 2 - 8 * SS + 24 * SS
    # eyebrow
    d.polygon([(x0, ey - 10 * SS), (x0 + 9 * SS, ey - 19 * SS), (x0 + 18 * SS, ey - 10 * SS), (x0 + 9 * SS, ey - SS)], fill=GOLD)
    tracked(d, (x0 + 34 * SS, ey), "CALIFORNIA STATE ROLEPLAY", mont(24 * SS, 700), 6 * SS, GOLD)
    ty = ey + 26 * SS + cap
    shd = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    tracked(ImageDraw.Draw(shd), (x0 + 4 * SS, ty + 8 * SS), title, tf, SS, (0, 0, 0, 170))
    img.alpha_composite(shd.filter(ImageFilter.GaussianBlur(10 * SS)))
    d = ImageDraw.Draw(img)
    tracked(d, (x0, ty), title, tf, SS, (255, 255, 255))
    bar = ty + 30 * SS
    d.rounded_rectangle((x0, bar, x0 + 110 * SS, bar + 8 * SS), radius=4 * SS, fill=GOLD)
    sy = bar + 72 * SS
    sf, sb = mont(33 * SS, 500), mont(33 * SS, 700)
    d.text((x0, sy), SUB_PLAIN + " ", font=sf, fill=(201, 206, 216), anchor="ls")
    d.text((x0 + d.textlength(SUB_PLAIN + " ", font=sf), sy), SUB_SCRIPT, font=sb, fill=GOLD, anchor="ls")
    tracked(d, (x0, h - 34 * SS), f"ER:LC PRIVATE SERVER   •   JOIN CODE  {JOIN_CODE}", mont(17 * SS, 600), 3 * SS, (110, 118, 134))
    d.rounded_rectangle((1, 1, w - 2, h - 2), radius=26 * SS, outline=(40, 46, 60), width=2 * SS)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(img, (0, 0), rounded_mask((w, h), 26 * SS))
    return out.resize((W, H), Image.LANCZOS)


def make_footer() -> Image.Image:
    w, h = 1600 * SS, 74 * SS
    img = Image.new("RGB", (w, h), (9, 11, 17))
    g = Image.linear_gradient("L").rotate(90).resize((w, h))
    img = Image.composite(Image.new("RGB", (w, h), (20, 26, 40)), img, g).convert("RGBA")
    d = ImageDraw.Draw(img)
    f = mont(22 * SS, 700)
    text = "EXPERIENCE MORE IN CALIFORNIA"
    tw = tracked_width(d, text, f, 7 * SS)
    x = (w - tw) / 2
    tracked(d, (x, h / 2 + 8 * SS), text, f, 7 * SS, GOLD)
    for x1, x2 in ((x - 150 * SS, x - 40 * SS), (x + tw + 40 * SS, x + tw + 150 * SS)):
        d.rounded_rectangle((x1, h / 2 - 2 * SS, x2, h / 2 + 1 * SS), radius=SS, fill=GOLD + (170,))
    d.rounded_rectangle((1, 1, w - 2, h - 2), radius=h // 2, outline=(40, 46, 60), width=2 * SS)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(img, (0, 0), rounded_mask((w, h), h // 2))
    return out.resize((1600, 74), Image.LANCZOS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    logo_w, logo_f, sky = badge_white(), badge_filled(), scene()
    logo_w.save(ROOT / "assets" / "logo_white.png")
    logo_f.save(ROOT / "assets" / "logo_badge.png")
    sq = Image.new("RGBA", (1024, 1024), (0, 0, 0, 255))
    lg = logo_w.resize((860, int(860 * logo_w.size[1] / logo_w.size[0])), Image.LANCZOS)
    sq.alpha_composite(lg, ((1024 - lg.size[0]) // 2, (1024 - lg.size[1]) // 2))
    sq.convert("RGB").save(ROOT / "assets" / "logo_avatar.png")
    for key, title in TITLES.items():
        b = make_banner(title, logo_w, logo_f, sky)
        b.resize((OUT_W, int(H * OUT_W / W)), Image.LANCZOS).save(OUT / f"{key}.png", optimize=True)
    f = make_footer()
    f.resize((OUT_W, int(f.height * OUT_W / f.width)), Image.LANCZOS).save(OUT / "footer.png", optimize=True)
    for name in ("banner_stars.jpg", "banner_stripes.png", "banner_skyline.png"):
        Image.open(SRC / name).convert("RGB").save(OUT / ("csrp_" + Path(name).stem.replace("banner_", "") + ".png"), optimize=True)
    print(f"Wrote {len(TITLES)} banners (professional style), footer and logos to {OUT}")


if __name__ == "__main__":
    main()
