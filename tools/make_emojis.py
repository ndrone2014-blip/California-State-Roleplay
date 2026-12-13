"""Draw the CSRP custom emoji set into assets/emojis/ (128x128 PNG).

Run from the repository root:   python tools/make_emojis.py
The bot uploads these automatically as application emojis on start-up (no server emoji slots used),
and /setup emojis can also add them to the server so members can use them.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "emojis"
FONT = ROOT / "assets" / "fonts" / "Poppins-Bold.ttf"
S = 512                     # draw size (downscaled to 128 for crisp edges)
WHITE = (255, 255, 255, 255)
BG_TOP, BG_BOT = (46, 49, 56), (14, 15, 18)
GREEN, RED, AMBER, BLUE, GOLD = (59, 190, 105, 255), (237, 66, 69, 255), (250, 166, 26, 255), (88, 135, 255, 255), (247, 200, 70, 255)


def badge(fill_top=None, fill_bot=None, ring=None) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    """Transparent canvas (the old dark rounded background was removed for a cleaner look).
    A dark outline is added to every icon afterwards (see outline()) so white shapes show on light mode too."""
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    return img, ImageDraw.Draw(img)


def outline(img: Image.Image, width: int = 22, color=(24, 25, 29, 235), crop: bool = True) -> Image.Image:
    """Put a soft dark outline under everything drawn, and trim the empty border so the icon fills the emoji."""
    a = img.getchannel("A")
    grown = a.filter(ImageFilter.MaxFilter(width | 1)).filter(ImageFilter.GaussianBlur(2))
    base = Image.new("RGBA", img.size, color[:3] + (0,))
    base.putalpha(grown.point(lambda v: min(color[3], v)))
    base.alpha_composite(img)
    box = base.getbbox() if crop else None
    if box:
        w, h = box[2] - box[0], box[3] - box[1]
        side = max(w, h) + 16
        sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        sq.alpha_composite(base.crop(box), ((side - w) // 2, (side - h) // 2))
        base = sq
    return base


def star_points(cx, cy, r_out, r_in, n=5, rot=-90):
    pts = []
    for i in range(n * 2):
        r = r_out if i % 2 == 0 else r_in
        a = math.radians(rot + i * 180 / n)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def text(d, xy, s, size, fill=WHITE):
    d.text(xy, s, font=ImageFont.truetype(str(FONT), size), fill=fill, anchor="mm")


# ------------------------------------------------------------------ icons
def i_logo():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import make_banners as mb
    logo = mb.badge_filled()
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    h = S - 40
    lg = logo.resize((int(logo.width * h / logo.height), h), Image.LANCZOS)
    ring = Image.new("RGBA", lg.size, (255, 255, 255, 0))
    ring.putalpha(lg.getchannel("A").filter(ImageFilter.MaxFilter(13)))
    x, y = (S - lg.width) // 2, (S - lg.height) // 2
    img.alpha_composite(ring, (x, y))
    img.alpha_composite(lg, (x, y))
    return img


def i_star():
    img, d = badge()
    d.polygon(star_points(256, 270, 180, 75), fill=WHITE)
    return img


def i_palm():
    img, d = badge()
    # trunk: tapered curve
    for i in range(41):
        t = i / 40
        x = 236 + 40 * t ** 1.6
        y = 440 - 270 * t
        r = 26 - 12 * t
        d.ellipse((x - r, y - r, x + r, y + r), fill=WHITE)
    cx, cy = 278, 168
    # fronds: tapered quadratic curves drooping outwards
    for dx, lift, drop in ((-175, -70, 120), (-150, -110, 30), (-60, -140, -10), (60, -140, -10), (150, -110, 30), (175, -70, 120)):
        for i in range(61):
            t = i / 60
            x = cx + dx * t
            y = cy + 2 * (1 - t) * t * lift + t * t * drop
            r = 24 * (1 - t) + 4
            d.ellipse((x - r, y - r, x + r, y + r), fill=WHITE)
    d.ellipse((cx - 30, cy - 26, cx + 30, cy + 26), fill=WHITE)
    d.ellipse((110, 425, 400, 470), fill=WHITE)
    return img


def i_siren(color=RED):
    img, d = badge()
    d.pieslice((140, 150, 372, 382), 180, 360, fill=color)
    d.rectangle((140, 265, 372, 330), fill=color)
    d.rounded_rectangle((110, 330, 402, 385), radius=14, fill=WHITE)
    d.ellipse((215, 205, 255, 245), fill=(255, 255, 255, 170))
    for ang in (-150, -120, -90, -60, -30):
        a = math.radians(ang)
        d.line([(256 + 150 * math.cos(a), 266 + 150 * math.sin(a)), (256 + 205 * math.cos(a), 266 + 205 * math.sin(a))],
               fill=WHITE, width=22)
    return img


def i_police():
    img, d = badge()
    d.polygon([(256, 80), (410, 140), (395, 300), (256, 440), (117, 300), (102, 140)], fill=WHITE)
    d.polygon(star_points(256, 255, 95, 40), fill=(20, 22, 26, 255))
    return img


def i_fire():
    img, d = badge()
    d.polygon([(256, 70), (330, 190), (380, 160), (400, 300), (370, 400), (256, 450), (142, 400), (112, 300), (150, 200),
               (185, 250), (200, 150)], fill=(255, 120, 40, 255))
    d.polygon([(256, 230), (310, 320), (300, 410), (256, 430), (212, 410), (205, 330)], fill=(255, 210, 80, 255))
    return img


def i_ems():
    img, d = badge()
    for rot in (0, 60, 120):
        bar = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        ImageDraw.Draw(bar).rounded_rectangle((216, 90, 296, 422), radius=16, fill=BLUE)
        img.alpha_composite(bar.rotate(rot, center=(256, 256)))
    d = ImageDraw.Draw(img)
    d.line([(256, 140), (256, 380)], fill=WHITE, width=14)
    d.arc((222, 160, 290, 220), 90, 270, fill=WHITE, width=12)
    d.arc((222, 210, 290, 270), 270, 90, fill=WHITE, width=12)
    return img


def i_dot(color):
    img, d = badge()
    d.ellipse((136, 136, 376, 376), fill=color)
    d.ellipse((136, 136, 376, 376), outline=WHITE, width=16)
    return img


def i_check():
    img, d = badge()
    d.line([(130, 265), (220, 355), (385, 165)], fill=GREEN, width=56, joint="curve")
    return img


def i_cross():
    img, d = badge()
    d.line([(150, 150), (362, 362)], fill=RED, width=56)
    d.line([(362, 150), (150, 362)], fill=RED, width=56)
    return img


def i_bell():
    img, d = badge()
    d.pieslice((140, 110, 372, 350), 180, 360, fill=WHITE)
    d.polygon([(140, 230), (372, 230), (400, 360), (112, 360)], fill=WHITE)
    d.ellipse((220, 360, 292, 420), fill=WHITE)
    d.ellipse((236, 85, 276, 125), fill=WHITE)
    return img


def i_clock():
    img, d = badge()
    d.ellipse((100, 100, 412, 412), outline=WHITE, width=34)
    d.line([(256, 256), (256, 160)], fill=WHITE, width=30)
    d.line([(256, 256), (330, 300)], fill=WHITE, width=30)
    return img


def i_people():
    img, d = badge()
    d.ellipse((196, 110, 316, 230), fill=WHITE)
    d.pieslice((140, 250, 372, 480), 180, 360, fill=WHITE)
    d.rectangle((140, 360, 372, 400), fill=WHITE)
    return img


def i_queue():
    img, d = badge()
    d.polygon([(150, 100), (362, 100), (256, 256)], fill=WHITE)
    d.polygon([(256, 256), (362, 412), (150, 412)], fill=WHITE)
    d.line([(130, 92), (382, 92)], fill=WHITE, width=24)
    d.line([(130, 420), (382, 420)], fill=WHITE, width=24)
    d.polygon([(200, 140), (312, 140), (256, 220)], fill=(20, 22, 26, 255))
    return img


def i_staff():
    img, d = badge()
    d.rounded_rectangle((90, 140, 422, 380), radius=26, fill=WHITE)
    d.ellipse((130, 190, 220, 280), fill=(20, 22, 26, 255))
    d.pieslice((115, 280, 235, 380), 180, 360, fill=(20, 22, 26, 255))
    for y in (205, 255, 305):
        d.rounded_rectangle((260, y, 390, y + 24), radius=10, fill=(20, 22, 26, 255))
    return img


def i_rules():
    img, d = badge()
    d.rounded_rectangle((130, 90, 382, 430), radius=24, fill=WHITE)
    d.rectangle((130, 90, 170, 430), fill=(200, 200, 205, 255))
    for y in (160, 220, 280, 340):
        d.rounded_rectangle((195, y, 350, y + 24), radius=10, fill=(20, 22, 26, 255))
    return img


def i_application():
    img, d = badge()
    d.rounded_rectangle((120, 110, 392, 440), radius=24, fill=WHITE)
    d.rounded_rectangle((190, 80, 322, 140), radius=18, fill=(170, 174, 182, 255))
    for y in (190, 260, 330):
        d.line([(160, y + 12), (180, y + 32), (215, y - 5)], fill=GREEN, width=16)
        d.rounded_rectangle((240, y, 360, y + 24), radius=10, fill=(20, 22, 26, 255))
    return img


def i_ticket():
    img, d = badge()
    d.rounded_rectangle((80, 160, 432, 352), radius=26, fill=WHITE)
    d.ellipse((50, 225, 112, 287), fill=(30, 32, 37, 255))
    d.ellipse((400, 225, 462, 287), fill=(30, 32, 37, 255))
    for y in range(180, 340, 30):
        d.line([(310, y), (310, y + 15)], fill=(30, 32, 37, 255), width=8)
    text(d, (205, 258), "CS", 90, fill=(20, 22, 26, 255))
    return img


def i_money():
    img, d = badge()
    d.rounded_rectangle((70, 150, 442, 362), radius=22, fill=(70, 175, 95, 255))
    d.rounded_rectangle((95, 175, 417, 337), radius=14, outline=WHITE, width=10)
    text(d, (256, 262), "$", 170)
    return img


def i_coin():
    img, d = badge()
    d.ellipse((100, 100, 412, 412), fill=GOLD)
    d.ellipse((135, 135, 377, 377), outline=(180, 130, 20, 255), width=12)
    text(d, (256, 262), "C", 170, fill=(150, 100, 10, 255))
    return img


def i_chart(up=True):
    img, d = badge()
    color = GREEN if up else RED
    pts = [(110, 360), (190, 280), (260, 320), (400, 150)] if up else [(110, 150), (190, 240), (260, 200), (400, 370)]
    d.line(pts, fill=color, width=40, joint="curve")
    tip = pts[-1]
    if up:
        d.polygon([(tip[0] + 20, tip[1] - 20), (tip[0] - 70, tip[1] - 10), (tip[0] + 10, tip[1] + 70)], fill=color)
    else:
        d.polygon([(tip[0] + 20, tip[1] + 20), (tip[0] - 70, tip[1] + 10), (tip[0] + 10, tip[1] - 70)], fill=color)
    d.line([(100, 420), (420, 420)], fill=WHITE, width=16)
    return img


def i_megaphone():
    img, d = badge()
    d.polygon([(130, 210), (330, 110), (330, 400), (130, 300)], fill=WHITE)
    d.rounded_rectangle((95, 200, 150, 310), radius=14, fill=WHITE)
    d.polygon([(160, 300), (215, 300), (245, 410), (195, 410)], fill=WHITE)
    for r in (60, 110):
        d.arc((330 - r, 255 - r, 330 + r, 255 + r), -40, 40, fill=WHITE, width=18)
    return img


def i_gavel():
    img, d = badge()
    head = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hd = ImageDraw.Draw(head)
    hd.rounded_rectangle((170, 110, 370, 210), radius=20, fill=WHITE)
    hd.rounded_rectangle((250, 200, 290, 400), radius=14, fill=WHITE)
    img.alpha_composite(head.rotate(40, center=(270, 255)))
    d.rounded_rectangle((90, 400, 300, 440), radius=14, fill=WHITE)
    return img


def i_shield():
    img, d = badge()
    d.polygon([(256, 80), (400, 135), (390, 290), (256, 440), (122, 290), (112, 135)], fill=WHITE)
    d.line([(190, 260), (240, 310), (330, 205)], fill=(20, 22, 26, 255), width=30)
    return img


def i_pin():
    img, d = badge()
    d.ellipse((150, 90, 362, 302), fill=RED)
    d.polygon([(165, 240), (347, 240), (256, 440)], fill=RED)
    d.ellipse((215, 155, 297, 237), fill=WHITE)
    return img


def i_car():
    img, d = badge()
    d.polygon([(170, 170), (342, 170), (390, 250), (122, 250)], fill=WHITE)
    d.rounded_rectangle((80, 240, 432, 350), radius=36, fill=WHITE)
    d.polygon([(190, 190), (250, 190), (250, 240), (160, 240)], fill=(30, 32, 37, 255))
    d.polygon([(265, 190), (325, 190), (355, 240), (265, 240)], fill=(30, 32, 37, 255))
    for x in (155, 357):
        d.ellipse((x - 42, 315, x + 42, 399), fill=(30, 32, 37, 255))
        d.ellipse((x - 26, 331, x + 26, 383), fill=WHITE)
    d.rectangle((200, 145, 312, 170), fill=RED)
    d.rectangle((256, 145, 312, 170), fill=BLUE)
    return img


def i_radio():
    img, d = badge()
    d.rounded_rectangle((160, 170, 352, 440), radius=30, fill=WHITE)
    d.rounded_rectangle((300, 70, 330, 180), radius=10, fill=WHITE)
    d.rounded_rectangle((190, 200, 322, 280), radius=12, fill=(30, 32, 37, 255))
    for y in (310, 350, 390):
        d.line([(195, y), (317, y)], fill=(30, 32, 37, 255), width=12)
    return img


def i_gift():
    img, d = badge()
    d.rectangle((110, 230, 402, 430), fill=RED)
    d.rectangle((90, 170, 422, 240), fill=(255, 90, 90, 255))
    d.rectangle((236, 170, 276, 430), fill=GOLD)
    d.ellipse((160, 90, 256, 180), outline=GOLD, width=26)
    d.ellipse((256, 90, 352, 180), outline=GOLD, width=26)
    return img


def i_crown():
    img, d = badge()
    d.polygon([(100, 380), (120, 170), (190, 270), (256, 130), (322, 270), (392, 170), (412, 380)], fill=GOLD)
    d.rounded_rectangle((100, 370, 412, 420), radius=12, fill=GOLD)
    return img


def i_lock():
    img, d = badge()
    d.arc((170, 90, 342, 280), 180, 360, fill=WHITE, width=40)
    d.line([(190, 185), (190, 240)], fill=WHITE, width=40)
    d.line([(322, 185), (322, 240)], fill=WHITE, width=40)
    d.rounded_rectangle((130, 230, 382, 430), radius=30, fill=WHITE)
    d.ellipse((235, 290, 277, 332), fill=(30, 32, 37, 255))
    d.rectangle((248, 320, 264, 375), fill=(30, 32, 37, 255))
    return img


def i_info():
    img, d = badge()
    d.ellipse((100, 100, 412, 412), fill=BLUE)
    d.ellipse((232, 150, 280, 198), fill=WHITE)
    d.rounded_rectangle((232, 220, 280, 360), radius=14, fill=WHITE)
    return img


def i_warning():
    img, d = badge()
    d.polygon([(256, 90), (430, 400), (82, 400)], fill=AMBER)
    d.rounded_rectangle((238, 180, 274, 310), radius=14, fill=(30, 32, 37, 255))
    d.ellipse((236, 330, 276, 370), fill=(30, 32, 37, 255))
    return img


def i_link():
    img, d = badge()
    ring = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    rd = ImageDraw.Draw(ring)
    rd.rounded_rectangle((110, 200, 290, 312), radius=56, outline=WHITE, width=34)
    rd.rounded_rectangle((222, 200, 402, 312), radius=56, outline=WHITE, width=34)
    img.alpha_composite(ring.rotate(35, center=(256, 256)))
    return img


def i_up():
    img, d = badge()
    d.polygon([(256, 100), (400, 280), (310, 280), (310, 420), (202, 420), (202, 280), (112, 280)], fill=GREEN)
    return img


def i_down():
    img, d = badge()
    d.polygon([(256, 420), (400, 240), (310, 240), (310, 100), (202, 100), (202, 240), (112, 240)], fill=RED)
    return img


def i_game():
    img, d = badge()
    d.rounded_rectangle((70, 180, 442, 360), radius=80, fill=WHITE)
    d.rectangle((140, 245, 210, 275), fill=(30, 32, 37, 255))
    d.rectangle((160, 225, 190, 295), fill=(30, 32, 37, 255))
    for (x, y, c) in ((330, 230, RED), (375, 265, BLUE), (330, 300, GREEN), (285, 265, AMBER)):
        d.ellipse((x - 20, y - 20, x + 20, y + 20), fill=c)
    return img


def i_dot_text(label, color):
    img, d = badge()
    d.rounded_rectangle((70, 150, 442, 362), radius=60, fill=color)
    text(d, (256, 262), label, 150)
    return img


DARK = (24, 25, 29, 255)
PINK = (244, 127, 255, 255)


def i_calendar():
    img, d = badge()
    d.rounded_rectangle((90, 120, 422, 430), radius=36, fill=WHITE)
    d.rounded_rectangle((90, 120, 422, 200), radius=36, fill=RED)
    d.rectangle((90, 170, 422, 200), fill=RED)
    for x in (170, 342):
        d.rounded_rectangle((x - 16, 80, x + 16, 160), radius=14, fill=WHITE)
    for row in range(3):
        for col in range(4):
            x, y = 130 + col * 70, 230 + row * 62
            d.rounded_rectangle((x, y, x + 44, y + 40), radius=8, fill=DARK if (row, col) != (1, 2) else BLUE)
    return img


def i_boost():
    img, d = badge()
    d.polygon([(256, 70), (420, 230), (256, 440), (92, 230)], fill=PINK)
    d.polygon([(256, 70), (420, 230), (256, 260)], fill=(255, 190, 255, 255))
    d.polygon([(256, 260), (256, 440), (92, 230)], fill=(200, 80, 220, 255))
    return img


def i_welcome():
    img, d = badge()
    d.rounded_rectangle((250, 90, 410, 430), radius=20, fill=WHITE)
    d.ellipse((280, 250, 306, 276), fill=DARK)
    d.polygon([(90, 230), (190, 230), (190, 170), (270, 260), (190, 350), (190, 290), (90, 290)], fill=GREEN)
    return img


def i_goodbye():
    img, d = badge()
    d.rounded_rectangle((100, 90, 260, 430), radius=20, fill=WHITE)
    d.ellipse((206, 250, 232, 276), fill=DARK)
    d.polygon([(250, 230), (350, 230), (350, 170), (430, 260), (350, 350), (350, 290), (250, 290)], fill=RED)
    return img


def i_stopwatch():
    img, d = badge()
    d.ellipse((100, 130, 412, 442), fill=WHITE)
    d.ellipse((130, 160, 382, 412), fill=DARK)
    d.rounded_rectangle((216, 70, 296, 110), radius=12, fill=WHITE)
    d.rectangle((242, 100, 270, 140), fill=WHITE)
    d.line([(256, 286), (256, 200)], fill=GREEN, width=26)
    d.line([(256, 286), (320, 316)], fill=WHITE, width=20)
    return img


def i_swat():
    img, d = badge()
    d.polygon([(256, 70), (412, 130), (398, 300), (256, 446), (114, 300), (100, 130)], fill=(40, 44, 52, 255))
    d.polygon([(256, 70), (412, 130), (398, 300), (256, 446), (114, 300), (100, 130)], outline=WHITE, width=16)
    text(d, (256, 255), "SWAT", 92)
    return img


def i_speed():
    img, d = badge()
    d.pieslice((70, 110, 442, 482), 180, 360, fill=WHITE)
    d.pieslice((120, 160, 392, 432), 180, 360, fill=DARK)
    for ang, c in ((200, GREEN), (240, AMBER), (300, AMBER), (340, RED)):
        a = math.radians(ang)
        d.line([(256 + 150 * math.cos(a), 296 + 150 * math.sin(a)), (256 + 115 * math.cos(a), 296 + 115 * math.sin(a))], fill=c, width=16)
    a = math.radians(320)
    d.line([(256, 296), (256 + 140 * math.cos(a), 296 + 140 * math.sin(a))], fill=RED, width=22)
    d.ellipse((230, 270, 282, 322), fill=WHITE)
    d.rectangle((60, 300, 452, 330), fill=(0, 0, 0, 0))
    return img


def i_target():
    img, d = badge()
    d.ellipse((96, 96, 416, 416), outline=WHITE, width=30)
    d.ellipse((176, 176, 336, 336), outline=RED, width=26)
    for a, b in (((256, 60), (256, 170)), ((256, 342), (256, 452)), ((60, 256), (170, 256)), ((342, 256), (452, 256))):
        d.line([a, b], fill=WHITE, width=26)
    d.ellipse((240, 240, 272, 272), fill=RED)
    return img


def i_noping():
    img, d = badge()
    text(d, (256, 262), "@", 300)
    d.ellipse((70, 70, 442, 442), outline=RED, width=36)
    d.line([(140, 140), (372, 372)], fill=RED, width=40)
    return img


def i_members():
    img, d = badge()
    for cx, col in ((190, (200, 205, 214, 255)), (300, WHITE)):
        d.ellipse((cx - 56, 120, cx + 56, 232), fill=col)
        d.pieslice((cx - 110, 250, cx + 110, 470), 180, 360, fill=col)
        d.rectangle((cx - 110, 360, cx + 110, 400), fill=col)
    return img


def i_partner():
    img, d = badge()
    d.ellipse((70, 140, 310, 380), fill=(88, 135, 255, 220))
    d.ellipse((202, 140, 442, 380), fill=(255, 255, 255, 220))
    d.ellipse((70, 140, 310, 380), outline=WHITE, width=14)
    return img


def i_trophy():
    img, d = badge()
    d.pieslice((140, 60, 372, 330), 0, 180, fill=GOLD)
    d.rectangle((140, 80, 372, 200), fill=GOLD)
    d.arc((70, 100, 190, 240), 90, 270, fill=GOLD, width=24)
    d.arc((322, 100, 442, 240), 270, 90, fill=GOLD, width=24)
    d.rectangle((232, 320, 280, 390), fill=GOLD)
    d.rounded_rectangle((160, 390, 352, 440), radius=12, fill=GOLD)
    return img


def i_log():
    img, d = badge()
    d.rounded_rectangle((120, 80, 360, 420), radius=24, fill=WHITE)
    for y in (150, 210, 270):
        d.rounded_rectangle((160, y, 320, y + 22), radius=10, fill=DARK)
    d.ellipse((260, 260, 420, 420), outline=BLUE, width=28)
    d.line([(395, 395), (450, 450)], fill=BLUE, width=34)
    return img


def i_handshake():
    return i_partner()


HONEY = (245, 170, 30, 255)
HONEY_DARK = (200, 120, 10, 255)


def i_honeypot():
    img, d = badge()
    d.rounded_rectangle((120, 150, 392, 440), radius=70, fill=HONEY)              # jar of honey
    d.rounded_rectangle((150, 190, 362, 420), radius=55, fill=(255, 200, 70, 255))
    d.rounded_rectangle((140, 100, 372, 160), radius=18, fill=(150, 95, 50, 255))    # lid
    d.rectangle((140, 140, 372, 160), fill=(120, 75, 40, 255))
    for x, h in ((180, 70), (250, 110), (320, 60)):                                  # drips
        d.rounded_rectangle((x - 14, 150, x + 14, 150 + h), radius=14, fill=HONEY_DARK)
    d.rounded_rectangle((190, 270, 322, 350), radius=14, fill=(255, 245, 220, 255))  # label
    text(d, (256, 312), "!", 90, fill=RED)
    return img


def i_bee():
    img, d = badge()
    d.ellipse((150, 120, 290, 240), fill=(230, 240, 255, 230))                       # wings
    d.ellipse((240, 110, 380, 230), fill=(230, 240, 255, 230))
    d.ellipse((110, 200, 400, 400), fill=GOLD)                                       # body
    for x in (190, 255, 320):
        d.rectangle((x - 18, 205, x + 18, 395), fill=(30, 30, 34, 255))
    d.ellipse((110, 200, 400, 400), outline=(30, 30, 34, 255), width=10)
    d.polygon([(400, 300), (450, 290), (400, 320)], fill=(30, 30, 34, 255))          # stinger
    d.ellipse((70, 255, 150, 335), fill=(30, 30, 34, 255))                           # head
    return img


def i_notype():
    img, d = badge()
    d.rounded_rectangle((90, 150, 422, 360), radius=40, fill=WHITE)                  # speech bubble
    d.polygon([(150, 350), (150, 430), (230, 355)], fill=WHITE)
    for x in (180, 256, 332):
        d.ellipse((x - 22, 233, x + 22, 277), fill=(30, 30, 34, 255))
    d.ellipse((60, 60, 452, 452), outline=RED, width=36)
    d.line([(130, 130), (382, 382)], fill=RED, width=40)
    return img


# ---------------------------------------------------------------- animated (GIF)
def pulse_frames(color) -> list[Image.Image]:
    frames = []
    for i in range(16):
        t = i / 16
        img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        # expanding, fading ring
        r = 120 + 110 * t
        alpha = int(200 * (1 - t))
        d.ellipse((256 - r, 256 - r, 256 + r, 256 + r), outline=color[:3] + (alpha,), width=26)
        core = 120 + int(10 * math.sin(t * 2 * math.pi))
        d.ellipse((256 - core, 256 - core, 256 + core, 256 + core), fill=color)
        d.ellipse((256 - core, 256 - core, 256 + core, 256 + core), outline=WHITE, width=14)
        frames.append(img)
    return frames


def siren_frames() -> list[Image.Image]:
    frames = []
    for i in range(8):
        left = i % 2 == 0
        img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.pieslice((140, 160, 256, 392), 180, 270, fill=RED if left else (110, 30, 32, 255))
        d.rectangle((140, 276, 256, 330), fill=RED if left else (110, 30, 32, 255))
        d.pieslice((256, 160, 372, 392), 270, 360, fill=BLUE if not left else (30, 50, 110, 255))
        d.rectangle((256, 276, 372, 330), fill=BLUE if not left else (30, 50, 110, 255))
        d.rounded_rectangle((110, 330, 402, 385), radius=14, fill=WHITE)
        glow = RED if left else BLUE
        for ang in ((-160, -130, -100) if left else (-80, -50, -20)):
            a = math.radians(ang)
            d.line([(256 + 150 * math.cos(a), 276 + 150 * math.sin(a)), (256 + 210 * math.cos(a), 276 + 210 * math.sin(a))],
                   fill=glow, width=22)
        frames.append(img)
    return frames


def save_gif(frames: list[Image.Image], path: Path, duration: int) -> None:
    """Animated emoji with a real transparent background.

    GIF only has on/off transparency and Discord shows the "key" colour as black when frames use different
    palettes, so every frame shares ONE palette and the same transparent index (255), and all frames are cropped
    to the same box so the animation doesn't wobble."""
    big = [outline(f, crop=False) for f in frames]
    box = None
    for f in big:
        b = f.getbbox()
        if b:
            box = b if box is None else (min(box[0], b[0]), min(box[1], b[1]), max(box[2], b[2]), max(box[3], b[3]))
    w, h = box[2] - box[0], box[3] - box[1]
    side = max(w, h) + 16
    sq = []
    for f in big:
        canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0))
        canvas.alpha_composite(f.crop(box), ((side - w) // 2, (side - h) // 2))
        sq.append(canvas.resize((128, 128), Image.LANCZOS))
    # one shared palette built from all frames (254 colours, index 255 = transparent)
    strip = Image.new("RGB", (128 * len(sq), 128), (0, 0, 0))
    for i, f in enumerate(sq):
        strip.paste(f.convert("RGB"), (128 * i, 0), f.getchannel("A").point(lambda v: 255 if v > 100 else 0))
    pal_img = strip.quantize(colors=254, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    pal = pal_img.getpalette()[:254 * 3]
    pal += [0, 0, 0] * (256 - len(pal) // 3)
    pal_img.putpalette(pal)
    out = []
    for f in sq:
        q = f.convert("RGB").quantize(palette=pal_img, dither=Image.Dither.NONE)
        mask = f.getchannel("A").point(lambda v: 255 if v <= 100 else 0)
        q.paste(255, (0, 0), mask)
        q.info["transparency"] = 255
        out.append(q)
    out[0].save(path, save_all=True, append_images=out[1:], duration=duration, loop=0, disposal=2,
                transparency=255, optimize=False)


ANIMATED = {
    "live": (lambda: pulse_frames(GREEN), 70),
    "offair": (lambda: pulse_frames(RED), 90),
    "siren_live": (siren_frames, 180),
}


ICONS = {
    "logo": i_logo, "star": i_star, "palm": i_palm, "siren": i_siren, "police": i_police, "fire": i_fire, "ems": i_ems,
    "online": lambda: i_dot(GREEN), "offline": lambda: i_dot(RED), "idle": lambda: i_dot(AMBER),
    "check": i_check, "cross": i_cross, "bell": i_bell, "clock": i_clock, "people": i_people, "queue": i_queue,
    "staff": i_staff, "rules": i_rules, "application": i_application, "ticket": i_ticket, "money": i_money, "coin": i_coin,
    "chart_up": lambda: i_chart(True), "chart_down": lambda: i_chart(False), "megaphone": i_megaphone, "gavel": i_gavel,
    "shield": i_shield, "pin": i_pin, "car": i_car, "radio": i_radio, "gift": i_gift, "crown": i_crown, "lock": i_lock,
    "info": i_info, "warning": i_warning, "link": i_link, "up": i_up, "down": i_down, "game": i_game,
    "dot": lambda: i_dot((200, 200, 205, 255)), "code": lambda: i_dot_text("10", BLUE),
    "calendar": i_calendar, "boost": i_boost, "welcome": i_welcome, "goodbye": i_goodbye, "stopwatch": i_stopwatch,
    "swat": i_swat, "speed": i_speed, "target": i_target, "noping": i_noping, "members": i_members, "partner": i_partner,
    "trophy": i_trophy, "log": i_log, "honeypot": i_honeypot, "bee": i_bee, "notype": i_notype,
}


# ---------------------------------------------------------------- holiday hats (themed copies of some emojis)
THEMED = ["check", "cross", "police", "siren", "star", "gift", "bell", "calendar", "members", "trophy", "boost", "welcome",
          "info", "shield", "rules", "money", "game", "staff", "people", "chart_up", "megaphone", "clock"]


def hat(icon: Image.Image, kind: str) -> Image.Image:
    """Put a Santa hat (xmas) or a witch hat (spooky) on the top-left corner of a 128 px emoji."""
    k = 4
    size = icon.width * k
    lay = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    if kind == "xmas":
        d.polygon([(18 * k, 50 * k), (40 * k, 4 * k), (74 * k, 40 * k)], fill=(214, 40, 48, 255), outline=(24, 25, 29, 255))
        d.line([(18 * k, 50 * k), (40 * k, 4 * k), (74 * k, 40 * k)], fill=(24, 25, 29, 255), width=3 * k)
        d.rounded_rectangle((8 * k, 40 * k, 74 * k, 56 * k), radius=8 * k, fill=(255, 255, 255, 255), outline=(24, 25, 29, 255),
                            width=3 * k)
        d.ellipse((30 * k, -2 * k, 50 * k, 18 * k), fill=(255, 255, 255, 255), outline=(24, 25, 29, 255), width=3 * k)
    else:
        d.polygon([(16 * k, 46 * k), (34 * k, 2 * k), (66 * k, 40 * k)], fill=(70, 40, 110, 255))
        d.line([(16 * k, 46 * k), (34 * k, 2 * k), (66 * k, 40 * k)], fill=(24, 25, 29, 255), width=3 * k)
        d.rectangle((24 * k, 34 * k, 60 * k, 42 * k), fill=(245, 140, 30, 255))
        d.ellipse((2 * k, 40 * k, 82 * k, 58 * k), fill=(70, 40, 110, 255), outline=(24, 25, 29, 255), width=3 * k)
    small = int(icon.width * 0.78)
    lay = lay.resize((small, small), Image.LANCZOS)
    out = icon.copy()
    out.alpha_composite(lay, (0, 0))
    return out


EMOJI_VERSION = "3"   # bump when the pictures change: the bot then re-uploads all of its emojis automatically


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for name, fn in ICONS.items():
        outline(fn()).resize((128, 128), Image.LANCZOS).save(OUT / f"{name}.png")
    for name, (fn, dur) in ANIMATED.items():
        save_gif(fn(), OUT / f"{name}.gif", dur)
    for name in THEMED:            # holiday versions, used automatically while a holiday theme is on
        base = Image.open(OUT / f"{name}.png").convert("RGBA")
        for tag in ("xmas", "spooky"):
            hat(base, tag).save(OUT / f"{name}_{tag}.png")
    (OUT / "VERSION").write_text(EMOJI_VERSION)
    names = list(ICONS) + list(ANIMATED) + [f"{n}_xmas" for n in THEMED[:9]]
    cols = 9
    rows = math.ceil(len(names) / cols)
    sheet = Image.new("RGBA", (cols * 140, rows * 140 * 2), (49, 51, 56, 255))
    ImageDraw.Draw(sheet).rectangle((0, rows * 140, cols * 140, rows * 280), fill=(255, 255, 255, 255))
    for i, name in enumerate(names):
        path = OUT / (f"{name}.gif" if name in ANIMATED else f"{name}.png")
        im = Image.open(path).convert("RGBA")
        x, y = (i % cols) * 140 + 6, (i // cols) * 140 + 6
        sheet.alpha_composite(im, (x, y))
        sheet.alpha_composite(im, (x, y + rows * 140))
    sheet.save(ROOT / "assets" / "emoji_sheet.png")
    print(f"Wrote {len(ICONS)} emojis + {len(ANIMATED)} animated to {OUT}")


if __name__ == "__main__":
    main()
