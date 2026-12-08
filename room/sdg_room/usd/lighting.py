"""Ceiling lights: UsdLux RectLight (diffuse, facing down) + emissive diffuser mesh per panel; panels that are switched
off keep only their mesh. Directional light: small aimed ceiling lamps (RectLight in a round fixture)."""

import math

from pxr import Gf, UsdGeom, UsdLux

from .cameras import look_at_matrix
from .stage import set_custom


def blackbody_rgb(kelvin: float):
    """Approximate sRGB of a black body (Tanner Helland fit), normalised to max 1 (diffuser tint only)."""
    t = kelvin / 100.0
    r = 255.0 if t <= 66 else 329.698727446 * ((t - 60) ** -0.1332047592)
    g = (99.4708025861 * math.log(t) - 161.1195681661) if t <= 66 else 288.1221695283 * ((t - 60) ** -0.0755148492)
    b = 255.0 if t >= 66 else (0.0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307)
    rgb = [min(max(v, 0.0), 255.0) / 255.0 for v in (r, g, b)]
    m = max(rgb)
    return [v / m for v in rgb]


def _rect_light(ctx, path, sx, sy, nits, cct_k):
    light = UsdLux.RectLight.Define(ctx.stage, path)
    light.CreateWidthAttr().Set(float(sx))
    light.CreateHeightAttr().Set(float(sy))
    light.CreateIntensityAttr().Set(float(nits))
    light.CreateExposureAttr().Set(0.0)
    light.CreateNormalizeAttr().Set(False)
    light.CreateColorAttr().Set(Gf.Vec3f(1.0, 1.0, 1.0))
    light.CreateEnableColorTemperatureAttr().Set(True)
    light.CreateColorTemperatureAttr().Set(float(cct_k))
    light.CreateDiffuseAttr().Set(1.0)
    light.CreateSpecularAttr().Set(1.0)
    return light


def build_lights(ctx, photometry: dict):
    spec, lay = ctx.spec, ctx.spec["layout"]
    H = spec["ceiling_height_m"]
    light_cfg = ctx.cfg["lighting"]
    tint = blackbody_rgb(spec["cct_k"])
    emissive = [c * light_cfg["panels"]["diffuser_emissive"] for c in tint]
    diffuser = ctx.looks.make("PanelDiffuser", color="#f4f4f4", roughness=0.6, emissive=emissive)
    diffuser_off = ctx.looks.color("#dcdcd8", 0.6)
    frame = ctx.looks.color("#e4e4e0", 0.5)
    panels_on = set(photometry["exam"]["panels_on"])
    grp = ctx.group(f"{ctx.root}/Lights")
    g = str(grp.GetPath())
    paths = []
    for panel in lay["panels"]:
        (x, y), (sx, sy) = panel["center"], panel["size_m"]
        zone = photometry["exam"] if panel["zone"] == "exam" else photometry["changing"]
        pg = ctx.group(f"{g}/{panel['name']}", translate=(x, y, H), label="light_panel")
        pp = str(pg.GetPath())
        ctx.box(pp, "Frame", (sx + 0.03, sy + 0.03, 0.012), (0, 0, -0.006), frame, collide=False)
        on = panel["zone"] != "exam" or panel["name"] in panels_on
        ctx.box(pp, "Diffuser", (sx, sy, 0.004), (0, 0, -0.014), diffuser if on else diffuser_off, collide=False)
        if not on:
            continue
        light = _rect_light(ctx, f"{pp}/RectLight", sx, sy, zone["luminance_nits"], spec["cct_k"])
        UsdGeom.Xformable(light).AddTranslateOp().Set(Gf.Vec3d(0, 0, -0.017))     # just below the diffuser, emits along -Z
        set_custom(light.GetPrim(), "target_lux", float(zone["target_lux"]))
        paths.append(str(light.GetPath()))
    for lamp in photometry["exam"]["lamps"]:
        lg = ctx.group(f"{g}/{lamp['name']}", label="light_panel")
        lp, s = str(lg.GetPath()), lamp["size_m"]
        x, y, z = lamp["position"]
        ctx.cyl(lp, "Stem", 0.012, H - z, "z", (x, y, (H + z) / 2), frame, collide=False)
        ctx.cyl(lp, "Rose", 0.045, 0.012, "z", (x, y, H - 0.006), frame, collide=False)
        head = UsdGeom.Xform.Define(ctx.stage, f"{lp}/Head")                      # local -Z = light direction
        head.AddTransformOp().Set(look_at_matrix(lamp["position"], lamp["target"]))
        ctx.cyl(f"{lp}/Head", "Housing", s * 0.75, 0.07, "z", (0, 0, 0.036), frame, collide=False)
        ctx.box(f"{lp}/Head", "Lens", (s, s, 0.004), (0, 0, -0.001), diffuser, collide=False)
        light = _rect_light(ctx, f"{lp}/Head/RectLight", s, s, lamp["luminance_nits"], spec["cct_k"])
        UsdGeom.Xformable(light).AddTranslateOp().Set(Gf.Vec3d(0, 0, -0.006))
        set_custom(light.GetPrim(), "directional", True)
        paths.append(str(light.GetPath()))
    dome = float(light_cfg.get("ambient_dome", 0.0))
    if dome > 0:
        d = UsdLux.DomeLight.Define(ctx.stage, f"{g}/Ambient")
        d.CreateIntensityAttr().Set(dome)
        d.CreateEnableColorTemperatureAttr().Set(True)
        d.CreateColorTemperatureAttr().Set(float(spec["cct_k"]))
        paths.append(str(d.GetPath()))
    return paths
