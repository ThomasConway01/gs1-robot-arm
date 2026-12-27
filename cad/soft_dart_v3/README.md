# Soft Dart V3

[Open the Bambu Studio project](Blaster_Soft_Dart_V3_P1S_Red_TPU_210C.3mf) · [STL](Blaster_Soft_Dart_V3.stl) · [STEP](Blaster_Soft_Dart_V3.step)

![V3 cross-section](Dart_V3_section.png)

## Print one prototype

Open the 3MF as a project to retain the settings. It contains one upright, hollow part for the P1S with a standard 0.4 mm nozzle, textured PEI plate and external red flexible spool. The first layer and remaining layers use 210°C, within the 200–220°C range on spool BB0715-01. The bed stays at 25°C. The stock printer startup sequence briefly calls for 250°C during flushing. The spool label does not establish Shore hardness.

The project uses 0.20 mm layers, Arachne walls, a 4 mm outer brim, no sparse infill and no supports. Bambu Studio 2.4.0.70 estimates 1.78 g without the brim and 1.83 g including it. Total estimated print time is 39 minutes. All 350 layers contain extrusion and the check slice produced no plate warnings. This is an editable project with no pre-sliced machine code.

## Changes and checks

The 12.1 mm hollow middle replaces the narrower 10.2 mm middle of V2. The wall remains 0.42 mm thick. The wider tube should resist sideways bending better, though the print has not been load-tested. Gradual curves join the two 13.35 mm bands to the body. The tip is rounded, hollow and free of inserts.

The bands span the 13.0 mm upper opening and 13.2 mm frame slot in the undeformed model. The tightest sampled radial clearance in the centered bore is only 0.078 mm. The fit depends on your print, seam and material flexibility. A physical feed test and straight flight are unverified.

Remove the brim, then inspect for split layers, a raised seam or a sagging tip. With power disconnected and launch bands removed, check that the dart slides freely in the loose barrel. Check that both bands remain supported during a slow manual cycle. Stop if it binds, folds or drops through the opening.

Run `build_dart.py` with FreeCAD Python to regenerate the STL and STEP. Run `python -B verify_fit.py` to check the STL against the adjacent assembly files.
