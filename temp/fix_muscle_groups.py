"""One-off data change: exercises in the wrong muscle group, and a Biceps group.

The JEFIT list the catalogue came from lists a curl twice, once under back and
once under biceps. The import kept one row per name and back won, so there was
no Biceps group at all and every curl showed as Back.

  1. curls -> biceps: every visible back exercise whose name has "curl" or
     "bicep" (Deadlift to Bicep Curl stays back), plus Dumbbell Hammer Curl
     (it was under forearm). Reverse curls under forearm stay there.
  2. the other exercises in a plainly wrong group (MOVES)

Only exercises.muscle_group changes; sets, plans and history keep pointing at
the same exercise.

Safe to run twice. Without --apply it only prints what it would do. With
--apply it first copies the database to instance/workout.db.bak-<timestamp>,
then makes the changes in one transaction.

    python temp/fix_muscle_groups.py            # dry run
    python temp/fix_muscle_groups.py --apply    # make the changes
"""
import os
import re
import shutil
import sqlite3
import sys
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "instance", "workout.db")

CURL = re.compile(r"curl|bicep", re.I)
CURL_STAYS_BACK = {"Deadlift to Bicep Curl"}

# name -> new muscle group
MOVES = {
    "Dumbbell Hammer Curl": "biceps",
    # abs
    "Alternating Leg Bridge": "glutes",
    "Bench Hip Thrust": "glutes",
    "Stability Ball Bridge": "glutes",
    "Stability Ball Cross-Leg Bridge": "glutes",
    "Stability Ball One-Arm Bridge": "glutes",
    "Stability Ball Single-Leg Bridge": "glutes",
    "Stability Ball Walking Lunge": "upper_legs",
    "Stability Ball Hamstring Stretch": "upper_legs",
    # back
    "Cable Rope Face Pull": "shoulders",
    "Pelvic Tilt to Glute Bridge": "glutes",
    "Reverse Lunge Crossover": "upper_legs",
    "Stability Ball Full Body Plank": "abs",
    "Stability Ball Shoulder Flexion": "shoulders",
    # triceps
    "Band Reverse Fly": "shoulders",
    "Dumbbell Rotational Bench Press": "chest",
    "Medicine Ball Chest Throw (Supine)": "chest",
    # shoulders
    "Barbell Frankenstein Squat": "upper_legs",
    "Side Wrist Pull": "forearm",
    # glutes <-> upper legs
    "Machine Hip Abduction": "glutes",
    "Hip Adduction": "upper_legs",
    "Barbell Lateral Lunge": "upper_legs",
    "Smith Machine Split Squat": "upper_legs",
    "Machine Single-Leg Press": "upper_legs",
}


def plan(conn):
    rows = conn.execute("SELECT exercise_id, exercise_name, muscle_group FROM exercises").fetchall()
    changes = []
    for ex_id, name, group in rows:
        new = MOVES.get(name)
        if new is None and group == "back" and CURL.search(name) and name not in CURL_STAYS_BACK:
            new = "biceps"
        if new and new != group:
            changes.append((ex_id, name, group, new))
    names = {name for _, name, _ in rows}
    missing = sorted(set(MOVES) - names)
    return changes, missing


def main():
    do_apply = "--apply" in sys.argv[1:]
    if not os.path.exists(DB_PATH):
        sys.exit(f"No database at {DB_PATH}")
    conn = sqlite3.connect(DB_PATH)
    changes, missing = plan(conn)
    for _, name, old, new in changes:
        print(f"  {name}: {old} -> {new}")
    print(f"\n{len(changes)} exercises to move"
          f" ({sum(1 for c in changes if c[3] == 'biceps')} to biceps).")
    if missing:
        print("Not in the database (skipped):", ", ".join(missing))
    if not changes:
        print("Nothing to do.")
        return
    if not do_apply:
        print("\nDry run. Run with --apply to do it.")
        return
    conn.close()
    backup = f"{DB_PATH}.bak-{datetime.now():%Y%m%d-%H%M%S}"
    shutil.copy2(DB_PATH, backup)
    print(f"\nBackup: {backup}")
    conn = sqlite3.connect(DB_PATH)
    with conn:
        conn.executemany("UPDATE exercises SET muscle_group = ? WHERE exercise_id = ?",
                         [(new, ex_id) for ex_id, _, _, new in changes])
    print("Done.")


if __name__ == "__main__":
    main()
