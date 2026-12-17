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


# ------------------------------------------------------------------ banner (night style: matches the CSRP logo)
import math
import random


def ridge(w: int, base: float, amp: float, seed: int, peaks: int) -> list:
    """A mountain ridge line: a few big peaks plus small jagged detail."""
    rnd = random.Random(seed)
    phases = [rnd.uniform(0, math.tau) for _ in range(4)]
    pts = []
    for x in range(0, w + 8, 8):
        t = x / w
        y = base
        y -= amp * 0.55 * (0.5 + 0.5 * math.sin(t * math.tau * peaks * 0.5 + phases[0]))
        y -= amp * 0.30 * (0.5 + 0.5 * math.sin(t * math.tau * peaks * 1.3 + phases[1]))
        y -= amp * 0.10 * (0.5 + 0.5 * math.sin(t * math.tau * peaks * 4.1 + phases[2]))
        y -= amp * 0.05 * rnd.random()
        pts.append((x, y))
    return pts


def palm(d: ImageDraw.ImageDraw, x: float, ground: float, height: float, lean: float, fill) -> None:
    """A palm tree silhouette: curved tapering trunk and drooping fronds."""
    top = (x + lean * height, ground - height)
    n = 24
    left, right = [], []
    for i in range(n + 1):
        t = i / n
        cx = x + lean * height * (t ** 1.6)
        cy = ground - height * t
        wdt = height * (0.045 - 0.025 * t)
        left.append((cx - wdt, cy))
        right.append((cx + wdt, cy))
    d.polygon(left + right[::-1], fill=fill)
    for k in range(9):
        ang = math.radians(-180 + k * 22.5 + (lean * 20))
        length = height * (0.42 if k in (0, 8) else 0.5)
        droop = height * (0.30 if k in (0, 1, 7, 8) else 0.14)
        pts_a, pts_b = [], []
        for i in range(13):
            t = i / 12
            px = top[0] + math.cos(ang) * length * t
            py = top[1] + math.sin(ang) * length * t * 0.55 + droop * t * t
            w = height * 0.055 * math.sin(math.pi * min(1, t * 1.15))
            nx, ny = -math.sin(ang), math.cos(ang)
            pts_a.append((px + nx * w, py + ny * w))
            pts_b.append((px - nx * w * 0.4, py - ny * w * 0.4))
        d.polygon(pts_a + pts_b[::-1], fill=fill)
    d.ellipse((top[0] - height * 0.035, top[1] - height * 0.03, top[0] + height * 0.035, top[1] + height * 0.04), fill=fill)


def make_background(_sky=None) -> Image.Image:
    img = hgradient(W, H, (10, 11, 14), (28, 30, 35)).convert("RGBA")
    # soft light behind the badge
    glow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glow).ellipse((W - 820, -260, W - 60, H + 260), fill=95)
    img.alpha_composite(Image.merge("RGBA", (Image.new("L", (W, H), 150),) * 3 + (glow.filter(ImageFilter.GaussianBlur(150)),)))
    # far mountains, then nearer hills (very faint, like the reference)
    for base, amp, seed, peaks, col in ((H * 0.80, H * 0.30, 3, 5, (60, 63, 71, 120)), (H * 0.93, H * 0.22, 9, 7, (36, 38, 44, 200))):
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(layer).polygon(ridge(W, base, amp, seed, peaks) + [(W, H), (0, H)], fill=col)
        img.alpha_composite(layer.filter(ImageFilter.GaussianBlur(2)))
    # palm silhouettes on the right, around the badge
    k = 2
    pl = Image.new("RGBA", (W * k, H * k), (0, 0, 0, 0))
    pd = ImageDraw.Draw(pl)
    for x, h, lean in ((0.655, 0.30, -0.12), (0.695, 0.40, 0.08), (0.735, 0.33, 0.16), (0.915, 0.36, -0.10), (0.955, 0.50, 0.06),
                       (0.99, 0.34, -0.14)):
        palm(pd, x * W * k, H * k + 6, h * H * k, lean, (8, 9, 11, 235))
    img.alpha_composite(pl.resize((W, H), Image.LANCZOS))
    # dark fade at the bottom and on the left so the title stays readable
    shade = Image.new("L", (W, H), 0)
    sd = ImageDraw.Draw(shade)
    for y in range(H):
        sd.line([(0, y), (W, y)], fill=int(110 * max(0, (y - H * 0.75) / (H * 0.25))))
    img.alpha_composite(Image.merge("RGBA", (Image.new("L", (W, H), 0),) * 3 + (shade,)))
    left = hgradient(W, H, (120, 120, 120), (0, 0, 0)).convert("L").point(lambda p: int(p * 0.9))
    img.alpha_composite(Image.merge("RGBA", (Image.new("L", (W, H), 6),) * 3 + (left,)))
    return img


