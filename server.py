import json
import os
import re
import secrets
from datetime import date, datetime, timedelta
from functools import wraps
from urllib.parse import urlparse
from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
    send_file
)
from flask_login import (
    LoginManager,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from flask_wtf import FlaskForm
from sqlalchemy import (
    MetaData,
    func,
    create_engine,
    desc,
    text,
)
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash
from wtforms import FloatField, IntegerField, PasswordField, StringField, SubmitField
from wtforms.validators import DataRequired, EqualTo, NumberRange, ValidationError

from models.db_setup import db
from translations.i18n import LANGUAGES, current_language, js_translations, plural_forms, translate as _, translate_plural as _n
from models.models import (BODY_MEASUREMENTS, FLEXABLE_MEASUREMENTS, REQUEST_RECEIPT_DAYS, SLEEP_HOURS_RANGE,
                           SLEEP_QUALITY_RANGE, WEIGH_TIMES, BodyMeasurement, BodyWeight, CreatineIntake, Exercise,
                           RequestReceipt, SleepLog, Users,
                           WorkoutPlan,
                           Mesocycles, load_user, utcnow)
from workout_management.workout_management import  WorkoutManagement, english_exercise_name, fold_text, localized_name_column
from workout_management.progressions import catalog_info as progression_catalog_info, ladders as progression_ladders
from workout_management.progressions import choices as level_choices
from workout_management.activities import activity_catalog

app = Flask(__name__, instance_relative_config=True)


def load_secret_key():
    """The session cookie is SIGNED with this key, so anyone who knows it can
    forge a cookie for any account - it must never sit in the repository.

    Order: an environment variable if one is set, otherwise a key file kept in
    instance/, which .gitignore already excludes. The file is generated on first
    run, so a fresh checkout or a fresh PythonAnywhere deploy just works and each
    environment ends up with its own key.
    """
    from_env = os.environ.get("WORKOUT_SECRET_KEY")
    if from_env:
        return from_env

    key_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "instance", "secret_key")
    if os.path.exists(key_path):
        with open(key_path, "r", encoding="utf-8") as handle:
            key = handle.read().strip()
            if key:
                return key

    key = secrets.token_urlsafe(48)
    os.makedirs(os.path.dirname(key_path), exist_ok=True)
    with open(key_path, "w", encoding="utf-8") as handle:
        handle.write(key)
    try:
        os.chmod(key_path, 0o600)          # no-op on Windows, matters on the server
    except OSError:
        pass
    return key


app.secret_key = load_secret_key()

# Login manager setup
login_manager = LoginManager()
login_manager.user_loader(load_user) 
login_manager.init_app(app)
login_manager.login_view = "login"

basedir = os.path.abspath(os.path.dirname(__file__))

app.config["SQLALCHEMY_DATABASE_URI"] = (
    f"sqlite:///{os.path.join(basedir, 'instance/workout.db')}"
)

# app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///workout.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=20)

# Create engine so I can work with dynamic tables
engine = create_engine(app.config["SQLALCHEMY_DATABASE_URI"])
metadata = MetaData()

db.init_app(app)

class RegistrationForm(FlaskForm):
    username = StringField("Username", validators=[DataRequired()])
    password = PasswordField(
        "Password",
        validators=[DataRequired(), EqualTo("confirm", message="Passwords must match")],
    )
    confirm = PasswordField("Confirm Password")
    age = IntegerField("Age", validators=[DataRequired(), NumberRange(min=0)])
    weight = FloatField("Weight", validators=[DataRequired(), NumberRange(min=0)])
    submit = SubmitField("Sign Up")
    email = StringField("Email", validators=[DataRequired()])

    # WTForms calls any validate_<field> method automatically, before
    # validate_on_submit() returns - so a taken name/email is rejected here,
    # as a normal form error, instead of reaching db.session.commit() and
    # blowing up with an IntegrityError from the users table's UNIQUE
    # constraint.
    def validate_username(self, field):
        if Users.query.filter_by(username=field.data).first():
            raise ValidationError("This username already exists.")

    def validate_email(self, field):
        if Users.query.filter_by(email=field.data).first():
            raise ValidationError("This email is already registered.")
class LoginForm(FlaskForm):
    username = StringField("Username", validators=[DataRequired()])
    password = PasswordField("Password", validators=[DataRequired()])
    submit = SubmitField("Sign In")

# --------------------------------------------------------------------------------------------------------------------------------------
db_operations = WorkoutManagement()

# We are ssigning methods to variables so no () at the end
current_user_id_db = db_operations.current_user_id_db
find_users_weeks = db_operations.find_users_weeks
exercises_for_jinja = db_operations.exercises_for_jinja
default_order = db_operations.default_order
overwrite_exercise = db_operations.overwrite_exercise
find_workout_name_from_user = db_operations.find_workout_name_from_user
add_exercise = db_operations.add_exercise
delete_exercise = db_operations.delete_exercise
reorder_exercises = db_operations.reorder_exercises
change_plan_level = db_operations.change_plan_level
load_mesocycle_templates = db_operations.load_mesocycle_templates
apply_mesocycle_template = db_operations.apply_mesocycle_template
mesocycles_for_copy = db_operations.mesocycles_for_copy
copy_mesocycle = db_operations.copy_mesocycle
mesocycles_for_management = db_operations.mesocycles_for_management
delete_mesocycles = db_operations.delete_mesocycles
current_mesocycle_name = db_operations.current_mesocycle_name
rename_current_mesocycle = db_operations.rename_current_mesocycle
add_session_to_db = db_operations.add_session_to_db
find_exercise_id_db = db_operations.find_exercise_id_db
find_exercise_name_db = db_operations.find_exercise_name_db
add_set_to_db = db_operations.add_set_to_db
last_used_unit_for_exercise = db_operations.last_used_unit_for_exercise
repeat_set = db_operations.repeat_set
jinja_sets_function = db_operations.jinja_sets_function
delete_set = db_operations.delete_set
exercise_preview = db_operations.exercise_preview
modify_set = db_operations.modify_set
sets_to_do = db_operations.sets_to_do
current_exercise_info = db_operations.current_exercise_info
show_tables_to_user = db_operations.show_tables_to_user
tables_informations = db_operations.tables_informations
workout_day_information = db_operations.workout_day_information
exercise_progress_data = db_operations.exercise_progress_data
progress_as_markdown = db_operations.progress_as_markdown
mesocycle_as_markdown = db_operations.mesocycle_as_markdown
update_progress_entry = db_operations.update_progress_entry
fix_entry_unit = db_operations.fix_entry_unit
delete_progress_entry = db_operations.delete_progress_entry
fetch_exercise_suggestions = db_operations.fetch_exercise_suggestions
get_today_intuitive_traing = db_operations.get_today_intuitive_traing
create_custom_workout_exercise = db_operations.create_custom_workout_exercise
add_intuitive_exercise = db_operations.add_intuitive_exercise
remove_custom_workout_exercise = db_operations.remove_custom_workout_exercise
check_c_session = db_operations.check_c_session
create_custom_workout_plan = db_operations.create_custom_workout_plan
load_custom_exercises_for_day = db_operations.load_custom_exercises_for_day
custom_session_exercises_overview = db_operations.custom_session_exercises_overview
reorder_custom_exercises = db_operations.reorder_custom_exercises
exercise_progress_chart_data = db_operations.exercise_progress_chart_data
data_for_graph= db_operations.data_for_graph
statistics_for_exercise = db_operations.statistics_for_exercise
is_bodyweight_exercise = db_operations.is_bodyweight_exercise
all_exercises_list = db_operations.all_exercises_list
exercises_ranked_by_use = db_operations.exercises_ranked_by_use
statistics_range_options = db_operations.statistics_range_options
statistics_range_label = db_operations.statistics_range_label
mesocycles_for_statistics = db_operations.mesocycles_for_statistics
exercises_for_mesocycle = db_operations.exercises_for_mesocycle
last_custom_day = db_operations.last_custom_day
workout_to_excel = db_operations.workout_to_excel
mesocycle_report_to_excel = db_operations.mesocycle_report_to_excel
last_mesocycle_by_default = db_operations.last_mesocycle_by_default
user_last_session_id = db_operations.user_last_session_id
suggest_training_focus = db_operations.suggest_training_focus
last_exercise_preview = db_operations.last_exercise_preview
arrow_buttons_next_exercise = db_operations.arrow_buttons_next_exercise
custom_session_dates = db_operations.custom_session_dates
last_trained_day = db_operations.last_trained_day
custom_session_progress = db_operations.custom_session_progress
progress_session_summary = db_operations.progress_session_summary

# Sentinel value for the "Custom Workouts" option in the /progress mesocycle
# dropdown - distinct from any real Mesocycles.name so a user's own mesocycle
# can never collide with it.
CUSTOM_WORKOUTS_OPTION = "__custom__"

# --------------------------------------------------------------------
@app.route("/register", methods=["GET", "POST"])
def register():
    form = RegistrationForm()
    if form.validate_on_submit():
        hashed_password = generate_password_hash(
            form.password.data, method="pbkdf2:sha256"
        )
        new_users = Users(
            username=form.username.data,
            password=hashed_password,
            age=form.age.data,
            email=form.email.data,
            weight=form.weight.data,
        )
        db.session.add(new_users)
        db.session.commit()
        flash("Registration successful! An admin needs to approve your account "
              "before you can log in.", "success")
        return redirect(url_for("login"))
    return render_template("register.html", form=form)

@app.route("/login", methods=["GET", "POST"])
def login():
    form = LoginForm()
    if form.validate_on_submit():
        user = Users.query.filter_by(username=form.username.data).first()
        if user and check_password_hash(user.password, form.password.data):
            if not user.is_approved:
                flash("Your account is waiting on admin approval - try again "
                      "later.", "warning")
                return render_template("login.html", form=form,
                                        next=request.args.get("next"))
            login_user(user)
            # User activity (admin): when the login form last let them in.
            user.last_login_at = user.last_seen_at = utcnow()
            db.session.commit()

            next_page = request.args.get("next") or request.form.get("next")

            # Fix: ignore invalid values
            if next_page and next_page != "None":
                return redirect(next_page)

            return redirect(url_for("profile"))

    return render_template("login.html", form=form, next=request.args.get("next"))

@app.route("/logout")
@login_required
def logout():
    logout_user()
    return redirect(url_for("index_page"))

@app.route("/home")
def home():
    return redirect(url_for("index_page"))

@app.route("/")
def index_page():
    NOW = datetime.now()
    YEAR = NOW.strftime("%Y")

    if current_user.is_authenticated:
        username = current_user.username
    else:
        username = None
    return render_template("index.html", user=username, year=YEAR)

# Workout Plan ---------------------------------------------------------
@app.route("/workout_plan")
@login_required
def workout_plan():
    return redirect(url_for("workout_plan_page"))

@app.route("/workout_plan_page", methods=["GET", "POST"])
@login_required
def workout_plan_page():
    NOW = datetime.now()
    YEAR = NOW.strftime("%Y")
    submitted_data = request.form.to_dict()
    current_user_id = current_user_id_db()
    # Load amount of mesocycles
    all_users_mesocycles_query = db.session.query(WorkoutPlan).filter(
        WorkoutPlan.user_id == current_user_id
    )
    dropdown_menu_info = None
    chosen_mesocycle = None
    table_population = None
    
    try:
        if all_users_mesocycles_query:
            dropdown_menu_info = show_tables_to_user(current_user_id)
            try:
                chosen_mesocycle = submitted_data.get("mesocycle")
                if chosen_mesocycle:
                    session["chosen_mesocycle"] = chosen_mesocycle
                else:
                    chosen_mesocycle = session.get("chosen_mesocycle")
            except KeyError as ke:
                chosen_mesocycle = None

            if chosen_mesocycle:
                table_population = tables_informations(chosen_mesocycle, dropdown_menu_info)
            else:
                table_population = {}
                       

    except TypeError:
        return render_template("table_layout.html", year=YEAR)
    
    if request.method == 'POST': # Check if a POST request was made
        if 'action' in request.form and request.form['action'] == 'export_excel':
            print("Export to Excel button was pressed!") # Debugging print
            excel_data_stream = workout_to_excel(table_population) 
            return send_file(
                excel_data_stream,  # This is the in-memory Excel file (BytesIO object)
                mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', # Tells the browser it's an Excel .xlsx file
                as_attachment=True, # Forces the browser to download the file instead of trying to display it
                download_name='workout_plan.xlsx' # Sets the default filename for the downloaded file
            )

        # What was actually lifted this mesocycle, as opposed to the plan above
        elif request.form.get('action') == 'mesocycle_report':
            report = mesocycle_report_to_excel(chosen_mesocycle, dropdown_menu_info)

            if report is None:
                flash(_("No sets logged in this mesocycle yet - nothing to report."), "warning")
                return redirect(url_for("workout_plan_page"))

            # All lower case, and no runs of underscores where the name had
            # spaces or punctuation: "Strenght & Regeneration" would otherwise
            # land as ..._Strenght___Regeneration.xlsx.
            safe_name = "".join(
                c if c.isalnum() or c in "-_" else "_"
                for c in str(chosen_mesocycle or "mesocycle").lower()
            )
            while "__" in safe_name:
                safe_name = safe_name.replace("__", "_")
            safe_name = safe_name.strip("_") or "mesocycle"
            return send_file(
                report,
                mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                as_attachment=True,
                download_name=f"mesocycle_report_{safe_name}.xlsx"
            )



    return render_template(
        "workout.html",
        year=YEAR,
        dropdown=dropdown_menu_info,
        chosen_mesocycle=chosen_mesocycle,
        table_population=table_population,
        plan_weights=db_operations.plan_weights(
            (name for exercises in (table_population or {}).values() for name in exercises),
            chosen_mesocycle, dropdown_menu_info,
        ),
        plan_chart=db_operations.PLAN_CHART,
        today=date.today(),
    )

