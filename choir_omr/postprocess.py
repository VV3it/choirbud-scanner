"""Post-processing for homr output. Meant to move unchanged into the app's worker.

normalize_octaves_xml(xml_text, labels):
  homr reads a treble clef with an 8 below (tenor style) as a plain treble clef, so those staves come out one octave
  too high. A staff is shifted down one octave only if ALL of these hold:
    - the user labeled it Tenor,
    - its clef is a plain G clef (no octave transposition),
    - its median pitch as read is >= MIN_MEDIAN_MIDI (66, F#4). A tenor correctly read in plain treble sits lower
      (in the test set, <= 64), while missed-8vb staves read high (>= 66).
  Then its notes drop 12 semitones and the clef gets <clef-octave-change>-1</clef-octave-change>.
  Other labels are never touched. The XML is edited directly (not re-exported through music21, which was measured
  to lose accuracy on shared-staff scores).
"""
import re
import statistics
import xml.etree.ElementTree as ET

TENOR_NAMES = {"tenor", "t", "ten", "tenore"}
ALTO_NAMES = {"alto", "a", "alt", "contralto"}
MIN_MEDIAN_MIDI = 66
_STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def is_tenor(label):
    return str(label).strip().lower() in TENOR_NAMES


def _midi(pitch_el):
    step = pitch_el.findtext("step")
    octv = int(pitch_el.findtext("octave"))
    alter = float(pitch_el.findtext("alter") or 0)
    return int((octv + 1) * 12 + _STEP[step] + alter)


def _voice_sums(measure):
    """{(voice, staff): total duration} for one measure, in the file's own divisions. Chord notes add no time."""
    sums = {}
    for n in measure.findall("note"):
        if n.find("chord") is not None:
            continue
        key = (n.findtext("voice"), n.findtext("staff"))
        sums[key] = sums.get(key, 0) + int(n.findtext("duration") or 0)
    return sums


def repair_rhythm_xml(xml_text, min_support=0.5, fix_sixteenths=False):
    """Two rhythm repairs, judged against the page's dominant BAR length. Bar length of a measure = its longest voice
    (homr writes a voice only where it has notes, so shorter voices are normal). First and last measures are excluded
    because they can be partial.
      1. 16th -> 8th: homr often reads an eighth as a sixteenth in beamed runs. If a measure's longest voice is short by
         exactly (its number of 16ths) x (the gain from turning one into an eighth), convert them all. Ambiguous
         shortfalls are left alone.
      2. Time signature: if the written time signature disagrees with a clear dominant bar length of 2, 3 or 4
         quarter notes, correct it.
    Returns (new_xml_text, report). Text is returned untouched if nothing changed."""
    from collections import Counter
    root = ET.fromstring(xml_text)
    report = {"sixteenths_fixed": 0, "voice_measures_fixed": 0, "sixteenth_candidates": 0, "time_signature": None}
    div_el = root.find(".//divisions")
    if div_el is None:
        return xml_text, report
    div = int(div_el.text)
    lengths = []
    for part in root.findall("part"):
        ms = part.findall("measure")
        for m in ms[1:-1]:
            vs = _voice_sums(m)
            if vs:
                lengths.append(max(vs.values()))
    if not lengths:
        return xml_text, report
    value, count = Counter(lengths).most_common(1)[0]
    support = count / len(lengths)
    if support < min_support:
        return xml_text, report
    gain = div // 4  # turning one 16th (div/4) into an eighth (div/2) adds div/4
    changed = False
    for part in root.findall("part"):
        ms = part.findall("measure")
        for m in ms[1:-1]:
            vs = _voice_sums(m)
            if not vs or gain <= 0:
                continue
            longest = max(vs.values())
            if longest >= value:
                continue
            short = value - longest
            for key, total in vs.items():
                if total != longest:
                    continue
                notes = [n for n in m.findall("note") if (n.findtext("voice"), n.findtext("staff")) == key
                         and n.find("chord") is None and n.findtext("type") == "16th"]
                if notes and short == len(notes) * gain:
                    # Measured on the test set: applying this automatically fixed 2 pages and broke 1 (net ~0), because
                    # sometimes homr's sixteenths are right. So by default it only FLAGS the measure for the user to confirm.
                    report["sixteenth_candidates"] += len(notes)
                    if not fix_sixteenths:
                        continue
                    for n in notes:
                        n.find("type").text = "eighth"
                        n.find("duration").text = str(int(n.findtext("duration")) * 2)
                        for b in n.findall("beam"):
                            if b.get("number") not in (None, "1"):
                                n.remove(b)
                    report["sixteenths_fixed"] += len(notes)
                    report["voice_measures_fixed"] += 1
                    changed = True
    bar_q = value / div
    if bar_q in (2.0, 3.0, 4.0) and support >= 0.6:
        for t in root.iter("time"):
            b, bt = t.findtext("beats"), t.findtext("beat-type")
            # Only ever LENGTHEN the signature: homr omits rests, so bars shorter than the signature are normal, but a bar
            # longer than the signature allows is real evidence the signature was read too short.
            if b and bt and int(bt) == 4 and int(b) < int(bar_q):
                t.find("beats").text = str(int(bar_q))
                report["time_signature"] = f"{b}/{bt} -> {int(bar_q)}/4"
                changed = True
    if not changed:
        return xml_text, report
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode"), report

