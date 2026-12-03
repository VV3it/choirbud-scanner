Vendored from the evaluation harness (omr_eval/adoption/choir_omr) on 2026-11-24. postprocess.py was UPDATED on 2026-11-24 (octave rule now works per clef region: it no longer shifts music that homr already read with an 8 clef, which had produced octave errors when one system of a staff was read plain and the next with the 8). Other files unchanged.

- homr is pinned to commit 412ec80a2f08d42f42416e84b6bbd213055c74df (model 566). Do not use the PyPI release.
- homr and its models are AGPL-3.0. If the worker runs as a service, the people using it are owed the source of any
  modified version. No commercial license exists.
- The harness copy is the source of truth for accuracy work; copy changes back here deliberately, after re-running its test set.


- 2026-11-29: cv_staves.py (automatic photo orientation: auto_orient), pipeline.py (turns sideways photos upright; reads groups of staves separately when a page mixes systems with different staff counts) and systems.py (split_by_groups) were updated from the harness.

- 2026-11-29 (after the first real-photo grading): postprocess.py gained add_accidentals_xml (homr writes pitches but never the printed accidental signs, so the viewer hid every sharp/flat/natural outside the key signature); pipeline.py applies it. omr.merge() in the worker calls it on the finished score.
