# Synthetic Humans

[Overview](overview.md) · **Synthetic Humans** · [Synthetic Room](synthetic-room.md) · [Synthetic Data](synthetic-data.md) · [Annotations](annotations.md) · [Room Pipeline](technical/room/README.md)

## A2. Exam Scenarios

*Table 1 Description of Required Anatomies and Views*

| Anatomy | SID (source to detector distance) | Front Camera distance to detector housing surface | Acceptable patient positions to support — FRONT view | Acceptable patient positions to support — SIDE view | Detector Position (i.e., front camera position) | Patient Centering on detector | Priority |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Chest | 180cm | \~150cm | PA – arms around detector<br>PA – hands on hips | Hands on head<br>Arms out<br>Hands on bar<br>Elbows bent, arms in L-shape | T7<br>Center of Chest | Torso center of mass centered on detector | High |
| Thoracic Spine (T-Spine) | 100cm | \~70cm | AP – arms by their side | Hands on head | T7<br>Center of Chest | Spine centered on detector (slightly forward; torso center of mass forward on detector) | Medium |
| Lumbar Spine<br>(L-Spine) | 100cm | \~70cm | AP – arms by their side | Hands on shoulders | L3, 2.5cm above Iliac Chest<br>Centered on hips/belly button | Spine centered on detector (slightly forward; torso center of mass forward on detector) | Medium |

![Figure 1: Naming convention and reference for images and annotations for exam room](images/figure-01-exam-room-naming.png)

*Figure 1 Naming convention and reference for images and annotations for exam room*

![Figure 2: Naming convention and reference for images and annotations for detector positioning](images/figure-02-detector-positioning-naming.png)

*Figure 2 Figure 1 Naming convention and reference for images and annotations for detector positioning*

![Figure 3: Patient orientation and clinical tolerance for each view](images/figure-03-patient-orientation-tolerance.png)

*Figure 3 Patient orientation and clinical tolerance for each view*

*Table 2 Clinical requirements for each x-ray image for patient pose/position.*

