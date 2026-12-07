"""Keeping a baked patient out of the room's objects (isaac/run_exam.py BakedPatient).

The patient's body is recorded vertex motion (baked_motion.py), so a physics engine cannot push it. The contacts are
solved before the visit is played instead: the exam rehearses all steps without rendering, and for that known motion

  1. route (plan_route): walks go round objects with the room a walking body needs at each height (feet, hanging hands,
     shoulders), not only the NavMesh agent's radius;
  2. arms (solve_arms): where a hand or arm would still touch something, shoulder and elbow turn away from it, starting
     before the contact and coming back after it.

The room is its collision geometry: one convex piece per collider prim (UsdPhysics.CollisionAPI, convex hull). PhysX checks
the result while the visit plays (run_exam.ContactMonitor). Pure numpy / scipy, no Isaac.
"""

import heapq
import math

import numpy as np


class Convex:
    """A convex piece: outward face planes n . x + d <= 0 inside."""

    def __init__(self, name: str, points):
        from scipy.spatial import ConvexHull
        pts = np.asarray(points, float)
        self.name = name
        self.lo, self.hi = pts.min(0), pts.max(0)
        self.points = pts
        if np.any(self.hi - self.lo < 1e-4):                       # flat: give it 1 mm
            pad = np.where(self.hi - self.lo < 1e-4, 5e-4, 0.0)
            pts = np.concatenate([pts - pad, pts + pad])
        eq = np.unique(np.round(ConvexHull(pts).equations, 6), axis=0)
        self.n, self.d = eq[:, :3], eq[:, 3]

    def distance(self, x: np.ndarray, home=None):
        """(signed distance [N], outward direction [N, 3]) of points: exact inside and beside a face, a little too small
        beside an edge or corner (safe side). home: a point the way out should lead towards (points inside leave by the face
        on that side unless another one is much nearer)."""
        s = x @ self.n.T + self.d
        k = s.argmax(1)
        if home is not None:
            inside = s[np.arange(len(x)), k] < 0
            if inside.any():
                u = home - x[inside]
                u /= np.maximum(np.linalg.norm(u, axis=1, keepdims=True), 1e-9)
                k[inside] = (s[inside] + 0.06 * (u @ self.n.T)).argmax(1)
        return s[np.arange(len(x)), k], self.n[k]


class Room:
    def __init__(self, pieces):
        self.pieces = list(pieces)
        self.lo = np.array([p.lo for p in self.pieces])
        self.hi = np.array([p.hi for p in self.pieces])

    def near(self, lo, hi, reach: float):
        return [self.pieces[i] for i in np.where(np.all((self.lo < hi + reach) & (self.hi > lo - reach), axis=1))[0]]

    def distance(self, x: np.ndarray, reach: float = 0.1, home=None):
        """(distance [N] (reach where nothing is nearer), direction [N, 3], piece index into the returned names)."""
        best, direction, who = np.full(len(x), reach), np.zeros((len(x), 3)), np.full(len(x), -1)
        names = []
        for p in self.near(x.min(0), x.max(0), reach):
            s, n = p.distance(x, home)
            m = s < best
            if m.any():
                best[m], direction[m], who[m] = s[m], n[m], len(names)
                names.append(p.name)
        return best, direction, who, names


# ---------------------------------------------------------------------------------------------------------------- route
def _outline(points):
    """Counter-clockwise 2D convex outline."""
    from scipy.spatial import ConvexHull
    p = np.asarray(points, float)[:, :2]
    if np.any(np.ptp(p, axis=0) < 1e-4):
        p = np.concatenate([p - 5e-4, p + 5e-4, p + [5e-4, -5e-4], p + [-5e-4, 5e-4]])
    return p[ConvexHull(p).vertices]


