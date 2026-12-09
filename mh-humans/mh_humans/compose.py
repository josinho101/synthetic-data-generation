"""Compose one Isaac-ready human USD from a MetaHuman Unreal export (pure Python: usd-core, numpy, PIL).

Input  <raw>/  (written by ue/make_character.py)
  make_report.json                                wardrobe, meshes, material slots -> textures / parameters
  geometry/<name>_Body.usda, <name>_Head.usda    skeletal meshes (cm, Z up, -Y forward), body skeleton 342 joints
  assembly/<outfit>.usda                          outfit(s) skinned to the body skeleton, one section per material slot
  assembly/<groom>_CardsMesh_Group0_LOD0.usda     hair / eyebrow cards (static, already placed on the head)
  dcc/<name>/Maps/*.png                           skin, eye, teeth, eyelash textures
  textures/*.png                                  outfit and groom textures
Output <human_dir>/<id>.usd + textures/          (mpfb-humans layout; metadata is written by the orchestrator)

USD layout (as mpfb-humans): /<id> Xform -> <id>_rig SkelRoot (+ footwear lift) -> <id>_rig Skeleton and
<id>_<part>/<mesh>; metres, Z up, the subject faces -Y. Parts:
  <id>/base            body + head skin as ONE mesh (sdg: skin landmarks and hide-under-clothes use "base"), two
                       material subsets body_skin / head_skin
  <id>_eye_L / _eye_R  eyeballs (subject's left = +X), <id>_teeth, _eyelashes, _cartilage
  <id>_mh_outfit_<p>   one mesh per outfit material slot
  <id>_hair (+ _g1 ...)  hair cards, one mesh per card group. Grooms in materials.skin_only_grooms (eyebrows,
                       beard, mustache) get no cards; they, card-less hair (buzz cuts) and the scalp density of every
                       groom are painted into the head skin colour from their `_baked` texture
Materials: every material has a UsdPreviewSurface (`outputs:surface`, Blender / generic USD) and, unless disabled
(metahuman.yaml materials.mdl), an OmniSurface MDL shader (`outputs:mdl:surface`, used by Isaac RTX): skin with
subsurface scattering and per-pixel specular / roughness from the MetaHuman SRMF maps, hair cards with depth / strand
shading, soft coverage and anisotropic sheen, glossy coated eyes.
The head mesh is moved onto the body skeleton: each facial joint's weights go to its nearest body-skeleton ancestor
(head / neck_02 / neck_01). Hair and eyebrow cards are bound rigidly to `head`.
"""

import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.spatial import cKDTree
from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, UsdSkel, Vt

CM = 0.01
GROOM_PARTS = ("hair", "eyebrows", "beard", "mustache", "peachfuzz")
MAT_DEFAULTS = {
    "mdl": True,
    "texture_max_px": 4096,          # skin / outfit textures (MetaHuman skin sources: 2048 / 4096 / 8192)
    "groom_max_px": 2048,
    "outfit_max_px": 2048,           # garment textures (4K garment maps add ~100 MB per human for little gain)            # baked hair card colour / opacity atlases
    "skin": {"subsurface_weight": 0.6, "subsurface_scale": 0.003,   # metres (stage metersPerUnit = 1)
             "scattering_color": [3.67, 1.37, 0.68], "specular_ior": 1.4, "roughness_scale": 1.0,
             "coat_weight": 0.1},
    "hair": {"depth_shading": 0.45, "strand_jitter": 0.3, "opacity_threshold": 0.12, "roughness": 0.65,
             "anisotropy": 0.6, "ior": 1.55},
    # card cut-out per groom (coverage below it is transparent): brows / facial hair need a higher one or the
    # whole card reads as one solid patch
    "opacity_threshold": {"hair": 0.12, "eyebrows": 0.4, "beard": 0.25, "mustache": 0.25, "peachfuzz": 0.3},
    # groom slots drawn ONLY as the painted head-skin layer (no cards): MetaHuman eyebrow cards are many stacked
    # layers that render as one solid dark patch outside Unreal
    "skin_only_grooms": ["eyebrows"],
    "baked_gain": {"eyebrows": 3.0},    # coverage multiplier of the painted layer (eyebrow strands are faint)
    "baked": {"hair": 0.9, "eyebrows": 1.0, "beard": 0.85, "mustache": 0.85, "peachfuzz": 0.0},
    "eyes": {"roughness": 0.15, "coat_weight": 1.0},
    # groom cards are exported in Unreal's default placement (Unreal re-binds them to the face at runtime): card
    # vertices closer to the head skin than `margin_cm` (or under it) are pushed out along the skin normal
    "card_skin_margin_cm": {"hair": 0.05, "eyebrows": 0.04, "beard": 0.05, "mustache": 0.05, "peachfuzz": 0.02},
}


def _deep(d: dict, over: dict) -> dict:
    out = dict(d)
    for k, v in (over or {}).items():
        out[k] = _deep(d[k], v) if isinstance(v, dict) and isinstance(d.get(k), dict) else v
    return out


def _to_srgb8(lin):
    lin = np.clip(lin, 0, 1)
    srgb = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * np.power(lin, 1 / 2.4) - 0.055)
    return (srgb * 255 + 0.5).astype(np.uint8)


def _to_linear(u8):
    x = np.asarray(u8, dtype=np.float32) / 255.0
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)
HEAD_SECTIONS = ["head", "teeth", "saliva", "eyeLeft", "eyeRight", "eyeshell", "eyelashes", "eyeEdge", "cartilage"]
SKIP_SECTIONS = {"saliva", "eyeshell", "eyeEdge"}          # transparent overlays, no use in RGB capture
MAX_INFLUENCES = 4                                          # project skin-weight limit (mpfb skeleton.yaml)


# ----------------------------------------------------------------------------------------------- mesh reading
def mesh_prim(stage):
    return next(p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh))


def skel_prim(stage):
    return next(p for p in stage.Traverse() if p.IsA(UsdSkel.Skeleton))


def leaf(path: str) -> str:
    return path.split("/")[-1]