# ----------------------------------------------------------------------
@app.route("/table_layout", methods=["GET", "POST"])
@login_required
def table_layout():
    NOW = datetime.now()
    YEAR = NOW.strftime("%Y")
    user_id = current_user_id_db()
    username = current_user.username

    if request.method == "POST":
        # The template picker: build the whole mesocycle and go straight to it.
        if request.form.get("action") == "use_template":
            created = apply_mesocycle_template(request.form.get("template_id"))
            if not created:
                flash(_("That template could not be loaded."), "warning")
                return redirect(url_for("table_layout"))

            flash(_('Created "{name}" - edit it below.', name=created), "success")
            return redirect(url_for("create_workout"))

        # Copy one of your own mesocycles - plan only, no logged training.
        if request.form.get("action") == "copy_mesocycle":
            created, renamed, error = copy_mesocycle(
                request.form.get("mesocycle_id"), request.form.get("copy_name")
            )
            if not created:
                flash(error, "warning")
                return redirect(url_for("table_layout"))

            # /workout_plan_page and /progress remember a mesocycle by NAME.
            # Point them at the new copy - it is the plan you train in now.
            session["chosen_mesocycle"] = created
            if renamed:
                flash(
                    _('Your older "{name}" is now called "{renamed}".',
                      name=created, renamed=", ".join(renamed)),
                    "info",
                )
            flash(_('Created "{name}" - edit it below.', name=created), "success")
            return redirect(url_for("create_workout"))

        meso_name = request.form.get("meso_name")
        meso_duration = request.form.get("mesocycle")
        # "Workouts Per Week" is no longer asked for. Four days is the default
        # for a from-scratch plan; the column still has to match the number of
        # WorkoutPlan rows created below, because find_users_weeks() limits by
        # it and create_workout() walks range() over the result.
        workouts_per_week = 4

        try:
            mesocycles_db = Mesocycles(
                name=meso_name,
                user_id=user_id,
                mesocycle_duration_weeks=meso_duration,
                workouts_per_week=workouts_per_week,
            )

            db.session.add(mesocycles_db)
            db.session.commit()

            # Find this mesocycle in db
            mesocycle_id = db.session.query(Mesocycles.mesocycle_id).filter(
                Mesocycles.user_id == user_id
            ).order_by(desc(Mesocycles.mesocycle_id)).first()

            if mesocycle_id:
                # Create rows in WorkoutPlan / workouts based on workout_per_week ... Workout name default to number of weeks
                # INSERT INTO workouts (user_id, workout_name) VALUES (CurrentUser.username, meso_name)
                for i in range(int(workouts_per_week)):
                    user = Users.query.filter_by(username=current_user.username).first()
                    user_id_db = user.user_id

                    # For OOP this have to go away into reausable function
                    table = WorkoutPlan(
                        workout_name=i,
                        user_id=user_id_db,
                        mesocycle_id=mesocycle_id[0]
                    )
                    db.session.add(table)
                db.session.commit()
            return redirect(url_for("create_workout"))
        except:
            db.session.rollback()
            return redirect(url_for("home"))
            
    return render_template(
        "table_layout.html", year=YEAR, templates=load_mesocycle_templates(),
        own_mesocycles=mesocycles_for_copy(),
    )

# ----------------------------------------------------------------------
# The only page that can destroy a plan. Tick, press Delete, confirm.
#
# A delete removes the mesocycle, its workout days and their exercises. Every
# session and every logged set stays in the database - /statistics still draws
# that training. See delete_mesocycles() for the full list.
@app.route("/mesocycle_management", methods=["GET", "POST"])
@login_required
def mesocycle_management():
    NOW = datetime.now()
    YEAR = NOW.strftime("%Y")

    if request.method == "POST" and request.form.get("action") == "delete":
        # getlist, not get: one name carries every ticked box.
        chosen = request.form.getlist("mesocycle_id")
        if not chosen:
            flash(_("Nothing was ticked, so nothing was deleted."), "warning")
            return redirect(url_for("mesocycle_management"))

        deleted = delete_mesocycles(chosen)

        if not deleted:
            flash(_("Nothing was deleted."), "warning")
        else:
            # /workout_plan_page and /progress remember a mesocycle by NAME in
            # the cookie session. Left pointing at a deleted one they render an
            # empty plan with no explanation.
            if session.get("chosen_mesocycle") in deleted:
                session.pop("chosen_mesocycle", None)
                session.pop("chosen_day", None)
                session.pop("training_day", None)

            names = ", ".join(f'"{name}"' for name in deleted)
            flash(_("Deleted {names}. Your logged training was kept.", names=names), "success")

        return redirect(url_for("mesocycle_management"))

    return render_template(
        "mesocycle_management.html",
        year=YEAR,
        mesocycles=mesocycles_for_management(),
    )

@app.route("/exercise_suggestions")
@login_required
def exercise_suggestions():
    """The exercise-name dropdowns (create_workout, intuitive_training), one
    page at a time - see static/js/exerciseSuggestions.js. Its own route, so
    a keystroke no longer rebuilds the whole plan the page routes load first."""
    search_term = (request.args.get("query") or "").strip()
    if not search_term:
        return jsonify({"items": [], "has_more": False})
    offset = max(request.args.get("offset", 0, type=int), 0)
    limit = min(max(request.args.get("limit", 10, type=int), 1), 50)
    # One more than asked for says whether there is a next page.
    items = fetch_exercise_suggestions(search_term, offset=offset, limit=limit + 1, labelled=True)
    return jsonify({"items": items[:limit], "has_more": len(items) > limit})


@app.route("/exercise_catalog")
@login_required
def exercise_catalog():
    """The whole exercise catalog for the "choose from the list" window on
    Create Workout, fetched the first time it opens: the English name (what
    the field sends), the name shown, and the muscle group."""
    groups = {
        "abs": _("Abs"), "back": _("Back"), "biceps": _("Biceps"), "chest": _("Chest"), "forearm": _("Forearm"),
        "glutes": _("Glutes"), "lower_legs": _("Lower legs"), "shoulders": _("Shoulders"),
        "triceps": _("Triceps"), "upper_legs": _("Upper legs"),
    }
    labels = exercise_labels()
    ladder = progression_catalog_info()
    rows = db.session.query(Exercise.exercise_name, Exercise.muscle_group).filter(Exercise.is_deleted.is_(False))
    # A level of a progression ladder carries its ladder ("ladder": {id,
    # ladder_label, index, levels, label, goal_sets, goal_value}); the window
    # shows the ladder as one row that opens to its levels.
    # ?popular=1 (Intuitive Training's window): "uses" says how much the user
    # (or, for a newcomer, the usual favourites) log each exercise, and the
    # list comes most used first, the rest alphabetical.
    uses = db_operations.exercise_popularity() if request.args.get("popular") else {}
    items = sorted(({"name": name, "label": labels.get(name, name), "group": group,
                     **({"uses": uses[name]} if name in uses else {}),
                     **({"ladder": ladder[name]} if name in ladder else {})} for name, group in rows),
                   key=lambda item: (-item.get("uses", 0), fold_text(item["label"])))
    return jsonify({
        "items": items,
        "groups": sorted(([key, groups.get(key, key.replace("_", " ").capitalize())]
                          for key in {item["group"] for item in items}), key=lambda pair: fold_text(pair[1])),
    })


# Here is created mesocycle workout
@app.route("/create_workout", methods=["GET", "POST"])
@login_required
def create_workout():
    weekly, workout_names, workouts_id = find_users_weeks()

    if weekly is None and workout_names is None and workouts_id is None:
        return redirect("/home")

    # Default order
    order, jinja_exercises = default_order(weekly)

    exercises_for_jinja(jinja_exercises, weekly, workouts_id)

    if request.method == "GET":
        # Reps / Sec button on the add row: is the exercise just picked a hold?
        timed_for = request.args.get("timed_for")
        if timed_for:
            return jsonify({"timed": timed_for in db_operations.timed_exercise_names()})

    elif request.method == "POST":
        # Process form submission and save the workout data
        submitted_data = request.form.to_dict()

        # Renaming the mesocycle is its own little form at the top of the page,
        # nothing to do with the plan below it. Handled first and returned from,
        # so a rename never runs the exercise save with an empty form.
        if submitted_data.get("action") == "rename_mesocycle":
            ok, old_name, message = rename_current_mesocycle(
                submitted_data.get("mesocycle_name")
            )
            if not ok:
                flash(message or _("That name could not be saved."), "warning")
            else:
                new_name = (submitted_data.get("mesocycle_name") or "").strip()[:100]
                if new_name != old_name:
                    # The cookie remembers a mesocycle by name, not by id.
                    if session.get("chosen_mesocycle") == old_name:
                        session["chosen_mesocycle"] = new_name
                    flash(_('Renamed to "{name}".', name=new_name), "success")
            return redirect(url_for("create_workout"))

        # Name of workout is default set 1-x and user can change it
        workout_names = find_workout_name_from_user(submitted_data, weekly, workout_names)

        # Save new exercise into database - return order number
        exercises_dict = add_exercise(submitted_data, order, weekly, jinja_exercises, workouts_id)

        # Call function to delete exercise from workout
        delete_exercise(submitted_data, workouts_id)

        # Apply the order the user dragged the rows into. Before
        # overwrite_exercise so the rest of the save sees final positions.
        reorder_exercises(submitted_data, weekly, workouts_id)

        # Call function to overwrite exercise
        overwrite_exercise(submitted_data, workouts_id)

        # Gym / Activity switch of each day.
        db_operations.set_day_kinds(submitted_data, weekly, workouts_id)

        # Use the PRG pattern: Redirect to prevent resubmission.
        #
        # "next" is set only by the unsaved-changes dialog, so that saving on
        # the way out lands you where you were going. Anything but a plain
        # same-site path is ignored: a leading "//" or "/\\" is read by
        # browsers as another origin, which would make this an open redirect.
        next_url = (submitted_data.get("next") or "").strip()
        if (
            next_url.startswith("/")
            and not next_url.startswith("//")
            and not next_url.startswith("/\\")
        ):
            return redirect(next_url)

        return redirect(url_for("create_workout"))

    return render_template(
        "create_workout.html",
        week=weekly,
        w_names=workout_names,
        exe_order=order,
        user_exe=jinja_exercises,
        mesocycle_name=current_mesocycle_name(),
        day_kinds=db_operations.day_kinds(workouts_id),
    )

# Training session ---------------------------------------------------------
@app.route("/training_session_redirect", methods=["GET"])
def training_session_redirect():
    return redirect(url_for("training_session"))

def _claim_request(request_id):
    """True the first time this user sends `request_id` (static/js/liveForm.js
    makes one per tap and sends it again, unchanged, when the signal drops),
    False when it was done already - the set is in, log nothing again. No id
    (an old page still open): True, as before. The receipt is committed
    BEFORE the set is logged, so a second copy arriving while the first is
    still being worked on cannot log it twice either."""
    request_id = (request_id or "").strip()[:64]
    if not request_id:
        return True
    user_id = current_user.user_id
    db.session.add(RequestReceipt(user_id=user_id, request_id=request_id))
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return False
    (db.session.query(RequestReceipt)
     .filter(RequestReceipt.user_id == user_id,
             RequestReceipt.created_at < utcnow() - timedelta(days=REQUEST_RECEIPT_DAYS))
     .delete(synchronize_session=False))
    db.session.commit()
    return True


def _back_to_training_session(response):
    """The response is the usual Post/Redirect/Get back to this page."""
    return (response is not None and getattr(response, "status_code", None) in (301, 302, 303)
            and urlparse(response.location).path == url_for("training_session"))


@app.route("/training_session", methods=["GET", "POST"])
@login_required
def training_session():
    """GET: the page. POST: a button (Confirm, Repeat, the arrows...), then
    back to the page. From the page's own background send (liveForm.js,
    X-Requested-With: fetch) the page comes straight in the answer, not
    after a redirect - one trip to the server instead of two, which on a
    phone in the gym is most of the wait."""
    if request.method != "POST":
        return _training_session_page("GET")
    # A set the queue sends from another page, or ahead of the one the page
    # waits for (static/js/outbox.js): nothing to show it on - no page.
    background = request.headers.get("X-WD-Background") == "1"
    response = None
    if _claim_request(request.form.get("wd_request_id")):
        response = _training_session_page("POST")
        if not _back_to_training_session(response):
            return response
    if background:
        return "", 204
    if request.headers.get("X-Requested-With") == "fetch":
        return _training_session_page("GET")
    return response or redirect(url_for("training_session"))


