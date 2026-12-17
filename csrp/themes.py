"""Holiday themes: every banner (and the footer strip) gets a seasonal look automatically.

The light-blue banners stay the same underneath; a theme adds snow and lights (Christmas), confetti (New Year),
hearts (Valentine's), stars and fireworks (4th of July), bats (Halloween) or falling leaves (Thanksgiving).
Themed copies are made once and cached in data/theme_cache/. [theme] mode in config.toml: "auto" (by date),
"off", or a theme name to force one. /setup theme changes it from Discord.
"""
from __future__ import annotations

import datetime
import math
import random
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "theme_cache"
VERSION = 2   # bump when the banner artwork changes

# theme -> list of (start month, start day, end month, end day), inclusive, in server time
DATES = {
    "newyear": [(12, 31, 12, 31), (1, 1, 1, 3)],
    "christmas": [(12, 1, 12, 30)],
    "valentines": [(2, 7, 2, 14)],
    "july4": [(7, 1, 7, 7)],
    "halloween": [(10, 15, 10, 31)],
    "thanksgiving": [(11, 20, 11, 30)],
}
NAMES = {"christmas": "Christmas", "newyear": "New Year", "valentines": "Valentine's Day", "july4": "4th of July",
         "halloween": "Halloween", "thanksgiving": "Thanksgiving"}


def theme_for(day: datetime.date) -> Optional[str]:
    for theme, ranges in DATES.items():
        for m1, d1, m2, d2 in ranges:
            if (m1, d1) <= (day.month, day.day) <= (m2, d2):
                return theme
    return None


OVERRIDE: Optional[str] = None     # set from Discord with /setup theme (saved in the database)


def current(mode: str, utc_offset_hours: float) -> Optional[str]:
    mode = (OVERRIDE or mode or "auto").lower()
    if mode in ("off", "none", "false", ""):
        return None
    if mode in DATES:
        return mode
    now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=utc_offset_hours)
    return theme_for(now.date())


# --------------------------------------------------------------------- drawing helpers
def _layer(size) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    lay = Image.new("RGBA", size, (0, 0, 0, 0))
    return lay, ImageDraw.Draw(lay)


def _tint(img: Image.Image, color, strength: float) -> Image.Image:
    over = Image.new("RGBA", img.size, color + (int(255 * strength),))
    over.putalpha(Image.eval(img.getchannel("A"), lambda a: int(a * strength)))
    out = img.copy()
    out.alpha_composite(over)
    return out


def _clip(lay: Image.Image, base: Image.Image) -> Image.Image:
    """Keep decorations inside the banner's rounded shape."""
    a = lay.getchannel("A")
    lay.putalpha(Image.composite(a, Image.new("L", a.size, 0), base.getchannel("A").point(lambda v: 255 if v > 10 else 0)))
    return lay


def _heart(d, x, y, r, fill) -> None:
    d.ellipse((x - r, y - r, x, y), fill=fill)
    d.ellipse((x, y - r, x + r, y), fill=fill)
    d.polygon([(x - r, y - r * 0.4), (x + r, y - r * 0.4), (x, y + r)], fill=fill)


def _star(d, x, y, r, fill, points=5) -> None:
    pts = []
    for i in range(points * 2):
        ang = math.pi / points * i - math.pi / 2
        rr = r if i % 2 == 0 else r * 0.45
        pts.append((x + rr * math.cos(ang), y + rr * math.sin(ang)))
    d.polygon(pts, fill=fill)


def _bat(d, x, y, s, fill) -> None:
    d.polygon([(x, y), (x - 1.4 * s, y - 0.5 * s), (x - 2.2 * s, y - 0.1 * s), (x - 1.8 * s, y + 0.25 * s), (x - 1.1 * s, y + 0.05 * s),
               (x - 0.6 * s, y + 0.45 * s), (x, y + 0.2 * s), (x + 0.6 * s, y + 0.45 * s), (x + 1.1 * s, y + 0.05 * s),
               (x + 1.8 * s, y + 0.25 * s), (x + 2.2 * s, y - 0.1 * s), (x + 1.4 * s, y - 0.5 * s)], fill=fill)
    d.ellipse((x - 0.35 * s, y - 0.35 * s, x + 0.35 * s, y + 0.35 * s), fill=fill)


