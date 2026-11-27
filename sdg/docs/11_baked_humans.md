# 11. Unreal-baked humans (clip-library playback)

MetaHumans built by mh-humans with its Unreal bake (mh-humans `docs/05_unreal_bake.md`) come with a **clip
library**: idle, a walk cycle and the X-ray arm poses, recorded with Unreal's own deformation (RigLogic body
correctives on body and garments). sdg plays these clips in place of animating the skinned human with the behaviour
agent ([5](05_animation_in_isaac.md)). Shoulders, elbows and garments then look as they do in Unreal.

**Code:**
- `isaac/run_exam.py`: `add_baked_patient`, `BakedPatient`, `BakedPoseReader`.
- `sdg_xray/baked_motion.py`: clip timing, crossfade, path following, joint tracks.
- `sdg_xray/pipeline.py`: `_baked`.

## 11.1 Choosing the mode

`configs/isaac.yaml`:

```yaml
human_mode: auto            # auto: baked when the human has a bake | skinned: always the agent | baked: required
baked_crossfade_s: 0.3      # crossfade between clips
```

A human is baked when `<id>.json` → `bake.motion` (`<id>_motion.npz`, next to it) exists.
- **Log line:** the host prints `Human <id>: Unreal-baked clip library (idle, walk_loop, ...)`.
- **Job:** the job's human entry gets `baked: {motion, clips, fps, walk_speed_mps}`.
- **`baked` without a bake:** stops with a ConfigError.
- **Override:** `--set isaac.human_mode=skinned` forces the agent, for comparisons.

## 11.2 Stage

`/World/Patients/<id>` is an Xform holder with `translate` and `rotateZ` (the human's front, −Y, onto the facing
direction). It holds the human's own `<id>.usd` as a payload, with the skinning switched off on this stage:
- **Skeleton:** inactive.
- **SkelRoot:** typed Xform.
- **Bindings:** the UsdSkel bindings are removed, the `skel:` relationships emptied and the `skel` primvars blocked.
  A binding left pointing at the inactive skeleton crashes the RTX skinning ("Skel data … is empty").
- **Normals:** the rest-pose normals are blocked.
- **Hidden skin:** the body faces under the clothes are removed with the bake's own mask (`hide_keep`,
  `clothing.remove_faces`).
- **Not loaded:** the motion library, the pose clips and the behaviour agent.
- **As usual:** the NavMesh (exclude API on the holder) and the lights.

**Per rendered frame**, `BakedPatient.apply()`:
1. **Coefficients:** interpolates the motion coefficients at the current time code. For a crossfade, it blends the
   two clips' coefficients.
2. **Points:** decodes the visible vertices (`mean + coef @ basis`), scatters them into each mesh's rest array and
   writes the points. A default value on the scene's own layer is stronger than the payload.
3. **Rigid parts:** sets the hair's `xformOp:transform`.
4. **Holder:** sets the holder transform.

The cost is a few ms.

## 11.3 Steps (the same plan as [5](05_animation_in_isaac.md), `sdg_xray/visit.py`)

| Step | Baked playback |
|---|---|
| spawn | holder at the start point, facing; idle |
| idle | idle clip loops. With a facing, the body turns towards it at ≤ 90 deg/s. With `keep_arms`, the pose stays in its hold phase. |
| walk | NavMesh shortest path through the waypoints (`query_shortest_path`, as `check_route`). `PathFollower` moves the holder at `sequence.walk_speed_mps`, heading towards a point 0.35 m ahead (≤ 180 deg/s). The walk clip plays at `walk_speed / bake walk_speed_mps`, so the feet match the ground speed. At the end: idle, and the arrival check. |
| turn | yaw interpolated to the facing over `turn_s` (smoothstep) on the idle clip, then `settle` |
| arms (pose) | the pose clip's `up` phase stretched over the step's duration (`arms_up_s`); the following `keep_arms` idles run through its `hold` phase (4 s baked, clamped at its end) |
| arms (down) | the `down` phase over `arms_down_s`, then idle |
| fov | as usual |

**Crossfade.** When the clip changes (idle ↔ walk, idle → pose, pose → idle), the old clip's last state is blended
out over `baked_crossfade_s`, as a smoothstep linear blend of positions.

**What is gone:**
- the behaviour agent's custom-action limit (the "pose action still running" failure), so holds can be longer;
- the wrist check (`check_pose`): the poses are solved and checked when baking.

## 11.4 Annotations and COCO

The annotation and COCO definitions do not change. The host still builds them from the skinned `<id>.usd`
(Z-Anatomy skeleton): `sdg_xray/annotations.py` `build_points`, `coco.py`.

In Isaac, `BakedPoseReader` replaces `PoseReader`. Each joint's world matrix is:
- the Z-Anatomy (`za_world`) or MetaHuman (`mh_world`) joint frame from `<id>_tracks.npz` at the current time code;
- interpolated between samples and crossfaded like the meshes;
- times the holder transform.

The tracks are derived in mh-humans from the Unreal joints: each bone moves rigidly with its MetaHuman joint, and
the vertebrae blend the spine joints around them. `annotations.posed()` and the projection, overlay and COCO code
run unchanged.

## 11.5 Limits

- **Clips:** the clips are fixed per human. There are no start, stop or turn-in-place clips; transitions are
  crossfades, and turns rotate the body on the idle, so feet slide slightly during a turn.
- **No cloth simulation, facial animation or hair motion** (mh-humans §5.1).
- **Walk speed:** set by `sequence.walk_speed_mps`. Very slow speeds make the step cadence slow.
