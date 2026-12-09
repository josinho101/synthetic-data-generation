"""Hands on the head: both palms and all fingers rest on this person's own head (pose_solve.pose_tracks, bake.yaml
pose_solve.head_contact), instead of one fixed wrist position for everybody, which put the hands up to 8 cm into the head.

The first hand lies on the head. The second lies beside it with its fingers over the first hand's fingers, as people clasp
their hands on the head; its surface is the head plus the first hand. For each hand:
  1. the palm is laid parallel to the surface at `palm`, its fingers pointing over `tips`, and moved out until no point of
     the palm is closer than clearance_cm;
  2. every finger starts stretched and closes with all its joints together until it touches; then its outer joints go on
     until they touch as well.
Distances are measured with the real hand vertices (Unreal's posed body mesh), moved with the bones.

Surface = radius around the head's centre per direction (Surface): the head is star-shaped from its centre, which makes
inside / outside a comparison of two lengths. Hair (cards) adds a share of its height above the skin: the hands
press it down.
The idle keeps breathing and swaying during the pose, which moves the head against the shoulders by up to a centimetre: the
arms are solved again along the clip (every few keys) so the hands stay where they are on the head.
Everything in Unreal world space, cm: +X = the character's left, +Y = front, +Z = up."""

import math

import numpy as np

from .pose_solve import ANCHORS, P, q_to_m, qinv, m_to_q, qmul

DIGITS = ("index", "middle", "ring", "pinky")


def finger_joints(s: str) -> list:
    return [f"{f}_metacarpal_{s}" for f in DIGITS] + [f"{f}_{n}_{s}" for f in ("thumb", *DIGITS) for n in ("01", "02", "03")]


def _unit(v):
    v = np.asarray(v, float)
    return v / np.linalg.norm(v)


def _about(axis, deg):
    """3x3 rotation by deg about a unit axis."""
    x, y, z = axis
    a = math.radians(deg)
    k = np.array([[0, -z, y], [z, 0, -x], [-y, x, 0]])
    return np.eye(3) + math.sin(a) * k + (1 - math.cos(a)) * k @ k


class Surface:
    """Outer radius around `centre` by direction."""

    def __init__(self, centre, skin, hair=None, hair_max_cm: float = 2.5, spread_deg: float = 4.0,
                 hair_share: float = 1.0):
        from scipy.spatial import cKDTree
        self.c = np.asarray(centre, float)
        self.chord = 2 * math.sin(math.radians(spread_deg) / 2)
        d = np.asarray(skin, float) - self.c
        self.r = np.linalg.norm(d, axis=1)
        self.dirs = d / self.r[:, None]
        self.tree = cKDTree(self.dirs)
        if hair is not None and len(hair):
            h = np.asarray(hair, float) - self.c
            hr = np.linalg.norm(h, axis=1)
            hd = h / hr[:, None]
            base = self.radius(self.c + h)
            tree = cKDTree(hd)
            near = tree.query_ball_point(self.dirs, 2 * self.chord)
            lift = np.array([np.percentile(hr[i] - base[i], 70) if len(i) >= 4 else 0.0 for i in near])
            self.r = self.r + hair_share * np.clip(lift, 0.0, hair_max_cm)

    def radius(self, x) -> np.ndarray:
        d = np.asarray(x, float) - self.c
        d = d / np.linalg.norm(d, axis=1, keepdims=True)
        dist, i = self.tree.query(d, k=6)
        w = 1.0 / (dist + 1e-3)
        return (self.r[i] * w).sum(1) / w.sum(1)

    def gap(self, x) -> np.ndarray:
        """Distance outside the surface along the radius (negative = inside)."""
        return np.linalg.norm(np.asarray(x, float) - self.c, axis=1) - self.radius(x)

    def point(self, d) -> np.ndarray:
        d = _unit(d)
        return self.c + d * self.radius((self.c + d)[None])[0]

    def normal(self, d, reach_cm: float = 4.0) -> np.ndarray:
        """Outward normal of the plane through the surface around a direction (averaged over a palm)."""
        d = _unit(d)
        u = _unit(np.cross(d, [0.0, 1.0, 0.0] if abs(d[1]) < 0.9 else [1.0, 0.0, 0.0]))
        v = np.cross(d, u)
        a = reach_cm / self.radius((self.c + d)[None])[0]
        ring = np.array([self.point(d + a * (math.cos(t) * u + math.sin(t) * v)) for t in np.linspace(0, 2 * math.pi, 16, False)])
        n = np.linalg.svd(ring - ring.mean(0))[2][2]
        return n if n @ d > 0 else -n

    def plus(self, points) -> "Surface":
        """This surface with other points on it (the first hand), filled in between them."""
        from scipy.spatial import cKDTree
        out = Surface.__new__(Surface)
        out.c, out.chord = self.c, self.chord
        d = np.asarray(points, float) - self.c
        r = np.linalg.norm(d, axis=1)
        t = cKDTree(d / r[:, None])
        fine = np.concatenate([self.dirs, d / r[:, None]])
        base = np.concatenate([self.r, self.radius(points)])
        near = t.query_ball_point(fine, 2 * math.sin(math.radians(1.8) / 2))
        out.r = np.array([max(b, r[i].max()) if i else b for b, i in zip(base, near)])
        out.dirs = fine
        out.tree = cKDTree(fine)
        return out