def outline_distance(outline: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Distance [N] of 2D points to a convex outline, negative inside."""
    a, b = outline, np.roll(outline, -1, 0)
    e = b - a
    t = np.clip(((x[:, None] - a) * e).sum(2) / np.maximum((e * e).sum(1), 1e-12), 0, 1)
    d = np.linalg.norm(x[:, None] - (a + t[..., None] * e), axis=2).min(1)
    inside = np.all(e[:, 0] * (x[:, None, 1] - a[:, 1]) - e[:, 1] * (x[:, None, 0] - a[:, 0]) >= 0, axis=1)
    return np.where(inside, -d, d)


class Clearance:
    """How much room a walking body lacks at a place on the floor. envelope: [(z0, z1, half width)], the body's half width
    by height while walking; the lack is half width + margin - distance to the nearest object in that height band, and 0
    where the body fits."""

    def __init__(self, room: Room, envelope, margin: float = 0.05):
        self.bands = []
        for z0, z1, half in envelope:
            outs = [(_outline(p.points), p.name) for p in room.pieces if p.hi[2] > z0 and p.lo[2] < z1]
            self.bands.append((half + margin, outs))

    def lack(self, x) -> np.ndarray:
        x = np.atleast_2d(np.asarray(x, float))
        worst = np.zeros(len(x))
        for r, outs in self.bands:
            for o, _ in outs:
                near = np.all((x > o.min(0) - r) & (x < o.max(0) + r), axis=1)
                if near.any():
                    worst[near] = np.maximum(worst[near], r - outline_distance(o, x[near]))
        return worst


def plan_route(points, clearance: Clearance, **kw):
    """grid_route, with tighter and tighter places allowed until there is a way. -> path or None."""
    for reach in (0.15, 0.22, 0.30, 0.38):
        path = grid_route(points, clearance, reach=reach, **kw)
        if path is not None:
            return path
    return None


def grid_route(points, clearance: Clearance, cell: float = 0.05, margin: float = 1.6, reach: float = 0.22) -> np.ndarray:
    """A way through the given floor points with room for the whole body: shortest path on a grid on which cells cost more
    the less room there is (and are closed where the lack exceeds `reach`), then rounded like an elastic band that objects
    push away. -> dense path [N, 2] (0.05 m), or None when a point cannot be reached."""
    from .baked_motion import resample
    pts = np.array([np.asarray(p, float)[:2] for p in points])
    lo, hi = pts.min(0) - margin, pts.max(0) + margin
    n = np.ceil((hi - lo) / cell).astype(int) + 1
    gx, gy = np.meshgrid(np.arange(n[0]), np.arange(n[1]), indexing="ij")
    centres = lo + cell * np.stack([gx.ravel(), gy.ravel()], 1)
    lack = clearance.lack(centres).reshape(n)
    cost = 1.0 + 60.0 * lack + 800.0 * lack ** 2
    closed = lack > reach
    steps = [(i, j, math.hypot(i, j)) for i in (-2, -1, 0, 1, 2) for j in (-2, -1, 0, 1, 2)
             if math.gcd(abs(i), abs(j)) == 1]
    whole = [pts[0]]
    for a, b in zip(pts, pts[1:]):
        s, g = (tuple(np.round((q - lo) / cell).astype(int)) for q in (a, b))
        open_, came, best = [(0.0, s)], {}, {s: 0.0}
        done = set()
        while open_:
            _, c = heapq.heappop(open_)
            if c in done:
                continue
            done.add(c)
            if c == g:
                break
            for i, j, d in steps:
                q = (c[0] + i, c[1] + j)
                if not (0 <= q[0] < n[0] and 0 <= q[1] < n[1]) or (closed[q] and q != g and c != s):
                    continue
                v = best[c] + d * 0.5 * (cost[c] + cost[q])
                if v < best.get(q, 1e18):
                    best[q], came[q] = v, c
                    heapq.heappush(open_, (v + math.hypot(q[0] - g[0], q[1] - g[1]), q))
        if g not in done:
            return None
        back = [g]
        while back[-1] != s:
            back.append(came[back[-1]])
        whole += [lo + cell * np.array(c) for c in back[::-1][1:-1]] + [b]
    path = resample(whole, 0.1)
    h = 0.01
    ends = path[[0, -1]].copy()
    for k in range(240):                                          # pushes shrink, so a gap with two sides settles
        ext = np.concatenate([2 * path[:1] - path[1:2], path, 2 * path[-1:] - path[-2:-1]])
        pull = 0.5 * (ext[:-2] + ext[2:]) - path                   # shorter
        pe = np.concatenate([pull[:1], pull, pull[-1:]])
        bend = pull - 0.5 * (pe[:-2] + pe[2:])                    # rounder
        l0 = clearance.lack(path)
        push = np.zeros_like(path)
        tight = l0 > 0
        if tight.any():
            m = path[tight]
            g = np.stack([clearance.lack(m + [h, 0]) - clearance.lack(m - [h, 0]),
                          clearance.lack(m + [0, h]) - clearance.lack(m - [0, h])], 1) / (2 * h)
            push[tight] = -g * np.minimum(l0[tight, None], 0.02 * (1 - k / 260))
        path = path + 0.08 * pull + 0.3 * bend + push            # explicit steps: stable below ~0.5 for bend
        path[[0, -1]] = ends
    return resample(path)


# ----------------------------------------------------------------------------------------------------------------- arms
ARM_JOINTS = ("upperarm", "lowerarm", "hand")


def arm_part(joint: str):
    """(side "l" | "r", "upper" | "fore") of a skeleton joint (Z-Anatomy or MetaHuman name), or None."""
    leaf = joint.split("/")[-1].lower()
    side = leaf.rsplit("_", 1)[-1]
    if side not in ("l", "r"):
        return None
    if leaf.startswith(("humerus", "upperarm")):
        return side, "upper"
    if leaf.startswith(("radius", "ulna", "carpus", "metacarpal", "lowerarm", "hand_", "wrist")) or "phalanx" in leaf and \
            "hand" in leaf:
        return side, "fore"
    return None


def _rot(v: np.ndarray) -> np.ndarray:
    """Rotation matrices [..., 3, 3] of rotation vectors."""
    a = np.linalg.norm(v, axis=-1)[..., None, None]
    k = v / np.maximum(a[..., 0], 1e-12)
    z = np.zeros(k.shape[:-1])
    K = np.stack([np.stack([z, -k[..., 2], k[..., 1]], -1), np.stack([k[..., 2], z, -k[..., 0]], -1),
                  np.stack([-k[..., 1], k[..., 0], z], -1)], -2)
    return np.eye(3) + np.sin(a) * K + (1 - np.cos(a)) * (K @ K)


def arm_transforms(theta, shoulder, elbow, wrist, bend_axis):
    """(upper [.., 4, 4], fore [.., 4, 4]): the arm turned by theta [.., 4] = rotation vector at the shoulder, then a bend
    (rad) at the elbow about bend_axis."""
    theta, shoulder, elbow = (np.asarray(v, float) for v in (theta, shoulder, elbow))
    R = _rot(theta[..., :3])
    up = np.zeros(theta.shape[:-1] + (4, 4))
    up[..., 3, 3] = 1.0
    fore = up.copy()
    up[..., :3, :3] = R
    up[..., :3, 3] = shoulder - np.einsum("...ij,...j->...i", R, shoulder)
    Q = R @ _rot(theta[..., 3:4] * np.asarray(bend_axis, float))
    e = np.einsum("...ij,...j->...i", R, elbow) + up[..., :3, 3]
    fore[..., :3, :3] = Q
    fore[..., :3, 3] = e - np.einsum("...ij,...j->...i", Q, elbow)
    return up, fore


def bend_axis(shoulder, elbow, wrist):
    """Axis about which the elbow bends further (positive angle), from the arm itself; a straight arm bends to the front
    (-Y)."""
    a, b = np.asarray(elbow) - shoulder, np.asarray(wrist) - elbow
    n = np.cross(a, b)
    l = np.linalg.norm(n, axis=-1, keepdims=True)
    side = np.cross(a, np.broadcast_to([0.0, -1.0, 0.0], a.shape))
    side /= np.maximum(np.linalg.norm(side, axis=-1, keepdims=True), 1e-9)
    return np.where(l > 1e-3, n / np.maximum(l, 1e-9), side)


def elbow_bend(shoulder, elbow, wrist):
    """How far the elbow is bent (rad, 0 = straight)."""
    a, b = np.asarray(elbow) - shoulder, np.asarray(wrist) - elbow
    c = (a * b).sum(-1) / np.maximum(np.linalg.norm(a, axis=-1) * np.linalg.norm(b, axis=-1), 1e-9)
    return np.arccos(np.clip(c, -1, 1))


def _segment_distance(x, a, b):
    ab = b - a
    t = np.clip(((x - a[:, None]) * ab[:, None]).sum(2) / np.maximum((ab * ab).sum(1), 1e-12)[:, None], 0, 1)
    return np.linalg.norm(x - a[:, None] - t[..., None] * ab[:, None], axis=2)


class ArmSkin:
    """Which vertices move with which part of which arm: weights summed over the skeleton's joints."""

    def __init__(self, joints, indices, weights):
        """joints: skeleton joint names; indices, weights [V, m] of the visible vertices."""
        self.weight = {}
        idx, w = np.asarray(indices), np.asarray(weights, float)
        w = w / np.maximum(w.sum(1, keepdims=True), 1e-9)
        part = [arm_part(str(j)) for j in joints]
        for key in (("l", "upper"), ("l", "fore"), ("r", "upper"), ("r", "fore")):
            member = np.array([q == key for q in part])
            self.weight[key] = (w * member[idx]).sum(1)
        self.index = {s: np.flatnonzero(self.weight[s, "upper"] + self.weight[s, "fore"] > 1e-3) for s in "lr"}

    def move(self, points: np.ndarray, side: str, upper: np.ndarray, fore: np.ndarray) -> None:
        """Apply an arm correction to points [V, 3] (human space) in place."""
        i = self.index[side]
        x = points[i]
        out = x.copy()
        for key, m in (("upper", upper), ("fore", fore)):
            out += self.weight[side, key][i, None] * (x @ m[:3, :3].T + m[:3, 3] - x)
        points[i] = out


def body_envelope(points: np.ndarray, bands=((0.02, 0.3), (0.3, 0.6), (0.6, 1.0), (1.0, 1.5), (1.5, 2.1))) -> list:
    """[(z0, z1, half width)] of body points [.., 3] (human space, front = -Y) collected over a gait cycle."""
    p = points.reshape(-1, 3)
    out = []
    for a, b in bands:
        m = (p[:, 2] > a) & (p[:, 2] < b)
        if m.any():
            out.append((a, b, float(np.abs(p[m, 0]).max())))
    return out


def solve_arm(room: Room, samples, w_upper, w_fore, joints, body, to_world, margin: float = 0.015, pad: int = 20,
              max_deg: float = 45.0):
    """Turn one arm away from the room over a sequence of frames.

    samples [F, K, 3]: arm surface points (human space); w_upper, w_fore [K]: their skin weights; joints [F, 3, 3]: shoulder,
    elbow, wrist; body [(a [F, 3], b [F, 3], radius)]: capsules of the patient's own torso, head and legs, which the arm
    must not enter further than it does anyway; to_world: (R [F, 3, 3], t [F, 3]).
    Least squares over each stretch of contact plus `pad` frames on both sides: keep margin from the room, small angles,
    small accelerations. -> theta [F, 4] (zero where nothing is near)."""
    F, K = samples.shape[:2]
    R, t = to_world
    theta = np.zeros((F, 4))
    world = np.einsum("fij,fkj->fki", R, samples) + t[:, None]
    touch = np.array([room.distance(world[f], margin + 0.01)[0].min() < margin for f in range(F)])
    if not touch.any():
        return theta
    axis = bend_axis(joints[:, 0], joints[:, 1], joints[:, 2])
    home = np.einsum("fij,fj->fi", R, 0.5 * (body[0][0] + body[0][1])) + t if body else [None] * F     # the torso
    grown = np.convolve(touch, np.ones(2 * pad + 1), "same") > 0
    edges = np.flatnonzero(np.diff(np.r_[0, grown, 0]))
    for a, b in zip(edges[::2], edges[1::2]):
        fr = np.arange(a, b)
        n = len(fr)
        x, q = samples[fr], np.zeros((n, 4))
        sh, el, wr = joints[fr, 0], joints[fr, 1], joints[fr, 2]
        own = [(p[fr], e[fr], r, np.minimum(_segment_distance(x, p[fr], e[fr]) - r, 0.005)) for p, e, r in body]

        def moved(th):
            u, v = arm_transforms(th, sh, el, wr, axis[fr])
            xu = np.einsum("fij,fkj->fki", u[:, :3, :3], x) + u[:, None, :3, 3]
            xf = np.einsum("fij,fkj->fki", v[:, :3, :3], x) + v[:, None, :3, 3]
            return x + w_upper[None, :, None] * (xu - x) + w_fore[None, :, None] * (xf - x)

        # smoothness / size (linear part): second differences with zero outside, small angles
        D2 = np.zeros((n + 2, n))
        for i in range(n + 2):
            for c, o in ((1.0, i - 2), (-2.0, i - 1), (1.0, i)):
                if 0 <= o < n:
                    D2[i, o] = c
        base = 0.0004 * np.eye(n) + 4.0 * D2.T @ D2               # rad^2 against m^2
        H0 = np.kron(base, np.diag([1.0, 1.0, 1.6, 0.7]))
        limit, eps = math.radians(max_deg), 1e-3
        bent = elbow_bend(sh, el, wr)                             # an elbow does not bend past straight
        low = np.full((n, 4), -limit)
        low[:, 3] = -np.minimum(limit, np.maximum(0.0, bent - math.radians(4)))
        high = np.full((n, 4), limit)
        high[:, 3] = np.minimum(limit, np.maximum(0.0, math.radians(140) - bent))

        def system(q, full=True):
            """Cost and (full) normal equations: 0.5 q H0 q + 0.5 k sum (violation^2)."""
            p0 = moved(q)
            cost, weight = 0.5 * q.ravel() @ H0 @ q.ravel(), 400.0
            if full:
                J = np.stack([(moved(q + eps * np.eye(4)[k]) - p0) / eps for k in range(4)], 3)      # [n, K, 3, 4]
                H, g = H0.copy(), H0 @ q.ravel()
            for i in range(n):
                s, d, _, _ = room.distance(p0[i] @ R[fr[i]].T + t[fr[i]], margin, home[fr[i]])
                m = s < margin
                rows = [(s[m] - margin, d[m] @ R[fr[i]], m)]
                for pa, pb, rad, allowed in own:
                    ab = pb[i] - pa[i]
                    tt = np.clip(((p0[i] - pa[i]) @ ab) / max(ab @ ab, 1e-12), 0, 1)
                    dv = p0[i] - pa[i] - tt[:, None] * ab
                    l = np.linalg.norm(dv, axis=1)
                    v = l - rad - allowed[i]
                    m = v < 0
                    rows.append((v[m], dv[m] / np.maximum(l[m, None], 1e-9), m))
                for v, d, m in rows:
                    if len(v):
                        cost += 0.5 * weight * float(v @ v)
                        if full:
                            j, k = np.einsum("ka,kab->kb", d, J[i][m]), slice(4 * i, 4 * i + 4)
                            H[k, k] += weight * j.T @ j
                            g[k] += weight * j.T @ v
            return (cost, H, g) if full else cost

        damp = 1e-3
        cost, H, g = system(q)
        for _ in range(120):                                      # Levenberg-Marquardt: only steps that improve
            step = np.linalg.solve(H + damp * np.eye(4 * n), -g).reshape(n, 4)
            step *= min(1.0, 0.2 / max(float(np.abs(step).max()), 1e-9))
            new = np.clip(q + step, low, high)
            c = system(new, full=False)
            if c < cost:
                small = cost - c < 1e-5 * cost
                q, damp = new, max(damp * 0.4, 1e-6)
                if small:
                    break
                cost, H, g = system(q)
            else:
                damp *= 5
                if damp > 1e4:
                    break
        theta[fr] = q
    return theta
