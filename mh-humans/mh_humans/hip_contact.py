"""Hands on the hips as for a chest PA: the backs of both hands rest on this person's own clothed hips, elbows out and
forward, fingers pointing back and down in a relaxed curl (bake.yaml pose_solve.hip_contact).

The earlier pose placed only the wrist joint beside the hip: the hand stood off the body with the fingers of the idle.
Here, for each hand:
  1. candidates: places on the side of the hip, finger directions (down .. back) and elbow directions. The arm IK is solved
     for each with the back of the hand parallel to the surface. The winner bends the wrist least, like a person who lets
     the arm choose: past max_wrist_deg costs much more, and so does an elbow behind the shoulder;
  2. the hand is moved along the surface normal until its back touches (clearance_cm), with the real hand vertices;
  3. the fingers curl towards the palm (away from the body) by curl_deg, more towards the little finger.
Surface (Trunk): outer radius around the vertical axis through the pelvis by angle and height, from the rest capture of the
outfit, plus the thickness the garments gain later (bake.py inflate). The stand holds the pelvis and legs in the rest pose,
so the rest capture is in place. Tracks, approach and breathing: head_contact.contact_tracks.
Unreal world space, cm: +X = the character's left, +Y = front, +Z = up."""

import itertools
import math

import numpy as np

from .head_contact import DIGITS, Hand, _about, _part, _unit, hand_transform
from .pose_solve import P, m_to_q, q_to_m, qinv, qmul, slerp


class Trunk:
    """Outer horizontal radius of the clothed hips and waist around `axis` (x, y) by angle and height."""

    D_ANG, D_Z = 6.0, 1.5                                         # grid step: deg, cm

    def __init__(self, points, centre, thickness_cm: float = 0.0, below_cm: float = 26.0, above_cm: float = 24.0,
                 gap_cm: float = 2.5):
        from scipy.ndimage import gaussian_filter
        self.c = np.asarray(centre, float)
        x = np.asarray(points, float) - self.c
        x = x[(x[:, 2] > -below_cm) & (x[:, 2] < above_cm)]
        nz, na = int((below_cm + above_cm) / self.D_Z) + 1, int(360 / self.D_ANG)
        self.z0 = -below_cm
        iz = np.round((x[:, 2] - self.z0) / self.D_Z).astype(int)
        keep = np.zeros(len(x), bool)
        for k in range(nz):                                       # sleeves and hands further out: cut at the first gap
            for sg in (1.0, -1.0):
                i = np.where((iz == k) & (sg * x[:, 0] >= 0))[0]
                i = i[np.argsort(sg * x[i, 0])]
                d = np.where(np.diff(np.abs(x[i, 0])) > gap_cm)[0]
                d = d[np.abs(x[i[d], 0]) > 8.0] if len(d) else d   # sparse rows near the middle are no gap
                keep[i[:d[0] + 1] if len(d) else i] = True
        x, iz = x[keep], iz[keep]
        r = np.hypot(x[:, 0], x[:, 1])
        ia = np.round(np.degrees(np.arctan2(x[:, 1], x[:, 0])) / self.D_ANG).astype(int) % na
        g = np.zeros((nz, na))
        np.maximum.at(g, (iz, ia), r)
        w = (g > 0).astype(float)
        if not w.any():
            raise ValueError("no clothed surface around the pelvis")
        mode, s = ("nearest", "wrap"), 0.8
        fill = g.copy()
        for wide in (1.0, 2.0, 4.0):                              # empty cells from their neighbours
            den = gaussian_filter(w, wide, mode=mode)
            est = gaussian_filter(g * w, wide, mode=mode) / np.maximum(den, 1e-9)
            fill = np.where((fill <= 0) & (den > 1e-3), est, fill)
        fill = np.where(fill <= 0, np.median(r), fill)
        self.r = np.maximum(gaussian_filter(fill, s, mode=mode), fill - 0.3) + thickness_cm

    def _rad(self, ang_deg, z):
        from scipy.ndimage import map_coordinates
        nz = self.r.shape[0]
        return map_coordinates(np.c_[self.r, self.r[:, :1]],
                               [np.clip((np.asarray(z) - self.z0) / self.D_Z, 0, nz - 1),
                                (np.asarray(ang_deg) % 360.0) / self.D_ANG], order=1, mode="nearest")

    def point(self, ang_deg: float, z: float) -> np.ndarray:
        """Surface point; angle from the character's left (0) towards the front (90), z relative to the pelvis."""
        r = float(self._rad([ang_deg], [z])[0])
        a = math.radians(ang_deg)
        return self.c + [r * math.cos(a), r * math.sin(a), z]

    def normal(self, ang_deg: float, z: float, reach_cm: float = 3.5) -> np.ndarray:
        da = math.degrees(reach_cm / 15.0)
        u = self.point(ang_deg + da, z) - self.point(ang_deg - da, z)
        v = self.point(ang_deg, z + reach_cm) - self.point(ang_deg, z - reach_cm)
        n = _unit(np.cross(u, v))
        return n if n @ (self.point(ang_deg, z) - self.c - [0, 0, z]) > 0 else -n

    def gap(self, x) -> np.ndarray:
        """Distance outside the surface (negative = inside): radial distance x the slope of the outline."""
        d = np.asarray(x, float) - self.c
        ang, r = np.degrees(np.arctan2(d[:, 1], d[:, 0])), np.hypot(d[:, 0], d[:, 1])
        rs = self._rad(ang, d[:, 2])
        slope = (self._rad(ang + 5, d[:, 2]) - self._rad(ang - 5, d[:, 2])) / (2 * math.radians(5)) / np.maximum(rs, 1e-6)
        return (r - rs) / np.sqrt(1 + slope ** 2)


