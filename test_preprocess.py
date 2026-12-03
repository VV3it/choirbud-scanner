"""Tests for omr.preprocess (no homr needed):  python -m unittest test_preprocess -v
An upright JPEG is passed on untouched (re-saving it degraded accuracy); a photo that carries a rotation flag is turned upright."""
import tempfile
import unittest
from pathlib import Path

from PIL import Image

import omr


def jpeg(path, size=(300, 200), orientation=None):
    im = Image.new("RGB", size, (255, 255, 255))
    for x in range(0, size[0], 7):  # some detail, so a re-save would visibly change the bytes
        im.putpixel((x, size[1] // 2), (0, 0, 0))
    exif = im.getexif()
    if orientation:
        exif[0x0112] = orientation
    im.save(path, quality=90, exif=exif)


class Preprocess(unittest.TestCase):
    def test_an_upright_jpeg_is_returned_untouched(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "a.jpg"; jpeg(p)
            before = p.read_bytes()
            self.assertEqual(omr.preprocess(p), p)
            self.assertEqual(p.read_bytes(), before)

    def test_orientation_flag_1_also_counts_as_upright(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "a.jpg"; jpeg(p, orientation=1)
            self.assertEqual(omr.preprocess(p), p)

    def test_a_photo_with_a_rotation_flag_is_turned_upright_and_saved_beside_the_original(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "a.jpg"; jpeg(p, size=(300, 200), orientation=6)  # 6 = turn 90 degrees to view
            out = omr.preprocess(p)
            self.assertNotEqual(out, p)
            self.assertEqual(out.suffix, ".jpg")
            with Image.open(out) as im:
                self.assertEqual(im.size, (200, 300))
            self.assertTrue(p.exists())  # the original is not changed

    def test_a_png_is_converted_to_jpeg(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "a.png"; Image.new("RGB", (50, 50), (255, 255, 255)).save(p)
            out = omr.preprocess(p)
            self.assertEqual(out.suffix, ".jpg")


if __name__ == "__main__":
    unittest.main()
