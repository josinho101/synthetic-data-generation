"""Z-Anatomy anatomical rig on a composed MetaHuman (the same skeletal layer as mpfb-humans' `zanatomy`).

The mpfb Z-Anatomy fit works on the MakeHuman base mesh layout. The MetaHuman <-> MakeHuman correspondence
(assets/correspondence, correspondence.proxy) gives 13380 MakeHuman-layout points on this human's own skin, so mpfb's
fit() runs unchanged on them; mpfb's usd_rig.rewrite() then replaces the MetaHuman skeleton by the anatomical rig
(156 bones + bone meshes as guides) and re-skins every mesh through a MetaHuman -> anatomical weight map
(metahuman_weight_map). Skin landmarks are mpfb's 77 anchors (MakeHuman vertex ids), taken on the proxy and snapped
to the MetaHuman skin; vertebral levels (C1..L5, used e.g. for T7 chest height) are the fitted vertebra centres.
The MetaHuman body mesh, clothes, hair and materials are unchanged.
"""

import copy
import json
import logging
import re
import time

import numpy as np
import yaml

from .paths import ASSETS, MPFB_ROOT, use_mpfb

_LOG = logging.getLogger("mh_humans.zanatomy")

SPINE_SPLIT = ["spine_01", "spine_02", "spine_03", "spine_04", "spine_05", "neck_01", "neck_02"]
FINGER = {"thumb": 1, "index": 2, "middle": 3, "ring": 4, "pinky": 5}
TOE = {"bigtoe": 1, "indextoe": 2, "middletoe": 3, "ringtoe": 4, "littletoe": 5}


def metahuman_bone(leaf: str, path: str):
    """Anatomical bone for one MetaHuman joint (leaf name, full joint path), 'SPLIT' for the spine / neck chain, or
    None for joints that carry no weight. Rules follow the joint's anatomy (twist / corrective / helper joints go to
    the bone they sit on)."""
    if leaf in ("root", "pelvis"):
        return "pelvis"
    if leaf in SPINE_SPLIT:
        return "SPLIT"
    if leaf == "head" or "/head/" in path + "/":
        return "skull"
    m = re.match(r".*_([lr])$", leaf)
    if not m:
        return "skull" if "/neck_" in path else None
    S = m.group(1).upper()
    if leaf.startswith("ik_"):
        return None
    if leaf.startswith(("clavicle_scap", "spine_04_latissimus", "clavicle_out")):
        return f"scapula_{S}"
    if leaf.startswith(("clavicle_pec", "clavicle_")):
        return f"clavicle_{S}"
    if leaf.startswith("upperarm_"):
        return f"humerus_{S}"
    if leaf.startswith("lowerarm_twist"):
        return f"radius_{S}"                      # forearm roll (pronation) is the radius turning about the ulna
    if leaf.startswith("lowerarm_"):
        return f"ulna_{S}"
    if leaf.startswith(("hand_", "wrist_")):
        return f"carpus_{S}"
    f = re.match(r"(thumb|index|middle|ring|pinky)_(metacarpal|\d\d)(?:_(\w+?))?_[lr]$", leaf)
    if f:
        digit, seg, extra = FINGER[f.group(1)], f.group(2), f.group(3) or ""
        if f.group(1) == "thumb":                 # thumb_01 = metacarpal 1, _02 proximal, _03 distal
            seg_name = {"01": "metacarpal", "02": "proximal", "03": "distal"}[seg]
        else:
            seg_name = {"metacarpal": "metacarpal", "01": "proximal", "02": "middle", "03": "distal"}[seg]
            if seg == "01" and extra.startswith("palm"):
                seg_name = "metacarpal"           # palm helper joints sit over the metacarpal
        return f"metacarpal{digit}_{S}" if seg_name == "metacarpal" else f"{seg_name}_phalanx{digit}_hand_{S}"
    t = re.match(r"(bigtoe|indextoe|middletoe|ringtoe|littletoe)_(\d\d)_[lr]$", leaf)
    if t:
        digit = TOE[t.group(1)]
        return f"{'proximal' if t.group(2) == '01' else 'distal'}_phalanx{digit}_foot_{S}"
    if leaf.startswith("thigh_"):
        return f"femur_{S}"
    if leaf.startswith("calf_"):
        return f"tibia_{S}"
    if leaf.startswith(("foot_", "ankle_")):
        return f"talus_{S}"
    if leaf.startswith("ball_"):
        return f"midfoot_{S}"
    return None


