"""scan_page(): one call from photo to MusicXML, with the checks and repairs that were measured to help.

    from choir_omr.pipeline import scan_page
    result = scan_page("page.jpg", staves_per_system=4, labels=["Soprano", "Alto", "Tenor", "Bass"], work_dir="/tmp/scan1")
    result["xml"]      -> MusicXML text (or None when the page could not be read)
    result["status"]   -> "ok" | "rescued by system split" | "needs review"
    result["flags"]    -> list of plain-language things the app can show the user

Steps: put the photo upright (phone photos can be sideways or upside down); read the whole page with homr; if homr returns the
wrong number of staves but computer vision's staff count fits the layout, cut the page into systems and read each one; if the
page's systems hold different numbers of staves, read each group of staves separately and say so; apply the tenor-octave rule
when labels are given; lengthen a too-short time signature.
No paid service is called here. The report lists which staves have an uncertain octave clef under result["clef_check_staves"].
"""
import shutil
from pathlib import Path

import cv2

from . import cv_staves, postprocess, systems
from .homr_runner import run_homr


def _count_staves(xml_text):
    import xml.etree.ElementTree as ET
    return len(postprocess._staff_units(ET.fromstring(xml_text)))


def orient_file(path):
    """Rotates the image file in place so the page is upright, if it is not. Returns the degrees turned clockwise (0, 90, 180 or 270).
    Phone photos taken sideways without an EXIF rotation tag show up as pages where homr finds no staves at all."""
    img = cv2.imread(str(path))
    if img is None:
        return 0
    out, deg = cv_staves.auto_orient(img)
    if deg:
        cv2.imwrite(str(path), out, [cv2.IMWRITE_JPEG_QUALITY, 95])
    return deg


def _read_groups(page_copy, analysis, groups, work, prefix):
    """Reads each group of staves as its own small page. Returns a list of MusicXML texts (None where homr read nothing)."""
    crops = systems.split_by_groups(analysis, groups)
    texts = []
    for i, crop in enumerate(crops or []):
        p = work / f"{prefix}_{i}.jpg"
        cv2.imwrite(str(p), crop, [cv2.IMWRITE_JPEG_QUALITY, 95])
        texts.append(run_homr(p))
    return texts


def scan_page(image_path, staves_per_system, labels=None, work_dir=None, repair_time_signature=True):
    k = int(staves_per_system)
    work = Path(work_dir or Path(image_path).with_suffix("")).resolve()
    work.mkdir(parents=True, exist_ok=True)
    flags, status = [], "ok"
    page_copy = work / "page.jpg"
    shutil.copy(image_path, page_copy)
    turned = orient_file(page_copy)
    if turned:
        flags.append(f"the photo was turned {turned} degrees to put the page upright")

    xml = run_homr(page_copy)
    systems_xml = []
    if xml is None:
        return {"xml": None, "status": "needs review",
                "flags": flags + ["homr could not read this photo; try retaking it with the whole page in frame"],
                "clef_check_staves": [], "sixteenth_candidates": 0, "systems_xml": []}

    homr_count = _count_staves(xml)
    if homr_count != k:
        analysis = cv_staves.analyze(cv2.imread(str(page_copy)))
        crops = systems.split_systems(analysis, k)
        rescued = False
        if crops is not None:  # computer vision's staff count fits the layout: read one system at a time
            texts = _read_groups(page_copy, analysis, [list(range(i, i + k)) for i in range(0, len(analysis["staves"]), k)], work, "system")
            merged = systems.merge_systems(texts) if texts and all(t is not None for t in texts) else None
            if merged is not None and _count_staves(merged) == k:
                xml, status = merged, "rescued by system split"
                flags.append(f"the page was read one system at a time ({len(crops)} systems)")
                rescued = True
        if not rescued:
            # Equal-sized systems did not work (or the staff count does not fit one layout): the page may mix systems with
            # different numbers of staves (for example 3 staves, then 4). Read each group of staves separately and report
            # what each held.
            groups = analysis["systems"]
            texts = _read_groups(page_copy, analysis, groups, work, "group") if groups else []
            counts = [(_count_staves(t) if t else 0) for t in texts]
            systems_xml = [t for t in texts if t]
            status = "needs review"
            # A page whose systems really hold different numbers of staves (for example 3, then 4): every group was read and gave a
            # different count. Hand each group back as its own section; the caller combines them into one score.
            if len(texts) >= 2 and all(texts) and all(c >= 1 for c in counts) and len(set(counts)) > 1:
                sections = [{"xml": t, "staves": c} for t, c in zip(texts, counts)]
                flags.append("this page mixes systems with different numbers of staves (" + ", ".join(str(c) for c in counts) +
                             "): each kind was read separately")
                return {"xml": None, "status": status, "flags": flags, "clef_check_staves": [], "sixteenth_candidates": 0,
                        "systems_xml": systems_xml, "sections": sections}
            if counts and all(c == k for c in counts):
                merged = systems.merge_systems(texts)
                if merged is not None:
                    xml, status = merged, "rescued by system split"
                    flags.append(f"the page was read in {len(counts)} groups of staves")
            else:
                flags.append(f"homr found {homr_count} staves and the layout says {k}, and the page seems to hold systems with different numbers of "
                             f"staves (read as {counts}). Crop and scan each kind of system separately.")
                if homr_count * 2 < k:  # the whole-page read is useless
                    xml = None

    clef_staves = []
    if labels and xml is not None:
        xml, rep = postprocess.normalize_octaves_xml(xml, list(labels))
        clef_staves = [e["staff"] for e in rep if e.get("needs_clef_check")]
        shifted = [e["staff"] for e in rep if str(e.get("action", "")).startswith("shifted")]
        if shifted:
            flags.append(f"tenor staff/staves {shifted} moved down an octave (clef read as plain treble)")

    candidates = 0
    if repair_time_signature and xml is not None:
        xml, rep2 = postprocess.repair_rhythm_xml(xml)  # time signature only; 16th->8th stays flag-only
        candidates = rep2.get("sixteenth_candidates", 0)
        if rep2.get("time_signature"):
            flags.append(f"time signature corrected ({rep2['time_signature']})")
        if candidates:
            flags.append(f"{candidates} short notes may be eighths read as sixteenths; worth a quick look")
    if xml is not None:
        xml, _ = postprocess.add_accidentals_xml(xml)  # homr never writes the printed accidental signs; the viewer needs them
    return {"xml": xml, "status": status, "flags": flags, "clef_check_staves": clef_staves,
            "sixteenth_candidates": candidates, "systems_xml": systems_xml}
