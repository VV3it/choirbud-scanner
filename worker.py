"""OMR worker (runs outside Supabase: your PC, a Hugging Face Space, Modal, etc.).

Loop: claim a queued job -> download page photos -> run homr (with the free checks and repairs in omr.py) -> write MusicXML
-> mark score 'review'. Nothing here calls a paid service.
Uses the SERVICE ROLE key, so keep worker/.env private and never ship it to the browser.

    pip install -r requirements.txt
    python worker.py
"""
import os
import subprocess
import tempfile
import time
from pathlib import Path

from dotenv import load_dotenv
from supabase import create_client

from autofix import auto_fix
import xml.etree.ElementTree as ET

from choir_omr.barfix import fix_bar, reread_bar
from omr import VARIANTS, OmrError, run_omr

load_dotenv()
sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
POLL_SECONDS = 10
QUIET_LOGS = os.environ.get("QUIET_LOGS", "false").lower() == "true"
DELETE_PHOTOS_AFTER_OMR = os.environ.get("DELETE_PHOTOS_AFTER_OMR", "false").lower() == "true"


def process(job: dict) -> None:
    score = sb.table("scores").select("*").eq("id", job["score_id"]).single().execute().data
    if not score["page_paths"]:
        # The app sets page_paths after the photos finish uploading; put the job back and try again later.
        sb.table("jobs").update({"status": "queued"}).eq("id", job["id"]).execute()
        sb.table("scores").update({"status": "uploaded"}).eq("id", score["id"]).execute()
        time.sleep(POLL_SECONDS)
        return

    # The photo list is written by the app, so never trust it blindly: the worker reads files with a powerful key.
    # Every photo must live in this score's own folder (owner id / score id), or someone could point a score at another
    # person's photos and get them read.
    prefix = f"{score['owner_id']}/{score['id']}/"
    if any((not str(p).startswith(prefix)) or ".." in str(p) for p in score["page_paths"]):
        raise OmrError("This scan's photo list doesn't match its owner, so it was not read.")

    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        pages = []
        for i, p in enumerate(score["page_paths"]):
            dest = workdir / f"page-{i + 1}{Path(p).suffix}"
            dest.write_bytes(sb.storage.from_("scans").download(p))
            pages.append(dest)
        xml, warning = run_omr(
            pages, score["layout"], score["has_piano"], score["title"],
            staves_per_system=score.get("staves_per_system"),  # absent until migration 0005; None is fine
        )
        xml = auto_fix(xml, pages, score)

    out_path = f"{score['owner_id']}/{score['id']}/score.musicxml"
    sb.storage.from_("scores").upload(out_path, xml.encode(), {"content-type": "application/xml", "upsert": "true"})
    # A warning (e.g. mismatched measure counts) is kept in `error` while the score is in 'review'.
    sb.table("scores").update({"musicxml_path": out_path, "status": "review", "error": warning}).eq("id", score["id"]).execute()
    sb.table("jobs").update({"status": "done"}).eq("id", job["id"]).execute()

    if DELETE_PHOTOS_AFTER_OMR:
        sb.storage.from_("scans").remove(score["page_paths"])
        sb.table("scores").update({"page_paths": []}).eq("id", score["id"]).execute()