| Anatomy | View | Requirements | Common Error states |
| --- | --- | --- | --- |
| CHEST | PA | • Patient’s chest fully against the detector<br>• No gap between chest region and detector<br>• Torso center of mass centered on detector<br>• Arms wrapped around detector or on hips (target anatomy field is clear)<br>• Shoulders rolled forward<br>• Shoulders and hips level<br>• Shoulders and hips unrotated (parallel and flush against the detector)<br>• Looking straight forward and neck/head neutral<br>• Standing still<br>• Breath hold on inhalation | • Gap between chest and detector<br>• Torso not centered on detector<br>• Arms within target anatomy (chest)<br>• Arms down by side<br>• Shoulders raised<br>• Shoulders not rolled forward<br>• Shoulders or hips not level<br>• Not looking straight forward (looking up/down and/or left/right)<br>• Moving<br>• Not holding breath |
| CHEST | Lateral | • Shoulder, hip, and side of the chest are touching detector<br>• Standing up straight with side flush with detector<br>• Torso center of mass centered on detector<br>• Arms raised above the head or crossed in front to clear the target anatomy field<br>• Shoulders and hips level<br>• Shoulders and hips unrotated (perpendicular with detector)<br>• Looking straight forward and neck/head neutral<br>• Standing still<br>• Breath hold on inhalation | • Gap between shoulder, hip or side of chest and detector<br>• Patient leaning toward detector (not standing up straight)<br>• Elbows/arms outside of frame of body<br>• Torso not centered on detector<br>• Arms within the target anatomy field (chest)<br>• Shoulder or hips are not level<br>• Shoulder or hips are rotated (and not perpendicular to the detector)<br>• Not looking straight forward (looking up/down and/or left/right)<br>• Moving<br>• Not holding breath |
| T-SPINE | AP | • Patient’s back firmly against detector<br>• No gap at upper thoracic region<br>• Torso/spine centered on detector (slightly forward; torso center of mass forward on detector)<br>• Arm resting at the sides (target anatomy field is clear)<br>• Shoulder relaxed and kept neutral<br>• Shoulders and hips level<br>• Shoulders and hips unrotated (parallel and flush against the detector)<br>• Looking straight forward and neck/head neutral<br>• Standing still<br>• Breath hold on inhalation | • Gap between patient’s back and detector<br>• Torso/spine not centered on detector<br>• Arms within target anatomy field (chest and spine)<br>• Shoulders raised (not relaxed)<br>• Shoulders or hips unlevel<br>• Shoulders or hips rotated (both not parallel to detector)<br>• Not looking straight forward (looking up/down and/or left/right)<br>• Moving<br>• Not holding breath |
| T-SPINE | Lateral | • Patient’s lateral thorax firmly against detector<br>• No gap at waist<br>• Arms raised above the head or crossed in front to clear the target anatomy fields.<br>• Spine centered on detector (slightly forward; torso center of mass forward on detector)<br>• Shoulders and hips level<br>• Shoulders and hips unrotated (parallel and flush against the detector)<br>• Looking straight forward and neck/head neutral<br>• Standing still<br>• Breath hold on inhalation | • Gap between shoulder, hip or side of chest and detector<br>• Patient leaning toward detector (not standing up straight)<br>• Spine not centered on detector<br>• Elbows/arms outside of frame of body<br>• Arms within the target anatomy field (chest and spine)<br>• Shoulder or hips are not level<br>• Shoulder or hips are rotated (and not perpendicular to the detector)<br>• Not looking straight forward (looking up/down and/or left/right)<br>• Moving<br>• Not holding breath |
| L-SPINE | AP | • Patient’s lumbar region firmly against detector<br>• No gap at lower back<br>• Arms relaxed at sides and slightly abducted (target anatomy field is clear)<br>• Torso/spine centered on detector (slightly forward; torso center of mass forward on detector)<br>• Shoulder relaxed and kept neutral<br>• Shoulders and hips level<br>• Shoulders and hips unrotated (parallel and flush against the detector)<br>• Looking straight forward and neck/head neutral<br>• Standing still<br>• Breath hold on inhalation | • Gap between patient’s back and detector<br>• Patient’s torso not centered on detector<br>• Arms within target anatomy field (chest and spine)<br>• Arms against patient’s side (not abducted from side)<br>• Shoulders raised<br>• Shoulders or hips unlevel<br>• Shoulders or hips rotated (both not parallel to detector)<br>• Not looking straight forward (looking up/down and/or left/right)<br>• Moving<br>• Not holding breath |
| L-SPINE | Lateral | • Patient’s lateral pelvis and shoulders firmly against detector<br>• Arms raised above the head or crossed in front to clear the target anatomy fields.<br>• Spine centered on detector (slightly forward; torso center of mass forward on detector)<br>• Shoulders and hips level<br>• Shoulders and hips unrotated (parallel and flush against the detector)<br>• Looking straight forward and neck/head neutral<br>• Standing still<br>• Breath hold on inhalation | • Gap between shoulder, hip or side of chest and detector<br>• Patient leaning toward detector (not standing up straight)<br>• Elbows/arms outside of frame of body<br>• Tors center of mass not centered on detector<br>• Arms within the target anatomy field (abdomen)<br>• Shoulder or hips are not level<br>• Shoulder or hips are rotated (and not perpendicular to the detector)<br>• Not looking straight forward (looking up/down and/or left/right)<br>• Moving<br>• Not holding breath |

