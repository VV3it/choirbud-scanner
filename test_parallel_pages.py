"""Tests for reading several pages at once (omr.read_pages)."""
import os
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock

try:
    import PIL  # noqa: F401
except ImportError:  # these tests never touch an image; let them run where Pillow isn't installed
    _pil = types.ModuleType("PIL")
    _pil.Image, _pil.ImageOps = types.ModuleType("PIL.Image"), types.ModuleType("PIL.ImageOps")
    sys.modules.update({"PIL": _pil, "PIL.Image": _pil.Image, "PIL.ImageOps": _pil.ImageOps})

import omr


def fake_read_unit(path, k):
    time.sleep(0.3)
    name = Path(path).name
    if name == "page-2.jpg" and os.environ.get("FAKE_MIXED"):
        raise omr.MixedSystems([{"xml": "<x/>", "staves": 3}], ["note"])
    if name == "page-3.jpg" and os.environ.get("FAKE_BAD"):
        raise omr.OmrError("bad photo")
    return f"<xml for {name}/>", [f"flag {name}"]


class ReadPages(unittest.TestCase):
    pages = [Path(f"page-{i}.jpg") for i in (1, 2, 3)]

    def run_with(self, workers, **env):
        with mock.patch.object(omr, "read_unit", fake_read_unit), mock.patch.object(omr, "preprocess", lambda p, v=None: p), \
             mock.patch.dict(os.environ, {"PAGE_WORKERS": str(workers), "FAKE_MIXED": "", "FAKE_BAD": "", **env}):
            t0 = time.perf_counter()
            out = omr.read_pages(self.pages, 4)
            return out, time.perf_counter() - t0

    def test_results_come_back_in_page_order(self):
        out, _ = self.run_with(3)
        self.assertEqual([o[0] for o in out], [f"<xml for page-{i}.jpg/>" for i in (1, 2, 3)])
        self.assertEqual([o[1] for o in out], [[f"flag page-{i}.jpg"] for i in (1, 2, 3)])

    def test_pages_are_read_at_the_same_time(self):
        _, together = self.run_with(3)
        _, one_by_one = self.run_with(1)
        self.assertLess(together, 0.7)      # three pages of 0.3s each, overlapping
        self.assertGreater(one_by_one, 0.85)  # the same three, one after another

    def test_a_page_with_mixed_systems_is_reported_in_its_place(self):
        out, _ = self.run_with(3, FAKE_MIXED="1")
        self.assertIsNone(out[0][2])
        self.assertIsInstance(out[1][2], omr.MixedSystems)
        self.assertIsNone(out[2][2])

    def test_another_problem_is_raised(self):
        with self.assertRaises(omr.OmrError):
            self.run_with(3, FAKE_BAD="1")

    def test_never_more_workers_than_pages_and_at_least_one(self):
        with mock.patch.dict(os.environ, {"PAGE_WORKERS": "8"}):
            self.assertEqual(omr.page_workers(3), 3)
        with mock.patch.dict(os.environ, {"PAGE_WORKERS": "0"}):
            self.assertEqual(omr.page_workers(3), 1)
        with mock.patch.dict(os.environ, {"PAGE_WORKERS": "lots"}):
            self.assertEqual(omr.page_workers(5), 2)


if __name__ == "__main__":
    unittest.main()