def _staff_units(root):
    """One entry per printed staff: (part element, staff number within that part, number of staves in that part).
    A part with <staves>2</staves> (homr sometimes reads two adjacent staves as one grand staff) yields two entries."""
    units = []
    for part in root.findall("part"):
        n = int(part.findtext(".//staves") or 1)
        for s in range(1, n + 1):
            units.append((part, s, n))
    return units


def _staff_notes(part, s, n):
    return [nt for nt in part.iter("note") if int(nt.findtext("staff") or 1) == s]


def _staff_clefs(part, s, n):
    out = []
    for c in part.iter("clef"):
        num = c.get("number")
        if (num is None and n == 1) or (num is not None and int(num) == s) or (num is None and s == 1):
            out.append(c)
    return out


def _measure_staff_clefs(m, s, n):
    """The <clef> elements of one measure that belong to printed staff s (of n staves in the part)."""
    out = []
    for c in m.iter("clef"):
        num = c.get("number")
        if (num is None and (n == 1 or s == 1)) or (num is not None and int(num) == s):
            out.append(c)
    return out


def normalize_octaves_xml(xml_text, labels, min_median=MIN_MEDIAN_MIDI, overrides=None):
    """Returns (new_xml_text, report). Leaves the text untouched when nothing changes.
    Works per printed STAFF (not per <part>), and per CLEF REGION inside a staff: only music governed by a plain G clef is
    shifted, so measures that homr already read with an 8 clef (it reads the clef again at the start of every system and can
    get it right on one system and wrong on another) are never shifted twice.
    Evidence order for a staff that has plain-G stretches:
      1. homr read an 8 clef elsewhere on the SAME staff (another system): the plain stretches are shifted too.
      2. otherwise the pitch-range rule applies to staves labeled Tenor (median of the plain stretches >= min_median).
    overrides: {staff_index: True/False}, an outside answer to 'is there an 8 under this clef?' (the app does not use it: no paid service).
    True shifts the plain stretches even outside the pitch-range rule; False blocks a shift. Staves in the grey zone are
    marked needs_clef_check=True in the report so the caller knows where to ask."""
    root = ET.fromstring(xml_text)
    units = _staff_units(root)
    report = []
    if len(units) != len(labels):
        return xml_text, [{"action": f"skipped: {len(units)} staves in scan vs {len(labels)} labels"}]
    changed = False
    for i, ((part, s, n), label) in enumerate(zip(units, labels)):
        entry = {"staff": i, "label": label, "action": "none"}
        ovr = (overrides or {}).get(i)
        lab = str(label).strip().lower()
        # region bookkeeping: for each measure, the clef in force (sign, has_8) and this staff's notes
        regions, active = [], None
        for m in part.findall("measure"):
            cl = _measure_staff_clefs(m, s, n)
            if cl:
                last = cl[-1]
                active = (last.findtext("sign"), last.find("clef-octave-change") is not None)
            notes = [nt for nt in m.findall("note") if int(nt.findtext("staff") or 1) == s and nt.find("pitch") is not None]
            regions.append((m, cl, active, notes))
        plain = [r for r in regions if r[2] == ("G", False)]
        octave = [r for r in regions if r[2] == ("G", True)]
        pitches = [_midi(nt.find("pitch")) for r in plain for nt in r[3]]
        candidate = is_tenor(label) or ovr is not None or lab in ALTO_NAMES or bool(octave)
        if not candidate:
            report.append(entry); continue
        if not regions or not pitches:
            entry["action"] = "skipped: no clef or notes" if not octave else "skipped: clef already octave-transposing"
            report.append(entry); continue
        first_sign = next((r[2][0] for r in regions if r[2]), None)
        if first_sign != "G":
            entry["action"] = "skipped: not a G clef"; report.append(entry); continue
        med = statistics.median(pitches)
        entry["median_pitch"] = med
        do_shift, why = False, ""
        if ovr is False:
            entry["action"] = "skipped: an outside answer said there is no 8 under the clef"
        elif ovr is True:
            do_shift, why = True, "an outside answer said there is an 8 under the clef"
        elif octave:
            do_shift, why = True, "homr read an 8 clef on another system of this staff"
        elif is_tenor(label):
            if med >= min_median:
                do_shift, why = True, "tenor staff in plain treble clef with a high pitch range"
            else:
                entry["action"] = f"skipped: median pitch {med:g} is in a normal plain-treble tenor range"
                entry["needs_clef_check"] = med >= 60  # grey zone: could be a missed 8vb clef
        elif lab in ALTO_NAMES:
            entry["needs_clef_check"] = med >= 68  # an alto this high may really be an 8vb staff read as plain treble
        if do_shift:
            for m, cl, act, notes in plain:
                for nt in notes:
                    pe = nt.find("pitch")
                    pe.find("octave").text = str(int(pe.findtext("octave")) - 1)
                for c in cl:
                    if c.findtext("sign") == "G" and c.find("clef-octave-change") is None:
                        ET.SubElement(c, "clef-octave-change").text = "-1"
            entry["action"] = f"shifted -1 octave, clef set to treble-8vb ({why})"
            entry["regions_shifted"] = len(plain)
            entry["mixed"] = bool(octave)
            changed = True
        report.append(entry)
    if not changed:
        return xml_text, report
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode"), report

