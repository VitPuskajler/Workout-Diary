---
name: test-instance
description: Refresh and restart the Workout Diary TEST instance (working tree on a fresh copy of the live PythonAnywhere DB, shared over Tailscale) so the user can try a new feature before it is pushed. Use after building or changing a feature, or when the user asks to test, refresh, or "put it on test".
---

# TEST instance

The user tries new features themselves, on real data, before anything goes to
GitHub or PythonAnywhere. Push and deploy only after their verdict (see the
`deploy` skill).

What it is:
- A systemd user service `workout-test` that serves the WORKING TREE of this
  repo on 127.0.0.1:5078 (no debugger, no login shortcut: the user logs in
  with a real account). Uncommitted changes are therefore visible on it.
- Shared on the tailnet only, over HTTPS port 8443, through `tailscale serve`.
  The script prints the URL.

## Refresh (before EVERY test round)
    ~/projects/.config/workout_test_refresh.sh

It does, in order:
1. stops the service;
2. `tools/download_db.py --replace`: downloads the live DB through the backup
   API and makes it the local `instance/workout.db` (the previous local DB is
   copied aside first);
3. runs every `temp/*.py` that is not in the commit live on GitHub `main`
   (these are the migrations the live app does not have yet);
4. starts the service and waits for HTTP.

Never assume the local DB is current. Never skip the download.

## After it
- Check the last line says `test instance up (HTTP 200` or 302. Any other
  code: look at `journalctl --user -u workout-test -n 50`, don't report "ready".
- Tell the user it is ready, what to try, and which migrations ran.
- A code change in templates reloads by itself (`TEMPLATES_AUTO_RELOAD`).
  A change in Python needs `systemctl --user restart workout-test`. The DB
  is not touched by a plain restart.

## Pitfalls
- The refresh overwrites local data written during the previous test round.
  Warn the user if they may still need it.
- If the download fails with an auth error, the backup token in
  `instance/backup_token` is out of date (see the docstring of
  `tools/download_db.py` for how to create a new one). Never print the token.
- The `tailscale serve` rule needs sudo, so the user sets it up. Only if the
  URL does not open at all, ask them to run:
  `tailscale serve --bg --https=8443 http://127.0.0.1:5078`
- Phone view: the user tests in the PC browser with devtools phone emulation.
