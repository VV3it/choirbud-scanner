"""The end-of-scan check, kept apart from worker.py so it can also be run without a database (see omr_eval/run_real_autofix.py).

Every voice in every bar is added up and compared with the time signature and the other parts. Bars that don't add up are read
again from the photos in a few different ways, and the best reading of just those bars is swapped in. Nobody has to ask.
"""
import xml.etree.ElementTree as ET

from choir_omr.barfix import bad_bars, fix_bar
from omr import VARIANTS, run_omr


def auto_fix(xml: str, pages: list, score: dict, log=print, stats: dict | None = None, readings_out: list | None = None) -> str:
    """Never raises: the first reading is always kept if this goes wrong. `stats`, when given, is filled with what happened.
    `readings_out`, when given, gets every fresh reading of the pages made here, as (label, MusicXML), so a later re-read of a
    bar can use them instead of reading the photos all over again."""
    stats = stats if stats is not None else {}
    try:
        bad = bad_bars(xml)
        stats["bars_off_before"] = len(bad)
        stats["readings"] = 0
        if not bad:
            stats["bars_off_after"] = 0
            return xml
        total = sum(len(p.findall("measure")) for p in ET.fromstring(xml).findall("part"))
        stats["part_bars"] = total
        if len(bad) > max(6, total * 0.4):
            log(f"  {len(bad)} of {total} bars don't add up; that looks like a wrong layout, so not re-reading them one by one")
            stats["bars_off_after"] = len(bad)
            stats["skipped"] = "too many bars off (looks like a wrong layout)"
            return xml
        log(f"  {len(bad)} bar(s) don't add up; re-reading them")
        readings: list[tuple[str, str]] = []
        for label, variant in VARIANTS:
            try:
                other, _ = run_omr(pages, score["layout"], score["has_piano"], score["title"],
                                   staves_per_system=score.get("staves_per_system"), variant=variant)
            except Exception as e:  # noqa: BLE001 - one bad reading must not stop the others
                log(f"  reading '{label}' failed: {e}")
                continue
            readings.append((label, other))
            if readings_out is not None:
                readings_out.append((label, other))
            stats["readings"] = len(readings)
            for part_id, bar in bad_bars(xml):
                fixed, msg = fix_bar(xml, readings, part_id, bar)
                if fixed:
                    xml = fixed
                    log(f"  {part_id} bar {bar}: {msg}")
            if not bad_bars(xml):
                break
        stats["bars_off_after"] = len(bad_bars(xml))
        log(f"  {stats['bars_off_after']} bar(s) still don't add up after re-reading")
    except Exception as e:  # noqa: BLE001
        log("  automatic bar fixing skipped:", repr(e))
        stats["error"] = repr(e)
    return xml
