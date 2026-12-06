"""Tests for splitting multi-staff parts, and for assembling parts with the pinned-homr checks (no homr needed):
    python -m unittest test_staves -v
"""
import unittest
import xml.etree.ElementTree as ET
from collections import Counter

from omr import label_for, merge
from staves import explode_multistaff, note_events, staff_count


def note(step, octave, dur, voice, staff, chord=False, typ="quarter"):
    return (f"<note>{'<chord/>' if chord else ''}<pitch><step>{step}</step><octave>{octave}</octave></pitch>"
            f"<duration>{dur}</duration><voice>{voice}</voice><type>{typ}</type><staff>{staff}</staff></note>")


def rest(dur, voice, staff):
    return f"<note><rest/><duration>{dur}</duration><voice>{voice}</voice><type>quarter</type><staff>{staff}</staff></note>"


# One grand-staff part (divisions = 1 per quarter, 4/4): measure 1 has TWO voices on staff 1 (soprano up, alto down), a
# chord, and a gap (a forward) on staff 2; measure 2 is simple.
GRAND = f"""<score-partwise><part-list><score-part id="P1"><part-name>x</part-name></score-part></part-list>
<part id="P1">
<measure number="1">
<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time>
<staves>2</staves><clef number="1"><sign>G</sign><line>2</line></clef><clef number="2"><sign>F</sign><line>4</line></clef></attributes>
{note('E', 5, 2, 1, 1, typ='half')}{note('G', 5, 1, 1, 1)}{note('B', 4, 1, 1, 1, chord=True)}{note('F', 5, 1, 1, 1)}
<backup><duration>4</duration></backup>
{note('C', 5, 2, 2, 1, typ='half')}{note('D', 5, 2, 2, 1, typ='half')}
<backup><duration>4</duration></backup>
{note('C', 3, 1, 3, 2)}<forward><duration>1</duration></forward>{note('G', 2, 2, 3, 2, typ='half')}
<barline location="right"><bar-style>light-light</bar-style></barline>
</measure>
<measure number="2">
{note('D', 5, 4, 1, 1, typ='whole')}<backup><duration>4</duration></backup>{note('F', 3, 4, 2, 2, typ='whole')}
</measure>
</part></score-partwise>"""


def events_by_staff(root):
    """Counter of note events per global staff index, so a grand-staff part and its split parts compare directly."""
    out = {}
    g = 0
    for part in root.findall("part"):
        n = staff_count(part)
        for e in note_events(part):
            idx = g + (e["staff"] if n > 1 else 1) - 1
            out.setdefault(idx, Counter())[(e["measure"], e["voice"], e["start"], e["dur"], e["pitch"], e["chord"])] += 1
        g += n
    return out


class SplitTests(unittest.TestCase):
    def setUp(self):
        self.before = ET.fromstring(GRAND)
        self.after = ET.fromstring(GRAND)
        self.n_split = explode_multistaff(self.after)

    def test_one_part_per_staff(self):
        self.assertEqual(self.n_split, 1)
        self.assertEqual([staff_count(p) for p in self.after.findall("part")], [1, 1])

    def test_every_note_keeps_its_time_pitch_and_voice(self):
        self.assertEqual(events_by_staff(self.before), events_by_staff(self.after))

    def test_each_staff_gets_its_own_clef_and_no_staves_element(self):
        top, bottom = self.after.findall("part")
        self.assertEqual([c.findtext("sign") for c in top.iter("clef")], ["G"])
        self.assertEqual([c.findtext("sign") for c in bottom.iter("clef")], ["F"])
        self.assertIsNone(top.find(".//staves"))
        self.assertTrue(all(c.get("number") is None for c in self.after.iter("clef")))
        self.assertEqual(len(list(self.after.iter("staff"))), 0)  # one-staff parts don't number their staff

    def test_divisions_key_and_time_are_kept_in_both_parts(self):
        for part in self.after.findall("part"):
            self.assertEqual(part.findtext(".//divisions"), "1")
            self.assertEqual(part.findtext(".//beats"), "4")

    def test_second_voice_gets_a_rebuilt_backup_of_the_first_voices_length(self):
        top = self.after.findall("part")[0]
        m1 = top.find("measure")
        backups = [int(b.findtext("duration")) for b in m1.findall("backup")]
        # Voice 1 lasts E(2) + G(1) + F(1) = 4 beats (the chord note adds no time), so the second voice rewinds by 4.
        # The original file's own backups also separated the two staves; those are not copied.
        self.assertEqual(backups, [4])

    def test_the_gap_on_the_bottom_staff_becomes_a_forward(self):
        bottom = self.after.findall("part")[1]
        m1 = bottom.find("measure")
        self.assertEqual([int(f.findtext("duration")) for f in m1.findall("forward")], [1])

    def test_barline_stays_at_the_end_of_the_measure(self):
        for part in self.after.findall("part"):
            self.assertEqual(part.find("measure")[-1].tag, "barline")

    def test_plain_parts_are_left_alone(self):
        single = ET.fromstring("<score-partwise><part id='P1'><measure number='1'/></part></score-partwise>")
        self.assertEqual(explode_multistaff(single), 0)
        self.assertEqual(len(single.findall("part")), 1)


