"""X-ray arm poses (sdg/configs/poses.yaml) solved on a MetaHuman body for the Unreal bake (mh_humans/bake.py).

sdg plays its arm poses as clips built on NVIDIA's motion-library rig (sdg_xray/pose_clips.py: two-bone IK, clavicle
share, hand orientation, optional via pose). The baked humans use the same pose definitions, solved by the same code
on the MetaHuman skeleton:

  1. ue/bake_clips.py (stage "skeleton") records the MetaHuman's posed idle (AS_MH_Neutral_Stand_Idle_Loop, t = 0):
     world transforms of the arm / spine / head joints and the idle's local arm rotations for every anim key.
  2. Unreal world (cm, +X = the character's left, +Y = front, +Z = up, left-handed) is mapped to the library frame
     (+X left, +Y up, +Z front) by swapping Y and Z; posed_arm_locals() solves each pose there.
  3. The posed arm joints are mapped back and turned into Unreal local rotations (q_local = q_parent^-1 * q_child,
     checked against the idle's own keys: 0.00 deg on H0003).
  4. Per anim key: idle -> (via) -> pose over arms_up_s, held, -> idle over arms_down_s (smoothstep slerp along the
     shorter arc, as pose_clips._blend_arm); the legs and torso keep the idle.

Pose offsets (wrist_cm) are written for the ~1.8 m library rig and are scaled by head-joint height / ref_head_cm.
"""

import math
import sys

import numpy as np

from .paths import PROJECT_ROOT

SIDES = {"left": "l", "right": "r"}


def _sdg_pose_clips():
    sdg = PROJECT_ROOT.parent / "sdg"
    if str(sdg) not in sys.path:
        sys.path.insert(0, str(sdg))
    from sdg_xray import pose_clips
    return pose_clips


def mh_arm_names() -> dict:
    return {side: (f"clavicle_{s}", f"upperarm_{s}", f"lowerarm_{s}", f"hand_{s}", f"middle_01_{s}", f"index_01_{s}",
                   f"pinky_01_{s}") for side, s in SIDES.items()}


ANCHORS = {"Pelvis": "pelvis", "Head": "head", "Chest": "spine_05", "Neck": "neck_01"}
IK_JOINTS = ["root", "pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "spine_05", "neck_01", "neck_02",
             "head"] + [n for names in mh_arm_names().values() for n in names]
TRACK_JOINTS = [n for s in SIDES.values() for n in (f"clavicle_{s}", f"upperarm_{s}", f"lowerarm_{s}", f"hand_{s}")]


# ----------------------------------------------------------------------------------------------------------- quats
def qmul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return np.array([aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz])


def qinv(q):
    return np.array([-q[0], -q[1], -q[2], q[3]])


