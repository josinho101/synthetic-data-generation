"""Photometry: target illuminance (lux) -> luminance (nits) of the ceiling RectLights.

Direct illuminance at a floor point p from a Lambertian rectangular emitter of luminance L facing down:

    E(p) = L * sum_over_patches( cos(theta_e) * cos(theta_r) / d^2 * dA )

The panel is split into small patches (numerical integration, exact in the limit). The light that bounces
off walls / ceiling is approximated by `indirect_gain`; `lux_calibration` corrects the remaining difference
to the renderer (measured once in Isaac Sim). UsdLux RectLight (normalize = false): emitted luminance in nits
= intensity * 2^exposure, so the solved L is written as `intensity` with exposure 0.
"""

import numpy as np


def unit_illuminance(points: np.ndarray, panels: list, height: float, subdiv: int = 8) -> np.ndarray:
    """Direct illuminance (lux) at `points` (N x 2, on the work plane z = 0) per 1 nit of panel luminance.

    `panels`: [{"center": [x, y], "size_m": [sx, sy]}], emitting downwards from z = `height` above the plane.
    """
    total = np.zeros(len(points))
    for panel in panels:
        (cx, cy), (sx, sy) = panel["center"], panel["size_m"]
        u = (np.arange(subdiv) + 0.5) / subdiv - 0.5
        px, py = np.meshgrid(cx + u * sx, cy + u * sy, indexing="ij")
        patch_area = sx * sy / subdiv ** 2
        dx = px.reshape(1, -1) - points[:, 0:1]
        dy = py.reshape(1, -1) - points[:, 1:2]
        d2 = dx * dx + dy * dy + height * height
        cos2 = (height * height) / d2              # cos(theta_e) * cos(theta_r) for parallel planes
        total += (cos2 / d2).sum(axis=1) * patch_area
    return total


def lamp_illuminance(points: np.ndarray, lamps: list) -> np.ndarray:
    """Like unit_illuminance for small aimed lamps [{"position": [x, y, z], "target": [x, y, z], "size_m": s}]: the
    emitter is tilted towards its target (Lambertian, treated as a point: the size is small against the distance)."""
    total = np.zeros(len(points))
    for lamp in lamps:
        eye = np.asarray(lamp["position"], float)
        axis = np.asarray(lamp["target"], float) - eye
        axis /= np.linalg.norm(axis)
        d = np.concatenate([points, np.zeros((len(points), 1))], axis=1) - eye
        r2 = (d * d).sum(axis=1)
        dist = np.sqrt(r2)
        total += np.clip(d @ axis / dist, 0.0, None) * (eye[2] / dist) / r2 * lamp["size_m"] ** 2
    return total


def spread_order(centers, start) -> list:
    """Indices of `centers` from the one nearest to `start`, then always the one farthest from those already taken
    (so any number of switched-on panels stays spread over the room)."""
    c = np.asarray(centers, float)
    order = [int(np.argmin(((c - np.asarray(start, float)) ** 2).sum(axis=1)))]
    while len(order) < len(c):
        gap = np.min(((c[:, None] - c[order][None]) ** 2).sum(axis=2), axis=1)
        gap[order] = -1.0
        order.append(int(np.argmax(gap)))
    return order


def directional_lamps(spec: dict, cfg: dict) -> list:
    """Aimed ceiling lamps around the exam position (lighting.directional), pointing at the patient."""
    c, lay = cfg["lighting"]["directional"], spec["layout"]
    L, W = spec["footprint_m"]
    sx, sy = lay["marker"]["stand_point"]
    n = lay["equipment"]["detector"]["normal"]
    out = []
    for k, (door, tube) in enumerate(c["offsets_m"]):
        x, y = min(max(sx - door, 0.3), L - 0.3), min(max(sy + n[1] * tube, 0.3), W - 0.3)
        out.append({"name": f"Lamp_{k + 1:02d}", "position": [round(x, 4), round(y, 4), round(spec["ceiling_height_m"] - 0.09, 4)],
                    "target": [sx, sy, float(c["target_height_m"])], "size_m": float(c["lamp_size_m"])})
    return out


