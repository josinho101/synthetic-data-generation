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

Runs go to `../output/humans/run-<timestamp>-metahuman/`. sdg picks the newest `run-*` there.
A human takes about **7 min**: Unreal accounts for about 6.5 min, and compose, validate and preview for under 1 min.

| Command | What it does |
|---|---|
| `--count N --seed S` | sample N new identities |
| `--set key=value` | override any config value (YAML value), e.g. `population.age_bands=...` |
| `--run-dir <run> --resume` | finish an interrupted run |
| `--run-dir <run> --recompose` | rebuild USD from the kept Unreal exports in `<run>/raw/` (no Unreal, ~30 s per human) |
| `--run-dir <run> --rebake-poses hands_on_head` | solve and record only these arm poses again and put them into the kept recording (`<run>/raw/<id>/bake`; about 10 min per human) |
| `--only <ID>` | build one human of a run (repeatable) |
| `--from-mpfb-run <mpfb run>` | build the same identities as an mpfb-humans run (comparison) |

## Hands on the head

`hands_on_head` is solved on each person's own head (`mh_humans/head_contact.py`, `bake.yaml → pose_solve.head_contact`): the
palms lie flat on the head or hair, every finger closes until it touches, the fingertips of both hands meet, and the hands
follow the head while the body breathes. `scripts/check_head_contact.py <run>` measures the recorded pose in every frame and
fails when a hand is more than 2 mm inside the head or the other hand.

## Documentation

| Page | Contents |
|---|---|
| [docs/01_unreal_setup.md](docs/01_unreal_setup.md) | Unreal Engine 5.8, project, plugins, Epic sign-in, Python environment, Blender previews |
| [docs/02_garments.md](docs/02_garments.md) | how outfits are installed (Fab), selected, built, exported and recoloured |
| [docs/03_build_pipeline.md](docs/03_build_pipeline.md) | sampling → MetaHuman parameters → the Unreal build session, step by step |
| [docs/04_usd_export.md](docs/04_usd_export.md) | composing the Isaac USD: skeleton, meshes, materials, grooms, metadata, validation |
| [docs/05_unreal_bake.md](docs/05_unreal_bake.md) | the Unreal bake: motion clips (idle, walk, X-ray poses) with Unreal's own deformation for sdg; technical details |

## Layout

```
mh-humans/
  configs/   unreal.yaml  wardrobe.yaml  metahuman.yaml  population.yaml  appearance.yaml  clothing.yaml  export.yaml
             bake.yaml
  mh_humans/ sampling.py  mapping.py  face.py  unreal_runner.py  compose.py  orchestrator.py  config.py  paths.py
             zanatomy.py  garment_weights.py  bake.py  pose_solve.py  head_contact.py
  ue/        make_character.py  bake_clips.py (run INSIDE Unreal)  probe_face_model.py  probe_presets.py
  scripts/   run_pipeline.py  build_face_model.py  make_previews.py  preview_render.py  compare_humans.py  blender_preview.py  check_head_contact.py
  assets/    face_model/ (face_model.json, probe_face_model.json, texture_attributes.json)
  tests/     test_mapping.py  test_garments.py  test_bake.py  test_head_contact.py (pytest; no Unreal needed)
```

## Status and limits

- **Skeleton:** every human gets the Z-Anatomy anatomical rig, the same as the mpfb-humans
  ([docs/04 §4.9](docs/04_usd_export.md#49-z-anatomy-anatomical-rig-mh_humanszanatomypy)), so sdg's annotations
  and COCO keypoints work. `skeleton.layer: none` keeps the MetaHuman rig (COCO only).
- **Outfits:** one outfit per sex (female casual, male techwear). The Fab listings say "Allows usage with AI: No", so
  they are used for **trials only**.
- **Facial hair:** only the short styles that have a painted version are used. Full beards would need a strand
  (curve) export.
- **Raw exports** (`<run>/raw/`, ~450 MB per human, plus ~200 MB of bake recording) are not needed by Isaac. They are
  deleted after each successful human unless `unreal.keep_raw` is set (needed only for `--recompose` without
  Unreal).
- **Unreal bake** ([docs/05](docs/05_unreal_bake.md)): every human also gets `<id>_motion.npz` (~35–50 MB,
  compressed). That is a clip library (idle, walk, the X-ray arm poses) with Unreal's own deformation: RigLogic
  correctives on body and garments. sdg plays it instead of skinning the human in Isaac. There is no cloth simulation
  and no facial animation.