class MergeTests(unittest.TestCase):
    def test_grand_staff_page_becomes_the_two_named_parts(self):
        xml, warning = merge([GRAND], "satb_2staff", False, "T")
        root = ET.fromstring(xml)
        self.assertEqual([p.findtext("part-name") for p in root.iter("score-part")], ["Treble staff (S/A)", "Bass staff (T/B)"])
        self.assertEqual([len(p.findall("measure")) for p in root.findall("part")], [2, 2])
        self.assertIsNone(warning)

    def test_two_pages_are_joined_per_staff_and_renumbered(self):
        xml, _ = merge([GRAND, GRAND], "satb_2staff", False, "T")
        root = ET.fromstring(xml)
        self.assertEqual([m.get("number") for m in root.find("part").findall("measure")], ["1", "2", "3", "4"])

    def test_wrong_staff_count_is_a_clear_error(self):
        from omr import OmrError
        with self.assertRaises(OmrError):
            merge([GRAND], "satb_4staff", False, "T")  # 2 staves cannot be a multiple of 4

    def test_custom_layout_uses_the_uploaders_staff_count_for_names_and_grouping(self):
        from omr import part_names
        self.assertEqual(part_names("custom", False, 3), ["Staff 1", "Staff 2", "Staff 3"])
        self.assertEqual(part_names("open_score", True, 4), ["Staff 1", "Staff 2", "Piano (right hand)", "Piano (left hand)"])
        self.assertIsNone(part_names("custom", False, None))   # count unknown: every staff stays its own part
        self.assertEqual(part_names("satb_4staff", False, 7), ["Soprano", "Alto", "Tenor", "Bass"])  # fixed layouts ignore it

    def test_custom_layout_with_a_staff_count_names_the_parts_and_rejects_a_wrong_total(self):
        from omr import OmrError
        xml, _ = merge([GRAND], "custom", False, "T", staves_per_system=2)
        self.assertEqual([p.findtext("part-name") for p in ET.fromstring(xml).iter("score-part")], ["Staff 1", "Staff 2"])
        with self.assertRaises(OmrError):
            merge([GRAND], "custom", False, "T", staves_per_system=3)  # 2 staves can't be whole systems of 3

    def test_custom_layout_without_a_count_keeps_each_staff_separate(self):
        xml, _ = merge([GRAND], "custom", False, "T")
        self.assertEqual(len(list(ET.fromstring(xml).iter("score-part"))), 2)

    def test_single_staff_plus_piano_is_one_voice_and_two_piano_staves_even_if_the_piano_switch_is_off(self):
        from omr import part_names
        want = ["Voice", "Piano (right hand)", "Piano (left hand)"]
        self.assertEqual(part_names("single_piano", False), want)
        self.assertEqual(part_names("single_piano", True), want)
        # a page of three staves (voice + grand staff) reads as one system of 3 parts
        import omr
        one_voice = '<score-partwise version="4.0"><part-list><score-part id="P1"/></part-list><part id="P1"><measure number="1"/></part></score-partwise>'
        xml, _ = omr.merge([one_voice, GRAND], "single_piano", False, "T")
        self.assertEqual([p.findtext("part-name") for p in ET.fromstring(xml).iter("score-part")], want)

    def test_label_for_maps_numbered_voices_to_plain_names(self):
        self.assertEqual([label_for(n) for n in ["Tenor 2", "Alto 1", "Soprano", "Treble staff (S/A)"]],
                         ["Tenor", "Alto", "Soprano", "Treble staff (S/A)"])


if __name__ == "__main__":
    unittest.main()
