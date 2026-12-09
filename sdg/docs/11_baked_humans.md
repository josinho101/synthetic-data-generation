# 11. Unreal-baked humans (clip-library playback)

MetaHumans built by mh-humans with its Unreal bake (mh-humans `configs/bake.yaml`) come with a **clip
library**: standing, walking in steps, stepping turns, small gestures and the
X-ray arm poses, recorded with Unreal's own deformation (RigLogic body
correctives on body and garments). sdg plays these clips in place of animating the skinned human with the behaviour
agent ([5](05_animation_in_isaac.md)). Shoulders, elbows and garments then look as they do in Unreal.

**Code:**
- `isaac/run_exam.py`: `add_baked_patient`, `BakedPatient`, `BakedPoseReader`.
- `sdg_xray/baked_motion.py`: clip timing, crossfade, walk planning (`WalkPlan`), blinking and gestures (`Behavior`,
  `FaceLayer`), joint tracks.
- `sdg_xray/collision.py`: routes and arm movements that keep the body out of the room's objects.
- `sdg_xray/pipeline.py`: `_baked`.

## 11.1 Choosing the mode

`configs/isaac.yaml`:

```yaml
human_mode: auto            # auto: baked when the human has a bake | skinned: always the agent | baked: required
baked_crossfade_s: 0.3      # crossfade between clips
baked_turn_min_deg: 12.0    # turns at least this large play a baked stepping turn (turn_* clips)
baked_walk_turn_rate_dps: 110  # the walking body turns at most this fast
collision: {enabled: true, ...}                    # 11.3c
behavior: {blink: ..., gaze: ..., gestures: ...}   # 11.3b
```

A human is baked when `<id>.json` → `bake.motion` (`<id>_motion.npz`, next to it) exists.
- **Log line:** the host prints `Human <id>: Unreal-baked clip library (idle, hands_on_hip, ...)`.
- **Job:** the job's human entry gets `baked: {motion, clips, fps}`.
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
| idle | the body stands (idle clip), with a gesture when one fits (11.3b). With a facing, it first turns to it (as `turn`). With `keep_arms`, the pose stays in its hold phase. |
| walk | planned in whole steps along the NavMesh path (11.3a); walk steps that follow each other without a stop are one walk, and their timeline messages are written when the patient passes each target |
| turn | **stepping turn**: the baked `turn_*` clip nearest to the turn, same direction, by its measured `turn_deg`, plays at its own speed: the feet step and the body turns inside the clip. The rest of the turn (Δ − `turn_deg`, at most 15° with clips every 30°) goes onto the holder yaw with a smoothstep during the steps. At the clip's end, its turn moves onto the holder and the idle continues at the same stand time. The clip ends on exactly that pose, so there is no crossfade. Then the body stands for the rest of `turn_s` and `settle`; before a projection it may nod. Turns below `isaac.baked_turn_min_deg`, or humans without turn clips, rotate the body on the idle (smoothstep). |
| arms (pose) | the pose clip's `up` phase stretched over the step's duration (`arms_up_s`); the following `keep_arms` idles run through its `hold` phase (2.5 s baked, clamped at its end) |
| arms (down) | the `down` phase over `arms_down_s`, then idle |
| detector | stands while detector and tube move to the chest height; arms are kept clear of the parked, moving and final positions |
| fov | as usual, plus the target in the field (`fov_target.py`): rays from the focal spot stop at the first surface, the lines are redrawn on the body every frame |

**Crossfade.** When the clip changes (idle ↔ walk, idle → pose, pose → idle), the old clip's last state is blended
out over `baked_crossfade_s`, as a smoothstep linear blend of positions.

**What is gone:**
- the behaviour agent's custom-action limit (the "pose action still running" failure), so holds can be longer;
- the wrist check (`check_pose`): the poses are solved and checked when baking.

### 11.3a Walking in steps

The bake holds the walk as `walk_start`, `walk_loop`, `walk_stop_l` and `walk_stop_r`, each in a short and a long step
length with the same timing (mh-humans `pose_solve.walk_clips`). Per clip, the table in `<id>_motion.npz` has the step
length (`step_m`) and the body's way over the floor per frame (`travel_m`). `WalkPlan` builds the whole walk before it
starts:

1. **Path:** a way through the waypoints with room for the whole body (11.3c). With `collision.enabled: false`, or when
   there is no such way: the NavMesh shortest path with rounded corners (`smooth_path`).
2. **Setting off:** when the path starts in another direction, a stepping turn first. The rest of the angle is walked.
3. **Steps:** the number of steps that brings the pace closest to `sequence.walk_speed_mps`; step length = path length /
   steps. The pose is a mix of the short and the long clip. Both hold the planted foot still, so the mix does too.
