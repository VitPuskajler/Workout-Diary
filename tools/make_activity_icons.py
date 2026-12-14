"""Generate the stick-figure activity icons (workout_management/activities.py)
into static/icons/activities/<key>.svg, and the moving ones into anim/.

The same figures as the exercise icons (tools/make_exercise_icons.py, whose
render() draws them): a 64x64 box, the body dark, gear grey, what is moved
or hit orange. Each icon has an end pose - the moving one goes between the
two, point for point, so a stroke has the same number of points in both.

Strokes: ("b", points) body, ("h", (x, y)) head, ("e", points) gear,
("w", points) orange line, ("f", (x, y, r)) orange ball, ("g", (x, y, r))
grey ring, ("p", d, kind) a raw path.

    python tools/make_activity_icons.py
"""
import os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from make_exercise_icons import render, moved, shifted  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "static", "icons", "activities")

FLOOR = ("e", [(6, 60), (58, 60)])

ICONS, ENDS = {}, {}

# ---- running: mid-stride, leaning in; the end pose is the other stride.
ICONS["run"] = [
    ("h", (38, 9)),
    ("b", [(36, 17), (30, 34)]),                          # torso
    ("b", [(35, 20), (42, 28), (49, 23)]),                # front arm
    ("b", [(35, 20), (27, 26), (23, 34)]),                # back arm
    ("b", [(30, 34), (41, 40), (38, 52)]),                # front leg
    ("b", [(30, 34), (24, 45), (13, 49)]),                # back leg
]
ENDS["run"] = moved(ICONS["run"], {                   # the other stride
    2: ("b", [(35, 20), (27, 26), (23, 34)]),
    3: ("b", [(35, 20), (42, 28), (49, 23)]),
    4: ("b", [(30, 34), (24, 45), (13, 49)]),
    5: ("b", [(30, 34), (41, 40), (38, 52)]),
})

# ---- swimming: freestyle on the water, one arm reaching, one over.
WATER = ("p", "M4 45 q5 -4 10 0 t10 0 t10 0 t10 0 t10 0 t10 0", "e")
ICONS["swim"] = [
    WATER,
    ("h", (12, 35)),
    ("b", [(19, 39), (42, 40)]),                          # body
    ("b", [(42, 40), (52, 40), (60, 37)]),                # legs
    ("b", [(42, 40), (52, 42), (59, 45)]),
    ("b", [(20, 39), (12, 44), (3, 43)]),                 # arm reaching ahead
    ("b", [(20, 39), (29, 27), (17, 24)]),                # arm over the water
]
ENDS["swim"] = moved(ICONS["swim"], {
    1: ("h", (12, 37)),
    3: ("b", [(42, 40), (52, 42), (60, 44)]),
    4: ("b", [(42, 40), (52, 40), (59, 37)]),
    5: ("b", [(20, 39), (28, 46), (37, 47)]),
    6: ("b", [(20, 39), (17, 28), (6, 29)]),
})

# ---- cycling: the bike in grey, the rider pedalling.
BIKE = [
    ("g", (14, 48, 10)), ("g", (50, 48, 10)),
    ("e", [(14, 48), (30, 48), (44, 30), (25, 30), (14, 48)]),   # frame
    ("e", [(25, 30), (30, 48)]),
    ("e", [(44, 30), (50, 48)]),                                  # fork
    ("e", [(44, 30), (45, 24), (50, 24)]),                        # handlebar
    ("e", [(20, 26), (28, 26)]),                                  # saddle
]
ICONS["bike"] = BIKE + [
    ("h", (44, 10)),
    ("b", [(25, 24), (39, 15)]),                          # torso
    ("b", [(39, 16), (45, 21), (49, 24)]),                # arm
    ("b", [(25, 24), (37, 34), (36, 47)]),                # front leg, pedal down
    ("b", [(25, 24), (32, 37), (24, 46)]),
]
ENDS["bike"] = moved(ICONS["bike"], {
    9: ("b", [(25, 24), (38, 31), (34, 42)]),
    10: ("b", [(25, 24), (36, 35), (29, 52)]),
})