_SHARP_ORDER = ["F", "C", "G", "D", "A", "E", "B"]
_FLAT_ORDER = ["B", "E", "A", "D", "G", "C", "F"]
_ACC_NAME = {2: "double-sharp", 1: "sharp", 0: "natural", -1: "flat", -2: "flat-flat"}


def _key_alterations(fifths):
    """{step: alter} implied by a key signature with `fifths` sharps (positive) or flats (negative)."""
    out = {}
    if fifths > 0:
        for s in _SHARP_ORDER[:fifths]:
            out[s] = 1
    elif fifths < 0:
        for s in _FLAT_ORDER[:-fifths]:
            out[s] = -1
    return out


def add_accidentals_xml(xml_text):
    """homr writes the pitch of every note (<alter>) but never the printed accidental sign (<accidental>), and the score viewer
    only draws a sign when that element is present. So every sharp, flat or natural that is not part of the key signature was
    invisible even where the note itself was read correctly. This writes the missing <accidental> elements using the standard rule:
    a sign is printed when a note's alteration differs from what is in force for that staff line/space (key signature at the start
    of a measure, then any sign earlier in the same measure, for the same step and octave, whatever the voice). A note tied from the
    previous note does not repeat the sign. Edits the XML directly. Returns (new_xml_text, number_of_signs_added)."""
    root = ET.fromstring(xml_text)
    added = 0
    for part in root.findall("part"):
        fifths = {}  # staff number -> current key (None key applies to every staff)
        default_fifths = 0
        for m in part.findall("measure"):
            for attr in m.findall("attributes"):
                for k in attr.findall("key"):
                    f = int(k.findtext("fifths") or 0)
                    if k.get("number") is None:
                        default_fifths = f
                        fifths = {}
                    else:
                        fifths[int(k.get("number"))] = f
            events = []
            cursor = last_start = 0
            for idx, child in enumerate(m):
                if child.tag == "note":
                    dur = int(child.findtext("duration") or 0)
                    if child.find("chord") is not None:
                        start = last_start
                    else:
                        start = cursor
                        last_start = start
                        cursor += dur
                    events.append((start, idx, child))
                elif child.tag == "backup":
                    cursor -= int(child.findtext("duration") or 0)
                elif child.tag == "forward":
                    cursor += int(child.findtext("duration") or 0)
            state = {}  # (staff, step, octave) -> alteration in force from a sign earlier in this measure
            for start, idx, note in sorted(events, key=lambda e: (e[0], e[1])):
                pe = note.find("pitch")
                if pe is None:
                    continue
                staff = int(note.findtext("staff") or 1)
                step, octave = pe.findtext("step"), pe.findtext("octave")
                alter = int(round(float(pe.findtext("alter") or 0)))
                key_alt = _key_alterations(fifths.get(staff, default_fifths)).get(step, 0)
                current = state.get((staff, step, octave), key_alt)
                tied_on = any(t.get("type") == "stop" for t in note.findall("tie"))
                if alter != current and not tied_on and note.find("accidental") is None and alter in _ACC_NAME:
                    el = ET.Element("accidental")
                    el.text = _ACC_NAME[alter]
                    pos = 0
                    for i, c in enumerate(list(note)):
                        if c.tag in ("pitch", "duration", "tie", "voice", "type", "dot"):
                            pos = i + 1
                    note.insert(pos, el)
                    added += 1
                if not tied_on:
                    state[(staff, step, octave)] = alter
    if not added:
        return xml_text, 0
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode"), added

