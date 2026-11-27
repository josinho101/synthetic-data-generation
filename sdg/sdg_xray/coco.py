"""COCO-17 person keypoints + neck of the captured frames (pxr + PIL only; numpy not needed).

Keypoints (configs/annotations.yaml -> coco.keypoints, COCO order + neck) are annotation points like the anatomy
landmarks (annotations.Rig: bone / skin / mesh_centre), plus `midpoint` (neck = midpoint of the two shoulder joint
centres, COCO-18 / OpenPose convention). COCO marks joint centres, not the clinical surface points:
  nose = nose tip (skin), eyes = eyeball centres, ears = ear canal openings (skin),
  shoulder / elbow / wrist / hip / knee / ankle = Z-Anatomy joint centres (origin of the distal bone).

Per frame and camera: pixel x, y and the COCO visibility flag v (0 = outside the image, 1 = labelled but occluded,
2 = visible). v comes from the depth image: a keypoint is occluded when the surface seen at its pixel is more than
the keypoint's `depth_tolerance_m` in front of it (joint centres lie under the skin, so their tolerance is larger).
"""

from . import annotations
from .config import ConfigError

KEYPOINTS = ("nose", "left_eye", "right_eye", "left_ear", "right_ear", "left_shoulder", "right_shoulder",
             "left_elbow", "right_elbow", "left_wrist", "right_wrist", "left_hip", "right_hip", "left_knee",
             "right_knee", "left_ankle", "right_ankle", "neck")
# COCO person skeleton (1-based keypoint ids) + neck to nose and both shoulders
SKELETON = ((16, 14), (14, 12), (17, 15), (15, 13), (12, 13), (6, 12), (7, 13), (6, 7), (6, 8), (7, 9), (8, 10),
            (9, 11), (2, 3), (1, 2), (1, 3), (2, 4), (3, 5), (4, 6), (5, 7), (18, 1), (18, 6), (18, 7))
# YOLO-pose style colours (same palette and grouping as Ultralytics' pose plots: head green, arms orange,
# legs blue, torso magenta); drawn by our own code, Ultralytics (AGPL-3.0) is not used
_PALETTE = ((255, 128, 0), (255, 153, 51), (255, 178, 102), (230, 230, 0), (255, 153, 255), (153, 204, 255),
            (255, 102, 255), (255, 51, 255), (102, 178, 255), (51, 153, 255), (255, 153, 153), (255, 102, 102),
            (255, 51, 51), (153, 255, 153), (102, 255, 102), (51, 255, 51), (0, 255, 0), (0, 0, 255), (255, 0, 0),
            (255, 255, 255))
KPT_COLOR = tuple(_PALETTE[i] for i in (16, 16, 16, 16, 16, 0, 0, 0, 0, 0, 0, 9, 9, 9, 9, 9, 9, 7))
LIMB_COLOR = tuple(_PALETTE[i] for i in (9, 9, 9, 9, 7, 7, 7, 0, 0, 0, 0, 0, 16, 16, 16, 16, 16, 16, 16, 7, 7, 7))
SOURCES = annotations.SOURCES + ("midpoint",)


# ----------------------------------------------------------------------------------------------------------- config
def validate_coco(coco: dict) -> list:
    errors = []
    if not coco:
        return errors
    known = {"enabled", "image", "category", "keypoints", "keypoints_by_rig", "depth_tolerance_m", "bbox"}
    errors += [f"annotations.coco.{k}: unknown key" for k in coco if k not in known]
    sets = [("keypoints", coco.get("keypoints") or {})] + [
        (f"keypoints_by_rig.{rig}", kp or {}) for rig, kp in (coco.get("keypoints_by_rig") or {}).items()]
    for label, kps in sets:
        errors += _validate_keypoints(label, kps)
    tol = coco.get("depth_tolerance_m") or {}
    errors += [f"annotations.coco.depth_tolerance_m.{k}: unknown keypoint" for k in tol if k not in KEYPOINTS]
    errors += [f"annotations.coco.depth_tolerance_m.{k} must be a number >= 0" for k, v in tol.items()
               if not isinstance(v, (int, float)) or v < 0]
    if coco.get("bbox", "replicator") not in ("replicator", "keypoints"):
        errors.append("annotations.coco.bbox must be replicator or keypoints")
    return errors


