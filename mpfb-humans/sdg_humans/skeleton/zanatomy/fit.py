"""Fit the Z-Anatomy skeleton INTO a finished body (torch). The body is never changed.

Every anatomical bone gets a local rotation, a length scale (bone Y) and a breadth / depth scale (bone X / Z),
bounded around the stature scale; children attach at the parent's scaled point (forward kinematics), so joints stay
connected and every bone keeps its anatomical shape. Losses:
  joint prior   every rig joint where its ring of reference-skin vertices puts it (local similarity reference ring
                -> this body's ring; vertex correspondence = MakeHuman topology)
  landmarks     bony landmark at (skin point - normal x tissue depth); depths scaled with BMI, or set per sex
                (cfg tissue_by_sex: published sex-specific equations, e.g. the greater trochanter)
  containment   bone samples at least their minimum depth inside the skin; ramped in once the skeleton is placed
  hip centres   (cfg hip_centre) the femoral heads at the hip-joint width of Harrington et al. 2007 (J Biomech
                40:595): each 0.33 x inter-ASIS width + 7.3 mm lateral of mid-ASIS, from the subject's skin ASIS
  symmetry      L/R scales equal;  smoothness: neighbouring vertebrae / ribs scale alike;  small rotations
The best state after the ramp is kept.
"""

import logging
import time

import numpy as np

_LOG = logging.getLogger("sdg_humans.skeleton.zanatomy")


def vertex_normals(V: np.ndarray, tris: np.ndarray) -> np.ndarray:
    a, b, c = V[tris[:, 0]], V[tris[:, 1]], V[tris[:, 2]]
    fn = np.cross(b - a, c - a)
    n = np.zeros_like(V)
    for k in range(3):
        np.add.at(n, tris[:, k], fn)
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)


def _similarity(A: np.ndarray, B: np.ndarray):
    """(s, R, ma, mb) with B ~ mb + s R (A - ma)."""
    ma, mb = A.mean(0), B.mean(0)
    U, Sv, Vt = np.linalg.svd((B - mb).T @ (A - ma))
    D = np.eye(3)
    D[2, 2] = np.sign(np.linalg.det(U @ Vt))
    R = U @ D @ Vt
    return (Sv * np.diag(D)).sum() / ((A - ma) ** 2).sum(), R, ma, mb


def joint_prior(ref, V: np.ndarray) -> np.ndarray:
    """[J,3] where each rig joint sits in this body, from its ring of reference-skin vertices."""
    skin, rest, rings = ref.data["ref_skin"], ref.data["joint_rest"], ref.data["joint_rings"]
    out = np.zeros_like(rest)
    for i in range(len(rest)):
        ring = rings[i][rings[i] >= 0]
        s, R, ma, mb = _similarity(skin[ring], V[ring])
        out[i] = mb + s * R @ (rest[i] - ma)
    return out


def tissue_depth_mm(name: str, base_mm: float, bmi: float, cfg: dict, subject: dict = None) -> float:
    """Soft-tissue depth over a bony landmark: base_mm (at normal_bmi) scaled with BMI (sqrt for thin sites), unless
    cfg tissue_by_sex has a rule for the landmark (name without _l / _r) and the subject's sex is known:
      bmi_linear  {female: [a, b], male: [a, b], min_mm}: depth = max(min_mm, a * BMI + b)
      offset      {female_mm, male_mm, min_age}: the BMI-scaled depth + the sex offset (from min_age years on)"""
    soft = float(np.clip(bmi / float(cfg.get("normal_bmi", 23.5)), 0.7, 1.8))
    scaled = base_mm * (np.sqrt(soft) if base_mm <= float(cfg.get("thin_tissue_mm", 8.0)) else soft)
    sex = (subject or {}).get("sex")
    rule = (cfg.get("tissue_by_sex") or {}).get(name[:-2] if name.endswith(("_l", "_r")) else name)
    if not rule or sex not in ("female", "male"):
        return float(scaled)
    if rule.get("type", "bmi_linear") == "bmi_linear":
        a, b = rule[sex]
        return float(max(float(rule.get("min_mm", 5.0)), a * bmi + b))
    age = float((subject or {}).get("age_years", 0) or 0)
    return float(scaled + (float(rule.get(f"{sex}_mm", 0.0)) if age >= float(rule.get("min_age", 0)) else 0.0))