def read_mesh(path: Path) -> dict:
    stage = Usd.Stage.Open(str(path))
    prim = mesh_prim(stage)
    m = UsdGeom.Mesh(prim)
    d = {"points": np.array(m.GetPointsAttr().Get(), dtype=np.float64),
         "counts": np.array(m.GetFaceVertexCountsAttr().Get(), dtype=np.int32),
         "indices": np.array(m.GetFaceVertexIndicesAttr().Get(), dtype=np.int32),
         "normals": m.GetNormalsAttr().Get(), "normals_interp": m.GetNormalsInterpolation()}
    st = UsdGeom.PrimvarsAPI(prim).GetPrimvar("st")
    d["st"], d["st_interp"] = np.array(st.Get(), dtype=np.float32), st.GetInterpolation()
    b = UsdSkel.BindingAPI(prim)
    ji = b.GetJointIndicesPrimvar()
    if ji and ji.HasValue():
        n = ji.GetElementSize()
        d["ji"] = np.array(ji.Get(), dtype=np.int32).reshape(-1, n)
        d["jw"] = np.array(b.GetJointWeightsPrimvar().Get(), dtype=np.float32).reshape(-1, n)
        d["joints"] = [str(j) for j in UsdSkel.Skeleton(skel_prim(stage)).GetJointsAttr().Get()]
    d["subsets"] = {c.GetName(): np.array(c.GetAttribute("indices").Get(), dtype=np.int32)
                    for c in prim.GetChildren() if c.GetTypeName() == "GeomSubset"}
    return d


def remap_weights(d: dict, body_joints: list, max_inf: int = MAX_INFLUENCES):
    """Joint indices of mesh `d` (own skeleton) -> body skeleton indices; joints missing from the body skeleton (the
    facial rig) fold into their nearest ancestor that exists there (names case-insensitive: outfit root is 'Root').
    Duplicates merged, the strongest `max_inf` kept and renormalised."""
    nb = len(body_joints)
    body_idx = {leaf(j).lower(): i for i, j in enumerate(body_joints)}
    lut = np.zeros(len(d["joints"]), dtype=np.int64)
    for i, path in enumerate(d["joints"]):
        parts = path.split("/")
        while parts and parts[-1].lower() not in body_idx:
            parts.pop()
        if not parts:
            raise ValueError(f"joint {path} has no ancestor in the body skeleton")
        lut[i] = body_idx[parts[-1].lower()]
    ji, jw = lut[d["ji"]], d["jw"].astype(np.float64)
    nv, n = ji.shape
    key = np.repeat(np.arange(nv, dtype=np.int64), n) * nb + ji.reshape(-1)
    uniq, inv = np.unique(key, return_inverse=True)
    w = np.bincount(inv, weights=jw.reshape(-1))
    uv, uj = uniq // nb, uniq % nb
    keep = w > 0
    uv, uj, w = uv[keep], uj[keep], w[keep]
    o = np.lexsort((-w, uv))
    uv, uj, w = uv[o], uj[o], w[o]
    rank = np.arange(len(uv)) - np.searchsorted(uv, uv, side="left")
    sel = rank < max_inf
    out_i = np.zeros((nv, max_inf), dtype=np.int32)
    out_w = np.zeros((nv, max_inf), dtype=np.float32)
    out_i[uv[sel], rank[sel]] = uj[sel]
    out_w[uv[sel], rank[sel]] = w[sel]
    s = out_w.sum(1, keepdims=True)
    s[s == 0] = 1.0
    return out_i, out_w / s


def _adjacency(d: dict):
    """Vertex adjacency (scipy CSR, symmetric, row-normalised) from the polygon edges of mesh d."""
    from scipy.sparse import coo_matrix
    starts = np.concatenate([[0], np.cumsum(d["counts"])[:-1]])
    nxt = np.arange(len(d["indices"])) + 1
    ends = starts + d["counts"]
    nxt[ends - 1] = starts                                # polygon edges wrap around
    a, b = d["indices"], d["indices"][nxt]
    n = len(d["points"])
    m = coo_matrix((np.ones(2 * len(a)), (np.r_[a, b], np.r_[b, a])), shape=(n, n)).tocsr()
    m.data[:] = 1.0
    deg = np.asarray(m.sum(1)).ravel()
    deg[deg == 0] = 1.0
    return m.multiply(1.0 / deg[:, None]).tocsr()


def smooth_limb_blend(d: dict, joints: list, bind_pos_cm: np.ndarray, cfg: dict) -> dict:
    """Widen the skin blend between the torso and each upper arm (MetaHuman shoulders rely on RigLogic-driven
    corrective joints that nothing drives outside Unreal; plain linear blend skinning then folds the shoulder when
    the arm is raised). Per side: a = the vertex's weight on the upper-arm subtree; `a` is diffused over the mesh
    (`iterations` x neighbour averaging, factor `lambda`) inside `radius_cm` of the shoulder joint with a smooth
    falloff, and the arm / torso weights are rescaled to the new share. Weights stay <= 4 per vertex."""
    if not cfg or not cfg.get("enabled", True) or "ji" not in d:
        return d
    names = [leaf(j) for j in joints]
    idx = {n: i for i, n in enumerate(names)}
    adj = None
    ji, jw = d["ji"].copy(), d["jw"].astype(np.float64).copy()
    pts = d["points"]
    for s in ("l", "r"):
        up, clav = idx.get(f"upperarm_{s}"), idx.get(f"clavicle_{s}")
        if up is None or clav is None:
            continue
        arm_set = np.array([f"/upperarm_{s}/" in j + "/" for j in joints])
        dist = np.linalg.norm(pts - bind_pos_cm[up], axis=1)
        R = float(cfg.get("radius_cm", 14.0))
        region = dist < R
        if not region.any():
            continue
        if adj is None:
            adj = _adjacency(d)
        is_arm = arm_set[ji]
        a = (jw * is_arm).sum(1)
        a_s = a.copy()
        lam = float(cfg.get("lambda", 0.5))
        for _ in range(int(cfg.get("iterations", 40))):
            a_s = np.where(region, (1 - lam) * a_s + lam * (adj @ a_s), a)
        t = np.clip(1.0 - dist / R, 0.0, 1.0)
        f = t * t * (3 - 2 * t)                          # smoothstep falloff to 0 at the region border
        a_new = np.clip(a + f * (a_s - a), 0.0, 1.0)
        change = region & (np.abs(a_new - a) > 1e-4)
        for v in np.nonzero(change)[0]:
            w, j, arm = jw[v], ji[v], is_arm[v]
            wa, wt = (w * arm).sum(), (w * ~arm).sum()
            target_a = a_new[v]
            nw = np.where(arm, w * (target_a / wa) if wa > 1e-9 else 0.0,
                          w * ((1 - target_a) / wt) if wt > 1e-9 else 0.0)
            for need, joint in ((wa <= 1e-9 and target_a > 0, up), (wt <= 1e-9 and target_a < 1, clav)):
                if need:                                 # the side had no joint: put its share on up / clavicle
                    k = int(np.argmin(nw))
                    nw[k] = target_a if joint == up else 1 - target_a
                    j[k] = joint
            nw = nw / max(nw.sum(), 1e-9)
            jw[v], ji[v] = nw, j
    out = dict(d)
    out["ji"], out["jw"] = ji, jw.astype(np.float32)
    return out


