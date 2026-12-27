"""
Gesture library — 3 joints only (no gripper/claw on this build).

    joint1 = base   -> yaw    (turn left / right)
    joint2 = shoulder -> pitch  (nod up / down, lean)
    joint3 = elbow  -> secondary pitch (adds curvature: bow, droop, lean)

Units match the existing velocity console: millimetres of `manual_stepper`
travel, which is a linear proxy for joint rotation (rotation_distance=40mm
per full turn -> 1mm ~= 9 degrees). Amplitudes below are conservative first
guesses, not measured limits — the app applies a global amplitude/speed
scale on top of these so they can be tuned from the UI without editing code.

Each gesture is a list of keyframes: (j1, j2, j3, duration_s), all as
ABSOLUTE targets from the (0,0,0) neutral pose. The player always starts
from neutral and returns to neutral at the end, so every gesture looks the
same regardless of what played before it.
"""

J1, J2, J3 = 0, 1, 2
HOME = (0.0, 0.0, 0.0)

GESTURES = {}


def add(name, category, frames, desc=""):
    GESTURES[name] = {"category": category, "frames": frames, "desc": desc}


def _osc(joint, amp, cycles, dur, base=HOME, decay=1.0):
    """Oscillate one joint +amp/-amp about base, `cycles` times, ending at base."""
    frames = []
    a = amp
    for i in range(cycles):
        p1 = list(base); p1[joint] = base[joint] + a
        p2 = list(base); p2[joint] = base[joint] - a
        frames.append((*p1, dur))
        frames.append((*p2, dur))
        a *= decay
    frames.append((*base, dur))
    return frames


def _hold(target, dur, back_dur=None, base=HOME):
    """Move to target, implicitly hold (duration IS the move+settle time), return."""
    return [(*target, dur), (*base, back_dur if back_dur is not None else dur)]


def _seq(*pts):
    """Explicit multi-point sequence, list of (j1,j2,j3,dur) tuples."""
    return list(pts)


# --------------------------------------------------------------- Affirm/Deny
add("Yes - Nod", "Affirm/Deny", _osc(J2, 5, 2, 0.28), "standard nod")
add("Yes - Big Nod", "Affirm/Deny", _osc(J2, 9, 2, 0.34), "emphatic nod")
add("Yes - Quick", "Affirm/Deny", _osc(J2, 4, 3, 0.15), "fast triple nod")
add("Yes - Slow Understanding", "Affirm/Deny", _osc(J2, 6, 1, 0.6), "single slow nod")
add("Yes - Enthusiastic", "Affirm/Deny", _osc(J2, 8, 4, 0.13), "rapid excited nodding")
add("No - Shake", "Affirm/Deny", _osc(J1, 6, 2, 0.26), "standard head shake")
add("No - Big Shake", "Affirm/Deny", _osc(J1, 10, 3, 0.22), "emphatic shake")
add("No - Slow Refusal", "Affirm/Deny", _osc(J1, 7, 1, 0.55), "single slow no")
add("No - Sharp", "Affirm/Deny", _osc(J1, 5, 4, 0.11), "quick sharp no")
add("Maybe - Waver", "Affirm/Deny", _osc(J3, 5, 2, 0.3), "uncertain side-lean waver")

# ----------------------------------------------------------------- Greeting
add("Wave", "Greeting", _osc(J1, 8, 3, 0.18), "quick yaw wag, stands in for a wave")
add("Bow", "Greeting", _seq((0, -8, -6, 0.5), HOME + (0.5,)), "polite bow")
add("Deep Bow", "Greeting", _seq((0, -14, -10, 0.7), HOME + (0.6,)), "formal deep bow")
add("Salute", "Greeting", _seq((0, 6, 4, 0.35), (0, 6, 4, 0.3), HOME + (0.4,)), "hold a proud tilt")
add("Hello Perk", "Greeting", _seq((0, 6, 0, 0.25), HOME + (0.3,)), "quick perk up")
add("Goodbye Wave", "Greeting", _osc(J1, 7, 2, 0.22, decay=0.8), "fading wave-off")

# ------------------------------------------------------------------ Emotion
add("Shrug", "Emotion", _seq((0, -4, 6, 0.3), (0, -4, 6, 0.4), HOME + (0.35,)), "I dunno")
add("Confused", "Emotion", _osc(J3, 6, 2, 0.3), "puzzled side-tilt")
add("Thinking", "Emotion", _seq((0, 3, -4, 0.4), (0, 3, -4, 0.5), HOME + (0.4,)), "tilted pondering hold")
add("Curious Tilt", "Emotion", _seq((0, 2, 7, 0.35), HOME + (0.35,)), "curious head tilt")
add("Surprised", "Emotion", _seq((0, 9, 0, 0.12), HOME + (0.3,)), "sharp startled jolt up")
add("Shocked", "Emotion", _seq((0, 11, -3, 0.1), (0, 8, -3, 0.2), HOME + (0.35,)), "bigger recoiled jolt")
add("Excited Bounce", "Emotion", _osc(J2, 6, 4, 0.14), "bouncy excitement")
add("Happy Wiggle", "Emotion", _osc(J1, 4, 4, 0.13), "quick happy wiggle")
add("Sad Droop", "Emotion", _seq((0, -10, -4, 0.6), (0, -10, -4, 0.8), HOME + (0.6,)), "slow dejected droop")
add("Angry Shake", "Emotion", _osc(J1, 5, 5, 0.09), "fast tight angry shake")
add("Sleepy Nod", "Emotion", _seq((0, -3, 0, 0.5), (0, -6, 0, 0.7), (0, -2, 0, 0.4), HOME + (0.5,)), "nodding off")
add("Sleepy Droop", "Emotion", _seq((0, -9, -5, 1.0), HOME + (0.7,)), "slow sleepy sink")
add("Wake Up", "Emotion", _seq((0, -8, 0, 0.01), (0, 6, 0, 0.2), (0, 0, 0, 0.25)), "startled wake-up snap")
add("Yawn", "Emotion", _seq((0, -6, 5, 0.5), (0, -6, 5, 0.6), HOME + (0.5,)), "slow stretch-open yawn")
add("Sigh", "Emotion", _seq((0, -5, 0, 0.45), HOME + (0.55,)), "slow exhale droop")

