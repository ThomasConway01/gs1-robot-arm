"""
User customization overlay on top of the built-in gestures.py library.

Keeps hand-authored presets (gestures.py, shipped with the app) separate
from what the user records/deletes at runtime (user_gestures.json, lives
next to app.py, survives redeploys since it's data not code).

Overlay shape:
    {"added": {name: {"category","frames","desc"}, ...}, "deleted": [name, ...]}
"""

import json
import os

from gestures import GESTURES as BUILTIN_GESTURES, CATEGORIES as BUILTIN_CATEGORIES

STORE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "user_gestures.json")
CUSTOM_CATEGORY = "Custom (Recorded)"


def _load_overlay():
    if not os.path.exists(STORE_PATH):
        return {"added": {}, "deleted": []}
    try:
        with open(STORE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        data.setdefault("added", {})
        data.setdefault("deleted", [])
        return data
    except Exception:                                     # noqa: BLE001
        return {"added": {}, "deleted": []}


def _save_overlay(data):
    tmp = STORE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, STORE_PATH)


def build_runtime_library():
    """Returns (gestures_dict, categories_list) = builtin, minus deletions, plus additions."""
    overlay = _load_overlay()
    gestures = {}
    for name, g in BUILTIN_GESTURES.items():
        if name in overlay["deleted"]:
            continue
        gestures[name] = dict(g)
    for name, g in overlay["added"].items():
        gestures[name] = {
            "category": g.get("category", CUSTOM_CATEGORY),
            "frames": [tuple(f) for f in g["frames"]],
            "desc": g.get("desc", "recorded"),
        }

    categories = list(BUILTIN_CATEGORIES)
    for g in gestures.values():
        if g["category"] not in categories:
            categories.append(g["category"])
    return gestures, categories


def add_gesture(name, category, frames, desc="recorded"):
    overlay = _load_overlay()
    overlay["added"][name] = {"category": category or CUSTOM_CATEGORY, "frames": frames, "desc": desc}
    if name in overlay["deleted"]:
        overlay["deleted"].remove(name)
    _save_overlay(overlay)


def delete_gesture(name):
    overlay = _load_overlay()
    if name in overlay["added"]:
        del overlay["added"][name]
    elif name in BUILTIN_GESTURES:
        if name not in overlay["deleted"]:
            overlay["deleted"].append(name)
    else:
        return False
    _save_overlay(overlay)
    return True
