import inspect
import json
import unicodedata
import os
import io
from types import SimpleNamespace
import pandas as pd
from models.db_setup import db
from flask_login import current_user
from models.models import (
    utcnow,
    Users,
    Exercise,
    WorkoutPlan,
    WorkoutExercises,
    Sessions,
    ExerciseEntries,
    Mesocycles,
    SessionMesocycles,
    ActivityEntry,
    ExerciseHint,
    DEFAULT_REP_RANGE,
    REP_RANGE_LIMIT,
)
from sqlalchemy import (
    MetaData,
    and_,
    case,
    func,
    create_engine,
    desc,
    delete,
    or_,
)
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import aliased
from flask import request

from translations.i18n import current_language, translate as tr
from datetime import datetime, date, timedelta, timezone
from workout_management.units import kg_to_lbs, lbs_to_kg
from workout_management.activities import ACTIVITY_DAY


# ---- exercise names in the user's language ---------------------------------
# exercise_name (English) stays the key: every form sends it and every lookup
# matches on it. Exercise.name_sk / name_cs are only shown, to users who switch
# translated names on in Customization - and a translated name typed or picked
# on a page is turned back into the English one by english_exercise_name().

def fold_text(text):
    """Lower case, accents dropped: "Šikmý" -> "sikmy", so a search typed
    without diacritics (most phone keyboards) still finds the name."""
    return "".join(c for c in unicodedata.normalize("NFKD", text or "")
                   if not unicodedata.combining(c)).lower()


def localized_name_column():
    """Exercise.name_sk / name_cs for a user reading exercise names in their
    own language, else None (English names)."""
    if not getattr(current_user, "translate_exercises", False):
        return None
    return {"sk": Exercise.name_sk, "cs": Exercise.name_cs}.get(current_language())


def english_exercise_name(name):
    """A name from a page -> the catalog's English name. A Slovak or Czech
    one (any case, with or without accents) maps back; an English or unknown
    name comes back unchanged."""
    if not name or db.session.query(Exercise.exercise_id).filter(Exercise.exercise_name == name).first():
        return name
    folded = fold_text(name.strip())
    rows = db.session.query(Exercise.exercise_name, Exercise.name_sk, Exercise.name_cs).filter(
        or_(Exercise.name_sk.isnot(None), Exercise.name_cs.isnot(None)))
    for english, sk, cs in rows:
        if folded in (fold_text(sk), fold_text(cs)):
            return english
    return name

# No set for this long and the stopwatch switches itself off.
STOPWATCH_IDLE = timedelta(minutes=30)

# Entries may carry "kg", "lbs" or "other" (a machine's own scale, e.g. 1-10
# plate-stack notches, not a real weight - never converted).
WEIGHT_UNITS = ("kg", "lbs", "other")


