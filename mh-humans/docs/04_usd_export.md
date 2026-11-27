# 4. USD export (composing the Isaac human)

[README](../README.md) · [Unreal setup](01_unreal_setup.md) · [Garments](02_garments.md) ·
[Build pipeline](03_build_pipeline.md) · **USD export** · [Unreal bake](05_unreal_bake.md)

Unreal's USD exporter writes each mesh on its own: different units, separate skeletons, and Unreal materials that
other renderers cannot use. `mh_humans/compose.py` therefore builds the final human **in pure Python**, with
usd-core, numpy, scipy and Pillow, and without Unreal or Blender. It takes about 25 s per human. The result has
the **same layout as mpfb-humans**, so `../sdg` and the validator treat both kinds of human the same way.

## 4.1 Stage conventions

| Item | Value |
|---|---|
| File | `<run>/humans/<id>/<id>.usd` (binary crate), textures in `textures/` (relative paths) |
| Units | metres (`metersPerUnit = 1`); Unreal centimetres × 0.01 |
| Up axis | Z; the subject faces −Y; the subject's left is +X |
| Default prim | `/<id>` |
| Rig | `/<id>/<id>_rig` (SkelRoot, footwear lift as translate) → `<id>_rig/Skeleton` (UsdSkel) |
| Rest pose | Unreal's MetaHuman A-pose |

## 4.2 Skeleton

- The **body skeleton** from `geometry/<id>_Body.usda` is the human's skeleton: 342 joints (`root`, `pelvis`,
  `spine_01…05`, `neck_01/02`, `head`, arms and hands, legs, twist and corrective joints).
- The skeleton is written once. Every skinned mesh binds to it (`skel:skeleton`).
- The rig name is `metahuman`. sdg retargets its animations with `sdg/configs/retarget_metahuman.yaml`.
- With `metahuman.yaml` → `skeleton.layer: zanatomy` (the default), this skeleton is then replaced by the Z-Anatomy
  anatomical rig (§4.9). The MetaHuman skeleton stays only with `layer: none`.

## 4.3 Meshes

