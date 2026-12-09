"""Unreal bake of a composed MetaHuman: a library of motion clips with Unreal's own deformation, for sdg to play.

Isaac deforms a skinned human with plain linear blend skinning: no RigLogic correctives, no garment simulation.
Here Unreal plays each clip on the built MetaHuman (ue/bake_clips.py) and records the posed render vertices and the
body joints; this module maps the recording onto the composed human USD (same meshes, materials, textures) and writes

  humans/<id>/<id>_motion.npz    the visible vertices of every mesh per timeline frame, as principal components (hair: a
                                 transform); clips laid end to end, clip_json {fps, frames, clips: {name: {start, frames, loop,
                                 phases_s}}}; which body faces stay under the clothes; face shapes (blink, gaze); and the joint
                                 matrices for sdg's annotations: MetaHuman (mh_world [F, J, 4, 4]: rest = identity rotation at
                                 the rest position, translation = posed joint position) and Z-Anatomy derived from them
                                 (za_world [F, K, 4, 4]); column-vector (p' = M p), metres, the human's stage space incl. lift

Clips (configs/bake.yaml): MetaHuman stand idle and walk loop from the engine; one clip per X-ray arm pose of
sdg/configs/poses.yaml, authored in Unreal from the idle (mh_humans/pose_solve.py: up / hold / down).

Mapping (from the 2026-11-27 spike, output/bake/<id>_body_rom):
  * fit: Unreal (cm, left-handed, +Y front) -> USD (m, mirrored Y) plus the SkelRoot floor lift; checked by the
    median distance of the Unreal rest capture to the USD rest geometry (~0 mm);
  * every USD vertex follows its closest point on Unreal's surface: barycentric point of the posed triangle plus its
    rest offset in the triangle's frame; garments only follow their own (labelled) part of Unreal's outfit mesh, skin
    follows Unreal's body / face, skin Unreal does not have (hidden under clothes) follows the garment over it;
  * the face (own skeleton, not recorded per frame) and everything on it follow the recorded spine_05 / neck / head
    joints (blended by height); head-mesh skin below the neck covered by a garment follows the garment (2 cm blend);
  * seams welded (co-located vertices move as one), garments pushed out along their per-frame normals (outer layer
    8 mm, others 5 mm: no cloth simulation), covered body skin removed (faces >= half covered), rest normals dropped.
"""

import json
import logging
import math
import re
import shutil
import sys
import time
from pathlib import Path

import numpy as np

from .correspondence import project_to_surface
from .paths import PROJECT_ROOT

_LOG = logging.getLogger("mh_humans.bake")

MH_JOINTS = ["root", "pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "spine_05", "neck_01", "neck_02", "head",
             *[f"{n}_{s}" for s in "lr" for n in ("clavicle", "upperarm", "lowerarm", "hand", "thigh", "calf", "foot",
                                                    "ball")]]
WALK_JOINTS = [j for j in MH_JOINTS if j != "root"]
FINGERS = [f"{f}_{n}_{s}" for s in "lr" for f in ("thumb", "index", "middle", "ring", "pinky") for n in ("01", "02", "03")]
SPINE_CHAIN = ["pelvis", "spine_01", "spine_02", "spine_03", "spine_04", "spine_05", "neck_01", "neck_02", "head"]
HEAD_JOINTS = ["spine_05", "neck_01", "neck_02", "head"]
UE_TO_USD = np.diag([1.0, -1.0, 1.0])                     # Unreal is left-handed: mirror Y (cm -> m separately)

# Z-Anatomy bone -> MetaHuman joint it moves with ("SPINE": blended along the spine chain by height)
ZA_RULES = [
    (r"^(pelvis|sacrum)$", "pelvis"),
    (r"^(skull|mandible|hyoid)$", "head"),
    (r"^(clavicle|scapula)_([LR])$", "clavicle_{s}"),
    (r"^humerus_([LR])$", "upperarm_{s}"),
    (r"^(ulna|radius)_([LR])$", "lowerarm_{s}"),
    (r"^(carpus|metacarpal\d+|(proximal|middle|distal)_phalanx\d+_hand)_([LR])$", "hand_{s}"),
    (r"^(femur|patella)_([LR])$", "thigh_{s}"),
    (r"^(tibia|fibula)_([LR])$", "calf_{s}"),
    (r"^(talus|calcaneus)_([LR])$", "foot_{s}"),
    (r"^(midfoot|metatarsal\d+|(proximal|middle|distal)_phalanx\d+_foot)_([LR])$", "ball_{s}"),
    (r"^(vertebra_[CTL]\d+|rib\d+_[LR]|sternum)$", "SPINE"),
]


def za_driver(name: str):
    """MetaHuman joint a Z-Anatomy bone moves with, "SPINE", or None (-> its parent's)."""
    for pat, target in ZA_RULES:
        m = re.match(pat, name)
        if m:
            side = name.rsplit("_", 1)[-1].lower() if name.endswith(("_L", "_R")) else ""
            return target.format(s=side)
    return None


# ----------------------------------------------------------------------------------------------------------- specs
def clip_plan(cfg: dict, poses: dict) -> list:
    """[{name, anim | author, start_s, end_s, loop, phases_s?}] from configs/bake.yaml and sdg's poses.yaml."""
    plan = []
    for c in cfg.get("clips", []):
        loop = c.get("loop", False)
        plan.append({"name": c["name"], "anim": c["anim"], "start_s": float(c.get("start_s", 0.0)),
                     "end_s": float(c["end_s"]) if c.get("end_s") is not None else None,
                     "loop": loop if loop == "pingpong" else bool(loop)})
    hold = float(cfg.get("pose_hold_s", 4.0))
    t = poses.get("timing") or {}
    for name in cfg.get("poses", list((poses.get("arm_poses") or {}).keys())):
        end = float(t.get("arms_up_s", 2.5)) + hold + float(t.get("arms_down_s", 2.2))
        plan.append({"name": name, "author": True, "start_s": 0.0, "end_s": end, "loop": False})
    turns = cfg.get("turns") or {}
    if turns.get("enabled", False):                               # stepping turns in place (pose_solve.turn_tracks)
        for deg in turns.get("angles", [90, 180]):
            for direction in ("left", "right"):
                plan.append({"name": f"turn_{direction}_{int(deg)}", "author": True, "start_s": 0.0, "end_s": None,
                             "loop": False, "turn": {"deg": float(deg), "direction": direction},
                             "meta": {"turn": True}})
    walk = cfg.get("walk") or {}
    if walk.get("enabled", False):                                # patient-paced walk (pose_solve.walk_clips)
        from .pose_solve import WALK_PARTS
        for size in ("short", "long"):
            for part in WALK_PARTS:
                plan.append({"name": f"walk_{part}_{size}", "author": True, "start_s": 0.0, "end_s": None,
                             "loop": part == "loop", "fps": float(walk.get("fps", 30)), "walk": True,
                             "meta": {"walk": part, "size": size, "fps": float(walk.get("fps", 30))}})
    gestures = cfg.get("gestures") or {}
    if gestures.get("enabled", False):                            # small gestures on the stand
        for name in gestures.get("clips", []):
            plan.append({"name": name, "author": True, "start_s": 0.0, "end_s": None, "loop": False, "gesture": True,
                         "meta": {"gesture": True}})
    return plan


def load_poses(cfg: dict) -> dict:
    import yaml
    path = Path(cfg.get("poses_yaml", "../sdg/configs/poses.yaml"))
    if not path.is_absolute():
        path = (PROJECT_ROOT / path).resolve()
    return yaml.safe_load(path.read_text())


