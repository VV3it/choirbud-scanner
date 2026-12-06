"""OMR pipeline: phone photos -> one clean MusicXML with named parts and no lyrics.

Two readers, chosen by environment variables:
- PINNED (preferred): HOMR_PYTHON and HOMR_SRC are set. Uses the pinned homr build in a separate environment, plus the
  checks in choir_omr (staff count, free computer-vision system split, tenor octave rule, time-signature repair).
- FALLBACK: those variables are unset. Uses the homr installed from PyPI (older and measurably less accurate), exactly
  as this worker did before.

No Supabase imports here, so it can be tested on its own:
    python run_local.py path/to/page1.jpg [page2.jpg ...] --layout satb_4staff
"""
import os
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageOps

from staves import explode_multistaff

# Parts per system for each layout the app offers. A "system" is one row of staves across the page.
LAYOUT_PARTS: dict[str, list[str] | None] = {
    "satb_4staff": ["Soprano", "Alto", "Tenor", "Bass"],
    "ssaattbb_8staff": ["Soprano 1", "Soprano 2", "Alto 1", "Alto 2", "Tenor 1", "Tenor 2", "Bass 1", "Bass 2"],
    "ttbb": ["Tenor 1", "Tenor 2", "Baritone", "Bass"],
    "ssaa": ["Soprano 1", "Soprano 2", "Alto 1", "Alto 2"],
    # Two voices share each staff, so these are NOT separated into S/A/T/B yet.
    "satb_2staff": ["Treble staff (S/A)", "Bass staff (T/B)"],
    # One staff for the voices (everyone on the same line, for example a melody or a unison hymn) plus a piano part.
    # The piano is part of the layout, so a score with this layout always has its two piano staves (see part_names).
    "single_piano": ["Voice"],
    "open_score": None,  # unknown staff count: every detected staff becomes its own part
    "custom": None,
}
PIANO_PARTS = ["Piano (right hand)", "Piano (left hand)"]


class OmrError(Exception):
    """A problem worth showing to the user (bad photo, unexpected staff count...)."""


class MixedSystems(OmrError):
    """The page's systems hold different numbers of staves (for example 3, then 4). Carries each kind, already read separately, as
    `sections` = [{"xml": MusicXML text, "staves": staves per system}, ...] in page order, plus the notes to show the user."""

    def __init__(self, sections: list[dict], flags: list[str]):
        super().__init__("This page mixes systems with different numbers of staves.")
        self.sections = sections
        self.flags = flags


NO_STAVES_MESSAGE = (
    "No staves were found on this page. Retake the photo flatter, in better light, with the whole page in view."
)


def pinned_homr_configured() -> bool:
    return bool(os.environ.get("HOMR_PYTHON") and os.environ.get("HOMR_SRC"))


def homr_binary() -> str:
    explicit = os.environ.get("HOMR_BIN")
    if explicit:
        return explicit
    sibling = Path(sys.executable).parent / ("homr.exe" if os.name == "nt" else "homr")
    if sibling.exists():
        return str(sibling)
    found = shutil.which("homr")
    if not found:
        raise OmrError(
            "homr is not set up. Set HOMR_PYTHON and HOMR_SRC (the pinned build; see the README), "
            "or install the older PyPI homr as a fallback."
        )
    return found


# Other ways of showing homr the same page, used when a single bar needs a second opinion (see choir_omr/barfix.py).
VARIANTS: list[tuple[str, dict]] = [
    ("a larger copy", {"scale": 1.3}),
    ("a smaller copy", {"scale": 0.8}),
    ("extra contrast and sharpness", {"contrast": True, "sharpen": True}),
    ("turned a little right", {"rotate": 0.6}),
    ("turned a little left", {"rotate": -0.6, "scale": 1.15}),
]


