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
Poses listed in pose_solve.surface get the wrist's sideways offset from this body's own rest surface (skin or garment
at the wrist's height and depth) plus a clearance, so a hand on the hip rests on the hip of a slim or a wide body.

Stand (stand_tracks): the MetaHuman idle stands turned (pelvis -15 deg, chest -24 deg, the neck turning the head back
to the front) on staggered, turned-out feet. The stand clip keeps the idle's breathing and sway but holds the pelvis
and legs in the rest pose (square, feet side by side) and removes each spine / neck / head joint's turn about the
vertical (swing-twist): the body faces the root's front, which sdg turns to the facing direction.

Walk (walk_clips): the engine's only forward walk is brisk (~2 m/s, 1 m steps). A patient walks at ~0.9 m/s, and slowing
the clip down shows slow-motion lunges, so the walk is rebuilt on planned footprints with the source's upper-body motion.
Gestures (gesture_tracks): glance, nod, weight shift on the stand.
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


def _twist(q, axis):
    """Twist part of q about the unit axis (swing-twist decomposition)."""
    v = np.asarray(q[:3], float)
    p = np.dot(v, axis) * axis
    t = np.array([p[0], p[1], p[2], q[3]])
    n = np.linalg.norm(t)
    return t / n if n > 1e-9 else np.array([0.0, 0.0, 0.0, 1.0])


def stand_tracks(ref: dict, cfg: dict) -> dict:
    """Authoring spec of the stand clip (on the idle's keys) from the skeleton pass A record (skeleton_ref.json):
    {"tracks": {bone: [[x, y, z, w]] * keys}, "positions": {"pelvis": [x, y, z]}}."""
    W, par, n = ref["ref_world"], ref["parents"], int(ref["idle_keys"])
    qw = {j: np.array(v[3:], float) for j, v in W.items()}
    root = "root"
    up = q_to_m(qinv(qw[root])) @ np.array([0.0, 0.0, 1.0])                  # world up in root space
    cs_ref = {j: qmul(qinv(qw[root]), qw[j]) for j in W}
    ref_local = {j: qmul(qinv(qw[par[j]]), qw[j]) for j in W if par.get(j) in qw}
    pelvis_pos = q_to_m(qinv(qw[root])) @ (np.array(W["pelvis"][:3]) - np.array(W[root][:3]))
    legs = [j for j in cfg.get("ref_joints", []) if j != "pelvis"]
    chain = list(cfg.get("detwist", []))
    tracks = {j: [] for j in ["pelvis"] + chain + legs}
    idle = {j: ref["idle_local"][j] for j in chain + ["pelvis"]}
    for k in range(n):
        cs_idle, cs_s = {"pelvis": np.array(idle["pelvis"][k], float)}, {"pelvis": cs_ref["pelvis"]}
        tracks["pelvis"].append(ref_local["pelvis"])
        for j in chain:                                                     # parents first (config order)
            p = par[j]
            cs_idle[j] = qmul(cs_idle[p], np.array(idle[j][k], float))
            tw = _twist(qmul(cs_idle[j], qinv(cs_ref[j])), up)
            cs_s[j] = qmul(qinv(tw), cs_idle[j])
            tracks[j].append(qmul(qinv(cs_s[p]), cs_s[j]))
        for j in legs:
            tracks[j].append(ref_local[j])
    out = {j: [[round(float(v), 7) for v in (q if q[3] >= 0 else -q)] for q in rows] for j, rows in tracks.items()}
    return {"tracks": out, "positions": {"pelvis": [round(float(v), 4) for v in pelvis_pos]}}


def surface_offset(points_lib: np.ndarray, anchor, target, side: str, band_cm: float, depth_cm: float,
                   gap_cm: float) -> float:
    """Sideways extent (library x, cm) of the body surface around `target` on one side of `anchor`: the vertices
    within band_cm of the target's height and depth_cm of its depth, walked outwards from the anchor in 1 cm bins
    up to the first empty gap_cm (so a hanging arm or hand further out is not counted)."""
    sel = (np.abs(points_lib[:, 1] - target[1]) < band_cm) & (np.abs(points_lib[:, 2] - target[2]) < depth_cm)
    sign = 1.0 if side == "left" else -1.0
    dx = sign * (points_lib[sel, 0] - anchor[0])
    dx = np.sort(dx[dx > 0])
    if not len(dx):
        raise ValueError(f"surface_offset: no body surface near the {side} wrist target")
    gaps = np.where(np.diff(dx) > gap_cm)[0]
    return sign * float(dx[gaps[0]] if len(gaps) else dx[-1])


def solve_pose(skel: dict, pose: dict, scale: float, surface: dict = None) -> dict:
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
    if surface and "left" in pose and "right" not in pose:
        pose["right"] = pc._mirror(pose["left"])
    for side in ("left", "right", "via", "via_right"):
        if isinstance(pose.get(side), dict) and "wrist_cm" in pose[side]:
            pose[side] = dict(pose[side], wrist_cm=[v * scale for v in pose[side]["wrist_cm"]])
    if surface:                                                  # wrist sideways: this body's surface + clearance
        anchor_name = ANCHORS.get(pose.get("anchor", "Head"), pose.get("anchor", "Head"))
        a = np.array(skel["world_t0"][anchor_name][:3], float) @ P
        pts = np.asarray(surface["points"], float) @ P
        for side in ("left", "right"):
            w = list(pose[side]["wrist_cm"])
            x = surface_offset(pts, a, a + np.array(w), side, float(surface.get("band_cm", 2.0)),
                               float(surface.get("depth_band_cm", 4.0)), float(surface.get("gap_cm", 2.0)))
            w[0] = x + (1 if side == "left" else -1) * float(surface.get("clearance_cm", 2.5))
            pose[side] = dict(pose[side], wrist_cm=w)
            surface.setdefault("wrist_cm", {})[side] = [round(v, 1) for v in w]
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


def pose_tracks(skel: dict, pose: dict, timing: dict, cfg: dict, surface: dict = None) -> dict:
    """Authoring spec of one pose clip: rotations of the arm joints for every key of the idle (anim fps), and the
    phase ranges (s) [up, hold, down]."""
    head_z = float(skel["world_t0"]["head"][2])
    scale = head_z / float(cfg.get("ref_head_cm", 162.0)) if cfg.get("scale_to_body", True) else 1.0
    posed = solve_pose(skel, pose, scale, surface)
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


# ----------------------------------------------------------------------------------------------------------- turns
def _qabout(axis, deg):
    axis = np.asarray(axis, float) / np.linalg.norm(axis)
    h = math.radians(deg) / 2
    return np.r_[axis * math.sin(h), math.cos(h)]


def _frame(u, p):
    e1 = u / np.linalg.norm(u)
    e2 = p - e1 * np.dot(e1, p)
    e2 /= np.linalg.norm(e2)
    return np.stack([e1, e2, np.cross(e1, e2)], 1)


class _Body:
    """The rest body in root space (cm) with its up / front / left axes, and the two-bone leg IK on it."""

    def __init__(self, ref: dict):
        W = ref["ref_world"]
        qr, tr = np.array(W["root"][3:], float), np.array(W["root"][:3], float)
        Rr = q_to_m(qr)
        self.P = {j: Rr.T @ (np.array(v[:3], float) - tr) for j, v in W.items()}
        self.cs_ref = {j: qmul(qinv(qr), np.array(v[3:], float)) for j, v in W.items()}
        self.up = Rr.T @ np.array([0.0, 0.0, 1.0])
        P = self.P
        fwd = self.hz(P["ball_l"] - P["foot_l"] + P["ball_r"] - P["foot_r"])
        self.fwd = fwd / np.linalg.norm(fwd)
        left = self.hz(P["thigh_l"] - P["thigh_r"])
        left -= self.fwd * np.dot(left, self.fwd)
        self.left = left / np.linalg.norm(left)
        self.bones = {s: (np.linalg.norm(P[f"calf_{s}"] - P[f"thigh_{s}"]), np.linalg.norm(P[f"foot_{s}"] - P[f"calf_{s}"]))
                      for s in "lr"}
        self.ball_local = {s: qmul(qinv(self.cs_ref[f"foot_{s}"]), self.cs_ref[f"ball_{s}"]) for s in "lr"}

    def hz(self, v):
        return v - self.up * np.dot(v, self.up)

    def leg(self, s: str, hip, ankle, pole, q_foot, cs: dict) -> float:
        """Two-bone IK hip -> ankle with the knee towards `pole`; writes the root-space rotations of thigh, calf and
        foot into cs. -> leg extension (hip-ankle distance / leg length)."""
        P, (a, b) = self.P, self.bones[s]
        th, ca, fo = f"thigh_{s}", f"calf_{s}", f"foot_{s}"
        v = ankle - hip
        want = np.linalg.norm(v)
        d = min(max(want, abs(a - b) + 1e-3), a + b - 1e-3)
        u = v / want
        nv = pole - u * np.dot(u, pole)
        nv /= np.linalg.norm(nv)
        c = (a * a + d * d - b * b) / (2 * a * d)
        knee = hip + u * a * c + nv * a * math.sqrt(max(0.0, 1 - c * c))
        ank = hip + u * d
        cs[th] = qmul(m_to_q(_frame(knee - hip, pole) @ _frame(P[ca] - P[th], self.fwd).T), self.cs_ref[th])
        cs[ca] = qmul(m_to_q(_frame(ank - knee, pole) @ _frame(P[fo] - P[ca], self.fwd).T), self.cs_ref[ca])
        cs[fo] = q_foot
        return want / (a + b)


def turn_tracks(ref: dict, stand: dict, deg: float, direction: str, cfg: dict, pelvis_offset) -> dict:
    """Authoring spec of an in-place stepping turn on the stand (Unreal has no turn-in-place clip for MetaHumans).

    The feet step: the foot on the turn's side lifts (lift_cm, sine arc) and lands turned, then the other foot
    follows; 180 deg is two pairs of steps. Each foot swings around the root's vertical axis, the pelvis yaw is the
    mean of the feet, it shifts its weight onto the standing foot (shift_cm) and sinks a little (drop_cm, bent knees).
    Legs: two-bone IK hip -> ankle with the knee over the toes; feet flat. Spine, neck and head keep the stand's keys
    and lead the turn (head_lead_deg, shared up the chain). Ends exactly on the stand turned by `deg` about the root,
    so sdg can switch to the idle with the holder turned and no crossfade.

    ref: skeleton_ref.json (pass A); stand: stand_tracks() output (+ corrected positions); pelvis_offset: Unreal's
    retarget offset of the pelvis translation (want - authored). -> {tracks, positions (per key), duration_s}."""
    par, n = ref["parents"], int(ref["idle_keys"])
    fps = float(ref.get("anim_fps", 30.0))
    body = _Body(ref)
    P, cs_ref, up, fwd, left, hz = body.P, body.cs_ref, body.up, body.fwd, body.left, body.hz
    Rup = lambda a: q_to_m(_qabout(up, a))                                           # noqa: E731
    sign = 1.0 if np.dot(Rup(10.0) @ fwd, left) > 0 else -1.0                        # +angle turns to the left
    theta = sign * deg * (1 if direction == "left" else -1)
    lead, trail = ("l", "r") if direction == "left" else ("r", "l")
    n_pairs = max(1, math.ceil(deg / float(cfg.get("max_step_deg", 90.0)) - 1e-6))
    steps = []
    for i in range(n_pairs):
        target = theta * (i + 1) / n_pairs
        steps += [(lead, target), (trail, target)]
    swing, gap, t0 = float(cfg.get("step_s", 0.55)), float(cfg.get("step_gap_s", 0.45)), 0.15
    starts = [t0 + i * gap for i in range(len(steps))]
    T = starts[-1] + swing + float(cfg.get("end_s", 0.3))
    lift, drop, shift = (float(cfg.get(k, d)) for k, d in (("lift_cm", 7.0), ("drop_cm", 1.5), ("shift_cm", 3.0)))
    lead_deg = float(cfg.get("head_lead_deg", 25.0))
    shares = {"spine_03": 0.1, "spine_05": 0.35, "neck_01": 0.6, "head": 1.0}
    chain = list(stand["tracks"].keys())
    chain = [j for j in chain if j != "pelvis" and not j.startswith(("thigh", "calf", "foot", "ball"))]
    leg = {s: (f"thigh_{s}", f"calf_{s}", f"foot_{s}", f"ball_{s}") for s in ("l", "r")}
    names = ["pelvis"] + chain + [j for s in ("l", "r") for j in leg[s]]
    tracks = {j: [] for j in names}
    pel_pos = []
    off = np.asarray(pelvis_offset, float)
    for k in range(n):
        t = k / fps
        psi, lift_s, swing_side, swing_s = {"l": 0.0, "r": 0.0}, {"l": 0.0, "r": 0.0}, None, 0.0
        for (side, target), ts in zip(steps, starts):
            s = (t - ts) / swing
            if s >= 1:
                psi[side] = target
            elif s > 0:
                psi[side] = psi[side] + (target - psi[side]) * smooth(s)
                lift_s[side] = lift * math.sin(math.pi * s)
                swing_side, swing_s = side, s
        phi = 0.5 * (psi["l"] + psi["r"])
        env = smooth(t / 0.3) * (1.0 - smooth((t - (T - 0.3)) / 0.3))
        p_pel = Rup(phi) @ P["pelvis"] - up * drop * env
        if swing_side:                                            # weight onto the standing foot
            stand_side = "r" if swing_side == "l" else "l"
            d = hz(Rup(psi[stand_side]) @ P[f"foot_{stand_side}"] - p_pel)
            if np.linalg.norm(d) > 1e-6:
                p_pel = p_pel + d / np.linalg.norm(d) * shift * math.sin(math.pi * swing_s)
        cs = {"pelvis": qmul(_qabout(up, phi), cs_ref["pelvis"])}
        tracks["pelvis"].append(cs["pelvis"])                     # parent: the root (identity in root space)
        pel_pos.append(p_pel - off)
        # spine / neck / head: the stand's keys on the turned pelvis, leading towards the remaining turn
        rem = theta - phi
        lead_now = math.copysign(min(abs(rem) * 0.35, lead_deg), rem) * smooth(t / 0.4) if abs(rem) > 1e-6 else 0.0
        cum = {"pelvis": 0.0}
        cs_lead = {"pelvis": cs["pelvis"]}
        for j in chain:
            p = par[j]
            cs[j] = qmul(cs[p], np.array(stand["tracks"][j][k], float))
            cum[j] = shares.get(j, cum.get(p, 0.0))
            cs_lead[j] = qmul(_qabout(up, lead_now * cum[j]), cs[j])
            tracks[j].append(qmul(qinv(cs_lead[p]), cs_lead[j]))
        # legs: hip -> ankle two-bone IK, knee over the toes, foot flat and turned
        for s in ("l", "r"):
            th, ca, fo, ba = leg[s]
            hip = p_pel + Rup(phi) @ (P[th] - P["pelvis"])
            ank = Rup(psi[s]) @ P[fo] + up * lift_s[s]
            body.leg(s, hip, ank, Rup(psi[s]) @ fwd, qmul(_qabout(up, psi[s]), cs_ref[fo]), cs)
            for j in (th, ca, fo):
                tracks[j].append(qmul(qinv(cs[par[j]]), cs[j]))
            tracks[ba].append(body.ball_local[s])
    out = {j: [[round(float(v), 7) for v in (q if q[3] >= 0 else -q)] for q in rows] for j, rows in tracks.items()}
    return {"tracks": out, "positions": {"pelvis": [[round(float(v), 4) for v in p] for p in pel_pos]},
            "duration_s": round(T, 3), "theta_ue_deg": theta}


# ----------------------------------------------------------------------------------------------------------- walk
def _rotvec(q):
    q = np.asarray(q, float)
    q = q if q[3] >= 0 else -q
    n = np.linalg.norm(q[:3])
    return np.zeros(3) if n < 1e-12 else q[:3] / n * 2 * math.atan2(n, q[3])


def _qexp(v):
    a = np.linalg.norm(v)
    return np.array([0.0, 0.0, 0.0, 1.0]) if a < 1e-12 else np.r_[v / a * math.sin(a / 2), math.cos(a / 2)]


def _hermite(x, p0, p1, m0, m1):
    """Cubic from p0 to p1 over x in 0..1 with end slopes m0, m1 (per unit x)."""
    x2, x3 = x * x, x * x * x
    return (2 * x3 - 3 * x2 + 1) * p0 + (x3 - 2 * x2 + x) * m0 + (3 * x2 - 2 * x3) * p1 + (x3 - x2) * m1


class _Periodic:
    """A signal over one gait cycle from a looping clip with `cycles` cycles: averaged over the cycles and kept to its
    first harmonics, so it closes exactly and can be evaluated at any phase."""

    def __init__(self, rows, cycles: int, harmonics: int = 5):
        x = np.asarray(rows, float)                               # [keys without the repeated last one, d]
        F = np.fft.rfft(x, axis=0) / len(x)
        self.mean = F[0].real
        self.h = [(k, F[k * cycles]) for k in range(1, harmonics + 1) if k * cycles < len(F)]

    def dev(self, phase: float):
        return sum(2 * (c * np.exp(2j * math.pi * k * phase)).real for k, c in self.h)


class WalkStyle:
    """The upper-body motion of the source walk (walk_src: local [x y z qx qy qz qw] per key) as deviations from the
    stand: rotation vectors per joint over the gait cycle. Phase 0 = left heel strike. The two arms are given the same
    amount of swing (the source's right arm hardly moves)."""

    def __init__(self, ref: dict, walk_src: dict, stand_local: dict, body: _Body, cycle_s: float = 1.0):
        loc = {j: np.asarray(v, float) for j, v in walk_src["local"].items()}
        n = int(walk_src["keys"]) - 1                             # the last key repeats the first
        self.cycles = max(1, int(round(float(walk_src["length"]) / cycle_s)))
        self.sig = {}
        for j, q0 in stand_local.items():
            rows = []
            for k in range(n):
                v = _rotvec(qmul(qinv(q0), loc[j][k, 3:]))
                if rows and np.linalg.norm(v - rows[-1]) > math.pi:     # same turn, other way round
                    v = v - v / np.linalg.norm(v) * 2 * math.pi
                rows.append(v)
            self.sig[j] = _Periodic(rows, self.cycles)
        self.pelvis = _Periodic(loc["pelvis"][:n, :3], self.cycles)
        # left heel strike: the left ankle furthest in front of the right one
        fk = []
        for k in range(n):
            a = {}
            for s in "lr":
                q, x = loc["pelvis"][k, 3:], np.zeros(3)
                for j, p in ((f"thigh_{s}", "pelvis"), (f"calf_{s}", f"thigh_{s}"), (f"foot_{s}", f"calf_{s}")):
                    x = x + q_to_m(q) @ (q_to_m(qinv(body.cs_ref[p])) @ (body.P[j] - body.P[p]))
                    q = qmul(q, loc[j][k, 3:])
                a[s] = float(np.dot(x, body.fwd))
            fk.append([a["l"] - a["r"]])
        gap = _Periodic(fk, self.cycles, harmonics=3)
        ph = np.arange(720) / 720.0
        d = np.array([gap.dev(x)[0] for x in ph])
        self.strike_l = float(ph[d.argmax()])
        self.step_cm = float(0.5 * (d.max() - d.min()))           # ankle to ankle at heel strike
        self.gain = {}
        for a in ("clavicle", "upperarm", "lowerarm", "hand"):
            if f"{a}_l" not in self.sig:
                continue
            amp = {s: math.sqrt(sum(float(np.sum(np.abs(c) ** 2)) for _, c in self.sig[f"{a}_{s}"].h)) for s in "lr"}
            m = 0.5 * (amp["l"] + amp["r"])
            for s in "lr":
                self.gain[f"{a}_{s}"] = min(1.8, m / max(amp[s], 1e-6))

    def local(self, j: str, phase: float, amount: float, mean_share: float):
        """Rotation offset (applied after the stand's local rotation) at gait phase `phase`."""
        s = self.sig[j]
        return _qexp(amount * self.gain.get(j, 1.0) * s.dev(phase + self.strike_l) + mean_share * s.mean)


def walk_tracks(ref: dict, stand: dict, arms0: dict, style: WalkStyle, step_cm: float, part: str, cfg: dict,
                pelvis_offset) -> dict:
    """Authoring spec of one piece of a patient-paced walk with steps of `step_cm`, built on this body.

    The walk is planned on the floor: footprints every step_cm, one heel strike every step_s. A foot on the floor does
    not move: it rolls over the heel after the strike, stands flat, and rolls over the ball before toe-off (the toes
    stay flat). In between it swings (cubic path matched to the roll's speed, with toe clearance). The legs reach the
    feet by two-bone IK from a pelvis that bobs and sways with the gait; torso, neck and arms take the source walk's own
    motion (WalkStyle), reduced with the step length.

    Walk of N steps from stand to stand, left foot first (footprint k at k * step_cm, strike k at start_s + (k-1) step_s):
      start    stand -> strike 2
      loop     strike 2 -> strike 4 (one cycle; first key = last key)
      stop_r   a right strike -> left foot -> the right foot closes -> stand   (last strike is the left one)
      stop_l   the same from a left strike
    The clip is in place: the root's way along the floor is returned per key (`travel_cm`), linear in step_cm, so clips
    of two step lengths can be mixed for any length in between and the feet still stand still.

    -> {tracks, positions, duration_s, travel_cm [per key], extension (max leg extension)}"""
    par, n = ref["parents"], int(ref["idle_keys"])
    fps = float(ref.get("anim_fps", 30.0))
    B = _Body(ref)
    P, up, fwd, left = B.P, B.up, B.fwd, B.left
    Ts, T1, T2 = float(cfg["step_s"]), float(cfg["start_s"]), float(cfg["stop_s"])
    swing = float(cfg["swing_share"]) * 2 * Ts                    # swing time
    L, leg_len = float(step_cm), sum(B.bones["l"])
    k_len = L / (0.62 * leg_len)                                  # 1 = a normal step for this leg
    pitch_hs, pitch_to = float(cfg["heel_strike_deg"]) * min(k_len, 1.2), float(cfg["toe_off_deg"]) * min(k_len, 1.2)
    flat_t, rise_t = 0.15 * 2 * Ts, float(cfg["heel_rise_share"]) * 2 * Ts                 # strike -> flat, strike -> heel starts to rise
    N = {"start": 8, "loop": 8, "stop_r": 5, "stop_l": 6}[part]   # stop_r: last strike (N) is a left one
    side_of = lambda k: "l" if k % 2 else "r"                     # noqa: E731  (strike 1 = left)
    strike = lambda k: T1 + (k - 1) * Ts                          # noqa: E731
    t_end = strike(N) + T2
    t0 = {"start": 0.0, "loop": strike(2), "stop_r": strike(4), "stop_l": strike(5)}[part]
    dur = {"start": strike(2), "loop": 2 * Ts, "stop_r": t_end - strike(4) + float(cfg["end_s"]),
           "stop_l": t_end - strike(5) + float(cfg["end_s"])}[part]
    v = L / Ts

    def travel(t):                                                # root along the floor: ramp up, steady, ramp down
        if t < T1:
            p = 2 * T1 / Ts - 1
            return 0.5 * L * max(t / T1, 0.0) ** (p + 1)
        if t <= strike(N):
            return 0.5 * L + v * (t - T1)
        x = min(1.0, (t - strike(N)) / T2)
        p = 2 * T2 / Ts - 1
        return N * L - 0.5 * L * (1 - x) ** (p + 1)

    gait = lambda t: smooth((t - 0.15) / (T1 + 0.5 * Ts - 0.15)) * \
        (1 - smooth((t - strike(N) + 0.3 * Ts) / (0.3 * Ts + 0.85 * T2)))       # noqa: E731  (0 standing .. 1 walking)
    lat_stand = {s: float(np.dot(P[f"foot_{s}"], left)) for s in "lr"}
    half = float(cfg["track_half_width_cm"])
    # footprints: (time the foot is down from, until, forward, sideways shift from the rest foot)
    prints = {"l": [], "r": []}
    for s in "lr":
        shift = math.copysign(abs(lat_stand[s]) - half, -lat_stand[s])
        ks = [k for k in range(1, N + 1) if side_of(k) == s]
        seq = [(-9.0, 0.0, 0.0)] + [(strike(k), k * L, shift if k < N else 0.0) for k in ks]
        if ks[-1] != N:                                           # the trailing foot closes beside the last print
            seq.append((strike(N) + (2 * Ts - swing) - Ts + swing * 1.05, N * L, 0.0))
        for i, (ts, x, y) in enumerate(seq):
            nxt = seq[i + 1][0] - swing if i + 1 < len(seq) else 99.0
            prints[s].append({"t0": ts, "t1": nxt, "x": x, "y": y, "first": i == 0,
                              "last": i + 1 == len(seq) and ks[-1] != N, "final": i + 1 == len(seq)})
    lat_axis = np.cross(up, fwd)
    sgn = 1.0 if np.dot(q_to_m(_qabout(lat_axis, 10.0)) @ fwd, up) > 0 else -1.0    # + = toes up
    sole = min(float(np.dot(P["ball_l"], up)), float(np.dot(P["ball_r"], up)))
    Rp = lambda a: q_to_m(_qabout(lat_axis, sgn * a))             # noqa: E731

    def contact(s, pr, t):
        """Ankle (root axes, walk origin), foot pitch (deg) and toe bend while the foot is down."""
        base = P[f"foot_{s}"] + fwd * pr["x"] + left * pr["y"]
        since, left_t = t - pr["t0"], pr["t1"] - t
        hs = 0.0 if pr["first"] or pr["last"] else pitch_hs
        if hs and since < flat_t:
            a = hs * (1 - smooth(since / flat_t))
            heel = -fwd * float(cfg["heel_back_cm"]) - up * float(np.dot(P[f"foot_{s}"], up))
            return base + heel - Rp(a) @ heel, a, 0.0
        roll = (pr["t1"] - pr["t0"]) - rise_t if not pr["first"] else min(pr["t1"] - 0.2, 0.9 * Ts)
        if pr["final"] or left_t > roll:
            return base, 0.0, 0.0
        x = 1 - left_t / roll
        a = -pitch_to * (0.85 if pr["first"] else 1.0) * x ** float(cfg["heel_rise_power"])
        ball = P[f"ball_{s}"] - P[f"foot_{s}"]
        ball = ball - up * (float(np.dot(P[f"ball_{s}"], up)) - sole)
        return base + ball - Rp(a) @ ball, a, -a

    def foot(s, t):
        ps = prints[s]
        for i, pr in enumerate(ps):
            if pr["t0"] <= t <= pr["t1"]:
                return contact(s, pr, t)
            if i + 1 < len(ps) and pr["t1"] < t < ps[i + 1]["t0"]:
                nx = ps[i + 1]
                T = nx["t0"] - pr["t1"]
                x = (t - pr["t1"]) / T
                e = 1e-3
                a0, p0, b0 = contact(s, pr, pr["t1"])
                a1, p1, b1 = contact(s, nx, nx["t0"])
                am, pm, _ = contact(s, pr, pr["t1"] - e)
                ap, pp, _ = contact(s, nx, nx["t0"] + e)
                A = _hermite(x, a0, a1, (a0 - am) / e * T, (ap - a1) / e * T)
                A = A + up * float(cfg["clearance_cm"]) * (math.sin(math.pi * x) ** 2) * (0.55 + 0.45 * min(k_len, 1.2))
                pitch = _hermite(x, p0, p1, 0.5 * (p0 - pm) / e * T, 0.5 * (pp - p1) / e * T)
                return A, pitch, b0 * (1 - smooth(x / 0.45))
        raise AssertionError("foot timeline")

    amount = float(cfg["upper_body"]) * L / style.step_cm
    chain = [j for j in stand["tracks"] if j != "pelvis" and not j.startswith(("thigh", "calf", "foot", "ball"))]
    legs = [f"{a}_{s}" for s in "lr" for a in ("thigh", "calf", "foot", "ball")]
    tracks = {j: [] for j in ["pelvis"] + chain + list(arms0) + legs}
    pos, way, ext = [], [], 0.0
    off = np.asarray(pelvis_offset, float)
    for key in range(n):
        tc = min(key / fps, dur)
        t = t0 + tc
        g = gait(t)
        phase = (t - strike(1)) / (2 * Ts)                        # 0 = left heel strike
        root = travel(t)
        w = 2 * math.pi * phase
        # pelvis: lowest just after each strike; sways over the standing foot; lower than standing (bent knees)
        bob = 0.5 * float(cfg["bob_cm"]) * k_len ** 2 * math.cos(2 * w - 0.5)
        drop = float(cfg["drop_cm"]) * k_len ** 2 + 0.5 * float(cfg["bob_cm"]) * k_len ** 2
        sway = float(cfg["sway_cm"]) * math.sin(w - 0.35)         # + = left, over the left foot in its stance
        p_pel = P["pelvis"] - up * (bob + drop) * g + left * sway * g
        if t < T1:                                                # weight onto the right foot before the left one lifts
            p_pel = p_pel - left * float(cfg["sway_cm"]) * math.sin(math.pi * smooth(t / T1)) * (1 - g)
        dev = style.sig["pelvis"]
        cs = {"pelvis": qmul(B.cs_ref["pelvis"], _qexp(amount * g * dev.dev(phase + style.strike_l)))}
        tracks["pelvis"].append(cs["pelvis"])
        pos.append(p_pel - off)
        for j in chain:
            tracks[j].append(qmul(np.array(stand["tracks"][j][0], float), style.local(j, phase, amount * g, 0.0)))
        for j, q0 in arms0.items():
            tracks[j].append(qmul(np.array(q0, float), style.local(j, phase, amount * g * float(cfg["arm_swing"]),
                                                                   float(cfg["arm_mean"]) * g)))
        Rpel = q_to_m(qmul(cs["pelvis"], qinv(B.cs_ref["pelvis"])))
        for s in "lr":
            A, pitch, bend = foot(s, t)
            hip = p_pel + Rpel @ (P[f"thigh_{s}"] - P["pelvis"])
            qf = qmul(_qabout(lat_axis, sgn * pitch), B.cs_ref[f"foot_{s}"])
            toe = B.hz(P[f"ball_{s}"] - P[f"foot_{s}"])
            pole = fwd * 0.6 + 0.4 * toe / np.linalg.norm(toe)
            ext = max(ext, B.leg(s, hip, A - fwd * root, pole, qf, cs))
            cs[f"ball_{s}"] = qmul(_qabout(lat_axis, sgn * (pitch + bend)), B.cs_ref[f"ball_{s}"])
            for a in ("thigh", "calf", "foot", "ball"):
                j = f"{a}_{s}"
                tracks[j].append(qmul(qinv(cs[par[j]]), cs[j]))
        way.append(root - travel(t0))
    out = {j: [[round(float(x), 7) for x in (q if q[3] >= 0 else -q)] for q in rows] for j, rows in tracks.items()}
    return {"tracks": out, "positions": {"pelvis": [[round(float(x), 4) for x in p] for p in pos]},
            "duration_s": round(dur, 4), "travel_cm": [round(float(x), 4) for x in way], "extension": round(ext, 4)}


WALK_PARTS = ("start", "loop", "stop_l", "stop_r")


def walk_clips(ref: dict, stand: dict, arms0: dict, walk_src: dict, cfg: dict, pelvis_offset) -> dict:
    """{"walk_<part>_<short|long>": walk_tracks()} for this body. Step lengths are shares of the leg length; the pelvis
    is lowered until no leg is stretched straight in the steady walk."""
    body = _Body(ref)
    stand_local = {"pelvis": body.cs_ref["pelvis"],
                   **{j: np.array(r[0], float) for j, r in stand["tracks"].items()
                      if j != "pelvis" and not j.startswith(("thigh", "calf", "foot", "ball"))},
                   **{j: np.array(q, float) for j, q in arms0.items()}}
    style = WalkStyle(ref, walk_src, stand_local, body)
    out = {}
    for size, share in (("short", cfg["step_short"]), ("long", cfg["step_long"])):
        step, c = float(share) * sum(body.bones["l"]), dict(cfg)
        for _ in range(12):
            loop = walk_tracks(ref, stand, arms0, style, step, "loop", c, pelvis_offset)
            if loop["extension"] < 0.998:
                break
            c["drop_cm"] = float(c["drop_cm"]) + 0.3
        for part in WALK_PARTS:
            spec = loop if part == "loop" else walk_tracks(ref, stand, arms0, style, step, part, c, pelvis_offset)
            out[f"walk_{part}_{size}"] = dict(spec, step_cm=round(step, 3), drop_cm=round(float(c["drop_cm"]), 2))
    return out


# ----------------------------------------------------------------------------------------------------------- gestures
def _bump(t, up, hold, down):
    return smooth(t / up) * (1 - smooth((t - up - hold) / down))


def gesture_tracks(ref: dict, stand: dict, kind: str, cfg: dict, pelvis_offset) -> dict:
    """Authoring spec of a small gesture on the stand, feet planted; starts and ends on the stand.

    glance_left / glance_right   the head (and, less, neck and chest) turns to the side, stays a moment, comes back
    nod                          two small nods, the second one smaller
    weight_shift                 the hips move over one leg and tilt, the other knee softens, the chest stays upright"""
    par, n = ref["parents"], int(ref["idle_keys"])
    fps = float(ref.get("anim_fps", 30.0))
    B = _Body(ref)
    up, fwd, left = B.up, B.fwd, B.left
    side = np.cross(up, fwd)
    to_left = 1.0 if np.dot(q_to_m(_qabout(up, 10.0)) @ fwd, left) > 0 else -1.0
    toes_up = 1.0 if np.dot(q_to_m(_qabout(side, 10.0)) @ fwd, up) > 0 else -1.0
    tilt_l = 1.0 if np.dot(q_to_m(_qabout(fwd, 10.0)) @ left, up) > 0 else -1.0     # + lifts the left side
    T = float(cfg["duration_s"][kind.split("_")[0] if kind.startswith("glance") else kind])
    chain = [j for j in stand["tracks"] if j != "pelvis" and not j.startswith(("thigh", "calf", "foot", "ball"))]
    tracks = {j: [] for j in ["pelvis"] + chain + [f"{a}_{s}" for s in "lr" for a in ("thigh", "calf", "foot", "ball")]}
    yaw_share = {"spine_03": 0.05, "spine_05": 0.15, "neck_01": 0.45, "neck_02": 0.7, "head": 1.0}
    nod_share = {"neck_01": 0.2, "neck_02": 0.45, "head": 1.0}
    pos = []
    for k in range(n):
        t = min(k / fps, T)
        yaw = pitch = roll = shift = 0.0
        if kind.startswith("glance"):
            e = _bump(t, 0.33 * T, 0.27 * T, 0.40 * T)
            yaw = to_left * (1 if kind.endswith("left") else -1) * float(cfg["glance_deg"]) * e
            pitch = -3.0 * e
        elif kind == "nod":
            x = t / T
            pitch = -float(cfg["nod_deg"]) * (math.sin(math.pi * min(x / 0.55, 1.0)) ** 2 +
                                              0.45 * math.sin(math.pi * max(0.0, (x - 0.5) / 0.5)) ** 2)
        elif kind == "weight_shift":
            e = _bump(t, 0.36 * T, 0.22 * T, 0.42 * T)
            shift, roll = float(cfg["shift_cm"]) * e, float(cfg["hip_tilt_deg"]) * e
        else:
            raise ValueError(f"unknown gesture {kind!r}")
        tilt = _qabout(fwd, tilt_l * roll)                        # weight on the left leg: left hip up
        p_pel = B.P["pelvis"] + left * shift - up * 0.2 * shift
        cs = {"pelvis": qmul(tilt, B.cs_ref["pelvis"])}
        tracks["pelvis"].append(cs["pelvis"])
        pos.append(p_pel - np.asarray(pelvis_offset, float))
        base, cum = {"pelvis": B.cs_ref["pelvis"]}, {"pelvis": (0.0, 0.0)}
        lean = {"spine_01": 0.45, "spine_02": 0.1, "spine_03": -0.15}       # the spine bends back over the tilted hips
        over = {"pelvis": 1.0}
        for j in chain:
            p = par[j]
            base[j] = qmul(base[p], np.array(stand["tracks"][j][k], float))
            cum[j] = (yaw_share.get(j, cum[p][0]), nod_share.get(j, cum[p][1]))
            over[j] = lean.get(j, over[p] * (0.5 if j.startswith(("neck", "head")) else 1.0))
            q = qmul(_qabout(up, yaw * cum[j][0]), _qabout(side, toes_up * pitch * cum[j][1]))
            cs[j] = qmul(q, qmul(_qabout(fwd, tilt_l * roll * over[j]), base[j]))
            tracks[j].append(qmul(qinv(cs[p]), cs[j]))
        R = q_to_m(tilt)
        for s in "lr":
            hip = p_pel + R @ (B.P[f"thigh_{s}"] - B.P["pelvis"])
            toe = B.hz(B.P[f"ball_{s}"] - B.P[f"foot_{s}"])
            if shift or roll:
                B.leg(s, hip, B.P[f"foot_{s}"], toe / np.linalg.norm(toe), B.cs_ref[f"foot_{s}"], cs)
            else:
                cs.update({f"{a}_{s}": B.cs_ref[f"{a}_{s}"] for a in ("thigh", "calf", "foot")})
            for a in ("thigh", "calf", "foot"):
                tracks[f"{a}_{s}"].append(qmul(qinv(cs[par[f"{a}_{s}"]]), cs[f"{a}_{s}"]))
            tracks[f"ball_{s}"].append(B.ball_local[s])
    out = {j: [[round(float(x), 7) for x in (q if q[3] >= 0 else -q)] for q in rows] for j, rows in tracks.items()}
    return {"tracks": out, "positions": {"pelvis": [[round(float(x), 4) for x in p] for p in pos]}, "duration_s": T}
