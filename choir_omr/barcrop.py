"""Cut one bar out of a page photo, for reading it again from a tighter crop.

Re-reading the whole page the same way tends to repeat the same mistake. A crop shows the scanner only that bar (and the clef and key
at the start of its system, which it needs to read the pitches), enlarged, with nothing next to it to confuse it.

Steps: `analyze` (cv_staves) finds the staves and systems of the page; `barlines` finds the vertical bar lines of one system;
`bar_image` builds the picture of one bar. Which system a bar is on, and which bar of that system it is, comes from the music file
(`bar_positions`), and the result is only used when the number of bar lines found matches the number of bars the file has there.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET

import cv2
import numpy as np


def _binary(gray: np.ndarray) -> np.ndarray:
    """Ink is 255."""
    _, b = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    return b


def barlines(page: np.ndarray, staves: list[tuple[float, float]], spacing: float, x_range: tuple[int, int] | None = None) -> list[int]:
    """x positions (pixels) of the bar lines of one system. `staves` are the (top, bottom) rows of the system's staves.
    A bar line is a thin vertical dark line that runs the whole height of a staff; it counts when most staves of the system have
    one at (nearly) the same x. Heavy lines (the start of a system, the final bar line) come out as one position each."""
    gray = cv2.cvtColor(page, cv2.COLOR_BGR2GRAY) if page.ndim == 3 else page
    ink = _binary(gray)
    h, w = ink.shape
    x0, x1 = x_range if x_range else (0, w)
    per_staff: list[np.ndarray] = []
    for top, bot in staves:
        t, b = int(top), int(bot)
        band = ink[max(0, t - 1): b + 2, x0:x1]
        if band.size == 0:
            continue
        # the staff lines are horizontal ink too, so a column counts only when ink also shows between the lines (a line in a space)
        # and covers nearly the whole height of the staff
        cover = band.mean(axis=0) / 255.0
        per_staff.append(cover >= 0.93)
    if not per_staff:
        return []
    votes = np.sum(per_staff, axis=0)
    need = max(1, int(np.ceil(0.6 * len(per_staff))))
    cols = np.where(votes >= need)[0]
    if len(cols) == 0:
        return []
    # one position per group of neighbouring columns (a line is a few pixels thick; a double bar line is two groups close together)
    groups: list[list[int]] = [[int(cols[0])]]
    for c in cols[1:]:
        if c - groups[-1][-1] <= max(2, int(spacing * 0.25)):
            groups[-1].append(int(c))
        else:
            groups.append([int(c)])
    xs = [x0 + int(round(float(np.mean(g)))) for g in groups]
    # a double bar line or a heavy line next to a thin one is one bar line
    merged: list[int] = []
    for x in xs:
        if merged and x - merged[-1] < spacing * 1.2:
            merged[-1] = (merged[-1] + x) // 2
        else:
            merged.append(x)
    return merged


def bar_image(page: np.ndarray, staves: list[tuple[float, float]], spacing: float, left: int, right: int,
              start_x: int, fifths: int = 0, scale: float = 2.0, pad_staves: float = 3.0, show_time: bool = True) -> np.ndarray:
    """A picture of one bar: the clef and key at the start of the system (from `start_x`), then the bar between the bar lines at
    `left` and `right`, enlarged `scale` times. `staves` are the system's staves, `pad_staves` the room above and below it, in staff gaps."""
    h, w = page.shape[:2]
    y0 = int(max(0, staves[0][0] - pad_staves * spacing))
    y1 = int(min(h, staves[-1][1] + pad_staves * spacing))
    head_w = int((5.6 + 1.3 * abs(fifths) + (3.0 if show_time else 0.0)) * spacing)  # clef, key signature, time signature; stops before the first note
    head_x1 = min(w, start_x + head_w)
    margin = int(0.4 * spacing)
    bar = page[y0:y1, max(0, left - margin):min(w, right + margin)]
    head = page[y0:y1, max(0, start_x):head_x1]
    gap = np.full((y1 - y0, int(1.5 * spacing), 3), 255, np.uint8) if page.ndim == 3 else np.full((y1 - y0, int(1.5 * spacing)), 255, np.uint8)
    # the bar line that starts the bar is cut off with the margin, so draw the pieces side by side with room between them
    pic = np.concatenate([head, gap, bar], axis=1) if left > start_x + head_w else page[y0:y1, max(0, start_x):min(w, right + margin)]
    pad = int(2 * spacing)
    pic = cv2.copyMakeBorder(pic, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(255, 255, 255) if page.ndim == 3 else 255)
    return cv2.resize(pic, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)


def bar_positions(xml_text: str, part_id: str | None = None) -> list[tuple[int, int, str]]:
    """For every bar of the music file, (system number, place in that system, bar number as written), counting systems from 0.
    A new system starts at a bar marked <print new-system="yes"> (the first bar always starts one)."""
    root = ET.fromstring(xml_text)
    part = next((p for p in root.findall("part") if part_id is None or p.get("id") == part_id), None)
    if part is None:
        return []
    out: list[tuple[int, int, str]] = []
    system = -1
    place = 0
    for i, m in enumerate(part.findall("measure")):
        pr = m.find("print")
        if i == 0 or (pr is not None and pr.get("new-system") == "yes"):
            system += 1
            place = 0
        out.append((system, place, m.get("number") or str(i + 1)))
        place += 1
    return out


def bars_per_system(positions: list[tuple[int, int, str]]) -> list[int]:
    n: dict[int, int] = {}
    for s, _, _ in positions:
        n[s] = n.get(s, 0) + 1
    return [n[k] for k in sorted(n)]