def _vary(image_path: Path, variant: dict) -> Path:
    """Writes a changed copy of the photo (upright first) and returns its path."""
    with Image.open(image_path) as im:
        img = ImageOps.exif_transpose(im).convert("RGB")
    if variant.get("rotate"):
        img = img.rotate(variant["rotate"], resample=Image.BICUBIC, expand=True, fillcolor=(255, 255, 255))
    if variant.get("scale"):
        s = float(variant["scale"])
        img = img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))), Image.LANCZOS)
    if variant.get("contrast"):
        img = ImageOps.autocontrast(img, cutoff=1)
    if variant.get("sharpen"):
        from PIL import ImageFilter

        img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=120, threshold=3))
    out = image_path.with_name(image_path.stem + ".variant.jpg")
    img.save(out, quality=100, subsampling=0)
    return out


def preprocess(image_path: Path, variant: dict | None = None) -> Path:
    """Phone photos carry a rotation flag in EXIF; apply it so the page is upright before OMR.
    With `variant`, the page is also changed on purpose (see VARIANTS) to get a different reading of it.
    TODO: perspective correction, lighting normalization, lyric masking."""
    if variant:
        return _vary(image_path, variant)
    try:
        probe = Image.open(image_path)
        probe.load()  # also catches truncated files, which open() alone accepts
        probe.close()
    except Exception as e:  # noqa: BLE001 - PIL raises many types for a bad file
        raise OmrError("One of the photos couldn't be opened (it may be empty, cut off, or not an image). Retake it and scan again.") from e
    with Image.open(image_path) as im:
        orientation = im.getexif().get(0x0112, 1)
        # A photo that is already upright and already a JPEG is passed on untouched. Re-saving it (this used to happen to EVERY photo, at
        # JPEG quality 92) slightly changes the pixels homr sees. On the first 84 test pages that cost 0.2 points of notes right (6 pages lost
        # 1 to 5 points); on 69 newer pages it made no difference. It is never an improvement, so do not do it.
        if orientation in (None, 0, 1) and image_path.suffix.lower() in (".jpg", ".jpeg"):
            return image_path
        fixed = ImageOps.exif_transpose(im).convert("RGB")
        out = image_path.with_suffix(".prep.jpg")
        fixed.save(out, quality=100, subsampling=0)  # only when the photo must be turned or converted: as little loss as JPEG allows
    return out


def run_homr(image_path: Path, timeout: int = 900) -> str:
    """Reads one image and returns its MusicXML text. Uses the pinned build when HOMR_PYTHON/HOMR_SRC are set,
    otherwise the PyPI homr. homr writes <image>.musicxml next to the input."""
    if pinned_homr_configured():
        from choir_omr.homr_runner import run_homr as run_pinned

        xml = run_pinned(image_path, timeout=timeout)
        if xml is None:
            raise OmrError(NO_STAVES_MESSAGE)
        return xml

    from choir_omr.homr_runner import clean_env

    proc = subprocess.run([homr_binary(), str(image_path)], capture_output=True, text=True, timeout=timeout, env=clean_env())
    out = image_path.with_suffix(".musicxml")
    if not out.exists():
        tail = (proc.stdout + proc.stderr).strip().splitlines()[-3:]
        reason = " ".join(tail)
        if "No staffs found" in reason:
            raise OmrError(NO_STAVES_MESSAGE)
        raise OmrError(f"homr could not read this page: {reason[:300]}")
    return out.read_text(encoding="utf-8")


def read_unit(prepared: Path, staves_per_system: int | None) -> tuple[str, list[str]]:
    """Reads one page photo. Returns (MusicXML, notes for the user).

    With the pinned build and a known layout, choir_omr checks homr's staff count against the layout and, if homr is off
    but computer vision's count fits, cuts the page into systems itself (free) and reads those. Tenor and time-signature
    repairs are NOT done here: they work best on the whole assembled score, so merge() does them."""
    if not pinned_homr_configured():
        return run_homr(prepared), []

    from choir_omr.pipeline import orient_file, scan_page

    if staves_per_system is None:
        # No layout to check against, but a sideways or upside-down photo would otherwise read as "no staves".
        turned = orient_file(prepared)
        return run_homr(prepared), ([f"The photo was turned {turned} degrees to put the page upright."] if turned else [])

    work = prepared.parent / f"{prepared.stem}-scan"
    res = scan_page(prepared, staves_per_system, labels=None, work_dir=work, repair_time_signature=False)
    if res["xml"] is None:
        if res.get("sections"):  # different numbers of staves in different systems: each kind was read separately
            raise MixedSystems(res["sections"], list(res["flags"]))
        # Say why (for example: systems with different numbers of staves) instead of a generic "no staves" message.
        raise OmrError(" ".join(res["flags"]) or NO_STAVES_MESSAGE)
    return res["xml"], list(res["flags"])


