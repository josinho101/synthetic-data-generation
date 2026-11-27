# 3. How a human is built

[README](../README.md) · [Unreal setup](01_unreal_setup.md) · [Garments](02_garments.md) · **Build pipeline** ·
[USD export](04_usd_export.md) · [Unreal bake](05_unreal_bake.md)

```
population.yaml / appearance.yaml        mpfb sampler (identities: sex, age, ethnicity, MST, height, somatotype, hair, eyes)
        │  mh_humans/sampling.py
        ▼
metahuman.yaml / wardrobe.yaml           mh_humans/mapping.py + face.py → MetaHuman make spec per human
        │  mh_humans/unreal_runner.py     (one UnrealEditor-Cmd process per human, env vars MH_*)
        ▼
ue/make_character.py (inside Unreal)     new character → face → body → skin → eyes → auto-rig → textures
        │                                 → wardrobe → build → exports           → <run>/raw/<id>/
        ▼
mh_humans/compose.py                     pure Python USD composition              → <run>/humans/<id>/<id>.usd
        ▼
orchestrator.py                          metadata JSON, validation, preview, results / summary / contact sheet
```

`scripts/run_pipeline.py` → `orchestrator.run_batch` processes the humans one after another. A failed human does
not stop the batch.

## 3.1 Identities (`sampling.py`)

The identities come from mpfb-humans' sampler (`sdg_humans.sampling.build_specs`), run on mh-humans' own copies of
the configs:

- **`population.yaml`:**
  - sex, 50/50
  - ethnicity mix: caucasian 40, east_asian 25, hispanic_latino 15, south_asian 12, african 8
  - age bands, max 60
  - somatotypes
  - height per sex, with an offset by ethnicity
- **`appearance.yaml`:** Monk skin tone weights per ethnicity, hair style and colour, eye colour.

Sampling is stratified, so the requested proportions hold exactly within a run.
`--set 'population.age_bands={"18-34": 100}'` restricts one run to an age range.

## 3.2 MetaHuman parameters (`mapping.py`, `face.py`)

Each part of the spec uses its own random stream (`seed + constant`), so changing one rule does not change the
others for the same seed.

| Spec field | Rule (configs/metahuman.yaml) |
|---|---|
| **Face** (`face_coefficients`, 1397 values) | 22 face patches × (quaternion, scale, translation, k shape coefficients). Drawn as `sex mean + Σ z_k·shape_scale·σ_k·PC_k`. The PCA is built from Epic's scanned preset characters (`scripts/build_face_model.py`, 16 of 29 scans: old and very dark scans excluded by the user, `face.exclude_scans`). z is clipped at ±2.5σ; the 7 left/right patch pairs are mirrored; women's faces never move towards the male mean (`face.per_sex`) |
| **Body constraints** | `Height` = target height; `Masculine/Feminine` uniform per sex (women 1.0–1.8, men −1.5…−0.6); `Muscularity` from the mpfb muscle macro; `Fat` solved so the MetaHuman BMI model (fitted on trial builds) gives the BMI the mpfb body would have |
| **Skin** | `u` (tone) from Monk skin tone, piecewise linear; `v` (undertone) uniform; body texture 1–8 |
| **Face texture** (`face_texture_index` 0–152) | chosen from Epic's labels per texture (`assets/face_model/texture_attributes.json`). Wrinkles by age: ≤34 Low; 35–49 Low/Medium; 50+ Low/Medium/High. Stubble: women None only |
| **Eyes** | iris tint from the sampled eye colour |
| **Hair** | per-sex pools keyed by the mpfb hair style (34 items; unusual styles rare; balding for older men) |
| **Eyebrows** | per-sex list |
| **Facial hair** | men only, probability 0.4 rising with age (max 0.6); kind stubble / beard / goatee / mustache / beard_only; only items with a painted version |
| **Outfit / colours** | [Garments](02_garments.md) |

## 3.3 The Unreal session (`ue/make_character.py`)

`unreal_runner.make_character` starts:

```
UnrealEditor-Cmd <project>.uproject -ExecutePythonScript=ue/make_character.py \
    -unattended -nosplash -nopause -RenderOffscreen -stdout -EnablePlugins=USDImporter
```

The human's parameters travel in environment variables:

| Variable | Contents |
|---|---|
| `MH_OUT`, `MH_NAME`, `MH_PACKAGE` | output folder, asset name (human id), project folder |
| `MH_FACE_FILE` | face coefficients JSON |
| `MH_BODY` | body constraints |
| `MH_SKIN` | skin settings |
| `MH_EYES` | iris tint |
| `MH_TEXTURE_RES` | skin texture resolution |
| `MH_OUTFIT`, `MH_HAIR`, `MH_EYEBROWS`, `MH_BEARD`, `MH_MUSTACHE`, `MH_PEACHFUZZ` | wardrobe item paths |

Each step is timed and recorded in `raw/<id>/make_report.json` → `steps`. The full editor log is `raw/<id>/ue_make.log`.

