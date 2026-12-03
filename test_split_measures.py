"""Tests for joining measures that homr split with a spurious barline (no homr needed):
    python -m unittest test_split_measures -v
Every staff of a system has the same number of measures. When one part has MORE than most, two adjacent short measures are joined only
if they add up exactly to what the other parts have there and exactly one alignment explains it. Otherwise nothing changes.
"""
import unittest
import xml.etree.ElementTree as ET

from choir_omr import postprocess as pp
from staves import note_events

STEPS = "CDEFGAB"


def note(step, dur=1, voice=1):
    return (f"<note><pitch><step>{step}</step><octave>4</octave></pitch><duration>{dur}</duration>"
            f"<voice>{voice}</voice><type>quarter</type></note>")


def beats(n, first=0, voice=1):
    """n quarter notes, cycling through the note names so every note is recognizable."""
    return "".join(note(STEPS[(first + i) % 7], 1, voice) for i in range(n))


def measure(num, body, attrs="", barline=""):
    return f'<measure number="{num}">{attrs}{body}{barline}</measure>'


def part(pid, lengths, attrs_first="<attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>", extra=None):
    ms = []
    for i, n in enumerate(lengths):
        attrs = attrs_first if i == 0 else ""
        e = (extra or {}).get(i, {})
        ms.append(measure(i + 1, beats(n, first=i), attrs=e.get("attrs", attrs), barline=e.get("barline", "")))
    return f'<part id="{pid}">{"".join(ms)}</part>'


def score(*parts):
    pl = "".join(f'<score-part id="P{i + 1}"><part-name>p{i + 1}</part-name></score-part>' for i in range(len(parts)))
    return f"<score-partwise><part-list>{pl}</part-list>{''.join(parts)}</score-partwise>"


def lengths(xml):
    out = []
    for p in ET.fromstring(xml).findall("part"):
        out.append([sum(int(n.findtext("duration")) for n in m.findall("note")) for m in p.findall("measure")])
    return out


