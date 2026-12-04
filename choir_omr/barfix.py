"""Re-reading one bar.

The scanner sometimes misreads a single bar (a dot missed, a rest read as a note), so that the voices in it no longer add up to
the length the other parts agree on. `fix_bar` takes the score as it stands plus several fresh readings of the same pages and
swaps in the best reading of just that one bar. Nothing else in the score changes.

A reading is only used when it lines up with the current score (same parts, same number of bars), because bars are matched by
position. A reading is only taken when its bar is closer to the agreed length than what the score has now.
"""
from __future__ import annotations

import copy
import xml.etree.ElementTree as ET
from fractions import Fraction

TOLERANCE = Fraction(1, 50)  # a quarter note is 1; two hundredths of a beat is rounding, not a misread


def _measures(part: ET.Element):
    """Yields (index, measure, divisions in force for that measure)."""
    div = 1
    for i, m in enumerate(part.findall("measure")):
        for a in m.findall("attributes"):
            d = a.findtext("divisions")
            if d and int(d) > 0:
                div = int(d)
        yield i, m, div


def voice_totals(measure: ET.Element, div: int) -> dict[str, Fraction]:
    """How long each voice runs in this bar, in quarter notes."""
    pos = Fraction(0)
    ends: dict[str, Fraction] = {}
    for el in measure:
        if el.tag == "note":
            if el.find("chord") is not None:
                continue
            pos += Fraction(int(el.findtext("duration") or 0), div)
            v = el.findtext("voice") or "1"
            ends[v] = max(ends.get(v, Fraction(0)), pos)
        elif el.tag == "backup":
            pos = max(Fraction(0), pos - Fraction(int(el.findtext("duration") or 0), div))
        elif el.tag == "forward":
            pos += Fraction(int(el.findtext("duration") or 0), div)
            v = el.findtext("voice") or "1"
            ends[v] = max(ends.get(v, Fraction(0)), pos)
    return {v: e for v, e in ends.items() if e > 0}


def beats_in_force(root: ET.Element, index: int) -> Fraction | None:
    """The bar length (in quarter notes) the time signature gives bar `index`, or None when the score doesn't say."""
    found: Fraction | None = None
    for part in root.findall("part"):
        for i, m in enumerate(part.findall("measure")):
            if i > index:
                break
            for a in m.findall("attributes"):
                t = a.find("time")
                if t is None:
                    continue
                try:
                    beats = int(t.findtext("beats") or 0)
                    unit = int(t.findtext("beat-type") or 4)
                except ValueError:
                    continue
                if beats > 0 and unit > 0:
                    found = Fraction(beats * 4, unit)
        if found is not None:
            return found
    return found


def agreed_length(root: ET.Element, index: int) -> Fraction | None:
    """The length bar `index` should have. The time signature wins when at least a quarter of the voices match it (this
    is what keeps a bar where half the voices are wrong from being "agreed" at the wrong length). Otherwise the length
    most voices give it; when two are equally common the longer one wins (that is how a pickup or last bar comes out)."""
    totals: list[Fraction] = []
    for part in root.findall("part"):
        for i, m, div in _measures(part):
            if i == index:
                totals.extend(voice_totals(m, div).values())
    if not totals:
        return None
    meter = beats_in_force(root, index)
    if meter is not None and sum(1 for t in totals if abs(t - meter) <= TOLERANCE) * 4 >= len(totals):
        return meter
    counts: dict[Fraction, int] = {}
    for t in totals:
        key = next((k for k in counts if abs(k - t) <= TOLERANCE), t)
        counts[key] = counts.get(key, 0) + 1
    return max(counts, key=lambda k: (counts[k], k))


def bad_bars(xml_text: str) -> list[tuple[str, int]]:
    """Every (part id, bar number) where a voice doesn't add up to the length the bar should have."""
    root = ET.fromstring(xml_text)
    out: list[tuple[str, int]] = []
    lengths: dict[int, Fraction | None] = {}
    for part in root.findall("part"):
        for i, m, div in _measures(part):
            if i not in lengths:
                lengths[i] = agreed_length(root, i)
            want = lengths[i]
            if want is not None and deviation(m, div, want) > TOLERANCE:
                try:
                    out.append((part.get("id") or "", int(m.get("number") or i + 1)))
                except ValueError:
                    out.append((part.get("id") or "", i + 1))
    return out

