#!/usr/bin/env python3
"""Face-model prior for parametric MetaHuman faces (assets/face_model/face_model.json).

Input: ue/probe_face_model.py output (coefficients of a NEW default character + of the engine's scanned characters).
Stored: coefficient layout (22 patches: 8 placement values + k shape coefficients each), the neutral face, and per
sex the mean / standard deviation of every value, and a PCA of the scanned faces (deviations from their sex mean):
the directions in which real faces vary TOGETHER (left and right eye move as a pair, region shapes stay coherent).
Faces are SAMPLED from the PCA Gaussian (mh_humans/face.py); no individual character is used to build a human.
Left / right patch pairs (mirrored placement) are detected from the neutral face and stored for symmetrisation.
Scans listed in configs/metahuman.yaml face.exclude_scans are left out of both the sex means and the PCA.
  python scripts/build_face_model.py assets/face_model/probe_face_model.json
"""

import json
import sys
from pathlib import Path

import numpy as np
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mh_humans.paths import ASSETS  # noqa: E402

# sex of the engine's scanned characters (Masculine/Feminine body value > 0, or > -0.5 with a bust), ue/probe_presets.py
FEMALE = {"Ada", "Aera", "Asha", "Celeste", "Etta", "Grace", "Jelena", "Lani", "Sook-ja", "Sunita", "Tuya", "Vivian",
          "Zuri"}


def layout(c):
    n, i, out = int(c[0]), 1, []
    for _ in range(n):
        k = int(c[i + 8])
        out.append([i, k])
        i += 9 + k
    assert i == len(c)
    return out


def main():
    d = json.loads(Path(sys.argv[1]).read_text())
    cfg = yaml.safe_load((Path(__file__).resolve().parents[1] / "configs/metahuman.yaml").read_text())
    excl = {k: v for k, v in ((cfg.get("face") or {}).get("exclude_scans") or {}).items()}
    dropped = sorted(set().union(*map(set, excl.values()))) if excl else []
    unknown = set(dropped) - set(d["population"])
    assert not unknown, f"unknown scans in exclude_scans: {unknown}"
    d["population"] = {n: v for n, v in d["population"].items() if n not in dropped}
    neutral = np.array(d["new"]["coefficients"])
    lay = layout(neutral)
    stats = {}
    for sex in ("female", "male"):
        P = np.array([v for n, v in d["population"].items() if (n in FEMALE) == (sex == "female")])
        for c in P:
            assert layout(c) == lay
        stats[sex] = {"n": len(P), "mean": P.mean(0).round(6).tolist(), "std": P.std(0, ddof=1).round(6).tolist()}
    resid = []
    for sex in ("female", "male"):
        P = np.array([v for n, v in d["population"].items() if (n in FEMALE) == (sex == "female")])
        resid.append(P - np.array(stats[sex]["mean"]))
    R = np.concatenate(resid)
    _, sv, vt = np.linalg.svd(R, full_matrices=False)
    keep = sv > sv[0] * 1e-6
    pca = {"n": len(R), "std": (sv[keep] / np.sqrt(len(R) - 2)).round(6).tolist(),
           "components": vt[keep].round(6).tolist()}
    pairs = []
    for a, (ia, _) in enumerate(lay):
        for b, (ib, _) in enumerate(lay):
            ta, tb = neutral[ia + 5:ia + 8], neutral[ib + 5:ib + 8]
            if a < b and ta[0] > 0.5 and abs(ta[0] + tb[0]) < 0.1 and np.abs(ta[1:] - tb[1:]).max() < 0.1:
                pairs.append([a, b])
    out = {"version": 2, "source": "MetaHuman Creator UE 5.8.4 face model (ue/probe_face_model.py)",
           "layout": {"patches": lay, "note": "per patch at index i: quaternion w,x,y,z (4), scale (1), "
                                              "translation x,y,z cm (3), k (1), k shape coefficients"},
           "neutral": neutral.round(6).tolist(), "sex": stats, "pca": pca,
           "mirror_pairs": {"pairs": pairs, "note": "patch index pairs (subject left +x, right -x)"},
           "scans": {"used": sorted(d["population"]), "excluded": excl}}
    p = ASSETS / "face_model/face_model.json"
    p.write_text(json.dumps(out))
    print(p, "excluded", dropped, {s: v["n"] for s, v in stats.items()}, "values", len(neutral), "pca", len(pca["std"]), "pairs", pairs)


if __name__ == "__main__":
    main()