def _training_session_page(method):
    NOW = datetime.now()
    DATE = NOW.strftime("%d%m%Y")
    YEAR = NOW.strftime("%Y")

    # Function to acces workout day / data from database
    weekly, workout_names, workout_id = find_users_weeks()

    # If user did not 'create training and wants to do workouts... not on my watch
    if weekly is None:
        return redirect(url_for("home"))

    # NOTE: Order will be used later for strict oder of exercises during session and option to change it
    order, jinja_exercises = default_order(weekly)
    
    exercises_for_jinja(jinja_exercises, weekly, workout_id)

    workouts_id_name = {}
    # Make dick like this: 1: "Upper Body"
    for i in range(weekly):
        workouts_id_name[i] = workout_names[i]

    chosen_day = session.get("chosen_day")
    # /progress keeps its "Custom Workouts" choice in the same session key
    # (CUSTOM_WORKOUTS_OPTION, not a day of any plan): not a day here - the
    # day is picked again below, as when none was chosen.
    if chosen_day == CUSTOM_WORKOUTS_OPTION:
        session.pop("chosen_day", None)
        chosen_day = None
    chosen_exercise = session.get("chosen_exercise")

    load_workout_day = request.args.get("training_day")

    # The browser session dies fairly often on a phone. When it does, re-pick
    # the day and exercise from the database rather than showing empty
    # dropdowns: today's workout if one is already in progress, otherwise the
    # next day in the rotation. Skipped when the user is actively changing the
    # dropdown this request, so an explicit blank choice is not fought.
    if not chosen_day and load_workout_day is None:
        suggested_day, suggested_exercise = suggest_training_focus()

        if suggested_day:
            chosen_day = suggested_day
            session["chosen_day"] = suggested_day

            if suggested_exercise and not chosen_exercise:
                chosen_exercise = suggested_exercise
                session["chosen_exercise"] = suggested_exercise

    # Create list of exercises -> for jinja purposes
    workout_key = next((k for k, v in workouts_id_name.items() if v == chosen_day), 0)

    exercises_from_user: dict = jinja_exercises[workout_key]
    exercises_in_workout: list = [x["exercise"] for x in exercises_from_user]

    # A day with no exercise picked invites typing sets that are saved nowhere
    # (e.g. right after switching the day), so open on its first exercise.
    # Skipped when the user explicitly blanked the exercise dropdown this request.
    if (chosen_day and not chosen_exercise and exercises_in_workout
            and request.args.get("chosen_exercise") != ""):
        chosen_exercise = exercises_in_workout[0]
        session["chosen_exercise"] = chosen_exercise

    if method == "GET":

        # If the user made a selection, update `chosen_day` and store in session
        if load_workout_day is not None:
            # Clear if the selection is blank (like a placeholder)
            if load_workout_day == "":
                session.pop("chosen_day", None)  # Remove chosen day from session
                chosen_day = None
            else:
                session["chosen_day"] = load_workout_day
                chosen_day = load_workout_day  # Update variable with the new choice
                # If day is changed, pop session
                session.pop("chosen_exercise", None)
                return redirect(url_for("training_session"))

        load_chosen_exercise = request.args.get("chosen_exercise")

        if load_chosen_exercise is not None:
            if load_chosen_exercise == "":
                session.pop("chosen_exercise", None)
                load_chosen_exercise = None
            else:
                session["chosen_exercise"] = load_chosen_exercise
                chosen_exercise = load_chosen_exercise

    elif method == "POST":
        # The exercise and day the set was typed for, sent with it
        # (set_exercise / set_day in the form). A set can reach the server
        # after the user has moved on to the next exercise (static/js/outbox.js
        # sends it in the background), when the session already points
        # elsewhere. Only an exercise of that day of the plan counts;
        # otherwise the session's choice, as before.
        set_key, set_day, set_exercise = workout_key, chosen_day, chosen_exercise
        form_day, form_exercise = request.form.get("set_day"), request.form.get("set_exercise")
        form_key = next((k for k, v in workouts_id_name.items() if v == form_day), None)
        if form_key is not None and form_exercise in [x["exercise"] for x in jinja_exercises[form_key]]:
            set_key, set_day, set_exercise = form_key, form_day, form_exercise
        if 'delete_set_button' in request.form:
            # Swiped left and confirmed (partials/_set_swipe_delete.html):
            # that one set goes, nothing typed is logged or saved.
            delete_set(request.form)
        elif 'confirm_button' in request.form:
            add_session_to_db(set_key, workout_id)
            submitted_data = request.form.to_dict()
            add_set_to_db(submitted_data, set_exercise, set_day)
            # Get access to sets / exercises user want to change
            modify_set(submitted_data)
        elif 'previous_day' in request.form:
            # arrow_buttons_next_exercise
            # Sore exercise in session
            # The button's value is the exercise it leads to, along the order
            # the page showed (SSet / Combo groups one under the other, which
            # only the browser knows); the plan's order is the fallback.
            previous_exercise = (
                request.form.get("previous_day") if request.form.get("previous_day") in exercises_in_workout
                else arrow_buttons_next_exercise("previous_day", chosen_exercise, chosen_day))
            if previous_exercise:
                session["chosen_exercise"] = previous_exercise
                return redirect(url_for("training_session"))
        elif 'next_day' in request.form:
            # arrow_buttons_next_exercise
            next_exercise = (
                request.form.get("next_day") if request.form.get("next_day") in exercises_in_workout
                else arrow_buttons_next_exercise("next_day", chosen_exercise, chosen_day))
            if next_exercise:
                session["chosen_exercise"] = next_exercise
                return redirect(url_for("training_session"))
        elif 'repeat_button' in request.form:
            # If repeat button was clicked, last set will me "repeated".
            # Nothing to copy (no set today, none on this day before): the
            # page after the redirect opens a popup with this exercise's last
            # sets from anywhere, or says to type the set in by hand.
            if repeat_set(set_exercise, workout_id, set_day) is None and set_exercise:
                session["repeat_nothing"] = set_exercise
        elif 'change_level' in request.form:
            # The level icons beside the exercise's name: the easier / harder
            # level of its ladder goes into the plan row - only before the
            # first set of it today (change_plan_level() checks).
            new_exercise = change_plan_level(
                exercises_from_user, chosen_exercise, request.form.get("change_level"),
                jinja_sets_function(chosen_day, chosen_exercise))
            if new_exercise:
                session["chosen_exercise"] = new_exercise
        elif 'save_order' in request.form:
            # Reorder mode under the plan table: order_<day> is the day's
            # workout_exercise_ids in their new order. Saved to the plan
            # itself, same as a drag on Create Workout - reorder_exercises()
            # checks every id belongs to that day before it moves anything.
            reorder_exercises(request.form.to_dict(), weekly, workout_id)

        # Post/Redirect/Get: every POST ends on a plain GET of this page, so
        # reloading it (or the phone bringing the tab back) shows the sets
        # again instead of sending Confirm / Repeat a second time - which used
        # to log the same set twice. Only the buttons log anything.
        return redirect(url_for("training_session"))

    sets_for_jinja = jinja_sets_function(chosen_day, chosen_exercise)

    # The levels of the exercise's ladder for the level picker beside
    # History - offered until the first set of it is logged today.
    levels = None
    if chosen_exercise in exercises_in_workout and not sets_for_jinja:
        levels = level_choices(chosen_exercise, exercises_in_workout)

    # Reset placeholders to zero after the first set is saved
    if sets_for_jinja:
        exercise_placeholders = {'weight': 0, 'reps': 0, 'rpe': 0, 'notes': '...', 'band_kg': 0}
    else:
        exercise_placeholders = current_exercise_info(chosen_exercise, chosen_day)

    # The next set to aim for (the plan's rep range, +1 rep or +2.5 kg): it
    # becomes the Kg / Reps placeholders, and Confirm with them empty logs
    # it - see add_set_to_db. RPE is estimated from the set it builds on
    # (_predict_rpe) when that one had an RPE.
    recommendation = db_operations.recommend_next_set(chosen_exercise, chosen_day)
    if recommendation:
        previous = exercise_placeholders
        exercise_placeholders = {
            'weight': f"{recommendation['weight']:g}", 'reps': recommendation['reps'], 'rpe': '',
            'notes': (getattr(previous, 'notes', None) if previous is not None and not isinstance(previous, dict) else None) or '...',
            'band_kg': 0,
        }

    preview = exercise_preview(workout_id, workout_key, chosen_exercise, workout_key, workout_id)
    sets_to_do_jinja = sets_to_do(chosen_exercise, chosen_day)

    # Data for preview
    last_exercise = last_exercise_preview(chosen_exercise, workout_id, chosen_day)

    # Repeat found nothing to copy (see the POST above): its popup, once.
    repeat_nothing = session.pop("repeat_nothing", None)
    repeat_history = (db_operations.recent_entries(chosen_exercise)
                      if repeat_nothing and repeat_nothing == chosen_exercise else None)

    # Kg/Lbs/Other toggle above the weight column - defaults to whatever unit
    # this exercise was last logged in.
    default_unit = last_used_unit_for_exercise(chosen_exercise)

    return render_template(
        "training_session.html",
        today=DATE,
        year=YEAR,
        w_names=workouts_id_name,
        weeks=weekly,
        chosen_day=chosen_day,
        exercises_to_display=exercises_in_workout,
        chosen_exercise=chosen_exercise,
        levels=levels,
        sets_for_jinja=sets_for_jinja,
        set_gaps=db_operations.set_gaps(sets_for_jinja) if current_user.show_set_gaps else {},
        preview=preview,
        placeholders=exercise_placeholders,
        last_exercise =last_exercise,
        repeat_history=repeat_history,
        recommendation=recommendation,
        hint=db_operations.exercise_hint(chosen_exercise),
        default_unit=default_unit,
        # the day's index, for the reorder mode's order_<day> field
        order_day=workout_key,
        **_activity_context(workout_id, workout_key, chosen_day),
    )


def _activity_context(workouts_id, day_key, chosen_day):
    """Training Session's activities: whether the chosen day is an activity
    day (the sport is picked there, not the exercises), what was logged on
    it today, and the catalog for the activity form - the activities used
    lately first."""
    kinds = db_operations.day_kinds(workouts_id)
    workout = workouts_id[day_key] if chosen_day and day_key < len(workouts_id) else None
    recent = db_operations.recent_activity_keys()
    catalog = activity_catalog(_)
    catalog.sort(key=lambda a: recent.index(a["key"]) if a["key"] in recent else len(recent))
    return {
        "activity_day": bool(workout) and kinds[day_key] == "activity",
        "today_activities": db_operations.today_activities(workout, current_language() != "en") if workout else [],
        "activity_catalog_data": catalog,
        "activity_recent": recent[:3],
    }


@app.route("/activity/log", methods=["POST"])
@login_required
def log_activity():
    """Training Session's activity form - onto today's session of the day it
    was sent from (form field "day", the plan day's name)."""
    weekly, names, workouts_id = find_users_weeks()
    if weekly is None:
        return redirect(url_for("home"))
    day = request.form.get("day")
    key = next((i for i, name in enumerate(names) if name == day), None)
    ok, message = db_operations.log_activity(key, workouts_id, request.form)
    flash(message, "success" if ok else "warning")
    return redirect(url_for("training_session"))


@app.route("/activity/delete", methods=["POST"])
@login_required
def delete_activity():
    try:
        entry_id = int(request.form.get("activity_id") or 0)
    except ValueError:
        entry_id = 0
    if db_operations.delete_activity(entry_id):
        flash(_("Activity deleted."), "success")
    return redirect(url_for("training_session"))

# --------------------------------------------------------------------------
@app.route("/execute_workout_plan_exercises")
@login_required
def execute_workout_plan_exercises():
    return render_template("<h1>Just test if process will pass<h1>")
# --------------------------------------------------------------------------
#  Database download for backups: GET /api/backup/db
#
#  For tools/download_db.py, so the live database can be pulled without the
#  PythonAnywhere Files page. There is no login here; a script cannot easily
#  fill in the login form. Instead the request must carry a token:
#      Authorization: Bearer <token>
#  The token comes from the WORKOUT_BACKUP_TOKEN environment variable or the
#  file instance/backup_token (instance/ is gitignored); make one with
#  `python tools/download_db.py --new-token`. With no token set up, the
#  route does not exist. A wrong token also gets a 404, so the route is never
#  advertised. The file holds every user's data, password hashes included,
#  so the token is a full-access secret.
# --------------------------------------------------------------------------

BACKUP_TOKEN_PATH = os.path.join(basedir, "instance", "backup_token")
BACKUP_TOKEN_MIN_LENGTH = 32


def load_backup_token():
    token = os.environ.get("WORKOUT_BACKUP_TOKEN", "").strip()
    if not token and os.path.exists(BACKUP_TOKEN_PATH):
        with open(BACKUP_TOKEN_PATH, "r", encoding="utf-8") as handle:
            token = handle.read().strip()
    # A short token is treated as no token rather than as a weak one.
    return token if len(token) >= BACKUP_TOKEN_MIN_LENGTH else None