def submesh(d: dict, faces: np.ndarray) -> dict:
    """Faces `faces` of mesh d as a compact mesh (vertex-interpolated data re-indexed)."""
    starts = np.concatenate([[0], np.cumsum(d["counts"])[:-1]])
    fv = np.concatenate([np.arange(starts[f], starts[f] + d["counts"][f]) for f in faces])
    used, new = np.unique(d["indices"][fv], return_inverse=True)
    out = {"points": d["points"][used], "counts": d["counts"][faces], "indices": new.astype(np.int32)}
    for key, interp in (("st", d.get("st_interp")), ("normals", d.get("normals_interp"))):
        val = d.get(key)
        if val is None:
            continue
        val = np.asarray(val)
        out[key] = val[used] if interp == "vertex" else val[fv] if interp == "faceVarying" else val
        out[key + "_interp"] = interp
    for key in ("ji", "jw"):
        if key in d:
            out[key] = d[key][used]
    return out


def concat(meshes: list) -> tuple:
    """Several vertex-interpolated meshes -> one mesh dict + face ranges [(start, end)] per input mesh."""
    out = {k: [] for k in ("points", "counts", "indices", "st", "normals", "ji", "jw")}
    ranges, voff, foff = [], 0, 0
    for d in meshes:
        if d.get("st_interp", "vertex") != "vertex" or d.get("normals_interp", "vertex") != "vertex":
            raise ValueError("concat needs vertex-interpolated st / normals")
        out["points"].append(d["points"])
        out["counts"].append(d["counts"])
        out["indices"].append(d["indices"] + voff)
        out["st"].append(np.asarray(d["st"]))
        out["normals"].append(np.asarray(d["normals"], dtype=np.float32))
        out["ji"].append(d["ji"])
        out["jw"].append(d["jw"])
        ranges.append((foff, foff + len(d["counts"])))
        voff += len(d["points"])
        foff += len(d["counts"])
    res = {k: np.concatenate(v) for k, v in out.items()}
    res["st_interp"] = res["normals_interp"] = "vertex"
    return res, ranges


def scaled(m: Gf.Matrix4d, s: float) -> Gf.Matrix4d:
    m = Gf.Matrix4d(m)
    m.SetTranslateOnly(m.ExtractTranslation() * s)
    return m


# ----------------------------------------------------------------------------------------------- USD writer
def flatten_broad(y: np.ndarray, mask: np.ndarray, sigma_px: float, strength: float) -> np.ndarray:
    """Divide out the broad (low-frequency) shading of a baked grey map `y` inside the UV islands `mask`: y / blur(y)
    ^ strength, rescaled to the island mean. Unreal bakes AO / shading for its own cloth fit (e.g. a dark band over
    the lumbar hollow); Isaac shades the actual geometry, so only fine detail (seams, small wrinkles) is kept.
    Masked (normalised) Gaussian blur, so the island borders do not darken."""
    if strength <= 0 or sigma_px <= 0 or not mask.any():
        return y
    from scipy.ndimage import gaussian_filter
    m = mask.astype(np.float32)
    blur = gaussian_filter(y * m, sigma_px) / np.maximum(gaussian_filter(m, sigma_px), 1e-4)
    mean = float(y[mask].mean())
    flat = y * (mean / np.maximum(blur, 1e-4)) ** float(strength)
    return np.where(mask, flat, y).astype(np.float32)