> Table 3, the per-frame state labels that belong to this section, is on the [Annotations](annotations.md#table-3-state-labels) page.

### Measurement

| Name | Label | Description |
| --- | --- | --- |
| FovMeasurementReady | fov_measurement_ready | Neutral upright stance: arms down, facing detector, shoulders parallel and level. Does NOT need to touch detector. |

## A4. Synthetic Humans

| Property | Requirement |
| --- | --- |
| Body types | Varying height, weight, BMI, proportions<br>Shape: Equal distribution of 7 somatotypes (see table below)<br>Height: normal distribution around average US height:<br>• M: 175.7cm<br>• F: 162.1cm<br>Weight: normal distribution around average US weight:<br>• M: 199.0lb<br>• F: 171.8lb |
| Age | Adult range (relevant to radiology patients)<br>• [18 - 21], [22-49], [50-69], [\>= 70]<br>• All patients should be fully mobile and stand fully erect |
| Sex | Equal distribution of<br>• male<br>• female |
| Ethnicity / Skin tone | Representation of the following races:<br>• White<br>• American Indian or Alaska Native<br>• Asian<br>• Black or African American<br>• Native Hawaiian or Other Pacific Islander<br>• Other<br>• Unknown<br>Representation of the following ethnicities:<br>• Hispanic or Latino<br>• Not Hispanic or Latino<br>Equal representation of skin tone representation across the using 10-point Monk Skin Tone (MST) Scale:<br>• MST 1–4: Light skin tones<br>• MST 5–7: Medium skin tones<br>• MST 8–10: Dark skin tones |

### Body Types:

For body types or shapes, the data should have an equal distribution of each of the following 7 somatotype classifications:

|  | Classification | Description of Physical Traits | Example |
| --- | --- | --- | --- |
| Primary Somatotypes | **Ectomorph** | Slim, narrow shoulders and hips, long limbs, low body fat, and less muscle mass | ![Ectomorph example](images/somatotype-ectomorph.png) |
| Primary Somatotypes | **Mesomorph** | Muscular, broad shoulders, narrow waist, naturally athletic build. | ![Mesomorph example](images/somatotype-mesomorph.png) |
| Primary Somatotypes | **Endomorph** | Rounder body, wider bone structure, higher fat storage, shorter limbs. | ![Endomorph example](images/somatotype-endomorph.png) |
| Mixed Somatotypes | **Endomesomorph** | Combination of endomorph and mesomorph traits; muscular but with higher fat storage. |  |
| Mixed Somatotypes | **Mesomorph-Ectomorph** | Muscular and athletic with leaner features, less fat accumulation. |  |
| Mixed Somatotypes | **Ectomesomorph** | Lean and muscular, with difficulty gaining fat but good muscle definition. |  |
| Mixed Somatotypes | **Endomesoectomorph** |  Rare combination showing characteristics of all three types, with moderate muscle, fat, and leanness. |  |

### Height and Weight distribution

For height and weight distribution, the data should have a normal distribution around the following average heights:

|  | Average Height | Average Weight |
| --- | --- | --- |
| Male | 175.7cm | 199.0 lb |
| Female | 162.1cm | 171.8lb |

Heights and weights should fall in the following range:

|  | Height | Weight |
| --- | --- | --- |
| Minimum | 145 cm | 118lb |
| Maximum | 189cm | 312 lb |

https://www.cdc.gov/nchs/fastats/body-measurements.htm

### Age Range

    - a. Adults (\>18 years old)
    - b. Include fully mobile patients that can stand fully erect

## A5. Clothing

| Property |
| --- |
| Non-baggy, single-layer clothing |
| Hospital gowns |

| Body Region | Types of Clothing to Include |
| --- | --- |
| Upper Body | Shirts – should not include any metallic items, buttons or bold designs or patterns<br>• Short sleeve<br>• Long sleeve<br>• Sleeveless<br>• Collar, no collar<br>• Tucked, untucked |
| Lower Body | Pants<br>• Long pants<br>• Shorts<br>• Zipper (jeans, etc), no zipper (athletic wear)<br>• Belt, no belt<br>Skirts<br>• Above knee<br>• Below knee |
| Full | Dress<br>Hospital gown |
| Shoes | No shoes<br>• Barefoot<br>• Socks<br>Athletic/sneakers<br>• Running/athletic shoes<br>Casual closed shoes<br>• Flats<br>• Boots<br>• Dress shoes, loafers<br>Sandals/Open footwear<br>Heels |
| Accessories – any objects that are not in the field of view are ok (will not affect x-ray) | Glasses<br>Hat<br>Watch<br>Bracelet<br>Belt<br>Headbands<br>Rings |