def deviation(measure: ET.Element, div: int, expected: Fraction) -> Fraction:
    """How far this bar's voices are from the agreed length, summed. Zero means every voice adds up."""
    totals = voice_totals(measure, div)
    if not totals:
        return Fraction(0)
    return sum((abs(t - expected) for t in totals.values()), Fraction(0))


def _scaled(measure: ET.Element, factor: Fraction) -> bool:
    """Multiplies every duration by `factor`. Returns False (changing nothing) if that would give a fraction of a division."""
    new: list[tuple[ET.Element, int]] = []
    for d in measure.iter("duration"):
        v = Fraction(int(d.text or 0)) * factor
        if v.denominator != 1:
            return False
        new.append((d, int(v)))
    for d, v in new:
        d.text = str(v)
    return True


def _part_of(root: ET.Element, part_id: str) -> ET.Element | None:
    for p in root.findall("part"):
        if p.get("id") == part_id:
            return p
    return None


def _lines_up(current: ET.Element, other: ET.Element) -> bool:
    a, b = current.findall("part"), other.findall("part")
    if len(a) != len(b):
        return False
    return all(len(x.findall("measure")) == len(y.findall("measure")) for x, y in zip(a, b))


def fix_bar(current_xml: str, readings: list[tuple[str, str]], part_id: str, bar_number: int) -> tuple[str | None, str]:
    """`readings` is a list of (label, MusicXML) from re-reading the whole pages. Returns (new MusicXML or None, a message)."""
    root = ET.fromstring(current_xml)
    part = _part_of(root, part_id)
    if part is None:
        return None, "That part isn't in this score any more."
    here = next(((i, m, d) for i, m, d in _measures(part) if m.get("number") == str(bar_number)), None)
    if here is None:
        return None, f"There is no bar {bar_number} in that part."
    index, measure, div = here
    expected = agreed_length(root, index)
    if expected is None:
        return None, f"Bar {bar_number} has nothing in it to compare."
    now = deviation(measure, div, expected)
    if now <= TOLERANCE:
        return None, f"Bar {bar_number} already adds up, so it was left as it is."

    part_pos = [p.get("id") for p in root.findall("part")].index(part_id)
    best: tuple[Fraction, str, ET.Element] | None = None
    usable = 0
    for label, text in readings:
        try:
            other = ET.fromstring(text)
        except ET.ParseError:
            continue
        if not _lines_up(root, other):
            continue
        usable += 1
        o_part = other.findall("part")[part_pos]
        cand = next(((m, d) for i, m, d in _measures(o_part) if i == index), None)
        if cand is None:
            continue
        o_measure, o_div = cand
        dev = deviation(o_measure, o_div, expected)
        if dev < now - TOLERANCE and (best is None or dev < best[0]):
            trial = copy.deepcopy(o_measure)
            if _scaled(trial, Fraction(div, o_div)):
                best = (dev, label, trial)
    if best is None:
        if usable == 0:
            return None, (f"Bar {bar_number} couldn't be improved: none of the new readings lined up with the score "
                          f"(they found a different number of bars).")
        return None, f"Bar {bar_number} couldn't be improved: {usable} new reading{'s' if usable != 1 else ''} did no better."

    dev, label, new = best
    return _swap_in(root, part, measure, new, bar_number, label, dev <= TOLERANCE)


def _signature(measure: ET.Element, div: int) -> tuple:
    """What a bar says musically: every note or rest with its pitch, length (in quarters) and voice. Two readings with the same
    signature are the same music."""
    out = []
    for n in measure.findall("note"):
        p = n.find("pitch")
        pitch = None if p is None else (p.findtext("step"), p.findtext("alter") or "0", p.findtext("octave"))
        out.append((pitch, n.find("chord") is not None, Fraction(int(n.findtext("duration") or 0), div), n.findtext("voice") or "1"))
    return tuple(out)


def _swap_in(root: ET.Element, part: ET.Element, measure: ET.Element, new: ET.Element, bar_number: int, label: str, fully: bool):
    """Puts `new` where `measure` is, keeping what the old bar carried besides its music. Returns (MusicXML, message)."""
    # Keep what the old bar carried besides its music (clef, key, time, new-system marks); take only the music from the new one.
    for el in list(new):
        if el.tag in ("attributes", "print"):
            new.remove(el)
    for el in reversed([e for e in measure if e.tag in ("attributes", "print")]):
        new.insert(0, copy.deepcopy(el))
    for k, v in measure.attrib.items():
        new.set(k, v)
    pos = list(part).index(measure)
    part.remove(measure)
    part.insert(pos, new)
    out = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")
    return out, (f"Bar {bar_number} was re-read ({label}) and now adds up." if fully
                 else f"Bar {bar_number} was re-read ({label}) and is closer, but still not exact.")