def _strip_lyrics(part: ET.Element) -> None:
    for note in part.iter("note"):
        for lyric in note.findall("lyric"):
            note.remove(lyric)


def label_for(name: str) -> str:
    """Names like "Tenor 2" count as "Tenor" for the octave rule, which only knows the plain voice names."""
    first = name.split()[0].lower() if name.split() else ""
    return {"tenor": "Tenor", "alto": "Alto"}.get(first, name)


def part_names(layout: str, has_piano: bool, staves_per_system: int | None = None) -> list[str] | None:
    """Names of the parts in one system, top to bottom, or None when the layout doesn't say how many there are.
    For `open_score`/`custom` the uploader supplies `staves_per_system` (piano staves included); with a piano part the
    last two staves are named as its hands."""
    names = LAYOUT_PARTS.get(layout)
    if layout == "single_piano":
        has_piano = True  # one voice staff + the two piano staves, whatever the piano switch says
    if names is not None:
        return names + (PIANO_PARTS if has_piano else [])
    if not staves_per_system or staves_per_system < 1:
        return None
    k = int(staves_per_system)
    if has_piano and k >= 2:
        return [f"Staff {i + 1}" for i in range(k - 2)] + PIANO_PARTS
    return [f"Staff {i + 1}" for i in range(k)]


