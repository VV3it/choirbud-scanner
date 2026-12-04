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
import threading
import time
from pathlib import Path

from dotenv import load_dotenv
from supabase import create_client

from autofix import auto_fix
import xml.etree.ElementTree as ET

from choir_omr.barfix import fix_bar, reread_bar, reread_bars
from choir_omr.closeup import closeup_readings
from omr import VARIANTS, OmrError, run_omr

load_dotenv()
sb = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
POLL_SECONDS = 10
QUIET_LOGS = os.environ.get("QUIET_LOGS", "false").lower() == "true"
DELETE_PHOTOS_AFTER_OMR = os.environ.get("DELETE_PHOTOS_AFTER_OMR", "false").lower() == "true"


_activity = {"text": "Waiting for work"}
_missing_warned = set()


def set_activity(text: str) -> None:
    """What the scanner is doing, as the app shows it ("Reading a score ..."). Sent with the heartbeat below."""
    _activity["text"] = text[:200]


def _quietly(what: str, fn) -> None:
    """The status features need migration 0014. Until it has been run they must not get in the way of the real work."""
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        if what not in _missing_warned:
            _missing_warned.add(what)
            print(f"  ({what} not saved: {e!r}. Run supabase/migrations/0014_scanner_status.sql to turn this on.)")


def set_progress(job_ids: list[int], text: str) -> None:
    """A short note on the job(s) being worked on, which the app shows next to the bar ("Reading the pages, 2 of 3")."""
    for jid in job_ids:
        _quietly("job progress", lambda jid=jid: sb.table("jobs").update({"progress": text[:200]}).eq("id", jid).execute())


def beat() -> None:
    """One heartbeat: 'seen just now', and what the scanner is doing."""
    from datetime import datetime, timezone

    _quietly("scanner heartbeat", lambda: sb.table("worker_status").upsert(
        {"id": 1, "last_seen": datetime.now(timezone.utc).isoformat(), "activity": _activity["text"]}).execute())


def heartbeat_loop() -> None:
    """Tells the app every 15 seconds that the scanner is running (and what it is doing), from its own thread so it keeps going
    during a long reading. If the app stops hearing it, it says the scanner looks offline."""
    while True:
        beat()
        time.sleep(15)


def process(job: dict) -> None:
    score = sb.table("scores").select("*").eq("id", job["score_id"]).single().execute().data
    set_activity(f"Scanning “{score.get('title', 'a score')}”")
    set_progress([job["id"]], "Reading the photos")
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

    t_all = time.perf_counter()
    with tempfile.TemporaryDirectory() as tmp:
        workdir = Path(tmp)
        pages = []
        t0 = time.perf_counter()
        for i, p in enumerate(score["page_paths"]):
            dest = workdir / f"page-{i + 1}{Path(p).suffix}"
            dest.write_bytes(sb.storage.from_("scans").download(p))
            pages.append(dest)
        t_download = time.perf_counter() - t0
        t0 = time.perf_counter()
        xml, warning = run_omr(
            pages, score["layout"], score["has_piano"], score["title"],
            staves_per_system=score.get("staves_per_system"),  # absent until migration 0005; None is fine
        )
        t_read = time.perf_counter() - t0
        t0 = time.perf_counter()
        set_progress([job["id"]], "Checking every bar")
        kept: list[tuple[str, str]] = []
        xml = auto_fix(xml, pages, score, readings_out=kept)
        remember_readings(score, kept)  # a later re-read of a bar can use these instead of reading the photos again
        t_check = time.perf_counter() - t0

    t0 = time.perf_counter()
    out_path = f"{score['owner_id']}/{score['id']}/score.musicxml"
    sb.storage.from_("scores").upload(out_path, xml.encode(), {"content-type": "application/xml", "upsert": "true"})
    # A warning (e.g. mismatched measure counts) is kept in `error` while the score is in 'review'.
    sb.table("scores").update({"musicxml_path": out_path, "status": "review", "error": warning}).eq("id", score["id"]).execute()
    sb.table("jobs").update({"status": "done"}).eq("id", job["id"]).execute()
    print(f"  [time] scan finished in {time.perf_counter() - t_all:.0f}s: photos {t_download:.0f}s, reading {t_read:.0f}s, "
          f"bar check {t_check:.0f}s ({len(kept)} extra reading{'s' if len(kept) != 1 else ''}), saving {time.perf_counter() - t0:.0f}s")

    if DELETE_PHOTOS_AFTER_OMR:
        sb.storage.from_("scans").remove(score["page_paths"])
        sb.table("scores").update({"page_paths": []}).eq("id", score["id"]).execute()


