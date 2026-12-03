"""Split MusicXML parts that hold several staves into one part per printed staff.

The pinned homr writes a grand staff (for example SATB on two staves) as ONE <part> with <staves>2</staves>, with each
note tagged <staff>1</staff> or <staff>2</staff>, and it sometimes does the same to two adjacent staves on other layouts.
The app wants one part per staff, so each staff can be named, shown and muted by itself.

Splitting must not change the music. Each note keeps its start time inside the measure: that is rebuilt from the file's own
<backup>/<forward> elements, so the new <backup>s between voices are computed, not copied. `note_events` lists every note
with its start time so a test can prove the notes before and after are identical.
"""
import copy
import xml.etree.ElementTree as ET
from typing import Iterator


def _int(el: ET.Element | None, default: int = 0) -> int:
    return int(el.text) if el is not None and el.text else default


def staff_count(part: ET.Element) -> int:
    return max(1, int(part.findtext(".//staves") or 1))


def _pitch_text(note: ET.Element) -> str:
    if note.find("rest") is not None:
        return "rest"
    p = note.find("pitch")
    if p is None:
        return "unpitched"
    return f"{p.findtext('step')}{p.findtext('alter') or ''}{p.findtext('octave')}"


def note_events(part: ET.Element) -> Iterator[dict]:
    """Every note of a part with its measure number, staff, voice and start time (in the file's own divisions).
    A chord note starts where the note before it did; <backup> and <forward> move the clock."""
    for m in part.findall("measure"):
        cursor = 0
        last_start = 0
        for child in m:
            if child.tag == "note":
                chord = child.find("chord") is not None
                if chord:
                    start = last_start
                else:
                    start = cursor
                    last_start = start
                    cursor += _int(child.find("duration"))
                yield {
                    "measure": m.get("number"), "staff": int(child.findtext("staff") or 1),
                    "voice": child.findtext("voice") or "1", "start": start,
                    "dur": _int(child.find("duration")), "pitch": _pitch_text(child), "chord": chord,
                }
            elif child.tag == "backup":
                cursor -= _int(child.find("duration"))
            elif child.tag == "forward":
                cursor += _int(child.find("duration"))


def _clean_attributes(attr: ET.Element, staff: int) -> ET.Element | None:
    """A copy of an <attributes> block holding only what belongs to one staff (its own clef, no <staves>)."""
    a = copy.deepcopy(attr)
    for st in a.findall("staves"):
        a.remove(st)
    for tag in ("clef", "staff-details"):
        for el in a.findall(tag):
            num = el.get("number")
            if (num is None and staff != 1) or (num is not None and int(num) != staff):
                a.remove(el)
            else:
                el.attrib.pop("number", None)
    return a if len(a) else None


def _split_part(part: ET.Element, staff: int) -> ET.Element:
    new = ET.Element("part", {"id": f"{part.get('id', 'P')}-staff{staff}"})
    for m in part.findall("measure"):
        nm = ET.SubElement(new, "measure", dict(m.attrib))
        # Group this staff's notes by voice, with their start times.
        voices: dict[str, list[tuple[int, int, bool, ET.Element]]] = {}
        cursor = 0
        last_start = 0
        trailing: list[ET.Element] = []
        for child in m:
            tag = child.tag
            if tag == "attributes":
                cleaned = _clean_attributes(child, staff)
                if cleaned is not None:
                    nm.append(cleaned)
            elif tag == "note":
                chord = child.find("chord") is not None
                dur = _int(child.find("duration"))
                if chord:
                    start = last_start
                else:
                    start = cursor
                    last_start = start
                    cursor += dur
                if int(child.findtext("staff") or 1) == staff:
                    voices.setdefault(child.findtext("voice") or "1", []).append((start, dur, chord, child))
            elif tag == "backup":
                cursor -= _int(child.find("duration"))
            elif tag == "forward":
                cursor += _int(child.find("duration"))
            elif tag == "direction":
                if int(child.findtext("staff") or staff) == staff:
                    d = copy.deepcopy(child)
                    for st in d.findall("staff"):
                        d.remove(st)
                    nm.append(d)
            elif tag == "barline":
                trailing.append(copy.deepcopy(child))  # barlines close the measure, so they go after the notes

        first_voice = True
        for notes in voices.values():
            if not first_voice:
                nm.append(_duration_el("backup", end))  # rewind to the start of the measure for the next voice
            end = 0
            for start, dur, chord, el in notes:
                if not chord and start > end:
                    nm.append(_duration_el("forward", start - end))  # a gap where homr wrote no rest
                    end = start
                n = copy.deepcopy(el)
                for st in n.findall("staff"):
                    n.remove(st)  # a one-staff part doesn't number its staff
                nm.append(n)
                if not chord:
                    end += dur
            first_voice = False
        for t in trailing:
            nm.append(t)
    return new


def _duration_el(tag: str, duration: int) -> ET.Element:
    el = ET.Element(tag)
    ET.SubElement(el, "duration").text = str(duration)
    return el


def explode_multistaff(root: ET.Element) -> int:
    """In place: replace every part that has several staves with one part per staff, keeping the parts' order.
    Returns how many parts were split."""
    split = 0
    for part in list(root.findall("part")):
        n = staff_count(part)
        if n <= 1:
            continue
        idx = list(root).index(part)
        root.remove(part)
        for s in range(1, n + 1):
            root.insert(idx + s - 1, _split_part(part, s))
        split += 1
    return split