def spaced(d: ImageDraw.ImageDraw, xy, text: str, fnt, spacing: float, fill="white") -> float:
    """Letter-spaced text; returns the x after the last letter."""
    x, y = xy
    for ch in text:
        d.text((x, y), ch, font=fnt, fill=fill, anchor="ls")
        x += d.textlength(ch, font=fnt) + spacing
    return x


def make_banner(title: str, logo_w: Image.Image, logo_f: Image.Image, sky=None) -> Image.Image:
    img = make_background()
    d = ImageDraw.Draw(img)

    # badge on the right with a white edge, soft glow and drop shadow
    target_h = int(H * 0.86)
    big = logo_f.resize((int(logo_f.size[0] * target_h / logo_f.size[1]), target_h), Image.LANCZOS)
    bx, by = W - big.size[0] - 120, (H - target_h) // 2 + 4
    a = big.getchannel("A")
    halo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    halo.paste(Image.new("RGBA", big.size, (255, 255, 255, 255)), (bx, by), a.point(lambda v: int(v * 0.35)))
    img.alpha_composite(halo.filter(ImageFilter.GaussianBlur(30)))
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sh.paste(Image.new("RGBA", big.size, (0, 0, 0, 255)), (bx + 10, by + 14), a.point(lambda v: int(v * 0.7)))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(12)))
    img.alpha_composite(big, (bx, by))

    # tag line:  ——  CALIFORNIA STATE ROLEPLAY
    fb, fl = poppins(30, "Bold"), poppins(30, "Regular")
    d.rounded_rectangle((74, 104, 120, 110), radius=3, fill="white")
    x = spaced(d, (140, 118), TAG_BOLD, fb, 5)
    spaced(d, (x + 12, 118), TAG_LIGHT, fl, 5, fill=(225, 227, 232))

    # big title (heavy italic, shrinks to fit left of the badge)
    max_w = bx - 120
    size = 190
    while size > 70:
        tf = poppins(size, "BoldItalic")
        if d.textlength(title, font=tf) + size * 0.04 <= max_w:
            break
        size -= 6
    ty = 264 if size >= 150 else 250
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sh).text((66, ty + 8), title, font=tf, fill=(0, 0, 0, 170), anchor="ls", stroke_width=3, stroke_fill=(0, 0, 0, 170))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(9)))
    d = ImageDraw.Draw(img)
    d.text((62, ty), title, font=tf, fill="white", anchor="ls", stroke_width=max(2, size // 55), stroke_fill="white")

    # Experience More in **California**
    fp, fpb = poppins(48, "Regular"), poppins(48, "Bold")
    d.text((74, 360), SUB_PLAIN + " ", font=fp, fill="white", anchor="ls")
    d.text((74 + d.textlength(SUB_PLAIN + " ", font=fp), 360), SUB_SCRIPT, font=fpb, fill="white", anchor="ls")

    # thin edge + rounded corners
    d.rounded_rectangle((1, 1, W - 2, H - 2), radius=RADIUS - 18, outline=(58, 60, 66), width=2)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.paste(img, (0, 0), rounded_mask((W, H), RADIUS - 18))
    return out


def make_footer() -> Image.Image:
    w, h = 1600, 74
    img = hgradient(w, h, (12, 13, 16), (30, 32, 37)).convert("RGBA")
    d = ImageDraw.Draw(img)
    fp, fpb = poppins(30, "Regular"), poppins(30, "Bold")
    total = d.textlength(SUB_PLAIN + " ", font=fp) + d.textlength(SUB_SCRIPT, font=fpb)
    x = (w - total) / 2
    d.text((x, h // 2 + 11), SUB_PLAIN + " ", font=fp, fill="white", anchor="ls")
    d.text((x + d.textlength(SUB_PLAIN + " ", font=fp), h // 2 + 11), SUB_SCRIPT, font=fpb, fill="white", anchor="ls")
    d.rounded_rectangle((x - 70, h // 2 - 2, x - 30, h // 2 + 2), radius=2, fill=(200, 202, 208))
    d.rounded_rectangle((x + total + 30, h // 2 - 2, x + total + 70, h // 2 + 2), radius=2, fill=(200, 202, 208))
    d.rounded_rectangle((1, 1, w - 2, h - 2), radius=h // 2 - 1, outline=(58, 60, 66), width=2)
    out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    out.paste(img, (0, 0), rounded_mask((w, h), h // 2))
    return out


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
    print(f"Wrote {len(TITLES)} banners (night style), footer and logos to {OUT}")


if __name__ == "__main__":
    main()
