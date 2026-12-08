"""USD authoring helpers: stage set-up, Xforms, box / cylinder meshes with UVs, materials, semantics, colliders."""

import math
import re

from pxr import Gf, Kind, Sdf, Usd, UsdGeom, UsdPhysics, UsdShade, Vt

from ..sampling.distributions import hex_to_linear, hex_to_rgb

# (normal, 4 corners as sign triples, uv axes as (axis index, sign) pairs)
_FACES = [
    ((1, 0, 0), [(1, -1, -1), (1, 1, -1), (1, 1, 1), (1, -1, 1)], ((1, 1), (2, 1))),
    ((-1, 0, 0), [(-1, 1, -1), (-1, -1, -1), (-1, -1, 1), (-1, 1, 1)], ((1, -1), (2, 1))),
    ((0, 1, 0), [(1, 1, -1), (-1, 1, -1), (-1, 1, 1), (1, 1, 1)], ((0, -1), (2, 1))),
    ((0, -1, 0), [(-1, -1, -1), (1, -1, -1), (1, -1, 1), (-1, -1, 1)], ((0, 1), (2, 1))),
    ((0, 0, 1), [(-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)], ((0, 1), (1, 1))),
    ((0, 0, -1), [(-1, 1, -1), (1, 1, -1), (1, -1, -1), (-1, -1, -1)], ((0, 1), (1, -1))),
]
_FIT_UV = [(0, 0), (1, 0), (1, 1), (0, 1)]


def safe_name(name: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_]", "_", str(name))
    return f"_{name}" if name[:1].isdigit() else name


def create_stage(path, root_prim="/Room", meters_per_unit=1.0, up_axis="Z"):
    stage = Usd.Stage.CreateNew(str(path))
    UsdGeom.SetStageMetersPerUnit(stage, meters_per_unit)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z if up_axis.upper() == "Z" else UsdGeom.Tokens.y)
    root = UsdGeom.Xform.Define(stage, root_prim).GetPrim()
    stage.SetDefaultPrim(root)
    Usd.ModelAPI(root).SetKind(Kind.Tokens.assembly)
    return stage, root


def xform(stage, path, translate=(0, 0, 0), rotate=(0, 0, 0)):
    """Xform with translate + rotateXYZ ops (degrees). Returns the UsdGeom.Xform."""
    xf = UsdGeom.Xform.Define(stage, path)
    if any(abs(v) > 1e-12 for v in translate):
        xf.AddTranslateOp().Set(Gf.Vec3d(*[float(v) for v in translate]))
    if any(abs(v) > 1e-12 for v in rotate):
        xf.AddRotateXYZOp().Set(Gf.Vec3f(*[float(v) for v in rotate]))
    return xf


def set_custom(prim, name, value, type_name=None):
    """Custom attribute `sdg:<name>` (documents a value for downstream scripts)."""
    if type_name is None:
        type_name = (Sdf.ValueTypeNames.Bool if isinstance(value, bool) else
                     Sdf.ValueTypeNames.Double if isinstance(value, (int, float)) else
                     Sdf.ValueTypeNames.Double3 if isinstance(value, (list, tuple)) and len(value) == 3 else
                     Sdf.ValueTypeNames.String)
    if type_name == Sdf.ValueTypeNames.Double3:
        value = Gf.Vec3d(*[float(v) for v in value])
    attr = prim.CreateAttribute(f"sdg:{name}", type_name, custom=True)
    attr.Set(value)
    return attr


def add_semantics(prim, label: str) -> None:
    """Class label in both Isaac Sim formats: legacy Semantics schema and the newer UsdSemantics labels."""
    prim.AddAppliedSchema("SemanticsAPI:Semantics")
    prim.CreateAttribute("semantic:Semantics:params:semanticType", Sdf.ValueTypeNames.String).Set("class")
    prim.CreateAttribute("semantic:Semantics:params:semanticData", Sdf.ValueTypeNames.String).Set(label)
    prim.AddAppliedSchema("SemanticsLabelsAPI:class")
    prim.CreateAttribute("semantics:labels:class", Sdf.ValueTypeNames.TokenArray).Set(Vt.TokenArray([label]))


def add_collider(prim, approximation="convexHull") -> None:
    UsdPhysics.CollisionAPI.Apply(prim)
    UsdPhysics.MeshCollisionAPI.Apply(prim).CreateApproximationAttr().Set(approximation)


