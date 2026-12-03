"""Tests for the tenor-octave rule in choir_omr.postprocess (no homr needed):
    python -m unittest test_octave_rule -v
Regression case: homr reads the clef again at the start of every system and can get it right on one system and wrong on
the next. The rule must shift only the music under the PLAIN clef, never music homr already read with the 8.
"""
import unittest
import xml.etree.ElementTree as ET

from choir_omr import postprocess as pp


def note(step, octave):
    return (f"<note><pitch><step>{step}</step><octave>{octave}</octave></pitch><duration>4</duration>"
            f"<voice>1</voice><type>whole</type></note>")


def clef(octave_change=None):
    extra = f"<clef-octave-change>{octave_change}</clef-octave-change>" if octave_change is not None else ""
    return f"<attributes><divisions>1</divisions><clef><sign>G</sign><line>2</line>{extra}</clef></attributes>"


def score(measures):
    body = "".join(f'<measure number="{i + 1}">{m}</measure>' for i, m in enumerate(measures))
    return ('<score-partwise><part-list><score-part id="P1"><part-name>x</part-name></score-part></part-list>'
            f'<part id="P1">{body}</part></score-partwise>')


def octaves(xml):
    root = ET.fromstring(xml)
    return [(n.findtext("pitch/step") + n.findtext("pitch/octave")) for n in root.iter("note")]


def clef_changes(xml):
    root = ET.fromstring(xml)
    return [c.findtext("clef-octave-change") for c in root.iter("clef")]


class OctaveRule(unittest.TestCase):
    def test_second_system_already_read_with_the_8_is_not_shifted_twice(self):
        # system 1 (measures 1-2) read plain, system 2 (measures 3-4) read with the 8: the notes of system 2 are already right
        xml = score([clef() + note("C", 5), note("D", 5), clef(-1) + note("C", 4), note("D", 4)])
        out, rep = pp.normalize_octaves_xml(xml, ["Tenor"])
        self.assertEqual(octaves(out), ["C4", "D4", "C4", "D4"])
        self.assertEqual(clef_changes(out), ["-1", "-1"])
        self.assertTrue(rep[0]["mixed"])

    def test_works_for_any_label_when_homr_itself_read_an_8_elsewhere(self):
        xml = score([clef() + note("C", 5), clef(-1) + note("C", 4)])
        out, _ = pp.normalize_octaves_xml(xml, ["Alto"])
        self.assertEqual(octaves(out), ["C4", "C4"])

    def test_plain_high_tenor_staff_is_shifted(self):
        xml = score([clef() + note("C", 5), note("E", 5)])  # median C5/E5 is above the F#4 threshold
        out, _ = pp.normalize_octaves_xml(xml, ["Tenor"])
        self.assertEqual(octaves(out), ["C4", "E4"])
        self.assertEqual(clef_changes(out), ["-1"])

    def test_plain_low_tenor_staff_is_left_alone_and_flagged_for_a_clef_check(self):
        xml = score([clef() + note("A", 3), note("C", 4), note("D", 4), note("E", 4)])  # median in the grey zone
        out, rep = pp.normalize_octaves_xml(xml, ["Tenor"])
        self.assertEqual(out, xml)
        self.assertTrue(rep[0]["needs_clef_check"])

    def test_other_voices_are_never_touched_without_evidence(self):
        xml = score([clef() + note("C", 5), note("E", 5)])
        out, _ = pp.normalize_octaves_xml(xml, ["Soprano"])
        self.assertEqual(out, xml)

    def test_a_staff_fully_read_with_the_8_is_not_shifted(self):
        xml = score([clef(-1) + note("C", 4), note("D", 4)])
        out, _ = pp.normalize_octaves_xml(xml, ["Tenor"])
        self.assertEqual(out, xml)


if __name__ == "__main__":
    unittest.main()
