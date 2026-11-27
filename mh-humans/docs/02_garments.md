# 2. Garments

[README](../README.md) · [Unreal setup](01_unreal_setup.md) · **Garments** · [Build pipeline](03_build_pipeline.md) ·
[USD export](04_usd_export.md) · [Unreal bake](05_unreal_bake.md)

Humans wear **MetaHuman outfits**: MetaHuman wardrobe items in the project's `/Game/Outfits`. Unreal fits an outfit
to each human's body during the MetaHuman build. The pipeline exports it as a mesh skinned to the body skeleton,
then recolours it per human when composing the USD.

## 2.1 Installing outfits (one time)

The outfits come from **Fab** as MetaHuman outfit packages (`.mhpkg`):

1. Get the outfit on Fab and download its MetaHuman package.
2. Drop the `.mhpkg` into the project's `Content/Outfits/` folder.
3. Open the project in the editor once. The package is unpacked into `/Game/Outfits/`, which creates a
   **wardrobe item** asset such as `WI_Casual_F_Outfit`, plus its meshes, materials and textures.
4. Close the editor.

Outfits referenced by the default `configs/wardrobe.yaml` (they must be installed in your project first):

| Wardrobe item | Pieces | Used for |
|---|---|---|
| `/Game/Outfits/WI_Casual_F_Outfit` | shirt, trousers, slippers | **women** |
| `/Game/Outfits/WI_OA_techwearOutfit` | jacket, pants, shoes | **men** |
| `/Game/Outfits/WI_OA_SurvivorOutfit` | | not used |

> These Fab listings say **"Allows usage with AI: No"**, so they are used for **trials only**. A production dataset
> needs outfits whose licence allows it.

Shoes are part of each outfit. The engine's own default garment (`WI_DefaultGarment`: t-shirt and shorts) is not used.

## 2.2 Choosing the outfit (`configs/wardrobe.yaml`)

```yaml
outfits:
  female:
    - {item: /Game/Outfits/WI_Casual_F_Outfit.WI_Casual_F_Outfit, weight: 1}
  male:
    - {item: /Game/Outfits/WI_OA_techwearOutfit.WI_OA_techwearOutfit, weight: 1}
by_variant: {}       # optional: clothing variant (configs/clothing.yaml) -> outfit list per sex
```

- **Item path:** `<package path>.<asset name>` of the wardrobe item.
- **Several outfits per sex:** add more entries with weights. One is drawn per human (`mapping.py`).
- **To add an outfit:** install it (§2.1), add its path here, and run one human. Check `make_report.json` →
  `meshes` to confirm it exported (§2.4).

## 2.3 How the outfit is put on in Unreal (`ue/make_character.py`)

1. The outfit path reaches the script as `MH_OUTFIT`, in the `Outfits` slot of the `WARDROBE` dict, alongside the
   groom slots (`Hair`, `Eyebrows`, `Beard`, `Mustache`, `Peachfuzz`).
2. For each slot, after auto-rig and textures:

   ```python
   item = unreal.load_asset(path)
   key = character.internal_collection.try_add_item_from_wardrobe_item(slot, item)
   collection.default_instance.try_add_slot_selection(
       unreal.MetaHumanPipelineSlotSelection(slot_name=slot, selected_item=key))
   ```

3. `assemble_for_preview` fits the outfit to the character.
4. The outfit's instance parameters are listed in `make_report.json` → `outfit_parameters`. `MH_OUTFIT_COLORS` can
   set colour parameters in Unreal, but the pipeline recolours in compose instead (§2.5).
5. `build_meta_human` (Optimized pipeline, quality High) writes the fitted outfit as a skeletal mesh under
   `/Game/MHChars/Build/<id>/…/Clothing/`.

## 2.4 Export from Unreal

After the build, every `SkeletalMesh` under the character's build folder whose package path contains `/Clothing/`
is exported with the USD exporter. One example is `raw/<id>/assembly/<id>_Outfits.usda`, which holds all pieces
as LOD0 sections skinned to the body skeleton.

For each material slot, the script records the material's texture and vector parameters in
`make_report.json` → `meshes[...].material_slots`, and exports every texture to `raw/<id>/textures/*.png`.

## 2.5 Garments in the USD (`mh_humans/compose.py` → `compose_outfits`)

1. **One mesh per material slot:** `/<id>/<id>_mh_outfit_<part>/<part>`, for example `jacket`, `pants`, `shoes`,
   `casual_shirt`, `casual_pant`, `slipper`.
   - The part name comes from the material slot name: `MI_F_Casual_Pant` → `casual_pant`.
   - LOD0 section *k* belongs to material slot *k*.
2. **Skinning:**
   - Outfit joints are mapped onto the human's body skeleton by name.
   - A joint the body does not have (for example a cloth or corrective joint) folds into its nearest ancestor.
   - Each vertex keeps at most 4 influences.
3. **Textures** are picked from the slot's textures by name:
   - **Base colour:** `basecolor`, `albedo` or `diffuse`.
   - **Normal map:** `normal`; the DirectX green channel is flipped.
   - **Occlusion:** `_ao` or `occlusion`.
   - Unreal's tiling fabric detail maps are skipped.
   - Textures are capped at 2048 px (`materials.outfit_max_px`).
   - **Baked shading removed** (tops and bottoms, `materials.outfit_flatten`). Unreal bakes AO and shading for its own
     fit and cloth simulation; on the female casual shirt this is a dark band across the lower back. Isaac shades the
     real geometry, so the broad shading is divided out: each pixel is divided by a Gaussian blur of the map
     (sigma = `sigma_frac` × texture size, inside the UV islands only). Seams and small wrinkles stay.
   - **Normal map softened** per garment group (`materials.outfit_normal_strength`: top 0.5, bottom 0.8, other 1.0):
     the tilt of each normal is scaled, which weakens the baked fold lines near hems.
