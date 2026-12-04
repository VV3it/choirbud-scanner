"""Try the OMR pipeline on local photos without Supabase.
    python run_local.py page1.jpg [page2.jpg ...] --layout satb_4staff [--piano] [--staves N] [--out result.musicxml]

--staves is the number of staves in one system, for layouts that don't imply it (open_score, custom).
Set HOMR_PYTHON and HOMR_SRC first to use the pinned homr (see the README); otherwise it uses the PyPI homr.
"""
import argparse
from pathlib import Path

from omr import OmrError, run_omr_in_tempdir

ap = argparse.ArgumentParser()
ap.add_argument("images", nargs="+", type=Path)
ap.add_argument("--layout", default="satb_4staff")
ap.add_argument("--piano", action="store_true")
ap.add_argument("--staves", type=int, default=None, help="staves per system (open_score / custom layouts)")
ap.add_argument("--title", default="Test score")
ap.add_argument("--out", type=Path, default=Path("result.musicxml"))
a = ap.parse_args()

try:
    xml, warning = run_omr_in_tempdir(a.images, a.layout, a.piano, a.title, staves_per_system=a.staves)
except OmrError as e:
    raise SystemExit(f"FAILED (user-facing): {e}")
a.out.write_text(xml, encoding="utf-8")
print(f"wrote {a.out} ({len(xml)} bytes)")
print("warning:", warning or "none")
