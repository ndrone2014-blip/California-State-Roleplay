"""Generated pictures: level-up cards, rank cards and crypto price charts (Pillow)."""
from __future__ import annotations

import io
from typing import Optional, Sequence

from PIL import Image, ImageDraw, ImageFont

from .settings import FONTS


def _font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    name = "Poppins-Bold.ttf" if bold else "Poppins-Regular.ttf"
    try:
        return ImageFont.truetype(str(FONTS / name), size)
    except OSError:
        return ImageFont.load_default()


def _avatar(data: Optional[bytes], size: int) -> Image.Image:
    try:
        av = Image.open(io.BytesIO(data)).convert("RGBA").resize((size, size)) if data else None
    except Exception:
        av = None
    if av is None:
        av = Image.new("RGBA", (size, size), (70, 72, 80, 255))
    mask = Image.new("L", (size * 4, size * 4), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
    mask = mask.resize((size, size), Image.LANCZOS)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(av, (0, 0), mask)
    return out


def _png(img: Image.Image) -> io.BytesIO:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    buf.seek(0)
    return buf


def _fit(draw: ImageDraw.ImageDraw, text: str, size: int, max_w: int) -> ImageFont.FreeTypeFont:
    f = _font(size)
    while size > 16 and draw.textlength(text, font=f) > max_w:
        size -= 2
        f = _font(size)
    return f


def plain_name(name: str) -> str:
    """Fancy Unicode letters (𝒜𝑔𝑒𝓃𝓉, ｆｕｌｌｗｉｄｔｈ…) become normal letters so the font can draw them
    instead of empty boxes. Anything still not drawable is dropped."""
    import unicodedata
    text = unicodedata.normalize("NFKC", name or "")
    out = "".join(ch for ch in text if ch.isprintable() and ord(ch) < 0x2000)
    return out.strip() or "Member"


def level_up_card(avatar: Optional[bytes], name: str, old: int, new: int) -> io.BytesIO:
    """Black card: avatar + name, then (old) -> (new) circles. Same idea as the example screenshot."""
    name = plain_name(name)
    s = 2  # render at 2x for crisp edges
    W, H = 900 * s, 270 * s
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, W - 1, H - 1), radius=34 * s, fill=(0, 0, 0, 255))
    d.rounded_rectangle((26 * s, 26 * s, 34 * s, H - 26 * s), radius=4 * s, fill=(255, 255, 255, 255))
    img.alpha_composite(_avatar(avatar, 92 * s), (62 * s, 34 * s))
    d.text((176 * s, 80 * s), name, font=_fit(d, name, 56 * s, W - 220 * s), fill="white", anchor="lm")
    cy, r = 192 * s, 54 * s
    left_x, right_x = 330 * s, 600 * s
    d.ellipse((left_x - r, cy - r, left_x + r, cy + r), outline="white", width=6 * s)
    d.ellipse((right_x - r, cy - r, right_x + r, cy + r), fill="white")
    f = _font(46 * s if max(old, new) < 100 else 36 * s)
    d.text((left_x, cy), str(old), font=f, fill="white", anchor="mm")
    d.text((right_x, cy), str(new), font=f, fill="black", anchor="mm")
    d.line((left_x + r + 22 * s, cy, right_x - r - 40 * s, cy), fill="white", width=5 * s)
    tip = right_x - r - 18 * s
    d.polygon([(tip, cy), (tip - 30 * s, cy - 16 * s), (tip - 30 * s, cy + 16 * s)], fill="white")
    return _png(img.resize((W // s, H // s), Image.LANCZOS))


def rank_card(avatar: Optional[bytes], name: str, level: int, xp: int, needed: int, rank: int, messages: int) -> io.BytesIO:
    name = plain_name(name)
    s = 2
    W, H = 900 * s, 260 * s
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, W - 1, H - 1), radius=34 * s, fill=(0, 0, 0, 255))
    d.rounded_rectangle((26 * s, 26 * s, 34 * s, H - 26 * s), radius=4 * s, fill="white")
    img.alpha_composite(_avatar(avatar, 150 * s), (60 * s, 55 * s))
    d.text((240 * s, 70 * s), name, font=_fit(d, name, 48 * s, 420 * s), fill="white", anchor="lm")
    d.text((W - 50 * s, 70 * s), f"RANK #{rank}   LEVEL {level}", font=_font(30 * s), fill="white", anchor="rm")
    d.text((240 * s, 128 * s), f"{messages:,} messages", font=_font(26 * s, bold=False), fill=(190, 192, 200), anchor="lm")
    d.text((W - 50 * s, 128 * s), f"{xp:,} / {needed:,} XP", font=_font(26 * s, bold=False), fill=(190, 192, 200), anchor="rm")
    x0, x1, y0, y1 = 240 * s, W - 50 * s, 165 * s, 205 * s
    d.rounded_rectangle((x0, y0, x1, y1), radius=20 * s, outline="white", width=3 * s)
    frac = max(0.0, min(1.0, xp / needed if needed else 0))
    if frac > 0.02:
        d.rounded_rectangle((x0 + 6 * s, y0 + 6 * s, x0 + 6 * s + int((x1 - x0 - 12 * s) * frac), y1 - 6 * s),
                            radius=14 * s, fill="white")
    return _png(img.resize((W // s, H // s), Image.LANCZOS))


def price_chart(symbol: str, name: str, points: Sequence[tuple[float, float]], currency: str = "$") -> io.BytesIO:
    """points = [(timestamp, price), ...] oldest first."""
    W, H = 1000, 460
    img = Image.new("RGB", (W, H), (17, 18, 22))
    d = ImageDraw.Draw(img)
    pad_l, pad_r, pad_t, pad_b = 90, 30, 80, 50
    prices = [p for _, p in points] or [0.0]
    lo, hi = min(prices), max(prices)
    if hi - lo < 1e-9:
        hi, lo = hi * 1.01 + 0.01, lo * 0.99
    up = prices[-1] >= prices[0]
    color = (59, 165, 93) if up else (237, 66, 69)
    change = (prices[-1] - prices[0]) / prices[0] * 100 if prices[0] else 0.0
    d.text((pad_l, 30), f"{symbol} · {name}", font=_font(30), fill="white", anchor="lm")
    label = f"{_fmt(prices[-1])}   {change:+.2f}%"
    f28 = _font(28)
    d.text((W - pad_r, 30), label, font=f28, fill=color, anchor="rm")
    # arrow triangle (the font has no ▲ glyph), drawn just left of the percentage
    pct_w = d.textlength(f"{change:+.2f}%", font=f28)
    tx = W - pad_r - pct_w - 18
    tri = [(tx - 9, 38), (tx + 9, 38), (tx, 22)] if up else [(tx - 9, 22), (tx + 9, 22), (tx, 38)]
    d.polygon(tri, fill=color)
    for i in range(5):
        y = pad_t + (H - pad_t - pad_b) * i / 4
        d.line((pad_l, y, W - pad_r, y), fill=(40, 42, 48), width=1)
        val = hi - (hi - lo) * i / 4
        d.text((pad_l - 10, y), _fmt(val), font=_font(16, bold=False), fill=(150, 152, 160), anchor="rm")
    if len(prices) >= 2:
        xy = [(pad_l + (W - pad_l - pad_r) * i / (len(prices) - 1),
               pad_t + (H - pad_t - pad_b) * (hi - p) / (hi - lo)) for i, p in enumerate(prices)]
        fill = xy + [(xy[-1][0], H - pad_b), (xy[0][0], H - pad_b)]
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        ImageDraw.Draw(overlay).polygon(fill, fill=color + (45,))
        img.paste(overlay, (0, 0), overlay)
        d.line(xy, fill=color, width=4, joint="curve")
    d.text((pad_l, H - 22), "Last 24 hours", font=_font(16, bold=False), fill=(150, 152, 160), anchor="lm")
    return _png(img)


def _fmt(v: float) -> str:
    if v >= 100:
        return f"{v:,.2f}"
    if v >= 1:
        return f"{v:,.2f}"
    return f"{v:.4f}"


def activity_chart(counts: list[int], utc_offset: float = 0.0, label: str = "Messages by hour") -> io.BytesIO:
    """24 bars (local hours) in the light-blue banner style. counts[i] = messages in UTC hour i."""
    W, H, s = 1000, 360, 2
    img = Image.new("RGB", (W * s, H * s), (30, 31, 36))
    d = ImageDraw.Draw(img)
    local = [counts[(h - int(round(utc_offset))) % 24] for h in range(24)]
    peak = max(local) or 1
    left, right, top, bottom = 60 * s, (W - 30) * s, 70 * s, (H - 50) * s
    d.text((left, 22 * s), label, font=_font(28 * s), fill="white")
    busiest = max(range(24), key=lambda h: local[h])
    d.text((right, 26 * s), f"Busiest: {busiest % 12 or 12}{'am' if busiest < 12 else 'pm'}" if any(local) else "No data yet",
           font=_font(22 * s, bold=False), fill=(170, 200, 240), anchor="ra")
    for i in range(5):
        y = bottom - (bottom - top) * i / 4
        d.line((left, y, right, y), fill=(55, 57, 64), width=s)
    bw = (right - left) / 24
    for h, v in enumerate(local):
        x0 = left + h * bw + 4 * s
        x1 = left + (h + 1) * bw - 4 * s
        y0 = bottom - (bottom - top) * v / peak
        color = (111, 168, 220) if h != busiest else (241, 196, 15)
        d.rounded_rectangle((x0, min(y0, bottom - 3 * s), x1, bottom), radius=5 * s, fill=color)
        if h % 3 == 0:
            d.text(((x0 + x1) / 2, bottom + 10 * s), f"{h % 12 or 12}{'a' if h < 12 else 'p'}", font=_font(17 * s, bold=False),
                   fill=(180, 180, 190), anchor="ma")
    return _png(img.resize((W, H), Image.LANCZOS))
