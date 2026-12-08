"""GE HealthCare Definium Pace Select ET ("PACE ET"): tube stand on a floor rail, wall stand, elevating table and
system cabinet.

Overall sizes, clearances and travel ranges: GE pre-installation manual 5650146-8EN rev 4 (configs/equipment.yaml).
Shapes the manual does not dimension are scaled from its drawings (figures 2-14 .. 2-19) and the product photos.

Frames (Z up):
  WallStand  origin on the detector wall at the stand centre, +Y into the room
  TubeStand  origin on the floor at the rail centre, +X along the rail towards the detector, +Y towards the beam line
  TubeHead   origin at the focal spot, +Y = beam, +X towards the column (= the right of the source, where the camera is)
  Table      origin at the footprint centre, +X along the table, +Y the operator side
  Cabinet    origin at the footprint centre, +Y the front
Moving parts (driven by compose_scene.py and the patient pipeline):
  WallStand/Carriage translate Z, TubeStand/Carriage translate X, TubeStand/Carriage/Arm translate Z
"""

from ..layout.solver import collimator_front, focal_reach
from .fov_light import build_fov_light
from .stage import rounded_loop, set_custom, smooth_line


def _badge(ctx, parent, height, center):
    """Logo plate on a surface facing local +Y."""
    mat = ctx.looks.get("Badge")
    if mat is None:
        return
    ctx.box(parent, "Badge", (height * ctx.badge_aspect, 0.002, height), (center[0], center[1] + 0.001, center[2]), mat, uv="fit",
            collide=False)


def _column(ctx, p, width, depth, z0, z1, cap_h, y0):
    """Extruded column (front = +Y, front face at y0 + depth): grey inset, dark carriage slots and a white cap."""
    body, panel, seam = ctx.looks.get("EquipBody"), ctx.looks.get("EquipPanel"), ctx.looks.get("EquipSeam")
    yc, front, h = y0 + depth / 2, y0 + depth, z1 - cap_h - z0
    zc = z0 + h / 2
    ctx.rbox(p, "Column", (width, depth, h), (0, yc, zc), body, 0.012)
    ctx.box(p, "ColumnInset", (width * 0.56, 0.003, h - 0.02), (0, front + 0.001, zc), panel, collide=False)
    for k, sgn in enumerate((-1, 1)):
        ctx.box(p, f"Slot{k}", (0.010, 0.005, h - 0.02), (sgn * width * 0.32, front + 0.0015, zc), seam, collide=False)
        ctx.box(p, f"SideSeam{k}", (0.002, 0.004, h - 0.02), (sgn * width / 2, front - 0.035, zc), seam, collide=False)
        for j, f in enumerate((0.12, 0.45, 0.80)):     # cover screws
            ctx.cyl(p, f"Screw{k}{j}", 0.009, 0.003, "x", (sgn * (width / 2 + 0.001), yc, z0 + h * f), panel, collide=False)
    ctx.box(p, "CapSeam", (width - 0.006, depth - 0.006, 0.006), (0, yc, z1 - cap_h), seam, collide=False)
    ctx.rbox(p, "Cap", (width + 0.008, depth + 0.008, cap_h - 0.003), (0, yc, z1 - cap_h / 2 + 0.0015), body, 0.012)
    _badge(ctx, p, cap_h * 0.62, (0, front + 0.0042, z1 - cap_h * 0.5))


