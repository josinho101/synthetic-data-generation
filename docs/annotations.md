# Annotations

[Overview](overview.md) · [Synthetic Humans](synthetic-humans.md) · [Synthetic Room](synthetic-room.md) · [Synthetic Data](synthetic-data.md) · **Annotations** · [Room Pipeline](technical/room/README.md)

## Table 3 State Labels

> Table 3 is part of section A2. Exam Scenarios, which is on the [Synthetic Humans](synthetic-humans.md#a2-exam-scenarios) page.

For each frame, we will require binary labels for each of the following states listed in table 3.

*Binary labels for every state on every frame: P1.*

*Table 3 Description of states that require labelling for each image/video (binary labels for each state).*

| State  | Description  |
| --- | --- |
| person_present  | A person is present at any time during the clip  |
| person_present_full  | A person is present for the entire clip  |
| multiple_people_present | More than 1 person is present in the clip |
| facing_detector  | The person is squarely facing the x-ray detector. Their shoulders are parallel with the detector. <br>See figure 3. |
| facing_source  | The person is squarely facing the x-ray source. Their shoulders are parallel with the source and detector. <br>See figure 3 |
| facing_right  | The person is facing toward the right (where facing toward the detector is considered facing forward).  |
| facing_left  | The person is facing toward left right (where facing toward the detector is considered facing forward). <br>See figure 3 |
| facing_other  | The person is not facing directly toward the detector, source, right or left. They are rotate at some angle relative to the detector that is not parallel or perpendicular.   <br>See figure 3 |
| turning_right  | The person is in the motion of turning to the right (where facing toward the detector is considered facing forward, and facing right is facing toward the right of the detector).  |
| turning_left  | The person is in the motion of turning left (where facing toward the detector is considered facing forward, and facing left is facing toward the left of the detector).  |
| chest_on_board  | The person’s full chest is on the detector. Their chest (upper body) is flush against the detector with no gaps. |
| shoulder_on_detector  | Ther person is perpendicular with the detector (either facing left of right), and their closest shoulder is flush against the detector. Their elbows are inside the frame of their body. And their entire shoulder and upper torso are against the detector.  |
| hands_on_handles  | The person’s hands are on the handles behind the detector. Their arms are wrapped around the detector and they are gripping the handles.  |
| hands_on_hips  | The person’s hands or wrists are on their hips, or their hands are behind their back (below their torso.)   |
| hands_on_head  | The person’s hands are on their head, either on top, on the side or behind their head.  Their hands are on their head such that their arms and elbows are inside the frame of their torso. Their arms are outside their torso/chest region. |
| arms_out  | The person’s arms are straight out from their torso, parallel to the floor. Their arms are outside the frame of their body and their hands and elbows away from their torso. Their arms are outside their torso/chest region. |
| arms_up  | The person’s arms are straight up, above their head (reaching for the ceiling) and perpendicular to the floor. Their arms are outside the frame of their body and their hands and elbows above their torso and their head. Their arms are outside their torso/chest region. |
| arms_down  | The person’s arms are down by their side. Their hands can be on their thighs, or in their pockets.  |
| fov_measurement_ready_pa <br>  | The person is in a position where an FOV measurement can accurately be taken. They are in front of the detector, facing forward (toward the detector). They are standing on the floor marker (\~0.4 to 0.6cm from the detector), standing up straight, and standing still. Their arms are down by their sides and they are looking forward. They can be in any position (depth) relative to the detector, but must have their shoulders parallel to the detector and shoulders even with each other.  <br>See slide 25. |
| fov_measurement_ready_ap<br>  | The person is in a position where an FOV measurement can accurately be taken. They are in front of the detector, facing backward (toward the source). They are standing on the floor marker (\~0.4 to 0.6cm from the detector), standing up straight, and standing still. Their arms are down by their sides and they are looking forward. They can be in any position (depth) relative to the detector but must have their shoulders parallel to the detector and shoulders even with each other.  <br>See slide 25. |
| distracted  | The person is not paying attention to the x-ray examination, looking away from the equipment (x-ray, UI, etc).   |
| centered_on_detector  | The person’s torso is in the center of the detector (when looking from source to detector). They can be facing parallel or perpendicular to the detector.  |
| left_on_detector  | The person’s torso is to the left of detector’s center (when looking from source to detector). They can be facing parallel or perpendicular to the detector.  |
| right_on_detector  | The person’s torso is to the right of detector’s center (when looking from source to detector). They can be facing parallel or perpendicular to the detector.  |
| centered_on_detector_for_spine  | The person’s spine is in the center of the detector (when looking from source to detector). They can be facing parallel or perpendicular to the detector. They are centered for a spine x-ray. |
| looking_straight  | The person is looking straight ahead. Their chin is parallel to the floor, and their eye gaze is straight ahead in the direction their torso and rest of body are facing. Their head and chin are not pointed down, right or left relative to the rest of their body.   |
| looking_up_down  | The person is looking up or down. Their chin is more than +/- 5 degrees from a neutral position of parallel to the floor. Their head and chin are pointed up and/or down.   |
| looking_left_right  | The person is looking left or right relative to the direction their shoulders and torso are facing. Their head and chin are more than +/- 5 degrees from neutral position of looking straight forward, pointed either left or right. |
| shoulders_level  | The person is standing still, and the person’s shoulders are even (both shoulders are approximately same height.) The person is not leaning to the left or right. One shoulder is not higher than the other (unless that is the person’s natural curvature).   |
| hips_level  | The person is standing still, and the person’s hips are even (both hips are approximately same height.) The person is not leaning to the left or right. One hip is not higher than the other (unless that is the person’s natural curvature).   |
| shoulders_rotated  | The person is standing still, and the person’s shoulders are rotated relative to their hips. Their hips are aligned and perpendicular to the detector if in lateral view, or hips are aligned and parallel to the detector in PA or AP view.  The person’s shoulders are rotated to angle other than 0 or 90 degrees to the detector.  |
| hips_rotated  | The person is standing still, and the person’s hips are rotated relative to their shoulders. Their hips are aligned and perpendicular to the detector if in lateral view, or hips are aligned and parallel to the detector in PA or AP view.  The person’s hips are rotated to angle other than 0 or 90 degrees to the detector.  |
| shoulders_hips_rotated | The person is standing still, and the person’s shoulders are rotated relative to their hips. Their hips are rotated more than +/- 5 degrees relative to their hips. |
| standing_up_straight  | The person is standing up straight (back is not hunched/curved, not looking up or down, not leaning to left or right, not leaning forward or back). The person is also not holding onto the detector or detector handles.  |
| standing_still  | The person is standing still. They are not moving or fidgeting significantly or looking around.   |
| ready_for_pa_chest | The person is positioned correctly for an x-ray exposure PA frontal chest x-ray.<br>• Their chest is flat against the detector, with no gaps<br>• They are facing the detector<br>• Their shoulders rolled forward and relaxed.<br>• Their hands are in acceptable position for PA frontal chest x-ray.<br>• Their shoulders and arms relaxed,<br>• They are looking straight forward<br>• Their chin is neutral position (not tilted up or down more than +/-5 degrees from neutral)<br>• They are centered on the detector<br>• They are not moving<br>• They are holding their breath |
| ready_for_llat \_chest | The person is positioned correctly for an x-ray exposure left lateral chest x-ray.<br>• Their left shoulder is flat against the detector, touching the detector.<br>• Their left side (shoulder, torso) are flush against the detector with no gaps.<br>• their arms and elbows are lifted outside of their torso (in an acceptable position for lateral chest x-ray)<br>• their arms/elbows are close together, within the frame of their body<br>• they are standing up straight (not leaning) against the detector,<br>• they are looking forward.<br>• The person is turned such that they are perpendicular to the detector (90 degrees)<br>• Torso center of mass is centered on the detector<br>• Their shoulders and hips are level with each other.<br>• Their shoulders and hips are not rotated relative to each other and are perpendicular to the detector (90 degrees +/- 5 degrees).<br>• The person is not moving<br>• They are holding their breath. |
| ready_for_rlat_chest | The person is positioned correctly for an x-ray exposure right lateral chest x-ray.<br>• Their right shoulder is flat against the detector, touching the detector.<br>• Their right side (shoulder, torso) are flush against the detector with no gaps.<br>• their arms and elbows are lifted outside of their torso (in an acceptable position for lateral chest x-ray)<br>• their arms/elbows are close together, within the frame of their body<br>• they are standing up straight (not leaning) against the detector,<br>• they are looking forward.<br>• The person is turned such that they are perpendicular to the detector (90 degrees)<br>• Torso center of mass is centered on the detector<br>• Their shoulders and hips are level with each other.<br>• Their shoulders and hips are not rotated relative to each other and are perpendicular to the detector (90 degrees +/- 5 degrees).<br>• The person is not moving<br>• They are holding their breath. |
| ready_for_ap_tspine | The person is positioned correctly for an x-ray exposure AP thoracic spine x-ray.<br>• Their back is flat against the detector with no gaps<br>• They are against the detector, not leaning on it<br>• They are facing source<br>• Their arms are down by their side<br>• Their shoulders and arms relaxed<br>• They are looking straight forward<br>• Their chin is neutral position (not tilted up or down more than +/-5 degrees from neutral)<br>• They are centered on the detector<br>• They are not moving<br>• They are holding their breath |
| ready_for\_ llat_tspine | The person is positioned correctly for an x-ray exposure left lateral thoracic spine x-ray.<br>• Their left shoulder is flat against the detector, touching the detector.<br>• Their left side (shoulder, torso) are flush against the detector with no gaps.<br>• Their arms and elbows are lifted outside of their torso (in an acceptable position for lateral t-spine x-ray)<br>• Their arms/elbows are close together, within the frame of their body.<br>• They are standing up straight (not leaning) against the detector,<br>• They are looking forward.<br>• They are turned such that they are perpendicular to the detector (90 degrees).<br>• Their spine is centered on the detector.<br>• Their shoulders and hips are level with each other.<br>• Their shoulders and hips are not rotated relative to each other and are perpendicular to the detector (90 degrees +/- 5 degrees).<br>• They are not moving.<br>• They are holding their breath. |
| ready_for_rlat_tspine | The person is positioned correctly for an x-ray exposure right lateral thoracic spine x-ray.<br>• Their right shoulder is flat against the detector, touching the detector.<br>• Their right side (shoulder, torso) are flush against the detector with no gaps.<br>• Their arms and elbows are lifted outside of their torso (in an acceptable position for lateral t-spine x-ray)<br>• Their arms/elbows are close together, within the frame of their body.<br>• They are standing up straight (not leaning) against the detector,<br>• They are looking forward.<br>• They are turned such that they are perpendicular to the detector (90 degrees).<br>• Their spine is centered on the detector.<br>• Their shoulders and hips are level with each other.<br>• Their shoulders and hips are not rotated relative to each other and are perpendicular to the detector (90 degrees +/- 5 degrees).<br>• They are not moving.<br>• They are holding their breath. |
| ready_for_ap_lspine | The person is positioned correctly for an x-ray exposure AP lumbar spine x-ray.<br>• Their back is flat against the detector with no gaps<br>• They are against the detector, not leaning on it<br>• They are facing source<br>• Their arms are down by their side<br>• Their shoulders and arms relaxed<br>• They are looking straight forward<br>• Their chin is neutral position (not tilted up or down more than +/-5 degrees from neutral)<br>• They are centered on the detector<br>• They are not moving<br>• They are holding their breath<br>• Their feet are hip width apart |
| ready_for_llat\_\_lspine | The person is positioned correctly for an x-ray exposure left lateral lumbar spine x-ray.<br>• Their left side is flat against the detector, touching the detector.<br>• Their left side (shoulder, torso, hip) are flush against the detector with no gaps.<br>• Their arms and elbows are lifted outside of their torso (in an acceptable position for lateral t-spine x-ray)<br>• Their arms/elbows are close together, within the frame of their body.<br>• They are standing up straight (not leaning) against the detector,<br>• They are looking forward.<br>• They are turned such that they are perpendicular to the detector (90 degrees).<br>• Their spine is centered on the detector.<br>• Their shoulders and hips are level with each other.<br>• Their shoulders and hips are not rotated relative to each other and are perpendicular to the detector (90 degrees +/- 5 degrees).<br>• Their feet are hip width apart.<br>• They are not moving.<br>• They are holding their breath. |
| ready_for_rlat_lspine | The person is positioned correctly for an x-ray exposure right lateral lumbar spine x-ray.<br>• Their right side is flat against the detector, touching the detector.<br>• Their right side (shoulder, torso, hip) are flush against the detector with no gaps.<br>• Their arms and elbows are lifted outside of their torso (in an acceptable position for lateral t-spine x-ray)<br>• Their arms/elbows are close together, within the frame of their body.<br>• They are standing up straight (not leaning) against the detector,<br>• They are looking forward.<br>• They are turned such that they are perpendicular to the detector (90 degrees).<br>• Their spine is centered on the detector.<br>• Their shoulders and hips are level with each other.<br>• Their shoulders and hips are not rotated relative to each other and are perpendicular to the detector (90 degrees +/- 5 degrees).<br>• Their feet are hip width apart.<br>• They are not moving.<br>• They are holding their breath. |

## Part B — What to Annotate (Per Frame)

**[P1–P4 · see section labels]**

### B1. Rendered Outputs

**[Required · P1]**

| Output | Description |
| --- | --- |
| RGB Image | Color image from each camera viewpoint |
| Depth Map | Per-pixel depth (distance from camera, metric units) |
| Segmentation Mask | Per-pixel labels (patient, detector, background, etc.) |

### B2. Patient Physical Landmarks

**[Required · High-priority landmarks: P1 · All other landmarks: P2]**  
*High-priority landmarks (P1): T7, L3, C1, C7, iliac crest, pubic symphysis, ankle, hip and shoulder, plus total height, shoulder width and hip width.*

All heights measured from the ground in centimeters and pixel coordinate annotations (x,y) when person standing up straight for FOV measurement.

| Landmark | Description |
| --- | --- |
| Total height | Top of head to ground |
| Eye height | Middle of eye height from ground |
| Ear height | Height of ear from ground |
| Chin height | Height of chin from ground |
| Shoulder height | Height of shoulder joint from ground |
| C1 | Height of C1 vertebra from ground |
| C7 | Height of C7 vertebra from ground |
| T7 height | Height of T7 vertebra from ground |
| L3 height | Height of L3 vertebra from ground |
| Belly button height | Height of umbilicus from ground |
| Iliac Crest height | Height of iliac crest from ground |
| Hip height | Height of hip joint from ground |
| Knee height | Height of knee joint from ground |
| Ankle height | Height of ankle joint from ground |
| Shoulder width | Left-to-right shoulder distance (cm) across back of body |
| Hip width | Left-to-right hip distance (cm) across front of body |
| Pubic symphysis | Height of pubic symphysis from ground |

| Landmark | Definition | Measuring requirements | Image |
| --- | --- | --- | --- |
| Shoulder | Acromion | • Identify the acromion process: This is the bony prominence at the top/lateral edge of the shoulder. | ![Shoulder landmark](images/landmark-shoulder.png) |
| Shoulder width | Straight-line distance from left to right acromion | • Identify the acromion process on left shoulder<br>• Identify the acromion process on right shoulder<br>• Measure straight distance between left and right acromion processes along the person’s back |  |
| Base of Neck (C7) | Seventh cervical vertebra (C7) | • The C7 vertebra is typically the most prominent bony protrusion at the base of the neck.<br>• Ask the person to gently flex (bend forward) and extend (look up) their neck. Observe the movement: C6 will move (disappear or glide slightly) during extension.<br>• C7 remains relatively stable and prominent.<br>• The vertebra that stays most prominent is C7. | ![Base of neck (C7) landmark](images/landmark-c7.png) |
| Hip | Greater trochanter | • Locate the greater trochanter (large bony prominence on the outer thigh)<br>• If necessary, ask the person to internally/externally rotate their leg.<br>• You will feel the trochanter move under your fingers.<br>• The hip joint lies approximately 2–3 cm medial and slightly superior to this point. | ![Hip landmark](images/landmark-hip.png) |
| Hip width | Straight-line distance from left to right greater trochanter along person’s front | • Identify the greater trochanter on left hip<br>• Identify the greater trochanter on right hip<br>• Measure straight distance between left and right greater trochanter along the person’s front |  |
| Total Height | vertical height from floor to the top of the head, with shoes on | • The person should stand upright against a flat vertical surface (e.g., wall or stadiometer).<br>• Feet should be: Flat on the ground, together or slightly apart, and heels touching the wall<br>• The person should look straight ahead, not up or down.<br>• Place a flat object (e.g., ruler or headpiece) firmly on top of the head, making a right angle (90°) with the wall. Ensure it compresses the hair slightly and contacts the skull. | ![Total height measurement](images/landmark-total-height.png) |
| Ear Height | External auditory meatus (the opening of the ear canal) | • External Auditory Meatus (EAM): The opening of the ear canal<br>• Located just anterior to the tragus (small cartilaginous flap in front of the ear canal)<br>• The EAM is often used as a proxy for skull base alignment. | ![Ear height landmark](images/landmark-ear.png) |
| Belly Button | Umbilicus (navel) | • Identify the center of the belly button (central depression or scar on the abdomen) on the anterior midline. | ![Belly button landmark](images/landmark-belly-button.png) |
| Iliac Crest | Iliac Crest highest point | • The superior-most palpable ridge of the pelvis. Top of the hip bone and easily felt just below the waistline.<br>• Stand beside the patient. Place both hands on the lateral sides of the abdomen/hips.<br>• Slide your hands downward from the waist until you feel a firm bony ridge.<br>• This ridge is the iliac crest on each side. | ![Iliac crest landmark](images/landmark-iliac-crest.png) |
| Knee | Patella center | • Located approximately between the medial and lateral femoral epicondyles<br>• Palpate the medial and lateral sides of the knee joint<br>• Find the midpoint between the medial and lateral epicondyles | ![Knee landmark](images/landmark-knee.png) |
| Ankle | Ankle joint center | • Identify: Lateral malleolus (outer ankle bone, slightly lower and more posterior)<br>• Medial malleolus (inner ankle bone, slightly higher)<br>• Identify the midpoint between the medial and lateral malleoli |  |
| Pubic symphysis | Pubic symphysis | • Midline joint located at the front of the pelvis | ![Pubic symphysis landmark](images/landmark-pubic-symphysis.png) |

### B3. Full Skeleton Landmarks (3D)

**[Required · P2]**

3D joint positions (x, y, z) in world coordinates, metric units (mm) from the ground.

| Landmark | Description |
| --- | --- |
| Spine | Cervical (C1–C7), Thoracic (T1–T12), Lumbar (L1–L5), Sacrum |
| Pelvis | Left/right ilium, left/right hip joint centers |
| Hips | Left/right hip joint positions |

### B4. COCO Pose Keypoints (17 Points)

**[Required · P1]**

| Keypoint Name |
| --- |
| nose |
| left_eye |
| right_eye |
| left_ear |
| right_ear |
| left_shoulder |
| right_shoulder |
| left_elbow |
| right_elbow |
| left_wrist |
| right_wrist |
| left_hip |
| right_hip |
| left_knee |
| right_knee |
| left_ankle |
| right_ankle |
| Neck |

### B5. Scene Metadata

**[Required · P1]**

| Field | Description |
| --- | --- |
| Patient height | Absolute height, ground to top of head (cm) |
| Detector height | Detector center height from ground (cm) |
| SID | Source-to-Image Distance (cm) |
| Patient-to-detector distance | Distance from detector surface (cm) |
| Exam type | Chest / T-Spine / L-Spine |
| Image view | PA / AP / LLAT / RLAT |
| Pose label | Current pose from Section A2 |
| Camera ID | front / left / right / top |
| Frame number | Sequential index within video |

### B6. Action/position Annotations

**[Required · P1]**

For each frame, we will require binary labels for each of the states/descriptions listed in table 3. For each of the anatomies and views, we will also require an equal distribution of acceptable poses (see Table 1 for descriptions, and ‘Positioning Requirements Example’ section in PowerPoint deck for visuals).

For a given frame, if all requirements listed in the ‘description’ column of Table 3 are satisfied, the frame should be labeled as 1 or positive for that state. Otherwise, if not all requirements are stratified, the label should be 0 or negative for that state. We will require samples with both positive and negative states.

### B7. FOV Ground Truth

**[Required · Chest: P1 · Spine: P2]**

For each subject, we will require the ideal detector height and FOV parameters below for every anatomy × view: Chest PA, Chest LLAT, Chest RLAT, T-Spine AP, T-Spine LLAT/RLAT, L-Spine AP and L-Spine LLAT/RLAT. Values are static per subject, computed with the subject in the neutral standing pose used for FOV measurement (as in B2), and taken exactly from the rendering engine.

| Parameter | Description |
| --- | --- |
| Ideal detector height | Ideal detector center height from ground (cm), per Table 1: T7 / center of chest for chest and T-spine; L3 (≈2.5 cm above the iliac crest) for L-spine |
| FOV center height | Height of the center of the ideal x-ray field of view from ground (cm) |
| FOV width | Horizontal size of the ideal x-ray field of view at the detector (cm) |
| FOV height | Vertical size of the ideal x-ray field of view at the detector (cm) |

The rule used to derive each FOV from the subject’s anatomy is documented for each anatomy × view, so the values can be reproduced and checked against the B2 landmarks.

> §2.5 comes from Appendix A: Delivery Specifications. The rest of §2 is on the [Synthetic Data](synthetic-data.md#2-dataset-definition) page.

## 2.5 Required Annotations (per Synthetic Data Requirements Part B)

**[Required · rows follow their Part B section]**  
*Rendered outputs incl. segmentation (B1), COCO keypoints (B4), high-priority landmarks (B2), scene metadata (B5), state labels (B6) and chest FOV ground truth (B7): P1. Remaining landmarks (B2), 3D skeleton (B3) and spine FOV ground truth (B7): P2.*

| Annotation | Requirement |
| --- | --- |
| **Rendered outputs (B1)** | RGB image (BRG8) and per-pixel metric depth map (Z16, mm, with simulated D455 noise) for every frame, every camera; segmentation masks with 5 classes: patient, source, detector panel, detector handles, floor marker. |
| **Physical landmarks (B2)** | All landmark heights/widths in cm from ground per the B2 list: total, eye, ear, chin, shoulder, C1/C7, T7, L3, belly button, iliac crest, hip, knee, ankle, pubic symphysis; shoulder & hip width — plus (x, y) pixel coordinates in each view. HIGH-PRIORITY landmarks (should be exact; drive detector height and FOV): T7, L3, C1, C7, iliac crest, pubic symphysis, ankle, hip, shoulder. FOV ground truth (center height + width × height in cm) is mandatory per anatomy × view. |
| **3D skeleton (B3)** | 3D joint positions (x, y, z) in world coordinates, mm; spine, pelvis, hips — full vertebral chain is not required (Best-effort items), but should include the high-priority vertebrae above (C1, C7, T7, L3). |
| **COCO keypoints (B4)** | 17 COCO keypoints + neck, per frame, per camera. |
| **Scene metadata (B5)** | Patient height, detector height, SID, patient-to-detector distance, exam type, image view, pose label, camera ID, frame number — updated EVERY frame (unlike static B2 measurements). |
| **State labels (B6 / Table 3)** | Binary label per frame for every Table 3 state (person_present … ready_for_llat_lspine). Both positive and negative samples required, including combinations of error states. |
