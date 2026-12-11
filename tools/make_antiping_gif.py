"""Draw assets/antiping.gif: a cursor turns off the "@ ON" mention toggle on a reply bar (Discord-style, dark theme).

Run: python tools/make_antiping_gif.py
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONTS = ROOT / "assets" / "fonts"
OUT = ROOT / "assets" / "antiping.gif"

W, H = 720, 210
BG = (49, 51, 56)
BAR = (43, 45, 49)
INPUT = (56, 58, 64)
TEXT = (219, 222, 225)
MUTED = (148, 155, 164)
BLUE = (88, 101, 242)
WHITE = (255, 255, 255)


def font(size: int, style: str = "SemiBold") -> ImageFont.FreeTypeFont:
    for name in (f"Poppins-{style}.ttf", "Poppins-Bold.ttf"):
        p = FONTS / name
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def cursor(d: ImageDraw.ImageDraw, x: float, y: float, pressed: bool) -> None:
    s = 0.85 if pressed else 1.0
    pts = [(0, 0), (0, 34), (9, 26), (15, 40), (21, 37), (15, 24), (27, 24)]
    pts = [(x + px * s, y + py * s) for px, py in pts]
    d.polygon(pts, fill=WHITE, outline=(0, 0, 0))
    d.line(pts + [pts[0]], fill=(0, 0, 0), width=2)


def frame(t_cursor: tuple[float, float], on: bool, pressed: bool, ripple: float) -> Image.Image:
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img, "RGBA")
    # reply bar + message box
    d.rounded_rectangle((30, 40, W - 30, 96), radius=10, fill=BAR)
    d.rectangle((30, 80, W - 30, 96), fill=BAR)
    d.text((52, 68), "Replying to ", font=font(20, "Regular"), fill=MUTED, anchor="lm")
    x = 52 + d.textlength("Replying to ", font=font(20, "Regular"))
    d.text((x, 68), "Server Owner", font=font(20, "SemiBold"), fill=TEXT, anchor="lm")
    # toggle "@ ON" / "@ OFF"
    label = "@ ON" if on else "@ OFF"
    col = BLUE if on else MUTED
    tx = W - 150
    d.text((tx, 68), label, font=font(20, "Bold"), fill=col, anchor="lm")
    # close x
    cx = W - 62
    d.ellipse((cx - 13, 55, cx + 13, 81), fill=(128, 132, 142))
    d.line((cx - 5, 63, cx + 5, 73), fill=BAR, width=3)
    d.line((cx - 5, 73, cx + 5, 63), fill=BAR, width=3)
    if ripple > 0:
        r = 10 + 30 * ripple
        d.ellipse((tx + 26 - r, 68 - r, tx + 26 + r, 68 + r), outline=(255, 255, 255, int(160 * (1 - ripple))), width=3)
    d.rounded_rectangle((30, 96, W - 30, 160), radius=10, fill=INPUT)
    d.rectangle((30, 96, W - 30, 110), fill=INPUT)
    d.text((60, 128), "Message #general", font=font(20, "Regular"), fill=MUTED, anchor="lm")
    d.text((W // 2, 188), "Turn the @ mention OFF before replying to staff", font=font(17, "Medium"), fill=TEXT, anchor="mm")
    cursor(d, *t_cursor, pressed)
    return img


def ease(t: float) -> float:
    return t * t * (3 - 2 * t)


def main() -> None:
    start, end = (W * 0.42, 160.0), (W - 128.0, 66.0)
    frames, durations = [], []
    for i in range(12):                     # move to the toggle
        k = ease(i / 11)
        frames.append(frame((start[0] + (end[0] - start[0]) * k, start[1] + (end[1] - start[1]) * k), True, False, 0))
        durations.append(60)
    frames.append(frame(end, True, True, 0))
    durations.append(140)
    for i in range(5):                      # click: toggle flips, ripple
        frames.append(frame(end, False, i < 2, (i + 1) / 5))
        durations.append(60)
    frames.append(frame(end, False, False, 0))
    durations.append(1600)
    pal = [f.quantize(colors=64, method=Image.Quantize.MEDIANCUT) for f in frames]
    pal[0].save(OUT, save_all=True, append_images=pal[1:], duration=durations, loop=0)
    print(f"Wrote {OUT} ({len(frames)} frames)")


if __name__ == "__main__":
    main()
