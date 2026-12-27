<div align="center">

<img src="person_tracker/static/brand/wordmark-dark.svg" alt="The Geneva Suggestion — GS-1" width="680">

<h3>3D-Printed AI-Tracking Robot Arm with a 100% Printable Built-In Dart Blaster</h3>

<p>
  <a href="https://youtu.be/_fG1aRkOcHg"><img src="https://img.shields.io/badge/YouTube-Watch%20the%20Build-FF0000?style=for-the-badge&logo=youtube&logoColor=white" alt="Watch on YouTube"></a>
  <a href="https://makerworld.com/en/models/3934402"><img src="https://img.shields.io/badge/MakerWorld-3D%20Print%20Profiles-00AE42?style=for-the-badge" alt="Download on MakerWorld"></a>
  <img src="https://img.shields.io/badge/Klipper-Manual%20Steppers-F05A28?style=for-the-badge" alt="Klipper">
  <img src="https://img.shields.io/badge/Vision-YOLO26--Pose-00B4D8?style=for-the-badge" alt="YOLO26-Pose">
  <img src="https://img.shields.io/badge/License-CC%20BY--NC--SA%204.0-lightgrey?style=for-the-badge" alt="CC BY-NC-SA 4.0">
</p>

</div>

---

<p align="center">
  <img src="docs/images/gs1_hero.jpg" alt="GS-1 Robot Arm with Built-In Dart Blaster" width="49%">
  <img src="docs/images/gs1_live_fire.gif" alt="GS-1 Live Fire Demo" width="49%">
</p>

**GS-1 (*"The Geneva Suggestion"*)** is a 3D-printed, 3-axis NEMA 17 robot arm upgraded with a **self-contained, 100% 3D-printed elbow dart blaster**, real-time **YOLO26-pose person tracking**, Klipper motion control, and a live browser HUD with voice lines.

Everything you need to build GS-1 is right here in one repository: **all 6 ready-to-print Bambu Studio `.3mf` print profiles (12 plates), all individual STL/STEP CAD files (including the remixed `thing:591230` base arm parts), Klipper firmware configs & macros, the control server, the YOLO26-pose computer-vision tracker, branding/decals, and the 18-page illustrated assembly guide**.

