"""Garment skin weights and a static fit fix for tops, applied to the composed USD after the Z-Anatomy rig.

The MetaHuman outfits come with their own skin weights, made for Unreal (cloth simulation and RigLogic-driven
corrective joints); Isaac Sim deforms them with plain linear blend skinning.
  * transfer(): source "outfit" keeps those weights (default); source "body" gives every garment vertex the weights of
    the closest body-skin point (as MakeHuman / MPFB clothes do; tore the T-shirt in Isaac, so off). Tops lose their
    leg-bone weights to the pelvis so the hem does not fold with each step.
  * spine_blend: on tops, the weights among the axial bones (pelvis, vertebrae) are smoothed along the cloth, so the
    lumbar spine bending in the animation does not step the cloth.
  * relax_top(): fills the lumbar-hollow fold band of a top and keeps a minimum cloth-to-skin gap (outward only).
"""

import numpy as np

from .correspondence import project_to_surface

# arm / hand bones (Z-Anatomy and MetaHuman joint names)
ARM_BONES = ("humerus", "ulna", "radius", "carpus", "metacarpal", "proximal_phalanx", "middle_phalanx",
             "distal_phalanx", "upperarm", "lowerarm", "hand_", "thumb", "index", "middle", "ring", "pinky")


def _read(prim, n_joints):
    from pxr import UsdGeom, UsdSkel
    b = UsdSkel.BindingAPI(prim)
    ji_pv, jw_pv = b.GetJointIndicesPrimvar(), b.GetJointWeightsPrimvar()
    n = ji_pv.GetElementSize()
    pts = np.array(UsdGeom.Mesh(prim).GetPointsAttr().Get(), dtype=np.float64)
    ji = np.array(ji_pv.Get(), dtype=np.int64).reshape(-1, n)
    jw = np.array(jw_pv.Get(), dtype=np.float64).reshape(-1, n)
    return pts, ji, jw, ji_pv.GetInterpolation()


def _adjacency(prim):
    """Row-normalised vertex adjacency (scipy CSR) from the polygon edges of mesh `prim`."""
    from pxr import UsdGeom
    from scipy.sparse import coo_matrix, diags
    m = UsdGeom.Mesh(prim)
    counts = np.array(m.GetFaceVertexCountsAttr().Get())
    idx = np.array(m.GetFaceVertexIndicesAttr().Get())
    starts = np.r_[0, np.cumsum(counts)[:-1]]
    nxt = np.arange(len(idx)) + 1
    nxt[starts + counts - 1] = starts
    a, b = idx, idx[nxt]
    n = int(idx.max()) + 1
    A = coo_matrix((np.ones(2 * len(a)), (np.r_[a, b], np.r_[b, a])), shape=(n, n)).tocsr()
    A.data[:] = 1.0
    return diags(1.0 / np.maximum(np.asarray(A.sum(1)).ravel(), 1.0)) @ A


def _smooth_field(D, prim, iterations: int, lam: float = 0.5):
    """Neighbour-average a per-vertex field over the mesh edges of `prim`."""
    A = _adjacency(prim)
    for _ in range(iterations):
        D = (1 - lam) * D + lam * (A @ D)
    return D


def _vertex_normals(V, tris):
    fn = np.cross(V[tris[:, 1]] - V[tris[:, 0]], V[tris[:, 2]] - V[tris[:, 0]])
    vn = np.zeros_like(V)
    for k in range(3):
        np.add.at(vn, tris[:, k], fn)
    return vn / np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-12)


def _smooth_spatial(f: np.ndarray, P: np.ndarray, radius: float) -> np.ndarray:
    """Gaussian-weighted average of the per-vertex field `f` over all vertices within `radius` (sigma radius / 2)."""
    from scipy.sparse import coo_matrix
    from scipy.spatial import cKDTree
    pairs = cKDTree(P).query_pairs(radius, output_type="ndarray")
    i, j = np.r_[pairs[:, 0], pairs[:, 1], np.arange(len(P))], np.r_[pairs[:, 1], pairs[:, 0], np.arange(len(P))]
    w = np.exp(-0.5 * (np.linalg.norm(P[i] - P[j], axis=1) / (radius / 2)) ** 2)
    K = coo_matrix((w, (i, j)), shape=(len(P), len(P))).tocsr()
    k = np.asarray(K.sum(1)).ravel()
    return (K @ f) / (k[:, None] if f.ndim == 2 else k)


