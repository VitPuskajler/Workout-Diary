"""Guess each plan row's rep range from what was actually lifted, for the
latest mesocycle of the given users - a starting point to correct by hand
on Create Workout, not a verdict.

For every exercise of that mesocycle's plan: the user's working sets of it
(warm-ups - under 70 % of that day's heaviest set - left out), from that
mesocycle, or from the last 40 sets anywhere when it has under 6. The range
picked is the one that holds the most of those sets (1-3, 3-5, 5-8, 8-12,
then 12-15, 15-20, 20-30 for high-rep work), ties to the one centred
nearest the median. One or two sets still decide; none at all gives the
default 8-12. Freestyle (workout "c") is not a plan and is left out.

    python tools/fit_rep_ranges.py Vito Piki            report only
    python tools/fit_rep_ranges.py Vito Piki --apply    ...and save it

Reads/writes instance/workout.db; the report also goes to
~/rep_ranges_report.txt. Run temp/add_rep_range_columns.py first.
"""
import os
import sqlite3
import statistics
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB = os.path.join(ROOT, "instance", "workout.db")
RANGES = [(1, 3), (3, 5), (5, 8), (8, 12), (12, 15), (15, 20), (20, 30)]


def working_sets(con, user_id, exercise_id, mesocycle_id):
    def fetch(where, args, limit=""):
        rows = con.execute(f"""
            select s.session_id, x.reps, coalesce(x.weight, 0)
            from exercise_entries x join sessions s on s.session_id = x.session_id
            {where} and s.user_id = ? and x.exercise_id = ? and x.reps > 0
            order by s.session_date desc, x.set_number {limit}""", (*args, user_id, exercise_id)).fetchall()
        heaviest = {}
        for sid, _, w in rows:
            heaviest[sid] = max(heaviest.get(sid, 0), w)
        return [r for sid, r, w in rows if not heaviest[sid] or w >= 0.7 * heaviest[sid]]
    reps = fetch("join session_mesocycles m on m.session_id = s.session_id where m.mesocycle_id = ?", (mesocycle_id,))
    if len(reps) < 6:
        reps = fetch("where 1 = 1", (), "limit 40")
    return reps


def best_range(reps):
    median = statistics.median(reps)
    def score(r):
        inside = sum(r[0] <= x <= r[1] for x in reps)
        return (inside, -abs((r[0] + r[1]) / 2 - median))
    return max(RANGES, key=score), median


def main():
    names = [a for a in sys.argv[1:] if not a.startswith("--")]
    apply = "--apply" in sys.argv
    con = sqlite3.connect(DB)
    out = []
    for name in names:
        user = con.execute("select user_id from users where username = ?", (name,)).fetchone()
        if not user:
            out.append(f"{name}: no such user"); continue
        meso = con.execute("select mesocycle_id, name from mesocycles where user_id = ? order by mesocycle_id desc limit 1",
                           user).fetchone()
        if not meso:
            out.append(f"{name}: no mesocycle"); continue
        out.append(f"\n== {name} - mesocycle {meso[1]!r} ==")
        rows = con.execute("""
            select we.workout_exercise_id, w.workout_name, e.exercise_id, e.exercise_name, e.is_timed, we.rep_min, we.rep_max
            from workout_exercises we join workouts w on w.workout_id = we.workout_id
            join exercises e on e.exercise_id = we.exercise_id
            where w.mesocycle_id = ? and w.user_id = ? and w.workout_name != 'c' order by w.workout_id, we.order_in_workout""", (meso[0], user[0])).fetchall()
        for we_id, day, ex_id, ex_name, timed, old_min, old_max in rows:
            reps = working_sets(con, user[0], ex_id, meso[0])
            unit = "s" if timed else "reps"
            if not reps:
                lo, hi = 8, 12
                out.append(f"  {day:<14} {ex_name:<40} {lo}-{hi} {unit:<5} no sets yet - the default")
            else:
                (lo, hi), median = best_range(reps)
                inside = sum(lo <= r <= hi for r in reps)
                note = "  (few sets)" if len(reps) < 3 else ""
                out.append(f"  {day:<14} {ex_name:<40} {lo}-{hi} {unit:<5} median {median:g}, {inside}/{len(reps)} sets in range{note}")
            if apply:
                con.execute("update workout_exercises set rep_min = ?, rep_max = ? where workout_exercise_id = ?", (lo, hi, we_id))
    if apply:
        con.commit()
        out.append("\nSaved.")
    text = "\n".join(out)
    print(text)
    with open(os.path.expanduser("~/rep_ranges_report.txt"), "w", encoding="utf-8") as fh:
        fh.write(text + "\n")


if __name__ == "__main__":
    main()
