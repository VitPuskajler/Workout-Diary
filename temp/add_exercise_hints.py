"""One-off migration: the exercise_hints table behind the "i" by the
exercise's name on Training Session - a note to self for the exercise's
next sets, blue (tip) or red (warn), until ticked off.

Locally `python server.py` creates it on its own (db.create_all()), but the
app on PythonAnywhere never runs that - so run this there BEFORE reloading
the app, or /training_session fails. No other table is touched. Matches
ExerciseHint in models/models.py.

Safe to run twice.

    python temp/add_exercise_hints.py
"""
import os
import sqlite3
import sys

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "instance", "workout.db")


def main():
    if not os.path.exists(DB_PATH):
        sys.exit(f"No database at {DB_PATH}")
    conn = sqlite3.connect(DB_PATH)
    try:
        if conn.execute("PRAGMA table_info(exercise_hints)").fetchall():
            print("exercise_hints table already present")
            return
        conn.execute("""CREATE TABLE exercise_hints (
\texercise_hint_id INTEGER NOT NULL,
\tuser_id INTEGER NOT NULL,
\texercise VARCHAR(100) NOT NULL,
\ttext VARCHAR(200) NOT NULL,
\tkind VARCHAR(8) NOT NULL,
\tcreated_at DATETIME NOT NULL,
\tdone_at DATETIME,
\tPRIMARY KEY (exercise_hint_id),
\tFOREIGN KEY(user_id) REFERENCES users (user_id)
)""")
        conn.execute("CREATE INDEX ix_exercise_hints_user_id ON exercise_hints (user_id)")
        conn.commit()
        print("exercise_hints table created")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