class Hand:
    """One hand's vertices bound to its bones at the stand (blend of the nearest bones)."""

    def __init__(self, skel: dict, body, s: str, step: int = 3):
        W = skel["world_t0"]
        self.s, self.joints = s, [f"hand_{s}"] + finger_joints(s)
        self.parent = {j: skel["parents"][j] for j in self.joints}
        self.R0 = {j: q_to_m(W[j][3:]) for j in self.joints}
        self.p0 = {j: np.array(W[j][:3], float) for j in self.joints}
        wrist, elbow = self.p0[f"hand_{s}"], np.array(W[f"lowerarm_{s}"][:3], float)
        ax = _unit(wrist - elbow)
        body = np.asarray(body, float)
        sel = ((body - wrist) @ ax > 0.5) & (np.linalg.norm(body - wrist, axis=1) < 24.0)
        x = body[sel][::step]
        self.index = np.flatnonzero(sel)[::step]                  # these vertices in `body`
        kids = {j: [k for k in self.joints if self.parent[k] == j] for j in self.joints}
        dist = []
        for j in self.joints:
            a = self.p0[j]
            if j == f"hand_{s}":
                b = self.p0[f"middle_metacarpal_{s}"]
            elif kids[j]:
                b = self.p0[kids[j][0]]
            else:                                                 # finger tip: on along the last bone
                b = a + 1.15 * (a - self.p0[self.parent[j]])
            t = np.clip((x - a) @ (b - a) / ((b - a) @ (b - a)), 0, 1)
            dist.append(np.linalg.norm(x - (a + t[:, None] * (b - a)), axis=1))
        dist = np.array(dist).T
        w = 1.0 / np.maximum(dist, 0.15) ** 6
        self.w = w / w.sum(1, keepdims=True)
        self.x = x
        self.main = np.array(self.joints)[self.w.argmax(1)]

    def world(self, R_hand, p_hand, turn: dict) -> dict:
        """{joint: (R, p)} with the hand placed and the joints in `turn` rotated by their 3x3 (in the hand's own axes)."""
        h = f"hand_{self.s}"
        out = {h: (R_hand, np.asarray(p_hand, float))}
        for j in self.joints[1:]:
            q = self.parent[j]
            Rq, pq = out[q]
            loc = self.R0[q].T @ self.R0[j]
            p = pq + Rq @ self.R0[q].T @ (self.p0[j] - self.p0[q])
            R = Rq @ loc
            if j in turn:
                T = R_hand @ turn[j] @ R_hand.T
                R = T @ R
            out[j] = (R, p)
        return out

    def points(self, world: dict, which=None) -> np.ndarray:
        sel = slice(None) if which is None else which
        x, w = self.x[sel], self.w[sel]
        out = np.zeros_like(x)
        for k, j in enumerate(self.joints):
            R, p = world[j]
            out += w[:, k:k + 1] * ((x - self.p0[j]) @ self.R0[j] @ R.T + p)
        return out