4. **Recolouring (garment colour sets).** `configs/metahuman.yaml` → `garment_colors`:

   ```yaml
   garment_colors:
     enabled: true
     detail: 0.8
     parts: {top: [shirt, jacket, top, hoodie, sweater], bottom: [pant, trouser, jeans, skirt, short]}
     sets:                                   # one set per human, equal chance
       white_navy:          {top: "#e8e6e1", bottom: "#27365a"}
       lightblue_charcoal:  {top: "#9db8d6", bottom: "#36383c"}
       navy_khaki:          {top: "#2b3c63", bottom: "#a89676"}
       grey_black:          {top: "#8a8d91", bottom: "#1b1b1d"}
       charcoal_lightgrey:  {top: "#3a3c40", bottom: "#9a9da1"}
   ```

   - **Choosing a set:** each human draws one set, with a random stream separate from the other draws of the seed.
   - **Matching parts:** a garment part is a *top* or *bottom* when its name contains one of the `parts`
     substrings. Other parts, such as shoes and slippers, keep their original texture.
   - **Recolouring:** each pixel becomes `set colour × (pixel luminance / garment median luminance)^detail`. Folds,
     seams, two-tone panels and prints stay; only the colour changes.
   - **Black base textures:** some garments have an (almost) black base-colour texture, because Unreal colours them
     from material parameters. An example is the female casual shirt. For those, the shading comes from the
     garment's occlusion map instead: `set colour × softened AO`.
   - **Records:** the set is written to `population.csv` (`garment_set`), to `<id>.json` → `metahuman.garment_colors`,
     and per item to `clothing.items[].color`.
5. **Materials:** UsdPreviewSurface plus an OmniSurface MDL shader, roughness 0.75 ([USD export §4.5](04_usd_export.md#45-materials)).
6. **Skin weights and fit fix** (`mh_humans/garment_weights.py`, after the Z-Anatomy rig;
   `configs/metahuman.yaml` → `skinning.garment_weights`):
   - **Weights:** `source: outfit` keeps the outfit's own (Unreal) weights. `source: body` copies the weights of the
     closest body skin instead; it tore the T-shirt in Isaac (sleeve undersides took torso weights), so it is off.
   - **Tops do not follow the legs:** on a top (`shirt`, `jacket`, `top`, `hoodie`, `sweater`), weights on leg bones
     (`top_exclude_bones`) move to the pelvis, so the hem does not fold with every step.
   - **Spine blend** (`spine_blend`, tops only). The Z-Anatomy rig hands the back over from vertebra to vertebra
     within 3–6 cm. When the animation bends the lumbar spine away from the rest pose, cloth that stands off the back
     steps there, which shows as a ridge with a shadow band above the hem. On tops, each vertex gets a position along
     the axial chain (pelvis → L5 … L1 → T12 … T1 → C7 … C1): the weighted mean of its chain index. That position is
     smoothed with a Gaussian in space (sigma = `radius_m` / 2), and the vertex's axial share is split between the two
     neighbouring bones. The hand-off is smooth, follows the spine's own curve, and uses only two axial influences.
     Each vertex keeps its total axial share, so arm and shoulder weights do not change. Two approaches did not work:
     - **Blending the weights directly** spreads a vertex over 4–6 vertebrae; the 4-influence limit then cuts
       different bones at neighbouring vertices and creases the cloth.
     - **Smoothing along mesh edges** gives the two sides of a sewing or UV seam different weights, so the seam opens
       in poses.
   - **Hem relax** (`relax`, tops only). Unreal fits the shirt skin-tight into the lumbar hollow, with the hem resting
     on the buttocks; under the X-ray room's overhead lights this reads as a ridge with a shadow band above the hem.
     A loose top hangs straight down the back, so on back-facing cloth up to `height_m` above the hem the pipeline:
     1. builds a height map of the back (`cell_m` grid over x and z, the furthest-back cloth per cell);
     2. takes the upper envelope of each vertical column, from the shoulder blades down to the buttocks;
     3. fills `fill` (0.8) of the hollow under it, smoothed (`smooth_m`), sampled per vertex, pushed backwards.

     On the first female test human the hollow went from 28 mm to 11 mm. The cloth-to-skin gap is also at least
     `min_gap_m` everywhere, so skin does not poke through in poses (shoulder blades). Cloth only moves outwards (at
     most `max_push_m`), so it cannot enter the skin or the trousers. The push is smoothed in space (`push_radius_m`),
     so a folded-in hem layer moves with the outer layer. Cloth whose closest skin is an arm (sleeves, the shirt's
     sides next to the hanging arms) is not moved. Only rest points change, not weights.
   - **Records:** per mesh in `<id>.json` → `garment_weights.meshes` (push sizes, gap before / after, cloth-to-skin
     distance).
7. **Floor contact:** the lowest outfit point (the shoe sole) is put on the floor by translating the SkelRoot up
   (`body.footwear_lift_cm` in the metadata).

## 2.6 Adding a colour set or garment keyword

- **New colour set:** add a line under `garment_colors.sets`, `name: {top: "#rrggbb", bottom: "#rrggbb"}`.
- **New garment part name:** if a new outfit's part is not recoloured, add a substring of its name to `parts.top`
  or `parts.bottom`.
- **Apply to an existing run without Unreal:** run `scripts/run_pipeline.py --run-dir <run> --recompose`.