# The fresh readings of a score's pages, kept for the next re-read of that score: reading the pages is almost all of the time a
# re-read takes (30 to 40 seconds a page, three ways), and the photos do not change, so a second bar costs only a moment.
_READINGS: dict[tuple, list[tuple[str, str]]] = {}
_KEEP_SCORES = 3


def _readings_key(score: dict) -> tuple:
    return (score["id"], tuple(score["page_paths"]), score.get("layout"), score.get("staves_per_system"))


def remember_readings(score: dict, readings: list[tuple[str, str]]) -> None:
    """Keeps fresh readings of a score's pages (for example the ones the end-of-scan check made) for later re-reads of its bars."""
    if not readings:
        return
    key = _readings_key(score)
    have = _READINGS.pop(key, [])
    _READINGS[key] = have + [r for r in readings if r[0] not in {label for label, _ in have}]
    while len(_READINGS) > _KEEP_SCORES:
        _READINGS.pop(next(iter(_READINGS)))


def read_pages_again(score: dict, on_step=None) -> list[tuple[str, str]]:
    """The score's photos read in three different ways (see omr.VARIANTS). Readings kept from earlier (from the end-of-scan check,
    or from an earlier re-read) are used as they are; only the ones still missing are made. `on_step(text)` says what is happening."""
    wanted = VARIANTS[:3]
    have = {label: xml for label, xml in _READINGS.get(_readings_key(score), [])}
    missing = [(label, variant) for label, variant in wanted if label not in have]
    if not missing:
        print("  using the readings kept from last time")
    else:
        t0 = time.perf_counter()
        made: list[tuple[str, str]] = []
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            pages = []
            for i, p in enumerate(score["page_paths"]):
                dest = workdir / f"page-{i + 1}{Path(p).suffix}"
                dest.write_bytes(sb.storage.from_("scans").download(p))
                pages.append(dest)
            for n, (label, variant) in enumerate(missing, 1):
                if on_step:
                    on_step(f"Reading the pages again ({n} of {len(missing)}: {label})")
                try:
                    xml, _ = run_omr(pages, score["layout"], score["has_piano"], score["title"],
                                     staves_per_system=score.get("staves_per_system"), variant=variant)
                except Exception as e:  # noqa: BLE001 - one bad reading must not stop the others
                    print(f"  reading '{label}' failed: {e}")
                    continue
                made.append((label, xml))
        remember_readings(score, made)
        have.update(dict(made))
        print(f"  [time] {len(made)} new reading{'s' if len(made) != 1 else ''} of the pages made in {time.perf_counter() - t0:.0f}s")
    return [(label, have[label]) for label, _ in wanted if label in have]


MAX_CLOSEUP_BARS = 8  # each close-up is a read of its own, so a long list gets them for the first few bars only


def make_closeups(score: dict, current: str, bars: list[int], on_step=None) -> dict[int, list[tuple[str, str]]]:
    """For each bar on the list (up to MAX_CLOSEUP_BARS), readings of a close-up picture of just that bar (see choir_omr.closeup).
    A bar that can't be found on the photos with confidence gets none and is judged by the ordinary readings alone."""
    from omr import run_homr

    out: dict[int, list[tuple[str, str]]] = {}
    t0 = time.perf_counter()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            workdir = Path(tmp)
            pages = []
            for i, p in enumerate(score["page_paths"]):
                dest = workdir / f"page-{i + 1}{Path(p).suffix}"
                dest.write_bytes(sb.storage.from_("scans").download(p))
                pages.append(dest)
            for n, bar in enumerate(bars[:MAX_CLOSEUP_BARS], 1):
                if on_step:
                    on_step(f"Looking closely at bar {bar} ({n} of {min(len(bars), MAX_CLOSEUP_BARS)})")
                made = closeup_readings(current, pages, bar, run_homr, workdir, log=print)
                if made:
                    out[bar] = made
    except Exception as e:  # noqa: BLE001 - the ordinary re-read still works without close-ups
        print(f"  close-ups skipped: {e}")
    print(f"  [time] close-ups for {len(out)} of {min(len(bars), MAX_CLOSEUP_BARS)} bars in {time.perf_counter() - t0:.0f}s")
    return out


