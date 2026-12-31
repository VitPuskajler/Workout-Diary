---
name: update-db
description: Download the live PythonAnywhere database and make it the local instance/workout.db, so local data is 1:1 with live. Use when the user asks to update the DB, download the DB, or get the live data.
---

# Update the local DB from PythonAnywhere

Run:

    .venv/bin/python tools/download_db.py --replace

- Downloads the live DB through the backup API (saved in `instance/backups/workout-pa-<time>.db`).
- Copies the current local DB aside first (`instance/backups/workout-local-<time>.db`), then makes the download the local `instance/workout.db`.
- Does NOT run migrations and does NOT restart anything. If the TEST instance is running, it
  keeps the old DB open until restarted: use `/test-instance` for that.

## After it
- Report the user count and session count the script prints, and where the old local DB went.
- Warn once if local data written since the last download is now only in the aside copy.
- Auth error: `instance/backup_token` is out of date (see the docstring of `tools/download_db.py`).
  Never print the token.
