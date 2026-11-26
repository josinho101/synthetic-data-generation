"""mpfb-sampled identity spec (sdg_humans.sampling.build_specs / an mpfb manifest entry) -> parametric MetaHuman make
spec (configs/metahuman.yaml): sampled face, body constraints, skin, hair, eyebrows, outfit, card colour.
No preset character is used: every human is a new default character shaped by these parameters."""

import json
import random
from functools import lru_cache

import numpy as np

from .face import sample_face
from .paths import ASSETS


def _interp(table, x):
    xs, ys = zip(*table)
    return float(np.interp(x, xs, ys))


def _hex_rgb_linear(h: str):
    h = h.lstrip("#")
    srgb = np.array([int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)])
    lin = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
    return [round(float(c), 4) for c in lin]


def pool_items(pool: list):
    """Hair pool entries: "WI_..." (weight 1) or {item: "WI_...", weight: w} -> (names, weights)."""
    names = [e["item"] if isinstance(e, dict) else e for e in pool]
    weights = [float(e.get("weight", 1)) if isinstance(e, dict) else 1.0 for e in pool]
    return names, weights


def _weighted(rng: random.Random, items: list):
    return rng.choices(items, weights=[float(i.get("weight", 1)) for i in items], k=1)[0]


def _facial_hair(sex: str, age: float, seed: int, mh: dict, root: str) -> dict:
    """Men only, at random (own random stream: other draws of a seed are unchanged). Returns beard / mustache
    wardrobe item paths (or None), the drawn kind, and the peach fuzz item when enabled."""
    out = {"facial_hair_kind": None, "beard": None, "mustache": None, "peachfuzz": None}
    pf = mh.get("peachfuzz") or {}
    if pf.get("enabled"):
        out["peachfuzz"] = f"{root}/Peachfuzz/{pf['item']}.{pf['item']}"
    fh = mh.get("facial_hair") or {}
    if not fh or sex != fh.get("sex", "male"):
        return out
    rng = random.Random(seed + 9191)
    pr = fh["probability"]
    p = min(float(pr["max"]), float(pr["base"]) + float(pr.get("per_decade_after_30", 0)) * max(0.0, age - 30) / 10)
    if rng.random() >= p:
        return out
    kinds = list(fh["kinds"])
    kind = rng.choices(kinds, weights=[float(fh["kinds"][k]) for k in kinds], k=1)[0]
    out["facial_hair_kind"] = kind
    for slot, folder in (("beard", "Beards"), ("mustache", "Mustaches")):
        item = rng.choice(fh["pools"][kind].get(slot) or [None])
        out[slot] = f"{root}/{folder}/{item}.{item}" if item else None
    return out


def _garment_colors(seed: int, gc: dict):
    """One colour set per human (own random stream) -> {group: {name, set, hex, rgb (linear), match}}; None = off."""
    if not gc or not gc.get("enabled"):
        return None
    rng = random.Random(seed + 6262)
    name = rng.choice(sorted(gc["sets"]))
    out = {}
    for group, keys in gc["parts"].items():
        hx = gc["sets"][name].get(group)
        if hx:
            out[group] = {"name": f"{name}:{group}", "set": name, "hex": hx,
                          "rgb": [round(float(v), 5) for v in _hex_rgb_linear(hx)], "match": keys}
    return out


@lru_cache(maxsize=4)
def _texture_attributes(path=None) -> dict:
    return json.loads(open(path or ASSETS / "face_model/texture_attributes.json").read())["attributes"]


def _face_texture(sex: str, age: float, seed: int, ft: dict) -> tuple:
    """-> (FaceTextureIndex, its labels): wrinkle level drawn from the age row, then a uniform pick among the
    textures with that level whose stubble / marks are allowed for the sex (falls back to any allowed level)."""
    att = _texture_attributes(ft.get("attributes"))
    lab = lambda k, i: att[k]["names"][att[k]["values"][i]]
    n = len(att["Face Wrinkles"]["values"])
    ok = [i for i in range(n) if lab("Face Stubble", i) in ft["stubble"][sex]
          and lab("Face Marks", i) in (ft.get("marks") or {}).get(sex, att["Face Marks"]["names"])]
    rng = random.Random(seed + 5151)
    w = next(row[1] for row in ft["wrinkles_by_age"] if age <= row[0])
    levels = [l for l in w if any(lab("Face Wrinkles", i) == l for i in ok)]
    level = rng.choices(levels, weights=[w[l] for l in levels], k=1)[0]
    i = rng.choice([i for i in ok if lab("Face Wrinkles", i) == level])
    return i, {k: lab(k, i) for k in att}


