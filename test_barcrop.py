"""Finding the bars of a system on a page and cutting one out."""
import unittest

import cv2
import numpy as np

from choir_omr.barcrop import bar_image, bar_positions, bars_per_system, barlines


def _page(bar_xs, n_staves=2, spacing=20, width=1200):
    """White page; n staves of five lines; a bar line at each x in bar_xs across every staff."""
    h = 120 + n_staves * 8 * spacing
    img = np.full((h, width, 3), 255, np.uint8)
    staves = []
    for s in range(n_staves):
        top = 60 + s * 8 * spacing
        for k in range(5):
            cv2.line(img, (60, top + k * spacing), (width - 60, top + k * spacing), (0, 0, 0), 2)
        for x in bar_xs:
            cv2.line(img, (x, top), (x, top + 4 * spacing), (0, 0, 0), 3)
        staves.append((float(top), float(top + 4 * spacing)))
    return img, staves



class BarCrop(unittest.TestCase):
    def test_finds_every_bar_line_of_a_system(self):
        img, staves = _page([60, 400, 700, 1000, 1140])
        xs = barlines(img, staves, 20)
        assert len(xs) == 5
        assert all(abs(a - b) <= 3 for a, b in zip(xs, [60, 400, 700, 1000, 1140]))


    def test_a_line_on_only_one_of_four_staves_is_not_a_bar_line(self):
        img, staves = _page([60, 600, 1140], n_staves=4)
        cv2.line(img, (300, int(staves[0][0])), (300, int(staves[0][1])), (0, 0, 0), 3)  # a stem-like line on one staff only
        assert len(barlines(img, staves, 20)) == 3


    def test_notes_and_staff_lines_do_not_count(self):
        img, staves = _page([60, 1140])
        cv2.circle(img, (500, int(staves[0][0]) + 20), 12, (0, 0, 0), -1)
        assert len(barlines(img, staves, 20)) == 2


    def test_the_picture_of_a_bar_is_bigger_and_has_the_start_of_the_system(self):
        img, staves = _page([60, 400, 700, 1000, 1140])
        pic = bar_image(img, staves, 20, 700, 1000, 60, scale=2.0)
        assert pic.shape[0] > 2 * (staves[-1][1] - staves[0][0])
        # the start of the system plus the bar: wider than the bar alone
        assert pic.shape[1] > 2 * (1000 - 700)


    def test_the_first_bar_of_a_system_is_not_cut_twice(self):
        img, staves = _page([60, 400, 700])
        pic = bar_image(img, staves, 20, 60, 400, 60, scale=1.0)
        assert pic.shape[1] < 2 * 400


    def test_bar_positions_follow_new_system_marks(self):
        xml = ('<score-partwise><part id="P1">'
               '<measure number="1"/><measure number="2"/><measure number="3"><print new-system="yes"/></measure>'
               '<measure number="4"/></part></score-partwise>')
        pos = bar_positions(xml)
        assert pos == [(0, 0, "1"), (0, 1, "2"), (1, 0, "3"), (1, 1, "4")]
        self.assertTrue(bars_per_system(pos) == [2, 2])



if __name__ == "__main__":
    unittest.main()



class CloseupSplice(unittest.TestCase):
    def test_only_the_asked_for_bar_changes_and_lengths_are_rescaled(self):
        from choir_omr.closeup import _with_bar_from

        def score(div, notes):
            ms = "".join(
                f'<measure number="{i}"><attributes><divisions>{div}</divisions></attributes>'
                + "".join(f"<note><pitch><step>{s}</step><octave>4</octave></pitch><duration>{d}</duration></note>" for s, d in n)
                + "</measure>"
                for i, n in enumerate(notes, 1)
            )
            return f'<score-partwise><part-list/><part id="P1">{ms}</part></score-partwise>'

        current = score(2, [[("C", 4)], [("D", 4)], [("E", 4)]])  # 2 divisions per quarter: a half note is 4
        crop = score(1, [[("G", 2)], [("F", 2)]])  # the close-up: first measure is the clef/key leftover, last is the bar
        label, xml = _with_bar_from(current, crop, 2, "x")
        from xml.etree import ElementTree as ET

        ms = ET.fromstring(xml).find("part").findall("measure")
        self.assertEqual([m.findtext("note/pitch/step") for m in ms], ["C", "F", "E"])
        self.assertEqual(ms[1].findtext("note/duration"), "4")  # 2 in the close-up's units is 4 in the score's
        self.assertEqual(label, "x")
