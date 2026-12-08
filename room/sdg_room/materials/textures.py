"""Procedural, tileable textures (numpy + Pillow). Every generator returns the texture's physical size (m)
so meshes can be given UVs in texture repeats."""

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ..sampling.distributions import hex_to_rgb


def _periodic_noise(res: int, seed: int, cutoff: float) -> np.ndarray:
    """Tileable noise in [-1, 1]: white noise low-pass filtered in the frequency domain (FFT => periodic)."""
    rng = np.random.default_rng(seed)
    white = rng.standard_normal((res, res))
    f = np.fft.fftfreq(res)
    fx, fy = np.meshgrid(f, f, indexing="ij")
    filt = np.exp(-(fx ** 2 + fy ** 2) / (2 * cutoff ** 2))
    noise = np.real(np.fft.ifft2(np.fft.fft2(white) * filt))
    return noise / (np.abs(noise).max() + 1e-12)


def _save(arr: np.ndarray, path) -> None:
    Image.fromarray(np.clip(arr * 255.0, 0, 255).astype(np.uint8)).save(path)


def _base(res, color):
    return np.ones((res, res, 3)) * np.array(hex_to_rgb(color))[None, None, :]


def vinyl(path, color, speckle, seed, res=1024, size_m=1.0) -> float:
    img = _base(res, color)
    cloud = _periodic_noise(res, seed, 0.01) * 0.04
    rng = np.random.default_rng(seed + 1)
    dots = rng.random((res, res))
    flecks = np.where(dots > 0.985, rng.uniform(-1, 1, (res, res)) * speckle * 4, 0.0)
    fine = _periodic_noise(res, seed + 2, 0.25) * speckle
    img = img * (1 + cloud + fine)[..., None] + flecks[..., None]
    _save(img, path)
    return size_m


def tiles(path, color, grout_color, tile_m, seed, res=1024, n=4, grout_m=0.004, variation=0.04) -> float:
    """n x n tiles with grout lines and slight per-tile shade variation."""
    size_m = n * tile_m
    img = _base(res, color)
    rng = np.random.default_rng(seed)
    px = res / n
    shade = rng.uniform(-variation, variation, (n, n))
    idx = (np.arange(res) / px).astype(int).clip(0, n - 1)
    img *= (1 + shade[idx][:, idx])[..., None]
    img *= (1 + _periodic_noise(res, seed + 3, 0.2) * 0.02)[..., None]
    g = max(1, int(round(grout_m / size_m * res / 2)))
    grout = np.zeros(res, dtype=bool)
    for k in range(n):
        c = int(round(k * px))
        grout[np.arange(c - g, c + g) % res] = True
    mask = grout[:, None] | grout[None, :]
    img[mask] = np.array(hex_to_rgb(grout_color))
    _save(img, path)
    return size_m


def concrete(path, color, seed, res=1024, size_m=2.0) -> float:
    img = _base(res, color)
    shade = (_periodic_noise(res, seed, 0.004) * 0.10 + _periodic_noise(res, seed + 1, 0.03) * 0.05 +
             _periodic_noise(res, seed + 2, 0.3) * 0.03)
    rng = np.random.default_rng(seed + 4)
    pores = np.where(rng.random((res, res)) > 0.997, -0.25, 0.0)
    img = img * (1 + shade + pores)[..., None]
    _save(img, path)
    return size_m


def ceiling_grid(path, color, tbar_color, grid_m, seed, res=512, n=2) -> float:
    size_m = n * grid_m
    img = _base(res, color)
    rng = np.random.default_rng(seed)
    img *= (1 + np.where(rng.random((res, res)) > 0.6, -0.04, 0.0) + _periodic_noise(res, seed, 0.2) * 0.02)[..., None]
    g = max(2, int(round(0.012 / size_m * res)))
    bar = np.zeros(res, dtype=bool)
    for k in range(n):
        c = int(round(k * res / n))
        bar[np.arange(c - g, c + g) % res] = True
    img[bar[:, None] | bar[None, :]] = np.array(hex_to_rgb(tbar_color))
    _save(img, path)
    return size_m