def process_rereads(first: dict) -> None:
    """People asked for bars to be read again. Everything waiting for the same score is taken together: the pages are read once
    (or not at all, when the last readings are still kept), every bar is judged against them, and the music file is saved once."""
    jobs = [first]
    waiting = (sb.table("jobs").select("*").eq("score_id", first["score_id"]).eq("kind", "fix_bar").eq("status", "queued")
               .order("id").execute().data or [])
    for j in waiting:
        if not (j.get("payload") or {}).get("force"):
            continue
        got = sb.table("jobs").update({"status": "running"}).eq("id", j["id"]).eq("status", "queued").execute().data
        if got:
            jobs.append(got[0])
    jobs.sort(key=lambda j: j["id"])
    print(f"  re-reading {len(jobs)} bar{'s' if len(jobs) != 1 else ''} together")
    ids = [j["id"] for j in jobs]
    set_activity(f"Re-reading {len(jobs)} bar{'s' if len(jobs) != 1 else ''}")
    set_progress(ids, "Starting")
    try:
        score = sb.table("scores").select("*").eq("id", first["score_id"]).single().execute().data
        if not score.get("musicxml_path"):
            raise OmrError("This score has no music to fix yet.")
        prefix = f"{score['owner_id']}/{score['id']}/"
        if any((not str(p).startswith(prefix)) or ".." in str(p) for p in score["page_paths"]):
            raise OmrError("This scan's photo list doesn't match its owner, so it was not read.")
        if not score["page_paths"]:
            raise OmrError("The original photos were deleted, so there is nothing to re-read. Scan the page again.")
        current = sb.storage.from_("scores").download(score["musicxml_path"]).decode("utf-8")
        readings = read_pages_again(score, on_step=lambda text: set_progress(ids, text))
        if not readings:
            raise OmrError("The pages couldn't be read again. Try again in a moment.")
        requests = [(str((j.get("payload") or {}).get("part", "")), int((j.get("payload") or {}).get("bar", 0))) for j in jobs]
        closeups = make_closeups(score, current, sorted({b for _, b in requests}), on_step=lambda text: set_progress(ids, text))
        set_progress(ids, "Comparing the new readings with the score")
        result_xml, results = reread_bars(current, readings, requests, closeups)
        previous = None
        if result_xml is not None:
            set_progress(ids, "Saving the changed music")
            # A new file name each time: storage keeps files cached, so overwriting the old one could show stale music.
            out_path = f"{score['owner_id']}/{score['id']}/score-{int(time.time())}.musicxml"
            sb.storage.from_("scores").upload(out_path, result_xml.encode(), {"content-type": "application/xml"})
            sb.table("scores").update({"musicxml_path": out_path}).eq("id", score["id"]).execute()
            previous = score["musicxml_path"]  # kept, so "Undo" can bring it back
        for n, (j, (changed, message)) in enumerate(zip(jobs, results)):
            update: dict = {"status": "done", "result": message[:500]}
            if previous is not None and n == len(jobs) - 1:
                # Undo belongs to the last request of the lot, and takes back the whole lot
                update["payload"] = {**(j.get("payload") or {}), "previous_path": previous}
                if len(jobs) > 1:
                    update["result"] = (message + " (Undo takes back all of these.)")[:500]
            sb.table("jobs").update(update).eq("id", j["id"]).execute()
    except Exception as e:  # noqa: BLE001 - the others in the lot must not be left "running" for good
        text = str(e) if isinstance(e, OmrError) else "Something went wrong while reading this score. Try again."
        for j in jobs[1:]:
            fail(j, text)
        raise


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
        variants = VARIANTS[:3] if force else VARIANTS
        set_activity(f"Checking bar {bar}")
        for n, (label, variant) in enumerate(variants, 1):
            set_progress([job["id"]], f"Reading the pages again ({n} of {len(variants)}: {label})")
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
            if (job.get("payload") or {}).get("force"):
                process_rereads(job)  # a person's request, taken together with the others waiting for this score
            else:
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


def drain(budget_seconds: float, idle_text: str = "Waiting for work") -> int:
    """Works through the waiting jobs until none are left or the time budget is used up. Returns how many were done.
    This is the on-call version (GitHub Actions): it runs only while there is work, and tells the app it is there while it does."""
    threading.Thread(target=heartbeat_loop, daemon=True).start()
    deadline = time.time() + budget_seconds
    done = 0
    claimed: dict[int, int] = {}
    while time.time() < deadline:
        set_activity(idle_text)
        job = sb.rpc("claim_job").execute().data
        if not job or not job.get("id"):
            break
        # A scan is queued the moment it is added, before its photos have finished uploading; process() puts it back and tries
        # again. If the photos never arrive (the upload was abandoned) stop after about 7 minutes instead of looping for the whole run.
        claimed[job["id"]] = claimed.get(job["id"], 0) + 1
        if claimed[job["id"]] > 40:
            fail(job, "The photos never finished uploading. Try scanning it again.")
            continue
        run_one(job)
        done += 1
    set_activity(idle_text)
    beat()  # the last word before this run ends
    return done


def main() -> None:
    print("worker started; reading pages with homr and the free checks (no paid services)")
    threading.Thread(target=heartbeat_loop, daemon=True).start()
    while True:
        set_activity("Waiting for work")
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