# ---------------------------------------------------------------------------------------------------------------------------
# Measures split in two by a spurious barline
# ---------------------------------------------------------------------------------------------------------------------------
def _measure_end(m):
    """(longest end time, cursor at the end), in the measure's own divisions. Backup/forward move the clock; chord notes add no time."""
    cursor = longest = 0
    for ch in m:
        if ch.tag == "note":
            if ch.find("chord") is not None:
                continue
            cursor += int(ch.findtext("duration") or 0)
            longest = max(longest, cursor)
        elif ch.tag == "backup":
            cursor -= int(ch.findtext("duration") or 0)
        elif ch.tag == "forward":
            cursor += int(ch.findtext("duration") or 0)
            longest = max(longest, cursor)
    return longest, cursor


def _part_measure_info(part):
    """Per measure: length in quarter notes, whether it may be joined to the NEXT measure (no key, time or clef change and no
    repeat or double barline in between), and the bar length the time signature in force allows (None if no time signature is known)."""
    ms = part.findall("measure")
    div = 1
    bar = None
    lengths, mergeable, bars = [], [], []
    for i, m in enumerate(ms):
        for a in m.findall("attributes"):
            d = a.findtext("divisions")
            if d:
                div = int(d)
            for ts in a.findall("time"):
                try:
                    bar = int(ts.findtext("beats")) * 4.0 / int(ts.findtext("beat-type"))
                except (TypeError, ValueError):
                    bar = None
        bars.append(bar)
        lengths.append(_measure_end(m)[0] / div if div else 0.0)
        ok = i + 1 < len(ms)
        if ok:
            nxt = ms[i + 1]
            for a in nxt.findall("attributes"):
                for c in a:
                    if c.tag != "divisions" or int(c.text or 0) != div:
                        ok = False
            for b in m.findall("barline"):
                style = (b.findtext("bar-style") or "regular")
                if b.find("repeat") is not None or b.find("ending") is not None or style not in ("regular", "none"):
                    ok = False
        mergeable.append(ok)
    return lengths, mergeable, bars


