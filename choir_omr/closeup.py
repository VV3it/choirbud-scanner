"""Close-up readings of one bar, for "Read it again".

Reading the whole page again the same way tends to repeat the same mistake. Here the scanner is shown only the bar (with the clef and
key of its system, enlarged), which it reads more carefully. Each close-up reading is turned into a copy of the whole score in which
only that bar is different, so the ordinary re-read vote (barfix.reread_bar) can use it like any other reading.

If the bar cannot be found on the page with confidence (a different number of systems or bar lines than the music file has, a photo
that is not upright, a different number of staves) no close-up is made and the ordinary readings are used alone.
"""
from __future__ import annotations

import copy
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path
from typing import Callable

import cv2

from . import cv_staves
from .barcrop import bar_image, bar_positions, bars_per_system, barlines
from .barfix import _measures, _scaled

# Each close-up is made at its own enlargement, so the readings can differ from each other.
CLOSEUP_SCALES = [1.5, 2.2]


def locate(current_xml: str, pages: list, bar_number: int):
    """Where the bar is on the photos. `pages` are the page images (numpy arrays, upright). Returns
    (page image, the page's analysis, staves of the system, bar line x positions, place of the bar in its system, key fifths,
    whether this is the first system of the piece) or (None, reason)."""
    root = ET.fromstring(current_xml)
    parts = root.findall("part")
    if not parts:
        return None, "no parts"
    pos = bar_positions(current_xml)
    found = next((p for p in pos if p[2] == str(bar_number)), None)
    if found is None:
        return None, "bar not in the file"
    sys_g, place, _ = found
    per_system = bars_per_system(pos)
    analyses = [cv_staves.analyze(p) for p in pages]
    counts = [len(a["systems"]) for a in analyses]
    if sum(counts) != len(per_system):
        return None, f"the photos show {sum(counts)} systems and the music has {len(per_system)}"
    left = sys_g
    for pi, a in enumerate(analyses):
        if left < counts[pi]:
            grp = a["systems"][left]
            if len(grp) != len(parts):
                return None, f"the system has {len(grp)} staves and the music has {len(parts)} parts"
            staves = [a["staves"][i] for i in grp]
            xs = barlines(a["page"], staves, a["spacing"])
            if len(xs) != per_system[sys_g] + 1:
                return None, f"{len(xs) - 1} bars seen on the photo and {per_system[sys_g]} in the music"
            fifths = 0
            for i, m in enumerate(parts[0].findall("measure")):
                if i > pos.index(found):
                    break
                k = m.find("attributes/key/fifths")
                if k is not None and (k.text or "").lstrip("-").isdigit():
                    fifths = int(k.text)
            return (a, staves, xs, place, fifths, sys_g == 0), None
        left -= counts[pi]
    return None, "bar not found on the photos"


def _with_bar_from(current_xml: str, crop_xml: str, bar_number: int, label: str):
    """A copy of the whole score in which only this bar (in every part) comes from the close-up reading, or None."""
    root = ET.fromstring(current_xml)
    got = ET.fromstring(crop_xml)
    parts, gparts = root.findall("part"), got.findall("part")
    if len(parts) != len(gparts):
        return None
    for part, gpart in zip(parts, gparts):
        here = next(((i, m, d) for i, m, d in _measures(part) if m.get("number") == str(bar_number)), None)
        gm = gpart.findall("measure")
        if here is None or not gm:
            return None
        _, measure, div = here
        new = copy.deepcopy(gm[-1])  # the first measure of a close-up is the clef and key, the last is the bar
        gdiv = next((d for _, _, d in _measures(gpart)), 1)
        if not _scaled(new, Fraction(div, gdiv)):
            return None
        for el in list(new):
            if el.tag in ("attributes", "print"):
                new.remove(el)
        for el in reversed([e for e in measure if e.tag in ("attributes", "print")]):
            new.insert(0, copy.deepcopy(el))
        for k, v in measure.attrib.items():
            new.set(k, v)
        at = list(part).index(measure)
        part.remove(measure)
        part.insert(at, new)
    return label, '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode")


def closeup_readings(current_xml: str, page_files: list[Path], bar_number: int, read_fn: Callable[[Path], str], work: Path,
                     log=print) -> list[tuple[str, str]]:
    """Close-up readings of one bar, each as a whole-score reading (see above). Empty when the bar can't be found with confidence."""
    pages = []
    for f in page_files:
        im = cv2.imread(str(f))
        if im is None:
            log(f"  close-up of bar {bar_number}: a photo could not be opened")
            return []
        pages.append(im)
    try:
        hit, why = locate(current_xml, pages, bar_number)
    except Exception as e:  # noqa: BLE001 - never let the close-up stop the ordinary re-read
        log(f"  close-up of bar {bar_number} skipped: {e}")
        return []
    if hit is None:
        log(f"  close-up of bar {bar_number} skipped: {why}")
        return []
    a, staves, xs, place, fifths, first = hit
    out: list[tuple[str, str]] = []
    for n, scale in enumerate(CLOSEUP_SCALES, 1):
        pic = bar_image(a["page"], staves, a["spacing"], xs[place], xs[place + 1], xs[0], fifths=fifths, scale=scale, show_time=first)
        f = work / f"closeup-{bar_number}-{n}.png"
        cv2.imwrite(str(f), pic)
        try:
            text = read_fn(f)
            made = _with_bar_from(current_xml, text, bar_number, f"a close-up of the bar ({scale:g}x)")
        except Exception as e:  # noqa: BLE001 - one bad close-up must not stop the others
            log(f"  close-up {n} of bar {bar_number} failed: {e}")
            continue
        if made:
            out.append(made)
    return out
