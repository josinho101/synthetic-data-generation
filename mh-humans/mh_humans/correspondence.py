"""MetaHuman <-> MakeHuman surface correspondence and the per-human MakeHuman-layout proxy.

The mpfb Z-Anatomy fit (fit.py) and the mpfb landmark anchors work on the MakeHuman base mesh (13380 body vertices).
MetaHuman bodies share one surface layout, so a ONE-TIME registration maps every MakeHuman vertex to a fixed place
on the MetaHuman skin, stored as a UV coordinate of the merged `base` mesh (body UVs in u 1..2, head UVs in u 0..1:
one UV identifies part and place; robust to Unreal's per-character vertex splitting on the head).
Per human, `proxy()` looks the UVs up in that character's own triangles -> 13380 points on its skin, used with the
MakeHuman triangles as a closed body for fit() and the landmark port.

build():  MPFB human (skeleton_body.npz dump + calibrated anchors, configs/landmarks.yaml of mpfb-humans) registered
          onto a MetaHuman base mesh: affine on 77 matched anchors (mpfb ids <-> landmark_rules.propose_anchors on
          the MetaHuman), then non-rigid ICP (torch): point-to-plane + reverse coverage + anchors + edge smoothness
          annealed; finally each vertex is projected onto the MetaHuman surface (triangle + barycentrics -> UV).
"""

import logging

import numpy as np

_LOG = logging.getLogger("mh_humans.correspondence")

# landmark_rules reference joint -> MetaHuman body joint ({s}: l / r); eye = sphere centre of the eye mesh
REF_JOINTS = {"hip": "thigh_{s}", "knee": "calf_{s}", "ankle": "foot_{s}", "shoulder": "upperarm_{s}",
              "elbow": "lowerarm_{s}", "wrist": "hand_{s}", "thumb": "thumb_02_{s}", "pinky": "pinky_02_{s}",
              "ball": "ball_{s}"}


# ----------------------------------------------------------------------------------------------- MetaHuman input
def read_metahuman(usd_path) -> dict:
    """Composed mh-humans USD -> base skin {points [N,3] m (skeleton space), tris [F,3], uv [N,2], part [F]
    (0 body, 1 head), refs (landmark_rules reference joints), joints {name: xyz}}."""
    from pxr import Usd, UsdGeom, UsdSkel

    from .paths import use_mpfb
    use_mpfb()
    from sdg_humans.landmark_rules import sphere_centre

    stage = Usd.Stage.Open(str(usd_path))
    base = next(p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh) and p.GetName() == "base")
    m = UsdGeom.Mesh(base)
    pts = np.array(m.GetPointsAttr().Get(), dtype=np.float64)
    tris = np.array(m.GetFaceVertexIndicesAttr().Get(), dtype=np.int64).reshape(-1, 3)
    uv = np.array(UsdGeom.PrimvarsAPI(base).GetPrimvar("st").Get(), dtype=np.float64)
    part = np.zeros(len(tris), dtype=np.int8)
    for sub in UsdGeom.Subset.GetAllGeomSubsets(UsdGeom.Imageable(base)):
        if sub.GetPrim().GetName() == "head_skin":
            part[np.array(sub.GetIndicesAttr().Get())] = 1
    skel = UsdSkel.Skeleton(next(p for p in stage.Traverse() if p.IsA(UsdSkel.Skeleton)))
    joints = {str(j).split("/")[-1]: np.array(b)[3, :3]
              for j, b in zip(skel.GetJointsAttr().Get(), skel.GetBindTransformsAttr().Get())}
    refs = {}
    for ref, name in REF_JOINTS.items():
        for sfx, s in (("L", "l"), ("R", "r")):
            refs[f"{ref}_{sfx}"] = joints[name.format(s=s)]
    for sfx in ("L", "R"):
        eye = next(p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh) and p.GetName() == f"eye_{sfx}")
        refs[f"eye_{sfx}"] = np.asarray(sphere_centre(np.array(UsdGeom.Mesh(eye).GetPointsAttr().Get())))
    return {"points": pts, "tris": tris, "uv": uv, "part": part, "refs": refs, "joints": joints}