def _align_with_merges(P, R, can_merge, join_ok, eps=1e-6):
    """Aligns measure lengths P to the reference lengths R, where each reference measure is one measure of P or two joined ones.
    Joins are only allowed when the two lengths add up EXACTLY to the reference AND that reference bar is a legal bar (join_ok[j]). Returns (merge_positions, ways): the indices i
    (measure i is joined to i+1) of one best alignment, and how many equally good alignments exist (1 = unambiguous), or None."""
    n, m = len(P), len(R)
    INF = float("inf")
    cost = [[INF] * (m + 1) for _ in range(n + 1)]
    ways = [[0] * (m + 1) for _ in range(n + 1)]
    back = {}
    cost[0][0], ways[0][0] = 0.0, 1

    def relax(i2, j2, c, w, prev):
        if c < cost[i2][j2] - 1e-9:
            cost[i2][j2], ways[i2][j2], back[(i2, j2)] = c, w, prev
        elif abs(c - cost[i2][j2]) <= 1e-9:
            ways[i2][j2] += w

    for i in range(n + 1):
        for j in range(m + 1):
            c, w = cost[i][j], ways[i][j]
            if c == INF or i >= n or j >= m:
                continue
            if abs(P[i] - R[j]) < eps:
                relax(i + 1, j + 1, c, w, (i, j, "one"))
            elif P[i] < R[j] - eps:  # shorter than the reference: perhaps a rest homr did not write (a weaker explanation)
                relax(i + 1, j + 1, c + 1.0, w, (i, j, "one"))
            if i + 1 < n and can_merge[i] and join_ok[j] and P[i] < R[j] - eps and P[i + 1] < R[j] - eps and abs(P[i] + P[i + 1] - R[j]) < eps:
                relax(i + 2, j + 1, c, w, (i, j, "join"))
    if cost[n][m] == INF:
        return None
    joins, state = [], (n, m)
    while state != (0, 0):
        i, j, kind = back[state]
        if kind == "join":
            joins.append(i)
        state = (i, j)
    return sorted(joins), ways[n][m]


def _join_with_next(part, i):
    """Joins measure i and i+1 of a part into one measure. Timing is preserved: the second measure's notes are appended after
    a forward/backup that lands exactly where the first measure ends, so every note keeps its start time."""
    ms = part.findall("measure")
    a, b = ms[i], ms[i + 1]
    len_a, cursor_a = _measure_end(a)
    gap = len_a - cursor_a
    reposition = []
    if gap > 0:
        e = ET.Element("forward")
        ET.SubElement(e, "duration").text = str(gap)
        reposition.append(e)
    elif gap < 0:
        e = ET.Element("backup")
        ET.SubElement(e, "duration").text = str(-gap)
        reposition.append(e)
    a_children = [c for c in a if c.tag != "barline"]  # the spurious barline between the two goes away
    b_children = [c for c in b if c.tag != "attributes"]
    a[:] = a_children + reposition + b_children
    part.remove(b)