def reread_bar(current_xml: str, readings: list[tuple[str, str]], part_id: str, bar_number: int) -> tuple[str | None, str]:
    """A person asked for this bar to be read again, so it is looked at even when it already adds up.
    A bar that does not add up goes through `fix_bar`. Otherwise the fresh readings are compared with what the score has:
    only readings whose bar also adds up count, and the bar is replaced only when more readings agree on one different version
    than agree with the current one (a tie keeps the current bar). Returns (new MusicXML or None, a message for the singer)."""
    root = ET.fromstring(current_xml)
    part = _part_of(root, part_id)
    if part is None:
        return None, "That part isn't in this score any more."
    here = next(((i, m, d) for i, m, d in _measures(part) if m.get("number") == str(bar_number)), None)
    if here is None:
        return None, f"There is no bar {bar_number} in that part."
    index, measure, div = here
    expected = agreed_length(root, index)
    if expected is None:
        return None, f"Bar {bar_number} is empty, so there was nothing to compare."
    if deviation(measure, div, expected) > TOLERANCE:
        return fix_bar(current_xml, readings, part_id, bar_number)

    part_pos = [p.get("id") for p in root.findall("part")].index(part_id)
    mine = _signature(measure, div)
    same = 0
    votes: dict[tuple, list] = {}  # signature -> [count, bar, label]
    usable = 0
    for label, text in readings:
        try:
            other = ET.fromstring(text)
        except ET.ParseError:
            continue
        if not _lines_up(root, other):
            continue
        cand = next(((m, d) for i, m, d in _measures(other.findall("part")[part_pos]) if i == index), None)
        if cand is None:
            continue
        usable += 1
        o_measure, o_div = cand
        if deviation(o_measure, o_div, expected) > TOLERANCE:
            continue  # never swap in a bar that does not add up
        sig = _signature(o_measure, o_div)
        if sig == mine:
            same += 1
            continue
        trial = copy.deepcopy(o_measure)
        if not _scaled(trial, Fraction(div, o_div)):
            continue
        entry = votes.setdefault(sig, [0, trial, label])
        entry[0] += 1
    if usable == 0:
        return None, f"Bar {bar_number} could not be checked again: the new readings found a different number of bars."
    if not votes or max(v[0] for v in votes.values()) <= same:
        return None, f"The scanner read bar {bar_number} the same way again, so it was left as it is."
    count, new, label = max(votes.values(), key=lambda v: v[0])
    out, _ = _swap_in(root, part, measure, new, bar_number, label, True)
    return out, f"Bar {bar_number} was changed: {count} of {usable} new readings agreed on a different version."


def reread_bars(current_xml: str, readings: list[tuple[str, str]], requests: list[tuple[str, int]],
                closeups: dict[int, list[tuple[str, str]]] | None = None) -> tuple[str | None, list[tuple[bool, str]]]:
    """Several bars asked for at once, all judged against the same fresh readings (the pages are only read once for the lot).
    `requests` holds (part id, bar number); part id '*' means that bar in every part. Each change builds on the one before.
    `closeups` holds, for some bar numbers, readings made from a close-up of just that bar; when a bar has at least two of them they
    are judged instead of the whole-page readings (a close-up shows the scanner less to get confused by).
    Returns (the new MusicXML, or None when nothing changed; one (changed, message for the singer) per request, in order)."""
    xml_now = current_xml
    results: list[tuple[bool, str]] = []
    changed_any = False
    for part, bar in requests:
        ids = [p.get("id") for p in ET.fromstring(xml_now).findall("part")] if part == "*" else [part]
        changed_parts = 0
        last_msg = ""
        near = (closeups or {}).get(bar) or []
        use = near if len(near) >= 2 else readings
        for pid in ids:
            changed, last_msg = reread_bar(xml_now, use, pid, bar)
            if changed:
                xml_now = changed
                changed_parts += 1
        if changed_parts:
            changed_any = True
            results.append((True, f"Bar {bar} was changed in {changed_parts} part{'s' if changed_parts != 1 else ''} after reading the page again."))
        elif len(ids) == 1 and last_msg:
            results.append((False, last_msg))  # one part: say exactly why nothing changed
        else:
            results.append((False, f"The scanner read bar {bar} the same way again, so it was left as it is."))
    return (xml_now if changed_any else None), results
