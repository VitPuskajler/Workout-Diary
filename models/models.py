from datetime import datetime, timezone
from models.db_setup import db
from flask_login import UserMixin

from sqlalchemy import (
    Boolean,
    Column,
    Float,
    Integer,
    String,
    Date,
    DateTime,
    UniqueConstraint,
    func,
    select,
)


def utcnow():
    """The current UTC time as a naive datetime, the form the database stores.
    Stands in for the deprecated datetime.utcnow(); comparing it with a stored
    value would fail if it carried a timezone."""
    return datetime.now(timezone.utc).replace(tzinfo=None)

# 1. Users Table
class Users(UserMixin, db.Model):
    __tablename__ = "users"
    user_id = Column(Integer, primary_key=True)
    username = Column(String(100), unique=True, nullable=False)
    password = Column(String(100), nullable=False)
    age = Column(Integer, unique=False, nullable=False)
    weight = Column(Float, unique=False, nullable=False)
    mesocycles = Column(Integer, unique=False, nullable=True)
    email = Column(String(100), unique=True, nullable=False)
    # "user" or "admin". server_default matters: the column was added to a table
    # that already had rows, so existing users need a value at the SQL level.
    role = Column(String(20), nullable=False, default="user", server_default="user")
    # False until an admin approves the registration from /profile. Defaults
    # to False for anyone signing up from here on - see temp/add_approval_column.py
    # for backfilling accounts that predate this column.
    is_approved = Column(Boolean, nullable=False, default=False, server_default="0")
    # Customization on /profile: the exercise's icon in each row of the
    # training session table, and whether it plays its rep. See
    # temp/add_customization_columns.py.
    show_session_icons = Column(Boolean, nullable=False, default=True, server_default="1")
    # The exercise names in that same table. Off: the icons alone (a name
    # still shows where there is no icon to show). See
    # temp/add_session_names_column.py.
    show_session_names = Column(Boolean, nullable=False, default=True, server_default="1")
    # The same drawing beside each exercise on Create Workout (the plan) -
    # its own switch, on that page and on /customization.
    show_plan_icons = Column(Boolean, nullable=False, default=True, server_default="1")
    animate_session_icons = Column(Boolean, nullable=False, default=False, server_default="0")
    # The stopwatch bar on the training pages, and the "+2:35" since the
    # previous set under each logged set.
    show_stopwatch = Column(Boolean, nullable=False, default=True, server_default="1")
    show_set_gaps = Column(Boolean, nullable=False, default=True, server_default="1")
    # The stopwatch's SS button (supersets) - the name is from when it also
    # had Go / Done to time each set. Off: Start, the rest clock, New lap and
    # Finish only.
    stopwatch_advanced = Column(Boolean, nullable=False, default=True, server_default="1")
    # Focus mode on Training Session while the stopwatch runs: a blue rush
    # round the screen on Start, the navbar scrolls away, the screen stays on
    # and the edges pulse blue once the rest is up. Off until switched on.
    # See temp/add_focus_mode_column.py.
    focus_mode = Column(Boolean, nullable=False, default=False, server_default="0")
    # Which side Confirm sits on in Training Session and Intuitive Training. Off (left-handed, as
    # it always was): Confirm left, Repeat right. On: the two swapped.
    # See temp/add_right_handed_column.py.
    right_handed = Column(Boolean, nullable=False, default=False, server_default="0")
    # "en", "sk" or "cs" - see translations/i18n.py.
    language = Column(String(5), nullable=False, default="en", server_default="en")
    # Exercise names in the user's language (Exercise.name_sk / name_cs) where
    # one is written, instead of the English ones. Off: English, as before.
    translate_exercises = Column(Boolean, nullable=False, default=False, server_default="0")
    # For the admin's User activity page (UTC). last_login_at: the login form
    # itself; last_seen_at: any page, written at most every few minutes -
    # a phone stays signed in for weeks, so a login alone says little.
    # NULL until the first time after these were added.
    last_login_at = Column(DateTime, nullable=True)
    last_seen_at = Column(DateTime, nullable=True)

    def __repr__(self):
        return f"<User {self.username}>"

    @property
    def is_admin(self):
        return self.role == "admin"

    def get_id(self):
        return str(self.user_id)

    def __init__(self, username, password, age, weight, email):
        self.password = password
        self.username = username
        self.age = age
        self.weight = weight
        self.email = email
