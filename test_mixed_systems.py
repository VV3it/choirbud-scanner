"""Tests for pages whose systems hold different numbers of staves, e.g. 3 staves then 4 (no homr needed):
    python -m unittest test_mixed_systems -v
Each kind of system is read separately, then combined into ONE score: a part holds its measures during its own section and
whole-measure rests during the others, so every part has the same number of measures."""
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

import omr
from staves import note_events
from test_split_measures import part, score


def section_xml(n_parts, measures, first=0):
    return score(*[part(f"P{k + 1}", [4] * measures) for k in range(n_parts)])


def merged(n_parts, measures, layout="custom", k=None):
    out, _ = omr.merge([section_xml(n_parts, measures)], layout, False, "t", staves_per_system=k)
    return out


class CombineSections(unittest.TestCase):
    def test_three_then_four_parts_make_seven_parts_of_twelve_measures(self):
        out = omr.combine_sections([merged(3, 8, "custom", 3), merged(4, 4, "satb_4staff")], "p79")
        r = ET.fromstring(out)
        parts = r.findall("part")
        self.assertEqual(len(parts), 7)
        self.assertEqual({len(p.findall("measure")) for p in parts}, {12})
        self.assertEqual([sp.findtext("part-name") for sp in r.find("part-list")],
                         ["Staff 1", "Staff 2", "Staff 3", "Soprano", "Alto", "Tenor", "Bass"])

    def test_each_part_rests_outside_its_own_section(self):
        r = ET.fromstring(omr.combine_sections([merged(3, 8, "custom", 3), merged(4, 4, "satb_4staff")], "t"))
        first, fourth = r.findall("part")[0], r.findall("part")[3]
        notes_in = lambda p, a, b: sum(1 for m in p.findall("measure")[a:b] for n in m.findall("note") if n.find("pitch") is not None)
        self.assertGreater(notes_in(first, 0, 8), 0)
        self.assertEqual(notes_in(first, 8, 12), 0)
        self.assertEqual(notes_in(fourth, 0, 8), 0)
        self.assertGreater(notes_in(fourth, 8, 12), 0)

    def test_the_late_section_keeps_its_key_time_and_clef_on_the_first_measure(self):
        r = ET.fromstring(omr.combine_sections([merged(3, 8, "custom", 3), merged(4, 4, "satb_4staff")], "t"))
        first_measure = r.findall("part")[3].findall("measure")[0]
        self.assertIsNotNone(first_measure.find("attributes/time"))

    def test_every_note_is_kept_in_order_with_its_start_time(self):
        a, b = merged(3, 8, "custom", 3), merged(4, 4, "satb_4staff")
        r = ET.fromstring(omr.combine_sections([a, b], "t"))
        before = ET.fromstring(b).findall("part")[2]
        after = r.findall("part")[5]  # the Tenor
        pitched = lambda p: [(n.findtext("pitch/step"), n.findtext("duration")) for n in p.iter("note") if n.find("pitch") is not None]
        self.assertEqual(pitched(before), pitched(after))

    def test_measure_numbers_run_from_1_to_12_in_every_part(self):
        r = ET.fromstring(omr.combine_sections([merged(3, 8, "custom", 3), merged(4, 4, "satb_4staff")], "t"))
        for p in r.findall("part"):
            self.assertEqual([m.get("number") for m in p.findall("measure")], [str(i) for i in range(1, 13)])

    def test_the_same_name_in_two_sections_is_told_apart(self):
        r = ET.fromstring(omr.combine_sections([merged(2, 4, "custom", 2), merged(2, 4, "custom", 2)], "t"))
        self.assertEqual([sp.findtext("part-name") for sp in r.find("part-list")],
                         ["Staff 1 (section 1)", "Staff 2 (section 1)", "Staff 1 (section 2)", "Staff 2 (section 2)"])

    def test_a_part_shorter_than_its_section_is_padded_with_rests(self):
        short = score(part("P1", [4, 4, 4, 4]), part("P2", [4, 4]))  # one staff lost its last 2 measures
        r = ET.fromstring(omr.combine_sections([omr.merge([short], "custom", False, "t", staves_per_system=2)[0], merged(2, 2, "custom", 2)], "t"))
        self.assertEqual({len(p.findall("measure")) for p in r.findall("part")}, {6})


class RunOmrMixed(unittest.TestCase):
    def test_a_mixed_page_becomes_one_flagged_score_instead_of_an_error(self):
        sections = [{"xml": section_xml(3, 8), "staves": 3}, {"xml": section_xml(4, 4), "staves": 4}]
        with mock.patch.object(omr, "read_unit", side_effect=omr.MixedSystems(sections, ["this page mixes systems with different numbers of staves (3, 4): each kind was read separately"])), \
                mock.patch.object(omr, "preprocess", side_effect=lambda p: p), mock.patch.object(omr, "pinned_homr_configured", return_value=False):
            xml, warning = omr.run_omr([Path("page.jpg")], "satb_4staff", False, "Ding Dong")
        r = ET.fromstring(xml)
        self.assertEqual(len(r.findall("part")), 7)
        self.assertIn("mixes systems with different numbers of staves (3, 4)", warning)
        self.assertEqual(warning.count("mixes systems"), 1)  # said once, not twice

    def test_a_normal_page_is_not_affected(self):
        with mock.patch.object(omr, "read_unit", return_value=(section_xml(4, 4), [])), mock.patch.object(omr, "preprocess", side_effect=lambda p: p), \
                mock.patch.object(omr, "pinned_homr_configured", return_value=False):
            xml, warning = omr.run_omr([Path("page.jpg")], "satb_4staff", False, "t")
        self.assertEqual(len(ET.fromstring(xml).findall("part")), 4)
        self.assertIsNone(warning)


if __name__ == "__main__":
    unittest.main()
