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
    "warning": "WARNING", "infraction": "INFRACTION", "promotion": "PROMOTION", "results": "APP RESULTS", "boosted": "SERVER BOOST", "news": "LA NEWS", "rpinfo": "ROLEPLAY INFO",
    "voice": "RADIO",
    "player_joined": "PLAYER JOINED", "player_left": "PLAYER LEFT", "detection": "DETECTION", "rdm": "RDM ALERT",
    "combat_log": "COMBAT LOG", "team_kill": "TEAM KILL", "appeals": "BAN APPEAL", "roster": "ROSTER", "training": "TRAINING",
    "server_stats": "SERVER STATS", "birthday": "BIRTHDAY", "staff_week": "STAFF OF THE WEEK", "strikes": "STAFF STRIKE",
    "daily": "DAILY REWARD", "backup": "BACKUP", "doctor": "HEALTH CHECK", "activity": "ACTIVITY CHECK",
    "session_schedule": "SESSION SCHEDULE", "session_report": "SESSION REPORT", "spot_open": "SPOT OPEN", "invites": "INVITES",
    "milestone": "MILESTONE", "raid": "RAID ALERT", "alt": "ALT ACCOUNT", "id_card": "ID CARD", "warrant": "WARRANT",
    "court": "COURT", "honeypot": "HONEYPOT", "honeypot_hit": "TRAP TRIGGERED", "business": "BUSINESS", "callsign": "CALLSIGNS",
    "roast": "ROAST CHAT",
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


# ------------------------------------------------------------------ banner
def make_background(sky: Image.Image) -> Image.Image:
    img = vgradient(W, H, SKY_TOP, SKY_BOT).convert("RGBA")
    # blurred skyline "photo" along the bottom
    m = sky.resize((W + 260, int(sky.size[1] * (W + 260) / sky.size[0])), Image.LANCZOS)
    layer = Image.new("RGBA", m.size, SCENE + (0,))
    layer.putalpha(m.point(lambda a: int(a * SCENE_ALPHA / 255)))
    layer = layer.filter(ImageFilter.GaussianBlur(7))
    img.alpha_composite(layer, (-130, H - m.size[1] + 120))
    # soft sun glow top-right and a light haze
    glow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glow).ellipse((W - 760, -380, W + 120, 360), fill=150 if not DARK else 60)
    img.alpha_composite(Image.merge("RGBA", (Image.new("L", (W, H), 255),) * 3 + (glow.filter(ImageFilter.GaussianBlur(140)),)))
    # darker band on the left so the white title stays readable
    band = hgradient(W, H, (70, 120, 185) if not DARK else (0, 0, 0), SKY_BOT).convert("RGBA")
    band.putalpha(hgradient(W, H, (150, 150, 150), (0, 0, 0)).convert("L"))
    img.alpha_composite(band)
    return img


def make_banner(title: str, logo_w: Image.Image, logo_f: Image.Image, sky: Image.Image) -> Image.Image:
    img = make_background(sky)
    d = ImageDraw.Draw(img)

    # tag pill: [logo] CALIFORNIA STATE ROLEPLAY
    fb, fl = poppins(28, "Bold"), poppins(28, "Medium")
    small = logo_w.resize((40, int(40 * logo_w.size[1] / logo_w.size[0])), Image.LANCZOS)
    tw = d.textlength(TAG_BOLD + " ", font=fb) + d.textlength(TAG_LIGHT, font=fl)
    x0, y0, ph = 52, 44, 56
    pill = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(pill).rounded_rectangle((x0, y0, x0 + 40 + 34 + tw + 26, y0 + ph), radius=ph // 2,
                                           outline=(255, 255, 255, 240), width=3, fill=(255, 255, 255, 45))
    img.alpha_composite(pill)
    img.alpha_composite(small, (x0 + 18, y0 + ph // 2 - small.size[1] // 2))
    tx = x0 + 18 + 40 + 14
    d.text((tx, y0 + ph // 2 + 1), TAG_BOLD + " ", font=fb, fill="white", anchor="lm")
    d.text((tx + d.textlength(TAG_BOLD + " ", font=fb), y0 + ph // 2 + 1), TAG_LIGHT, font=fl, fill="white", anchor="lm")

    # badge on the right, bigger than the frame like the character in the reference panels
    target_h = H
    big = logo_f.resize((int(logo_f.size[0] * target_h / logo_f.size[1]), target_h), Image.LANCZOS)
    bx, by = W - big.size[0] - 70, -12
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shadow = big.getchannel("A").point(lambda a: int(a * 0.55))
    sh.paste(Image.new("RGBA", big.size, (10, 30, 60, 255)), (bx + 14, by + 16), shadow)
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(14)))
    img.alpha_composite(big, (bx, by))

    # title (shrinks to fit the space left of the badge)
    max_w = bx - 70
    size = 168
    while size > 70:
        tf = poppins(size, "BoldItalic")
        if d.textlength(title, font=tf) <= max_w:
            break
        size -= 6
    shadowed_text(img, (44, 278), title, tf)

    # "Experience More in" + script "California"
    fp = poppins(42, "Regular")
    shadowed_text(img, (56, 352), SUB_PLAIN, fp, blur=5, offset=(2, 3), alpha=90)
    sx = 56 + ImageDraw.Draw(img).textlength(SUB_PLAIN + " ", font=fp)
    shadowed_text(img, (sx, 356), SUB_SCRIPT, script(70), blur=5, offset=(2, 3), alpha=90)

    # inner white frame
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((16, 16, W - 17, H - 17), radius=RADIUS - 14, outline=(255, 255, 255, 225), width=4)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.paste(img, (0, 0), rounded_mask((W, H), RADIUS))
    return out


def make_footer() -> Image.Image:
    w, h = 1600, 74
    bar = hgradient(w, h, BAR_A, BAR_B).convert("RGBA")
    # soft blurred skyline inside the ribbon too
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2, fill=255)
    cut = Image.new("L", (w, h), 0)
    ImageDraw.Draw(cut).polygon([(0, 0), (34, 0), (0, h)], fill=255)        # slanted left end
    ImageDraw.Draw(cut).polygon([(w, h), (w - 34, h), (w, 0)], fill=255)    # slanted right end
    mask = ImageChops.subtract(mask, cut)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    img.paste(bar, (0, 0), mask)
    d = ImageDraw.Draw(img)
    fp, fs = poppins(30, "Regular"), script(46)
    total = d.textlength(SUB_PLAIN + " ", font=fp) + d.textlength(SUB_SCRIPT, font=fs)
    x = (w - total) / 2
    shadowed_text(img, (int(x), h // 2 + 11), SUB_PLAIN, fp, blur=3, offset=(1, 2), alpha=120)
    shadowed_text(img, (int(x + d.textlength(SUB_PLAIN + " ", font=fp)), h // 2 + 13), SUB_SCRIPT, fs, blur=3, offset=(1, 2), alpha=120)
    return img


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
    print(f"Wrote {len(TITLES)} banners ({'dark' if DARK else 'light blue'} style), footer and logos to {OUT}")


if __name__ == "__main__":
    main()