def wrist_angles(R_hand, wrist, elbow, hand: Hand) -> dict:
    """Bend between forearm and hand (deg): total, flexion (+ towards the palm) and sideways."""
    s, h = hand.s, f"hand_{hand.s}"
    M = R_hand @ hand.R0[h].T
    along = _unit(M @ (hand.p0[f"middle_01_{s}"] - hand.p0[h]))
    across = M @ (hand.p0[f"index_01_{s}"] - hand.p0[f"pinky_01_{s}"])
    palm = _unit(np.cross(along, across)) * palm_sign(hand)
    side = np.cross(palm, along)
    f = _unit(np.asarray(wrist, float) - elbow)
    return {"bend": math.degrees(math.acos(np.clip(f @ along, -1, 1))),
            "flexion": math.degrees(math.atan2(-(f @ palm), f @ along)), "side": math.degrees(math.asin(np.clip(f @ side, -1, 1)))}


def palm_sign(hand: Hand) -> float:
    """Unreal's axes are left-handed: the sign that makes cross(along, across) point out of the palm, from the thumb,
    which lies on the palm's side of the hand."""
    s, h = hand.s, f"hand_{hand.s}"
    along = _unit(hand.p0[f"middle_01_{s}"] - hand.p0[h])
    n = np.cross(along, hand.p0[f"index_01_{s}"] - hand.p0[f"pinky_01_{s}"])
    return 1.0 if n @ (hand.p0[f"thumb_02_{s}"] - hand.p0[f"index_metacarpal_{s}"]) > 0 else -1.0


def curl(hand: Hand, R_hand, p, palm, cfg: dict) -> dict:
    """{joint: 3x3 in the hand's axes}: fingers closed towards the palm from the idle's hand by curl_deg per joint."""
    base, out = hand.world(R_hand, p, {}), {}
    deg, more = cfg.get("curl_deg", [12.0, 16.0, 8.0]), cfg.get("curl_by_finger", {})
    for f in ("thumb", *DIGITS):
        chain = [f"{f}_{n}_{hand.s}" for n in ("01", "02", "03")]
        axis = _unit(np.cross(_unit(base[chain[1]][1] - base[chain[0]][1]), palm))
        for j, a in zip(chain, deg):
            out[j] = _about(R_hand.T @ axis, a * float(more.get(f, 1.0)))
    return out


def rest_back(hand: Hand, trunk: Trunk, R_hand, at, normal, cfg: dict) -> dict:
    """Wrist position and finger turns of a hand whose back touches the trunk at `at`."""
    s, h = hand.s, f"hand_{hand.s}"
    clear = float(cfg.get("clearance_cm", 0.2))
    back = np.array([j == h or "metacarpal" in j for j in hand.main])
    M = R_hand @ hand.R0[h].T
    p = at + 2.0 * normal - M @ (0.5 * (hand.p0[h] + hand.p0[f"middle_01_{s}"]) - hand.p0[h])
    turn = curl(hand, R_hand, p, normal, cfg)                     # the palm faces out, along the normal
    for _ in range(40):
        g = float(trunk.gap(hand.points(hand.world(R_hand, p, turn))).min())
        if abs(g - clear) < 0.02:
            break
        p = p + (clear - g) * normal
    x = hand.points(hand.world(R_hand, p, turn))
    gap = trunk.gap(x)
    return {"wrist": p, "turn": turn, "min_gap_cm": round(float(gap.min()), 2),
            "back_gap_cm": round(float(np.percentile(gap[back], 10)), 2)}