# 2. Exercises Table
class Exercise(UserMixin, db.Model):
    __tablename__ = "exercises"
    exercise_id = Column(Integer, primary_key=True)
    exercise_name = Column(String(100), unique=True, nullable=False)
    muscle_group = Column(String(100), unique=False, nullable=False)
    # Holds (planks, levers, yoga poses): the "reps" column stores seconds and
    # every page says "Seconds" instead. See temp/add_timed_column.py.
    is_timed = Column(Boolean, nullable=False, default=False, server_default="0")
    # File name (no .svg) of a drawing in static/icons/exercises. NULL means
    # "the drawing named after the exercise, if there is one".
    icon = Column(String(100), nullable=True)
    # The name in Slovak / Czech, shown instead of exercise_name to users who
    # switch it on in Customization. NULL: no translation yet, English shows.
    # exercise_name stays the key every form and lookup uses.
    name_sk = Column(String(100), nullable=True)
    name_cs = Column(String(100), nullable=True)
    # Deleted from /admin/exercises: hidden from every exercise picker, but the
    # row stays so the sets logged with it keep their name.
    # See temp/add_exercise_icon_columns.py.
    is_deleted = Column(Boolean, nullable=False, default=False, server_default="0")
    # What a band does on this exercise: "assist" (helps - pull-up work,
    # muscle-ups), "resist" (makes it harder - push-ups) or NULL (no bands).
    # See temp/add_calisthenics_ladders.py.
    band_mode = Column(String(10), nullable=True)

    def __init__(self, exercise, muscle_group):
        self.exercise_name = exercise
        self.muscle_group = muscle_group
# 3. Workouts Table
class WorkoutPlan(UserMixin, db.Model):
    __tablename__ = "workouts"
    workout_id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey("users.user_id"))
    workout_name = Column(String(100), unique=False, nullable=True)
    created_at = Column(DateTime, default=func.now())  # current time / date
    mesocycle_id = Column(Integer, db.ForeignKey("mesocycles.mesocycle_id"))
    # NULL: a gym day (exercises). "activity": a day spent on an activity
    # outside the gym - which one is picked on the day, in Training Session
    # (ActivityEntry, workout_management/activities.py). Set on Create
    # Workout. See temp/add_activities.py.
    kind = Column(String(10), nullable=True)

    def __init__(
        self,
        user_id,
        workout_name,
        mesocycle_id
    ):
        self.user_id = user_id
        self.workout_name = workout_name
        self.mesocycle_id = mesocycle_id
# 4. WorkoutExercises Table
class WorkoutExercises(UserMixin, db.Model):
    __tablename__ = "workout_exercises"
    workout_exercise_id = Column(Integer, primary_key=True)
    workout_id = Column(Integer, db.ForeignKey("workouts.workout_id"))
    exercise_id = Column(Integer, db.ForeignKey("exercises.exercise_id"))
    order_in_workout = Column(Integer, unique=False, nullable=False)
    prescribed_sets = Column(Integer, unique=False, nullable=False)
    rest_period = Column(Integer, unique=False, nullable=False)
    # The rep range aimed at (seconds for a hold), chosen on Create Workout.
    # NULL: never chosen - DEFAULT_REP_RANGE (8-12). See temp/add_rep_range_columns.py.
    rep_min = Column(Integer, nullable=True)
    rep_max = Column(Integer, nullable=True)

    def __init__(
        self,
        workout_id,
        exercise_id,
        order_in_workout,
        prescribed_sets,
        rest_period,
    ):
        self.workout_id = workout_id
        self.exercise_id = exercise_id
        self.order_in_workout = order_in_workout
        self.prescribed_sets = prescribed_sets
        self.rest_period = rest_period
# The classic 8-12: what an exercise aims at until a range is chosen.
DEFAULT_REP_RANGE = (8, 12)
REP_RANGE_LIMIT = 100


# 5. Sessions Table
class Sessions(UserMixin, db.Model):
    __tablename__ = "sessions"
    session_id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey("users.user_id"))
    workout_id = Column(Integer, db.ForeignKey("workouts.workout_id"))
    session_date = Column(DateTime, default=func.now())
    notes = Column(String(150), unique=False, nullable=True)
    session_end = Column(DateTime, unique=True, nullable=True)
    # True: the duration runs from the stopwatch's Start tap. False: no Start
    # tap (stopwatch off or not started), so it runs from the first set and
    # /progress marks it "~". NULL for sessions from before this was recorded.
    started_by_stopwatch = Column(Boolean, nullable=True)

    def __init__(self, user_id, workout_id, notes):
        self.user_id = user_id
        self.workout_id = workout_id
        self.notes = notes