def fit(ref, V: np.ndarray, tris: np.ndarray, bmi: float, cfg: dict, subject: dict = None) -> dict:
    """Fit the reference skeleton into the body V [13380,3] (MakeHuman topology, closed surface tris).
    subject: {sex, age_years} for the sex-specific tissue depths (None: BMI scaling only); asis_l / asis_r (skin
    ASIS, skeleton space, metres) for the hip-centre width target.
    -> {W [B,4,4] rigid posed frames, S [B,3] scales, points {name: xyz}, metrics}."""
    import torch
    from scipy.spatial import cKDTree

    torch.set_num_threads(int(cfg.get("threads", 0)) or torch.get_num_threads())
    T = lambda a: torch.as_tensor(np.asarray(a), dtype=torch.float64)          # noqa: E731
    d, maps = ref.data, ref.maps
    names, parent, M = ref.names, ref.parent, ref.frames
    NB = len(names)
    Minv = np.linalg.inv(M)
    N = vertex_normals(V, tris)
    stature = float(V[:, 2].max() - V[:, 2].min())
    g = stature / float(maps["reference_stature_m"])
    soft = float(np.clip(bmi / float(cfg.get("normal_bmi", 23.5)), 0.7, 1.8))

    def local_of(points, bone_idx):
        p = np.c_[points, np.ones(len(points))]
        return np.einsum("nij,nj->ni", Minv[bone_idx], p)[:, :3]

    # targets
    prior = joint_prior(ref, V)
    jb, ji = d["rig_joint_bone"], d["rig_joint_index"]
    J_local, J_tgt = T(local_of(d["joint_rest"][ji], jb)), T(prior[ji])
    lms = maps["landmarks"]
    LM_bone = np.array([l["bone"] for l in lms])
    LM_local = T(local_of(np.array([l["rest"] for l in lms]), LM_bone))
    tg, lm_tissue = [], []
    for l in lms:
        idx = np.array(l["skin_vertices"])
        n = N[idx].mean(0)
        n /= np.linalg.norm(n)
        t_mm = tissue_depth_mm(l["name"], l["tissue_mm"], bmi, cfg, subject)
        lm_tissue.append(t_mm)
        tg.append(V[idx].mean(0) - n * t_mm / 1e3)
    LM_tgt = T(np.array(tg))
    hip = harrington_width_targets(subject, d, ji, cfg)        # {rig entry index: target x}
    sb = d["sample_bone"]
    S_local, need_t = T(local_of(d["sample_points"], sb)), T(d["sample_min_depth_m"])

    # model
    L_rest = np.array([Minv[parent[i]] @ M[i] if parent[i] >= 0 else M[i] for i in range(NB)])
    L_t = T(L_rest)
    rot = torch.zeros(NB, 3, dtype=torch.float64, requires_grad=True)
    a_len = torch.zeros(NB, dtype=torch.float64, requires_grad=True)
    a_brd = torch.zeros(NB, dtype=torch.float64, requires_grad=True)
    a_dep = torch.zeros(NB, dtype=torch.float64, requires_grad=True)     # own depth (Z) scale, depth_bones only
    own_depth = torch.zeros(NB, dtype=torch.bool)
    for bone in cfg.get("depth_bones") or []:
        if bone in names:
            own_depth[names.index(bone)] = True
    trans = torch.zeros(3, dtype=torch.float64, requires_grad=True)
    b_len, b_brd = float(cfg.get("length_bound", 0.25)), float(cfg.get("breadth_bound", 0.40))

    def rotmat(rv):
        th = rv.norm(dim=-1, keepdim=True).clamp_min(1e-12)
        k = rv / th
        K = torch.zeros(rv.shape[0], 3, 3, dtype=rv.dtype)
        K[:, 0, 1], K[:, 0, 2], K[:, 1, 0] = -k[:, 2], k[:, 1], k[:, 2]
        K[:, 1, 2], K[:, 2, 0], K[:, 2, 1] = -k[:, 0], -k[:, 1], k[:, 0]
        s, c = torch.sin(th)[..., None], torch.cos(th)[..., None]
        return torch.eye(3, dtype=rv.dtype) + s * K + (1 - c) * K @ K

    def fk():
        sl = g * torch.exp(b_len * torch.tanh(a_len))
        sbr = g * torch.exp(b_brd * torch.tanh(a_brd))
        sdp = torch.where(own_depth, g * torch.exp(b_brd * torch.tanh(a_dep)), sbr)
        S = torch.stack([sbr, sl, sdp], 1)
        R = rotmat(rot)
        W = [None] * NB
        for i in range(NB):                        # parents come first (checked when the package was built)
            L = L_t[i]
            if parent[i] >= 0:
                L = torch.cat([torch.cat([L[:3, :3], (S[parent[i]] * L[:3, 3])[:, None]], 1), L[3:]], 0)
                base = W[parent[i]] @ L
            else:
                base = torch.cat([torch.cat([L[:3, :3], (g * L[:3, 3] + trans)[:, None]], 1), L[3:]], 0)
            Ri = torch.eye(4, dtype=torch.float64)
            Ri[:3, :3] = R[i]
            W[i] = base @ Ri
        return torch.stack(W), S

    def place(W, S, bone_idx, local):
        return torch.einsum("nij,nj->ni", W[bone_idx, :3, :3], local * S[bone_idx]) + W[bone_idx, :3, 3]

    pairs = np.array(maps["lr_pairs"])
    chains = maps["chains"]
    V_t, N_t = T(V), T(N)
    kd = cKDTree(V)
    pelvis = names.index("pelvis")
    with torch.no_grad():                          # start: the pelvis on its prior
        W0, _ = fk()
        head = [k for k in range(len(jb)) if jb[k] == pelvis][0]
        trans += J_tgt[head] - W0[pelvis, :3, 3]

    iters = int(cfg.get("iters", 300))
    lr = cfg.get("lr") or {}
    opt = torch.optim.Adam([{"params": [rot], "lr": lr.get("rotation", 0.02)},
                            {"params": [a_len, a_brd, a_dep], "lr": lr.get("scale", 0.03)},
                            {"params": [trans], "lr": lr.get("translation", 0.003)}])
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=iters, eta_min=0.002)
    w = {"joint": 1.0, "landmarks": 1.0, "containment": 3.0, "symmetry": 50.0, "smoothness": 20.0,
         "rotation": 0.01, "scale": 0.05} | (cfg.get("weights") or {})
    r0, r1 = (cfg.get("contain_ramp") or [100, 150])
    best, t0, nn = (float("inf"), None, -1), time.monotonic(), None
    for it in range(iters):
        W, S = fk()
        L_j = ((place(W, S, jb, J_local) - J_tgt) ** 2).sum(-1).mean() * 1e4
        L_lm = ((place(W, S, LM_bone, LM_local) - LM_tgt) ** 2).sum(-1).mean() * 1e4
        if hip:
            k = list(hip)
            x = place(W, S, jb[k], J_local[k])[:, 0]
            L_hip = ((x - T([hip[i] for i in k])) ** 2).mean() * 1e4
        else:
            L_hip = torch.zeros((), dtype=torch.float64)
        Pb = place(W, S, sb, S_local)
        if it % 20 == 0:
            nn = torch.as_tensor(kd.query(Pb.detach().numpy())[1])
        depth = ((V_t[nn] - Pb) * N_t[nn]).sum(-1)
        L_c = (torch.relu(need_t - depth) ** 2).mean() * 1e5
        L_sym = ((a_len[pairs[:, 0]] - a_len[pairs[:, 1]]) ** 2 + (a_brd[pairs[:, 0]] - a_brd[pairs[:, 1]]) ** 2).mean()
        L_sm = sum(((x[1:] - x[:-1]) ** 2).mean() for ch in chains for x in (a_len[ch], a_brd[ch]))
        ramp = min(1.0, max(0.0, (it - r0) / max(1, r1 - r0)))
        loss = (w["joint"] * L_j + w["landmarks"] * L_lm + float((cfg.get("hip_centre") or {}).get("weight", 5.0)) * L_hip + ramp * w["containment"] * L_c + w["symmetry"] * L_sym
                + w["smoothness"] * L_sm + w["rotation"] * (rot ** 2).sum()
                + w["scale"] * (torch.tanh(a_len) ** 2 + torch.tanh(a_brd) ** 2 + torch.tanh(a_dep) ** 2).mean())
        if it >= r1 and loss.item() < best[0]:
            best = (loss.item(), [x.detach().clone() for x in (rot, a_len, a_brd, a_dep, trans)], it)
        opt.zero_grad()
        loss.backward()
        opt.step()
        sched.step()
        if it % 50 == 0 or it == iters - 1:
            _LOG.debug(f"fit it {it}: loss {loss.item():.3f} joint {L_j.sqrt().item() * 10:.1f} mm "
                       f"landmarks {L_lm.sqrt().item() * 10:.1f} mm exposed {(depth < 0).double().mean().item():.3f}")
    with torch.no_grad():
        if best[1] is not None:
            for x, v in zip((rot, a_len, a_brd, a_dep, trans), best[1]):
                x.copy_(v)
        W, S = fk()
        Pb = place(W, S, sb, S_local)
        nn = torch.as_tensor(kd.query(Pb.numpy())[1])
        depth = ((V_t[nn] - Pb) * N_t[nn]).sum(-1).numpy()
        lm_res = np.linalg.norm((place(W, S, LM_bone, LM_local) - LM_tgt).numpy(), axis=1) * 1e3
        j_res = np.linalg.norm((place(W, S, jb, J_local) - J_tgt).numpy(), axis=1) * 1e3
        pb_ = d["point_bone"]
        pts = place(W, S, torch.as_tensor(pb_), T(local_of(d["point_rest"], pb_))).numpy()
        lm_pos = place(W, S, LM_bone, LM_local).numpy()
    Sn = S.numpy() / g
    qa = pelvis_qa(d, maps, prior, pts, lm_pos, lm_res, lm_tissue, V, N, kd, cfg, subject)
    metrics = {"iterations": iters, "best_iteration": best[2], "seconds": round(time.monotonic() - t0, 1),
               "stature_scale": round(g, 4), "soft_tissue_factor": round(soft, 3),
               "landmark_residual_mm": {"median": round(float(np.median(lm_res)), 1),
                                        "p90": round(float(np.percentile(lm_res, 90)), 1)},
               "joint_prior_residual_mm": {"median": round(float(np.median(j_res)), 1),
                                           "p90": round(float(np.percentile(j_res, 90)), 1)},
               "bone_exposed_frac_approx": round(float((depth < 0).mean()), 4),
               "too_shallow_frac_approx": round(float((depth < d["sample_min_depth_m"]).mean()), 4),
               "scale_rel_to_stature": {"length": [round(float(x), 3) for x in np.percentile(Sn[:, 1], [0, 50, 100])],
                                        "breadth": [round(float(x), 3) for x in np.percentile(Sn[:, 0], [0, 50, 100])]},
               "lr_scale_diff_max": round(float(np.abs(Sn[pairs[:, 0]] - Sn[pairs[:, 1]]).max()), 4),
               "tissue_by_sex": (subject or {}).get("sex") if cfg.get("tissue_by_sex") else None,
               "qa": qa}
    return {"W": W.numpy(), "S": S.numpy(), "points": {str(n): p.tolist() for n, p in zip(d["point_names"], pts)},
            "metrics": metrics}


