"""Draws a California Daily News front page (old-paper look) with Pillow. Pure image code, no Discord, so it is tested offline.

edition = {
    "masthead": "Los Angeles Daily Report", "date": "12 Dec, 2026", "corner": "CALRPX",
    "headline": "...", "brief_title": "CITY BRIEF", "brief": "...",
    "side_headline": "...", "side_story": "...", "caption": "...",
}
"""
from __future__ import annotations

import io
import random
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"
ASSETS = FONTS.parent
INK = (28, 24, 20)
PAPER = (240, 232, 214)
W = 1100
M = 62                     # page margin


def font(name: str, size: int) -> ImageFont.FreeTypeFont:
    files = {"regular": "CrimsonText-Regular.ttf", "bold": "CrimsonText-Bold.ttf", "italic": "CrimsonText-Italic.ttf",
             "bolditalic": "CrimsonText-BoldItalic.ttf", "semibold": "CrimsonText-SemiBold.ttf",
             "script": "TeXGyreChorus-MediumItalic.otf"}
    try:
        return ImageFont.truetype(str(FONTS / files[name]), size)
    except OSError:
        return ImageFont.load_default()


def wrap(draw: ImageDraw.ImageDraw, text: str, f: ImageFont.FreeTypeFont, width: int) -> list[str]:
    lines: list[str] = []
    for para in (text or "").split("\n"):
        words, cur = para.split(), ""
        for w in words:
            test = f"{cur} {w}".strip()
            if draw.textlength(test, font=f) <= width:
                cur = test
            else:
                if cur:
                    lines.append(cur)
                cur = w
        lines.append(cur)
    while lines and not lines[-1]:
        lines.pop()
    return lines


def justify(draw: ImageDraw.ImageDraw, xy: tuple[int, int], line: str, f: ImageFont.FreeTypeFont, width: int,
            last: bool) -> None:
    """Newspaper-style justified line (the last line of a paragraph stays left-aligned)."""
    words = line.split()
    if last or len(words) < 2:
        draw.text(xy, line, font=f, fill=INK)
        return
    total = sum(draw.textlength(w, font=f) for w in words)
    gap = (width - total) / (len(words) - 1)
    if gap > f.size * 1.2:                       # too stretched: leave it ragged
        draw.text(xy, line, font=f, fill=INK)
        return
    x = xy[0]
    for w in words:
        draw.text((x, xy[1]), w, font=f, fill=INK)
        x += draw.textlength(w, font=f) + gap


def text_block(draw: ImageDraw.ImageDraw, x: int, y: int, width: int, text: str, f: ImageFont.FreeTypeFont,
               leading: float = 1.32) -> int:
    lh = int(f.size * leading)
    for para in (text or "").split("\n"):
        lines = wrap(draw, para, f, width)
        for i, line in enumerate(lines):
            justify(draw, (x, y), line, f, width, last=i == len(lines) - 1)
            y += lh
        y += lh // 3
    return y


def fit_headline(draw: ImageDraw.ImageDraw, text: str, width: int, max_lines: int, start: int, kind: str = "bolditalic",
                 upper: bool = True):
    text = text.upper() if upper else text
    size = start
    while size > 22:
        f = font(kind, size)
        lines = wrap(draw, text, f, width)
        if len(lines) <= max_lines:
            return f, lines
        size -= 3
    f = font(kind, size)
    return f, wrap(draw, text, f, width)[:max_lines]