class SplitMeasures(unittest.TestCase):
    def test_a_measure_split_3_plus_1_is_joined(self):
        # like My Lord Has Come: the top staff has 14 bars, the bottom 15 with a made-up 1-beat bar
        xml = score(part("P1", [4, 4, 4, 3]), part("P2", [4, 4, 3, 1, 3]))
        out, rep = pp.fix_split_measures_xml(xml)
        self.assertEqual(lengths(out), [[4, 4, 4, 3], [4, 4, 4, 3]])
        self.assertEqual(rep["joined"], [(1, 3)])  # part 1, joined measure 3 with 4
        self.assertEqual([m.get("number") for m in ET.fromstring(out).findall("part")[1].findall("measure")], ["1", "2", "3", "4"])

    def test_a_measure_split_2_plus_2_in_one_of_five_parts_is_joined(self):
        # like Ding Dong p.81: four parts have 4 bars, the tenor has 5 with a 2+2 split
        xml = score(*[part(f"P{k}", [4, 4, 4, 4]) for k in range(1, 5)], part("P5", [4, 2, 2, 4, 4]))
        out, rep = pp.fix_split_measures_xml(xml)
        self.assertEqual(lengths(out)[4], [4, 4, 4, 4])
        self.assertEqual(rep["joined"], [(4, 2)])

    def test_no_note_is_changed_and_every_note_keeps_its_start_time(self):
        before = score(part("P1", [4, 4, 4, 3]), part("P2", [4, 4, 3, 1, 3]))
        out, _ = pp.fix_split_measures_xml(before)
        p2_before = ET.fromstring(before).findall("part")[1]
        p2_after = ET.fromstring(out).findall("part")[1]
        notes_before = [n.findtext("pitch/step") for n in p2_before.iter("note")]
        notes_after = [n.findtext("pitch/step") for n in p2_after.iter("note")]
        self.assertEqual(notes_before, notes_after)
        # measure 3 now holds the 3 beats of the old measure 3 and the old measure 4's note on beat 4 (start time 3)
        starts = [e["start"] for e in note_events(p2_after) if e["measure"] == "3"]
        self.assertEqual(starts, [0, 1, 2, 3])

    def test_two_voices_stay_in_step_when_the_second_half_is_joined(self):
        two_voices = (f'<measure number="3">{beats(3, 0, 1)}<backup><duration>3</duration></backup>{beats(3, 4, 2)}</measure>'
                      f'<measure number="4">{beats(1, 5, 1)}</measure>')
        p2 = ('<part id="P2"><measure number="1"><attributes><divisions>1</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>'
              + beats(4) + "</measure>"
              f'<measure number="2">{beats(4)}</measure>{two_voices}<measure number="5">{beats(3)}</measure></part>')
        xml = score(part("P1", [4, 4, 4, 3]), p2)
        out, rep = pp.fix_split_measures_xml(xml)
        self.assertEqual(len(rep["joined"]), 1)
        p = ET.fromstring(out).findall("part")[1]
        ev = [e for e in note_events(p) if e["measure"] == "3"]
        self.assertEqual(sorted((e["voice"], e["start"]) for e in ev), [("1", 0), ("1", 1), ("1", 2), ("1", 3), ("2", 0), ("2", 1), ("2", 2)])

    def test_nothing_changes_when_every_part_has_the_same_number_of_measures(self):
        xml = score(part("P1", [4, 4, 4]), part("P2", [4, 3, 4]))  # a short measure (a rest homr did not write) is not an error
        out, rep = pp.fix_split_measures_xml(xml)
        self.assertEqual((out, rep["joined"]), (xml, []))

    def test_nothing_changes_when_no_join_adds_up_exactly(self):
        xml = score(part("P1", [4, 4]), part("P2", [3, 2, 4]))  # 3+2 = 5 and 2+4 = 6: neither equals 4
        out, rep = pp.fix_split_measures_xml(xml)
        self.assertEqual((out, rep["joined"]), (xml, []))

    def test_a_time_signature_change_between_the_two_halves_blocks_the_join(self):
        change = {3: {"attrs": "<attributes><time><beats>3</beats><beat-type>4</beat-type></time></attributes>"}}
        xml = score(part("P1", [4, 4, 4, 3]), part("P2", [4, 4, 3, 1, 3], extra=change))
        out, rep = pp.fix_split_measures_xml(xml)
        self.assertEqual((out, rep["joined"]), (xml, []))

    def test_a_repeat_barline_between_the_two_halves_blocks_the_join(self):
        repeat = {2: {"barline": '<barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline>'}}
        xml = score(part("P1", [4, 4, 4, 3]), part("P2", [4, 4, 3, 1, 3], extra=repeat))
        out, rep = pp.fix_split_measures_xml(xml)
        self.assertEqual((out, rep["joined"]), (xml, []))

    def test_a_part_with_fewer_measures_is_left_alone(self):
        xml = score(part("P1", [4, 4, 4]), part("P2", [4, 4, 4]), part("P3", [4, 8]))  # the odd one is SHORT: not our case
        out, rep = pp.fix_split_measures_xml(xml)
        self.assertEqual((out, rep["joined"]), (xml, []))

    def test_a_join_that_would_exceed_the_time_signature_is_refused(self):
        # like synthetic bwv_015: two parts MISSED barlines (their 12-beat bars are really two 6-beat bars) and form the majority.
        # The part with the correct 6-beat bars must not be "fixed" to match them: 6+6 is longer than a 6/4 bar allows.
        six = "<attributes><divisions>1</divisions><time><beats>6</beats><beat-type>4</beat-type></time></attributes>"
        xml = score(part("P1", [6, 12], attrs_first=six), part("P2", [6, 12], attrs_first=six), part("P3", [6, 6, 6, 6], attrs_first=six))
        out, rep = pp.fix_split_measures_xml(xml)
        self.assertEqual((out, rep["joined"]), (xml, []))

    def test_a_misread_time_signature_in_the_repaired_part_does_not_block_a_legal_join(self):
        # like My Lord Has Come: homr read 3/4 on the bottom staff where the top staff correctly says 4/4
        wrong = "<attributes><divisions>1</divisions><time><beats>3</beats><beat-type>4</beat-type></time></attributes>"
        xml = score(part("P1", [4, 4, 4, 3]), part("P2", [4, 4, 3, 1, 3], attrs_first=wrong))
        out, rep = pp.fix_split_measures_xml(xml)
        self.assertEqual(lengths(out)[1], [4, 4, 4, 3])
        self.assertEqual(rep["joined"], [(1, 3)])

    def test_without_a_known_time_signature_nothing_is_joined(self):
        bare = "<attributes><divisions>1</divisions></attributes>"
        xml = score(part("P1", [4, 4, 4, 3], attrs_first=bare), part("P2", [4, 4, 3, 1, 3], attrs_first=bare))
        out, rep = pp.fix_split_measures_xml(xml)
        self.assertEqual((out, rep["joined"]), (xml, []))

    def test_a_single_part_is_untouched(self):
        xml = score(part("P1", [4, 2, 2, 4]))
        self.assertEqual(pp.fix_split_measures_xml(xml), (xml, {"joined": [], "ambiguous": []}))

    def test_running_it_twice_changes_nothing_more(self):
        once, _ = pp.fix_split_measures_xml(score(part("P1", [4, 4, 4, 3]), part("P2", [4, 4, 3, 1, 3])))
        twice, rep = pp.fix_split_measures_xml(once)
        self.assertEqual((once, rep["joined"]), (twice, []))


if __name__ == "__main__":
    unittest.main()