def solve(skel: dict, pose: dict, body, trunk: Trunk, cfg: dict, solve_pose) -> dict:
    """-> {"ends", "pose", "pre", "via", "report"} for head_contact.contact_tracks. solve_pose(pose) is
    pose_solve.solve_pose for a pose whose wrist_cm are final (library frame)."""
    anchor = np.array(skel["world_t0"]["pelvis"][:3], float)
    hands = {"left": Hand(skel, body, "l"), "right": Hand(skel, body, "r")}
    roll = {"forearm_roll_share": float(cfg["forearm_roll_share"])} if cfg.get("forearm_roll_share") is not None else {}
    limit = float(cfg.get("max_wrist_deg", 50.0))

    def spec(side, wrist, along, n, elbow):                       # `elbow` for the left arm, Unreal axes
        sg = np.array([1.0 if side == "left" else -1.0, 1.0, 1.0])
        return dict(wrist_cm=(P @ (np.asarray(wrist) - anchor)).tolist(), fingers=(P @ along).tolist(), palm=(P @ n).tolist(),
                    elbow=(P @ (np.asarray(elbow, float) * sg)).tolist(), **roll)

    def place(side, ang, z, down, elbow):
        a = ang if side == "left" else 180.0 - ang
        at, n = trunk.point(a, z), trunk.normal(a, z)
        d = math.radians(down)
        along = np.array([0.0, -math.cos(d), -math.sin(d)])       # 0 = straight back, 90 = straight down
        along = _unit(along - n * (along @ n))
        return at, n, along, spec(side, at + 2.5 * n - 5.0 * along, along, n, elbow)

    grid = list(itertools.product(cfg.get("angle_deg", [0, 12, 24]), cfg.get("height_cm", [2, 5, 8]),
                                  cfg.get("fingers_down_deg", [25, 40, 55, 70]),
                                  [[1.0, f, 0.0] for f in cfg.get("elbow_front", [0.3, 0.7])]))
    best = {}
    for c in grid:
        pl = {side: place(side, *c) for side in hands}
        q = solve_pose({**pose, "left": pl["left"][3], "right": pl["right"][3]})
        for side, hd in hands.items():
            R, w = hand_transform(skel, q, hd.s)
            e = elbow_position(skel, q, hd.s)
            ang = wrist_angles(R, w, e, hd)
            front = e[1] - skel["world_t0"][f"upperarm_{hd.s}"][1]
            cost = ang["bend"] + 4.0 * max(0.0, ang["bend"] - limit) + 1.0 * max(0.0, abs(ang["side"]) - 15.0) \
                + 4.0 * max(0.0, float(cfg.get("min_elbow_front_cm", 3.0)) - front)
            best.setdefault(side, []).append((cost, c))
    # both hands alike: the candidate with the lowest summed cost
    total = [a[0] + b[0] for a, b in zip(best["left"], best["right"])]
    c = grid[int(np.argmin(total))]
    rep, placed = {"choice": {"angle_deg": c[0], "height_cm": c[1], "fingers_down_deg": c[2], "elbow_front": c[3][1]}}, {}
    pl = {side: place(side, *c) for side in hands}
    ends = {side: pl[side][3] for side in hands}
    for _ in range(2):                                            # moving the wrist turns the solved hand a little
        q = solve_pose({**pose, **ends})
        for side, hd in hands.items():
            at, n, along, _s = pl[side]
            placed[side] = rest_back(hd, trunk, hand_transform(skel, q, hd.s)[0], at, n, cfg)
            ends[side] = spec(side, placed[side]["wrist"], along, n, c[3])
    lift, out = float(cfg.get("approach_cm", 5.0)), {"report": rep, "ends": {}}
    for name, off in (("pose", 0.0), ("pre", lift)):
        e2 = {side: spec(side, placed[side]["wrist"] + off * pl[side][1], pl[side][2], pl[side][1], c[3]) for side in hands}
        out["ends"][name] = e2
        q = dict(solve_pose({**pose, **e2}))
        for side, hd in hands.items():
            R, w = hand_transform(skel, q, hd.s)
            if name == "pose":
                ang = wrist_angles(R, w, elbow_position(skel, q, hd.s), hd)
                rep[side] = {k: placed[side][k] for k in ("min_gap_cm", "back_gap_cm")}
                rep[side].update({f"wrist_{k}_deg": round(v, 1) for k, v in ang.items()},
                                 wrist_error_cm=round(float(np.linalg.norm(w - placed[side]["wrist"])), 2),
                                 elbow=[round(float(v), 1) for v in elbow_position(skel, q, hd.s) - anchor])
            turn = {j: q_to_m(_part(m_to_q(m), 1.0 if name == "pose" else 0.6)) for j, m in placed[side]["turn"].items()}
            world = hd.world(R, w, turn)
            for j in hd.joints[1:]:
                q[j] = qmul(qinv(m_to_q(world[hd.parent[j]][0])), m_to_q(world[j][0]))
        out[name] = q
    out["via"] = {j: slerp(skel["idle_local"][j][0], v, 0.5) for j, v in out["pre"].items()}
    return out


def elbow_position(skel: dict, local: dict, s: str) -> np.ndarray:
    """World position of the elbow from the solved local rotations of the arm chain."""
    W = skel["world_t0"]
    prev = skel["parents"][f"clavicle_{s}"]
    R, p = q_to_m(W[prev][3:]), np.array(W[prev][:3], float)
    for j in (f"clavicle_{s}", f"upperarm_{s}", f"lowerarm_{s}"):
        Rp0 = q_to_m(W[prev][3:])
        p = p + R @ Rp0.T @ (np.array(W[j][:3], float) - np.array(W[prev][:3], float))
        R = R @ (q_to_m(local[j]) if j in local else Rp0.T @ q_to_m(W[j][3:]))
        prev = j
    return p