class Composer:
    def __init__(self, hid: str, out_dir: Path, mat_cfg: dict = None):
        self.hid, self.out_dir = hid, out_dir
        self.mc = _deep(MAT_DEFAULTS, mat_cfg or {})
        self.tex_dir = out_dir / "textures"
        self.tex_dir.mkdir(parents=True, exist_ok=True)
        self.usd_path = out_dir / f"{hid}.usd"
        self.stage = Usd.Stage.CreateNew(str(self.usd_path))
        UsdGeom.SetStageUpAxis(self.stage, UsdGeom.Tokens.z)
        UsdGeom.SetStageMetersPerUnit(self.stage, 1.0)
        root = UsdGeom.Xform.Define(self.stage, f"/{hid}")
        self.stage.SetDefaultPrim(root.GetPrim())
        self.skelroot_path = f"/{hid}/{hid}_rig"
        self.skelroot = UsdSkel.Root.Define(self.stage, self.skelroot_path)
        self.looks = f"/{hid}/Looks"
        UsdGeom.Scope.Define(self.stage, self.looks)
        self.materials, self.min_z, self.parts = {}, {}, {}

    def skeleton(self, skel_usd: Path) -> list:
        src_stage = Usd.Stage.Open(str(skel_usd))        # keep the stage alive while reading its prims
        src = UsdSkel.Skeleton(skel_prim(src_stage))
        joints = [str(j) for j in src.GetJointsAttr().Get()]
        self.bind_pos_cm = np.array([list(Gf.Matrix4d(m).ExtractTranslation())
                                     for m in src.GetBindTransformsAttr().Get()])
        skel = UsdSkel.Skeleton.Define(self.stage, f"{self.skelroot_path}/{self.hid}_rig")
        skel.CreateJointsAttr(joints)
        skel.CreateJointNamesAttr([leaf(j) for j in joints])
        skel.CreateBindTransformsAttr(Vt.Matrix4dArray([scaled(m, CM) for m in src.GetBindTransformsAttr().Get()]))
        skel.CreateRestTransformsAttr(Vt.Matrix4dArray([scaled(m, CM) for m in src.GetRestTransformsAttr().Get()]))
        UsdSkel.BindingAPI.Apply(self.skelroot.GetPrim()).CreateSkeletonRel().SetTargets([skel.GetPath()])
        self.joints, self.skel_path = joints, skel.GetPath()
        return joints

    def texture(self, src: Path, name: str, max_px: int = None) -> str:
        max_px = max_px or self.mc["texture_max_px"]
        dst = self.tex_dir / f"{name}.png"
        if not dst.exists():
            im = Image.open(src)
            if max(im.size) > max_px:
                im = im.resize((max_px, max_px), Image.LANCZOS)
            im.save(dst, compress_level=3)
        return f"textures/{dst.name}"

    def tinted_texture(self, ao_src: Path, rgb, name: str, max_px: int = 2048, ao_strength: float = 0.7,
                       flatten: dict = None) -> str:
        """Base colour = linear `rgb` x softened AO (UE garment AO keeps AO in the red channel), written as sRGB.
        Baked because UsdUVTexture `scale` is ignored by some renderers (Blender's importer). `flatten`
        {sigma_frac, strength}: broad baked shading removed (flatten_broad)."""
        dst = self.tex_dir / f"{name}.png"
        im = Image.open(ao_src)
        if max(im.size) > max_px:
            im = im.resize((max_px, max_px), Image.LANCZOS)
        ao = np.asarray(im, dtype=np.float32)[..., 0] / 255.0
        if flatten:
            ao = np.clip(flatten_broad(ao, ao > 0.02, float(flatten.get("sigma_frac", 0.02)) * ao.shape[0],
                                       float(flatten.get("strength", 1.0))), 0.0, 1.0)
        lin = ((1.0 - ao_strength) + ao_strength * ao)[..., None] * np.asarray(rgb, dtype=np.float32)[None, None, :]
        srgb = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * np.power(np.clip(lin, 0, 1), 1 / 2.4) - 0.055)
        Image.fromarray((np.clip(srgb, 0, 1) * 255 + 0.5).astype(np.uint8), "RGB").save(dst)
        return f"textures/{dst.name}"

    def recolored_texture(self, src: Path, rgb, name: str, max_px: int = 2048, detail: float = 0.8,
                          flatten: dict = None) -> str:
        """Garment base colour recoloured to linear `rgb`: per-pixel luminance relative to the garment's median
        (folds, seams, two-tone panels, print) ^ detail x rgb. Alpha is kept. Returns None when the texture is
        (almost) black: Unreal then colours the fabric from material parameters, and the caller uses the AO map."""
        dst = self.tex_dir / f"{name}.png"
        im = Image.open(src)
        if max(im.size) > max_px:
            im = im.resize((max_px, max_px), Image.LANCZOS)
        a = np.asarray(im.convert("RGBA"), dtype=np.float32) / 255.0
        lin = np.where(a[..., :3] <= 0.04045, a[..., :3] / 12.92, ((a[..., :3] + 0.055) / 1.055) ** 2.4)
        y = lin @ np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
        used = a[..., 3] > 0.5
        ref = float(np.median(y[used] if used.any() else y))
        if ref < 0.01:
            return None
        if flatten:
            y = flatten_broad(y, used, float(flatten.get("sigma_frac", 0.02)) * y.shape[0],
                              float(flatten.get("strength", 1.0)))
        rel = np.clip(y / ref, 0.0, 4.0) ** float(detail)
        out = np.clip(rel[..., None] * np.asarray(rgb, dtype=np.float32)[None, None, :], 0, 1)
        srgb = np.where(out <= 0.0031308, 12.92 * out, 1.055 * np.power(out, 1 / 2.4) - 0.055)
        rgba = np.concatenate([srgb, a[..., 3:]], axis=-1)
        Image.fromarray((rgba * 255 + 0.5).astype(np.uint8), "RGBA").save(dst, compress_level=3)
        return f"textures/{dst.name}"

    def normal_texture(self, src: Path, name: str, max_px: int, strength: float = 1.0) -> str:
        """Tangent-space normal map with its tilt scaled by `strength` (x, y scaled, z renormalised); 1 = copy."""
        if strength >= 0.999:
            return self.texture(src, name, max_px)
        dst = self.tex_dir / f"{name}.png"
        im = Image.open(src)
        if max(im.size) > max_px:
            im = im.resize((max_px, max_px), Image.LANCZOS)
        a = np.asarray(im.convert("RGBA"), dtype=np.float32) / 255.0
        n = a[..., :3] * 2.0 - 1.0
        n[..., :2] *= float(strength)
        n[..., 2] = np.maximum(n[..., 2], 1e-3)
        n /= np.linalg.norm(n, axis=-1, keepdims=True)
        a[..., :3] = n * 0.5 + 0.5
        Image.fromarray((np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8), "RGBA").save(dst, compress_level=3)
        return f"textures/{dst.name}"

    def channel_texture(self, src: Path, channel: int, name: str, scale: float = 1.0, max_px: int = None) -> str:
        """One channel of `src` (x scale) as a grey RGBA PNG with the value in RGB and alpha: UsdPreviewSurface reads
        any channel, OmniSurface scalar images read alpha (alpha_default)."""
        max_px = max_px or self.mc["texture_max_px"]
        dst = self.tex_dir / f"{name}.png"
        im = Image.open(src)
        if max(im.size) > max_px:
            im = im.resize((max_px, max_px), Image.LANCZOS)
        v = np.clip(np.asarray(im, dtype=np.float32)[..., channel] * scale, 0, 255).astype(np.uint8)
        Image.fromarray(np.dstack([v, v, v, v]), "RGBA").save(dst, compress_level=3)
        return f"textures/{dst.name}"

    def write_image(self, arr: np.ndarray, name: str, mode: str) -> str:
        dst = self.tex_dir / f"{name}.png"
        Image.fromarray(arr, mode).save(dst, compress_level=3)
        return f"textures/{dst.name}"

    def fabric(self, part: str, mesh: dict, cfg: dict, normal: str, base: str = None, orm: Path = None) -> str:
        """Weave, creases and uneven dye written into the garment's normal and colour textures (mh_humans/fabric.py).
        orm: the outfit's occlusion / roughness / metallic map. -> its roughness texture."""
        import zlib

        from . import fabric as fb
        path = self.tex_dir / Path(normal).name
        nrm = np.asarray(Image.open(path).convert("RGB"), dtype=np.float32) / 255.0
        n = nrm.shape[0]
        if nrm.shape[1] != n:
            return None
        bp = self.tex_dir / Path(base).name if base else None
        im = Image.open(bp) if bp else None
        rgba = np.asarray(im.convert("RGBA").resize((n, n), Image.LANCZOS), dtype=np.float32) / 255.0 if im else None
        rough = None
        if orm:
            rough = np.asarray(Image.open(orm).convert("RGB").resize((n, n), Image.LANCZOS), dtype=np.float32)[..., 1] / 255.0
            rough = np.maximum(rough, float(cfg.get("min_roughness", 0.7)))
        mm = fb.mm_per_uv(mesh["points"], mesh["counts"], mesh["indices"], mesh["st"]) / n
        nrm, col, r = fb.apply(nrm, None if rgba is None else rgba[..., :3], rough, mm, cfg, zlib.crc32(part.encode()))
        Image.fromarray((np.clip(nrm, 0, 1) * 255 + 0.5).astype(np.uint8), "RGB").save(path, compress_level=3)
        if col is not None:
            out = np.dstack([col, rgba[..., 3]])
            Image.fromarray((np.clip(out, 0, 1) * 255 + 0.5).astype(np.uint8), "RGBA").save(bp, compress_level=3)
        v = (np.clip(r, 0, 1) * 255 + 0.5).astype(np.uint8)
        return self.write_image(np.dstack([v, v, v, v]), f"{part}_roughness", "RGBA")

    def omni(self, mat, path: str, inputs: dict):
        """OmniSurface MDL shader on the material's mdl render context. `inputs`: name -> value; texture inputs are
        (asset path, colour space "sRGB"/"raw"); bools / floats / colours (3-tuples) are set as such."""
        sh = UsdShade.Shader.Define(self.stage, f"{path}/OmniSurface")
        sh.SetSourceAsset(Sdf.AssetPath("OmniSurface.mdl"), "mdl")
        sh.SetSourceAssetSubIdentifier("OmniSurface", "mdl")
        for k, v in inputs.items():
            if v is None:
                continue
            if isinstance(v, tuple) and len(v) == 2 and isinstance(v[0], str):
                a = sh.CreateInput(k, Sdf.ValueTypeNames.Asset)
                a.Set(Sdf.AssetPath(v[0]))
                a.GetAttr().SetColorSpace(v[1])
            elif isinstance(v, bool):
                sh.CreateInput(k, Sdf.ValueTypeNames.Bool).Set(v)
            elif isinstance(v, (list, tuple)):
                sh.CreateInput(k, Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*[float(x) for x in v]))
            else:
                sh.CreateInput(k, Sdf.ValueTypeNames.Float).Set(float(v))
        out = sh.CreateOutput("out", Sdf.ValueTypeNames.Token)
        mat.CreateSurfaceOutput("mdl").ConnectToSource(out)
        mat.CreateDisplacementOutput("mdl").ConnectToSource(out)
        mat.CreateVolumeOutput("mdl").ConnectToSource(out)
        return sh

    def material(self, key: str, base=None, color=(0.5, 0.5, 0.5), normal=None, opacity=None,
                 opacity_channel="a", roughness=0.5, opacity_threshold=0.0, roughness_tex=None, omni=None):
        """UsdPreviewSurface (+ OmniSurface when `omni` is a dict of OmniSurface inputs and materials.mdl is on).
        normal: DirectX-style UE normal map (green flipped); opacity: texture channel cutout; roughness_tex: grey
        texture (channel r) replacing the constant roughness."""
        path = f"{self.looks}/{key}"
        mat = UsdShade.Material.Define(self.stage, path)
        sh = UsdShade.Shader.Define(self.stage, f"{path}/PreviewSurface")
        sh.CreateIdAttr("UsdPreviewSurface")
        sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(roughness)
        sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(0.0)
        mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
        st = UsdShade.Shader.Define(self.stage, f"{path}/st")
        st.CreateIdAttr("UsdPrimvarReader_float2")
        st.CreateInput("varname", Sdf.ValueTypeNames.Token).Set("st")

        def tex(name, file, srgb=True):
            t = UsdShade.Shader.Define(self.stage, f"{path}/{name}")
            t.CreateIdAttr("UsdUVTexture")
            t.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(file)
            t.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(st.ConnectableAPI(), "result")
            t.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("sRGB" if srgb else "raw")
            t.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
            t.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("repeat")
            return t

        if base:
            t = tex("diffuse", base)
            sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(t.ConnectableAPI(), "rgb")
        else:
            sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*color))
        if normal:
            t = tex("normal", normal, srgb=False)
            t.CreateInput("scale", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(2, -2, 2, 1))
            t.CreateInput("bias", Sdf.ValueTypeNames.Float4).Set(Gf.Vec4f(-1, 1, -1, 0))
            sh.CreateInput("normal", Sdf.ValueTypeNames.Normal3f).ConnectToSource(t.ConnectableAPI(), "rgb")
        if opacity:
            t = tex("opacity", opacity, srgb=False)
            sh.CreateInput("opacity", Sdf.ValueTypeNames.Float).ConnectToSource(t.ConnectableAPI(), opacity_channel)
            sh.CreateInput("opacityThreshold", Sdf.ValueTypeNames.Float).Set(opacity_threshold)
        if roughness_tex:
            t = tex("roughness", roughness_tex, srgb=False)
            sh.GetInput("roughness").ConnectToSource(t.ConnectableAPI(), "r")
        if omni is not None and self.mc["mdl"]:
            o = {"diffuse_reflection_color_image": (base, "sRGB") if base else None,
                 "diffuse_reflection_color": None if base else tuple(color),
                 "diffuse_reflection_weight": 1.0, "specular_reflection_roughness": roughness,
                 "specular_reflection_roughness_image": (roughness_tex, "raw") if roughness_tex else None}
            if normal:
                o.update({"geometry_normal_image": (normal, "raw"), "geometry_normal_image_flip_g_channel": True})
            if opacity:
                o.update({"enable_opacity": True, "geometry_opacity_image": (opacity, "raw"),
                          "geometry_opacity_threshold": opacity_threshold})
            o.update(omni)
            self.omni(mat, path, o)
        self.materials[key] = mat
        return mat

    def mesh(self, part: str, name: str, d: dict, material, ji=None, jw=None, rigid_joint=None):
        """`material`: a material key, or {material key: (face start, face end)} for GeomSubsets."""
        xf_name = self.hid if part == "body" else f"{self.hid}_{part}"   # body Xform = <id> (mpfb layout)
        xf = UsdGeom.Xform.Define(self.stage, f"{self.skelroot_path}/{xf_name}")
        m = UsdGeom.Mesh.Define(self.stage, f"{xf.GetPath()}/{name}")
        pts = d["points"] * CM
        m.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(pts.astype(np.float32)))
        m.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.asarray(d["counts"], dtype=np.int32)))
        m.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(np.asarray(d["indices"], dtype=np.int32)))
        m.CreateSubdivisionSchemeAttr("none")
        m.CreateDoubleSidedAttr(part.startswith(GROOM_PARTS + ("eyelashes",)))
        if d.get("normals") is not None:
            m.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(np.asarray(d["normals"], dtype=np.float32)))
            m.SetNormalsInterpolation(d["normals_interp"])
        pv = UsdGeom.PrimvarsAPI(m).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, d["st_interp"])
        pv.Set(Vt.Vec2fArray.FromNumpy(np.asarray(d["st"], dtype=np.float32)))
        m.CreateExtentAttr([Gf.Vec3f(*pts.min(0)), Gf.Vec3f(*pts.max(0))])
        self.min_z[part] = float(pts[:, 2].min())
        b = UsdSkel.BindingAPI.Apply(m.GetPrim())
        if rigid_joint is not None:
            j = next(i for i, p in enumerate(self.joints) if leaf(p) == rigid_joint)
            ji = np.full((len(pts), 1), j, dtype=np.int32)
            jw = np.ones((len(pts), 1), dtype=np.float32)
        b.CreateJointIndicesPrimvar(False, ji.shape[1]).Set(Vt.IntArray.FromNumpy(ji.reshape(-1).astype(np.int32)))
        b.CreateJointWeightsPrimvar(False, jw.shape[1]).Set(Vt.FloatArray.FromNumpy(jw.reshape(-1).astype(np.float32)))
        b.CreateGeomBindTransformAttr(Gf.Matrix4d(1))
        b.CreateSkeletonRel().SetTargets([self.skel_path])
        if isinstance(material, dict):
            mb = UsdShade.MaterialBindingAPI.Apply(m.GetPrim())
            for key, (f0, f1) in material.items():
                sub = mb.CreateMaterialBindSubset(key, Vt.IntArray(list(range(f0, f1))), UsdGeom.Tokens.face)
                UsdShade.MaterialBindingAPI.Apply(sub.GetPrim()).Bind(self.materials[key])
            mb.SetMaterialBindSubsetsFamilyType(UsdGeom.Tokens.partition)
        else:
            UsdShade.MaterialBindingAPI.Apply(m.GetPrim()).Bind(self.materials[material])
        self.parts[part] = str(m.GetPath())
        return m

    def save(self):
        self.stage.GetRootLayer().Save()