def _finish_mesh(mesh, points, counts, indices, normals, uvs, extent):
    mesh.CreatePointsAttr(Vt.Vec3fArray([Gf.Vec3f(*p) for p in points]))
    mesh.CreateFaceVertexCountsAttr(Vt.IntArray(counts))
    mesh.CreateFaceVertexIndicesAttr(Vt.IntArray(indices))
    mesh.CreateSubdivisionSchemeAttr().Set(UsdGeom.Tokens.none)
    # normals / uvs are given per point (every face owns its points) -> faceVarying in face-vertex order
    mesh.CreateNormalsAttr(Vt.Vec3fArray([Gf.Vec3f(*normals[i]) for i in indices]))
    mesh.SetNormalsInterpolation(UsdGeom.Tokens.faceVarying)
    st = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.faceVarying)
    st.Set(Vt.Vec2fArray([Gf.Vec2f(*uvs[i]) for i in indices]))
    mesh.CreateExtentAttr(Vt.Vec3fArray([Gf.Vec3f(*extent[0]), Gf.Vec3f(*extent[1])]))


def box_mesh(stage, path, size, center=(0, 0, 0), uv_size=1.0):
    """Axis-aligned box. uv_size: meters per texture repeat (UVs from object coordinates) or "fit" (0..1 per face)."""
    half = [s / 2.0 for s in size]
    points, normals, uvs, counts, indices = [], [], [], [], []
    for normal, corners, (ua, va) in _FACES:
        base = len(points)
        for k, c in enumerate(corners):
            p = tuple(center[i] + c[i] * half[i] for i in range(3))
            points.append(p)
            if uv_size == "fit":
                uvs.append(_FIT_UV[k])
            else:
                uvs.append((p[ua[0]] * ua[1] / uv_size, p[va[0]] * va[1] / uv_size))
        normals += [normal] * 4
        counts.append(4)
        indices += [base, base + 1, base + 2, base + 3]
    mesh = UsdGeom.Mesh.Define(stage, path)
    ext = ([center[i] - half[i] for i in range(3)], [center[i] + half[i] for i in range(3)])
    _finish_mesh(mesh, points, counts, indices, normals, uvs, ext)
    return mesh


def cylinder_mesh(stage, path, radius, length, axis="z", center=(0, 0, 0), segments=24):
    """Capped cylinder along `axis` (x / y / z)."""
    ax = "xyz".index(axis)
    o1, o2 = [i for i in range(3) if i != ax]

    def vec(a, r1, r2):
        v = [0.0, 0.0, 0.0]
        v[ax], v[o1], v[o2] = a, r1, r2
        return tuple(center[i] + v[i] for i in range(3))

    def nvec(a, r1, r2):
        v = [0.0, 0.0, 0.0]
        v[ax], v[o1], v[o2] = a, r1, r2
        return tuple(v)

    points, normals, uvs, counts, indices = [], [], [], [], []
    h = length / 2.0
    angles = [2 * math.pi * k / segments for k in range(segments + 1)]
    for k in range(segments):          # side quads (normals per face-vertex, smooth)
        a0, a1 = angles[k], angles[k + 1]
        base = len(points)
        for a, z in ((a0, -h), (a1, -h), (a1, h), (a0, h)):
            points.append(vec(z, radius * math.cos(a), radius * math.sin(a)))
            normals.append(nvec(0, math.cos(a), math.sin(a)))
            uvs.append((a * radius, z))
        counts.append(4)
        indices += [base, base + 1, base + 2, base + 3]
    for z, sign in ((h, 1), (-h, -1)):  # caps
        base = len(points)
        ring = angles[:-1] if sign > 0 else list(reversed(angles[:-1]))
        for a in ring:
            points.append(vec(z, radius * math.cos(a), radius * math.sin(a)))
            normals.append(nvec(sign, 0, 0))
            uvs.append((radius * math.cos(a), radius * math.sin(a)))
        counts.append(segments)
        indices += list(range(base, base + segments))
    # winding is outward when (o1, o2, axis) is right-handed (x and z axes); for the y axis flip every face
    if axis == "y":
        indices = _flip(indices, counts)
    mesh = UsdGeom.Mesh.Define(stage, path)
    lo = [center[i] - (h if i == ax else radius) for i in range(3)]
    hi = [center[i] + (h if i == ax else radius) for i in range(3)]
    _finish_mesh(mesh, points, counts, indices, normals, uvs, (lo, hi))
    return mesh


