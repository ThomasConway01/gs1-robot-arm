#!/usr/bin/env python3
"""
Robot Arm — Gesture Console (+ Record Mode)
=============================================

Three ways to move the arm, all sharing one dead-reckoning position (Klipper's
manual_stepper has no readback, so this process owns the reference — same
approach as the original velocity console):

  1. Gesture playback — press a named button, play a pre-authored/recorded
     keyframe sequence (synchronized absolute moves across all 3 joints).
  2. Manual jog — hold a directional control, continuous velocity jogging
     (ported from the original velocity console's chunked-move planner).
  3. Record mode — jog manually while sampling position; stop, decimate the
     raw trajectory into keyframes, save it as a new named gesture. Bad
     hand-authored presets can also be deleted from the grid.

Jogging and gesture playback are mutually exclusive: starting one cancels
the other. Run this anywhere that can reach the Pi's Moonraker — it does
not need to run on the Pi itself (though it's deployed there normally).
"""

import json
import math
import os
import threading
import time
import urllib.error
import urllib.request

from flask import Flask, Response, jsonify, request

import bt_control
import gestures_store
from gestures import HOME

# --------------------------------------------------------------------- config

MOONRAKER_URL = os.environ.get("MOONRAKER_URL", "http://127.0.0.1:7125")

JOINTS = ["joint1", "joint2", "joint3"]

TICK_S = 0.12
DEADMAN_S = 0.45
TARGET_QUEUE_S = 0.10
MIN_STEP_MM = 0.002
RESYNC_IDLE_S = 0.5
RECORD_MIN_DELTA_MM = 1.2     # keep a sample once any joint moves this far from the last kept one
RECORD_MAX_GAP_S = 0.6        # ...or this much time has passed (captures held poses)

DEFAULT_JOG_SPEED = 30.0
JOG_SPEED_LIMIT = 80.0
DEFAULT_ACCEL = 2000.0
ACCEL_MIN, ACCEL_MAX = 300.0, 6000.0

DEFAULT_AMP_SCALE = 0.5
DEFAULT_SPEED_SCALE = 1.0
MAX_POS_MM = 25.0

HTML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "templates", "index.html")

app = Flask(__name__)


# ------------------------------------------------------------------ moonraker

