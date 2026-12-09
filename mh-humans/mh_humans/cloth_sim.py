"""Cloth simulation of the recorded garments (bake.yaml cloth; trial, off by default).

Unreal's recording moves the outfit with the body's skin: cloth stretches like rubber and never folds. Here the tops and trousers
are simulated over the recording before bake.convert maps it onto the USD, so sdg plays the result like any other bake.

  prepare()   (this environment) welds the outfit's seams, labels garments, measures per cloth point how far the skin lies behind
              it at rest, and, per frame, how close a hand comes from outside; writes <bake>/cloth/in.npz
  scripts/simulate_cloth.py   (Isaac Sim's python: Newton VBD on the GPU) simulates clip by clip -> <bake>/cloth/<clip>.npy
  load()      the simulated outfit for bake.Recording.frames

Unreal removes the skin under the clothes, so there is no body to collide with. Every point is held near its recorded place instead
(as Chaos Cloth does): no further in than the skin, no further away than `reach`, which grows with the room between cloth and skin
and where the recording is overstretched (armpits). Tight parts (collar, waistband) therefore move with the body by themselves.

Garments are sewn from pieces: only the shells are simulated. Small pieces (pockets) and inner folds (hems, facings) ride on the
shell next to them. Where one shell lies over another (shirt over trousers, short over long sleeve), the lower one stays close to
its recorded place and the upper one keeps in front of it.

Clips join: all start from one settled standing state and return to it; a walk is simulated as start, loops and stop in one go, with
the way over the floor, and the loop is closed."""

import json
import logging
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

_LOG = logging.getLogger("mh_humans.cloth")