def build_wall_stand(ctx):
    eq, ws = ctx.cfg["equipment"], ctx.spec["layout"]["equipment"]["wall_stand"]
    cfg, det, hd = eq["wall_stand"], eq["detector"], eq["handles"]
    grp = ctx.group(f"{ctx.root}/Equipment/WallStand", translate=(ws["origin"][0], ws["origin"][1], 0),
                    rotate=(0, 0, ws["yaw_deg"]), label="wall_stand")
    p = str(grp.GetPath())
    if ctx.reference_asset(p, cfg.get("asset")):
        return {"path": p, "asset": cfg["asset"]}
    body, panel, seam = ctx.looks.get("EquipBody"), ctx.looks.get("EquipPanel"), ctx.looks.get("EquipSeam")
    base, metal = ctx.looks.get("EquipBase"), ctx.looks.get("Metal")
    gap, length = cfg["back_gap_m"], cfg["length_m"]
    bw, bd, bh = cfg["base_size_m"]
    cw, cd = cfg["column_size_m"]
    hw, hh, hdp = det["housing_size_m"]
    face = gap + length                                # front of the detector housing
    col_front = face - cfg["housing_to_column_m"]
    ctx.rbox(p, "Base", (bw, bd, bh * 0.62), (0, gap + bd / 2, bh * 0.31), base, 0.025)
    ctx.rbox(p, "BaseCollar", (cw + 0.05, cd + 0.05, bh * 0.6), (0, col_front - cd / 2, bh * 0.7), base, 0.025)
    _column(ctx, p, cw, cd, bh * 0.95, ws["column_height_m"], cfg["cap_height_m"], col_front - cd)

    carriage = ctx.group(f"{p}/Carriage", translate=(0, 0, ws["detector_center_height_m"]))
    cp = carriage.GetPrim()
    set_custom(cp, "travel_axis", "z")
    set_custom(cp, "travel_min", cfg["carriage_travel_m"][0])
    set_custom(cp, "travel_max", cfg["carriage_travel_m"][1])
    c = str(carriage.GetPath())
    back = face - hdp
    ctx.rbox(c, "CarriagePlate", (cw * 0.80, 0.035, 0.27), (0, col_front + 0.019, 0), panel, 0.010)
    ctx.rbox(c, "Link", (0.13, back - col_front - 0.02, 0.15), (0, (back + col_front) / 2 + 0.01, 0), body, 0.02)
    detector = ctx.group(f"{c}/Detector", label="wall_detector")
    d = str(detector.GetPath())
    ctx.rbox(d, "Housing", (hw, hdp, hh), (0, face - hdp / 2, 0), body, 0.028)
    ctx.sweep(d, "HousingSeam", [(a, face - hdp * 0.55, b) for a, b in rounded_loop(hw / 2 + 0.0005, hh / 2 + 0.0005, 0.028)],
              0.002, seam, closed=True, segments=6)
    ctx.rbox(d, "DetectorDrawer", (0.012, hdp * 0.45, hh * 0.62), (-hw / 2 - 0.001, face - hdp * 0.5, 0), seam, 0.004,
             collide=False)
    front = ctx.box(d, "ActiveArea", (hw - 0.05, 0.002, hh - 0.05), (0, face - 0.0005, 0), ctx.looks.get("DetectorFront"),
                    uv="fit", collide=False)
    ctx.label(front.GetPrim(), "detector_active_area")

    handles = ctx.group(f"{d}/Handles", label="detector_handle")
    hp = str(handles.GetPath())
    r, half, so = hd["bar_radius_m"], hd["side_length_m"] / 2, hd["standoff_m"]
    yb = back - 0.012
    for side, sgn in (("L", -1), ("R", 1)):            # bowed grips beside the housing
        x0, x1 = sgn * (hw / 2 - 0.05), sgn * (hw / 2 + so)
        line = smooth_line([(x0, yb, half), (sgn * (hw / 2 + so * 0.55), yb, half * 0.86), (x1, yb, half * 0.35), (x1, yb, -half * 0.35),
                            (sgn * (hw / 2 + so * 0.55), yb, -half * 0.86), (x0, yb, -half)])
        ctx.sweep(hp, f"Handle_{side}", line, r, ctx.looks.get("EquipGrip"), collide=True)
    if hd.get("overhead_arm"):                         # arm rest for lateral views, over the patient
        ctx.sweep(hp, "OverheadArm", smooth_line([(0, back - 0.05, hh / 2 - 0.02), (0, back - 0.05, hh / 2 + 0.20),
                                                  (0, back + 0.02, hh / 2 + 0.28), (0, face + 0.15, hh / 2 + 0.29),
                                                  (0, face + 0.42, hh / 2 + 0.29)]), 0.014, metal)
    return {"path": p, "carriage": c, "detector": d, "active_area": str(front.GetPath()), "handles": hp}


