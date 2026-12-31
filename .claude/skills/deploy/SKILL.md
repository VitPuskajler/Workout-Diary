---
name: deploy
description: Push Workout Diary to GitHub and deploy it to PythonAnywhere end to end (push, pull on the server, reload, verify). Use only when the user asks to deploy, push live, or "push on pythonanywhere".
---

# Deploy to PythonAnywhere

The user expects the whole chain done by Claude: push + pull + reload + verify.
Do not ask them to push or pull by hand. Only start it when they ask.

## 1. Before pushing
- `git status`: the work must be committed. Uncommitted changes never go live.
- Confirm the user has already given their verdict on the TEST instance
  (new features are tested there first). If unsure, ask once.
- List any `temp/add_*.py` migration that is new since the live commit
  (`git diff --name-only origin/main -- temp/`). Those are NOT run by deploy.

## 2. Push
`origin` is HTTPS without credentials, so a plain push fails. Use the SSH URL
(leaves the remote config alone):

    git push git@github.com:VitPuskajler/Workout-Diary.git main

Never force-push. Never push another branch to main.

## 3. Deploy
    ~/projects/.config/pa_deploy.sh              # pull + reload
    ~/projects/.config/pa_deploy.sh --no-reload  # pull only

It sends `git pull --ff-only` to the server console through the PythonAnywhere
API, waits until the server shows the commit GitHub has, and only then reloads.
The API token lives next to the script. Never print it.

Exit codes:
- 0: done.
- 3: "Console not started" (HTTP 412). The API cannot start a console. Open the
  console's `/frame/` URL (printed by the script) in the browser, wait ~15 s,
  rerun the script.
- 1: pull did not reach the expected commit, or reload failed. Read the output.
  Do not reload by hand to "make it work".

## 4. Verify
- If a static file changed:
  `curl -s https://vito.pythonanywhere.com/static/<path> | grep <new symbol>`
- If only Python changed: hit a new route unauthenticated; expect 302
  (login_required) instead of 404.
- The Reload button can read "disabled" for a while after the call. That is
  the reload running, so verify with curl.

## 5. Migrations
For each new `temp/add_*.py`, tell the user it must be run once on
PythonAnywhere (server console: `cd ~/Workout-Diary && python temp/<script>.py`).
Run it only when they say so, and take a DB backup first.

## Fallbacks and pitfalls
- No API / script broken: browser deploy through Claude in Chrome (server
  console `git pull`, then Web tab -> Reload). The user must be logged in as
  the right PythonAnywhere account. Never type their password. If the browser
  is on a different account (every /user/... URL gives 403), stop and ask them
  to log in.
- No browser connected (e.g. user is away from the PC): say so straight away.
  The push can still be done; give the phone steps (console `git pull`, Web
  tab -> Reload) or wait.
- Typing into the console before the bash prompt appears is lost.