def _post(path, payload=None, timeout=6.0):
    url = MOONRAKER_URL + path
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get(path, timeout=4.0):
    with urllib.request.urlopen(MOONRAKER_URL + path, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def send_gcode(script, timeout=6.0):
    try:
        res = _post("/printer/gcode/script", {"script": script}, timeout)
        return True, res
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")
        try:
            msg = json.loads(body)["error"]["message"]
        except Exception:
            msg = body.strip() or str(e)
        return False, msg
    except Exception as e:                                # noqa: BLE001
        return False, str(e)


def printer_state():
    try:
        info = _get("/printer/info", timeout=3.0)["result"]
        return info.get("state", "unknown"), info.get("state_message", "")
    except Exception as e:                                # noqa: BLE001
        return "offline", str(e)


# ------------------------------------------------------------- motion planning

def plan_chunk(speed, accel, span):
    """Jog chunk planner (continuous velocity -> one trapezoid per tick)."""
    reachable = accel * span / 4.0
    speed = min(speed, reachable * 0.985)
    dist = speed * span
    disc = (accel * span) ** 2 - 4.0 * accel * dist
    if disc <= 0.0:
        v = accel * span / 2.0
    else:
        v = (accel * span - math.sqrt(disc)) / 2.0
    return dist, max(v, 0.05)


def plan_speed_for_distance(dist, accel, span):
    """Gesture keyframe planner (fixed distance -> speed that fits it in `span`)."""
    if dist <= 1e-6:
        return 0.0, span
    min_span = 2.0 * math.sqrt(dist / accel)
    span = max(span, min_span)
    disc = max((accel * span) ** 2 - 4.0 * accel * dist, 0.0)
    v = (accel * span - math.sqrt(disc)) / 2.0
    return max(v, 0.05), span


class ArmController:
    def __init__(self):
        self.lock = threading.Lock()
        self.pos = {j: 0.0 for j in JOINTS}
        self.motors_on = False
        self.fault = ""
        self.klipper = "unknown"
        self.klipper_msg = ""
        self._state_checked = 0.0

        # jog state
        self.vel = {j: 0.0 for j in JOINTS}
        self.jog_speed = DEFAULT_JOG_SPEED
        self.accel = DEFAULT_ACCEL
        self.last_cmd = 0.0
        self.halted = False
        self.synced = set()
        self.last_active = {j: 0.0 for j in JOINTS}
        self.queue_ahead = 0.0

        # gesture playback state
        self.gestures, self.categories = gestures_store.build_runtime_library()
        self.amp_scale = DEFAULT_AMP_SCALE
        self.speed_scale = DEFAULT_SPEED_SCALE
        self.playing = None
        self.progress = 0.0
        self._cancel = threading.Event()
        self._play_lock = threading.Lock()

        # record mode state
        self.recording = False
        self.record_buffer = []           # list of (t_rel, j1, j2, j3)
        self._record_t0 = 0.0
        self._record_last_kept_t = 0.0
        self._record_last_kept_pos = None

        threading.Thread(target=self._run, name="motion", daemon=True).start()

    # -- status ------------------------------------------------------------

    def _refresh_printer_state(self, now):
        if now - self._state_checked < 2.0:
            return
        self._state_checked = now
        state, msg = printer_state()
        with self.lock:
            self.klipper = state
            self.klipper_msg = msg
            if state != "ready":
                self.motors_on = False
                if state in ("shutdown", "error", "offline"):
                    self.fault = msg or ("klipper %s" % state)
                    for j in JOINTS:
                        self.vel[j] = 0.0

    def snapshot(self):
        with self.lock:
            return {
                "pos": dict(self.pos),
                "vel": dict(self.vel),
                "motors": self.motors_on,
                "halted": self.halted,
                "fault": self.fault,
                "klipper": self.klipper,
                "klipper_message": self.klipper_msg,
                "jog_speed": self.jog_speed,
                "accel": self.accel,
                "amp_scale": self.amp_scale,
                "speed_scale": self.speed_scale,
                "playing": self.playing,
                "progress": self.progress,
                "recording": self.recording,
                "record_samples": len(self.record_buffer),
                "record_elapsed": (time.monotonic() - self._record_t0) if self.recording else 0.0,
            }

    def set_scale(self, amp_scale=None, speed_scale=None, accel=None, jog_speed=None):
        with self.lock:
            if amp_scale is not None:
                self.amp_scale = max(0.0, min(2.0, float(amp_scale)))
            if speed_scale is not None:
                self.speed_scale = max(0.2, min(3.0, float(speed_scale)))
            if accel is not None:
                self.accel = max(ACCEL_MIN, min(ACCEL_MAX, float(accel)))
            if jog_speed is not None:
                self.jog_speed = max(1.0, min(JOG_SPEED_LIMIT, float(jog_speed)))

    # -- motors / homing -----------------------------------------------------

    def ensure_motors_on(self):
        with self.lock:
            already = self.motors_on
        if already:
            return True, None
        script = "\n".join("MANUAL_STEPPER STEPPER=%s ENABLE=1" % j for j in JOINTS)
        ok, detail = send_gcode(script)
        if ok:
            with self.lock:
                self.motors_on = True
        return ok, detail

    def set_motors(self, on):
        self.stop_all()
        script = "\n".join("MANUAL_STEPPER STEPPER=%s ENABLE=%d" % (j, 1 if on else 0)
                           for j in JOINTS)
        ok, detail = send_gcode(script)
        if ok:
            with self.lock:
                self.motors_on = on
                if not on:
                    self.synced.clear()
        return ok, detail

    def zero_all(self):
        self.stop_all()
        time.sleep(TICK_S * 2)
        script = "\n".join("MANUAL_STEPPER STEPPER=%s SET_POSITION=0" % j for j in JOINTS)
        ok, detail = send_gcode(script)
        if ok:
            with self.lock:
                self.pos = {j: 0.0 for j in JOINTS}
                self.synced.update(JOINTS)
                for j in JOINTS:
                    self.last_active[j] = time.monotonic()
        else:
            with self.lock:
                self.synced.clear()
        return ok, detail

    def estop(self):
        self.stop_all()
        with self.lock:
            self.motors_on = False
            self.synced.clear()
        try:
            _post("/printer/emergency_stop", timeout=4.0)
            return True, None
        except Exception as e:                            # noqa: BLE001
            ok, _ = send_gcode("M112")
            return ok, str(e)

    def restart(self):
        self.stop_all()
        try:
            _post("/printer/firmware_restart", timeout=15.0)
            ok, err = True, None
        except Exception as e:                            # noqa: BLE001
            ok, err = False, str(e)
        with self.lock:
            self.pos = {j: 0.0 for j in JOINTS}
            self.motors_on = False
            self.synced.clear()
            self.fault = ""
        return ok, err

    def stop_all(self):
        """Cancels jog velocity AND any in-flight gesture playback."""
        with self.lock:
            for j in JOINTS:
                self.vel[j] = 0.0
            self.halted = True
        self._cancel.set()
        with self._play_lock:
            pass
        self._cancel.clear()
        with self.lock:
            self.playing = None
            self.progress = 0.0

    # -- jog -----------------------------------------------------------------

    def set_velocity(self, vel, jog_speed=None, accel=None):
        if self.playing:
            self._cancel.set()
            with self._play_lock:
                pass
            self._cancel.clear()
            with self.lock:
                self.playing = None
                self.progress = 0.0
        with self.lock:
            if jog_speed is not None:
                self.jog_speed = max(1.0, min(JOG_SPEED_LIMIT, float(jog_speed)))
            if accel is not None:
                self.accel = max(ACCEL_MIN, min(ACCEL_MAX, float(accel)))
            for j in JOINTS:
                v = vel.get(j, 0.0)
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    v = 0.0
                if v != v:
                    v = 0.0
                self.vel[j] = max(-1.0, min(1.0, v))
            self.last_cmd = time.monotonic()
            if any(self.vel.values()):
                self.halted = False

    def _run(self):
        """Continuous tick: sends jog chunks when vel is nonzero, and samples
        position for recording regardless (so pauses are captured too)."""
        next_at = time.monotonic()
        last = next_at
        while True:
            next_at += TICK_S
            delay = next_at - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_at = time.monotonic()

            now = time.monotonic()
            elapsed, last = now - last, now
            self._refresh_printer_state(now)

            with self.lock:
                if any(self.vel.values()) and now - self.last_cmd > DEADMAN_S:
                    for j in JOINTS:
                        self.vel[j] = 0.0
                    self.halted = True
                    self.fault = "deadman timeout - motion halted"

                active = {j: v for j, v in self.vel.items() if v != 0.0}
                jog_speed, accel = self.jog_speed, self.accel
                motors_on = self.motors_on
                ready = self.klipper == "ready"
                positions = dict(self.pos)
                stale = [j for j in active
                         if j not in self.synced
                         or now - self.last_active[j] > RESYNC_IDLE_S]

            self._sample_recording(positions)

            if not active or not ready:
                with self.lock:
                    self.queue_ahead = max(0.0, self.queue_ahead - elapsed)
                continue

            span = TICK_S + (TARGET_QUEUE_S - self.queue_ahead)
            span = max(TICK_S * 0.6, min(TICK_S * 1.7, span))

            lines = []
            if not motors_on:
                lines += ["MANUAL_STEPPER STEPPER=%s ENABLE=1" % j for j in JOINTS]
            lines += ["MANUAL_STEPPER STEPPER=%s SET_POSITION=%.4f"
                      % (j, positions[j]) for j in stale]

            moved = {}
            for j, v in active.items():
                dist, cmd_speed = plan_chunk(abs(v) * jog_speed, accel, span)
                if dist < MIN_STEP_MM:
                    continue
                target = positions[j] + math.copysign(dist, v)
                lines.append(
                    "MANUAL_STEPPER STEPPER=%s MOVE=%.4f SPEED=%.3f ACCEL=%.1f SYNC=0"
                    % (j, target, cmd_speed, accel)
                )
                moved[j] = target

            if not lines:
                continue

            ok, detail = send_gcode("\n".join(lines), timeout=5.0)

            with self.lock:
                if ok:
                    self.pos.update(moved)
                    self.synced.update(moved)
                    for j in moved:
                        self.last_active[j] = time.monotonic()
                    if not motors_on:
                        self.motors_on = True
                    self.fault = ""
                    self.queue_ahead = max(0.0, self.queue_ahead + span - elapsed)
                else:
                    for j in JOINTS:
                        self.vel[j] = 0.0
                    self.halted = True
                    self.queue_ahead = 0.0
                    self.fault = str(detail)[:200]
                    self.synced.clear()

    # -- record mode -----------------------------------------------------------

    def record_start(self):
        with self.lock:
            self.recording = True
            self.record_buffer = []
            self._record_t0 = time.monotonic()
            self._record_last_kept_t = 0.0
            self._record_last_kept_pos = dict(self.pos)
            self.record_buffer.append((0.0, self.pos["joint1"], self.pos["joint2"], self.pos["joint3"]))

    def _sample_recording(self, positions):
        with self.lock:
            if not self.recording:
                return
            t = time.monotonic() - self._record_t0
            last = self._record_last_kept_pos
            moved = last is None or any(
                abs(positions[j] - last[j]) > RECORD_MIN_DELTA_MM for j in JOINTS
            )
            gap = (t - self._record_last_kept_t) > RECORD_MAX_GAP_S
            if moved or gap:
                self.record_buffer.append((t, positions["joint1"], positions["joint2"], positions["joint3"]))
                self._record_last_kept_t = t
                self._record_last_kept_pos = dict(positions)

    def record_stop(self):
        with self.lock:
            self.recording = False
            return list(self.record_buffer)

    def record_discard(self):
        with self.lock:
            self.recording = False
            self.record_buffer = []

    def record_save(self, name, category, desc):
        with self.lock:
            self.recording = False
            raw = list(self.record_buffer)
            self.record_buffer = []
        if len(raw) < 2:
            return False, "not enough motion recorded"

        frames = []
        prev_t = 0.0
        for t, j1, j2, j3 in raw[1:]:
            dur = max(0.05, t - prev_t)
            frames.append((round(j1, 3), round(j2, 3), round(j3, 3), round(dur, 3)))
            prev_t = t

        gestures_store.add_gesture(name, category, frames, desc)
        with self.lock:
            self.gestures, self.categories = gestures_store.build_runtime_library()
        return True, {"keyframes": len(frames)}

    # -- gesture playback ------------------------------------------------------

    def play(self, name):
        with self.lock:
            if name not in self.gestures:
                return False, "unknown gesture"

        self.stop_all()
        ok, detail = self.ensure_motors_on()
        if not ok:
            with self.lock:
                self.fault = str(detail)
            return False, detail

        t = threading.Thread(target=self._play_thread, args=(name,), daemon=True)
        t.start()
        return True, None

    def _play_thread(self, name):
        with self._play_lock:
            with self.lock:
                if name not in self.gestures:
                    return
                frames = list(self.gestures[name]["frames"])
                amp_scale = self.amp_scale
                speed_scale = self.speed_scale
                accel = self.accel
                cur = dict(self.pos)

            if any(abs(cur[j]) > 1e-3 for j in JOINTS):
                frames = [HOME + (0.4,)] + frames
            if frames[-1][:3] != HOME:
                frames = frames + [HOME + (0.4,)]

            with self.lock:
                self.playing = name
                self.progress = 0.0

            total = len(frames)
            for i, (j1, j2, j3, dur) in enumerate(frames):
                if self._cancel.is_set():
                    break
                targets = {
                    "joint1": max(-MAX_POS_MM, min(MAX_POS_MM, j1 * amp_scale)),
                    "joint2": max(-MAX_POS_MM, min(MAX_POS_MM, j2 * amp_scale)),
                    "joint3": max(-MAX_POS_MM, min(MAX_POS_MM, j3 * amp_scale)),
                }
                span = max(0.03, dur / speed_scale)

                dists = {j: abs(targets[j] - cur[j]) for j in JOINTS}
                eff_span = span
                for j in JOINTS:
                    if dists[j] > 1e-6:
                        _, needed = plan_speed_for_distance(dists[j], accel, span)
                        eff_span = max(eff_span, needed)

                lines = []
                for j in JOINTS:
                    if dists[j] <= 1e-6:
                        continue
                    v, _ = plan_speed_for_distance(dists[j], accel, eff_span)
                    lines.append(
                        "MANUAL_STEPPER STEPPER=%s MOVE=%.4f SPEED=%.3f ACCEL=%.1f"
                        % (j, targets[j], v, accel)
                    )

                if lines:
                    ok, detail = send_gcode("\n".join(lines))
                    if not ok:
                        with self.lock:
                            self.fault = str(detail)[:200]
                        break
                    cur = targets

                with self.lock:
                    self.pos.update(cur)
                    self.synced.update(JOINTS)
                    for j in JOINTS:
                        self.last_active[j] = time.monotonic()
                    self.progress = (i + 1) / total

                time.sleep(eff_span)

            with self.lock:
                self.playing = None
                self.progress = 0.0

    def delete_gesture(self, name):
        with self.lock:
            exists = name in self.gestures
        if not exists:
            return False
        gestures_store.delete_gesture(name)
        with self.lock:
            self.gestures, self.categories = gestures_store.build_runtime_library()
        return True


motion = ArmController()


# ---------------------------------------------------------------- http routes

@app.route("/")
def index():
    try:
        with open(HTML_PATH, encoding="utf-8") as fh:
            html = fh.read()
    except OSError as e:
        return Response("UI template missing: %s" % e, status=500,
                        mimetype="text/plain")
    return Response(html, mimetype="text/html")


@app.route("/api/gestures")
def api_gestures():
    with motion.lock:
        out = [{"name": n, "category": g["category"], "desc": g["desc"]}
               for n, g in motion.gestures.items()]
        cats = list(motion.categories)
    return jsonify({"gestures": out, "categories": cats})


@app.route("/api/gesture/<path:name>", methods=["POST"])
def api_gesture(name):
    ok, err = motion.play(name)
    return jsonify({"ok": ok, "error": err, "state": motion.snapshot()})


@app.route("/api/gesture/<path:name>", methods=["DELETE"])
def api_gesture_delete(name):
    ok = motion.delete_gesture(name)
    return jsonify({"ok": ok, "state": motion.snapshot()})


@app.route("/api/state")
def api_state():
    return jsonify(motion.snapshot())


@app.route("/api/scale", methods=["POST"])
def api_scale():
    data = request.get_json(silent=True) or {}
    motion.set_scale(data.get("amp_scale"), data.get("speed_scale"),
                     data.get("accel"), data.get("jog_speed"))
    return jsonify(motion.snapshot())


@app.route("/api/jog/vel", methods=["POST"])
def api_jog_vel():
    data = request.get_json(silent=True) or {}
    motion.set_velocity(data.get("vel") or {}, data.get("jog_speed"), data.get("accel"))
    return jsonify(motion.snapshot())


@app.route("/api/stop", methods=["POST"])
def api_stop():
    motion.stop_all()
    return jsonify({"ok": True, "state": motion.snapshot()})


@app.route("/api/motors", methods=["POST"])
def api_motors():
    on = bool((request.get_json(silent=True) or {}).get("on", True))
    ok, detail = motion.set_motors(on)
    return jsonify({"ok": ok, "error": None if ok else str(detail),
                    "state": motion.snapshot()})


@app.route("/api/zero", methods=["POST"])
def api_zero():
    ok, detail = motion.zero_all()
    return jsonify({"ok": ok, "error": None if ok else str(detail),
                    "state": motion.snapshot()})


@app.route("/api/estop", methods=["POST"])
def api_estop():
    ok, err = motion.estop()
    return jsonify({"ok": ok, "error": err, "state": motion.snapshot()})


@app.route("/api/restart", methods=["POST"])
def api_restart():
    ok, err = motion.restart()
    return jsonify({"ok": ok, "error": err, "state": motion.snapshot()})


@app.route("/api/record/start", methods=["POST"])
def api_record_start():
    motion.record_start()
    return jsonify({"ok": True, "state": motion.snapshot()})


@app.route("/api/record/stop", methods=["POST"])
def api_record_stop():
    raw = motion.record_stop()
    return jsonify({"ok": True, "samples": len(raw), "state": motion.snapshot()})


@app.route("/api/record/discard", methods=["POST"])
def api_record_discard():
    motion.record_discard()
    return jsonify({"ok": True, "state": motion.snapshot()})


@app.route("/api/record/save", methods=["POST"])
def api_record_save():
    data = request.get_json(silent=True) or {}
    name = (data.get("name") or "").strip()
    category = (data.get("category") or "").strip()
    if not name:
        return jsonify({"ok": False, "error": "name required"}), 400
    ok, detail = motion.record_save(name, category, "recorded")
    return jsonify({"ok": ok, "detail": detail, "state": motion.snapshot()})


@app.route("/api/bt/scan", methods=["POST"])
def api_bt_scan():
    try:
        devices = bt_control.scan()
        return jsonify({"ok": True, "devices": devices})
    except Exception as e:                                # noqa: BLE001
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/bt/pair", methods=["POST"])
def api_bt_pair():
    mac = (request.get_json(silent=True) or {}).get("mac", "").strip()
    if not mac:
        return jsonify({"ok": False, "error": "no mac given"}), 400
    try:
        ok, log = bt_control.pair(mac)
        return jsonify({"ok": ok, "log": log})
    except Exception as e:                                # noqa: BLE001
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/gcode", methods=["POST"])
def api_gcode():
    script = (request.get_json(silent=True) or {}).get("script", "").strip()
    if not script:
        return jsonify({"ok": False, "error": "empty script"}), 400
    ok, detail = send_gcode(script)
    if "MANUAL_STEPPER" in script.upper() or "FORCE_MOVE" in script.upper():
        with motion.lock:
            motion.synced.clear()
    return jsonify({"ok": ok, "result": detail if ok else None,
                    "error": None if ok else str(detail),
                    "state": motion.snapshot()})


if __name__ == "__main__":
    print("Moonraker target: %s" % MOONRAKER_URL)
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