# ----------------------------------------------------------------------------------------------- wardrobe
DETAIL_TEXTURES = ("micro_", "macro_", "crease_", "color_spectrum", "black", "white", "clothing_", "pilling",
                   "_mask", "default_material")      # tiling detail / mask textures of the fabric shaders


def _pick(textures: dict, *keys):
    """File of the first garment texture whose name contains one of `keys` (case-insensitive), or None. Tiling
    detail textures and masks of Unreal's fabric shaders are skipped."""
    for k in keys:
        for n, info in textures.items():
            low = n.lower()
            if k.lower() in low and not any(d in low for d in DETAIL_TEXTURES):
                return info["file"]
    return None


def _slot_part(slot: str) -> str:
    """Material slot -> short garment part name: M_DG_bodyShapeA_Shirt -> shirt, MI_F_Casual_Pant -> casual_pant."""
    s = slot.lower()
    for prefix in ("mi_", "m_", "mat_"):
        if s.startswith(prefix):
            s = s[len(prefix):]
    s = s.replace("dg_bodyshape", "").strip("_")
    parts = [p for p in s.split("_") if p and not (len(p) == 1 and p.isalpha())]
    return "_".join(parts[-2:]) if parts else "garment"


COLOR_PARAMS = ("diffuse_color_1", "Color_Base", "PrimaryColor", "BaseColor", "AlbedoTint")