# 6. ExerciseEntries Table
class ExerciseEntries(UserMixin, db.Model):
    __tablename__ = "exercise_entries"
    entry_id = Column(Integer, primary_key=True)
    session_id = Column(Integer, db.ForeignKey("sessions.session_id"))
    exercise_id = Column(Integer, db.ForeignKey("exercises.exercise_id"))
    set_number = Column(Integer, unique=False, nullable=False)
    reps = Column(Integer, unique=False, nullable=True)
    weight = Column(Float, unique=False, nullable=True)
    rpe = Column(Float, unique=False, nullable=True)
    notes = Column(String(150), unique=False, nullable=True)
    # "kg" / "lbs" / "other" - "other" is not a real weight unit (e.g. a
    # machine's 1-10 plate-stack dial), so it is never converted.
    # server_default matters: the column was added to a table that already
    # had rows, so existing entries need a value at the SQL level.
    unit = Column(String(10), nullable=False, default="kg", server_default="kg")
    # Stopwatch: when the set was logged, and (optionally) when the "Set" button
    # was tapped. Naive UTC, so the browser can turn them into epoch time without
    # knowing the server's timezone. NULL on sets logged before the stopwatch.
    # See temp/add_stopwatch_columns.py.
    logged_at = Column(DateTime, nullable=True, default=utcnow)
    started_at = Column(DateTime, nullable=True)
    # Superset: the set (of another exercise) this one was done straight
    # after, the stopwatch's SS button. NULL for an ordinary set. See
    # temp/add_customization_columns.py.
    superset_of = Column(Integer, db.ForeignKey("exercise_entries.entry_id"), nullable=True)
    # Band resistance in kg on this set (NULL = no band, two bands = their
    # sum). A band is load, not a level: whether it helps or resists is the
    # exercise's band_mode. See temp/add_calisthenics_ladders.py.
    band_kg = Column(Float, nullable=True)

    def __init__(self, session_id, exercise_id, set_number, reps, weight, rpe, notes, unit="kg"):
        self.session_id = session_id
        self.exercise_id = exercise_id
        self.set_number = set_number
        self.reps = reps
        self.weight = weight
        self.rpe = rpe
        self.notes = notes
        self.unit = unit

# 7. Mesocycles Table
class Mesocycles(UserMixin, db.Model):
    __tablename__ = "mesocycles"
    mesocycle_id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey("users.user_id"))
    name = Column(String(100), unique=False, nullable=False)
    mesocycle_duration_weeks = Column(Integer, unique=False, nullable=False)
    workouts_per_week = Column(Integer, unique=False, nullable=False)

    def __init__(self, user_id, mesocycle_duration_weeks, workouts_per_week, name):
        self.user_id = user_id
        self.name = name
        self.mesocycle_duration_weeks = mesocycle_duration_weeks
        self.workouts_per_week = workouts_per_week
# 8. SessionMesocycles Table
class SessionMesocycles(UserMixin, db.Model):
    __tablename__ = "session_mesocycles"
    session_id = Column(Integer, db.ForeignKey("sessions.session_id"), primary_key=True)
    mesocycle_id = Column(
        Integer, db.ForeignKey("mesocycles.mesocycle_id"), primary_key=True
    )
    training_day_number = Column(Integer, unique=False, nullable=False)

    def __init__(self, session_id, mesocycle_id, training_day_number):
        self.session_id = session_id
        self.mesocycle_id = mesocycle_id
        self.training_day_number = training_day_number

# 9. Body weight - one per user per day, from /body. Always kilograms.
# New tables: db.create_all() adds them, see temp/add_body_tables.py.
class BodyWeight(db.Model):
    __tablename__ = "body_weights"
    __table_args__ = (UniqueConstraint("user_id", "measured_on"),)
    body_weight_id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey("users.user_id"), nullable=False, index=True)
    # The user's own calendar day (the browser's date), not the server's.
    measured_on = Column(Date, nullable=False)
    weight = Column(Float, nullable=False)
    # How the weighing went - the same conditions every time make the line
    # honest. time_of_day: one of WEIGH_TIMES; weighed_at "HH:MM" only with
    # "custom". fasted / after_bowel: NULL when not answered.
    time_of_day = Column(String(10), nullable=True)
    weighed_at = Column(String(5), nullable=True)
    fasted = Column(Boolean, nullable=True)
    after_bowel = Column(Boolean, nullable=True)


WEIGH_TIMES = ("morning", "noon", "evening", "custom")


