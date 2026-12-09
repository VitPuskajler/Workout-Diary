"""One-off migration: the sleep_logs table behind Sleep in Log today on /body
(Body Diary) - one row per user per day: sleep quality 1-10 and hours slept.

Locally `python server.py` creates it on its own (db.create_all()), but the
app on PythonAnywhere never runs that - so run this there BEFORE reloading
the app, or /body fails. No other table is touched. Matches SleepLog in
models/models.py.

Safe to run twice.

    python temp/add_sleep_table.py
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
        if conn.execute("PRAGMA table_info(sleep_logs)").fetchall():
            print("sleep_logs table already present")
            return
        conn.execute("""CREATE TABLE sleep_logs (
\tsleep_log_id INTEGER NOT NULL,
\tuser_id INTEGER NOT NULL,
\tslept_on DATE NOT NULL,
\tquality INTEGER,
\thours FLOAT,
\tPRIMARY KEY (sleep_log_id),
\tUNIQUE (user_id, slept_on),
\tFOREIGN KEY(user_id) REFERENCES users (user_id)
)""")
        conn.execute("CREATE INDEX ix_sleep_logs_user_id ON sleep_logs (user_id)")
        conn.commit()
        print("sleep_logs table created")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