class WorkoutManagement:
    def __init__(self):
        pass

    @staticmethod
    def _weight_in_kg(weight, unit):
        """A stored weight, converted to kilograms for display.

        "other" values are not a real weight unit - there is no fixed factor
        to convert a machine's own scale, so they pass through unchanged.
        """
        if weight is None or unit != "lbs":
            return weight
        return round(lbs_to_kg(weight), 2)

    @staticmethod
    def _weight_as_logged(weight):
        """A stored weight for /progress: the number as it was typed in, in
        its own unit (the row's "unit" says which) - so a set logged in the
        wrong unit stands out next to the others instead of hiding behind a
        conversion. 0 for none; 100.0 -> 100."""
        if not weight:
            return 0
        weight = round(float(weight), 2)
        return int(weight) if weight.is_integer() else weight

    @staticmethod
    def _converted_weight(weight, from_unit, to_unit):
        """The same weight in another unit: kg <-> lbs, rounded to what a
        gym's plates make sense of (kg to 0.01, lbs to 0.1 - 36.29 kg is
        80.0 lbs, not 80.0066). "other" has no factor: unchanged."""
        if from_unit == to_unit or "other" in (from_unit, to_unit):
            return weight
        if to_unit == "lbs":
            return round(kg_to_lbs(weight), 1)
        return round(lbs_to_kg(weight), 2)

    @staticmethod
    def _weight_in_kg_sql():
        """Same conversion as `_weight_in_kg`, as a SQL expression - for
        aggregates like func.max() that must convert before comparing, not
        after (a set of 300 lbs must out-rank one of 100 kg)."""
        return case(
            (ExerciseEntries.unit == "lbs", lbs_to_kg(ExerciseEntries.weight)),
            else_=ExerciseEntries.weight,
        )

    def current_user_id_db(self):
        user = Users.query.filter_by(username=current_user.username).first()
        return user.user_id

    def find_users_weeks(self):
        user = Users.query.filter_by(username=current_user.username).first()
        if not user:
            print("User not found.")
            return None, None, None  # Handle case where user is not found

        user_id_db = user.user_id
        # Retrieve last mesocycle's data from my table
        last_meso_query = (
            db.session.query(Mesocycles)
            .filter(Mesocycles.user_id == user_id_db)
            .order_by(Mesocycles.mesocycle_id.desc())
            .first()
        )

        per_week_db = (
            db.session.query(Mesocycles.workouts_per_week)
            .filter(Mesocycles.user_id == user_id_db)
            .order_by(Mesocycles.mesocycle_id.desc())
            .first()
        )

        if (
            per_week_db and per_week_db[0]
        ):  # Check if per_week_db exists and contains a value
            last_workouts = (
                WorkoutPlan.query.filter(
                    WorkoutPlan.user_id == user_id_db,
                    WorkoutPlan.mesocycle_id == last_meso_query.mesocycle_id,
                    WorkoutPlan.workout_name.isnot(None),
                    WorkoutPlan.workout_name != "c",
                )
                .order_by(desc(WorkoutPlan.created_at))
                .limit(per_week_db[0])
                .all()
            )
            # print(f"Last workouts: {last_workouts}")

            try:
                last_workouts_id = (
                    db.session.query(WorkoutPlan.workout_id)
                    .filter(
                        WorkoutPlan.workout_name != "c",
                        WorkoutPlan.user_id == user_id_db,
                        WorkoutPlan.mesocycle_id == last_meso_query.mesocycle_id,
                        WorkoutPlan.workout_name.isnot(None),
                    )
                    .order_by(WorkoutPlan.created_at.desc())
                    .limit(per_week_db[0])
                    .all()
                )

                workouts_id = (
                    [x[0] for x in last_workouts_id] if last_workouts_id else []
                )
            except Exception as e:
                workouts_id = []
                db.session.rollback()

            workout_names_in_db = [workout.workout_name for workout in last_workouts]

            # A mesocycle with no workout days yet (new user, or a freestyle-only
            # one) is the same as having no plan: callers index these lists by
            # day, so empty lists would blow up with an IndexError.
            if not workout_names_in_db or not workouts_id:
                return None, None, None

            return per_week_db[0], workout_names_in_db, workouts_id

        return None, None, None

    def exercises_for_jinja(self, jinja_exercises, weekly, workouts_id):
        """Fill jinja_exercises[day] with that day's exercises, in display order.

        The ORDER BY is the point. This used to be a bare filter_by, so
        /create_workout rendered whatever order the database happened to hand
        back (insertion order in practice) while training_session sorted by
        order_in_workout via _workout_exercises_ordered(). The two agreed by
        luck. As soon as rows can be reordered they stop agreeing, so both
        paths now read the same sort. workout_exercise_id is the tie-break,
        which keeps the ordering total even if two rows share a number.

        Each row carries its own workout_exercise_id as "id". The template
        names its form fields after it, so a save identifies a row by primary
        key instead of by its position on the page - see overwrite_exercise().

        The exercise name is joined in rather than looked up row by row: that
        cost one extra SELECT per exercise per page load.
        """
        for x in range(weekly):
            rows = (
                db.session.query(
                    WorkoutExercises.workout_exercise_id,
                    Exercise.exercise_name,
                    WorkoutExercises.prescribed_sets,
                    WorkoutExercises.rest_period,
                    WorkoutExercises.rep_min,
                    WorkoutExercises.rep_max,
                )
                .join(Exercise, Exercise.exercise_id == WorkoutExercises.exercise_id)
                .filter(WorkoutExercises.workout_id == workouts_id[x])
                .order_by(
                    WorkoutExercises.order_in_workout.asc(),
                    WorkoutExercises.workout_exercise_id.asc(),
                )
                .all()
            )

            for workout_exercise_id, exercise_name, sets, pauses, rep_min, rep_max in rows:
                rep_min, rep_max = self.rep_range(rep_min, rep_max)
                jinja_exercises[x].append(
                    {
                        "id": workout_exercise_id,
                        "exercise": exercise_name,
                        "sets": sets,
                        "pauses": pauses,
                        "rep_min": rep_min,
                        "rep_max": rep_max,
                    }
                )

    @staticmethod
    def rep_range(rep_min, rep_max):
        """(min, max) of a plan row: the stored one when it is sound,
        else DEFAULT_REP_RANGE (8-12) - also for a row never given one."""
        try:
            rep_min, rep_max = int(rep_min), int(rep_max)
        except (TypeError, ValueError):
            return DEFAULT_REP_RANGE
        if 1 <= rep_min <= rep_max <= REP_RANGE_LIMIT:
            return rep_min, rep_max
        return DEFAULT_REP_RANGE

    # Default order in list
    # Default dict for exercises: jinja_exercises
    def default_order(self, weekly):
        jinja_exercises = {}
        default_order = []

        for x in range(weekly):
            default_order.append(1)
            jinja_exercises[x] = []

        return default_order, jinja_exercises

    # Overwrite exercises, sets or rest period
    def overwrite_exercise(self, submitted_data, workouts_id):
        """Apply the edits made to rows that already exist in the plan.

        Fields are named after the row's primary key - exercise_<id>,
        sets_<id>, pauses_<id> - so a row is found by that key and never by
        where it sits on the page. The positional scheme this replaces had two
        problems: it sorted the form keys with sorted(), which is
        lexicographic (exercise_0_10 landed before exercise_0_2, wrong from ten
        exercises up, and it renamed the wrong rows), and it resolved rows by
        exercise NAME, so filter_by(workout_id, exercise_id).update() hit every
        copy of a duplicated exercise. Neither could survive rows moving.

        The ids arrive from the browser, so every one of them is checked
        against this user's own workouts before anything is written.
        """
        allowed_workout_ids = {wid for wid in workouts_id if wid is not None}
        if not allowed_workout_ids:
            return

        # {workout_exercise_id: {"exercise": name, "sets": n, "pauses": n}}
        edits = {}
        for key, value in submitted_data.items():
            for prefix, field in (
                ("exercise_", "exercise"),
                ("sets_", "sets"),
                ("pauses_", "pauses"),
                ("rmin_", "rep_min"),
                ("rmax_", "rep_max"),
            ):
                if not key.startswith(prefix):
                    continue
                raw_id = key[len(prefix):]
                # new_exercise_<day> and new_sets_<day> do not match these
                # prefixes at all; isdigit() catches anything else malformed.
                if raw_id.isdigit():
                    edits.setdefault(int(raw_id), {})[field] = value
                break

        if not edits:
            return

        rows = (
            db.session.query(WorkoutExercises)
            .filter(
                WorkoutExercises.workout_exercise_id.in_(edits.keys()),
                WorkoutExercises.workout_id.in_(allowed_workout_ids),
            )
            .all()
        )

        changed = False
        for row in rows:
            edit = edits[row.workout_exercise_id]

            new_name = english_exercise_name((edit.get("exercise") or "").strip())
            if new_name:
                exercise_row = (
                    db.session.query(Exercise.exercise_id)
                    .filter_by(exercise_name=new_name)
                    .first()
                )
                # An unknown name means a typo in the autocomplete box. Leave
                # the row alone rather than blanking a real exercise.
                if exercise_row and exercise_row[0] != row.exercise_id:
                    row.exercise_id = exercise_row[0]
                    changed = True

            for field, column in (
                ("sets", "prescribed_sets"),
                ("pauses", "rest_period"),
            ):
                raw = edit.get(field)
                if raw is None or str(raw).strip() == "":
                    continue
                try:
                    number = int(raw)
                except (TypeError, ValueError):
                    continue
                # Both columns are NOT NULL and a zero of either is nonsense.
                if number > 0 and getattr(row, column) != number:
                    setattr(row, column, number)
                    changed = True

            # The rep range: both ends together, and only a sound pair.
            if edit.get("rep_min") is not None or edit.get("rep_max") is not None:
                wanted = self.rep_range(edit.get("rep_min"), edit.get("rep_max"))
                if (row.rep_min, row.rep_max) != wanted:
                    row.rep_min, row.rep_max = wanted
                    changed = True

        if not changed:
            return

        try:
            db.session.commit()
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"overwrite_exercise: rolling back, {e}")

    def find_workout_name_from_user(
        self, submitted_data, weekly, workout_names
    ) -> None:
        # Save to DB - WorkoutPlan
        user = Users.query.filter_by(username=current_user.username).first()
        user_id_db = user.user_id

        for day in range(weekly):
            workout_name = request.form.get(f"workout_name_{day}", None)

            if workout_name != "":
                workout_names[day] = workout_name
                # Save / rename workout in database
                # Find the corresponding workout by user_id and some identifier like day or created_at
                workout = (
                    WorkoutPlan.query.filter_by(user_id=user_id_db)
                    .order_by(WorkoutPlan.created_at.desc())
                    .offset(day)
                    .first()
                )
                if workout:
                    workout.workout_name = workout_name  # Update workout name
                    db.session.add(workout)

            db.session.commit()
        return workout_names

    # Add exercise to database --- add weekly to arguments
    def add_exercise(self, submitted_data, order, weekly, jinja_exercises, workouts_id):
        user = Users.query.filter_by(username=current_user.username).first()
        user_id_db = user.user_id
        new_exercise_order = 0
        exercise_count = 0

        # Function to make exercise dict: if no set /values are provided then set default values
        def user_input_or_defualt():
            prescribed_sets_user = submitted_data.get(f"new_sets_{day}", None)
            rest_period_user = submitted_data.get(f"new_pauses_{day}", None)

            rest_period = rest_period_user if rest_period_user else 120
            prescribed_sets = prescribed_sets_user if prescribed_sets_user else 2

            return rest_period, prescribed_sets

        for day in range(weekly):
            user_exe = english_exercise_name(submitted_data.get(f"new_exercise_{day}", ""))

            # Find exercise_id for exercise user have inputed
            exe_id = (
                db.session.query(Exercise)
                .filter_by(exercise_name=user_exe, is_deleted=False)
                .first()
            )

            if exe_id:

                # The Reps / Sec button on the add row: "1" = seconds, "0" =
                # reps, blank = leave the exercise as it is.
                timed_choice = submitted_data.get(f"new_timed_{day}", "")
                if timed_choice in ("0", "1"):
                    self.set_exercise_timed(user_exe, timed_choice == "1")

                # Give me last exercise_id from workout_exercises
                exe_in_db = (
                    db.session.query(WorkoutExercises.exercise_id)
                    .filter_by(workout_id=workouts_id[day])
                    .order_by(WorkoutExercises.workout_exercise_id.desc())
                    .all()
                )

                exercise_ids = [exercise_id[0] for exercise_id in exe_in_db]

                if exe_id.exercise_id in exercise_ids:
                    # In this case don't save exercise to db -> maybe give user some info
                    print("I have this exercise in db. Nothing is going to happen.")

                else:
                    print("This exercise is not in db yet. I am saving it now.")

                    rest, sets = user_input_or_defualt()
                    new_exercise_order = self._next_order_in_workout(workouts_id[day])

                    try:
                        new_exercise = WorkoutExercises(
                            order_in_workout=new_exercise_order,
                            exercise_id=exe_id.exercise_id,
                            prescribed_sets=int(sets),
                            rest_period=int(rest),
                            workout_id=workouts_id[day],
                        )
                        # Nothing chosen on the add row: 8-12.
                        new_exercise.rep_min, new_exercise.rep_max = self.rep_range(
                            submitted_data.get(f"new_rmin_{day}"), submitted_data.get(f"new_rmax_{day}"))
                        db.session.add(new_exercise)
                        db.session.commit()
                    except (SQLAlchemyError, ValueError, TypeError) as e:
                        db.session.rollback()
                        print(f"add_exercise: rolling back, {e}")

        return order

    def delete_exercise(self, submitted_data, workouts_id):
        """Remove the rows whose "Del" checkbox was ticked.

        Fields are remove_<workout_exercise_id>, so the row goes by primary
        key. The old version read the exercise NAME out of the neighbouring
        field and deleted the first row matching it, which picked the wrong
        one whenever a day held the same exercise twice.

        Ownership is checked before the DELETE - the id comes from the browser.
        Order is compacted once per affected workout at the end rather than
        once per deleted row.
        """
        allowed_workout_ids = {wid for wid in workouts_id if wid is not None}
        if not allowed_workout_ids:
            return

        wanted = set()
        for key, value in submitted_data.items():
            if not key.startswith("remove_"):
                continue
            raw_id = key[len("remove_"):]
            # An unticked checkbox is not submitted at all, so presence is
            # most of the test; the truthiness check is belt and braces.
            if raw_id.isdigit() and value:
                wanted.add(int(raw_id))

        if not wanted:
            return

        rows = (
            db.session.query(WorkoutExercises)
            .filter(
                WorkoutExercises.workout_exercise_id.in_(wanted),
                WorkoutExercises.workout_id.in_(allowed_workout_ids),
            )
            .all()
        )
        # Already gone (double submit, stale form) - nothing to do.
        if not rows:
            return

        touched_workouts = {row.workout_id for row in rows}

        try:
            for row in rows:
                db.session.delete(row)
            db.session.commit()
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"delete_exercise: rolling back, {e}")
            return

        # Close the holes the deletes just opened, otherwise order_in_workout
        # becomes 1, 3, 4 and anything that walks the sequence breaks.
        for workout_id in touched_workouts:
            self._compact_workout_order(workout_id)

    def change_plan_level(self, day_rows, chosen_exercise, target, sets_logged):
        """The level icons in Training Session: put the easier / harder level
        of chosen_exercise's ladder into its plan row - the same change as
        the arrows on Create Workout, so the plan keeps it next time too.

        Only before the first set of the exercise today (sets_logged empty):
        a set already logged stays the level it was done at, and changing in
        the middle of an exercise is left for later. `day_rows` are the
        day's plan rows ({"id", "exercise"}, built from the user's own plan),
        `target` comes from the browser and must be another free level of
        the same ladder (choices()). Returns the new exercise name, or None."""
        from workout_management.progressions import choices

        if not chosen_exercise or sets_logged or not target:
            return None
        levels = choices(chosen_exercise, [r["exercise"] for r in day_rows]) or []
        if not any(lv["exercise"] == target and lv["free"] and not lv["current"] for lv in levels):
            return None
        row = next((r for r in day_rows if r["exercise"] == chosen_exercise), None)
        exercise_id = self.find_exercise_id_db(target)
        if not row or not exercise_id:
            return None
        plan_row = db.session.get(WorkoutExercises, row["id"])
        if plan_row is None:
            return None
        plan_row.exercise_id = exercise_id[0]
        db.session.commit()
        return target

    def reorder_exercises(self, submitted_data, weekly, workouts_id):
        """Apply the order the user dragged the exercise rows into - within a
        day, and from one day to another.

        The page submits order_<day> as a comma separated list of
        workout_exercise_id in the order the rows now appear on screen. That is
        the whole protocol - because every row already carries its own primary
        key, the new order is just the sequence of those keys, and nothing here
        has to reason about what moved where. A row whose id turns up under
        another day of this plan has been dragged there: it takes that day's
        workout_id.

        Positions are rewritten to a dense 1..N, the same shape
        _compact_workout_order() maintains after a delete. It is a handful of
        UPDATEs against the plan's days, which is why this needs no schema
        change and no gapped or fractional ranking scheme.

        The ids come from the browser, so only rows of this plan's days are
        touched. Anything else in a list - someone else's id, a row deleted in
        another tab, a repeat, junk - is dropped rather than trusted. Rows no
        list mentions (added since the page was rendered) stay in their day,
        keep their relative order and go last.

        Run this BEFORE overwrite_exercise() so the rest of the save sees the
        final positions.
        """
        days = {}              # day -> workout_id, for the days this plan has
        for day in range(weekly):
            if day < len(workouts_id) and workouts_id[day] is not None:
                days[day] = workouts_id[day]
        if not days:
            return

        # Every row of the plan, by id, and which ids each day now lists. An
        # id listed twice belongs to the first day that lists it.
        rows = {}
        own = {}               # day -> its rows as they were, in order
        for day, workout_id in days.items():
            own[day] = self._workout_exercises_ordered(workout_id)
            for row in own[day]:
                rows[row.workout_exercise_id] = row

        wanted, claimed = {}, set()
        for day in days:
            raw = submitted_data.get(f"order_{day}")
            if raw is None:
                continue
            ids = []
            for chunk in raw.split(","):
                chunk = chunk.strip()
                if chunk.isdigit():
                    value = int(chunk)
                    if value in rows and value not in claimed:
                        ids.append(value)
                        claimed.add(value)
            wanted[day] = ids
        if not wanted:
            return

        changed = False
        for day, workout_id in days.items():
            ordered = [rows[we_id] for we_id in wanted.get(day, [])]
            ordered += [row for row in own[day] if row.workout_exercise_id not in claimed]
            for position, row in enumerate(ordered, start=1):
                if row.workout_id != workout_id:
                    row.workout_id = workout_id
                    changed = True
                if row.order_in_workout != position:
                    row.order_in_workout = position
                    changed = True

        if not changed:
            return
        try:
            db.session.commit()
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"reorder_exercises: rolling back, {e}")

    # For tryining sessions mainly ---------------------------------------
    def add_session_to_db(self, chosen_day_by_user, workouts_id):
        user = Users.query.filter_by(username=current_user.username).first()
        user_id_db = user.user_id

        # Map the chosen day to the actual workout_id
        workout_id_hopefully = workouts_id[chosen_day_by_user]

        today = datetime.combine(date.today(), datetime.min.time())
        tomorrow = today + timedelta(days=1)

        # Check if a session already exists for today
        does_session_exist = (
            db.session.query(Sessions.session_id)
            .filter(
                and_(
                    Sessions.workout_id == workout_id_hopefully,
                    Sessions.user_id == user_id_db,
                    Sessions.session_date >= today,
                    Sessions.session_date < tomorrow,
                )
            )
            .first()
        )

        if does_session_exist:
            print("Sorry, there is already a workout session for today")
        else:
            # No session exists for today; create a new one
            new_session_query = Sessions(
                user_id=user_id_db,
                workout_id=workout_id_hopefully,
                notes="Null",
            )
            db.session.add(new_session_query)
            db.session.commit()  # Commit here to assign session_id

            # Retrieve the assigned session_id
            session_id_result = new_session_query.session_id

            # Also add data to session_mesocycles
            training_day_number_query = (
                db.session.query(Sessions)
                .filter(
                    Sessions.user_id == user_id_db,
                    Sessions.workout_id == workout_id_hopefully,
                )
                .count()
            )

            mesocycle_id_query = (
                db.session.query(Mesocycles.mesocycle_id)
                .filter(
                    Mesocycles.user_id == user_id_db,
                )
                .order_by(desc(Mesocycles.mesocycle_id))
                .first()
            )

            if session_id_result is not None and mesocycle_id_query is not None:
                new_session_mesocycles_query = SessionMesocycles(
                    session_id=session_id_result,
                    mesocycle_id=mesocycle_id_query[0],
                    training_day_number=training_day_number_query,
                )
                db.session.add(new_session_mesocycles_query)
                db.session.commit()

        # Find relevant exercise sets for Jinja
        last_session_query = (
            db.session.query(Sessions.session_id)
            .filter(
                Sessions.user_id == user_id_db,
                func.DATE(Sessions.session_date) == func.current_date(),
                Sessions.workout_id == workout_id_hopefully,
            )
            .order_by(desc(Sessions.session_date))
            .first()
        )

        if last_session_query:
            sets_for_jinja = (
                db.session.query(ExerciseEntries)
                .filter(ExerciseEntries.session_id == last_session_query[0])
                .all()
            )

            return sets_for_jinja

    def find_exercise_id_db(self, exercise):
        exercise = english_exercise_name(exercise)
        find_exercise_query = (
            db.session.query(Exercise.exercise_id)
            .filter(Exercise.exercise_name == exercise)
            .first()
        )

        if find_exercise_query:
            return find_exercise_query
        else:
            return None

    def find_exercise_name_db(self, id):
        find_exercise_query = (
            db.session.query(Exercise.exercise_name)
            .filter(Exercise.exercise_id == id)
            .first()
        )

        if find_exercise_query:
            return find_exercise_query
        else:
            return None

    # ------------------------------------------------------------------
    # Shared query helpers
    #
    # Every helper below is scoped by user_id (directly, or indirectly via a
    # workout_id that was itself resolved from user_id). Nothing here may
    # return another user's rows.
    # ------------------------------------------------------------------

    def _today_bounds(self):
        """Return (start_of_today, start_of_tomorrow) as datetimes."""
        today = datetime.combine(date.today(), datetime.min.time())
        return today, today + timedelta(days=1)

    def _last_mesocycle_id(self, user_id):
        """The user's most recent mesocycle, which is the only one you train in."""
        row = (
            db.session.query(Mesocycles.mesocycle_id)
            .filter(Mesocycles.user_id == user_id)
            .order_by(desc(Mesocycles.mesocycle_id))
            .first()
        )
        return row[0] if row else None

    def _user_workout_ids(self, user_id, chosen_day):
        """All workout_ids this user has under the given name, across ALL mesocycles.

        READ ONLY - this is the history lane. A workout name is re-created for
        every mesocycle, so the same name maps to several workout_ids over time
        and older ones still hold the numbers progressive overload builds on.

        Never write through this. Use _current_workout_id for that, otherwise a
        set can land in last mesocycle's plan.
        """
        rows = (
            db.session.query(WorkoutPlan.workout_id)
            .filter(
                WorkoutPlan.user_id == user_id,
                WorkoutPlan.workout_name == chosen_day,
            )
            .order_by(desc(WorkoutPlan.created_at), desc(WorkoutPlan.workout_id))
            .all()
        )
        return [row[0] for row in rows]

    def _current_workout_id(self, user_id, chosen_day):
        """The workout_id to WRITE to for this day name, or None.

        Restricted to the user's latest mesocycle, because that is the only one
        the training session is allowed to touch. Within that mesocycle the
        newest plan wins - which is also what makes custom "c" days work, since
        those create a fresh plan every day.
        """
        query = db.session.query(WorkoutPlan.workout_id).filter(
            WorkoutPlan.user_id == user_id,
            WorkoutPlan.workout_name == chosen_day,
        )

        mesocycle_id = self._last_mesocycle_id(user_id)
        if mesocycle_id is not None:
            query = query.filter(WorkoutPlan.mesocycle_id == mesocycle_id)
        # A user with no mesocycle at all has no "current" one to be confined
        # to, so fall back to their newest plan of that name rather than
        # returning nothing and dead-ending the page.

        row = query.order_by(
            desc(WorkoutPlan.created_at), desc(WorkoutPlan.workout_id)
        ).first()
        return row[0] if row else None

    def _todays_session_id(self, user_id, workout_id, create=False):
        """session_id of this user's session for today, optionally creating it."""
        today, tomorrow = self._today_bounds()

        existing = (
            db.session.query(Sessions.session_id)
            .filter(
                Sessions.user_id == user_id,
                Sessions.workout_id == workout_id,
                Sessions.session_date >= today,
                Sessions.session_date < tomorrow,
            )
            .order_by(desc(Sessions.session_id))
            .first()
        )
        if existing:
            return existing[0]

        if not create:
            return None

        try:
            new_session = Sessions(
                user_id=user_id, workout_id=workout_id, notes="Null"
            )
            db.session.add(new_session)
            db.session.commit()
            return new_session.session_id
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"_todays_session_id: could not create session: {e}")
            return None

    def _previous_session_ids(self, user_id, workout_ids, exclude_session_id=None):
        """This user's sessions for the given workouts, newest first."""
        if not workout_ids:
            return []

        query = db.session.query(Sessions.session_id).filter(
            Sessions.user_id == user_id,
            Sessions.workout_id.in_(workout_ids),
        )
        if exclude_session_id is not None:
            query = query.filter(Sessions.session_id != exclude_session_id)

        rows = query.order_by(
            desc(Sessions.session_date), desc(Sessions.session_id)
        ).all()
        return [row[0] for row in rows]

    def _workout_exercises_ordered(self, workout_id):
        """This workout's exercises lined up in display order.

        workout_exercise_id is the tie-break, so even if two rows share an
        order_in_workout the ordering is still total and stable.
        """
        return (
            db.session.query(WorkoutExercises)
            .filter(WorkoutExercises.workout_id == workout_id)
            .order_by(
                WorkoutExercises.order_in_workout.asc(),
                WorkoutExercises.workout_exercise_id.asc(),
            )
            .all()
        )

    def _next_order_in_workout(self, workout_id):
        """1-based order_in_workout for an exercise appended to this workout.

        Uses MAX, not COUNT: after a deletion COUNT is lower than the highest
        order in use, which hands the new row a number that already exists.
        """
        highest = (
            db.session.query(func.max(WorkoutExercises.order_in_workout))
            .filter(WorkoutExercises.workout_id == workout_id)
            .scalar()
        )
        return (highest or 0) + 1

    def _compact_workout_order(self, workout_id):
        """Renumber a workout's exercises to a gapless 1..N, keeping their order.

        Deleting a row leaves a hole (1, 3, 4). Nothing reads order_in_workout
        expecting holes, so close them as soon as they appear.
        """
        ordered = self._workout_exercises_ordered(workout_id)

        changed = False
        for position, row in enumerate(ordered, start=1):
            if row.order_in_workout != position:
                row.order_in_workout = position
                changed = True

        if changed:
            try:
                db.session.commit()
            except SQLAlchemyError as e:
                db.session.rollback()
                print(f"_compact_workout_order: rolling back, {e}")
                return False
        return changed

    # ------------------------------------------------------------------
    # Picking up where you left off
    #
    # The browser session can vanish mid-workout (phone browser evicting it,
    # or just logging out). These let the page re-choose a sensible day and
    # exercise from the database instead of showing an empty dropdown.
    # ------------------------------------------------------------------

    def _rotation_days(self, user_id):
        """Current mesocycle's workout days as [(workout_id, name)], creation order.

        find_users_weeks (and therefore the dropdown) takes the newest N days
        by created_at DESC. We take the same N, then flip them so index 0 is
        the day you built first - that is the order you actually rotate in.
        Custom ("c") and intuitive days are not part of the rotation.
        """
        last_meso = (
            db.session.query(Mesocycles.mesocycle_id, Mesocycles.workouts_per_week)
            .filter(Mesocycles.user_id == user_id)
            .order_by(desc(Mesocycles.mesocycle_id))
            .first()
        )
        if not last_meso or not last_meso[1]:
            return []

        mesocycle_id, per_week = last_meso[0], last_meso[1]

        newest_first = (
            db.session.query(WorkoutPlan)
            .filter(
                WorkoutPlan.user_id == user_id,
                WorkoutPlan.mesocycle_id == mesocycle_id,
                WorkoutPlan.workout_name.isnot(None),
                WorkoutPlan.workout_name != "c",
                ~WorkoutPlan.workout_name.like("%_intuitive"),
            )
            .order_by(desc(WorkoutPlan.created_at), desc(WorkoutPlan.workout_id))
            .limit(per_week)
            .all()
        )

        return [(w.workout_id, w.workout_name) for w in reversed(newest_first)]

    def _last_session_with_sets(self, user_id, workout_ids, on_date=None):
        """Most recent session that has at least one set logged.

        The join is what enforces "at least one set": add_session_to_db creates
        an empty Sessions row the moment you tap confirm, and an empty row must
        not count as a workout.
        """
        if not workout_ids:
            return None

        query = (
            db.session.query(Sessions)
            .join(ExerciseEntries, ExerciseEntries.session_id == Sessions.session_id)
            .filter(
                Sessions.user_id == user_id,
                Sessions.workout_id.in_(workout_ids),
            )
        )

        if on_date is not None:
            start = datetime.combine(on_date, datetime.min.time())
            query = query.filter(
                Sessions.session_date >= start,
                Sessions.session_date < start + timedelta(days=1),
            )

        return (
            query.order_by(desc(Sessions.session_date), desc(Sessions.session_id))
            .first()
        )

    def _first_exercise_name(self, workout_id):
        """Name of the first exercise in a workout, or None if it has none."""
        ordered = self._workout_exercises_ordered(workout_id)
        if not ordered:
            return None
        row = self.find_exercise_name_db(ordered[0].exercise_id)
        return row[0] if row else None

    def suggest_training_focus(self):
        """(day_name, exercise_name) to preselect when the browser session is empty.

        a) Already logged sets today -> that day, and the exercise you logged
           last, so a mid-workout re-login drops you back where you were.
        b) Nothing logged today -> the day after your last real session in the
           rotation, wrapping a -> b -> c -> a, starting at its first exercise.

        Returns (None, None) when there is nothing sensible to suggest.
        """
        user_id = self.current_user_id_db()

        rotation = self._rotation_days(user_id)
        if not rotation:
            return None, None

        workout_ids = [workout_id for workout_id, _ in rotation]
        names_by_id = {workout_id: name for workout_id, name in rotation}

        # a) Mid-workout: resume today's day and the last exercise touched.
        today_session = self._last_session_with_sets(
            user_id, workout_ids, on_date=date.today()
        )
        if today_session:
            day_name = names_by_id.get(today_session.workout_id)

            last_entry = (
                db.session.query(ExerciseEntries)
                .filter(ExerciseEntries.session_id == today_session.session_id)
                .order_by(desc(ExerciseEntries.entry_id))
                .first()
            )

            exercise_name = None
            if last_entry:
                still_in_workout = {
                    row.exercise_id
                    for row in self._workout_exercises_ordered(today_session.workout_id)
                }
                # An exercise removed from the plan mid-mesocycle would not be
                # selectable in the dropdown, so do not offer it.
                if last_entry.exercise_id in still_in_workout:
                    row = self.find_exercise_name_db(last_entry.exercise_id)
                    exercise_name = row[0] if row else None

            if exercise_name is None:
                exercise_name = self._first_exercise_name(today_session.workout_id)

            return day_name, exercise_name

        # b) New day: step to the next day in the rotation.
        last_session = self._last_session_with_sets(user_id, workout_ids)

        if last_session:
            current_index = next(
                (
                    i
                    for i, (workout_id, _) in enumerate(rotation)
                    if workout_id == last_session.workout_id
                ),
                None,
            )
            next_index = 0 if current_index is None else (current_index + 1) % len(rotation)
        else:
            # Never trained in this mesocycle - start at the beginning.
            next_index = 0

        next_workout_id, next_day_name = rotation[next_index]
        return next_day_name, self._first_exercise_name(next_workout_id)

    def _last_entry(self, session_id, exercise_id):
        """Most recently logged set of one exercise inside one session.

        Ordered by set_number then entry_id so it survives equal/missing set
        numbers. Ordering by exercise_id here would be meaningless - it is
        already pinned by the filter.
        """
        return (
            db.session.query(ExerciseEntries)
            .filter(
                ExerciseEntries.session_id == session_id,
                ExerciseEntries.exercise_id == exercise_id,
            )
            .order_by(desc(ExerciseEntries.set_number), desc(ExerciseEntries.entry_id))
            .first()
        )

    def _heaviest_entry(self, session_id, exercise_id):
        """Top set of one exercise inside one session (weight, then reps)."""
        return (
            db.session.query(ExerciseEntries)
            .filter(
                ExerciseEntries.session_id == session_id,
                ExerciseEntries.exercise_id == exercise_id,
            )
            .order_by(
                desc(ExerciseEntries.weight),
                desc(ExerciseEntries.reps),
                desc(ExerciseEntries.entry_id),
            )
            .first()
        )

    def _next_set_number(self, session_id, exercise_id):
        """1-based set number for the next set of this exercise in this session."""
        done = (
            db.session.query(func.count(ExerciseEntries.entry_id))
            .filter(
                ExerciseEntries.session_id == session_id,
                ExerciseEntries.exercise_id == exercise_id,
            )
            .scalar()
        )
        return (done or 0) + 1

    @staticmethod
    def _form_epoch_ms(field):
        """A millisecond epoch from a hidden stopwatch field as a naive UTC
        datetime, or None when missing, garbled or not in the last 12 hours."""
        try:
            moment = datetime.fromtimestamp(
                int(request.form.get(field)) / 1000, timezone.utc
            ).replace(tzinfo=None)
        except (TypeError, ValueError, OverflowError, OSError):
            return None
        age = utcnow() - moment
        return moment if timedelta(0) <= age <= timedelta(hours=12) else None

    @staticmethod
    def _sset_groups():
        """The stopwatch's hidden `sset` field: [["A", "B"], ...] - groups of
        2 or more exercise names. Anything garbled counts as no groups."""
        try:
            groups = json.loads(request.form.get("sset") or "[]")
        except (TypeError, ValueError):
            return []
        if not isinstance(groups, list):
            return []
        return [
            set(group) for group in groups[:20]
            if isinstance(group, list) and 2 <= len(group) <= 12
            and all(isinstance(name, str) for name in group)
        ]

    def _stamp_stopwatch(self, entry, session_id):
        """Copy the stopwatch's hidden fields onto a set that is about to be
        added: `sset` (the exercises paired with SSet) links it to the set
        before it, and `sw_start` (the manual start) overwrites the
        session date when this is the session's first set. Call it BEFORE
        db.session.add(entry), so the queries below do not see the new set."""

        # SSet on the stopwatch: groups of exercises done back to back
        # ([["A", "B"], ...], English names). A set of one of them logged
        # straight after a set of another exercise of the same group is that
        # set's partner - a superset (2) or a combo set (3 or more).
        groups = self._sset_groups()
        if groups:
            previous = (
                db.session.query(ExerciseEntries.entry_id, Exercise.exercise_name)
                .join(Exercise, Exercise.exercise_id == ExerciseEntries.exercise_id)
                .filter(ExerciseEntries.session_id == session_id)
                .order_by(ExerciseEntries.logged_at.desc(), ExerciseEntries.entry_id.desc())
                .first()
            )
            this_name = (
                db.session.query(Exercise.exercise_name)
                .filter(Exercise.exercise_id == entry.exercise_id)
                .scalar()
            )
            if previous is not None and this_name and previous.exercise_name != this_name and any(
                this_name in group and previous.exercise_name in group for group in groups
            ):
                entry.superset_of = previous.entry_id

        has_sets = (
            db.session.query(ExerciseEntries.entry_id)
            .filter(ExerciseEntries.session_id == session_id)
            .first()
        )
        if has_sets:
            return

        # session_date is local time (the "today" filters use date.today()), so
        # convert, and never let the overwrite push a session onto another day.
        local_start = None
        manual_start = self._form_epoch_ms("sw_start")
        if manual_start is not None:
            local_start = manual_start.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
            if local_start.date() != date.today():
                local_start = None

        session_row = db.session.get(Sessions, session_id)
        if session_row is None:
            return
        # Remembered for /progress: without a Start tap the duration can only
        # be counted from the first set, and is marked "~" there.
        session_row.started_by_stopwatch = local_start is not None
        if local_start is not None:
            session_row.session_date = local_start

    def active_workout(self):
        """Is a workout going on? Yes while the user's latest logged set is
        under 30 minutes old (STOPWATCH_IDLE) - whether the stopwatch is on or
        not. For the navbar's "back to the workout" button
        (partials/_return_to_workout.html).

        Returns {"last": epoch ms of that set, "page": "/training_session" or
        "/intuitive_training" - the page the set came from}, or None.
        """
        newest = (
            db.session.query(ExerciseEntries.logged_at, Sessions.workout_id, WorkoutPlan.workout_name)
            .join(Sessions, ExerciseEntries.session_id == Sessions.session_id)
            .outerjoin(WorkoutPlan, Sessions.workout_id == WorkoutPlan.workout_id)
            .filter(
                Sessions.user_id == self.current_user_id_db(),
                ExerciseEntries.logged_at >= utcnow() - STOPWATCH_IDLE,
            )
            .order_by(desc(ExerciseEntries.logged_at), desc(ExerciseEntries.entry_id))
            .first()
        )
        if newest is None:
            return None
        # Intuitive Training: the session's workout_id is the text "c" itself
        # (or, on older data, a workout day named "c").
        intuitive = newest.workout_id == "c" or newest.workout_name == "c"
        return {
            "last": int(newest.logged_at.replace(tzinfo=timezone.utc).timestamp() * 1000),
            "page": "/intuitive_training" if intuitive else "/training_session",
        }

    def stopwatch_state(self, exercise_name, colored=True):
        """What the stopwatch bar needs from the database, as JSON-ready data.

        last:  epoch ms of the user's latest logged set, but only if it is
               under 30 minutes old - older than that the stopwatch is off and
               the next set starts it afresh.
        limit: the prescribed rest in seconds when the lap should be coloured,
               else None. Only a lap between two sets of the SAME planned
               exercise is coloured; a switch to another machine, a freestyle
               day (colored=False) or an unplanned exercise stays neutral.
        """
        state = {"last": None, "limit": None}

        newest = (
            db.session.query(
                ExerciseEntries.logged_at,
                ExerciseEntries.exercise_id,
                Sessions.workout_id,
            )
            .join(Sessions, ExerciseEntries.session_id == Sessions.session_id)
            .filter(
                Sessions.user_id == self.current_user_id_db(),
                ExerciseEntries.logged_at >= utcnow() - STOPWATCH_IDLE,
            )
            .order_by(desc(ExerciseEntries.logged_at), desc(ExerciseEntries.entry_id))
            .first()
        )
        if newest is None:
            return state

        state["last"] = int(newest.logged_at.replace(tzinfo=timezone.utc).timestamp() * 1000)

        if colored and exercise_name:
            chosen = self.find_exercise_id_db(exercise_name)
            if chosen and chosen[0] == newest.exercise_id:
                state["limit"] = (
                    db.session.query(WorkoutExercises.rest_period)
                    .filter(
                        WorkoutExercises.workout_id == newest.workout_id,
                        WorkoutExercises.exercise_id == newest.exercise_id,
                    )
                    .scalar()
                )
        return state

    def add_set_to_db(self, submitted_data, exercise, chosen_day) -> dict:
        """Append a manually entered set to today's session for `chosen_day`."""
        if exercise is None:
            return None

        # "Band" picked in the Kg header's toggle (an exercise with a
        # band_mode): the number in the Kg field is the band's kg, the set
        # itself has no weight.
        if submitted_data.get("unit") == "band":
            submitted_data = dict(submitted_data)
            submitted_data["band"] = submitted_data.get("kg")
            submitted_data["kg"] = ""
            submitted_data["unit"] = "kg"

        # The recommended set (recommend_next_set) sits in Kg / Reps already.
        # A Confirm that edits logged sets (a number typed over one, a changed
        # note) and leaves that recommendation untouched saves the edits only -
        # it must not log the recommendation as well.
        if submitted_data.get("rec_reps") and self.edits_to_logged_sets(submitted_data):
            def same(a, b):
                try:
                    return abs(float(str(a).replace(",", ".")) - float(b)) < 0.05
                except (TypeError, ValueError):
                    return False
            untouched_weight = not str(submitted_data.get("kg") or "").strip() or same(submitted_data.get("kg"), submitted_data.get("rec_kg")) \
                or submitted_data.get("unit") != submitted_data.get("rec_unit")
            untouched_rpe = not str(submitted_data.get("rpe") or "").strip() \
                or same(submitted_data.get("rpe"), submitted_data.get("rec_rpe"))
            if untouched_weight and same(submitted_data.get("reps"), submitted_data.get("rec_reps")) \
                    and untouched_rpe and not str(submitted_data.get("notes") or "").strip():
                return None

        # training_session.html's Confirm button is also how you save edits
        # to already-logged sets and apply checked deletions - the "current
        # exercise" inputs at the bottom are blank placeholders until you
        # actually type a new set into them. Without this check, every
        # Confirm press (including ones only meant to edit/delete) logged
        # another phantom 0/0/0 set.
        # The RPE a new set starts with (rpe_default, 7.5) is no set by itself.
        rpe_typed = submitted_data.get("rpe")
        try:
            if abs(float(str(rpe_typed).replace(",", ".")) - float(submitted_data.get("rpe_default"))) < 0.05:
                rpe_typed = None
        except (TypeError, ValueError):
            pass
        new_set_fields = (
            submitted_data.get("kg"),
            submitted_data.get("reps"),
            rpe_typed,
            submitted_data.get("notes"),
            submitted_data.get("band"),
        )
        if all(value is None or str(value).strip() == "" for value in new_set_fields):
            return None

        user_id_db = self.current_user_id_db()

        exe_id = self.find_exercise_id_db(exercise)
        if not exe_id:
            print(f"add_set_to_db: unknown exercise '{exercise}'")
            return None

        # Custom/freestyle training ("c") isn't tied to a mesocycle plan, and
        # its session is created lazily, right here, on the first set logged
        # today - not when the user merely opens intuitive_training - so an
        # abandoned freestyle day leaves nothing behind. create_custom_session()
        # is idempotent, so a later set the same day just reuses it.
        if chosen_day == "c":
            session_id = self.create_custom_session()
        else:
            # Latest mesocycle only - a set must never land in an old plan.
            current_workout_id = self._current_workout_id(user_id_db, chosen_day)
            if current_workout_id is None:
                print(
                    f"add_set_to_db: no workout named '{chosen_day}' in this user's "
                    f"current mesocycle"
                )
                return None

            # Sets are only ever written into TODAY's session, which is also the
            # only session the training page renders. Same rule as repeat_set.
            session_id = self._todays_session_id(
                user_id_db, current_workout_id, create=True
            )
        if session_id is None:
            return None

        def _optional_number(raw, cast, default):
            """Blank/invalid optional fields become `default` instead of
            raising. Flask always submits every named input, blank or not, so
            submitted_data.get(key, default)'s own default never fires - an
            empty Kg or RPE box arrives as "", and int("")/float("") raises."""
            if raw is None or str(raw).strip() == "":
                return default
            try:
                return cast(str(raw).strip().replace(",", "."))   # "82,5" from a comma keypad
            except (TypeError, ValueError):
                return default

        unit = submitted_data.get("unit")
        if unit not in WEIGHT_UNITS:
            unit = "kg"

        try:
            exercise_entry_add = ExerciseEntries(
                session_id=session_id,
                exercise_id=exe_id[0],
                set_number=self._next_set_number(session_id, exe_id[0]),
                reps=_optional_number(submitted_data.get("reps"), int, 0),
                weight=_optional_number(submitted_data.get("kg"), float, 0.0),
                rpe=_optional_number(submitted_data.get("rpe"), float, 0.0),
                notes=submitted_data.get("notes", ""),
                unit=unit,
            )
            # Band in kg (band_mode says whether it helps or resists); blank
            # or 0 = no band.
            exercise_entry_add.band_kg = _optional_number(submitted_data.get("band"), float, 0.0) or None
            # How long ago Confirm was tapped, when it took a while to get
            # here (liveForm.js sends again by itself when the signal drops):
            # the set is logged at the tap, not when it finally arrived - the
            # rest timer and the gaps between sets go by it. Counted by the
            # phone's clock between two of its own moments, so a phone whose
            # clock is off makes no difference.
            age_ms = _optional_number(submitted_data.get("wd_age_ms"), int, 0)
            if 0 < age_ms <= self.SET_AGE_LIMIT_MS:
                exercise_entry_add.logged_at = utcnow() - timedelta(milliseconds=age_ms)
            self._stamp_stopwatch(exercise_entry_add, session_id)
            db.session.add(exercise_entry_add)
            db.session.commit()
            return exercise_entry_add
        except (SQLAlchemyError, ValueError, TypeError) as e:
            db.session.rollback()
            print(f"add_set_to_db: rolling back, {e} (line {inspect.currentframe().f_lineno})")
            return None

    # The longest a set may have waited on the phone for a signal and still
    # be logged at the tap (add_set_to_db, wd_age_ms).
    SET_AGE_LIMIT_MS = 15 * 60 * 1000

    # What a step up in weight is, by unit: 2.5 kg, 5 lbs (about the same),
    # one notch on a machine's own scale.
    WEIGHT_STEP = {"kg": 2.5, "lbs": 5.0, "other": 1.0}

    def recommend_next_set(self, chosen_exercise, chosen_day):
        """The next set to aim for on Training Session, from the plan's rep
        range: {"weight", "reps", "unit", "rep_min", "rep_max", "step"} or
        None.

        Double progression over the whole session (_session_plan): last
        time's 7, 6, 6 make today 7, 7, 7; 7, 7, 7 make 8, 7, 7; the top of
        the range on every set adds a step of weight.

        Each set logged today is checked against what was planned for it:
        fewer reps or a higher RPE lowers the next set (_adjust_to_today),
        more reps raise it. The planned reps at a lower RPE keep the plan.

        Today's last set wins when it is heavier than that and did not fall
        short of its plan: it is repeated.

        None, so the page keeps its plain placeholders: Freestyle, nothing
        trained yet in this mesocycle, a band set (the band is the load), or
        a set with no reps. A hold (seconds) never gets weight: it stops at
        the top of its range. A bodyweight set past the range gets its first
        2.5 kg - a belt or a vest.
        """
        if not chosen_exercise or not chosen_day or chosen_day == "c":
            return None
        user_id = self.current_user_id_db()
        exercise = db.session.query(Exercise).filter_by(exercise_name=chosen_exercise).first()
        workout_id = self._current_workout_id(user_id, chosen_day)
        if exercise is None or workout_id is None:
            return None
        mesocycle_id = db.session.query(WorkoutPlan.mesocycle_id).filter(
            WorkoutPlan.workout_id == workout_id).scalar()
        if mesocycle_id is None:
            return None

        plan_row = (
            db.session.query(WorkoutExercises.rep_min, WorkoutExercises.rep_max)
            .filter(WorkoutExercises.workout_id == workout_id,
                    WorkoutExercises.exercise_id == exercise.exercise_id)
            .first()
        )
        rep_min, rep_max = self.rep_range(*(plan_row or (None, None)))

        today, _ = self._today_bounds()
        previous_session = (
            db.session.query(Sessions.session_id)
            .join(WorkoutPlan, WorkoutPlan.workout_id == Sessions.workout_id)
            .join(ExerciseEntries, ExerciseEntries.session_id == Sessions.session_id)
            .filter(Sessions.user_id == user_id,
                    WorkoutPlan.mesocycle_id == mesocycle_id,
                    Sessions.session_date < today,
                    ExerciseEntries.exercise_id == exercise.exercise_id)
            .order_by(desc(Sessions.session_date), desc(Sessions.session_id))
            .limit(1)
            .scalar()
        )
        if previous_session is None:
            return None
        previous_sets = (
            db.session.query(ExerciseEntries)
            .filter(ExerciseEntries.session_id == previous_session,
                    ExerciseEntries.exercise_id == exercise.exercise_id)
            .order_by(ExerciseEntries.set_number, ExerciseEntries.entry_id)
            .all()
        )
        todays_session = self._todays_session_id(user_id, workout_id)
        todays_sets = []
        if todays_session is not None:
            todays_sets = (
                db.session.query(ExerciseEntries)
                .filter(ExerciseEntries.session_id == todays_session,
                        ExerciseEntries.exercise_id == exercise.exercise_id)
                .order_by(ExerciseEntries.set_number, ExerciseEntries.entry_id)
                .all()
            )
        return self._recommend_from(previous_sets, todays_sets, rep_min, rep_max, exercise.is_timed)

    def _recommend_from(self, previous_sets, todays_sets, rep_min, rep_max, is_timed=False):
        """recommend_next_set without the database: last time's sets and
        today's (ExerciseEntries, or anything with weight / reps / rpe / unit
        / band_kg) -> the next set to aim for, or None."""
        plan = self._session_plan(previous_sets, rep_min, rep_max, is_timed)
        if not plan:
            return None
        done = len(todays_sets)
        index = min(done, len(plan) - 1)
        rec = dict(plan[index])
        unit = rec["unit"]

        # Today's last set against what was planned for it: fewer reps or a
        # higher RPE lowers the rest of today (_adjust_to_today); more reps
        # than planned raise the next set by as many, up to what was just
        # done. Doing the planned reps at a lower RPE changes nothing - the
        # session plan holds (7, 7 @ 8.5 -> the third is still 7).
        last = todays_sets[-1] if todays_sets else None
        if last is not None and (last.band_kg or not last.reps or last.reps <= 0
                                 or (last.unit if last.unit in WEIGHT_UNITS else "kg") != unit):
            last = None
        behind = False
        if last is not None:
            planned = plan[min(done - 1, len(plan) - 1)]
            same_weight = abs(float(last.weight or 0) - planned["weight"]) < 1e-9
            if not same_weight:
                # The weight was changed by hand: the plan says little, the
                # RPE-adjusted 1RM of what was done says more.
                behind = self._adjust_to_today(rec, planned, last, rep_min, is_timed)
            else:
                lowered = dict(rec)
                if self._adjust_to_today(lowered, planned, last, rep_min, is_timed) \
                        and lowered["reps"] < rec["reps"]:
                    rec, behind = lowered, True
                elif last.reps > planned["reps"] and abs(rec["weight"] - planned["weight"]) < 1e-9:
                    rec["reps"] = min(last.reps, rec["reps"] + last.reps - planned["reps"])

        # Today went up in weight on its own (220 lbs where 210 was next):
        # repeat today's last set, not a step back. Not when it fell short of
        # its plan. At the same weight the session plan holds instead - 8, 7,
        # 7 stays 8, 7, 7 after an 8.
        if last is not None and not behind:
            last_weight = float(last.weight or 0)
            if last_weight > rec["weight"] + 1e-9:
                rec.update(weight=last_weight, reps=last.reps, step=None)

        # RPE: from today's last set when there is one with an RPE (plus the
        # fatigue one set more added last time), else from last time's set.
        if last is not None and last.rpe and 0 < last.rpe <= 10:
            rpe = self._predict_rpe(last, rec["weight"], rec["reps"], is_timed)
            if rpe is not None:
                rpe = min(10.0, max(5.0, round((rpe + self._fatigue(previous_sets, done)) * 2) / 2))
            rec["rpe"] = rpe
        return {
            "weight": round(rec["weight"], 2),
            "reps": rec["reps"],
            "unit": unit,
            "rep_min": rep_min,
            "rep_max": rep_max,
            "step": rec["step"],
            "rpe": rec["rpe"],
        }

    def _session_plan(self, previous_sets, rep_min, rep_max, is_timed=False):
        """Today's sets planned from last time's, one dict per set:
        {"unit", "weight", "reps", "step", "rpe"}; [] when there is nothing to
        build on (a band set, a set with no reps).

        The whole session progresses, not each set on its own. Sets of one
        weight are first brought up to the best of them: 7, 6, 6 -> 7, 7, 7.
        Once they are level, the first one gets a rep more: 7, 7, 7 ->
        8, 7, 7, and the next time the others follow. When every set of that
        weight is at the top of the range, all of them go up a step (2.5 kg)
        and start again at the bottom. A hold (seconds) stops at the top of
        its range; a bodyweight set gets its first 2.5 kg.

        The RPE of each is last time's set's, moved by the reps added
        (_predict_rpe).
        """
        sets = [s for s in previous_sets if not s.band_kg and s.reps and s.reps > 0]
        if len(sets) != len(previous_sets) or not sets:
            return []

        def key(s):
            return (s.unit if s.unit in WEIGHT_UNITS else "kg", round(float(s.weight or 0), 2))

        groups = {}
        for s in sets:
            groups.setdefault(key(s), []).append(s)

        targets = {}
        for (unit, weight), group in groups.items():
            reps = [s.reps for s in group]
            best = max(reps)
            if min(reps) >= rep_max:
                for s in group:
                    if is_timed:
                        targets[id(s)] = (unit, weight, rep_max, None)
                    else:
                        step = self.WEIGHT_STEP[unit]
                        targets[id(s)] = (unit, weight + step, rep_min, step)
            elif min(reps) == best:
                for n, s in enumerate(group):
                    targets[id(s)] = (unit, weight, best + 1 if n == 0 else best, None)
            else:
                level = min(best, rep_max)
                for s in group:
                    targets[id(s)] = (unit, weight, max(s.reps, level), None)

        plan = []
        for s in sets:
            unit, weight, reps, step = targets[id(s)]
            plan.append({"unit": unit, "weight": weight, "reps": reps, "step": step,
                         "rpe": self._predict_rpe(s, weight, reps, is_timed)})
        return plan

    @staticmethod
    def _fatigue(previous_sets, index):
        """How much RPE one set more added last time, at the same reps:
        set `index` against the one before it (7 @ 8.5 then 6 @ 8.5 is 7 @ 9.5
        -> +1). Kept between 0 and 2; 0.5 when last time does not say."""
        if index < 1 or index >= len(previous_sets):
            index = len(previous_sets) - 1
        if index < 1:
            return 0.5
        before, this = previous_sets[index - 1], previous_sets[index]
        if not before.rpe or not this.rpe or abs(float(before.weight or 0) - float(this.weight or 0)) > 1e-9:
            return 0.5
        drift = (this.rpe + (before.reps - this.reps)) - before.rpe
        return min(2.0, max(0.0, drift))

    @staticmethod
    def _reps_in_reserve(rpe):
        """10 - RPE, capped at 5 like _estimated_1rm; 2 when there is no
        usable RPE (a typical working set)."""
        if rpe is None or rpe != rpe or rpe <= 0 or rpe > 10:
            return 2.0
        return min(5.0, 10.0 - float(rpe))

    def _adjust_to_today(self, rec, planned, last, rep_min, is_timed=False):
        """Recalculate the next set (`rec`, changed in place) from how today's
        last set went against its own plan (`planned`). True when it fell
        short.

        Loaded sets: the RPE-adjusted 1RM of what was done over that of the
        plan is today's form (0.95 = 5 % weaker). The next set keeps its
        weight and target RPE; its reps follow the form. If that takes a
        step up in weight below the range, the step is dropped.
        Planned 80 x 13 @ 9, done 80 x 11 @ 9 -> next 80 x 12 becomes 80 x 10.

        Bodyweight: the reps (plus reps in reserve) over or under the plan
        carry over one for one. A hold: its seconds do.
        """
        rir_plan = self._reps_in_reserve(planned["rpe"])
        rir_done = self._reps_in_reserve(last.rpe) if last.rpe else rir_plan
        rir_next = self._reps_in_reserve(rec["rpe"])
        last_weight = float(last.weight or 0)

        if planned["weight"] > 0 and last_weight > 0 and rec["weight"] > 0:
            capacity_done = last_weight * (1 + (last.reps + rir_done) / 30)
            capacity_plan = planned["weight"] * (1 + (planned["reps"] + rir_plan) / 30)
            form = capacity_done / capacity_plan
            if abs(form - 1) < 1e-6:
                return False
            capacity_next = rec["weight"] * (1 + (rec["reps"] + rir_next) / 30) * form

            def reps_at(weight, rir):
                return int(round(30 * (capacity_next / weight - 1) - rir))

            reps = reps_at(rec["weight"], rir_next)
            if reps < rep_min and rec["step"]:
                # Back to the weight just done, at the effort it was planned at.
                rec["weight"] -= rec["step"]
                rec["step"] = None
                rec["rpe"] = planned["rpe"]
                reps = reps_at(rec["weight"], rir_plan)
            rec["reps"] = max(1, reps)
            return form < 1
        if abs(last_weight - planned["weight"]) > 1e-9 or abs(rec["weight"] - planned["weight"]) > 1e-9:
            return False
        if is_timed:
            diff = last.reps - planned["reps"]
        else:
            diff = int(round((last.reps + rir_done) - (planned["reps"] + rir_plan)))
        rec["reps"] = max(1, rec["reps"] + diff)
        return diff < 0

    def _predict_rpe(self, base, weight, reps, is_timed=False):
        """The RPE the recommended set should land at, from the set it was
        built on (`base`, which needs a usable RPE) - or None.

        Same weight: every rep more is one rep less in reserve, so RPE goes
        up by the rep difference (12 @ 8 -> 13 @ 9). A hold counts seconds,
        not reps, so it keeps the base RPE.

        Different weight (a step up, reps back at the bottom of the range):
        the base set's RPE-adjusted 1RM (_estimated_1rm) gives the reps
        possible at the new weight; what is left over is the reps in reserve
        (80 x 12 @ 8 -> 82.5 x 8 @ ~5.5). Bodyweight going to its first
        2.5 kg has no load to compare, so the base RPE stays.

        Rounded to half a point, kept between 5 and 10.
        """
        base_rpe = base.rpe
        if base_rpe is None or base_rpe != base_rpe or base_rpe <= 0 or base_rpe > 10:
            return None
        base_rpe = float(base_rpe)
        base_weight = float(base.weight or 0)

        if abs(base_weight - weight) < 1e-9 or base_weight <= 0 or weight <= 0:
            predicted = base_rpe
            if abs(base_weight - weight) < 1e-9 and not is_timed:
                predicted += reps - base.reps
        else:
            one_rm = self._estimated_1rm(base_weight, base.reps, base_rpe)
            if one_rm is None:
                return None
            reps_in_reserve = 30 * (one_rm / weight - 1) - reps
            predicted = 10 - reps_in_reserve

        predicted = min(10.0, max(5.0, round(predicted * 2) / 2))
        return predicted

    @staticmethod
    def edits_to_logged_sets(submitted_data):
        """True when the form changes a set already logged (a number typed
        over one, or a note changed - see modify_set). Confirm then saves
        those edits only; it must not log the recommended set as well."""
        for key, value in submitted_data.items():
            for prefix in ("update_weight_", "update_reps_", "update_rpe_", "update_band_"):
                if key.startswith(prefix) and str(value or "").strip():
                    return True
            if key.startswith("update_notes_"):
                shown = submitted_data.get("note_was_" + key[len("update_notes_"):])
                if shown is not None and (value or "").replace("\r\n", "\n").strip() != shown.replace("\r\n", "\n").strip():
                    return True
        return False

    def last_used_unit_for_exercise(self, chosen_exercise):
        """The unit this user last logged `chosen_exercise` in, across all
        history - so the Kg/Lbs/Other toggle on /training_session defaults to
        whatever they used last time, instead of always starting on Kg."""
        if not chosen_exercise:
            return "kg"

        exercise_row = self.find_exercise_id_db(chosen_exercise)
        if not exercise_row:
            return "kg"

        current_user_id = self.current_user_id_db()
        last_entry = (
            db.session.query(ExerciseEntries.unit)
            .join(Sessions, ExerciseEntries.session_id == Sessions.session_id)
            .filter(
                ExerciseEntries.exercise_id == exercise_row[0],
                Sessions.user_id == current_user_id,
            )
            .order_by(desc(ExerciseEntries.entry_id))
            .first()
        )
        return last_entry[0] if last_entry and last_entry[0] in WEIGHT_UNITS else "kg"

    def repeat_set(self, chosen_exercise, workout_id, chosen_day):
        """Append a copy of a previous set for `chosen_exercise` to today's session.

        Precedence:
          1. If this exercise already has sets in TODAY's session, copy the
             last one (highest set_number). This is the normal in-workout case.
          2. Otherwise fall back to the HEAVIEST set of the most recent earlier
             session that contains this exercise - the right anchor to start
             from for progressive overload.

        Everything is scoped to the logged-in user: workout_ids are resolved
        from user_id, and every session query filters on user_id as well.
        """
        if not chosen_exercise:
            return None

        user_id = self.current_user_id_db()

        exercise_row = self.find_exercise_id_db(chosen_exercise)
        if not exercise_row:
            print(f"repeat_set: unknown exercise '{chosen_exercise}'")
            return None
        exercise_id = exercise_row[0]

        # Freestyle ("c") has no plan row to resolve: its session is the shared
        # custom one (created lazily, linked to the mesocycle), and its history
        # is every session of this user that contains the exercise - a freestyle
        # exercise is often one the user also did in a planned workout.
        is_custom = chosen_day == "c"

        if is_custom:
            history_workout_ids = None
            target_session_id = self.create_custom_session()
        else:
            # WRITE target: latest mesocycle only.
            current_workout_id = self._current_workout_id(user_id, chosen_day)
            if current_workout_id is None:
                print(
                    f"repeat_set: no workout named '{chosen_day}' in this user's "
                    f"current mesocycle"
                )
                return None

            # READ history: deliberately spans older mesocycles, so the first
            # session of a new mesocycle still has numbers to build on.
            history_workout_ids = self._user_workout_ids(user_id, chosen_day)

            # 1. Resolve the TARGET session first - today's, created if missing.
            target_session_id = self._todays_session_id(
                user_id, current_workout_id, create=True
            )
        if target_session_id is None:
            return None

        # 2. Prefer the last set already logged today for this exercise.
        source_entry = self._last_entry(target_session_id, exercise_id)

        # 3. Fallback: heaviest set from the most recent earlier session.
        if source_entry is None:
            if is_custom:
                previous_session_ids = [
                    row[0]
                    for row in db.session.query(Sessions.session_id)
                    .filter(
                        Sessions.user_id == user_id,
                        Sessions.session_id != target_session_id,
                    )
                    .order_by(desc(Sessions.session_date), desc(Sessions.session_id))
                    .all()
                ]
            else:
                previous_session_ids = self._previous_session_ids(
                    user_id, history_workout_ids, exclude_session_id=target_session_id
                )
            for previous_session_id in previous_session_ids:
                source_entry = self._heaviest_entry(previous_session_id, exercise_id)
                if source_entry is not None:
                    break

        if source_entry is None:
            # Exercise never logged by this user - nothing to copy.
            return None

        # set_number is counted on the TARGET session, not the source one.
        try:
            new_entry = ExerciseEntries(
                session_id=target_session_id,
                exercise_id=exercise_id,
                set_number=self._next_set_number(target_session_id, exercise_id),
                reps=source_entry.reps,
                weight=source_entry.weight,
                rpe=source_entry.rpe,
                notes="",
                unit=source_entry.unit,
            )
            new_entry.band_kg = source_entry.band_kg
            self._stamp_stopwatch(new_entry, target_session_id)
            db.session.add(new_entry)
            db.session.commit()
            return new_entry
        except SQLAlchemyError as e:
            db.session.rollback()
            print(
                f"repeat_set: rolling back, {e} "
                f"(line {inspect.currentframe().f_lineno})"
            )
            return None

    def recent_entries(self, exercise_name, limit=3):
        """The user's last `limit` sets of an exercise, newest first, from any
        workout - for the popup Repeat opens when it has nothing to copy.
        Each: {"date", "weight", "unit", "reps", "rpe", "band_kg"}; weight
        as logged (see _weight_as_logged)."""
        exercise_row = self.find_exercise_id_db(exercise_name) if exercise_name else None
        if not exercise_row:
            return []
        rows = (
            db.session.query(ExerciseEntries, Sessions.session_date)
            .join(Sessions, ExerciseEntries.session_id == Sessions.session_id)
            .filter(
                Sessions.user_id == self.current_user_id_db(),
                ExerciseEntries.exercise_id == exercise_row[0],
            )
            .order_by(
                desc(Sessions.session_date),
                desc(ExerciseEntries.set_number),
                desc(ExerciseEntries.entry_id),
            )
            .limit(limit)
            .all()
        )
        return [
            {
                "date": f"{day.day}.{day.month}.{day.year}",
                "weight": self._weight_as_logged(entry.weight),
                "unit": entry.unit or "kg",
                "reps": entry.reps,
                "rpe": entry.rpe,
                "band_kg": entry.band_kg,
            }
            for entry, day in rows
        ]

    def jinja_sets_function(self, chosen_day, chosen_exercise):
        user = Users.query.filter_by(username=current_user.username).first()
        user_id_db = user.user_id

        if chosen_exercise:
            exercise_id = self.find_exercise_id_db(chosen_exercise)[0]
        else:
            return None

        if not exercise_id:
            print(f"Exercise '{chosen_exercise}' not found.")
            return None

        workout_id_from_db = (
            db.session.query(WorkoutPlan.workout_id)
            .filter(
                WorkoutPlan.workout_name == chosen_day,
                WorkoutPlan.user_id == user_id_db,
            )
            .order_by(desc(WorkoutPlan.created_at))
            .first()
        )

        if workout_id_from_db:
            today = datetime.combine(date.today(), datetime.min.time())
            tomorrow = today + timedelta(days=1)

            if chosen_day != "c":
                desired_session = (
                    db.session.query(Sessions.session_id)
                    .filter(
                        Sessions.user_id == user_id_db,
                        Sessions.workout_id == workout_id_from_db[0],
                        Sessions.session_date >= today,
                        Sessions.session_date < tomorrow,
                    )
                    .first()
                )
            else:
                desired_session = (
                    db.session.query(Sessions.session_id)
                    .filter(
                        Sessions.user_id == user_id_db,
                        Sessions.workout_id == "c",
                        Sessions.session_date >= today,
                        Sessions.session_date < tomorrow,
                    )
                    .first()
                )

            if desired_session:
                try:
                    relevant_exercise_sets = (
                        db.session.query(ExerciseEntries)
                        .filter(
                            ExerciseEntries.session_id == desired_session[0],
                            ExerciseEntries.exercise_id == exercise_id,
                        )
                        .all()
                    )

                    return relevant_exercise_sets
                except Exception as e:
                    print(f"Exception in jinja_sets_function: {e}")
                    db.session.rollback()  # Rollback the session
                    return None

            else:
                return None
        else:
            print("Workout ID not found.")
            return None

    def delete_set(self, submitted_data):
        try:
            # Check if 'delete' key exists and if it contains values
            if "delete" in submitted_data:
                # request.form is a MultiDict - one "delete" checkbox per
                # row, all sharing that name, so getlist() is what actually
                # returns every value checked. Indexing it (submitted_data[
                # "delete"]) only ever returns the first one as a plain str,
                # never a list, so the old isinstance(..., list) check here
                # could never take that branch - it silently dropped every
                # checked box past the first. Callers that already flattened
                # the form into a plain dict (no getlist) still fall back to
                # that single value.
                entry_ids_to_delete = (
                    submitted_data.getlist("delete")
                    if hasattr(submitted_data, "getlist")
                    else [submitted_data["delete"]]
                )

                # Only the user's own sets - an id typed into the form by
                # hand must not reach anybody else's.
                entry_ids_to_delete = [
                    entry_id for (entry_id,) in
                    db.session.query(ExerciseEntries.entry_id)
                    .join(Sessions, Sessions.session_id == ExerciseEntries.session_id)
                    .filter(
                        ExerciseEntries.entry_id.in_(entry_ids_to_delete),
                        Sessions.user_id == self.current_user_id_db(),
                    )
                ]
                if not entry_ids_to_delete:
                    return

                # A superset partner of a deleted set stays, just unlinked.
                db.session.query(ExerciseEntries).filter(
                    ExerciseEntries.superset_of.in_(entry_ids_to_delete)
                ).update({ExerciseEntries.superset_of: None}, synchronize_session=False)

                # Execute the delete statement using SQLAlchemy
                stmt = delete(ExerciseEntries).where(
                    ExerciseEntries.entry_id.in_(entry_ids_to_delete)
                )
                db.session.execute(stmt)
                db.session.commit()
        except KeyError:
            db.session.rollback()
        except Exception as e:
            db.session.rollback()
            print(f"Error during deletion: {e}")

    def exercise_preview(
        self, workout_id, workout_key, chosen_exercise, chosen_day_by_user, workouts_id
    ):
        user_id_db = self.current_user_id_db()
        preview = {
            "exercise": None,
            "sets": None,
            "reps": None,
            "weight": None,
            "rpe": None,
            "notes": None,
            "done": None,
        }
        preview_data = []

        today = datetime.combine(date.today(), datetime.min.time())
        tomorrow = today + timedelta(days=1)

        if workout_id and workout_key is not None:
            # Same sort as /create_workout and the exercise dropdown, so the
            # preview lists the workout in the order it is actually trained.
            select_all_exercises = self._workout_exercises_ordered(
                workout_id[workout_key]
            )

            # Find last session ID -> if not, preview will be all none
            last_session_id = (
                db.session.query(Sessions)
                .filter(Sessions.user_id == user_id_db)
                .order_by(desc(Sessions.session_id))
                .first()
            )
            if last_session_id:
                if select_all_exercises:
                    # Populate dict with exercises
                    for exers in select_all_exercises:
                        exercise_name = self.find_exercise_name_db(exers.exercise_id)[0]

                        # Fetch the latest ExerciseEntries for the current exercise
                        latest_entry = (
                            db.session.query(ExerciseEntries)
                            .filter(ExerciseEntries.exercise_id == exers.exercise_id)
                            .order_by(desc(ExerciseEntries.entry_id))
                            .first()
                        )

                        # Map the chosen day to the actual workout_id
                        workout_id_hopefully = workouts_id[chosen_day_by_user]

                        # Check if a session already exists for today
                        try:
                            today_session = (
                                db.session.query(Sessions.session_id)
                                .filter(
                                    and_(
                                        Sessions.workout_id == workout_id_hopefully,
                                        Sessions.user_id == user_id_db,
                                        Sessions.session_date >= today,
                                        Sessions.session_date < tomorrow,
                                    )
                                )
                                .first()[0]
                            )
                        except TypeError as e:
                            db.session.rollback()
                            today_session = None

                        done = None

                        if latest_entry and today_session:
                            if latest_entry.session_id != today_session:
                                """print(latest_entry.session_id, ' : ', today_session)
                                print("We are green bro")"""
                                pass
                            else:
                                """print(latest_entry.session_id, ' : ', today_session)
                                print("We are not green bro")"""
                                done = "yes"
                        else:
                            pass

                        # Sets still to do: the prescribed sets minus those
                        # logged in today's session - counting down to 0 by
                        # the end of the workout, never below it (extra sets
                        # leave it at 0).
                        sets_left = exers.prescribed_sets
                        if sets_left is not None and today_session:
                            done_today = (
                                db.session.query(func.count(ExerciseEntries.entry_id))
                                .filter(
                                    ExerciseEntries.session_id == today_session,
                                    ExerciseEntries.exercise_id == exers.exercise_id,
                                )
                                .scalar()
                            ) or 0
                            sets_left = max(sets_left - done_today, 0)

                        # Populate the preview entry with data from the latest_entry or default values
                        preview_entry = {
                            "exercise": exercise_name,
                            # Row key for the reorder mode on /training_session.
                            "id": exers.workout_exercise_id,
                            "sets": sets_left,
                            "reps": (
                                latest_entry.reps
                                if latest_entry and latest_entry.reps is not None
                                else 0
                            ),
                            "weight": (
                                latest_entry.weight
                                if latest_entry and latest_entry.weight is not None
                                else 0
                            ),
                            "rpe": (
                                latest_entry.rpe
                                if latest_entry and latest_entry.rpe is not None
                                else 0
                            ),
                            "notes": (
                                latest_entry.notes
                                if latest_entry and latest_entry.notes
                                else ""
                            ),
                            "done": done,
                        }

                        preview_data.append(preview_entry)

                    return preview_data

                else:

                    return {None: None}
            else:
                for exers in select_all_exercises:
                    exercise_name = self.find_exercise_name_db(exers.exercise_id)[0]

                    if exercise_name and exers.prescribed_sets:
                        preview_entry = {
                            "exercise": exercise_name,
                            # Row key for the reorder mode on /training_session.
                            "id": exers.workout_exercise_id,
                            "sets": exers.prescribed_sets,
                            "reps": 0,
                            "weight": 0,
                            "rpe": None,
                            "notes": None,
                            "done": None,
                        }
                        preview_data.append(preview_entry)
                return preview_data

    # Modify sets which user already saved
    def modify_set(self, submitted_data):
        """Edits to the sets already logged, from the set table on Training
        Session and Intuitive Training: update_<field>_<entry_id>.

        Kg / Reps / RPE / Band show the logged value as the placeholder only,
        so an empty field keeps it and a typed number replaces it.

        The note is in its field itself, to change or add to, and
        note_was_<entry_id> is the note as the page showed it. Only a note that
        differs from that is saved: emptied, the note goes; untouched, it never
        overwrites a newer edit (made on /progress in another tab, say). A page
        from before note_was_ - still open on a phone over a deploy - had the
        note as the placeholder, so there an empty field keeps it as before.

        Only the user's own sets: the ids come from the form."""
        entry_ids = set()
        for key in submitted_data:
            if key.startswith("update_"):
                try:
                    entry_ids.add(int(key.rsplit("_", 1)[-1]))
                except ValueError:
                    continue
        if not entry_ids:
            return

        def note_text(value):
            # A textarea sends its line breaks as \r\n.
            return (value or "").replace("\r\n", "\n").strip()

        entries = (
            db.session.query(ExerciseEntries)
            .join(Sessions, ExerciseEntries.session_id == Sessions.session_id)
            .filter(
                ExerciseEntries.entry_id.in_(entry_ids),
                Sessions.user_id == self.current_user_id_db(),
            )
            .all()
        )
        for entry in entries:
            entry_id = entry.entry_id
            # "82,5" from a phone's comma keypad means 82.5.
            reps = (submitted_data.get(f"update_reps_{entry_id}") or "").replace(",", ".") or None
            weight = (submitted_data.get(f"update_weight_{entry_id}") or "").replace(",", ".") or None
            rpe = (submitted_data.get(f"update_rpe_{entry_id}") or "").replace(",", ".") or None
            band = (submitted_data.get(f"update_band_{entry_id}") or "").replace(",", ".") or None

            notes = None  # None: the note stays as it is
            if f"update_notes_{entry_id}" in submitted_data:
                typed = note_text(submitted_data[f"update_notes_{entry_id}"])
                shown = submitted_data.get(f"note_was_{entry_id}")
                if shown is None:
                    notes = typed or None
                elif typed != note_text(shown):
                    notes = typed  # "" - no note, as a set logged without one

            try:
                entry.reps = reps if reps else entry.reps
                entry.weight = weight if weight else entry.weight
                entry.rpe = rpe if rpe else entry.rpe
                if notes is not None:
                    entry.notes = notes
                if band is not None:
                    # 0 takes the band off the set
                    entry.band_kg = float(band) or None

                db.session.commit()
            except Exception as e:
                print(f"Changing your set data failed because of {e}")
                db.session.rollback()

    # Ownership-checked single-entry save for the /progress inline editor.
    # Unlike modify_set (used by /training_session's bulk form), this is
    # reachable over AJAX from any browser tab, so it verifies the entry
    # actually belongs to the caller before touching it.
    def update_progress_entry(self, entry_id, reps, weight, rpe, notes):
        current_user_id = self.current_user_id_db()

        entry = (
            db.session.query(ExerciseEntries)
            .join(Sessions, ExerciseEntries.session_id == Sessions.session_id)
            .filter(
                ExerciseEntries.entry_id == entry_id,
                Sessions.user_id == current_user_id,
            )
            .first()
        )
        if not entry:
            return {"ok": False, "error": tr("Set not found.")}

        def parse_number(value, cast, minimum, maximum, label):
            if value is None or str(value).strip() == "":
                return True, None
            try:
                number = cast(value)
            except (TypeError, ValueError):
                return False, tr("{label} must be a number.", label=label)
            if number < minimum or (maximum is not None and number > maximum):
                if maximum is not None:
                    return False, tr("{label} must be between {min} and {max}.",
                                     label=label, min=minimum, max=maximum)
                return False, tr("{label} must be {min} or more.", label=label, min=minimum)
            return True, number

        ok, reps_val = parse_number(reps, int, 0, None, tr("Repetitions"))
        if not ok:
            return {"ok": False, "error": reps_val}

        ok, weight_val = parse_number(weight, float, 0, 501, tr("Weight"))
        if not ok:
            return {"ok": False, "error": weight_val}

        ok, rpe_val = parse_number(rpe, float, 0, 10, "RPE")
        if not ok:
            return {"ok": False, "error": rpe_val}

        notes_val = (notes or "").strip()
        if len(notes_val) > 150:
            return {"ok": False, "error": tr("Notes can be at most 150 characters.")}

        # /progress shows each weight as it was logged, next to its own unit
        # (see _weight_as_logged), so a value typed in here is in that same
        # unit - the entry keeps it. A wrong unit is the fix-unit button's job.

        entry.reps = reps_val
        entry.weight = weight_val
        entry.rpe = rpe_val
        entry.notes = notes_val

        try:
            db.session.commit()
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"Saving progress entry {entry_id} failed because of {e}")
            return {"ok": False, "error": tr("Could not save, try again.")}

        return {
            "ok": True,
            "entry": {
                "entry_id": entry.entry_id,
                "reps": entry.reps or 0,
                "weight": self._weight_as_logged(entry.weight),
                "unit": entry.unit or "kg",
                "rpe": entry.rpe or 0,
                "notes": entry.notes or "",
            },
        }

    # Ownership-checked delete for the /progress inline editor's red "x" -
    # mainly for a set the "repeat last set" button duplicated by accident.
    def delete_progress_entry(self, entry_id):
        current_user_id = self.current_user_id_db()

        entry = (
            db.session.query(ExerciseEntries)
            .join(Sessions, ExerciseEntries.session_id == Sessions.session_id)
            .filter(
                ExerciseEntries.entry_id == entry_id,
                Sessions.user_id == current_user_id,
            )
            .first()
        )
        if not entry:
            return {"ok": False, "error": tr("Set not found.")}

        db.session.query(ExerciseEntries).filter(ExerciseEntries.superset_of == entry.entry_id).update(
            {ExerciseEntries.superset_of: None}, synchronize_session=False)
        db.session.delete(entry)
        try:
            db.session.commit()
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"delete_progress_entry: rolling back, {e}")
            return {"ok": False, "error": tr("Could not delete, try again.")}

        return {"ok": True, "entry_id": entry_id}

    # Ownership-checked unit repair for the /progress inline editor's "fix
    # unit" button. Two different mistakes, two different repairs:
    #   convert=False - the unit was wrong, the number right (typed the
    #     machine's 50 with the toggle on Kg): only the unit tag changes.
    #   convert=True  - the weight was right, in the other unit (a set saved
    #     as 36.29 kg among 80 lbs ones): the number is recalculated, kg <->
    #     lbs only - "other" is a machine's own scale, with no factor.
    # restore_weight (one set only) puts back an exact number - the undo of
    # a conversion, without the rounding of converting back.
    def fix_entry_unit(self, entry_id, target_unit, scope, convert=False, restore_weight=None):
        if target_unit not in WEIGHT_UNITS:
            return {"ok": False, "error": tr("Unknown unit.")}
        if scope not in ("entry", "session"):
            return {"ok": False, "error": tr("Unknown scope.")}
        if restore_weight is not None:
            try:
                restore_weight = float(restore_weight)
            except (TypeError, ValueError):
                return {"ok": False, "error": tr("{label} must be a number.", label=tr("Weight"))}
            if scope != "entry" or restore_weight < 0:
                return {"ok": False, "error": tr("Could not save, try again.")}

        current_user_id = self.current_user_id_db()

        entry = (
            db.session.query(ExerciseEntries)
            .join(Sessions, ExerciseEntries.session_id == Sessions.session_id)
            .filter(
                ExerciseEntries.entry_id == entry_id,
                Sessions.user_id == current_user_id,
            )
            .first()
        )
        if not entry:
            return {"ok": False, "error": tr("Set not found.")}

        if scope == "entry":
            targets = [entry]
        else:
            # Every set of THIS exercise logged in the same session - the
            # realistic mistake is forgetting to flip the toggle before doing
            # all the sets of one exercise, not the whole day's workout (that
            # would also retag unrelated exercises logged in kg on purpose).
            targets = (
                db.session.query(ExerciseEntries)
                .join(Sessions, ExerciseEntries.session_id == Sessions.session_id)
                .filter(
                    ExerciseEntries.session_id == entry.session_id,
                    ExerciseEntries.exercise_id == entry.exercise_id,
                    Sessions.user_id == current_user_id,
                )
                .all()
            )

        for row in targets:
            if restore_weight is not None:
                row.weight = restore_weight
            elif convert and row.weight and row.unit != target_unit:
                row.weight = self._converted_weight(row.weight, row.unit or "kg", target_unit)
            row.unit = target_unit

        try:
            db.session.commit()
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"fix_entry_unit: rolling back, {e} (line {inspect.currentframe().f_lineno})")
            return {"ok": False, "error": tr("Could not save, try again.")}

        return {
            "ok": True,
            "updated": [
                {
                    "entry_id": row.entry_id,
                    "unit": row.unit,
                    "weight": self._weight_as_logged(row.weight),
                }
                for row in targets
            ],
        }

    def sets_to_do(self, chosen_exercise, chosen_day):
        current_user_id = self.current_user_id_db()
        # Exercise id
        try:
            exercise_id = self.find_exercise_id_db(chosen_exercise)[0]
        except Exception as e:
            exercise_id = None
            print(f"exercise_id is None probably: {e}")

        if exercise_id:
            workout_id = (
                db.session.query(WorkoutPlan.workout_id)
                .filter(
                    WorkoutPlan.user_id == current_user_id,
                    WorkoutPlan.workout_name == chosen_day,
                )
                .order_by(desc(WorkoutPlan.created_at))
                .first()
            )

            if workout_id:
                # Search workout_exercise_id for prescribed sets
                specific_exercise = (
                    db.session.query(WorkoutExercises)
                    .filter(
                        WorkoutExercises.workout_id == workout_id[0],
                        WorkoutExercises.exercise_id == exercise_id,
                    )
                    .first()
                )

                if specific_exercise:
                    return specific_exercise.prescribed_sets
                else:
                    return None

    def current_exercise_info(self, chosen_exercise, chosen_day):
        current_user_id = self.current_user_id_db()
        # Exercise id
        try:
            exercise_id = self.find_exercise_id_db(chosen_exercise)[0]
        except Exception as e:
            exercise_id = None
            print(f"exercise_id is None probably: {e}")

        if exercise_id:
            previous_exercise_entry = (
                db.session.query(ExerciseEntries)
                .join(Sessions, ExerciseEntries.session_id == Sessions.session_id)
                .filter(
                    ExerciseEntries.exercise_id == exercise_id,
                    Sessions.user_id == current_user_id,
                )
                .order_by(
                    desc(ExerciseEntries.session_id),
                    desc(ExerciseEntries.weight),
                    desc(ExerciseEntries.reps),
                )
                .first()
            )

            # Get the heaviest weight for the exercise in the last session
            # Ensure previous_exercise_entry exists
            if previous_exercise_entry:
                # Get the heaviest weight entry for that session and exercise
                heaviest_weight_entry = (
                    db.session.query(ExerciseEntries)
                    .filter(
                        ExerciseEntries.exercise_id
                        == previous_exercise_entry.exercise_id,
                        ExerciseEntries.session_id
                        == previous_exercise_entry.session_id,
                    )
                    .order_by(desc(ExerciseEntries.weight))
                    .first()
                )
            else:
                heaviest_weight_entry = None

            if heaviest_weight_entry:
                return heaviest_weight_entry
            else:
                return None

    def show_tables_to_user(self, current_user) -> dict:
        current_user_id = self.current_user_id_db()

        # Find all workouts and exercises for this user. Return dict
        mesocycle_info = {}
        workout_ids = []

        user_mesocycles = (
            db.session.query(Mesocycles)
            .filter(Mesocycles.user_id == current_user)
            # Newest first: the mesocycle you are training in now sits at the
            # top of the dropdowns on /workout_plan_page and /progress.
            .order_by(desc(Mesocycles.mesocycle_id))
            .all()
        )

        for i, x in enumerate(user_mesocycles):
            # Find workout_id and add it to dict.
            #
            # workout_name == "c" is an intuitive-training day, created on the
            # fly by create_custom_workout_plan() and hung off whatever
            # mesocycle happened to be newest at the time. Those are one-off
            # sessions, not part of a plan, so they must not show up as workout
            # days on /workout_plan_page or /progress. find_users_weeks()
            # already excludes them the same way for /create_workout.
            # The sessions and sets recorded against them are untouched - only
            # these plan listings stop showing them.
            workout_id = (
                db.session.query(WorkoutPlan.workout_id)
                .filter(
                    WorkoutPlan.mesocycle_id == x.mesocycle_id,
                    WorkoutPlan.workout_name.isnot(None),
                    WorkoutPlan.workout_name != "c",
                )
                .all()
            )

            if workout_id:
                for work_id in workout_id:
                    workout_ids.append(work_id[0])

                # {i:{meso_id: meso_name, duration: weeks, per_week: times}}
                mesocycle_info[i] = {
                    x.name: x.mesocycle_id,
                    "duration": x.mesocycle_duration_weeks,
                    "per_week": x.workouts_per_week,
                    "workout_ids": workout_ids,
                }

                workout_ids = []

        return mesocycle_info

    def tables_informations(self, chosen_mesocycle: str, mesocycle_info: dict) -> dict:
        # Initialize variables with default values
        mesocycle_id = None
        duration = None
        per_week = None
        workout_ids = None

        workouts_from_db = {}
        # Search and assign mesocycle name to relevant dict
        for key, value in mesocycle_info.items():
            if chosen_mesocycle in value:
                mesocycle_id = value[chosen_mesocycle]
                duration = value.get("duration")
                per_week = value.get("per_week")
                workout_ids = value.get("workout_ids")
                break

        if workout_ids:
            for wid in workout_ids:
                workout_name_db = (
                    db.session.query(WorkoutPlan.workout_name)
                    .filter(
                        WorkoutPlan.workout_id == wid,
                    )
                    .first()
                )
                if workout_name_db:
                    w_name_to_dict = workout_name_db[0]
                    workout_exercises = self._workout_exercises_ordered(wid)

                    # Initialize a dictionary for this workout
                    exercise_dict = {}
                    if workout_exercises:
                        for wex in workout_exercises:
                            try:
                                exercise_name = self.find_exercise_name_db(
                                    wex.exercise_id
                                )[0]
                                exercise_details = {
                                    "rest": wex.rest_period,
                                    "sets": wex.prescribed_sets,
                                }
                                # Add exercise details to the dictionary
                                exercise_dict[exercise_name] = exercise_details
                            except Exception as e:
                                print(f"Could not find your exercise name: {e}")

                    # Add the constructed exercise_dict to the main dictionary under the workout name
                    workouts_from_db[w_name_to_dict] = exercise_dict

        return workouts_from_db

    # The mini chart in a Workout Plan row's details: its drawing box, in SVG
    # units - the width the points spread over, and room above them for a
    # value and below them for a date.
    PLAN_CHART = {"width": 320, "height": 96, "side": 24, "top": 24, "bottom": 22}

    def plan_weights(self, exercise_names, chosen_mesocycle=None, mesocycle_info=None) -> dict:
        """What the Workout Plan page shows for each exercise: the Last / Max
        columns and the progress chart a tap on the row opens.

        {exercise name: {"last", "max", "points"}}, only for exercises logged
        in the chosen mesocycle - the plan's numbers come from that mesocycle
        alone, so an old block (or a typo in one) never shows in a new one:
          last   - the heaviest set of the latest session with this exercise
          max    - the heaviest set of the mesocycle, more reps breaks a tie
          points - one per session with this exercise, oldest first
                   (see _plan_points)
        A set is {"weight", "unit", "reps", "timed"}.

        Heaviest is compared in kg, so 100 lbs loses to 50 kg. Holds compare
        seconds (stored in reps); exercises never done with a weight compare
        reps.
        """
        names = set(exercise_names)
        user_id = self.current_user_id_db()
        if not names or user_id is None:
            return {}

        # Every set of these exercises, filtered to the mesocycle below -
        # "weighted" is decided on the mesocycle's sets too.
        rows = (
            db.session.query(
                Exercise.exercise_name,
                Exercise.is_timed,
                ExerciseEntries.session_id,
                Sessions.session_date,
                ExerciseEntries.entry_id,
                ExerciseEntries.weight,
                ExerciseEntries.unit,
                ExerciseEntries.reps,
                ExerciseEntries.rpe,
            )
            .join(ExerciseEntries, ExerciseEntries.exercise_id == Exercise.exercise_id)
            .join(Sessions, Sessions.session_id == ExerciseEntries.session_id)
            .filter(
                Sessions.user_id == user_id,
                Exercise.exercise_name.in_(names),
                ExerciseEntries.reps.isnot(None),
            )
            .order_by(Sessions.session_date, ExerciseEntries.set_number, ExerciseEntries.entry_id)
            .all()
        )

        in_mesocycle = self._plan_mesocycle_sessions(user_id, chosen_mesocycle, mesocycle_info)
        by_exercise = {}
        for row in rows:
            if row.session_id in in_mesocycle:
                by_exercise.setdefault(row.exercise_name, []).append(row)

        gaps = self._plan_rest_gaps({row.session_id for sets in by_exercise.values() for row in sets})

        result = {}
        for name, sets in by_exercise.items():
            timed = bool(sets[0].is_timed)
            weighted = not timed and any(row.weight for row in sets)
            key = (lambda row: (self._plan_kg(row), row.reps or 0)) if weighted else (lambda row: row.reps or 0)

            latest = [row for row in sets if row.session_id == sets[-1].session_id]
            result[name] = {
                "last": self._plan_set(max(latest, key=key), timed),
                "max": self._plan_set(max(sets, key=key), timed),
                "points": self._plan_points(sets, key, timed, weighted, gaps),
            }
        return result

    @staticmethod
    def _plan_kg(row):
        weight = row.weight or 0
        return lbs_to_kg(weight) if row.unit == "lbs" else weight

    @staticmethod
    def _plan_set(row, timed):
        return {"weight": row.weight or 0, "unit": row.unit or "kg", "reps": row.reps or 0, "timed": timed}

    def _plan_points(self, sets, key, timed, weighted, gaps):
        """The chart of one exercise in the chosen mesocycle - a point per
        session, oldest first:
          {"date", "top", "sets", "rpe_low", "rpe_high", "rest", "change", "x", "y"}
          top    - the heaviest set of that session, the point's label
          rest   - the average actual rest in seconds before its sets, None
                   where the times were not logged (see _plan_rest_gaps)
          change - against the first point: {"kind": "weight" | "reps" | "time",
                   "value": +/-number}, {"kind": "same"} or None on the first point
          x, y   - where the point sits in PLAN_CHART

        Height is the top set's weight; where the weight never changed in the
        mesocycle (or there is none), its reps or seconds instead."""
        sessions = {}
        for row in sets:
            sessions.setdefault(row.session_id, []).append(row)

        points = []
        for session_rows in sessions.values():
            top = max(session_rows, key=key)
            rpes = [row.rpe for row in session_rows if row.rpe]
            rests = [gaps[row.entry_id] for row in session_rows if row.entry_id in gaps]
            points.append({
                "date": session_rows[0].session_date,
                "row": top,
                "top": self._plan_set(top, timed),
                "sets": [self._plan_set(row, timed) for row in session_rows],
                "rpe_low": min(rpes) if rpes else None,
                "rpe_high": max(rpes) if rpes else None,
                "rest": round(sum(rests) / len(rests)) if rests else None,
            })
        if not points:
            return []

        by_weight = weighted and len({round(self._plan_kg(p["row"]), 2) for p in points}) > 1
        first = points[0]["row"]
        for i, point in enumerate(points):
            row = point.pop("row")
            point["value"] = self._plan_kg(row) if by_weight else (row.reps or 0)
            if i == 0:
                point["change"] = None
            elif weighted and round(self._plan_kg(row), 2) != round(self._plan_kg(first), 2):
                point["change"] = {"kind": "weight", "value": round(self._plan_kg(row) - self._plan_kg(first), 2)}
            elif (row.reps or 0) != (first.reps or 0):
                point["change"] = {"kind": "time" if timed else "reps", "value": (row.reps or 0) - (first.reps or 0)}
            else:
                point["change"] = {"kind": "same"}

        box = self.PLAN_CHART
        values = [p["value"] for p in points]
        low, high = min(values), max(values)
        if low == high:
            low, high = low - 1, high + 1
        span_x = box["width"] - 2 * box["side"]
        span_y = box["height"] - box["top"] - box["bottom"]
        for i, point in enumerate(points):
            point["x"] = round(box["width"] / 2 if len(points) == 1 else box["side"] + i * span_x / (len(points) - 1), 1)
            point["y"] = round(box["top"] + (high - point.pop("value")) / (high - low) * span_y, 1)
        return points

    def _plan_mesocycle_sessions(self, user_id, chosen_mesocycle, mesocycle_info):
        """The ids of the user's sessions in the chosen mesocycle: those of its
        training days, and the freestyle ("c") ones logged under it - the same
        two sources mesocycle_report_rows() reads."""
        workout_ids, slot = self._mesocycle_entry(chosen_mesocycle, mesocycle_info)
        mesocycle_id = slot.get(chosen_mesocycle)
        ids = set()
        if workout_ids:
            ids.update(
                row[0] for row in db.session.query(Sessions.session_id)
                .filter(Sessions.user_id == user_id, Sessions.workout_id.in_(workout_ids))
            )
        if mesocycle_id is not None:
            ids.update(
                row[0] for row in db.session.query(Sessions.session_id)
                .join(SessionMesocycles, SessionMesocycles.session_id == Sessions.session_id)
                .filter(
                    Sessions.user_id == user_id,
                    Sessions.workout_id == "c",
                    SessionMesocycles.mesocycle_id == mesocycle_id,
                )
            )
        return ids

    @staticmethod
    def _plan_rest_gaps(session_ids):
        """{entry_id: seconds} - for each set, the time since the set logged
        before it in the same session, the same gap set_gaps() shows: the rest
        and the set itself. Only the sets after an exercise's first one in a
        session are in it - the first one's gap is the walk over from another
        exercise. Sets logged before the time was stored have none."""
        if not session_ids:
            return {}
        rows = (
            db.session.query(
                ExerciseEntries.entry_id, ExerciseEntries.session_id,
                ExerciseEntries.exercise_id, ExerciseEntries.logged_at,
            )
            .filter(ExerciseEntries.session_id.in_(session_ids), ExerciseEntries.logged_at.isnot(None))
            .order_by(ExerciseEntries.session_id, ExerciseEntries.logged_at, ExerciseEntries.entry_id)
            .all()
        )
        gaps, previous, seen = {}, {}, set()
        for entry_id, session_id, exercise_id, logged_at in rows:
            before = previous.get(session_id)
            if before is not None and (session_id, exercise_id) in seen:
                gaps[entry_id] = max(0, int((logged_at - before).total_seconds()))
            previous[session_id] = logged_at
            seen.add((session_id, exercise_id))
        return gaps

    def workout_day_information(
        self, chosen_mesocycle: str, mesocycle_info: dict
    ) -> dict:
        # Initialize variables with default values
        mesocycle_id = None
        duration = None
        per_week = None
        workout_ids = None

        workouts_from_db = {}
        # Search and assign mesocycle name to relevant dict
        for key, value in mesocycle_info.items():
            if chosen_mesocycle in value:
                mesocycle_id = value[chosen_mesocycle]
                duration = value.get("duration")
                per_week = value.get("per_week")
                workout_ids = value.get("workout_ids")
                break

        if workout_ids:
            for wid in workout_ids:
                workouts_list = []
                workout_name_db = (
                    db.session.query(WorkoutPlan.workout_name)
                    .filter(
                        WorkoutPlan.workout_id == wid,
                    )
                    .first()
                )
                if workout_name_db:
                    w_name_to_dict = workout_name_db[0]
                    workout_exercises = self._workout_exercises_ordered(wid)

                    # print(f"what do we have here{workout_name_db[0]} - {wid}")

                    for exrs in workout_exercises:
                        exercise_name_for_list = self.find_exercise_name_db(
                            exrs.exercise_id
                        )[0]
                        workouts_list.append(exercise_name_for_list)
                    workouts_from_db[w_name_to_dict] = workouts_list

        return workouts_from_db

    # One exercise's logged sets across a set of sessions, in progress.html's
    # {date, reps, weight, rpe, notes, entry_id, unit} row shape - shared by
    # exercise_progress_data() for both the exercises still on the plan and
    # the ones since removed from it.
    def _entries_for_exercise(self, sessions, exercise_id, level_labels=None):
        """The sets of one exercise in these sessions, for /progress. With
        level_labels ({exercise_id: label}, the levels of a progression
        ladder) the sets of every level in it are taken, each tagged with
        its level's label as "level"."""
        ids = list(level_labels) if level_labels else [exercise_id]
        small_data_list = []
        for sess in sessions:
            find_exe = (
                db.session.query(ExerciseEntries)
                .filter(
                    ExerciseEntries.session_id == sess.session_id,
                    ExerciseEntries.exercise_id.in_(ids),
                )
                .order_by(ExerciseEntries.set_number.asc(), ExerciseEntries.entry_id.asc())
                .all()
            )
            for som in find_exe:
                small_data_list.append(
                    {
                        "entry_id": som.entry_id,
                        "date": f"{sess.session_date.day}.{sess.session_date.month}.{sess.session_date.year}",
                        "reps": som.reps or 0,
                        "weight": self._weight_as_logged(som.weight),
                        "rpe": som.rpe or 0,
                        "notes": som.notes or "",
                        "unit": som.unit or "kg",
                        "band_kg": som.band_kg,
                        "level": (level_labels or {}).get(som.exercise_id),
                        # done at another level than the plan row's own
                        "other_level": som.exercise_id != exercise_id,
                    }
                )
        return small_data_list

    # Information about progress prepared for jinja2
    def exercise_progress_data(self, workout_info, chosen_day, mesocycle_name):
        current_user_id = self.current_user_id_db()
        mesocycle_id = (
            db.session.query(Mesocycles.mesocycle_id)
            .filter(
                Mesocycles.name == mesocycle_name, Mesocycles.user_id == current_user_id
            )
            .first()[0]
        )

        result_set = {}

        if chosen_day and mesocycle_id:
            for key, value in workout_info.items():
                if chosen_day in key:
                    # I need to get first exercise user made in his mesocycle and last one -> date, reps weight, rpe
                    workout_id = (
                        db.session.query(WorkoutPlan.workout_id)
                        .filter(
                            WorkoutPlan.user_id == current_user_id,
                            WorkoutPlan.workout_name == key,
                            WorkoutPlan.mesocycle_id == mesocycle_id,
                        )
                        .order_by(desc(WorkoutPlan.created_at))
                        .first()[0]
                    )

                    # Find if workout Name == "c"
                    workout_id_c = (
                        db.session.query(WorkoutPlan)
                        .filter(
                            WorkoutPlan.user_id == current_user_id,
                            WorkoutPlan.workout_name == "c",
                            WorkoutPlan.mesocycle_id == mesocycle_id,
                        )
                        .order_by(desc(WorkoutPlan.created_at))
                        .first()
                    )

                    # First session exercise_entry
                    if workout_id:
                        try:
                            first_session = (
                                db.session.query(Sessions.session_id)
                                .filter(
                                    Sessions.user_id == current_user_id,
                                    Sessions.workout_id == workout_id,
                                )
                                .first()
                            )
                        except:
                            first_session = None
                            print("No data yet bro")
                        all_sessions = (
                            db.session.query(Sessions)
                            .filter(
                                Sessions.user_id == current_user_id,
                                Sessions.workout_id == workout_id,
                            )
                            .all()
                        )

                        # A day with no sessions yet just shows empty tables.
                        # Freestyle ("c") sessions are never pulled in here -
                        # they belong to /progress's "Custom Workouts" option,
                        # which scopes them to the chosen mesocycle.

                        exercises_in_workout = self._workout_exercises_ordered(
                            workout_id
                        )

                        if exercises_in_workout:
                            # A plan row that is a level of a progression
                            # ladder shows the sets of every level of it -
                            # tuck in weeks 1-3, advanced tuck from week 4 -
                            # in one table, each date tagged with its level,
                            # instead of the earlier levels trailing at the
                            # end as "(removed from plan)". Only when the day
                            # holds one level of that ladder; two rows of one
                            # ladder keep to their own sets.
                            from workout_management.progressions import ladder_of, level_of

                            def ladder_id(exercise_id):
                                level = level_of(self.find_exercise_name_db(exercise_id)[0])
                                return level["ladder"] if level else None

                            row_ladders = [ladder_id(x.exercise_id) for x in exercises_in_workout]
                            active_exercise_ids = set()
                            for exrs, row_ladder in zip(exercises_in_workout, row_ladders):
                                active_exercise_ids.add(exrs.exercise_id)
                                exercise_name = self.find_exercise_name_db(
                                    exrs.exercise_id
                                )[0]
                                level_labels = None
                                if row_ladder is not None and row_ladders.count(row_ladder) == 1:
                                    level_labels = {lv["exercise_id"]: lv["label"]
                                                    for lv in ladder_of(exercise_name)["levels"]}
                                    active_exercise_ids.update(level_labels)
                                result_set[exercise_name] = self._entries_for_exercise(
                                    all_sessions, exrs.exercise_id, level_labels
                                )

                            # An exercise removed from the plan mid-mesocycle
                            # no longer shows up in exercises_in_workout, but
                            # its already-logged sets are still sitting in
                            # these same sessions - find those by exercise_id
                            # directly instead of walking the (now missing)
                            # workout_exercises row, and label them so they
                            # read as history, not as something still active.
                            session_ids = [sess.session_id for sess in all_sessions]
                            removed_exercise_ids = (
                                db.session.query(ExerciseEntries.exercise_id)
                                .filter(
                                    ExerciseEntries.session_id.in_(session_ids),
                                    ExerciseEntries.exercise_id.notin_(active_exercise_ids),
                                )
                                .distinct()
                                .all()
                            )
                            for (removed_exercise_id,) in removed_exercise_ids:
                                exercise_name = self.find_exercise_name_db(
                                    removed_exercise_id
                                )[0]
                                result_set[f"{exercise_name} (removed from plan)"] = (
                                    self._entries_for_exercise(all_sessions, removed_exercise_id)
                                )

                            # print(f"result_set : {result_set}")
                            return result_set
        else:
            return {None: None}

    # Freestyle ("c") session dates for /progress's "Custom Workouts" picker,
    # newest first, restricted to sessions logged while `chosen_mesocycle` was
    # current - the same SessionMesocycles link mesocycle_report_rows() uses,
    # so a mesocycle's page never shows another mesocycle's freestyle days.
    # create_custom_session() only ever creates one "c" session per calendar
    # day, so date and session_id are 1:1 here.
    def custom_session_dates(self, chosen_mesocycle, mesocycle_info):
        _, meta = self._mesocycle_entry(chosen_mesocycle, mesocycle_info)
        mesocycle_id = meta.get(chosen_mesocycle)
        if mesocycle_id is None:
            return []

        user_id = self.current_user_id_db()
        rows = (
            db.session.query(Sessions.session_id, Sessions.session_date)
            .join(
                SessionMesocycles,
                SessionMesocycles.session_id == Sessions.session_id,
            )
            .filter(
                Sessions.user_id == user_id,
                Sessions.workout_id == "c",
                SessionMesocycles.mesocycle_id == mesocycle_id,
            )
            # Sessions are created lazily on the first logged set now, but
            # this still hides any empty ones left over from before that
            # change - a session with nothing in it isn't worth picking.
            .filter(
                db.session.query(ExerciseEntries.entry_id)
                .filter(ExerciseEntries.session_id == Sessions.session_id)
                .exists()
            )
            .order_by(desc(Sessions.session_date), desc(Sessions.session_id))
            .all()
        )
        durations = self.session_durations([row.session_id for row in rows])
        from_first_set = self.sessions_without_start([row.session_id for row in rows])
        result = []
        for row in rows:
            label = f"{row.session_date.day}.{row.session_date.month}.{row.session_date.year}"
            duration = self.format_duration(durations.get(row.session_id), row.session_id in from_first_set)
            result.append({
                "session_id": row.session_id,
                "label": label,
                "duration": duration,
                "option": f"{label} · {duration}" if duration else label,
            })
        return result

    def last_trained_day(self, chosen_mesocycle, mesocycle_info):
        """The training day of the user's newest session (with sets) in this
        mesocycle, for /progress to open by default: its workout_name, "c"
        for a freestyle session, or None when nothing was logged yet."""
        _, meta = self._mesocycle_entry(chosen_mesocycle, mesocycle_info)
        mesocycle_id = meta.get(chosen_mesocycle)
        if mesocycle_id is None:
            return None
        row = (
            db.session.query(Sessions.session_id, Sessions.workout_id)
            .join(SessionMesocycles, SessionMesocycles.session_id == Sessions.session_id)
            .filter(
                Sessions.user_id == self.current_user_id_db(),
                SessionMesocycles.mesocycle_id == mesocycle_id,
                db.session.query(ExerciseEntries.entry_id)
                .filter(ExerciseEntries.session_id == Sessions.session_id)
                .exists(),
            )
            .order_by(desc(Sessions.session_date), desc(Sessions.session_id))
            .first()
        )
        if row is None:
            return None
        if row.workout_id == "c":
            return "c"
        name = (
            db.session.query(WorkoutPlan.workout_name)
            .filter(WorkoutPlan.workout_id == row.workout_id)
            .scalar()
        )
        return name

    # Same {exercise: [{entry_id, date, reps, weight, rpe, notes}, ...]} shape
    # exercise_progress_data() returns, but scoped to a single freestyle
    # session instead of a mesocycle's full history - so progress.html renders
    # it with no template changes of its own.
    def custom_session_progress(self, session_id):
        if session_id is None:
            return {}

        session_row = (
            db.session.query(Sessions)
            .filter(Sessions.session_id == session_id)
            .first()
        )
        if session_row is None:
            return {}

        date_label = (
            f"{session_row.session_date.day}."
            f"{session_row.session_date.month}."
            f"{session_row.session_date.year}"
        )

        entries = (
            db.session.query(ExerciseEntries)
            .filter(ExerciseEntries.session_id == session_id)
            .order_by(
                ExerciseEntries.exercise_id.asc(),
                ExerciseEntries.set_number.asc(),
                ExerciseEntries.entry_id.asc(),
            )
            .all()
        )

        result = {}
        for entry in entries:
            exercise_name = self.find_exercise_name_db(entry.exercise_id)[0]
            result.setdefault(exercise_name, []).append(
                {
                    "entry_id": entry.entry_id,
                    "date": date_label,
                    "reps": entry.reps or 0,
                    "weight": self._weight_as_logged(entry.weight),
                    "rpe": entry.rpe or 0,
                    "notes": entry.notes or "",
                    "unit": entry.unit or "kg",
                    "band_kg": entry.band_kg,
                }
            )
        return result

    # A started stopwatch moves session_date back to the "Start" tap (see
    # _stamp_stopwatch). Further back than this before the first set and it is
    # not a warm-up but some other clock - the first set is used instead.
    LONGEST_WARM_UP = timedelta(hours=1)

    def session_durations(self, session_ids):
        """{session_id: minutes or None}. Start is the stopwatch's Start tap
        (session_date), or the first set if there was none; end is the last
        set logged. None for sessions logged before the stopwatch existed -
        their sets carry no times."""
        if not session_ids:
            return {}
        rows = (
            db.session.query(
                Sessions.session_id,
                Sessions.session_date,
                Sessions.started_by_stopwatch,
                func.min(func.coalesce(ExerciseEntries.started_at, ExerciseEntries.logged_at)),
                func.max(ExerciseEntries.logged_at),
            )
            .join(ExerciseEntries, ExerciseEntries.session_id == Sessions.session_id)
            .filter(Sessions.session_id.in_(session_ids))
            .group_by(Sessions.session_id)
            .all()
        )

        def as_datetime(value):
            # min()/max() over a column come back from SQLite as plain strings.
            if value is None or isinstance(value, datetime):
                return value
            try:
                return datetime.fromisoformat(str(value))
            except ValueError:
                return None

        durations = {sid: None for sid in session_ids}
        for session_id, session_date, started_by_stopwatch, first_set, last_set in rows:
            first_set, last_set = as_datetime(first_set), as_datetime(last_set)
            if first_set is None or last_set is None:
                continue
            start = first_set
            # No Start tap: session_date is only when the session was created.
            if started_by_stopwatch:
                session_date = self._local_to_utc(session_date)
            if started_by_stopwatch is not False and session_date is not None \
                    and timedelta(0) <= first_set - session_date <= self.LONGEST_WARM_UP:
                start = session_date
            durations[session_id] = max(0, round((last_set - start).total_seconds() / 60))
        return durations

    @staticmethod
    def _local_to_utc(moment):
        """A naive local time (the Start tap _stamp_stopwatch writes into
        session_date) as naive UTC, the form the sets' logged_at take."""
        if moment is None:
            return None
        return moment.astimezone(timezone.utc).replace(tzinfo=None)

    def session_times(self, session_ids):
        """{session_id: {"gym": minutes or None, "exercise": minutes or None}}
        for the Workout Durations table on /progress.

        gym: from the stopwatch's Start tap to the last set logged - None
        without a Start tap (or a Start more than LONGEST_WARM_UP before the
        first set, which is some other clock, not a warm-up).
        exercise: from the first set logged to the last one - None for
        sessions from before the stopwatch, whose sets carry no times."""
        if not session_ids:
            return {}
        rows = (
            db.session.query(
                Sessions.session_id,
                Sessions.session_date,
                Sessions.started_by_stopwatch,
                func.min(func.coalesce(ExerciseEntries.started_at, ExerciseEntries.logged_at)),
                func.min(ExerciseEntries.logged_at),
                func.max(ExerciseEntries.logged_at),
            )
            .join(ExerciseEntries, ExerciseEntries.session_id == Sessions.session_id)
            .filter(Sessions.session_id.in_(session_ids))
            .group_by(Sessions.session_id)
            .all()
        )

        def as_datetime(value):
            # min()/max() over a column come back from SQLite as plain strings.
            if value is None or isinstance(value, datetime):
                return value
            try:
                return datetime.fromisoformat(str(value))
            except ValueError:
                return None

        def minutes(start, end):
            return max(0, round((end - start).total_seconds() / 60))

        times = {sid: {"gym": None, "exercise": None} for sid in session_ids}
        for session_id, session_date, started_by_stopwatch, first_start, first_set, last_set in rows:
            first_start, first_set, last_set = as_datetime(first_start), as_datetime(first_set), as_datetime(last_set)
            if first_set is None or last_set is None:
                continue
            times[session_id]["exercise"] = minutes(first_set, last_set)
            start = self._local_to_utc(session_date) if started_by_stopwatch else None
            if start is not None and timedelta(0) <= (first_start or first_set) - start <= self.LONGEST_WARM_UP:
                times[session_id]["gym"] = minutes(start, last_set)
        return times

    def sessions_without_start(self, session_ids):
        """The session_ids among these whose duration runs from the first set,
        not a Start tap (stopwatch off or not started) - shown with "~".
        Sessions from before this was recorded are not among them."""
        if not session_ids:
            return set()
        return {
            sid for (sid,) in db.session.query(Sessions.session_id)
            .filter(Sessions.session_id.in_(session_ids), Sessions.started_by_stopwatch.is_(False))
        }

    @staticmethod
    def format_duration(minutes, from_first_set=False):
        """58 -> "58 min", 72 -> "1 h 12 min", None -> None. from_first_set
        prefixes "~": the warm-up before the first set is not in it."""
        if minutes is None:
            return None
        hours, mins = divmod(int(minutes), 60)
        text = f"{hours} h {mins} min" if hours else f"{mins} min"
        return "~" + text if from_first_set else text

    def set_gaps(self, entries):
        """{entry_id: "+2:35"} - for each set, the time since the set logged
        before it in the same session, whatever exercise that was: the rest
        and the set itself, one number. The session's first set has none."""
        session_ids = {entry.session_id for entry in entries or [] if entry.logged_at}
        if not session_ids:
            return {}
        rows = (
            db.session.query(ExerciseEntries.entry_id, ExerciseEntries.session_id, ExerciseEntries.logged_at)
            .filter(ExerciseEntries.session_id.in_(session_ids), ExerciseEntries.logged_at.isnot(None))
            .order_by(ExerciseEntries.session_id, ExerciseEntries.logged_at, ExerciseEntries.entry_id)
            .all()
        )
        gaps = {}
        previous = {}
        for entry_id, session_id, logged_at in rows:
            before = previous.get(session_id)
            if before is not None:
                hours, rest = divmod(max(0, int((logged_at - before).total_seconds())), 3600)
                mins, secs = divmod(rest, 60)
                gaps[entry_id] = f"+{hours}:{mins:02d}:{secs:02d}" if hours else f"+{mins}:{secs:02d}"
            previous[session_id] = logged_at
        return gaps

    def superset_partners(self, entries):
        """{entry_id: English name of the other exercise} for each of these
        sets that is part of a superset (the stopwatch's SS): the set it was
        linked to, or else the set linked to it. Sets of no superset are left
        out. For the "SS · Calf Raise" tag under a set."""
        ids = {entry.entry_id for entry in entries or [] if getattr(entry, "entry_id", None)}
        if not ids:
            return {}
        Partner = aliased(ExerciseEntries)
        pairs = (
            db.session.query(ExerciseEntries.entry_id, ExerciseEntries.superset_of, Partner.entry_id, Exercise.exercise_name)
            .join(Partner, or_(Partner.entry_id == ExerciseEntries.superset_of,
                               Partner.superset_of == ExerciseEntries.entry_id))
            .join(Exercise, Exercise.exercise_id == Partner.exercise_id)
            .filter(ExerciseEntries.entry_id.in_(ids))
            .all()
        )
        partners = {}
        for entry_id, superset_of, partner_id, name in pairs:
            # The set it was linked to wins over a set linked to it.
            if entry_id not in partners or partner_id == superset_of:
                partners[entry_id] = name
        return partners

    def progress_session_summary(self, progress):
        """The sessions behind a /progress table set, newest first:
        [{date, gym, exercise, sets}] - see session_times(). Read off the entry_ids already in the dict,
        so it covers exactly the sessions the tables below show."""
        entry_ids = [
            row["entry_id"]
            for rows in (progress or {}).values() if rows
            for row in rows if row.get("entry_id")
        ]
        if not entry_ids:
            return []

        sessions = (
            db.session.query(Sessions.session_id, Sessions.session_date,
                             func.count(ExerciseEntries.entry_id), Sessions.notes)
            .join(ExerciseEntries, ExerciseEntries.session_id == Sessions.session_id)
            .filter(
                Sessions.session_id.in_(
                    db.session.query(ExerciseEntries.session_id)
                    .filter(ExerciseEntries.entry_id.in_(entry_ids))
                )
            )
            .group_by(Sessions.session_id)
            .order_by(desc(Sessions.session_date))
            .all()
        )
        times = self.session_times([row[0] for row in sessions])
        return [
            {
                "date": f"{date_.day}.{date_.month}.{date_.year}",
                "gym": self.format_duration(times[session_id]["gym"]),
                "exercise": self.format_duration(times[session_id]["exercise"]),
                "sets": sets,
                "note": self.session_note_text(note),
            }
            for session_id, date_, sets, note in sessions
        ]

    @staticmethod
    def session_note_text(note):
        """A session's own note as written at Finish - "" for none. Sessions
        were always created with the placeholder "Null", which is no note."""
        note = (note or "").strip()
        return "" if note == "Null" else note

    def save_session_note(self, note):
        """The note from the stopwatch's Finish onto today's workout: the
        session of the user's newest set logged today (Training Session or
        Freestyle alike). Empty clears it. False when there is no set today."""
        today = datetime.combine(date.today(), datetime.min.time())
        session_id = (
            db.session.query(Sessions.session_id)
            .join(ExerciseEntries, ExerciseEntries.session_id == Sessions.session_id)
            .filter(Sessions.user_id == self.current_user_id_db(), Sessions.session_date >= today)
            .order_by(desc(ExerciseEntries.logged_at), desc(ExerciseEntries.entry_id))
            .limit(1)
            .scalar()
        )
        if session_id is None:
            return False
        db.session.get(Sessions, session_id).notes = \
            (note or "").replace("\r\n", "\n").strip()[:1000] or None
        db.session.commit()
        return True

    # --- Hints: a note to self by the exercise's name -----------------------

    HINT_KINDS = ("tip", "warn")

    def _open_hint(self, exercise):
        return (
            db.session.query(ExerciseHint)
            .filter(ExerciseHint.user_id == self.current_user_id_db(),
                    ExerciseHint.exercise == exercise,
                    ExerciseHint.done_at.is_(None))
            .order_by(desc(ExerciseHint.created_at))
            .first()
        )

    def exercise_hint(self, exercise):
        """The exercise's open hint for Training Session: {"text", "kind"},
        or None."""
        if not exercise:
            return None
        hint = self._open_hint(exercise)
        return {"text": hint.text, "kind": hint.kind} if hint else None

    def save_exercise_hint(self, exercise, text, kind):
        """Write the exercise's open hint - a new one or over the open one.
        Empty text takes it away. False for an exercise that does not exist."""
        if not exercise or not db.session.query(Exercise.exercise_id).filter(
                Exercise.exercise_name == exercise).first():
            return False
        text = " ".join((text or "").split())[:200]
        kind = kind if kind in self.HINT_KINDS else "tip"
        hint = self._open_hint(exercise)
        if not text:
            if hint:
                db.session.delete(hint)
        elif hint:
            hint.text, hint.kind = text, kind
        else:
            db.session.add(ExerciseHint(user_id=self.current_user_id_db(), exercise=exercise,
                                        text=text, kind=kind))
        db.session.commit()
        return True

    def done_exercise_hint(self, exercise):
        """Tick the exercise's open hint off - kept, with when."""
        hint = self._open_hint(exercise)
        if hint:
            hint.done_at = utcnow()
            db.session.commit()

    # --- Activity days (activities outside the gym) --------------------------

    def day_kinds(self, workouts_id):
        """Per plan day (in the order of workouts_id): "activity" for a day
        spent on an activity outside the gym, else "gym"."""
        kinds = dict(db.session.query(WorkoutPlan.workout_id, WorkoutPlan.kind)
                     .filter(WorkoutPlan.workout_id.in_(list(workouts_id or []))))
        return ["activity" if kinds.get(w) == ACTIVITY_DAY else "gym" for w in (workouts_id or [])]

    def set_day_kinds(self, submitted_data, weekly, workouts_id):
        """Create Workout's Gym / Activity switch of each day (kind_<day>).
        The exercises of a day turned into an activity day stay in the plan,
        only hidden - switched back, the day is as it was."""
        user_id = self.current_user_id_db()
        changed = False
        for day in range(min(weekly or 0, len(workouts_id or []))):
            choice = submitted_data.get(f"kind_{day}")
            if choice not in ("gym", "activity"):
                continue
            workout = db.session.get(WorkoutPlan, workouts_id[day])
            if workout is None or workout.user_id != user_id:
                continue
            kind = ACTIVITY_DAY if choice == "activity" else None
            if workout.kind != kind:
                workout.kind = kind
                changed = True
        if changed:
            db.session.commit()

    def _today_session_id(self, workout_id):
        """Today's session of a plan day, or None."""
        today = datetime.combine(date.today(), datetime.min.time())
        return (
            db.session.query(Sessions.session_id)
            .filter(Sessions.user_id == self.current_user_id_db(), Sessions.workout_id == workout_id,
                    Sessions.session_date >= today, Sessions.session_date < today + timedelta(days=1))
            .order_by(Sessions.session_id)
            .limit(1)
            .scalar()
        )

    def log_activity(self, day_key, workouts_id, form):
        """An activity from Training Session's activity form onto today's
        session of the plan day (made if there is none yet, as for a set).
        Returns (ok, message), the message translated."""
        from workout_management import activities as act
        entry = act.activity(form.get("activity"))
        if entry is None:
            return False, tr("Pick an activity.")
        variant = form.get("variant") or None
        if variant and variant not in dict(entry["variants"]):
            variant = None
        name = (form.get("name") or "").strip()[:60] or None
        if entry.get("name") and not name:
            return False, tr("Write what you did.")

        def whole(text):
            value = act.parse_number(text)
            return None if value is None else int(round(value))

        hours, minutes = whole(form.get("hours")) or 0, whole(form.get("minutes")) or 0
        duration = hours * 3600 + minutes * 60 or None
        values = {
            "duration_s": duration,
            "distance_m": act.to_metres(form.get("distance"), entry.get("distance")) if entry.get("distance") else None,
            "elevation_m": whole(form.get("elevation")) if entry.get("elevation") else None,
            "climbs": whole(form.get("climbs")) if entry.get("climbs") else None,
            "rpe": whole(form.get("rpe")) if form.get("rpe_set") == "1" else None,
            "avg_hr": whole(form.get("avg_hr")),
            "max_hr": whole(form.get("max_hr")),
        }
        if not duration:
            return False, tr("Enter how long it took.")
        limits = dict(act.ACTIVITY_LIMITS, avg_hr=act.ACTIVITY_LIMITS["heart_rate"],
                      max_hr=act.ACTIVITY_LIMITS["heart_rate"])
        for field, value in values.items():
            low, high = limits[field]
            if value is not None and not low <= value <= high:
                return False, tr("Some value is out of range - check it, please.")
        grade = (form.get("grade") or "").strip()[:10] or None if entry.get("climbs") else None
        started = None
        try:
            started_ms = int(form.get("started_at") or 0)
            if started_ms > 0:
                started = datetime.fromtimestamp(started_ms / 1000, tz=timezone.utc).replace(tzinfo=None)
        except (TypeError, ValueError, OverflowError, OSError):
            started = None

        fields = dict(activity=entry["key"], variant=variant, name=name if entry.get("name") else None,
                      grade=grade, notes=(form.get("notes") or "").strip()[:500] or None, **values)

        # A fix of one logged earlier (activity_id): the same row, its day kept.
        edit_id = whole(form.get("activity_id"))
        if edit_id:
            row = (db.session.query(ActivityEntry)
                   .filter(ActivityEntry.activity_entry_id == edit_id,
                           ActivityEntry.user_id == self.current_user_id_db())
                   .first())
            if row is None:
                return False, tr("The activity could not be saved.")
            for key, value in fields.items():
                setattr(row, key, value)
            if started:
                row.started_at = started
            db.session.commit()
            return True, tr("Activity updated.")

        if day_key is None or day_key >= len(workouts_id or []):
            return False, tr("Pick the day first.")
        self.add_session_to_db(day_key, workouts_id)
        session_id = self._today_session_id(workouts_id[day_key])
        if session_id is None:
            return False, tr("The activity could not be saved.")
        db.session.add(ActivityEntry(
            user_id=self.current_user_id_db(), session_id=session_id, started_at=started, **fields))
        db.session.commit()
        return True, tr("Activity saved.")

    def today_activities(self, workout_id, comma=True):
        """The activities logged today on a plan day, oldest first, ready to
        show: [{"id", "icon" (the drawing's name), "activity", "variant", "name", "duration",
        "distance", "pace", "elevation", "climbs", "grade", "rpe", "notes",
        "edit"}] - labels English, for _(); "edit" = the values as the
        activity form takes them, to fix the entry in it."""
        from workout_management import activities as act
        session_id = self._today_session_id(workout_id) if workout_id else None
        if session_id is None:
            return []
        rows = (db.session.query(ActivityEntry)
                .filter(ActivityEntry.session_id == session_id)
                .order_by(ActivityEntry.logged_at, ActivityEntry.activity_entry_id))
        out = []
        for r in rows:
            entry = act.activity(r.activity) or {"key": "other", "label": r.activity}
            unit = entry.get("distance")
            out.append({
                "id": r.activity_entry_id, "icon": entry["key"], "activity": entry["label"],
                "variant": act.variant_label(r.activity, r.variant), "name": r.name,
                "duration": act.format_duration(r.duration_s),
                "distance": act.format_distance(r.distance_m, unit, comma) if unit else "",
                "pace": act.format_pace(r.activity, r.duration_s, r.distance_m, comma),
                "elevation": r.elevation_m, "climbs": r.climbs, "grade": r.grade,
                "rpe": int(r.rpe) if r.rpe else None, "notes": r.notes,
                "edit": self._activity_form_values(r, unit, comma),
            })
        return out

    @staticmethod
    def _activity_form_values(r, unit, comma):
        """An ActivityEntry as the activity form's fields (static/js/activity.js)."""
        distance = ""
        if r.distance_m and unit == "km":
            distance = f"{r.distance_m / 1000:.2f}".rstrip("0").rstrip(".")
            distance = distance.replace(".", ",") if comma else distance
        elif r.distance_m:
            distance = str(r.distance_m)
        duration = r.duration_s or 0
        return {
            "id": r.activity_entry_id, "activity": r.activity, "variant": r.variant or "",
            "name": r.name or "", "hours": duration // 3600 or "", "minutes": duration % 3600 // 60,
            "distance": distance, "elevation": r.elevation_m or "", "climbs": r.climbs or "",
            "grade": r.grade or "", "rpe": int(r.rpe) if r.rpe else "",
            "avg_hr": r.avg_hr or "", "max_hr": r.max_hr or "", "notes": r.notes or "",
        }

    def recent_activity_keys(self, limit=50):
        """The activities this user logged, the most recent first - the
        tiles they use come first."""
        seen = []
        for (key,) in (db.session.query(ActivityEntry.activity)
                       .filter(ActivityEntry.user_id == self.current_user_id_db())
                       .order_by(desc(ActivityEntry.logged_at)).limit(limit)):
            if key not in seen:
                seen.append(key)
        return seen

    def delete_activity(self, entry_id):
        """One of the user's own activities. False when it is not theirs."""
        row = db.session.get(ActivityEntry, entry_id)
        if row is None or row.user_id != self.current_user_id_db():
            return False
        db.session.delete(row)
        db.session.commit()
        return True

    # --- The stopwatch's Finish: today's progress, exercise by exercise ------

    @staticmethod
    def _heaviest_set(rows):
        """The day's best set of one exercise: the heaviest, and of the
        heaviest the one with the most reps - more kilos always outrank more
        reps. rows: (reps, weight, unit). Always in kilos: a set logged in
        lbs is turned into kg; "other" (a machine's own scale) stays as it is."""
        best = None
        for reps, weight, unit in rows:
            kg = round(lbs_to_kg(weight) if weight and unit == "lbs" else (weight or 0), 1)
            key = (kg, reps or 0)
            if best is None or key > best[0]:
                best = (key, reps or 0, kg, "other" if unit == "other" else "kg")
        return best

    @staticmethod
    def _progress_delta(today, before):
        """How today's best set compares with an earlier one, kilos first:
        {"kind": "kg" | "reps" | "same", "value", "pct"}; None with nothing
        to compare. A heavier set counts as better even with fewer reps; on
        the same weight the reps decide. The kilo difference's unit: kg (see _heaviest_set)."""
        if not today or not before:
            return None
        (kg_now, reps_now) = today[0]
        (kg_then, reps_then) = before[0]
        if abs(kg_now - kg_then) >= 0.05:
            value = round(kg_now - kg_then, 1)
            pct = round((kg_now - kg_then) / kg_then * 100) if kg_then else None
            return {"kind": "kg", "value": value, "pct": pct}
        if reps_now != reps_then:
            pct = round((reps_now - reps_then) / reps_then * 100) if reps_then else None
            return {"kind": "reps", "value": reps_now - reps_then, "pct": pct}
        return {"kind": "same", "value": 0, "pct": 0}

    def finish_progress(self):
        """Today's workout next to the same plan day a week ago and at the
        start of the mesocycle - the pop-up after the stopwatch's Finish on
        Training Session. Today's workout is the session of the newest set
        logged today, as for the Finish note. None when there is none, or it
        was a Freestyle one (no plan day to compare with)."""
        user_id = self.current_user_id_db()
        today = datetime.combine(date.today(), datetime.min.time())
        session_id = (
            db.session.query(Sessions.session_id)
            .join(ExerciseEntries, ExerciseEntries.session_id == Sessions.session_id)
            .filter(Sessions.user_id == user_id, Sessions.session_date >= today)
            .order_by(desc(ExerciseEntries.logged_at), desc(ExerciseEntries.entry_id))
            .limit(1)
            .scalar()
        )
        if session_id is None:
            return None
        current = db.session.get(Sessions, session_id)
        workout = db.session.get(WorkoutPlan, current.workout_id) if current.workout_id else None
        if workout is None or workout.workout_name == "c":
            return None

        # Every session of this plan day with a set in it, oldest first:
        # the plan day belongs to one mesocycle, so the first is its week 1.
        sessions = [
            sid for (sid,) in db.session.query(Sessions.session_id)
            .filter(Sessions.user_id == user_id, Sessions.workout_id == workout.workout_id,
                    Sessions.session_date <= current.session_date,
                    Sessions.session_id.in_(db.session.query(ExerciseEntries.session_id)))
            .order_by(Sessions.session_date, Sessions.session_id)
        ]
        if session_id not in sessions:
            sessions.append(session_id)
        sessions = sessions[:sessions.index(session_id) + 1]

        sets = {}  # (session_id, exercise_id) -> [(reps, weight, unit)]
        for sid, exercise_id, reps, weight, unit in (
            db.session.query(ExerciseEntries.session_id, ExerciseEntries.exercise_id,
                             ExerciseEntries.reps, ExerciseEntries.weight, ExerciseEntries.unit)
            .filter(ExerciseEntries.session_id.in_(sessions))
        ):
            sets.setdefault((sid, exercise_id), []).append((reps, weight, unit))

        # The plan's exercises in their order, then any done today off-plan.
        plan = self._workout_exercises_ordered(workout.workout_id)
        order = [x.exercise_id for x in plan]
        prescribed = {x.exercise_id: x.prescribed_sets for x in plan}
        for (sid, exercise_id) in sets:
            if sid == session_id and exercise_id not in order:
                order.append(exercise_id)
        names = dict(db.session.query(Exercise.exercise_id, Exercise.exercise_name)
                     .filter(Exercise.exercise_id.in_(order)))
        timed = {eid for (eid,) in db.session.query(Exercise.exercise_id)
                 .filter(Exercise.exercise_id.in_(order), Exercise.is_timed.is_(True))}

        rows = []
        for exercise_id in order:
            history = [self._heaviest_set(sets.get((sid, exercise_id), [])) for sid in sessions]
            now = history[-1]
            earlier = [b for b in history[:-1] if b]
            # The line: kilos while they change, else reps (seconds) - the
            # same order as the comparison, kilos first.
            weighted = len({b[0][0] for b in history if b}) > 1
            spark = [None if not b else (b[0][0] if weighted else b[1]) for b in history]
            rows.append({
                "exercise": names.get(exercise_id, ""),
                "timed": exercise_id in timed,
                "sets": len(sets.get((session_id, exercise_id), [])),
                "planned": prescribed.get(exercise_id) or 0,
                "best": None if not now else {"reps": now[1], "weight": now[2], "unit": now[3]},
                "week": self._progress_delta(now, earlier[-1] if earlier else None),
                "start": self._progress_delta(now, earlier[0] if earlier else None),
                "spark": spark,
            })

        mesocycle = db.session.get(Mesocycles, workout.mesocycle_id) if workout.mesocycle_id else None
        return {
            "day": workout.workout_name,
            "week": len(sessions),
            "weeks": mesocycle.mesocycle_duration_weeks if mesocycle else None,
            "rows": rows,
        }

    @staticmethod
    def _set_verdict(now, before):
        """One set against the same set of the earlier session: "up", "same"
        or "down"; None with nothing to compare. Kilos first, on the same
        weight the reps, on both the same the RPE (lower = easier = better).
        now/before: (kg, reps, rpe or None, unit) - a machine's own scale ("other")
        and real kilos are not compared."""
        if not now or not before or (now[3] == "other") != (before[3] == "other"):
            return None
        if abs(now[0] - before[0]) >= 0.05:
            return "up" if now[0] > before[0] else "down"
        if now[1] != before[1]:
            return "up" if now[1] > before[1] else "down"
        if now[2] is not None and before[2] is not None and abs(now[2] - before[2]) >= 0.05:
            return "up" if now[2] < before[2] else "down"
        return "same"

    def last_session_review(self, user_id):
        """A user's latest workout for the admin's User activity page: per
        exercise the strongest set (_strongest) of up to three workouts of the
        same plan day that had it - its first one (week 1 of the mesocycle),
        the one before the latest, and the latest - each with a verdict
        against the one before it (_set_verdict). Fewer workouts, fewer
        columns; Freestyle and plan-less ones show the latest only. None when
        the user has no set yet."""
        when = func.coalesce(ExerciseEntries.logged_at, Sessions.session_date)
        latest = (
            db.session.query(Sessions)
            .join(ExerciseEntries, ExerciseEntries.session_id == Sessions.session_id)
            .filter(Sessions.user_id == user_id)
            .order_by(desc(when), desc(ExerciseEntries.entry_id))
            .first()
        )
        if latest is None:
            return None
        workout = db.session.get(WorkoutPlan, latest.workout_id) if latest.workout_id else None
        planned = workout is not None and workout.workout_name != "c"

        sessions = [latest]
        if planned:
            sessions = (
                db.session.query(Sessions)
                .filter(Sessions.user_id == user_id, Sessions.workout_id == workout.workout_id,
                        or_(Sessions.session_date < latest.session_date,
                            Sessions.session_id == latest.session_id))
                .order_by(Sessions.session_date, Sessions.session_id)
                .all()
            )
        dates = {x.session_id: x.session_date for x in sessions}
        sets = {}  # exercise_id -> {session_id: [entries]}
        for e in (db.session.query(ExerciseEntries)
                  .filter(ExerciseEntries.session_id.in_(list(dates)))
                  .order_by(ExerciseEntries.entry_id)):
            sets.setdefault(e.exercise_id, {}).setdefault(e.session_id, []).append(e)
        done_now = [x for x in sets if latest.session_id in sets[x]]

        # The plan's order first, then anything done off-plan, as logged.
        order = [x.exercise_id for x in self._workout_exercises_ordered(workout.workout_id)] if workout else []
        order = [x for x in order if x in done_now]
        order += sorted((x for x in done_now if x not in order),
                        key=lambda x: sets[x][latest.session_id][0].entry_id)
        exercises = {x.exercise_id: x for x in
                     db.session.query(Exercise).filter(Exercise.exercise_id.in_(order))}

        rows, verdicts = [], []
        for exercise_id in order:
            had = [sid for sid in dates if sid in sets[exercise_id]]   # oldest first
            had = had[:had.index(latest.session_id) + 1]
            picked = list(dict.fromkeys([had[0], had[-2] if len(had) > 1 else had[0], had[-1]]))
            # Two workouts: the older one is the previous one (and the first).
            kinds = ["first", "previous", "today"][-len(picked):]
            columns, before = [], None
            for kind, sid in zip(kinds, picked):
                best = self._strongest(sets[exercise_id][sid])
                verdict = self._set_verdict(best["key"], before["key"]) if before else None
                columns.append({
                    "kind": kind,
                    "date": dates[sid],
                    "weight": best["weight"], "unit": best["unit"], "reps": best["reps"], "rpe": best["rpe"],
                    "verdict": verdict,
                })
                before = best
            if len(columns) > 1 and columns[-1]["verdict"]:
                verdicts.append(columns[-1]["verdict"])
            ex = exercises.get(exercise_id)
            rows.append({
                "exercise": ex.exercise_name if ex else "",
                "timed": bool(ex and ex.is_timed),
                "columns": columns,
            })
        return {
            "date": latest.session_date,
            "day": workout.workout_name if planned else None,
            "compared": any(len(row["columns"]) > 1 for row in rows),
            "verdicts": verdicts,
            "rows": rows,
        }

    @staticmethod
    def _strongest(entries):
        """A workout's strongest set of one exercise: the heaviest, then the
        most reps, then the lowest RPE (0 = not given counts as none). Kilos
        for the comparison (lbs turned into kg); shown as logged."""
        def key(e):
            kg = round(lbs_to_kg(e.weight) if e.weight and e.unit == "lbs" else (e.weight or 0), 1)
            return (kg, e.reps or 0, e.rpe or None, e.unit)
        best = max(entries, key=lambda e: (key(e)[0], key(e)[1], -(e.rpe or 10.5)))
        return {"key": key(best), "weight": best.weight, "unit": best.unit,
                "reps": best.reps, "rpe": best.rpe or None}

    @staticmethod
    def _md_cell(value):
        """Make a value safe to sit inside a markdown table cell."""
        if value is None:
            return ""
        text = str(value).strip()
        # A literal pipe would split the cell and break the table.
        text = text.replace("|", "\\|")
        # Newlines in a note would break the row apart.
        text = " ".join(text.split())
        return text

    @staticmethod
    def _md_weight(row):
        """A /progress row's weight as the table shows it: "-" for none,
        else the number with its unit ("other" - a machine's own scale -
        has no unit to show)."""
        weight = row.get("weight")
        if not weight:
            return "-"
        unit = row.get("unit") or "kg"
        return f"{weight} {unit}" if unit in ("kg", "lbs") else str(weight)

    def progress_as_markdown(self, progress, chosen_day, chosen_mesocycle, session_summary=None, level=1):
        """Render the progress page's tables as markdown, ready to paste anywhere.

        Pure formatter: it takes the exact dict that `exercise_progress_data`
        already handed to the template, so what you copy always matches what
        you see. `session_summary` (from progress_session_summary) becomes a
        short "Workout durations" list above the exercise tables. Returns ""
        when there is nothing to copy, which the template uses to hide the
        button.
        """
        if not progress:
            return ""

        # exercise_progress_data returns {None: None} when nothing is selected.
        real_exercises = {
            name: rows for name, rows in progress.items() if name is not None
        }
        if not real_exercises:
            return ""

        # level 2: one day inside mesocycle_as_markdown - the day is the
        # heading (the mesocycle is already the document's title), all one deeper.
        h1, h2 = "#" * level, "#" * (level + 1)
        title_bits = [b for b in (chosen_mesocycle, chosen_day) if b] if level == 1 else [chosen_day]
        title_bits = [b for b in title_bits if b]
        lines = []
        if title_bits:
            lines.append(f"{h1} {' - '.join(str(b) for b in title_bits)}")
            lines.append("")

        # One line per workout, newest first - a list rather than a table so
        # it stays a quick read ahead of the exercise tables.
        if session_summary:
            lines.append(f"{h2} Workout Durations")
            for item in session_summary:
                sets = item["sets"]
                lines.append(
                    f"- {item['date']} - in the gym {item['gym'] or '-'}, "
                    f"exercising {item['exercise'] or '-'}, "
                    f"{sets} {'set' if sets == 1 else 'sets'}"
                    + (f" - note: {item['note']}" if item.get("note") else "")
                )
            lines.append("")

        # Same columns as the table on screen.
        header = "| Date | Reps | Weight | RPE | Notes |"
        divider = "|---|---|---|---|---|"

        for exercise_name, rows in real_exercises.items():
            lines.append(f"{h2} {self._md_cell(exercise_name)}")
            lines.append("")

            if not rows:
                lines.append("_No sets logged yet._")
                lines.append("")
                continue

            lines.append(header)
            lines.append(divider)

            for row in rows:
                lines.append(
                    "| {date} | {reps} | {weight} | {rpe} | {notes} |".format(
                        date=self._md_cell(row.get("date", "")),
                        reps=self._md_cell(row.get("reps", "")),
                        weight=self._md_cell(self._md_weight(row)),
                        rpe=self._md_cell(row.get("rpe", "")),
                        notes=self._md_cell(row.get("notes", "")),
                    )
                )
            lines.append("")

        return "\n".join(lines).strip()

    def mesocycle_as_markdown(self, chosen_mesocycle, workout_day_info, custom_dates):
        """Copy all on /progress: every training day of the mesocycle, then
        every custom workout, one progress_as_markdown block each under the
        mesocycle's title. "" when none of them has anything to copy."""
        blocks = []
        for day in workout_day_info:
            progress = self.exercise_progress_data(workout_day_info, day, chosen_mesocycle)
            blocks.append(self.progress_as_markdown(
                progress, day, chosen_mesocycle, self.progress_session_summary(progress), level=2))
        for item in custom_dates or []:
            progress = self.custom_session_progress(item["session_id"])
            blocks.append(self.progress_as_markdown(
                progress, f"Custom Workout - {item['label']}", chosen_mesocycle,
                self.progress_session_summary(progress), level=2))
        blocks = [b for b in blocks if b]
        if not blocks:
            return ""
        return "\n\n".join([f"# {chosen_mesocycle}"] + blocks)

    # AJAX for exercises preview when creating workout
    def fetch_exercise_suggestions(self, search_term, offset=0, limit=None, labelled=False):
        """Exercise names containing search_term, best match first: starting
        with it, then a word starting with it ("row" -> "Barbell Bent-Over
        Row"), then the rest - each A-Z, so a page at a time (offset/limit)
        never repeats or skips a name.

        labelled: [{"name": English, "label": shown}] instead, for the pages'
        dropdowns - with translated names on, the search also matches them
        (accents optional) and the label is the translation."""
        column = localized_name_column() if labelled else None
        if column is not None:
            return self._localized_suggestions(search_term, column, offset, limit)
        if labelled:
            names = self.fetch_exercise_suggestions(search_term, offset, limit)
            return [{"name": name, "label": name} for name in names]
        # % and _ typed in the box are letters to look for, not wildcards.
        term = search_term.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        name = func.lower(Exercise.exercise_name)
        rank = case(
            (name.like(f"{term}%", escape="\\"), 0),
            (or_(name.like(f"% {term}%", escape="\\"), name.like(f"%-{term}%", escape="\\")), 1),
            else_=2,
        )
        query = (
            db.session.query(Exercise.exercise_name)
            .filter(
                name.like(f"%{term}%", escape="\\"),
                Exercise.is_deleted.is_(False),
            )
            .order_by(rank, Exercise.exercise_name)
            .offset(offset)
        )
        if limit is not None:
            query = query.limit(limit)
        return [exercise_name for (exercise_name,) in query]

    @staticmethod
    def _localized_suggestions(search_term, column, offset, limit):
        """fetch_exercise_suggestions() over both names, in Python: SQLite's
        lower() leaves "Š" alone and knows nothing of accents. ~1200 short rows."""
        term = fold_text(search_term.strip())
        hits = []
        rows = db.session.query(Exercise.exercise_name, column).filter(Exercise.is_deleted.is_(False))
        for english, translated in rows:
            label = translated or english
            texts = [t for t in (fold_text(label), fold_text(english)) if term in t]
            if not texts:
                continue
            rank = min(0 if t.startswith(term) else 1 if any(sep + term in t for sep in " -(") else 2
                       for t in texts)
            hits.append((rank, fold_text(label), english, label))
        hits.sort()
        end = None if limit is None else offset + limit
        return [{"name": english, "label": label} for _rank, _key, english, label in hits[offset:end]]

    def get_today_intuitive_traing(self):
        current_user_id = self.current_user_id_db()
        today = datetime.combine(date.today(), datetime.min.time())
        tomorrow = today + timedelta(days=1)

        today_check_query = (
            db.session.query(WorkoutPlan)
            .filter(
                and_(
                    WorkoutPlan.user_id == current_user_id,
                    WorkoutPlan.created_at >= today,
                    WorkoutPlan.created_at < tomorrow,
                    WorkoutPlan.workout_name.like("%_intuitive"),
                )
            )
            .order_by(desc(WorkoutPlan.created_at))
            .first()
        )
        if today_check_query:
            name = today_check_query.workout_name.split("_")[1]
            return name
        else:
            return None

    # Add exercise into workout_exercises
    def create_custom_workout_exercise(self, exercise_name):
        exercise_name = english_exercise_name(exercise_name)
        user_id_db = self.current_user_id_db()
        today = datetime.combine(date.today(), datetime.min.time())
        tomorrow = today + timedelta(days=1)
        # Find exercise_id for exercise user have inputed
        exe_id = (
            db.session.query(Exercise)
            .filter_by(exercise_name=exercise_name, is_deleted=False)
            .first()
        )
        if exe_id is None:
            # Not an exact match against the catalog (e.g. leftover/typo'd
            # search text) - nothing to attach, and nothing downstream can
            # dereference a name that isn't in the Exercise table.
            print(f"create_custom_workout_exercise: unknown exercise '{exercise_name}'")
            return False

        # Find workout id and order in workout
        workout_id_query = (
            db.session.query(WorkoutPlan)
            .filter(
                and_(
                    WorkoutPlan.user_id == user_id_db,
                    WorkoutPlan.created_at >= today,
                    WorkoutPlan.created_at < tomorrow,
                    WorkoutPlan.workout_name == "c",
                )
            )
            .order_by(desc(WorkoutPlan.created_at))
            .first()
        )

        if workout_id_query:
            # Check if exercise is in WorkoutExercises table
            exercise_already_in_table = (
                db.session.query(WorkoutExercises)
                .filter(
                    WorkoutExercises.workout_id == workout_id_query.workout_id,
                    WorkoutExercises.exercise_id == exe_id.exercise_id,
                )
                .first()
            )
            if exercise_already_in_table is None:
                order = self._next_order_in_workout(workout_id_query.workout_id)

                new_workout_exercise = WorkoutExercises(
                    workout_id=workout_id_query.workout_id,
                    exercise_id=exe_id.exercise_id,
                    order_in_workout=order,
                    prescribed_sets=2,
                    rest_period=120,
                )

                try:
                    db.session.add(new_workout_exercise)
                    db.session.commit()

                    added_exercise = (
                        db.session.query(WorkoutExercises)
                        .filter(
                            WorkoutExercises.workout_id == workout_id_query.workout_id,
                            WorkoutExercises.exercise_id == exe_id.exercise_id,
                        )
                        .first()
                    )

                    return True
                except Exception as e:
                    db.session.rollback()
                    return False

    def remove_custom_workout_exercise(self, exercise_name):
        """Take an exercise off today's freestyle plan. Only the plan row goes:
        sets already logged for it stay in the database, and /progress is where
        they can be deleted. True if something was removed."""
        exercise_row = self.find_exercise_id_db(exercise_name)
        if not exercise_row:
            return False

        today, tomorrow = self._today_bounds()
        today_workout = (
            db.session.query(WorkoutPlan.workout_id)
            .filter(
                WorkoutPlan.user_id == self.current_user_id_db(),
                WorkoutPlan.created_at >= today,
                WorkoutPlan.created_at < tomorrow,
                WorkoutPlan.workout_name == "c",
            )
            .first()
        )
        if today_workout is None:
            return False

        removed = (
            db.session.query(WorkoutExercises)
            .filter(
                WorkoutExercises.workout_id == today_workout[0],
                WorkoutExercises.exercise_id == exercise_row[0],
            )
            .delete()
        )
        db.session.commit()
        return removed > 0

    # Function to add exercise to database for intuitive training
    def add_intuitive_exercise(self, exercise):
        exercise = english_exercise_name(exercise)
        user_id_db = self.current_user_id_db()

        # Check if there is exercise in database
        exercise_in_db = (
            db.session.query(Exercise)
            .filter(Exercise.exercise_name == exercise)
            .first()
        )

        if exercise_in_db:
            # Create new session
            today = datetime.combine(date.today(), datetime.min.time())
            tomorrow = today + timedelta(days=1)
            workout_id_query = (
                db.session.query(WorkoutPlan)
                .filter(
                    and_(
                        WorkoutPlan.user_id == user_id_db,
                        WorkoutPlan.created_at >= today,
                        WorkoutPlan.created_at < tomorrow,
                        WorkoutPlan.workout_name.like("%_intuitive"),
                    )
                )
                .order_by(desc(WorkoutPlan.created_at))
                .first()
            )

            if workout_id_query:
                # Check if exercise is in WorkoutExercises table
                exercise_already_in_table = (
                    db.session.query(WorkoutExercises)
                    .filter(
                        WorkoutExercises.workout_id == workout_id_query.workout_id,
                        WorkoutExercises.exercise_id == exercise_in_db.exercise_id,
                    )
                    .first()
                )

                if exercise_already_in_table is None:
                    order = self._next_order_in_workout(workout_id_query.workout_id)

                    new_workout_exercise = WorkoutExercises(
                        workout_id=workout_id_query.workout_id,
                        exercise_id=exercise_in_db.exercise_id,
                        order_in_workout=order,
                        prescribed_sets=2,
                        rest_period=90,
                    )

                    try:
                        db.session.add(new_workout_exercise)
                        db.session.commit()

                        added_exercise = (
                            db.session.query(WorkoutExercises)
                            .filter(
                                WorkoutExercises.workout_id
                                == workout_id_query.workout_id,
                                WorkoutExercises.exercise_id
                                == exercise_in_db.exercise_id,
                            )
                            .first()
                        )

                        return self.find_exercise_name_db(added_exercise.exercise_id)[0]
                    except Exception as e:
                        db.session.rollback()
                        print(
                            f"Sorry, but there was some problem adding you exercise into database: {e}"
                        )
                        return None
                else:
                    print(
                        "You already have this exercise in your workout plan so don't be stupid"
                    )
                    return None
            else:
                return None
        else:
            return None

    # Custom workout - check if current day exists
    def check_c_session(self):
        """Whether today's freestyle plan has been started - gates the "Are
        you aiming for a freestyle workout?" landing screen on
        /intuitive_training.

        Checks WorkoutPlan, not Sessions: the Sessions row is now created
        lazily by create_custom_session(), on the first logged set, so a
        freestyle day the user opened but never logged a set into must still
        pass this check, or the landing screen would keep reappearing.
        """
        user = Users.query.filter_by(username=current_user.username).first()
        user_id_db = user.user_id
        today, tomorrow = self._today_bounds()

        does_plan_exist = (
            db.session.query(WorkoutPlan.workout_id)
            .filter(
                WorkoutPlan.user_id == user_id_db,
                WorkoutPlan.workout_name == "c",
                WorkoutPlan.created_at >= today,
                WorkoutPlan.created_at < tomorrow,
            )
            .first()
        )
        return does_plan_exist is not None

    def create_custom_session(self):
        """Today's freestyle ("c") session, creating it (with its
        SessionMesocycles link) on first call - idempotent, so calling it
        again for a later set the same day just returns the existing one.

        Deliberately lazy: this used to run the moment the user confirmed
        "freestyle workout" on /intuitive_training, so an idle confirm with
        no set ever logged left a phantom session behind - visible, for
        instance, as an empty date in /progress's Custom Workouts picker.
        Now it only runs from add_set_to_db, on the first real set.
        """
        user_id_db = self.current_user_id_db()

        existing_session_id = self._todays_session_id(user_id_db, "c", create=False)
        if existing_session_id is not None:
            return existing_session_id

        new_session_query = Sessions(
            user_id=user_id_db,
            workout_id="c",
            notes="Null",
        )
        db.session.add(new_session_query)
        db.session.commit()

        session_id_result = new_session_query.session_id

        # Also add data to session_mesocycles
        training_day_number_query = (
            db.session.query(Sessions)
            .filter(
                Sessions.user_id == user_id_db,
                Sessions.session_id == session_id_result,
            )
            .count()
        )

        # Find mmesocycle ID to assign my current session to - I want it to be assigned to user's last mesoc
        mesocycle_id_query = (
            db.session.query(Mesocycles.mesocycle_id)
            .filter(
                Mesocycles.user_id == user_id_db,
            )
            .order_by(desc(Mesocycles.mesocycle_id))
            .first()
        )

        if mesocycle_id_query is not None:
            new_session_mesocycles_query = SessionMesocycles(
                session_id=session_id_result,
                mesocycle_id=mesocycle_id_query[0],
                training_day_number=training_day_number_query,
            )
            db.session.add(new_session_mesocycles_query)
            db.session.commit()

        return session_id_result

    # Insert custom exercise into workout_exercises
    def create_custom_workout_plan(self):
        # If there is no custom workout for today, just make it happen
        user = Users.query.filter_by(username=current_user.username).first()
        user_id_db = user.user_id

        today = datetime.combine(date.today(), datetime.min.time())
        tomorrow = today + timedelta(days=1)

        mesocycle_id_query = (
            db.session.query(Mesocycles.mesocycle_id)
            .filter(
                Mesocycles.user_id == user_id_db,
            )
            .order_by(desc(Mesocycles.mesocycle_id))
            .first()
        )

        today_workout = (
            db.session.query(WorkoutPlan)
            .filter(
                WorkoutPlan.user_id == user_id_db,
                WorkoutPlan.created_at >= today,
                WorkoutPlan.created_at < tomorrow,
                WorkoutPlan.workout_name == "c",
            )
            .first()
        )

        if not today_workout:
            create_custom_workout_day = WorkoutPlan(
                user_id=user_id_db,
                workout_name="c",
                # A brand-new user has no mesocycle yet - the column is nullable,
                # so a freestyle day simply isn't attached to one.
                mesocycle_id=mesocycle_id_query[0] if mesocycle_id_query else None,
            )
            try:
                db.session.add(create_custom_workout_day)
                db.session.commit()
                return True
            except Exception as e:
                db.session.rollback()
                print(f"Exception line {inspect.currentframe().f_lineno}: {e}")
                return False
        else:
            return False

    # Load into list all custom exercises for this day
    def load_custom_exercises_for_day(self):
        user = Users.query.filter_by(username=current_user.username).first()
        user_id_db = user.user_id
        today = datetime.combine(date.today(), datetime.min.time())
        tomorrow = today + timedelta(days=1)

        result = []

        today_workout = (
            db.session.query(WorkoutPlan)
            .filter(
                WorkoutPlan.user_id == user_id_db,
                WorkoutPlan.created_at >= today,
                WorkoutPlan.created_at < tomorrow,
                WorkoutPlan.workout_name == "c",
            )
            .first()
        )

        if today_workout:
            find_saved_exercises_query = self._workout_exercises_ordered(
                today_workout.workout_id
            )

            for x in find_saved_exercises_query:
                result.append(self.find_exercise_name_db(x.exercise_id)[0])

        return result

    # Exercises added to today's freestyle session, each paired with the
    # heaviest set from the most recent EARLIER session it was logged in -
    # the row summary for the exercise list under the Confirm button.
    def custom_session_exercises_overview(self):
        user_id_db = self.current_user_id_db()
        today, tomorrow = self._today_bounds()

        todays_session = (
            db.session.query(Sessions.session_id)
            .filter(
                Sessions.user_id == user_id_db,
                Sessions.workout_id == "c",
                Sessions.session_date >= today,
                Sessions.session_date < tomorrow,
            )
            .order_by(desc(Sessions.session_id))
            .first()
        )
        today_session_id = todays_session[0] if todays_session else None

        previous_sessions_query = db.session.query(Sessions.session_id).filter(
            Sessions.user_id == user_id_db
        )
        if today_session_id is not None:
            previous_sessions_query = previous_sessions_query.filter(
                Sessions.session_id != today_session_id
            )
        previous_session_ids = [
            row[0]
            for row in previous_sessions_query.order_by(
                desc(Sessions.session_date), desc(Sessions.session_id)
            ).all()
        ]

        overview = []
        for plan_row_id, exercise_name in self._custom_plan_rows():
            exercise_row = self.find_exercise_id_db(exercise_name)
            if not exercise_row:
                continue
            exercise_id = exercise_row[0]

            best_entry = None
            for session_id in previous_session_ids:
                best_entry = self._heaviest_entry(session_id, exercise_id)
                if best_entry is not None:
                    break

            # Sets logged today - the "Sets" column of the table, as on
            # Training Session (there it is the plan's number).
            sets_done = 0
            if today_session_id is not None:
                sets_done = (
                    db.session.query(ExerciseEntries.entry_id)
                    .filter(
                        ExerciseEntries.session_id == today_session_id,
                        ExerciseEntries.exercise_id == exercise_id,
                    )
                    .count()
                )

            overview.append({"id": plan_row_id, "exercise": exercise_name, "best": best_entry,
                             "done": sets_done > 0, "sets": sets_done})

        return overview

    # A user with fewer logged sets than this has no habits worth sorting by.
    POPULARITY_MIN_SETS = 60
    # Whose habits stand in until then.
    POPULARITY_SEED_USERS = ("Vito", "Piki")

    def exercise_popularity(self):
        """{exercise name: times logged}, the order of the "Choose exercise"
        list on Intuitive Training - most used first. The user's own sets once
        they have POPULARITY_MIN_SETS of them; before that the combined sets
        of POPULARITY_SEED_USERS, so a new user starts on sensible favourites."""
        def counts(user_ids):
            rows = (
                db.session.query(Exercise.exercise_name, func.count(ExerciseEntries.entry_id))
                .join(ExerciseEntries, ExerciseEntries.exercise_id == Exercise.exercise_id)
                .join(Sessions, Sessions.session_id == ExerciseEntries.session_id)
                .filter(Sessions.user_id.in_(user_ids))
                .group_by(Exercise.exercise_name)
                .all()
            )
            return {name: n for name, n in rows}

        own = counts([self.current_user_id_db()])
        if sum(own.values()) >= self.POPULARITY_MIN_SETS:
            return own
        seed_ids = [u for (u,) in db.session.query(Users.user_id)
                    .filter(Users.username.in_(self.POPULARITY_SEED_USERS)).all()]
        return counts(seed_ids) if seed_ids else own

    def _custom_plan_rows(self):
        """[(workout_exercise_id, exercise name)] of today's freestyle plan, in
        the plan's order - the id is what the drag-to-reorder mode sends back."""
        user_id_db = self.current_user_id_db()
        today, tomorrow = self._today_bounds()
        today_workout = (
            db.session.query(WorkoutPlan)
            .filter(
                WorkoutPlan.user_id == user_id_db,
                WorkoutPlan.created_at >= today,
                WorkoutPlan.created_at < tomorrow,
                WorkoutPlan.workout_name == "c",
            )
            .first()
        )
        if today_workout is None:
            return []
        rows = []
        for row in self._workout_exercises_ordered(today_workout.workout_id):
            name = self.find_exercise_name_db(row.exercise_id)
            if name:
                rows.append((row.workout_exercise_id, name[0]))
        return rows

    def reorder_custom_exercises(self, submitted_data):
        """Reorder mode of Intuitive Training: order_0 is today's freestyle
        plan's workout_exercise_ids in their new order. The same code as the
        mesocycle plan's (reorder_exercises), with today's "c" plan as its one
        and only day - it drops every id that is not a row of that plan."""
        user_id_db = self.current_user_id_db()
        today, tomorrow = self._today_bounds()
        today_workout = (
            db.session.query(WorkoutPlan.workout_id)
            .filter(
                WorkoutPlan.user_id == user_id_db,
                WorkoutPlan.created_at >= today,
                WorkoutPlan.created_at < tomorrow,
                WorkoutPlan.workout_name == "c",
            )
            .first()
        )
        if today_workout is None:
            return
        self.reorder_exercises({"order_0": submitted_data.get("order_0", "")}, 1, [today_workout[0]])

    # JSON-ready series for the client-side Chart.js graph on /statistics.
    # Used to be a server-rendered matplotlib PNG - a static image can't
    # offer hover/tap tooltips, which is the whole point of the rebuild, so
    # this now just hands the raw points to the browser and lets Chart.js
    # (statistics.html) do the drawing and label-collision logic.
    def exercise_progress_chart_data(self, exercises_data, period_label=None, is_bodyweight=False):
        # Read the id off the data, not off a leaked loop variable.
        exercise_name = self.find_exercise_name_db(exercises_data[0][0])[0]

        return {
            "exercise_name": exercise_name,
            "period_label": period_label,
            "dates": [exe[1].strftime("%d.%m.%y") for exe in exercises_data],
            # Raw lbs->kg conversion (e.g. lbs_to_kg(205) = 92.98644085) produces
            # far more precision than a weight chart ever needs - one decimal
            # place is plenty and keeps the axis/tooltips readable.
            "weights": [round(exe[2], 1) if exe[2] is not None else None for exe in exercises_data],
            "reps": [exe[3] for exe in exercises_data],
            # The line of a weighted exercise: the best set's estimated 1RM,
            # so more reps on the same weight count (see epley_1rm).
            "e1rm": [exe[4] if len(exe) > 4 else None for exe in exercises_data],
            # Tells statisticsChart.js to plot reps as the progress line
            # instead of weight - see is_bodyweight_exercise().
            "is_bodyweight": is_bodyweight,
            # Holds: the line is seconds (stored in reps), labelled as such.
            "is_timed": exercise_name in self.timed_exercise_names(),
        }

    # Filter data for graph to create
    def data_for_graph(self):
        user = Users.query.filter_by(username=current_user.username).first()
        user_id_db = user.user_id
        session_for_user = []

        all_sessions_query = (
            db.session.query(Sessions).filter(Sessions.user_id == user_id_db).all()
        )

        for session in all_sessions_query:
            session_for_user.append(session.session_id)

        if session_for_user:
            best_sets_per_session_and_exercise = (
                db.session.query(
                    ExerciseEntries.exercise_id,
                    Sessions.session_date,  # <-- ADD THIS LINE
                    func.max(self._weight_in_kg_sql()).label("max_weight"),
                    func.max(ExerciseEntries.reps).label("max_reps"),
                )
                .join(
                    Sessions,
                    ExerciseEntries.session_id
                    == Sessions.session_id,  # <-- ADD THIS LINE
                )
                .filter(ExerciseEntries.session_id.in_(session_for_user))
                .group_by(
                    ExerciseEntries.exercise_id,
                    Sessions.session_date,  # <-- ADD THIS LINE to GROUP BY
                )
                .all()
            )

            if best_sets_per_session_and_exercise:
                return best_sets_per_session_and_exercise
            else:
                return None

    # Data for specific exercise
    # (value, label, days back). None days = no lower bound.
    STATISTICS_RANGES = (
        ("month", "Last month", 30),
        ("3months", "Last 3 months", 91),
        ("halfyear", "Last 1/2 year", 183),
        ("year", "Last year", 365),
        ("all", "All time", None),
    )
    DEFAULT_STATISTICS_RANGE = "all"

    def statistics_range_options(self):
        """[{value, label}] for the range dropdown, in display order."""
        return [{"value": value, "label": label}
                for value, label, _ in self.STATISTICS_RANGES]

    def statistics_range_start(self, period):
        """Earliest session_date to include, or None for no lower bound.

        An unknown or missing period falls back to all time rather than
        silently showing an empty graph.
        """
        days_by_value = {value: days for value, _, days in self.STATISTICS_RANGES}
        days = days_by_value.get(period)
        if days is None:
            return None
        return datetime.combine(date.today(), datetime.min.time()) - timedelta(days=days)

    def statistics_range_label(self, period):
        for value, label, _ in self.STATISTICS_RANGES:
            if value == period:
                return label
        return "All time"

    def statistics_for_exercise(self, chosen_exercise, period=None, mesocycle_id=None):
        """Best set per session for one exercise, oldest first.

        Scoped either by `period` (one of STATISTICS_RANGES; anything
        unrecognised means all time) or, if given, by `mesocycle_id` instead -
        the two are mutually exclusive, matching the /statistics picker where
        choosing a mesocycle replaces the time-range dropdown rather than
        combining with it.
        """
        if (
            not chosen_exercise
            or chosen_exercise == "Choose Exercise"
            or chosen_exercise == "You have no Mesocycle yet"
        ):
            return None

        user_id_db = self.current_user_id_db()

        exercise_row = self.find_exercise_id_db(chosen_exercise)
        if not exercise_row:
            return None
        exercise_id_db = exercise_row[0]

        # Scoping by joining Sessions on user_id, rather than pre-loading every
        # session id this user has ever had into an IN (...) list.
        query = (
            db.session.query(
                ExerciseEntries.exercise_id,
                Sessions.session_date,
                self._weight_in_kg_sql().label("weight_kg"),
                ExerciseEntries.reps,
            )
            .join(Sessions, ExerciseEntries.session_id == Sessions.session_id)
            .filter(
                Sessions.user_id == user_id_db,
                ExerciseEntries.exercise_id == exercise_id_db,
            )
        )

        query = self._scope_by_period_or_mesocycle(query, period, mesocycle_id)
        # Without the order the line would zig-zag back and forth in time.
        rows = query.order_by(Sessions.session_date.asc(), ExerciseEntries.set_number.asc()).all()

        # One point per session: its best SET, whole - not the heaviest
        # weight and the most reps of two different sets (60x5 and 40x12
        # once read "60 kg x 12"). Best = the highest estimated 1RM, so 10x20
        # beats 5x20; with no weight (bodyweight, holds) the most reps.
        timed = chosen_exercise in self.timed_exercise_names()
        best = {}
        for exercise_id, session_date, weight, reps in rows:
            score = (self.epley_1rm(weight, reps) if not timed else None) or 0
            key = (score, reps or 0, weight or 0)
            if session_date not in best or key > best[session_date][0]:
                e1rm = self.epley_1rm(weight, reps) if not timed else None
                best[session_date] = (key, (exercise_id, session_date, weight, reps, e1rm))
        return [point for _, point in best.values()] or None

    @staticmethod
    def epley_1rm(weight, reps):
        """Estimated one-rep max of a set, Epley: weight x (1 + reps / 30);
        a single is its own weight. None without a weight or reps - the
        chart then follows reps instead. Weight in kg, the result too."""
        if not weight or not reps or weight <= 0 or reps <= 0:
            return None
        if reps == 1:
            return round(float(weight), 1)
        return round(float(weight) * (1 + float(reps) / 30), 1)

    def _scope_by_period_or_mesocycle(self, query, period, mesocycle_id):
        """The period/mesocycle_id scoping shared by statistics_for_exercise
        and is_bodyweight_exercise - the two are mutually exclusive, matching
        the /statistics picker. `query` must already be joined on Sessions.
        """
        if mesocycle_id:
            return query.join(
                SessionMesocycles,
                SessionMesocycles.session_id == Sessions.session_id,
            ).filter(SessionMesocycles.mesocycle_id == mesocycle_id)

        range_start = self.statistics_range_start(period)
        if range_start is not None:
            return query.filter(Sessions.session_date >= range_start)
        return query

    def band_modes(self):
        """{exercise name: "assist" | "resist"} for the exercises a band is
        used on (exercises.band_mode) - the training pages show a Band column
        only for those."""
        rows = (
            db.session.query(Exercise.exercise_name, Exercise.band_mode)
            .filter(Exercise.band_mode.isnot(None))
            .all()
        )
        return {name: mode for name, mode in rows}

    def timed_exercise_names(self):
        """Names of the exercises measured in seconds (holds) instead of reps.

        The seconds are stored in the ordinary reps column - this flag only
        changes what the pages call it. The set is tiny (a few dozen names),
        so templates just ask "is this name in it".
        """
        rows = (
            db.session.query(Exercise.exercise_name)
            .filter(Exercise.is_timed.is_(True))
            .all()
        )
        return {row[0] for row in rows}

    def set_exercise_timed(self, exercise_name, timed):
        """Switch an exercise between reps and seconds. Returns True if saved."""
        exercise = (
            db.session.query(Exercise).filter_by(exercise_name=exercise_name).first()
        )
        if exercise is None:
            return False
        if bool(exercise.is_timed) == bool(timed):
            return True
        try:
            exercise.is_timed = bool(timed)
            db.session.commit()
            return True
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"set_exercise_timed: rolling back, {e}")
            return False

    def is_bodyweight_exercise(self, chosen_exercise, period=None, mesocycle_id=None):
        """True when nothing logged for this exercise, in this scope, carries
        a real, comparable weight - every set is 0/None. Weight then carries
        no progress signal, so the chart should track reps instead: "3
        pull-ups" to "12 pull-ups" IS the progress, even though the weight
        column never moves off zero.

        unit="other" (a machine's own notch scale - see WEIGHT_UNITS) counts
        as real here too, despite never being real kg/lbs: "10 bricks" to "12
        bricks" on the same machine is just as measurable a difference as a
        kg increase, as long as there is an actual (non-null) reading - only
        a genuinely unmeasured/bodyweight set is 0 or None.
        """
        exercise_row = self.find_exercise_id_db(chosen_exercise)
        if not exercise_row:
            return False
        exercise_id_db = exercise_row[0]
        user_id_db = self.current_user_id_db()

        query = (
            db.session.query(ExerciseEntries.entry_id)
            .join(Sessions, ExerciseEntries.session_id == Sessions.session_id)
            .filter(
                Sessions.user_id == user_id_db,
                ExerciseEntries.exercise_id == exercise_id_db,
                ExerciseEntries.weight.isnot(None),
                or_(
                    and_(ExerciseEntries.weight > 0, ExerciseEntries.unit.in_(("kg", "lbs"))),
                    ExerciseEntries.unit == "other",
                ),
            )
        )
        query = self._scope_by_period_or_mesocycle(query, period, mesocycle_id)

        has_real_weight = db.session.query(query.exists()).scalar()
        return not has_real_weight

    # [{mesocycle_id, name, summary}] for the /statistics mesocycle picker,
    # newest first. "summary" is the one-line human-readable blurb - name,
    # weekly frequency, and the actual calendar span of logged sessions
    # (not the planned duration_weeks, which would lie about a mesocycle you
    # cut short or never really started).
    def mesocycles_for_statistics(self):
        user_id = self.current_user_id_db()

        mesocycles = (
            db.session.query(Mesocycles)
            .filter(Mesocycles.user_id == user_id)
            .order_by(desc(Mesocycles.mesocycle_id))
            .all()
        )

        result = []
        for m in mesocycles:
            first_date, last_date = (
                db.session.query(
                    func.min(Sessions.session_date),
                    func.max(Sessions.session_date),
                )
                .join(
                    SessionMesocycles,
                    SessionMesocycles.session_id == Sessions.session_id,
                )
                .filter(SessionMesocycles.mesocycle_id == m.mesocycle_id)
                .first()
            )

            if first_date and last_date:
                weeks = (last_date - first_date).days // 7 + 1
                weeks_label = f"{weeks} week" + ("s" if weeks != 1 else "")
            else:
                weeks_label = "no sessions logged yet"

            result.append(
                {
                    "mesocycle_id": m.mesocycle_id,
                    "name": m.name,
                    "weeks_label": weeks_label,
                }
            )

        return result

    # Exercises with at least one logged set under this mesocycle (via
    # session_mesocycles, so this also surfaces an exercise later removed
    # from the plan - anything actually trained counts), grouped by workout
    # day in plan order (workout_id, then order_in_workout) rather than
    # alphabetically - so the /mesocycle_statistics picker reads like the
    # actual workout split. An exercise shared by more than one day in the
    # plan is only listed under the first day it appears in; anything
    # logged that no plan slot claims (typically an exercise since removed
    # from the plan) lands in a trailing "Other" group, most-used first.
    #
    # Returns [{day_name, exercises: [name, ...]}, ...]. Feeds the exercise
    # dropdown on /mesocycle_statistics once a mesocycle has been picked.
    def exercises_for_mesocycle(self, mesocycle_id):
        user_id = self.current_user_id_db()

        logged_rows = (
            db.session.query(
                Exercise.exercise_id,
                Exercise.exercise_name,
                func.count(ExerciseEntries.entry_id).label("sets"),
            )
            .join(ExerciseEntries, ExerciseEntries.exercise_id == Exercise.exercise_id)
            .join(Sessions, Sessions.session_id == ExerciseEntries.session_id)
            .join(
                SessionMesocycles,
                SessionMesocycles.session_id == Sessions.session_id,
            )
            .filter(
                Sessions.user_id == user_id,
                SessionMesocycles.mesocycle_id == mesocycle_id,
            )
            .group_by(Exercise.exercise_id, Exercise.exercise_name)
            .order_by(desc("sets"), Exercise.exercise_name.asc())
            .all()
        )
        if not logged_rows:
            return []

        logged_names = {row.exercise_id: row.exercise_name for row in logged_rows}
        remaining_ids = set(logged_names)

        plans = (
            db.session.query(WorkoutPlan)
            .filter(
                WorkoutPlan.user_id == user_id,
                WorkoutPlan.mesocycle_id == mesocycle_id,
            )
            .order_by(WorkoutPlan.workout_id.asc())
            .all()
        )

        groups = []
        for plan in plans:
            if plan.workout_name is None or plan.workout_name == "c":
                continue

            day_exercises = []
            for row in self._workout_exercises_ordered(plan.workout_id):
                if row.exercise_id in remaining_ids:
                    day_exercises.append(logged_names[row.exercise_id])
                    remaining_ids.discard(row.exercise_id)

            if day_exercises:
                groups.append({"day_name": plan.workout_name, "exercises": day_exercises})

        if remaining_ids:
            leftovers = [row.exercise_name for row in logged_rows if row.exercise_id in remaining_ids]
            groups.append({"day_name": "Other", "exercises": leftovers})

        return groups

    # All exercises with at least one entry
    def exercises_ranked_by_use(self):
        """This user's logged exercises, most-used first.

        Ranked by number of sets logged, ties broken alphabetically. Only
        exercises with real ExerciseEntries appear, so every entry in the list
        has an actual graph behind it.

        One grouped query rather than a name lookup per exercise, because this
        runs on every statistics page load.
        """
        user_id = self.current_user_id_db()

        # Every set of these exercises, filtered to the mesocycle below -
        # "weighted" is decided on the mesocycle's sets too.
        rows = (
            db.session.query(
                Exercise.exercise_name,
                func.count(ExerciseEntries.entry_id).label("sets_logged"),
            )
            .join(
                ExerciseEntries,
                ExerciseEntries.exercise_id == Exercise.exercise_id,
            )
            .join(Sessions, Sessions.session_id == ExerciseEntries.session_id)
            .filter(Sessions.user_id == user_id)
            .group_by(Exercise.exercise_id, Exercise.exercise_name)
            .order_by(desc("sets_logged"), Exercise.exercise_name.asc())
            .all()
        )

        return [{"name": name, "sets": sets_logged} for name, sets_logged in rows]

    def all_exercises_list(self):
        user_id_db = self.current_user_id_db()
        session_for_user = []
        exercise_data = []

        all_sessions_query = (
            db.session.query(Sessions).filter(Sessions.user_id == user_id_db).all()
        )

        for session in all_sessions_query:
            session_for_user.append(session.session_id)

        if session_for_user:
            all_exercises_query = (
                db.session.query(ExerciseEntries)
                .filter(ExerciseEntries.session_id.in_(session_for_user))
                .group_by(ExerciseEntries.exercise_id)
                .all()
            )

            if all_exercises_query:
                for exe in all_exercises_query:
                    exercise_data.append(self.find_exercise_name_db(exe.exercise_id)[0])
                    exercise_data.sort()
                return exercise_data
        else:
            return None

    # Load last 3 sets for chosen exercise
    def last_custom_day(self, exercise):
        user = Users.query.filter_by(username=current_user.username).first()
        user_id_db = user.user_id
        exercise_id = self.find_exercise_id_db(exercise)[0]
        # SELECT last workout FROM  WorkoutPlan
        last_c_work_query = (
            db.session.query(WorkoutPlan)
            .filter(WorkoutPlan.user_id == user_id_db)
            .order_by(WorkoutPlan.created_at.desc())
            .first()
        )

        # User's sessions
        user_session_query = (
            db.session.query(Sessions)
            .filter(
                Sessions.user_id == user_id_db,
            )
            .order_by(Sessions.session_date.desc())
            .all()
        )

        session_list = []
        for sess in user_session_query:
            session_list.append(sess.session_id)

        # Find all user's sets
        if session_list:
            relevant_exercise_query = (
                db.session.query(ExerciseEntries)
                .filter(
                    ExerciseEntries.session_id.in_(session_list),
                    ExerciseEntries.exercise_id == exercise_id,
                )
                .order_by(ExerciseEntries.entry_id.desc())
                .limit(3)
            )

            if relevant_exercise_query:
                return relevant_exercise_query
            else:
                return None

    # Create downloadable excel file - download workout plan to excel - this one is done by gemini
    def workout_to_excel(self, data):
        # If no data is provided, return a minimal empty Excel file
        if not data:
            print("No data provided for Excel export. Creating an empty workbook.")
            output = io.BytesIO()
            with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
                writer.book.add_worksheet("Workout Plan")
            output.seek(0)
            return output

        output = io.BytesIO()
        # Use xlsxwriter engine for advanced formatting features like merged cells
        with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
            workbook = writer.book
            worksheet = workbook.add_worksheet("Workout Plan")

            # Define custom cell formats for aesthetics
            title_format = workbook.add_format(
                {
                    "bold": True,
                    "font_size": 14,
                    "align": "center",
                    "valign": "vcenter",
                    "fg_color": "#A9D08E",  # Darker green for workout titles
                    "border": 1,
                    "font_color": "#FFFFFF",  # White text for contrast
                    "text_wrap": True,
                    "num_format": "@",  # Ensure text format
                }
            )
            header_format = workbook.add_format(
                {
                    "bold": True,
                    "text_wrap": True,
                    "valign": "vcenter",
                    "align": "center",
                    "fg_color": "#D7E4BC",  # Light green background for main headers
                    "border": 1,
                }
            )
            sub_header_format = workbook.add_format(
                {
                    "bold": True,
                    "text_wrap": True,
                    "valign": "vcenter",
                    "align": "center",
                    "fg_color": "#F2F2F2",  # Light grey background for sub-headers
                    "border": 1,
                }
            )
            data_format = workbook.add_format(
                {
                    "border": 1,
                    "align": "left",  # Align exercise names to the left
                    "valign": "vcenter",
                }
            )
            center_data_format = workbook.add_format(
                {
                    "border": 1,
                    "align": "center",  # Center align 'Total'
                    "valign": "vcenter",
                }
            )
            empty_cell_format = workbook.add_format(
                {
                    "fg_color": "#F2F2F2",  # Grey background for empty input cells
                    "border": 1,
                    "align": "center",
                    "valign": "vcenter",
                }
            )

            current_col_offset = (
                0  # Keeps track of the starting column for each new table
            )
            num_sets_per_exercise = 3  # Number of sets (1. SET, 2. SET, 3. SET)
            cols_per_set = 3  # Columns per set (Reps, Weight, RPE)

            # Iterate through each workout (e.g., 'Upper Body', 'Lower Body')
            for workout_name, exercises in data.items():
                # Calculate the total number of columns for this specific table
                # Exercise (1) + Total (1) + (3 sets * 3 columns/set) + Notes (1) = 12 columns
                total_cols_for_table = (
                    1 + 1 + (num_sets_per_exercise * cols_per_set) + 1
                )

                # 1. Write the workout name title (merged across the table's width)
                # Row 0, spanning from current_col_offset to the end of this table's columns
                worksheet.merge_range(
                    0,
                    current_col_offset,
                    0,
                    current_col_offset + total_cols_for_table - 1,
                    workout_name,
                    title_format,
                )

                # 2. Write the main headers (e.g., 'Exercise', 'Total', '1. SET', 'Notes')
                # These go on Row 1
                worksheet.write_string(1, current_col_offset, "Exercise", header_format)
                worksheet.write_string(
                    1, current_col_offset + 1, "Total", header_format
                )

                # Write merged headers for each SET (e.g., '1. SET', '2. SET', '3. SET')
                for i in range(num_sets_per_exercise):
                    # Calculate the starting column for each merged SET header
                    start_set_col = current_col_offset + 2 + (i * cols_per_set)
                    # Merge cells for the SET header (e.g., merge 3 cells for '1. SET')
                    worksheet.merge_range(
                        1,
                        start_set_col,
                        1,
                        start_set_col + cols_per_set - 1,
                        f"{i+1}. SET",
                        header_format,
                    )

                # Write the 'Notes' header
                worksheet.write_string(
                    1,
                    current_col_offset + total_cols_for_table - 1,
                    "Notes",
                    header_format,
                )

                # 3. Write the sub-headers (e.g., 'Reps', 'Weight', 'RPE' under each SET)
                # These go on Row 2
                # Leave the 'Exercise' and 'Total' cells empty in this row
                worksheet.write_string(2, current_col_offset, "", sub_header_format)
                worksheet.write_string(2, current_col_offset + 1, "", sub_header_format)

                for i in range(num_sets_per_exercise):
                    start_sub_col = current_col_offset + 2 + (i * cols_per_set)
                    worksheet.write_string(2, start_sub_col, "Reps", sub_header_format)
                    worksheet.write_string(
                        2, start_sub_col + 1, "Weight", sub_header_format
                    )
                    worksheet.write_string(
                        2, start_sub_col + 2, "RPE", sub_header_format
                    )
                # Leave the 'Notes' cell empty in this row
                worksheet.write_string(
                    2,
                    current_col_offset + total_cols_for_table - 1,
                    "",
                    sub_header_format,
                )

                # 4. Write the exercise data rows
                # Data starts from row 3 (0-indexed)
                data_start_row = 3
                for r_idx, (exercise_name, details) in enumerate(exercises.items()):
                    current_row = data_start_row + r_idx

                    # Write Exercise Name
                    worksheet.write_string(
                        current_row, current_col_offset, exercise_name, data_format
                    )
                    # Write Total Sets (e.g., "3x")
                    worksheet.write_string(
                        current_row,
                        current_col_offset + 1,
                        f"{details['sets']}x",
                        center_data_format,
                    )

                    # Write empty cells for Reps, Weight, RPE for each set
                    for i in range(num_sets_per_exercise):
                        start_empty_col = current_col_offset + 2 + (i * cols_per_set)
                        worksheet.write_string(
                            current_row, start_empty_col, "", empty_cell_format
                        )  # Reps
                        worksheet.write_string(
                            current_row, start_empty_col + 1, "", empty_cell_format
                        )  # Weight
                        worksheet.write_string(
                            current_row, start_empty_col + 2, "", empty_cell_format
                        )  # RPE

                    # Write empty cell for Notes
                    worksheet.write_string(
                        current_row,
                        current_col_offset + total_cols_for_table - 1,
                        "",
                        empty_cell_format,
                    )

                # 5. Adjust column widths for readability
                worksheet.set_column(
                    current_col_offset, current_col_offset, 25
                )  # Exercise column width
                worksheet.set_column(
                    current_col_offset + 1, current_col_offset + 1, 10
                )  # Total column width
                for i in range(num_sets_per_exercise):
                    start_set_col = current_col_offset + 2 + (i * cols_per_set)
                    worksheet.set_column(
                        start_set_col, start_set_col + cols_per_set - 1, 10
                    )  # Reps, Weight, RPE columns
                worksheet.set_column(
                    current_col_offset + total_cols_for_table - 1,
                    current_col_offset + total_cols_for_table - 1,
                    25,
                )  # Notes column width

                # 6. Update the column offset for the next table
                # Add the total columns of the current table plus some spacing (e.g., 2 empty columns)
                current_col_offset += total_cols_for_table + 2

        writer.close()  # Crucial: Close the Excel writer to finalize the file
        output.seek(0)  # Rewind the buffer to the beginning before returning
        return output  # Return the BytesIO object containing the Excel file data

    # Function created for progress page -> set default mesocycle for user's last one in db
    # ------------------------------------------------------------------
    # Mesocycle report
    #
    # What was actually lifted, not what was planned. workout_to_excel() above
    # exports the plan and is left alone - this reads Sessions/ExerciseEntries.
    # ------------------------------------------------------------------
    REPORT_COLUMNS = [
        "Date",
        "Week",
        "Workout day",
        "Exercise",
        "Weight (kg)",
        "Reps",
        "RPE",
        "Volume (kg)",
        "Est. 1RM (kg)",
        "Notes",
    ]

    # "Workout day" label for every freestyle/custom session in a report,
    # regardless of which calendar day it was logged on - the Date column
    # already carries that.
    CUSTOM_WORKOUT_LABEL = "Custom Workout"

    @staticmethod
    def _mesocycle_entry(chosen_mesocycle, mesocycle_info):
        """Pull one mesocycle's slot out of show_tables_to_user()'s dict.

        That dict is keyed by an index, with the mesocycle NAME as a key inside
        each value - so finding one means scanning. Returns (workout_ids, slot).
        workout_ids covers real training days only; mesocycle_report_rows()
        merges in any freestyle ("c") sessions separately, since those don't
        have a WorkoutPlan.workout_id a Sessions row can join against (see
        below).
        """
        for value in (mesocycle_info or {}).values():
            if chosen_mesocycle in value:
                return value.get("workout_ids") or [], value
        return [], {}

    def mesocycle_report_rows(self, chosen_mesocycle, mesocycle_info):
        """Every set logged in this mesocycle, one flat dict per set - both
        the plan's training days and any freestyle sessions logged while this
        mesocycle was current, tagged CUSTOM_WORKOUT_LABEL.

        Ordered by session date, then by where the exercise sits in the plan -
        a freestyle session has no such position, so its sets fall back to the
        order they were actually logged in - so a sheet reads in the order the
        workout was done, and every session's own sets stay contiguous.
        """
        workout_ids, meta = self._mesocycle_entry(chosen_mesocycle, mesocycle_info)
        mesocycle_id = meta.get(chosen_mesocycle)
        user_id = self.current_user_id_db()

        records = []
        if workout_ids:
            records.extend(
                db.session.query(
                    Sessions.session_date,
                    Sessions.session_id,
                    Sessions.workout_id,
                    WorkoutPlan.workout_name,
                    Exercise.exercise_name,
                    ExerciseEntries.entry_id,
                    ExerciseEntries.exercise_id,
                    ExerciseEntries.set_number,
                    ExerciseEntries.weight,
                    ExerciseEntries.reps,
                    ExerciseEntries.rpe,
                    ExerciseEntries.notes,
                    ExerciseEntries.unit,
                )
                .join(ExerciseEntries, ExerciseEntries.session_id == Sessions.session_id)
                .join(Exercise, Exercise.exercise_id == ExerciseEntries.exercise_id)
                .join(WorkoutPlan, WorkoutPlan.workout_id == Sessions.workout_id)
                .filter(
                    Sessions.user_id == user_id,
                    Sessions.workout_id.in_(workout_ids),
                )
                .all()
            )

        # Freestyle sessions all share the literal "c" sentinel as their
        # Sessions.workout_id - never a real WorkoutPlan.workout_id - so they
        # cannot join to WorkoutPlan the way plan days do above.
        # SessionMesocycles is the actual link back to which mesocycle a given
        # freestyle session belongs to.
        if mesocycle_id is not None:
            custom_session_ids = [
                row[0]
                for row in db.session.query(Sessions.session_id)
                .join(
                    SessionMesocycles,
                    SessionMesocycles.session_id == Sessions.session_id,
                )
                .filter(
                    Sessions.user_id == user_id,
                    Sessions.workout_id == "c",
                    SessionMesocycles.mesocycle_id == mesocycle_id,
                )
                .all()
            ]
            if custom_session_ids:
                custom_rows = (
                    db.session.query(
                        Sessions.session_date,
                        Sessions.session_id,
                        Sessions.workout_id,
                        Exercise.exercise_name,
                        ExerciseEntries.entry_id,
                        ExerciseEntries.exercise_id,
                        ExerciseEntries.set_number,
                        ExerciseEntries.weight,
                        ExerciseEntries.reps,
                        ExerciseEntries.rpe,
                        ExerciseEntries.notes,
                        ExerciseEntries.unit,
                    )
                    .join(ExerciseEntries, ExerciseEntries.session_id == Sessions.session_id)
                    .join(Exercise, Exercise.exercise_id == ExerciseEntries.exercise_id)
                    .filter(Sessions.session_id.in_(custom_session_ids))
                    .all()
                )
                records.extend(
                    SimpleNamespace(
                        session_date=row.session_date,
                        session_id=row.session_id,
                        workout_id=row.workout_id,
                        workout_name=self.CUSTOM_WORKOUT_LABEL,
                        exercise_name=row.exercise_name,
                        entry_id=row.entry_id,
                        exercise_id=row.exercise_id,
                        set_number=row.set_number,
                        weight=row.weight,
                        reps=row.reps,
                        rpe=row.rpe,
                        notes=row.notes,
                        unit=row.unit,
                    )
                    for row in custom_rows
                )

        if not records:
            return []

        # Plan position per (workout, exercise), for sorting only. Fetched
        # separately rather than joined into the query above: a workout holding
        # the same exercise twice would multiply every entry row in the join.
        # Freestyle sessions have no plan slot (their workout_id, "c", never
        # matches a WorkoutExercises.workout_id), so they simply never get a
        # key here and fall through to the entry_id tiebreak below.
        plan_order = {}
        if workout_ids:
            for row in (
                db.session.query(
                    WorkoutExercises.workout_id,
                    WorkoutExercises.exercise_id,
                    WorkoutExercises.order_in_workout,
                )
                .filter(WorkoutExercises.workout_id.in_(workout_ids))
                .all()
            ):
                key = (row.workout_id, row.exercise_id)
                if key not in plan_order or row.order_in_workout < plan_order[key]:
                    plan_order[key] = row.order_in_workout

        def sort_key(r):
            return (
                r.session_date or datetime.min,
                r.session_id,
                # An exercise dropped from the plan since it was logged - or
                # one logged in a freestyle session - has no position; park
                # those at the end rather than at the front.
                plan_order.get((r.workout_id, r.exercise_id), 9999),
                r.entry_id,
            )

        records.sort(key=sort_key)

        dated = [r.session_date for r in records if r.session_date]
        first_day = min(dated).date() if dated else None

        rows = []
        timed_names = self.timed_exercise_names()
        for r in records:
            day = r.session_date.date() if r.session_date else None
            weight, reps = self._weight_in_kg(r.weight, r.unit), r.reps
            # A hold's "reps" are seconds: weight x seconds is not volume and
            # Epley is not a strength estimate, so those two stay blank.
            is_hold = r.exercise_name in timed_names
            usable = bool(weight and reps and weight > 0 and reps > 0) and not is_hold

            rows.append(
                {
                    "Date": day,
                    "Week": (
                        (day - first_day).days // 7 + 1
                        if day and first_day
                        else None
                    ),
                    "Workout day": r.workout_name,
                    "Exercise": r.exercise_name,
                    "Weight (kg)": weight,
                    "Reps": reps,
                    "RPE": r.rpe,
                    "Volume (kg)": round(weight * reps, 1) if usable else None,
                    "Est. 1RM (kg)": (
                        None if is_hold else self._estimated_1rm(weight, reps, r.rpe)
                    ),
                    "Notes": (r.notes or "").strip(),
                }
            )

        return rows

    DAY_SUMMARY_COLUMNS = [
        "Exercise",
        "Sessions",
        "Best set by weight",
        "Best set by reps",
        "Top set: start -> end",
        "Total volume (kg)",
        "Total reps",
        "Est. 1RM start (kg)",
        "Est. 1RM end (kg)",
        "Est. 1RM change (kg)",
    ]

    @staticmethod
    def _estimated_1rm(weight, reps, rpe):
        """Epley, but on the reps you COULD have done, not the reps you did.

        Ten reps with four left in the tank is not the same set as ten reps to
        failure, and plain Epley cannot tell them apart - it sees "10" either
        way. RPE gives reps in reserve (RIR = 10 - RPE), so the estimate runs
        on reps + RIR instead.

        RIR is capped at 5: below RPE 5 the extrapolation is guesswork. Without
        a usable RPE there is nothing to extrapolate from, so the set gets no
        number rather than an invented one - which also keeps the ~1% of rows
        carrying an RPE of 0 or 12 out of the maths entirely.
        """
        if not weight or not reps or weight <= 0 or reps <= 0:
            return None
        if rpe is None or rpe != rpe or rpe <= 0 or rpe > 10:
            return None

        reps_in_reserve = min(5.0, 10.0 - float(rpe))
        return round(float(weight) * (1 + (float(reps) + reps_in_reserve) / 30), 1)

    @staticmethod
    def _set_label(reps, weight):
        """One set as one readable string: "8 x 34 kg", or "20 x bodyweight".

        reps first, then load - the way Vit writes it himself ("10x20 kg"), and
        the same way round in every column, so a number is never ambiguous.
        """
        if reps is None or reps != reps:
            return ""
        if not weight or weight != weight:
            return f"{int(reps)} \u00d7 bodyweight"
        return f"{int(reps)} \u00d7 {float(weight):g} kg"

    @staticmethod
    def _best_set(block, ranked_by):
        """The single best set in `block`, ranked by `ranked_by` descending."""
        if block is None or not len(block):
            return None, None

        row = block.sort_values(ranked_by, ascending=False, na_position="last").iloc[0]
        reps, weight = row["Reps"], row["Weight (kg)"]
        return (None if reps != reps else reps), (None if weight != weight else weight)

    # ------------------------------------------------------------------
    # Mesocycle templates
    #
    # Five ready-made plans lifted out of real mesocycles, kept as JSON in
    # data/mesocycle_templates.json rather than in the database: they are
    # content that ships with the app, the same for every user, and a file in
    # git can be edited and reviewed without a migration.
    # ------------------------------------------------------------------
    _TEMPLATE_CACHE = None

    @classmethod
    def _template_path(cls):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        return os.path.join(here, "data", "mesocycle_templates.json")

    @classmethod
    def load_mesocycle_templates(cls):
        """The templates, each with a summary line for the picker.

        Read once and cached - the file never changes while the app runs. A
        missing or broken file returns an empty list rather than raising: the
        template button then shows nothing, and creating a plan from scratch
        still works.
        """
        if cls._TEMPLATE_CACHE is not None:
            return cls._TEMPLATE_CACHE

        try:
            with io.open(cls._template_path(), encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as e:
            print(f"load_mesocycle_templates: {e}")
            cls._TEMPLATE_CACHE = []
            return cls._TEMPLATE_CACHE

        templates = []
        for entry in data.get("templates", []):
            days = entry.get("days") or []
            if not days:
                continue

            names = " ".join(d.get("name", "") for d in days).lower()
            if "upper" in names and "lower" in names and "full" in names:
                split = "Upper / Lower / Full body"
            elif "upper" in names and "lower" in names:
                split = "Upper / Lower"
            elif "full" in names:
                split = "Full body"
            else:
                split = "Mixed"

            templates.append(
                {
                    "id": entry.get("id"),
                    "name": entry.get("name"),
                    "duration_weeks": int(entry.get("duration_weeks") or 4),
                    "days": days,
                    "day_count": len(days),
                    "exercise_count": sum(len(d.get("exercises") or []) for d in days),
                    # Cached for every user, so no words in here - the page
                    # writes "3 days" in the user's language from day_count.
                    "split": split,
                }
            )

        cls._TEMPLATE_CACHE = templates
        return templates

    @classmethod
    def _find_template(cls, template_id):
        for template in cls.load_mesocycle_templates():
            if template["id"] == template_id:
                return template
        return None

    def _free_mesocycle_name(self, user_id, wanted):
        """`wanted`, or "wanted (2)" if this user already has one by that name.

        Picking the same template twice is a reasonable thing to do - a second
        run of the same block - and two identically named mesocycles make the
        dropdown on /workout_plan_page unusable.
        """
        taken = {
            name for (name,) in db.session.query(Mesocycles.name)
            .filter(Mesocycles.user_id == user_id).all()
        }
        if wanted not in taken:
            return wanted

        suffix = 2
        while f"{wanted} ({suffix})" in taken:
            suffix += 1
        return f"{wanted} ({suffix})"

    def apply_mesocycle_template(self, template_id):
        """Create a whole mesocycle for the current user from a template.

        Returns the new mesocycle's name, or None if the id is unknown.

        workouts_per_week is set to the template's REAL number of days, not to
        a fixed default. find_users_weeks() uses that column to LIMIT the
        workouts it loads and create_workout() then walks range(weekly), so a
        column claiming four days when only three exist walks off the end of
        the list.
        """
        template = self._find_template(template_id)
        if not template:
            return None

        user_id = self.current_user_id_db()
        if not user_id:
            return None

        name = self._free_mesocycle_name(user_id, template["name"])

        try:
            mesocycle = Mesocycles(
                name=name,
                user_id=user_id,
                mesocycle_duration_weeks=template["duration_weeks"],
                workouts_per_week=template["day_count"],
            )
            db.session.add(mesocycle)
            db.session.commit()

            for day in template["days"]:
                plan = WorkoutPlan(
                    workout_name=day.get("name"),
                    user_id=user_id,
                    mesocycle_id=mesocycle.mesocycle_id,
                )
                db.session.add(plan)
                db.session.commit()

                for position, item in enumerate(day.get("exercises") or [], start=1):
                    exercise_id = self._exercise_id_or_create(item.get("exercise"))
                    if exercise_id is None:
                        continue

                    db.session.add(
                        WorkoutExercises(
                            workout_id=plan.workout_id,
                            exercise_id=exercise_id,
                            order_in_workout=position,
                            prescribed_sets=int(item.get("sets") or 3),
                            rest_period=int(item.get("rest") or 120),
                        )
                    )
                db.session.commit()

                # A skipped exercise would leave a hole in 1..N.
                self._compact_workout_order(plan.workout_id)

        except (SQLAlchemyError, ValueError, TypeError) as e:
            db.session.rollback()
            print(f"apply_mesocycle_template: rolling back, {e}")
            return None

        return name

    @staticmethod
    def _exercise_id_or_create(exercise_name):
        """The catalogue id for this name, adding it if the catalogue lacks it.

        The templates came out of this database, so every name is already
        there. Creating the missing one anyway means a template still lands
        complete on a fresh install, instead of silently dropping exercises.
        """
        if not exercise_name:
            return None

        row = (
            db.session.query(Exercise.exercise_id)
            .filter_by(exercise_name=exercise_name)
            .first()
        )
        if row:
            return row[0]

        try:
            created = Exercise(exercise=exercise_name, muscle_group="Other")
            db.session.add(created)
            db.session.commit()
            return created.exercise_id
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"_exercise_id_or_create: {e}")
            return None

    def current_mesocycle_name(self):
        """The name of the mesocycle /create_workout is editing, or "".

        The newest one, the same row find_users_weeks() picks. Returns an empty
        string rather than raising when the user has none yet.
        """
        user_id = self.current_user_id_db()
        if not user_id:
            return ""

        newest = (
            db.session.query(Mesocycles)
            .filter(Mesocycles.user_id == user_id)
            .order_by(desc(Mesocycles.mesocycle_id))
            .first()
        )
        return newest.name if newest else ""

    def rename_current_mesocycle(self, new_name):
        """Rename that same newest mesocycle. Returns (ok, old_name, message).

        A template lands with the template's name ("Beast Mode"), which is fine
        until you run it twice - so renaming has to be possible from the page
        where you are editing the plan.

        The old name comes back because /workout_plan_page and /progress
        remember a mesocycle BY NAME in the cookie session; the route uses it to
        keep that pointer valid.
        """
        user_id = self.current_user_id_db()
        if not user_id:
            return False, None, tr("Could not find your account.")

        name = (new_name or "").strip()
        if not name:
            return False, None, tr("A mesocycle needs a name.")
        # The column is String(100); SQLite would not complain, it would just
        # store a name no other screen has room for.
        name = name[:100]

        newest = (
            db.session.query(Mesocycles)
            .filter(Mesocycles.user_id == user_id)
            .order_by(desc(Mesocycles.mesocycle_id))
            .first()
        )
        if not newest:
            return False, None, tr("You have no mesocycle to rename yet.")

        old_name = newest.name
        if old_name == name:
            return True, old_name, None

        # Two mesocycles with one name make the dropdown on /workout_plan_page
        # ambiguous - it selects by name.
        clash = (
            db.session.query(Mesocycles)
            .filter(
                Mesocycles.user_id == user_id,
                Mesocycles.name == name,
                Mesocycles.mesocycle_id != newest.mesocycle_id,
            )
            .first()
        )
        if clash:
            return False, old_name, tr('You already have a mesocycle called "{name}".', name=name)

        try:
            newest.name = name
            db.session.commit()
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"rename_current_mesocycle: rolling back, {e}")
            return False, old_name, tr("That name could not be saved.")

        return True, old_name, None

    # ------------------------------------------------------------------
    # Mesocycle management - /mesocycle_management, the one page that can
    # destroy a plan.
    #
    # What a delete removes: the Mesocycles row, its WorkoutPlan days, those
    # days' WorkoutExercises, and the SessionMesocycles links.
    # What it deliberately keeps: every Sessions row and every ExerciseEntries
    # row. The training you actually did stays in the database, so /statistics
    # still draws it. The plan around it is what goes.
    # ------------------------------------------------------------------
    def mesocycles_for_management(self):
        """Every mesocycle this user owns, newest first, with its days.

        Shaped like load_mesocycle_templates() - id, name, summary, and
        days: [{name, exercises: [{exercise, sets, rest}]}] - so the preview
        dialog can be the same markup as the template picker on /table_layout.

        sessions_logged is how many training sessions were recorded against
        the plan. It is what the confirm dialog warns with: an empty plan is
        cheap to lose, one with thirty sessions behind it is not.
        """
        user_id = self.current_user_id_db()
        if not user_id:
            return []

        rows = (
            db.session.query(Mesocycles)
            .filter(Mesocycles.user_id == user_id)
            .order_by(desc(Mesocycles.mesocycle_id))
            .all()
        )

        mesocycles = []
        for position, meso in enumerate(rows):
            # Every plan row, including the intuitive "c" days that hang off
            # whichever mesocycle was newest at the time - they are counted
            # separately but they do get deleted with it.
            plans = (
                db.session.query(WorkoutPlan)
                .filter(
                    WorkoutPlan.user_id == user_id,
                    WorkoutPlan.mesocycle_id == meso.mesocycle_id,
                )
                .order_by(WorkoutPlan.workout_id.asc())
                .all()
            )

            days = []
            exercise_count = 0
            for plan in plans:
                if plan.workout_name is None or plan.workout_name == "c":
                    continue

                exercises = []
                for row in self._workout_exercises_ordered(plan.workout_id):
                    name = (
                        db.session.query(Exercise.exercise_name)
                        .filter(Exercise.exercise_id == row.exercise_id)
                        .first()
                    )
                    exercises.append(
                        {
                            "exercise": name[0] if name else "(removed exercise)",
                            "sets": row.prescribed_sets,
                            "rest": row.rest_period,
                        }
                    )

                exercise_count += len(exercises)
                days.append({"name": plan.workout_name, "exercises": exercises})

            workout_ids = [plan.workout_id for plan in plans]
            sessions_logged = 0
            if workout_ids:
                sessions_logged = (
                    db.session.query(func.count(Sessions.session_id))
                    .filter(
                        Sessions.user_id == user_id,
                        Sessions.workout_id.in_(workout_ids),
                    )
                    .scalar()
                    or 0
                )

            mesocycles.append(
                {
                    "id": meso.mesocycle_id,
                    "name": meso.name,
                    # Mesocycles has no date column; its first workout day
                    # was created with it, so that day's created_at stands in.
                    "created": min(
                        (plan.created_at for plan in plans if plan.created_at),
                        default=None,
                    ),
                    "duration_weeks": meso.mesocycle_duration_weeks,
                    "days": days,
                    "day_count": len(days),
                    "exercise_count": exercise_count,
                    "sessions_logged": sessions_logged,
                    # The newest mesocycle is the one find_users_weeks() hands
                    # to /create_workout, so deleting it changes what that page
                    # edits. The dialog says so before you go ahead.
                    "is_newest": position == 0,
                }
            )

        return mesocycles

    # ------------------------------------------------------------------
    # Copy one of your own mesocycles - the second picker on /table_layout.
    #
    # The plan is copied (days, exercises, sets, rest, duration); the training
    # logged against it is not. The copy becomes the newest mesocycle, so it is
    # the one /create_workout edits and the one you train in.
    # ------------------------------------------------------------------
    @staticmethod
    def _is_plan_day(workout_name):
        """A real day of the plan - not a freestyle "c" day or an intuitive one."""
        return (
            workout_name is not None
            and workout_name != "c"
            and not str(workout_name).endswith("_intuitive")
        )

    def mesocycles_for_copy(self):
        """The user's mesocycles that have at least one day, newest first.

        Same shape as load_mesocycle_templates(), so the copy dialog is the
        template dialog's markup again.
        """
        result = []
        for meso in self.mesocycles_for_management():
            days = [d for d in meso["days"] if self._is_plan_day(d["name"])]
            if not days:
                continue
            meso = dict(meso)
            meso["days"] = days
            meso["day_count"] = len(days)
            meso["exercise_count"] = sum(len(d["exercises"]) for d in days)
            result.append(meso)
        return result

    def _mesocycle_created(self, user_id, mesocycle_id):
        """When this mesocycle was made: its first workout day's created_at."""
        return (
            db.session.query(func.min(WorkoutPlan.created_at))
            .filter(
                WorkoutPlan.user_id == user_id,
                WorkoutPlan.mesocycle_id == mesocycle_id,
            )
            .scalar()
        )

    def copy_mesocycle(self, source_id, new_name):
        """Copy one of the user's mesocycles into a new one called `new_name`.

        Returns (name, renamed, error):
          name     the new mesocycle's name, or None if nothing was created
          renamed  the new names of older namesakes moved aside, newest first
          error    a message for the user when name is None

        The name may repeat an existing one - a second run of the same block
        is meant to be called the same. The dropdowns on /workout_plan_page and
        /progress pick a mesocycle BY NAME, though, so the older namesake is
        renamed to "name dd.mm.yyyy", the day it was created.
        """
        user_id = self.current_user_id_db()
        if not user_id:
            return None, [], tr("Could not find your account.")

        try:
            source_id = int(source_id)
        except (TypeError, ValueError):
            return None, [], tr("That mesocycle could not be copied.")

        # Ownership is checked here: the id comes from a form anyone can edit.
        source = (
            db.session.query(Mesocycles)
            .filter(
                Mesocycles.user_id == user_id,
                Mesocycles.mesocycle_id == source_id,
            )
            .first()
        )
        if not source:
            return None, [], tr("That mesocycle could not be copied.")

        source_days = [
            plan
            for plan in (
                db.session.query(WorkoutPlan)
                .filter(
                    WorkoutPlan.user_id == user_id,
                    WorkoutPlan.mesocycle_id == source.mesocycle_id,
                )
                .order_by(WorkoutPlan.workout_id.asc())
                .all()
            )
            if self._is_plan_day(plan.workout_name)
        ]
        if not source_days:
            return None, [], tr("That mesocycle has no workout days to copy.")

        name = ((new_name or "").strip() or source.name)[:100]

        renamed = []
        try:
            namesakes = (
                db.session.query(Mesocycles)
                .filter(Mesocycles.user_id == user_id, Mesocycles.name == name)
                .order_by(desc(Mesocycles.mesocycle_id))
                .all()
            )
            for older in namesakes:
                created = self._mesocycle_created(user_id, older.mesocycle_id)
                stamp = (created or datetime.now()).strftime("%d.%m.%Y")
                # Leave room for the date inside the 100-character column.
                wanted = f"{name[:100 - len(stamp) - 1]} {stamp}"
                # Two namesakes made on the same day: "name dd.mm.yyyy (2)".
                older.name = self._free_mesocycle_name(user_id, wanted)
                db.session.flush()
                renamed.append(older.name)

            mesocycle = Mesocycles(
                name=name,
                user_id=user_id,
                mesocycle_duration_weeks=source.mesocycle_duration_weeks,
                # The real number of days copied - find_users_weeks() limits
                # by this column (see apply_mesocycle_template).
                workouts_per_week=len(source_days),
            )
            db.session.add(mesocycle)
            db.session.commit()

            for day in source_days:
                plan = WorkoutPlan(
                    workout_name=day.workout_name,
                    user_id=user_id,
                    mesocycle_id=mesocycle.mesocycle_id,
                )
                db.session.add(plan)
                db.session.commit()

                for position, row in enumerate(
                    self._workout_exercises_ordered(day.workout_id), start=1
                ):
                    db.session.add(
                        WorkoutExercises(
                            workout_id=plan.workout_id,
                            exercise_id=row.exercise_id,
                            order_in_workout=position,
                            prescribed_sets=row.prescribed_sets,
                            rest_period=row.rest_period,
                        )
                    )
                db.session.commit()

        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"copy_mesocycle: rolling back, {e}")
            return None, [], tr("That mesocycle could not be copied.")

        return name, renamed, None

    def delete_mesocycles(self, mesocycle_ids):
        """Delete these mesocycles and their plans. Returns the names removed.

        Ownership is re-checked here, against the database, not taken from the
        form: the ids arrive from a page anyone can edit. Anything not owned by
        the signed-in user is silently skipped.

        Logged sessions and sets are left alone on purpose - see the note above
        this section.
        """
        user_id = self.current_user_id_db()
        if not user_id:
            return []

        wanted = set()
        for raw in mesocycle_ids or []:
            try:
                wanted.add(int(raw))
            except (TypeError, ValueError):
                continue

        if not wanted:
            return []

        owned = (
            db.session.query(Mesocycles)
            .filter(
                Mesocycles.user_id == user_id,
                Mesocycles.mesocycle_id.in_(wanted),
            )
            .all()
        )
        if not owned:
            return []

        deleted = []
        try:
            for meso in owned:
                workout_ids = [
                    wid for (wid,) in db.session.query(WorkoutPlan.workout_id)
                    .filter(
                        WorkoutPlan.user_id == user_id,
                        WorkoutPlan.mesocycle_id == meso.mesocycle_id,
                    )
                    .all()
                ]

                if workout_ids:
                    # Children first: the exercise rows point at the workouts.
                    db.session.query(WorkoutExercises).filter(
                        WorkoutExercises.workout_id.in_(workout_ids)
                    ).delete(synchronize_session=False)

                    db.session.query(WorkoutPlan).filter(
                        WorkoutPlan.workout_id.in_(workout_ids)
                    ).delete(synchronize_session=False)

                # A link table, not data: without the mesocycle it points to
                # nothing, and leaving it would strand rows nothing can read.
                db.session.query(SessionMesocycles).filter(
                    SessionMesocycles.mesocycle_id == meso.mesocycle_id
                ).delete(synchronize_session=False)

                deleted.append(meso.name)
                db.session.delete(meso)

            db.session.commit()
        except SQLAlchemyError as e:
            db.session.rollback()
            print(f"delete_mesocycles: rolling back, {e}")
            return []

        return deleted

    @staticmethod
    def _slovak_day(value):
        """14.8.2026 - how a date reads in Slovak. No leading zeroes.

        Built by hand rather than with strftime("%-d.%-m.%Y"): the dash flag is
        a glibc extension and is not portable.
        """
        if value is None or (value != value):        # NaT / NaN
            return ""
        return f"{value.day}.{value.month}.{value.year}"

    @classmethod
    def _day_summary(cls, day_frame):
        """One row per exercise: how it started, how it ended, what moved.

        A workout day sheet used to be the same set-by-set log as "All sets"
        with two extra columns, which told you nothing the flat sheet did not.
        It is a summary now - the flat sheet stays the place to read individual
        sets.

        "Start" and "end" are the first and last session this exercise was
        actually performed in, NOT the first and last week of the mesocycle: an
        exercise swapped in halfway through is then measured across the weeks it
        existed instead of showing a fake jump up from nothing.

        Reps never appear without the load they were done at: every set is
        rendered as "8 x 34 kg" by _set_label(), so a rep count can never be
        read on its own. "Top set: start -> end" spells the change out
        ("10 x 20 kg -> 15 x 15 kg") because a raw kg delta calls dropping
        weight to chase reps a regression, which it usually is not. The
        RPE-adjusted 1RM change beside it is the number that judges the swap:
        it weighs load and reps against how close to failure the set was.

        The 1RM change is blank when an exercise was trained only once - there
        is no progress to report, and a 0 would read as a plateau - and when
        either end has no set with a usable RPE.
        """
        rows = []

        # Ranking orders for _best_set: heaviest set (reps break the tie), and
        # most reps (load breaks the tie).
        BY_WEIGHT = ["Weight (kg)", "Reps"]
        BY_REPS = ["Reps", "Weight (kg)"]

        # Row order = the order of the MOST RECENT session, which is the workout
        # as it stands today. Plain first-appearance order would be wrong: an
        # exercise swapped in during week 3 first appears after one that was
        # dropped in week 2, so it would sort above its actual slot. Exercises
        # no longer in the newest session follow, in first-appearance order,
        # rather than disappearing.
        latest_day = day_frame["Date"].dropna().max() if len(day_frame) else None

        order = []
        if latest_day is not None:
            order = list(
                dict.fromkeys(day_frame[day_frame["Date"] == latest_day]["Exercise"])
            )
        order += [
            name for name in dict.fromkeys(day_frame["Exercise"]) if name not in order
        ]

        for name in order:
            block = day_frame[day_frame["Exercise"] == name]
            dates = block["Date"].dropna()
            first_day = dates.min() if len(dates) else None
            last_day = dates.max() if len(dates) else None

            start_sets = block[block["Date"] == first_day] if first_day is not None else None
            end_sets = block[block["Date"] == last_day] if last_day is not None else None

            sessions = int(dates.nunique()) if len(dates) else 0
            moved = sessions > 1

            # "Top set" = heaviest set of that session, reps breaking the tie.
            start_reps, start_weight = cls._best_set(start_sets, BY_WEIGHT)
            end_reps, end_weight = cls._best_set(end_sets, BY_WEIGHT)

            start_label = cls._set_label(start_reps, start_weight)
            end_label = cls._set_label(end_reps, end_weight)
            # A single session has nothing to point an arrow at.
            progress = f"{start_label} \u2192 {end_label}" if moved else start_label

            def best_1rm(sets):
                if sets is None or not len(sets):
                    return None
                values = sets["Est. 1RM (kg)"].dropna()
                return round(float(values.max()), 1) if len(values) else None

            rm_start = best_1rm(start_sets)
            rm_end = best_1rm(end_sets)
            rm_change = (
                round(rm_end - rm_start, 1)
                if moved and rm_start is not None and rm_end is not None
                else None
            )

            reps = block["Reps"].dropna()
            volume = block["Volume (kg)"].dropna()

            rows.append(
                {
                    "Exercise": name,
                    "Sessions": sessions,
                    "Best set by weight": cls._set_label(
                        *cls._best_set(block, BY_WEIGHT)
                    ),
                    "Best set by reps": cls._set_label(*cls._best_set(block, BY_REPS)),
                    "Top set: start -> end": progress,
                    "Total volume (kg)": (
                        round(float(volume.sum()), 1) if len(volume) else None
                    ),
                    # The only progress signal a bodyweight exercise has:
                    # volume in kg is undefined when the weight is 0.
                    "Total reps": int(reps.sum()) if len(reps) else None,
                    "Est. 1RM start (kg)": rm_start,
                    "Est. 1RM end (kg)": rm_end,
                    "Est. 1RM change (kg)": rm_change,
                }
            )

        return pd.DataFrame(rows, columns=cls.DAY_SUMMARY_COLUMNS)

    @staticmethod
    def _sheet_name(raw, taken):
        """A workout day name Excel will accept, and that is not already used."""
        cleaned = "".join(c for c in str(raw) if c not in "[]:*?/\\").strip()
        cleaned = (cleaned or "Day")[:31]

        candidate, n = cleaned, 2
        while candidate.lower() in taken:
            suffix = f" ({n})"
            candidate = cleaned[: 31 - len(suffix)] + suffix
            n += 1

        taken.add(candidate.lower())
        return candidate

    def mesocycle_report_to_excel(self, chosen_mesocycle, mesocycle_info):
        """The mesocycle report workbook, or None if nothing has been logged.

        Sheet 1 "Mesocycle" - a small key/value card of context.
        Sheet 2 "All sets"  - every set, flat: one row per set, no merged cells,
                              no spacer rows, no repeated headers. This is the
                              sheet to point an LLM at, because it is a single
                              rectangle that cannot be misread.
        Then one sheet per workout day, named after the day, each a per-exercise
        SUMMARY - one row per exercise, start vs end, what moved. That is the
        human view; the flat sheet remains the place to read individual sets.
        Several tables stacked on ONE sheet would read fine to a person but
        forces a parser to guess where each table ends, hence a sheet each.
        """
        rows = self.mesocycle_report_rows(chosen_mesocycle, mesocycle_info)
        if not rows:
            return None

        frame = pd.DataFrame(rows, columns=self.REPORT_COLUMNS)
        _, meta = self._mesocycle_entry(chosen_mesocycle, mesocycle_info)

        output = io.BytesIO()
        with pd.ExcelWriter(
            output,
            engine="xlsxwriter",
            # Slovak reads 14.8.2026, not 2026-08-14.
            datetime_format="d.m.yyyy",
            date_format="d.m.yyyy",
        ) as writer:
            workbook = writer.book
            header_format = workbook.add_format(
                {
                    "bold": True,
                    "valign": "vcenter",
                    "align": "center",
                    "fg_color": "#D7E4BC",
                    "border": 1,
                    "text_wrap": True,
                }
            )
            label_format = workbook.add_format(
                {
                    "bold": True,
                    "border": 1,
                    "fg_color": "#F2F2F2",
                    "align": "center",
                    "valign": "vcenter",
                }
            )
            value_format = workbook.add_format(
                {
                    "border": 1,
                    "align": "center",
                    "valign": "vcenter",
                    "text_wrap": True,
                }
            )

            days = list(dict.fromkeys(frame["Workout day"]))

            # --- context card, so an analysis does not have to infer any of it
            info = workbook.add_worksheet("Mesocycle")
            writer.sheets["Mesocycle"] = info
            info.set_column(0, 0, 24)
            info.set_column(1, 1, 48)
            summary = [
                ("Mesocycle", chosen_mesocycle),
                ("Planned weeks", meta.get("duration")),
                ("Workouts per week", meta.get("per_week")),
                ("Workout days", ", ".join(str(d) for d in days)),
                ("First session", self._slovak_day(frame["Date"].min())),
                ("Last session", self._slovak_day(frame["Date"].max())),
                ("Weeks with data", int(frame["Week"].max())),
                ("Sessions logged", int(frame.groupby(["Date", "Workout day"]).ngroups)),
                ("Exercises", int(frame["Exercise"].nunique())),
                ("Sets logged", int(len(frame))),
                ("Total volume (kg)", round(float(frame["Volume (kg)"].sum()), 1)),
                ("Units", "kilograms"),
                # Plain language first, for whoever opens the file; the exact
                # formula underneath, for whatever is asked to analyse it.
                (
                    "Est. 1RM",
                    "Epley formula, adjusted for how many reps you had left "
                    "(RPE). Blank when RPE was not recorded.",
                ),
                (
                    "Est. 1RM formula",
                    "weight x (1 + (reps + RIR) / 30), RIR = 10 - RPE, capped at 5",
                ),
            ]
            for r, (label, value) in enumerate(summary):
                info.write(r, 0, label, label_format)
                info.write(r, 1, "" if value is None else value, value_format)

            def write_table(name, table):
                table.to_excel(writer, sheet_name=name, index=False)
                sheet = writer.sheets[name]

                for col, title in enumerate(table.columns):
                    sheet.write(0, col, title, header_format)
                    widest = max(
                        [len(str(title))]
                        + [len(str(v)) for v in table[title].head(300).fillna("")]
                    )
                    sheet.set_column(col, col, min(max(widest + 2, 9), 45))

                sheet.freeze_panes(1, 0)
                sheet.autofilter(0, 0, len(table), len(table.columns) - 1)

            taken = {"mesocycle", "all sets"}
            write_table("All sets", frame)

            for day in days:
                write_table(
                    self._sheet_name(day, taken),
                    self._day_summary(frame[frame["Workout day"] == day]),
                )

        output.seek(0)
        return output

    def last_mesocycle_by_default(self) -> str:
        user_id = self.current_user_id_db()
        last_meso_query = (
            db.session.query(Mesocycles)
            .filter(Mesocycles.user_id == user_id)
            .order_by(desc(Mesocycles.mesocycle_id))
            .first()
        )
        # None for a brand-new user - /progress then falls through to its
        # "no workout plan yet" page.
        return last_meso_query.name if last_meso_query else None

    def user_last_session_id(self, workout_id, chosen_day):
        """(sessions newest-first, workout_id) for this user's current `chosen_day`."""
        user_id = self.current_user_id_db()

        # Was matching workout_name with no user_id filter at all, so another
        # user's plan could satisfy the lookup.
        workout_id_current = self._current_workout_id(user_id, chosen_day)
        if workout_id_current is None:
            return None, None

        # Honour the caller's candidate list when it gives one.
        if workout_id and workout_id_current not in workout_id:
            return None, None

        return (
            db.session.query(Sessions)
            .filter(
                Sessions.user_id == user_id,
                Sessions.workout_id == workout_id_current,
            )
            .order_by(desc(Sessions.session_id))
            .all(),
            workout_id_current,
        )

    # Training session: Button "History"
    def last_exercise_preview(self, chosen_exercise, workout_id, chosen_day):
        user_id = self.current_user_id_db()
        today = datetime.combine(date.today(), datetime.min.time())
        tomorrow = today + timedelta(days=1)
        if not chosen_exercise:
            return None

        # Check if today's session -> If yes -> ignore in user_sessions
        day_check = (
            db.session.query(Sessions.session_id)
            .filter(
                and_(
                    Sessions.user_id == user_id,
                    Sessions.session_date >= today,
                    Sessions.session_date < tomorrow,
                )
            )
            .all()
        )

        today_ids = [s_id for s_id, in day_check]

        exe_id = self.find_exercise_id_db(chosen_exercise)[0]

        if workout_id and chosen_day and exe_id:
            # Simplify -> Find all sessions for current user
            # Create list / object of all user sessions
            if day_check:
                user_sessions = (
                    db.session.query(Sessions)
                    .filter(
                        Sessions.user_id == user_id,
                        Sessions.workout_id != "c",
                        Sessions.session_id.notin_(today_ids),
                    )
                    .order_by(desc(Sessions.session_date))
                    .all()
                )
            else:
                user_sessions = (
                    db.session.query(Sessions)
                    .filter(Sessions.user_id == user_id, Sessions.workout_id != "c")
                    .order_by(desc(Sessions.session_date))
                    .all()
                )
            # Give me nested list of exercises
            if user_sessions:
                # Logic -> iterate session by session and find the last session where the exercise was done
                entries_to_display = None
                for x in user_sessions:
                    entries_to_display_temp = (
                        db.session.query(ExerciseEntries)
                        .filter(
                            ExerciseEntries.exercise_id == exe_id,
                            ExerciseEntries.session_id == x.session_id,
                        )
                        .all()
                    )
                    if entries_to_display_temp:
                        entries_to_display = entries_to_display_temp
                        break

                if entries_to_display:
                    return entries_to_display
                else:
                    return None

            else:
                # No sessions exists for this user
                return None

    def arrow_buttons_next_exercise(self, move: str, chosen_exercise, chosen_day):
        """Name of the exercise one step before/after the current one, or None at the ends.

        Navigates by POSITION in the workout's ordered list, not by arithmetic
        on order_in_workout. A hole left by a deletion (1, 3, 4) or a duplicate
        number (1, 1, 2) therefore cannot break it - "the 2nd item of a 3 item
        list" always exists, whereas "the row numbered 2" may not.
        """
        if not (move and chosen_exercise and chosen_day):
            return None

        if move not in ("previous_day", "next_day"):
            return None

        user_id = self.current_user_id_db()

        # Latest mesocycle only - the arrows must walk the plan you are
        # actually training, not a same-named day from an older mesocycle.
        current_workout_id = self._current_workout_id(user_id, chosen_day)
        if current_workout_id is None:
            return None

        ordered = self._workout_exercises_ordered(current_workout_id)
        if not ordered:
            return None

        exercise_row = self.find_exercise_id_db(chosen_exercise)
        if not exercise_row:
            return None
        exercise_id = exercise_row[0]

        current_index = next(
            (i for i, row in enumerate(ordered) if row.exercise_id == exercise_id),
            None,
        )
        if current_index is None:
            # Current exercise is not in this workout any more (just deleted,
            # or the day was switched underneath us).
            return None

        step = -1 if move == "previous_day" else 1
        target_index = current_index + step

        if target_index < 0 or target_index >= len(ordered):
            # Already at the first / last exercise.
            return None

        name = self.find_exercise_name_db(ordered[target_index].exercise_id)
        return name[0] if name else None