def build_tube_stand(ctx):
    eq, lay = ctx.cfg["equipment"], ctx.spec["layout"]["equipment"]
    cfg, ts = eq["tube_stand"], lay["tube_stand"]
    grp = ctx.group(f"{ctx.root}/Equipment/TubeStand", translate=(ts["origin"][0], ts["origin"][1], 0),
                    rotate=(0, 0, ts["yaw_deg"]), label="xray_tube_stand")
    p = str(grp.GetPath())
    if ctx.reference_asset(p, cfg.get("asset")):
        return {"path": p, "asset": cfg["asset"]}
    body, panel, seam = ctx.looks.get("EquipBody"), ctx.looks.get("EquipPanel"), ctx.looks.get("EquipSeam")
    metal, hose = ctx.looks.get("Metal"), ctx.looks.get("HoseSleeve")
    length, (rw, rh) = cfg["rail_length_m"], cfg["rail_size_m"]
    rail = ctx.group(f"{p}/Rail", label="tube_rail")
    rp = str(rail.GetPath())
    ctx.box(rp, "Track", (length - 0.12, rw - 0.02, rh - 0.012), (0, 0, (rh - 0.012) / 2), body)
    ctx.box(rp, "TopPlate", (length - 0.12, rw * 0.50, 0.010), (0, 0, rh - 0.007), panel, collide=False)
    for k, sgn in enumerate((-1, 1)):
        ctx.box(rp, f"Guide{k}", (length - 0.12, 0.022, 0.012), (0, sgn * rw * 0.34, rh - 0.006), metal, collide=False)
        ctx.box(rp, f"Skirt{k}", (length - 0.12, 0.006, 0.012), (0, sgn * (rw / 2 - 0.009), 0.012), seam, collide=False)
        ctx.rbox(rp, f"EndCap{k}", (0.07, rw, rh), (sgn * (length / 2 - 0.035), 0, rh / 2), body, 0.022)

    carriage = ctx.group(f"{p}/Carriage", translate=(ts["carriage_x_m"], 0, 0))
    cp = carriage.GetPrim()
    set_custom(cp, "travel_axis", "x")
    set_custom(cp, "travel_min", -cfg["rail_travel_m"] / 2)
    set_custom(cp, "travel_max", cfg["rail_travel_m"] / 2)
    c = str(carriage.GetPath())
    bx, by, bh = cfg["carriage_size_m"]
    cw, cd = cfg["column_size_m"]
    top = cfg["height_m"]
    ctx.rbox(c, "BaseCover", (bx, by, bh - 0.012), (0, 0, 0.012 + (bh - 0.012) / 2), body, 0.030)
    _column(ctx, c, cw, cd, bh - 0.01, top, cfg["cap_height_m"], -cd / 2)
    z_led = top - cfg["cap_height_m"] - 0.05           # status lights under the cap
    ctx.box(c, "StatusBar", (cw * 0.50, 0.002, 0.010), (0, cd / 2 + 0.0035, z_led), ctx.looks.get("StatusCyan"), collide=False)
    ctx.box(c, "StatusLine", (0.010, 0.002, 0.11), (0, cd / 2 + 0.0035, z_led - 0.085), ctx.looks.get("StatusBlue"), collide=False)
    # cable loop from the bracket behind the column down to the carriage (hangs beside the column, away from the patient)
    ctx.rbox(c, "CableBracket", (0.07, 0.10, 0.045), (-0.05, -cd / 2 - 0.045, top - 0.25), panel, 0.01, collide=False)
    ctx.sweep(c, "CableLoop", smooth_line([(-0.05, -cd / 2 - 0.075, top - 0.27), (-0.15, -cd / 2 - 0.085, top - 0.40),
                                           (-0.22, -cd / 2 - 0.08, top - 0.85), (-0.23, -cd / 2 - 0.07, top - 1.35),
                                           (-0.20, -cd / 2 - 0.06, 0.55), (-0.13, -cd / 2 - 0.05, 0.36), (-0.06, -cd / 2 - 0.03, bh)]),
              0.032, hose, segments=14)

    h = lay["detector"]["center"][2]
    arm = ctx.group(f"{c}/Arm", translate=(0, 0, h))
    ap = arm.GetPrim()
    set_custom(ap, "travel_axis", "z")
    set_custom(ap, "travel_min", cfg["focal_travel_m"][0])
    set_custom(ap, "travel_max", cfg["focal_travel_m"][1])
    a = str(arm.GetPath())
    reach, (aw, ah, al) = focal_reach(cfg), cfg["arm_size_m"]
    hx, hy, hz = cfg["housing_size_m"]                 # along the arm, along the beam, vertical (beam horizontal)
    ctx.rbox(a, "CarriagePlate", (cw * 0.92, 0.030, 0.25), (0, cd / 2 + 0.018, 0), panel, 0.010)
    y0 = cd / 2 + 0.03
    ctx.rbox(a, "Beam", (aw, al, ah), (0, y0 + al / 2, 0), body, 0.014)
    ctx.box(a, "BeamCover", (aw + 0.003, 0.10, ah * 0.62), (0, y0 + 0.11, 0), panel, collide=False)
    neck0, neck1 = y0 + al, reach - hx / 2
    ctx.cyl(a, "Flange", ah * 0.44, 0.022, "y", (0, neck0 + 0.011, 0), metal)
    ctx.cyl(a, "Neck", 0.042, max(neck1 - neck0 + 0.02, 0.03), "y", (0, (neck0 + neck1) / 2, 0), metal)

    head = ctx.group(f"{a}/TubeHead", translate=(0, reach, 0), rotate=(0, 0, -90), label="xray_tube")
    set_custom(head.GetPrim(), "beam_axis_local", [0.0, 1.0, 0.0])
    hd = str(head.GetPath())
    _tube_head(ctx, hd, cfg, hx, hy, hz)
    cpath, fov = _collimator(ctx, hd, cfg, float(lay["sid_m"]))
    _console(ctx, hd, cfg, hx)
    # supply hose from the rear of the tube housing back over the arm
    ctx.sweep(a, "SupplyHose", smooth_line([(-hy * 0.45, reach - 0.03, hz * 0.30), (-hy * 0.45 - 0.09, reach - 0.10, hz * 0.22),
                                            (-hy * 0.45 - 0.10, reach - 0.24, -0.06), (-0.16, reach - 0.36, -0.19),
                                            (-0.11, y0 + 0.17, -0.16), (-0.06, y0 + 0.02, -0.08)]), 0.028, hose, segments=14)
    focal = ctx.group(f"{hd}/FocalSpot")
    set_custom(focal.GetPrim(), "sid_m", lay["sid_m"])
    return {"path": p, "carriage": c, "arm": a, "tube_head": hd, "collimator": cpath, "focal_spot": str(focal.GetPath()),
            "fov_light": fov, "rail": rp}