def weld_index(points, eps: float = 1e-3):
    """(index of every vertex's welded point, first vertex of every welded point): vertices closer than eps are one."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    pairs = cKDTree(points).query_pairs(eps, output_type="ndarray")
    n = len(points)
    _, lab = connected_components(coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n)), directed=False)
    first = np.full(lab.max() + 1, n)
    np.minimum.at(first, lab, np.arange(n))
    return lab, first


def room_behind(points, normals, skin, max_cm: float = 6.0) -> np.ndarray:
    """Distance (cm) from cloth points inwards to the skin vertices behind them (a 1.2 cm wide look); max_cm where none is."""
    from scipy.spatial import cKDTree
    near = cKDTree(skin).query_ball_point(points, max_cm)
    out = np.full(len(points), max_cm)
    for i, idx in enumerate(near):
        if not idx:
            continue
        d = skin[idx] - points[i]
        depth = -(d @ normals[i])
        side = np.linalg.norm(d + depth[:, None] * normals[i], axis=1)
        ok = side < 1.2
        if ok.any():
            out[i] = max(0.0, float(depth[ok].min()))
    return out


def front_limit(target, normals, outside, reach_cm: float = 4.0, side_cm: float = 1.2, gap_cm: float = 0.3) -> np.ndarray:
    """How far (cm) each cloth point may go outwards before it meets the hand / forearm vertices `outside`."""
    from scipy.spatial import cKDTree
    lim = np.full(len(target), 99.0)
    pairs = cKDTree(target).sparse_distance_matrix(cKDTree(outside), reach_cm, output_type="coo_matrix")
    if pairs.nnz:
        d = outside[pairs.col] - target[pairs.row]
        out = np.einsum("ij,ij->i", d, normals[pairs.row])
        side = np.linalg.norm(d - out[:, None] * normals[pairs.row], axis=1)
        ok = (side < side_cm) & (out > 0)
        np.minimum.at(lim, pairs.row[ok], np.maximum(out[ok] - gap_cm, 0.0))
    return lim


def edges_of(T) -> np.ndarray:
    return np.unique(np.sort(np.concatenate([T[:, [0, 1]], T[:, [1, 2]], T[:, [2, 0]]]), 1), axis=0)


def torn_edges(X, E, rest, start: float = 2.5) -> np.ndarray:
    """Mask of the edges E stretched beyond `start` x their rest length in any frame of X [F, n, 3]."""
    L = np.maximum(np.linalg.norm(rest[E[:, 0]] - rest[E[:, 1]], axis=1), 0.1)
    bad = np.zeros(len(E), bool)
    for x in X:
        bad |= np.linalg.norm(x[E[:, 0]] - x[E[:, 1]], axis=1) > start * L
    return bad


def repair_stretch(X, T, rest, bad=None, limit: float = 1.2, rings: int = 12, iterations: int = 300) -> tuple:
    """Pull torn cloth together. X [F, n, 3] recorded points of a welded garment, rest [n, 3].

    Unreal's garment weights send neighbouring points at the armpit with different bones (0.5 cm apart at rest, up to 9 cm with the
    arms raised): a hole. Around every edge stretched too far (`bad`, torn_edges; `rings` edges wide) the points move until
    no edge is longer than `limit` x its rest length; the rest of the garment stays. All clips of a human need the same `bad`, or the cloth jumps between them. -> (X, points moved)."""
    from scipy.sparse import coo_matrix
    E = edges_of(T)
    L = np.maximum(np.linalg.norm(rest[E[:, 0]] - rest[E[:, 1]], axis=1), 0.1)
    n = len(rest)
    bad = torn_edges(X, E, rest) if bad is None else bad
    if not bad.any():
        return X, 0
    free = np.zeros(n, bool)
    free[E[bad].ravel()] = True
    ring = np.where(free, 0, 99)
    for k in range(1, rings + 1):
        near = (ring[E[:, 0]] < 99) | (ring[E[:, 1]] < 99)
        p = np.unique(E[near].ravel())
        ring[p] = np.minimum(ring[p], k)
    w = np.where(ring < 99, 1.0 - np.minimum(ring, rings) / rings, 0.0)      # fully free at the tear, fixed at the rim
    use = (ring[E[:, 0]] < 99) & (ring[E[:, 1]] < 99)
    E, L = E[use], L[use]
    pts, inv = np.unique(E.ravel(), return_inverse=True)
    E = inv.reshape(-1, 2)
    w = w[pts]
    m, k = len(E), np.arange(len(E))
    ws = np.maximum(w[E[:, 0]] + w[E[:, 1]], 1e-9)
    A = coo_matrix((np.r_[w[E[:, 0]] / ws, -w[E[:, 1]] / ws], (np.r_[E[:, 0], E[:, 1]], np.r_[k, k])), shape=(len(pts), m)).tocsr()
    out = np.array(X, np.float32)

    def one(f):
        x = out[f][pts].astype(np.float64)
        for _ in range(iterations):
            d = x[E[:, 1]] - x[E[:, 0]]
            l = np.linalg.norm(d, axis=1)
            over = np.maximum(l - limit * L, 0.0)
            if over.max() < 0.02:
                break
            hit = (over > 0).astype(float)
            count = np.maximum(np.bincount(E[:, 0], hit, len(pts)) + np.bincount(E[:, 1], hit, len(pts)), 1.0)
            step = 1.5 * (A @ (d * (over / np.maximum(l, 1e-9))[:, None])) / count[:, None]
            x += step
            if np.abs(step).max() < 0.01:                         # as good as the fixed rim allows
                break
        out[f][pts] = x

    with ThreadPoolExecutor() as pool:
        list(pool.map(one, range(len(X))))
    if len(X) > 2:                                                # frames are solved one by one: steady over time
        from scipy.ndimage import gaussian_filter1d
        rec = np.asarray(X[:, pts], np.float32)
        out[:, pts] = rec + gaussian_filter1d(out[:, pts] - rec, 1.0, axis=0, mode="nearest")
    return out, int((w > 0).sum())


def back_limit(target, normals, skin, reach_cm: float = 3.0, side_cm: float = 0.9) -> np.ndarray:
    """How far (cm) each cloth point lies in front of the posed skin behind it; negative = the skin is already outside (down to
    -1.5 cm); 99 where no skin is near."""
    from scipy.spatial import cKDTree
    lim = np.full(len(target), 99.0)
    pairs = cKDTree(target).sparse_distance_matrix(cKDTree(skin), reach_cm, output_type="coo_matrix")
    if pairs.nnz:
        d = skin[pairs.col] - target[pairs.row]
        depth = -np.einsum("ij,ij->i", d, normals[pairs.row])
        side = np.linalg.norm(d + depth[:, None] * normals[pairs.row], axis=1)
        ok = (side < side_cm) & (depth > -1.5)
        np.minimum.at(lim, pairs.row[ok], depth[ok])
    return lim


def shells(X, T, N, skin, min_share: float = 0.05) -> tuple:
    """(piece of every point, mask of the points to simulate, mask of the inner folds): simulated are the large pieces without
    folds whose face looks at the skin."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    n = len(X)
    _, piece = connected_components(coo_matrix((np.ones(2 * len(T)), (np.r_[T[:, 0], T[:, 1]], np.r_[T[:, 1], T[:, 2]])),
                                               shape=(n, n)), directed=False)
    big = np.bincount(piece)[piece] >= min_share * n
    d, i = cKDTree(skin).query(X)
    inwards = (np.einsum("ij,ij->i", N, X - skin[i]) < -0.3 * d) & (d > 0.15)
    tree = cKDTree(X)
    fold = np.zeros(n, bool)                                      # ... and with an outer layer close to them
    for k, near in zip(np.where(inwards)[0], tree.query_ball_point(X[inwards], 1.2)):
        fold[k] = bool(((N[near] @ N[k]) < -0.3).any())
    return piece, big & ~fold, fold