def q_to_m(q):
    """(x, y, z, w) -> 3x3 rotation, column-vector convention (p' = R p)."""
    x, y, z, w = np.asarray(q, float) / np.linalg.norm(q)
    return np.array([[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                     [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                     [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]])


def m_to_q(m):
    """3x3 rotation (column-vector convention) -> (x, y, z, w), w >= 0."""
    t = np.trace(m)
    if t > 0:
        s = math.sqrt(t + 1.0) * 2
        q = [(m[2, 1] - m[1, 2]) / s, (m[0, 2] - m[2, 0]) / s, (m[1, 0] - m[0, 1]) / s, 0.25 * s]
    elif m[0, 0] > m[1, 1] and m[0, 0] > m[2, 2]:
        s = math.sqrt(1.0 + m[0, 0] - m[1, 1] - m[2, 2]) * 2
        q = [0.25 * s, (m[0, 1] + m[1, 0]) / s, (m[0, 2] + m[2, 0]) / s, (m[2, 1] - m[1, 2]) / s]
    elif m[1, 1] > m[2, 2]:
        s = math.sqrt(1.0 + m[1, 1] - m[0, 0] - m[2, 2]) * 2
        q = [(m[0, 1] + m[1, 0]) / s, 0.25 * s, (m[1, 2] + m[2, 1]) / s, (m[0, 2] - m[2, 0]) / s]
    else:
        s = math.sqrt(1.0 + m[2, 2] - m[0, 0] - m[1, 1]) * 2
        q = [(m[0, 2] + m[2, 0]) / s, (m[1, 2] + m[2, 1]) / s, 0.25 * s, (m[1, 0] - m[0, 1]) / s]
    q = np.array(q)
    q /= np.linalg.norm(q)
    return q if q[3] >= 0 else -q


def slerp(a, b, t):
    a, b = np.asarray(a, float), np.asarray(b, float)
    if np.dot(a, b) < 0:
        b = -b
    d = min(1.0, float(np.dot(a, b)))
    if d > 0.9995:
        q = a + t * (b - a)
    else:
        th = math.acos(d)
        q = (math.sin((1 - t) * th) * a + math.sin(t * th) * b) / math.sin(th)
    return q / np.linalg.norm(q)


def smooth(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


# ----------------------------------------------------------------------------------------------------------- frames
P = np.array([[1, 0, 0], [0, 0, 1], [0, 1, 0]], float)      # Unreal (x, y, z) <-> library (x, z, y)


def _ue_world(v):
    """Unreal [x y z qx qy qz qw] -> (R 3x3 column convention, p) in Unreal space."""
    return q_to_m(v[3:]), np.array(v[:3], float)


def _to_lib_gf(R, p):
    """Unreal world (R, p) -> library-frame Gf row-vector matrix."""
    from pxr import Gf
    Rl, pl = P @ R @ P, P @ p
    rows = np.eye(4)
    rows[:3, :3] = Rl.T                                   # row-vector matrices hold R^T
    rows[3, :3] = pl
    return Gf.Matrix4d(*[float(v) for v in rows.ravel()])


def _from_lib_gf(m):
    Rl = np.array([[m[j][i] for j in range(3)] for i in range(3)])
    pl = np.array([m[3][i] for i in range(3)])
    return P @ Rl @ P, P @ pl


def solve_pose(skel: dict, pose: dict, scale: float) -> dict:
    """{track joint: Unreal local quaternion (x, y, z, w)} of one arm pose on the recorded idle skeleton."""
    pc = _sdg_pose_clips()
    names = [j for j in IK_JOINTS if j in skel["world_t0"]]
    index = {n: i for i, n in enumerate(names)}
    parents = []
    for n in names:
        p = skel["parents"].get(n)
        if p not in index and "metacarpal" in str(p):            # fingers hang off unrecorded metacarpals
            p = f"hand_{n.rsplit('_', 1)[1]}"
        parents.append(index[p] if p in index else -1)
    world = [_to_lib_gf(*_ue_world(skel["world_t0"][n])) for n in names]
    local = [world[i] * world[parents[i]].GetInverse() if parents[i] >= 0 else world[i] for i in range(len(names))]
    pose = dict(pose)
    for side in ("left", "right", "via", "via_right"):
        if isinstance(pose.get(side), dict) and "wrist_cm" in pose[side]:
            pose[side] = dict(pose[side], wrist_cm=[v * scale for v in pose[side]["wrist_cm"]])
    posed = pc.posed_arm_locals(names, parents, local, pose, arm=mh_arm_names(), anchors=ANCHORS)
    loc = list(local)
    for i, m in posed.items():
        loc[i] = m
    wl = pc._fk(loc, parents)
    out = {}
    for j in TRACK_JOINTS:
        if j not in index or index[j] not in posed:
            continue
        i = index[j]
        Rc, _ = _from_lib_gf(wl[i])
        Rp, _ = _from_lib_gf(wl[parents[i]])
        out[j] = qmul(qinv(m_to_q(Rp)), m_to_q(Rc))
    return out


def pose_tracks(skel: dict, pose: dict, timing: dict, cfg: dict) -> dict:
    """Authoring spec of one pose clip: rotations of the arm joints for every key of the idle (anim fps), and the
    phase ranges (s) [up, hold, down]."""
    head_z = float(skel["world_t0"]["head"][2])
    scale = head_z / float(cfg.get("ref_head_cm", 162.0)) if cfg.get("scale_to_body", True) else 1.0
    posed = solve_pose(skel, pose, scale)
    via = None
    if pose.get("via"):
        via_pose = {"anchor": pose.get("anchor", "Head"), "left": pose["via"],
                    **{k: pose[k] for k in ("clavicle_share", "clavicle_max_deg", "clavicle_from_deg") if k in pose}}
        if pose.get("via_right"):
            via_pose["right"] = pose["via_right"]
        via = solve_pose(skel, via_pose, scale)
    fps = float(skel.get("anim_fps", 30.0))
    n = int(skel["idle_keys"])
    up, hold, down = (float(timing[k]) for k in ("arms_up_s", "hold_s", "arms_down_s"))
    if up + hold + down > (n - 1) / fps:
        raise ValueError(f"pose phases {up + hold + down:.1f} s longer than the idle ({(n - 1) / fps:.1f} s)")
    tracks = {}
    for j, q_pose in posed.items():
        idle = skel["idle_local"][j]
        rows = []
        for k in range(n):
            t = k / fps
            p = t / up if t < up else (1.0 if t < up + hold else max(0.0, 1.0 - (t - up - hold) / down))
            q_idle = np.array(idle[k])
            if via is None or j not in via:
                q = slerp(q_idle, q_pose, smooth(p))
            elif p < 0.5:
                q = slerp(q_idle, via[j], smooth(p / 0.5))
            else:
                q = slerp(via[j], q_pose, smooth((p - 0.5) / 0.5))
            rows.append([round(float(v), 7) for v in q])
        tracks[j] = rows
    return {"tracks": tracks, "phases_s": {"up": [0.0, up], "hold": [up, up + hold], "down": [up + hold, up + hold + down]},
            "scale": round(scale, 4)}