| # | Step | API (Python `unreal`) | Typical time |
|---|---|---|---|
| | editor start | | ~45 s |
| 1 | create a **new** character | `AssetTools.create_asset(MetaHumanCharacter, MetaHumanCharacterFactoryNew)` in `/Game/MHChars` | |
| 2 | face | `set_face_model_coefficients` + `commit_face_state` (the max difference after setting is logged) | |
| 3 | body | `set_body_constraints` (active Height, Masculine/Feminine, Fat, Muscularity) + `commit_body_state` | |
| 4 | skin | `skin_settings.skin` (u, v, body/face texture index); `desired_texture_sources_resolutions` = 4K (animated wrinkle maps 2K, unused); `commit_skin_settings` | |
| 5 | eyes | `eyes_settings.eye_left/right.iris.global_tint` + `commit_eyes_settings` | |
| 6 | **auto-rig** (cloud) | `request_auto_rigging`, rig type `JOINTS_ONLY`, blocking | ~1 min with step 7 |
| 7 | **texture sources** (cloud) | `request_texture_sources`, blocking (4K face/body albedo, normal, cavity, masks) | |
| | texture build | engine compresses the 4K maps | ~45 s |
| 8 | wardrobe | `try_add_item_from_wardrobe_item` + `try_add_slot_selection` per slot ([Garments §2.3](02_garments.md#23-how-the-outfit-is-put-on-in-unreal-uemake_characterpy)) | |
| 9 | preview assembly | `assemble_for_preview` (fits outfit and grooms) | ~1.5 min with step 8 |
| 10 | **build** | `build_meta_human`, pipeline `OPTIMIZED`, quality `HIGH`, into `/Game/MHChars/Build` | ~2.5 min |
| 11 | DCC export | `MetaHumanCharacterExportBlueprintLibrary.export_dcc` (`bake_make_up`): skin, eye, teeth, eyelash maps | |
| 12 | geometry export | `export_geometry` → head and body skeletal meshes in `/Game/MHChars/Geometry/<id>` | |
| 13 | USD / PNG export | `AssetExportTask` (USD exporter): head and body meshes, outfit meshes, groom card LOD0 meshes, every outfit / groom texture | ~1.3 min |
| 14 | save | `save_loaded_asset` | |

The Unreal part takes about 6.5–7.5 min per human. One process per human is deliberate: the MetaHuman assembly
leaks memory on Linux, and a fresh process keeps the peak at about 15 GB. A failed character (no report, or missing
`geometry/` / `dcc/`) is retried once (`unreal.retries`).

Known harmless log lines:

- Control Rig "Cannot break link" errors during the build. These come from face-animation rigs, which are not used,
  and are recorded as a note.
- `LogEOSSDK` friend-service warnings.

## 3.4 Raw export layout (`<run>/raw/<id>/`)

```
make_report.json                    steps, timings, wardrobe, measurements, meshes, material slots (textures + parameters), groom atlases
ue_make.log                         full editor log
face_coefficients.json              the face values sent to Unreal
geometry/<id>_Body.usda             body skeletal mesh (cm, Z up), 342-joint body skeleton
geometry/<id>_Head.usda             head skeletal mesh: head, eyes, teeth, eyelashes, cartilage, ... (sections)
assembly/<id>_Outfits.usda          fitted outfit, skinned to the body skeleton
assembly/<groom>_CardsMesh_Group<n>_LOD0.usda   hair (and brow / beard) card meshes, every card group
dcc/<id>/Maps/*.png                 Head/Body Basecolor, Normal, SRMF, Cavity; Eyes, Teeth, Eyelashes colour
textures/*.png                      outfit textures, groom atlases (CardsAtlas_Attribute ...) and `_baked` groom layers
```

[USD export](04_usd_export.md) turns this into the final human. With `--recompose` it is reused without Unreal.

## 3.5 Run outputs

```
<run>/manifest.json      identities + MetaHuman specs (without face values; re-derived from the seed)
<run>/population.csv     one row per human: identity, hair, facial hair, face texture labels, garment set
<run>/results.json       status, height, timings, warnings per human
<run>/summary.json       counts ok / warn / failed
<run>/contact_sheet.png  all previews
<run>/humans/<id>/       <id>.usd, textures/, <id>.json, <id>.png, <id>_motion.npz (Unreal bake, docs/05)
<run>/raw/<id>/          Unreal exports (§3.4) + raw/<id>/bake/ (bake recording); deleted after a successful
                         human unless unreal.keep_raw
```

## 3.6 After the human is composed: the Unreal bake

`build_one` (`mh_humans/orchestrator.py`) runs these steps in order:
1. Unreal make.
2. Compose, followed by a copy of the composed USD to `raw/<id>/bake/<id>_bake_source.usd`.
3. Z-Anatomy rig.
4. Garment weights.
5. **Bake.**
6. Validation and preview.

The make step also saves the Unreal build (`step save_build`, `/Game/MHChars/Build/<id>`), so the bake can spawn
`BP_<id>` without rebuilding.

The bake runs two more Unreal sessions (the GUI binary, offscreen), solves the X-ray arm poses on the body, and maps
the recording onto the composed meshes. Details: [docs/05_unreal_bake.md](05_unreal_bake.md).
- **Timings:** `timings.bake` in `<id>.json`.
- **Failure:** a failed bake is a warning; the skinned human is still delivered.
- **Switching off:** `--set bake.enabled=false`.

**Batch order** (`unreal.overlap: true`, the default):
- The main thread runs the Unreal part of each human in turn (make + bake recording, `unreal_phase`).
- A worker thread then runs that human's CPU part (`build_one` with the make report: compose → rig → garments → bake
  conversion → validation → preview) while Unreal works on the next human.
- `results.json` is written under a lock.
- With `overlap: false`, each human runs start to finish before the next.