def _validate_keypoints(label: str, kps: dict) -> list:
    errors = []
    if list(kps) != list(KEYPOINTS):
        errors.append(f"annotations.coco.{label} must list exactly, in this order: {', '.join(KEYPOINTS)}")
    for name, spec in kps.items():
        where = f"annotations.coco.{label}.{name}"
        source = (spec or {}).get("source", "bone")
        if source not in SOURCES:
            errors.append(f"{where}.source: {source!r} (allowed {', '.join(SOURCES)})")
        elif source == "midpoint" and (len(spec.get("of") or []) != 2 or any(k not in kps for k in spec["of"])):
            errors.append(f"{where}: source midpoint needs `of: [keypoint, keypoint]`")
        elif source == "bone" and not (spec.get("point") and spec.get("joint")):
            errors.append(f"{where}: source bone needs point and joint")
        elif source == "skin" and not spec.get("point"):
            errors.append(f"{where}: source skin needs point")
        elif source == "mesh_centre" and not spec.get("mesh"):
            errors.append(f"{where}: source mesh_centre needs mesh")
        elif source == "joint" and not spec.get("joint"):
            errors.append(f"{where}: source joint needs joint")
    return errors


def enabled(ann: dict) -> bool:
    return bool((ann.get("coco") or {}).get("enabled", False))


# ----------------------------------------------------------------------------------------------------------- points
def build_points(usd_path, meta: dict, ann: dict) -> list:
    """The 18 keypoints of one human as annotation points (group "coco", name = keypoint name), in KEYPOINTS order."""
    from .rig import rig_id
    rig = annotations.Rig(usd_path, meta, ann)
    coco_cfg = ann.get("coco") or {}
    specs = (coco_cfg.get("keypoints_by_rig") or {}).get(rig_id(meta)) or coco_cfg["keypoints"]
    done = {}
    for name in KEYPOINTS:
        spec = specs[name] or {}
        if spec.get("source") != "midpoint":
            done[name] = rig.point("coco", name, name, spec)
    for name in KEYPOINTS:
        spec = specs[name] or {}
        if spec.get("source") == "midpoint":
            a, b = (done.get(k) for k in spec["of"])
            if a is None or b is None:
                raise ConfigError(f"annotations.coco.keypoints.{name}: midpoint of a midpoint is not supported")
            influences = [dict(i, weight=i["weight"] * 0.5) for i in a["influences"] + b["influences"]]
            done[name] = {"group": "coco", "name": name, "label": name, "influences": influences}
    return [done[name] for name in KEYPOINTS]


# ----------------------------------------------------------------------------------------------------------- frames
def camera_points(positions, view, proj, width: int, height: int) -> list:
    """[(x px, y px, depth m)] of world points: depth = distance to the image plane (as the depth annotator),
    None for points behind the camera."""
    from pxr import Gf
    view, proj = Gf.Matrix4d(view), Gf.Matrix4d(proj)
    out = []
    for p in positions:
        cam = Gf.Vec4d(p[0], p[1], p[2], 1.0) * view
        clip = cam * proj
        if cam[2] >= 0 or abs(clip[3]) < 1e-12:
            out.append(None)
            continue
        out.append(((clip[0] / clip[3] + 1.0) * 0.5 * width, (1.0 - clip[1] / clip[3]) * 0.5 * height, -cam[2]))
    return out


def _depth_at(depth, x: float, y: float):
    """Nearest valid depth in the 3x3 pixels around (x, y); None without a hit (sky, no geometry)."""
    rows, cols = len(depth), len(depth[0])
    xi, yi = int(x), int(y)
    best = None
    for yy in range(max(0, yi - 1), min(rows, yi + 2)):
        for xx in range(max(0, xi - 1), min(cols, xi + 2)):
            d = float(depth[yy][xx])
            if d > 0.0 and d == d and d != float("inf") and (best is None or d < best):
                best = d
    return best


def keypoints(rgb_pts, size, depth_pts=None, depth=None, tolerance=None) -> list:
    """[[x, y, v]] in KEYPOINTS order. rgb_pts / depth_pts: camera_points() in the RGB / depth camera; depth: the
    depth image (rows of metres) of the depth camera, None = no visibility test (every keypoint in the image v=2)."""
    w, h = size
    tolerance = tolerance or {}
    out = []
    for k, name in enumerate(KEYPOINTS):
        p = rgb_pts[k]
        if p is None or not (0.0 <= p[0] < w and 0.0 <= p[1] < h):
            out.append([0.0, 0.0, 0])
            continue
        v = 2
        q = depth_pts[k] if depth_pts else None
        if depth is not None and q is not None and 0.0 <= q[0] < len(depth[0]) and 0.0 <= q[1] < len(depth):
            seen = _depth_at(depth, q[0], q[1])
            if seen is not None and q[2] - seen > float(tolerance.get(name, 0.03)):
                v = 1
        out.append([round(p[0], 2), round(p[1], 2), v])
    return out