def _tube_head(ctx, p, cfg, hx, hy, hz):
    """Tube housing: rounded shell with the tube's round end covers above and below (tube axis vertical)."""
    body, panel, seam = ctx.looks.get("EquipBody"), ctx.looks.get("EquipPanel"), ctx.looks.get("EquipSeam")
    yc = cfg["housing_center_y_m"]
    ctx.rbox(p, "Housing", (hx, hy, hz * 0.80), (0, yc, 0), body, 0.065)
    r = min(hx, hy) * 0.44
    for k, sgn in enumerate((-1, 1)):
        ctx.cyl(p, f"TubeEnd{k}", r, hz * 0.10, "z", (0.015, yc, sgn * hz * 0.44), body)
        ctx.cyl(p, f"EndRing{k}", r * 0.94, 0.006, "z", (0.015, yc, sgn * hz * 0.4925), seam, collide=False)
        ctx.cyl(p, f"EndCover{k}", r * 0.88, 0.010, "z", (0.015, yc, sgn * (hz / 2 - 0.005 + 0.002)), panel, collide=False)
    ctx.cyl(p, "SwivelRing", 0.105, 0.030, "y", (0, yc + hy / 2 + 0.004, 0), panel, collide=False)


def _collimator(ctx, hd, cfg, sid):
    body, panel, seam = ctx.looks.get("EquipBody"), ctx.looks.get("EquipPanel"), ctx.looks.get("EquipSeam")
    col = cfg["collimator"]
    x0, x1 = -col["console_side_m"], col["camera_side_m"]
    yf, depth, hgt = collimator_front(cfg), col["depth_m"], col["height_m"]
    yb, xc, wid = yf - depth, (x0 + x1) / 2, x1 - x0
    grp = ctx.group(f"{hd}/Collimator", label="collimator")
    p = str(grp.GetPath())
    ctx.rbox(p, "Body", (wid, depth - 0.016, hgt), (xc, yb + (depth - 0.016) / 2, 0), body, 0.014)
    ctx.rbox(p, "FrontFrame", (wid - 0.006, 0.022, hgt - 0.012), (xc, yf - 0.013, 0), panel, 0.008)
    for k, sgn in enumerate((-1, 1)):                  # accessory rails above / below the window
        ctx.rbox(p, f"AccessoryRail{k}", (wid - 0.010, 0.026, 0.020), (xc, yf - 0.012, sgn * (hgt / 2 - 0.012)), ctx.looks.get("EquipGrip"), 0.006)
        ctx.box(p, f"Vent{k}", (wid * 0.42, depth * 0.45, 0.002), (xc + 0.02, yb + depth * 0.45, sgn * (hgt / 2 + 0.0005)),
                ctx.looks.get("Vent"), uv="fit", collide=False)
    ctx.box(p, "WindowRecess", (0.150, 0.003, 0.170), (0, yf - 0.0010, 0), seam, collide=False)
    ctx.box(p, "LightWindow", (0.136, 0.004, 0.156), (0, yf + 0.0010, 0),
            ctx.looks.make("CollimatorGlass", color="#5d7078", roughness=0.05, opacity=0.65), collide=False)
    for name, size in (("CrossH", (0.136, 0.001, 0.0012)), ("CrossV", (0.0012, 0.001, 0.156))):
        ctx.box(p, name, size, (0, yf + 0.0035, 0), seam, collide=False)
    for k, z in enumerate((-0.075, 0.075)):            # field-size knobs + buttons on the operator side
        ctx.cyl(p, f"Knob{k}", 0.019, 0.026, "x", (x0 - 0.013, yb + depth * 0.45, z), panel, collide=False)
        ctx.cyl(p, f"KnobRing{k}", 0.023, 0.004, "x", (x0 - 0.002, yb + depth * 0.45, z), seam, collide=False)
    for k, z in enumerate((-0.030, 0.0, 0.030)):
        ctx.cyl(p, f"Button{k}", 0.009, 0.004, "x", (x0 - 0.002, yb + depth * 0.45, z), seam, collide=False)
    # camera pod on the column side; the D455 itself is drawn with the RealSense_D455_Front rig
    pod = col["camera_pod_m"]
    ctx.rbox(p, "CameraPod", (pod[0], pod[1], pod[2]), (x1 + pod[0] / 2 - 0.004, yb + pod[1] / 2, 0), body, 0.012, collide=False)
    return p, build_fov_light(ctx, p, yf, sid)