def metahuman_weight_map(joint_paths: list, bone_names: list) -> dict:
    """{weights: {MetaHuman leaf: anatomical bone}, spine_split: [...], weights_default, unmapped: [...]} (the
    `weights` / `spine_split` part of mpfb's maps.json, for this skeleton). Raises on a bone the reference lacks."""
    bones, weights, unmapped = set(bone_names), {}, []
    for path in joint_paths:
        leaf = path.split("/")[-1]
        b = metahuman_bone(leaf, path)
        if b == "SPLIT":
            continue
        if b is None:
            unmapped.append(leaf)
            continue
        if b not in bones:
            raise ValueError(f"weight map: {leaf} -> {b}, not a Z-Anatomy bone")
        weights[leaf] = b
    return {"weights": weights, "spine_split": SPINE_SPLIT, "weights_default": "skull", "unmapped": unmapped}


def layer_config(overrides: dict = None) -> dict:
    cfg = yaml.safe_load(open(MPFB_ROOT / "configs/skeleton.yaml"))["zanatomy"]
    cfg = dict(cfg, **(overrides or {}))
    if cfg.get("reference_dir") and not str(cfg["reference_dir"]).startswith("/"):
        cfg["reference_dir"] = str((MPFB_ROOT / cfg["reference_dir"]).resolve())
    return cfg