# ----------------------------------------------------------------------------------------------------------- math
def ue_mat(v) -> np.ndarray:
    """Unreal [x y z qx qy qz qw] (cm) -> 4x4 column-vector matrix in Unreal space."""
    from .pose_solve import q_to_m
    m = np.eye(4)
    m[:3, :3] = q_to_m(v[3:])
    m[:3, 3] = v[:3]
    return m


def ue_to_usd_mat(m: np.ndarray, t: np.ndarray) -> np.ndarray:
    """An Unreal transform (cm) as the same motion of USD points (m): p_usd = 0.01 F p_ue + t, so M_usd = A M_ue A^-1
    with A = [0.01 F | t]. Use it for motions (posed * rest^-1); it is not a joint frame (its translation is not the
    joint position)."""
    A = np.eye(4)
    A[:3, :3] = 0.01 * UE_TO_USD
    A[:3, 3] = t
    return A @ m @ np.linalg.inv(A)


def _frames(A, B, C):
    """Orthonormal triangle frames [.., 3, 3] (rows e1, e2, n) and a validity mask."""
    e1 = B - A
    n = np.cross(B - A, C - A)
    l1 = np.linalg.norm(e1, axis=-1, keepdims=True)
    ln = np.linalg.norm(n, axis=-1, keepdims=True)
    ok = (l1[..., 0] > 1e-9) & (ln[..., 0] > 1e-12)
    e1 = e1 / np.maximum(l1, 1e-9)
    n = n / np.maximum(ln, 1e-12)
    return np.stack([e1, np.cross(n, e1), n], axis=-2), ok


def surface_follow(allF, Uw, tv, bary, off, chunk=24):
    """Points following Unreal's posed surface: barycentric point of their triangle + their rest offset expressed in
    the triangle's local frame (offsets rotate with the surface). allF [F, V, 3], Uw [V, 3] rest, tv [n, 3]."""
    F0, ok0 = _frames(Uw[tv[:, 0]], Uw[tv[:, 1]], Uw[tv[:, 2]])
    local = np.einsum("nij,nj->ni", F0, off)
    X = np.empty((allF.shape[0], len(tv), 3), np.float32)
    for s0 in range(0, allF.shape[0], chunk):
        P = allF[s0:s0 + chunk]
        A, B, C = P[:, tv[:, 0]], P[:, tv[:, 1]], P[:, tv[:, 2]]
        base = A * bary[None, :, 0, None] + B * bary[None, :, 1, None] + C * bary[None, :, 2, None]
        Fr, ok = _frames(A, B, C)
        rot = np.einsum("fnij,ni->fnj", Fr, local)
        X[s0:s0 + chunk] = base + np.where((ok & ok0[None])[..., None], rot, off[None])
    return X


def weld(Pw, X, eps=1e-5):
    """Average the motion of vertices sharing a rest position (mesh split at sewing / UV seams). -> (X, n welded)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    from scipy.spatial import cKDTree
    pairs = cKDTree(Pw).query_pairs(eps, output_type="ndarray")
    if not len(pairs):
        return X, 0
    n = len(Pw)
    _, lab = connected_components(coo_matrix((np.ones(len(pairs)), (pairs[:, 0], pairs[:, 1])), shape=(n, n)),
                                  directed=False)
    counts = np.bincount(lab)
    grouped = counts[lab] > 1
    S = np.zeros((X.shape[0], counts.size, 3), np.float64)
    np.add.at(S, (slice(None), lab), X)
    X = X.copy()
    X[:, grouped] = (S / counts[None, :, None])[:, lab[grouped]]
    return X, int(grouped.sum())


def _triangulate(mesh):
    counts = np.array(mesh.GetFaceVertexCountsAttr().Get())
    idx = np.array(mesh.GetFaceVertexIndicesAttr().Get())
    starts = np.r_[0, np.cumsum(counts)[:-1]]
    return np.concatenate([np.c_[idx[starts], idx[starts + j], idx[starts + j + 1]][counts > j + 1]
                           for j in range(1, counts.max() - 1)])


def frame_normals(X, prim, chunk=32):
    """Area-weighted vertex normals of the prim's topology for every frame of X [f, n, 3]."""
    from pxr import UsdGeom
    m = UsdGeom.Mesh(prim)
    tris = _triangulate(m)
    if m.GetOrientationAttr().Get() == UsdGeom.Tokens.leftHanded:
        tris = tris[:, ::-1]
    N = np.zeros_like(X)
    for s0 in range(0, X.shape[0], chunk):
        P = X[s0:s0 + chunk]
        fn = np.cross(P[:, tris[:, 1]] - P[:, tris[:, 0]], P[:, tris[:, 2]] - P[:, tris[:, 0]])
        acc = np.zeros_like(P)
        for k in range(3):
            np.add.at(acc, (slice(None), tris[:, k]), fn)
        N[s0:s0 + chunk] = acc / np.maximum(np.linalg.norm(acc, axis=-1, keepdims=True), 1e-12)
    return N


# ----------------------------------------------------------------------------------------------------------- recording
class Recording:
    """ue/bake_clips.py output: rest capture (all components), per-clip frames (Face not recorded), joints."""

    def __init__(self, bake_dir: Path):
        self.dir = Path(bake_dir)
        self.meta = json.loads((self.dir / "meta.json").read_text())
        if self.meta.get("fatal") or not self.meta.get("done"):
            raise RuntimeError(f"bake recording incomplete: {self.meta.get('fatal') or 'not done'}")
        self.comps = self.meta["components"]
        self.nv = self.meta["vertices"]
        ref = self.dir / "ref"
        self.ref = {c: np.fromfile(ref / f"{c}_ref.f32", np.float32).reshape(-1, 3).astype(np.float64)
                    for c in self.comps}
        self.U = np.concatenate([self.ref[c] for c in self.comps])
        self.owner = np.concatenate([np.full(self.nv[c], k) for k, c in enumerate(self.comps)])
        offs = np.cumsum([0] + [self.nv[c] for c in self.comps])
        self.T = np.concatenate([np.array(json.loads((ref / f"{c}_tris.json").read_text()), dtype=np.int64)
                                 .reshape(-1, 3) + offs[k] for k, c in enumerate(self.comps)])
        self.ref_joints = json.loads((ref / "joints.json").read_text())
        self.clips = list(self.meta["clips"].keys())
        self.torn = None                                          # garments()

    def garments(self, clip: str, F: np.ndarray, repair: bool, simulated: bool):
        """frames() with the outfit's torn cloth pulled together (cloth_sim.repair_stretch), and, when `simulated`, a second
        array with the simulated cloth. -> (frames, frames with the final cloth, points repaired)."""
        from . import cloth_sim
        comp = next((c for c in self.comps if c not in ("Body", "Face")), None)
        if comp is None:
            return F, F, 0
        a = sum(self.nv[c] for c in self.comps[:self.comps.index(comp)])
        part, moved = slice(a, a + self.nv[comp]), 0
        if repair:
            if self.torn is None:                                 # one region for all clips, or the cloth jumps between them
                lab, first = cloth_sim.weld_index(self.ref[comp])
                T = lab[self.T[self.owner[self.T[:, 0]] == self.comps.index(comp)] - a]
                T = T[(T[:, 0] != T[:, 1]) & (T[:, 1] != T[:, 2]) & (T[:, 0] != T[:, 2])]
                E, bad = cloth_sim.edges_of(T), False
                for name in self.clips:
                    X = np.fromfile(self.dir / name / f"{comp}_frames.f32", np.float32).reshape(-1, self.nv[comp], 3)
                    bad = bad | cloth_sim.torn_edges(X[:, first], E, self.ref[comp][first])
                self.torn = (lab, first, T, bad)
            lab, first, T, bad = self.torn
            X, moved = cloth_sim.repair_stretch(F[:, part][:, first], T, self.ref[comp][first], bad)
            if moved:
                F[:, part] = X[:, lab]
        G = F
        if simulated and (self.dir / "cloth" / f"{clip}.npy").exists():
            G = F.copy()
            G[:, part] = cloth_sim.load(self.dir, clip, comp, F[:, part])
        return F, G, moved

    def frames(self, clip: str) -> np.ndarray:
        """[F, V, 3] float32 Unreal cm (all components; static ones repeat their rest capture)."""
        n = int(self.meta["clips"][clip]["frames"])
        parts = []
        for c in self.comps:
            raw = np.fromfile(self.dir / clip / f"{c}_frames.f32", np.float32) \
                if (self.dir / clip / f"{c}_frames.f32").exists() else np.zeros(0, np.float32)
            parts.append(raw.reshape(n, self.nv[c], 3) if raw.size else
                         np.repeat(self.ref[c][None].astype(np.float32), n, 0))
        return np.concatenate(parts, axis=1)

    def joints(self, clip: str) -> list:
        return json.loads((self.dir / clip / "joints.json").read_text())