def process_fix(job: dict) -> None:
    """Re-reads one bar of one part. The whole pages are read again in a few different ways (see omr.VARIANTS); the version of that
    bar whose voices add up replaces the old one. The score stays playable the whole time, and nothing else in it changes."""
    score = sb.table("scores").select("*").eq("id", job["score_id"]).single().execute().data
    spec = job.get("payload") or {}
    part, bar = str(spec.get("part", "")), int(spec.get("bar", 0))
    force = bool(spec.get("force"))
    if not score.get("musicxml_path"):
        raise OmrError("This score has no music to fix yet.")
    prefix = f"{score['owner_id']}/{score['id']}/"
    if any((not str(p).startswith(prefix)) or ".." in str(p) for p in score["page_paths"]):
        raise OmrError("This scan's photo list doesn't match its owner, so it was not read.")
    if not score["page_paths"]:
        raise OmrError("The original photos were deleted, so there is nothing to re-read. Scan the page again.")
    current = sb.storage.from_("scores").download(score["musicxml_path"]).decode("utf-8")

    readings: list[tuple[str, str]] = []
    result_xml, message = None, ""
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        pages = []
        for i, p in enumerate(score["page_paths"]):
            dest = workdir / f"page-{i + 1}{Path(p).suffix}"
            dest.write_bytes(sb.storage.from_("scans").download(p))
            pages.append(dest)
        # A person asked for this bar (force): read three times and let the readings vote. Automatic fixes stop at the first good reading.
        for label, variant in (VARIANTS[:3] if force else VARIANTS):
            try:
                xml, _ = run_omr(pages, score["layout"], score["has_piano"], score["title"],
                                 staves_per_system=score.get("staves_per_system"), variant=variant)
            except Exception as e:  # noqa: BLE001 - one bad reading must not stop the others
                print(f"  reading '{label}' failed: {e}")
                continue
            readings.append((label, xml))
            if not force:
                result_xml, message = fix_bar(current, readings, part, bar)
                if result_xml and "now adds up" in message:
                    break  # good enough: no need to read the pages any more times
    if force and readings:
        # one part, or (part '*') every part in that bar; each change builds on the last
        ids = [p.get("id") for p in ET.fromstring(current).findall("part")] if part == "*" else [part]
        xml_now, notes = current, []
        for pid in ids:
            changed, msg = reread_bar(xml_now, readings, pid, bar)
            if changed:
                xml_now = changed
                notes.append(pid)
        result_xml = xml_now if notes else None
        message = (f"Bar {bar} was changed in {len(notes)} part{'s' if len(notes) != 1 else ''} after reading the page again." if notes
                   else f"The scanner read bar {bar} the same way again, so it was left as it is.")
    if result_xml is None:
        if not readings:
            raise OmrError("The pages couldn't be read again. Try again in a moment.")
        if not force:
            _, message = fix_bar(current, readings, part, bar)
        sb.table("jobs").update({"status": "done", "result": message[:500]}).eq("id", job["id"]).execute()
        return
    # A new file name each time: storage keeps files cached, so overwriting the old one could show stale music.
    out_path = f"{score['owner_id']}/{score['id']}/score-{int(time.time())}.musicxml"
    sb.storage.from_("scores").upload(out_path, result_xml.encode(), {"content-type": "application/xml"})
    sb.table("scores").update({"musicxml_path": out_path}).eq("id", score["id"]).execute()
    if force:
        # keep the old file so "Undo" can bring it back
        payload = {**spec, "previous_path": score["musicxml_path"]}
        sb.table("jobs").update({"payload": payload}).eq("id", job["id"]).execute()
    else:
        try:
            sb.storage.from_("scores").remove([score["musicxml_path"]])
        except Exception:  # noqa: BLE001 - leaving the old file behind is harmless
            pass
    sb.table("jobs").update({"status": "done", "result": message[:500]}).eq("id", job["id"]).execute()

def run_one(job: dict) -> None:
    """Does one claimed job. Never raises: a job that goes wrong is marked failed and the worker carries on."""
    # QUIET_LOGS=true keeps score ids out of the log (GitHub Actions logs of a public repository are public)
    print(f"job {job['id']}" + ("" if QUIET_LOGS else f" for score {job['score_id']}"))
    try:
        if job.get("kind") == "fix_bar":
            process_fix(job)
        else:
            process(job)
    except OmrError as e:  # expected, user-fixable problems: show the message as is
        fail(job, str(e))
    except subprocess.TimeoutExpired:
        fail(job, "Reading this score took too long. Try fewer pages, or a sharper photo.")
    except Exception as e:  # noqa: BLE001 - anything else: report it, keep the worker alive
        print("  unexpected:", repr(e))  # full detail stays in the worker's console
        fail(job, "Something went wrong while reading this score. Try scanning it again.")


def drain(budget_seconds: float) -> int:
    """Works through the waiting jobs until none are left or the time budget is used up. Returns how many were done.
    Used by server.py (the cloud version), which is woken up on a schedule instead of running all the time."""
    deadline = time.time() + budget_seconds
    done = 0
    while time.time() < deadline:
        job = sb.rpc("claim_job").execute().data
        if not job or not job.get("id"):
            break
        run_one(job)
        done += 1
    return done


def main() -> None:
    print("worker started; reading pages with homr and the free checks (no paid services)")
    while True:
        job = sb.rpc("claim_job").execute().data
        if not job or not job.get("id"):
            time.sleep(POLL_SECONDS)
            continue
        run_one(job)


def fail(job: dict, message: str) -> None:
    print("  failed:", message)
    if job.get("kind") == "fix_bar":
        # a bar that couldn't be fixed must not mark the whole score as failed
        sb.table("jobs").update({"status": "failed", "error": message[:500], "result": message[:500]}).eq("id", job["id"]).execute()
        return
    sb.table("jobs").update({"status": "failed", "error": message[:500]}).eq("id", job["id"]).execute()
    sb.table("scores").update({"status": "failed", "error": message[:500]}).eq("id", job["score_id"]).execute()


if __name__ == "__main__":
    main()
