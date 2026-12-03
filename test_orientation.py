"""Tests for putting a sideways or upside-down photo upright (synthetic page, no real scores, no homr):
    python -m unittest test_orientation -v
The page has five staves with a heavy clef and key-signature block on the LEFT of each staff, like real music.
"""
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

from choir_omr import cv_staves
from choir_omr.pipeline import orient_file


def make_page():
    img = np.full((2200, 1654, 3), 255, np.uint8)
    rng = np.random.default_rng(1)
    for sy in (300, 640, 980, 1320, 1660):
        for k in range(5):
            cv2.line(img, (150, sy + k * 14), (1500, sy + k * 14), (0, 0, 0), 2)
        cv2.line(img, (150, sy), (150, sy + 56), (0, 0, 0), 3)
        cv2.line(img, (1500, sy), (1500, sy + 56), (0, 0, 0), 3)
        cv2.ellipse(img, (190, sy + 28), (16, 38), 0, 0, 360, (0, 0, 0), -1)  # clef-like glyph
        for j in range(4):
            cv2.rectangle(img, (230 + j * 14, sy - 4), (234 + j * 14, sy + 50), (0, 0, 0), -1)  # key-signature-like marks
        for j in range(12):
            cv2.ellipse(img, (330 + j * 95, sy + int(rng.integers(0, 56))), (9, 6), -20, 0, 360, (0, 0, 0), -1)
    return img


# (rotation applied to the upright page, degrees clockwise that auto_orient must apply to undo it)
CASES = [("upright", None, 0), ("turned 90 clockwise", cv2.ROTATE_90_CLOCKWISE, 270),
         ("turned 90 counter-clockwise", cv2.ROTATE_90_COUNTERCLOCKWISE, 90)]


class Orientation(unittest.TestCase):
    def test_sideways_pages_are_turned_upright_and_upright_pages_are_left_alone(self):
        page = make_page()
        for name, code, expected in CASES:
            with self.subTest(name):
                img = page if code is None else cv2.rotate(page, code)
                out, deg = cv_staves.auto_orient(img)
                self.assertEqual(deg, expected)
                self.assertEqual(out.shape, page.shape)

    def test_upside_down_is_never_turned_sideways(self):
        # Upside-down pages are only corrected when the evidence is strong (it is deliberately conservative: a wrong flip
        # ruins a page that would have read fine). Either answer is acceptable here, but it must never turn a page sideways.
        page = make_page()
        out, deg = cv_staves.auto_orient(cv2.rotate(page, cv2.ROTATE_180))
        self.assertIn(deg, (0, 180))
        self.assertEqual(out.shape, page.shape)

    def _flip_decision(self, left_ink_upright, left_ink_flipped):
        """What auto_orient does when computer vision sees 4 staves in both views and reports these 'clef side' scores."""
        from unittest import mock
        scores = {0: left_ink_upright, 2: left_ink_flipped}
        calls = []

        def fake_analyze(_img):  # called for the rotations 0, 90, 180, 270, in that order
            n = len(calls); calls.append(n)
            return {"staves": [0] * 4 if n in (0, 2) else [], "tag": n}

        with mock.patch.object(cv_staves, "analyze", side_effect=fake_analyze), \
                mock.patch.object(cv_staves, "_clef_side_score", side_effect=lambda a: scores[a["tag"]]):
            return cv_staves.auto_orient(make_page())[1]

    def test_weak_upside_down_evidence_does_not_flip_an_upright_page(self):
        # A real upright page scored -0.079 / +0.093, just past the old 0.08 limit, and was turned upside-down (read as 0% right).
        self.assertEqual(self._flip_decision(-0.079, 0.093), 0)
        self.assertEqual(self._flip_decision(-0.095, 0.095), 0)

    def test_strong_upside_down_evidence_still_flips(self):
        self.assertEqual(self._flip_decision(-0.2, 0.2), 180)

    def test_orient_file_rewrites_a_sideways_photo(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "photo.jpg"
            cv2.imwrite(str(p), cv2.rotate(make_page(), cv2.ROTATE_90_CLOCKWISE))
            self.assertEqual(orient_file(p), 270)
            h, w = cv2.imread(str(p)).shape[:2]
            self.assertGreater(h, w)  # portrait again
            self.assertEqual(orient_file(p), 0)  # idempotent: an upright page is left alone

    def test_a_blank_image_is_returned_untouched(self):
        blank = np.full((800, 600, 3), 255, np.uint8)
        out, deg = cv_staves.auto_orient(blank)
        self.assertEqual(deg, 0)
        self.assertEqual(out.shape, blank.shape)


if __name__ == "__main__":
    unittest.main()
