# room

Config-driven generator of **synthetic X-ray rooms** for the X-ray room digital twin. Every room is
a self-contained, **Isaac-Sim-ready USD**: meters, Z-up, UsdPreviewSurface materials with
procedural textures, UsdLux lights, physics colliders and semantic labels. The pipeline works like
[mpfb-humans](../mpfb-humans/README.md): YAML configs + a seed → N distinct, reproducible
rooms, each in its own folder with metadata and a floor plan.

Every room has:

- a **20 × 18 ft (6.10 × 5.49 m)** interior footprint and a room height of 2.88 m (configurable). The beam runs
  across the room; the complete machine needs at least 5.38 m there (GE manual). Narrower rooms drop the table;
- a small **check-in room outside the X-ray room**, attached to its entrance-end wall, with a check-in monitor
  (bench, hooks, gown shelf, mirror and chair are optional: `room.changing_room.furniture`). Its **entrance** (outer
  door from the corridor) is the only way into the suite, and a **connecting door** leads into the X-ray room. Patient
  flow: entrance → check-in room → connecting door → X-ray room → floor marker;
- the **GE PACE ET** (Definium Pace Select ET) at the sizes and clearances of GE's pre-installation manual:
  - **wall stand**: 2.14 m column on a dark base, 62 cm detector housing with AEC marks and side grips, height 0.29–1.81 m;
  - **tube stand** on a 2.73 m floor rail **parallel to the beam**: 2.29 m column, arm, tube head with collimator, camera
    pod and 12-inch touch console, cable hoses;
  - **elevating table** (2.35 × 0.85 m) on the beam line, 2.14–2.29 m from the wall stand;
  - **system cabinet** (generator) in the corner beside the wall stand, with the autonomous monitor above it.

  The source stands at **SID 1.80 m for chest** or **1.00 m for spine** (`equipment.exam`). The covers carry the
  Quest Global logo (`equipment.branding`);
- a **floor marker** where the patient stands: tape outline, footprints and a centre line, plus a
  `PatientStand` anchor that a synthetic human can be referenced onto. Tape colours are dark
  (amber, charcoal, blue) and always darkened to contrast with the floor;
- an **entrance marker** just inside the connecting door, the first point on the patient's way
  through the X-ray room (they walk over it; tape outline + footprints facing into the room, `EntranceStand` anchor);
- **bright ceiling panel lights** (two rows of 2×4 ft panels). Illuminance is drawn from 1000–2200 lux (mean 1500; the
  doc asks for 100–1000). The default light is cool white (4500–6500 K), even and nearly shadow-free. Warm and neutral
  light, directional lamps and medium / high contrast are switches in `variations.yaml`;
- **mild glare** on equipment surfaces: semi-gloss clearcoat paint and machined metal;
- **cameras** (configurable in `configs/cameras.yaml`): two high in the corners of the wall
  opposite the connecting door (`CeilingCam_FarLeft`, `CeilingCam_FarRight`), one in the check-in room (`CeilingCam_CheckIn`),
  and `Viewer_Entrance` outside the entrance. All are `UsdGeom.Camera` prims with resolution, ready for
  Replicator. The two X-ray-room cameras are **auto-framed for patient coverage**: their position near
  the corner, aim and lens are solved so that together they see the patient on the floor marker (head
  to feet, arms out), the whole walk connecting door → marker, and the patient on the table or
  stretcher, with occlusion by equipment and props checked. A room that misses this is resampled;
  `<id>.json → camera_coverage` reports the result;
- four **Intel RealSense D455 RGB-D exam cameras** (`cameras.yaml → sensors.d455`, `exam_cameras`), each
  a colour + depth camera pair with datasheet optics. They record the patient's X-ray poses in the later
  patient pipeline:
  - `RealSense_D455_Left` / `RealSense_D455_Right`: on **tripods 1.4 m beside the detector centre** and 0.4 m in front of
    it, lens at **1.0 m**, looking straight across (portrait, feet to head);
  - `RealSense_D455_Front`: on the **right side of the source** (13.4 cm sideways, 24.2 cm towards the patient, 1.15 cm
    up from the focal spot), turned **6°** towards the beam; 1.50 m from the detector housing at SID 1.80 m;
  - `RealSense_D455_Top`: on an arm on the **wall-stand column**, **0.2 m** in front of the detector, looking down.

  Positions follow `docs/synthetic-room.md` (A3). Every value is configurable (fixed or `[min, max]`). Tripods are floor
  obstacles; a blocked tripod moves further out, never closer;
