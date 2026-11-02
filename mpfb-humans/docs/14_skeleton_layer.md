# 14. Skeletal layer

The skeleton is a **separate, swappable layer**. The body, skin, clothing and hair build does not depend on it, so the
skeleton can be changed later without touching the rest of the pipeline.

```
configs/skeleton.yaml -> layer: zanatomy | procedural | none
sdg_humans/skeleton/
├── __init__.py        registry (LAYERS), SkeletonLayer base, LayerContext, LayerResult
├── procedural.py      'procedural' (bones built in Blender, MPFB rig) and 'none'
└── zanatomy/          'zanatomy': Z-Anatomy skeleton fitted into the finished body
    ├── __init__.py    ZAnatomyLayer: checks -> fit -> USD rewrite -> metadata
    ├── reference.py   the reference package (assets/zanatomy)
    ├── fit.py         torch fit of the skeleton into the body
    ├── weights.py     MakeHuman -> anatomical skin weights
    └── usd_rig.py     rig swap, re-skinning and bone meshes in the USD (usd-core)
```

| Layer | Bones | Rig in the USD | Where it runs |
|---|---|---|---|
| `zanatomy` (default) | 158 Z-Anatomy meshes (156 bones + teeth), `bone_*` / `teeth_*`, purpose `guide` | **anatomical**: `SkelOrigin` + 156 Z-Anatomy joints only (radius under ulna, see below) | host, after `usd_post`, before validation |
| `procedural` | ~80 schematic meshes (docs/11) | MPFB default rig + `LM_*` / `AN_*` landmark joints | Blender build |
| `none` | – | MPFB default rig + landmark joints | – |

## Where the layer runs in the pipeline

```
Blender build:  body … clothing → floor → landmarks → measure
                → [procedural: anatomy bones] | [zanatomy: save the closed body → work/<id>/skeleton_body.npz]
                → finalize → preview → USD export → metadata
host:           usd_post (clothing holes, SkelOrigin root) → skeletal layer apply() → validate
```

A layer declares three things:
- `builds_in_blender`: the Blender build makes the bones.
- `needs_body_dump`: Blender saves the full closed body for `apply()`. The exported body has holes under clothes
  and may lack vertices under shoes.
- `rig_replaced`: animation that drives MPFB joint names (`export.animation`) is skipped with a warning.

`apply(ctx) -> LayerResult` returns the `anatomy` and `skeleton` metadata blocks, the landmark joint path changes and
any warnings. The orchestrator merges them into `<id>.json` (also `skeleton_layer`, `versions.skeleton_layer`).

**Adding a skeleton:** write a module with a `SkeletonLayer` subclass, register it in `LAYERS`, and add its settings
block under its name in `skeleton.yaml`. Nothing else changes.

## The `zanatomy` layer

The method comes from the research spike `../zanatomy-humans/spike` (REPORT.md, step S9). There it was the only
approach that keeps the human realistic.

1. **The human is not changed.** The layer works in skeleton space. It first checks that the saved closed body
   matches the exported body (≤ `body_match_tolerance_mm`).
2. **Fit** (`fit.py`, about 10–15 s per human on 2 CPU cores; 14–20 s for the whole layer). Every anatomical bone gets a rotation, a length scale
   (0.78–1.28 of the stature scale) and a breadth/depth scale (0.67–1.49). Children attach at the parent's scaled
   point, so the skeleton stays connected and every bone keeps its real shape. Losses:
   - **joint prior:** each joint where its ring of reference-skin vertices puts it (MakeHuman topology gives the
     vertex correspondence);
   - **bony landmarks in reverse:** 59 landmarks, each placed at its skin point minus a soft-tissue depth, with the
     depths scaled by BMI. Where published sex-specific depths exist (`tissue_by_sex`), they are used instead:
     greater trochanter = a · BMI + b (women 3.4795 · BMI − 38.015, men 2.3415 · BMI − 33.444 mm; Dufour et al.
     2012, Osteoporos Int 23:513, Framingham, equations as corrected in the erratum Osteoporos Int 25:1657, 2014),
     iliac crest + 13 mm for women from 36 years on (Town et al. 2023, PLoS ONE 18:e0283012, sex term of the
     older-adult equations; the younger-adult equations have none);
   - **hip centres** (`hip_centre`): the femoral heads at the hip-joint width of Harrington et al. 2007 (J Biomech
     40:595), 0.33 × inter-ASIS width + 7.3 mm each side of mid-ASIS, from the human's skin ASIS landmarks. The
     regression is sex-independent (Hara et al. 2016, Sci Rep 6:37707). Width only: its AP and vertical terms depend
     on skin vs bone depth, so the joint prior keeps those. `pelvis` and `sacrum` have their own depth (Z) scale
     (`depth_bones`), so the pelvis can widen without deepening;
   - **containment:** bones inside the skin; faded in once the skeleton is placed;
   - **symmetry** and **smoothness** (vertebra and rib chains).
