"""One-off migration: activities outside the gym.

  - workouts.kind (text, NULL)   "activity" marks a plan day spent on an
                                 activity (a swim, a run...), NULL a gym day
  - activity_entries (table)     the activities logged - ActivityEntry in
                                 models/models.py, the catalog in
                                 workout_management/activities.py

Locally `python server.py` creates the table on its own (db.create_all()), but
not the column, and the app on PythonAnywhere never runs that - so run this
there BEFORE reloading the app, or Create Workout and Training Session fail.

Safe to run twice.

    python temp/add_activities.py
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
        columns = [row[1] for row in conn.execute("PRAGMA table_info(workouts)")]
        if "kind" in columns:
            print("workouts.kind already present")
        else:
            conn.execute("ALTER TABLE workouts ADD COLUMN kind VARCHAR(10)")
            print("workouts.kind added")

        if conn.execute("PRAGMA table_info(activity_entries)").fetchall():
            print("activity_entries table already present")
        else:
            conn.execute("""CREATE TABLE activity_entries (
\tactivity_entry_id INTEGER NOT NULL,
\tuser_id INTEGER NOT NULL,
\tsession_id INTEGER NOT NULL,
\tactivity VARCHAR(20) NOT NULL,
\tvariant VARCHAR(20),
\tname VARCHAR(60),
\tduration_s INTEGER,
\tdistance_m INTEGER,
\televation_m INTEGER,
\tclimbs INTEGER,
\tgrade VARCHAR(10),
\trpe FLOAT,
\tavg_hr INTEGER,
\tmax_hr INTEGER,
\tnotes VARCHAR(500),
\tlogged_at DATETIME NOT NULL,
\tstarted_at DATETIME,
\tPRIMARY KEY (activity_entry_id),
\tFOREIGN KEY(user_id) REFERENCES users (user_id),
\tFOREIGN KEY(session_id) REFERENCES sessions (session_id)
)""")
            conn.execute("CREATE INDEX ix_activity_entries_user_id ON activity_entries (user_id)")
            conn.execute("CREATE INDEX ix_activity_entries_session_id ON activity_entries (session_id)")
            print("activity_entries table created")
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    main()