def merge(
    page_xmls: list[str],
    layout: str,
    has_piano: bool,
    title: str,
    postprocess: bool = False,
    staves_per_system: int | None = None,
) -> tuple[str, str | None]:
    """Assembles one part per voice. Every unit (page or system) contributes the same number of staves in the same
    order, so staff i of every unit belongs to the same part. A part holding several staves (the pinned homr's grand
    staff) is first split into one part per staff. With `postprocess`, the tenor octave rule and the time-signature
    repair run on the finished score. Returns (musicxml, warning)."""
    staves: list[ET.Element] = []
    for xml in page_xmls:
        root = ET.fromstring(xml)
        explode_multistaff(root)
        staves.extend(root.findall("part"))
    if not staves:
        raise OmrError("No music was recognized.")

    names = part_names(layout, has_piano, staves_per_system)
    if names is None:
        names = [f"Staff {i + 1}" for i in range(len(staves))]  # count unknown: keep every staff as its own part
    per_system = len(names)
    if len(staves) % per_system != 0:
        raise OmrError(
            f"Expected a multiple of {per_system} staves for this layout, but found {len(staves)}. "
            "Check that the chosen layout matches the score, and that every page is fully in the photo."
        )

    root = ET.Element("score-partwise", version="4.0")
    work = ET.SubElement(root, "work")
    ET.SubElement(work, "work-title").text = title
    plist = ET.SubElement(root, "part-list")

    measure_counts = []
    for j, name in enumerate(names):
        pid = f"P{j + 1}"
        sp = ET.SubElement(plist, "score-part", id=pid)
        ET.SubElement(sp, "part-name").text = name
        part = ET.SubElement(root, "part", id=pid)
        n = 0
        for staff in staves[j::per_system]:
            for m in staff.findall("measure"):
                n += 1
                m.set("number", str(n))
                part.append(m)
        _strip_lyrics(part)
        measure_counts.append(n)

    xml_text = ET.tostring(root, encoding="unicode", xml_declaration=True)
    notes: list[str] = []
    # homr sometimes draws a barline in the middle of a measure on one staff, so that part gets an extra short measure and drifts out
    # of step with the others. Join the two halves when (and only when) they add up exactly to what the other parts have there.
    from choir_omr import postprocess as pp_fix

    xml_text, fix = pp_fix.fix_split_measures_xml(xml_text)
    for entry in fix["joined"]:
        k, firsts = entry[0], entry[1:]
        where = " and ".join(f"{m} and {m + 1}" for m in firsts)
        notes.append(f"{names[k]}: measures {where} were one measure split by a stray barline; they were joined.")
    if fix["joined"]:
        measure_counts = [len(p.findall("measure")) for p in ET.fromstring(xml_text).findall("part")]
    # The opposite fault: homr MISSED a barline, so a part has fewer measures and one of them holds two or more of the others' measures.
    # Cut it where the other parts have their barline, only when the cut is exact (see fix_missed_barlines_xml).
    if len(set(measure_counts)) > 1:
        xml_text, cuts = pp_fix.fix_missed_barlines_xml(xml_text)
        for k, mnum, pieces in cuts["split"]:
            notes.append(f"{names[k]}: measure {mnum} was {pieces} measures run together (a barline was missed); it was split.")
        if cuts["split"]:
            measure_counts = [len(p.findall("measure")) for p in ET.fromstring(xml_text).findall("part")]
    # Once the measure counts agree, a measure that is still LONGER than the same measure of the other parts may hold a rest homr
    # invented (for example a half rest after a quarter rest). Remove it only in the clear case.
    if len(set(measure_counts)) == 1:
        xml_text, rests = pp_fix.fix_extra_rests_xml(xml_text)
        for k, mnum, beats in rests["removed"]:
            notes.append(f"{names[k]}: measure {mnum} had an extra {beats:g}-beat rest that is not on the page (it ran longer than the other parts); it was removed.")
    if len(set(measure_counts)) > 1:
        notes.append(
            "Parts have different measure counts (" + ", ".join(f"{a}: {c}" for a, c in zip(names, measure_counts)) +
            "). Some measures were probably misread; check before relying on playback."
        )

    if postprocess:
        from choir_omr import postprocess as pp

        labels = [label_for(n) for n in names]
        xml_text, report = pp.normalize_octaves_xml(xml_text, labels)
        shifted = [names[e["staff"]] for e in report if str(e.get("action", "")).startswith("shifted")]
        if shifted:
            notes.append(f"{', '.join(shifted)} moved down an octave (the clef was read as a plain treble clef).")
        xml_text, rep = pp.repair_rhythm_xml(xml_text)  # time signature only; sixteenths are flag-only
        if rep.get("time_signature"):
            notes.append(f"Time signature corrected ({rep['time_signature']}).")
        if rep.get("sixteenth_candidates"):
            notes.append(f"{rep['sixteenth_candidates']} short notes may be eighths read as sixteenths; worth a quick look.")
    # homr writes every note's pitch but never the printed accidental sign, and the score viewer only draws a sign when that
    # element is present. Without this, every sharp/flat/natural outside the key signature was invisible even when read correctly.
    from choir_omr import postprocess as pp_signs

    xml_text, _signs_added = pp_signs.add_accidentals_xml(xml_text)
    return xml_text, " ".join(notes) or None


def _layout_staves(layout: str, has_piano: bool, staves_per_system: int | None = None) -> int | None:
    names = part_names(layout, has_piano, staves_per_system)
    return None if names is None else len(names)


def page_workers(pages: int) -> int:
    """How many pages are read at the same time: PAGE_WORKERS in worker/.env (default 2), never more than there are pages.
    Each one is its own homr process, so more at once means more memory; set it to 1 to read one page at a time."""
    try:
        wanted = int(os.environ.get("PAGE_WORKERS", "2"))
    except ValueError:
        wanted = 2
    return max(1, min(pages, wanted))


