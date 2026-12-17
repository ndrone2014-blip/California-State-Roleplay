"""Live map: low-memory PNG shrinking must match a normal resize, and players land in the right place."""
import io
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from csrp import livemap  # noqa: E402


class LiveMapTests(unittest.TestCase):
    def test_shrink_matches_pillow(self):
        img = Image.effect_mandelbrot((403, 397), (-2, -1.2, 1, 1.2), 60).convert("RGB")
        with tempfile.TemporaryDirectory() as d:
            for mode in ("RGB", "RGBA", "P"):
                src, dst = Path(d) / f"m-{mode}.png", Path(d) / f"m-{mode}-small.png"
                (img.convert(mode) if mode != "P" else img.convert("P", palette=Image.ADAPTIVE)).save(src)
                size = livemap.shrink_png(src, dst, factor=3, rows_per_strip=30)
                ref = Image.open(src).convert("RGB").reduce(3)
                got = Image.open(dst).convert("RGB")
                self.assertEqual(size, ref.size)
                body = (0, 0, ref.width, (img.height // 30) * 30 // 3)   # whole strips (the last partial strip is resampled)
                self.assertIsNone(ImageChops.difference(ref.crop(body), got.crop(body)).getbbox(), mode)

    def test_coordinates(self):
        self.assertEqual(livemap.to_pixels(0, 0, 1000), (500.0, 500.0))
        x, y = livemap.to_pixels(livemap.FULL_SIZE / 2, -livemap.FULL_SIZE / 2, 1000)
        self.assertAlmostEqual(x, 1000)
        self.assertAlmostEqual(y, 0)

    def test_team_colours(self):
        self.assertEqual(livemap.team_key("Fire"), "fire")
        self.assertEqual(livemap.team_key("Sheriff"), "sheriff")
        self.assertEqual(livemap.team_key("Police"), "police")
        self.assertEqual(livemap.team_key("DOT"), "dot")
        self.assertEqual(livemap.team_key("Civilian"), "civilian")
        self.assertEqual(livemap.TEAMS["fire"][0][0], 229)    # red for Fire / EMS

    def test_render(self):
        players = [{"x": 100, "z": -50, "team": "Police", "label": "1A-12", "staff": True, "wanted": 0},
                   {"x": -300, "z": 200, "team": "Civilian", "label": "bob", "staff": False, "wanted": 3},
                   {"x": None, "z": None, "team": "Fire", "label": "E-4"}]
        out = livemap.render(Image.new("RGB", (900, 900), (60, 80, 60)), players)
        img = Image.open(io.BytesIO(out.getvalue()))
        self.assertGreater(img.height, img.width)       # map + legend underneath


if __name__ == "__main__":
    unittest.main()
