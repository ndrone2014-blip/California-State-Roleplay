"""Generate the panel banners, footer strip and logo files from the CSRP artwork.

Run from the repository root:   python tools/make_banners.py
Output goes to assets/banners/ and assets/ (logo files). Edit TITLES below to add or rename banners.
Requires Pillow (already in requirements.txt).
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "assets" / "source"
OUT = ROOT / "assets" / "banners"
FONTS = ROOT / "assets" / "fonts"

# file name -> big title text
TITLES = {
    "information": "INFORMATION",
    "dashboard": "DASHBOARD",
    "sessions": "SESSIONS",
    "applications": "APPLICATIONS",
    "marketplace": "MARKETPLACE",
    "assistance": "ASSISTANCE",
    "verification": "VERIFICATION",
    "leaderboard": "LEADERBOARD",
    "economy": "ECONOMY",
    "market": "CRYPTO MARKET",
    "levels": "LEVELS",
    "dispatch": "DISPATCH",
    "welcome": "WELCOME",
    "regulations": "REGULATIONS",
    "staff": "STAFF",
    "moderation": "MODERATION",
    "shifts": "SHIFTS",
    "giveaway": "GIVEAWAY",
}
SUBTITLE = "Experience More in California"
TAG = "CALIFORNIA STATE ROLEPLAY"

W, H = 1600, 400
RADIUS = 46


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / name), size)


def badge() -> Image.Image:
    """White badge on transparency, cut from the starred banner."""
    src = Image.open(SRC / "banner_stars.jpg").convert("L").crop((575, 18, 1112, 580))
    alpha = src.point(lambda p: 0 if p < 40 else min(255, int((p - 40) * 1.35)))
    out = Image.new("RGBA", src.size, (255, 255, 255, 0))
    out.putalpha(alpha)
    return out


def rounded_mask(size, radius) -> Image.Image:
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, size[0] - 1, size[1] - 1), radius=radius, fill=255)
    return m


def background(w: int, h: int) -> Image.Image:
    bg = Image.new("RGB", (w, h), (8, 9, 12))
    px = ImageDraw.Draw(bg)
    for x in range(w):  # left-to-right charcoal gradient
        t = x / w
        c = int(14 + 26 * t)
        px.line([(x, 0), (x, h)], fill=(c, c + 1, c + 4))
    # soft light glow on the right
    glow = Image.new("L", (w, h), 0)
    ImageDraw.Draw(glow).ellipse((int(w * 0.55), -h, int(w * 1.25), h * 2), fill=90)
    glow = glow.filter(ImageFilter.GaussianBlur(120))
    bg = Image.composite(Image.new("RGB", (w, h), (70, 74, 84)), bg, glow)
    return bg


def make_banner(title: str, logo: Image.Image) -> Image.Image:
    img = background(W, H).convert("RGBA")
    # diagonal light streaks
    streaks = Image.new("L", (W, H), 0)
    sd = ImageDraw.Draw(streaks)
    for x0, wdt, a in ((620, 90, 26), (760, 30, 18), (1040, 160, 14)):
        sd.polygon([(x0, 0), (x0 + wdt, 0), (x0 + wdt - 180, H), (x0 - 180, H)], fill=a)
    img.alpha_composite(Image.merge("RGBA", (Image.new("L", (W, H), 255),) * 3 + (streaks.filter(ImageFilter.GaussianBlur(6)),)))
    # badge on the right, with a dark glow behind it so it stays crisp
    target_h = H - 70
    big = logo.resize((int(logo.size[0] * target_h / logo.size[1]), target_h), Image.LANCZOS)
    bx, by = W - big.size[0] - 80, (H - big.size[1]) // 2
    halo = Image.new("L", (W, H), 0)
    halo.paste(big.getchannel("A").point(lambda a: 255 if a > 10 else 0).filter(ImageFilter.MaxFilter(9)), (bx, by))
    img.alpha_composite(Image.merge("RGBA", (Image.new("L", (W, H), 0),) * 3 + (halo.filter(ImageFilter.GaussianBlur(18)).point(lambda a: int(a * 0.8)),)))
    img.alpha_composite(big, (bx, by))
    d = ImageDraw.Draw(img)
    # tag pill
    tag_font = font("Poppins-Bold.ttf", 25)
    small = logo.resize((34, int(34 * logo.size[1] / logo.size[0])))
    tw = d.textlength(TAG, font=tag_font)
    d.rounded_rectangle((44, 40, 44 + 34 + 26 + tw + 24, 88), radius=24, outline=(255, 255, 255, 230), width=3)
    img.alpha_composite(small, (58, 64 - small.size[1] // 2))
    d.text((44 + 34 + 30, 64), TAG, font=tag_font, fill=(255, 255, 255), anchor="lm")
    # title (shrinks to fit)
    size = 150
    max_w = W - big.size[0] - 140
    while size > 60:
        tf = font("Poppins-BoldItalic.ttf", size)
        if d.textlength(title, font=tf) <= max_w:
            break
        size -= 6
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).text((50, 222), title, font=tf, fill=(0, 0, 0, 200), anchor="ls")
    img.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(8)))
    d.text((44, 216), title, font=tf, fill=(255, 255, 255), anchor="ls")
    d.text((50, 290), SUBTITLE, font=font("Poppins-Italic.ttf", 40), fill=(225, 228, 235), anchor="ls")
    # white frame
    d.rounded_rectangle((14, 14, W - 15, H - 15), radius=RADIUS - 10, outline=(255, 255, 255, 210), width=3)
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    out.paste(img, (0, 0), rounded_mask((W, H), RADIUS))
    return out


def make_footer() -> Image.Image:
    w, h = 1600, 64
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    bar = background(w, h).convert("RGBA")
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).polygon([(24, 0), (w, 0), (w - 24, h), (0, h)], fill=255)   # slanted ends like a ribbon
    mask = Image.composite(mask, Image.new("L", (w, h), 0), rounded_mask((w, h), 30))
    img.paste(bar, (0, 0), mask)
    d = ImageDraw.Draw(img)
    d.text((w // 2, h // 2 + 2), SUBTITLE, font=font("Poppins-Italic.ttf", 30), fill=(240, 242, 246), anchor="mm")
    return img


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    logo = badge()
    logo.save(ROOT / "assets" / "logo_white.png")
    # square avatar / thumbnail (black background)
    sq = Image.new("RGBA", (1024, 1024), (0, 0, 0, 255))
    lg = logo.resize((860, int(860 * logo.size[1] / logo.size[0])))
    sq.alpha_composite(lg, ((1024 - lg.size[0]) // 2, (1024 - lg.size[1]) // 2))
    sq.convert("RGB").save(ROOT / "assets" / "logo_avatar.png")
    for key, title in TITLES.items():
        make_banner(title, logo).save(OUT / f"{key}.png", optimize=True)
    make_footer().save(OUT / "footer.png", optimize=True)
    # the three original banners, ready to use as server/bot banners
    for name in ("banner_stars.jpg", "banner_stripes.png", "banner_skyline.png"):
        Image.open(SRC / name).convert("RGB").save(OUT / ("csrp_" + Path(name).stem.replace("banner_", "") + ".png"), optimize=True)
    print(f"Wrote {len(TITLES)} banners, footer and logos to {OUT}")


if __name__ == "__main__":
    main()