def detector_front(path, color, face_m, active_m, chambers=3, res=1024) -> None:
    """Front of the PACE ET detector housing: outline of the detector, three AEC chambers and the centre cross."""
    w, h = face_m
    img = Image.new("RGB", (res, int(res * h / w)), tuple(int(c * 255) for c in hex_to_rgb(color)))
    d = ImageDraw.Draw(img)
    s = img.width / w
    cx, cy = img.width / 2, img.height / 2
    line, thin = (74, 80, 88), max(2, res // 420)
    aw, ah = active_m[0] / 2 * s, active_m[1] / 2 * s
    d.rectangle([cx - aw, cy - ah, cx + aw, cy + ah], outline=line, width=max(3, res // 280))
    for sgn in (-1, 1):                                  # centre marks on the outline
        d.line([cx + sgn * aw, cy, cx + sgn * (aw - 0.018 * s), cy], fill=line, width=thin)
        d.line([cx, cy + sgn * ah, cx, cy + sgn * (ah - 0.018 * s)], fill=line, width=thin)
    for px, py in [(0.0, 0.0), (-0.073, -0.065), (0.073, -0.065)][:chambers]:
        x, y = cx + px * s, cy + py * s
        d.rectangle([x - 0.0275 * s, y - 0.048 * s, x + 0.0275 * s, y + 0.048 * s], outline=line, width=thin)
    c = 0.011 * s
    d.line([cx - c, cy, cx + c, cy], fill=line, width=thin + 1)
    d.line([cx, cy - c, cx, cy + c], fill=line, width=thin + 1)
    img.save(path)


def _font(size, bold=False):
    for name in (("DejaVuSans-Bold.ttf", "DejaVuSans.ttf") if bold else ("DejaVuSans.ttf",)):
        for base in ("", "/usr/share/fonts/truetype/dejavu/"):
            try:
                return ImageFont.truetype(base + name, size)
            except OSError:
                continue
    return ImageFont.load_default()


def badge(path, logo, background, res=1024) -> float:
    """Logo (PNG with transparency) centred on a plate. Returns the plate's width / height."""
    with Image.open(logo) as src:
        mark = src.convert("RGBA")
    w = int(res * 0.84)
    mark = mark.resize((w, max(1, round(w * mark.height / mark.width))), Image.LANCZOS)
    pad = (res - w) // 2
    img = Image.new("RGBA", (res, mark.height + 2 * pad), tuple(int(c * 255) for c in hex_to_rgb(background)) + (255,))
    img.alpha_composite(mark, (pad, pad))
    img.convert("RGB").save(path)
    return img.width / img.height


def vent(path, background, hole, res=512) -> None:
    """Perforated sheet."""
    img = Image.new("RGB", (res, res // 2), tuple(int(c * 255) for c in hex_to_rgb(background)))
    d = ImageDraw.Draw(img)
    fill, step = tuple(int(c * 255) for c in hex_to_rgb(hole)), 16
    for j, y in enumerate(range(step, img.height - step // 2, step)):
        for x in range(step + (j % 2) * step // 2, img.width - step // 2, step):
            d.ellipse([x - 4, y - 4, x + 4, y + 4], fill=fill)
    img.save(path)


def console_screen(path, res=1024) -> None:
    """Touch console of the tube head (portrait): exam list, technique values and positioning read-outs."""
    w, h = int(res * 168 / 258), res
    img = Image.new("RGB", (w, h), (18, 21, 26))
    d = ImageDraw.Draw(img)
    f, m, b = _font(h // 46), _font(h // 34), _font(h // 22, True)
    d.rectangle([0, 0, w, h * 0.075], fill=(44, 49, 57))
    d.text((w * 0.05, h * 0.038), "CHEST", fill=(235, 238, 242), font=m, anchor="lm")
    for k, (name, fill) in enumerate((("PA", (38, 100, 200)), ("LLAT", (205, 216, 230)), ("RLAT", (205, 216, 230)))):
        y = h * (0.09 + 0.055 * k)
        d.rectangle([w * 0.04, y, w * 0.96, y + h * 0.05], fill=fill)
        d.text((w * 0.08, y + h * 0.025), name, fill=(255, 255, 255) if k == 0 else (30, 40, 55), font=f, anchor="lm")
    for k, (val, unit) in enumerate((("120", "kV"), ("320", "mA"), ("2.5", "mAs"), ("180", "SID cm"))):
        x, y = w * (0.06 + 0.46 * (k % 2)), h * (0.30 + 0.13 * (k // 2))
        d.rounded_rectangle([x, y, x + w * 0.42, y + h * 0.105], 12, fill=(34, 39, 47), outline=(70, 78, 90), width=2)
        d.text((x + w * 0.21, y + h * 0.043), val, fill=(132, 190, 255), font=b, anchor="mm")
        d.text((x + w * 0.21, y + h * 0.083), unit, fill=(170, 178, 190), font=f, anchor="mm")
    for k in range(8):
        x, y = w * (0.06 + 0.23 * (k % 4)), h * (0.60 + 0.105 * (k // 4))
        d.rounded_rectangle([x, y, x + w * 0.19, y + h * 0.085], 10, fill=(38, 100, 200) if k == 1 else (46, 52, 62))
        d.ellipse([x + w * 0.06, y + h * 0.022, x + w * 0.13, y + h * 0.065], outline=(215, 220, 228), width=3)
    d.rectangle([0, h * 0.84, w, h], fill=(30, 34, 41))
    d.text((w * 0.05, h * 0.885), "0.0 deg", fill=(140, 220, 120), font=m, anchor="lm")
    d.text((w * 0.05, h * 0.945), "35 x 43 cm", fill=(140, 220, 120), font=m, anchor="lm")
    d.rounded_rectangle([w * 0.62, h * 0.87, w * 0.95, h * 0.965], 14, fill=(46, 140, 70))
    d.text((w * 0.785, h * 0.917), "READY", fill=(255, 255, 255), font=f, anchor="mm")
    img.save(path)


def checkin_screen(path, res=1024) -> None:
    """Exam check-in monitor."""
    w, h = res, int(res * 0.58)
    img = Image.new("RGB", (w, h), (238, 240, 245))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w, h * 0.17], fill=(74, 48, 130))
    d.text((w * 0.05, h * 0.085), "Exam check-in", fill=(255, 255, 255), font=_font(h // 12, True), anchor="lm")
    for k, text in enumerate(("1   Confirm your name", "2   Remove metal objects", "3   Walk to the floor marker")):
        y = h * (0.27 + 0.16 * k)
        d.rounded_rectangle([w * 0.05, y, w * 0.95, y + h * 0.125], 14, fill=(255, 255, 255), outline=(190, 194, 206), width=2)
        d.text((w * 0.09, y + h * 0.063), text, fill=(50, 54, 66), font=_font(h // 17), anchor="lm")
    d.rounded_rectangle([w * 0.34, h * 0.80, w * 0.66, h * 0.93], 24, fill=(74, 48, 130))
    d.text((w * 0.5, h * 0.865), "Start", fill=(255, 255, 255), font=_font(h // 15, True), anchor="mm")
    img.save(path)


def positioning_screen(path, res=1024) -> None:
    """Autonomous monitor: shows the patient where and how to stand."""
    w, h = res, int(res * 0.58)
    img = Image.new("RGB", (w, h), (24, 28, 38))
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, w, h * 0.15], fill=(74, 48, 130))
    d.text((w * 0.04, h * 0.075), "Face the detector", fill=(255, 255, 255), font=_font(h // 13, True), anchor="lm")
    cx, fig = w * 0.30, (150, 168, 200)
    d.ellipse([cx - h * 0.055, h * 0.22, cx + h * 0.055, h * 0.35], fill=fig)
    d.rounded_rectangle([cx - h * 0.11, h * 0.37, cx + h * 0.11, h * 0.65], 30, fill=fig)
    for sgn in (-1, 1):
        d.rounded_rectangle([cx + sgn * h * 0.055 - h * 0.042, h * 0.63, cx + sgn * h * 0.055 + h * 0.042, h * 0.92], 16, fill=fig)
        d.line([(cx + sgn * h * 0.10, h * 0.40), (cx + sgn * h * 0.21, h * 0.51), (cx + sgn * h * 0.11, h * 0.61)], fill=fig, width=h // 20, joint="curve")
    d.rectangle([cx - h * 0.15, h * 0.36, cx + h * 0.15, h * 0.62], outline=(250, 190, 60), width=5)
    for k, text in enumerate(("Chest against the panel", "Hands on your hips", "Hold still")):
        y = h * (0.32 + 0.17 * k)
        d.ellipse([w * 0.53, y - h * 0.03, w * 0.53 + h * 0.06, y + h * 0.03], fill=(90, 190, 120))
        d.text((w * 0.59, y), text, fill=(225, 230, 240), font=_font(h // 19), anchor="lm")
    img.save(path)


def footprints(path, color, size_m=(0.50, 0.40), spacing=0.24, res=512) -> None:
    """RGBA decal: two foot outlines, toes pointing to the bottom edge of the image (local -Y)."""
    w, h = size_m
    img = Image.new("RGBA", (res, int(res * h / w)), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    s = img.width / w
    rgba = tuple(int(c * 255) for c in hex_to_rgb(color)) + (255,)
    cy = img.height / 2
    for side in (-1, 1):
        cx = img.width / 2 + side * spacing / 2 * s
        fw, fl = 0.095 * s, 0.25 * s
        d.ellipse([cx - fw / 2, cy - fl / 2 + 0.04 * s, cx + fw / 2, cy + fl / 2], fill=rgba)        # sole
        d.ellipse([cx - fw * 0.42, cy - fl / 2 + 0.01 * s, cx + fw * 0.42, cy - fl / 2 + 0.09 * s], fill=rgba)   # heel
        for k, (dx, r) in enumerate(((-0.030, 0.016), (-0.010, 0.013), (0.008, 0.012), (0.024, 0.011), (0.037, 0.009))):
            tx = cx + side * dx * s
            ty = cy + fl / 2 + 0.018 * s
            d.ellipse([tx - r * s, ty - r * s, tx + r * s, ty + r * s], fill=rgba)
    img.save(path)