def read_pages(image_paths: list[Path], k: int | None, variant: dict | None = None):
    """Reads every page (several at once, see page_workers) and returns one (MusicXML, notes, mixed) per page, in page order.
    `mixed` is the MixedSystems that page raised (its systems hold different numbers of staves), else None. Any other problem
    is raised, for the first page that had one."""
    total = len(image_paths)

    def one(item: tuple[int, Path]):
        i, p = item
        t0 = time.perf_counter()
        try:
            xml, flags = read_unit(preprocess(p, variant) if variant else preprocess(p), k)
            out = (xml, flags, None)
        except MixedSystems as m:
            out = (None, None, m)
        print(f"  [time] page {i + 1} of {total} read in {time.perf_counter() - t0:.0f}s")
        return out

    workers = page_workers(total)
    if workers == 1:
        return [one(x) for x in enumerate(image_paths)]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(one, enumerate(image_paths)))


def run_omr(
    image_paths: list[Path],
    layout: str,
    has_piano: bool,
    title: str = "Untitled",
    staves_per_system: int | None = None,
    variant: dict | None = None,
) -> tuple[str, str | None]:
    """`image_paths` are whole page photos. Nothing here calls a paid service. `staves_per_system` is the uploader's answer for
    layouts that don't imply it (open_score, custom); it turns on the staff-count check and the free system split for them."""
    pinned = pinned_homr_configured()
    k = _layout_staves(layout, has_piano, staves_per_system)
    pages = []
    sections: list[tuple[str, int | None]] = []  # (MusicXML, staves per system) in page order; used only if some page mixes system sizes
    mixed = False
    notes: list[str] = []
    started = time.perf_counter()
    for i, (xml, flags, mix) in enumerate(read_pages(image_paths, k, variant)):
        label = f"Section {i + 1}: " if len(image_paths) > 1 else ""
        if mix is None:
            pages.append(xml)
            sections.append((xml, None))  # None: the layout's own staves per system
        else:
            mixed = True
            flags = [f for f in mix.flags if not f.startswith("this page mixes")]  # _combine_mixed says it once, with the sizes
            sections.extend((s["xml"], s["staves"]) for s in mix.sections)
        notes.extend(f"{label}{f}" for f in flags)
    print(f"  [time] all {len(image_paths)} page{'s' if len(image_paths) != 1 else ''} read in {time.perf_counter() - started:.0f}s")
    sizes = [s for _, s in sections if s]
    if mixed and layout not in ("open_score", "custom") and k and sizes and k not in sizes:
        # A fixed layout was chosen, yet NO line of the page has that many staves. That almost always means the wrong layout
        # was picked (for example a hymn with two staves chosen as "SATB on 4 staves"), and gluing the pieces together only
        # produces a confusing score. Say what was found instead. (A page where some lines do match is still combined below.)
        common = max(set(sizes), key=sizes.count)
        found = f"{common} {'staves' if common != 1 else 'staff'} on most lines"
        raise OmrError(
            f"This page has {found}, but the layout you chose has {k}. Scan it again and choose the layout that matches your page "
            f"(a hymn with a treble and a bass staff is “SATB on 2 staves”; one staff per voice is “SATB on 4 staves”)."
        )
    if mixed:
        return _combine_mixed(sections, layout, has_piano, title, k, pinned, notes)
    out, warning = merge(pages, layout, has_piano, title, postprocess=pinned, staves_per_system=staves_per_system)
    combined = " ".join(([warning] if warning else []) + notes) or None
    return out, combined


def _bar_in_divisions(part: ET.Element) -> int:
    """Length of a full measure of a part, in that part's divisions: from its time signature, else its longest measure."""
    from choir_omr import postprocess as pp

    div, bar = 1, None
    for m in part.findall("measure"):
        for a in m.findall("attributes"):
            if a.findtext("divisions"):
                div = int(a.findtext("divisions"))
            for ts in a.findall("time"):
                try:
                    bar = int(ts.findtext("beats")) * 4 * div // int(ts.findtext("beat-type"))
                except (TypeError, ValueError):
                    pass
        if bar:
            return bar
    return max((pp._measure_end(m)[0] for m in part.findall("measure")), default=div * 4) or div * 4