def _console(ctx, hd, cfg, hx):
    """12-inch touch console facing away from the column (portrait while the beam is horizontal) in its grab handle."""
    body, seam, grip = ctx.looks.get("EquipBody"), ctx.looks.get("EquipSeam"), ctx.looks.get("EquipBody")
    con = cfg["console"]
    x_face = -con["reach_m"]
    sy, sz = con["screen_m"]
    yc = cfg["housing_center_y_m"] + 0.01
    g = ctx.group(f"{hd}/Console", label="tube_console")
    p = str(g.GetPath())
    ctx.rbox(p, "Back", (con["reach_m"] - hx / 2 - 0.018, sy * 0.80, sz * 0.72), ((x_face - hx / 2 + 0.018) / 2, yc, 0), body, 0.02)
    ctx.rbox(p, "Bezel", (0.026, sy + 0.030, sz + 0.034), (x_face + 0.014, yc, 0), body, 0.010)
    ctx.rbox(p, "Glass", (0.006, sy + 0.016, sz + 0.018), (x_face + 0.001, yc, 0), seam, 0.003, collide=False)
    ctx.box(p, "Screen", (0.002, sy - 0.004, sz - 0.004), (x_face - 0.0025, yc, 0), ctx.looks.get("ConsoleScreen"), uv="fit", collide=False)
    ha, hb = con["handle_m"][0] / 2, con["handle_m"][1] / 2
    ctx.sweep(p, "HandleLoop", [(x_face + 0.022, yc + a, b) for a, b in rounded_loop(ha, hb, 0.055)], 0.0135, grip, closed=True, segments=14)
    for k, sgn in enumerate((-1, 1)):                  # button pods joining the handle to the console
        zc = sgn * (hb - 0.012)
        ctx.rbox(p, f"ButtonPod{k}", (0.036, sy * 0.60, 0.046), (x_face + 0.016, yc, zc), body, 0.012)
        for j, y in enumerate((-0.040, 0.0, 0.040)):
            ctx.cyl(p, f"PodButton{k}{j}", 0.010, 0.003, "x", (x_face - 0.003, yc + y, zc), ctx.looks.get("EquipPanel"), collide=False)