> **Watch the full build story on YouTube:** [How a Nerf Dart, a Shoelace, and a Sock Broke Me](https://youtu.be/_fG1aRkOcHg)
> **Download 1-Click Print Profiles on MakerWorld:** [GS-1 Tracking Robot Arm & Built-In Dart Blaster (MakerWorld #3934402)](https://makerworld.com/en/models/3934402)

---

## 3D Printable Files (`.3mf` / `.stl` / `.step`)

### Ready-to-Print Bambu Studio `.3mf` Profiles ([`print_profiles/`](print_profiles/))

All 6 profiles are pre-oriented for a **Textured PEI Plate** (0.4 mm nozzle, 0.20 mm layers) and verified to slice cleanly across Bambu Lab P1S / X1C / P1P / A1 / H2D printers:

| Print Profile | Material & Settings | Plates | Est. Time | Contents |
|---|---|---:|---:|---|
| [`GS1_01_Builtin_Blaster_Drive_PETG_P1S.3mf`](print_profiles/GS1_01_Builtin_Blaster_Drive_PETG_P1S.3mf) | PETG HF · 4 walls, 40% gyroid, no supports | 1 | 5.5 h | `ElbowDrive`, `DriveGear36T`, `SectorPinion`, horizontal-fiber `AxlePin`, `BandBar`, `RatchetPawl`, 2× `AxleClip` |
| [`GS1_02_Builtin_Blaster_Body_PETG_P1S.3mf`](print_profiles/GS1_02_Builtin_Blaster_Body_PETG_P1S.3mf) | PETG HF · 3 walls, 25% gyroid, Tree (build plate only) | 2 | 6.8 h | `Frame`, `Magazine`, `Follower`, `UpperBarrel` (no supports inside bore), `Shuttle` |
| [`GS1_03_Robot_Arm_Base_and_Gears_PLA_P1S.3mf`](print_profiles/GS1_03_Robot_Arm_Base_and_Gears_PLA_P1S.3mf) | PLA Basic · 4 walls, 25% gyroid, Tree (build plate only) | 6 | 44.6 h | All 9 base robot arm parts & stepper pinions (remixed from 4ndreas's `thing:591230`) |
| [`GS1_04_Cover_Caps_and_Nameplate_PLA_P1S.3mf`](print_profiles/GS1_04_Cover_Caps_and_Nameplate_PLA_P1S.3mf) | PLA Basic · 3 walls, 15% gyroid, no supports | 1 | 1.5 h | Custom `TC` pivot cover caps, base screw covers, M4 caps & `"THE GENEVA SUGGESTION"` nameplate *(add filament swap at Z = 2.4 mm / layer 13)* |
| [`GS1_05_PLA_Target_Bullets_x8_PLA_P1S.3mf`](print_profiles/GS1_05_PLA_Target_Bullets_x8_PLA_P1S.3mf) | PLA Basic · 2 walls, 0% infill, 4 mm brim | 1 | 1.3 h | 8× optional hollow target bullets |
| [`GS1_06_Soft_Dart_V3_Red_TPU_P1S.3mf`](print_profiles/GS1_06_Soft_Dart_V3_Red_TPU_P1S.3mf) | TPU 210 °C · Arachne, 0% infill, 4 mm brim | 1 | 0.65 h | Hollow flexible TPU dart (~1.8 g) |

### Individual CAD Files ([`cad/`](cad/))

| Folder | Contents |
|---|---|
| [`cad/base_arm_thing591230/`](cad/base_arm_thing591230/) | Base 3-axis robot arm STLs remixed from 4ndreas's [`thing:591230`](https://www.thingiverse.com/thing:591230) (`CC BY-NC-SA`). |
| [`cad/custom_caps_and_forearm/`](cad/custom_caps_and_forearm/) | Custom `TC` pivot cover caps, base screw covers, M4 plugs, and alternate NEMA 14 forearm (`STL` + `STEP`). |
| [`cad/builtin_blaster/`](cad/builtin_blaster/) | All 13 pre-oriented blaster STLs (`stls/`), `PLA_Blaster_All_Parts.3mf`, and `RobotArm_PLABlaster_Assembly.stl`. |
| [`cad/soft_dart_v3/`](cad/soft_dart_v3/) | Soft Dart V3 `STL`, `STEP`, and print/fit notes. |
| [`cad/nameplate_and_decals/`](cad/nameplate_and_decals/) | Single-extruder & AMS/MMU two-part nameplate STLs + printable vinyl decal sheet (`PDF` + `SVG`). |

---

## System Architecture

```text
  USB Webcam (720p/2K)
         │
         ▼
  person_tracker/app.py   ── FastAPI + Ultralytics YOLO26-pose (GPU)
  (Port 8000 / 3000)         • Tracks target pose in room angles (yaw + pitch)
         │                   • Phase-correlation auto-calibration (deg/mm)
         │ HTTP /api/jog/vel • Live web HUD + voice lines + Fire button
         ▼
  robot_control/app.py    ── Flask velocity-jog & gesture bridge
  (Port 5000)                • Owns dead-reckoned joint positions + 0.45 s dead-man timer
         │
         │ HTTP Moonraker API (Port 7125)
         ▼
  Klipper + Moonraker     ── Raspberry Pi + 3-driver stepper board (e.g. Ender 3 MCU)
  klipper/blaster_macros.cfg • joint1: Waist yaw   (NEMA 17)
                             • joint2: Shoulder pitch (NEMA 17)
                             • joint3: Built-in 14.4:1 sector-gear blaster (NEMA 17)
```

<p align="center">
  <img src="docs/images/gs1_blaster_closeup.jpg" alt="Built-in PETG Blaster Breech with Red TPU Soft Dart V3" width="49%">
  <img src="docs/images/gs1_dashboard.jpg" alt="GS-1 Live Tracking Dashboard on iPad" width="49%">
</p>

---

## Software & Docs Overview

| Path | Description |
|---|---|
| [`klipper/blaster_macros.cfg`](klipper/blaster_macros.cfg) | Production Klipper macros (`BLASTER_HOME`, `BLASTER_FIRE`, `NERF_FIRE`, `BLASTER_NUDGE`) tuned for the 14.4:1 drive (`576.0 mm` per 360° shot) with anti-slip speed & accel defaults. |
| [`klipper/printer.example.cfg`](klipper/printer.example.cfg) | Reference Klipper `printer.cfg` showing `manual_stepper` configuration for `joint1`, `joint2`, and `joint3` (using `rotation_distance: 40`). |
| [`robot_control/`](robot_control/) | Flask web console & Moonraker bridge (`app.py`, `gestures.py`, `gestures_store.py`, `bt_control.py`, web UI). Streams chunked velocity jogs with a 0.45 s dead-man safety stop. |
| [`person_tracker/`](person_tracker/) | FastAPI + Ultralytics **YOLO26-pose** webcam person tracker (`app.py`), closed-loop room-angle follower (`arm.py`), voice/SFX announcer (`audio.py`), and tactical web HUD (`dashboard.html`). |
| [`branding/`](branding/) | GS-1 persona voice script (`voice_lines.json`), sound generator (`make_sounds.py`), and nameplate print notes (`nameplate_README.txt`). |
| [`docs/PLA_Blaster_Assembly_Guide.pdf`](docs/PLA_Blaster_Assembly_Guide.pdf) | **18-page illustrated step-by-step assembly guide** covering print settings, hardware clearances, bench build order, Klipper direction checks, troubleshooting, and open design notes. |

---

## Quick Start

### 1. Klipper Setup (Raspberry Pi + Stepper MCU)

1. Copy [`klipper/blaster_macros.cfg`](klipper/blaster_macros.cfg) into your Klipper config directory (usually `~/printer_data/config/`).
2. Configure `[manual_stepper joint1]`, `[manual_stepper joint2]`, and `[manual_stepper joint3]` with `rotation_distance: 40` in your `printer.cfg` (see [`klipper/printer.example.cfg`](klipper/printer.example.cfg) for a complete template).
3. Include the blaster macros in `printer.cfg`:
   ```ini
   [include blaster_macros.cfg]
   ```
4. **Direction check (before installing the blaster gear set!):**
   Run `BLASTER_NUDGE DEG=30`. Viewed from the 36T gear side (`-Y`), the 36T gear must rotate **anticlockwise** (top moving rearward, pulling the shuttle back). If it turns clockwise, invert `joint3`'s `dir_pin` or set `variable_dir: -1` in `blaster_macros.cfg`.

Available Klipper macros:
- `BLASTER_HOME` — Enables `joint3` and zeroes position (shuttle resting forward).
- `BLASTER_FIRE` — Fires 1 shot (`576 mm` = one 360° sector turn). Optional params: `COUNT=1..8`, `SPEED=4..20` (default `12 mm/s`), `ACCEL=50..400` (default `150 mm/s²`).
- `NERF_FIRE` — Drop-in compatibility alias called by `person_tracker --nerf`.
- `BLASTER_NUDGE DEG=15` — Slowly advances the sector gear for parking or clearing jams.

---

### 2. Arm Control Bridge (`robot_control/`)

Runs on the Raspberry Pi or any PC on the same LAN as Moonraker:

```bash
cd robot_control
pip install -r requirements.txt

# Point to your Raspberry Pi's Moonraker instance
export MOONRAKER_URL="http://<your-pi-ip>:7125"   # PowerShell: $env:MOONRAKER_URL="http://<your-pi-ip>:7125"
python app.py
```

The arm console runs on **`http://127.0.0.1:5000`**.

---

### 3. Live AI Person Tracker & HUD (`person_tracker/`)

Requires Python 3.12–3.13, [`uv`](https://docs.astral.sh/uv/), a USB webcam, and an NVIDIA GPU (tested on a GTX 1050 Ti at ~15–20 FPS / ~21 ms inference; CPU fallback also works at lower FPS).

```bash
cd person_tracker

# Local dashboard on http://127.0.0.1:8000 with arm tracking & live firing enabled:
uv run app.py --arm-url http://127.0.0.1:5000 --nerf

# Reachable from a tablet/iPad on your LAN + play voice lines on laptop speakers:
uv run app.py --host 0.0.0.0 --port 3000 --arm-url http://127.0.0.1:5000 --nerf --speaker

# List available webcams if you have more than one:
uv run app.py --list-cameras
```

> **Note:** `yolo26s-pose.pt` downloads automatically on first launch via Ultralytics.

Once the dashboard is open:
1. Click **Recalibrate** — GS-1 automatically nudges `joint1` (yaw) and `joint2` (pitch) and measures image shift via phase correlation to learn exact `deg/mm` and motor polarity.
2. Click **Set centre here** at your neutral aim point.
3. Toggle **Follow** to track targets in real time, and press **Fire** (or `Space`) to cycle the built-in blaster.

---

## Hardware Bill of Materials (BOM)

<p align="center">
  <img src="docs/images/cad_overview.png" alt="GS-1 CAD Assembly Overview" width="49%">
  <img src="docs/images/cad_mechanism_xray.png" alt="Sector Gear & Shuttle X-Ray" width="49%">
</p>

### Built-In Blaster Hardware
- **8× M3 × 10 mm socket head cap screws** — mounts `Blaster_Frame` onto upper-arm elbow cheeks (reused from elbow cover caps; Maker's Supply `AA159`)
- **5× M3 × 12 mm socket head cap screws + 5× M3 hex nuts** — bolts `Blaster_UpperBarrel` onto `Blaster_Frame` *(use **12 mm max** — M3 × 14 mm or longer will collide with the 48T elbow drive gear teeth! Maker's Supply `AA038` & `AB005`)*
- **2–4× #64 rubber bands** (`89 × 6.4 mm`) — always install in **symmetric pairs** (1 per side indoor default; 2 per side max)
- **Ammo:** Standard **Nerf Elite 12.7 × 72 mm foam darts** and/or printable **TPU Soft Dart V3**

### Base Robot Arm Hardware (`thing:591230`)
- **8× 608ZZ ball bearings** *(Maker's Supply `EA028` ×4 packs)*
- **M8 bolts** (60 mm & 65 mm) & self-locking M8 nuts
- **M4 × 16 mm screws** *(Maker's Supply `AA067` ×3 packs)* & M4 self-locking nuts

### Electronics
- **3× NEMA 17 stepper motors** (~0.30–0.40 N·m, e.g. 17HS4401-class)
- **Klipper-compatible stepper controller board** (e.g. spare Ender 3 mainboard or any 3+ driver Klipper MCU) + **24 V PSU**
- **Raspberry Pi** (or Linux SBC) running **Klipper + Moonraker**
- **USB Webcam** mounted on the barrel front (e.g. UGREEN 2K / standard 720p+ UVC webcam)
- **Host PC / Laptop** to run `person_tracker`

---

## Safety Notes

- **Wear eye protection** whenever rubber bands are fitted or testing the blaster.
- Use **foam Nerf darts or soft TPU darts only** around people, and stick to **1 rubber band per side** indoors. Never aim at faces, eyes, or pets.
- After any power cut or emergency stop, treat the blaster as loaded: point in a safe direction, remove the magazine, and park the drive with `BLASTER_NUDGE`. Do **not** manually lift the ratchet pawl while the shuttle is under tension.

---

## Credits & License

- Base 3-axis robot arm frame & waist/shoulder gears are remixed from **[Printable Robot Arm (thing:591230)](https://www.thingiverse.com/thing:591230)** by **4ndreas (ChaozLabs)** under **CC BY-NC-SA**.
- Everything in this repository is licensed under **[Creative Commons Attribution-NonCommercial-ShareAlike 4.0 (CC BY-NC-SA 4.0)](LICENSE)**.