def bbox_from_replicator(data, label: str):
    """[x, y, w, h] of the tight box labelled `label` from a bounding_box_2d_tight annotator output, else None."""
    if not isinstance(data, dict) or data.get("data") is None or not len(data["data"]):
        return None
    labels = (data.get("info") or {}).get("idToLabels") or {}
    boxes = []
    for row in data["data"]:
        names = labels.get(int(row["semanticId"]), labels.get(str(int(row["semanticId"])), {}))
        text = ",".join(names.values()) if isinstance(names, dict) else str(names)
        if label in [s.strip() for s in text.split(",")]:
            boxes.append((int(row["x_min"]), int(row["y_min"]), int(row["x_max"]), int(row["y_max"])))
    if not boxes:
        return None
    x0, y0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    x1, y1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    return [float(x0), float(y0), float(x1 - x0 + 1), float(y1 - y0 + 1)]


def bbox_from_keypoints(kps, size, pad: float = 0.15):
    """Fallback box: labelled keypoints padded by `pad` of their extent (the head and feet reach past the joints)."""
    pts = [(x, y) for x, y, v in kps if v > 0]
    if not pts:
        return None
    x0, x1 = min(p[0] for p in pts), max(p[0] for p in pts)
    y0, y1 = min(p[1] for p in pts), max(p[1] for p in pts)
    dx, dy = (x1 - x0) * pad + 4.0, (y1 - y0) * pad + 4.0
    x0, y0 = max(0.0, x0 - dx), max(0.0, y0 - dy)
    x1, y1 = min(size[0] - 1.0, x1 + dx), min(size[1] - 1.0, y1 + dy)
    return [round(x0, 2), round(y0, 2), round(x1 - x0, 2), round(y1 - y0, 2)]


def frame_block(points, positions, cameras: dict, ndigits: int = 1) -> dict:
    """`coco` block of annotations/<frame>.json. cameras: {name: {keypoints, bbox, bbox_source}}."""
    return {"keypoint_names": list(KEYPOINTS),
            "keypoints_3d": {p["name"]: {"xyz_m": [round(float(v), 4) for v in pos],
                                         "height_cm": round(float(pos[2]) * 100.0, ndigits)}
                             for p, pos in zip(points, positions)},
            "cameras": cameras}


# ----------------------------------------------------------------------------------------------------------- files
class CocoFile:
    """<CAMERA>/coco_keypoints.json: one COCO person_keypoints file per exam and camera (image id = frame number)."""

    def __init__(self, category: str = "person"):
        self.images, self.annotations = [], []
        self.category = category

    def add(self, frame: int, file_name: str, size, kps, bbox) -> None:
        self.images.append({"id": frame, "file_name": file_name, "width": size[0], "height": size[1]})
        if bbox is None:
            return
        flat = [v for kp in kps for v in kp]
        self.annotations.append({"id": frame, "image_id": frame, "category_id": 1, "iscrowd": 0, "keypoints": flat,
                                 "num_keypoints": sum(1 for kp in kps if kp[2] > 0), "bbox": bbox,
                                 "area": round(bbox[2] * bbox[3], 2)})

    def content(self) -> dict:
        return {"info": {"description": "synthetic X-ray room patients (sdg)", "keypoints": "COCO-17 + neck"},
                "images": self.images, "annotations": self.annotations,
                "categories": [{"id": 1, "name": self.category, "supercategory": "person",
                                "keypoints": list(KEYPOINTS), "skeleton": [list(e) for e in SKELETON]}]}


def draw(img, kps, bbox=None):
    """Draw the keypoints and limbs into a PIL image (in place), YOLO-pose style; occluded keypoints (v=1) hollow."""
    from PIL import ImageDraw
    draw_ = ImageDraw.Draw(img)
    scale = img.height / 720.0
    width = max(2, round(3 * scale))
    radius = max(3, round(5 * scale))
    if bbox:
        draw_.rectangle([bbox[0], bbox[1], bbox[0] + bbox[2], bbox[1] + bbox[3]], outline=(0, 255, 255), width=1)
    for (a, b), rgb in zip(SKELETON, LIMB_COLOR):
        pa, pb = kps[a - 1], kps[b - 1]
        if pa[2] > 0 and pb[2] > 0:
            draw_.line([(pa[0], pa[1]), (pb[0], pb[1])], fill=rgb, width=width)
    for (x, y, v), rgb in zip(kps, KPT_COLOR):
        if v == 2:
            draw_.ellipse([x - radius, y - radius, x + radius, y + radius], fill=rgb, outline=(0, 0, 0))
        elif v == 1:
            draw_.ellipse([x - radius, y - radius, x + radius, y + radius], outline=rgb, width=max(1, width - 1))
    return img
