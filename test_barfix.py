"""Tests for re-reading one bar (choir_omr/barfix.py)."""
import unittest
import xml.etree.ElementTree as ET
from fractions import Fraction

from choir_omr.barfix import agreed_length, deviation, fix_bar, voice_totals, _measures


def note(step, dur, voice="1", chord=False):
    return (f"<note>{'<chord/>' if chord else ''}<pitch><step>{step}</step><octave>4</octave></pitch>"
            f"<duration>{dur}</duration><voice>{voice}</voice></note>")


def measure(n, body, div=None):
    attrs = f"<attributes><divisions>{div}</divisions></attributes>" if div else ""
    return f'<measure number="{n}">{attrs}{body}</measure>'


def score(parts):
    """parts: {id: [measure xml...]}"""
    plist = "".join(f'<score-part id="{p}"><part-name>{p}</part-name></score-part>' for p in parts)
    body = "".join(f'<part id="{p}">{"".join(ms)}</part>' for p, ms in parts.items())
    return f'<score-partwise version="4.0"><part-list>{plist}</part-list>{body}</score-partwise>'


GOOD4 = note("C", 4) + note("D", 4) + note("E", 4) + note("F", 4)       # four quarters at divisions 4
BAD = note("C", 4) + note("D", 4) + note("E", 4)                        # only three quarters


def current():
    return score({
        "P1": [measure(1, GOOD4, 4), measure(2, BAD), measure(3, GOOD4)],
        "P2": [measure(1, GOOD4, 4), measure(2, GOOD4), measure(3, GOOD4)],
    })


class BarFix(unittest.TestCase):
    def test_a_bar_that_adds_up_is_left_alone(self):
        new, msg = fix_bar(current(), [], "P2", 2)
        self.assertIsNone(new)
        self.assertIn("already adds up", msg)

    def test_agreed_length_ignores_one_short_voice(self):
        root = ET.fromstring(current())
        self.assertEqual(agreed_length(root, 1), Fraction(4))

    def test_a_better_reading_replaces_only_that_bar(self):
        other = score({
            "P1": [measure(1, GOOD4, 4), measure(2, GOOD4), measure(3, BAD)],   # bar 2 good here, bar 3 worse
            "P2": [measure(1, GOOD4, 4), measure(2, GOOD4), measure(3, GOOD4)],
        })
        new, msg = fix_bar(current(), [("sharper", other)], "P1", 2)
        self.assertIsNotNone(new, msg)
        root = ET.fromstring(new)
        p1 = root.findall("part")[0].findall("measure")
        self.assertEqual([m.get("number") for m in p1], ["1", "2", "3"])
        self.assertEqual(sum(voice_totals(p1[1], 4).values()), Fraction(4))          # bar 2 now adds up
        self.assertEqual(sum(voice_totals(p1[2], 4).values()), Fraction(4))          # bar 3 untouched (it was good before)
        self.assertIn("now adds up", msg)

    def test_durations_are_rescaled_when_the_new_reading_uses_other_divisions(self):
        good8 = note("C", 8) + note("D", 8) + note("E", 8) + note("F", 8)           # four quarters at divisions 8
        other = score({
            "P1": [measure(1, GOOD4, 8), measure(2, good8), measure(3, GOOD4)],
            "P2": [measure(1, GOOD4, 4), measure(2, GOOD4), measure(3, GOOD4)],
        })
        new, _ = fix_bar(current(), [("x", other)], "P1", 2)
        root = ET.fromstring(new)
        m2 = root.findall("part")[0].findall("measure")[1]
        self.assertEqual([d.text for d in m2.iter("duration")], ["4", "4", "4", "4"])   # back in the old bar's divisions of 4

    def test_a_reading_with_a_different_number_of_bars_is_not_used(self):
        other = score({"P1": [measure(1, GOOD4, 4), measure(2, GOOD4)], "P2": [measure(1, GOOD4, 4), measure(2, GOOD4)]})
        new, msg = fix_bar(current(), [("short", other)], "P1", 2)
        self.assertIsNone(new)
        self.assertIn("lined up", msg)

    def test_no_better_reading_changes_nothing(self):
        new, msg = fix_bar(current(), [("same", current())], "P1", 2)
        self.assertIsNone(new)
        self.assertIn("did no better", msg)

    def test_unknown_bar_or_part(self):
        self.assertIn("no bar 9", fix_bar(current(), [], "P1", 9)[1])
        self.assertIn("isn't in this score", fix_bar(current(), [], "PX", 1)[1])

    def test_attributes_of_the_old_bar_are_kept(self):
        cur = score({"P1": [measure(1, GOOD4, 4), '<measure number="2"><attributes><key><fifths>1</fifths></key></attributes>' + BAD + "</measure>"],
                     "P2": [measure(1, GOOD4, 4), measure(2, GOOD4)]})
        other = score({"P1": [measure(1, GOOD4, 4), measure(2, GOOD4)], "P2": [measure(1, GOOD4, 4), measure(2, GOOD4)]})
        new, _ = fix_bar(cur, [("x", other)], "P1", 2)
        m2 = ET.fromstring(new).findall("part")[0].findall("measure")[1]
        self.assertEqual(m2.find("attributes/key/fifths").text, "1")