# --------------------------------------------------------------------- themes
def christmas(img: Image.Image, rnd: random.Random) -> Image.Image:
    w, h = img.size
    img = _tint(img, (190, 225, 255), 0.10)
    lay, d = _layer(img.size)
    # snow bank along the bottom
    pts = [(0, h)]
    for x in range(0, w + 40, 40):
        pts.append((x, h - (10 if h < 100 else 22) - 6 * math.sin(x / 55)))
    pts.append((w, h))
    d.polygon(pts, fill=(255, 255, 255, 235))
    # string lights along the top
    if h >= 100:
        sag = [(x, 18 + 10 * math.sin(math.pi * (x % 200) / 200)) for x in range(0, w + 1, 10)]
        d.line(sag, fill=(40, 60, 40, 220), width=2)
        colors = [(235, 50, 50), (60, 190, 80), (250, 200, 50), (70, 140, 240)]
        for i, x in enumerate(range(20, w, 50)):
            y = 18 + 10 * math.sin(math.pi * (x % 200) / 200)
            c = colors[i % 4]
            d.ellipse((x - 9, y - 3, x + 9, y + 15), fill=c + (120,))
            d.ellipse((x - 5, y, x + 5, y + 12), fill=c + (255,))
    lay = lay.filter(ImageFilter.GaussianBlur(0.6))
    # snowflakes
    d = ImageDraw.Draw(lay)
    for _ in range(int(w * h / 2600)):
        x, y, r = rnd.randint(0, w), rnd.randint(0, h), rnd.choice([1.5, 2, 2.5, 3, 4])
        d.ellipse((x - r, y - r, x + r, y + r), fill=(255, 255, 255, rnd.randint(150, 240)))
    img.alpha_composite(_clip(lay, img))
    return img


