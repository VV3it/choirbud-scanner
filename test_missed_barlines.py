"""Tests for cutting a measure where homr MISSED a barline (no homr needed):
    python -m unittest test_missed_barlines -v
One part has fewer measures than the others, with a measure that is too long for the bar and is exactly the sum of two or more of theirs.
It is cut only when the cut falls between notes and one alignment explains it; otherwise nothing changes.
"""
import unittest
import xml.etree.ElementTree as ET

from choir_omr import postprocess as pp
from staves import note_events
from test_split_measures import beats, lengths, measure, part, score

TS44 = "<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>"


def one_note_measure(dur):
    return f'<measure number="1">{TS44}<note><pitch><step>C</step><octave>4</octave></pitch><duration>{dur}</duration><voice>1</voice><type>breve</type></note></measure>'


class MissedBarlines(unittest.TestCase):
    def test_an_8_beat_measure_is_cut_into_two_4_beat_measures(self):
        # like Monteverdi: three parts have 3 measures, the fourth missed a barline and has one 8-beat measure
        xml = score(part("P1", [4, 4, 4]), part("P2", [4, 4, 4]), part("P3", [4, 8]))
        out, rep = pp.fix_missed_barlines_xml(xml)
        self.assertEqual(lengths(out), [[4, 4, 4]] * 3)
        self.assertEqual(rep["split"], [(2, 2, 2)])
        self.assertEqual([m.get("number") for m in ET.fromstring(out).findall("part")[2].findall("measure")], ["1", "2", "3"])

    def test_a_measure_covering_three_is_cut_in_three(self):
        xml = score(part("P1", [4, 4, 4, 4]), part("P2", [4, 4, 4, 4]), part("P3", [12, 4]))
        out, rep = pp.fix_missed_barlines_xml(xml)
        self.assertEqual(lengths(out)[2], [4, 4, 4, 4])
        self.assertEqual(rep["split"], [(2, 1, 3)])

    def test_no_note_changes_and_every_note_keeps_its_start_time(self):
        xml = score(part("P1", [4, 4, 4]), part("P2", [4, 4, 4]), part("P3", [4, 8]))
        out, _ = pp.fix_missed_barlines_xml(xml)
        before, after = ET.fromstring(xml).findall("part")[2], ET.fromstring(out).findall("part")[2]
        self.assertEqual([n.findtext("pitch/step") for n in before.iter("note")], [n.findtext("pitch/step") for n in after.iter("note")])
        starts = [(e["measure"], e["start"]) for e in note_events(after)]
        self.assertEqual(starts, [("1", 0), ("1", 1), ("1", 2), ("1", 3), ("2", 0), ("2", 1), ("2", 2), ("2", 3), ("3", 0), ("3", 1), ("3", 2), ("3", 3)])

    def test_one_long_note_cannot_be_cut(self):
        # a real 8-beat note (a breve) has no note boundary at beat 4: leave it alone
        long_note = f'<part id="P3">{one_note_measure(8)}</part>'
        xml = score(part("P1", [4, 4]), part("P2", [4, 4]), long_note)
        self.assertEqual(pp.fix_missed_barlines_xml(xml), (xml, {"split": [], "ambiguous": []}))

    def test_a_note_across_the_cut_blocks_it(self):
        # 3 + 2 + 3 beats: no note boundary at beat 4 (the half note runs from beat 3 to beat 5)
        body = (f'<measure number="1">{TS44}' + beats(3) + '<note><pitch><step>C</step><octave>4</octave></pitch><duration>2</duration><voice>1</voice></note>'
                + beats(3) + "</measure>")
        xml = score(part("P1", [4, 4]), part("P2", [4, 4]), f'<part id="P3">{body}</part>')
        self.assertEqual(pp.fix_missed_barlines_xml(xml), (xml, {"split": [], "ambiguous": []}))

    def test_a_long_measure_that_is_legal_for_the_time_signature_is_left_alone(self):
        eight = "<attributes><divisions>1</divisions><time><beats>8</beats><beat-type>4</beat-type></time></attributes>"
        xml = score(part("P1", [4, 4], attrs_first=eight), part("P2", [4, 4], attrs_first=eight), part("P3", [8], attrs_first=eight))
        self.assertEqual(pp.fix_missed_barlines_xml(xml), (xml, {"split": [], "ambiguous": []}))

    def test_a_length_that_is_not_an_exact_sum_is_left_alone(self):
        xml = score(part("P1", [4, 4, 4]), part("P2", [4, 4, 4]), part("P3", [4, 7, 1]))  # 7 beats: not 4 or 8
        self.assertEqual(pp.fix_missed_barlines_xml(xml), (xml, {"split": [], "ambiguous": []}))

    def test_one_reference_part_is_not_enough(self):
        xml = score(part("P1", [4, 4, 4]), part("P2", [4, 8]), part("P3", [12]))  # no two parts agree on the count
        self.assertEqual(pp.fix_missed_barlines_xml(xml), (xml, {"split": [], "ambiguous": []}))

    def test_two_parts_only_is_not_enough(self):
        xml = score(part("P1", [4, 4, 4]), part("P2", [4, 8]))
        self.assertEqual(pp.fix_missed_barlines_xml(xml), (xml, {"split": [], "ambiguous": []}))

    def test_a_measure_with_a_second_voice_is_left_alone(self):
        two =(f'<measure number="2">{beats(8)}<backup><duration>8</duration></backup>{beats(8, 2, 2)}</measure>')
        p3 = f'<part id="P3"><measure number="1">{TS44}{beats(4)}</measure>{two}</part>'
        xml = score(part("P1", [4, 4, 4]), part("P2", [4, 4, 4]), p3)
        self.assertEqual(pp.fix_missed_barlines_xml(xml), (xml, {"split": [], "ambiguous": []}))

    def test_parts_with_more_measures_are_left_alone(self):
        xml = score(part("P1", [4, 4]), part("P2", [4, 4]), part("P3", [4, 2, 2]))
        self.assertEqual(pp.fix_missed_barlines_xml(xml), (xml, {"split": [], "ambiguous": []}))

    def test_a_repeat_barline_at_the_end_stays_at_the_end(self):
        repeat = '<barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>'
        p3 = f'<part id="P3"><measure number="1">{TS44}{beats(4)}</measure><measure number="2">{beats(8)}{repeat}</measure></part>'
        xml = score(part("P1", [4, 4, 4]), part("P2", [4, 4, 4]), p3)
        out, _ = pp.fix_missed_barlines_xml(xml)
        ms = ET.fromstring(out).findall("part")[2].findall("measure")
        self.assertEqual([len(m.findall("barline")) for m in ms], [0, 0, 1])

    def test_running_it_twice_changes_nothing_more(self):
        once, _ = pp.fix_missed_barlines_xml(score(part("P1", [4, 4, 4]), part("P2", [4, 4, 4]), part("P3", [4, 8])))
        twice, rep = pp.fix_missed_barlines_xml(once)
        self.assertEqual((once, rep["split"]), (twice, []))

    def test_two_parts_each_missing_a_barline_are_both_repaired(self):
        xml = score(part("P1", [4, 4, 4]), part("P2", [4, 4, 4]), part("P3", [4, 8]), part("P4", [8, 4]))
        out, rep = pp.fix_missed_barlines_xml(xml)
        self.assertEqual(lengths(out), [[4, 4, 4]] * 4)
        self.assertEqual(sorted(rep["split"]), [(2, 2, 2), (3, 1, 2)])


if __name__ == "__main__":
    unittest.main()
