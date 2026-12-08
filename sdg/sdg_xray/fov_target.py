"""Target of the collimator light field: crosshair, centre ring and laser line, as they fall on the patient (numpy only).

The field light's IES profile cannot hold lines of a few millimetres. A real collimator projects them from the source, so
here rays go out from the focal spot through the pattern; each stops at the first surface it meets (patient, detector, wall
stand) and the hits are joined to thin ribbons just above that surface. Computed per frame: the lines follow the body.

Beam frame of the pattern: u = right, v = up (seen from the source), both as tangents (offset / distance from the source)."""

import math

import numpy as np

DEFAULTS = {"enabled": True, "line_cm": 0.45, "ring_cm": 5.0, "color": [0.015, 0.015, 0.02], "laser": True, "laser_line_cm": 0.25,
            "laser_color": [1.0, 0.05, 0.05], "laser_glow": 6.0, "laser_width_share": 1.25, "laser_offset_cm": 0.8,
            "spacing_cm": 0.4, "lift_cm": 0.15}


def pattern(field_cm, sid_m: float, cfg: dict = None) -> dict:
    """{"lines": [...], "laser": [...]}: polylines of (u, v) tangents. Sizes are given at the SID, like field_cm."""
    c = {**DEFAULTS, **(cfg or {})}
    at = lambda cm: cm / 100.0 / sid_m     # noqa: E731
    w, h, r = at(field_cm[0] / 2), at(field_cm[1] / 2), at(c["ring_cm"])
    step = at(c["spacing_cm"])

    def line(a, b):
        a, b = np.array(a, float), np.array(b, float)
        n = max(2, int(math.ceil(np.linalg.norm(b - a) / step)) + 1)
        return a + (b - a) * np.linspace(0, 1, n)[:, None]
    lines = [line((-w, 0), (w, 0)), line((0, -h), (0, h))]
    if r > 0:
        t = np.linspace(0, 2 * math.pi, max(24, int(2 * math.pi * r / step)) + 1)
        lines.append(np.stack([r * np.cos(t), r * np.sin(t)], 1))
    out = {"lines": lines, "laser": []}
    if c["laser"]:
        x, y = w * c["laser_width_share"], at(c["laser_offset_cm"])
        out["laser"] = [line((-x, y), (x, y))]
    return out


def triangles(points, counts, indices) -> np.ndarray:
    """Corners [T, 3, 3] of a mesh, polygons as fans."""
    counts, indices = np.asarray(counts, int), np.asarray(indices, int)
    first = np.r_[0, np.cumsum(counts)[:-1]]
    out = []
    for k in range(1, int(counts.max(initial=2)) - 1):
        s = first[counts > k + 1]
        out.append(np.stack([indices[s], indices[s + k], indices[s + k + 1]], 1))
    return np.asarray(points, float)[np.concatenate(out)] if out else np.zeros((0, 3, 3))


def cast(tangents, tris, origin, axes) -> np.ndarray:
    """Distance along the beam axis [N] of the first hit of each ray (inf = none). axes: rows right, up, beam."""
    uv = np.asarray(tangents, float)
    local = (np.asarray(tris, float) - origin) @ np.asarray(axes, float).T
    z = local[..., 2]
    local = local[(z > 0.05).all(1)]
    best = np.full(len(uv), np.inf)
    if not len(local):
        return best
    p = local[..., :2] / local[..., 2:]                           # a ray is a point, a triangle stays a triangle
    lo, hi = p.min(1), p.max(1)
    keep = ((hi >= uv.min(0)) & (lo <= uv.max(0))).all(1)
    p, lo, hi, inv = p[keep], lo[keep], hi[keep], 1.0 / local[keep][..., 2]
    if not len(p):
        return best
    for i in range(0, len(uv), 64):
        q = uv[i:i + 64, None]
        r, t = np.nonzero(((q >= lo) & (q <= hi)).all(2))
        a, b, c = p[t, 0], p[t, 1], p[t, 2]
        x = uv[i + r]
        cr = lambda m, n: m[:, 0] * n[:, 1] - m[:, 1] * n[:, 0]     # noqa: E731
        area = cr(b - a, c - a)
        ok = np.abs(area) > 1e-14
        area = np.where(ok, area, 1.0)
        wb, wc = cr(x - a, c - a) / area, cr(b - a, x - a) / area
        wa = 1.0 - wb - wc
        ok &= (wa >= -1e-9) & (wb >= -1e-9) & (wc >= -1e-9)
        depth = 1.0 / np.maximum(wa * inv[t, 0] + wb * inv[t, 1] + wc * inv[t, 2], 1e-9)     # 1/z is linear on the plane
        np.minimum.at(best, i + r[ok], depth[ok])
    return best


def ribbon(line, depth, width_m: float, lift_m: float, origin, axes, jump_m: float = 0.03) -> np.ndarray:
    """Quad strip [4 (N - 1), 3] along the hits of one polyline; a segment without a hit or over an edge in depth has no
    size, so the number of points never changes."""
    uv, depth = np.asarray(line, float), np.asarray(depth, float)
    ok = np.isfinite(depth)
    z = np.where(ok, depth, 1.0)
    rays = np.c_[uv, np.ones(len(uv))]
    local = rays * z[:, None]
    local -= rays / np.linalg.norm(rays, axis=1, keepdims=True) * lift_m        # towards the source
    along = np.gradient(uv, axis=0)
    along /= np.maximum(np.linalg.norm(along, axis=1, keepdims=True), 1e-12)
    side = np.c_[-along[:, 1], along[:, 0], np.zeros(len(uv))] * width_m / 2
    a, b = local - side, local + side
    quads = np.stack([a[:-1], a[1:], b[1:], b[:-1]], 1)
    cut = ~(ok[:-1] & ok[1:]) | (np.abs(np.diff(z)) > jump_m)
    quads[cut] = quads[cut][:, :1]
    return quads.reshape(-1, 3) @ np.asarray(axes, float) + origin
