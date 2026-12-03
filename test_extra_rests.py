"""Tests for removing a rest homr invented (no homr needed):
    python -m unittest test_extra_rests -v
Like Ding Dong p.81: the alto's measure 5 read quarter rest + half rest + half note + quarter note (6 beats) where every other part has
4 beats. The half rest is not on the page. The repair removes it only in the clear case and otherwise changes nothing.
"""
import unittest
import xml.etree.ElementTree as ET

from choir_omr import postprocess as pp

TS = "<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>"


def note(dur, kind="n", extra=""):
    body = "<rest/>" if kind == "r" else "<pitch><step>F</step><octave>4</octave></pitch>"
    return f"<note>{body}<duration>{dur}</duration><voice>1</voice>{extra}</note>"


def part(pid, measures):
    ms = "".join(f'<measure number="{i + 1}">{TS if i == 0 else ""}{"".join(m)}</measure>' for i, m in enumerate(measures))
    return f'<part id="{pid}">{ms}</part>'


def score(*parts):
    pl = "".join(f'<score-part id="P{i + 1}"><part-name>p{i + 1}</part-name></score-part>' for i in range(len(parts)))
    return f"<score-partwise><part-list>{pl}</part-list>{''.join(parts)}</score-partwise>"


def lengths(xml):
    out = []
    for p in ET.fromstring(xml).findall("part"):
        out.append([pp._measure_end(m)[0] for m in p.findall("measure")])
    return out


FULL = [note(1, "r"), note(2), note(1)]            # quarter rest, half note, quarter note = 4
LONG = [note(1, "r"), note(2, "r"), note(2), note(1)]  # an invented half rest: 6 beats


class ExtraRests(unittest.TestCase):
    def three_parts(self, odd):
        return score(part("P1", [FULL, FULL]), part("P2", [FULL, odd]), part("P3", [FULL, FULL]))

    def test_the_invented_half_rest_is_removed(self):
        out, rep = pp.fix_extra_rests_xml(self.three_parts(LONG))
        self.assertEqual(lengths(out), [[4, 4]] * 3)
        self.assertEqual(rep["removed"], [(1, 2, 2.0)])

    def test_every_pitched_note_and_the_other_parts_are_untouched(self):
        before = self.three_parts(LONG)
        out, _ = pp.fix_extra_rests_xml(before)
        pitched = lambda x: [n.findtext("pitch/step") for n in ET.fromstring(x).iter("note") if n.find("pitch") is not None]
        self.assertEqual(pitched(before), pitched(out))
        self.assertEqual(len(ET.fromstring(before).findall("part")[0].findall(".//note")), len(ET.fromstring(out).findall("part")[0].findall(".//note")))

    def test_a_long_measure_with_no_rest_of_the_right_length_is_left_alone(self):
        xml = self.three_parts([note(1, "r"), note(1, "r"), note(2), note(2)])  # 6 beats, but the rests are 1 beat, not 2
        self.assertEqual(pp.fix_extra_rests_xml(xml), (xml, {"removed": []}))

    def test_a_lone_rest_is_never_removed(self):
        xml = self.three_parts([note(2, "r"), note(2), note(2)])  # 6 beats, the only rest is not next to another rest
        self.assertEqual(pp.fix_extra_rests_xml(xml), (xml, {"removed": []}))

    def test_two_possible_rests_means_nothing_is_removed(self):
        xml = self.three_parts([note(2, "r"), note(2, "r"), note(2)])  # either half rest could go: do not guess
        self.assertEqual(pp.fix_extra_rests_xml(xml), (xml, {"removed": []}))

    def test_a_short_measure_is_never_changed(self):
        xml = self.three_parts([note(1, "r"), note(2)])  # 3 beats: a missing rest is not our case
        self.assertEqual(pp.fix_extra_rests_xml(xml), (xml, {"removed": []}))

    def test_no_clear_majority_means_nothing_changes(self):
        xml = score(part("P1", [FULL]), part("P2", [LONG]), part("P3", [[note(1, "r"), note(2), note(2)]]))  # 4, 6 and 5 beats
        self.assertEqual(pp.fix_extra_rests_xml(xml), (xml, {"removed": []}))

    def test_two_parts_only_is_not_enough_to_judge(self):
        xml = score(part("P1", [FULL]), part("P2", [LONG]))
        self.assertEqual(pp.fix_extra_rests_xml(xml), (xml, {"removed": []}))

    def test_different_measure_counts_mean_the_barline_repair_goes_first(self):
        xml = score(part("P1", [FULL, FULL]), part("P2", [FULL, LONG, FULL]), part("P3", [FULL, FULL]))
        self.assertEqual(pp.fix_extra_rests_xml(xml), (xml, {"removed": []}))

    def test_a_measure_with_a_second_voice_is_left_alone(self):
        two = [note(1, "r"), note(2, "r"), note(2), "<backup><duration>5</duration></backup>", note(5)]
        xml = self.three_parts(two)
        self.assertEqual(pp.fix_extra_rests_xml(xml), (xml, {"removed": []}))

    def test_a_whole_measure_rest_is_never_the_one_removed(self):
        whole = '<note><rest measure="yes"/><duration>2</duration><voice>1</voice></note>'
        xml = self.three_parts([note(1, "r"), whole, note(2), note(1)])
        self.assertEqual(pp.fix_extra_rests_xml(xml), (xml, {"removed": []}))

    def test_running_it_twice_changes_nothing_more(self):
        once, _ = pp.fix_extra_rests_xml(self.three_parts(LONG))
        twice, rep = pp.fix_extra_rests_xml(once)
        self.assertEqual((once, rep["removed"]), (twice, []))


if __name__ == "__main__":
    unittest.main()
