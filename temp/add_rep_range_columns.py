"""One-off migration: the rep range of each exercise in the plan, chosen on
Create Workout ("6-12", "8-12", or the user's own).

db.create_all() never adds a column to an existing table, so this has to be
run by hand, once per database: locally, and again on PythonAnywhere BEFORE
reloading the app (Create Workout and every page reading the plan fail
without it).

  - workout_exercises.rep_min, rep_max (NULL)   NULL = not chosen, which
                                                means the default 6-12

Safe to run twice; it checks before it changes anything.

    python temp/add_rep_range_columns.py
"""
import os
import sqlite3
import sys

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "instance", "workout.db")

COLUMNS = [
    ("workout_exercises", "rep_min", "INTEGER"),
    ("workout_exercises", "rep_max", "INTEGER"),
]


def main():
    if not os.path.exists(DB_PATH):
        sys.exit(f"No database at {DB_PATH}")

    conn = sqlite3.connect(DB_PATH)
    try:
        for table, name, definition in COLUMNS:
            columns = [row[1] for row in conn.execute(f"PRAGMA table_info({table})")]
            if name in columns:
                print(f"{table}.{name} column already present - nothing to add")
            else:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")
                print(f"{table}.{name} column added ({definition})")
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    main()
