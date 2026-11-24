# Synthetic Room

[Overview](overview.md) · [Synthetic Humans](synthetic-humans.md) · **Synthetic Room** · [Synthetic Data](synthetic-data.md) · [Annotations](annotations.md) · [Room Pipeline](technical/room/README.md)

## A3. Camera Setup

**Important details to note about front camera:**

- The height is variable
    - It’s attached to the source
    - The source moves in synchronization with the detector
    - When the source/detector move (e.g., for positioning the height of detector or changing the SID, the front camera moves with it).
- Distance to detector is variable
    - For CHEST exams, the distance from source to detector is 180cm.
        - The detector and source are inside the housing. Distance from camera to detector housing surface is \~150cm.
    - For SPINE exams, the source to detector distance is 100cm.
        The source will automatically move to the correct SID during an exam (i.e., front camera will move closer to the detector)

| Camera | Orientation | Position | Height |
| --- | --- | --- | --- |
| Front | Vertical | On the right side of the source<br>Rotated \~6° around Y axis (see figure 6 for position specifics.) | Variable; moves with source/detector |
| Left Side | Vertical | Left/right: Left of detector; at least 1.4m from center of detector (in direction from detector to source)<br>Height: 1m<br>Front/back: \~0.4m from detector (toward source) | \~1m from ground |
| Right Side | Vertical | Left/right: Right of detector; at least 1.4m from center of detector (in direction from detector to source)<br>Height: 1m<br>Front/back: \~0.4m from detector (toward source) | \~1m from ground |
| Top | Horizontal (down) | Height: Mounted above, on top of wall stand<br>Left/right: centered over the detector<br>Front/back: \~0.2m from detector panel (in direction from detector to source) | Height: mounted on column of the wall stand |

![Figure 4: Camera positioning relative to x-ray equipment in exam room (overhead view)](images/figure-04-camera-positioning-overhead.png)

*Figure 4 Camera positioning relative to x-ray equipment in exam room (overhead view)*

![Figure 5: Position of top camera relative to detector and wall stand (top view)](images/figure-05-top-camera-position.png)

*Figure 5 Position of top camera relative to detector and wall stand (top view)*

![Figure 6: Position of front camera on source (tube stand)](images/figure-06-front-camera-position.png)

*Figure 6 Position of front camera on source (tube stand)*

## A6. Lighting

The following lighting properties should be prioritized:

- Illuminance /Lux
- Temperature
- Lighting type
- Contrast

These factors will affect skin-tone interaction and sensor capabilities (equipment visibility and noise in RGB and Depth images).

| Element | Description |
| --- | --- |
| Standard room lighting | Illuminance:<br>• Between 100 – 1000 lux<br>• average \~500lux<br>Temperature: Equal distribution of following 3 ranges:<br>1. Warm (2700-3500K)<br>2. Neutral (3500 – 4500K)<br>3. Cool (4500 – 6500K)<br>Light sources:<br>• Ceiling panel<br>Glare:<br>• Mild glare off equipment surfaces |
| Varying ambient intensity and direction | Lighting type: Equal distribution between:<br>1. Diffuse overhead lighting (fluorescent/LED panels)<br>2. Directional/focused light<br>Contrast/shadow level: Equal distribution between<br>1. Low contrast (soft, diffuse, minimal shadows)<br>2. Medium contrast (moderate shadowing)<br>3. High contrast (strong shadows, directional lighting) |

## A7. Room & Background

| Element | Description |
| --- | --- |
| Wall-mounted detector (wall bucky) | Flat panel detector mounted on a vertical wall stand with adjustable height |
| Detector housing / handles | Side handles on the detector housing that patients can grip |
| X-ray tube / source | Floor-mounted X-ray tube on a rail |
| Floor marker | Positioning mark on the floor indicating where the patient should stand |
| Room walls and floor | Typical clinical room — light-colored walls, tiled or vinyl floor |

### Variations across scenes:

| Variation | Description |
| --- | --- |
| Wall color and material | e.g: white, beige, gray, tiled |
| Floor material | e.g: vinyl, tile, concrete |
| Clutter and incidental objects | chairs, lead aprons, screens, cable runs |
| Presence/absence of elements | table or stretcher in the room |

The following are sample room layouts for the Autonomous system, with minimum room sizes for PACE ET installations. Note that the side camera must be at least 1.4m from the detector center.

![Sample room layout 1](images/room-layout-1.png)
