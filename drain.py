"""Reads every waiting scan, then exits. This is what the GitHub Actions workflow runs (see .github/workflows/scan.yml).

    python drain.py            # works for up to DRAIN_SECONDS (default 3000), then stops starting new scans

Settings come from environment variables: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY, HOMR_PYTHON, HOMR_SRC (see README.md).
While it works it tells the app what it is doing (the "scanner status" line), exactly as the always-on worker does.
"""
import os

import worker

if __name__ == "__main__":
    done = worker.drain(float(os.environ.get("DRAIN_SECONDS", "3000")), idle_text="On call · starts when a scan is added")
    print(f"finished: {done} job(s) done")