def ride(slaves, drivers, k: int = 4) -> tuple:
    """(index [s, k], weight [s, k]) of the simulated points a sewn-on point moves with."""
    from scipy.spatial import cKDTree
    d, i = cKDTree(drivers).query(slaves, k=k)
    w = 1.0 / (d + 0.2) ** 2
    return i, w / w.sum(1, keepdims=True)


def _normals(X, T):
    fn = np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]])
    N = np.zeros_like(X)
    for k in range(3):
        np.add.at(N, T[:, k], fn)
    return N / np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-12)


def prepare(rec, source_usd: Path, lift_m: float, plan: list, cfg: dict) -> Path:
    """Inputs of the simulation (cm, Unreal space) for the clips of `cfg` -> <bake>/cloth/in.npz."""
    from pxr import Usd, UsdGeom
    from scipy.spatial import cKDTree
    from .bake import UE_TO_USD
    comp = next(c for c in rec.comps if c not in ("Body", "Face"))
    k0 = rec.comps.index(comp)
    off = sum(rec.nv[c] for c in rec.comps[:k0])
    ref = rec.ref[comp]
    T = rec.T[rec.owner[rec.T[:, 0]] == k0] - off
    st = Usd.Stage.Open(str(source_usd))
    to_ue = lambda X: (X - [0, 0, lift_m]) @ UE_TO_USD / 0.01        # noqa: E731
    garments, skin = {}, None
    for p in st.Traverse():
        if not p.IsA(UsdGeom.Mesh):
            continue
        M = np.array(UsdGeom.Xformable(p).ComputeLocalToWorldTransform(Usd.TimeCode.Default()))
        P = to_ue(np.array(UsdGeom.Mesh(p).GetPointsAttr().Get(), float) @ M[:3, :3] + M[3, :3])
        if "_mh_outfit_" in str(p.GetPath()):
            garments[p.GetName()] = P
        elif p.GetName() == "base":
            skin = P
    names = list(garments)
    label = np.stack([cKDTree(garments[n]).query(ref)[0] for n in names], 1).argmin(1)
    skip = tuple(cfg.get("skip", ["shoe", "slipper", "boot"]))
    soft = np.array([not any(s in n.lower() for s in skip) for n in names])[label]
    lab, first = weld_index(ref)
    X0 = ref[first]
    Tw = lab[T]
    Tw = Tw[(Tw[:, 0] != Tw[:, 1]) & (Tw[:, 1] != Tw[:, 2]) & (Tw[:, 0] != Tw[:, 2]) & soft[first][Tw].all(1)]
    Tw = Tw[np.unique(np.sort(Tw, 1), axis=0, return_index=True)[1]]  # two-sided faces once
    used = np.unique(Tw)
    new = np.full(len(first), -1)
    new[used] = np.arange(len(used))
    Tw, X = new[Tw], X0[used]
    N = _normals(X, Tw)
    if np.median(np.einsum("ij,ij->i", N, X - skin[cKDTree(skin).query(X)[1]])) < 0:     # Unreal winds its faces clockwise
        Tw, N = Tw[:, ::-1], -N
    outer = np.array([any(k in n.lower() for k in cfg.get("outer", ["shirt", "jacket", "top", "hoodie", "sweater", "coat"]))
                      for n in names])[label][first][used]
    piece, sim, fold = shells(X, Tw, N, skin)
    Ts = Tw[sim[Tw].all(1)]
    sim = np.zeros(len(X), bool)
    sim[Ts.ravel()] = True                                        # points without a face left ride as well
    back = np.full(len(X), -1)
    back[sim] = np.arange(int(sim.sum()))
    Ts = back[Ts]
    garment = label[first][used]
    r_i, r_w = np.zeros((int((~sim).sum()), 4), int), np.zeros((int((~sim).sum()), 4))
    for g in np.unique(garment):                                  # a piece rides on its own garment
        sl, dr = garment[~sim] == g, np.where(garment[sim] == g)[0]
        if sl.any() and len(dr) >= 4:
            i, r_w[sl] = ride(X[~sim][sl], X[sim][dr])
            r_i[sl] = dr[i]
    vertex = first[used]
    X, N, piece, outer = X[sim], N[sim], piece[sim], outer[sim]
    room = room_behind(X, N, skin)
    covered, under = np.zeros(len(X), bool), []
    for p in np.unique(piece):                                    # layers: this shell over the others
        me, rest_ = piece == p, piece != p
        if not rest_.any():
            continue
        over = room_behind(X[me], N[me], X[rest_], 3.0)
        infront = room_behind(X[me], -N[me], X[rest_], 3.0)
        top = outer[me] | ~outer[rest_].any()
        room[me] = np.where((over < 3.0) & top, np.minimum(room[me], over), room[me])
        covered[me] |= (infront < 3.0) & (infront > 0.0)
        under += [(np.where(me)[0], np.where(rest_ & (outer == o))[0]) for o in (True, False) if (rest_ & (outer == o)).any()]
    data = {"rest": X, "tris": Ts, "room": room, "covered": covered, "vertex": vertex, "simulated": sim, "ride_index": r_i,
            "ride_weight": r_w, "fold": fold[~sim]}
    wanted = cfg.get("clips") or [c["name"] for c in plan]
    chosen = [c for c in plan if any(c["name"] == w or c["name"].startswith(w + "_") for w in wanted)]
    if not any(c["name"] == "idle" for c in chosen):
        chosen = [next(c for c in plan if c["name"] == "idle"), *chosen]
    info, body = [], rec.comps.index("Body")
    b0 = sum(rec.nv[c] for c in rec.comps[:body])
    for c in chosen:
        F = rec.garments(c["name"], rec.frames(c["name"]), True, False)[0]       # torn cloth repaired
        cloth = F[:, off:off + rec.nv[comp]][:, vertex].astype(np.float64)
        cloth = cloth[:, sim]
        J = rec.joints(c["name"])
        front = np.full((len(F), len(X)), 99.0, np.float32)
        behind = np.full((len(F), len(X)), 99.0, np.float32)
        B = F[:, b0:b0 + rec.nv["Body"]]
        for f in range(len(F)):
            arm = np.zeros(rec.nv["Body"], bool)
            for s in "lr":
                w, e = (np.array(J[f][f"{j}_{s}"][:3]) for j in ("hand", "lowerarm"))
                ax = (w - e) / np.linalg.norm(w - e)
                arm |= ((B[f] - w) @ ax > 0.0) & (np.linalg.norm(B[f] - w, axis=1) < 24.0)
            nf = _normals(cloth[f], Ts)
            front[f] = front_limit(cloth[f], nf, B[f][arm].astype(float))
            behind[f] = back_limit(cloth[f], nf, B[f][~arm].astype(float))
            for me, rest_ in under:                               # the shell below, as recorded
                free = me[~covered[me]]
                lim = back_limit(cloth[f][free], nf[free], cloth[f][rest_])
                # a top may have to come out over the trousers; two pieces of one garment only keep their distance
                lim = np.where(outer[free] & ~outer[rest_].any(), lim, np.maximum(lim, 0.0))
                behind[f][free] = np.minimum(behind[f][free], lim)
        data.update({f"cloth_{c['name']}": cloth.astype(np.float32), f"front_{c['name']}": front, f"back_{c['name']}": behind})
        m = c.get("meta") or {}
        info.append({"name": c["name"], "fps": float(c.get("fps") or rec.meta["fps"]), "loop": c.get("loop") or False,
                     "walk": m.get("walk"), "size": m.get("size"), "turn": bool(m.get("turn")),
                     "travel_cm": [100.0 * v for v in m["travel_m"]] if m.get("travel_m") else None})
    out = rec.dir / "cloth"
    out.mkdir(exist_ok=True)
    for old in [*out.glob("*.npy"), out / "report.json"]:         # never mix with an earlier simulation
        old.unlink(missing_ok=True)
    np.savez(out / "in.npz", info=np.array(json.dumps({"clips": info, "cfg": cfg, "component": comp})), **data)
    _LOG.info("cloth: %d points, %d triangles, room behind the cloth median %.1f cm, %d clips", len(X), len(Ts),
              float(np.median(room)), len(chosen))
    return out / "in.npz"