def rest_on(hand: Hand, surface: Surface, R_hand, palm_dir, normal, cfg: dict) -> dict:
    """Wrist position and finger turns of a hand whose orientation is given, resting on the surface."""
    s, h = hand.s, f"hand_{hand.s}"
    clear = float(cfg.get("clearance_cm", 0.25))
    is_palm = np.array([j == h or "metacarpal" in j for j in hand.main])
    centre0 = 0.5 * (hand.p0[h] + hand.p0[f"middle_01_{s}"])
    M = R_hand @ hand.R0[h].T
    p = surface.point(palm_dir) + 2.0 * normal - M @ (centre0 - hand.p0[h])
    step_out = 0.0
    for _ in range(40):                                           # palm: out (or in) along the normal until it just touches
        g = surface.gap(hand.points(hand.world(R_hand, p, {}), is_palm)).min()
        if abs(g - clear) < 0.02:
            break
        p = p + (clear - g) * normal
    Rh = R_hand
    for _ in range(12):
        turn, ok = {}, True
        for f in ("middle", "ring", "index", "pinky", "thumb"):
            chain = [f"{f}_{n}_{s}" for n in ("01", "02", "03")]
            base = hand.world(Rh, p, {})
            bone = _unit(base[chain[1]][1] - base[chain[0]][1])
            axis = _unit(np.cross(bone, -normal))                 # positive = closes towards the surface
            local_axis = Rh.T @ axis
            thumb = f == "thumb"
            lo, hi = cfg.get("thumb_range_deg", [-40, 20]) if thumb else cfg.get("finger_range_deg", [-35, 60])
            share = [1.0, 0.4, 0.3] if thumb else cfg.get("finger_share", [1.0, 0.9, 0.6])
            start = [lo, -8.0, -8.0] if thumb else [lo, -20.0, -12.0]
            last = [hi, 25.0, 25.0] if thumb else [hi, 60.0, 45.0]
            ang = dict(zip(chain, start))
            whole = np.isin(hand.main, chain)

            def free(angles, part):
                trial = {**turn, **{c: _about(local_axis, v) for c, v in angles.items()}}
                return surface.gap(hand.points(hand.world(Rh, p, trial), part)).min() >= clear
            if not free(ang, whole):
                ok = False
            for x in np.arange(0.0, 110.0, 1.5):                  # all joints together, like a relaxed closing hand ...
                trial = {c: min(a0 + x * q, l) for c, a0, q, l in zip(chain, start, share, last)}
                if not free(trial, whole):
                    break
                ang = trial
            for k in (2, 1, 2):                                   # ... then the outer joints until they touch as well
                part = np.isin(hand.main, chain[k:])
                while ang[chain[k]] + 1.0 <= last[k] and free({**ang, chain[k]: ang[chain[k]] + 1.0}, part):
                    ang[chain[k]] += 1.0
            turn.update({c: _about(local_axis, ang[c]) for c in chain})
            turn.setdefault("deg", {})[f] = [round(float(ang[c]), 1) for c in chain]
        deg = turn.pop("deg")
        if ok:
            break
        p = p + 0.15 * normal
        step_out += 0.15
    w = hand.world(Rh, p, turn)
    x = hand.points(w)
    g = surface.gap(x)
    return {"wrist": p, "turn": turn, "points": x, "world": w, "deg": deg, "palm_lift_cm": round(step_out, 2),
            "min_gap_cm": round(float(g.min()), 2),
            "tip_gap_cm": {f: round(float(g[hand.main == f"{f}_03_{s}"].min()), 2) for f in ("thumb", *DIGITS)}}


