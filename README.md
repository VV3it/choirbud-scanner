# Choirbud scanner (the homr reading pipeline)

This is the part of Choirbud that turns a photo of sheet music into MusicXML. It reads each page with
[homr](https://github.com/liebharc/homr) (pinned build, model 566) and adds free repairs on top: staff counting and system
splitting with computer vision, a tenor octave rule, time-signature repair, barline and rest repairs, accidental signs, and a bar
check that re-reads bars whose notes don't add up. It calls no paid service.

The web app, the accounts and the music library are **not** here. They live in a separate private project. This repository only
reads scans that are waiting in the app's job queue and writes the finished music back.

## How it runs

A GitHub Actions workflow (`.github/workflows/scan.yml`) runs about every 5 minutes:

1. It asks the database whether any scan is waiting. If not, it stops after a few seconds.
2. If one is, it installs homr (kept between runs) and runs `python drain.py`, which reads every waiting scan and exits.

Secrets (the database address and its service key) are stored as **GitHub Actions secrets**, never in this code.

## Setup (once)

1. Create this repository on GitHub as **public** (the free unlimited Actions minutes are for public repositories).
2. In the repository: Settings, Secrets and variables, Actions, add two repository secrets:
   - `SUPABASE_URL`: your Supabase project address.
   - `SUPABASE_SERVICE_ROLE_KEY`: the **service role** key. It has full access to your data, so it must only ever go here.
3. Settings, Actions, General: under "Fork pull request workflows" choose "Require approval for all outside collaborators".
4. Actions tab, "Read waiting scans", **Run workflow** to test it. The first run installs homr and takes several minutes.

## Starting it the moment a scan is added

GitHub's own schedule is slow (often one run every 1 to 2 hours), so the database starts the workflow itself when a scan or re-read is
queued. This is set up in the app's database (migration `0016_start_scanner_on_new_job.sql`): a trigger asks GitHub to "Run workflow"
for `scan.yml`, with a token that can **only start workflows in this repository**. It costs nothing.

1. GitHub, Settings (your account), Developer settings, Personal access tokens, **Fine-grained tokens**, Generate new token.
   Name: `choirbud scanner starter`. Expiration: 1 year (put a reminder in your calendar). Repository access: **Only select
   repositories**, then `choirbud-scanner`. Repository permissions: **Actions: Read and write** (leave everything else on "No access";
   Metadata read-only is added automatically). Generate, and copy the token. GitHub shows it once.
2. In Supabase, SQL Editor: run migration 0016 (it only prepares the trigger), then in a **separate** query run
   `select vault.create_secret('PASTE-THE-TOKEN-HERE', 'github_dispatch_token', 'starts the scanner when a scan is queued');`
   with your token in place of the text. Do not save the token in a file or send it to anyone.
3. Scan something in the app. In this repository's Actions tab a run should appear within about 10 seconds.

The token cannot read or change code, but it can start runs, so treat it like a key: if it leaks, delete it on GitHub and make a new one.
The scheduled run stays as a backup in case a start request is lost.
## The homr model files

The pinned homr build needs model 566, and homr's own download page no longer offers it. This repository therefore keeps the five
model files (about 135 MB, SHA-256 in `scripts/setup_homr.sh`) as the release asset `homr-models-566.zip` under the release
`models-566`. The models are homr's, under AGPL-3.0, the same licence as the code that runs them. Setup (once):
Releases, Draft a new release, tag `models-566`, attach `homr-models-566.zip`, Publish.

## Things to know

- **Speed.** Scheduled runs are often a few minutes late, and the first run after the cache expires reinstalls homr (about 5 minutes).
  A scan can wait 5 to 15 minutes. Open the Actions tab and press "Run workflow" to read waiting scans right away.
- **Public logs.** The workflow logs of a public repository are public. `QUIET_LOGS=true` keeps score ids out of them. Photos and
  music are never printed.
- **Scheduled runs stop after 60 days without any commit** to the repository (GitHub's rule). Push a small change now and then, or
  re-enable the workflow in the Actions tab.
- **Running it on your own computer** still works: copy `.env.example` to `.env`, set the homr paths, and run `python worker.py`.
  To try it on photos without a database: `python run_local.py page1.jpg --layout satb_4staff`.
- **This is now the only copy of the worker.** The app's repository (private) keeps only the web app and the database scripts.
- **homr and its models are AGPL-3.0.** Keeping this source public is how people using the service are offered the source of any
  modified version. This repository is licensed under the GNU Affero General Public License v3.0 (see `LICENSE`).

## Security notes

- The service key is given only to the two workflow steps that need it, and homr (other people's code) is started with every
  database setting removed from its environment (`clean_env`, tested in `test_clean_env.py`).
- The workflow has no `pull_request` or `pull_request_target` trigger, so a stranger's pull request never runs with the secrets.
- The service key has full access to the database. If it ever appears in a log, a commit or a message, replace it in Supabase
  (Project Settings, API) and in the repository secrets straight away.
- Report a security problem by emailing the owner, not by opening a public issue.

## Tests

```
python -m unittest test_clean_env test_barfix test_octave_rule test_staves test_accidentals test_split_measures test_extra_rests test_missed_barlines test_mixed_systems test_orientation test_preprocess test_barcrop
```

The harness that measured this pipeline (50 new pages, each stage's effect) is not part of this repository.

## Licence

Copyright (C) 2026 VV3it. This program is free software: you can redistribute it and/or modify it under the terms of the GNU Affero General Public License, version 3, as published by the Free Software Foundation. It is distributed without any warranty. If you run a modified version as a service that other people use, the AGPL requires you to offer them its source. homr and its model files, which this project downloads and runs, are also AGPL-3.0.
