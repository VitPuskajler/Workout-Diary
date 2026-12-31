"""Parity hook: Training Session <-> Intuitive Training.

The two pages do the same job (log sets, switch exercise, reorder, SSet /
Combo, the arrows, the table) and are meant to behave the same. They are two
templates, so a fix on one is easily forgotten on the other.

Wired in .claude/settings.json as a PostToolUse hook on Edit / Write /
MultiEdit. When Claude has just changed one side, this tells Claude (the AI of
the session - no second model is started) to decide, right now:

  - can the same logic go to the other page WITHOUT breaking what that page
    does on its own? Then port it (and say so in one line);
  - if not, change nothing there and print the problem to the console as a
    line starting with "PARITY:" - the user decides.

The user also sees a short note in the console (systemMessage) whenever it
fires, so a silent skip is never mistaken for "checked".

Ping-pong guard: the port itself is an edit on the other side and would
trigger the hook back. The first firing remembers which side it came from
(.git/parity_pending.json); an edit of the other side within 15 minutes is
taken as that port and does not fire again.

Reads the hook's JSON on stdin; prints the hook's JSON answer. Always exits 0 -
a hook that breaks must never block an edit.
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PENDING = os.path.join(ROOT, ".git", "parity_pending.json")
WINDOW = 15 * 60

# Which files belong to which page. The partials are Intuitive Training's own
# copies of pieces of Training Session (same markup and script, kept in step).
SIDES = {
    "training_session": ["templates/training_session.html"],
    "intuitive_training": [
        "templates/intuitive_training.html",
        "templates/partials/_plan_nav.html",
        "templates/partials/_plan_reorder.html",
        "templates/partials/_plan_table_style.html",
        "templates/partials/_exercise_picker.html",
    ],
}
NAMES = {"training_session": "Training Session", "intuitive_training": "Intuitive Training"}

GUIDE = """\
WHAT CORRESPONDS TO WHAT (Training Session -> Intuitive Training):
- title, exercise table #exercisePreview (rows, icons, SS bars), the two arrows (#wdNav), Reorder mode,
  the stopwatch's SSet / Combo, the History card with its "SS ·" tags, the Kg / Reps / RPE / Notes set table
  -> templates/intuitive_training.html and its partials/_plan_*.html (own copies, same markup and script).
- Training Session's POST handlers in server.py (_training_session_page) -> intuitive_training() in server.py.
- Two things are different ON PURPOSE - never "fix" them toward the other page:
  * Training Session runs a PLAN (days, rep ranges, levels, activities, hints, live swap without reload);
    Intuitive Training builds TODAY's list as it goes (name field + the catalog window, swipe-to-delete).
  * Their data: plan rows of a day vs. the freestyle plan named "c" (no mesocycle day, no prescribed sets).
Remember CLAUDE.md: translations in BOTH sk.json and cs.json, one request = one change."""


def side_of(path):
    rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
    for side, files in SIDES.items():
        if rel in files:
            return side, rel
    return None, rel


def main():
    try:
        event = json.load(sys.stdin)
    except Exception:
        return
    path = (event.get("tool_input") or {}).get("file_path")
    if not path:
        return
    side, rel = side_of(os.path.abspath(path))
    if side is None:
        return
    other = "intuitive_training" if side == "training_session" else "training_session"

    # The port back (see the docstring): do not fire again.
    try:
        with open(PENDING, encoding="utf-8") as fh:
            pending = json.load(fh)
    except Exception:
        pending = None
    now = time.time()
    if pending and now - pending.get("at", 0) < WINDOW and pending.get("from") != side:
        try:
            os.remove(PENDING)
        except OSError:
            pass
        return
    try:
        with open(PENDING, "w", encoding="utf-8") as fh:
            json.dump({"from": side, "at": now}, fh)
    except OSError:
        pass

    context = (
        f"PARITY CHECK. You just edited {rel} ({NAMES[side]}). {NAMES[other]} should behave the same wherever "
        f"the page's job is the same. Decide now, before going on:\n"
        f"1. Does this change belong on {NAMES[other]} too (the same logic, not a plan-only or freestyle-only part)?\n"
        f"2. If yes: can it be ported there WITHOUT breaking that page's own logic? Then port it, "
        f"and say so in one line. Do not touch anything else there.\n"
        f"3. If it cannot be done safely - or it is unclear - change nothing there and print ONE line starting with "
        f"\"PARITY:\" saying what the problem is, so the user sees it in the console and decides.\n"
        f"4. If it does not apply (a plan-only / freestyle-only thing), say nothing about it.\n"
        f"Your port is an edit of the other page; the hook will not ask again for it.\n\n" + GUIDE
    )
    print(json.dumps({
        "systemMessage": f"Parity check: {NAMES[side]} was changed - Claude checks whether {NAMES[other]} needs the same.",
        "hookSpecificOutput": {"hookEventName": "PostToolUse", "additionalContext": context},
    }, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