def head_surface(skel: dict, face_rest, head_rest, hair_rest=None, cfg: dict = None) -> Surface:
    """Head of the standing body: the rest capture of the face (and hair) moved with the head joint."""
    R0, p0 = q_to_m(head_rest[3:]), np.array(head_rest[:3], float)
    head = skel["world_t0"]["head"]
    R1, p1 = q_to_m(head[3:]), np.array(head[:3], float)
    move = lambda x: (np.asarray(x, float) - p0) @ R0 @ R1.T + p1     # noqa: E731
    f = move(face_rest)
    f = f[f[:, 2] > p1[2] - 1.0]
    top = f[f[:, 2] > p1[2] + 4.0]
    centre = np.array([0.5 * (top[:, 0].min() + top[:, 0].max()), 0.5 * (top[:, 1].min() + top[:, 1].max()), p1[2] + 5.0])
    hair = move(hair_rest) if hair_rest is not None and len(hair_rest) else None
    cfg = cfg or {}
    return Surface(centre, f, hair, float(cfg.get("hair_max_cm", 2.5)), hair_share=float(cfg.get("hair_share", 0.3)))


def at_key(skel: dict, k: int) -> dict:
    """The recorded skeleton at key k of the idle (world_t0 = that moment): joints with idle_local turn, all keep their bone
    offsets."""
    W, par, loc = skel["world_t0"], skel["parents"], skel["idle_local"]
    out, todo = {}, list(W)
    while todo:
        rest = []
        for j in todo:
            q = par.get(j)
            if q not in W:
                out[j] = (q_to_m(W[j][3:]), np.array(W[j][:3], float))
            elif q in out:
                Rq0 = q_to_m(W[q][3:])
                Rq, pq = out[q]
                turn = q_to_m(loc[j][k]) if j in loc else Rq0.T @ q_to_m(W[j][3:])
                out[j] = (Rq @ turn, pq + Rq @ Rq0.T @ (np.array(W[j][:3], float) - np.array(W[q][:3], float)))
            else:
                rest.append(j)
        if len(rest) == len(todo):
            raise ValueError(f"joints without a recorded parent: {rest[:3]}")
        todo = rest
    return dict(skel, world_t0={j: [*p, *m_to_q(R)] for j, (R, p) in out.items()})


def follow(skel: dict, pose: dict, ends: dict, k: int, solve_pose_on) -> dict:
    """Arm rotations at key k that keep the hands of `ends` (solved at key 0) on the pose's anchor (head, pelvis)."""
    now = at_key(skel, k)
    joint = ANCHORS[pose.get("anchor", "Head")]
    (R0, p0), (R1, p1) = (_place(s["world_t0"][joint]) for s in (skel, now))
    M = R1 @ R0.T
    spec = {}
    for side, e in ends.items():
        turn = lambda v: (P @ M @ P @ np.asarray(v, float)).tolist()     # noqa: E731  (library frame)
        spec[side] = dict(e, wrist_cm=turn(e["wrist_cm"]), fingers=turn(e["fingers"]), palm=turn(e["palm"]))
    return solve_pose_on(now, {**pose, **spec})


def _place(v):
    return q_to_m(v[3:]), np.array(v[:3], float)


