"""
Turns the robot arm base (joint1, yaw) and shoulder (joint2, pitch) so the camera keeps a
person centred horizontally and vertically (e.g. when they crouch down or jump up).

Motion goes through the existing arm console (robot_control/app.py, port 5000) and its
velocity-jog API, so that process stays the only owner of Klipper and of the dead-reckoned
joint positions. Its dead-man timer (0.45 s) halts all joints if this loop stalls or dies.

Control works in room angles, not image angles: each detection is combined with where the
base and shoulder were pointing when that frame was captured, giving the person's bearing
(yaw and pitch) from the arm. Both axes are driven towards that bearing so latency never
causes oscillation or overshoot.

Calibration nudges each joint a few full steps each way and measures how far the image shifts
(phase correlation). That gives both the turn direction and degrees per mm of joint travel
for yaw and pitch, so no gear ratio or motor polarity has to be known up front.
"""
from __future__ import annotations

import bisect
import json
import math
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import cv2
import numpy as np

GEAR_MM = 40.0 / 200.0  # one full motor step at rotation_distance 40 mm
TICK_S = 0.06
LOST_HOLD_S = 1.0       # keep the same target through short detection dropouts
# How far the physical arm trails a frame's capture timestamp, in commanded-position time:
# robot_control records pos at the END of each queued chunk (~0.15 s ahead of physical motion),
# plus USB webcam capture (~0.13 s) and YOLO decode/inference (~0.03 s).
POSE_LAG_S = 0.32
# Console jog settings while following. The console's chunked jog tops out at about
# accel * 0.12 s / 4, so accel (capped at 800 for joint1, 400 for joint2 by motion_limits.py)
# sets the real top speed. Pitch (joint2) stays just under its 20 mm/s ceiling to prevent slip.
FOLLOW_JOG_SPEED = 40.0  # mm/s, the console's maximum (joint1 ceiling)
FOLLOW_ACCEL = 800.0     # mm/s^2, joint1's anti-slip ceiling (joint2 capped at 400 by console)
PITCH_MAX_MM_S = 18.5    # mm/s, fast yet just below joint2's 20 mm/s anti-slip ceiling