def paper(h: int) -> Image.Image:
    rnd = random.Random(42)
    img = Image.new("RGB", (W, h), PAPER)
    noise = Image.effect_noise((W // 2, h // 2), 18).resize((W, h)).convert("L")
    img = Image.composite(Image.new("RGB", (W, h), (225, 214, 190)), img, noise.point(lambda v: max(0, v - 110)))
    d = ImageDraw.Draw(img, "RGBA")
    for _ in range(60):                                       # faint stains
        x, y, r = rnd.randint(0, W), rnd.randint(0, h), rnd.randint(30, 140)
        d.ellipse((x - r, y - r, x + r, y + r), fill=(170, 140, 90, rnd.randint(4, 10)))
    vignette = Image.new("L", (W, h), 0)
    ImageDraw.Draw(vignette).rectangle((40, 40, W - 40, h - 40), fill=255)
    vignette = vignette.filter(ImageFilter.GaussianBlur(70))
    return Image.composite(img, Image.new("RGB", (W, h), (205, 188, 155)), vignette)


def photo_box(img: Image.Image, photo: Optional[bytes], box: tuple[int, int, int, int]) -> None:
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    pic = None
    if photo:
        try:
            pic = ImageOps.fit(Image.open(io.BytesIO(photo)).convert("RGB"), (w, h), Image.LANCZOS)
        except Exception:   # noqa: BLE001 - a broken upload just falls back to the emblem
            pic = None
    if pic is None:
        pic = Image.new("RGB", (w, h), (52, 60, 72))
        logo_path = ASSETS / "logo_badge.png"
        if logo_path.exists():
            logo = Image.open(logo_path).convert("RGBA")
            s = int(h * 0.8)
            logo = logo.resize((int(logo.width * s / logo.height), s), Image.LANCZOS)
            pic.paste(logo, ((w - logo.width) // 2, (h - logo.height) // 2), logo)
    # newsprint look: slight sepia, soft contrast
    gray = ImageOps.grayscale(pic)
    sepia = ImageOps.colorize(gray, (30, 26, 22), (238, 228, 205))
    pic = Image.blend(pic, sepia, 0.35)
    img.paste(pic, (x0, y0))
    ImageDraw.Draw(img).rectangle(box, outline=INK, width=2)


def emblem(img: Image.Image, center: tuple[int, int], size: int) -> None:
    logo_path = ASSETS / "logo_badge.png"
    if not logo_path.exists():
        return
    logo = Image.open(logo_path).convert("RGBA")
    logo = logo.resize((int(logo.width * size / logo.height), size), Image.LANCZOS)
    img.paste(logo, (center[0] - logo.width // 2, center[1] - logo.height // 2), logo)


def render(ed: dict, photo: Optional[bytes] = None) -> io.BytesIO:
    tmp = Image.new("RGB", (W, 10))
    d0 = ImageDraw.Draw(tmp)
    left_w = 330
    right_x = M + left_w + 28
    right_w = W - M - right_x
    body = font("regular", 23)
    side_body = font("regular", 21)
    brief_lines = sum(len(wrap(d0, p, body, left_w)) + 0.33 for p in (ed.get("brief") or "").split("\n"))
    side_lines = sum(len(wrap(d0, p, side_body, W - 2 * M - 260)) + 0.33 for p in (ed.get("side_story") or "").split("\n"))
    top_h = max(int(brief_lines * 23 * 1.32) + 110, 600)
    h = 260 + top_h + int(side_lines * 21 * 1.32) + 200
    img = paper(h)
    d = ImageDraw.Draw(img)

    # ---- top line: "Limited edition"
    y = 44
    tag = ed.get("edition_label") or "Limited edition"
    tf = font("italic", 26)
    tw = d.textlength(tag, font=tf)
    d.line((M, y + 15, W / 2 - tw / 2 - 16, y + 15), fill=INK, width=3)
    d.line((W / 2 + tw / 2 + 16, y + 15, W - M, y + 15), fill=INK, width=3)
    d.text((W / 2, y + 15), tag, font=tf, fill=INK, anchor="mm")

    # ---- masthead
    y = 104
    mast = ed.get("masthead") or "Los Angeles Daily Report"
    mf = font("script", 76)
    while d.textlength(mast, font=mf) > W - 2 * M - 2 * 170 and mf.size > 36:
        mf = font("script", mf.size - 4)
    d.text((W / 2, y + 26), mast, font=mf, fill=INK, anchor="mm")
    mw = d.textlength(mast, font=mf)
    for sx in (W / 2 - mw / 2 - 28, W / 2 + mw / 2 + 28):       # four-point stars either side
        r, cy = 13, y + 26
        d.polygon([(sx, cy - r), (sx + 4, cy - 4), (sx + r, cy), (sx + 4, cy + 4), (sx, cy + r), (sx - 4, cy + 4),
                   (sx - r, cy), (sx - 4, cy - 4)], fill=INK)
    small = font("regular", 22)
    d.text((M, y + 26), ed.get("corner") or "", font=small, fill=INK, anchor="lm")
    d.text((W - M, y + 26), ed.get("date") or "", font=small, fill=INK, anchor="rm")

    # ---- heavy double rule
    y = 168
    d.rectangle((M, y, W - M, y + 9), fill=INK)
    d.rectangle((M, y + 15, W - M, y + 18), fill=INK)
    d.rectangle((M, y + 24, W - M, y + 26), fill=INK)
    y += 46

    # ---- left column: black "CITY BRIEF" box + brief
    box_h = 84
    d.rectangle((M, y, M + left_w, y + box_h), fill=(40, 36, 32))
    bt = (ed.get("brief_title") or "CITY BRIEF").upper()
    btf = font("semibold", 40)
    bl = wrap(d, bt, btf, left_w - 30)[:2]
    if len(bl) == 2:
        btf = font("semibold", 33)
        bl = wrap(d, bt, btf, left_w - 30)[:2]
    by = y + box_h / 2 - (len(bl) - 1) * btf.size * 0.55
    for i, line in enumerate(bl):
        d.text((M + left_w / 2, by + i * btf.size * 1.05), line, font=btf, fill=(245, 238, 222), anchor="mm")
    ly = text_block(d, M, y + box_h + 16, left_w, ed.get("brief") or "", body)

    # ---- right column: headline, rule, photo
    hf, hl = fit_headline(d, ed.get("headline") or "Breaking News", right_w, 3, 54)
    ry = y - 6
    for line in hl:
        d.text((right_x, ry), line, font=hf, fill=INK)
        ry += int(hf.size * 1.08)
    ry += 8
    d.rectangle((right_x, ry, W - M, ry + 4), fill=INK)
    ry += 22
    photo_bottom = max(ly - 40, ry + 300)
    photo_box(img, photo, (right_x, ry, W - M, photo_bottom))
    if ed.get("caption"):
        cf = font("italic", 20)
        d.text((right_x, photo_bottom + 8), wrap(d, ed["caption"], cf, right_w)[0], font=cf, fill=INK)
        photo_bottom += 34
    y = max(ly, photo_bottom) + 18

    # ---- bottom section
    d.rectangle((M, y, W - M, y + 6), fill=INK)
    d.rectangle((M, y + 11, W - M, y + 13), fill=INK)
    y += 34
    emblem(img, (M + 110, y + 110), 200)
    sx = M + 250
    sw = W - M - sx
    shf, shl = fit_headline(d, ed.get("side_headline") or "", sw, 2, 34, kind="semibold", upper=False)
    sy = y
    for line in shl:
        d.text((sx, sy), line, font=shf, fill=INK)
        sy += int(shf.size * 1.15)
    sy += 6
    sy = text_block(d, sx, sy, sw, ed.get("side_story") or "", side_body)
    y = max(sy, y + 230) + 10

    # ---- footer: Page 1
    pf = font("regular", 22)
    d.line((M, y + 12, W / 2 - 50, y + 12), fill=INK, width=3)
    d.line((W / 2 + 50, y + 12, W - M, y + 12), fill=INK, width=3)
    d.text((W / 2, y + 12), ed.get("page") or "Page 1", font=pf, fill=INK, anchor="mm")
    img = img.crop((0, 0, W, y + 50))
    # rounded corners like a clipping
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, img.width - 1, img.height - 1), radius=26, fill=255)
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    buf = io.BytesIO()
    out.save(buf, "PNG")
    buf.seek(0)
    return buf
