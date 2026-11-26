#!/usr/bin/env python3
"""One-time MetaHuman <-> MakeHuman correspondence (mh_humans/correspondence.py).

  python scripts/build_correspondence.py --mh-usd ../output/humans/run-step1/humans/MH0002/MH0002.usd \
      --mpfb-dump ../output/humans/run-20261102-153830/work/H0006/skeleton_body.npz
Writes assets/correspondence/metahuman_to_makehuman.npz (+ _qa.json).
"""

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mh_humans.correspondence import build, proxy, read_metahuman            # noqa: E402
from mh_humans.paths import ASSETS, MPFB_ROOT                                # noqa: E402


# landmark_rules reference joint -> anatomical joint of an mpfb Z-Anatomy human (bind frame origin)
MPFB_REFS = {"hip": "femur_{S}", "knee": "tibia_{S}", "ankle": "talus_{S}", "shoulder": "humerus_{S}",
             "elbow": "ulna_{S}", "wrist": "carpus_{S}", "thumb": "proximal_phalanx1_hand_{S}",
             "pinky": "middle_phalanx5_hand_{S}", "ball": "proximal_phalanx3_foot_{S}"}


def mpfb_refs(dump_path: Path) -> dict:
    """Reference joints of the mpfb human whose body dump is `dump_path` (work/<id>/ -> humans/<id>/<id>.usd), in
    the dump's world space; eye = sphere centre of the eye mesh."""
    from pxr import Usd, UsdGeom, UsdSkel
    from mh_humans.paths import use_mpfb
    use_mpfb()
    from sdg_humans.landmark_rules import sphere_centre
    hid = dump_path.parent.name
    usd = dump_path.parents[2] / "humans" / hid / f"{hid}.usd"
    stage = Usd.Stage.Open(str(usd))
    sk = next(p for p in stage.Traverse() if p.IsA(UsdSkel.Skeleton))
    X = np.array(UsdGeom.Xformable(sk).ComputeLocalToWorldTransform(0))
    skel = UsdSkel.Skeleton(sk)
    pos = {str(j).split("/")[-1]: (np.array(b) @ X)[3, :3]
           for j, b in zip(skel.GetJointsAttr().Get(), skel.GetBindTransformsAttr().Get())}
    refs = {f"{r}_{S}": pos[j.format(S=S)] for r, j in MPFB_REFS.items() for S in ("L", "R")}
    for S in ("L", "R"):
        eye = next(p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh) and p.GetName().endswith(f"eye_{S}"))
        P = np.array(UsdGeom.Mesh(eye).GetPointsAttr().Get())
        E = np.array(UsdGeom.Xformable(eye).ComputeLocalToWorldTransform(0))
        refs[f"eye_{S}"] = np.asarray(sphere_centre(P @ E[:3, :3] + E[3, :3]))
    return refs


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mh-usd", required=True, help="composed mh-humans USD of the MetaHuman template")
    ap.add_argument("--mpfb-dump", required=True, help="mpfb-humans work/<id>/skeleton_body.npz (MakeHuman body)")
    ap.add_argument("--anchors", default=str(MPFB_ROOT / "configs/landmarks.yaml"))
    ap.add_argument("--out", default=str(ASSETS / "correspondence/metahuman_to_makehuman.npz"))
    ap.add_argument("--steps", type=int, default=150, help="Adam steps per annealing stage")
    ap.add_argument("--calibrated-pairs", action="store_true",
                    help="pair mpfb's calibrated anchors with the rules on the MetaHuman (default: rules on both)")
    a = ap.parse_args()
    t0 = time.time()
    dump = np.load(a.mpfb_dump)
    V, F = dump["vertices"].astype(np.float64), dump["triangles"].astype(np.int64)
    anchors = {k: int(v) for k, v in yaml.safe_load(open(a.anchors))["anchors"].items() if v is not None}
    mh = read_metahuman(a.mh_usd)
    src_refs = mpfb_refs(Path(a.mpfb_dump)) if not a.calibrated_pairs else None
    res = build(V, F, anchors, mh, {"steps_per_stage": a.steps}, src_refs=src_refs)
    # round trip: the stored UVs looked up again on the same character must give the projected points
    back = proxy(mh, res["uv"])
    rt = np.linalg.norm(back - res["projected"], axis=1)
    res["qa"]["roundtrip_mm"] = {"mean": round(float(rt.mean() * 1e3), 4), "max": round(float(rt.max() * 1e3), 4)}
    res["qa"]["seconds"] = round(time.time() - t0, 1)
    res["qa"]["source"] = {"mpfb_dump": str(a.mpfb_dump), "metahuman_usd": str(a.mh_usd), "anchors": str(a.anchors)}
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out, uv=res["uv"], part=res["part"], triangles=F, template_registered=res["registered"],
                        template_projected=res["projected"])
    out.with_name(out.stem + "_qa.json").write_text(json.dumps({**res["qa"], "target_anchors": res["target_anchors"]},
                                                               indent=2))
    print(json.dumps({k: v for k, v in res["qa"].items() if k != "anchor_error_mm"}, indent=2))
    worst = sorted(res["qa"]["anchor_error_mm"].items(), key=lambda kv: -kv[1])[:12]
    print("worst anchors (mm):", worst)


if __name__ == "__main__":
    main()