PELVIS_LANDMARKS = ("greater_trochanter_l", "greater_trochanter_r", "iliac_crest_l", "iliac_crest_r", "sacrum_back")


def harrington_width(asis_l, asis_r) -> tuple:
    """(mid-ASIS x, hip-joint centre offset from it in m) of Harrington et al. 2007: 0.33 PW + 7.3 mm, PW = inter-ASIS
    width (the regression is sex-independent; Hara et al. 2016, Sci Rep 6:37707 found no gain from sex terms)."""
    pw = abs(float(asis_l[0]) - float(asis_r[0]))
    return (float(asis_l[0]) + float(asis_r[0])) / 2.0, 0.33 * pw + 0.0073


def harrington_width_targets(subject, d, ji, cfg) -> dict:
    """{rig entry index: target x (skeleton space)} for the femoral-head joints hip_l / hip_r (subject's left = +X)."""
    if not (cfg.get("hip_centre") or {}).get("enabled", True) or not subject or \
            subject.get("asis_l") is None or subject.get("asis_r") is None:
        return {}
    mid, off = harrington_width(subject["asis_l"], subject["asis_r"])
    jn = [str(n) for n in d["joint_names"]]
    out = {}
    for k, j in enumerate(ji):
        if jn[j] == "hip_l":
            out[k] = mid + off
        elif jn[j] == "hip_r":
            out[k] = mid - off
    return out