def metahuman_spec(spec: dict, cfg: dict, with_face: bool = True) -> dict:
    mh, app, ward = cfg["metahuman"], cfg["appearance"], cfg["wardrobe"]
    seed = int(spec["seed"])
    rng = random.Random(seed + 4242)
    sex = spec["sex"]
    b, sk = mh["body"], mh["skin"]
    macros = spec.get("macros") or {}

    def conv(x, rule):
        return round(float(np.clip((float(x) - 0.5) * rule["scale"], *rule["clip"])), 3)

    target_h = float(spec["target_height_cm"])
    mb, hb = b["mpfb_bmi"], b["metahuman_bmi"]
    target_bmi = float(np.clip(mb["intercept"] + mb["weight"] * float(macros.get("weight", 0.5))
                               + mb["muscle"] * float(macros.get("muscle", 0.5))
                               + mb["proportions"] * float(macros.get("proportions", 0.5))
                               + mb["male"] * (sex == "male"), *b["bmi_clip"]))
    muscle = conv(macros.get("muscle", 0.5), b["muscularity_from_muscle"])
    mf = round(rng.uniform(*b["masculine_feminine"][sex]), 3)
    # solve fat2*F^2 + fat*F + (rest - target) = 0 for the Fat constraint F
    rest = hb["intercept"] + hb["muscularity"] * muscle + hb.get("masculine_feminine", 0.0) * mf - target_bmi
    a2, a1 = float(hb.get("fat2", 0.0)), float(hb["fat"])
    if abs(a2) > 1e-9:
        disc = max(a1 * a1 - 4 * a2 * rest, 0.0)
        fat = (-a1 + np.sqrt(disc)) / (2 * a2)
    else:
        fat = -rest / a1
    fat = float(np.clip(fat, *b["fat_clip"]))
    body = {"Height": round(target_h / float(b.get("height_constraint_ratio", 1.0)), 2),
            "Masculine/Feminine": mf, "Fat": round(fat, 3), "Muscularity": muscle}
    mst = int((spec.get("skin") or {}).get("tone_mst", 5))
    skin = {"u": round(_interp(sk["u_from_mst"], mst), 4), "v": round(rng.uniform(*sk["v"]), 4),
            "body_texture_index": rng.randint(*sk["body_texture_index"]),
            "face_texture_index": rng.randint(*sk["face_texture_index"])}
    face_tex = None
    if sk.get("face_texture"):           # own random stream: the other draws of a seed stay unchanged
        skin["face_texture_index"], face_tex = _face_texture(
            sex, float(spec.get("age_years") or 40), seed, sk["face_texture"])

    hair_cfg = spec.get("hair") or {}
    style = hair_cfg.get("style") or "default"
    pools = mh["hair_styles"][sex]                       # per-sex pools: no item is shared between the sexes
    names, weights = pool_items(pools.get(style) or pools["default"])
    hair = rng.choices(names, weights=weights, k=1)[0]
    bald = mh.get("balding") or {}
    age = float(spec.get("age_years") or 40)
    if bald and sex == bald.get("sex") and age >= bald["from_age"]:
        p = float(bald["max_probability"]) * min(1.0, (age - bald["from_age"]) / max(1.0, 85 - bald["from_age"]))
        if rng.random() < p:
            hair = rng.choice(bald["items"])
    colour = hair_cfg.get("color") or "darkbrown"
    hair_rgb = _hex_rgb_linear((app.get("hair") or {}).get("rgb", {}).get(colour, "#3b2619"))
    brows = rng.choice(mh["eyebrows"][sex])
    k = float(mh.get("eyebrow_lightening", 0.0))
    brow_rgb = [round(c * (1 - k) + m * k, 4) for c, m in zip(hair_rgb, _hex_rgb_linear("#6a4a30"))]
    eye_colour = (spec.get("eyes") or {}).get("color") or "brown"
    rgb = np.array(_hex_rgb_linear((app.get("eyes") or {}).get("rgb", {}).get(eye_colour, "#5b3a1e")))
    # the iris tint multiplies the iris texture: keep the hue (brightest channel 1), darken darker colours mildly
    tint = rgb / max(float(rgb.max()), 1e-6) * float(rgb.max()) ** float((mh.get("eyes") or {}).get("darken", 0.3))
    eyes = {"color": eye_colour, "tint": [round(float(c), 4) for c in tint],
            "saturation": float((mh.get("eyes") or {}).get("saturation", 1.0))}
    root = mh.get("groom_root", "/MetaHumanCharacter/Optional/Grooms/Bindings")
    variant = spec.get("clothing_variant")
    outfits = ((ward.get("by_variant") or {}).get(variant) or {}).get(sex) or ward["outfits"][sex]
    out = {"id": spec["id"], "seed": seed, "sex": sex, "age_years": spec.get("age_years"),
           "ethnicity": spec.get("ethnicity"), "somatotype": spec.get("somatotype"), "target_height_cm": target_h,
           "preset": None, "target_bmi": round(target_bmi, 2), "body": body, "skin": skin, "skin_tone_mst": mst,
           "face_texture": face_tex,
           "hair": f"{root}/Hair/{hair}.{hair}", "hair_item": hair, "hair_style_mpfb": style, "hair_color": colour,
           "hair_rgb": hair_rgb, "eyebrow_rgb": brow_rgb, "eyes": eyes, "eyebrows": f"{root}/Eyebrows/{brows}.{brows}",
           "outfit": _weighted(rng, outfits)["item"], "clothing_variant": variant}
    out.update(_facial_hair(sex, age, seed, mh, root))
    out["garment_colors"] = _garment_colors(seed, mh.get("garment_colors"))
    if with_face:
        out["face_coefficients"], out["face"] = sample_face(sex, seed + 77, mh.get("face") or {})
    return out