# ---- walking / hiking: a walker with a backpack and a pole.
ICONS["hike"] = [
    FLOOR,
    ("p", "M23 20 h5 v15 h-5 q-2 0 -2 -2 v-11 q0 -2 2 -2 z", "w"),  # backpack
    ("h", (32, 10)),
    ("b", [(30, 18), (29, 37)]),
    ("b", [(30, 21), (36, 29), (42, 30)]),                # arm with the pole
    ("e", [(43, 22), (46, 58)]),                          # pole
    ("b", [(29, 37), (35, 47), (38, 58)]),
    ("b", [(29, 37), (25, 48), (20, 58)]),
]
ENDS["hike"] = moved(ICONS["hike"], {
    4: ("b", [(30, 21), (34, 30), (39, 32)]),
    5: ("e", [(40, 24), (38, 58)]),
    6: ("b", [(29, 37), (25, 48), (20, 58)]),            # the other step
    7: ("b", [(29, 37), (35, 47), (38, 58)]),
})

# ---- climbing: from the side, on the wall, reaching for the next hold.
WALL = [("e", [(55, 2), (55, 62)]),
        ("f", (51, 9, 3)), ("f", (51, 26, 3)), ("f", (51, 47, 3)), ("f", (51, 57, 3))]
ICONS["climb"] = WALL + [
    ("h", (29, 18)),
    ("b", [(28, 25), (24, 42)]),
    ("b", [(29, 27), (39, 18), (47, 10)]),                # hand on the high hold
    ("b", [(29, 27), (39, 31), (47, 27)]),                # hand on the low hold
    ("b", [(24, 42), (37, 40), (47, 46)]),                # foot high
    ("b", [(24, 42), (31, 52), (47, 57)]),                # foot low
]
ENDS["climb"] = moved(ICONS["climb"], {                   # up, the low hand to the top
    5: ("h", (32, 13)),
    6: ("b", [(31, 20), (27, 37)]),
    7: ("b", [(32, 22), (40, 16), (47, 10)]),
    8: ("b", [(32, 22), (39, 12), (47, 8)]),
    9: ("b", [(27, 37), (39, 36), (47, 46)]),
    10: ("b", [(27, 37), (35, 47), (47, 46)]),
})

# ---- skating: low, pushing off to the side and back, boots on blades.
ICONS["skate"] = [
    ("e", [(28, 60), (42, 60), (45, 57)]),                # blade under the front boot
    ("e", [(1, 58), (12, 61), (15, 59)]),
    ("h", (42, 13)),
    ("b", [(37, 19), (23, 31)]),                          # torso, bent forward
    ("b", [(36, 20), (44, 28), (51, 31)]),                # front arm
    ("b", [(36, 20), (26, 19), (16, 15)]),                # back arm
    ("b", [(23, 31), (35, 40), (34, 50)]),                # bent front leg
    ("b", [(23, 31), (14, 41), (7, 50)]),                 # leg pushing off
    ("b", [(34, 50), (33, 56), (41, 56)]),                # boots
    ("b", [(7, 50), (4, 55), (12, 57)]),
]
ENDS["skate"] = moved(ICONS["skate"], {
    1: ("e", [(15, 58), (27, 59), (30, 57)]),
    4: ("b", [(36, 20), (31, 28), (25, 31)]),
    5: ("b", [(36, 20), (44, 16), (52, 14)]),
    7: ("b", [(23, 31), (23, 42), (20, 50)]),
    9: ("b", [(20, 50), (18, 54), (26, 55)]),
})

# ---- skiing: the downhill tuck - skis with their tips up, the poles under
# the arms pointing back.
ICONS["ski"] = [
    ("e", [(4, 38), (50, 55), (56, 52)]),                 # skis
    ("e", [(45, 27), (13, 17)]),                          # poles, under the arm
    ("h", (44, 15)),
    ("b", [(38, 21), (22, 31)]),                          # torso, low
    ("b", [(37, 22), (42, 31), (46, 27)]),                # arms, hands in front
    ("b", [(22, 31), (36, 37), (29, 47)]),                # legs bent
    ("b", [(22, 31), (33, 40), (25, 46)]),
]
ENDS["ski"] = moved(ICONS["ski"], {                       # up out of the tuck
    1: ("e", [(45, 22), (14, 11)]),
    2: ("h", (42, 9)),
    3: ("b", [(37, 16), (24, 29)]),
    4: ("b", [(36, 17), (42, 26), (46, 22)]),
    5: ("b", [(24, 29), (35, 36), (29, 47)]),
    6: ("b", [(24, 29), (32, 38), (25, 46)]),
})

