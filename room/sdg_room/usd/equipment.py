"""Patient floor markers (tape outline, footprints, stand anchors). The X-ray machine itself is in pace_et.py."""

from .stage import set_custom


def _tape_outline(ctx, frame_path, tape, center_line=False):
    """Tape rectangle (+ optional centre line behind it) and footprint decal in a marker frame (toes local -Y)."""
    mk_cfg = ctx.cfg["equipment"]["floor_marker"]
    tw, z = mk_cfg["tape_width_m"], 0.0008
    ow, od = mk_cfg["outline_size_m"]
    for name, size, center in (("OutlineFront", (ow, tw, 0.0016), (0, -od / 2 + tw / 2, z)),
                               ("OutlineBack", (ow, tw, 0.0016), (0, od / 2 - tw / 2, z)),
                               ("OutlineLeft", (tw, od, 0.0016), (-ow / 2 + tw / 2, 0, z)),
                               ("OutlineRight", (tw, od, 0.0016), (ow / 2 - tw / 2, 0, z))):
        ctx.box(frame_path, name, size, center, tape, collide=False)
    if center_line:
        cl = mk_cfg["center_line_length_m"]
        ctx.box(frame_path, "CenterLine", (0.02, cl, 0.0016), (0, od / 2 + cl / 2 + 0.03, z), tape, collide=False)
    ctx.box(frame_path, "Footprints", (0.50, 0.40, 0.0012), (0, 0, 0.0018), ctx.looks.get("Footprints"), uv="fit",
            collide=False)


def build_floor_marker(ctx):
    """Patient floor marker (tape outline + centre line + footprints) with the PatientStand anchor (humans face its
    local -Y), plus the entrance marker just inside the entrance door with the EntranceStand anchor."""
    lay = ctx.spec["layout"]
    mk = lay["marker"]
    sx, sy = mk["stand_point"]
    grp = ctx.group(f"{ctx.root}/Markers", label="floor_marker")
    g = str(grp.GetPath())
    det = lay["equipment"]["detector"]
    tape = ctx.looks.get("Tape")
    # marker frame: origin at the stand point, local +Y away from the detector wall (same yaw as the wall stand)
    frame = ctx.group(f"{g}/Frame", translate=(sx, sy, 0), rotate=(0, 0, mk["yaw_deg"]))
    _tape_outline(ctx, str(frame.GetPath()), tape, center_line=True)
    stand = ctx.group(f"{g}/PatientStand", translate=(sx, sy, 0), rotate=(0, 0, mk["yaw_deg"]))
    sp = stand.GetPrim()
    set_custom(sp, "faces", "-Y towards the detector (synthetic humans face -Y)")
    set_custom(sp, "detector_center", det["center"])
    out = {"path": g, "patient_stand": str(stand.GetPath()), "entrance_stand": None}
    em = lay.get("entrance_marker")
    if em:
        ex, ey = em["stand_point"]
        eframe = ctx.group(f"{g}/EntranceFrame", translate=(ex, ey, 0), rotate=(0, 0, em["yaw_deg"]))
        _tape_outline(ctx, str(eframe.GetPath()), tape)
        estand = ctx.group(f"{g}/EntranceStand", translate=(ex, ey, 0), rotate=(0, 0, em["yaw_deg"]))
        set_custom(estand.GetPrim(), "faces", "-Y into the room, away from the entrance door")
        out["entrance_stand"] = str(estand.GetPath())
    return out