class RereadBar(unittest.TestCase):
    """A person tapped a bar that adds up but looks wrong."""
    WRONG = note("C", 4) + note("D", 4) + note("E", 4) + note("G", 4)     # adds up, last note read wrong

    def cur(self):
        return score({"P1": [measure(1, GOOD4, 4), measure(2, self.WRONG), measure(3, GOOD4)],
                      "P2": [measure(1, GOOD4, 4), measure(2, GOOD4), measure(3, GOOD4)]})

    def alt(self, bar2):
        return score({"P1": [measure(1, GOOD4, 4), measure(2, bar2), measure(3, GOOD4)],
                      "P2": [measure(1, GOOD4, 4), measure(2, GOOD4), measure(3, GOOD4)]})

    def pitches(self, xml):
        m2 = ET.fromstring(xml).findall("part")[0].findall("measure")[1]
        return [n.findtext("pitch/step") for n in m2.findall("note")]

    def test_a_bar_that_adds_up_is_replaced_when_more_readings_agree_on_another_version(self):
        from choir_omr.barfix import reread_bar
        new, msg = reread_bar(self.cur(), [("a", self.alt(GOOD4)), ("b", self.alt(GOOD4)), ("c", self.cur())], "P1", 2)
        self.assertIsNotNone(new, msg)
        self.assertEqual(self.pitches(new), ["C", "D", "E", "F"])

    def test_a_tie_keeps_the_current_bar(self):
        from choir_omr.barfix import reread_bar
        new, msg = reread_bar(self.cur(), [("a", self.alt(GOOD4)), ("b", self.cur())], "P1", 2)
        self.assertIsNone(new)
        self.assertIn("same way again", msg)

    def test_a_reading_whose_bar_does_not_add_up_never_wins(self):
        from choir_omr.barfix import reread_bar
        new, _ = reread_bar(self.cur(), [("a", self.alt(BAD)), ("b", self.alt(BAD))], "P1", 2)
        self.assertIsNone(new)

    def test_nothing_else_changes(self):
        from choir_omr.barfix import reread_bar
        new, _ = reread_bar(self.cur(), [("a", self.alt(GOOD4)), ("b", self.alt(GOOD4))], "P1", 2)
        root = ET.fromstring(new)
        self.assertEqual([m.get("number") for m in root.findall("part")[0].findall("measure")], ["1", "2", "3"])
        self.assertEqual(len(root.findall("part")[1].findall("measure")), 3)

    def test_readings_with_a_different_number_of_bars_are_ignored(self):
        from choir_omr.barfix import reread_bar
        short = score({"P1": [measure(1, GOOD4, 4), measure(2, GOOD4)], "P2": [measure(1, GOOD4, 4), measure(2, GOOD4)]})
        new, msg = reread_bar(self.cur(), [("a", short)], "P1", 2)
        self.assertIsNone(new)
        self.assertIn("different number of bars", msg)

    def test_a_bar_that_does_not_add_up_still_goes_through_fix_bar(self):
        from choir_omr.barfix import reread_bar
        new, _ = reread_bar(current(), [("a", self.alt(GOOD4))], "P1", 2)
        self.assertIsNotNone(new)


