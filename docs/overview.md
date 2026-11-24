# Synthetic Data Requirements

**Overview** · [Synthetic Humans](synthetic-humans.md) · [Synthetic Room](synthetic-room.md) · [Synthetic Data](synthetic-data.md) · [Annotations](annotations.md) · [Room Pipeline](technical/room/README.md)

## Overview

This documentation specifies the synthetic data needed to train the AI models of an Autonomous X-ray system: Auto Position/Auto FOV, Pose Verification, and Patient Tracking. The data consists of videos of digital humans moving through an exam room and positioning for chest, thoracic spine, and lumbar spine X-rays, covering both correct "happy path" behavior and clinically defined error states. Subjects vary in body type, height, weight, age, sex, skin tone, and clothing, and scenes vary in lighting and room background. Each session is recorded by a front camera, a top camera, and one side camera, producing RGB and depth output that is format-compatible with Intel RealSense D455 recordings. One dataset represents one unique synthetic subject (SD.2.0001 to SD.2.0150) and includes ground truth such as segmentation masks, anatomical landmarks, pose keypoints, per-frame state labels, and ideal detector height and FOV.

<!-- section-map-start -->
## Section Map

| Source section | Page |
| --- | --- |
| [PART A — What to Generate](overview.md#part-a--what-to-generate) | Overview |
| [A1. Format](synthetic-data.md#a1-format) | Synthetic Data |
| [A2. Exam Scenarios](synthetic-humans.md#a2-exam-scenarios) | Synthetic Humans |
| [Table 3 Description of states that require labelling](annotations.md#table-3-state-labels) | Annotations |
| [A3. Camera Setup](synthetic-room.md#a3-camera-setup) | Synthetic Room |
| [A4. Synthetic Humans](synthetic-humans.md#a4-synthetic-humans) | Synthetic Humans |
| [A5. Clothing](synthetic-humans.md#a5-clothing) | Synthetic Humans |
| [A6. Lighting](synthetic-room.md#a6-lighting) | Synthetic Room |
| [A7. Room & Background](synthetic-room.md#a7-room--background) | Synthetic Room |
| [Part B — What to Annotate (Per Frame)](annotations.md#part-b--what-to-annotate-per-frame) | Annotations |
| [B1. Rendered Outputs](annotations.md#b1-rendered-outputs) | Annotations |
| [B2. Patient Physical Landmarks](annotations.md#b2-patient-physical-landmarks) | Annotations |
| [B3. Full Skeleton Landmarks (3D)](annotations.md#b3-full-skeleton-landmarks-3d) | Annotations |
| [B4. COCO Pose Keypoints (17 Points)](annotations.md#b4-coco-pose-keypoints-17-points) | Annotations |
| [B5. Scene Metadata](annotations.md#b5-scene-metadata) | Annotations |
| [B6. Action/position Annotations](annotations.md#b6-actionposition-annotations) | Annotations |
| [B7. FOV Ground Truth](annotations.md#b7-fov-ground-truth) | Annotations |
| [2. Dataset Definition](synthetic-data.md#2-dataset-definition) | Synthetic Data |
| [2.1 Definition](synthetic-data.md#21-definition) | Synthetic Data |
| [2.2 Fixed vs. Randomized Elements](synthetic-data.md#22-fixed-vs-randomized-elements) | Synthetic Data |
| [2.3 Required Contents of One Dataset](synthetic-data.md#23-required-contents-of-one-dataset) | Synthetic Data |
| [2.4 Traceability Matrix: Parts/Sessions ↔ SDG Requirement Priorities, Poses, and States](synthetic-data.md#24-traceability-matrix-partssessions--sdg-requirement-priorities-poses-and-states) | Synthetic Data |
| [2.5 Required Annotations (per Synthetic Data Requirements Part B)](annotations.md#25-required-annotations-per-synthetic-data-requirements-part-b) | Annotations |
<!-- section-map-end -->

## PART A — What to Generate

### Background information

Use of the data:

- Synthetic data will be used to train several different AI models for the Autonomous X-ray system including:
    - **Auto Position/Auto FOV**: AI model to predict patient-specific position of the source and detector for CHEST, T-SPINE, L-SPINE x-rays, and the patient-specific collimation size. This requires predicting patient-specific anatomical landmarks and body measurements.
    - **Pose Verification**: AI model to determine if a patient is the appropriate pose to take an x-ray image (are they exposure-ready?) and what errors are in the pose/positioning. This requires comparing the patient’s current position relative to the ideal state within strict clinical requirements.
    - **Patient Tracking** (orientation and posture): AI models to assess the patient’s orientation relative to the x-ray equipment and room, and to assess their posture for measurements and x-ray images. This requires assessing the patient’s orientation relative to the x-ray source, detector and floor marker.
- To develop these models, following data is needed: 
    - Annotated videos (or series of images) of patients moving through the exam room and completing the required steps, positions and poses for each image view in the exam.
    - Patient-level and image-level annotation of key anatomical landmarks that will be used to determine x-ray equipment parameters (position/height of detector and size of x-ray field of view, or FOV).
- Need ‘happy path’ videos, in which the patient moves through the steps without positioning or movement error, as well as videos that include ‘error states’ in which patient’s pose/positioning has errors.
    - For example, the patient doesn’t move to the correct positions, the patient is fidgeting, the patient doesn’t complete all requirements for a given x-ray image.
- The videos should include patient’s getting the x-rays for the anatomies/views:

| Anatomy | Frontal View | Side View |
| --- | --- | --- |
| CHEST | PA (posterior-anterior) | Lateral (left and right) |
| THORACIC SPINE | AP (anterior-posterior) | Lateral (left and right) |
| LUMBAR SPINE | AP (anterior-posterior) | Lateral (left and right) |

- AL models will be trained using images/videos from 3 different camera views:
    - **Front camera**: mounted on the side of the x-ray source
    - **Top camera**:  mounted on the x-ray wall stand, to give a bird’s eye view of the detector and patient
    - **Side camera**: either to the right or left of the detector, with the detector and patient centered in the field of view
- The side camera can either be on the right side or left side of the detector
    - For the product that these AI models will be used in, the room configuration could require the side camera to be on either side
    - We will require data that uses 3 camera views, either:
    - Front + Top + Left Side or
    - Front + Top + Right side
        For our real-world data collection, we will collect all 4 views for each participant. But the model input will only be 3 camera views.
