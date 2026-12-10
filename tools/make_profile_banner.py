"""Bot profile banner (Discord shows it at 680x240; the avatar covers the bottom-left corner).

Run from the repository root:   python tools/make_profile_banner.py
Writes assets/profile_banner.png (1360x480). Upload it in the Developer Portal -> Bot -> Banner.
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_banners as mb  # noqa: E402  (shared artwork helpers)

W, H = 1360, 480
JOIN_CODE = "CALRPX"


def background(sky: Image.Image) -> Image.Image:
    img = mb.vgradient(W, H, mb.SKY_TOP, mb.SKY_BOT).convert("RGBA")
    m = sky.resize((W + 240, int(sky.size[1] * (W + 240) / sky.size[0])), Image.LANCZOS)
    layer = Image.new("RGBA", m.size, mb.SCENE + (0,))
    layer.putalpha(m.point(lambda a: int(a * mb.SCENE_ALPHA / 255)))
    img.alpha_composite(layer.filter(ImageFilter.GaussianBlur(7)), (-120, H - m.size[1] + 140))
    glow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glow).ellipse((W - 700, -380, W + 160, 380), fill=150)
    img.alpha_composite(Image.merge("RGBA", (Image.new("L", (W, H), 255),) * 3 + (glow.filter(ImageFilter.GaussianBlur(130)),)))
    band = mb.hgradient(W, H, (70, 120, 185), mb.SKY_BOT).convert("RGBA")
    band.putalpha(mb.hgradient(W, H, (150, 150, 150), (0, 0, 0)).convert("L"))
    img.alpha_composite(band)
    return img


def main() -> None:
    sky, logo_w, logo_f = mb.scene(), mb.badge_white(), mb.badge_filled()
    img = background(sky)
    d = ImageDraw.Draw(img)

    # badge on the right with a soft shadow
    bh = 384
    big = logo_f.resize((int(logo_f.size[0] * bh / logo_f.size[1]), bh), Image.LANCZOS)
    bx, by = W - big.size[0] - 54, (H - bh) // 2 - 4
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sh.paste(Image.new("RGBA", big.size, (10, 30, 60, 255)), (bx + 14, by + 16), big.getchannel("A").point(lambda a: int(a * 0.55)))
    img.alpha_composite(sh.filter(ImageFilter.GaussianBlur(14)))
    img.alpha_composite(big, (bx, by))

    # text block, kept in the upper-left so the avatar (bottom-left) never covers it
    x = 70
    mb.shadowed_text(img, (x, 170), "CALIFORNIA", mb.poppins(124, "BoldItalic"))
    mb.shadowed_text(img, (x + 6, 238), "STATE ROLEPLAY", mb.poppins(56, "Bold"), blur=5, offset=(2, 3))
    fp = mb.poppins(36, "Regular")
    plain_w = ImageDraw.Draw(img).textlength(mb.SUB_PLAIN + " ", font=fp)
    mb.shadowed_text(img, (x + 290, 312), mb.SUB_PLAIN, fp, blur=4, offset=(2, 3), alpha=90)
    mb.shadowed_text(img, (x + 290 + plain_w, 316), mb.SUB_SCRIPT, mb.script(60), blur=4, offset=(2, 3), alpha=90)

    # join-code pill (right of where the avatar sits)
    f = mb.poppins(30, "Bold")
    label = f"JOIN CODE  {JOIN_CODE}"
    tw = d.textlength(label, font=f)
    px, py, ph = x + 290, 352, 54
    pill = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(pill).rounded_rectangle((px, py, px + tw + 76, py + ph), radius=ph // 2,
                                           outline=(255, 255, 255, 240), width=3, fill=(255, 255, 255, 45))
    img.alpha_composite(pill)
    small = logo_w.resize((32, int(32 * logo_w.size[1] / logo_w.size[0])), Image.LANCZOS)
    img.alpha_composite(small, (px + 18, py + ph // 2 - small.size[1] // 2))
    ImageDraw.Draw(img).text((px + 60, py + ph // 2 + 1), label, font=f, fill="white", anchor="lm")

    out = mb.ROOT / "assets" / "profile_banner.png"
    img.convert("RGB").save(out, optimize=True)
    print("Wrote", out)


if __name__ == "__main__":
    main()
