# mh-humans

Config-driven generator of **distinct, rigged synthetic patients built with Unreal Engine 5.8 MetaHuman Creator**,
exported as **Isaac-Sim-compatible USD** in the same layout as `../mpfb-humans`, so `../sdg` animates either kind.

Every human is **parametric**. No preset character is used. Each one is a new MetaHuman character shaped by
sampled parameters:

- **Identity:** sex, age, ethnicity, Monk skin tone, height, somatotype → BMI, eye colour and hair style. These are
  drawn by the same sampler as mpfb-humans (`configs/population.yaml`, `configs/appearance.yaml`).
- **Face:** 1397 MetaHuman face-model values, sampled from a PCA prior built from Epic's scanned characters
  (old and very dark scans excluded). The face is mirrored left/right and kept on the correct sex's side of the face
  space.
- **Body:** Unreal body constraints (Height, Masculine/Feminine, Muscularity, Fat), solved for the target height and
  BMI.
- **Skin:** tone from the Monk skin tone. The face skin texture is chosen by age (wrinkles) and sex (no beard
  stubble on women).
- **Grooms:** hair is a MetaHuman groom drawn from a per-sex pool. Eyebrows and men-only random facial hair are
  painted onto the head skin.
- **Outfit:** a MetaHuman outfit (Fab) per sex, recoloured to one of 5 professional colour sets.

Per human output: `<run>/humans/<id>/<id>.usd`, `textures/`, `<id>.json` (metadata) and `<id>.png` (preview).
A run also has `contact_sheet.png`, `population.csv`, `manifest.json`, `results.json` and `summary.json`.

## Quick start

```bash
cd synthetic-data-generation/mh-humans
# the Unreal editor must be CLOSED (the pipeline opens the same project headless)
../mpfb-humans/.venv/bin/python scripts/run_pipeline.py --count 6 --seed <SEED>
# only ages 18-34 for this run:
../mpfb-humans/.venv/bin/python scripts/run_pipeline.py --count 6 --set 'population.age_bands={"18-34": 100}'
```

Runs go to `../output/humans/run-<timestamp>/`. sdg picks the newest `run-*` there.
A human takes about **25–30 min**: about 6 min to build it in Unreal, 16–24 min to record its motion clips, and a few minutes to
compose, convert and check.

| Command | What it does |
|---|---|
| `--count N --seed S` | sample N new identities |
| `--set key=value` | override any config value (YAML value), e.g. `population.age_bands=...` |
| `--run-dir <run> --resume` | finish an interrupted run |
| `--run-dir <run> --recompose` | rebuild USD, textures and motion from the kept Unreal exports in `<run>/raw/` (no Unreal). Add `--set unreal.keep_raw=true`, or `raw/` is deleted afterwards |
| `--run-dir <run> --rebake-poses hands_on_hip,hands_on_head` | solve and record only these arm poses again and put them into the kept recording (`<run>/raw/<id>/bake`; about 6 min per human and pose) |
| `--only <ID>` | build one human of a run (repeatable) |
| `--from-mpfb-run <mpfb run>` | build the same identities as an mpfb-humans run (comparison) |

## Hands on the hips

