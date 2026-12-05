"""One-off migration: body_measurements.flexed - which of that day's
measurements were taken flexed (biceps, thighs, calves can be either; the
Measurements pop-up on /body asks each time).

A comma-separated list of field names, e.g. "biceps_left,biceps_right";
NULL / missing = relaxed. Matches BodyMeasurement.flexed in models/models.py.

Rows from before this column: the biceps were flexed (the page said
"Flexed, at the peak"), everything else relaxed - so a row with a biceps
value gets those fields marked flexed.

Run it locally and on PythonAnywhere BEFORE reloading the app (db.create_all()
never adds a column to an existing table), or /body fails. No other column or
table is touched.

Safe to run twice: it does nothing once the column is there.

    python temp/add_flexed_column.py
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
        present = [row[1] for row in conn.execute("PRAGMA table_info(body_measurements)")]
        if not present:
            sys.exit("No body_measurements table - run temp/add_body_tables.py first.")
        if "flexed" in present:
            print("body_measurements.flexed is already there - nothing to do.")
            return
        conn.execute("ALTER TABLE body_measurements ADD COLUMN flexed VARCHAR(200)")
        rows = conn.execute(
            "SELECT body_measurement_id, biceps_left, biceps_right FROM body_measurements"
        ).fetchall()
        marked = 0
        for row_id, left, right in rows:
            names = [name for name, value in (("biceps_left", left), ("biceps_right", right))
                     if value is not None]
            if names:
                conn.execute("UPDATE body_measurements SET flexed = ? WHERE body_measurement_id = ?",
                             (",".join(names), row_id))
                marked += 1
        conn.commit()
        print(f"Added body_measurements.flexed; {marked} of {len(rows)} rows have their biceps marked flexed.")
    finally:
        conn.close()


if __name__ == "__main__":
    main()