def solve(skel: dict, pose: dict, body, surface: Surface, cfg: dict, solve_pose) -> dict:
    """-> {"pose", "pre": {joint: Unreal local quaternion}, "report"}: the resting pose and the hands just before contact.
    solve_pose(pose) is pose_solve.solve_pose for a pose whose wrist_cm are final (library frame)."""
    first = cfg.get("first", "left")
    anchor = np.array(skel["world_t0"]["head"][:3], float)
    hands = {"left": Hand(skel, body, "l"), "right": Hand(skel, body, "r")}
    tips, palm = np.array(cfg.get("tips", [0.0, -0.5, 0.87]), float), np.array(cfg.get("palm", [0.72, -0.48, 0.6]), float)
    spec, placed, rep, surf = {}, {}, {}, surface
    for side in (first, "right" if first == "left" else "left"):
        sg = np.array([1.0 if side == "left" else -1.0, 1.0, 1.0])
        d, t = _unit(palm * sg), _unit(tips * sg)
        n = surface.normal(d)
        along = surface.point(t) - surface.point(d)
        along = _unit(along - n * (along @ n))
        base = dict(pose["left"], elbow=(np.array(pose["left"].get("elbow", [1, 0, 0])) * [sg[0], 1, 1]).tolist())

        def one(w, base=base, along=along, n=n):                  # this hand's pose with the wrist at w
            return dict(base, wrist_cm=(P @ (np.asarray(w) - anchor)).tolist(), fingers=(P @ along).tolist(),
                        palm=(P @ -n).tolist())
        guess = surface.point(d) + 2.0 * n - 5.0 * along
        spec[side] = one(guess)
        both = {**pose, "left": spec.get("left", spec[side]), "right": spec.get("right", spec[side])}
        R = hand_rotation(skel, solve_pose(both), hands[side].s)
        placed[side] = rest_on(hands[side], surf, R, d, n, cfg)
        placed[side]["R"], placed[side]["normal"], placed[side]["one"] = R, n, one
        spec[side] = one(placed[side]["wrist"])
        surf = surface.plus(placed[side]["points"])
        rep[side] = {k: placed[side][k] for k in ("deg", "palm_lift_cm", "min_gap_cm", "tip_gap_cm")}
    lift = float(cfg.get("approach_cm", 6.0))
    out = {"report": rep, "ends": {}}
    for name, off in (("pose", 0.0), ("pre", lift)):
        ends = {side: placed[side]["one"](placed[side]["wrist"] + (off * (1.0 if side == first else 1.5)) * placed[side]["normal"])
                for side in spec}
        out["ends"][name] = ends
        q = dict(solve_pose({**pose, **ends}))
        for side, hd in hands.items():
            s = hd.s
            R, pos = hand_transform(skel, q, s)
            if name == "pose":
                rep[side]["wrist_error_cm"] = round(float(np.linalg.norm(pos - placed[side]["wrist"])), 2)
            turn = {j: m for j, m in placed[side]["turn"].items()}
            if name == "pre":                                     # almost straight fingers until the palm arrives
                turn = {j: q_to_m(_part(m_to_q(m), 0.35)) for j, m in turn.items()}
            w = hd.world(R, pos, turn)
            for j in hd.joints[1:]:
                q[j] = qmul(qinv(m_to_q(w[hd.parent[j]][0])), m_to_q(w[j][0]))
        out[name] = q
    return out


