# Synthetic Data

[Overview](overview.md) · [Synthetic Humans](synthetic-humans.md) · [Synthetic Room](synthetic-room.md) · **Synthetic Data** · [Annotations](annotations.md) · [Room Pipeline](technical/room/README.md)

## A1. Format

*RGB, depth, camera intrinsics and extrinsics for every camera (Part B1; Appendix A §2.3).*

| Output | Description |
| --- | --- |
| RGB Video | Color image from each camera viewpoint |
| Depth Video | Per-pixel depth (distance from camera, metric units) from each camera viewpoint |
| Camera Intrinsics | fx, fy, cx, cy, distortion, depth scale, and other for each camera to match intel realsense output |
| Camera Extrinsics | Position and orientation of each camera in world coordinates; per frame for the front camera, which moves with the source and detector |

> These sections come from Appendix A: Delivery Specifications. §1 is on the [Overview](overview.md#1-purpose-and-scope) page and §2.5 is on the [Annotations](annotations.md#25-required-annotations-per-synthetic-data-requirements-part-b) page.

## 2. Dataset Definition

### 2.1 Definition

| DEFINITION |
| --- |
| **One DATASET = one unique synthetic subject (digital human), recorded through the complete three-part workflow of §2.3 (mirroring the real workflow in §1.1) together with its ground-truth metadata. It is the synthetic equivalent of recruiting one real volunteer (one US.2.0xxx participant): the same person: same body, height, weight, sex, skin tone, and clothing  that appears in every video of the dataset. Synthetic datasets are numbered SD.2.0001 … SD.2.0150. A delivery of N datasets therefore means N distinct synthetic humans, each with the full set of parts, sessions, poses, camera views, logs, and annotations described below.** |

**Consequences of this definition:**

- Subject identity is dataset identity. Any change in body-defining attributes (height, weight, BMI, somatotype, sex, skin tone, age, body proportions) constitutes a different subject and therefore a different dataset — consistent with the patient-level train/test split rule in the Synthetic Data Requirements.
- Clothing, hair, and accessories are randomized when the subject is created, but then remain constant for the entire dataset (as a real volunteer wears the same clothes for the whole visit). The random hospital-gown-over-clothes selection described in §1.1 may additionally be applied per part, mirroring real collection.

**Subject distinctness rule: what makes a “different person”:**

Identity is defined by body geometry, not appearance. Appearance attributes (skin tone / Monk Skin Tone (MST) Scale, face texture, hair, apparent age, clothing, accessories, footwear) are insufficient to create a new subject, alone or in combination with other appearance attributes . Re-texturing or re-coloring an existing body is the same person and will be considered as a duplicate. Different persons can have different appearance attributes.

Every subject should be an independently sampled body (a fresh draw of the body-model parameters), not an isometrically rescaled and/or re-textured copy of another delivered subject.  Two subjects count as distinct only if BOTH conditions hold:

- (a) They differ beyond tolerance in at least TWO identity-defining properties: total height ≥ 2 cm; weight ≥ 4 kg (≈9 lb); BMI ≥ 1.0; somatotype class; shoulder width ≥ 1.5 cm; hip width ≥ 1.5 cm.
- (b) Their high-priority landmarks height profiles are not near-identical: the heights of T7, L3, C7, iliac crest, and pubic symphysis should not ALL lie within ±1 cm of the corresponding values of any other delivered subject. This catches uniformly rescaled clones, which pass simple height/weight checks while preserving proportions.

### 2.2 Fixed vs. Randomized Elements
 
*Each row applies from the priority of its Part A section. Camera placement jitter is best effort.*

| Element | Fixed within a dataset | Randomized |
| --- | --- | --- |
| **Body (somatotype, height, weight, BMI, proportions)** | Yes — defines the subject | Across datasets (per Part A4 distributions) |
| **Sex, age, race / MST scale** | Yes | Across datasets (equal distributions per Part A4) |
| **Clothing, hair, accessories, footwear** | Yes — chosen once at subject creation | Across datasets (per Part A5 clothing matrix) |
| **Hospital gown over clothes** | Constant within a part | Equal-weighted with street clothing across datasets (per requirements Q&A) |
| **Room configuration: tube-stand & side-camera side (left or right of detector)** | Yes — one configuration per dataset | \~50/50 across datasets; both required (requirements Q&A / Part A3). Front camera rides on the source, so tube-stand side changes the front viewpoint |
| **Camera placement jitter** | Front camera: FIXED — position and angle should be met exactly | Side: 1.4–2.0 m from detector center, 0.22 ± 0.1 m toward source, height 1.0 ± 0.1 m, rotation ±3° per axis. Top: 0.2 ± 0.1 m toward source, height ±0.1 m, no rotation/tilt (per requirements Q&A) |
| **Anatomy & view (Chest: PA + lateral only, no AP; T-Spine / L-Spine: AP + lateral)** | No | Per session, per required session matrix (§2.3) |
| **Pose (Table 1) and error states (Tables 2–3)** | No | Per session/clip — random mix of happy-path and error states |
| **Off-center, lean, rotation magnitude, fidgeting, motion** | No | Per clip, within clinical tolerance bands (±5° rule) |
| **Detector start height (default ± 100 mm) and motion to subject-specific height; SID** | No | Per session (SID fixed per anatomy: 180 cm chest, 100 cm spine) |
| **Lighting (lux, temperature, contrast)** | Constant in early batches | Per scene from Batch 4 (Part A6 distributions) |
| **Room & background (size, walls, floor, clutter)** | Constant in early batches | Per dataset from Batch 4 (Part A7) |

### 2.3 Required Contents of One Dataset

Each dataset SD.2.0xxx/ is a folder containing two part subfolders (mirroring the real workflow, §1.1, and real-data folder layout) plus one dataset-level metadata file:

| Part folder | Content (synthetic equivalent of real workflow part) | Session types |
| --- | --- | --- |
| **pose_collection/** | Part 1 — Pose & patient-tracking clips: subject performs scripted actions (enter room, stand on marker, turn, poses) as \~4–5 s clips per instruction step. Should also include one CANONICAL NEUTRAL CLIP per anatomy × view: subject standing straight, unoccluded, at the correct detector height and FOV — used by QA to verify ground-truth consistency. | CHEST_HEIGHT_POSES, SPINE_HEIGHT_POSES, NEUTRAL\_\<ANAT\>\_\<VIEW\> |
| **pose_assessment/** | Part 3 — Pose verification: per anatomy/view, initial (possibly erroneous) pose, then corrected “exposure-ready” pose (5 s without FOV light + 5 s with FOV light). | POSITION\_\<ANAT\>\_\<VIEW\> |

![Dataset hierarchy: delivery, dataset, parts and metadata, sessions, camera output files and event log](images/figure-dataset-hierarchy.png)

*Figure 1 — Dataset hierarchy: delivery → dataset (one synthetic subject) → two parts + ground-truth metadata → sessions → 3 camera output files + event log; fixed vs randomized elements summarized below the tree.*

**Session and file rules:**

- A session is one scripted, timestamped sequence for one (session type × anatomy × view). Three cameras record the session simultaneously. Front + top + one side camera (left OR right, per the dataset’s room configuration) should be producing exactly 3 camera output files and 1 shared event log .txt.
- Each camera output files need to be format-compatible with Intel RealSense D455 recordings and contain: the RGB stream (BRG8, 8-bit 3-channel), the depth stream (Z16, 16-bit unsigned, units mm), per-frame timestamp + frame ID, and camera intrinsics (fx, fy, cx, cy, distortion, depth_scale) plus extrinsics. Depth should simulate real D455 noise and artifacts: noise increasing with distance, missing/invalid pixels (zero/NaN) on reflective surfaces (clothing, source, detector, floor marker), and edge discontinuities.
- Frame rate and resolution (per requirements Q&A): 30 fps all cameras. Front: RGB 1280 × 720, depth 640 × 360. Side and top: RGB 640 × 480, depth 640 × 480.
- The event log should list timestamped START / START DELAY / END events for every instruction step, in the same format as the real logs (example below), and additionally record the active Table 3 state labels applicable at each step.
- Required session matrix per dataset: Chest PA + Chest LLAT for all datasets (Priority 1); T-Spine AP/LLAT and L-Spine AP/LLAT from Batch 2; error-state variants from Batch 3. Poses per anatomy/view should follow Table 1 with an equal distribution of acceptable poses.
- SD.2.0xxx_metadata.json holds all subject ground truth, exact from the rendering engine: demographics; all Part B2 measurements (cm, static, neutral standing pose); ideal detector height and FOV center/size per anatomy × view —detector center at T7 / center of chest for chest and T-spine, at L3 (≈2.5 cm above the iliac crest) for L-spine, per Table 1; scene configuration (room, tube-stand/side-camera side, lighting, camera poses/intrinsics, SID); a per-session index (anatomy, view, poses, applied error states); and generator provenance (random seed, software version, generation parameters).

**Naming convention (mirrors real data so existing parsers are unchanged). File name grammar:**

```text
<ID>_<SESSION_TYPE>_<ANATOMY>_<VIEW>_<YYYY-MM-DD_HH-MM-SS>_record_<camera_id>
<ID>_<SESSION_TYPE>_<ANATOMY>_<VIEW>_<YYYY-MM-DD_HH-MM-SS>.txt   (one log per session)
```

| Token | Allowed values |
| --- | --- |
| **\<ID\>** | SD.2.0001 … SD.2.0150 (the dataset / subject ID) |
| **\<SESSION_TYPE\> in pose_collection/** | CHEST_HEIGHT_POSES, SPINE_HEIGHT_POSES (no anatomy/view tokens); NEUTRAL\_\<ANATOMY\>\_\<VIEW\> (the canonical neutral clip) |
| **\<SESSION_TYPE\> in auto_position/** | AUTO_POS\_\<ANATOMY\>\_\<VIEW\> |
| **\<SESSION_TYPE\> in pose_assessment/** | POSITION\_\<ANATOMY\>\_\<VIEW\> |
| **\<ANATOMY\>** | CHEST, T_SPINE, L_SPINE — exactly these spellings (real data contains variants like T-SPINE/LSPINE; synthetic should use only the canonical tokens) |
| **\<VIEW\>** | PA, LLAT, RLAT (chest); AP, LLAT, RLAT (spine) |
| **\<camera_id\>** | Unique per camera, declared with its position/intrinsics in metadata.json (real data uses camera serial numbers) |

**Example dataset:**

```text
SD.2.0042/
  pose_collection/
    SD.2.0042_CHEST_HEIGHT_POSES_<ts>_record_<front_cam_id>   (+ side, top, .txt)
    SD.2.0042_SPINE_HEIGHT_POSES_<ts>_...
    SD.2.0042_NEUTRAL_CHEST_PA_<ts>_...        <- canonical neutral clip
  pose_assessment/
    SD.2.0042_POSITION_CHEST_PA_<ts>_record_<front_cam_id>    (+ side, top, .txt)
    SD.2.0042_POSITION_CHEST_LLAT_<ts>_...
  SD.2.0042_metadata.json
```

*Real datasets additionally contain \_audio.wav files (technologist voice instructions) and per-session FOV_DETAILS.json files; synthetic datasets require neither — no audio is needed, and FOV ground truth lives in SD.2.0xxx_metadata.json.*

*Event log format (from real data collection; synthetic logs should match):*

```text
Data collection log for: 2026-10-02_15-15-09
[0.000s]  Event: recording started
[0.005s]  Event: START STEP 0, IMAGE TYPE PA, ACTION: Ask the patient to enter the room.
[4.110s]  Event: START DELAY: STEP 0, IMAGE TYPE PA: ACTION: ...
[9.112s]  Event: END STEP 0, IMAGE TYPE PA: ACTION: ...
[...]     Event: complete for frontal image
```

### 2.4 Traceability Matrix: Parts/Sessions ↔ SDG Requirement Priorities, Poses, and States

**[Reference]**  
*Top-camera coverage is P2 (A3).*

The Synthetic Data Requirements document defines WHAT to generate (Priorities 1–4, Tables 1–3); this specification defines WHERE it lives in a dataset. The matrix below joins the two. Note: Table 3 state labels are required for every frame of every clip in every part; the “Primary Table 3 states exercised” column lists the states each session type is specifically designed to produce positive AND negative samples for.

| Session type | Anatomy × view / poses (Table 1) | Primary Table 3 states exercised | Error states (Table 2) / batch |
| --- | --- | --- | --- |
| **pose_collection/ — workflow & height-pose sessions (e.g. CHEST_HEIGHT_POSES, SPINE_HEIGHT_POSES)** | All anatomies. Scripted path: enter room → stand on cross marker → move toward board → position for PA → position for LLAT; turns, leans, arms up/down/out, height-measurement stance. | person_present, person_present_full, multiple_people_present, facing_detector / facing_source / facing_left / facing_right / facing_other, turning_left / turning_right, arms_up / arms_down / arms_out, distracted, standing_still, standing_up_straight, looking\_\* | Happy path from Batch 1; fidgeting/distraction negatives from Batch 3; hip/shoulder rotation & off-center articulation from Batch 4 |
| **pose_collection/ — NEUTRAL\_\<ANAT\>\_\<VIEW\> canonical neutral clip (one per anatomy × view)** | Subject standing straight, unoccluded, correct detector height & FOV. | fov_measurement_ready_pa / fov_measurement_ready_ap (positive), standing_up_straight, standing_still | None — always happy path; used for ground-truth QA |
| **pose_assessment/ — POSITION\_\<ANAT\>\_\<VIEW\> (initial pose → corrected exposure-ready pose)** | Chest PA: arms around detector, hands on hips. Chest LLAT: hands on head, arms out, hands on bar, elbows bent (L-shape). T-Spine AP: arms by side; LLAT: hands on head. L-Spine AP: arms by side (slightly abducted); LLAT: hands on shoulders. Equal distribution of acceptable poses per Table 1. | chest_on_board, shoulder_on_detector, hands_on_handles, hands_on_hips, hands_on_head, arms_out / arms_up / arms_down, shoulders_level, hips_level, shoulders_rotated, hips_rotated, shoulders_hips_rotated, looking_straight / looking_up_down / looking_left_right, standing_up_straight, standing_still, ready_for_pa_chest … ready_for_llat_lspine | Initial pose may contain Table 2 “common error states”; corrected clip should be fully positive (ready_for\_\*). Batch 1: happy path + mild initial errors; Batch 3: systematic error combinations as negative samples (P3) |

> §2.5 Required Annotations continues on the [Annotations](annotations.md#25-required-annotations-per-synthetic-data-requirements-part-b) page.