4. **Bends:** the body turns about the ball of the foot it stands on, so that foot pivots but does not slide.
5. **Arrival:** the walk is simulated repeatedly, and the step length and the line it steers by are corrected until it
   keeps to the path and ends on the target. The remainder (`... cm corrected` in the log) is spread over the whole walk.

Humans baked without these clips use their single walk cycle, played at the ground speed measured from its planted foot
(`walk_loop_speed`).

### 11.3b Blinking, gaze and gestures

- **Blinking and gaze** (`Behavior.step`, `FaceLayer`): vertex offsets of the eyelids, lashes and eyeballs, recorded from
  the character's own face rig. They are added to the decoded points, turned with the head, on top of any clip. The eyes
  lead turns and glances, and look straight ahead in an X-ray pose.
- **Gestures** (`Behavior.gesture`): those of `behavior.gestures.idle` in waits (`glance_left`, `glance_right`; `weight_shift` is available but off: the feet
  moved just before a walk); `nod` before a projection.
  A gesture plays only when the wait is long enough, so it does not change the step's duration. None while the arms are in
  a pose.
- **Random but repeatable:** seeded with the SD number and the human id.
- **Settings:** `isaac.yaml` `behavior`; e.g. `--set isaac.behavior.gestures.enabled=false`.

### 11.3c Collisions with the room

The body is recorded vertex motion, so a physics engine cannot push it. Contacts are solved before the visit plays, and
PhysX checks the result.

1. **Collision shapes:** every solid room mesh without one gets a convex-hull collider on this stage (camera mounts, gowns,
   trims; not the floor markings). The room files do not change.
2. **Routes** (`plan_route`): the body's half width by height is measured from its own walk (feet, hanging hands,
   shoulders). A grid search finds the way with that width plus `route_margin_m` free, and passes low objects that only the
   feet must avoid. Where no way has the full width, the least tight one is taken.
3. **Rehearsal** (`BakedPatient.rehearse`): all steps run once without rendering. The behaviour is seeded, so the visit
   played afterwards has the same frames.
4. **Arms** (`solve_arm`): where an arm or hand would come closer than `arm_margin_m`, shoulder and elbow turn away, towards
   the body. The movement starts about 0.7 s before the contact and ends as long after it. It is a least-squares solution
   over the whole stretch: small angles, no jerks, the elbow not past straight, the arm not into the torso, head or legs.
   Skin, sleeves and joint tracks (annotations) move together.
5. **Check** (`ContactMonitor`): the patient's limbs, torso and head are invisible kinematic capsules. After every frame
   PhysX reports the room colliders they overlap. Log: `collision check (PhysX): N frames, no contact`, or the body part,
   object and frames of each contact. The hand is a straight capsule: one or two frames there can be a near miss of the
   bent fingers.

**Limits:**
- **Only the arms are moved.** Legs, torso and head depend on the route and on where the markers are.
- **The room does not react:** its parts are static; nothing is pushed or knocked over.
- **Convex shapes:** an object is as solid as its convex hull, so a hollow mesh counts as filled.
- **Skinned humans** (behaviour agent) are not covered.

It adds about 45 s per visit. `--set isaac.collision.debug_file=<file>` writes the rehearsed visit for offline measuring.

## 11.4 Annotations and COCO

The annotation and COCO definitions do not change. The host still builds them from the skinned `<id>.usd`
(Z-Anatomy skeleton): `sdg_xray/annotations.py` `build_points`, `coco.py`.

In Isaac, `BakedPoseReader` replaces `PoseReader`. Each joint's world matrix is:
- the Z-Anatomy (`za_world`) or MetaHuman (`mh_world`) joint frame from `<id>_motion.npz` at the current time code;
- interpolated between samples and crossfaded like the meshes;
- times the holder transform.

The tracks are derived in mh-humans from the Unreal joints: each bone moves rigidly with its MetaHuman joint, and
the vertebrae blend the spine joints around them. `annotations.posed()` and the projection, overlay and COCO code
run unchanged.

## 11.5 Limits

- **Clips:** fixed per human. All humans share one walking style (one source animation); stride and pace follow the body
  and the route.
- **Very short walks** (under about three short steps) use smaller steps than the baked short clip.
- **Arm poses:** fitted to each body when baking (mh-humans `hip_contact.py`, `head_contact.py`), fingers included. A changed pose has
  to be baked again (mh-humans `--rebake-poses`).
- **Clothes:** as recorded, or simulated when the human was baked with mh-humans `bake.yaml → cloth` (a trial, off by default).
  Playback is the same.
- **Not included:** hair motion, facial expressions.
- **Walk speed:** `sequence.walk_speed_mps` sets the step length; the rhythm is fixed (0.6 s per step). Speeds outside the
  baked step lengths are clamped.