# ------------------------------------------------------------ Attention/Idle
add("Look Left", "Attention/Idle", _hold((10, 0, 0), 0.4), "turn and hold left")
add("Look Right", "Attention/Idle", _hold((-10, 0, 0), 0.4), "turn and hold right")
add("Look Up", "Attention/Idle", _hold((0, 8, 0), 0.35), "tilt and hold up")
add("Look Down", "Attention/Idle", _hold((0, -8, 0), 0.35), "tilt and hold down")
add("Scan Room", "Attention/Idle", _seq((10, 0, 0, 0.5), (-10, 0, 0, 0.9), (0, 0, 0, 0.5)), "slow left-to-right scan")
add("Idle Sway", "Attention/Idle", _osc(J1, 3, 2, 0.9, decay=0.8), "gentle ambient sway")
add("Alert Perk Up", "Attention/Idle", _seq((0, 7, 2, 0.15), HOME + (0.4,)), "quick attentive perk")
add("Track Point", "Attention/Idle", _hold((6, 3, 0), 0.4), "turn toward a point of interest")

# --------------------------------------------------------------- Reaction
add("Celebrate", "Reaction", _seq((0, 10, 6, 0.16), (0, 2, -2, 0.16), (0, 10, 6, 0.16), HOME + (0.3,)), "double pump celebration")
add("Recoil", "Reaction", _seq((0, -3, -8, 0.1), HOME + (0.3,)), "flinch away")
add("Flinch", "Reaction", _seq((-4, -2, -5, 0.08), HOME + (0.25,)), "quick startled flinch")
add("Dizzy", "Reaction", _osc(J1, 6, 3, 0.2, decay=0.6), "wobbly dizzy spin-down")
add("Faint", "Reaction", _seq((0, -2, 3, 0.15), (0, -13, -8, 0.5), HOME + (0.9,)), "dramatic collapse and recover")
add("Point Forward", "Reaction", _hold((0, 4, 8), 0.3), "lean forward and point")
add("Beckon", "Reaction", _osc(J3, 6, 2, 0.22), "come-here beckoning motion")
add("Facepalm Lean", "Reaction", _seq((0, -9, -9, 0.35), (0, -9, -9, 0.5), HOME + (0.4,)), "exasperated lean-down")

# ---------------------------------------------------------------- Comedic
add("Sneeze", "Comedic", _seq((0, -2, 0, 0.08), (0, 8, 3, 0.06), (0, -3, -2, 0.2), HOME + (0.35,)), "wind-up and sneeze")
add("Hiccup", "Comedic", _seq((0, 4, 0, 0.06), HOME + (0.15,), (0, 3, 0, 0.06), HOME + (0.4,)), "double hiccup jolt")
add("Twitch", "Reaction", _seq((0, 0, 3, 0.05), HOME + (0.2,)), "small random twitch")
add("Glitch Stutter", "Comedic", _seq((3, 2, -3, 0.04), (-2, -3, 2, 0.04), (2, 1, -1, 0.04), HOME + (0.15,)), "robotic glitch stutter")
add("Power Up", "Comedic", _seq((0, -10, -6, 0.01), (0, 6, 3, 0.4), HOME + (0.3,)), "boot-up rise from low")
add("Power Down", "Comedic", _seq((0, 5, 3, 0.2), (0, -12, -8, 0.7)), "slow shutdown droop (stays down)")

# --------------------------------------------------------------- Utility
add("Home / Neutral", "Utility", [HOME + (0.5,)], "return to neutral pose")
add("Nod Once", "Utility", _osc(J2, 5, 1, 0.3), "single confirmation nod")
add("Test Sweep", "Utility",
    _seq((10, 0, 0, 0.5), (-10, 0, 0, 0.9), (0, 10, 0, 0.6), (0, -10, 0, 0.9),
         (0, 0, 10, 0.6), (0, 0, -10, 0.9), HOME + (0.6,)),
    "diagnostic full-range sweep, one joint at a time")
add("Calibration Wiggle", "Utility", _osc(J1, 2, 1, 0.3) + _osc(J2, 2, 1, 0.3) + _osc(J3, 2, 1, 0.3),
    "tiny per-joint wiggle to confirm direction/sign")

CATEGORIES = []
for g in GESTURES.values():
    if g["category"] not in CATEGORIES:
        CATEGORIES.append(g["category"])