def fix_split_measures_xml(xml_text):
    """homr sometimes draws a barline in the middle of a measure on one staff, so that staff gets an extra short measure and drifts
    out of step with the others for the rest of the page. Every staff of a system has the same number of measures, so when one part
    has MORE measures than most, its measure lengths are compared with the other parts and two adjacent short measures are joined
    when (and only when) they add up exactly to what the other parts have there and exactly one alignment explains the difference.
    Never changes a note, rest or rhythm, only where a barline falls. Parts with FEWER measures are left alone.
    Returns (new_xml_text, report) with report = {"joined": [(part_index, measure_number_of_first_half, ...)], "ambiguous": [part_index, ...]}."""
    from collections import Counter
    root = ET.fromstring(xml_text)
    parts = root.findall("part")
    report = {"joined": [], "ambiguous": []}
    if len(parts) < 2:
        return xml_text, report
    infos = [_part_measure_info(p) for p in parts]
    counts = [len(i[0]) for i in infos]
    freq = Counter(counts).most_common()
    top = freq[0][1]
    target = min(c for c, f in freq if f == top)  # the most common count; on a tie, the smaller (an extra barline is the likelier fault)
    refs = [infos[k][0] for k, c in enumerate(counts) if c == target]
    R = [max(col) for col in zip(*refs)]
    # A genuine split bar joins into a LEGAL bar. Joining two bars into one longer than the time signature allows is never right
    # (it happens when the parts that look like the majority have themselves MISSED barlines). The time signature is read from the
    # reference parts, not from the part being repaired: homr misreads time signatures too, and a misread one in the part to be
    # repaired must not block a legal join.
    ref_bars = [max((b for b in col if b is not None), default=None) for col in zip(*[infos[k][2] for k, c in enumerate(counts) if c == target])]
    join_ok = [rb is not None and r <= rb + 1e-6 for r, rb in zip(R, ref_bars)]
    changed = False
    for k, part in enumerate(parts):
        if counts[k] <= target:
            continue
        lengths, mergeable, _ = infos[k]
        res = _align_with_merges(lengths, R, mergeable, join_ok)
        if res is None or len(res[0]) != counts[k] - target:
            continue
        joins, ways = res
        if ways != 1:
            report["ambiguous"].append(k)
            continue
        first_numbers = [int(part.findall("measure")[i].get("number") or i + 1) for i in joins]
        for i in sorted(joins, reverse=True):  # from the end, so earlier indices stay valid
            _join_with_next(part, i)
        for n, m in enumerate(part.findall("measure"), 1):
            m.set("number", str(n))
        report["joined"].append((k, *first_numbers))
        changed = True
    if not changed:
        return xml_text, report
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode"), report


# ---------------------------------------------------------------------------------------------------------------------------
# A rest that homr invented, making one measure of one part longer than the same measure of the other parts
# ---------------------------------------------------------------------------------------------------------------------------
def _single_voice(m):
    """True when the measure is one plain line of notes: no backup/forward, no chords, no tuplets."""
    for ch in m:
        if ch.tag in ("backup", "forward"):
            return False
        if ch.tag == "note" and (ch.find("chord") is not None or ch.find("time-modification") is not None):
            return False
    return True


def fix_extra_rests_xml(xml_text):
    """Removes ONE invented rest from a measure that is longer than the same measure of the other parts. homr sometimes adds a rest that
    is not on the page (for example a half rest right after a quarter rest), so one measure of one part runs 6 beats where every other
    part has 4. Acts only when ALL of these are true:
      - every part has the same number of measures (otherwise the measures are not lined up, and the barline repair is the right tool);
      - most parts (strictly more than half) have the same length M in that measure, and the odd part is LONGER by exactly d beats;
      - the odd measure is one plain line of notes (no second voice, chords or tuplets);
      - the measure holds a run of two or more rests in a row, and exactly one rest of that kind has length d.
    That rest is removed, so the measure comes back to M and the notes keep their order. Never touches a pitched note, and a measure
    that is only too short is never changed. Returns (new_xml_text, report) with report = {"removed": [(part_index, measure_number, beats), ...]}."""
    from collections import Counter
    root = ET.fromstring(xml_text)
    parts = root.findall("part")
    report = {"removed": []}
    if len(parts) < 3:
        return xml_text, report
    infos = [_part_measure_info(p) for p in parts]
    counts = {len(i[0]) for i in infos}
    if len(counts) != 1:
        return xml_text, report
    n = counts.pop()
    divs = []
    for p in parts:
        d = 1
        for a in p.iter("divisions"):
            d = int(a.text or 1)
        divs.append(d)
    changed = False
    for j in range(n):
        col = [round(infos[k][0][j], 4) for k in range(len(parts))]
        mode, freq = Counter(col).most_common(1)[0]
        if freq * 2 <= len(parts):
            continue
        for k, part in enumerate(parts):
            extra = round(col[k] - mode, 4)
            if extra <= 0:
                continue
            m = part.findall("measure")[j]
            if not _single_voice(m):
                continue
            notes = [c for c in m if c.tag == "note"]
            cands = [i for i, nt in enumerate(notes)
                     if nt.find("rest") is not None and nt.find("rest").get("measure") != "yes"
                     and any(0 <= i + s < len(notes) and notes[i + s].find("rest") is not None for s in (-1, 1))
                     and abs(int(nt.findtext("duration") or 0) / divs[k] - extra) < 1e-6]
            if len(cands) != 1:
                continue
            m.remove(notes[cands[0]])
            report["removed"].append((k, int(m.get("number") or j + 1), extra))
            changed = True
    if not changed:
        return xml_text, report
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode"), report