class ArmFollower:
    def __init__(self, state, url: str, joint: str, cfg_path: Path, hfov: float,
                 kp: float, deadband: float, max_turn_speed: float, max_turn: float,
                 pitch_joint: str | None = "joint2", pitch_kp: float = 2.5,
                 pitch_deadband: float = 2.5, max_pitch_speed: float = 28.0,
                 max_pitch_up: float = 25.0, max_pitch_down: float = 28.0) -> None:
        self.state = state
        self.url = url.rstrip("/")
        self.joint = joint
        self.pitch_joint = pitch_joint or None
        self.cfg_path = cfg_path
        self.hfov = hfov
        self.kp = kp
        self.deadband = deadband
        self.max_turn_speed = max_turn_speed
        self.max_turn = max_turn
        self.pitch_kp = pitch_kp
        self.pitch_deadband = pitch_deadband
        self.max_pitch_speed = max_pitch_speed
        self.max_pitch_up = max_pitch_up
        self.max_pitch_down = max_pitch_down

        self.cfg = self._load_cfg()
        self.lock = threading.Lock()
        self.enabled = False
        self.pitch_enabled = bool(self.pitch_joint)
        self.busy: str | None = None
        self.firing = False
        self.target_id: int | None = None
        self.manual_lock = False
        self.last_seen = 0.0
        self.bearing_f: float | None = None        # target yaw direction relative to centre, deg
        self.pitch_bearing_f: float | None = None  # target pitch direction relative to level, deg
        self.err: float | None = None
        self.pitch_err: float | None = None
        self.moving = False
        self.pitch_moving = False
        self.vel = 0.0
        self.pitch_vel = 0.0
        self.status_text = "Off"
        self.arm_online = False
        self.arm: dict = {}
        self.saved_jog: dict | None = None   # console jog settings to restore when follow stops
        self.hist_t: list[float] = []        # commanded joint position history, for pose lookup
        self.hist_p: list[float] = []
        self.pitch_hist_t: list[float] = []
        self.pitch_hist_p: list[float] = []
        self.last_error = ""
        threading.Thread(target=self._loop, daemon=True, name="arm-follow").start()

    # ------------------------------------------------------------ config

    def _load_cfg(self) -> dict:
        try:
            return json.loads(self.cfg_path.read_text())
        except (OSError, ValueError):
            return {}

    def _save_cfg(self) -> None:
        self.cfg_path.write_text(json.dumps(self.cfg, indent=2))

    @property
    def calibrated(self) -> bool:
        return (bool(self.cfg.get("deg_per_mm")) and self.cfg.get("direction") in (1, -1)
                and "center_mm" in self.cfg)

    @property
    def pitch_calibrated(self) -> bool:
        return (bool(self.pitch_joint) and bool(self.cfg.get("pitch_deg_per_mm"))
                and self.cfg.get("pitch_direction") in (1, -1)
                and "pitch_center_mm" in self.cfg)

    # ------------------------------------------------------------ arm console HTTP

    def _req(self, path: str, payload: dict | None = None, timeout: float = 0.6) -> dict:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(self.url + path, data=data, method="POST" if data is not None else "GET",
                                     headers={"Content-Type": "application/json"} if data is not None else {})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:  # the console answers 400 with a JSON error body
            try:
                return json.loads(e.read())
            except ValueError:
                raise e from None

    def _send_vel(self, v_yaw: float, v_pitch: float = 0.0) -> bool:
        vel_map = {self.joint: v_yaw}
        if self.pitch_joint:
            vel_map[self.pitch_joint] = v_pitch
        body: dict = {"vel": vel_map}
        if self.saved_jog is not None:  # following: use the fast settings
            body.update(jog_speed=FOLLOW_JOG_SPEED, accel=FOLLOW_ACCEL)
        try:
            self._absorb(self._req("/api/jog/vel", body))
            return True
        except Exception as e:  # noqa: BLE001
            self.arm_online = False
            self.last_error = f"arm console: {e}"
            return False

    def _absorb(self, snap: dict) -> None:
        self.arm = snap
        self.arm_online = True
        now = time.monotonic()
        pos = snap.get("pos") or {}
        p = pos.get(self.joint)
        if p is not None:
            self.hist_t.append(now)
            self.hist_p.append(float(p))
            if len(self.hist_t) > 100:
                del self.hist_t[:50], self.hist_p[:50]
        if self.pitch_joint:
            p2 = pos.get(self.pitch_joint)
            if p2 is not None:
                self.pitch_hist_t.append(now)
                self.pitch_hist_p.append(float(p2))
                if len(self.pitch_hist_t) > 100:
                    del self.pitch_hist_t[:50], self.pitch_hist_p[:50]

    def _poll_arm(self) -> None:
        try:
            self._absorb(self._req("/api/state", timeout=1.0))
        except Exception as e:  # noqa: BLE001
            self.arm_online = False
            self.last_error = f"arm console: {e}"

    def _begin_fast(self) -> None:
        if self.saved_jog is None and self.arm:
            self.saved_jog = {"jog_speed": self.arm.get("jog_speed"), "accel": self.arm.get("accel")}

    def _end_fast(self) -> None:
        saved, self.saved_jog = self.saved_jog, None
        if saved and saved.get("jog_speed") is not None:
            try:
                self._absorb(self._req("/api/scale", saved))
            except Exception as e:  # noqa: BLE001
                self.last_error = f"could not restore console jog settings: {e}"

    def _pos(self, joint: str | None = None) -> float | None:
        j = joint or self.joint
        p = (self.arm.get("pos") or {}).get(j)
        return float(p) if p is not None else None

    def _pos_at(self, t: float, pitch: bool = False) -> float | None:
        """Commanded joint position as it was at monotonic time t."""
        ht = self.pitch_hist_t if pitch else self.hist_t
        hp = self.pitch_hist_p if pitch else self.hist_p
        if not ht:
            return None
        i = bisect.bisect_right(ht, t) - 1
        return hp[max(i, 0)]

    def _to_deg(self, pos_mm: float) -> float:
        return (pos_mm - self.cfg["center_mm"]) * self.cfg["deg_per_mm"] * self.cfg["direction"]

    def _to_pitch_deg(self, pos_mm: float) -> float:
        return (pos_mm - self.cfg["pitch_center_mm"]) * self.cfg["pitch_deg_per_mm"] * self.cfg["pitch_direction"]

    def turn_deg(self) -> float | None:
        """Base angle relative to the saved centre, + = turned towards image-right."""
        pos = self._pos(self.joint)
        return self._to_deg(pos) if pos is not None and self.calibrated else None

    def pitch_deg(self) -> float | None:
        """Shoulder pitch angle relative to the saved level centre, + = tilted up, - = tilted down."""
        if not self.pitch_calibrated:
            return None
        pos = self._pos(self.pitch_joint)
        return self._to_pitch_deg(pos) if pos is not None else None

    # ------------------------------------------------------------ control loop

    def _pick_target(self, people: list[dict], now: float) -> dict | None:
        ids = {p["id"]: p for p in people if p["id"] is not None}
        if self.target_id in ids:
            self.last_seen = now
            return ids[self.target_id]
        if self.target_id is not None and now - self.last_seen < (3.0 if self.manual_lock else LOST_HOLD_S):
            return None  # briefly lost: hold still and wait for it to come back
        self.manual_lock = False
        if not ids:
            self.target_id = None
            return None
        # nearest person = biggest box
        best = max(ids.values(), key=lambda p: (p["box"][2] - p["box"][0]) * (p["box"][3] - p["box"][1]))
        self.target_id, self.last_seen, self.bearing_f, self.pitch_bearing_f = best["id"], now, None, None
        return best

    def _compute(self, now: float) -> tuple[float, float, str]:
        snap = self.state.snap
        if not snap.get("connected") or time.time() - snap.get("time", 0) > 0.6:
            return 0.0, 0.0, "Camera not live"
        if not self.arm_online:
            return 0.0, 0.0, "Arm console offline"
        if self.arm.get("klipper") != "ready":
            return 0.0, 0.0, f"Klipper {self.arm.get('klipper', '?')}"
        if not self.calibrated:
            return 0.0, 0.0, "Needs calibration"

        target = self._pick_target(snap.get("people", []), now)
        if target is None:
            self.bearing_f, self.err, self.moving = None, None, False
            self.pitch_bearing_f, self.pitch_err, self.pitch_moving = None, None, False
            return 0.0, 0.0, "Waiting for target to reappear" if self.target_id is not None else "Looking for someone"

        frame_t = snap.get("frame_t", now) - POSE_LAG_S
        pos_now = self._pos(self.joint)
        pos_then = self._pos_at(frame_t, pitch=False)
        if pos_now is None or pos_then is None:
            return 0.0, 0.0, "Arm position unknown"

        # person's yaw bearing from the arm = where the base pointed at capture + where they were in the image
        bearing = self._to_deg(pos_then) + target["yaw"]
        self.bearing_f = bearing if self.bearing_f is None else self.bearing_f + 0.65 * (bearing - self.bearing_f)
        goal = max(-self.max_turn, min(self.max_turn, self.bearing_f)) if self.max_turn > 0 else self.bearing_f
        e = goal - self._to_deg(pos_now)
        self.err = e
        label = f"Following #{target['id']}"

        v_yaw = 0.0
        if self.max_turn > 0 and goal != self.bearing_f and abs(e) < self.deadband:
            self.moving = False
            label = f"At turn limit ({self.max_turn:.0f}°)"
        elif abs(e) < (self.deadband * 0.45 if self.moving else self.deadband):
            self.moving = False
        else:
            self.moving = True
            turn = max(-self.max_turn_speed, min(self.max_turn_speed, self.kp * e))  # deg/s
            mm_s = turn / self.cfg["deg_per_mm"] * self.cfg["direction"]
            v_yaw = max(-1.0, min(1.0, mm_s / FOLLOW_JOG_SPEED))

        # person's pitch bearing from the arm = shoulder pitch at capture + vertical angle in the image
        v_pitch = 0.0
        if self.pitch_enabled and self.pitch_calibrated and target.get("pitch") is not None:
            p_now = self._pos(self.pitch_joint)
            p_then = self._pos_at(frame_t, pitch=True)
            if p_now is not None and p_then is not None:
                p_bearing = self._to_pitch_deg(p_then) + target["pitch"]
                self.pitch_bearing_f = (
                    p_bearing if self.pitch_bearing_f is None
                    else self.pitch_bearing_f + 0.65 * (p_bearing - self.pitch_bearing_f)
                )
                p_goal = max(-self.max_pitch_down, min(self.max_pitch_up, self.pitch_bearing_f))
                ep = p_goal - self._to_pitch_deg(p_now)
                self.pitch_err = ep
                if p_goal != self.pitch_bearing_f and abs(ep) < self.pitch_deadband:
                    self.pitch_moving = False
                elif abs(ep) < (self.pitch_deadband * 0.45 if self.pitch_moving else self.pitch_deadband):
                    self.pitch_moving = False
                else:
                    self.pitch_moving = True
                    p_rate = max(-self.max_pitch_speed, min(self.max_pitch_speed, self.pitch_kp * ep))  # deg/s
                    p_mm_s = p_rate / self.cfg["pitch_deg_per_mm"] * self.cfg["pitch_direction"]
                    p_mm_s = max(-PITCH_MAX_MM_S, min(PITCH_MAX_MM_S, p_mm_s))
                    v_pitch = max(-1.0, min(1.0, p_mm_s / FOLLOW_JOG_SPEED))
        else:
            self.pitch_bearing_f, self.pitch_err, self.pitch_moving = None, None, False

        return v_yaw, v_pitch, label

    def _loop(self) -> None:
        next_poll, sent_motion, was_enabled = 0.0, False, False
        while True:
            time.sleep(TICK_S)
            now = time.monotonic()
            try:
                if now >= next_poll:
                    next_poll = now + 0.5
                    self._poll_arm()
                with self.lock:
                    enabled = self.enabled and not self.busy and not self.firing
                    busy = self.busy
                    firing = self.firing
                if enabled and not was_enabled:
                    self._begin_fast()
                elif not enabled and was_enabled:
                    if sent_motion:
                        self._send_vel(0.0, 0.0)
                        sent_motion = False
                    self._end_fast()
                was_enabled = enabled
                if not enabled:
                    self.vel, self.pitch_vel = 0.0, 0.0
                    self.moving, self.pitch_moving = False, False
                    if firing:
                        self.status_text = "Firing blaster…"
                    elif not busy:
                        self.status_text = "Off"
                    continue
                v_yaw, v_pitch, text = self._compute(now)
                self.status_text, self.vel, self.pitch_vel = text, v_yaw, v_pitch
                if v_yaw != 0.0 or v_pitch != 0.0 or sent_motion:  # keep dead-man fed while moving, then one explicit stop
                    ok = self._send_vel(v_yaw, v_pitch)
                    sent_motion = ok and (v_yaw != 0.0 or v_pitch != 0.0)
            except Exception as e:  # noqa: BLE001
                self.last_error = str(e)
                sent_motion = False

    # ------------------------------------------------------------ commands

    def set_firing(self, active: bool) -> None:
        """Pause base-tracking jogs while joint3 is executing a slow blaster cycle."""
        with self.lock:
            self.firing = active

    def set_enabled(self, on: bool) -> None:
        with self.lock:
            self.enabled = on
            self.target_id, self.manual_lock = None, False
            self.bearing_f, self.pitch_bearing_f = None, None

    def set_pitch_enabled(self, on: bool) -> None:
        with self.lock:
            self.pitch_enabled = bool(on) and bool(self.pitch_joint)
            self.pitch_bearing_f, self.pitch_err, self.pitch_moving = None, None, False

    def set_target(self, tid) -> None:
        with self.lock:
            self.target_id = int(tid) if tid is not None else None
            self.manual_lock = tid is not None
            self.last_seen = time.monotonic()
            self.bearing_f, self.pitch_bearing_f = None, None

    def stop(self) -> None:
        with self.lock:
            self.enabled = False
        try:
            self._absorb(self._req("/api/stop", {}))
        except Exception as e:  # noqa: BLE001
            self.last_error = f"arm console: {e}"

    def set_center(self) -> dict:
        self._poll_arm()
        pos = self._pos(self.joint)
        if pos is None:
            raise RuntimeError("arm position unknown (arm console offline?)")
        self.cfg["center_mm"] = pos
        if self.pitch_joint:
            p2 = self._pos(self.pitch_joint)
            if p2 is not None:
                self.cfg["pitch_center_mm"] = p2
        self._save_cfg()
        return self.status()

    def _gray(self, after: float) -> np.ndarray:
        """Grey, 640-wide copy of the first camera frame captured after `after` (monotonic)."""
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            with self.state.cond:
                frame, t = self.state.frame, self.state.frame_time
            if frame is not None and t >= after:
                h, w = frame.shape[:2]
                small = cv2.resize(frame, (640, round(640 * h / w)), interpolation=cv2.INTER_AREA)
                return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)
            time.sleep(0.02)
        raise RuntimeError("no camera frame")

    def _measure_axis(self, joint: str, gears: int, vertical: bool) -> tuple[float, int, list[dict]]:
        # Pre-load each direction by 6 steps before measuring so 3D-printed gear backlash
        # does not under-estimate deg_per_mm (net travel = +6 +g +g -6 -g -g = 0).
        preload = max(4, min(6, gears))
        seq = [(preload, False), (gears, True), (gears, True),
               (-preload, False), (-gears, True), (-gears, True)]
        samples = []
        for g, keep in seq:
            a = self._gray(time.monotonic() + 0.05) if keep else None
            r = self._req("/api/step", {"joint": joint, "gears": g}, timeout=15)
            if not r.get("ok"):
                raise RuntimeError(f"step failed on {joint}: {r.get('error')}")
            self._absorb(r.get("state", self.arm))
            time.sleep(0.85 if keep else 0.5)  # let the move finish and the image settle
            if not keep:
                continue
            b = self._gray(time.monotonic() + 0.05)
            win = cv2.createHanningWindow((a.shape[1], a.shape[0]), cv2.CV_32F)
            (dx, dy), response = cv2.phaseCorrelate(a, b, win)
            shift = dy if vertical else dx
            samples.append((g, shift, dx, dy, response))

        px_per_gear = float(np.mean([s / g for g, s, _, _, _ in samples]))
        spread = float(np.std([s / g for g, s, _, _, _ in samples]))
        axis_name = "pitch" if vertical else "yaw"
        if abs(px_per_gear) * gears < 4:
            raise RuntimeError(
                f"{axis_name} ({joint}) image barely moved ({px_per_gear * gears:+.1f} px for {gears} steps): "
                f"is the camera moving with {joint}?"
            )
        if spread > 0.45 * abs(px_per_gear):
            raise RuntimeError(
                f"{axis_name} ({joint}) inconsistent measurements (people moving in view?): "
                + ", ".join(f"{s / g:+.2f}" for g, s, _, _, _ in samples) + " px/step"
            )

        f_px = 320 / math.tan(math.radians(self.hfov) / 2)  # 640-wide analysis frames (square pixels: f_py == f_px)
        deg_per_mm = math.degrees(math.atan(abs(px_per_gear) / f_px)) / GEAR_MM
        # Yaw: +mm shifting scene left (dx < 0) means +mm turns camera right (+yaw).
        # Pitch: +mm shifting scene down (dy > 0) means +mm tilts camera up (+pitch).
        direction = (1 if px_per_gear > 0 else -1) if vertical else (1 if px_per_gear < 0 else -1)
        out_samples = [{"steps": g, "dx_px": round(dx, 2), "dy_px": round(dy, 2), "response": round(resp, 3)}
                       for g, _, dx, dy, resp in samples]
        return deg_per_mm, direction, out_samples

    def calibrate(self, gears: int = 10, axis: str = "both") -> dict:
        with self.lock:
            if self.busy:
                raise RuntimeError(f"already {self.busy}")
            self.enabled, self.busy = False, "calibrating"
        self.status_text = "Calibrating…"
        try:
            time.sleep(0.5)  # let the loop send its stop and restore jog settings
            result: dict = {"ok": True}
            if axis in ("both", "yaw"):
                self.status_text = "Calibrating base (yaw)…"
                deg_per_mm, direction, samples = self._measure_axis(self.joint, gears, vertical=False)
                self._poll_arm()
                px_avg = float(np.mean([s["dx_px"] / s["steps"] for s in samples]))
                self.cfg.update({
                    "joint": self.joint,
                    "deg_per_mm": round(deg_per_mm, 4),
                    "direction": direction,
                    "center_mm": self.cfg.get("center_mm", self._pos(self.joint)),
                    "px_per_step": round(px_avg, 3),
                    "calibrated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                })
                result["samples"] = samples

            if axis in ("both", "pitch") and self.pitch_joint:
                self.status_text = "Calibrating shoulder (pitch)…"
                try:
                    p_deg_per_mm, p_dir, p_samples = self._measure_axis(self.pitch_joint, gears, vertical=True)
                    self._poll_arm()
                    py_avg = float(np.mean([s["dy_px"] / s["steps"] for s in p_samples]))
                    self.cfg.update({
                        "pitch_joint": self.pitch_joint,
                        "pitch_deg_per_mm": round(p_deg_per_mm, 4),
                        "pitch_direction": p_dir,
                        "pitch_center_mm": self.cfg.get("pitch_center_mm", self._pos(self.pitch_joint)),
                        "pitch_py_per_step": round(py_avg, 3),
                        "pitch_calibrated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    })
                    result["pitch_samples"] = p_samples
                except Exception as e:  # noqa: BLE001
                    if axis == "pitch":
                        raise
                    result["pitch_warning"] = str(e)

            self._save_cfg()
            self.last_error = ""
            return {**result, **self.cfg}
        finally:
            with self.lock:
                self.busy = None

    def status(self) -> dict:
        rel = self.turn_deg()
        prel = self.pitch_deg()
        return {
            "available": True,
            "enabled": self.enabled,
            "busy": self.busy,
            "firing": self.firing,
            "status": self.status_text,
            "target": self.target_id,
            "manual_lock": self.manual_lock,
            "calibrated": self.calibrated,
            "pitch_available": bool(self.pitch_joint),
            "pitch_enabled": self.pitch_enabled,
            "pitch_calibrated": self.pitch_calibrated,
            "arm_online": self.arm_online,
            "klipper": self.arm.get("klipper"),
            "arm_fault": self.arm.get("fault") or "",
            "turn_deg": round(rel, 1) if rel is not None else None,
            "max_turn": self.max_turn,
            "pitch_deg": round(prel, 1) if prel is not None else None,
            "max_pitch_up": self.max_pitch_up,
            "max_pitch_down": self.max_pitch_down,
            "vel": round(self.vel, 3),
            "pitch_vel": round(self.pitch_vel, 3),
            "error_deg": round(self.err, 1) if self.err is not None else None,
            "pitch_error_deg": round(self.pitch_err, 1) if self.pitch_err is not None else None,
            "bearing_deg": round(self.bearing_f, 1) if self.bearing_f is not None else None,
            "pitch_bearing_deg": round(self.pitch_bearing_f, 1) if self.pitch_bearing_f is not None else None,
            "deg_per_mm": self.cfg.get("deg_per_mm"),
            "pitch_deg_per_mm": self.cfg.get("pitch_deg_per_mm"),
            "last_error": self.last_error,
        }