def apply(usd_path, meta: dict, overrides: dict = None) -> dict:
    """Fit Z-Anatomy into the composed MetaHuman `usd_path` and replace its rig in place. -> {anatomy, skeleton,
    landmarks (stage space), skeleton_layer info, warnings}."""
    use_mpfb()
    from pxr import Usd, UsdGeom
    from scipy.spatial import cKDTree
    from sdg_humans.skeleton.zanatomy.fit import fit
    from sdg_humans.skeleton.zanatomy.reference import load, resolve_dir
    from sdg_humans.skeleton.zanatomy.usd_rig import rewrite
    from sdg_humans.usd_post import set_anatomy_purpose

    from .correspondence import proxy, read_metahuman

    t0 = time.time()
    layer_cfg = layer_config(overrides)
    ref = load(str(resolve_dir(layer_cfg)))
    corr = np.load(ASSETS / "correspondence/metahuman_to_makehuman.npz")
    mh = read_metahuman(usd_path)
    V = proxy(mh, corr["uv"])                                   # skeleton space, MakeHuman layout
    tris = corr["triangles"]

    stage = Usd.Stage.Open(str(usd_path))
    skel_prim = next(p for p in stage.Traverse() if p.GetTypeName() == "Skeleton")
    Xs = np.array(UsdGeom.Xformable(skel_prim).ComputeLocalToWorldTransform(0)).T
    joint_paths = [str(j) for j in skel_prim.GetAttribute("joints").Get()]
    del stage
    to_stage = lambda p: (np.asarray(p) @ Xs[:3, :3].T + Xs[:3, 3])   # noqa: E731

    # skin landmarks: mpfb anchors on the proxy, snapped to the nearest MetaHuman skin vertex
    anchors = {k: int(v) for k, v in yaml.safe_load(open(MPFB_ROOT / "configs/landmarks.yaml"))["anchors"].items()
               if v is not None}
    kd = cKDTree(mh["points"])
    landmarks = {}
    for name, vid in anchors.items():
        d, i = kd.query(V[vid])
        landmarks[name] = {"kind": "anchor", "source": "metahuman correspondence", "makehuman_vertex": vid,
                           "vertex": int(i), "mesh": "base", "snap_mm": round(float(d) * 1e3, 2),
                           "rest_position_m": [round(float(v), 5) for v in to_stage(mh["points"][i])]}

    identity = (meta or {}).get("identity") or {}
    body = (meta or {}).get("body") or {}
    bmi = float(body.get("bmi") or body.get("target_bmi") or 23.0)
    subject = {"sex": identity.get("sex"), "age_years": identity.get("age_years")}
    for side in ("l", "r"):
        vid = anchors.get(f"asis_{side.upper()}")
        subject[f"asis_{side}"] = None if vid is None else V[vid].tolist()
    result = fit(ref, V, tris, bmi, layer_cfg, subject)
    W = result["W"]
    # vertebral levels C1..L5: centre of each fitted vertebra (mid-point of its upper / lower disc points)
    pts = result["points"]
    for name in ref.names:
        if name.startswith("vertebra_"):
            lv = name.split("_", 1)[1]
            ups = [k for k in pts if k.startswith("iv_") and k.endswith(f"_{lv}")]
            downs = [k for k in pts if k.startswith(f"iv_{lv}_")]
            if ups and downs:
                c = (np.array(pts[ups[0]]) + np.array(pts[downs[0]])) / 2
            else:
                c = W[ref.names.index(name)][:3, 3]
            landmarks[lv] = {"kind": "internal", "level": lv, "source": "zanatomy fit (vertebra centre)",
                             "rest_position_m": [round(float(v), 5) for v in to_stage(c)]}
    result["points"] = {k: to_stage(p).tolist() for k, p in pts.items()}
    m = result["metrics"]

    wm = metahuman_weight_map(joint_paths, ref.names)
    ref_mh = copy.copy(ref)
    ref_mh.maps = dict(ref.maps, weights=wm["weights"], spine_split=wm["spine_split"],
                       weights_default=wm["weights_default"])
    summary = rewrite(usd_path, ref_mh, result, layer_cfg, ("LM_", "AN_"))
    stage = Usd.Stage.Open(str(usd_path))
    purpose = layer_cfg.get("bone_purpose", "guide")
    group = stage.GetPrimAtPath(summary["skeleton_prim"].rsplit("/", 1)[0] + "/ZAnatomy")
    if purpose and purpose != "default" and group:
        UsdGeom.Imageable(group).CreatePurposeAttr().Set(purpose)
    guides = set_anatomy_purpose(stage, purpose)
    stage.GetRootLayer().Save()

    warnings = []
    limit = float(layer_cfg.get("warn_exposed_frac", 0.03))
    if m["bone_exposed_frac_approx"] > limit:
        warnings.append(f"skeleton: ~{m['bone_exposed_frac_approx']:.1%} of bone samples outside the skin "
                        f"(> {limit:.0%})")
    warnings += [f"skeleton QA: {w}" for w in (m.get("qa") or {}).get("warnings", [])]
    anatomy = {"source": "zanatomy", "fitted_on": "metahuman via MakeHuman-layout proxy",
               "reference_version": ref.version, "license": "CC-BY-SA-4.0", "bone_meshes": summary["bone_meshes"],
               "count": len(summary["bone_meshes"]), "bone_triangles": summary["bone_triangles"], "fit": m,
               "points_m": result["points"], "points_space": "world (stage)"}
    skeleton = {"rig": "zanatomy_anatomical", "bone_count": summary["joints"],
                "deform_bone_count": summary["anatomical_joints"], "usd_skeleton_prim": summary["skeleton_prim"],
                "source_rig": "metahuman"}
    info = {"layer": "zanatomy", "reference": ref.version, "reskinned_meshes": summary["reskinned_meshes"],
            "dropped_weight": summary["dropped_weight"], "guide_prims": guides,
            "unweighted_metahuman_joints": wm["unmapped"], "seconds": round(time.time() - t0, 1)}
    _LOG.info("zanatomy: fit %.1fs, landmarks median %s mm, exposed ~%.3f, %d meshes re-skinned",
              m["seconds"], m["landmark_residual_mm"]["median"], m["bone_exposed_frac_approx"],
              len(summary["reskinned_meshes"]))
    return {"anatomy": anatomy, "skeleton": skeleton, "landmarks": landmarks, "info": info, "warnings": warnings}