# ---------------------------------------------------------------------------------------------------------------------------
# A barline homr missed: one part has FEWER measures than the others, with a too-long measure that holds two or more of theirs
# ---------------------------------------------------------------------------------------------------------------------------
MAX_PIECES = 12


def _align_with_splits(P, R, can_split, eps=1e-6):
    """Aligns measure lengths P (a part with FEWER measures) to the reference lengths R, where each measure of P is one reference measure
    or the exact sum of 2 to MAX_PIECES neighbouring ones (can_split[i][j][k]: may measure i cover reference measures j..j+k-1).
    Returns (list of (i, j, pieces) for the measures that cover more than one), and how many equally good alignments exist, or None."""
    n, m = len(P), len(R)
    INF = float("inf")
    cost = [[INF] * (m + 1) for _ in range(n + 1)]
    ways = [[0] * (m + 1) for _ in range(n + 1)]
    back = {}
    cost[0][0], ways[0][0] = 0.0, 1

    def relax(i2, j2, c, w, prev):
        if c < cost[i2][j2] - 1e-9:
            cost[i2][j2], ways[i2][j2], back[(i2, j2)] = c, w, prev
        elif abs(c - cost[i2][j2]) <= 1e-9:
            ways[i2][j2] += w

    for i in range(n):
        for j in range(m):
            c, w = cost[i][j], ways[i][j]
            if c == INF:
                continue
            if abs(P[i] - R[j]) < eps:
                relax(i + 1, j + 1, c, w, (i, j, 1))
            elif P[i] < R[j] - eps:  # shorter than the reference: perhaps a rest homr did not write (a weaker explanation)
                relax(i + 1, j + 1, c + 1.0, w, (i, j, 1))
            for k in range(2, MAX_PIECES + 1):
                if j + k <= m and can_split(i, j, k):
                    relax(i + 1, j + k, c, w, (i, j, k))
    if cost[n][m] == INF:
        return None
    out, state = [], (n, m)
    while state != (0, 0):
        i, j, k = back[state]
        if k > 1:
            out.append((i, j, k))
        state = (i, j)
    return sorted(out), ways[n][m]


def _split_measure(part, i, piece_lengths, div):
    """Cuts measure i of a part into pieces of the given lengths (in quarter notes). Returns False and changes nothing unless every cut
    falls exactly between two notes of a plain single-voice measure. Timing is preserved: every note keeps its order and length."""
    m = part.findall("measure")[i]
    bounds, acc = [], 0.0
    for L in piece_lengths[:-1]:
        acc += L
        bounds.append(round(acc * div))
    pieces, cursor, cur = [[]], 0, 0
    for ch in list(m):
        if ch.tag == "note" and ch.find("chord") is None:
            if cur < len(bounds) and cursor == bounds[cur]:
                pieces.append([]); cur += 1
            elif cur < len(bounds) and cursor > bounds[cur]:
                return False  # a note straddles the cut
            dur = int(ch.findtext("duration") or 0)
            if cur < len(bounds) and cursor < bounds[cur] < cursor + dur:
                return False
            cursor += dur
        elif ch.tag in ("backup", "forward"):
            return False
        pieces[-1].append(ch)
    if len(pieces) != len(piece_lengths) or cursor != round(sum(piece_lengths) * div):
        return False
    # a barline element belongs at the end of the last piece; a left barline at the start of the first one: drop any other
    for idx, group in enumerate(pieces):
        for ch in list(group):
            if ch.tag == "barline" and ((ch.get("location") == "right" and idx != len(pieces) - 1) or (ch.get("location") == "left" and idx != 0)):
                group.remove(ch)
    new = []
    for idx, group in enumerate(pieces):
        if idx == 0:
            m[:] = group
            new.append(m)
        else:
            e = ET.Element("measure", {k: v for k, v in m.attrib.items() if k != "number"})
            e.extend(group)
            new.append(e)
    pos = list(part).index(m)
    for k, e in enumerate(new[1:], 1):
        part.insert(pos + k, e)
    return True


