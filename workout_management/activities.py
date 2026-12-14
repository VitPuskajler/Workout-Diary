"""Activities outside the gym - the catalog the Training Session picks from
on a plan day marked "Activity" (WorkoutPlan.kind), and the rules for what
each one records (ActivityEntry).

The catalog lives here, not in a table: it changes with the code, its
labels are translated like every other text, and a log row keeps only the
key ("run", "swim") - an unknown key still shows, as its own name.

Every activity records the time, how hard it felt (RPE 1-10, as for sets)
and a note. On top:
  distance   "km" or "m" - how it is shown and typed (swimming in metres,
             like the sports apps); always stored in metres
  elevation  metres climbed (cycling, hiking, skiing)
  climbs     routes/boulders done and the hardest grade (climbing)
  name       the user's own name for it ("other")

Every activity may also take the average and top heart rate, for the load
and recovery statistics later. Pace and speed are never stored - they come
from the time and the distance.

focus: the muscle groups it works, the same names as exercises.muscle_group;
cardio: whether it is endurance work - kept apart, as it is no muscle.
Both for the statistics later. Variants are the few kinds most people log;
anything else goes in the note.
"""


def _(text):
    """Marks a label for tools/check_translations.py; translated where shown."""
    return text


# Labels are English, translated where they are shown: _() in templates,
# activity_catalog() below for scripts. Order = the order on the page.
ACTIVITIES = [
    {"key": "run", "label": _("Running"), "distance": "km", "cardio": True,
     "variants": [("easy", _("Easy run")), ("tempo", _("Tempo")), ("intervals", _("Intervals / sprints")),
                  ("long", _("Long run")), ("trail", _("Trail")), ("treadmill", _("Treadmill"))],
     "focus": ["upper_legs", "lower_legs", "glutes"]},
    {"key": "swim", "label": _("Swimming"), "distance": "m", "cardio": True,
     "variants": [("freestyle", _("Freestyle")), ("breaststroke", _("Breaststroke")),
                  ("backstroke", _("Backstroke")), ("butterfly", _("Butterfly")), ("mixed", _("Mixed"))],
     "focus": ["back", "shoulders", "chest"]},
    {"key": "bike", "label": _("Cycling"), "distance": "km", "elevation": True, "cardio": True,
     "variants": [("road", _("Road")), ("mtb", _("Mountain bike")), ("indoor", _("Indoor / spinning"))],
     "focus": ["upper_legs", "lower_legs", "glutes"]},
    {"key": "hike", "label": _("Walking / hiking"), "distance": "km", "elevation": True, "cardio": True,
     "variants": [],
     "focus": ["upper_legs", "lower_legs", "glutes"]},
    {"key": "climb", "label": _("Climbing"), "climbs": True,
     "variants": [("boulder", _("Bouldering")), ("rope", _("Rope (top rope / lead)"))],
     "focus": ["back", "forearm", "biceps", "shoulders", "abs"]},
    {"key": "skate", "label": _("Skating"), "distance": "km", "cardio": True,
     "variants": [("inline", _("Inline")), ("ice", _("Ice"))],
     "focus": ["upper_legs", "glutes"]},
    {"key": "ski", "label": _("Skiing"), "distance": "km", "elevation": True, "cardio": True,
     "variants": [("downhill", _("Downhill")), ("cross_country", _("Cross-country")), ("touring", _("Ski touring"))],
     "focus": ["upper_legs", "glutes"]},
    {"key": "row", "label": _("Rowing"), "distance": "m", "cardio": True,
     "variants": [("indoor", _("Rowing machine")), ("water", _("On water"))],
     "focus": ["back", "upper_legs", "biceps"]},
    {"key": "team", "label": _("Team sports"), "cardio": True,
     "variants": [("football", _("Football")), ("basketball", _("Basketball")), ("volleyball", _("Volleyball")),
                  ("ice_hockey", _("Ice hockey")), ("floorball", _("Floorball"))],
     "focus": ["upper_legs", "lower_legs", "abs"]},
    {"key": "racket", "label": _("Racket sports"), "cardio": True,
     "variants": [("tennis", _("Tennis")), ("squash", _("Squash")), ("badminton", _("Badminton")),
                  ("padel", _("Padel")), ("table_tennis", _("Table tennis"))],
     "focus": ["shoulders", "forearm", "upper_legs"]},
    {"key": "combat", "label": _("Combat sports"), "cardio": True,
     "variants": [("boxing", _("Boxing")), ("kickboxing", _("Kickboxing")), ("grappling", _("BJJ / judo / wrestling"))],
     "focus": ["shoulders", "abs", "back"]},
    {"key": "group", "label": _("Group classes / dance"), "cardio": True,
     "variants": [("dance", _("Dance")), ("aerobics", _("Aerobics / Zumba")), ("hiit", _("HIIT / circuit"))],
     "focus": ["upper_legs", "glutes", "abs"]},
    {"key": "yoga", "label": _("Yoga / mobility"),
     "variants": [("yoga", _("Yoga")), ("mobility", _("Mobility / stretching")), ("pilates", _("Pilates"))],
     "focus": ["abs", "back", "shoulders", "upper_legs"]},
    {"key": "other", "label": _("Other"), "name": True,
     "variants": [], "focus": []},
]

