"""Live ER:LC map: player dots (coloured by team) drawn on the official ER:LC map image.

Pure image code (Pillow + zlib, no Discord), so it is tested offline.

The official maps (https://api.erlc.gg/maps/...) are 5355 x 5355 PNGs. Decoding one normally needs ~90-115 MB of RAM,
more than small bot hosts have, so `prepare_map` reads the file in strips of rows and stores it as an overview plus
full-resolution tiles in data/maps/ — never holding more than a few MB. Zoomed views are built from the full-size tiles,
so they are as sharp as the official map.

Coordinates (from the API docs): 0,0 is the centre of the map, LocationX grows to the right, LocationZ grows downwards,
and the official images are 5355 px wide. [map] units_per_pixel in config.toml adjusts the scale if dots look off.
"""
from __future__ import annotations

import io
import math
import struct
import zlib
from pathlib import Path
from typing import Iterable, Optional

from PIL import Image, ImageDraw, ImageFont

FULL_SIZE = 5355
FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"

# team -> (colour, label). Matches the in-game team colours: red Fire, blue Police, green Sheriff, orange DOT…
TEAMS: dict[str, tuple[tuple[int, int, int], str]] = {
    "police": ((47, 111, 237), "Police"),
    "sheriff": ((34, 160, 90), "Sheriff"),
    "fire": ((229, 57, 53), "Fire / EMS"),
    "dot": ((245, 158, 11), "DOT"),
    "jail": ((139, 92, 246), "Jail"),
    "civilian": ((229, 231, 235), "Civilian"),
}


def team_key(team: Optional[str]) -> str:
    t = (team or "").lower()
    for key in ("police", "sheriff", "fire", "dot", "jail"):
        if key in t:
            return key
    if "ems" in t or "medic" in t:
        return "fire"
    if "transport" in t:
        return "dot"
    return "civilian"


def font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(str(FONTS / ("Poppins-Bold.ttf" if bold else "Poppins-Medium.ttf")), size)
    except OSError:
        return ImageFont.load_default()


