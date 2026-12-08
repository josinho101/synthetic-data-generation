"""Room spec sampling: every random choice of one room (finishes, lighting, equipment settings, props).

Positions are solved afterwards by `layout.solver.solve_layout`; a layout that cannot be solved makes
the manifest resample the spec with the next attempt number (new, but still reproducible, sub-seed).
"""

import copy
import random

from ..config.schema import ceiling_range_m, footprint_m
from .distributions import delta_e, int_range, jitter_color, separate_color, truncated_normal, uniform, weighted_choice


def _r(value, nd=4):
    return round(float(value), nd)


def _sample_walls(rng, mat, finish):
    spec = mat["walls"][finish]
    out = {"finish": finish, "color": jitter_color(rng, rng.choice(spec["colors"]), mat.get("color_jitter", {})),
           "roughness": _r(uniform(rng, spec["roughness"]), 3)}
    if spec.get("tile_size_m"):
        out["tile_size_m"] = rng.choice(spec["tile_size_m"])
        out["grout_color"] = rng.choice(spec["grout_colors"])
    return out


def _sample_floor(rng, mat, kind):
    spec = mat["floors"][kind]
    out = {"material": kind, "color": jitter_color(rng, rng.choice(spec["colors"]), mat.get("color_jitter", {})),
           "roughness": _r(uniform(rng, spec["roughness"]), 3), "texture_seed": rng.randrange(1 << 30)}
    if kind == "vinyl":
        out["speckle"] = _r(uniform(rng, spec["speckle"]), 3)
        out["tex_size_m"] = spec["tex_size_m"]
    elif kind == "tile":
        out["tile_size_m"] = rng.choice(spec["tile_size_m"])
        out["grout_color"] = rng.choice(spec["grout_colors"])
    else:
        out["tex_size_m"] = spec["tex_size_m"]
    return out


def _sample_equipment_finish(rng, mat):
    eq, glare = mat["equipment"], mat["glare_levels"][mat["glare"]]
    return {"glare": mat["glare"], "body_color": rng.choice(eq["body_colors"]),
            "panel_color": rng.choice(eq["panel_colors"]), "base_color": rng.choice(eq["base_colors"]),
            "seam_color": eq["seam_color"], "grip_color": eq["grip_color"], "hose_color": eq["hose_color"],
            "body_roughness": _r(uniform(rng, glare["roughness"]), 3),
            "clearcoat": _r(uniform(rng, glare["clearcoat"]), 3),
            "metal_roughness": _r(uniform(rng, eq["metal_roughness"]), 3), "metal_color": eq["metal_color"],
            "detector_front_color": eq["detector_front_color"]}


def _apply_fixed_layout(spec, fixed):
    """variations.fixed_layout: replace sampled layout values (nested mappings are merged)."""
    for key, value in copy.deepcopy(fixed).items():
        if isinstance(value, dict):
            spec[key].update(value)
        else:
            spec[key] = value


def _sample_props(rng, props_cfg):
    """Which optional items are requested (the layout solver may still drop items that do not fit)."""
    wanted = []
    for name, item in props_cfg["items"].items():
        if name == "cable_runs":
            continue
        count = int_range(rng, item["count"]) if "count" in item else int(rng.random() < item.get("p", 1.0))
        for i in range(count):
            entry = {"kind": name, "name": f"{name}_{i + 1:02d}", "color": rng.choice(item["colors"])}
            if name == "apron_rack":
                entry["aprons"] = [rng.choice(item["colors"]) for _ in range(int_range(rng, item["aprons"]))]
            wanted.append(entry)
    cables = props_cfg["items"].get("cable_runs")
    cable_runs = {"count": int_range(rng, cables["count"]), "color": rng.choice(cables["colors"])} if cables else None
    return wanted, cable_runs