class RereadSeveralBars(unittest.TestCase):
    """Bars queued together are judged against one set of readings, each change building on the last."""
    WRONG2 = note("C", 4) + note("D", 4) + note("E", 4) + note("G", 4)
    WRONG3 = note("A", 4) + note("A", 4) + note("A", 4) + note("A", 4)

    def three(self, b2, b3):
        return score({"P1": [measure(1, GOOD4, 4), measure(2, b2), measure(3, b3)],
                      "P2": [measure(1, GOOD4, 4), measure(2, GOOD4), measure(3, GOOD4)]})

    def pitches(self, xml, bar):
        m = ET.fromstring(xml).findall("part")[0].findall("measure")[bar - 1]
        return [n.findtext("pitch/step") for n in m.findall("note")]

    def test_two_bars_are_fixed_in_one_go(self):
        from choir_omr.barfix import reread_bars
        cur = self.three(self.WRONG2, self.WRONG3)
        good = self.three(GOOD4, GOOD4)
        new, results = reread_bars(cur, [("a", good), ("b", good), ("c", cur)], [("P1", 2), ("P1", 3)])
        self.assertEqual(self.pitches(new, 2), ["C", "D", "E", "F"])
        self.assertEqual(self.pitches(new, 3), ["C", "D", "E", "F"])
        self.assertEqual([changed for changed, _ in results], [True, True])

    def test_each_bar_gets_its_own_answer(self):
        from choir_omr.barfix import reread_bars
        cur = self.three(self.WRONG2, GOOD4)
        good = self.three(GOOD4, GOOD4)
        new, results = reread_bars(cur, [("a", good), ("b", good)], [("P1", 2), ("P1", 3)])
        self.assertEqual([changed for changed, _ in results], [True, False])  # bar 3 was already fine
        self.assertIn("same way again", results[1][1])
        self.assertIsNotNone(new)

    def test_nothing_changes_when_nothing_is_better(self):
        from choir_omr.barfix import reread_bars
        cur = self.three(self.WRONG2, GOOD4)
        new, results = reread_bars(cur, [("a", cur), ("b", cur)], [("P1", 2)])
        self.assertIsNone(new)
        self.assertFalse(results[0][0])

    def test_every_part_at_once(self):
        from choir_omr.barfix import reread_bars
        cur = self.three(self.WRONG2, GOOD4)
        good = self.three(GOOD4, GOOD4)
        new, results = reread_bars(cur, [("a", good), ("b", good)], [("*", 2)])
        self.assertTrue(results[0][0])
        self.assertIn("1 part", results[0][1])  # only P1 was wrong


class EndOfScanCheck(unittest.TestCase):
    def test_bad_bars_lists_only_the_bars_that_dont_add_up(self):
        from choir_omr.barfix import bad_bars
        self.assertEqual(bad_bars(current()), [("P1", 2)])

    def test_the_time_signature_beats_a_wrong_majority(self):
        # 4/4 bar where three of four voices wrongly add up to 4.5: the meter says 4, so those three are the bad ones
        from choir_omr.barfix import bad_bars
        meter = "<attributes><divisions>2</divisions><time><beats>4</beats><beat-type>4</beat-type></time></attributes>"
        ok = "".join(note("C", 2) for _ in range(4))          # 4 quarters, divisions 2 -> 4.0
        long = "".join(note("C", 2) for _ in range(4)) + note("D", 1)   # 4.5
        xml = score({"S": [f'<measure number="1">{meter}{long}</measure>'], "A": [f'<measure number="1">{meter}{long}</measure>'],
                     "T": [f'<measure number="1">{meter}{long}</measure>'], "B": [f'<measure number="1">{meter}{ok}</measure>']})
        self.assertEqual(sorted(bad_bars(xml)), [("A", 1), ("S", 1), ("T", 1)])


if __name__ == "__main__":
    unittest.main()
