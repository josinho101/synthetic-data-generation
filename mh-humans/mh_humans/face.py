"""Parametric MetaHuman faces: sample the face model coefficients from a Gaussian prior per sex
(assets/face_model/face_model.json: mean / std of every value over the engine's scanned faces, built by
scripts/build_face_model.py). Every human starts from a NEW default character; no individual face is used."""

import json
from functools import lru_cache

import numpy as np

from .paths import ASSETS


@lru_cache(maxsize=1)
def load_model(path=None) -> dict:
    return json.loads(open(path or ASSETS / "face_model/face_model.json").read())


def _mirror_q(q):
    """Rotation mirrored across the x = 0 (sagittal) plane."""
    w, x, y, z = q
    return np.array([w, x, -y, -z])


def symmetrise(x: np.ndarray, m: dict, strength: float) -> np.ndarray:
    """Blend each left / right patch pair's placement towards its mirror average (strength 1: exactly mirrored;
    scanned faces differ by only ~0.5 mm between sides)."""
    lay = m["layout"]["patches"]
    for a, b in (m.get("mirror_pairs") or {}).get("pairs", []):
        ia, ib = lay[a][0], lay[b][0]
        qa, qb = x[ia:ia + 4], x[ib:ib + 4]
        qm = (qa + _mirror_q(qb)) / 2
        qm /= np.linalg.norm(qm)
        ta, tb = x[ia + 5:ia + 8].copy(), x[ib + 5:ib + 8].copy()
        tm = (ta + tb * np.array([-1, 1, 1])) / 2
        sm = (x[ia + 4] + x[ib + 4]) / 2
        for i, q, t in ((ia, qm, tm), (ib, _mirror_q(qm), tm * np.array([-1, 1, 1]))):
            x[i:i + 4] = (1 - strength) * x[i:i + 4] + strength * q
            x[i:i + 4] /= np.linalg.norm(x[i:i + 4])
            x[i + 4] = (1 - strength) * x[i + 4] + strength * sm
            x[i + 5:i + 8] = (1 - strength) * x[i + 5:i + 8] + strength * t
    return x


def _sex_axis(r: np.ndarray, m: dict, sex: str, sc: dict) -> np.ndarray:
    """Keep a sampled residual r on its own sex's side of the face model: the axis u runs from the other sex's mean to
    this sex's mean. no_cross: drop the part of r that points towards the other sex (a woman's face never drifts
    towards the male mean); push: extra shift along u, as a fraction of the gap between the sex means."""
    other = "male" if sex == "female" else "female"
    if other not in m["sex"] or not sc:
        return r
    d = np.array(m["sex"][sex]["mean"]) - np.array(m["sex"][other]["mean"])
    gap = np.linalg.norm(d)
    u = d / gap
    a = float(r @ u)
    if sc.get("no_cross", False) and a < 0:
        r = r - a * u
    return r + float(sc.get("push", 0.0)) * gap * u


def sample_face(sex: str, seed: int, cfg: dict) -> tuple:
    """-> (coefficients [1397] list, info). cfg = metahuman.yaml face:
      method        "pca" (default, needs face_model v2): sex mean + sum_k scale * z_k * std_k * component_k over the
                    PCA of the scanned faces, so values vary jointly as in real faces; "independent": every value
                    drawn on its own (old; produced mismatched eyes / regions)
      shape_scale   x std (pca: of every component; independent: of the shape coefficients)
      placement_scale  independent only: x std of the patch placements
      truncate      z-scores clipped to +-truncate
      symmetry      0..1 blend of left / right patch placements to their mirror average (default 1)"""
    m = load_model(cfg.get("model"))
    s = m["sex"][sex]
    mean, std = np.array(s["mean"]), np.array(s["std"])
    rng = np.random.default_rng(seed)
    t = float(cfg.get("truncate", 2.5))
    shape_scale, place_scale = float(cfg.get("shape_scale", 1.0)), float(cfg.get("placement_scale", 1.0))
    sex_cfg = (cfg.get("per_sex") or {}).get(sex) or {}
    shape_scale = float(sex_cfg.get("shape_scale", shape_scale))
    method = cfg.get("method", "pca") if "pca" in m else "independent"
    neutral = np.array(m["neutral"], dtype=np.float64)
    if method == "pca":
        sd = np.array(m["pca"]["std"])
        z = np.clip(rng.standard_normal(len(sd)), -t, t)
        r = (shape_scale * z * sd) @ np.array(m["pca"]["components"])
        x = mean + _sex_axis(r, m, sex, sex_cfg)
    else:
        z = np.clip(rng.standard_normal(len(mean)), -t, t)
        x = mean.copy()
        for i, k in m["layout"]["patches"]:
            pl = slice(i, i + 8)                       # quaternion (4), scale, translation (3)
            x[pl] = mean[pl] + place_scale * std[pl] * z[pl]
            sh = slice(i + 9, i + 9 + k)
            x[sh] = mean[sh] + shape_scale * std[sh] * z[sh]
    x[0] = neutral[0]
    for i, k in m["layout"]["patches"]:
        x[i + 8] = neutral[i + 8]                      # coefficient counts are structure, not values
        x[i:i + 4] /= np.linalg.norm(x[i:i + 4])
    sym = float(cfg.get("symmetry", 1.0))
    if sym > 0:
        x = symmetrise(x, m, sym)
    info = {"sex_prior": sex, "prior_n": s["n"], "method": method, "shape_scale": shape_scale,
            "placement_scale": place_scale if method == "independent" else None, "symmetry": sym,
            "sex_axis": {k: sex_cfg[k] for k in ("push", "no_cross") if k in sex_cfg} or None,
            "z_rms": round(float(np.sqrt((z ** 2).mean())), 3)}
    return x.tolist(), info
