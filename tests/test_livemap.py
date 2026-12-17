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
    def test_prepare_map_tiles_and_overview(self):
        from PIL import ImageDraw, ImageStat
        img = Image.linear_gradient("L").resize((640, 640)).convert("RGB")
        d = ImageDraw.Draw(img)
        for i in range(0, 640, 40):
            d.line((i, 0, i, 640), fill=(200, 40, 40), width=3)
        d.ellipse((200, 200, 420, 420), fill=(30, 160, 60))
        with tempfile.TemporaryDirectory() as tmp:
            for mode in ("RGB", "RGBA", "P"):
                src, out = Path(tmp) / f"m-{mode}.png", Path(tmp) / f"out-{mode}"
                (img.convert(mode) if mode != "P" else img.convert("P", palette=Image.ADAPTIVE)).save(src)
                self.assertEqual(livemap.prepare_map(src, out, factor=3, tiles=5, rows_per_strip=30), (640, 640))
                source = livemap.MapSource(out)
                ref = Image.open(src).convert("RGB")
                for box in ((100, 120, 400, 420), (0, 0, 640, 640)):
                    got = source.view(box, 300)
                    want = ref.crop(box).resize((300, 300), Image.LANCZOS)
                    diff = max(ImageStat.Stat(ImageChops.difference(got, want)).mean)
                    self.assertLess(diff, 6, (mode, box, diff))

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
        out = livemap.render(None, players, out_width=600)
        img = Image.open(io.BytesIO(out.getvalue()))
        self.assertGreater(img.height, img.width)       # map + legend underneath


if __name__ == "__main__":
    unittest.main()
