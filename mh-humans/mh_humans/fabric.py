"""Fabric surface of the garments, generated (no texture downloads): configs/metahuman.yaml materials.fabric.

The exported outfits had one constant roughness and no weave, which reads as plastic. Added here, in the garment's own UV layout
at real-world size (mm per pixel from the mesh):
  * weave: the thread relief of a jersey knit or a twill, as a height field -> normal map detail;
  * creases: soft, wide, low relief of worn cloth (centimetres), which is what the far cameras can resolve;
  * roughness: the outfit's own roughness (ORM map, green) varied with the same relief;
  * colour: slightly darker in the hollows, uneven dye.
All fields tile over the texture, so wrapped UVs show no seam."""

import numpy as np


def mm_per_uv(points_cm, counts, indices, uv) -> float:
    """Real length (mm) of one UV unit, from the summed areas of the faces. uv per face corner or per vertex."""
    counts, indices = np.asarray(counts), np.asarray(indices)
    s = np.r_[0, np.cumsum(counts)[:-1]]
    c = np.stack([s, s + 1, s + 2], 1)
    P = np.asarray(points_cm, float)[indices[c]]
    uv = np.asarray(uv, float)
    T = uv[c] if len(uv) == len(indices) else uv[indices[c]]
    a = np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1).sum()
    u, v = T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]
    b = np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]).sum()
    if b <= 0:
        raise ValueError("garment without UV area")
    return 10.0 * float(np.sqrt(a / b))


def _noise(n: int, period_px: float, rng) -> np.ndarray:
    """Tileable smooth noise, about unit variance, with features of period_px."""
    f = np.fft.rfft2(rng.standard_normal((n, n)))
    k = np.hypot(np.fft.fftfreq(n)[:, None], np.fft.rfftfreq(n)[None])
    f *= np.exp(-0.5 * ((k * period_px - 1.0) / 0.45) ** 2)
    x = np.fft.irfft2(f, (n, n))
    return x / max(float(x.std()), 1e-9)


def weave_height(n: int, mm_per_px: float, kind: str, period_mm: float, rng) -> np.ndarray:
    """Height field (-1 .. 1) of a fabric; whole repeats over the texture. Threads are at least 4 px wide."""
    reps = max(1, int(round(n / max(period_mm / mm_per_px, 4.0))))
    y, x = np.mgrid[0:n, 0:n].astype(np.float32) / n
    if kind == "jersey":                                          # columns of V-shaped stitches
        col = x * reps
        v = np.abs((col % 1.0) - 0.5) * 2.0
        h = np.sin(2 * np.pi * (y * reps * 1.0 + 0.5 * v)) * 0.5 + np.cos(2 * np.pi * col) * 0.5
    elif kind == "twill":                                         # diagonal ribs crossed by the warp
        h = 0.8 * np.sin(2 * np.pi * (x + y) * reps) + 0.2 * np.sin(2 * np.pi * x * 2 * reps)
    else:
        raise ValueError(f"unknown fabric {kind!r} (jersey, twill)")
    return h * (1.0 + 0.25 * _noise(n, 24.0, rng))                # uneven yarn


def apply(normal, color, rough, mm_per_px: float, cfg: dict, seed: int):
    """(normal [n, n, 3] 0..1 DirectX, colour [n, n, 3] 0..1 or None, roughness [n, n] or None) -> the same with the fabric."""
    n = normal.shape[0]
    rng = np.random.default_rng(seed)
    weave = weave_height(n, mm_per_px, cfg.get("kind", "jersey"), float(cfg.get("period_mm", 2.4)), rng)
    crease = sum(_noise(n, mm / mm_per_px, rng) * w for mm, w in zip(cfg.get("crease_mm", [18, 45]), (0.5, 1.0)))
    crease = np.tanh(crease) / 1.2
    h = float(cfg.get("weave_mm", 0.10)) * weave + float(cfg.get("crease_mm_height", 0.5)) * crease
    gx = (np.roll(h, -1, 1) - np.roll(h, 1, 1)) / (2 * mm_per_px)
    gy = (np.roll(h, -1, 0) - np.roll(h, 1, 0)) / (2 * mm_per_px)
    v = normal[..., :3] * 2.0 - 1.0
    z = np.maximum(v[..., 2], 0.05)
    out = np.stack([v[..., 0] / z - gx, v[..., 1] / z - gy, np.ones_like(z)], -1)     # slopes add (green down: DirectX)
    out /= np.linalg.norm(out, axis=-1, keepdims=True)
    base = rough if rough is not None else np.full((n, n), float(cfg.get("roughness", 0.8)), np.float32)
    vary = float(cfg.get("roughness_vary", 0.06))
    r = np.clip(base - vary * (0.5 * weave + crease), 0.35, 1.0)  # raised threads are rubbed smoother
    c = None
    if color is not None:
        shade = 1.0 + float(cfg.get("color_vary", 0.05)) * (0.6 * weave + 0.4 * _noise(n, 12.0, rng))
        c = np.clip(color * shade[..., None], 0, 1)
    return out * 0.5 + 0.5, c, r