def vertex_normals(V, tris):
    fn = np.cross(V[tris[:, 1]] - V[tris[:, 0]], V[tris[:, 2]] - V[tris[:, 0]])
    n = np.zeros_like(V)
    for k in range(3):
        np.add.at(n, tris[:, k], fn)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


# ----------------------------------------------------------------------------------------------- geometry helpers
def closest_on_triangles(P, A, B, C):
    """Closest points on triangles (A,B,C) [M,3] to P [M,3] -> (points [M,3], barycentrics [M,3]). Ericson 5.1.5."""
    ab, ac, ap = B - A, C - A, P - A
    d1, d2 = (ab * ap).sum(1), (ac * ap).sum(1)
    bp = P - B
    d3, d4 = (ab * bp).sum(1), (ac * bp).sum(1)
    cp = P - C
    d5, d6 = (ab * cp).sum(1), (ac * cp).sum(1)
    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4
    denom = va + vb + vc
    denom = np.where(np.abs(denom) < 1e-30, 1e-30, denom)
    v, w = vb / denom, vc / denom
    bary = np.stack([1 - v - w, v, w], 1)
    # regions (vertex / edge) for points outside the face
    def setb(mask, b):
        bary[mask] = b[mask] if b.ndim == 2 else b
    m = (d1 <= 0) & (d2 <= 0)
    setb(m, np.array([1.0, 0, 0]))
    m2 = (d3 >= 0) & (d4 <= d3)
    setb(m2 & ~m, np.array([0, 1.0, 0]))
    m3 = (d6 >= 0) & (d5 <= d6)
    setb(m3 & ~m & ~m2, np.array([0, 0, 1.0]))
    t = d1 / np.where(np.abs(d1 - d3) < 1e-30, 1e-30, d1 - d3)
    m4 = (vc <= 0) & (d1 >= 0) & (d3 <= 0) & ~m & ~m2 & ~m3
    setb(m4, np.stack([1 - t, t, np.zeros_like(t)], 1))
    t = d2 / np.where(np.abs(d2 - d6) < 1e-30, 1e-30, d2 - d6)
    m5 = (vb <= 0) & (d2 >= 0) & (d6 <= 0) & ~m & ~m2 & ~m3 & ~m4
    setb(m5, np.stack([1 - t, np.zeros_like(t), t], 1))
    t = (d4 - d3) / np.where(np.abs((d4 - d3) + (d5 - d6)) < 1e-30, 1e-30, (d4 - d3) + (d5 - d6))
    m6 = (va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0) & ~m & ~m2 & ~m3 & ~m4 & ~m5
    setb(m6, np.stack([np.zeros_like(t), 1 - t, t], 1))
    pts = bary[:, :1] * A + bary[:, 1:2] * B + bary[:, 2:] * C
    return pts, bary


def project_to_surface(P, V, tris, k=16):
    """Closest surface point of mesh (V, tris) for each P -> (tri index [n], barycentrics [n,3], points [n,3])."""
    from scipy.spatial import cKDTree
    cent = V[tris].mean(1)
    _, cand = cKDTree(cent).query(P, k=k)
    best_d = np.full(len(P), np.inf)
    best_t = np.zeros(len(P), dtype=np.int64)
    best_b = np.zeros((len(P), 3))
    best_p = np.zeros((len(P), 3))
    for j in range(k):
        t = cand[:, j]
        q, b = closest_on_triangles(P, V[tris[t, 0]], V[tris[t, 1]], V[tris[t, 2]])
        d = np.linalg.norm(q - P, axis=1)
        better = d < best_d
        best_d[better], best_t[better], best_b[better], best_p[better] = d[better], t[better], b[better], q[better]
    return best_t, best_b, best_p


