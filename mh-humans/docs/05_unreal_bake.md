# 5. Unreal bake: motion clips with Unreal's own deformation

[README](../README.md) · [Unreal setup](01_unreal_setup.md) · [Garments](02_garments.md) ·
[Build pipeline](03_build_pipeline.md) · [USD export](04_usd_export.md) · **Unreal bake**

Each human also gets a **library of motion clips** baked in Unreal: idle, a walk cycle, and the X-ray arm poses. sdg
plays these clips in the exam room in place of animating the skinned human with Isaac's behaviour agent (sdg
`configs/isaac.yaml` → `human_mode`).

**Code:**
- `ue/bake_clips.py`: runs inside Unreal.
- `mh_humans/bake.py`: specs, conversion, joint tracks.
- `mh_humans/pose_solve.py`: arm poses.
- `mh_humans/unreal_runner.py` → `run_ue_script`.

**Config:** `configs/bake.yaml`.

## 5.1 Why

A MetaHuman's quality in motion comes from Unreal's runtime, not from the mesh and skeleton alone:

- **RigLogic and correctives.** The body Blueprint runs `ABP_Body_PostProcess`, which evaluates the body DNA (RigLogic)
  and drives hundreds of corrective and helper joints from the main joint angles. These keep shoulders, elbows,
  forearms and hips in shape. Garments follow the body as leader pose, so they get the same correctives.
- **Isaac has none of this.** It deforms a skinned USD with plain linear blend skinning of the joints the animation
  drives. The helper joints stay at rest. Shoulders collapse, forearms pinch, and loose cloth creases and tears.
  Swapping rigs does not help: the MetaHuman rig in Isaac has the same joints, but nothing drives them.

The bake lets Unreal do the deformation once and records the result:

| Kept | Not kept |
|---|---|
| RigLogic body correctives on body and garments | cloth simulation (this build has none) |
| the exact MetaHuman body and garment shapes | facial animation (the face follows the neck / head rigidly) |
| | hair simulation (hair cards follow the head rigidly) |

## 5.2 Architecture

```
mh-humans build_one(<id>)                                         sdg run_exam (per visit)
  Unreal make (make_character.py) + save the build                  plan_visit: room anchors, poses.yaml timings
  compose -> raw/<id>/bake/<id>_bake_source.usd (before relax)      NavMesh path per walk segment
  Z-Anatomy rig, garment weights -> humans/<id>/<id>.usd (skinned)  BakedPatient: per frame
  bake:                                                               holder translate + yaw (path, turns)
    1 Unreal "skeleton" stage: idle skeleton                          clip + clip time (walk / idle / pose phase)
    2 pose_solve: X-ray poses on this body                            points from the clip library (+ crossfade)
    3 Unreal "bake" stage: author pose clips, record all clips        annotations: joint tracks x holder transform
    4 convert -> humans/<id>/<id>_motion.npz
```

**One bake per human** serves every room, camera and exam. The clips are recorded in place: sdg moves the whole body
along the room's path.

## 5.3 Clip library

| Clip | Source | Use in sdg |
|---|---|---|
| `idle` | `AS_MH_Neutral_Stand_Idle_Loop` (10 s, loops) | standing, turning in place |
| `walk_loop` | `AS_MH_Neutral_Walk_Loop_F` (4 s, in place, 1 s gait cycle) | walking; playback scaled to the exam's walk speed |
| `hands_on_hip` | authored from the idle (§5.5) | PA: phases up / hold / down |
| `hands_on_head` | authored from the idle (§5.5) | laterals: phases up / hold / down |

- **Engine path:** `/MetaHumanCharacter/Optional/Animation/UEFNAnimPreset/Locomotion/`.
- **Clip list:** configured in `configs/bake.yaml` → `clips`, `poses`.
- **Walk speed:** the walk loop's ground speed at its own rate, about 1.4 m/s, is `walk_speed_mps`. sdg plays it at
  `walk_speed / walk_speed_mps`, so the feet do not slide.
- **No start, stop or turn clips:** sdg crossfades into and out of the walk (0.3 s), and turns by rotating the body
  over the idle.

## 5.4 Unreal side (`ue/bake_clips.py`)

**Session.** The script runs in the GUI editor binary, offscreen:

```
UnrealEditor <project> -ExecCmds="py ue/bake_clips.py" -RenderOffscreen -unattended -EnablePlugins=USDImporter,GeometryScripting
```

