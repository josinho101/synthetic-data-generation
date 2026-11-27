#!/usr/bin/env python3
"""Pose a composed human (arms raised, like the X-ray hands-on-head pose) with the same linear blend skinning Isaac
Sim uses, write the posed meshes as a static USD, and optionally render it (Blender, scripts/preview_render.py).
Checks shoulder skinning without Isaac Sim.

  python scripts/pose_skin_test.py <human.usd> --out <posed.usd> [--arm-deg 150] [--clavicle-deg 0] [--elbow-deg 100]
                                  [--png <front/back render.png>]

Pose (world frame of the human: Z up, faces -Y, subject's left = +X):
  --arm-deg      upper-arm elevation from hanging (deg) in the frontal plane (180 = straight up)
  --clavicle-deg how much of that elevation the clavicle takes (shoulder girdle), rotating about the forward axis
  --elbow-deg    elbow bend towards the head
  --skin-only    hide outfit and hair
Joints: MetaHuman clavicle_* / upperarm_* / lowerarm_* / hand_*, or the Z-Anatomy rig's clavicle_* / humerus_* /
ulna_* / carpus_*.
"""

import argparse
import shutil
import subprocess
from pathlib import Path

import numpy as np
from pxr import Usd, UsdGeom, UsdSkel, Vt

HERE = Path(__file__).resolve().parent


def rot(axis, deg):
    a = np.asarray(axis, float)
    a /= np.linalg.norm(a)
    t = np.radians(deg)
    K = np.array([[0, -a[2], a[1]], [a[2], 0, -a[0]], [-a[1], a[0], 0]])
    return np.eye(3) + np.sin(t) * K + (1 - np.cos(t)) * K @ K


