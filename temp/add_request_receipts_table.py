"""One-off migration: the request_receipts table - the ids of the sets
Training Session has already logged, so one sent again after the signal
dropped (static/js/liveForm.js) is not logged twice.

Locally `python server.py` creates it on its own (db.create_all()), but the
app on PythonAnywhere never runs that - so run this there BEFORE reloading
the app, or logging a set fails. No other table is touched. Matches
RequestReceipt in models/models.py.

Safe to run twice.

    python temp/add_request_receipts_table.py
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
        if conn.execute("PRAGMA table_info(request_receipts)").fetchall():
            print("request_receipts table already present")
            return
        conn.execute("""CREATE TABLE request_receipts (
\trequest_receipt_id INTEGER NOT NULL,
\tuser_id INTEGER NOT NULL,
\trequest_id VARCHAR(64) NOT NULL,
\tcreated_at DATETIME NOT NULL,
\tPRIMARY KEY (request_receipt_id),
\tUNIQUE (user_id, request_id),
\tFOREIGN KEY(user_id) REFERENCES users (user_id)
)""")
        conn.execute("CREATE INDEX ix_request_receipts_user_id ON request_receipts (user_id)")
        conn.commit()
        print("request_receipts table created")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