# ----------------------------------------------------------------------------------------------- per-human proxy
def proxy(mh: dict, uv: np.ndarray, k: int = 24) -> np.ndarray:
    """MakeHuman-layout points [13380,3] on this MetaHuman's skin: each stored UV located in the character's UV
    triangles (exact barycentric inside the containing triangle; nearest triangle otherwise)."""
    from scipy.spatial import cKDTree
    T = mh["uv"][mh["tris"]]                                  # [F,3,2]
    cent = T.mean(1)
    _, cand = cKDTree(cent).query(uv, k=k)
    out = np.zeros((len(uv), 3))
    found = np.zeros(len(uv), bool)
    best_err = np.full(len(uv), np.inf)
    for j in range(k):
        t = cand[:, j]
        a, b, c = T[t, 0], T[t, 1], T[t, 2]
        v0, v1, v2 = b - a, c - a, uv - a
        den = v0[:, 0] * v1[:, 1] - v1[:, 0] * v0[:, 1]
        den = np.where(np.abs(den) < 1e-18, 1e-18, den)
        bv = (v2[:, 0] * v1[:, 1] - v1[:, 0] * v2[:, 1]) / den
        bw = (v0[:, 0] * v2[:, 1] - v2[:, 0] * v0[:, 1]) / den
        bu = 1 - bv - bw
        bary = np.stack([bu, bv, bw], 1)
        err = np.clip(-bary, 0, None).sum(1)                  # 0 inside the triangle
        better = (err < best_err) & ~found
        if better.any():
            bc = np.clip(bary[better], 0, None)
            bc /= bc.sum(1, keepdims=True)
            tri = mh["tris"][t[better]]
            out[better] = (bc[:, :, None] * mh["points"][tri]).sum(1)
            best_err[better] = err[better]
        found |= err < 1e-9
    if (~found).any():
        _LOG.debug("proxy: %d UVs outside every candidate triangle (nearest used, max err %.2e)",
                   int((~found).sum()), float(best_err[~found].max()))
    return out


