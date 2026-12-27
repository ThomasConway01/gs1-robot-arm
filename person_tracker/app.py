"""
The Geneva Suggestion: webcam -> YOLO26-pose on the GPU -> live dashboard, optionally steering
the robot arm, with voice lines and sound effects (audio.py).

    uv run app.py                                  # dashboard at http://127.0.0.1:8000
    uv run app.py --host 0.0.0.0 --port 3000       # reachable from other devices on the LAN
    uv run app.py --arm-url http://127.0.0.1:5000  # also turn the arm base to face the person
    uv run app.py --arm-url http://127.0.0.1:5000 --nerf  # ...and the Fire button really fires (NERF_FIRE)
    uv run app.py --speaker                        # also play voice lines on this machine's speakers
    uv run app.py --list-cameras

Angles come from a pinhole model using --hfov (horizontal field of view), and distance
from average adult body proportions, so both are estimates until --hfov is measured.

Endpoints: /  (dashboard)   /stream.mjpg  (annotated video)   /events  (SSE, JSON per frame)
           /api/state  (latest JSON snapshot)   /api/arm*  (arm follow control, see arm.py)
           /api/fire  /api/reload  /api/say  /api/audio  (voice + weapon, see audio.py)
           /brand  (brand guide)   /static/*  (logos, fonts, sounds)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import threading
import time
import traceback
from contextlib import asynccontextmanager
from pathlib import Path

import cv2
import numpy as np
import torch
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from ultralytics import YOLO

HERE = Path(__file__).resolve().parent
WINDOWS = sys.platform == "win32"

# COCO-17 keypoints
L_SHOULDER, R_SHOULDER, L_HIP, R_HIP = 5, 6, 11, 12
SKELETON = [(5, 6), (5, 7), (7, 9), (6, 8), (8, 10), (5, 11), (6, 12), (11, 12),
            (11, 13), (13, 15), (12, 14), (14, 16), (0, 1), (0, 2), (1, 3), (2, 4)]
KP_CONF = 0.5
TORSO_M = 0.50     # shoulder midpoint -> hip midpoint, average adult
SHOULDER_M = 0.38  # shoulder width, average adult (fallback when hips are out of frame)

PALETTE = ["#5B86C9", "#F3EEE3", "#8A9A3B", "#FFC83D", "#9d7ad6", "#4fc1b0", "#e58aa8", "#c9a27a"]
TARGET_COLOR = "#FF5B1F"  # brand signal orange
HUD_TEXT = "GS-1  //  THE GENEVA SUGGESTION  //  RULES OF ENGAGEMENT: UNDER REVIEW"


def hex_to_bgr(h: str) -> tuple[int, int, int]:
    return int(h[5:7], 16), int(h[3:5], 16), int(h[1:3], 16)


# ---------------------------------------------------------------- camera

def list_cameras() -> list[tuple[int, str]]:
    """(index, name) for each capture device; index is what cv2.VideoCapture takes."""
    if WINDOWS:  # DirectShow order matches OpenCV's CAP_DSHOW indexes
        try:
            from pygrabber.dshow_graph import FilterGraph
            return list(enumerate(FilterGraph().get_input_devices()))
        except Exception as e:  # noqa: BLE001
            print(f"[camera] could not list devices: {e}")
            return []
    cams = []
    for p in sorted(Path("/sys/class/video4linux").glob("video*"), key=lambda p: int(p.name[5:])):
        try:
            if (p / "index").exists() and int((p / "index").read_text()) != 0:
                continue  # metadata node, not the capture node
            cams.append((int(p.name[5:]), (p / "name").read_text().strip()))
        except (OSError, ValueError):
            pass
    return cams


def find_camera(spec: str) -> tuple[int | None, str]:
    cams = list_cameras()
    if spec.isdigit():
        i = int(spec)
        return i, dict(cams).get(i, f"camera {i}")
    for i, n in cams:
        if spec.lower() in n.lower():
            return i, n
    return None, spec


def open_camera(idx: int, args: argparse.Namespace) -> cv2.VideoCapture:
    mjpg = cv2.VideoWriter_fourcc(*"MJPG")  # uncompressed YUYV is capped at ~10 fps at 720p over USB
    if WINDOWS:
        # DirectShow ignores FOURCC set after opening, so pass everything at open time
        return cv2.VideoCapture(idx, cv2.CAP_DSHOW, [
            cv2.CAP_PROP_FOURCC, mjpg,
            cv2.CAP_PROP_FRAME_WIDTH, args.width,
            cv2.CAP_PROP_FRAME_HEIGHT, args.height,
            cv2.CAP_PROP_FPS, args.fps,
        ])
    cap = cv2.VideoCapture(idx, cv2.CAP_V4L2)
    cap.set(cv2.CAP_PROP_FOURCC, mjpg)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)
    cap.set(cv2.CAP_PROP_FPS, args.fps)
    cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
    return cap


class State:
    """Latest camera frame in, latest annotated JPEG + JSON snapshot out."""

    def __init__(self) -> None:
        self.cond = threading.Condition()
        self.frame: np.ndarray | None = None
        self.frame_seq = 0
        self.frame_time = 0.0
        self.jpeg: bytes | None = None
        self.snap: dict = {}
        self.seq = 0
        self.camera_name = ""
        self.connected = False
        self.camera_fps = 0.0

    def set_camera(self, name: str, connected: bool) -> None:
        with self.cond:
            self.camera_name, self.connected = name, connected

    def put_frame(self, frame: np.ndarray) -> None:
        with self.cond:
            self.frame = frame
            self.frame_seq += 1
            self.frame_time = time.monotonic()
            self.cond.notify_all()

    def get_frame(self, last: int, timeout: float) -> tuple[np.ndarray | None, int, float]:
        with self.cond:
            self.cond.wait_for(lambda: self.frame_seq != last, timeout)
            if self.frame_seq == last:
                return None, last, 0.0
            return self.frame, self.frame_seq, self.frame_time

    def publish(self, jpeg: bytes, snap: dict) -> None:
        with self.cond:
            self.jpeg, self.snap = jpeg, snap
            self.seq += 1
            self.cond.notify_all()

    def wait_output(self, last: int, timeout: float) -> tuple[bytes | None, dict, int]:
        with self.cond:
            self.cond.wait_for(lambda: self.seq != last, timeout)
            return self.jpeg, self.snap, self.seq


def capture_loop(args: argparse.Namespace, state: State) -> None:
    if WINDOWS:
        import comtypes
        comtypes.CoInitialize()  # pygrabber uses COM, which is per-thread
    announced_missing = False
    while True:
        idx, name = find_camera(args.camera)
        if idx is None:
            if not announced_missing:
                print(f"[camera] '{args.camera}' not found, waiting for it to be plugged in...", flush=True)
                announced_missing = True
            state.set_camera(name, False)
            time.sleep(2)
            continue

        cap = open_camera(idx, args)
        ok, frame = cap.read()
        if not ok:
            cap.release()
            state.set_camera(name, False)
            time.sleep(2)
            continue

        announced_missing = False
        print(f"[camera] {name} (index {idx}) {frame.shape[1]}x{frame.shape[0]} "
              f"@ {cap.get(cv2.CAP_PROP_FPS):.0f} fps", flush=True)
        state.set_camera(name, True)
        fails, n, t0 = 0, 0, time.perf_counter()
        while fails < 15:
            ok, frame = cap.read()
            if ok:
                fails = 0
                state.put_frame(frame)
                n += 1
                if (dt := time.perf_counter() - t0) >= 1.0:
                    state.camera_fps, n, t0 = n / dt, 0, time.perf_counter()
            else:
                fails += 1
                time.sleep(0.05)
        print("[camera] lost, reconnecting...", flush=True)
        cap.release()
        state.set_camera(name, False)


# ---------------------------------------------------------------- vision

def body_center_and_distance(box: np.ndarray, kp: np.ndarray | None, f_px: float):
    """Torso centre (falls back to box centre) and a rough distance in metres (or None)."""
    x1, y1, x2, y2 = box
    center = ((x1 + x2) / 2, (y1 + y2) / 2)
    if kp is None:
        return center, None
    vis = kp[:, 2] >= KP_CONF
    shoulders = [kp[j, :2] for j in (L_SHOULDER, R_SHOULDER) if vis[j]]
    hips = [kp[j, :2] for j in (L_HIP, R_HIP) if vis[j]]
    if shoulders:
        center = tuple(np.mean(shoulders + hips, axis=0))

    dist = None
    if shoulders and hips:  # torso length barely changes as a person turns
        torso_px = float(np.linalg.norm(np.mean(shoulders, 0) - np.mean(hips, 0)))
        if torso_px > 8:
            dist = f_px * TORSO_M / torso_px
    elif len(shoulders) == 2:  # hips cropped out: shoulder width (overestimates when side-on)
        width_px = float(np.linalg.norm(shoulders[0] - shoulders[1]))
        if width_px > 8:
            dist = f_px * SHOULDER_M / width_px
    return center, dist


def extract_people(r, w: int, h: int, f_px: float) -> tuple[list[dict], list[np.ndarray | None]]:
    people: list[dict] = []
    keypoints: list[np.ndarray | None] = []
    if r.boxes is None or len(r.boxes) == 0:
        return people, keypoints
    xyxy = r.boxes.xyxy.cpu().numpy()
    confs = r.boxes.conf.cpu().numpy()
    ids = r.boxes.id.int().cpu().tolist() if r.boxes.id is not None else [None] * len(xyxy)
    kps = r.keypoints.data.cpu().numpy() if r.keypoints is not None else None

    for i, (box, conf, tid) in enumerate(zip(xyxy, confs, ids)):
        kp = kps[i] if kps is not None else None
        (cx, cy), dist = body_center_and_distance(box, kp, f_px)
        dx, dy = cx - w / 2, h / 2 - cy
        yaw = math.degrees(math.atan2(dx, f_px))
        pitch = math.degrees(math.atan2(dy, math.hypot(f_px, dx)))
        color = PALETTE[(tid if tid is not None else i) % len(PALETTE)]
        people.append({
            "id": tid,
            "conf": round(float(conf), 3),
            "color": color,
            "box": [round(float(box[0]) / w, 4), round(float(box[1]) / h, 4),
                    round(float(box[2]) / w, 4), round(float(box[3]) / h, 4)],
            "center": [round(float(cx) / w, 4), round(float(cy) / h, 4)],
            "center_px": [int(cx), int(cy)],
            "yaw": round(yaw, 1),      # + = right of image centre
            "pitch": round(pitch, 1),  # + = above image centre
            "distance": round(dist, 2) if dist is not None else None,
        })
        keypoints.append(kp)
    return people, keypoints


def draw_overlay(frame: np.ndarray, people: list[dict], keypoints: list[np.ndarray | None],
                 target_id: int | None = None) -> None:
    h, w = frame.shape[:2]
    s = max(w / 1280, 0.5)
    t = max(1, round(2 * s))
    aa = cv2.LINE_AA

    # image centre reticle
    c = (w // 2, h // 2)
    arm = int(14 * s)
    cv2.line(frame, (c[0] - arm, c[1]), (c[0] + arm, c[1]), (200, 200, 200), 1, aa)
    cv2.line(frame, (c[0], c[1] - arm), (c[0], c[1] + arm), (200, 200, 200), 1, aa)

    # HUD watermark, bottom-left
    fs_hud = 0.45 * s
    org = (int(12 * s), h - int(12 * s))
    cv2.putText(frame, HUD_TEXT, org, cv2.FONT_HERSHEY_SIMPLEX, fs_hud, (40, 24, 16), 3, aa)
    cv2.putText(frame, HUD_TEXT, org, cv2.FONT_HERSHEY_SIMPLEX, fs_hud, (227, 238, 243), 1, aa)

    for p, kp in zip(people, keypoints):
        is_target = target_id is not None and p["id"] == target_id
        col = hex_to_bgr(TARGET_COLOR if is_target else p["color"])
        x1, y1 = int(p["box"][0] * w), int(p["box"][1] * h)
        x2, y2 = int(p["box"][2] * w), int(p["box"][3] * h)
        if is_target:  # corner brackets
            L = int(min(x2 - x1, y2 - y1) * 0.22)
            for bx, by, dx, dy in ((x1, y1, 1, 1), (x2, y1, -1, 1), (x1, y2, 1, -1), (x2, y2, -1, -1)):
                cv2.line(frame, (bx, by), (bx + dx * L, by), col, t * 2, aa)
                cv2.line(frame, (bx, by), (bx, by + dy * L), col, t * 2, aa)
        else:
            cv2.rectangle(frame, (x1, y1), (x2, y2), col, t, aa)

        if kp is not None:
            for a, b in SKELETON:
                if kp[a, 2] >= KP_CONF and kp[b, 2] >= KP_CONF:
                    cv2.line(frame, (int(kp[a, 0]), int(kp[a, 1])), (int(kp[b, 0]), int(kp[b, 1])), col, t, aa)
            for x, y, cf in kp:
                if cf >= KP_CONF:
                    cv2.circle(frame, (int(x), int(y)), max(2, int(3 * s)), (255, 255, 255), -1, aa)

        cx, cy = p["center_px"]
        cv2.circle(frame, (cx, cy), int(9 * s), col, t, aa)
        cv2.circle(frame, (cx, cy), max(2, int(3 * s)), col, -1, aa)
        if is_target:  # line from image centre to the aim point
            cv2.line(frame, c, (cx, cy), col, 1, aa)

        label = f"#{p['id']}" if p["id"] is not None else "person"
        if is_target:
            label = "TARGET " + label
        label += f"  {p['conf']:.0%}"
        if p["distance"] is not None:
            label += f"  ~{p['distance']:.1f}m"
        fs = 0.55 * s
        (tw, th), base = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, fs, 1)
        ly = max(y1, th + base + 6)
        cv2.rectangle(frame, (x1, ly - th - base - 6), (x1 + tw + 10, ly), col, -1)
        cv2.putText(frame, label, (x1 + 5, ly - base - 3), cv2.FONT_HERSHEY_SIMPLEX, fs, (20, 20, 20), 1, aa)


def placeholder(w: int, h: int, text: str) -> np.ndarray:
    img = np.full((h, w, 3), (24, 20, 18), np.uint8)
    fs = 0.9 * w / 1280
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, fs, 2)
    cv2.putText(img, text, ((w - tw) // 2, (h + th) // 2), cv2.FONT_HERSHEY_SIMPLEX, fs, (150, 150, 150), 2, cv2.LINE_AA)
    return img


def inference_loop(args: argparse.Namespace, state: State, gpu_name: str, follower=None) -> None:
    on_gpu = torch.cuda.is_available()
    model = YOLO(args.model)
    track_kw = dict(persist=True, classes=[0], conf=args.conf, imgsz=args.imgsz,
                    device=0 if on_gpu else "cpu", tracker="bytetrack.yaml", verbose=False)
    # FP16 only pays off with tensor cores (Volta+); Pascal cards run FP16 far slower than FP32
    if on_gpu and torch.cuda.get_device_capability(0)[0] >= 7:
        track_kw["quantize"] = 16
    print(f"[vision] {args.model} on {gpu_name} ({'FP16' if 'quantize' in track_kw else 'FP32'})", flush=True)

    base = {"gpu": gpu_name, "model": Path(args.model).stem, "hfov": args.hfov}
    last_seq, fps, t_prev, t_placeholder = 0, 0.0, time.perf_counter(), 0.0
    encode = [cv2.IMWRITE_JPEG_QUALITY, args.jpeg_quality]

    def to_jpeg(img: np.ndarray) -> bytes:
        if args.stream_width and img.shape[1] > args.stream_width:
            img = cv2.resize(img, (args.stream_width, round(img.shape[0] * args.stream_width / img.shape[1])),
                             interpolation=cv2.INTER_AREA)
        return cv2.imencode(".jpg", img, encode)[1].tobytes()

    while True:
        try:
            frame, seq, frame_t = state.get_frame(last_seq, timeout=0.5)
            if frame is None:
                now = time.perf_counter()
                if not state.connected and now - t_placeholder > 0.5:
                    t_placeholder = now
                    img = placeholder(args.width, args.height, f"Waiting for camera: {state.camera_name or args.camera}")
                    state.publish(to_jpeg(img), {**base, "connected": False, "camera": state.camera_name, "fps": 0,
                                                 "infer_ms": None, "width": args.width, "height": args.height,
                                                 "people": [], "time": time.time()})
                continue
            last_seq = seq

            h, w = frame.shape[:2]
            f_px = (w / 2) / math.tan(math.radians(args.hfov) / 2)
            t0 = time.perf_counter()
            r = model.track(frame, **track_kw)[0]
            infer_ms = (time.perf_counter() - t0) * 1000

            people, keypoints = extract_people(r, w, h, f_px)
            vis = frame.copy()  # keep the shared raw frame clean (arm calibration reads it)
            draw_overlay(vis, people, keypoints, follower.target_id if follower and follower.enabled else None)
            jpeg = to_jpeg(vis)

            now = time.perf_counter()
            dt, t_prev = now - t_prev, now
            fps = (1 / dt) if fps == 0 else fps * 0.9 + (1 / max(dt, 1e-6)) * 0.1
            for p in people:
                p.pop("center_px", None)
            state.publish(jpeg, {**base, "connected": state.connected, "camera": state.camera_name,
                                 "fps": round(fps, 1), "camera_fps": round(state.camera_fps, 1),
                                 "infer_ms": round(infer_ms, 1), "frame_t": frame_t,  # monotonic capture time
                                 "width": w, "height": h, "people": people, "time": time.time()})
        except Exception:  # noqa: BLE001 - keep the dashboard alive, report and carry on
            traceback.print_exc()
            time.sleep(1)


# ---------------------------------------------------------------- web

def make_app(state: State, follower=None, announcer=None, weapon=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app):
        yield
        if announcer is not None:  # say goodbye on the way out
            announcer.say("shutdown", force=True)
            if announcer.speaker:
                announcer.wait_quiet(4.0)

    app = FastAPI(title="The Geneva Suggestion", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")

    def say(event: str, **kw):
        return announcer.say(event, **kw) if announcer is not None else None

    def full_state() -> dict:
        return {**state.snap, "arm": follower.status() if follower else {"available": False},
                "say": announcer.latest if announcer else None,
                "audio": announcer.status() if announcer else None,
                "weapon": weapon.status() if weapon else None}

    def need_arm():
        if follower is None:
            return JSONResponse({"error": "arm control is off (start with --arm-url)"}, status_code=400)
        return None

    @app.get("/")
    def index():
        return FileResponse(HERE / "dashboard.html", headers={"Cache-Control": "no-store"})

    @app.get("/brand")
    def brand():
        return RedirectResponse("/static/brand/index.html")

    @app.get("/favicon.ico")
    def favicon():
        return FileResponse(HERE / "static" / "brand" / "favicon.svg", media_type="image/svg+xml")

    # ------------------------------------------------------------ voice + weapon

    @app.get("/api/audio")
    def audio_status():
        if announcer is None:
            return JSONResponse({"error": "voice is off"}, status_code=400)
        return {**announcer.status(), "events": announcer.catalog()}

    @app.post("/api/audio")
    async def audio_set(req: Request):
        if announcer is None:
            return JSONResponse({"error": "voice is off"}, status_code=400)
        body = await req.json()
        announcer.configure(speaker=body.get("speaker"), chatter=body.get("chatter"))
        return announcer.status()

    @app.post("/api/say")
    async def api_say(req: Request):
        body = await req.json()
        item = say(str(body.get("event", "")), force=True)
        if item is None:
            return JSONResponse({"error": f"unknown event {body.get('event')!r}"}, status_code=404)
        return item

    @app.post("/api/fire")
    def api_fire():
        if weapon is None:
            return JSONResponse({"error": "weapon is off"}, status_code=400)
        return weapon.fire()

    @app.post("/api/reload")
    def api_reload():
        if weapon is None:
            return JSONResponse({"error": "weapon is off"}, status_code=400)
        return weapon.reload()

    @app.post("/api/weapon")
    async def api_weapon_set(req: Request):
        if weapon is None:
            return JSONResponse({"error": "weapon is off"}, status_code=400)
        body = await req.json()
        return weapon.configure(speed=body.get("speed"), accel=body.get("accel"))

    @app.post("/api/weapon/nudge")
    async def api_weapon_nudge(req: Request):
        if weapon is None:
            return JSONResponse({"error": "weapon is off"}, status_code=400)
        body = await req.json()
        return weapon.nudge(float(body.get("deg", 15.0)))

    @app.get("/api/state")
    def api_state():
        return JSONResponse(full_state())

    @app.get("/stream.mjpg")
    def stream():
        def gen():
            last = -1
            while True:
                jpeg, _, seq = state.wait_output(last, 2.0)
                if seq == last or jpeg is None:
                    continue
                last = seq
                yield (b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(jpeg)) + jpeg + b"\r\n"

        return StreamingResponse(gen(), media_type="multipart/x-mixed-replace; boundary=frame",
                                 headers={"Cache-Control": "no-store"})

    @app.get("/events")
    def events():
        def gen():
            last = -1
            while True:
                _, _, seq = state.wait_output(last, 2.0)
                if seq == last:
                    yield ": ping\n\n"
                    continue
                last = seq
                yield f"data: {json.dumps(full_state())}\n\n"
                time.sleep(1 / 20)  # cap UI updates at ~20 Hz

        return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})

    @app.get("/api/arm")
    def arm_status():
        return need_arm() or follower.status()

    @app.post("/api/arm")
    async def arm_set(req: Request):
        if err := need_arm():
            return err
        body = await req.json()
        if "enabled" in body:
            on = bool(body["enabled"])
            if on != follower.enabled:
                say("follow_on" if on else "follow_off", force=True)
            follower.set_enabled(on)
        if "pitch_enabled" in body:
            follower.set_pitch_enabled(bool(body["pitch_enabled"]))
        if "target" in body:
            follower.set_target(body["target"])
        return follower.status()

    @app.post("/api/arm/stop")
    def arm_stop():
        if err := need_arm():
            return err
        follower.stop()
        say("estop", force=True)
        return follower.status()

    @app.post("/api/arm/center")
    def arm_center():
        if err := need_arm():
            return err
        try:
            r = follower.set_center()
            say("center", force=True)
            return r
        except Exception as e:  # noqa: BLE001
            return JSONResponse({"error": str(e)}, status_code=400)

    @app.post("/api/arm/calibrate")
    async def arm_calibrate(req: Request):
        if err := need_arm():
            return err
        try:
            body = await req.json()
        except Exception:  # noqa: BLE001
            body = {}
        axis = str(body.get("axis", "both"))
        gears = int(body.get("gears", 10))
        say("calibrate_start", force=True)
        try:
            r = follower.calibrate(gears=gears, axis=axis)
            say("calibrate_done", force=True)
            return r
        except Exception as e:  # noqa: BLE001
            say("calibrate_fail", force=True)
            return JSONResponse({"error": str(e)}, status_code=400)

    return app


def main() -> None:
    p = argparse.ArgumentParser(description="Webcam person tracker with a live dashboard.")
    p.add_argument("--camera", default="UGREEN", help="camera name substring or device index (default: UGREEN)")
    p.add_argument("--width", type=int, default=1280)
    p.add_argument("--height", type=int, default=720)
    p.add_argument("--fps", type=int, default=30)
    p.add_argument("--model", default="yolo26s-pose.pt", help="any Ultralytics pose model, e.g. yolo26n-pose.pt")
    p.add_argument("--conf", type=float, default=0.4, help="minimum detection confidence")
    p.add_argument("--imgsz", type=int, default=640, help="inference size; raise for small/far people")
    p.add_argument("--hfov", type=float, default=77.0, help="camera horizontal field of view in degrees (estimate)")
    p.add_argument("--jpeg-quality", type=int, default=80)
    p.add_argument("--stream-width", type=int, default=0, help="downscale the video stream to this width (0 = off)")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--list-cameras", action="store_true")
    arm = p.add_argument_group("arm follow")
    arm.add_argument("--arm-url", default=None, help="arm console URL, e.g. http://127.0.0.1:5000 (off if unset)")
    arm.add_argument("--arm-joint", default="joint1", help="joint that turns the base (yaw)")
    arm.add_argument("--pitch-joint", default="joint2",
                     help="joint that tilts the shoulder up/down (pitch); pass '' to disable")
    arm.add_argument("--kp", type=float, default=3.2, help="turn rate per degree of yaw error (deg/s per deg)")
    arm.add_argument("--deadband", type=float, default=2.0, help="ignore yaw aim errors below this many degrees")
    arm.add_argument("--max-turn-speed", type=float, default=82.0,
                     help="max base turn rate, deg/s (the console's accel cap usually limits it first)")
    arm.add_argument("--max-turn", type=float, default=0.0,
                     help="soft yaw limit either side of centre, degrees (0 = unlimited)")
    arm.add_argument("--pitch-kp", type=float, default=2.8, help="pitch rate per degree of vertical error (deg/s per deg)")
    arm.add_argument("--pitch-deadband", type=float, default=2.0, help="ignore pitch aim errors below this many degrees")
    arm.add_argument("--max-pitch-speed", type=float, default=38.0, help="max shoulder pitch rate, deg/s")
    arm.add_argument("--max-pitch-up", type=float, default=25.0, help="soft limit looking up from level, degrees")
    arm.add_argument("--max-pitch-down", type=float, default=28.0, help="soft limit looking down from level, degrees")
    arm.add_argument("--nerf", "--blaster", dest="nerf", action="store_true",
                     help="Fire really fires the PLA blaster: sends BLASTER_FIRE (blaster_macros.cfg) slowly on joint3")
    arm.add_argument("--fire-speed", type=float, default=12.0,
                     help="PLA blaster joint3 draw speed in mm/s (4..20; keep slow so motor does not slip, default: 12)")
    arm.add_argument("--fire-accel", type=float, default=150.0,
                     help="PLA blaster joint3 acceleration in mm/s^2 (50..400, default: 150)")
    voice = p.add_argument_group("voice")
    voice.add_argument("--speaker", action="store_true", help="play voice lines on this machine's speakers too")
    voice.add_argument("--no-chatter", action="store_true",
                       help="only speak on button presses, not on automatic events (target acquired etc.)")
    voice.add_argument("--no-voice", action="store_true", help="disable voice lines and sound effects entirely")
    args = p.parse_args()

    os.chdir(HERE)  # model weights download next to this file

    if args.list_cameras:
        for i, n in list_cameras():
            print(f"{i}: {n}")
        return

    if torch.cuda.is_available():
        gpu_name = torch.cuda.get_device_name(0)
    else:
        gpu_name = "CPU"
        print("[vision] WARNING: CUDA not available, running on CPU", flush=True)

    state = State()
    follower = None
    if args.arm_url:
        from arm import ArmFollower
        pitch_joint = args.pitch_joint.strip() or None
        follower = ArmFollower(
            state, args.arm_url, args.arm_joint, HERE / "arm_config.json", args.hfov,
            args.kp, args.deadband, args.max_turn_speed, args.max_turn,
            pitch_joint=pitch_joint, pitch_kp=args.pitch_kp, pitch_deadband=args.pitch_deadband,
            max_pitch_speed=args.max_pitch_speed, max_pitch_up=args.max_pitch_up,
            max_pitch_down=args.max_pitch_down,
        )
        p_info = ""
        if pitch_joint:
            p_info = f" + pitch {pitch_joint} ({'calibrated' if follower.pitch_calibrated else 'NOT calibrated'})"
        print(f"[arm] steering {args.arm_joint}{p_info} via {args.arm_url} "
              f"(yaw {'calibrated' if follower.calibrated else 'NOT calibrated'}); follow starts OFF", flush=True)

    announcer = weapon = None
    if not args.no_voice:
        from audio import Announcer, Director, Weapon
        announcer = Announcer(HERE / "static" / "sounds", speaker=args.speaker, chatter=not args.no_chatter)
        trigger = (BlasterTrigger(args.arm_url, follower=follower, speed=args.fire_speed, accel=args.fire_accel)
                   if (args.nerf and args.arm_url) else None)
        if args.nerf and not args.arm_url:
            print("[blaster] --blaster/--nerf needs --arm-url: Fire stays sound-only", flush=True)
        weapon = Weapon(announcer, HERE / "stats.json", trigger=trigger)  # trigger=None: sound only
        Director(state, announcer, follower)

    threading.Thread(target=capture_loop, args=(args, state), daemon=True, name="capture").start()
    threading.Thread(target=inference_loop, args=(args, state, gpu_name, follower), daemon=True,
                     name="inference").start()

    shown = "127.0.0.1" if args.host in ("0.0.0.0", "127.0.0.1") else args.host
    print(f"Dashboard: http://{shown}:{args.port}   (Ctrl+C to stop)", flush=True)
    uvicorn.run(make_app(state, follower, announcer, weapon), host=args.host, port=args.port, log_level="warning",
                timeout_graceful_shutdown=1)


class BlasterTrigger:
    """Fire the built-in PLA blaster slowly via Klipper (pla_blaster/blaster_macros.cfg).

    Drives joint3 (elbow NEMA 17) one full 360 deg sector revolution (576.0 mm) at a slow,
    anti-slip speed (default 12 mm/s, accel 150 mm/s^2). Runs on its own thread and briefly
    pauses base tracking so the shot stays steady and Klipper's move queue never collides."""

    SHOT_MM = 576.0
    SPEED_MIN, SPEED_MAX = 4.0, 20.0
    ACCEL_MIN, ACCEL_MAX = 50.0, 400.0

    def __init__(self, arm_url: str, follower=None, speed: float = 12.0, accel: float = 150.0) -> None:
        self.url = arm_url.rstrip("/") + "/api/gcode"
        self.follower = follower
        self.speed = max(self.SPEED_MIN, min(self.SPEED_MAX, float(speed)))
        self.accel = max(self.ACCEL_MIN, min(self.ACCEL_MAX, float(accel)))
        self._busy = threading.Lock()
        self.cycling = False
        self.started_at = 0.0
        self.est_s = self._shot_duration()
        self.last_error = ""
        print(f"[blaster] Fire sends BLASTER_FIRE (SPEED={self.speed:.1f} mm/s, ACCEL={self.accel:.0f}) via {self.url}",
              flush=True)

    def _shot_duration(self, dist_mm: float | None = None) -> float:
        d = self.SHOT_MM if dist_mm is None else abs(dist_mm)
        return d / self.speed + self.speed / self.accel

    def configure(self, speed: float | None = None, accel: float | None = None) -> None:
        if speed is not None:
            self.speed = round(max(self.SPEED_MIN, min(self.SPEED_MAX, float(speed))), 1)
        if accel is not None:
            self.accel = round(max(self.ACCEL_MIN, min(self.ACCEL_MAX, float(accel))), 0)
        if not self.cycling:
            self.est_s = self._shot_duration()

    def status(self) -> dict:
        rem = max(0.0, self.est_s - (time.monotonic() - self.started_at)) if self.cycling else 0.0
        return {
            "cycling": self.cycling,
            "speed": round(self.speed, 1),
            "accel": round(self.accel, 0),
            "est_s": round(self._shot_duration(), 1),
            "remaining_s": round(rem, 1),
            "last_error": self.last_error,
        }

    def _send(self, script: str, est_s: float) -> None:
        import urllib.request
        timeout = max(90.0, est_s + 30.0)
        try:
            if self.follower is not None:
                self.follower.set_firing(True)
                time.sleep(0.25)  # let any active joint1 jog chunk halt cleanly
            payload = json.dumps({"script": script, "timeout": round(timeout, 1)}).encode()
            req = urllib.request.Request(self.url, data=payload,
                                         headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=timeout + 10.0) as resp:
                res = json.loads(resp.read().decode() or "{}")
            if not res.get("ok"):
                err = str(res.get("error") or "unknown error")
                self.last_error = err
                print(f"[blaster] {script} failed: {err}", flush=True)
            else:
                self.last_error = ""
        except Exception as e:  # noqa: BLE001 - a failed shot must not take the tracker down
            self.last_error = str(e)
            print(f"[blaster] {script} failed: {e}", flush=True)
        finally:
            if self.follower is not None:
                self.follower.set_firing(False)
            self.cycling = False
            self._busy.release()

    def __call__(self) -> bool:
        if not self._busy.acquire(blocking=False):
            print("[blaster] still cycling the last shot, skipped", flush=True)
            return False
        est = self._shot_duration()
        self.cycling = True
        self.started_at = time.monotonic()
        self.est_s = est
        self.last_error = ""
        script = f"BLASTER_FIRE SPEED={self.speed:.1f} ACCEL={self.accel:.0f}"
        threading.Thread(target=self._send, args=(script, est), daemon=True, name="blaster-fire").start()
        return True

    def nudge(self, deg: float = 15.0) -> tuple[bool, str | None]:
        deg = max(1.0, min(180.0, float(deg)))
        if not self._busy.acquire(blocking=False):
            return False, "Blaster is busy"
        est = self._shot_duration(deg * (self.SHOT_MM / 360.0))
        self.cycling = True
        self.started_at = time.monotonic()
        self.est_s = est
        self.last_error = ""
        script = f"BLASTER_NUDGE DEG={deg:.1f} SPEED={self.speed:.1f} ACCEL={self.accel:.0f}"
        threading.Thread(target=self._send, args=(script, est), daemon=True, name="blaster-nudge").start()
        return True, None


if __name__ == "__main__":
    main()
