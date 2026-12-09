#!/usr/bin/env python3
"""Render moments of a baked clip as sdg plays them (Blender, no Isaac): decodes <id>_motion.npz onto <id>.usd.

  python scripts/preview_clip.py <run>/humans/H0001 --clip hands_on_hip --times 1.2 3.5 6.0 --views right back \\
         --zoom hip --out ../output/humans/qa/hip.png

Views: front, back, left, right (the patient's side that is seen), or degrees (0 = front, 90 = the patient's left).
Zoom: body, upper, hip, arm, armpit. One column per time, one row per view. Write below the home directory: the Blender snap
cannot see /tmp."""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "sdg"))
VIEWS = {"front": 0.0, "left": 90.0, "back": 180.0, "right": 270.0}
# centre height / view height, as shares of the standing height
ZOOM = {"body": (0.5, 1.12), "upper": (0.74, 0.62), "hip": (0.55, 0.30), "arm": (0.62, 0.42), "armpit": (0.76, 0.28)}


def posed_usd(human: Path, clip: str, t: float, out: Path):
    from pxr import Gf, Usd, UsdGeom, UsdSkel, Vt
    from sdg_xray.baked_motion import ClipLibrary
    from sdg_xray.clothing import remove_faces
    hid = human.name
    lib = ClipLibrary(dict(np.load(human / f"{hid}_motion.npz")))
    st = Usd.Stage.Open(str(human / f"{hid}.usd"))
    root = st.GetDefaultPrim()
    code = lib.frame_code(clip, t)
    x = lib.points(lib.coefficients(code))
    for p in list(st.Traverse()):
        if p.IsA(UsdSkel.Skeleton):
            p.SetActive(False)
    for p in list(st.Traverse()):
        if p.IsA(UsdSkel.Root):
            p.SetTypeName("Xform")
        if p.IsA(UsdGeom.Mesh):
            for a in list(p.GetAttributes()):
                if a.GetName().startswith(("primvars:skel", "skel:")):
                    p.RemoveProperty(a.GetName())
            for r in list(p.GetRelationships()):
                if r.GetName().startswith("skel:"):
                    p.RemoveProperty(r.GetName())
            if UsdGeom.Imageable(p).ComputePurpose() == "guide":
                p.SetActive(False)
    base = str(root.GetPath())
    for mp in lib.mesh_paths:
        prim = st.GetPrimAtPath(base + mp)
        m = UsdGeom.Mesh(prim)
        pts = np.array(m.GetPointsAttr().Get(), np.float32)
        pts[lib.vis[mp]] = x[lib.vis_slices[mp]].reshape(-1, 3)
        m.GetPointsAttr().Set(Vt.Vec3fArray.FromNumpy(pts))
        for n in ("normals", "primvars:normals"):
            if prim.GetAttribute(n):
                prim.GetAttribute(n).Block()
    for k, rp in enumerate(lib.rigid_paths):
        xf = UsdGeom.Xformable(st.GetPrimAtPath(base + rp))
        xf.ClearXformOpOrder()
        xf.AddTransformOp().Set(Gf.Matrix4d(*[float(v) for v in lib.rigid(code)[k].ravel()]))
    remove_faces(st.GetPrimAtPath(base + str(lib.data["hide_mesh"])), np.asarray(lib.data["hide_keep"], bool))
    st.Export(str(out))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("human", type=Path)
    ap.add_argument("--clip", default="hands_on_hip")
    ap.add_argument("--times", type=float, nargs="+", default=[3.5])
    ap.add_argument("--views", nargs="+", default=["front", "right", "back"])
    ap.add_argument("--zoom", choices=list(ZOOM), default="body")
    ap.add_argument("--px", type=int, default=640)
    ap.add_argument("--samples", type=int, default=48)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    from PIL import Image
    human, out = a.human.resolve(), a.out.resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    height = json.loads((human / f"{human.name}.json").read_text())["body"]["height_cm"] / 100.0
    tiles, jobs, tmp = [], [], []
    for i, t in enumerate(a.times):
        usd = human / f".preview_{out.stem}_{i}.usdc"                # next to textures/ (relative texture paths)
        posed_usd(human, a.clip, t, usd)
        tmp.append(usd)
        shots = []
        for v in a.views:
            png = out.parent / f".{out.stem}_{i}_{v}.png"
            shots.append({"deg": VIEWS[v] if v in VIEWS else float(v), "png": str(png)})
            tiles.append((i, len(shots) - 1, png))
        jobs.append({"usd": str(usd), "shots": shots})
    z, h = ZOOM[a.zoom]
    spec = out.parent / f".{out.stem}.json"
    spec.write_text(json.dumps({"jobs": jobs, "z": z * height, "h": h * height, "px": a.px, "samples": a.samples}))
    r = subprocess.run(["blender", "-b", "-P", str(HERE / "preview_clip_blender.py"), "--", str(spec)], capture_output=True,
                       text=True)
    if any(not p.exists() for _i, _k, p in tiles):
        print(r.stdout[-3000:], r.stderr[-3000:])
        return 1
    ims = {(i, k): Image.open(p).convert("RGB") for i, k, p in tiles}
    w, hh = next(iter(ims.values())).size
    sheet = Image.new("RGB", (w * len(a.times), hh * len(a.views)))
    for (i, k), im in ims.items():
        sheet.paste(im, (i * w, k * hh))
    sheet.save(out)
    for p in [spec, *tmp, *[p for *_x, p in tiles]]:
        p.unlink()
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
