"""Tests for writing the printed accidental signs homr leaves out (no homr needed):
    python -m unittest test_accidentals -v
homr writes each note's pitch (<alter>) but never <accidental>, and the score viewer only draws a sign when that element exists.
"""
import unittest
import xml.etree.ElementTree as ET

from choir_omr import postprocess as pp


def n(step, alter, octave, extra=""):
    a = f"<alter>{alter}</alter>" if alter else ""
    return (f"<note><pitch><step>{step}</step>{a}<octave>{octave}</octave></pitch><duration>1</duration>{extra}"
            f"<type>quarter</type><voice>1</voice></note>")


def score(fifths, measures, staves=1):
    body = ""
    for i, m in enumerate(measures):
        attrs = f"<attributes><divisions>1</divisions><key><fifths>{fifths}</fifths></key></attributes>" if i == 0 else ""
        body += f'<measure number="{i + 1}">{attrs}{"".join(m)}</measure>'
    return ('<score-partwise><part-list><score-part id="P1"><part-name>x</part-name></score-part></part-list>'
            f'<part id="P1">{body}</part></score-partwise>')


def signs(xml):
    out, count = pp.add_accidentals_xml(xml)
    return [[a.text for a in m.findall("note/accidental")] for m in ET.fromstring(out).iter("measure")], count


class Accidentals(unittest.TestCase):
    def test_key_signature_notes_get_no_sign_but_a_cancelling_natural_does(self):
        # G major: F# is in the key (no sign); F natural needs a natural; the second F natural in the measure needs none
        got, count = signs(score(1, [[n("F", 1, 4), n("F", 0, 4), n("F", 0, 4)], [n("F", 1, 4)]]))
        self.assertEqual(got, [["natural"], []])
        self.assertEqual(count, 1)

    def test_a_sign_is_repeated_once_per_measure_and_per_octave(self):
        got, _ = signs(score(0, [[n("C", 1, 4), n("C", 1, 4), n("C", 1, 5)], [n("C", 1, 4), n("C", 0, 4)]]))
        self.assertEqual(got, [["sharp", "sharp"], ["sharp", "natural"]])

    def test_flat_keys(self):
        got, _ = signs(score(-1, [[n("B", -1, 4), n("B", 0, 4), n("E", -1, 4)]]))
        self.assertEqual(got, [["natural", "flat"]])

    def test_double_accidentals(self):
        got, _ = signs(score(0, [[n("F", 2, 4), n("B", -2, 4)]]))
        self.assertEqual(got, [["double-sharp", "flat-flat"]])

    def test_a_note_tied_from_the_previous_one_does_not_repeat_the_sign(self):
        got, _ = signs(score(0, [[n("C", 1, 4, '<tie type="start"/>')], [n("C", 1, 4, '<tie type="stop"/>')]]))
        self.assertEqual(got, [["sharp"], []])

    def test_running_it_twice_changes_nothing_more(self):
        once, c1 = pp.add_accidentals_xml(score(0, [[n("C", 1, 4), n("D", -1, 4)]]))
        twice, c2 = pp.add_accidentals_xml(once)
        self.assertEqual((c1, c2), (2, 0))
        self.assertEqual(once, twice)

    def test_nothing_to_add_returns_the_text_untouched(self):
        xml = score(1, [[n("F", 1, 4), n("G", 0, 4)]])
        out, count = pp.add_accidentals_xml(xml)
        self.assertEqual((out, count), (xml, 0))

    def test_the_sign_goes_after_the_note_type_so_the_file_stays_valid_in_order(self):
        out, _ = pp.add_accidentals_xml(score(0, [[n("C", 1, 4)]]))
        tags = [c.tag for c in ET.fromstring(out).find(".//note")]
        self.assertLess(tags.index("type"), tags.index("accidental"))

    def test_signs_apply_per_staff_so_a_sharp_in_the_right_hand_does_not_touch_the_left(self):
        two = ('<score-partwise><part-list><score-part id="P1"><part-name>x</part-name></score-part></part-list><part id="P1"><measure number="1">'
               '<attributes><divisions>1</divisions><key><fifths>0</fifths></key><staves>2</staves></attributes>'
               '<note><pitch><step>C</step><alter>1</alter><octave>4</octave></pitch><duration>1</duration><type>quarter</type><voice>1</voice><staff>1</staff></note>'
               '<note><pitch><step>C</step><alter>1</alter><octave>4</octave></pitch><duration>1</duration><type>quarter</type><voice>2</voice><staff>2</staff></note>'
               '</measure></part></score-partwise>')
        got, count = signs(two)
        self.assertEqual((got, count), ([["sharp", "sharp"]], 2))


if __name__ == "__main__":
    unittest.main()