- Not `UnrealEditor-Cmd -ExecutePythonScript`: that quits as soon as the script returns.
- The script registers a Slate post-tick callback (a state machine), lets the engine tick, and quits the editor
  itself.
- The spec comes as JSON in `MH_BAKE_SPEC`. `run_ue_script` writes it, runs the editor (timeout, retries,
  editor-open check) and reads `meta.json` / `skeleton_meta.json` (`done` or `fatal`).

**Build.**
- `make_character.py` saves `/Game/MHChars/Build/<id>` and `Build/Common` (about 320 MB). The bake spawns
  `BP_<id>` without rebuilding.
- The asset name is the human id, so the next build of the same id overwrites it. That is why the bake runs inside
  `build_one`, right after the make.

**Evaluation and readout.**
- **Posing.** Body component in single-node mode (`set_animation`, play rate 0, `set_position(t)`), followed by 2
  editor ticks.
- **Readout.** GeometryScript `CopyMeshFromComponent` returns the **CPU-skinned render vertices** of a skeletal mesh
  component in world space. It includes the post-process correctives, and it forces the pose evaluation; joints read
  alone (`get_socket_transform`) without it stay at rest.
- **Rest capture.** First, with no animation set: the reference for the mapping (§5.6).
- **What is recorded per clip and frame:**
  - Body and outfit vertices (float32, cm, Unreal world);
  - world transforms of 34 body joints (root, pelvis, spine, neck, head, arms, legs).
- **Order check.** Each clip's frame-0 triangles are compared with the rest capture's.

**Quirks** (each one was a crash or a wrong result during development):

| Symptom | Cause | Handling |
|---|---|---|
| `Ensure condition failed: VtxIndex < SkinnedVertices.Num()`, then SIGSEGV in `CopyMeshFromComponent` | The Blueprint's **LOD sync** component pinned all meshes to LOD3; the follower outfit was skinned at another LOD than the one read | LOD sync `forced_lod = 0`, set with `PropertyAccessChangeNotifyMode.NEVER`; `set_forced_lod(1)` re-applied every frame; read at the LOD the component is actually skinned at |
| Components named `TRASH_…`, `ObjectInstance is null` | A notifying property set re-ran the Blueprint construction script | Set Blueprint-component properties without notification; skip `TRASH_` components |
| Outfit vertices in a different order than the rest capture | Read too early after spawning | 30 ticks before the rest capture; topology check per clip |
| SIGSEGV on the first frame | Face set to leader pose on the body (the face has its own skeleton) | Face not recorded per frame; it follows the neck and head joints (§5.6) |
| Pose never changes (rest pose in every frame) | Components tick the pose only when rendered (`ONLY_TICK_POSE_WHEN_RENDERED`); nothing is rendered offscreen | The CPU-skinning read forces the evaluation |
| Missing body under clothes | The Optimized build drops body skin hidden by the outfit | Expected; the skin there follows the garment (§5.6) |
| `float() argument … NoneType` | A clip with `end_s: null` | Treated as "the whole clip" |

## 5.5 X-ray arm poses (`mh_humans/pose_solve.py`)

The pose definitions are sdg's `configs/poses.yaml` → `arm_poses`. They are solved by sdg's own IK
(`sdg_xray/pose_clips.py` → `posed_arm_locals`: two-bone IK, clavicle share, hand orientation, `via` pose) on this
human's skeleton:

1. **Skeleton stage.** The idle is posed at t = 0, and the script records:
   - the world transforms of the IK joints (pelvis, spine, neck, head, clavicle / upperarm / lowerarm / hand,
     middle / index / pinky 01);
   - their parents;
   - the idle's local arm rotations for all 301 keys (`AnimationLibrary.get_bone_pose_for_time`).

   Output: `raw/<id>/bake/skeleton.json`.
2. **Frame mapping.**
   - **Unreal:** cm, +X = the character's left, +Y = front, +Z = up, left-handed.
   - **Pose library:** +X left, +Y up, +Z front.
   - The two are mapped by swapping Y and Z: `P R P` for rotations, `P p` for positions.
3. **Scaling.** `wrist_cm` offsets are written for the ~1.8 m motion-library rig and are scaled by head-joint height /
   `ref_head_cm` (162).
4. **Back to Unreal.** The posed arm joints go back to Unreal as local rotations,
   `q_local = q_parent⁻¹ · q_child`, with (x, y, z, w) Hamilton products. This was verified against the idle's own
   keys: 0.00° difference.
