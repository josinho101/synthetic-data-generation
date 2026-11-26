#!/usr/bin/env python3
"""QA of the MetaHuman <-> MakeHuman correspondence on composed humans: MakeHuman-layout proxy, mpfb's calibrated
landmark anchors (red; ear canal / tragus / pronasale green) and the 59 Z-Anatomy fit skin landmarks (blue) drawn
on each character's skin (Blender), plus a contact sheet.

  python scripts/qa_correspondence.py <human.usd> [<human.usd> ...] --out ../output/humans/qa/correspondence
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from mh_humans.correspondence import proxy, read_metahuman                  # noqa: E402
from mh_humans.paths import ASSETS, MPFB_ROOT                                # noqa: E402

HEAD_KEYS = ("ear_canal", "tragus", "pronasale")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("usd", nargs="+")
    ap.add_argument("--out", required=True)
    ap.add_argument("--corr", default=str(ASSETS / "correspondence/metahuman_to_makehuman.npz"))
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    uv = np.load(a.corr)["uv"]
    anchors = {k: int(v) for k, v in yaml.safe_load(open(MPFB_ROOT / "configs/landmarks.yaml"))["anchors"].items()
               if v is not None}
    fit_lms = json.load(open(MPFB_ROOT / "assets/zanatomy/maps.json"))["landmarks"]
    from pxr import Usd, UsdGeom
    sheets = []
    for usd in a.usd:
        hid = Path(usd).stem
        mh = read_metahuman(usd)
        P = proxy(mh, uv)
        stage = Usd.Stage.Open(usd)
        base = next(p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh) and p.GetName() == "base")
        X = np.array(UsdGeom.Xformable(base).ComputeLocalToWorldTransform(0))
        W = P @ X[:3, :3] + X[3, :3]
        head_z = W[:, 2].max() - 0.26
        pts = [{"name": n, "p": W[i].tolist(),
                "r": 0.0035 if any(k in n for k in HEAD_KEYS) else 0.005 if W[i][2] > head_z else 0.011,
                "color": [0.0, 0.75, 0.1] if any(k in n for k in HEAD_KEYS) else [0.9, 0.0, 0.0]}
               for n, i in anchors.items()]
        pts += [{"name": f"fit:{l['name']}", "p": W[np.array(l["skin_vertices"])].mean(0).tolist(), "r": 0.008,
                 "color": [0.0, 0.2, 1.0]} for l in fit_lms]
        jp = out / f"{hid}_points.json"
        jp.write_text(json.dumps(pts))
        np.save(out / f"{hid}_proxy.npy", P)
        subprocess.run(["blender", "-b", "-P", str(Path(__file__).with_name("qa_points_render.py")), "--",
                        "--usd", str(Path(usd).resolve()), "--points", str(jp), "--out", str(out / hid)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, check=True)
        sheets.append(hid)
    from PIL import Image
    views = ["front", "back", "left", "torso_back", "pelvis_front", "arm_left", "legs_front", "head_front",
             "head_left"]
    rows = []
    for hid in sheets:
        ims = [Image.open(out / f"{hid}_{v}.png").convert("RGB") for v in views]
        h = 700
        ims = [im.resize((int(im.width * h / im.height), h)) for im in ims]
        row = Image.new("RGB", (sum(i.width for i in ims), h), "white")
        x = 0
        for im in ims:
            row.paste(im, (x, 0))
            x += im.width
        rows.append(row)
    sheet = Image.new("RGB", (max(r.width for r in rows), sum(r.height for r in rows)), "white")
    y = 0
    for r in rows:
        sheet.paste(r, (0, y))
        y += r.height
    sheet.save(out / "contact_sheet.png")
    print(out / "contact_sheet.png")


if __name__ == "__main__":
    main()