def _rest_measure(duration: int) -> ET.Element:
    m = ET.Element("measure")
    n = ET.SubElement(m, "note")
    ET.SubElement(n, "rest", measure="yes")
    ET.SubElement(n, "duration").text = str(duration)
    ET.SubElement(n, "voice").text = "1"
    return m


def combine_sections(section_xmls: list[str], title: str) -> str:
    """Joins separately assembled sections (each with its own set of parts) into ONE score. Sections follow each other in time: a part
    holds its own measures during its section and whole-measure rests during the others, so measure numbers line up across all parts.
    Parts that share a name in different sections get '(section N)' added. Nothing is changed inside any measure."""
    import copy

    roots = [ET.fromstring(x) for x in section_xmls]
    counts = [max(len(p.findall("measure")) for p in r.findall("part")) for r in roots]
    total = sum(counts)
    names = [[sp.findtext("part-name") for sp in r.find("part-list")] for r in roots]
    seen: dict[str, int] = {}
    for ns in names:
        for nm in set(ns):
            seen[nm] = seen.get(nm, 0) + 1
    out = ET.Element("score-partwise", version="4.0")
    work = ET.SubElement(out, "work")
    ET.SubElement(work, "work-title").text = title
    plist = ET.SubElement(out, "part-list")
    start, pid = 0, 0
    for s, r in enumerate(roots):
        for part_el, nm in zip(r.findall("part"), names[s]):
            pid += 1
            sp = ET.SubElement(plist, "score-part", id=f"P{pid}")
            ET.SubElement(sp, "part-name").text = f"{nm} (section {s + 1})" if seen[nm] > 1 else nm
            real = part_el.findall("measure")
            bar = _bar_in_divisions(part_el)
            lead = [_rest_measure(bar) for _ in range(start)]
            if lead and real:  # the first measure of the part now comes later, so its key, time and clef go on the first rest measure too
                for a in reversed(real[0].findall("attributes")):
                    lead[0].insert(0, copy.deepcopy(a))
            seq = lead + real + [_rest_measure(bar) for _ in range(counts[s] - len(real))] + [_rest_measure(bar) for _ in range(total - start - counts[s])]
            part = ET.SubElement(out, "part", id=f"P{pid}")
            for n, m in enumerate(seq, 1):
                m.set("number", str(n))
                part.append(m)
        start += counts[s]
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(out, encoding="unicode")


def _combine_mixed(sections, layout, has_piano, title, k, pinned, notes):
    """Builds one score from sections with different numbers of staves. Each section is assembled on its own (so every repair runs inside
    it) and a section whose staff count matches the chosen layout keeps that layout's part names; the others are named 'Staff 1, 2...'."""
    xmls, warnings = [], []
    for i, (xml, staves) in enumerate(sections, 1):
        n = staves if staves is not None else k
        if n is not None and n == k:
            sec_layout, sec_piano, sec_k = layout, has_piano, (k if layout in ("open_score", "custom") else None)
        else:
            sec_layout, sec_piano, sec_k = "custom", False, n
        out, warning = merge([xml], sec_layout, sec_piano, title, postprocess=pinned, staves_per_system=sec_k)
        xmls.append(out)
        if warning:
            warnings.append(f"Section {i}: {warning}")
    sizes = ", ".join(str(s if s is not None else k) for _, s in sections)
    head = (f"This page mixes systems with different numbers of staves ({sizes}). Each kind was read separately and the sections were put "
            f"one after another; each part rests while the other sections play. Check the sections before relying on playback.")
    return combine_sections(xmls, title), " ".join([head] + warnings + notes)


def run_omr_in_tempdir(
    files: list[Path], layout: str, has_piano: bool, title: str, staves_per_system: int | None = None
) -> tuple[str, str | None]:
    """Convenience for callers whose images live elsewhere: copy to a scratch dir (homr writes beside its input)."""
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        copies = []
        for i, f in enumerate(files):
            dst = Path(tmp) / f"page{i + 1}{f.suffix}"
            shutil.copy(f, dst)
            copies.append(dst)
        return run_omr(copies, layout, has_piano, title, staves_per_system=staves_per_system)