5. **Keys.** Per idle key: idle → (via) → pose over `arms_up_s`, held `pose_hold_s` (4 s), → idle over
   `arms_down_s`. It is a smoothstep slerp along the shorter arc. Legs and torso keep the idle. Twist and corrective
   joints are driven by RigLogic.
6. **Bake stage.** `AnimDataController.set_bone_track_keys` writes the arm tracks into a duplicate of the idle
   (`/Game/MHChars/Bake/<id>/AS_<pose>`). The translations are copied from the idle.

## 5.6 Mapping onto the composed USD (`mh_humans/bake.py` → `convert`)

**Source geometry.**
- The bake source is the composed USD saved right after compose, before Z-Anatomy and the garment relax (the relax
  moves garment points; it exists only for Isaac's skinning, `02_garments.md` §2.5).
- The result keeps the composed USD's meshes, UVs, materials and textures.

**Fit.**
- `p_usd = 0.01 · F · p_ue + t`, with `F = diag(1, −1, 1)` (Unreal is left-handed: mirror Y) and `t` = the SkelRoot
  floor lift (shoes).
- Checked by the median distance of the rest capture to the USD rest geometry; this must be under
  `max_fit_residual_mm` (typically ~0.03 mm).

**Every USD vertex follows Unreal's surface.**
- **Which surface:**
  - *Garments* project only onto their own part of Unreal's outfit mesh. Unreal exports all garments as one mesh;
    its triangles are labelled by the nearest of our garment meshes.
  - *Skin* projects onto Unreal's body and face.
  - *Skin that Unreal does not have* (hidden under clothes, > `tol_mm`) projects onto the garment over it.
- **How it moves:** posed position = barycentric point of the posed triangle + the rest offset expressed in that
  triangle's orthonormal frame (edge, normal), so offsets rotate with the surface.

**Face and head.**
- The face, eyes, teeth and lashes, and the head-mesh skin, follow the recorded `spine_05` / `neck_01` / `neck_02` /
  `head` joints, blended by rest height.
- Head-mesh skin **below** `neck_01` that a garment covers (normal-ray test) follows the garment instead, blended
  over `neck_blend_m` (2 cm). The MetaHuman head mesh reaches the shoulders under the collar; on the neck joints it
  pokes through the cloth.
- Hair cards are rigid with the head: a time-sampled `xformOp:transform`, not per-vertex points.

**Clean-up.**
- **Welding.** Co-located vertices (meshes split at sewing / UV seams) are given the average motion, so seams cannot
  open.
- **Inflation.** Garments are pushed out along their per-frame normals: `inflate_outer_m` (8 mm) for the outer layer
  (`outer_garments`), `inflate_m` (5 mm) for the rest. Without cloth simulation, layers (shirt over waistband, cloth
  over skin) otherwise cross in twisting poses.
- **Hiding body skin.** Covered body skin is removed: sdg's `clothing.hide_body_under_clothes` with
  `subsets=["body_skin"]` (head skin stays) and `min_cover_frac=0.5`.
- **Normals.** Rest-pose normals are dropped. Kept, they shade the moving surface wrongly (dark patches that read
  as holes).
- **Skeleton.** The skeleton and the Z-Anatomy guides are deactivated, and the SkelRoot becomes an Xform.

**Mapping report.** `raw/<id>/bake/bake_report.json`, per mesh:
- `within_tol`: share of vertices on Unreal's surface. About 1.0 for garments, eyes and teeth; lower for the body,
  because hidden skin is expected to be off-surface.
- `median_mm`, `p99_mm`.
- `head_joint_driven`, `head_skin_following_garment`, `welded`, `inflate_mm`.

## 5.7 Outputs

**`humans/<id>/<id>_motion.npz`** (one file per human). sdg plays it on the human's own skinned `<id>.usd`, with
skinning switched off:

| Array | Content |
|---|---|
| `clip_json` | JSON `{fps, frames, clips: {name: {start, frames, loop, phases_s}}}`: the clips end to end on one timeline |
| `mean [3V]`, `basis [k, 3V]` (float16), `coef [F, k]` | positions of the visible vertices per frame: `mean + coef[f] @ basis` (mesh-local, metres) |
| `mesh_paths`, `mesh_vertices`, `vis_offsets`, `vis_index` | which vertices of which mesh; paths below the human's root prim |
| `rigid_paths`, `rigid_local [F, R, 4, 4]` | rigid parts (hair cards): local transform per frame (row-vector, for `xformOp:transform`) |
| `hide_mesh`, `hide_keep` | body faces that stay; the skin under the clothes is removed exactly as in the bake |
| `za_world [F, 157, 4, 4]`, `za_names` | Z-Anatomy joint frames, derived from the MetaHuman joints (below) |
| `mh_world [F, 34, 4, 4]`, `mh_names` | MetaHuman joints: rest = identity rotation at the rest position, translation = the posed joint position |

**Clips** (`configs/bake.yaml`), with `loop: true | pingpong | false`:

| Clip | Length | Loop |
|---|---|---|
| idle | 4 s cut from the 10 s loop | `pingpong` (forwards, then backwards) |
| walk_loop | one 1 s gait cycle | `true` |
| pose clips | up 2.5 s + hold 2.5 s + down 2.2 s | — |

That's about 300 frames at 15 fps.

**Compression.**
- The motion is stored as principal components of the visible vertices only (hidden skin has no faces).
- `k` is the first value of `pca_k` (48 … 160) that meets `pca_max_mm` (6 mm, worst vertex-frame) and
  `pca_p9999_mm` (1 mm, 99.99 % of vertex-frames).
- Measured on one human (474 frames): k = 128, worst 3.4 mm, 99.99 % under 0.31 mm, 52 MB, against ~520 MB as
  float32 USD time samples.
- `bake_report.json` → `compression` records `k` and the errors.

**How the Z-Anatomy tracks are derived.**
- Each Z-Anatomy bone moves rigidly with a MetaHuman joint (`bake.ZA_RULES`):
  - femur / patella → thigh; tibia / fibula → calf; talus / calcaneus → foot; metatarsals / toes → ball;
  - humerus → upperarm; ulna / radius → lowerarm; carpus / hand bones → hand;
  - clavicle / scapula → clavicle; skull → head; pelvis / sacrum → pelvis.
- Vertebrae, ribs and the sternum blend the two spine-chain joints around their rest height.
- Bone frame = (MetaHuman joint motion) · (Z-Anatomy rest frame).
- sdg's annotation code runs unchanged on these frames; COCO points follow too.

**`<id>.json`**
- `bake`: motion file, clips, fps, frames, walk speed, fit residual, removed faces, compression, size, timings,
  mapping summary.
- `files.motion`.

**`raw/<id>/bake/`**
- **Contents:** the Unreal recording (rest capture, per-clip frames and joints, specs, logs, skeleton, `plan.json`),
  the bake source and `bake_report.json`.
- **Deleted after a successful human** with `unreal.keep_raw: false` (the default), together with the Unreal
  exports.
- **Keep it** (`keep_raw: true`) to re-convert with `--recompose` without Unreal.

## 5.8 Costs

**Per human,** with the default clips (sizes measured on one human):

| Item | Time / size |
|---|---|
| Unreal make (unchanged) | ~8 min |
| Unreal skeleton stage | ~40 s |
| Unreal bake stage | ~1–1.5 min |
| Conversion (CPU) | ~1–1.5 min |
| `<id>_motion.npz` | ~35–50 MB |
| `<id>.usd` + textures | ~70 MB |
| Saved Unreal build (project content, reused by id) | ~320 MB per id |

**Batches** (`unreal.overlap: true`):
- **Overlap:** the CPU part of a human (compose, Z-Anatomy, garments, conversion, validation, preview) runs on a
  worker thread while Unreal builds the next human. Only one Unreal process runs at a time; the make peaks at
  ~15 GB RAM.
- **Wall time:** about the Unreal time, ~10–11 min per human, so 160 humans take ~1 day.
- **Disk:** ~120 MB per human without `raw/`, so 160 humans take ~20 GB.

**Isaac:** decoding (k × 3V float32 matrix product) plus writing ~100k points per frame costs a few ms, plus ~3 ms
of render update.

## 5.9 Running and checking

- **On by default:** `configs/bake.yaml` → `enabled: true`. Turn it off with `--set bake.enabled=false`.
- **Failure:** a failed bake is a warning in `<id>.json`. The skinned human is still delivered, and sdg falls back to
  the behaviour agent.
- **Logs:**
  - `raw/<id>/bake/ue_skeleton.log`, `ue_bake.log`: the Unreal logs.
  - `meta.json` → `log` / `fatal`.
- **Viewing a baked human:** run sdg with it (`human_mode: auto`), non-headless.
