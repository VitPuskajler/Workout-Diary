# Workout Diary (Workout Periodization)

Flask + SQLAlchemy + SQLite web app for planning and logging periodized training.
Live: PythonAnywhere. Repo: github.com/VitPuskajler/Workout-Diary, branch `main`.

## Run locally
- `.venv/bin/python server.py` (Flask dev server, `debug=True`, default port 5000).
- The `app.run(debug=True)` in `server.py` only runs when started directly;
  PythonAnywhere loads `app` through WSGI, so it never executes there.
- `.venv-py312-old/` is an old, untracked venv. Ignore it.

## Layout
- `server.py`: routes, login, app setup (~2.7k lines)
- `workout_management/workout_management.py`: most of the logic (~6.5k lines). Search it, don't read it whole.
- `workout_management/activities.py`, `progressions.py`, `units.py`: smaller domain modules
- `models/models.py`: DB models
- `templates/` (partials in `templates/partials/`), `static/` (css, js, icons, manual)
- `translations/sk.json`, `translations/cs.json`
- `data/*.json`: exercise names, icons, mesocycle templates
- `tools/`: checks and generators (see below)
- `temp/add_*.py`: one-off DB migrations (see Database)
- `instance/`: local DB, backups, secrets. Gitignored, never commit, never print.
- `_to_delete/`: junk lock files, ignore.

## Translations (the most common source of mistakes)
- English is the source text in the code. UI strings are wrapped in
  `_("...")` (templates, server.py), `tr("...")` (workout_management),
  `wdT("...")` (static/js), `_n(count, "one", "many")` for plurals.
- Every new or changed string needs an entry in BOTH `sk.json` and `cs.json`.
  Plural entries are a list of three forms.
- Check: `python tools/check_translations.py` (reports missing / plural / unused).

## Database
- No migration framework. Every schema change = a new idempotent script
  `temp/add_<thing>.py`, run once locally AND once on PythonAnywhere.
  Mention it when deploying.
- Timestamps are naive UTC.
- Never treat the local DB as current. Download a fresh copy of the live DB
  first (`tools/download_db.py`).

## Checks and hooks
- `.claude/settings.json` has a PreToolUse hook on `git *` that runs
  `tools/pre_commit_ui_check.py`: translation check + UI check
  (PC, Android, iPhone) before a commit that touches templates/static/
  translations/server.py/workout_management. If it blocks, fix the cause,
  don't bypass it.
- It also reminds you to refresh the Manual screenshots
  (`tools/make_manual_shots.py`) when a page's look changes.

## Workflow
- New features are tried on the TEST instance (fresh copy of the live DB)
  before push/deploy. Push and deploy only after the user's verdict.
- Independent Haiku review (subagent, high effort, one exchange per unit)
  only when the user asks for it.

## Conventions
- UI text is Slovak/Czech first. Keep the user's terminology.
- Make only the requested change. Improvement ideas go in a separate list afterwards.
- Commits: short, descriptive, user-facing wording
  ("Progress: Copy all no longer turns blank white when tapped").