def _color_of(vectors: dict):
    """Garment colour (linear rgb) from the material's vector parameters, by priority."""
    for want in COLOR_PARAMS:
        for n, v in vectors.items():
            if want.lower() in n.lower() and len(v) >= 3 and (v[3] if len(v) > 3 else 1) > 0 and max(v[:3]) > 0:
                return tuple(v[:3])
    return None


def _garment_color(part: str, colors: dict):
    """(group, colour entry) of the first garment group whose match keys occur in `part`, or (None, None)."""
    for group, e in (colors or {}).items():
        if any(k in part for k in e.get("match", [])):
            return group, e
    return None, None


def compose_outfits(c: Composer, raw: Path, report: dict, joints: list, hid: str, colors: dict = None,
                    detail: float = 0.8, skin_cfg: dict = None) -> list:
    """One mesh per outfit material slot (LOD0 sections). A preset may carry its own outfit (the engine's default
    garment): only the requested wardrobe item's meshes are kept."""
    items = []
    wanted = (report.get("wardrobe") or {}).get("Outfits") or ""
    for rel, m in report.get("meshes", {}).items():
        if m.get("kind") != "outfit" or not m.get("usd"):
            continue
        slots = m.get("material_slots") or []
        if "DefaultGarment" not in wanted and slots and all(sl["slot"].startswith("M_DG_") for sl in slots):
            continue
        outfit = read_mesh(raw / rel)
        outfit["ji"], outfit["jw"] = remap_weights(outfit, joints)
        outfit = smooth_limb_blend(outfit, joints, c.bind_pos_cm, skin_cfg)
        keys = sorted(outfit["subsets"], key=lambda k: int(k.replace("Section", ""))) or [None]
        used = {}
        for k, key in enumerate(keys):              # UE lists the slots once per LOD: LOD0 section k <-> slot k
            slot = slots[k] if k < len(slots) else {"slot": f"section{k}", "textures": {}, "vectors": {}}
            part = _slot_part(slot["slot"])
            used[part] = used.get(part, 0) + 1
            if used[part] > 1:
                part = f"{part}_{used[part]}"
            tex = slot.get("textures", {})
            base = _pick(tex, "basecolor", "base_color", "albedo", "diffuse", "_d.")
            normal = _pick(tex, "_normal", "normal", "_n.")
            ao = _pick(tex, "_ao", "occlusion")
            rgb = _color_of(slot.get("vectors", {})) or (0.35, 0.35, 0.38)
            mat = f"outfit_{part}"
            opx = c.mc["outfit_max_px"]
            group, col = _garment_color(part, colors)
            # broad baked shading off, normal map softened (configs/metahuman.yaml materials.outfit_flatten /
            # outfit_normal_strength): Unreal baked them for its own fit, e.g. a fold band over the lumbar hollow
            flat = c.mc.get("outfit_flatten") or {}
            flat = flat if flat.get("enabled", True) and group in (flat.get("groups") or ["top", "bottom"]) else None
            ns = c.mc.get("outfit_normal_strength") or {}
            nrm = c.normal_texture(raw / normal, f"{part}_normal", opx, float(ns.get(group or "other", 1.0))) \
                if normal else None
            rgb = tuple(col["rgb"]) if col else rgb
            img = c.recolored_texture(raw / base, rgb, f"{part}_basecolor", opx, detail, flat) if col and base else None
            if not img and not col and base:
                img = c.texture(raw / base, f"{part}_basecolor", opx)
            if not img and ao:
                img = c.tinted_texture(raw / ao, rgb, f"{part}_basecolor", flatten=flat if col else None)
            sub = submesh(outfit, outfit["subsets"][key]) if key else outfit
            fab = c.mc.get("fabric") or {}
            fab = fab.get(group) if fab.get("enabled") and group else None
            orm = _pick(tex, "occlusionroughness", "_orm") or ao      # techwear "AO" maps hold the roughness in green too
            rough = c.fabric(part, sub, fab, nrm, img, raw / orm if orm else None) if fab and nrm else None
            c.material(mat, base=img, color=rgb, normal=nrm, roughness=0.75, roughness_tex=rough,
                       omni={k: fab[k] for k in ("sheen_weight", "sheen_roughness") if k in fab} if fab else {})
            asset = f"mh_outfit_{part}"
            c.mesh(asset, part, sub, mat, sub["ji"], sub["jw"])
            items.append({"slot": part, "asset": asset, "object": f"{hid}.{asset}", "source": m.get("package"),
                          "wardrobe_item": wanted, "material_slot": slot["slot"], "hides_body": False,
                          "color": {"group": group, "name": col["name"], "hex": col["hex"]} if col else None})
    return items