# ---- rowing: on the rowing machine, from the finish to the catch.
ICONS["row"] = [
    ("e", [(4, 56), (56, 56)]),                           # rail
    ("g", (52, 42, 7)),                                   # flywheel
    ("e", [(44, 44), (44, 56)]),                          # foot plate
    ("e", [(23, 38), (52, 42)]),                          # chain
    ("w", [(12, 51), (22, 51)]),                          # seat
    ("h", (9, 23)),
    ("b", [(17, 48), (12, 30)]),                          # torso, leaning back
    ("b", [(12, 31), (14, 39), (23, 38)]),                # arms to the chest
    ("b", [(17, 48), (31, 44), (44, 50)]),                # legs straight
]
ENDS["row"] = moved(ICONS["row"], {
    3: ("e", [(42, 39), (52, 42)]),
    4: ("w", [(26, 51), (36, 51)]),
    5: ("h", (39, 20)),
    6: ("b", [(30, 48), (35, 28)]),
    7: ("b", [(35, 29), (38, 34), (42, 39)]),
    8: ("b", [(30, 48), (40, 31), (44, 50)]),
})

# ---- team sports: the kicking foot at the ball, wound up in the end pose.
ICONS["team"] = [
    FLOOR,
    ("f", (49, 54, 5)),                                   # ball
    ("h", (22, 9)),
    ("b", [(22, 17), (21, 36)]),
    ("b", [(22, 20), (13, 26), (7, 31)]),
    ("b", [(22, 20), (31, 23), (37, 20)]),
    ("b", [(21, 36), (19, 47), (17, 59)]),                # standing leg
    ("b", [(21, 36), (32, 44), (42, 53)]),                # kicking leg, at the ball
]
ENDS["team"] = moved(ICONS["team"], {
    4: ("b", [(22, 20), (14, 25), (8, 23)]),
    5: ("b", [(22, 20), (29, 27), (33, 31)]),
    7: ("b", [(21, 36), (14, 46), (7, 43)]),
})

# ---- racket sports: the racket swung through the ball.
def racket(x, y, dx, dy):
    """Handle from the hand at (x, y) towards (dx, dy) (a unit vector), the
    oval head beyond it."""
    import math
    hx, hy = x + 5 * dx, y + 5 * dy
    cx, cy = hx + 6.5 * dx, hy + 6.5 * dy
    px, py = -dy, dx
    head = []
    for i in range(13):
        a = 2 * math.pi * i / 12
        u, v = 6.5 * math.cos(a), 4.8 * math.sin(a)
        head.append((round(cx + u * dx + v * px, 1), round(cy + u * dy + v * py, 1)))
    return [("e", [(x, y), (hx, hy)]), ("e", head)]


ICONS["racket"] = [
    FLOOR,
    ("f", (55, 30, 3)),                                   # ball
    *racket(15, 21, -.55, -.83),                                      # racket back, ready
    ("h", (30, 10)),
    ("b", [(30, 18), (29, 37)]),
    ("b", [(30, 21), (23, 24), (15, 21)]),                # racket arm, back
    ("b", [(30, 21), (37, 26), (42, 24)]),
    ("b", [(29, 37), (37, 46), (40, 58)]),
    ("b", [(29, 37), (24, 47), (19, 58)]),
]
ENDS["racket"] = moved(ICONS["racket"], {
    1: ("f", (60, 24, 3)),
    2: racket(43, 26, 1, 0),
    6: ("b", [(30, 21), (37, 27), (43, 26)]),
    7: ("b", [(30, 21), (25, 27), (22, 32)]),
})

# ---- combat sports: in the ring, in guard, the front hand jabbing.
ICONS["combat"] = [
    ("e", [(4, 20), (4, 60)]),                            # corner post
    ("e", [(4, 28), (62, 28)]),                           # ropes
    ("e", [(4, 40), (62, 40)]),
    FLOOR,
    ("h", (31, 11)),
    ("b", [(30, 19), (28, 37)]),
    ("b", [(30, 21), (25, 29), (33, 22)]),                # rear hand at the chin
    ("f", (36, 19, 5.2)),
    ("b", [(30, 21), (38, 29), (44, 24)]),                # front hand in guard
    ("f", (48, 22, 5.2)),
    ("b", [(28, 37), (37, 47), (40, 58)]),
    ("b", [(28, 37), (22, 48), (17, 58)]),
]
ENDS["combat"] = moved(ICONS["combat"], {
    8: ("b", [(30, 21), (40, 21), (50, 20)]),
    9: ("f", (55, 20, 5.2)),
})