def floor_grid(region, grid_m: float, exclude=None) -> np.ndarray:
    """Grid points (cell centres) inside region [x0, y0, x1, y1], optionally minus an excluded rect."""
    x0, y0, x1, y1 = region
    xs = np.arange(x0 + grid_m / 2, x1, grid_m)
    ys = np.arange(y0 + grid_m / 2, y1, grid_m)
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    pts = np.stack([X.ravel(), Y.ravel()], axis=1)
    if exclude is not None:
        ex0, ey0, ex1, ey1 = exclude
        keep = ~((pts[:, 0] >= ex0) & (pts[:, 0] <= ex1) & (pts[:, 1] >= ey0) & (pts[:, 1] <= ey1))
        pts = pts[keep]
    return pts


def solve_luminance(target_lux: float, points, panels, height, indirect_gain=1.0, calibration=1.0) -> dict:
    """Panel luminance giving mean illuminance = target over `points`, plus the achieved statistics."""
    unit = unit_illuminance(points, panels, height)
    mean_unit = float(unit.mean())
    luminance = target_lux / (mean_unit * indirect_gain * calibration)
    direct = unit * luminance
    total = direct * indirect_gain
    return {"luminance_nits": luminance, "target_lux": target_lux,
            "direct_lux_mean": float(direct.mean()), "direct_lux_min": float(direct.min()),
            "direct_lux_max": float(direct.max()), "estimated_lux_mean": float(total.mean()),
            "estimated_lux_min": float(total.min()), "estimated_lux_max": float(total.max()),
            "uniformity_min_over_mean": float(direct.min() / direct.mean()),
            "indirect_gain": indirect_gain, "lux_calibration": calibration, "grid_points": int(len(points))}


def room_lighting(spec: dict, cfg: dict) -> dict:
    """Luminance of the exam-room panels and of the changing-room panel for one room."""
    light = cfg["lighting"]
    lay = spec["layout"]
    L, W = spec["footprint_m"]
    height = spec["ceiling_height_m"] - light.get("workplane_height_m", 0.0)
    exam_panels = [p for p in lay["panels"] if p["zone"] == "exam"]
    changing = [p for p in lay["panels"] if p["zone"] == "changing"]
    block = lay["changing_room"]["block"]
    exam_pts = floor_grid([0, 0, L, W], light["grid_m"], exclude=block)
    kind, level = spec["lighting_type"], spec["contrast"]
    value = float(light["contrast"][kind][level])
    share = value if kind == "directional" else 0.0          # part of the light that comes from the aimed lamps
    order = spread_order([p["center"] for p in exam_panels], lay["marker"]["stand_point"])
    n_on = len(order) if kind == "directional" else max(1, round(value * len(order)))
    on = [exam_panels[i] for i in sorted(order[:n_on])]
    gain, cal = light["indirect_gain"], light["lux_calibration"]
    target = spec["lux_target"]
    exam = {"target_lux": target, "lighting_type": kind, "contrast": level, "panels_on": [p["name"] for p in on],
            "lamp_share": share, "indirect_gain": gain, "lux_calibration": cal, "grid_points": int(len(exam_pts))}
    unit = unit_illuminance(exam_pts, on, height)
    exam["luminance_nits"] = target * (1.0 - share) / (float(unit.mean()) * gain * cal)
    direct = unit * exam["luminance_nits"]
    exam["lamps"] = []
    if share > 0:
        lamps = directional_lamps(spec, cfg)
        lamp_unit = lamp_illuminance(exam_pts, lamps)
        nits = target * share / (float(lamp_unit.mean()) * gain * cal)
        exam["lamps"] = [dict(l, luminance_nits=nits) for l in lamps]
        direct = direct + lamp_unit * nits
    # panel luminance that would reach the target with every panel on and no lamps (reference for the corridor light)
    exam["all_panels_nits"] = target / (float(unit_illuminance(exam_pts, exam_panels, height).mean()) * gain * cal)
    total = direct * gain
    exam.update({f"direct_lux_{k}": float(getattr(direct, k)()) for k in ("mean", "min", "max")})
    exam.update({f"estimated_lux_{k}": float(getattr(total, k)()) for k in ("mean", "min", "max")})
    exam["uniformity_min_over_mean"] = float(direct.min() / direct.mean())
    ch_pts = floor_grid(lay["changing_room"]["interior"], min(light["grid_m"], 0.1))
    ch = solve_luminance(spec["changing_lux_target"], ch_pts, changing, height,
                         light["indirect_gain"], light["lux_calibration"])
    return {"exam": exam, "changing": ch, "cct_k": spec["cct_k"], "cct_class": spec["cct_class"]}