def vertex_normals(d: dict) -> np.ndarray:
    """Area-weighted vertex normals of a polygon mesh (fan triangulation)."""
    P, cnt, idx = d["points"], np.asarray(d["counts"]), np.asarray(d["indices"])
    starts = np.concatenate([[0], np.cumsum(cnt)[:-1]])
    n = np.zeros_like(P, dtype=np.float64)
    for k in range(1, int(cnt.max()) - 1):
        f = cnt > k + 1
        a, b, c_ = idx[starts[f]], idx[starts[f] + k], idx[starts[f] + k + 1]
        fn = np.cross(P[b] - P[a], P[c_] - P[a])
        for v in (a, b, c_):
            np.add.at(n, v, fn)
    return n / (np.linalg.norm(n, axis=1, keepdims=True) + 1e-12)


class SkinSurface:
    """Head skin for pushing groom cards out of it (nearest vertex + its normal; cm, Unreal export space)."""

    def __init__(self, head: dict):
        self.P, self.N = np.asarray(head["points"], dtype=np.float64), vertex_normals(head)
        self.tree = cKDTree(self.P)

    def push_out(self, pts: np.ndarray, margin_cm: float, reach_cm: float = 2.0):
        d, i = self.tree.query(pts)
        sd = np.einsum("ij,ij->i", pts - self.P[i], self.N[i])
        move = (d < reach_cm) & (sd < margin_cm)
        out = pts.copy()
        out[move] += (margin_cm - sd[move])[:, None] * self.N[i[move]]
        return out, float(move.mean()) if len(pts) else 0.0


def _groom_cards_usd(report: dict, groom: str) -> list:
    """assembly/<groom>_Card(s)Mesh_Group<k>_LOD0.usda files exported for this groom, all card groups (long styles
    split front / back hair into Group0 / Group1); [] for a card-less groom."""
    return sorted(rel for rel, m in (report.get("meshes") or {}).items()
                  if m.get("kind") == "groom_cards" and m.get("usd")
                  and Path(rel).stem.lower().startswith(groom.lower() + "_card"))


def _groom_rgb(part: str, hair_rgb, eyebrow_rgb):
    return tuple(eyebrow_rgb or hair_rgb) if part == "eyebrows" else tuple(hair_rgb)


def card_textures(c: Composer, atlas: Path, rgb, part: str):
    """Hair card atlas (CardsAtlas_Attribute: R coverage, G depth, B per-strand seed) -> colour texture (hair colour
    x depth shading x strand brightness jitter, sRGB) and a coverage texture (RGBA grey)."""
    hc = c.mc["hair"]
    px = c.mc["groom_max_px"]
    im = Image.open(atlas)
    if max(im.size) > px:
        im = im.resize((px, px), Image.LANCZOS)
    a = np.asarray(im, dtype=np.float32) / 255.0
    cov, depth, seed = a[..., 0], a[..., 1], a[..., 2]
    shade = (1.0 - hc["depth_shading"] * depth) * (1.0 + hc["strand_jitter"] * (seed - 0.5))
    lin = shade[..., None] * np.asarray(rgb, dtype=np.float32)[None, None, :]
    col = c.write_image(_to_srgb8(lin), f"{part}_color", "RGB")
    v = (cov * 255 + 0.5).astype(np.uint8)
    opa = c.write_image(np.dstack([v, v, v, v]), f"{part}_coverage", "RGBA")
    return col, opa


def compose_grooms(c: Composer, raw: Path, report: dict, hair_rgb, eyebrow_rgb=None, skin: SkinSurface = None) -> dict:
    """Card meshes for every groom slot that has them (rigid on `head`). Card-less grooms only have a `_baked`
    texture, which bake_groom_layers paints into the head skin."""
    hc = c.mc["hair"]
    grooms = {}
    for slot_name, g in (report.get("groom_atlases") or {}).items():
        part = slot_name.lower()
        grooms[part] = g["groom"]
        rels = [r for r in _groom_cards_usd(report, g["groom"]) if (raw / r).exists()]
        if part in c.mc["skin_only_grooms"]:
            grooms[f"{part}_representation"] = "painted head-skin layer"
            continue
        if not rels:
            continue
        atlas = _pick({n: {"file": f} for n, f in g["textures"].items()}, "CardsAtlas_Attribute")
        rgb = _groom_rgb(part, hair_rgb, eyebrow_rgb)
        if atlas:
            col, opa = card_textures(c, raw / atlas, rgb, part)
            thr = float(c.mc["opacity_threshold"].get(part, hc["opacity_threshold"]))
            c.material(part, base=col, opacity=opa, opacity_channel="r", opacity_threshold=thr,
                       roughness=hc["roughness"],
                       omni={"specular_reflection_anisotropy": hc["anisotropy"], "specular_reflection_ior": hc["ior"],
                             "thin_walled": True})
        else:
            c.material(part, color=rgb, roughness=hc["roughness"], omni={"thin_walled": True})
        grooms[f"{part}_card_groups"] = len(rels)
        margin = float(c.mc["card_skin_margin_cm"].get(part, 0.05))
        pushed = []
        for k, rel in enumerate(rels):              # one mesh per card group: <id>_hair, <id>_hair_g1, ...
            cards = read_mesh(raw / rel)
            if skin is not None:
                cards["points"], frac = skin.push_out(np.asarray(cards["points"], dtype=np.float64), margin)
                pushed.append(frac)
            name = part if k == 0 else f"{part}_g{k}"
            c.mesh(name, name, cards, part, rigid_joint="head")
        if pushed:
            grooms[f"{part}_pushed_out_frac"] = round(float(np.mean(pushed)), 3)
    return grooms