3. **USD rewrite** (`usd_rig.py`):
   - the Skeleton becomes `SkelOrigin` + the 156 Z-Anatomy joints;
   - every skinned mesh is re-weighted. Limb, girdle and head bones map 1:1. The MakeHuman spine/neck weights are
     split over the 24 vertebrae by projecting onto the fitted vertebra chain. Top 4, normalised;
   - the Z-Anatomy meshes are added under `<SkelRoot>/ZAnatomy`, rigid to their bone, with one bone material;
   - the CC BY-SA attribution goes in `customLayerData`.
4. **Metadata** (`<id>.json`):
   - `anatomy = {source: zanatomy, reference_version, bone_meshes[], fit{…}, points_m{…}}`. `points_m` holds the
     fitted joint centres and bony landmarks (world, metres) of all 272 Z-Anatomy points. `fit.qa` holds the hip /
     pelvis checks: `hip_width_vs_harrington_mm`, `hip_width_vs_body_mm` (against the skin-ring prior, which hip fat
     inflates; information only), `trochanter_tissue_mm.{l,r}.{actual,target}` and `pelvic_landmark_residual_mm`.
     Beyond `qa.hip_width_mm` / `qa.trochanter_tissue_mm` (10 mm) the human gets a warning;
   - `skeleton.rig = zanatomy_anatomical`.

   The MPFB surface landmarks stay in `landmarks` as data, with `usd_joint: null`.

Typical result (runs of 2026-10-27/28): landmark residual median 8–10 mm (p90 25–30 mm), and ~1–3 % of bone
samples outside the skin (a warning above `warn_exposed_frac`, 3 %). The bones are `guide`, so they never show in RGB renders. Known limits:
- the sternum sits 2–3 cm out in very slim men (Z-Anatomy is one man with a deep chest);
- the scapula is a little out in arms-up poses (skin weights);
- the pelvis keeps its male *shape* in women (one reference skeleton). Its size and hip-joint width do follow the
  woman: before the sex-specific tissue depths and the hip-centre width (2026-11-02), the femoral heads of slim
  women sat 16–20 mm too close together (vs Harrington) and the greater trochanters only 3–13 mm under the skin
  (literature ~25–60 mm). On the same 6 humans afterwards: hip-joint width 0 mm from Harrington for all, trochanter
  tissue within 3 mm of the target for the women, residuals and exposure unchanged. The shape features that
  differ most by sex (subpubic angle, outlet) barely move the annotated hip / trochanter points, so a female
  reference pelvis was not built.

See the spike report.

### Consequences of the anatomical rig
- `../sdg` retargets `zanatomy` humans with its own map, `../sdg/configs/retarget_zanatomy.yaml`, chosen by
  `<id>.json → skeleton.rig = zanatomy_anatomical`. sdg also writes per-frame vertebra, hip and shoulder heights from
  this rig. `scripts/pose_exams.py`, `isaac/motion.py` and `export.animation` in this pipeline still drive **MPFB
  joint names**, so they do not apply to `zanatomy` humans. Use `layer: procedural` or `none` when those are needed.
- **Forearm chain (`rig_parent_overrides`).** In the reference skeleton, ulna and radius are both children of the
  humerus. The skin weights map `lowerarm01 → ulna` and `lowerarm02 → radius`, so an animation that drives one
  forearm joint would leave the other bone and its skin at rest (the forearm tears at the elbow). The USD rig
  therefore puts the radius under the ulna: humerus → ulna (elbow) → radius → carpus. This is the same behaviour as
  MPFB's `lowerarm01` / `lowerarm02`. Only the joint hierarchy and the rest transforms change; the world binds, the
  fit and the skin weights are unchanged. Humans built before this have the old hierarchy; sdg rejects them with
  "rebuild the humans".
- With `keep_landmark_joints: true`, the `LM_*` / `AN_*` joints are kept, re-parented under the anatomical bones (world
  position unchanged). The default is a Z-Anatomy-only rig.

### Setup
```bash
.venv/bin/pip install --index-url https://download.pytorch.org/whl/cpu torch && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/build_zanatomy_reference.py      # -> assets/zanatomy (reference.npz, maps.json, manifest.json)
```
The reference package is built from the spike outputs (`output/zanatomy-humans/spike`). If those are missing, the
script reruns the spike (needs Blender + MPFB + the Anny venv). Preflight checks torch, scipy and the package's
sha256s.

### Licence
The bone meshes are **CC BY-SA 4.0** (Z-Anatomy, derived from BodyParts3D). Exported USDs carry the attribution and
must be shared alike. `assets/zanatomy/` is gitignored.