ACTIVITY_BY_KEY = {a["key"]: a for a in ACTIVITIES}

# What a typed value may be - a typo is refused, not saved.
ACTIVITY_LIMITS = {
    "duration_s": (60, 24 * 3600),     # 1 min - 24 h
    "distance_m": (1, 1_000_000),      # up to 1000 km
    "elevation_m": (1, 20_000),
    "climbs": (1, 500),
    "rpe": (1, 10),
    "heart_rate": (30, 230),
}

# WorkoutPlan.kind for a plan day spent on an activity; NULL is a gym day.
ACTIVITY_DAY = "activity"


def activity(key):
    """The catalog entry for a key, or None."""
    return ACTIVITY_BY_KEY.get(key)


def variant_label(key, variant):
    """The (English) label of a variant, or None."""
    entry = ACTIVITY_BY_KEY.get(key)
    return entry and dict(entry["variants"]).get(variant)


def activity_catalog(translate):
    """The catalog for a page script, labels translated with translate()."""
    return [
        {
            "key": a["key"], "label": translate(a["label"]),
            "distance": a.get("distance"), "elevation": bool(a.get("elevation")),
            "climbs": bool(a.get("climbs")), "name": bool(a.get("name")), "cardio": bool(a.get("cardio")),
            "variants": [{"key": k, "label": translate(label)} for k, label in a["variants"]],
        }
        for a in ACTIVITIES
    ]


# --- Typed values ------------------------------------------------------------

def parse_number(text):
    """"12,5" / "12.5" / " 12 " -> 12.5; None for empty or not a number."""
    text = (text or "").strip().replace(",", ".").replace(" ", "")
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        return None
    return value if value == value and value not in (float("inf"), float("-inf")) else None


def to_metres(text, unit):
    """A typed distance in the activity's unit ("km" or "m") -> whole metres."""
    value = parse_number(text)
    if value is None:
        return None
    return int(round(value * 1000)) if unit == "km" else int(round(value))


# --- Shown values --------------------------------------------------------------

def format_duration(seconds):
    """3725 -> "1:02:05", 2700 -> "45:00"."""
    if not seconds:
        return ""
    h, rest = divmod(int(seconds), 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def format_distance(metres, unit, comma=True):
    """In the activity's unit: 5230 -> "5,23 km"; 1500 -> "1 500 m".
    comma: the decimal comma (Slovak, Czech) rather than the point."""
    if not metres:
        return ""
    if unit == "km":
        text = f"{metres / 1000:.2f}".rstrip("0").rstrip(".")
        return (text.replace(".", ",") if comma else text) + " km"
    return f"{metres:,}".replace(",", " ") + " m"


def format_pace(activity_key, seconds, metres, comma=True):
    """What the sports apps show next to a distance: min/km on foot, skates
    and skis; km/h on a bike; min/100 m swimming; min/500 m rowing. "" when
    there is not enough to go on."""
    if not seconds or not metres:
        return ""
    if activity_key == "bike":
        speed = f"{metres / 1000 / (seconds / 3600):.1f}"
        return (speed.replace(".", ",") if comma else speed) + " km/h"
    per = {"swim": 100, "row": 500}.get(activity_key, 1000)
    pace = seconds / (metres / per)
    m, s = divmod(int(round(pace)), 60)
    label = {100: "/100 m", 500: "/500 m"}.get(per, "/km")
    return f"{m}:{s:02d} {label}"