def _mesh(stage, path, points, normals, counts, indices):
    """Mesh from per-point positions / normals (points are shared only where the surface is smooth). UVs: object x, z."""
    mesh = UsdGeom.Mesh.Define(stage, path)
    ext = ([min(p[i] for p in points) for i in range(3)], [max(p[i] for p in points) for i in range(3)])
    _finish_mesh(mesh, points, counts, indices, normals, [(p[0] + p[1], p[2]) for p in points], ext)
    return mesh


def rounded_box_mesh(stage, path, size, center=(0, 0, 0), radius=0.02, steps=4):
    """Box with all edges and corners rounded (smooth normals). radius is clamped to half the smallest side."""
    hx, hy, hz = (s / 2.0 for s in size)
    r = min(radius, hx, hy, hz)
    arc = [math.pi / 2 * k / steps for k in range(steps + 1)]
    ring = []                                          # (angle, sign x, sign y); each quadrant owns its end points
    for q, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
        ring += [(q * math.pi / 2 + a, sx, sy) for a in arc]
    lat = [(-math.pi / 2 + a, -1) for a in arc] + [(a, 1) for a in arc]
    points, normals, counts, indices = [], [], [], []
    for th, sz in lat:
        for ph, sx, sy in ring:
            n = (math.cos(th) * math.cos(ph), math.cos(th) * math.sin(ph), math.sin(th))
            normals.append(n)
            points.append((center[0] + sx * (hx - r) + r * n[0], center[1] + sy * (hy - r) + r * n[1],
                           center[2] + sz * (hz - r) + r * n[2]))
    m = len(ring)
    for j in range(len(lat) - 1):
        for i in range(m):
            k = (i + 1) % m
            indices += [j * m + i, j * m + k, (j + 1) * m + k, (j + 1) * m + i]
            counts.append(4)
    corners = [q * (steps + 1) for q in range(4)]      # flat top / bottom
    top = (len(lat) - 1) * m
    indices += [top + c for c in corners] + list(reversed(corners))
    counts += [4, 4]
    return _mesh(stage, path, points, normals, counts, indices)


def sweep_mesh(stage, path, line, radius, segments=12, closed=False, flatten=1.0):
    """Round bar along a polyline (handles, hoses). radius: number or one value per point; `flatten` scales the
    section's second axis."""
    import numpy as np
    p = np.asarray(line, float)
    n = len(p)
    radii = [float(radius)] * n if isinstance(radius, (int, float)) else [float(v) for v in radius]
    nxt, prv = np.roll(p, -1, axis=0), np.roll(p, 1, axis=0)
    if not closed:
        nxt[-1], prv[0] = p[-1], p[0]
    tan = nxt - prv
    tan /= np.linalg.norm(tan, axis=1, keepdims=True)
    ref = np.eye(3)[int(np.argmin(np.abs(tan[0])))]
    u = np.cross(tan[0], ref)
    points, normals, counts, indices = [], [], [], []
    for k in range(n):                                 # parallel transport: the section does not twist
        u = u - tan[k] * float(u @ tan[k])
        u /= np.linalg.norm(u)
        v = np.cross(tan[k], u)
        for s in range(segments):
            a = 2 * math.pi * s / segments
            d = u * math.cos(a) + v * math.sin(a) * flatten
            points.append(tuple(float(c) for c in p[k] + radii[k] * d))
            normals.append(tuple(float(c) for c in d / np.linalg.norm(d)))
    for k in range(n if closed else n - 1):
        a, b = k * segments, ((k + 1) % n) * segments
        for s in range(segments):
            t = (s + 1) % segments
            indices += [a + s, a + t, b + t, b + s]
            counts.append(4)
    if not closed:
        for k, sign in ((0, -1.0), (n - 1, 1.0)):
            base = len(points)
            ids = list(range(segments)) if sign > 0 else list(reversed(range(segments)))
            points += [points[k * segments + s] for s in ids]
            normals += [tuple(float(c) * sign for c in tan[k])] * segments
            indices += list(range(base, base + segments))
            counts.append(segments)
    return _mesh(stage, path, points, normals, counts, indices)


def smooth_line(control, per_span=8):
    """Catmull-Rom curve through the control points."""
    c = [control[0]] + list(control) + [control[-1]]
    out = []
    for i in range(1, len(c) - 2):
        p0, p1, p2, p3 = c[i - 1], c[i], c[i + 1], c[i + 2]
        for k in range(per_span):
            t = k / per_span
            out.append(tuple(0.5 * (2 * b + (d - a) * t + (2 * a - 5 * b + 4 * d - e) * t * t +
                                    (3 * b - a - 3 * d + e) * t ** 3) for a, b, d, e in zip(p0, p1, p2, p3)))
    return out + [tuple(float(v) for v in control[-1])]