def contact_tracks(skel: dict, pose: dict, via: dict, solved: dict, timing: dict, cfg: dict, solve_pose_on=None) -> dict:
    """Authoring spec of the pose clip (like pose_solve.pose_tracks): every joint runs through idle -> via (arms out, hands
    up) -> just before contact -> resting, in one movement without stops, and back the same way."""
    from scipy.interpolate import PchipInterpolator

    from .pose_solve import slerp, smooth
    fps, n = float(skel.get("anim_fps", 30.0)), int(skel["idle_keys"])
    up, hold, down = (float(timing[k]) for k in ("arms_up_s", "hold_s", "arms_down_s"))
    if up + hold + down > (n - 1) / fps:
        raise ValueError(f"pose phases {up + hold + down:.1f} s longer than the idle ({(n - 1) / fps:.1f} s)")
    at_via, at_pre = cfg.get("via_at", 0.45), cfg.get("pre_at", 0.82)
    # the arms follow the head: solved every `every` keys, in between blended
    last, every = min(n - 1, int(math.ceil((up + hold + down) * fps))), int(cfg.get("follow_keys", 8))
    keys = sorted({*range(0, last + 1, every), last})
    arm = {name: {k: follow(skel, pose, solved["ends"][name], k, solve_pose_on) if solve_pose_on else {} for k in keys}
           for name in ("pre", "pose")}

    def at(name, j, k):
        if j not in arm[name][keys[0]]:
            return np.asarray(solved[name][j], float)             # fingers: the same on the moving hand
        i = min(int(np.searchsorted(keys, min(k, last), side="right")) - 1, len(keys) - 2)
        a, b = keys[i], keys[i + 1]
        return slerp(arm[name][a][j], arm[name][b][j], (min(k, last) - a) / (b - a))
    tracks = {}
    for j in solved["pose"]:
        idle = np.array(skel["idle_local"][j], float)
        mid = np.asarray(via.get(j, idle[0]), float)
        rows = []
        for k in range(n):
            t = k / fps
            p = t / up if t < up else (1.0 if t < up + hold else max(0.0, 1.0 - (t - up - hold) / down))
            knots = [idle[k], mid, at("pre", j, k), at("pose", j, k)]
            for i in range(1, 4):                                 # q and -q are the same rotation: the shorter way
                if np.dot(knots[i - 1], knots[i]) < 0:
                    knots[i] = -knots[i]
            q = PchipInterpolator([0.0, at_via, at_pre, 1.0], np.array(knots))(smooth(p))
            rows.append([round(float(v), 7) for v in q / np.linalg.norm(q)])
        tracks[j] = rows
    return {"tracks": tracks, "phases_s": {"up": [0.0, up], "hold": [up, up + hold], "down": [up + hold, up + hold + down]}}


def hair_points(raw_dir, face) -> np.ndarray:
    """Vertices of the hair cards (the groom used by this character) in Unreal space, or None (no cards: painted hair)."""
    import json
    from pathlib import Path

    from .compose import _groom_cards_usd, read_mesh
    report = json.loads((Path(raw_dir) / "make_report.json").read_text())
    groom = next((g["groom"] for slot, g in (report.get("groom_atlases") or {}).items() if slot.lower() == "hair"), None)
    out = [np.asarray(read_mesh(Path(raw_dir) / rel)["points"], float) for rel in (_groom_cards_usd(report, groom) if groom else [])]
    if not out:
        return None
    x = np.concatenate(out)
    top = np.asarray(face)[np.asarray(face)[:, 2] > np.asarray(face)[:, 2].max() - 12.0]
    flip = [np.linalg.norm((x * [1, s, 1]).mean(0)[:2] - top.mean(0)[:2]) for s in (1, -1)]
    return x * [1, 1 if flip[0] <= flip[1] else -1, 1]            # USD mirrors Unreal's Y


def _part(q, share):
    from .pose_solve import slerp
    return slerp(np.array([0.0, 0.0, 0.0, 1.0]), q, share)


def hand_transform(skel: dict, local: dict, s: str):
    """World (R, p) of a hand from the solved local rotations of the arm chain."""
    W, par = skel["world_t0"], skel["parents"]
    chain = [f"clavicle_{s}", f"upperarm_{s}", f"lowerarm_{s}", f"hand_{s}"]
    q0 = par[chain[0]]
    R, p = q_to_m(W[q0][3:]), np.array(W[q0][:3], float)
    prev = q0
    for j in chain:
        Rp0 = q_to_m(W[prev][3:])
        p = p + R @ Rp0.T @ (np.array(W[j][:3], float) - np.array(W[prev][:3], float))
        R = R @ (q_to_m(local[j]) if j in local else Rp0.T @ q_to_m(W[j][3:]))
        prev = j
    return R, p


def hand_rotation(skel: dict, local: dict, s: str):
    return hand_transform(skel, local, s)[0]