# ---- group classes / dance: arms up, a kick, the music.
NOTE = [("p", "M48 20 V8 L57 6 V18", "w"), ("f", (46, 21, 2.6)), ("f", (55, 19, 2.6))]
ICONS["group"] = NOTE + [
    ("h", (28, 13)),
    ("b", [(28, 21), (28, 39)]),
    ("b", [(28, 23), (20, 17), (16, 8)]),
    ("b", [(28, 23), (36, 18), (40, 10)]),
    ("b", [(28, 39), (24, 49), (24, 59)]),
    ("b", [(28, 39), (37, 44), (46, 42)]),                # leg kicked out
]
ENDS["group"] = moved(ICONS["group"], {
    5: ("b", [(28, 23), (18, 22), (10, 18)]),
    6: ("b", [(28, 23), (38, 22), (44, 27)]),
    7: ("b", [(28, 39), (20, 46), (12, 46)]),
    8: ("b", [(28, 39), (32, 49), (32, 59)]),
})

# ---- yoga / mobility: warrior II on a mat - the arms come down and the
# knee straightens in the end pose.
ICONS["yoga"] = [
    ("e", [(4, 60), (60, 60)]),                           # mat
    ("h", (31, 13)),
    ("b", [(30, 20), (30, 38)]),
    ("b", [(30, 23), (18, 23), (5, 23)]),                 # arms straight out
    ("b", [(30, 23), (42, 23), (55, 23)]),
    ("b", [(30, 38), (44, 44), (45, 59)]),                # front knee bent
    ("b", [(30, 38), (19, 48), (9, 59)]),                 # back leg straight
]
ENDS["yoga"] = moved(ICONS["yoga"], {
    1: ("h", (29, 9)),
    2: ("b", [(28, 16), (28, 34)]),
    3: ("b", [(28, 19), (22, 27), (18, 34)]),
    4: ("b", [(28, 19), (34, 27), (38, 34)]),
    5: ("b", [(28, 34), (37, 46), (45, 59)]),
    6: ("b", [(28, 34), (18, 46), (9, 59)]),
})

# ---- other: a jumping jack - any movement at all.
ICONS["other"] = [
    FLOOR,
    ("h", (32, 12)),
    ("b", [(32, 20), (32, 38)]),
    ("b", [(32, 22), (24, 15), (18, 6)]),
    ("b", [(32, 22), (40, 15), (46, 6)]),
    ("b", [(32, 38), (26, 48), (20, 57)]),
    ("b", [(32, 38), (38, 48), (44, 57)]),
]
ENDS["other"] = moved(ICONS["other"], {
    3: ("b", [(32, 22), (27, 30), (26, 39)]),
    4: ("b", [(32, 22), (37, 30), (38, 39)]),
    5: ("b", [(32, 38), (30, 48), (29, 58)]),
    6: ("b", [(32, 38), (34, 48), (35, 58)]),
})


# Running and dancing on the ground too, like the rest of the set.
ICONS["run"], ENDS["run"] = ([FLOOR] + shifted(ICONS["run"], 0, 6), [FLOOR] + shifted(ENDS["run"], 0, 6))
ICONS["group"], ENDS["group"] = [FLOOR] + ICONS["group"], [FLOOR] + ENDS["group"]


def main():
    from workout_management.activities import ACTIVITIES   # noqa: E402
    missing = [a["key"] for a in ACTIVITIES if a["key"] not in ICONS]
    if missing:
        raise SystemExit(f"no drawing for: {', '.join(missing)}")
    anim = os.path.join(OUT, "anim")
    os.makedirs(anim, exist_ok=True)
    total = 0
    for key, strokes in ICONS.items():
        for folder, svg in ((OUT, render(strokes)), (anim, render(strokes, ENDS[key]))):
            with open(os.path.join(folder, key + ".svg"), "w", encoding="utf-8", newline="") as f:
                f.write(svg)
            total += len(svg.encode())
    print(f"{len(ICONS)} activity icons, still + moving, {total} bytes")


if __name__ == "__main__":
    sys.path.insert(0, ROOT)
    main()