def sample_spec(cfg: dict, index: int, room_id: str, rng, attempt: int, room_seed: int, lrng=None) -> dict:
    """All random choices of one room. `rng` draws the appearance (finishes, colours, lighting); `lrng` draws
    everything that shapes the layout (room size and height, doors, check-in room, equipment geometry, props,
    panels). With variations.randomize_layout = false the manifest passes the same `lrng` stream to every room,
    so all rooms share one layout and only their appearance changes."""
    lrng = lrng or rng
    var, room, eq, mat, light, props = (cfg[k] for k in ("variations", "room", "equipment", "materials",
                                                         "lighting", "props"))
    length, width = footprint_m(room)
    cr = room["changing_room"]
    ws, marker = eq["wall_stand"], eq["floor_marker"]
    # --- layout (lrng) ---
    layout_seed = lrng.randrange(1 << 31)
    ceiling = _r(uniform(lrng, ceiling_range_m(room)), 3)
    detector_side = weighted_choice(lrng, var["detector_side"])
    corner = weighted_choice(lrng, var["changing_room_corner"])
    if ws.get("wall", "opposite_checkin") == "opposite_checkin":
        # detector (and the tripods beside it) on the long wall away from the check-in room and its connecting
        # door: the patient walks in along the free side; left = north wall, right = south wall
        detector_side = "right" if corner == "north" else "left"
    entrance_wall = weighted_choice(lrng, var["entrance_wall"])
    support = weighted_choice(lrng, var["patient_support"])
    panel_size = weighted_choice(lrng, light["panels"]["size_weights"])
    panel_count = int_range(lrng, light["panels"]["count_exam"])
    entrance = {"width_m": _r(uniform(lrng, room["entrance"]["width_m"]), 3),
                "open_angle_deg": _r(uniform(lrng, room["entrance"]["open_angle_deg"]), 1),
                "hinge": lrng.choice(["lo", "hi"]), "u": lrng.random()}
    changing = {"length_m": _r(uniform(lrng, cr["length_m"]), 3), "depth_m": _r(uniform(lrng, cr["depth_m"]), 3),
                "door_width_m": _r(uniform(lrng, cr["door_width_m"]), 3),
                "door_open_angle_deg": _r(uniform(lrng, cr["door_open_angle_deg"]), 1),
                "hinge": lrng.choice(["lo", "hi"]), "u": lrng.random(),
                "mirror": lrng.random() < cr["p_mirror"], "chair": lrng.random() < cr["p_chair"],
                "hooks": int_range(lrng, props["changing_room"]["hook_count"])}
    equipment = {
        "detector_center_height_m": _r(uniform(lrng, ws["detector_center_height_m"]), 3),
        "detector_x_u": lrng.random(),
        "sid_m": float(eq["sid_m"][eq["exam"]]),
        "stand_gap_m": _r(uniform(lrng, marker["stand_gap_m"]), 3),
    }
    wanted_props, cable_runs = _sample_props(lrng, props)
    # --- appearance (rng) ---
    cct_class = weighted_choice(rng, var["cct_class"])
    lux = light["lux"]
    changing.update(gown_colors=[rng.choice(props["changing_room"]["gown_colors"]) for _ in range(3)],
                    bench_color=rng.choice(props["changing_room"]["bench_colors"]))
    equipment["tape_color"] = rng.choice(marker["tape_colors"])

    spec = {
        "id": room_id, "index": index, "seed": room_seed, "attempt": attempt, "layout_seed": layout_seed,
        "layout_randomized": bool(var.get("randomize_layout", True)),
        "footprint_m": [_r(length), _r(width)],
        "ceiling_height_m": ceiling,
        "wall_finish": weighted_choice(rng, var["wall_finish"]),
        "floor_material": weighted_choice(rng, var["floor_material"]),
        "detector_side": detector_side,
        "changing_room_corner": corner,
        "entrance_wall": entrance_wall,
        "patient_support": support,
        "cct_class": cct_class,
        "cct_k": _r(uniform(rng, light["cct_k"][cct_class]), 0),
        "lux_target": _r(truncated_normal(rng, lux["mean"], lux["sd"], lux["min"], lux["max"]), 1),
        "changing_lux_target": _r(uniform(rng, light["panels"]["changing_lux"]), 1),
        "panel_size": panel_size,
        "panel_count": panel_count,
        "entrance": entrance,
        "changing_room": changing,
        "equipment": equipment,
        "walls": None, "floor": None,
        "door_color": rng.choice(mat["doors"]["colors"]),
        "finish": _sample_equipment_finish(rng, mat),
        "props_requested": wanted_props,
        "cable_runs": cable_runs,
        "support_color": None, "support_pad_color": None,
    }
    if var.get("fixed_layout") and not spec["layout_randomized"]:
        _apply_fixed_layout(spec, var["fixed_layout"])
    look = random.Random(f"{room_seed}:light_look")
    spec["lighting_type"], spec["contrast"] = weighted_choice(look, var["lighting_type"]), weighted_choice(look, var["contrast"])
    spec["walls"] = _sample_walls(rng, mat, spec["wall_finish"])
    spec["floor"] = _sample_floor(rng, mat, spec["floor_material"])
    min_de = float(mat.get("min_floor_wall_delta_e", 0.0))
    sampled = spec["floor"]["color"]
    spec["floor"]["color"] = separate_color(sampled, spec["walls"]["color"], min_de)
    if spec["floor"]["color"] != sampled:
        spec["floor"]["color_sampled"] = sampled          # before the floor / wall contrast correction
    spec["floor"]["delta_e_to_wall"] = round(delta_e(spec["floor"]["color"], spec["walls"]["color"]), 2)
    min_eq = float(mat["equipment"].get("min_wall_delta_e", 0.0))        # equipment stands out from the walls
    body = spec["finish"]["body_color"]
    spec["finish"]["body_color"] = separate_color(body, spec["walls"]["color"], min_eq)
    if spec["finish"]["body_color"] != body:
        spec["finish"]["body_color_sampled"] = body
    tape = spec["equipment"]["tape_color"]
    spec["equipment"]["tape_color"] = separate_color(tape, spec["floor"]["color"], float(marker.get("min_floor_delta_e", 0.0)))
    if spec["equipment"]["tape_color"] != tape:
        spec["equipment"]["tape_color_sampled"] = tape    # before the tape / floor contrast correction
    if support == "stretcher":
        sup = props["patient_support"][support]
        spec["support_color"] = rng.choice(sup["colors"])
        spec["support_pad_color"] = rng.choice(sup["pad_colors"])
    return spec
