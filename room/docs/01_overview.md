# 1. Overview, coordinate frame & layout rules

## 1.1 Pipeline

| Stage | Code | What happens | Output |
|---|---|---|---|
| preflight | `pipeline/orchestrator.py:preflight` | Python, packages, output folder, disk, asset paths | `preflight.json` |
| sample | `sampling/sampler.py` | seed → every random choice of a room (finishes, light, SID, heights, props wanted) | spec |
| layout | `layout/solver.py` | spec → floor positions; unsolvable → resample (`attempt + 1`) | `manifest.json` |
| build | `usd/build.py` (one process per room) | textures, materials, shell, check-in room, equipment, marker, props, lights, cameras (incl. D455 exam cameras + stands) | `<id>.usd`, `textures/` |
| validate | `pipeline/validate.py` | Isaac-Sim checks (03 §3.4) | `results.json` |
| report | `metadata/` + `preview/` | metadata JSON, floor plan, CSV, summary, contact sheet | `<id>.json`, `<id>_plan.png`, … |

Every room gets its own random streams: `random.Random("<seed>:<index>:<attempt>:<stream>")`. The
same seed always gives the same rooms, and adding rooms (a larger `count`) does not change the
existing ones. `--resume` and `--only` reuse the run's `manifest.json`, so specs and layouts stay
identical even when the code that builds the USD changes.

## 1.2 Coordinate frames

There are two frames:

* **Room frame**: all geometry is authored in it, and the layout, the floor plan and most metadata use it.
* **Stage frame**: the root prim `/Room` carries a `translate` + `rotateZ` (`export.placement`) that
  centres the room at (0, 0, 0) and turns it so the entrance's outside faces `door_facing` (−Y,
  towards the viewer). Its formula is `p_stage = rotateZ(yaw) · p_room + translate`. `<id>.json`
  gives the placement and the key anchors / cameras in both frames (`*_stage`).

Room frame:

* Meters, Z-up (Isaac Sim default stage).
* Origin = the X-ray room's interior floor corner at the **entrance end**. x runs along the room
  (0 … length), y across it (0 … width), and the floor top is at z = 0.
* Outer walls (`wall_thickness_m`) are built **outside** the footprint, so the footprint is the
  clear interior of the X-ray room.
* The **check-in / changing room is outside the footprint**, behind the entrance-end (west) wall,
  so its coordinates have x < 0.
* "Left/right" detector side = looking into the room from the entrance end (+X): left = north wall
  (y = width), right = south wall (y = 0).

Plan view (default room: check-in room in the south corner, detector on the north wall):

```
 x = 0                                                                       x = L
   ┌──────────────────────────────────────────────────────────────────────────┐ north (y = W)
   │ lead screen   chairs                    [WALL STAND]       [cabinet]      │
   │                                              Top                          │
   │                           Left ○ ← 1.4 m → [marker] ← 1.4 m → ○ Right     │
   │ aprons                                        ↑ beam        ║             │
   │                                         Front + SOURCE ─────╫ column      │
   │                                          ┌─────────┐        ║ rail        │
   └──────────────┐                           │  TABLE  │        ║             │
   ┌─CHECK-IN─────┤                           │         │                      │
 E ▯  (x < 0)     ▯ C [entrance marker]       └─────────┘                      │
   └──────────────┴───────────────────────────────────────────────────────────┘ south (y = 0)
 E = entrance (outer door of the check-in room, from the corridor)   C = connecting door
 Front / Left / Right / Top = RealSense_D455_* (left / right = the patient's, facing the detector)
```

## 1.3 Layout order and rules

Patient route: corridor → **entrance** (outer door of the check-in room) → **check-in room**
(changes) → **connecting door** → X-ray room → **entrance marker** → **floor marker**. The
check-in room is the only way into the X-ray room.

1. **Check-in room** outside the X-ray room, against its west wall, in the north or south corner
   (`changing_room_corner`), size from `room.changing_room`, with its own floor, ceiling and outer
   walls. The **connecting door** sits in the shared west wall and swings into the X-ray room; a
   clearance zone (`walk.door_clearance_m`) is kept in front of it.