# ---------------------------------------------------------------- low-memory PNG shrinking
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}       # PNG colour type -> samples per pixel


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def prepare_map(src: Path, out_dir: Path, factor: int = 3, tiles: int = 7, rows_per_strip: int = 45,
                quality: int = 90) -> tuple[int, int]:
    """Turn the huge official map PNG into: overview.jpg (shrunk by `factor`, for the whole-map view) and
    tiles × tiles full-resolution tiles tile_<row>_<col>.jpg (for sharp zoomed-in views). Uses only a few MB of memory:

    The compressed image data is inflated as a stream. Every `rows_per_strip` rows are wrapped in a tiny PNG of their own,
    with the previous row (already decoded, stored unfiltered) in front of them, so PNG's row filters that look at the row
    above still decode correctly. Pillow decodes that small PNG; it is shrunk into the overview and pasted into a band of
    full-size tiles, which is saved and dropped as soon as it is complete. Returns the full image size."""
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(src, "rb") as f:
        if f.read(8) != b"\x89PNG\r\n\x1a\n":
            raise ValueError("not a PNG file")
        palette = trns = b""
        inflater = zlib.decompressobj()
        width = height = depth = ctype = row_len = tile = 0
        rows_per_strip -= rows_per_strip % factor
        st = {"prev": None, "done": 0, "band": None, "band_row": 0}
        overview: Optional[Image.Image] = None
        pending = b""

        def save_band() -> None:
            band = st["band"]
            if band is None:
                return
            r = st["band_row"]
            for c in range(tiles):
                box = (c * tile, 0, min(width, (c + 1) * tile), band.height)
                if box[0] < box[2]:
                    band.crop(box).save(out_dir / f"tile_{r}_{c}.jpg", "JPEG", quality=quality)
            st["band"] = None
            st["band_row"] += 1

        def add_rows(rgb: Image.Image) -> None:
            """Paste full-size rows into tile bands, saving each band when it is full."""
            y = 0
            while y < rgb.height:
                if st["band"] is None:
                    band_h = min(tile, height - st["band_row"] * tile)
                    st["band"] = Image.new("RGB", (width, band_h))
                    st["band_y"] = 0
                take = min(rgb.height - y, st["band"].height - st["band_y"])
                st["band"].paste(rgb.crop((0, y, width, y + take)), (0, st["band_y"]))
                st["band_y"] += take
                y += take
                if st["band_y"] >= st["band"].height:
                    save_band()

        def flush(rows: bytes, n: int) -> None:
            prev = st["prev"]
            extra = 1 if prev is not None else 0
            raw = (b"\x00" + prev if prev is not None else b"") + rows
            ihdr = struct.pack(">IIBBBBB", width, n + extra, depth, ctype, 0, 0, 0)
            mini = (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + (_chunk(b"PLTE", palette) if palette else b"")
                    + (_chunk(b"tRNS", trns) if trns else b"") + _chunk(b"IDAT", zlib.compress(raw, 1)) + _chunk(b"IEND", b""))
            img = Image.open(io.BytesIO(mini))
            img.load()
            st["prev"] = img.crop((0, img.height - 1, width, img.height)).tobytes()
            if extra:
                img = img.crop((0, 1, width, img.height))
            rgb = img.convert("RGB")
            if n % factor == 0:
                small = rgb.reduce(factor)
            else:   # the last few rows of the image
                small = rgb.resize((math.ceil(width / factor), overview.height - st["done"] // factor), Image.BOX)
            overview.paste(small, (0, st["done"] // factor))
            add_rows(rgb)
            st["done"] += n

        while True:
            head = f.read(8)
            if len(head) < 8:
                break
            length, kind = struct.unpack(">I4s", head)
            if kind == b"IDAT":
                left = length
                while left:
                    piece = f.read(min(left, 1 << 16))
                    left -= len(piece)
                    pending += inflater.decompress(piece)
                    while overview is not None and len(pending) >= row_len * rows_per_strip:
                        flush(pending[:row_len * rows_per_strip], rows_per_strip)
                        pending = pending[row_len * rows_per_strip:]
                f.read(4)
                continue
            data = f.read(length)
            f.read(4)
            if kind == b"IHDR":
                width, height, depth, ctype, _, _, interlace = struct.unpack(">IIBBBBB", data)
                if depth != 8 or interlace or ctype not in CHANNELS:
                    raise ValueError("only 8-bit, non-interlaced PNGs are supported")
                row_len = 1 + width * CHANNELS[ctype]
                tile = math.ceil(max(width, height) / tiles)
                overview = Image.new("RGB", (math.ceil(width / factor), math.ceil(height / factor)), (20, 22, 26))
            elif kind == b"PLTE":
                palette = data
            elif kind == b"tRNS":
                trns = data
            elif kind == b"IEND":
                break
        if overview is None:
            raise ValueError("PNG has no image header")
        pending += inflater.flush()
        left = height - st["done"]
        if left > 0 and len(pending) >= row_len * left:
            flush(pending[:row_len * left], left)
        save_band()
    overview.save(out_dir / "overview.jpg", "JPEG", quality=quality)
    (out_dir / "info.txt").write_text(f"{width} {height} {factor} {tiles} {tile}")
    return width, height


class MapSource:
    """A map prepared by prepare_map: whole-map views come from the overview, zoomed views from full-size tiles."""

    def __init__(self, folder: Path):
        self.folder = folder
        w, h, factor, tiles, tile = (int(x) for x in (folder / "info.txt").read_text().split())
        self.width, self.height, self.factor, self.tiles, self.tile = w, h, factor, tiles, tile

    def view(self, box: tuple[int, int, int, int], out: int) -> Image.Image:
        """Square crop `box` (full-size pixels) resized to `out` px."""
        x0, y0, x1, y1 = box
        if (x1 - x0) / self.factor >= out:      # wide view: the overview alone is already sharp enough
            k = 1 / self.factor
            with Image.open(self.folder / "overview.jpg") as ov:
                return ov.crop((int(x0 * k), int(y0 * k), int(x1 * k), int(y1 * k))).resize((out, out), Image.LANCZOS)
        # each tile is scaled on its own and pasted, so memory stays at about one output image
        k = out / (x1 - x0)
        canvas = Image.new("RGB", (out, out), (20, 22, 26))
        for r in range(max(0, y0 // self.tile), min(self.tiles, (y1 - 1) // self.tile + 1)):
            for c in range(max(0, x0 // self.tile), min(self.tiles, (x1 - 1) // self.tile + 1)):
                path = self.folder / f"tile_{r}_{c}.jpg"
                if not path.exists():
                    continue
                tx, ty = c * self.tile, r * self.tile
                with Image.open(path) as t:
                    vis = (max(x0, tx) - tx, max(y0, ty) - ty, min(x1, tx + t.width) - tx, min(y1, ty + t.height) - ty)
                    if vis[0] >= vis[2] or vis[1] >= vis[3]:
                        continue
                    dx0, dy0 = round((tx + vis[0] - x0) * k), round((ty + vis[1] - y0) * k)
                    dx1, dy1 = round((tx + vis[2] - x0) * k), round((ty + vis[3] - y0) * k)
                    if dx1 > dx0 and dy1 > dy0:
                        canvas.paste(t.crop(vis).resize((dx1 - dx0, dy1 - dy0), Image.LANCZOS), (dx0, dy0))
        return canvas


# ---------------------------------------------------------------- drawing
def to_pixels(x: float, z: float, size: int, units_per_pixel: float = 1.0, offset: tuple[float, float] = (0, 0)) -> tuple[float, float]:
    """Game position -> pixel on a square map image `size` px wide (official map scaled down from 5355 px)."""
    scale = size / FULL_SIZE
    px = (FULL_SIZE / 2 + (x + offset[0]) / units_per_pixel) * scale
    py = (FULL_SIZE / 2 + (z + offset[1]) / units_per_pixel) * scale
    return px, py


def render(source: Optional["MapSource"], players: Iterable[dict], *, units_per_pixel: float = 1.0,
           offset: tuple[float, float] = (0, 0), zoom: bool = True, out_width: int = 1400, title: str = "Live Map") -> io.BytesIO:
    """players: dicts with x, z, team, label (callsign or name), staff (bool), wanted (int).
    Draws every player as a dot in their team colour (gold ring = staff, star = wanted) and a legend underneath."""
    players = [p for p in players if p.get("x") is not None and p.get("z") is not None]
    size = source.width if source else FULL_SIZE
    pts = [(to_pixels(p["x"], p["z"], size, units_per_pixel, offset), p) for p in players]
    if zoom and pts:
        xs = [q[0][0] for q in pts]
        ys = [q[0][1] for q in pts]
        span = max(max(xs) - min(xs), max(ys) - min(ys)) + size * 0.12
        span = min(size, max(span, size * 0.22))
        cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
        x0 = max(0, min(size - span, cx - span / 2))
        y0 = max(0, min(size - span, cy - span / 2))
        box = (int(x0), int(y0), int(x0 + span), int(y0 + span))
    else:
        box = (0, 0, size, size)
    view = source.view(box, out_width) if source else _blank_map(out_width)
    k = out_width / (box[2] - box[0])
    d = ImageDraw.Draw(view, "RGBA")
    r = 13
    label_font = font(19)
    for (px, py), p in sorted(pts, key=lambda q: team_key(q[1].get("team")) != "civilian"):
        x, y = (px - box[0]) * k, (py - box[1]) * k
        if not (-20 <= x <= out_width + 20 and -20 <= y <= out_width + 20):
            continue
        colour = TEAMS[team_key(p.get("team"))][0]
        d.ellipse((x - r - 4, y - r - 4, x + r + 4, y + r + 4), fill=(0, 0, 0, 110))
        if p.get("staff"):
            d.ellipse((x - r - 5, y - r - 5, x + r + 5, y + r + 5), outline=(250, 204, 21), width=5)
        d.ellipse((x - r, y - r, x + r, y + r), fill=colour + (255,), outline=(255, 255, 255), width=3)
        if p.get("wanted"):
            _star(d, x + r, y - r, 10)
        lab = str(p.get("label") or "")[:16]
        if lab and team_key(p.get("team")) != "civilian":
            tw = d.textlength(lab, font=label_font)
            d.rounded_rectangle((x + r + 5, y - 14, x + r + 17 + tw, y + 14), radius=7, fill=(15, 16, 20, 210))
            d.text((x + r + 11, y), lab, font=label_font, fill="white", anchor="lm")
    return _with_legend(view, players, title)


def _star(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float) -> None:
    pts = []
    for i in range(10):
        a = -math.pi / 2 + i * math.pi / 5
        rr = r if i % 2 == 0 else r * 0.45
        pts.append((cx + math.cos(a) * rr, cy + math.sin(a) * rr))
    d.polygon(pts, fill=(250, 204, 21), outline=(20, 20, 20))


def _blank_map(size: int) -> Image.Image:
    img = Image.new("RGB", (size, size), (28, 31, 36))
    d = ImageDraw.Draw(img)
    for i in range(0, size, size // 16):
        d.line([(i, 0), (i, size)], fill=(40, 44, 50), width=1)
        d.line([(0, i), (size, i)], fill=(40, 44, 50), width=1)
    d.text((size / 2, size / 2), "Map image unavailable", font=font(36), fill=(120, 126, 136), anchor="mm")
    return img


def _with_legend(view: Image.Image, players: list[dict], title: str) -> io.BytesIO:
    w = view.width
    bar = 112
    out = Image.new("RGB", (w, w + bar), (16, 17, 21))
    out.paste(view, (0, 0))
    d = ImageDraw.Draw(out)
    counts: dict[str, int] = {}
    for p in players:
        counts[team_key(p.get("team"))] = counts.get(team_key(p.get("team")), 0) + 1
    d.text((24, w + 32), title.upper(), font=font(23), fill="white", anchor="lm")
    d.text((w - 24, w + 32), f"{len(players)} player{'s' if len(players) != 1 else ''} in game", font=font(19, False),
           fill=(170, 175, 185), anchor="rm")
    f = font(17)
    x, y = 24, w + 78
    for key, (colour, name) in TEAMS.items():
        text = f"{name} {counts.get(key, 0)}"
        d.ellipse((x, y - 9, x + 18, y + 9), fill=colour, outline="white", width=2)
        d.text((x + 25, y), text, font=f, fill="white", anchor="lm")
        x += 25 + d.textlength(text, font=f) + 22
    _star(d, x + 8, y, 10)
    d.text((x + 22, y), "Wanted", font=f, fill=(200, 200, 205), anchor="lm")
    x += 22 + d.textlength("Wanted", font=f) + 22
    d.ellipse((x, y - 10, x + 20, y + 10), outline=(250, 204, 21), width=4)
    d.text((x + 27, y), "Staff", font=f, fill=(200, 200, 205), anchor="lm")
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=88)
    buf.seek(0)
    return buf