def simulate(rec, source_usd: Path, lift_m: float, plan: list, cfg: dict) -> dict:
    """prepare() and run scripts/simulate_cloth.py in Isaac Sim's python. -> its report."""
    t = time.time()
    inp = prepare(rec, source_usd, lift_m, plan, cfg)
    script = Path(__file__).resolve().parents[1] / "scripts" / "simulate_cloth.py"
    log = inp.parent / "simulate.log"
    with open(log, "w") as f:
        r = subprocess.run([str(Path(cfg["isaac_root"]) / "python.sh"), str(script), str(inp), str(cfg["isaac_root"])], stdout=f, stderr=subprocess.STDOUT,
                           timeout=float(cfg.get("timeout_s", 3600)))
    rep = inp.parent / "report.json"
    if r.returncode or not rep.exists():
        raise RuntimeError(f"cloth simulation failed (exit {r.returncode}), see {log}")
    return dict(json.loads(rep.read_text()), seconds=round(time.time() - t, 1))


def load(bake_dir: Path, clip: str, component: str, frames):
    """Recorded frames [F, V, 3] of the outfit `component` with the simulated points put in (unchanged without a simulation)."""
    d = Path(bake_dir) / "cloth"
    f = d / f"{clip}.npy"
    if not f.exists():
        return frames
    with np.load(d / "in.npz") as z:
        vertex, sim, info = z["vertex"], z["simulated"], json.loads(str(z["info"]))
        r_i, r_w, fold, tris = z["ride_index"], z["ride_weight"], z["fold"], z["tris"]
        tuck = float(info["cfg"].get("fold_tuck_cm", 0.8))
    if info["component"] != component:
        return frames
    ref = np.fromfile(Path(bake_dir) / "ref" / f"{component}_ref.f32", np.float32).reshape(-1, 3).astype(float)
    lab, first = weld_index(ref)
    point = np.full(len(first), -1)
    point[lab[vertex]] = np.arange(len(vertex))
    sel = point[lab] >= 0
    X = np.array(frames[:, vertex], np.float32)                   # recorded (repaired) welded points
    move = np.load(f) - X[:, sim]
    X[:, sim] += move
    X[:, ~sim] += np.einsum("fskd,sk->fsd", move[:, r_i], r_w).astype(np.float32)
    if fold.any():                                                # inner folds a little further in, or they cut the shell
        inner = np.where(~sim)[0][fold]
        for k in range(len(X)):
            n = _normals(X[k][sim], tris)
            X[k][inner] -= (tuck * np.einsum("skd,sk->sd", n[r_i[fold]], r_w[fold])).astype(np.float32)
    out = np.array(frames, np.float32)
    out[:, sel] = X[:, point[lab[sel]]]
    return out