`hands_on_hip` (chest PA) is solved on each person's own clothed hips (`mh_humans/hip_contact.py`, `bake.yaml →
pose_solve.hip_contact`): the **backs of the hands** rest on the hips, the elbows are in front of the shoulders, which moves the
shoulder blades off the lungs, and the fingers point back and down in a loose curl. Of several places and directions on the hip,
the one that bends the wrists least is taken. `scripts/check_hip_contact.py <run>` measures every recorded frame and fails when a hand
is more than 2 mm inside the clothes, does not touch, or bends more than `max_wrist_deg`.

## Hands on the head

`hands_on_head` is solved on each person's own head (`mh_humans/head_contact.py`, `bake.yaml → pose_solve.head_contact`): the
palms lie flat on the head or hair, every finger closes until it touches, the fingertips of both hands meet, and the hands
follow the head while the body breathes. `scripts/check_head_contact.py <run>` measures the recorded pose in every frame and
fails when a hand is more than 2 mm inside the head or the other hand.

## Clothes

- **Colours:** each person gets one of 5 colour sets (`metahuman.yaml → garment_colors`).
- **Fabric** (`mh_humans/fabric.py`, `metahuman.yaml → materials.fabric`): thread relief (jersey for tops, twill for trousers), soft
  creases, varied roughness and slightly uneven dye are generated into the garment's textures at real size.
- **Torn cloth** (`bake.yaml → repair_stretch`): Unreal's garment weights pull the cloth apart at the armpits when the arms are
  raised (points 0.5 cm apart end up to 9 cm apart). The bake pulls these places together again.
- **Skin in openings** (`bake.yaml → opening_margin_m`): body skin under the clothes is removed, but stays 8 cm into sleeves and
  hems, where one can look in.
- **Cloth simulation** (`bake.yaml → cloth`, `mh_humans/cloth_sim.py`): a trial, **off by default**. Newton (from the Isaac Sim folder)
  simulates tops and trousers over the recording, about 6–7 min per human on a Tesla T4; motion files grow to ~125 MB. Arm poses look
  better than without it. Known faults: walking, the trousers show through the shirt and gaps open at the armpits; a slit at the
  jacket hem with raised arms.

## Layout

```
mh-humans/
  configs/   unreal.yaml  wardrobe.yaml  metahuman.yaml  population.yaml  appearance.yaml  clothing.yaml  export.yaml
             bake.yaml
  mh_humans/ sampling.py  mapping.py  face.py  unreal_runner.py  compose.py  orchestrator.py  config.py  paths.py
             zanatomy.py  garment_weights.py  bake.py  pose_solve.py  head_contact.py
             hip_contact.py  fabric.py  cloth_sim.py
  ue/        make_character.py  bake_clips.py (run INSIDE Unreal)  probe_face_model.py  probe_presets.py
  scripts/   run_pipeline.py  build_face_model.py  make_previews.py  preview_render.py  compare_humans.py  blender_preview.py
             check_head_contact.py  check_hip_contact.py  preview_clip.py  simulate_cloth.py (runs in Isaac Sim's python)
  assets/    face_model/ (face_model.json, probe_face_model.json, texture_attributes.json)
  tests/     test_mapping.py  test_garments.py  test_bake.py  test_head_contact.py  test_hip_contact.py
             test_fabric.py  test_cloth.py (pytest; no Unreal needed)
```

## Status and limits

- **Skeleton:** every human gets the Z-Anatomy anatomical rig, the same as the mpfb-humans
  (`mh_humans/zanatomy.py`), so sdg's annotations and COCO keypoints work. `skeleton.layer: none` keeps the MetaHuman rig (COCO only).
- **Outfits:** one outfit per sex (female casual, male techwear). The Fab listings say "Allows usage with AI: No", so
  they are used for **trials only**.
- **Facial hair:** only the short styles that have a painted version are used. Full beards would need a strand
  (curve) export.
- **Raw exports** (`<run>/raw/`, ~450 MB per human, plus ~500 MB of bake recording) are not needed by Isaac. They are
  deleted after each successful human unless `unreal.keep_raw` is set (needed only for `--recompose` without
  Unreal).
- **Unreal bake** (`bake.yaml`, `mh_humans/bake.py`): every human also gets `<id>_motion.npz` (~100 MB, compressed): a clip library
  with Unreal's own deformation (RigLogic correctives on body and garments), which sdg plays instead of skinning the human in Isaac.
  It holds standing, walking in steps, stepping turns, small gestures and the X-ray arm poses, plus face shapes for blinking and gaze.
  Facial expressions are not included.
- **Preview without Isaac:** `scripts/preview_clip.py <run>/humans/<id> --clip hands_on_hip --times 1.3 3.5 --views right back --zoom arm
  --out <png>` renders moments of a clip as sdg plays them (Blender).