def _upper_hull(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Upper concave envelope of the points (x sorted ascending, y), evaluated at x."""
    hull = []
    for p in zip(x, y):
        while len(hull) >= 2 and ((hull[-1][0] - hull[-2][0]) * (p[1] - hull[-2][1])
                                  - (hull[-1][1] - hull[-2][1]) * (p[0] - hull[-2][0])) >= 0:
            hull.pop()
        hull.append(p)
    hx, hy = zip(*hull)
    return np.interp(x, hx, hy)


def back_bridge(P: np.ndarray, back: np.ndarray, cfg: dict) -> np.ndarray:
    """Backward push (+Y, metres) that lets the back of a top hang straight over the lumbar hollow. Height map of
    the back (max Y per `cell_m` cell over x, z), upper envelope of each vertical column (shoulder blades to the
    buttocks), `fill` x the gap, Gaussian-smoothed (`smooth_m`), sampled bilinearly per vertex. `back`: per-vertex
    weight 0..1 (back-facing cloth)."""
    from scipy.ndimage import gaussian_filter, map_coordinates
    c = float(cfg.get("cell_m", 0.01))
    sel = back > 0
    if sel.sum() < 10:
        return np.zeros(len(P))
    x0, z0 = P[sel, 0].min(), P[sel, 2].min()
    ix = np.floor((P[:, 0] - x0) / c).astype(int)
    iz = np.floor((P[:, 2] - z0) / c).astype(int)
    nx, nz = ix[sel].max() + 1, iz[sel].max() + 1
    G = np.full((nx, nz), -np.inf)
    np.maximum.at(G, (ix[sel], iz[sel]), P[sel, 1])
    D = np.zeros((nx, nz))
    M = np.isfinite(G)
    for i in range(nx):
        k = np.where(M[i])[0]
        if len(k) >= 3:
            D[i, k] = _upper_hull(k.astype(float), G[i, k]) - G[i, k]
    D *= float(cfg.get("fill", 0.8))
    sg = float(cfg.get("smooth_m", 0.02)) / c
    Ds = gaussian_filter(D * M, sg) / np.maximum(gaussian_filter(M.astype(float), sg), 1e-6)
    push = map_coordinates(Ds, [(P[:, 0] - x0) / c - 0.5, (P[:, 2] - z0) / c - 0.5], order=1, mode="nearest")
    return np.maximum(push, 0.0) * back


def relax_top(P: np.ndarray, prim, V: np.ndarray, tris: np.ndarray, vn: np.ndarray, cfg: dict,
              fixed_tri: np.ndarray = None) -> tuple:
    """Let a top hang over the lumbar hollow and keep it off the skin (static fit fix, no cloth simulation).

    Unreal fits the outfit skin-tight into the lumbar hollow, with the hem resting on the buttocks; under Isaac's
    overhead lights this reads as a ridge / shadow band above the hem. A loose top hangs straight down the back:
    back_bridge() fills `fill` of the hollow under the vertical envelope from the shoulder blades to the buttocks, on
    back-facing cloth (skin normal +Y component from `back_ny` [lo, hi], faded in) up to `height_m` above the hem
    (faded over `fade_m`). Everywhere the gap to the skin is at least `min_gap_m` (skin poking through in poses).
    Cloth only moves outwards, at most `max_push_m`, so it cannot enter the skin or the trousers; the push is smoothed
    in space (`push_radius_m`), so a folded-in hem layer moves with the outer layer. Cloth whose closest skin is a
    `fixed_tri` (the arms: sleeves, the shirt's sides next to the hanging arms) is not moved. -> (new points, stats)."""
    t, b, q = project_to_surface(P, V, tris)
    free = np.ones(len(P), bool) if fixed_tri is None else ~fixed_tri[t]
    n = (b[:, :, None] * vn[tris[t]]).sum(1)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    d0 = ((P - q) * n).sum(1)
    z = P[:, 2] - P[:, 2].min()
    h, fade = float(cfg.get("height_m", 0.40)), float(cfg.get("fade_m", 0.08))
    lo, hi = cfg.get("back_ny", [0.4, 0.7])
    back = np.clip((n[:, 1] - lo) / max(hi - lo, 1e-6), 0, 1) * np.clip((h + fade - z) / max(fade, 1e-6), 0, 1) * free
    D = np.zeros_like(P)
    D[:, 1] = back_bridge(P, back, cfg)
    gap = np.maximum(float(cfg.get("min_gap_m", 0.008)) - (d0 + (D * n).sum(1)), 0.0)
    # cloth well inside the skin in Unreal's own fit is inner garment geometry (lining, zip facing of a jacket):
    # leave it, pushing it out would show it through the outer layer
    gap = np.where(d0 < -float(cfg.get("inner_depth_m", 0.005)), 0.0, gap)
    D += n * (gap * free)[:, None]
    D = np.where(free[:, None], D, 0.0)
    L = np.linalg.norm(D, axis=1)
    D *= (np.minimum(L, float(cfg.get("max_push_m", 0.03))) / np.maximum(L, 1e-12))[:, None]
    # smooth in space, not along the mesh: layers lying on each other (a folded-in hem, a collar) keep their order
    D = _smooth_spatial(D, P, float(cfg.get("push_radius_m", 0.025))) * free[:, None]
    L = np.linalg.norm(D, axis=1)
    stats = {"relax_max_push_mm": round(float(L.max()) * 1e3, 1),
             "relax_mean_push_mm": round(float(L.mean()) * 1e3, 2),
             "relax_min_gap_before_mm": round(float(d0.min()) * 1e3, 1),
             "relax_min_gap_after_mm": round(float((d0 + (D * n).sum(1))[free].min()) * 1e3, 1),
             "relax_fixed_vertices": int((~free).sum())}
    return P + D, stats


def _axial_chain(jnames: list) -> np.ndarray:
    """Joint indices of the axial chain bottom-up: pelvis, vertebra_L5..L1, T12..T1, C7..C1 (Z-Anatomy), or pelvis,
    spine_01..05, neck_01..02 (MetaHuman). Only joints present in the skeleton."""
    import re

    def key(n):
        if n == "pelvis":
            return 0.0
        m = re.fullmatch(r"vertebra_([LTC])(\d+)", n)
        if m:
            k, i = m.group(1), int(m.group(2))
            return {"L": 1 + (5 - i), "T": 6 + (12 - i), "C": 18 + (7 - i)}[k]
        m = re.fullmatch(r"(spine|neck)_0(\d)", n)
        if m:
            return int(m.group(2)) + (0 if m.group(1) == "spine" else 5)
        return None
    keyed = [(key(n), i) for i, n in enumerate(jnames) if key(n) is not None]
    return np.array([i for _, i in sorted(keyed)], dtype=int)


def transfer(usd_path, cfg: dict = None, top_keys=("shirt", "jacket", "top", "hoodie", "sweater")) -> dict:
    """Rewrite the skin weights of every outfit mesh (`*_mh_outfit_*`) of `usd_path`: source "body" (from the body
    skin), or "outfit" (the outfit's own weights); tops lose their leg-bone weights either way. -> summary."""
    from pxr import Usd, UsdGeom, UsdSkel, Vt

    cfg = cfg or {}
    k_max = int(cfg.get("max_influences", 4))
    leg_prefixes = tuple(cfg.get("top_exclude_bones", ["femur", "patella", "tibia", "fibula", "thigh", "calf"]))
    blend = float(cfg.get("blend", 1.0))           # 1 = body weights only; < 1 keeps part of the garment's own
    stage = Usd.Stage.Open(str(usd_path))
    skel = UsdSkel.Skeleton(next(p for p in stage.Traverse() if p.IsA(UsdSkel.Skeleton)))
    jnames = [str(j).split("/")[-1] for j in skel.GetJointsAttr().Get()]
    nj = len(jnames)
    leg = np.array([n.startswith(leg_prefixes) for n in jnames])
    pelvis = jnames.index("pelvis") if "pelvis" in jnames else 0
    chain = _axial_chain(jnames)
    axial = np.zeros(nj, bool)
    axial[chain] = True
    base = next(p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh) and p.GetName() == "base")
    V, bji, bjw, _ = _read(base, nj)
    tris = np.array(UsdGeom.Mesh(base).GetFaceVertexIndicesAttr().Get(), dtype=np.int64).reshape(-1, 3)
    Wb = np.zeros((len(V), nj))
    np.add.at(Wb, (np.repeat(np.arange(len(V)), bji.shape[1]), bji.ravel()), bjw.ravel())
    vn = _vertex_normals(V, tris)
    # relax_top leaves cloth whose closest skin is an arm unmoved (sleeves; shirt sides next to the hanging arms)
    arm = np.array([n.startswith(tuple(cfg.get("arm_bones", ARM_BONES))) for n in jnames])
    arm_tri = (Wb[:, arm].sum(1)[tris] >= 0.5).any(1)
    out = {}
    for prim in stage.Traverse():
        if not (prim.IsA(UsdGeom.Mesh) and "_mh_outfit_" in str(prim.GetPath())):
            continue
        P, ji, jw, interp = _read(prim, nj)
        if interp == UsdGeom.Tokens.constant:          # rigid binding: nothing to transfer
            continue
        is_top = any(k in prim.GetName().lower() for k in top_keys)
        info = {}
        relax = cfg.get("relax") or {}
        if is_top and relax.get("enabled", False):
            P, info = relax_top(P, prim, V, tris, vn, relax, arm_tri)
            UsdGeom.Mesh(prim).GetPointsAttr().Set(Vt.Vec3fArray.FromNumpy(P.astype(np.float32)))
        t, bary, q = project_to_surface(P, V, tris)
        Wg = np.zeros((len(P), nj))
        np.add.at(Wg, (np.repeat(np.arange(len(P)), ji.shape[1]), ji.ravel()), jw.ravel())
        if cfg.get("source", "outfit") == "body":
            W = (bary[:, :, None] * Wb[tris[t]]).sum(1)
            if blend < 1.0:
                W = blend * W + (1 - blend) * Wg
        else:
            W = Wg
        if is_top:                                     # a top's hem must not follow the thighs (folds when walking)
            W[:, pelvis] += W[:, leg].sum(1)
            W[:, leg] = 0.0
        sb = cfg.get("spine_blend") or {}
        if is_top and sb.get("enabled", False) and axial.any():
            # the spine weights hand over from vertebra to vertebra within 3-6 cm (Z-Anatomy split of the MetaHuman
            # spine joints); when the animation bends the lumbar spine away from the rest pose, cloth standing off the
            # back steps there (a ridge with a shadow band). Blend only among the axial bones (pelvis, vertebrae);
            # each vertex keeps its axial share, so arm / shoulder weights are unchanged.
            # Position along the chain pelvis -> L5 .. T1 -> C7 .. C1 (axial-weighted mean of the chain index),
            # smoothed in space (not along mesh edges: garments are split at their sewing / UV seams, and an edge-based
            # blend gives the two sides of a seam different weights, so the seam opens), then the vertex's axial share
            # is split linearly between the two neighbouring bones: a smooth hand-off with only 2 axial influences
            # (blending the weights themselves spreads a vertex over 4-6 vertebrae and the 4-influence cut creases it).
            ax = W[:, chain]
            share = ax.sum(1)
            has = share > 1e-6
            pos = (ax * np.arange(len(chain))).sum(1) / np.maximum(share, 1e-12)
            wsum = _smooth_spatial(np.c_[pos * share, share], P, float(sb.get("radius_m", 0.06)))
            pos = np.where(wsum[:, 1] > 1e-9, wsum[:, 0] / np.maximum(wsum[:, 1], 1e-12), pos)
            lo = np.clip(np.floor(pos).astype(int), 0, len(chain) - 1)
            hi = np.minimum(lo + 1, len(chain) - 1)
            f = np.clip(pos - lo, 0.0, 1.0)
            Wa = np.zeros_like(ax)
            np.add.at(Wa, (np.arange(len(P)), lo), share * (1 - f))
            np.add.at(Wa, (np.arange(len(P)), hi), share * f)
            W[:, chain] = np.where(has[:, None], Wa, ax)
            info["spine_blend_radius_m"] = float(sb.get("radius_m", 0.06))
        top = np.argsort(-W, axis=1)[:, :k_max]
        w = np.take_along_axis(W, top, 1)
        w = w / np.maximum(w.sum(1, keepdims=True), 1e-12)
        b = UsdSkel.BindingAPI(prim)
        b.CreateJointIndicesPrimvar(constant=False, elementSize=k_max).Set(Vt.IntArray(top.astype(np.int32).ravel().tolist()))
        b.CreateJointWeightsPrimvar(constant=False, elementSize=k_max).Set(Vt.FloatArray(w.astype(np.float32).ravel().tolist()))
        dist = np.linalg.norm(q - P, axis=1)
        out[prim.GetName()] = {**info, "top": is_top, "vertices": len(P), "body_dist_mm_mean": round(float(dist.mean() * 1e3), 1),
                               "body_dist_mm_p95": round(float(np.percentile(dist, 95) * 1e3), 1)}
    stage.GetRootLayer().Save()
    return out
