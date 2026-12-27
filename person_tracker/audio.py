"""
Voice lines and sound effects: the persona of The Geneva Suggestion.

Lines and sound effects come from static/sounds/manifest.json, built by
branding/make_sounds.py from branding/voice_lines.json. Each spoken event is
  - published to the dashboard over SSE, so any open browser with sound on plays it
    and shows a caption, and
  - optionally played on this machine's speakers (--speaker), e.g. the laptop on the arm.

Director watches the camera and arm and raises events on its own ("target acquired",
"target lost", "too close", ...). Button presses (fire, follow, stop, ...) call say() directly.
"""
from __future__ import annotations

import json
import queue
import random
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

WINDOWS = sys.platform == "win32"
GAP_S = 1.2  # quiet time after a line before normal-priority chatter may talk again


class Announcer:
    def __init__(self, sounds_dir: Path, speaker: bool = False, chatter: bool = True) -> None:
        self.dir = sounds_dir
        self.manifest = self._load()
        self.speaker = speaker
        self.chatter = chatter
        self.lock = threading.Lock()
        self.last_at: dict[str, float] = {}
        self.last_pick: dict[str, int] = {}
        self.busy_until = 0.0
        self.seq = 0
        self.latest: dict | None = None
        self.history: deque[dict] = deque(maxlen=8)
        self.player = self._find_player()
        self._q: queue.Queue = queue.Queue()
        self._interrupt = threading.Event()
        threading.Thread(target=self._play_loop, daemon=True, name="speaker").start()
        n = sum(len(e["lines"]) for e in self.events.values())
        print(f"[voice] {n} lines, {len(self.manifest.get('sfx', {}))} sound effects; "
              f"speaker {'on' if speaker else 'off'}"
              f"{'' if self.player else ' (no audio player found)'}", flush=True)

    def _load(self) -> dict:
        try:
            return json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            print(f"[voice] no sound manifest ({e}); run branding/make_sounds.py", flush=True)
            return {"events": {}, "sfx": {}}

    @property
    def events(self) -> dict:
        return self.manifest.get("events", {})

    def catalog(self) -> list[dict]:
        return [{"event": k, "label": v.get("label", k), "lines": len(v["lines"])} for k, v in self.events.items()]

    def status(self) -> dict:
        return {"speaker": self.speaker, "chatter": self.chatter, "player": bool(self.player),
                "history": list(self.history)}

    def configure(self, speaker: bool | None = None, chatter: bool | None = None) -> None:
        if speaker is not None:
            self.speaker = speaker and bool(self.player)
            if not self.speaker:
                self._flush()
        if chatter is not None:
            self.chatter = chatter

    # ------------------------------------------------------------ speaking

    def say(self, event: str, force: bool = False, auto: bool = False) -> dict | None:
        """Speak a random line for `event`. auto = raised by the Director (obeys the chatter switch).
        force = skip cooldowns (for button presses)."""
        ev = self.events.get(event)
        if not ev or not ev.get("lines"):
            return None
        if auto and not self.chatter:
            return None
        prio = ev.get("priority", 1)
        now = time.monotonic()
        sfx = self.manifest.get("sfx", {})
        with self.lock:
            if not force:
                if now - self.last_at.get(event, -1e9) < ev.get("cooldown", 0):
                    return None
                if prio < 2 and now < self.busy_until:
                    return None
            options = [i for i in range(len(ev["lines"])) if i != self.last_pick.get(event)] or [0]
            i = random.choice(options)
            line = ev["lines"][i]
            clips = [(sfx[s]["file"], sfx[s]["dur"]) for s in ev.get("sfx", []) if s in sfx] + [(line["file"], line["dur"])]
            dur = sum(d for _, d in clips)
            self.last_at[event], self.last_pick[event] = now, i
            self.busy_until = now + dur + GAP_S
            self.seq += 1
            item = {"seq": self.seq, "event": event, "label": ev.get("label", event), "text": line["text"],
                    "clips": ["/static/sounds/" + f for f, _ in clips], "dur": round(dur, 2),
                    "voice_at": round(dur - line["dur"], 2),
                    "priority": prio, "time": time.time()}
            self.latest = item
            self.history.appendleft(item)
        print(f"[voice] {event}: {line['text']}", flush=True)
        if self.speaker and self.player:
            if prio >= 2:
                self._flush()
            self._q.put([(self.dir / f, d) for f, d in clips])
        return item

    def wait_quiet(self, timeout: float) -> None:
        """Block until the speaker queue has drained (used to finish the shutdown line)."""
        end = time.monotonic() + timeout
        while time.monotonic() < end and (not self._q.empty() or self._playing):
            time.sleep(0.05)

    # ------------------------------------------------------------ local speaker

    @staticmethod
    def _find_player() -> list[str] | None:
        if WINDOWS:
            return ["winsound"]
        for cmd in (["paplay"], ["pw-play"], ["aplay", "-q"], ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet"]):
            if shutil.which(cmd[0]):
                return cmd
        return None

    def _flush(self) -> None:
        try:
            while True:
                self._q.get_nowait()
        except queue.Empty:
            pass
        self._interrupt.set()

    _playing = False

    def _play_file(self, path: Path, dur: float) -> bool:
        """Play one clip; False if a more urgent line interrupted it."""
        if WINDOWS:
            import winsound
            winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            if self._interrupt.wait(dur + 0.03):
                winsound.PlaySound(None, 0)
                return False
            return True
        proc = subprocess.Popen(self.player + [str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        while proc.poll() is None:
            if self._interrupt.wait(0.03):
                proc.terminate()
                return False
        return True

    def _play_loop(self) -> None:
        while True:
            clips = self._q.get()
            self._interrupt.clear()
            self._playing = True
            try:
                for path, dur in clips:
                    if not self._play_file(path, dur):
                        break
            except Exception as e:  # noqa: BLE001 - never let audio take the tracker down
                print(f"[voice] speaker error: {e}", flush=True)
                time.sleep(1)
            finally:
                self._playing = False


class Weapon:
    """The built-in PLA blaster's 8-dart magazine (or sound-only when trigger is None)."""

    CAPACITY = 8

    def __init__(self, announcer: Announcer, stats_path: Path, trigger=None) -> None:
        self.announcer = announcer
        self.stats_path = stats_path
        self.trigger = trigger  # BlasterTrigger, plain callable, or None
        self.darts = self.CAPACITY
        self.lock = threading.Lock()
        try:
            data = json.loads(stats_path.read_text())
            self.total = int(data.get("suggestions_delivered", 0))
            if trigger is not None and hasattr(trigger, "configure") and "fire_speed" in data:
                trigger.configure(speed=data.get("fire_speed"))
        except (OSError, ValueError):
            self.total = 0

    def _save_stats(self) -> None:
        data: dict = {"suggestions_delivered": self.total}
        if self.trigger is not None and hasattr(self.trigger, "speed"):
            data["fire_speed"] = round(float(self.trigger.speed), 1)
        try:
            self.stats_path.write_text(json.dumps(data))
        except OSError:
            pass

    def status(self) -> dict:
        out: dict = {"darts": self.darts, "capacity": self.CAPACITY, "total": self.total,
                     "trigger": self.trigger is not None, "cycling": False, "last_error": ""}
        if self.trigger is not None and hasattr(self.trigger, "status"):
            out.update(self.trigger.status())
        return out

    def configure(self, speed: float | None = None, accel: float | None = None) -> dict:
        if self.trigger is not None and hasattr(self.trigger, "configure"):
            self.trigger.configure(speed=speed, accel=accel)
            self._save_stats()
        return self.status()

    def nudge(self, deg: float = 15.0) -> dict:
        if self.trigger is None or not hasattr(self.trigger, "nudge"):
            return {"ok": False, "error": "blaster trigger is not enabled", **self.status()}
        ok, err = self.trigger.nudge(deg)
        return {"ok": ok, "error": err or "", **self.status()}

    def fire(self) -> dict:
        with self.lock:
            if self.darts <= 0:
                return {"ok": False, "empty": True, "say": self.announcer.say("dry_fire", force=True), **self.status()}
            if self.trigger is not None:
                res = self.trigger()
                if res is False:
                    return {"ok": False, "busy": True, "error": "Blaster is already cycling a shot", **self.status()}
            self.darts -= 1
            self.total += 1
            self._save_stats()
        return {"ok": True, "say": self.announcer.say("fire", force=True), **self.status()}

    def reload(self) -> dict:
        with self.lock:
            self.darts = self.CAPACITY
        return {"ok": True, "say": self.announcer.say("reload", force=True), **self.status()}


class Director:
    """Turns what the camera and arm are doing into voice events."""

    def __init__(self, state, announcer: Announcer, follower=None) -> None:
        self.state, self.announcer, self.follower = state, announcer, follower
        threading.Thread(target=self._loop, daemon=True, name="director").start()

    def _loop(self) -> None:
        say = self.announcer.say
        start = time.monotonic()
        booted = present = False
        seen_since = gone_since = close_since = None
        crowd = 0
        last_activity = start
        prev_limit = prev_bad = False
        while True:
            time.sleep(0.1)
            now = time.monotonic()
            try:
                snap = self.state.snap
                if not booted:
                    if snap.get("connected") or now - start > 10:
                        booted = True
                        say("boot", force=True)
                    continue

                live = snap.get("connected") and time.time() - snap.get("time", 0) < 1.0
                people = snap.get("people", []) if live else []
                n = len(people)
                if n:
                    gone_since, last_activity = None, now
                    seen_since = seen_since or now
                else:
                    seen_since = None
                    gone_since = gone_since or now

                if not present and seen_since and now - seen_since >= 0.4:
                    present, crowd = True, n
                    say("multiple" if n >= 2 else "target_acquired", auto=True)
                elif present and gone_since and now - gone_since >= 2.5:
                    present, crowd = False, 0
                    say("target_lost", auto=True)
                elif present:
                    if n >= 2 and crowd < 2:
                        say("multiple", auto=True)
                    crowd = n

                close = any(p.get("distance") is not None and p["distance"] < 0.8 for p in people)
                close_since = (close_since or now) if close else None
                if close_since and now - close_since >= 1.0:
                    say("too_close", auto=True)

                if not present and now - last_activity > 150:
                    say("idle", auto=True)

                if self.follower is not None:
                    st = self.follower.status()
                    on = st["enabled"]
                    limit = on and st["status"].startswith("At turn limit")
                    bad = on and (not st["arm_online"] or st.get("klipper") not in (None, "ready"))
                    if limit and not prev_limit:
                        say("limit", auto=True)
                    if bad and not prev_bad:
                        say("error", auto=True)
                    prev_limit, prev_bad = limit, bad
            except Exception as e:  # noqa: BLE001
                print(f"[voice] director error: {e}", flush=True)
                time.sleep(1)