def newyear(img: Image.Image, rnd: random.Random) -> Image.Image:
    w, h = img.size
    lay, d = _layer(img.size)
    colors = [(250, 205, 60), (235, 70, 120), (80, 170, 250), (120, 220, 140), (255, 255, 255), (190, 120, 250)]
    for _ in range(int(w * h / 1800)):
        x, y = rnd.randint(0, w), rnd.randint(0, h)
        c = rnd.choice(colors) + (rnd.randint(170, 240),)
        if rnd.random() < 0.6:
            ang = rnd.random() * math.pi
            dx, dy = 6 * math.cos(ang), 6 * math.sin(ang)
            d.line((x - dx, y - dy, x + dx, y + dy), fill=c, width=4)
        else:
            d.ellipse((x - 3, y - 3, x + 3, y + 3), fill=c)
    for _ in range(max(2, w // 300)):
        _star(d, rnd.randint(40, w - 40), rnd.randint(10, max(11, h // 3)), 10 if h > 100 else 5, (255, 225, 120, 230), 4)
    img.alpha_composite(_clip(lay, img))
    return img


def valentines(img: Image.Image, rnd: random.Random) -> Image.Image:
    w, h = img.size
    img = _tint(img, (255, 150, 190), 0.16)
    lay, d = _layer(img.size)
    for _ in range(int(w * h / 9000) + 3):
        r = rnd.randint(6, 18) if h > 100 else rnd.randint(4, 8)
        _heart(d, rnd.randint(0, w), rnd.randint(0, h), r, rnd.choice([(240, 70, 120), (255, 130, 170), (255, 255, 255)]) +
               (rnd.randint(140, 220),))
    img.alpha_composite(_clip(lay, img))
    return img


def july4(img: Image.Image, rnd: random.Random) -> Image.Image:
    w, h = img.size
    lay, d = _layer(img.size)
    if h >= 100:
        for _ in range(3):   # fireworks
            cx, cy, r = rnd.randint(60, w // 2), rnd.randint(40, h // 2), rnd.randint(40, 70)
            c = rnd.choice([(230, 50, 60), (255, 255, 255), (60, 110, 230)])
            for k in range(16):
                a = 2 * math.pi * k / 16
                d.line((cx + 0.3 * r * math.cos(a), cy + 0.3 * r * math.sin(a), cx + r * math.cos(a), cy + r * math.sin(a)),
                       fill=c + (210,), width=3)
    for _ in range(int(w * h / 7000) + 4):
        _star(d, rnd.randint(0, w), rnd.randint(0, h), rnd.randint(5, 11) if h > 100 else 4,
              rnd.choice([(230, 50, 60), (255, 255, 255), (60, 110, 230)]) + (220,))
    d.rectangle((0, h - (8 if h > 100 else 4), w, h), fill=(230, 50, 60, 200))
    img.alpha_composite(_clip(lay, img))
    return img


def halloween(img: Image.Image, rnd: random.Random) -> Image.Image:
    w, h = img.size
    img = _tint(img, (255, 140, 40), 0.22)
    lay, d = _layer(img.size)
    if h >= 100:
        d.ellipse((w * 0.42, 14, w * 0.42 + 60, 74), fill=(255, 236, 170, 200))
        # spider web in the top-left corner
        for k in range(1, 5):
            d.arc((-k * 30, -k * 30, k * 30, k * 30), 0, 90, fill=(255, 255, 255, 140), width=2)
        for a in (0, 22, 45, 67, 90):
            d.line((0, 0, 130 * math.cos(math.radians(a)), 130 * math.sin(math.radians(a))), fill=(255, 255, 255, 140), width=2)
    for _ in range(4 if h > 100 else 3):
        s = rnd.randint(10, 18) if h > 100 else 5
        _bat(d, rnd.randint(int(w * 0.1), int(w * 0.65)), rnd.randint(s, max(s + 1, h // 2)), s, (30, 20, 30, 230))
    img.alpha_composite(_clip(lay, img))
    return img


def thanksgiving(img: Image.Image, rnd: random.Random) -> Image.Image:
    w, h = img.size
    img = _tint(img, (240, 160, 70), 0.14)
    lay, d = _layer(img.size)
    for _ in range(int(w * h / 16000) + 3):
        x, y = rnd.randint(0, w), rnd.randint(0, h)
        r = rnd.randint(6, 12) if h > 100 else 4
        c = rnd.choice([(200, 80, 30), (230, 140, 40), (170, 60, 30), (220, 180, 60)]) + (190,)
        leaf = Image.new("RGBA", (r * 4, r * 4), (0, 0, 0, 0))
        ImageDraw.Draw(leaf).ellipse((r, 0, r * 3, r * 4), fill=c)
        leaf = leaf.rotate(rnd.randint(0, 180), resample=Image.BICUBIC)
        lay.alpha_composite(leaf, (max(0, min(w - r * 4, x)), max(0, min(h - r * 4, y))))
    img.alpha_composite(_clip(lay, img))
    return img


THEMES = {"christmas": christmas, "newyear": newyear, "valentines": valentines, "july4": july4, "halloween": halloween,
          "thanksgiving": thanksgiving}


def themed_path(src: Path, theme: Optional[str]) -> Path:
    """The themed copy of a banner (made on first use). Returns the original when there's no theme."""
    if not theme or theme not in THEMES or not src.exists():
        return src
    out = CACHE / f"{theme}-v{VERSION}" / src.name
    if out.exists() and out.stat().st_mtime >= src.stat().st_mtime:
        return out
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        img = Image.open(src).convert("RGBA")
        img = THEMES[theme](img, random.Random(src.stem))
        img.save(out)
        return out
    except Exception:   # noqa: BLE001 - a theme must never break a panel
        return src