def fix_missed_barlines_xml(xml_text):
    """homr sometimes MISSES a barline, so one part has fewer measures than the others and one of its measures is too long (for example
    8 beats in 4/4, where the other parts have two 4-beat measures there). The notes are right; only the barline is missing. The long
    measure is cut where the other parts have their barline, when (and only when) ALL of these are true:
      - at least two parts agree on the number of measures (the reference), and this part has fewer;
      - its measure is longer than the bar the reference time signature allows, and its length is EXACTLY the sum of 2 or more of the
        reference measures, each of which is a legal bar, with exactly one alignment explaining the difference;
      - the measure is one plain line of notes (no second voice), and every cut falls exactly between two notes (a note that would have to
        be cut in half, such as one 8-beat note, means no cut).
    Never changes a note, rest or rhythm, only where a barline falls. Parts with MORE measures are left alone (the join repair handles those).
    Returns (new_xml_text, report) with report = {"split": [(part_index, measure_number, pieces), ...], "ambiguous": [part_index, ...]}."""
    from collections import Counter
    root = ET.fromstring(xml_text)
    parts = root.findall("part")
    report = {"split": [], "ambiguous": []}
    if len(parts) < 3:
        return xml_text, report
    infos = [_part_measure_info(p) for p in parts]
    counts = [len(i[0]) for i in infos]
    freq = Counter(counts)
    cands = [c for c, f in freq.items() if f >= 2]
    if not cands:
        return xml_text, report
    top = max(freq[c] for c in cands)
    target = max(c for c in cands if freq[c] == top)  # the most common count held by two parts or more; on a tie the larger (a missed barline is the fault here)
    ref_idx = [k for k, c in enumerate(counts) if c == target]
    R = [max(col) for col in zip(*[infos[k][0] for k in ref_idx])]
    ref_bars = [max((b for b in col if b is not None), default=None) for col in zip(*[infos[k][2] for k in ref_idx])]
    legal = [rb is not None and r <= rb + 1e-6 for r, rb in zip(R, ref_bars)]
    changed = False
    for k, part in enumerate(parts):
        if counts[k] >= target:
            continue
        lengths = infos[k][0]
        ms = part.findall("measure")

        def can_split(i, j, kk, lengths=lengths, ms=ms):
            total = sum(R[j:j + kk])
            if abs(lengths[i] - total) > 1e-6 or not all(legal[j:j + kk]):
                return False
            if ref_bars[j] is None or lengths[i] <= ref_bars[j] + 1e-6:  # not too long for the bar: nothing says a barline was missed
                return False
            return not any(ch.tag in ("backup", "forward") for ch in ms[i])

        res = _align_with_splits(lengths, R, can_split)
        if res is None or len(res[0]) == 0:
            continue
        spl, ways = res
        if ways != 1:
            report["ambiguous"].append(k)
            continue
        # divisions in force at each measure
        divs, d = [], 1
        for m in ms:
            for a in m.findall("attributes"):
                dv = a.findtext("divisions")
                if dv:
                    d = int(dv)
            divs.append(d)
        # try on a copy first, so a part is changed only if EVERY cut works
        trial = ET.fromstring(ET.tostring(part))
        first_numbers, ok = [], True
        for i, j, kk in sorted(spl, reverse=True):  # from the end, so earlier indices stay valid
            first_numbers.append((int(ms[i].get("number") or i + 1), kk))
            if not _split_measure(trial, i, R[j:j + kk], divs[i]):
                ok = False
                break
        if not ok:
            continue
        parts_el = list(root).index(part)
        root[parts_el] = trial
        parts[k] = trial
        for n, m in enumerate(trial.findall("measure"), 1):
            m.set("number", str(n))
        for number, kk in sorted(first_numbers):
            report["split"].append((k, number, kk))
        changed = True
    if not changed:
        return xml_text, report
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode"), report