# ----------------------------------------------------------------------------------------------- one-time build
def build(src_V, src_tris, src_anchors: dict, mh: dict, cfg: dict = None, log=print, src_refs: dict = None) -> dict:
    """Register the MakeHuman body (src_V [13380,3] m, Z up, faces -Y) onto the MetaHuman base `mh`
    (read_metahuman). Anchor pairs: landmark_rules.propose_anchors on BOTH bodies when `src_refs` (reference joints
    of the source) is given -- the same rules on both sides mark the same geometric features -- otherwise the
    calibrated `src_anchors` {name: vertex id} against the rules on the MetaHuman.
    -> {uv [13380,2], part [13380], registered / projected [13380,3], qa {...}}."""
    import torch
    from scipy.spatial import cKDTree

    from .paths import use_mpfb
    use_mpfb()
    from sdg_humans.landmark_rules import propose_anchors

    cfg = cfg or {}
    T_V, T_F = mh["points"], mh["tris"]
    T_N = vertex_normals(T_V, T_F)
    tgt_anchor_idx = propose_anchors(T_V, mh["refs"])
    pair_src = propose_anchors(src_V, src_refs) if src_refs else src_anchors
    calib_vs_rule = ({n: round(float(np.linalg.norm(src_V[pair_src[n]] - src_V[src_anchors[n]]) * 1e3), 1)
                      for n in src_anchors if n in pair_src} if src_refs else {})
    src_anchors = pair_src
    names = [n for n in src_anchors if n in tgt_anchor_idx]
    S_lm = np.asarray([src_V[src_anchors[n]] for n in names])
    T_lm = np.asarray([T_V[tgt_anchor_idx[n]] for n in names])
    log(f"anchors matched: {len(names)}")

    # 1. affine on the anchors (least squares, 3x4)
    Xh = np.c_[S_lm, np.ones(len(S_lm))]
    Aff, *_ = np.linalg.lstsq(Xh, T_lm, rcond=None)
    S0 = np.c_[src_V, np.ones(len(src_V))] @ Aff
    log(f"affine: anchor rms {np.sqrt(((Xh @ Aff - T_lm) ** 2).sum(1).mean()) * 1e3:.1f} mm")

    # 2. non-rigid ICP
    edges = np.unique(np.sort(np.concatenate([src_tris[:, [0, 1]], src_tris[:, [1, 2]], src_tris[:, [2, 0]]]), 1), axis=0)
    E = torch.as_tensor(edges)
    base = torch.as_tensor(S0)
    D = torch.zeros_like(base, requires_grad=True)
    lm_idx = torch.as_tensor([src_anchors[n] for n in names])
    lm_tgt = torch.as_tensor(T_lm)
    t_tree = cKDTree(T_V)
    opt = torch.optim.Adam([D], lr=float(cfg.get("lr", 1e-3)))
    # [smoothness, anchor weight] per stage; anchors stay on to the end (without them ICP slides along the skin)
    schedule = cfg.get("schedule", [[30.0, 10.0], [10.0, 5.0], [4.0, 3.0], [1.5, 2.0], [0.6, 1.5], [0.3, 1.0],
                                    [0.15, 1.0]])
    steps, every = int(cfg.get("steps_per_stage", 120)), int(cfg.get("recompute_every", 10))
    max_d = float(cfg.get("max_pair_m", 0.05))
    for w_s, w_l in schedule:
        for it in range(steps):
            if it % every == 0:
                X = (base + D).detach().numpy()
                Xn = vertex_normals(X, src_tris)
                dist, j = t_tree.query(X)
                ok = (dist < max_d) & ((Xn * T_N[j]).sum(1) > 0.3)
                fwd_t, fwd_n = torch.as_tensor(T_V[j]), torch.as_tensor(T_N[j])
                fwd_w = torch.as_tensor(ok.astype(np.float64))
                s_tree = cKDTree(X)
                rd, ri = s_tree.query(T_V)
                rok = (rd < max_d) & ((T_N * Xn[ri]).sum(1) > 0.3)
                rev_i, rev_t = torch.as_tensor(ri[rok]), torch.as_tensor(T_V[rok])
            Xt = base + D
            r = Xt - fwd_t
            l_fwd = (fwd_w * ((r * fwd_n).sum(1) ** 2 + 0.1 * (r ** 2).sum(1))).sum() / fwd_w.sum()
            l_rev = ((Xt[rev_i] - rev_t) ** 2).sum(1).mean()
            l_lm = ((Xt[lm_idx] - lm_tgt) ** 2).sum(1).mean()
            l_s = ((D[E[:, 0]] - D[E[:, 1]]) ** 2).sum(1).mean()
            loss = l_fwd + 0.5 * l_rev + w_l * l_lm + w_s * l_s * 1e2
            opt.zero_grad()
            loss.backward()
            opt.step()
        X = (base + D).detach().numpy()
        log(f"stage smooth {w_s:g} anchors {w_l:g}: surface {np.sqrt(t_tree.query(X)[0].__pow__(2).mean()) * 1e3:.1f} "
            f"mm rms, anchors {np.sqrt(((X[[src_anchors[n] for n in names]] - T_lm) ** 2).sum(1).mean()) * 1e3:.1f} mm")

    # 3. projection onto the MetaHuman surface -> UV
    X = (base + D).detach().numpy()
    tri, bary, onsurf = project_to_surface(X, T_V, T_F)
    uv = (bary[:, :, None] * mh["uv"][T_F[tri]]).sum(1)
    part = mh["part"][tri]
    gap = np.linalg.norm(onsurf - X, axis=1)
    anchor_err = {n: round(float(np.linalg.norm(onsurf[src_anchors[n]] - T_V[tgt_anchor_idx[n]]) * 1e3), 1)
                  for n in names}
    qa = {"anchors_matched": len(names), "projection_gap_mm": {"mean": round(float(gap.mean() * 1e3), 2),
                                                               "p95": round(float(np.percentile(gap, 95) * 1e3), 2),
                                                               "max": round(float(gap.max() * 1e3), 2)},
          "anchor_error_mm": anchor_err,
          "anchor_error_summary_mm": {"median": round(float(np.median(list(anchor_err.values()))), 1),
                                      "max": round(float(max(anchor_err.values())), 1)},
          "head_vertices": int((part == 1).sum()),
          "pairs": "rules on both bodies" if src_refs else "mpfb calibrated vs rules",
          "source_calibrated_vs_rule_mm": calib_vs_rule}
    return {"uv": uv, "part": part, "registered": X, "projected": onsurf, "qa": qa,
            "target_anchors": {n: int(i) for n, i in tgt_anchor_idx.items()}}