def align(u, v):
    """Minimal rotation taking direction u to v (column-vector convention)."""
    u, v = u / np.linalg.norm(u), v / np.linalg.norm(v)
    c = np.cross(u, v)
    s, d = np.linalg.norm(c), float(np.dot(u, v))
    if s < 1e-9:
        return np.eye(3)
    return rot(c, np.degrees(np.arctan2(s, d)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("usd")
    ap.add_argument("--out", required=True)
    ap.add_argument("--png")
    ap.add_argument("--arm-deg", type=float, default=150)
    ap.add_argument("--clavicle-deg", type=float, default=0)
    ap.add_argument("--elbow-deg", type=float, default=100)
    ap.add_argument("--skin-only", action="store_true", help="hide outfit and hair (shows the body skin deformation)")
    a = ap.parse_args()

    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    src = Path(a.usd).resolve()
    if (out.parent / "textures").resolve() != (src.parent / "textures").resolve():
        if (out.parent / "textures").is_symlink() or (out.parent / "textures").exists():
            (out.parent / "textures").unlink()
        (out.parent / "textures").symlink_to(src.parent / "textures")
    shutil.copy(src, out)
    st = Usd.Stage.Open(str(out))
    skel = next(UsdSkel.Skeleton(p) for p in st.Traverse() if p.IsA(UsdSkel.Skeleton))
    joints = [str(j) for j in skel.GetJointsAttr().Get()]
    names = [j.split("/")[-1] for j in joints]
    idx = {n: i for i, n in enumerate(names)}
    parent = [idx.get(j.rsplit("/", 1)[0].split("/")[-1], -1) if "/" in j else -1 for j in joints]
    # USD matrices are row-vector (p' = p M); work with column 4x4 = M^T
    rest = [np.array(m).T for m in skel.GetRestTransformsAttr().Get()]
    bind = [np.array(m).T for m in skel.GetBindTransformsAttr().Get()]

    def world(local):
        W = [None] * len(local)
        for i in range(len(local)):
            W[i] = local[i] if parent[i] < 0 else W[parent[i]] @ local[i]
        return W

    local = [m.copy() for m in rest]

    def rotate_world(j, R):
        """Rotate joint j (and its subtree) about its own world position by world rotation R."""
        W = world(local)
        p = W[j][:3, 3]
        T = np.eye(4)
        T[:3, :3] = R
        T[:3, 3] = p - R @ p
        newW = T @ W[j]
        local[j] = (np.linalg.inv(W[parent[j]]) if parent[j] >= 0 else np.eye(4)) @ newW

    fwd = np.array([0.0, -1.0, 0.0])
    for s, sign in (("l", 1.0), ("r", -1.0)):
        names_mh = [f"{n}_{s}" for n in ("clavicle", "upperarm", "lowerarm", "hand")]
        names_za = [f"{n}_{s.upper()}" for n in ("clavicle", "humerus", "ulna", "carpus")]   # Z-Anatomy rig
        clav, up, lo, hand = (idx[n] for n in (names_mh if names_mh[1] in idx else names_za))
        if a.clavicle_deg:
            rotate_world(clav, rot(fwd, -sign * a.clavicle_deg))
        W = world(local)
        d = W[lo][:3, 3] - W[up][:3, 3]
        e = np.radians(a.arm_deg)
        target = np.array([sign * np.sin(e), 0.0, -np.cos(e)])
        rotate_world(up, align(d, target))
        W = world(local)
        d2 = W[hand][:3, 3] - W[lo][:3, 3]
        rotate_world(lo, rot(fwd, sign * a.elbow_deg) @ align(d2, target))   # straighten, then bend inwards
    W = world(local)
    skin = [W[j] @ np.linalg.inv(bind[j]) for j in range(len(joints))]

    for p in st.Traverse():
        if not p.IsA(UsdGeom.Mesh):
            continue
        b = UsdSkel.BindingAPI(p)
        ji, jw = b.GetJointIndicesAttr().Get(), b.GetJointWeightsAttr().Get()
        if ji is None:
            continue
        mesh = UsdGeom.Mesh(p)
        pts = np.array(mesh.GetPointsAttr().Get(), float)
        G = np.array(b.GetGeomBindTransformAttr().Get() or np.eye(4)).T
        jl = b.GetJointsAttr().Get()
        remap = [idx[str(j).split("/")[-1]] for j in jl] if jl else None
        n = int(b.GetJointIndicesPrimvar().GetElementSize())
        ji = np.array(ji).reshape(-1, n)
        jw = np.array(jw).reshape(-1, n)
        if remap:
            ji = np.array(remap)[ji]
        if ji.shape[0] == 1:                              # constant (rigid) binding
            ji, jw = np.repeat(ji, len(pts), 0), np.repeat(jw, len(pts), 0)
        ph = np.c_[pts, np.ones(len(pts))] @ G.T
        posed = np.zeros((len(pts), 3))
        S = np.stack(skin)
        for k in range(n):
            posed += jw[:, k:k + 1] * np.einsum("nij,nj->ni", S[ji[:, k]], ph)[:, :3]
        mesh.GetPointsAttr().Set(Vt.Vec3fArray.FromNumpy(posed.astype(np.float32)))
        for attr in ("primvars:skel:jointIndices", "primvars:skel:jointWeights", "primvars:skel:geomBindTransform",
                     "skel:joints"):
            if p.HasAttribute(attr):
                p.RemoveProperty(attr)
        p.RemoveAPI(UsdSkel.BindingAPI)
        if p.HasRelationship("skel:skeleton"):
            p.RemoveProperty("skel:skeleton")
    if a.skin_only:
        for q in list(st.Traverse()):
            if q.IsA(UsdGeom.Mesh) and ("_mh_outfit_" in str(q.GetPath()) or "_hair" in str(q.GetPath())):
                q.SetActive(False)
    # static result: drop skeleton + SkelRoot behaviour
    root = next(q for q in st.Traverse() if q.IsA(UsdSkel.Root))
    st.RemovePrim(skel.GetPath())
    root.SetTypeName("Xform")
    st.Save()
    print(out)
    if a.png:
        subprocess.run(["blender", "-b", "-P", str(HERE / "preview_render.py"), "--", "--out", str(Path(a.png).resolve()),
                        str(out.resolve())], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, check=True)
        print(a.png)


if __name__ == "__main__":
    main()