# 10. Body measurements - tape measure in cm (body_fat in %), one row per
# user per day. Every value is optional: only what was measured that day.
# BODY_MEASUREMENTS is the order the page shows them in.
BODY_MEASUREMENTS = (
    "neck", "shoulders", "chest", "waist", "hips",
    "biceps_left", "biceps_right", "thigh_left", "thigh_right",
    "calf_left", "calf_right", "body_fat",
)
# Measured either relaxed or flexed - the user picks which each time, and a
# value is only ever compared with one taken the same way. The rest (neck,
# chest, waist...) are always measured relaxed.
FLEXABLE_MEASUREMENTS = (
    "biceps_left", "biceps_right", "thigh_left", "thigh_right",
    "calf_left", "calf_right",
)


class BodyMeasurement(db.Model):
    __tablename__ = "body_measurements"
    __table_args__ = (UniqueConstraint("user_id", "measured_on"),)
    body_measurement_id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey("users.user_id"), nullable=False, index=True)
    measured_on = Column(Date, nullable=False)
    neck = Column(Float, nullable=True)
    shoulders = Column(Float, nullable=True)
    chest = Column(Float, nullable=True)
    waist = Column(Float, nullable=True)
    hips = Column(Float, nullable=True)
    biceps_left = Column(Float, nullable=True)
    biceps_right = Column(Float, nullable=True)
    thigh_left = Column(Float, nullable=True)
    thigh_right = Column(Float, nullable=True)
    calf_left = Column(Float, nullable=True)
    calf_right = Column(Float, nullable=True)
    body_fat = Column(Float, nullable=True)
    # The fields measured flexed, comma-separated ("biceps_left,calf_right");
    # every other value was relaxed. Only FLEXABLE_MEASUREMENTS can be here.
    # Column added by temp/add_flexed_column.py.
    flexed = Column(String(200), nullable=True)

    def values(self):
        """{field: value} for the measurements taken, in BODY_MEASUREMENTS order."""
        return {name: getattr(self, name) for name in BODY_MEASUREMENTS
                if getattr(self, name) is not None}

    def flexed_fields(self):
        """The fields measured flexed, in BODY_MEASUREMENTS order."""
        chosen = set((self.flexed or "").split(","))
        return [name for name in FLEXABLE_MEASUREMENTS if name in chosen]


# 11. Creatine - one row per user per day it was taken (no row = not taken),
# from /body. Kept apart from body_weights: a day can have creatine and no
# weight. New table: see temp/add_creatine_table.py.
class CreatineIntake(db.Model):
    __tablename__ = "creatine_intakes"
    __table_args__ = (UniqueConstraint("user_id", "taken_on"),)
    creatine_intake_id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey("users.user_id"), nullable=False, index=True)
    taken_on = Column(Date, nullable=False)


# 12. Sleep - how the user slept the night before a day, from Log today on
# /body: quality 1 (worst) - 10 (best), as the user felt it, and the hours
# actually slept. Either may be missing. Kept apart from body_weights like
# creatine: sleep can be logged without a weight. For later: does a bad night
# show in that day's training? New table: see temp/add_sleep_table.py.
SLEEP_QUALITY_RANGE = (1, 10)
SLEEP_HOURS_RANGE = (0, 24)


class SleepLog(db.Model):
    __tablename__ = "sleep_logs"
    __table_args__ = (UniqueConstraint("user_id", "slept_on"),)
    sleep_log_id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey("users.user_id"), nullable=False, index=True)
    # The day the user woke up on - the same day as that morning's weight.
    slept_on = Column(Date, nullable=False)
    quality = Column(Integer, nullable=True)
    hours = Column(Float, nullable=True)


class ExerciseHint(db.Model):
    """A note to self for an exercise's next sets - "pull the shoulder
    blades down first" - shown on Training Session by the exercise's name:
    a small "i" after it, the name tinted blue (kind "tip") or red ("warn").
    It stays until ticked off (done_at). One open hint per user and
    exercise. See temp/add_exercise_hints.py."""
    __tablename__ = "exercise_hints"
    exercise_hint_id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey("users.user_id"), nullable=False, index=True)
    # Exercise.exercise_name - the English name, as chosen_exercise carries it.
    exercise = Column(String(100), nullable=False)
    text = Column(String(200), nullable=False)
    kind = Column(String(8), nullable=False, default="tip")
    created_at = Column(DateTime, nullable=False, default=utcnow)
    done_at = Column(DateTime, nullable=True)