def rounded_loop(half_a, half_b, radius, steps=5):
    """Closed rounded rectangle [(a, b), ...] centred at 0."""
    pts = []
    for q, (sa, sb) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
        for k in range(steps + 1):
            ang = math.pi / 2 * (q + k / steps)
            pts.append((sa * (half_a - radius) + radius * math.cos(ang), sb * (half_b - radius) + radius * math.sin(ang)))
    return pts


def _flip(indices, counts):
    out, pos = [], 0
    for c in counts:
        out += list(reversed(indices[pos:pos + c]))
        pos += c
    return out


class Looks:
    """UsdPreviewSurface materials under <root>/Looks, cached by name."""

    def __init__(self, stage, root_path):
        self.stage = stage
        self.scope = f"{root_path}/Looks"
        UsdGeom.Scope.Define(stage, self.scope)
        self.cache = {}

    def get(self, name):
        return self.cache.get(safe_name(name))

    def make(self, name, color="#cccccc", roughness=0.5, metallic=0.0, clearcoat=0.0, clearcoat_roughness=0.05,
             texture=None, opacity=1.0, opacity_from_texture=False, emissive=None, ior=1.5, glow=False,
             linear=False):
        """linear: convert the sRGB colour to linear light, so it looks like the same colour in a texture."""
        name = safe_name(name)
        if name in self.cache:
            return self.cache[name]
        path = f"{self.scope}/{name}"
        mat = UsdShade.Material.Define(self.stage, path)
        shader = UsdShade.Shader.Define(self.stage, f"{path}/PreviewSurface")
        shader.CreateIdAttr("UsdPreviewSurface")
        shader.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(float(roughness))
        shader.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(float(metallic))
        shader.CreateInput("clearcoat", Sdf.ValueTypeNames.Float).Set(float(clearcoat))
        shader.CreateInput("clearcoatRoughness", Sdf.ValueTypeNames.Float).Set(float(clearcoat_roughness))
        shader.CreateInput("ior", Sdf.ValueTypeNames.Float).Set(float(ior))
        if emissive:
            shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*emissive))
        if texture:
            reader = UsdShade.Shader.Define(self.stage, f"{path}/StReader")
            reader.CreateIdAttr("UsdPrimvarReader_float2")
            reader.CreateInput("varname", Sdf.ValueTypeNames.Token).Set("st")
            tex = UsdShade.Shader.Define(self.stage, f"{path}/DiffuseTexture")
            tex.CreateIdAttr("UsdUVTexture")
            tex.CreateInput("file", Sdf.ValueTypeNames.Asset).Set(texture)
            tex.CreateInput("wrapS", Sdf.ValueTypeNames.Token).Set("repeat")
            tex.CreateInput("wrapT", Sdf.ValueTypeNames.Token).Set("repeat")
            tex.CreateInput("sourceColorSpace", Sdf.ValueTypeNames.Token).Set("sRGB")
            tex.CreateInput("st", Sdf.ValueTypeNames.Float2).ConnectToSource(reader.ConnectableAPI(), "result")
            rgb = tex.CreateOutput("rgb", Sdf.ValueTypeNames.Float3)
            shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(rgb)
            if glow:                                   # lit screen: the texture also emits
                shader.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).ConnectToSource(rgb)
            if opacity_from_texture:
                alpha = tex.CreateOutput("a", Sdf.ValueTypeNames.Float)
                shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).ConnectToSource(alpha)
                shader.CreateInput("opacityThreshold", Sdf.ValueTypeNames.Float).Set(0.5)
        else:
            shader.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(
                Gf.Vec3f(*(hex_to_linear(color) if linear else hex_to_rgb(color))))
        if not opacity_from_texture and opacity < 1.0:
            shader.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(float(opacity))
        out = shader.CreateOutput("surface", Sdf.ValueTypeNames.Token)
        mat.CreateSurfaceOutput().ConnectToSource(out)
        self.cache[name] = mat
        return mat

    def color(self, hex_color, roughness=0.5, metallic=0.0, clearcoat=0.0):
        """Plain coloured material, shared by every prim with the same finish."""
        key = f"C_{hex_color.lstrip('#')}_r{int(roughness * 100)}_m{int(metallic * 100)}_c{int(clearcoat * 100)}"
        return self.make(key, color=hex_color, roughness=roughness, metallic=metallic, clearcoat=clearcoat)


def bind(prim, material) -> None:
    UsdShade.MaterialBindingAPI.Apply(prim).Bind(material)