def build_table(ctx, sup):
    """Elevating table: telescopic pedestal, floating flat top, detector tray, foot pedals."""
    cfg = ctx.cfg["equipment"]["table"]
    cx, cy = sup["center"]
    grp = ctx.group(f"{ctx.root}/Equipment/Table", translate=(cx, cy, 0), rotate=(0, 0, sup["yaw_deg"]), label="table")
    p = str(grp.GetPath())
    if ctx.reference_asset(p, cfg.get("asset")):
        return p
    body, panel, seam = ctx.looks.get("EquipBody"), ctx.looks.get("EquipPanel"), ctx.looks.get("EquipSeam")
    base, metal = ctx.looks.get("EquipBase"), ctx.looks.get("Metal")
    sx, sy, sz = sup["size_m"]
    top_t = cfg["top_thickness_m"]
    px, py = cfg["pedestal_size_m"]
    off = cfg["pedestal_offset_m"]                     # pedestal centre from the table centre (towards the foot end)
    z_top = sz - top_t - 0.085                         # top of the pedestal: rails and tray above it
    ctx.box(p, "Plinth", (px - 0.10, py - 0.05, 0.045), (off, 0, 0.0225), base)
    h1 = z_top * 0.36
    ctx.rbox(p, "PedestalLower", (px - 0.075, py - 0.04, h1), (off, 0, 0.03 + h1 / 2), body, 0.015)
    ctx.rbox(p, "PedestalMiddle", (px - 0.035, py - 0.02, z_top * 0.42), (off, 0, z_top * 0.50), body, 0.015)
    ctx.rbox(p, "PedestalUpper", (px, py, z_top * 0.52), (off, 0, z_top * 0.74), body, 0.020)
    for k, (w, d, z) in enumerate(((px - 0.034, py - 0.019, z_top * 0.482), (px - 0.074, py - 0.039, z_top * 0.292))):
        ctx.box(p, f"StageSeam{k}", (w, d, 0.005), (off, 0, z), seam, collide=False)
    _badge(ctx, p, 0.12, (off, py / 2, z_top * 0.77))
    for k, sgn in enumerate((-1, 1)):                  # cross rails carrying the floating top
        x = off + sgn * (px / 2 - 0.055)
        ctx.rbox(p, f"Bracket{k}", (0.095, sy - 0.02, 0.090), (x, 0, z_top + 0.040), body, 0.014)
        ctx.cyl(p, f"StopRing{k}", 0.026, 0.006, "y", (x, sy / 2 - 0.008, z_top + 0.040), panel, collide=False)
        ctx.cyl(p, f"StopButton{k}", 0.017, 0.020, "y", (x, sy / 2 + 0.002, z_top + 0.040), ctx.looks.get("StopRed"), collide=False)
    ctx.rbox(p, "DetectorTray", (0.56, sy * 0.74, 0.050), (off, 0.04, z_top + 0.045), panel, 0.012)
    ctx.rbox(p, "TrayHandle", (0.36, 0.030, 0.022), (off, 0.04 + sy * 0.37 + 0.012, z_top + 0.045), body, 0.008, collide=False)
    zt = sz - top_t / 2
    ctx.rbox(p, "Top", (sx, sy, top_t), (0, 0, zt), body, 0.006)
    for k, sgn in enumerate((-1, 1)):                  # long accessory rails and their joints in the top
        ctx.box(p, f"SideRail{k}", (sx - 0.004, 0.004, top_t * 0.45), (0, sgn * (sy / 2 + 0.0005), zt), metal, collide=False)
        ctx.box(p, f"TopJoint{k}", (sx - 0.01, 0.003, 0.001), (0, sgn * (sy / 2 - 0.062), sz + 0.0001), panel, collide=False)
        ctx.box(p, f"EndCap{k}", (0.004, sy - 0.012, top_t * 0.80), (sgn * sx / 2, 0, zt), seam, collide=False)
    ctx.rbox(p, "PedalBar", (0.81, 0.10, 0.030), (off, py / 2 + 0.055, 0.020), base, 0.010)
    for k in range(4):
        ctx.rbox(p, f"Pedal{k}", (0.165, 0.070, 0.014), (off - 0.30 + 0.20 * k, py / 2 + 0.060, 0.040), seam, 0.005, collide=False)
    set_custom(grp.GetPrim(), "height_min", cfg["height_range_m"][0])
    set_custom(grp.GetPrim(), "height_max", cfg["height_range_m"][1])
    return p


