"""Runs the PINNED homr (see README.md). Configuration by environment variables:

  HOMR_PYTHON  path to the Python interpreter of the environment that has homr's dependencies installed
  HOMR_SRC     path to the unpacked homr source folder (the one that contains the `homr` package and the downloaded models)

homr is AGPL-3.0: if this runs as a network service, the people using it are owed the source of any modified version.
"""
import os
import subprocess
from pathlib import Path

PINNED_COMMIT = "412ec80a2f08d42f42416e84b6bbd213055c74df"


def clean_env(**extra) -> dict:
    """The environment to give homr: ours minus every database setting. homr and its many dependencies are other people's code,
    so they get no chance to read the service key (a leaked key is full access to the database)."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("SUPABASE", "ANTHROPIC", "GITHUB_TOKEN", "ACTIONS_"))}
    env.update(extra)
    return env


def _cfg():
    py, src = os.environ.get("HOMR_PYTHON"), os.environ.get("HOMR_SRC")
    if not py or not src:
        raise RuntimeError("Set HOMR_PYTHON and HOMR_SRC (see README.md).")
    return Path(py), Path(src)


def run_homr(image_path, timeout=900):
    """Reads one page image. Returns the MusicXML text, or None if homr produced nothing.
    The .musicxml (and a debug image) are written next to the image, so pass a copy in a work folder."""
    py, src = _cfg()
    image_path = Path(image_path)
    env = clean_env(PYTHONPATH=str(src))
    subprocess.run([str(py), "-c", "from homr.main import main; main()", "--no-title", str(image_path)],
                   capture_output=True, timeout=timeout, env=env, cwd=str(src))
    xml = image_path.with_suffix(".musicxml")
    teaser = Path(str(image_path.with_suffix("")) + "_teaser.png")
    if teaser.exists():
        teaser.unlink()
    return xml.read_text(encoding="utf-8") if xml.exists() else None