2. **Entrance** = the check-in room's outer door from the corridor: on its west wall or on its outer
   side wall (in line with the X-ray room's north / south wall), by `entrance_wall` weight, falling
   back to the other wall when it does not fit. A sampled width wider than the wall allows is narrowed,
   down to `entrance.min_width_m` (noted in `layout_notes`). It swings out into the corridor.
3. **Wall stand** on the long wall **opposite the check-in room** (`wall_stand.wall: opposite_checkin`), at the **far end**
   from the connecting door (`placement: far_end`), as far as the rail and the side-camera tripods allow. Its back
   keeps GE's 204 mm to the wall.
4. **Tube stand**: the rail runs **parallel to the beam** at the right of a patient facing the detector, its rear side
   1.028 m from the beam line, at least 0.42 m from the wall. The column stands at the SID of `equipment.exam`; every SID
   in `equipment.sid_m` lies inside the 2.09 m rail travel. The SID counts to the image plane, 5.8 cm behind the
   housing front (`detector.plane_depth_m`).
5. **Floor marker** centred on the detector, `stand_gap_m` in front of the housing. **Entrance marker**
   `entrance_marker.distance_from_door_m` inside the connecting door, facing into the room.
   **Exam-camera tripods** (`RealSense_D455_Left` / `_Right`): `lateral_m` beside the detector centre and `forward_m` in
   front of the housing. A blocked tripod moves further out (`lateral_search`); if no spot works, the room is resampled.
6. **Keep-out zones** (no objects, walking allowed): beam corridor between the detector face and the
   collimator (`beam_corridor_half_width_m`), door swings and door clearances, marker + 0.3 m.
7. **Check-in room**: monitor on the wall. With `room.changing_room.furniture: true` also a bench, hooks, shelf, mirror
   and chair, clear of both doors.
8. **Table** on the beam line, at the middle of GE's 2.14–2.285 m range to the wall stand; dropped when the room is
   narrower than about 5.38 m. (A stretcher goes wherever it fits.) Then the **system cabinet** in the corner beside the
   wall stand and the **props**: lead screen, apron rack, chairs, first at their configured `place`, then searched. An item
   that does not fit is **dropped** and listed in `<id>.json → props_dropped`.
9. **Walk check** after every placement: on a 5 cm grid with obstacles grown by `agent_radius_m`, a
   breadth-first search from just inside the connecting door must reach the floor marker. The
   check-in room has its own check, from the entrance to the connecting door.
10. **Cable runs**: a floor cable cover from the rail end to the system cabinet, and a wall conduit next to
    the wall stand.
11. **Ceiling panels**: `rows_exam` rows of `count_exam` panels over the X-ray room and one 2×2 panel in the check-in room.
12. **Cameras** (`layout/cameras.py`, own random stream, so changing camera settings never changes the room):
    * `far_wall_left/right`: the east wall (opposite the connecting door), `wall_offset_m` off the
      wall and `ceiling_gap_m` below the ceiling. Left/right is as seen from the connecting door.
      With `auto_frame` (default), the solver (`layout/coverage.py`) does the following:
      1. It samples the patient's actions: standing on the marker (6 heights + arms), the grid path
         connecting door → marker (hips, head and feet every 0.4 m), lying on the table or
         stretcher, and the exam floor.
      2. It tries mount positions every 0.1 m near the camera's corner: along the far wall (`search_fraction`) and, for
         `CeilingCam_FarRight`, along the side wall (`search_side_wall_m`), because the tube column hides the patient
         from the corner itself.
      3. At each position it aims at the angular centre of the points and takes the longest lens
         (8–18 mm) that frames them.
      4. It counts the points that are in frame and not hidden behind 3-D boxes of the stands,
         props and exam-camera heads, and picks the best-scoring position.
      * The union of both cameras must reach `coverage.required` (marker 100 %, walking body 95 %,
        support 90 %); otherwise the layout is resampled.
    * `checkin_corner`: the check-in room corner farthest from the connecting door.
    * `entrance_outside`: in front of the entrance (the check-in room's outer door).
    * Then position / target jitter and focal length are applied.
13. **Exam cameras** (Intel RealSense D455 RGB-D; `solve_exam_cameras`, own random stream). They record
    the patient's X-ray poses in the later patient pipeline:
    * `RealSense_D455_Left` / `RealSense_D455_Right`: on their tripods, lens at 1.0 m, **portrait** (upright camera, tall
      image, 87° vertical: feet to head), looking parallel to the detector (`yaw_deg: 0`, no tilt).
    * `RealSense_D455_Front`: in the camera pod on the right side of the source, `offset_m` [0.134, 0.242, 0.0115] from the
      focal spot, portrait, turned `yaw_deg` 6° towards the beam. It is 1.50 m from the housing at SID 1.80 m (chest) and
      0.70 m at SID 1.00 m (spine). At the spine SID it is only about 0.2 m from the axis of a patient on the floor marker
      and sees part of the body (reported as a warning).
    * `RealSense_D455_Top`: arm on top of the wall-stand column, 0.2 m in front of the housing, lens at 2.40 m; landscape,
      looking down. It does not move with the detector.
    * Every exam camera's USD `focusDistance` is the distance to its patient aim point (`focus_distance_m`),
      `fStop` 0. Each has two camera prims named `<rig>_RGB` and `<rig>_Depth`.
    * Each camera records `movement_coverage` (the fraction of movement-zone points in frame). A value
      below `min_movement_coverage` is a warning. A patient closer than the D455 minimum depth (0.6 m)
      is reported as a note plus `within_depth_range: false`.

## 1.4 Fixed or randomized layout

`variations.randomize_layout` (default **false**) decides what changes from room to room:

| | `false` (default) | `true` |
|---|---|---|
| layout: room height, check-in room size / corner, doors (size, position, swing angle), detector side / height, table / stretcher, props and their positions, light panels, all camera poses | one fixed layout for every room (`fixed_layout`) | sampled per room |
| appearance: wall finish + colour, floor material + colour, door / equipment / tape colours, CCT, lux, lighting type, contrast | sampled per room | sampled per room |

The sampler draws the two groups from separate random streams (`layout_spec` and `spec`). With a
fixed layout, every room replays the same layout stream, and the first accepted layout attempt is
reused, so each room costs one layout solve. `variations.fixed_layout` then replaces the door, check-in room and
equipment values, so changing other settings does not reshuffle the room. With `fixed_layout: null` the layout comes
from `layout_seed`.

## 1.5 Distributions

Categorical choices are independent weighted draws. They are not exact quotas as in
mpfb-humans, because layout rejections would break quotas. For small counts (e.g. 3 rooms) the
achieved shares therefore differ from the weights; `summary.json` shows configured vs achieved.
Two rules shift the shares slightly: a room is resampled when its layout fails, and the entrance
falls back to the check-in room's other wall when it does not fit. With a fixed layout all shares are of
the single layout, except the appearance choices.
