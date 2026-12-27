THE GENEVA SUGGESTION - nameplate
Size: 120 x 26 mm, plate 2.4 mm + raised text/frame 1.0 mm (total 3.4 mm).
Holes: 2 x M3 (3.4 mm) on 104 mm centres. Or just glue it.

Single-extruder two-colour print (filament swap):
  1. Load ink/black (or navy). Slice nameplate.stl flat, 0.2 mm layers, no supports.
  2. Add a colour change (M600 / 'pause at height') at Z = 2.4 mm,
     i.e. before layer 13 at 0.2 mm layers.
  3. Swap to signal orange and resume.

Multi-material printer (AMS/MMU): load nameplate_plate.stl and nameplate_raised.stl
as one object with two parts and assign black and orange.