def pelvis_qa(d, maps, prior, pts, lm_pos, lm_res, lm_tissue, V, N, kd, cfg, subject=None) -> dict:
    """Hip / pelvis checks (mm) for anatomical plausibility, with warnings beyond cfg qa limits:
      hip_width_vs_harrington fitted inter-hip-joint width minus Harrington 2007 (0.66 x inter-ASIS + 14.6 mm)
      hip_width_vs_body       the same against the body's own hip joints (skin-ring prior; inflated by hip fat)
      trochanter_tissue       fitted greater trochanter -> nearest skin (actual) and the target depth, per side
      pelvic_landmark_residual  residual of each pelvic fit landmark"""
    names = [str(n) for n in d["point_names"]]
    jn = [str(n) for n in d["joint_names"]]
    out = {"pelvic_landmark_residual_mm": {}, "trochanter_tissue_mm": {}, "warnings": []}
    if all(k in names for k in ("hip_l", "hip_r")) and all(k in jn for k in ("hip_l", "hip_r")):
        fitted = abs(pts[names.index("hip_l")][0] - pts[names.index("hip_r")][0])
        body = abs(prior[jn.index("hip_l")][0] - prior[jn.index("hip_r")][0])
        out["hip_width_vs_body_mm"] = round(float((fitted - body) * 1e3), 1)
        if subject and subject.get("asis_l") is not None and subject.get("asis_r") is not None:
            _, off = harrington_width(subject["asis_l"], subject["asis_r"])
            out["hip_width_vs_harrington_mm"] = round(float((fitted - 2 * off) * 1e3), 1)
    lms = [l["name"] for l in maps["landmarks"]]
    for name in PELVIS_LANDMARKS:
        if name in lms:
            out["pelvic_landmark_residual_mm"][name] = round(float(lm_res[lms.index(name)]), 1)
    for side in ("l", "r"):
        name = f"greater_trochanter_{side}"
        if name in lms:
            k = lms.index(name)
            actual = float(kd.query(lm_pos[k])[0]) * 1e3
            out["trochanter_tissue_mm"][side] = {"actual": round(actual, 1), "target": round(float(lm_tissue[k]), 1)}
    limits = cfg.get("qa") or {}
    hw = out.get("hip_width_vs_harrington_mm")
    if hw is not None and abs(hw) > float(limits.get("hip_width_mm", 10.0)):
        out["warnings"].append(f"hip-joint width differs from Harrington 2007 by {hw} mm")
    for side, v in out["trochanter_tissue_mm"].items():
        if abs(v["actual"] - v["target"]) > float(limits.get("trochanter_tissue_mm", 10.0)):
            out["warnings"].append(f"greater trochanter {side}: tissue {v['actual']} mm, target {v['target']} mm")
    return out