# 13. Requests already done - Training Session sends a set in the background
# (static/js/liveForm.js) and, when the signal drops, sends it again by
# itself. Each send carries an id made in the browser; the first one is
# written here before the set is logged, so the same id coming back again
# logs nothing a second time. Rows older than REQUEST_RECEIPT_DAYS are
# cleared as new ones come in. New table: see temp/add_request_receipts_table.py.
REQUEST_RECEIPT_DAYS = 2


class ActivityEntry(db.Model):
    """An activity outside the gym - a swim, a run, a climb - logged on a plan
    day: an "activity" day (WorkoutPlan.kind) or, besides the sets, a gym day.
    It hangs on that day's session like a set does, so the day counts as
    done. What each activity records: workout_management/activities.py.
    See temp/add_activities.py."""
    __tablename__ = "activity_entries"
    activity_entry_id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey("users.user_id"), nullable=False, index=True)
    session_id = Column(Integer, db.ForeignKey("sessions.session_id"), nullable=False, index=True)
    # The catalog's key ("run", "swim") and variant ("trail", "freestyle").
    activity = Column(String(20), nullable=False)
    variant = Column(String(20), nullable=True)
    # "other": what the user calls it.
    name = Column(String(60), nullable=True)
    duration_s = Column(Integer, nullable=True)
    # Always metres; shown in km or m as the catalog says.
    distance_m = Column(Integer, nullable=True)
    elevation_m = Column(Integer, nullable=True)
    # Climbing: routes / boulders done and the hardest grade ("6b+", "V4").
    climbs = Column(Integer, nullable=True)
    grade = Column(String(10), nullable=True)
    # How hard it felt, 1-10 - the same scale and name as a set's RPE.
    rpe = Column(Float, nullable=True)
    # Beats per minute, from a watch or a chest strap.
    avg_hr = Column(Integer, nullable=True)
    max_hr = Column(Integer, nullable=True)
    notes = Column(String(500), nullable=True)
    # Naive UTC, like ExerciseEntries.logged_at: when it was saved. The day
    # it belongs to is its session's (Sessions.session_date) - statistics
    # group by that. started_at: when its stopwatch was started, if it was.
    logged_at = Column(DateTime, nullable=False, default=utcnow)
    started_at = Column(DateTime, nullable=True)


class RequestReceipt(db.Model):
    __tablename__ = "request_receipts"
    __table_args__ = (UniqueConstraint("user_id", "request_id"),)
    request_receipt_id = Column(Integer, primary_key=True)
    user_id = Column(Integer, db.ForeignKey("users.user_id"), nullable=False, index=True)
    request_id = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utcnow)

# 11. Progressions - ladders of exercises that are levels of one movement
# (Front Lever Negative: tuck -> advanced tuck -> one leg -> straddle -> full).
# Each level stays its own exercise - its icon, translation and logged sets are
# untouched; these tables only group them. New tables: db.create_all() adds
# them, see temp/add_progression_tables.py.
class Progression(db.Model):
    __tablename__ = "progressions"
    progression_id = Column(Integer, primary_key=True)
    # English name, the key; name_sk / name_cs as on Exercise (NULL: English).
    name = Column(String(100), unique=True, nullable=False)
    name_sk = Column(String(100), nullable=True)
    name_cs = Column(String(100), nullable=True)


class ProgressionLevel(db.Model):
    __tablename__ = "progression_levels"
    __table_args__ = (UniqueConstraint("progression_id", "level"),)
    progression_level_id = Column(Integer, primary_key=True)
    progression_id = Column(Integer, db.ForeignKey("progressions.progression_id"), nullable=False, index=True)
    # An exercise is a level of at most one ladder.
    exercise_id = Column(Integer, db.ForeignKey("exercises.exercise_id"), nullable=False, unique=True)
    level = Column(Integer, nullable=False)              # 1 = easiest
    # Short name of the level inside its ladder ("One Leg"), translated as above.
    label = Column(String(60), nullable=False)
    label_sk = Column(String(60), nullable=True)
    label_cs = Column(String(60), nullable=True)
    # The goal that unlocks the next level: goal_sets sets of goal_value reps
    # (seconds for a timed exercise). NULL: no goal, no level-up offer.
    goal_sets = Column(Integer, nullable=True)
    goal_value = Column(Integer, nullable=True)


# User Loader function (belongs with the Users model)
def load_user(user_id):
    stmt = select(Users).where(Users.user_id == int(user_id))
    return db.session.execute(stmt).scalar_one_or_none()