def bake_groom_layers(head_base: Path, raw: Path, report: dict, hair_rgb, eyebrow_rgb, strengths: dict,
                      max_px: int, gains: dict = None) -> np.ndarray:
    """Head skin colour (sRGB uint8) with every groom's `_baked` head-UV layer (B/A = coverage) painted over it in
    the groom colour, as MetaHuman's optimized head material does (stubble, buzz cuts, scalp / brow density)."""
    im = Image.open(head_base).convert("RGB")
    if max(im.size) > max_px:
        im = im.resize((max_px, max_px), Image.LANCZOS)
    lin = _to_linear(im)
    for slot_name, g in (report.get("groom_atlases") or {}).items():
        part = slot_name.lower()
        k = float(strengths.get(part, 0.0))
        baked = next((f for n, f in g["textures"].items() if n.lower().endswith("_baked")), None)
        if k <= 0 or not baked or not (raw / baked).exists():
            continue
        b = Image.open(raw / baked)
        if b.size != im.size:
            b = b.resize(im.size, Image.LANCZOS)
        g = float((gains or {}).get(part, 1.0))
        cov = np.clip(np.asarray(b, dtype=np.float32)[..., 3] / 255.0 * g, 0, 1)[..., None] * k
        rgb = np.asarray(_groom_rgb(part, hair_rgb, eyebrow_rgb), dtype=np.float32)[None, None, :]
        lin = lin * (1 - cov) + rgb * cov
    return _to_srgb8(lin)


# ----------------------------------------------------------------------------------------------- entry point
def compose(raw: Path, hid: str, human_dir: Path, hair_rgb=(0.10, 0.07, 0.05), eyebrow_rgb=None,
            mat_cfg: dict = None, garment_colors: dict = None, garment_detail: float = 0.8,
            skin_cfg: dict = None) -> dict:
    """Write <human_dir>/<id>.usd. -> {usd, skeleton_prim, joints, parts, clothing_items, grooms, stature_m,
    footwear_lift_m, body_points_cm (base points, skeleton space, cm), report}."""
    report = json.loads((raw / "make_report.json").read_text())
    name = report["name"]
    geo, maps = raw / "geometry", raw / "dcc" / name / "Maps"
    c = Composer(hid, human_dir, mat_cfg)
    joints = c.skeleton(geo / f"{name}_Body.usda")

    T = c.texture
    sk = c.mc["skin"]
    head_base = c.write_image(bake_groom_layers(maps / "Head_Basecolor.png", raw, report, hair_rgb, eyebrow_rgb,
                                                c.mc["baked"], c.mc["texture_max_px"], c.mc["baked_gain"]),
                                "head_basecolor", "RGB")
    for part, base in (("body", T(maps / "Body_Basecolor.png", "body_basecolor")), ("head", head_base)):
        srmf = maps / f"{part.capitalize()}_SRMF.png"       # R specular, G roughness, B metallic (0), A unused
        rough = c.channel_texture(srmf, 1, f"{part}_roughness", sk["roughness_scale"]) if srmf.exists() else None
        spec = c.channel_texture(srmf, 0, f"{part}_specular") if srmf.exists() else None
        c.material(f"{part}_skin", base=base, normal=T(maps / f"{part.capitalize()}_Normal.png", f"{part}_normal"),
                   roughness=0.55, roughness_tex=rough,
                   omni={"enable_diffuse_transmission": True, "subsurface_weight": sk["subsurface_weight"],
                         "subsurface_transmission_color_image": (base, "sRGB"),
                         "subsurface_scattering_color": tuple(sk["scattering_color"]),
                         "subsurface_scale": sk["subsurface_scale"], "specular_reflection_ior": sk["specular_ior"],
                         "specular_reflection_weight_image": (spec, "raw") if spec else None,
                         "coat_weight": sk["coat_weight"], "coat_roughness": 0.35})
    ec = c.mc["eyes"]
    eye_n = maps / "Eyes_Normal.png"
    c.material("eye", base=T(maps / "Eyes_Color.png", "eyes_color"), roughness=ec["roughness"],
               normal=T(eye_n, "eyes_normal") if eye_n.exists() else None,
               omni={"coat_weight": ec["coat_weight"], "coat_roughness": 0.0, "coat_ior": 1.376})
    c.material("teeth", base=T(maps / "Teeth_Color.png", "teeth_color"), roughness=0.3, omni={})
    lashes = T(maps / "Eyelashes_Color.png", "eyelashes_color")
    c.material("eyelashes", base=lashes, opacity=lashes, opacity_channel="a", opacity_threshold=0.3, roughness=0.6,
               omni={"thin_walled": True})

    body = read_mesh(geo / f"{name}_Body.usda")
    body["ji"], body["jw"] = remap_weights(body, joints)
    head = read_mesh(geo / f"{name}_Head.usda")
    head["ji"], head["jw"] = remap_weights(head, joints)
    keys = sorted(head["subsets"], key=lambda k: int(k.replace("Section", "")))
    sections = {sec: submesh(head, head["subsets"][key]) for key, sec in zip(keys, HEAD_SECTIONS)
                if sec not in SKIP_SECTIONS}

    # base = body + head skin, one mesh with two material subsets
    skin = SkinSurface(sections["head"])
    base, ranges = concat([body, sections.pop("head")])
    base = smooth_limb_blend(base, joints, c.bind_pos_cm, skin_cfg)
    c.mesh("body", "base", base, {"body_skin": ranges[0], "head_skin": ranges[1]}, base["ji"], base["jw"])
    # eyes by side: the subject's left is +X
    eyes = sorted((s for s in ("eyeLeft", "eyeRight")), key=lambda s: -sections[s]["points"][:, 0].mean())
    for side, sec in zip(("L", "R"), eyes):
        d = sections.pop(sec)
        c.mesh(f"eye_{side}", f"eye_{side}", d, "eye", d["ji"], d["jw"])
    for sec, d in sections.items():
        mat = {"teeth": "teeth", "eyelashes": "eyelashes", "cartilage": "head_skin"}[sec]
        c.mesh(sec, sec, d, mat, d["ji"], d["jw"])

    items = compose_outfits(c, raw, report, joints, hid, garment_colors, garment_detail, skin_cfg)
    grooms = compose_grooms(c, raw, report, hair_rgb, eyebrow_rgb, skin)

    # footwear lift (as mpfb-humans): raise the human so the lowest garment point (shoe sole) is on the floor
    lift_m = max(0.0, -min(c.min_z.values()))
    if lift_m > 0:
        UsdGeom.Xformable(c.skelroot).AddTranslateOp().Set(Gf.Vec3d(0, 0, lift_m))
    c.save()
    pts = base["points"] * CM
    return {"usd": str(c.usd_path), "skeleton_prim": str(c.skel_path), "joints": joints, "parts": c.parts,
            "clothing_items": items, "grooms": grooms, "footwear_lift_m": lift_m,
            "stature_m": float(pts[:, 2].max() - pts[:, 2].min()), "report": report, "base_points_m": pts}