| Prim | Source | Skinning |
|---|---|---|
| `<id>/base` | body mesh + head "head" section, **one mesh** with subsets `body_skin` / `head_skin` (sdg uses `base` for skin landmarks and hide-under-clothes) | body joints; facial joints fold into their nearest body ancestor (`head`, `neck_02`, `neck_01`) |
| `<id>_eye_L`, `<id>_eye_R` | head eye sections, sorted by side | as above |
| `<id>_teeth`, `<id>_eyelashes`, `<id>_cartilage` | head sections | as above |
| `<id>_mh_outfit_<part>` | outfit sections, one per material slot ([Garments §2.5](02_garments.md#25-garments-in-the-usd-mh_humanscomposepy--compose_outfits)) | outfit joints mapped by name onto the body skeleton |
| `<id>_hair`, `<id>_hair_g1`, … | groom card LOD0 meshes, one mesh per card group (long styles have front and back groups) | rigid to `head` |

- **Skinning (`remap_weights`):** each vertex keeps at most 4 joint influences, normalised. The weights are written
  as `primvars:skel:jointIndices/jointWeights`.
- **Head sections:** the transparent overlay sections `saliva`, `eyeshell` and `eyeEdge` are skipped. They add
  nothing to RGB capture, so the eye whites have no lid shadow.
- **Hair cards:** Unreal re-binds groom cards to the face at run time, but the export has them in the default
  placement. Card vertices that sit inside or too close to the head skin are therefore pushed out along the skin
  normal (`card_skin_margin_cm`).
- **Grooms painted on the skin:** eyebrows, beards and mustaches have no card meshes. They are drawn only as
  painted skin layers (§4.4).

### Mesh sizes

Vertex and face counts of two typical humans. The `base`, eyes, teeth, eyelashes and cartilage counts are fixed;
outfit and hair counts depend on the items:

| Part | woman (casual outfit, hair M_BobCurly) vertices / faces | man (techwear outfit, hair S_Casual) vertices / faces |
|---|---|---|
| `base` (body + head skin) | 56,749 / 108,820 | 56,749 / 108,820 |
| eyes (L + R) | 1,604 / 3,072 | 1,604 / 3,072 |
| teeth | 4,615 / 8,350 | 4,613 / 8,350 |
| eyelashes | 2,144 / 1,722 | 2,144 / 1,722 |
| ear cartilage | 386 / 576 | 386 / 576 |
| top | 4,888 / 9,180 (casual shirt) | 13,812 / 25,172 (jacket) |
| bottom | 7,382 / 13,664 (casual trousers) | 6,150 / 10,958 (pants) |
| footwear | 6,982 / 12,940 (two slipper meshes) | 5,790 / 9,268 (shoes) |
| hair cards | 31,376 / 29,994 | 38,738 / 32,598 |
| **total** | **116,126 / 188,318** | **129,986 / 200,536** |

- **The `base` mesh is the same for every human:** 56,749 vertices. All MetaHumans share one topology, so a vertex
  index is the same anatomical point on every human, which is useful for landmarks. MPFB's body mesh has 13,380
  vertices, so the MetaHuman skin is about 4× denser.
- **Hair varies the most:** about 31k–39k vertices, depending on the style. Long styles with two card groups are
  higher.
- **Eyebrows and facial hair add no vertices,** because they are painted into the skin texture (§4.4).
- **Teeth (~4.6k vertices) are never visible with the mouth closed.** They could be dropped to make files lighter.

## 4.4 Grooms painted on the skin

Several MetaHuman grooms ship a `_baked` texture in head UV space (RGBA; B/A = hair coverage):

- **All painted:** eyebrows and the short facial hair (stubble, pencil-thin, chinstrap, wavy mustache, mutton
  chops).
- **Painted only, no cards:** short scalp cuts such as BuzzCut and 360Waves.

`bake_groom_layers` blends each groom's coverage, tinted with the hair colour, into `head_basecolor.png`:

```
skin_lin = skin_lin × (1 − cov) + hair_rgb × cov     cov = coverage × baked[groom] × baked_gain[groom]
```

`materials.skin_only_grooms: [eyebrows, beard, mustache]` means these grooms get **no card meshes**, only the
painted layer. Their card meshes rendered as solid dark blocks outside Unreal. Facial hair is therefore limited to
items that have a `_baked` version, which a test checks.

## 4.5 Materials

Every material prim (`/<id>/Looks/<name>`) carries two surface shaders:

1. **`UsdPreviewSurface`** on `outputs:surface`, for Blender and any USD viewer.
2. **OmniSurface MDL** (`info:mdl:sourceAsset = OmniSurface.mdl`) on `outputs:mdl:surface`, plus
   displacement / volume outputs. Isaac Sim RTX uses this one. `materials.mdl: false` turns it off.

| Material | Textures | OmniSurface settings |
|---|---|---|
| `body_skin`, `head_skin` | 4K base colour (head with painted grooms), normal map (UE DirectX → green flipped), roughness = SRMF **G**, specular weight = SRMF **R** | subsurface weight 0.6, radius scale 3 mm, scattering colour (3.67, 1.37, 0.68), transmission colour = base colour, coat 0.1 |
| `eye` | eye colour, eye normal | roughness 0.15, coat 1.0 (IOR 1.376, wet cornea highlight) |
| `teeth`, `eyelashes` | colour; eyelashes alpha cut-out at 0.3, thin-walled | |
| `outfit_<part>` | base colour (recoloured), normal | roughness 0.75 |
| `hair` (cards) | colour baked from the card atlas (depth shading, per-strand brightness jitter), coverage → opacity (cut-out 0.12) | double-sided, roughness 0.65, anisotropy 0.6 |

The texture sizes are capped: skin at 4096 px (`texture_max_px`), outfits at 2048 px and groom atlases at 2048 px.

## 4.6 Placement

The lowest point of all meshes (the shoe sole) is lifted onto the floor (z = 0) with a translate on the SkelRoot.
The lift is recorded in `body.footwear_lift_cm`. The stature is measured from the `base` mesh.

## 4.7 Metadata (`<id>.json`)

The orchestrator writes `<id>.json` next to the USD. Main blocks:

- `identity`: sex, age, ethnicity, somatotype, skin_tone_mst
- `metahuman`:
  - face (prior, PCA, symmetry)
  - body constraints
  - skin and `face_texture` labels
  - eyes
  - hair item, facial hair kind / items
  - `garment_colors`
  - texture resolution
  - outfit
- `body`: measured height, target height and BMI, footwear lift, measured volume, Unreal measurements
- `clothing.items[]`: slot, USD asset, wardrobe item, material slot, colour
- `grooms`: hair item, card groups, painted layers
- `skeleton`: rig `zanatomy_anatomical` (or `metahuman` with `skeleton.layer: none`), joint count, prim paths
- `anatomy`: Z-Anatomy fit metrics, bone meshes and `points_m` (fitted bony points such as `acromion_l` and
  `greater_trochanter_l`, in stage space)
- `landmarks`:
  - mpfb's 77 skin anchors (`ear_canal_L`, `asis_L`, …), snapped to the MetaHuman skin
  - vertebral levels `C1`…`L5` (fitted vertebra centres, e.g. `T7`)
  - `pronasale`, `ear_centre_L/R`
- `skeleton_layer`: layer info (re-skinned meshes, dropped weight, time)
- `validation`, `timings`, `warnings`, `files` (usd, textures, preview)

## 4.8 Validation and preview

- **Validation:** mpfb-humans' `validate_usd` checks the stage: units, up axis, default prim, a single skeleton,
  skin bindings, at most 4 influences, and missing textures. Errors mark the human `failed`; warnings mark it `warn`.
- **Preview:** Blender imports the USD and renders front and side views (`<id>.png`, [Unreal setup §1.7](01_unreal_setup.md#17-previews-blender)).

## 4.9 Z-Anatomy anatomical rig (`mh_humans/zanatomy.py`)

sdg's anatomical annotations need anatomical data: 24 vertebrae, acromion, greater trochanter and skin points. The
MetaHuman skeleton has none of these (only 5 spine and 2 neck joints, no scapula, no pelvis landmarks, no bone
meshes). After composing, the pipeline therefore gives every MetaHuman the **same Z-Anatomy rig as the mpfb-humans**.
The body mesh, clothes, hair and materials stay as they are.

1. **MakeHuman-layout proxy:** the one-time MetaHuman ↔ MakeHuman correspondence
   (`assets/correspondence/metahuman_to_makehuman.npz`, a UV on the MetaHuman `base` for each of the 13,380
   MakeHuman vertices) gives `correspondence.proxy()`, which places those points on this human's own skin.
2. **Fit:** mpfb-humans' Z-Anatomy `fit()` runs unchanged on the proxy with the MakeHuman triangles, the human's BMI,
   sex, age and the ASIS points. It fits 156 bones (vertebrae, ribs, pelvis, limb and hand / foot bones) and their
   bony points into the body. Settings: mpfb `configs/skeleton.yaml` → `zanatomy`, with overrides in
   `metahuman.yaml` → `skeleton.overrides`.
3. **Rig rewrite:** mpfb's `usd_rig.rewrite()` replaces the MetaHuman skeleton with the anatomical rig. It adds the
   bone meshes as `guide` prims, so they don't render, and re-skins every mesh (body, head parts, outfit, hair)
   through a **MetaHuman → anatomical weight map** (`metahuman_weight_map`). The map is built from rules on the joint
   names:

   | MetaHuman joints | Anatomical bone |
   |---|---|
   | `root`, `pelvis` | `pelvis` |
   | spine / neck joints | shared by the two nearest vertebrae |
   | `head` and below | `skull` |
   | `clavicle_*`, `clavicle_pec_*` | `clavicle` |
   | `clavicle_scap_*`, `clavicle_out_*`, `spine_04_latissimus_*` | `scapula` |
   | upper-arm joints and correctives | `humerus` |
   | `lowerarm_twist_*` | `radius` |
   | other forearm joints | `ulna` |
   | `hand_*`, `wrist_*` | `carpus` |
   | finger joints and helpers | metacarpal / phalanx of that digit |
   | thigh joints | `femur` |
   | calf joints | `tibia` |
   | `foot_*`, `ankle_*` | `talus` |
   | `ball_*` | `midfoot` |
   | toes | foot phalanges |

   Every one of the 342 MetaHuman joints is covered, which a test checks.
4. **Landmarks:** mpfb's 77 skin anchors are taken from the proxy and snapped to the nearest MetaHuman skin vertex.
   The vertebral levels come from the fitted vertebra centres (`T7` is used by sdg for the chest height).

Typical fit: about 60 s per human, landmark residual median 7–11 mm (90th percentile about 30 mm), bone exposure
2–3 %. That's close to the mpfb humans (median 7–10 mm, exposure 1–2 %). `--recompose` converts existing runs without
Unreal.

## 4.10 Using the humans in Isaac Sim / sdg

`sdg` reads `../output/humans/` and takes the newest `run-*` by default. Alternatively, `--humans-root <run>`
selects a specific run. Only `humans/<id>/` (USD, textures, JSON) is needed; `raw/` is not. To open one human
directly in Isaac Sim, add `<id>.usd` as a reference. The OmniSurface shaders render with RTX.

With the Z-Anatomy rig (§4.9), sdg treats these humans like the mpfb Z-Anatomy humans: retarget
`retarget_zanatomy.yaml`, the per-frame annotations (24 vertebrae, hips, shoulders, eyes, ears, drawn into the RGB
images) and COCO keypoints from the anatomical joints.

**Baked clip library.** When the human has an Unreal bake ([docs/05](05_unreal_bake.md)), sdg (`isaac.human_mode:
auto`) loads the same `<id>.usd` with its skinning switched off and writes every frame's points from
`<id>_motion.npz`:
- the body is moved along the room's path; idle, walk and the X-ray poses come from the clips;
- annotations use the joint tracks in the same file.

`<id>.usd` is also the source of the annotation definitions and the fallback (skinned, behaviour agent).