# ----------------------------------------------------------------------------------------------------------- convert
def convert(rec: Recording, source_usd: Path, motion_npz: Path, za_usd: Path, lift_m: float, plan: list,
            cfg: dict) -> dict:
    """Map the recording onto `source_usd` (composed human, no garment relax; opened in memory, not changed on disk)
    -> the compressed motion file (motion_format)."""
    from pxr import Usd, UsdGeom
    from scipy.spatial import cKDTree

    t0 = time.time()
    rec.lift_m = lift_m
    tol = float(cfg.get("tol_mm", 5.0)) * 1e-3
    report = {"meshes": {}, "warnings": []}
    st = Usd.Stage.Open(str(source_usd))
    root = st.GetDefaultPrim() or next(iter(st.GetPseudoRoot().GetChildren()))
    rel_path = lambda q: str(q.GetPath())[len(str(root.GetPath())):]     # noqa: E731  (path below the human's root)
    meshes = [p for p in st.Traverse() if p.IsA(UsdGeom.Mesh) and UsdGeom.Imageable(p).ComputePurpose() != "guide"]

    def world(p):
        P = np.array(UsdGeom.Mesh(p).GetPointsAttr().Get(), float)
        M = np.array(UsdGeom.Xformable(p).ComputeLocalToWorldTransform(Usd.TimeCode.Default()))
        return P @ M[:3, :3] + M[3, :3], M
    W = {p.GetPath(): world(p) for p in meshes}

    # fit: fixed transform (Y mirror, cm -> m, floor lift), checked against the rest geometry
    t = np.array([0.0, 0.0, lift_m])
    to_usd = lambda X: (np.asarray(X) * 0.01) @ UE_TO_USD.T + t    # noqa: E731
    Uw = to_usd(rec.U)
    allW = np.concatenate([W[p.GetPath()][0] for p in meshes if p.GetName() != "hair"])
    resid = float(np.median(cKDTree(allW).query(Uw[:: max(1, len(Uw) // 5000)])[0]))
    report["fit_residual_mm"] = round(resid * 1e3, 3)
    if resid > float(cfg.get("max_fit_residual_mm", 1.0)) * 1e-3:
        raise RuntimeError(f"Unreal rest capture does not match the composed USD ({resid * 1e3:.1f} mm): "
                           "wrong character, LOD or floor lift")

    # timeline: clips end to end
    clips_meta, starts, total = {}, {}, 0
    for c in plan:
        n = int(rec.meta["clips"][c["name"]]["frames"])
        starts[c["name"]] = total
        clips_meta[c["name"]] = {"start": total, "frames": n, "loop": c.get("loop") or False,
                                 **({"phases_s": c["phases_s"]} if c.get("phases_s") else {}),
                                 **(c.get("meta") or {})}
        total += n
    cloth_cfg = cfg.get("cloth") or {}
    simulated = bool(cloth_cfg.get("enabled"))
    parts, moved = [], 0
    for c in plan:
        F, G, m = rec.garments(c["name"], rec.frames(c["name"]), bool(cfg.get("repair_stretch", True)), simulated)
        conv = lambda X: to_usd(X.reshape(-1, 3)).reshape(-1, len(rec.U), 3).astype(np.float32)      # noqa: E731
        a = conv(F)
        parts.append((a, a if G is F else conv(G)))
        moved = max(moved, m)
    allF = np.concatenate([a for a, _ in parts])                  # skin follows this one, also where it follows a garment
    allG = allF if all(a is b for a, b in parts) else np.concatenate([b for _, b in parts])          # the garments
    del parts
    report.update(repaired_points=moved, cloth_simulated=allG is not allF)
    joints_ue = [fr for c in plan for fr in rec.joints(c["name"])]

    # head / neck joint motion (Unreal space): face, eyes, teeth, lashes, hair
    refM = {n: ue_mat(rec.ref_joints[n]) for n in rec.ref_joints}
    rel = {n: np.stack([ue_mat(fr[n]) @ np.linalg.inv(refM[n]) for fr in joints_ue]) for n in HEAD_JOINTS}
    zj = np.array([refM[n][2, 3] for n in HEAD_JOINTS])
    neck_z = float(refM["neck_01"][2, 3])

    def head_motion(Xue):
        w = np.stack([np.interp(Xue[:, 2], zj, np.eye(len(HEAD_JOINTS))[i]) for i in range(len(HEAD_JOINTS))], 1)
        w /= np.maximum(w.sum(1, keepdims=True), 1e-9)
        H = np.c_[Xue, np.ones(len(Xue))]
        out = np.zeros((total, len(Xue), 3))
        for i, n in enumerate(HEAD_JOINTS):
            out += w[None, :, i, None] * np.einsum("fij,nj->fni", rel[n], H)[:, :, :3]
        return to_usd(out.reshape(-1, 3)).reshape(total, -1, 3)
    from_usd = lambda X: ((np.asarray(X) - t) @ UE_TO_USD) / 0.01    # noqa: E731

    # garments: label Unreal's single outfit mesh by our garment meshes
    T, owner = rec.T, rec.owner
    tri_comp = owner[T[:, 0]]
    outfit_k = [k for k, c in enumerate(rec.comps) if c not in ("Body", "Face")]
    face_k = rec.comps.index("Face") if "Face" in rec.comps else -1
    garments = [q for q in meshes if "_mh_outfit_" in str(q.GetPath())]
    tri_label = np.full(len(T), -1)
    if garments:
        ot = np.where(np.isin(tri_comp, outfit_k))[0]
        cent = Uw[T[ot]].mean(1)
        tri_label[ot] = np.stack([cKDTree(W[q.GetPath()][0]).query(cent)[0] for q in garments], 1).argmin(1)

    sdg = PROJECT_ROOT.parent / "sdg"
    if str(sdg) not in sys.path:
        sys.path.insert(0, str(sdg))
    from sdg_xray.clothing import _vertex_normals, covered_vertices, hide_body_under_clothes

    outer = tuple(cfg.get("outer_garments", ["shirt", "jacket", "top", "hoodie", "sweater", "coat"]))
    local, rigid = {}, {}
    for p in meshes:
        Pw, M = W[p.GetPath()]
        name = p.GetName()
        info = {"vertices": len(Pw)}
        if name == "hair":                                         # rigid with the head: a transform per frame
            rigid[rel_path(p)] = head_local_matrices(p, rel["head"], to_usd, M)
            info["mode"] = "head transform"
            report["meshes"][name] = info
            continue
        is_garment = "_mh_outfit_" in str(p.GetPath())
        if is_garment:
            allowed = tri_label == [q.GetPath() for q in garments].index(p.GetPath())
        else:
            allowed = ~np.isin(tri_comp, outfit_k)
        Ti = np.where(allowed)[0]
        ts, bary, q = project_to_surface(Pw, Uw, T[Ti])
        ti = Ti[ts]
        if not is_garment and outfit_k:                            # skin Unreal does not have: the garment over it
            far = np.linalg.norm(Pw - q, axis=1) > tol
            if far.any():
                To = np.where(np.isin(tri_comp, outfit_k))[0]
                t2, b2, q2 = project_to_surface(Pw[far], Uw, T[To])
                ti[far], bary[far], q[far] = To[t2], b2, q2
        off = Pw - q
        d = np.linalg.norm(off, axis=1)
        info.update(within_tol=round(float((d < tol).mean()), 4), median_mm=round(float(np.median(d)) * 1e3, 2),
                    p99_mm=round(float(np.percentile(d, 99)) * 1e3, 1))
        tv = T[ti]
        X = surface_follow(allG if is_garment else allF, Uw, tv, bary, off)
        if name == "base":
            own_skin = d < tol                                    # skin that Unreal has too, and did not remove
            body_rest = Pw
        on_face = owner[tv[:, 0]] == face_k
        if on_face.any():
            Xue = from_usd(Pw)
            under = np.zeros(len(Pw), bool)
            if name == "base" and garments:                       # shoulders / upper chest under a garment
                gt = np.where(tri_label >= 0)[0]
                li = np.where(on_face & (Xue[:, 2] < neck_z))[0]
                if len(li):
                    nrm = _vertex_normals(Pw, _triangulate(UsdGeom.Mesh(p)))
                    cov = covered_vertices(Pw[li], nrm[li], Uw[T[gt]], max_dist_m=0.07, inside_m=0.006)
                    if cov.any():
                        wg = np.clip(1.0 - cKDTree(Pw[li[cov]]).query(Pw[li])[0] / float(cfg.get("neck_blend_m", 0.02)),
                                     0.0, 1.0)
                        sel = li[wg > 0]
                        tg, bg, qg = project_to_surface(Pw[sel], Uw, T[gt])
                        w = wg[wg > 0][None, :, None]
                        X[:, sel] = w * surface_follow(allF, Uw, T[gt[tg]], bg, Pw[sel] - qg) + \
                            (1 - w) * head_motion(Xue[sel])
                        under[sel] = True
            jd = on_face & ~under
            X[:, jd] = head_motion(Xue[jd])
            info.update(head_joint_driven=int(jd.sum()), head_skin_following_garment=int(under.sum()))
        X, info["welded"] = weld(Pw, X)
        if is_garment:                                             # keep layers apart (no cloth simulation)
            infl = float(cfg.get("inflate_outer_m", 0.008)) if any(k in name.lower() for k in outer) else \
                float(cfg.get("inflate_m", 0.005))
            if allG is not allF:                                  # the simulation keeps its own distance from the skin
                infl = min(infl, float(cloth_cfg.get("inflate_m", 0.002)))
            X = X + infl * frame_normals(X, p)
            X, _ = weld(Pw, X)
            info["inflate_mm"] = infl * 1e3
        Minv = np.linalg.inv(M)
        local[rel_path(p)] = (X @ Minv[:3, :3] + Minv[3, :3]).astype(np.float32)    # [F, n, 3] mesh-local
        report["meshes"][name] = info

    # body skin under the clothes: which faces stay (same test as sdg; sdg applies this mask, the source is unchanged)
    body = next(q for q in meshes if q.GetName() == "base")
    bm = UsdGeom.Mesh(body)
    counts0 = np.array(bm.GetFaceVertexCountsAttr().Get())
    idx0 = np.array(bm.GetFaceVertexIndicesAttr().Get())
    hide = hide_body_under_clothes(root, [q.GetParent().GetName() for q in garments],
                                   subsets=tuple(cfg.get("hide_subsets", ["body_skin"])),
                                   min_cover_frac=float(cfg.get("hide_min_cover", 0.5)))
    keep = np.asarray(hide["keep"], bool)
    opened = keep_at_openings(keep, counts0, idx0, body_rest, own_skin, float(cfg.get("opening_margin_m", 0.08)))
    hide["removed"] -= opened
    hide["kept_at_openings"] = opened
    report["hidden_body"] = {k: v for k, v in hide.items() if k not in ("keep",)}
    fps = float(rec.meta["fps"])

    # joint tracks for sdg's annotations
    mh_names = [n for n in MH_JOINTS if n in joints_ue[0]]
    mh = np.stack([[ue_to_usd_mat(ue_mat(fr[n]), t) for n in mh_names] for fr in joints_ue])
    mh_rest = np.stack([ue_to_usd_mat(refM[n], t) for n in mh_names])
    za_names, za = za_tracks(za_usd, mh_names, mh_rest, mh)
    # MetaHuman joints exported as frames: rest frame = identity rotation at the rest position, moved by the joint's
    # motion -> translation = the posed joint position (USD, m)
    rest_frames = np.tile(np.eye(4), (len(mh_names), 1, 1))
    rest_frames[:, :3, 3] = np.stack([to_usd(refM[n][:3, 3]) for n in mh_names])
    mh = np.einsum("fjab,jbc,jcd->fjad", mh, np.linalg.inv(mh_rest), rest_frames).astype(np.float32)
    if "pelvis" in mh_names:                                      # turn clips: the body's yaw over the clip (USD, deg)
        ip = mh_names.index("pelvis")
        for name, cm in clips_meta.items():
            if cm.get("turn"):
                cm["turn_deg"] = turn_degrees(mh[cm["start"]:cm["start"] + cm["frames"], ip])

    if walk_slip(mh, mh_names, clips_meta, fps, report) > float(cfg.get("max_foot_slip_cm", 1.0)):
        report["warnings"].append(f"walk: a planted foot slips {report['walk_slip_cm']} cm")

    # face shapes: offsets of the vertices that move, mesh-local at rest; sdg turns them with the head
    face_arrays = {}
    if rec.meta.get("face_shapes"):
        face_arrays = face_shapes(rec, meshes, W, rel_path, face_k, float((cfg.get("face") or {}).get("min_move_mm", 0.05)))
        report["face_shapes"] = {str(n): int(k) for n, k in zip(face_arrays["face_names"], face_arrays["face_count"])}

    # compressed motion of the visible vertices (principal components)
    starts_f = np.r_[0, np.cumsum(counts0)[:-1]]
    body_vis = np.zeros(len(W[body.GetPath()][0]), bool)
    for f_i in np.where(keep)[0]:
        body_vis[idx0[starts_f[f_i]:starts_f[f_i] + counts0[f_i]]] = True
    mesh_paths = list(local)
    vis_idx = [np.where(body_vis)[0] if mp == rel_path(body) else np.arange(local[mp].shape[1]) for mp in mesh_paths]
    Xv = np.concatenate([local[mp][:, vi] for mp, vi in zip(mesh_paths, vis_idx)], axis=1).reshape(total, -1)
    comp = compress_motion(Xv, cfg)
    rest_body = np.zeros(1)
    np.savez_compressed(
        motion_npz, format=np.array("mh_bake_motion/1"),
        clip_json=np.array(json.dumps({"fps": fps, "frames": total, "clips": clips_meta})),
        mesh_paths=np.array(mesh_paths), mesh_vertices=np.array([local[mp].shape[1] for mp in mesh_paths]),
        vis_offsets=np.cumsum([0] + [len(v) for v in vis_idx]), vis_index=np.concatenate(vis_idx).astype(np.int32),
        mean=comp["mean"], basis=comp["basis"], coef=comp["coef"],
        rigid_paths=np.array(list(rigid)), rigid_local=np.stack([rigid[k] for k in rigid], 1) if rigid else rest_body,
        hide_mesh=np.array(rel_path(body)), hide_keep=keep,
        mh_names=np.array(mh_names), mh_world=mh, za_names=np.array(za_names), za_world=za, **face_arrays)
    report.update(frames=total, fps=fps, clips=clips_meta, seconds=round(time.time() - t0, 1),
                  compression={k: v for k, v in comp.items() if k not in ("mean", "basis", "coef")},
                  motion_mb=round(motion_npz.stat().st_size / 1e6, 1))
    return report


def keep_at_openings(keep, counts, indices, points, own_skin, margin_m: float) -> int:
    """Covered faces that stay (keep is changed): within margin_m of visible skin, where Unreal has skin as well. Wide sleeves
    show the arm inside; cut at the hem, the skin ended there in a jagged edge. -> faces put back."""
    from scipy.spatial import cKDTree
    starts = np.r_[0, np.cumsum(counts)[:-1]]
    face = np.repeat(np.arange(len(counts)), counts)
    if margin_m <= 0 or keep.all() or not keep.any():
        return 0
    seen = np.unique(indices[keep[face]])
    own = np.logical_and.reduceat(own_skin[indices], starts)
    cand = np.where(~keep & own)[0]
    if not len(cand):
        return 0
    centre = np.add.reduceat(points[indices], starts)[cand] / counts[cand, None]
    back = cand[cKDTree(points[seen]).query(centre)[0] < margin_m]
    keep[back] = True
    return len(back)


def compress_motion(X: np.ndarray, cfg: dict) -> dict:
    """Principal components of the per-frame vertex positions X [F, 3V] (metres): mean + coef [F, k] @ basis [k, 3V]
    (basis float16). k is the smallest of the candidates meeting the error targets (max_mm, p9999_mm over all
    vertex-frames), else the largest."""
    F = X.shape[0]
    mean = X.mean(0)
    D = (X - mean).astype(np.float32)
    w, U = np.linalg.eigh((D.astype(np.float64) @ D.T.astype(np.float64)))
    o = np.argsort(w)[::-1]
    w, U = w[o], U[:, o]
    ks = [k for k in cfg.get("pca_k", [48, 64, 96, 128, 160]) if k <= F] or [F]
    best = None
    for k in ks:
        basis = ((U[:, :k].T @ D) / np.sqrt(np.maximum(w[:k, None], 1e-12))).astype(np.float16)
        coef = (D @ basis.astype(np.float32).T).astype(np.float32)
        err = np.linalg.norm((coef @ basis.astype(np.float32) - D).reshape(F, -1, 3), axis=2)
        stats = {"k": k, "max_mm": round(float(err.max()) * 1e3, 2),
                 "p9999_mm": round(float(np.percentile(err, 99.99)) * 1e3, 3),
                 "p99_mm": round(float(np.percentile(err, 99)) * 1e3, 3)}
        best = dict(stats, mean=mean.astype(np.float32), basis=basis, coef=coef)
        if stats["max_mm"] <= float(cfg.get("pca_max_mm", 6.0)) and \
                stats["p9999_mm"] <= float(cfg.get("pca_p9999_mm", 1.0)):
            break
    return best


def walk_slip(mh: np.ndarray, names: list, clips: dict, fps: float, report: dict) -> float:
    """Largest way (cm) the ball of a planted foot moves over the floor in a recorded walk clip: its position plus the
    root's way along the front (-Y), over each stretch in which it is on the floor. -> report["walk_slip_cm"]."""
    worst = 0.0
    for c in clips.values():
        if not c.get("walk"):
            continue
        way = np.asarray(c["travel_m"])
        for s in "lr":
            p = mh[c["start"]:c["start"] + c["frames"], names.index(f"ball_{s}"), :3, 3].astype(float).copy()
            p[:, 1] -= way[:len(p)]
            down = planted(p)
            k = 0
            while k < len(p):
                if not down[k]:
                    k += 1
                    continue
                e = k
                while e + 1 < len(p) and down[e + 1]:
                    e += 1
                worst = max(worst, 100.0 * float(np.linalg.norm(p[k:e + 1, :2] - p[k, :2], axis=1).max()))
                k = e + 1
    report["walk_slip_cm"] = round(worst, 2)
    return worst


def planted(p: np.ndarray, tol_m: float = 0.001) -> np.ndarray:
    """Frames in which a ball-of-foot track (world, metres) is on the floor: within tol_m of its lowest height."""
    return p[:, 2] < p[:, 2].min() + tol_m


def face_shapes(rec, meshes, W, rel_path, face_k: int, min_mm: float) -> dict:
    """The recorded face shapes on the human's own head meshes (skin, lashes, eyes, ...): every vertex on Unreal's face
    surface moves with its triangle. Offsets in world axes at rest (m), only vertices moving > min_mm.
    face_axes [P, 3, 3]: human axes -> mesh-local axes (row vectors).
    -> face_names [S], face_mesh [K] (index into face_paths), face_index [K], face_offsets [S, K, 3], face_count [S]."""
    start = int(np.sum([rec.nv[c] for c in rec.comps[:face_k]]))
    n = rec.nv["Face"]
    load = lambda name: np.fromfile(rec.dir / "face" / f"{name}.f32", np.float32).reshape(-1, 3).astype(float)   # noqa: E731
    names = [s for s in rec.meta["face_shapes"] if s != "neutral"]
    neutral = load("neutral")
    move = np.stack([load(s) - neutral for s in names]) * 0.01 @ UE_TO_USD.T          # [S, n, 3] m, USD axes
    tri = rec.T[rec.owner[rec.T[:, 0]] == face_k] - start
    # the lift and the axes are in W already: map the face's rest surface the same way
    lift = np.array([0.0, 0.0, float(rec.lift_m)])
    U = rec.U[start:start + n] * 0.01 @ UE_TO_USD.T + lift
    paths, mesh_i, index, offsets, axes = [], [], [], [], []
    for p in meshes:
        if "_mh_outfit_" in str(p.GetPath()) or p.GetName() == "hair":
            continue
        Pw, M = W[p.GetPath()]
        near = np.where((Pw[:, 2] > U[:, 2].min()) & (Pw[:, 2] < U[:, 2].max() + 0.01))[0]
        if not len(near):
            continue
        # a thin part (lashes, eyes) must follow its own surface, not the skin next to it: nearest vertex patch
        ti, bary, q = project_to_surface(Pw[near], U, tri)
        ok = np.linalg.norm(Pw[near] - q, axis=1) < 0.003
        d = np.einsum("snkd,nk->snd", move[:, tri[ti]], bary)
        keep = ok & (np.linalg.norm(d, axis=2).max(0) > min_mm * 1e-3)
        if keep.any():
            mesh_i.append(np.full(int(keep.sum()), len(paths)))
            paths.append(rel_path(p))
            axes.append(np.linalg.inv(M)[:3, :3])
            index.append(near[keep])
            offsets.append(d[:, keep])
    off = np.concatenate(offsets, 1).astype(np.float32)
    return {"face_names": np.array(names), "face_paths": np.array(paths), "face_axes": np.array(axes),
            "face_mesh": np.concatenate(mesh_i).astype(np.int16),
            "face_index": np.concatenate(index).astype(np.int32), "face_offsets": off,
            "face_count": (np.linalg.norm(off, axis=2) > min_mm * 1e-3).sum(1)}


def turn_degrees(pelvis: np.ndarray) -> float:
    """Yaw (deg, about USD +Z) of a joint over frames [F, 4, 4], accumulated frame to frame (a 180 deg turn is
    +180 or -180, not ambiguous)."""
    total, R0 = 0.0, pelvis[0, :3, :3]
    for f in range(1, len(pelvis)):
        R = pelvis[f, :3, :3] @ R0.T
        total += math.degrees(math.atan2(R[1, 0], R[0, 0]))
        R0 = pelvis[f, :3, :3]
    return round(total, 2)


def head_local_matrices(prim, rel_head, to_usd, M) -> np.ndarray:
    """A rigid mesh (hair cards) moved with the head joint: its local transform per frame (row-vector, as
    xformOp:transform) [F, 4, 4] float32, for sdg to set instead of per-vertex points."""
    from pxr import Usd, UsdGeom
    A = np.eye(4)                                          # USD world -> Unreal cm
    A[:3, :3] = UE_TO_USD / 0.01
    A[:3, 3] = -(UE_TO_USD @ to_usd(np.zeros(3))) / 0.01
    Ainv = np.linalg.inv(A)
    parent_w = np.array(UsdGeom.Xformable(prim.GetParent()).ComputeLocalToWorldTransform(Usd.TimeCode.Default()))
    local0 = M @ np.linalg.inv(parent_w)                    # row-vector: world = local * parent
    out = np.empty((rel_head.shape[0], 4, 4), np.float32)
    for f in range(rel_head.shape[0]):
        Hw = Ainv @ rel_head[f] @ A                         # column-vector world motion of the head (USD)
        out[f] = local0 @ parent_w @ Hw.T @ np.linalg.inv(parent_w)
    return out


def za_tracks(za_usd: Path, mh_names: list, mh_rest: np.ndarray, mh: np.ndarray):
    """Z-Anatomy joint world matrices per frame (column-vector, stage space) from the recorded MetaHuman joints:
    each bone moves rigidly with its MetaHuman joint (ZA_RULES); vertebrae, ribs and sternum blend the two spine-chain
    joints around their rest height; unlisted bones move with their parent's driver."""
    from pxr import Usd, UsdGeom, UsdSkel
    st = Usd.Stage.Open(str(za_usd))
    skel_prim = next(p for p in st.Traverse() if p.IsA(UsdSkel.Skeleton))
    skel = UsdSkel.Skeleton(skel_prim)
    paths = [str(j) for j in skel.GetJointsAttr().Get()]
    names = [p.split("/")[-1] for p in paths]
    root_w = np.array(UsdGeom.Xformable(skel_prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default()))
    bind = [np.array(m) @ root_w for m in skel.GetBindTransformsAttr().Get()]        # row-vector, stage space
    rest = np.stack([b.T for b in bind])                                             # column-vector
    idx = {n: i for i, n in enumerate(mh_names)}
    delta = np.einsum("fjab,jbc->fjac", mh.astype(np.float64), np.linalg.inv(mh_rest))   # posed * rest^-1
    chain = [n for n in SPINE_CHAIN if n in idx]
    chain_z = np.array([mh_rest[idx[n]][2, 3] for n in chain])
    parent = {p: p.rsplit("/", 1)[0] if "/" in p else None for p in paths}
    by_path = dict(zip(paths, range(len(paths))))
    out = np.empty((mh.shape[0], len(names), 4, 4), np.float32)
    for i, (p, n) in enumerate(zip(paths, names)):
        q, drv = p, za_driver(n)
        while drv is None and parent.get(q):
            q = parent[q]
            drv = za_driver(q.split("/")[-1])
        if drv == "SPINE":
            z = rest[i][2, 3]
            k = int(np.clip(np.searchsorted(chain_z, z) - 1, 0, len(chain) - 2))
            w = float(np.clip((z - chain_z[k]) / max(chain_z[k + 1] - chain_z[k], 1e-6), 0.0, 1.0))
            D = (1 - w) * delta[:, idx[chain[k]]] + w * delta[:, idx[chain[k + 1]]]
        elif drv in idx:
            D = delta[:, idx[drv]]
        else:
            D = delta[:, idx["pelvis"]]
        out[:, i] = D @ rest[i]
    return names, out


# ----------------------------------------------------------------------------------------------------------- run
def solve_arm_pose(name: str, skel: dict, poses: dict, timing: dict, psolve: dict, surface_mesh, sk_dir: Path, raw_dir: Path,
                   face, report: dict) -> dict:
    """Tracks of one arm pose. face: (rest vertices of the face, rest transform of the head joint) for poses.head_contact;
    sk_dir holds stand_body.f32. Solved wrist positions / finger angles go to `report`."""
    from .pose_solve import pose_tracks, solve_pose
    pose = poses["arm_poses"][name]
    contact = (psolve.get("head_contact") or {}).get(name)
    if contact and face is not None:
        from . import head_contact as hc
        head_z = float(skel["world_t0"]["head"][2])
        scale = head_z / float(psolve.get("ref_head_cm", 162.0)) if psolve.get("scale_to_body", True) else 1.0
        body = np.fromfile(sk_dir / "stand_body.f32", np.float32).reshape(-1, 3)
        surf = hc.head_surface(skel, face[0], face[1], hc.hair_points(raw_dir, face[0]), contact)
        bare = {k: v for k, v in pose.items() if k not in ("via", "via_right", "right")}
        solved = hc.solve(skel, bare, body, surf, contact, lambda q: solve_pose(skel, q, 1.0))
        via = solve_pose(skel, dict(bare, left=pose["via"]), scale) if pose.get("via") else {}
        report[name] = solved["report"]
        return hc.contact_tracks(skel, bare, via, solved, timing, contact, lambda sk, q: solve_pose(sk, q, 1.0))
    hip = (psolve.get("hip_contact") or {}).get(name)
    if hip and surface_mesh is not None and (sk_dir / "stand_body.f32").exists():
        from . import head_contact as hc
        from . import hip_contact as hip_c
        body = np.fromfile(sk_dir / "stand_body.f32", np.float32).reshape(-1, 3)
        outfit = np.concatenate([np.fromfile(f, np.float32).reshape(-1, 3) for f in
                                 sorted((raw_dir / "bake" / "ref_mesh").glob("*.f32")) if f.stem not in ("Face", "Body")]
                                or [surface_mesh])
        trunk = hip_c.Trunk(outfit, skel["world_t0"]["pelvis"][:3], float(hip.get("thickness_cm", 0.8)))
        bare = {k: v for k, v in pose.items() if k not in ("via", "via_right", "right")}
        solved = hip_c.solve(skel, bare, body, trunk, hip, lambda q: solve_pose(skel, q, 1.0))
        report[name] = solved["report"]
        return hc.contact_tracks(skel, bare, solved["via"], solved, timing, hip, lambda sk, q: solve_pose(sk, q, 1.0))
    sc = (psolve.get("surface") or {}).get(name)
    surface = dict(sc, points=surface_mesh) if sc and surface_mesh is not None else None
    spec = pose_tracks(skel, pose, timing, psolve, surface)
    if surface:
        report[name] = surface.get("wrist_cm")
    return spec


def rerecord_poses(hid: str, raw_dir: Path, cfg: dict, ucfg: dict, names: list) -> dict:
    """Solve and record only some arm poses of a human whose full recording is in raw_dir/bake, and put them in its place
    there (same character, same rest capture: the vertex order is checked). -> {"seconds", "solve"}."""
    from .head_contact import finger_joints
    from .pose_solve import IK_JOINTS, TRACK_JOINTS
    from .unreal_runner import run_ue_script
    if not recording_complete(raw_dir):
        raise RuntimeError(f"{hid}: no complete recording in {raw_dir / 'bake'} (run the whole bake)")
    t0 = time.time()
    bdir, pdir = raw_dir / "bake", raw_dir / "bake" / "poses"
    pdir.mkdir(exist_ok=True)
    poses, plan = load_poses(cfg), json.loads((bdir / "plan.json").read_text())
    unknown = [n for n in names if n not in {c["name"] for c in plan if c.get("phases_s")}]
    if unknown:
        raise RuntimeError(f"{hid}: no recorded arm pose {unknown}")
    stand = f"{ucfg.get('package', '/Game/MHChars')}/Bake/{hid}/AS_stand"
    common = {"name": hid, "package": ucfg.get("package", "/Game/MHChars"), "out": str(pdir), "fps": float(cfg.get("fps", 15)),
              "wait_ticks": int(cfg.get("wait_ticks", 2)), "ref_wait": int(cfg.get("ref_wait", 30)), "joints": MH_JOINTS}
    hands = finger_joints("l") + finger_joints("r")
    run_ue_script("bake_clips.py", dict(common, stage="skeleton", idle=stand, ik_joints=list(dict.fromkeys(IK_JOINTS + hands)),
                                        local_tracks=TRACK_JOINTS + SPINE_CHAIN + hands),
                  pdir / "spec_skeleton.json", pdir / "skeleton_meta.json", pdir / "ue_skeleton.log", ucfg,
                  timeout_s=float(cfg.get("timeout_s", 1800)))
    skel = json.loads((pdir / "skeleton.json").read_text())
    timing = dict(poses.get("timing") or {}, hold_s=float(cfg.get("pose_hold_s", 4.0)))
    surface_mesh = np.concatenate([np.fromfile(f, np.float32).reshape(-1, 3) for f in sorted((bdir / "ref_mesh").glob("*.f32"))
                                   if f.stem != "Face"])
    face = (np.fromfile(bdir / "ref" / "Face_ref.f32", np.float32).reshape(-1, 3),
            json.loads((bdir / "ref" / "joints.json").read_text())["head"])
    author, clips, solve = {}, [], {}
    for name in names:
        spec = solve_arm_pose(name, skel, poses, timing, cfg.get("pose_solve") or {}, surface_mesh, pdir, raw_dir, face, solve)
        author[name] = {"base": stand, "tracks": spec["tracks"], "dest": f"{common['package']}/Bake/{hid}/AS_{name}",
                        "anim_fps": skel.get("anim_fps", 30.0)}
        c = next(c for c in plan if c["name"] == name)
        c.update(phases_s=spec["phases_s"], end_s=spec["phases_s"]["down"][1])
        clips.append({k: v for k, v in c.items() if k != "phases_s"})
    (pdir / "pose_surface.json").write_text(json.dumps(solve, indent=1))
    run_ue_script("bake_clips.py", dict(common, stage="bake", author=author, clips=clips), pdir / "spec_bake.json",
                  pdir / "meta.json", pdir / "ue_bake.log", ucfg, timeout_s=float(cfg.get("timeout_s", 1800)))
    new, meta = json.loads((pdir / "meta.json").read_text()), json.loads((bdir / "meta.json").read_text())
    if new["vertices"] != meta["vertices"]:
        raise RuntimeError(f"{hid}: the character changed since the recording ({new['vertices']} / {meta['vertices']} vertices)")
    for comp in meta["components"]:
        a, b = (json.loads((d / "ref" / f"{comp}_tris.json").read_text()) for d in (pdir, bdir))
        if a != b:
            raise RuntimeError(f"{hid}: {comp} has another vertex order than the recording: run the whole bake")
    for name in names:
        shutil.rmtree(bdir / name)
        shutil.move(str(pdir / name), str(bdir / name))
        meta["clips"][name] = new["clips"][name]
    (bdir / "meta.json").write_text(json.dumps(meta, indent=1))
    (bdir / "plan.json").write_text(json.dumps(plan, indent=1))
    return {"seconds": round(time.time() - t0, 1), "solve": solve}


def record_bake(hid: str, raw_dir: Path, cfg: dict, ucfg: dict) -> dict:
    """The Unreal part of the bake (needs only the saved Unreal build): skeleton stage -> pose solve -> bake stage.
    Writes raw_dir/bake (recording, plan.json). -> {timings}."""
    from .pose_solve import (IK_JOINTS, TRACK_JOINTS, gesture_tracks, pose_tracks, stand_tracks, turn_tracks,
                             walk_clips)
    from .head_contact import finger_joints
    from .unreal_runner import run_ue_script

    bdir = raw_dir / "bake"
    bdir.mkdir(parents=True, exist_ok=True)
    poses = load_poses(cfg)
    plan = clip_plan(cfg, poses)
    common = {"name": hid, "package": ucfg.get("package", "/Game/MHChars"), "out": str(bdir),
              "fps": float(cfg.get("fps", 15)), "wait_ticks": int(cfg.get("wait_ticks", 2)),
              "ref_wait": int(cfg.get("ref_wait", 30)), "joints": MH_JOINTS}
    timings = {}
    stand = cfg.get("stand") or {}
    stand_on = bool(stand.get("enabled", True))
    stand_dest = f"{common['package']}/Bake/{hid}/AS_stand"
    walk = cfg.get("walk") or {}
    walk_on = bool(walk.get("enabled", False))
    if not stand_on and any(c.get("turn") or c.get("walk") or c.get("gesture") for c in plan):
        raise RuntimeError("turn, walk and gesture clips need the stand (bake.yaml stand.enabled)")
    author = {}
    contact = any((cfg.get("pose_solve") or {}).get(k) for k in ("head_contact", "hip_contact"))
    hand_joints = finger_joints("l") + finger_joints("r") if contact else []
    sk = dict(common, stage="skeleton", idle=cfg["idle_anim"], ik_joints=list(dict.fromkeys(IK_JOINTS + hand_joints)),
              local_tracks=TRACK_JOINTS + (SPINE_CHAIN + hand_joints if hand_joints else []))
    surface_mesh = None
    if stand_on:
        # 1a. rest pose + the idle's torso rotations (+ rest surfaces) -> the stand clip
        t = time.time()
        ref_joints = list(dict.fromkeys(["root", "pelvis"] + list(stand.get("detwist", [])) +
                                        list(stand.get("ref_joints", []))))
        run_ue_script("bake_clips.py", dict(common, stage="skeleton", ref_pass=True, idle=cfg["idle_anim"],
                                            ref_joints=ref_joints, ref_meshes=True,
                                            local_tracks=["pelvis"] + list(stand.get("detwist", [])),
                                            meta_file="skeleton_ref_meta.json",
                                            **({"walk_src": {"anim": walk["source_anim"], "joints": WALK_JOINTS}}
                                               if walk_on else {})),
                      bdir / "spec_skeleton_ref.json", bdir / "skeleton_ref_meta.json", bdir / "ue_skeleton_ref.log",
                      ucfg, timeout_s=float(cfg.get("timeout_s", 1800)))
        timings["unreal_rest"] = round(time.time() - t, 1)
        ref = json.loads((bdir / "skeleton_ref.json").read_text())
        st = stand_tracks(ref, stand)
        author["stand"] = {"base": cfg["idle_anim"], "dest": stand_dest, "tracks": st["tracks"],
                           "positions": st["positions"], "anim_fps": ref.get("anim_fps", 30.0)}
        surface_mesh = np.concatenate([np.fromfile(bdir / "ref_mesh" / f"{c}.f32", np.float32).reshape(-1, 3)
                                       for c in ref.get("meshes", {})])
        sk.update(author={"stand": author["stand"]}, idle_author="stand", idle_dest=stand_dest,
                  stand_fix={"pelvis_rel": st["positions"]["pelvis"]})      # Unreal rescales the pelvis: corrected
    # 1b. skeleton for the arm IK (on the stand, or the idle)
    t = time.time()
    run_ue_script("bake_clips.py", sk, bdir / "spec_skeleton.json", bdir / "skeleton_meta.json",
                  bdir / "ue_skeleton.log", ucfg, timeout_s=float(cfg.get("timeout_s", 1800)))
    timings["unreal_skeleton"] = round(time.time() - t, 1)
    skel = json.loads((bdir / "skeleton.json").read_text())
    if stand_on and skel.get("stand_positions"):                  # the pelvis translation as corrected in pass B
        author["stand"]["positions"] = skel["stand_positions"]
    base = stand_dest if stand_on else cfg["idle_anim"]
    for c in plan:                                                # the idle clip plays the stand
        if stand_on and c["name"] == "idle":
            c["anim"] = stand_dest
    # 2. pose clips solved on this body
    timing = dict(poses.get("timing") or {}, hold_s=float(cfg.get("pose_hold_s", 4.0)))
    psolve = cfg.get("pose_solve") or {}
    surfaces = {}
    body_clips = {}
    if stand_on:
        offset = np.array(st["positions"]["pelvis"], float) - np.array(author["stand"]["positions"]["pelvis"], float)
        on_stand = {"tracks": st["tracks"]}
        if walk_on:
            arms0 = {j: skel["idle_local"][j][0] for j in TRACK_JOINTS}
            body_clips = walk_clips(ref, on_stand, arms0, json.loads((bdir / "walk_src.json").read_text()), walk, offset)
    for c in plan:
        if c.get("turn") or c.get("walk") or c.get("gesture"):    # authored on the stand: stepping turns, walk, gestures
            if c.get("turn"):
                spec = turn_tracks(ref, on_stand, c["turn"]["deg"], c["turn"]["direction"], cfg.get("turns") or {}, offset)
            elif c.get("walk"):
                spec = body_clips[c["name"]]
                step = 1.0 / float(c["fps"])                      # the root's way at the recorded frames (m)
                keys = np.arange(len(spec["travel_cm"])) / float(skel.get("anim_fps", 30.0))
                n = int(round(spec["duration_s"] / step)) + 1
                c["meta"].update(step_m=round(spec["step_cm"] / 100.0, 5),
                                 travel_m=[round(float(v) / 100.0, 5) for v in
                                           np.interp(np.arange(n) * step, keys, spec["travel_cm"])])
            else:
                spec = gesture_tracks(ref, on_stand, c["name"], cfg["gestures"], offset)
            c["end_s"] = spec["duration_s"]
            author[c["name"]] = {"base": base, "tracks": spec["tracks"], "positions": spec["positions"],
                                 "dest": f"{common['package']}/Bake/{hid}/AS_{c['name']}",
                                 "anim_fps": skel.get("anim_fps", 30.0), **({"hold": FINGERS} if c.get("walk") else {})}
        elif c.get("author"):
            face = None
            if stand_on and (bdir / "ref_mesh" / "Face.f32").exists():
                face = (np.fromfile(bdir / "ref_mesh" / "Face.f32", np.float32).reshape(-1, 3), ref["ref_world"]["head"])
            spec = solve_arm_pose(c["name"], skel, poses, timing, psolve, surface_mesh, bdir, raw_dir, face, surfaces)
            c["phases_s"] = spec["phases_s"]
            author[c["name"]] = {"base": base, "tracks": spec["tracks"],
                                 "dest": f"{common['package']}/Bake/{hid}/AS_{c['name']}",
                                 "anim_fps": skel.get("anim_fps", 30.0)}
    if surfaces:                                                  # body-aware wrist targets (library frame, cm)
        (bdir / "pose_surface.json").write_text(json.dumps(surfaces, indent=1))
    # 3. record every clip
    t = time.time()
    face = cfg.get("face") or {}
    face_spec = {"face": {"base": face["base_anim"],
                          "shapes": {n: {f"CTRL_expressions_{c}{s}": v for c, v in sh.items() for s in "LR"}
                                     for n, sh in face["shapes"].items()}}} if face.get("enabled", False) else {}
    run_ue_script("bake_clips.py", dict(common, stage="bake", author=author, **face_spec,
                                        clips=[{k: v for k, v in c.items() if k != "phases_s"} for c in plan]),
                  bdir / "spec_bake.json", bdir / "meta.json", bdir / "ue_bake.log", ucfg,
                  timeout_s=float(cfg.get("timeout_s", 1800)))
    timings["unreal_bake"] = round(time.time() - t, 1)
    (bdir / "plan.json").write_text(json.dumps(plan, indent=1))
    (bdir / "timings.json").write_text(json.dumps(timings))
    return {"timings": timings}


def recording_complete(raw_dir: Path) -> bool:
    bdir = raw_dir / "bake"
    return (bdir / "plan.json").exists() and (bdir / "meta.json").exists() and \
        bool(json.loads((bdir / "meta.json").read_text()).get("done"))


def run_bake(hid: str, raw_dir: Path, human_dir: Path, meta: dict, cfg: dict, ucfg: dict, reuse: bool = False) -> dict:
    """Bake one human: Unreal recording (record_bake; skipped when `reuse` and a complete recording exists in
    raw_dir/bake) -> convert onto raw_dir/bake/<id>_bake_source.usd (the composed USD saved before the garment relax,
    orchestrator) -> humans/<id>/<id>_motion.npz. -> meta["bake"] section."""
    t0 = time.time()
    bdir = raw_dir / "bake"
    source = bdir / f"{hid}_bake_source.usd"
    if not source.exists():
        raise RuntimeError(f"{source} missing (written after compose)")
    timings = {}
    if not (reuse and recording_complete(raw_dir)):
        timings.update(record_bake(hid, raw_dir, cfg, ucfg)["timings"])
    elif (bdir / "timings.json").exists():
        timings.update(json.loads((bdir / "timings.json").read_text()))
    plan = json.loads((bdir / "plan.json").read_text())
    rec = Recording(bdir)
    lift = float((meta.get("body") or {}).get("footwear_lift_cm") or 0.0) / 100.0
    out_npz = human_dir / f"{hid}_motion.npz"
    cloth = None
    if (cfg.get("cloth") or {}).get("enabled"):
        from . import cloth_sim
        cloth = cloth_sim.simulate(rec, source, lift, plan, cfg["cloth"])
        timings["cloth"] = cloth["seconds"]
    t = time.time()
    report = convert(rec, source, out_npz, human_dir / f"{hid}.usd", lift, plan, cfg)
    timings["convert"] = round(time.time() - t, 1)
    walk = {c["meta"]["size"]: c["meta"]["step_m"] for c in plan if (c.get("meta") or {}).get("walk") == "loop"}
    (bdir / "bake_report.json").write_text(json.dumps(report, indent=1, default=str))
    return {"motion": out_npz.name, "fps": report["fps"], "frames": report["frames"],
            "clips": {n: {k: v for k, v in c.items() if k != "travel_m"} for n, c in report["clips"].items()},
            "walk_step_m": walk or None, "walk_slip_cm": report.get("walk_slip_cm"), "warnings": report["warnings"],
            "cloth": {"simulated": report["cloth_simulated"], "repaired_points": report["repaired_points"],
                      **({"clips": cloth["clips"]} if cloth else {})},
            "face_shapes": report.get("face_shapes"),
            "fit_residual_mm": report["fit_residual_mm"], "hidden_body": report["hidden_body"],
            "compression": report["compression"], "motion_mb": report["motion_mb"], "timings": timings,
            "seconds": round(time.time() - t0, 1), "mapping": {k: {kk: v.get(kk) for kk in ("within_tol", "median_mm")}
                                                              for k, v in report["meshes"].items()}}