def build_cabinet(ctx, item):
    """System cabinet (generator): white box on casters with a perforated grille."""
    cx, cy = item["center"]
    grp = ctx.group(f"{ctx.root}/Equipment/SystemCabinet", translate=(cx, cy, 0), rotate=(0, 0, item["yaw_deg"]), label="cabinet")
    p = str(grp.GetPath())
    if ctx.reference_asset(p, ctx.cfg["equipment"]["cabinet"].get("asset")):
        return p
    body, panel, seam = ctx.looks.get("EquipBody"), ctx.looks.get("EquipPanel"), ctx.looks.get("EquipSeam")
    sx, sy, sz = item["size_m"]
    foot = 0.115
    ctx.rbox(p, "Body", (sx, sy, sz - foot - 0.030), (0, 0, foot + (sz - foot - 0.030) / 2), body, 0.010)
    ctx.box(p, "LidSeam", (sx - 0.006, sy - 0.006, 0.006), (0, 0, sz - 0.029), seam, collide=False)
    ctx.rbox(p, "Lid", (sx, sy, 0.026), (0, 0, sz - 0.013), body, 0.008)
    ctx.box(p, "BottomSeam", (sx + 0.001, sy + 0.001, 0.004), (0, 0, foot + 0.035), seam, collide=False)
    ctx.box(p, "Vent", (sx * 0.72, 0.002, sz * 0.19), (0, sy / 2 + 0.0005, foot + sz * 0.20), ctx.looks.get("Vent"), uv="fit", collide=False)
    _badge(ctx, p, 0.10, (sx * 0.30, sy / 2, sz * 0.80))
    for k, (x, y) in enumerate(((-1, -1), (1, -1), (1, 1), (-1, 1))):
        ctx.cyl(p, f"Caster{k}", 0.045, 0.032, "y", (x * (sx / 2 - 0.07), y * (sy / 2 - 0.07), 0.045), seam)
        ctx.box(p, f"Fork{k}", (0.050, 0.046, 0.050), (x * (sx / 2 - 0.07), y * (sy / 2 - 0.07), 0.092), panel, collide=False)
    return p