@app.route("/api/backup/db")
def download_database():
    import sqlite3
    import tempfile

    expected = load_backup_token()
    header = request.headers.get("Authorization", "")
    given = header[len("Bearer "):].strip() if header.startswith("Bearer ") else ""
    if not expected or not secrets.compare_digest(given.encode(), expected.encode()):
        abort(404)

    # Copy through SQLite's backup API, not the raw file. The app may be
    # writing at this moment, and the copy is still a consistent snapshot.
    source_path = os.path.join(basedir, "instance", "workout.db")
    handle, snapshot_path = tempfile.mkstemp(suffix=".db")
    os.close(handle)
    source = sqlite3.connect(source_path)
    target = sqlite3.connect(snapshot_path)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()

    with open(snapshot_path, "rb") as snapshot:
        data = snapshot.read()
    os.remove(snapshot_path)

    from io import BytesIO
    response = send_file(BytesIO(data), mimetype="application/vnd.sqlite3", as_attachment=True,
                         download_name=f"workout-{datetime.now():%Y%m%d-%H%M%S}.db")
    response.headers["Cache-Control"] = "no-store"
    return response


# --------------------------------------------------------------------------
# --------------------------------------------------------------------------
#  Admin: signing in as another user
#
#  The whole feature rests on two rules:
#    1. Whether you are an admin is read from the DATABASE on every request,
#       never from anything the browser sent.
#    2. Who you really are while impersonating lives in session["impersonator_id"],
#       inside the signed session cookie - which is why the signing key must
#       stay out of the repository (see load_secret_key above).
# --------------------------------------------------------------------------

IMPERSONATOR_KEY = "impersonator_id"


def admin_required(view):
    """404 rather than 403 for non-admins - no reason to advertise the route."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not current_user.is_authenticated or not current_user.is_admin:
            abort(404)
        return view(*args, **kwargs)

    return wrapper


# User activity (admin): last_seen_at is written at most this often - a write
# per page would be a write per tap during a workout.
SEEN_EVERY = timedelta(minutes=5)


@app.before_request
def remember_last_seen():
    """users.last_seen_at for the admin's User activity page. Not while an
    admin is signed in as somebody - that visit is the admin's, not theirs."""
    if request.endpoint in (None, "static") or not current_user.is_authenticated:
        return
    if session.get(IMPERSONATOR_KEY):
        return
    now = utcnow()
    seen = current_user.last_seen_at
    if seen is None or now - seen > SEEN_EVERY:
        current_user.last_seen_at = now
        db.session.commit()


@app.context_processor
def inject_pending_registrations():
    """How many sign-ups wait for approval - for the admin's notice on every
    page (partials/_impersonation_banner.html) and the Menu button. 0 for
    everybody else, and while an admin is signed in as somebody."""
    count = 0
    if (current_user.is_authenticated and current_user.is_admin
            and not session.get(IMPERSONATOR_KEY)):
        count = (db.session.query(func.count(Users.user_id))
                 .filter(Users.is_approved.is_(False)).scalar()) or 0
    return {"pending_registrations": count}


@app.context_processor
def inject_active_workout():
    """active_workout() for partials/_return_to_workout.html - a function, so
    the query only runs on the pages that show the button."""
    return {"active_workout": db_operations.active_workout}


@app.context_processor
def inject_impersonation():
    """Every template can ask whether this session is impersonating, and who
    the real admin is, so the banner can render on any page."""
    impersonator = None
    impersonator_id = session.get(IMPERSONATOR_KEY)
    if impersonator_id:
        impersonator = db.session.get(Users, impersonator_id)
    return {"impersonator": impersonator}


@app.context_processor
def inject_timed_exercises():
    """is_timed("Plank") in any template: True for holds, whose sets are logged
    in seconds instead of reps. The name set is read once per request."""
    def is_timed(exercise_name):
        if not hasattr(g, "timed_exercise_names"):
            g.timed_exercise_names = db_operations.timed_exercise_names()
        return exercise_name in g.timed_exercise_names

    return {"is_timed": is_timed}


@app.context_processor
def inject_band_modes():
    """band_mode("Push-Up") in any template: "assist" (the band helps),
    "resist" (it makes the set harder) or None (no bands on this exercise)."""
    def band_mode(exercise_name):
        if not hasattr(g, "band_modes"):
            g.band_modes = db_operations.band_modes()
        return g.band_modes.get(exercise_name)

    return {"band_mode": band_mode}


EXERCISE_ICON_DIR = os.path.join(basedir, "static", "icons", "exercises")


def _load_exercise_icons():
    """{file name: label} of the icon library, in picker order (hand-drawn
    first). icons.json comes from tools/make_exercise_icons.py; an icon file without
    an entry there still counts, labelled by its file name."""
    files = sorted(
        name[:-4] for name in (os.listdir(EXERCISE_ICON_DIR) if os.path.isdir(EXERCISE_ICON_DIR) else [])
        if name.endswith(".svg")
    )
    try:
        with open(os.path.join(EXERCISE_ICON_DIR, "icons.json"), encoding="utf-8") as handle:
            labels = json.load(handle)
    except (OSError, ValueError):
        labels = {}
    ordered = {name: labels[name] for name in labels if name in files}
    for name in files:
        ordered.setdefault(name, name.replace("-", " ").title())
    return ordered


# Read once: the icons only change with a deploy, which restarts the app.
EXERCISE_ICON_LABELS = _load_exercise_icons()
EXERCISE_ICONS = list(EXERCISE_ICON_LABELS)
_EXERCISE_ICON_SET = set(EXERCISE_ICONS)
# The icons that also come moving (icons/exercises/anim, see ANIMATED in
# tools/make_exercise_icons.py) - the exercise dropdown plays the ones in view, the
# training session table when the user switches it on in Customization.
_EXERCISE_ICON_ANIM_DIR = os.path.join(EXERCISE_ICON_DIR, "anim")
EXERCISE_ICONS_ANIMATED = sorted(
    name[:-4] for name in (os.listdir(_EXERCISE_ICON_ANIM_DIR) if os.path.isdir(_EXERCISE_ICON_ANIM_DIR) else [])
    if name.endswith(".svg") and name[:-4] in _EXERCISE_ICON_SET
)
_EXERCISE_ICON_ANIMATED_SET = set(EXERCISE_ICONS_ANIMATED)


def exercise_icon_slug(exercise_name):
    """"Dumbbell Bench Press" -> "dumbbell-bench-press", the icon's file name.
    exerciseIconUrl() in create_workout.html does the same in the browser -
    keep them in step."""
    return "-".join(re.findall(r"[a-z0-9]+", (exercise_name or "").lower()))


def exercise_icon_choices():
    """{exercise name: icon} for the exercises given a drawing by hand
    (exercises.icon) - a few dozen rows, read once per request."""
    if not hasattr(g, "exercise_icon_choices"):
        g.exercise_icon_choices = {
            name: icon
            for name, icon in db.session.query(Exercise.exercise_name, Exercise.icon)
            .filter(Exercise.icon.isnot(None))
            if icon in _EXERCISE_ICON_SET
        }
    return g.exercise_icon_choices


def exercise_labels():
    """{English name: the name shown} for the exercises translated into the
    user's language, when they read them translated - else {}. Read once per
    request."""
    if not hasattr(g, "exercise_labels"):
        column = localized_name_column() if current_user.is_authenticated else None
        g.exercise_labels = {} if column is None else dict(
            db.session.query(Exercise.exercise_name, column).filter(column.isnot(None)))
    return g.exercise_labels


def exercise_label(exercise_name):
    """The name to show for an exercise: its translation, or the English one."""
    return exercise_labels().get(exercise_name, exercise_name)


@app.context_processor
def inject_exercise_labels():
    return {"exercise_label": exercise_label, "exercise_labels": exercise_labels,
            "exercise_ladders_for_page": exercise_ladders_for_page,
            "superset_partners": db_operations.superset_partners}


def exercise_ladders_for_page():
    """The progression ladders for a page's script: {"of": {exercise: [ladder
    id, index]}, "ladders": {id: {"label", "timed", "levels": [{"name",
    "label" (the exercise's shown name), "level_label", "goal_sets",
    "goal_value"}]}}}."""
    out = {"of": {}, "ladders": {}}
    for ladder in progression_ladders().values():
        out["ladders"][ladder["id"]] = {
            "label": ladder["label"], "timed": ladder["timed"],
            "levels": [{"name": lv["exercise"], "label": exercise_label(lv["exercise"]),
                        "level_label": lv["label"], "goal_sets": lv["goal_sets"],
                        "goal_value": lv["goal_value"]} for lv in ladder["levels"]],
        }
        for i, lv in enumerate(ladder["levels"]):
            out["of"][lv["exercise"]] = [ladder["id"], i]
    return out


def _exercise_icon_slug_for(exercise_name):
    slug = exercise_icon_choices().get(exercise_name) or exercise_icon_slug(exercise_name)
    return slug if slug in _EXERCISE_ICON_SET else None


def exercise_icon(exercise_name):
    """The exercise's drawing (URL), or None when it has none yet."""
    slug = _exercise_icon_slug_for(exercise_name)
    return slug and url_for("static", filename=f"icons/exercises/{slug}.svg")


def exercise_icon_moving(exercise_name):
    """The same drawing playing its rep, or None when it has no moving one."""
    slug = _exercise_icon_slug_for(exercise_name)
    if slug not in _EXERCISE_ICON_ANIMATED_SET:
        return None
    return url_for("static", filename=f"icons/exercises/anim/{slug}.svg")


@app.context_processor
def inject_exercise_icons():
    """exercise_icon("Pull-Up") -> the icon's URL, or None for an exercise that
    has no drawing yet: the one picked on /admin/exercises, else the drawing
    named after the exercise. The others are the same data for page scripts."""
    return {
        "exercise_icon": exercise_icon,
        "exercise_icon_moving": exercise_icon_moving,
        "exercise_icon_slugs": EXERCISE_ICONS,
        "exercise_icon_animated_slugs": EXERCISE_ICONS_ANIMATED,
        "exercise_icon_choices": exercise_icon_choices,
    }


@app.context_processor
def inject_stopwatch():
    """stopwatch_state(exercise, colored) for partials/_stopwatch.html."""
    return {"stopwatch_state": db_operations.stopwatch_state}


@app.route("/admin/impersonate", methods=["POST"])
@login_required
@admin_required
def impersonate():
    if session.get(IMPERSONATOR_KEY):
        abort(400)                                  # already impersonating, no nesting

    try:
        target_id = int(request.form.get("user_id", ""))
    except (TypeError, ValueError):
        abort(400)

    target = db.session.get(Users, target_id)
    if target is None:
        abort(404)
    if target.user_id == current_user.user_id:
        abort(400)
    if target.is_admin:
        abort(403)                                  # admins are never a target

    admin_id = current_user.user_id

    # The session carries chosen_day / chosen_exercise / chosen_mesocycle, and
    # those decide where a confirmed set gets written. Carrying them into
    # someone else's account would log sets into the wrong diary, so the whole
    # session goes. Clear first, log in second, stamp the key last.
    logout_user()
    session.clear()
    login_user(target)
    session[IMPERSONATOR_KEY] = admin_id

    flash(_("You are now signed in as {name}.", name=target.username), "info")
    return redirect(url_for("profile"))


@app.route("/admin/stop-impersonating", methods=["POST"])
@login_required
def stop_impersonating():
    admin_id = session.get(IMPERSONATOR_KEY)
    if not admin_id:
        abort(404)

    admin = db.session.get(Users, admin_id)
    # Re-check the role against the database. Even if this key were somehow
    # planted, it would have to name a real admin to get anywhere.
    if admin is None or not admin.is_admin:
        logout_user()
        session.clear()
        abort(403)

    logout_user()
    session.clear()
    login_user(admin)

    flash(_("Back on your own account."), "success")
    return redirect(url_for("profile"))


@app.route("/admin/approve_user", methods=["POST"])
@login_required
@admin_required
def approve_user():
    try:
        target_id = int(request.form.get("user_id", ""))
    except (TypeError, ValueError):
        abort(400)

    target = db.session.get(Users, target_id)
    if target is None:
        abort(404)

    target.is_approved = True
    db.session.commit()

    flash(_("{name} can now log in.", name=target.username), "success")
    return redirect(url_for("user_management"))


@app.route("/admin/decline_user", methods=["POST"])
@login_required
@admin_required
def decline_user():
    """Reject a pending registration by deleting the account outright - it
    never logged in (is_approved gates that), so there is no training data
    of theirs to lose."""
    try:
        target_id = int(request.form.get("user_id", ""))
    except (TypeError, ValueError):
        abort(400)

    target = db.session.get(Users, target_id)
    if target is None:
        abort(404)
    # Only ever a still-pending signup - never a live account, admin or not.
    if target.is_approved:
        abort(400)

    username = target.username
    db.session.delete(target)
    db.session.commit()

    flash(_("Declined and removed {name}.", name=username), "success")
    return redirect(url_for("user_management"))


# --------------------------------------------------------------------------
# User management (admin): pending registrations, User activity and signing
# in as somebody - all in one place, opened from the Menu.
@app.route("/admin/users")
@login_required
@admin_required
def user_management():
    users_to_impersonate = (
        db.session.query(Users)
        .filter(Users.user_id != current_user.user_id)
        .filter(Users.role != "admin")              # never another admin
        .filter(Users.is_approved.is_(True))
        .order_by(Users.username)
        .all()
    )
    pending_users = (
        db.session.query(Users)
        .filter(Users.is_approved.is_(False))
        .order_by(Users.username)
        .all()
    )
    return render_template(
        "user_management.html",
        users_to_impersonate=users_to_impersonate,
        pending_users=pending_users,
        # The notice's "Open" lands here with the registrations already open.
        open_pending=request.args.get("open") == "pending" and bool(pending_users),
    )