- a **collimator field (FOV) light** (`equipment.yaml → tube_stand.fov_light`): `Collimator/FOVLight`, a DiskLight
  with a generated IES profile that projects a sharp 35 × 43 cm rectangle at the SID (like a real collimator light).
  It is invisible until switched on (the patient pipeline turns it on for 1 s per exposure). The profile is
  `textures/fov_field.ies`;
- a **corridor** outside the entrance (`room.yaml → corridor`): a walkable floor slab (collider) and a 2×4 ft
  ceiling-height panel light, in front of the entrance door, so a patient can arrive and leave in the patient pipeline;
- **placement on import**: the room is centred on the stage origin and turned so the **entrance door
  faces the viewer** (−Y by default), and Isaac opens the file with the viewport in front of the door;
- **fixed layout, varied appearance** (default, `variations.randomize_layout: false`): every room has the
  same layout (`variations.fixed_layout`), and only walls, floor, colours, colour temperature and lux change;
- **materials and objects of the doc**: walls white / beige / gray / tiled, floor vinyl / tile / concrete, clutter
  (chairs, lead aprons, mobile lead screen, cable runs), PACE ET table, stretcher or neither. The floor always
  differs from the walls by at least ΔE 10 (`materials.min_floor_wall_delta_e`).

A layout solver places everything without overlaps. The tube→detector beam corridor, the door
swings and the floor marker stay clear. Grid searches check that a person can walk from the entrance
through the check-in room to the connecting door, and from there to the floor marker.

## Setup (one time, ~2 min)

| Item | Version |
|---|---|
| Python | ≥ 3.10 (tested 3.12) |
| Packages | `pyyaml numpy usd-core pillow pytest` (no Blender, no Isaac Sim needed to generate) |
| Blender | optional, only for `scripts/blender_preview.py` QA renders |

```bash
cd synthetic-data-generation/room
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/check_env.py          # must end with [preflight] PASSED
```

`configs/export.yaml → output_root` is where runs go (default
`synthetic-data-generation/output/rooms`).

## Quick start

```bash
.venv/bin/python scripts/run_pipeline.py                         # variations.count rooms (default 1)
.venv/bin/python scripts/run_pipeline.py --count 20 --seed 7     # 20 other rooms
.venv/bin/python scripts/run_pipeline.py --set equipment.exam=spine              # SID 1.00 m; any config value works like this
.venv/bin/python scripts/run_pipeline.py --height 2.9                            # fixed room height (m)
.venv/bin/python scripts/run_pipeline.py --set room.ceiling_height_ft=9          # ... or in feet
.venv/bin/python scripts/run_pipeline.py --set 'variations.cct_class={warm: 1}'    # warm light
.venv/bin/python scripts/run_pipeline.py --set 'variations.wall_finish={white: 1}' --set 'variations.floor_material={vinyl: 1}'
.venv/bin/python scripts/run_pipeline.py --set cameras.cameras.CeilingCam_CheckIn.enabled=false
.venv/bin/python scripts/run_pipeline.py --set variations.patient_support="{stretcher: 1}"
.venv/bin/python scripts/run_pipeline.py --resume --run-dir <output_root>/run-<timestamp>
.venv/bin/python scripts/run_pipeline.py --only R0002 --run-dir <output_root>/run-<timestamp>  # same spec, rebuilt
.venv/bin/python scripts/sample_rooms.py --count 12 --plans /tmp/plans   # layouts + floor plans only, no USD
```

A room takes about 1 s. Each run creates `<output_root>/run-<timestamp>/`:

```
run-20261020-090218/
├── rooms/R0001/{R0001.usd, R0001.json, R0001_plan.png, textures/}
├── manifest.json  rooms.csv  summary.json  results.json  contact_sheet.png
├── config_snapshot/  resolved_config.json  preflight.json
└── logs/{pipeline.log, errors.log, rooms/R0001.log}
```

Exit codes: `0` all rooms ok/warn · `1` at least one failed · `2` config or preflight error.

## Using the rooms in Isaac Sim

* *File → Open* `R0001.usd`: the room sits centred at the origin with the entrance door facing the
  viewer, and the viewport starts in front of the door (`export.placement`). You can also drag the
  file into your stage as a reference (the placement comes along). Keep the folder intact, because
  textures are referenced relative to the USD.
* Cameras: pick `CeilingCam_FarLeft`, `CeilingCam_FarRight`, `CeilingCam_CheckIn`, `Viewer_Entrance` or an exam camera stream
  (`RealSense_D455_Front_RGB`, `RealSense_D455_Left_Depth`, …) in the viewport camera menu. The big grey camera
  shapes in the viewport are Isaac's camera icons, not geometry (hide: eye menu → *Show By Type → Cameras*).
  `isaac/capture_cameras.py`
  renders RGB, segmentation and depth from them with Replicator; `--only exam` captures just the D455
  streams.
* Room plus patient: `python isaac/compose_scene.py R0001.usd --human <humans run>/humans/H0001/H0001.usd`
  writes `scene_R0001_H0001.usda`. The human stands on the marker facing the detector, and the
  detector and tube are set to the human's T7 (chest) height. See [isaac/README.md](isaac/README.md).
* Light calibration (once): see [docs/03_usd_isaac_sim.md](docs/03_usd_isaac_sim.md#lux-calibration).

## Configure

| File | Controls |
|---|---|
| `configs/variations.yaml` | count, seed, weights of every categorical choice (finishes, CCT class, lighting type, contrast, table / stretcher, …) and the fixed layout |
| `configs/room.yaml` | footprint, room height (`ceiling_height_m` / `ceiling_height_ft`), wall thickness, entrance and check-in room sizes, doors, walk-path clearance |
| `configs/equipment.yaml` | PACE ET: wall stand, detector, grips, tube stand, rail, table, cabinet, exam (SID), logo, floor marker; optional `asset:` per part to use real CAD/USD |
| `configs/materials.yaml` | wall / floor / ceiling / door finishes, colour jitter, glare level and equipment finishes |
| `configs/lighting.yaml` | lux distribution, CCT ranges, panels, directional lamps, contrast levels, indirect gain, `lux_calibration` |
| `configs/props.yaml` | clutter items (probability / count, size, colours, fixed spots), stretcher, optional check-in furniture |
| `configs/cameras.yaml` | cameras: mount, target, focal length, resolution, jitter, housing; enable/disable each. D455 sensor model and exam cameras (tripod distances / height, source and column mounts, orientation, streams) |
| `configs/export.yaml` | output root, workers, USD format, **placement** (door facing, origin, viewport), colliders, rigid bodies, semantics, preview |
| `configs/logging.yaml` | log levels, files, rotation |

The machine is modelled from GE's public pre-installation manual and product photos, **not from GE CAD**.
`equipment.yaml` marks each size as taken from the manual or estimated from its drawings. To use CAD, point
`wall_stand.asset`, `tube_stand.asset`, `table.asset` or `cabinet.asset` at a converted USD.

## Documentation

1. [Overview, coordinate frame & layout rules](docs/01_overview.md)
2. [Configuration reference](docs/02_configuration.md)
3. [USD structure & Isaac Sim](docs/03_usd_isaac_sim.md)
4. [Metadata schema](docs/04_metadata_schema.md)
5. [Isaac Sim scene composition](isaac/README.md)

## Tests

```bash
.venv/bin/python -m pytest -q tests      # config, sampling, layout, photometry, USD build (~2 min)
```

## QA renders (optional, Blender)

```bash
blender -b --python scripts/blender_preview.py -- <run>/rooms/R0001/R0001.usd          # Workbench, ~10 s
blender -b --python scripts/blender_preview.py -- <run>/rooms/R0001/R0001.usd out --eevee
blender -b --python scripts/blender_preview.py -- <run>/rooms/R0001/R0001.usd out --cameras  # + each USD camera
```

These write `R0001_view1/2/3.png`, `R0001_top.png` and, with `--cameras`, `R0001_cam_<name>.png`. Blender light units differ from RTX, so use
the renders to check geometry, not brightness.