def time_ago(moment):
    """'5 minutes ago', '2 days ago' - for times stored in UTC."""
    if moment is None:
        return _("never")
    minutes = int((utcnow() - moment).total_seconds() // 60)
    if minutes < 1:
        return _("just now")
    if minutes < 60:
        return _n(minutes, "{count} minute ago", "{count} minutes ago")
    hours = minutes // 60
    if hours < 24:
        return _n(hours, "{count} hour ago", "{count} hours ago")
    return _n(hours // 24, "{count} day ago", "{count} days ago")


def _as_datetime(value):
    """A timestamp read with raw SQL comes back as text in SQLite."""
    if value is None or isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except ValueError:
        return None


def user_activity_rows():
    """Every approved user: when they last came and trained, how often lately,
    how much in all - most recently active first. A set counts by its
    logged_at, or its session's date where an old set has none."""
    now = utcnow()
    params = {
        "week": (now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S"),
        "month": (now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S"),
    }
    sets_of = """from exercise_entries e join sessions s on s.session_id = e.session_id
                 where s.user_id = u.user_id"""
    when = "coalesce(e.logged_at, s.session_date)"
    rows = db.session.execute(text(f"""
        select u.user_id, u.username, u.role, u.last_login_at, u.last_seen_at,
               (select max({when}) {sets_of}) as last_workout,
               (select count(distinct s.session_id) {sets_of} and {when} >= :week) as week,
               (select count(distinct s.session_id) {sets_of} and {when} >= :month) as month,
               (select count(*) {sets_of}) as sets,
               (select m.name from mesocycles m where m.user_id = u.user_id
                order by m.mesocycle_id desc limit 1) as mesocycle
        from users u
        where u.is_approved = 1
    """), params).mappings().all()

    users = []
    for row in rows:
        seen = _as_datetime(row["last_seen_at"])
        workout = _as_datetime(row["last_workout"])
        latest = max([t for t in (seen, workout) if t is not None], default=None)
        users.append({
            "id": row["user_id"],
            "name": row["username"],
            "is_admin": row["role"] == "admin",
            "seen": time_ago(seen),
            "login": time_ago(_as_datetime(row["last_login_at"])),
            "workout": time_ago(workout),
            "week": row["week"] or 0,
            "month": row["month"] or 0,
            "sets": row["sets"] or 0,
            "mesocycle": row["mesocycle"],
            # Green dot: here in the last week.
            "active": latest is not None and now - latest <= timedelta(days=7),
            "latest": latest,
        })
    users.sort(key=lambda u: (u["latest"] is None, -(u["latest"].timestamp() if u["latest"] else 0)))
    return users


@app.route("/admin/users/activity")
@login_required
@admin_required
def user_activity():
    """Each user's card; tapped, a pop-up with their latest workout, set by
    set against the same plan day before (last_session_review). All read
    here, so a card opens at once."""
    users = user_activity_rows()
    for user in users:
        review = db_operations.last_session_review(user["id"])
        if review:
            for row in review["rows"]:
                row["label"] = exercise_label(row["exercise"])
        user["review"] = review
    return render_template("user_activity.html", users=users)


def catalog_muscle_groups():
    """The muscle groups already in the exercise catalog - the only ones a new
    exercise may go under, so the searches and statistics keep grouping."""
    rows = db.session.query(Exercise.muscle_group).distinct().order_by(Exercise.muscle_group)
    return [row[0] for row in rows]


def _catalog_name_taken(name, except_id=None):
    """The catalog's spelling of `name` if another exercise already has it.
    exercise_name is UNIQUE, but only case-sensitively - "pull-up" next to
    "Pull-Up" would be two entries in every search. Deleted ones count too:
    they still hold the name, and Edit can bring them back."""
    query = db.session.query(Exercise.exercise_name).filter(
        func.lower(Exercise.exercise_name) == name.lower()
    )
    if except_id is not None:
        query = query.filter(Exercise.exercise_id != except_id)
    row = query.first()
    return row[0] if row else None


@app.route("/admin/exercises", methods=["GET", "POST"])
@login_required
@admin_required
def manage_exercises():
    """The exercise catalog everyone's search reads: add, delete (a flag - the
    row stays, so logged sets keep their name), and edit / restore.

    The page checks duplicates and asks for confirmation in the browser; the
    checks below repeat what matters, since a form can be sent without it."""
    if request.method == "POST":
        action = request.form.get("action")
        name = " ".join((request.form.get("exercise_name") or "").split())[:100]
        muscle_group = request.form.get("muscle_group")
        icon = request.form.get("icon") or None
        if icon is not None and icon not in _EXERCISE_ICON_SET:
            icon = None

        exercise = None
        if action in ("delete", "edit"):
            try:
                exercise = db.session.get(Exercise, int(request.form.get("exercise_id", "")))
            except (TypeError, ValueError):
                exercise = None
            if exercise is None:
                flash(_("That exercise was not found."), "warning")
                return redirect(url_for("manage_exercises"))

        if action == "delete":
            exercise.is_deleted = True
            db.session.commit()
            flash(_('Deleted "{name}". Sets logged with it are kept; Edit can bring it back.',
                    name=exercise.exercise_name), "success")
            return redirect(url_for("manage_exercises"))

        if action not in ("add", "edit"):
            abort(400)
        if not name:
            flash(_("The exercise needs a name."), "warning")
            return redirect(url_for("manage_exercises"))
        if muscle_group not in catalog_muscle_groups():
            flash(_("Pick one of the listed muscle groups."), "warning")
            return redirect(url_for("manage_exercises"))
        taken = _catalog_name_taken(name, exercise.exercise_id if exercise else None)
        if taken:
            flash(_('"{name}" is already in the catalog - nothing was saved.', name=taken), "warning")
            return redirect(url_for("manage_exercises"))

        if action == "add":
            exercise = Exercise(name, muscle_group)
            db.session.add(exercise)
            message = _('Added "{name}".', name=name)
        else:
            was_deleted = exercise.is_deleted
            exercise.is_deleted = request.form.get("is_deleted") == "1"
            message = _('Saved "{name}".', name=name)
            if exercise.exercise_name != name:
                message = _('Renamed "{old}" to "{name}".', old=exercise.exercise_name, name=name)
            if was_deleted and not exercise.is_deleted:
                message += " " + _("It is back in the exercise search.")
            exercise.exercise_name = name

        exercise.muscle_group = muscle_group
        exercise.icon = icon
        exercise.is_timed = request.form.get("is_timed") == "1"
        # Optional translations; empty means the English name shows.
        for column in ("name_sk", "name_cs"):
            setattr(exercise, column, " ".join((request.form.get(column) or "").split())[:100] or None)
        db.session.commit()
        flash(message, "success")
        return redirect(url_for("manage_exercises"))

    exercises = [
        {
            "id": row.exercise_id,
            "name": row.exercise_name,
            "group": row.muscle_group,
            "timed": bool(row.is_timed),
            "name_sk": row.name_sk,
            "name_cs": row.name_cs,
            "icon": row.icon if row.icon in _EXERCISE_ICON_SET else None,
            "deleted": bool(row.is_deleted),
        }
        for row in db.session.query(Exercise).order_by(Exercise.exercise_name)
    ]
    return render_template(
        "manage_exercises.html",
        year=datetime.now().strftime("%Y"),
        exercises=exercises,
        muscle_groups=catalog_muscle_groups(),
        # Pairs, not a dict: tojson sorts keys, and the order is the picker's.
        icons=list(EXERCISE_ICON_LABELS.items()),
    )


MIN_PASSWORD_LENGTH = 8


@app.route("/profile/change-password", methods=["POST"])
@login_required
def change_password():
    """Change the password of whoever is currently signed in.

    While impersonating, that is the friend whose account you are in - so this
    doubles as the admin reset tool. In that case the password you must type to
    prove yourself is YOUR OWN admin password, because you do not know theirs.
    """
    current = request.form.get("current_password", "")
    new = request.form.get("new_password", "")
    repeat = request.form.get("repeat_password", "")

    impersonator_id = session.get(IMPERSONATOR_KEY)
    if impersonator_id:
        verifier = db.session.get(Users, impersonator_id)
        # Same re-check as the return route: trust the database, not the cookie.
        if verifier is None or not verifier.is_admin:
            logout_user()
            session.clear()
            abort(403)
    else:
        verifier = current_user

    if not check_password_hash(verifier.password, current):
        flash(_("That password is not right, nothing was changed."), "error")
        return redirect(url_for("profile"))

    if len(new) < MIN_PASSWORD_LENGTH:
        flash(_("The new password needs at least {count} characters.", count=MIN_PASSWORD_LENGTH), "error")
        return redirect(url_for("profile"))

    if new != repeat:
        flash(_("The two new passwords do not match."), "error")
        return redirect(url_for("profile"))

    target = db.session.get(Users, current_user.user_id)
    target.password = generate_password_hash(new, method="pbkdf2:sha256")
    db.session.commit()

    if impersonator_id:
        flash(_("Password changed for {name}. Tell them what it is.", name=target.username), "success")
    else:
        flash(_("Your password has been changed."), "success")
    return redirect(url_for("profile"))


# The switches on /customization -> Users columns.
CUSTOMIZATION_SWITCHES = ("show_session_icons", "show_session_names", "animate_session_icons", "show_stopwatch", "show_set_gaps",
                          "translate_exercises", "show_plan_icons", "focus_mode", "stopwatch_advanced", "right_handed")

# The switches that also sit on another page (Create Workout) and are saved
# from there one at a time - see save_one_switch().
SINGLE_SWITCHES = ("translate_exercises", "show_plan_icons")


@app.route("/customization")
@login_required
def customization():
    """How the app looks for this account: icons, stopwatch, set gaps."""
    return render_template("customization.html")


@app.route("/manual")
@login_required
def manual():
    """How each page of the app works - short points, one page at a time."""
    return render_template("manual.html")


@app.context_processor
def inject_translations():
    """The translators (_ and _n), the language and its helpers for templates -
    see translations/i18n.py."""
    return {"_": _, "_n": _n, "current_language": current_language, "LANGUAGES": LANGUAGES,
            "js_translations": js_translations, "plural_forms": plural_forms}


@app.route("/customization/save", methods=["POST"])
@login_required
def save_customization():
    """Save the Customization switches. The page sends all of them on every
    flip, "1" for on; a switch left out is off. Answers JSON - the page stays
    where it is."""
    user = db.session.get(Users, current_user.user_id)
    for name in CUSTOMIZATION_SWITCHES:
        setattr(user, name, request.form.get(name) == "1")
    if request.form.get("language") in LANGUAGES:
        user.language = request.form["language"]
    db.session.commit()
    return jsonify({"ok": True})


@app.route("/customization/switch", methods=["POST"])
@login_required
def save_one_switch():
    """One Customization switch, from its copy on another page (Create
    Workout: translated names, plan icons). save_customization() would turn
    off every switch the request leaves out, so this one takes a single name
    - and only one of SINGLE_SWITCHES."""
    name = request.form.get("name")
    if name not in SINGLE_SWITCHES:
        abort(400)
    user = db.session.get(Users, current_user.user_id)
    setattr(user, name, request.form.get("value") == "1")
    db.session.commit()
    return jsonify({"ok": True})


# -------------------------------- Body measurement --------------------------------
# /body: the user's own weight (a line chart) and tape measurements. Weight is
# always kg, measurements cm, body fat %. One of each per day - saving the
# same day again overwrites it. The day is the browser's, sent with the form,
# so a weight logged just after midnight lands on the right day.

BODY_WEIGHT_RANGE = (20, 400)        # kg
BODY_MEASUREMENT_RANGE = (5, 300)    # cm
BODY_FAT_RANGE = (2, 70)             # %


def body_measurement_fields():
    """One dict per measurement, in BODY_MEASUREMENTS order:
    name, label ("Left biceps"), short (on the figure, where the side shows
    which one: "Biceps"), unit, hint (where and how to measure) and, for the
    FLEXABLE_MEASUREMENTS, hint_flexed (the same, flexed)."""
    biceps = (_("Biceps"), _("Arm hanging loose, halfway from shoulder to elbow"),
              _("Elbow bent at 90°, fist clenched, at the peak"))
    thigh = (_("Thigh"), _("Standing, weight on both legs, just below the glute fold"),
             _("Standing, leg straight and thigh tensed, just below the glute fold"))
    calf = (_("Calf"), _("Standing flat, widest point"), _("On tiptoe, widest point"))
    fields = {
        "neck": (_("Neck"), _("Neck"), _("Just below the Adam's apple"), None),
        "shoulders": (_("Shoulders"), _("Shoulders"), _("Widest point, arms relaxed"), None),
        "chest": (_("Chest"), _("Chest"), _("Across the nipples, after a normal breath out"), None),
        "waist": (_("Waist"), _("Waist"), _("At the navel, belly relaxed - don't pull it in"), None),
        "hips": (_("Hips"), _("Hips"), _("Widest point of the glutes"), None),
        "biceps_left": (_("Left biceps"), *biceps),
        "biceps_right": (_("Right biceps"), *biceps),
        "thigh_left": (_("Left thigh"), *thigh),
        "thigh_right": (_("Right thigh"), *thigh),
        "calf_left": (_("Left calf"), *calf),
        "calf_right": (_("Right calf"), *calf),
        "body_fat": (_("Body fat"), _("Body fat"), _("From a smart scale or calipers"), None),
    }
    return [{"name": name, "label": fields[name][0], "short": fields[name][1],
             "unit": "%" if name == "body_fat" else "cm",
             "hint": fields[name][2], "hint_flexed": fields[name][3]}
            for name in BODY_MEASUREMENTS]


def _body_form_date():
    """The day from the form (YYYY-MM-DD), or None if missing, garbled or in
    the future. A day ahead of the server is allowed: the browser may be in
    a timezone that has already reached tomorrow."""
    try:
        day = date.fromisoformat(request.form.get("measured_on", ""))
    except ValueError:
        return None
    if day.year < 1900 or day > date.today() + timedelta(days=1):
        return None
    return day


def _body_form_number(name):
    """The form field as a float (a comma works as the decimal point), or None
    when left empty. ValueError when it is not a number."""
    raw = (request.form.get(name) or "").strip().replace(",", ".")
    return float(raw) if raw else None


@app.route("/body")
@login_required
def body_measurement():
    weights = (
        db.session.query(BodyWeight)
        .filter(BodyWeight.user_id == current_user.user_id)
        .order_by(BodyWeight.measured_on)
        .all()
    )
    measurements = (
        db.session.query(BodyMeasurement)
        .filter(BodyMeasurement.user_id == current_user.user_id)
        .order_by(BodyMeasurement.measured_on)
        .all()
    )
    creatine_days = [
        day.isoformat() for (day,) in
        db.session.query(CreatineIntake.taken_on)
        .filter(CreatineIntake.user_id == current_user.user_id)
        .order_by(CreatineIntake.taken_on)
    ]
    sleeps = (
        db.session.query(SleepLog)
        .filter(SleepLog.user_id == current_user.user_id)
        .order_by(SleepLog.slept_on)
        .all()
    )
    fields = body_measurement_fields()
    chart_data = {
        "creatine": creatine_days,
        "sleep": [{"date": s.slept_on.isoformat(), "quality": s.quality, "hours": s.hours}
                  for s in sleeps],
        "weights": [{"id": w.body_weight_id, "date": w.measured_on.isoformat(), "weight": w.weight,
                     "time_of_day": w.time_of_day, "weighed_at": w.weighed_at,
                     "fasted": w.fasted, "after_bowel": w.after_bowel}
                    for w in weights],
        "measurements": [{"id": m.body_measurement_id, "date": m.measured_on.isoformat(),
                          "values": m.values(), "flexed": m.flexed_fields()}
                         for m in measurements],
        "fields": fields,
    }
    return render_template(
        "body_measurement.html",
        chart_data=chart_data,
        fields=fields,
        latest_weight=weights[-1] if weights else None,
        latest_sleep_hours=next((s.hours for s in reversed(sleeps) if s.hours is not None), None),
        weight_range=BODY_WEIGHT_RANGE,
        measurement_range=BODY_MEASUREMENT_RANGE,
        fat_range=BODY_FAT_RANGE,
    )


def _set_creatine(day, taken):
    """Creatine taken on `day` or not. True when that changed anything."""
    row = (
        db.session.query(CreatineIntake)
        .filter(CreatineIntake.user_id == current_user.user_id, CreatineIntake.taken_on == day)
        .first()
    )
    if taken and row is None:
        db.session.add(CreatineIntake(user_id=current_user.user_id, taken_on=day))
        return True
    if not taken and row is not None:
        db.session.delete(row)
        return True
    return False


def _sleep_from_form():
    """(quality, hours) of the night before, from Log today - None for what
    was not logged. The quality slider always sits somewhere (5 to start), so
    it counts only once the user has touched it (sleep_set=1). Hours: "7.5",
    "7,5" or "7:30". ValueError when the hours are not a number in range."""
    quality = None
    if request.form.get("sleep_set") == "1":
        try:
            quality = int(request.form.get("sleep_quality", ""))
        except ValueError:
            quality = None
        if quality is not None:
            quality = min(max(quality, SLEEP_QUALITY_RANGE[0]), SLEEP_QUALITY_RANGE[1])
    raw = (request.form.get("sleep_hours") or "").strip()
    hours = None
    if ":" in raw:
        whole, _sep, minutes = raw.partition(":")
        if not (whole.isdigit() and minutes.isdigit() and int(minutes) < 60):
            raise ValueError(raw)
        hours = int(whole) + int(minutes) / 60
    elif raw:
        hours = float(raw.replace(",", "."))
    if hours is not None and not SLEEP_HOURS_RANGE[0] <= hours <= SLEEP_HOURS_RANGE[1]:
        raise ValueError(raw)
    return quality, None if hours is None else round(hours, 2)


def _set_sleep(day, quality, hours):
    """The night before `day`: the whole entry is replaced (Log today starts
    from what that day already has, so nothing is lost)."""
    row = (
        db.session.query(SleepLog)
        .filter(SleepLog.user_id == current_user.user_id, SleepLog.slept_on == day)
        .first()
    )
    if row is None:
        row = SleepLog(user_id=current_user.user_id, slept_on=day)
        db.session.add(row)
    row.quality = quality
    row.hours = hours


@app.route("/body/weight", methods=["POST"])
@login_required
def save_body_weight():
    """"Log today": the weight, creatine and sleep of one day. Each may be
    left out (an existing weight / sleep that day stays as it is); the
    Creatine switch always sets that day, so switching it off removes it."""
    day = _body_form_date()
    if day is None:
        flash(_("Pick a valid date, not in the future."), "warning")
        return redirect(url_for("body_measurement"))
    try:
        sleep_quality, sleep_hours = _sleep_from_form()
    except ValueError:
        flash(_("Enter the hours of sleep from {min} to {max}.",
                min=SLEEP_HOURS_RANGE[0], max=SLEEP_HOURS_RANGE[1]), "warning")
        return redirect(url_for("body_measurement"))
    sleep = sleep_quality is not None or sleep_hours is not None
    creatine = request.form.get("creatine") == "1"
    low, high = BODY_WEIGHT_RANGE
    try:
        weight = _body_form_number("weight")
        weight_ok = weight is None or low <= weight <= high
    except ValueError:
        weight, weight_ok = None, False
    if not weight_ok:
        flash(_("Enter a weight from {min} to {max} kg.", min=low, max=high), "warning")
        return redirect(url_for("body_measurement"))
    if weight is None:
        creatine_changed = _set_creatine(day, creatine)
        if sleep:
            _set_sleep(day, sleep_quality, sleep_hours)
        if not (sleep or creatine or creatine_changed):
            flash(_("Enter your weight or sleep, or switch on Creatine."), "warning")
            return redirect(url_for("body_measurement"))
        db.session.commit()
        if sleep:
            flash(_("Sleep saved."), "success")
        else:
            flash(_("Creatine saved.") if creatine else _("Creatine removed."), "success")
        return redirect(url_for("body_measurement"))
    _set_creatine(day, creatine)
    if sleep:
        _set_sleep(day, sleep_quality, sleep_hours)
    time_of_day = request.form.get("time_of_day") or "morning"
    if time_of_day not in WEIGH_TIMES:
        time_of_day = "morning"
    weighed_at = None
    if time_of_day == "custom":
        weighed_at = (request.form.get("weighed_at") or "").strip()[:5]
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", weighed_at):
            flash(_("Pick the exact time for Custom."), "warning")
            return redirect(url_for("body_measurement"))

    row = (
        db.session.query(BodyWeight)
        .filter(BodyWeight.user_id == current_user.user_id, BodyWeight.measured_on == day)
        .first()
    )
    if row is None:
        row = BodyWeight(user_id=current_user.user_id, measured_on=day)
        db.session.add(row)
    row.weight = round(weight, 1)
    row.time_of_day = time_of_day
    row.weighed_at = weighed_at
    # "yes" / "no"; anything else (not answered) is NULL.
    row.fasted = {"yes": True, "no": False}.get(request.form.get("fasted"))
    row.after_bowel = {"yes": True, "no": False}.get(request.form.get("after_bowel"))

    # users.weight (asked for at registration) follows the newest entry.
    newest = (
        db.session.query(func.max(BodyWeight.measured_on))
        .filter(BodyWeight.user_id == current_user.user_id)
        .scalar()
    )
    if newest is None or day >= newest:
        db.session.get(Users, current_user.user_id).weight = row.weight
    db.session.commit()
    flash(_("Weight and sleep saved.") if sleep else _("Weight saved."), "success")
    return redirect(url_for("body_measurement"))


def _body_page_back():
    """Back to /body - with Log today open again when the popup (Measurements,
    Creatine for past days) was opened from it (return_to=today), as the user
    is not done there yet."""
    if request.form.get("return_to") == "today":
        return url_for("body_measurement", open="today")
    return url_for("body_measurement")


@app.route("/body/measurements", methods=["POST"])
@login_required
def save_body_measurements():
    day = _body_form_date()
    if day is None:
        flash(_("Pick a valid date, not in the future."), "warning")
        return redirect(_body_page_back())

    values = {}
    for field in body_measurement_fields():
        name, label = field["name"], field["label"]
        low, high = BODY_FAT_RANGE if name == "body_fat" else BODY_MEASUREMENT_RANGE
        try:
            value = _body_form_number(name)
        except ValueError:
            value = low - 1
        if value is None:
            continue
        if not low <= value <= high:
            flash(_("{name}: enter a number from {min} to {max}.", name=label, min=low, max=high), "warning")
            return redirect(_body_page_back())
        values[name] = round(value, 1)
    if not values:
        flash(_("Enter at least one measurement."), "warning")
        return redirect(_body_page_back())

    row = (
        db.session.query(BodyMeasurement)
        .filter(BodyMeasurement.user_id == current_user.user_id, BodyMeasurement.measured_on == day)
        .first()
    )
    if row is None:
        row = BodyMeasurement(user_id=current_user.user_id, measured_on=day)
        db.session.add(row)
    # The whole day is replaced: a field left empty this time is cleared.
    # The pop-up starts from what that day already has, so nothing is lost.
    for name in BODY_MEASUREMENTS:
        setattr(row, name, values.get(name))
    flexed = [name for name in FLEXABLE_MEASUREMENTS
              if name in values and request.form.get(f"{name}_flexed") == "1"]
    row.flexed = ",".join(flexed) or None
    db.session.commit()
    flash(_("Measurements saved."), "success")
    return redirect(_body_page_back())


CREATINE_RANGE_MAX_DAYS = 3 * 366


@app.route("/body/creatine", methods=["POST"])
@login_required
def save_creatine_range():
    """Creatine for every day from `date_from` to `date_to` (action add), or
    none of them (action remove) - for history from before the app."""
    try:
        first = date.fromisoformat(request.form.get("date_from", ""))
        last = date.fromisoformat(request.form.get("date_to", ""))
    except ValueError:
        first = last = None
    if first and last and first > last:
        first, last = last, first
    if (first is None or first.year < 1900 or last > date.today() + timedelta(days=1)):
        flash(_("Pick a valid date, not in the future."), "warning")
        return redirect(_body_page_back())
    if (last - first).days >= CREATINE_RANGE_MAX_DAYS:
        flash(_("Pick at most {days} days at once.", days=CREATINE_RANGE_MAX_DAYS), "warning")
        return redirect(_body_page_back())

    taken = request.form.get("action") != "remove"
    existing = {
        day for (day,) in
        db.session.query(CreatineIntake.taken_on)
        .filter(CreatineIntake.user_id == current_user.user_id,
                CreatineIntake.taken_on >= first, CreatineIntake.taken_on <= last)
    }
    if taken:
        day = first
        while day <= last:
            if day not in existing:
                db.session.add(CreatineIntake(user_id=current_user.user_id, taken_on=day))
            day += timedelta(days=1)
    else:
        (db.session.query(CreatineIntake)
         .filter(CreatineIntake.user_id == current_user.user_id,
                 CreatineIntake.taken_on >= first, CreatineIntake.taken_on <= last)
         .delete(synchronize_session=False))
    db.session.commit()
    flash(_("Creatine saved.") if taken else _("Creatine removed."), "success")
    return redirect(_body_page_back())


@app.route("/body/delete", methods=["POST"])
@login_required
def delete_body_entry():
    """Delete one weight or one day of measurements (kind = weight /
    measurements) - only the user's own."""
    model = {"weight": BodyWeight, "measurements": BodyMeasurement}.get(request.form.get("kind"))
    try:
        entry_id = int(request.form.get("id", ""))
    except ValueError:
        entry_id = None
    row = db.session.get(model, entry_id) if model and entry_id else None
    if row is None or row.user_id != current_user.user_id:
        abort(404)
    db.session.delete(row)
    db.session.commit()
    flash(_("Entry deleted."), "success")
    return redirect(url_for("body_measurement"))


@app.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    action = request.form.get('action')

    if action == 'change_mesocycle':
        # Handle changing the mesocycle
        return redirect(url_for("create_workout"))
    elif action == 'show_progress':
        # Handle showing progress
        return redirect(url_for("progress"))
    elif action == 'statistics':
        # Handle statistics
        return redirect(url_for("statistics"))
    elif action == 'mesocycle_management':
        # Handle deleting old mesocycles
        return redirect(url_for("mesocycle_management"))

    # Pending registrations and "Sign in as user" moved to User management
    # (/admin/users); the Menu button's count is pending_registrations.
    return render_template("profile.html")

# --------------------------------------------------------------------------
@app.route("/progress", methods=["GET", "POST"])
@login_required
def progress():
    NOW = datetime.now()
    YEAR = NOW.strftime("%Y")
    DATE = NOW.strftime("%d%m%Y")
    exercise_progress = session.get("exercise_progress")
    #session.pop("chosen_day", None) 
    chosen_day = "Choose Training Day"

    current_user_id = current_user_id_db()
    # Function to access workout day / data from database
    weekly, workout_names, workout_id = find_users_weeks()

    # Load amount of mesocycles
    all_users_mesocycles_query = db.session.query(WorkoutPlan).filter(
        WorkoutPlan.user_id == current_user_id
    )

    # Initialize variables
    chosen_mesocycle = session.get("chosen_mesocycle")
    if chosen_mesocycle is None:
        chosen_mesocycle = last_mesocycle_by_default()
    chosen_day = session.get("chosen_day")
    chosen_exercise = session.get("chosen_exercise")
    dropdown_menu_info = {}
    workout_day_info = {}
    custom_dates = []
    chosen_custom_session_id = session.get("chosen_custom_session_id")

    if all_users_mesocycles_query:
        dropdown_menu_info = show_tables_to_user(current_user_id)

        if request.method == "POST":
            # Handle mesocycle selection
            submitted_data = request.form.to_dict()
            chosen_mesocycle = submitted_data.get("mesocycle")
            training_day = submitted_data.get("training_day")

            if chosen_mesocycle:
                session["chosen_mesocycle"] = chosen_mesocycle
                session["training_day"] = training_day
                # A different mesocycle invalidates whatever day/date was
                # picked under the old one - "Custom Workouts" for mesocycle A
                # is not the same list as for mesocycle B.
                session.pop("chosen_day", None)
                session.pop("chosen_exercise", None)
                session.pop("chosen_custom_session_id", None)
            else:
                # If no mesocycle selected, remove from session
                session.pop("chosen_mesocycle", None)
                session.pop("training_day", None)
                chosen_mesocycle = None

        # The dropdowns never sit empty: a mesocycle that is gone (deleted,
        # or nothing picked) falls back to the newest one.
        if not any(chosen_mesocycle in value for value in dropdown_menu_info.values()):
            chosen_mesocycle = last_mesocycle_by_default()
            session["chosen_mesocycle"] = chosen_mesocycle

        # Ensure `chosen_mesocycle` is set before generating `workout_day_info`
        if chosen_mesocycle:
            workout_day_info = workout_day_information(chosen_mesocycle, dropdown_menu_info)
            custom_dates = custom_session_dates(chosen_mesocycle, dropdown_menu_info)
        else:
            workout_day_info = {}

        # No day picked, or one from another mesocycle: open the day last
        # trained in this mesocycle - else its first day.
        day_ok = (chosen_day in workout_day_info
                  or (chosen_day == CUSTOM_WORKOUTS_OPTION and custom_dates))
        if not day_ok and chosen_mesocycle:
            last_day = last_trained_day(chosen_mesocycle, dropdown_menu_info)
            if last_day == "c" and custom_dates:
                chosen_day = CUSTOM_WORKOUTS_OPTION
            elif last_day in workout_day_info:
                chosen_day = last_day
            elif workout_day_info:
                chosen_day = next(iter(workout_day_info))
            elif custom_dates:
                chosen_day = CUSTOM_WORKOUTS_OPTION
            else:
                chosen_day = None
            if chosen_day is None:
                session.pop("chosen_day", None)
            else:
                session["chosen_day"] = chosen_day
            session.pop("chosen_exercise", None)
            session.pop("chosen_custom_session_id", None)
            chosen_exercise = None
            chosen_custom_session_id = None
    # If no workout plan exists redirect to workout creation
    else:
        return render_template("table_layout.html", year=YEAR)

    if weekly is None:
        return redirect(url_for("home"))

    order, jinja_exercises = default_order(weekly)
    exercises_for_jinja(jinja_exercises, weekly, workout_id)

    workouts_id_name = {}
    # Make dict like this: {1: "Upper Body"}
    for i in range(weekly):
        workouts_id_name[i] = workout_names[i]

    # Create list of exercises -> for Jinja purposes
    workout_key = next((k for k, v in workouts_id_name.items() if v == chosen_day), 0)
    exercises_from_user = jinja_exercises.get(workout_key, [])
    exercises_in_workout = [x["exercise"] for x in exercises_from_user]

    # Handle GET parameters
    if request.method == "GET":
        load_workout_day = request.args.get("training_day")
        if load_workout_day is not None:
            if load_workout_day == "":
                session.pop("chosen_day", None)
                chosen_day = None
            else:
                # "Custom Workouts" is just another option in this same
                # dropdown - it is not a real training day, but it is picked
                # the same way, and switching to/from it invalidates whatever
                # was chosen one level down just like switching days does.
                session["chosen_day"] = load_workout_day
                chosen_day = load_workout_day
                session.pop("chosen_exercise", None)
                chosen_exercise = None
                session.pop("chosen_custom_session_id", None)
                return redirect(url_for("progress"))

        load_chosen_exercise = request.args.get("chosen_exercise")
        if load_chosen_exercise is not None:
            if load_chosen_exercise == "":
                session.pop("chosen_exercise", None)
                chosen_exercise = None
            else:
                session["chosen_exercise"] = load_chosen_exercise
                chosen_exercise = load_chosen_exercise

        load_custom_date = request.args.get("custom_date")
        if load_custom_date is not None:
            if load_custom_date == "":
                session.pop("chosen_custom_session_id", None)
                chosen_custom_session_id = None
            else:
                try:
                    chosen_custom_session_id = int(load_custom_date)
                except ValueError:
                    chosen_custom_session_id = None
                session["chosen_custom_session_id"] = chosen_custom_session_id

        if chosen_day == CUSTOM_WORKOUTS_OPTION:
            # Nothing picked yet - default to the most recent freestyle
            # session, same "open the latest one" behaviour as the arrows.
            if chosen_custom_session_id is None and custom_dates:
                chosen_custom_session_id = custom_dates[0]["session_id"]
            exercise_progress = custom_session_progress(chosen_custom_session_id)
        elif workout_day_info:
            exercise_progress = exercise_progress_data(workout_day_info, chosen_day, chosen_mesocycle)

    # Date / duration / sets for each session behind the tables below.
    session_summary = progress_session_summary(exercise_progress)

    # Human-readable title bits for the copy-to-markdown button.
    if chosen_day == CUSTOM_WORKOUTS_OPTION:
        chosen_custom_date_label = next(
            (d["label"] for d in custom_dates if d["session_id"] == chosen_custom_session_id),
            None,
        )
        copy_text = progress_as_markdown(exercise_progress, chosen_custom_date_label, chosen_mesocycle,
                                         session_summary)
    else:
        copy_text = progress_as_markdown(exercise_progress, chosen_day, chosen_mesocycle, session_summary)
    # Copy all: every workout of the mesocycle, not just the one on screen.
    copy_all_text = (mesocycle_as_markdown(chosen_mesocycle, workout_day_info, custom_dates)
                     if chosen_mesocycle else "")

    return render_template(
    "progress.html",
    today=DATE,
    year=YEAR,
    w_names=workouts_id_name,
    chosen_day=chosen_day,
    dropdown=dropdown_menu_info,
    chosen_mesocycle=chosen_mesocycle,
    custom_sentinel=CUSTOM_WORKOUTS_OPTION,
    custom_dates=custom_dates,
    chosen_custom_session_id=chosen_custom_session_id,
    workouts_info=workout_day_info,
    progress=exercise_progress,
    copy_text=copy_text,
    copy_all_text=copy_all_text,
    session_summary=session_summary,
)

@app.route("/session/note", methods=["POST"])
@login_required
def save_session_note():
    """The stopwatch's Finish: a note on today's workout (why something
    was left undone, say) - shown on /progress under Workout Durations."""
    payload = request.get_json(silent=True) or {}
    note = payload.get("note")
    if note is not None and not isinstance(note, str):
        return jsonify({"ok": False}), 400
    if not db_operations.save_session_note(note):
        return jsonify({"ok": False, "error": _("No set logged today to put the note on.")}), 400
    return jsonify({"ok": True})


@app.route("/exercise/hint", methods=["POST"])
@login_required
def save_exercise_hint():
    """Training Session's "i" by the exercise's name: write its hint
    ({exercise, text, kind}; empty text takes it away), or with done: true
    tick it off."""
    payload = request.get_json(silent=True) or {}
    exercise = payload.get("exercise")
    if not isinstance(exercise, str):
        return jsonify({"ok": False}), 400
    if payload.get("done"):
        db_operations.done_exercise_hint(exercise)
        return jsonify({"ok": True, "hint": None})
    text, kind = payload.get("text"), payload.get("kind")
    if not isinstance(text, str) or not db_operations.save_exercise_hint(exercise, text, kind):
        return jsonify({"ok": False}), 400
    return jsonify({"ok": True, "hint": db_operations.exercise_hint(exercise)})


@app.route("/session/progress")
@login_required
def session_progress():
    """The stopwatch's Finish on Training Session: today's best set of each
    exercise against the same plan day last week and in week 1 of the
    mesocycle (WorkoutManagement.finish_progress), with each exercise's
    shown name and drawing - the moving one where there is one."""
    data = db_operations.finish_progress()
    if not data:
        return jsonify({"ok": False})
    fallback = url_for("static", filename="icons/exercises/dumbbell-bicep-curl.svg")
    for row in data["rows"]:
        name = row.pop("exercise")
        row["label"] = exercise_label(name)
        row["icon"] = exercise_icon_moving(name) or exercise_icon(name) or fallback
    return jsonify({"ok": True, **data})


@app.route("/progress/update_entry", methods=["POST"])
@login_required
def progress_update_entry():
    payload = request.get_json(silent=True) or {}
    entry_id = payload.get("entry_id")
    if not entry_id:
        return jsonify({"ok": False, "error": "Missing entry_id."}), 400

    result = update_progress_entry(
        entry_id=entry_id,
        reps=payload.get("reps"),
        weight=payload.get("weight"),
        rpe=payload.get("rpe"),
        notes=payload.get("notes"),
    )
    return jsonify(result), (200 if result.get("ok") else 400)

@app.route("/progress/fix_unit", methods=["POST"])
@login_required
def progress_fix_unit():
    payload = request.get_json(silent=True) or {}
    entry_id = payload.get("entry_id")
    if not entry_id:
        return jsonify({"ok": False, "error": "Missing entry_id."}), 400

    result = fix_entry_unit(
        entry_id=entry_id,
        target_unit=payload.get("unit"),
        scope=payload.get("scope"),
        convert=bool(payload.get("convert")),
        restore_weight=payload.get("restore_weight"),
    )
    return jsonify(result), (200 if result.get("ok") else 400)

@app.route("/progress/delete_entry", methods=["POST"])
@login_required
def progress_delete_entry():
    payload = request.get_json(silent=True) or {}
    entry_id = payload.get("entry_id")
    if not entry_id:
        return jsonify({"ok": False, "error": "Missing entry_id."}), 400

    result = delete_progress_entry(entry_id=entry_id)
    return jsonify(result), (200 if result.get("ok") else 400)

@app.route("/statistics", methods=["GET"])
@login_required
def statistics():
    # Bare landing page - just "Mesocycle period" / "Time period", no
    # picker, no chart. The data is a mess across a year-plus of logging, so
    # this exists purely to make you commit to one lens before anything
    # else renders, rather than presenting both scopes tangled together.
    #
    # The mesocycle list is fetched here too, for the "Mesocycle" button's
    # own popup - picking one from it posts straight to /mesocycle_statistics
    # (same form action the picker there uses), so just looking and closing
    # it back out never leaves this page at all.
    YEAR = datetime.now().strftime("%Y")
    return render_template(
        "statistics.html", year=YEAR, mesocycles=mesocycles_for_statistics()
    )

@app.route("/period_statistics", methods=["GET", "POST"])
@login_required
def period_statistics():
    """"Time period" lens: the original /statistics picker - search an
    exercise, pick a preset time window, see the chart. No mesocycle
    scoping here at all; that lives entirely on /mesocycle_statistics now.
    """
    YEAR = datetime.now().strftime("%Y")
    # Most-used first; the picker shows the top 10 and hides the rest behind
    # "show more", but searches the whole list as soon as you type.
    used_exercises = exercises_ranked_by_use()
    graph_data = None
    selected_value = None
    chosen_period = db_operations.DEFAULT_STATISTICS_RANGE
    no_data_in_period = False

    if request.method == "POST":
        selected_value = request.form.get('chosen_exercise')
        chosen_period = request.form.get('period') or db_operations.DEFAULT_STATISTICS_RANGE
        exercise_data = statistics_for_exercise(selected_value, chosen_period)
        if exercise_data:
            graph_data = exercise_progress_chart_data(
                exercise_data, _(statistics_range_label(chosen_period)),
                is_bodyweight=is_bodyweight_exercise(selected_value, chosen_period),
            )
            # Only the chart's title shows it.
            graph_data["exercise_name"] = exercise_label(graph_data["exercise_name"])
        elif selected_value:
            # Exercise is valid but has nothing inside the chosen window - say
            # so, rather than rendering a blank space.
            no_data_in_period = True

    return render_template("period_statistics.html",
                           year = YEAR,
                           graph_data = graph_data,
                           exercises = used_exercises,
                           chosen_exercise = selected_value,
                           periods = statistics_range_options(),
                           chosen_period = chosen_period,
                           no_data_in_period = no_data_in_period
                           )

@app.route("/mesocycle_statistics", methods=["GET", "POST"])
@login_required
def mesocycle_statistics():
    """"Mesocycle period" lens: pick a mesocycle from a popup (not a
    dropdown - the mesocycle list itself never changes mid-session, so there
    is nothing to search/filter, just a short list to tap), then an exercise
    from a plain dropdown of what was actually logged in it, then the chart.

    The two picks are remembered in the session so paging around (or
    picking a different exercise in the same mesocycle) does not force you
    back through the popup every time. The picker modal itself is always
    rendered on the page (see mesocycle_statistics.html), so re-opening it
    to switch mesocycles - "Change mesocycle" - is a client-side
    data-bs-toggle, not a route here; picking a new one from it still posts
    "choose_mesocycle" below like the very first pick did.
    """
    YEAR = datetime.now().strftime("%Y")
    mesocycles = mesocycles_for_statistics()

    if request.method == "POST":
        action = request.form.get("action")
        if action == "choose_mesocycle":
            session["stats_mesocycle_id"] = request.form.get("mesocycle_id")
            session.pop("stats_mesocycle_exercise", None)
        elif action == "choose_exercise":
            session["stats_mesocycle_exercise"] = request.form.get("chosen_exercise")
        return redirect(url_for("mesocycle_statistics"))

    chosen_mesocycle_id = session.get("stats_mesocycle_id")
    chosen_mesocycle = next(
        (m for m in mesocycles if str(m["mesocycle_id"]) == str(chosen_mesocycle_id)),
        None,
    )

    exercises_in_mesocycle = []
    chosen_exercise = None
    graph_data = None
    no_data_in_period = False

    if chosen_mesocycle:
        exercises_in_mesocycle = exercises_for_mesocycle(chosen_mesocycle["mesocycle_id"])
        chosen_exercise = session.get("stats_mesocycle_exercise")
        all_exercise_names = [
            name for group in exercises_in_mesocycle for name in group["exercises"]
        ]

        if chosen_exercise and chosen_exercise in all_exercise_names:
            exercise_data = statistics_for_exercise(
                chosen_exercise, mesocycle_id=chosen_mesocycle["mesocycle_id"]
            )
            if exercise_data:
                is_bodyweight = is_bodyweight_exercise(
                    chosen_exercise, mesocycle_id=chosen_mesocycle["mesocycle_id"]
                )
                graph_data = exercise_progress_chart_data(
                    exercise_data, chosen_mesocycle["name"], is_bodyweight=is_bodyweight
                )
                graph_data["exercise_name"] = exercise_label(graph_data["exercise_name"])
            else:
                no_data_in_period = True
        else:
            # Stale/invalid pick (e.g. from before a different mesocycle was
            # chosen) - drop it rather than rendering a mismatched chart.
            chosen_exercise = None
            session.pop("stats_mesocycle_exercise", None)

    return render_template("mesocycle_statistics.html",
                           year = YEAR,
                           mesocycles = mesocycles,
                           chosen_mesocycle = chosen_mesocycle,
                           exercises_in_mesocycle = exercises_in_mesocycle,
                           chosen_exercise = chosen_exercise,
                           graph_data = graph_data,
                           no_data_in_period = no_data_in_period
                           )

@app.route("/intuitive_training", methods=["GET", "POST"])
@login_required
def intuitive_training():
    NOW = datetime.now()
    YEAR = NOW.strftime("%Y")
    DATE = NOW.strftime("%d%m%Y")
    
    selected_exercise = None
    exercise_name_for_last_sets = None
    sets_for_jinja = None
    last_day = None

    new_exercise = session.get("new_exercise", None)
    chosen_exercise_dropdown_i = session.get("chosen_exercise_by_user", None)

    # FIX: Consolidate the active exercise name into one variable immediately
    selected_exercise = new_exercise or chosen_exercise_dropdown_i
    exercise_name_for_last_sets = selected_exercise

    # Read data for current exercise
    today_session = check_c_session() # Return true / false
    session.permanent = True  # Mark session as permanent (uses configured timeout - 24 hours in my case)
    saved_exercises = load_custom_exercises_for_day()

    # The exercise-selection cookie has no idea what day it is - it happily
    # carries "Barbell Bench Press" over from three days ago into a brand
    # new freestyle session. saved_exercises, by contrast, is read fresh
    # from the DB every request and is already scoped to TODAY's plan (see
    # load_custom_exercises_for_day). So trust the DB, not the cookie: a
    # selection that isn't actually part of today's plan is stale and gets
    # dropped, rather than displayed as if it were today's choice.
    if selected_exercise and selected_exercise not in saved_exercises:
        selected_exercise = None
        exercise_name_for_last_sets = None
        session.pop("chosen_exercise_by_user", None)
        session.pop("new_exercise", None)

    # Nothing chosen but today's plan has exercises (cookie lost, page reopened):
    # open on the most recently added one so typed sets always have a home.
    if not selected_exercise and saved_exercises:
        selected_exercise = saved_exercises[-1]
        exercise_name_for_last_sets = selected_exercise
        session["chosen_exercise_by_user"] = selected_exercise
        session.pop("new_exercise", None)

    if request.method == "GET":
        # Check existance of the today's custom workout 
        user_confirm = request.args.get("confirm_freestyle")

        if user_confirm:
            # Create today's freestyle plan. The Session itself is created
            # lazily, on the first logged set (see add_set_to_db), so
            # confirming freestyle without ever logging anything leaves no
            # trace behind.
            try_to_create_custom_w_plan = create_custom_workout_plan()
            if try_to_create_custom_w_plan:
                return redirect(url_for('intuitive_training'))
        else:
            print('No confirmation yet')

    else:  # POST
        submitted_data = request.form.to_dict()
        if "delete_set_button" in submitted_data:
            # Swiped left and confirmed (partials/_set_swipe_delete.html):
            # that one set goes, nothing typed is logged or saved.
            delete_set(request.form)
            return redirect(url_for("intuitive_training"))

        if "previous_day" in submitted_data or "next_day" in submitted_data:
            move = "previous_day" if "previous_day" in submitted_data else "next_day"

            # Save what is typed before leaving, so an arrow tap never costs a
            # set. Skipped if a new exercise name is typed too: that set belongs
            # to the named exercise, not to the one being left.
            if not (submitted_data.get("exercise") or "").strip():
                modify_set(submitted_data)
                add_set_to_db(submitted_data, selected_exercise, "c")

            # The arrow's value is the exercise it leads to, along the order
            # the page showed (SSet / Combo groups one under the other, which
            # only the browser knows); the plan's order is the fallback.
            target_exercise = (
                submitted_data.get(move) if submitted_data.get(move) in saved_exercises
                else arrow_buttons_next_exercise(move, selected_exercise, "c"))
            if target_exercise:
                session["chosen_exercise_by_user"] = target_exercise
                session.pop("new_exercise", None)
            return redirect(url_for("intuitive_training"))

        if "repeat_button" in submitted_data:
            # Copies the last set of the current exercise (or, if there is none
            # today, its heaviest set from the last time it was done).
            repeat_set(selected_exercise, None, "c")
            return redirect(url_for("intuitive_training"))

        action = submitted_data.get("action")

        if action == "remove_exercise":
            # Swipe-to-delete on "Today's exercises". The plan row goes, the
            # sets logged for it stay - /progress is where those are deleted.
            removed_exercise = submitted_data.get("exercise_name")
            if remove_custom_workout_exercise(removed_exercise):
                if removed_exercise == selected_exercise:
                    session.pop("chosen_exercise_by_user", None)
                    session.pop("new_exercise", None)
                flash(_('Removed "{name}" from today. Sets already logged are kept in Training Progress.',
                        name=removed_exercise), "success")
            return redirect(url_for("intuitive_training"))

        if action == "save_order":
            # Reorder mode under the exercise table: order_0 is today's plan
            # (workout_exercise_ids in their new order). Only the order is
            # saved - never a set.
            reorder_custom_exercises(submitted_data)
            return redirect(url_for("intuitive_training"))

        if action == "add_exercise":
            # Picked in the "Choose exercise" window: onto today's plan and
            # open on it - no set needed first. Resolved against the catalog
            # like a typed name, so nothing outside it gets in.
            picked = (submitted_data.get("exercise") or "").strip()
            english = english_exercise_name(picked)
            catalog_name = next(
                (n for n in fetch_exercise_suggestions(english) if n.lower() == english.lower()), None)
            if catalog_name is None:
                flash(_('"{name}" is not in the exercise list - pick one of the suggestions. Nothing was saved.',
                        name=picked), "warning")
            else:
                create_custom_workout_exercise(catalog_name)
                session["chosen_exercise_by_user"] = catalog_name
                session.pop("new_exercise", None)
            return redirect(url_for("intuitive_training"))

        if action == "choose_exercise":
            chosen_exercise = submitted_data.get("chosen_exercise")
            if chosen_exercise:
                session["chosen_exercise_by_user"] = chosen_exercise
                session.pop("new_exercise", None)
                return redirect(url_for("intuitive_training"))

        else:
            # Same shared form also carries the "add a new exercise" text
            # box. Registering it must NOT short-circuit past the reps
            # below - the natural flow is search, click a suggestion, type
            # today's weight/reps, then hit Confirm once.
            new_exercise = (submitted_data.get("exercise") or "").strip()

            # Edits to sets already logged today (the update_* boxes above the
            # new-set row); without this they were silently thrown away.
            modify_set(submitted_data)

            if new_exercise:
                # The catalog lookup is case-sensitive, so "pull-up" typed by
                # hand matched nothing and the set typed with it was dropped
                # without a word. Resolve to the catalog's own spelling, and say
                # so when there is no such exercise.
                english = english_exercise_name(new_exercise)
                catalog_name = next(
                    (n for n in fetch_exercise_suggestions(english)
                     if n.lower() == english.lower()),
                    None,
                )
                if catalog_name is None:
                    flash(_('"{name}" is not in the exercise list - pick one of the suggestions. Nothing was saved.',
                            name=new_exercise), "warning")
                    return redirect(url_for("intuitive_training"))

                create_custom_workout_exercise(catalog_name)
                session["new_exercise"] = catalog_name
                session.pop("chosen_exercise_by_user", None)
                selected_exercise = catalog_name

            # add_set_to_db ignores a fully blank row itself, so weight/RPE/notes
            # typed without reps are kept (a hold or bodyweight set has no reps).
            add_set_to_db(submitted_data, selected_exercise, "c")

            return redirect(url_for("intuitive_training"))
    
    # Check for last sets (FIXED: Use the unified selected_exercise)
    if selected_exercise:
        last_day = last_custom_day(selected_exercise)
        # exercise_name_for_last_sets is already set at the top, but you can set it here too
        exercise_name_for_last_sets = selected_exercise 

    if selected_exercise:
        sets_for_jinja = jinja_sets_function("c", selected_exercise)
        

    if not sets_for_jinja:
        sets_for_jinja = None

    # Reset placeholders to zero after the first set is saved
    if sets_for_jinja:
        exercise_placeholders = {'weight': 0, 'reps': 0, 'rpe': 0, 'notes': '...', 'band_kg': 0}
    else:
        exercise_placeholders = current_exercise_info(selected_exercise, "c")

    exercises_overview = custom_session_exercises_overview() if today_session else []

    # Kg/Lbs/Other toggle above the weight column - defaults to whatever unit
    # this exercise was last logged in.
    default_unit = last_used_unit_for_exercise(selected_exercise)

    return render_template(
        "intuitive_training.html",
        today=DATE,
        year=YEAR,
        today_session = today_session,
        saved_exercises = saved_exercises,
        selected_exercise = selected_exercise,
        sets_for_jinja = sets_for_jinja,
        set_gaps=db_operations.set_gaps(sets_for_jinja) if current_user.show_set_gaps else {},
        placeholders= exercise_placeholders,
        preview = last_day,
        current_exercise_name = exercise_name_for_last_sets,
        exercises_overview = exercises_overview,
        default_unit = default_unit,
    )

@app.errorhandler(404)
def page_not_found(e):
    # I need to put this date variables into function, too many repetiotions
    NOW = datetime.now()
    DATE = NOW.strftime("%d%m%Y")
    YEAR = NOW.strftime("%Y")

    return render_template(
        '404.html',
        today=DATE,
        year=YEAR,
    ), 404

if __name__ == "__main__":
    with app.app_context():
        db.create_all()
    app.run(debug=True) # Delete this before pushing
