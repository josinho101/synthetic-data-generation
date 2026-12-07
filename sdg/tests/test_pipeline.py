"""Pure-Python tests (no Isaac Sim): config, input discovery, visit plan, arm targets, SD numbering, timeline."""

import copy
import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sdg_xray import sd as sdmod  # noqa: E402
from sdg_xray.config import ConfigError, load_config  # noqa: E402
from sdg_xray.paths import CONFIG_DIR, DEFAULT_HUMANS_ROOT, DEFAULT_ROOMS_ROOT, REPO_ROOT  # noqa: E402
from sdg_xray.sources import resolve_run, select_items  # noqa: E402
from sdg_xray.visit import plan_visit, projection_facing, room_anchors  # noqa: E402

HUMAN_JSON = {
    "id": "H9999",
    "landmarks": {name: {"rest_position_m": pos} for name, pos in {
        "vertex": [0.0, -0.077, 1.635], "iliac_crest_L": [0.116, 0.013, 1.009], "iliac_crest_R": [-0.116, 0.013, 1.009],
        "T7": [0.0, 0.0, 1.25]}.items()},
}
ROOM_JSON = {
    "id": "R9999",
    "placement": {"yaw_deg": 90.0},
    "entrance": {"out_normal": [-1, 0]},
    "anchors": {"stage": {
        "detector_normal": [1.0, 0.0, 0.0], "entrance_door": [1.6, -4.5, 0.0], "entrance_yaw_deg": -180.0,
        "patient_route": [{"step": s, "position": p} for s, p in (
            ("entrance", [1.6, -4.15, 0]), ("check_in", [1.59, -3.57, 0]), ("connecting_door", [1.59, -3.05, 0]),
            ("entrance_stand", [1.59, -2.5, 0]), ("patient_stand", [-1.58, 1.41, 0]))],
    }},
}


@pytest.fixture(scope="module")
def cfg():
    return load_config(CONFIG_DIR)


def _make_run(root: Path, kind: str, ids, status="ok", name="run-20260101-000000"):
    run = root / name
    for i in ids:
        folder = run / kind / i
        folder.mkdir(parents=True)
        (folder / f"{i}.usd").write_text("")
        (folder / f"{i}.json").write_text("{}")
    (run / "results.json").write_text(json.dumps({i: {"status": status} for i in ids}))
    return run


def test_default_config_valid(cfg):
    assert cfg["run"]["humans"]["count"] == 2 and cfg["run"]["rooms"]["count"] == 1
    assert cfg["run"]["exams"]["CHEST"] == ["PA", "LLAT", "RLAT"]


def test_unknown_projection_rejected():
    with pytest.raises(ConfigError, match="not defined"):
        load_config(CONFIG_DIR, {"run.exams": {"CHEST": ["PA", "XLAT"]}})


def test_latest_run_and_selection(tmp_path):
    _make_run(tmp_path, "humans", ["H0001", "H0002"], name="run-20260101-000000")
    newest = _make_run(tmp_path, "humans", ["H0001", "H0002", "H0003"], name="run-20260102-000000")
    _make_run(tmp_path, "humans", ["H0001"], status="failed", name="run-20260103-000000")   # nothing ok -> skipped
    run = resolve_run(tmp_path, "humans", tmp_path)
    assert run == newest
    assert [h["id"] for h in select_items(run, "humans", count=2)] == ["H0001", "H0002"]
    assert [h["id"] for h in select_items(run, "humans", ids=["H0003"])] == ["H0003"]
    with pytest.raises(ConfigError, match="only 3"):
        select_items(run, "humans", count=5)
    with pytest.raises(ConfigError, match="H0009"):
        select_items(run, "humans", ids=["H0009"])


def test_run_dir_given_directly(tmp_path):
    run = _make_run(tmp_path, "rooms", ["R0001"])
    assert resolve_run(run, "rooms", tmp_path) == run
    with pytest.raises(ConfigError):
        resolve_run(tmp_path / "missing", "rooms", tmp_path)


def test_room_anchors_and_facings():
    a = room_anchors(ROOM_JSON)
    assert a["entrance_out"][:2] == pytest.approx([0.0, -1.0])           # door faces -Y on the stage
    assert a["face_detector"][:2] == pytest.approx([-1.0, 0.0])          # detector normal points at the patient
    assert a["entrance_facing"][:2] == pytest.approx([0.0, 1.0])         # into the room
    d = a["face_detector"]
    left, right = projection_facing(d, "left"), projection_facing(d, "right")
    # RLAT (turn left): the patient's right side (facing rotated -90 deg) points at the detector (= d)
    right_side_after_left_turn = [left[1], -left[0]]
    assert right_side_after_left_turn == pytest.approx(d[:2])
    left_side_after_right_turn = [-right[1], right[0]]
    assert left_side_after_right_turn == pytest.approx(d[:2])


def test_plan_visit_order(cfg):
    steps = plan_visit(ROOM_JSON, ["PA", "LLAT", "RLAT"], cfg)
    walks = [s["target"] for s in steps if s["op"] == "walk"]
    assert walks == ["check_in", "entrance_stand", "patient_stand", "entrance_stand", "outside"]
    assert steps[0]["op"] == "spawn" and steps[0]["position"][:2] == pytest.approx([1.6, -6.0])
    assert steps[-2]["waypoints"][-1] == steps[0]["position"]           # leaves back to the start point outside
    fov = [(s["projection"], s["on"]) for s in steps if s["op"] == "fov"]
    assert fov == [("PA", True), ("PA", False), ("LLAT", True), ("LLAT", False), ("RLAT", True), ("RLAT", False)]
    for k, s in enumerate(steps):                                        # light is on exactly fov_on_s
        if s["op"] == "fov" and s["on"]:
            assert steps[k + 1]["op"] == "idle" and steps[k + 1]["duration"] == cfg["poses"]["timing"]["fov_on_s"]
            assert steps[k + 2]["op"] == "fov" and not steps[k + 2]["on"]
    arms = [(s["projection"], s["pose"]) for s in steps if s["op"] == "arms"]
    assert arms == [("PA", "hands_on_hip"), ("PA", "down"), ("LLAT", "hands_on_head"), ("LLAT", "down"),
                    ("RLAT", "hands_on_head"), ("RLAT", "down")]
    assert [s["index"] for s in steps] == list(range(1, len(steps) + 1))


def test_room_without_route_rejected(cfg):
    broken = json.loads(json.dumps(ROOM_JSON))
    broken["anchors"]["stage"]["patient_route"] = broken["anchors"]["stage"]["patient_route"][:3]
    with pytest.raises(ConfigError, match="entrance_stand"):
        plan_visit(broken, ["PA"], cfg)


def _library_like_skeleton():
    """Minimal skeleton with the motion library's joint names and T-pose-ish idle proportions (Y up, +Z front, cm)."""
    from pxr import Gf
    spec = [  # name, parent, local translation (cm)
        ("Root", None, (0, 0, 0)), ("Pelvis", "Root", (0, 95, 0)), ("Chest", "Pelvis", (0, 30, 0)),
        ("Head", "Chest", (0, 40, 0))]
    for side, sx, n in (("L", 1, "L"), ("R", -1, "R")):
        spec += [(f"{n}_Clavicle", "Chest", (sx * 3, 20, 3)), (f"{n}_UpArm", f"{n}_Clavicle", (sx * 16, -2, -5)),
                 (f"{n}_LoArm", f"{n}_UpArm", (sx * 1, -26, -2)), (f"{n}_Wrist", f"{n}_LoArm", (sx * 1, -24, 4)),
                 (f"{n}_MiddleFinger1", f"{n}_Wrist", (0, -2, 1)), (f"{n}_IndexFinger1", f"{n}_Wrist", (0, -2, 3)),
                 (f"{n}_PinkyFinger1", f"{n}_Wrist", (0, -2, -2))]
    paths = {}
    for name, parent, _ in spec:
        paths[name] = name if parent is None else f"{paths[parent]}/{name}"
    joints = [paths[name] for name, _, _ in spec]
    frame = ([Gf.Quatf(1, 0, 0, 0)] * len(spec), [Gf.Vec3f(*t) for _, _, t in spec])
    return joints, [frame, frame]


def test_pose_clip_ik_and_annotations(cfg, tmp_path):
    pytest.importorskip("pxr")
    from pxr import Gf, Usd, UsdSkel
    from sdg_xray import pose_clips
    joints, frames = _library_like_skeleton()
    for name, pose in cfg["poses"]["arm_poses"].items():
        info = pose_clips.write_pose_clip(str(tmp_path / f"{name}.usda"), name, joints, frames, pose, fps=30,
                                          blend_in_s=1.0, hold_s=2.0, blend_out_s=1.0)
        anchor = Gf.Vec3d(*info["posed"][pose["anchor"]])
        want = Gf.Vec3d(*pose["left"]["wrist_cm"])
        got_l = Gf.Vec3d(*info["posed"]["L_Wrist"]) - anchor
        got_r = Gf.Vec3d(*info["posed"]["R_Wrist"]) - anchor
        reach_ok = (Gf.Vec3d(*info["posed"]["L_Wrist"]) - Gf.Vec3d(0, 145, 0)).GetLength() < 50   # within arm length
        if reach_ok:
            assert (got_l - want).GetLength() < 1.0, (name, got_l)
            assert (got_r - Gf.Vec3d(-want[0], want[1], want[2])).GetLength() < 1.0, (name, got_r)  # mirrored
        assert info["start"] == [0, 30] and info["loop"] == [30, 90] and info["end"] == [90, 120]
        stage = Usd.Stage.Open(str(tmp_path / f"{name}.usda"))
        root = stage.GetPrimAtPath("/Root")
        assert root.IsA(UsdSkel.Animation) and root.GetAttribute("behavior:action:name").Get() == name
        tags = {c.GetAttribute("tag").Get(): (c.GetAttribute("start").Get(), c.GetAttribute("end").Get(),
                                              c.GetAttribute("track").Get()) for c in root.GetChildren()}
        assert tags == {name: (0, 120, 1), "ActionStart": (0, 30, 3), "ActionLoop": (30, 90, 2), "ActionEnd": (90, 120, 4)}
        assert "BehaviorActionAPI" in (root.GetMetadata("apiSchemas").GetAddedOrExplicitItems())
        anim = UsdSkel.Animation(root)
        first, hold = anim.GetRotationsAttr().Get(0), anim.GetRotationsAttr().Get(60)
        assert list(first) == list(frames[0][0])           # starts exactly at the idle pose
        assert list(hold) != list(first)                    # arms posed during the hold


def test_pose_clip_arms_twist_as_mirror_images(cfg):
    """Idle with one elbow bent sideways and the other almost straight (as in the motion library): both posed upper
    arms must still be mirror images, i.e. no extra twist on the straight-elbow side (wrung shoulder skin)."""
    pytest.importorskip("pxr")
    from pxr import Gf, UsdSkel
    from sdg_xray import pose_clips
    joints, frames = _library_like_skeleton()
    names = [j.split("/")[-1] for j in joints]
    rot, tr = frames[0]
    tr = list(tr)
    tr[names.index("L_Wrist")] = Gf.Vec3f(6, -24, 0)        # left elbow bent ~14 deg, to the side
    tr[names.index("R_Wrist")] = Gf.Vec3f(0, -24, 1.5)      # right elbow almost straight, bend plane forward
    parents = list(UsdSkel.Topology(joints).GetParentIndices())
    base = [pose_clips._local_matrix(r, t) for r, t in zip(rot, tr)]
    mirror = Gf.Matrix3d(-1, 0, 0, 0, 1, 0, 0, 0, 1)
    for name, pose in cfg["poses"]["arm_poses"].items():
        local = list(base)
        for i, m in pose_clips.posed_arm_locals(joints, parents, base, pose).items():
            local[i] = m
        world = pose_clips._fk(local, parents)
        left = world[names.index("L_UpArm")].ExtractRotationMatrix()
        right = world[names.index("R_UpArm")].ExtractRotationMatrix()
        diff = (mirror * left * mirror).GetTranspose() * right            # identity when mirror images
        angle = Gf.Rotation(Gf.Quatd(Gf.Matrix4d(1.0).SetRotate(diff).ExtractRotationQuat())).GetAngle()
        assert min(angle, 360 - angle) < 10, (name, angle)


def test_pose_config_rejected_when_malformed():
    with pytest.raises(ConfigError, match="wrist_cm"):
        load_config(CONFIG_DIR, {"poses.arm_poses.hands_on_head.left.wrist_cm": [1, 2]})


def test_sd_numbering_and_timeline(tmp_path):
    (tmp_path / "SD.00003").mkdir()
    (tmp_path / "other").mkdir()
    assert sdmod.next_sd_numbers(tmp_path, 2) == ["SD.00004", "SD.00005"]
    first, second = sdmod.create_run_dir(tmp_path / "sdg"), sdmod.create_run_dir(tmp_path / "sdg")
    assert first.name.startswith("run-") and second != first and second.name.startswith(first.name)  # same second: -2
    assert sdmod.next_sd_numbers(second, 1) == ["SD.00001"]                  # every run starts at SD.00001
    assert sdmod.timeline_path(tmp_path / "SD.00004", "CHEST", "R0001", False) == tmp_path / "SD.00004/CHEST/timeline.txt"
    assert sdmod.timeline_path(tmp_path / "SD.00004", "CHEST", "R0001", True) == tmp_path / "SD.00004/CHEST/R0001/timeline.txt"
    log = sdmod.Timeline(tmp_path / "SD.00004/CHEST/timeline.txt", {"sd": "SD.00004"})
    line = log.event(12.345, "Model loaded outside the room")
    log.close()
    text = (tmp_path / "SD.00004/CHEST/timeline.txt").read_text().splitlines()
    assert text[0] == "# sd: SD.00004" and text[-1] == "# status: ok"
    assert "t=   12.35s  Model loaded outside the room" in line


@pytest.mark.skipif(not any(DEFAULT_ROOMS_ROOT.glob("run-*")) or not any(DEFAULT_HUMANS_ROOT.glob("run-*")),
                    reason="no generated humans / rooms")
def test_real_inputs_plan(cfg):
    from sdg_xray.pipeline import build_jobs
    jobs = build_jobs(cfg)
    assert len(jobs["humans"]) == 2 and len(jobs["rooms"]) == 1
    for human in jobs["humans"]:
        assert 0.9 < human["chest_height_m"] < 1.6
        assert human["retarget"]["tags"] and human["rig"]
        if human["rig"] == "zanatomy_anatomical":
            assert human["retarget"]["config"] == "retarget_zanatomy" and len(human["annotation_points"]) == 32
            assert len(human["coco_points"]) == 18
    for steps in jobs["plans"].values():
        assert steps[0]["op"] == "spawn"


def _latest_human(rig: str):
    """(usd, meta) of the first human with this skeleton.rig in the newest finished humans run that has one."""
    for run in sorted(DEFAULT_HUMANS_ROOT.glob("run-*"), reverse=True):
        if not (run / "results.json").exists():
            continue
        for meta_path in sorted(run.glob("humans/*/*.json")):
            meta = json.loads(meta_path.read_text())
            if (meta.get("skeleton") or {}).get("rig", "mpfb_default") == rig:
                return str(meta_path.with_suffix(".usd")), meta
    return None


@pytest.mark.parametrize("rig", ["zanatomy_anatomical", "mpfb_default"])
def test_retarget_map_fits_real_human(cfg, rig):
    """The rig's retarget map (isaac.retarget_maps) names existing joints that form chains down the skeleton."""
    pytest.importorskip("pxr")
    from pxr import Usd, UsdSkel

    from sdg_xray.rig import check_tag_chains, retarget_for
    found = _latest_human(rig)
    if not found:
        pytest.skip(f"no generated human with rig {rig}")
    stage = Usd.Stage.Open(found[0])
    skel = next(UsdSkel.Skeleton(p) for p in stage.Traverse() if p.IsA(UsdSkel.Skeleton))
    block = retarget_for(cfg, rig)
    assert block["config"] == ("retarget_zanatomy" if rig == "zanatomy_anatomical" else "retarget_mpfb")
    assert check_tag_chains(skel.GetJointsAttr().Get(), block["tags"]) == []


def test_retarget_maps_config(cfg):
    from sdg_xray.rig import retarget_for, rig_id
    assert retarget_for(cfg, "zanatomy_anatomical")["tags"]["LeftForeArm"] == "ulna_L"
    assert retarget_for(cfg, "something_else")["config"] == "retarget_mpfb"          # default
    assert rig_id({}) == "default" and rig_id({"skeleton": {"rig": "zanatomy_anatomical"}}) == "zanatomy_anatomical"
    assert "LeftEye" not in cfg["retarget_zanatomy"]["tags"]
    with pytest.raises(ConfigError, match="retarget_maps"):
        load_config(CONFIG_DIR, {"isaac.retarget_maps": {"zanatomy_anatomical": "retarget_zanatomy"}})  # no default
    with pytest.raises(ConfigError, match="not a loaded"):
        load_config(CONFIG_DIR, {"isaac.retarget_maps.default": "retarget_nope"})


def test_tag_chain_check_finds_sibling_forearm():
    """ulna and radius both under the humerus (humans built before rig_parent_overrides): the hand is not below the
    tagged forearm, so elbow motion would not reach it."""
    from sdg_xray.rig import check_tag_chains
    base = "SkelOrigin/pelvis/vertebra_T7/clavicle_L/humerus_L"
    joints = ["SkelOrigin", "SkelOrigin/pelvis", "SkelOrigin/pelvis/vertebra_T7", "SkelOrigin/pelvis/vertebra_T7/clavicle_L",
              base, f"{base}/ulna_L", f"{base}/radius_L", f"{base}/radius_L/carpus_L"]
    tags = {"Hips": "pelvis", "Chest": "vertebra_T7", "LeftShoulder": "clavicle_L", "LeftArm": "humerus_L",
            "LeftForeArm": "ulna_L", "LeftHand": "carpus_L"}
    errors = check_tag_chains(joints, tags)
    assert len(errors) == 1 and "LeftHand (carpus_L) is not below LeftForeArm (ulna_L)" in errors[0]
    fixed = joints[:6] + [f"{base}/ulna_L/radius_L", f"{base}/ulna_L/radius_L/carpus_L"]
    assert check_tag_chains(fixed, tags) == []
    assert check_tag_chains(fixed, dict(tags, Head="skull")) == ["Head: joint 'skull' is not in the skeleton"]


# ----------------------------------------------------------------------------------------------------- annotations
def test_annotation_points_on_real_human(cfg):
    pytest.importorskip("pxr")
    from pxr import Gf, Usd, UsdGeom, UsdSkel

    from sdg_xray import annotations as an
    found = _latest_human("zanatomy_anatomical")
    if not found:
        pytest.skip("no generated Z-Anatomy human")
    usd, meta = found
    ann = copy.deepcopy(cfg["annotations"])
    if "ear_canal_L" not in (meta.get("landmarks") or {}):            # humans built before the ear canal landmark
        ann["landmarks"]["ear"] = {s: {"source": "skin", "point": f"tragus_{s[0].upper()}"} for s in ("left", "right")}
    points = an.build_points(usd, meta, ann)
    groups = [p["group"] for p in points]
    assert groups.count("vertebrae") == 24 and all(groups.count(g) == 2 for g in ("hip", "shoulder", "eye", "ear"))
    stage = Usd.Stage.Open(usd)
    skel = next(UsdSkel.Skeleton(p) for p in stage.Traverse() if p.IsA(UsdSkel.Skeleton))
    bind = {str(j).split("/")[-1]: Gf.Matrix4d(m) for j, m in zip(skel.GetJointsAttr().Get(),
                                                                  skel.GetBindTransformsAttr().Get())}
    rest = an.posed(points, bind)
    h = an.heights(points, rest)
    v = [h["vertebrae"][lv] for lv in cfg["annotations"]["vertebrae"]]
    assert all(a > b for a, b in zip(v, v[1:]))                      # C1 highest ... L5 lowest
    for side in ("left", "right"):
        assert h["hip"][side] < h["vertebrae"]["L5"] < h["shoulder"][side] < h["vertebrae"]["C1"]
        assert h["vertebrae"]["C1"] < h["ear"][side] < h["eye"][side] + 1.0
    # metadata points are in stage space (footwear lift on the SkelRoot): with the SkelRoot transform as the root,
    # the rest heights equal the metadata values
    root = UsdGeom.Xformable(skel.GetPrim()).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
    staged = an.heights(points, an.posed(points, {k: m * root for k, m in bind.items()}), ndigits=2)
    assert staged["hip"]["left"] == pytest.approx(meta["anatomy"]["points_m"]["greater_trochanter_l"][2] * 100, abs=0.02)
    ear_key = ann["landmarks"]["ear"]["left"]["point"]
    assert staged["ear"]["left"] == pytest.approx(meta["landmarks"][ear_key]["rest_position_m"][2] * 100, abs=0.25)
    assert all(i["joint"] == "skull" for p in points if p["group"] in ("eye", "ear") for i in p["influences"])
    # vertebra mid-points = bone mesh bounding-box centres (rest pose)
    t7 = next(p for p in stage.Traverse() if p.GetName() == "bone_vertebra_T7")
    centre = UsdGeom.Mesh(t7).ComputeLocalBound(0, "guide").ComputeAlignedRange().GetMidpoint()
    assert (rest[[p["name"] for p in points].index("T7")] - centre).GetLength() < 0.001
    # a rigid lift of the whole body raises every height by the same amount
    lift = Gf.Matrix4d(1.0).SetTranslate(Gf.Vec3d(0, 0, 0.1))
    lifted = an.heights(points, an.posed(points, {k: m * lift for k, m in bind.items()}))
    assert lifted["vertebrae"]["T7"] == pytest.approx(h["vertebrae"]["T7"] + 10.0, abs=0.11)
    rec = an.record(7, 1.25, {"step": 3, "op": "walk", "projection": "", "fov": 0}, h)
    assert rec["frame"] == 7 and rec["image"] == "000007" and rec["units"] == "cm"
    assert set(rec) == {"frame", "image", "time_s", "step", "op", "projection", "fov_light", "units", "reference",
                        "vertebrae", "hip", "shoulder", "eye", "ear"}
    json.dumps(rec)


def _skinned_stage():
    """Two joints (a at the origin, a/b 1 m up) and a 2-vertex mesh: v0 fully on b, v1 half a / half b."""
    from pxr import Gf, Usd, UsdGeom, UsdSkel, Vt
    stage = Usd.Stage.CreateInMemory()
    UsdSkel.Root.Define(stage, "/H")
    skel = UsdSkel.Skeleton.Define(stage, "/H/Skel")
    skel.CreateJointsAttr(["a", "a/b"])
    binds = [Gf.Matrix4d(1.0), Gf.Matrix4d(1.0).SetTranslate(Gf.Vec3d(0, 0, 1))]
    skel.CreateBindTransformsAttr(binds)
    skel.CreateRestTransformsAttr([binds[0], Gf.Matrix4d(1.0).SetTranslate(Gf.Vec3d(0, 0, 1))])
    mesh = UsdGeom.Mesh.Define(stage, "/H/base")
    mesh.CreatePointsAttr([(0.1, 0, 1.2), (0.0, 0.1, 1.0)])
    binding = UsdSkel.BindingAPI.Apply(mesh.GetPrim())
    binding.CreateJointIndicesPrimvar(False, 2).Set(Vt.IntArray([1, 0, 0, 1]))
    binding.CreateJointWeightsPrimvar(False, 2).Set(Vt.FloatArray([1.0, 0.0, 0.5, 0.5]))
    binding.CreateSkeletonRel().SetTargets([skel.GetPath()])
    return stage, binds


def test_skin_point_follows_linear_blend_skinning():
    pytest.importorskip("pxr")
    from pxr import Gf

    from sdg_xray import annotations as an
    stage, binds = _skinned_stage()
    skin = an._skin(stage.GetPrimAtPath("/H/base"), ["a", "a/b"], "mem")
    assert skin["influences"][0] == [("b", 1.0)] and skin["influences"][1] == [("a", 0.5), ("b", 0.5)]
    bind = {"a": binds[0], "b": binds[1]}
    pts = [an._point("ear", "left", "Ear L", skin["influences"][k], skin["points"][k], bind) for k in (0, 1)]
    bend = Gf.Matrix4d(1.0).SetRotate(Gf.Rotation(Gf.Vec3d(0, 1, 0), 90)) * binds[1]      # b turned 90 deg at 1 m
    world = {"a": binds[0], "b": bend}
    p0, p1 = an.posed(pts, world)
    # reference: linear-blend skinning of the same two vertices
    v0 = bend.Transform(binds[1].GetInverse().Transform(Gf.Vec3d(0.1, 0, 1.2)))
    v1 = (binds[0].Transform(Gf.Vec3d(0, 0.1, 1.0)) + bend.Transform(binds[1].GetInverse().Transform(Gf.Vec3d(0, 0.1, 1.0)))) * 0.5
    assert (p0 - v0).GetLength() < 1e-6 and (p1 - v1).GetLength() < 1e-6        # float32 mesh points
    assert an.joints_needed(pts) == ["a", "b"]


def test_sphere_centre():
    pytest.importorskip("pxr")
    from pxr import Gf

    from sdg_xray import annotations as an
    c = Gf.Vec3d(0.03, -0.12, 1.6)
    pts = [c + Gf.Vec3d(math.cos(a) * math.cos(b), math.sin(a) * math.cos(b), math.sin(b)) * 0.012
           for a in [i * 0.5 for i in range(13)] for b in [j * 0.3 - 1.2 for j in range(9)]]
    assert (an.sphere_centre(pts) - c).GetLength() < 1e-6


def test_annotation_landmark_sources_validated():
    from sdg_xray import annotations as an
    ok = {"landmarks": {"ear": {"left": {"source": "skin", "point": "ear_canal_L"}},
                        "eye": {"left": {"source": "mesh_centre", "mesh": "eye_L"}},
                        "hip": {"left": {"point": "greater_trochanter_l", "joint": "femur_L"}}}}
    assert an.validate_annotations(ok) == []
    bad = {"landmarks": {"ear": {"left": {"source": "skin"}}, "eye": {"left": {"source": "mesh_centre"}},
                         "hip": {"left": {"source": "bogus"}}, "nose": {"left": {}}}}
    errors = " ".join(an.validate_annotations(bad))
    assert "source skin needs point" in errors and "needs mesh" in errors and "'bogus'" in errors
    assert "nose: unknown group" in errors


def test_annotations_skip_mpfb_rig(cfg):
    pytest.importorskip("pxr")
    from sdg_xray import annotations as an
    found = _latest_human("mpfb_default")
    if not found:
        pytest.skip("no generated MPFB-rig human")
    assert an.build_points(found[0], found[1], cfg["annotations"]) == []


def _pinhole(width=200, height=100, fov_y_deg=60.0):
    """Camera at (0, -2, 1) looking along +Y (stage), Z up; Replicator-style row-vector view and projection."""
    from pxr import Gf
    cam_world = Gf.Matrix4d(1.0).SetLookAt(Gf.Vec3d(0, -2, 1), Gf.Vec3d(0, 0, 1), Gf.Vec3d(0, 0, 1)).GetInverse()
    view = cam_world.GetInverse()
    f = 1.0 / math.tan(math.radians(fov_y_deg) / 2)
    aspect, near, far = width / height, 0.1, 100.0
    proj = Gf.Matrix4d(f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) / (near - far), -1,
                       0, 0, 2 * far * near / (near - far), 0)
    return view, proj


def test_annotation_projection_and_overlay():
    pytest.importorskip("pxr")
    pytest.importorskip("PIL")
    from PIL import Image
    from pxr import Gf

    from sdg_xray import annotations as an
    view, proj = _pinhole()
    (x, y, front), (_, _, behind), (xr, yu, _) = an.project(
        [Gf.Vec3d(0, 0, 1), Gf.Vec3d(0, -3, 1), Gf.Vec3d(0.2, 0, 1.2)], view, proj, 200, 100)
    assert front and not behind
    assert (x, y) == pytest.approx((100, 50), abs=1e-6)              # on the optical axis: image centre
    assert xr > 100 and yu < 50                                       # +X right, up = smaller row
    img = Image.new("RGB", (200, 100), (0, 0, 0))
    points = [{"group": "vertebrae", "name": "T7", "label": "T7"}, {"group": "hip", "name": "left", "label": "Hip L"}]
    values = {"vertebrae": {"T7": 129.8}, "hip": {"left": 84.2}}
    style = {"marker_radius_px": 4, "font_size_px": 14, "frame_number": False, "colors": {"vertebrae": [255, 215, 0]}}
    an.draw_overlay(img, points, [(100.0, 50.0, True), (500.0, 50.0, True)], values, style, 3)
    assert img.getpixel((100, 50)) == (255, 215, 0)                  # dot at the projected pixel
    blank = Image.new("RGB", (200, 100), (0, 0, 0))
    an.draw_overlay(blank, points[1:], [(500.0, 50.0, True)], values, style, 3)
    assert blank.getbbox() is None                                    # a point outside the image draws nothing
    an.draw_overlay(blank, [], [], {}, dict(style, frame_number=True), 3)
    assert blank.getbbox() is not None                                # frame number in the corner


def test_annotation_config(cfg):
    assert cfg["annotations"]["overlay"]["enabled"] is True and cfg["annotations"]["enabled"] is True
    assert load_config(CONFIG_DIR, {"annotations.overlay.enabled": False})["annotations"]["overlay"]["enabled"] is False
    with pytest.raises(ConfigError, match="overlay.bogus"):
        load_config(CONFIG_DIR, {"annotations.overlay.bogus": 1})
    with pytest.raises(ConfigError, match="label_vertebrae"):
        load_config(CONFIG_DIR, {"annotations.overlay.label_vertebrae": "some"})


def test_no_overlay_flag(monkeypatch):
    sys.path.insert(0, str(ROOT / "scripts"))
    import run_pipeline
    seen = {}
    monkeypatch.setattr(run_pipeline, "run_pipeline", lambda cfg, **kw: seen.update(cfg=cfg) or 0)
    assert run_pipeline.main(["--no-overlay", "--dry-run"]) == 0
    assert seen["cfg"]["annotations"]["overlay"]["enabled"] is False


@pytest.mark.skipif(not any(DEFAULT_ROOMS_ROOT.glob("run-*")), reason="no generated rooms")
def test_fov_light_axis_matches_beam():
    """The FOV light is aimed along TubeHead +Y; check that this is the room's beam axis."""
    pytest.importorskip("pxr")
    from pxr import Gf, Usd, UsdGeom, UsdSkel
    run = resolve_run(None, "rooms", DEFAULT_ROOMS_ROOT)
    room = select_items(run, "rooms", count=1)[0]
    meta = json.loads(Path(room["json"]).read_text())
    stage = Usd.Stage.Open(room["usd"])
    head = stage.GetPrimAtPath("/Room/Equipment/TubeStand/Carriage/Arm/TubeHead")
    window = stage.GetPrimAtPath("/Room/Equipment/TubeStand/Carriage/Arm/TubeHead/Collimator/LightWindow")
    assert head and window
    m = UsdGeom.Xformable(head).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
    beam = m.TransformDir(Gf.Vec3d(0, 1, 0)).GetNormalized()
    want = Gf.Vec3d(*meta["anchors"]["stage"]["beam_axis"]).GetNormalized()
    assert Gf.Dot(beam, want) > 0.999


def test_compose_into_in_memory():
    pytest.importorskip("pxr")
    from pxr import Gf, Usd, UsdGeom, UsdSkel
    rooms = sorted(DEFAULT_ROOMS_ROOT.glob("run-*/rooms/R0001/R0001.usd"))
    if not rooms:
        pytest.skip("no generated rooms")
    sys.path.insert(0, str(REPO_ROOT / "room" / "isaac"))
    import compose_scene
    stage = Usd.Stage.CreateInMemory()
    info = compose_scene.compose_into(stage, rooms[-1], None, 1.25)
    assert stage.GetPrimAtPath("/World/Room/Markers/PatientStand").IsValid()
    assert math.isclose(info["detector_height_m"], 1.25, abs_tol=0.2)


def test_covered_skin_detection():
    """Skin under cloth (2 cm and 6 cm out) is covered; skin beyond the cloth's edge or under far cloth is not."""
    import numpy as np
    from sdg_xray import clothing
    xs = np.linspace(0.0, 0.4, 21)
    skin = np.array([[x, y, 0.0] for x in xs for y in (0.0, 0.1)])
    normals = np.tile([0.0, 0.0, 1.0], (len(skin), 1))
    def quad(x0, x1, z):     # two triangles over x in [x0, x1], y in [-0.05, 0.15]
        a, b, c, d = [x0, -0.05, z], [x1, -0.05, z], [x1, 0.15, z], [x0, 0.15, z]
        return np.array([[a, b, c], [a, c, d]], dtype=float)
    cloth = np.concatenate([quad(0.0, 0.1, 0.02), quad(0.1, 0.2, 0.06), quad(0.3, 0.4, 0.12)])
    covered = clothing.covered_vertices(skin, normals, cloth, max_dist_m=0.07)
    x = skin[:, 0]
    assert covered[x < 0.19].all()                          # 2 cm and 6 cm cloth (loose sleeve) cover the skin
    assert not covered[(x > 0.21) & (x < 0.29)].any()       # no cloth: skin stays
    assert not covered[x > 0.31].any()                      # cloth 12 cm away: too far, skin stays


def test_side_camera_balance_across_runs(tmp_path, cfg):
    """Each SD records one side camera; the dataset (all SDs, across runs) keeps the configured shares."""
    from sdg_xray.capture import cameras_for_sd, choose_group_options
    groups = {"side": {"LEFT": 0.5, "RIGHT": 0.5}}
    first = choose_group_options(tmp_path, groups, 2)
    assert sorted(p["side"] for p in first) == ["LEFT", "RIGHT"]           # 2 patients: one each
    for i, pick in enumerate(first):                                         # record them as a finished run
        sdmod.write_json(tmp_path / "run-20260101-000000" / f"SD.{i + 1:05d}" / "sd_info.json",
                         {"capture": {"groups": pick}})
    sdmod.write_json(tmp_path / "run-20260102-000000" / "SD.00001" / "sd_info.json",
                     {"capture": {"groups": {"side": "LEFT"}}})
    nxt = choose_group_options(tmp_path, groups, 1)                          # next run: 2 LEFT vs 1 RIGHT -> RIGHT
    assert nxt == [{"side": "RIGHT"}]
    skew = choose_group_options(tmp_path / "empty", {"side": {"LEFT": 0.75, "RIGHT": 0.25}}, 8)
    assert [p["side"] for p in skew].count("LEFT") == 6
    cams = {"cameras": {"FAR_LEFT": {"camera": "CeilingCam_FarLeft"}, "LEFT": {"rig": "L", "group": "side"},
                        "RIGHT": {"rig": "R", "group": "side"}}}
    names = [c["name"] for c in cameras_for_sd(cams, {"side": "RIGHT"})]
    assert "RIGHT" in names and "LEFT" not in names and "FAR_LEFT" in names


def test_capture_config_validation():
    with pytest.raises(ConfigError, match="not cameras of group"):
        load_config(CONFIG_DIR, {"capture.enabled": True, "capture.groups.side": {"LEFT": 0.5, "BACK": 0.5}})
    with pytest.raises(ConfigError, match="capture.fps must divide"):
        load_config(CONFIG_DIR, {"capture.enabled": True, "capture.fps": 4})
    with pytest.raises(ConfigError, match="disabled but has a share"):
        load_config(CONFIG_DIR, {"capture.enabled": True, "capture.cameras.LEFT.enabled": False})
    load_config(CONFIG_DIR, {"capture.enabled": True, "capture.cameras.LEFT.enabled": False,
                             "capture.groups.side.LEFT": 0})


def test_capture_fps_and_disabled_camera(cfg):
    from sdg_xray.capture import cameras_for_sd, every_n_frames
    assert cfg["capture"]["fps"] == 2 and every_n_frames(cfg) == 15        # 30 fps simulation -> every 15th frame
    cams = {"cameras": {"FAR_LEFT": {"camera": "CeilingCam_FarLeft"},
                        "CHECK_IN": {"camera": "CeilingCam_CheckIn", "enabled": False},
                        "FRONT": {"rig": "F", "enabled": True}, "LEFT": {"rig": "L", "group": "side"}}}
    picked = cameras_for_sd(cams, {"side": "LEFT"})
    assert [c["name"] for c in picked] == ["FAR_LEFT", "FRONT", "LEFT"]      # CHECK_IN: enabled: false
    assert all("enabled" not in c for c in picked)


# ----------------------------------------------------------------------------------------------------------- COCO
def test_coco_config(cfg):
    from sdg_xray import coco
    c = cfg["annotations"]["coco"]
    assert coco.enabled(cfg["annotations"]) and list(c["keypoints"]) == list(coco.KEYPOINTS)
    assert len(coco.KPT_COLOR) == len(coco.KEYPOINTS) and len(coco.LIMB_COLOR) == len(coco.SKELETON)
    assert max(max(e) for e in coco.SKELETON) == len(coco.KEYPOINTS)
    bad = dict(c, bogus=1, bbox="x", keypoints=dict(c["keypoints"], neck={"source": "midpoint", "of": ["nose"]}),
               depth_tolerance_m={"tail": 0.1})
    errors = " ".join(coco.validate_coco(bad))
    assert "coco.bogus" in errors and "bbox must be" in errors and "needs `of" in errors and "tail" in errors
    swapped = dict(c, keypoints={k: c["keypoints"][k] for k in reversed(coco.KEYPOINTS)})
    assert "in this order" in " ".join(coco.validate_coco(swapped))
    sys.path.insert(0, str(ROOT / "scripts"))
    import run_pipeline
    assert run_pipeline.parse_args(["--no-coco"]).no_coco


def test_coco_points_on_real_human(cfg):
    pytest.importorskip("pxr")
    from pxr import Gf, Usd, UsdGeom, UsdSkel

    from sdg_xray import annotations as an
    from sdg_xray import coco
    found = _latest_human("zanatomy_anatomical")
    if not found:
        pytest.skip("no generated Z-Anatomy human")
    usd, meta = found
    ann = copy.deepcopy(cfg["annotations"])
    lm = meta.get("landmarks") or {}
    if "ear_canal_L" not in lm or "pronasale" not in lm:                # humans built before these landmarks
        kp = ann["coco"]["keypoints"]
        kp["nose"] = {"source": "skin", "point": "nasion"}
        kp["left_ear"], kp["right_ear"] = ({"source": "skin", "point": f"tragus_{s}"} for s in "LR")
    points = coco.build_points(usd, meta, ann)
    assert [p["name"] for p in points] == list(coco.KEYPOINTS)
    stage = Usd.Stage.Open(usd)
    skel = next(UsdSkel.Skeleton(p) for p in stage.Traverse() if p.IsA(UsdSkel.Skeleton))
    bind = {str(j).split("/")[-1]: Gf.Matrix4d(m) for j, m in zip(skel.GetJointsAttr().Get(),
                                                                  skel.GetBindTransformsAttr().Get())}
    root = UsdGeom.Xformable(skel.GetPrim()).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
    pos = dict(zip(coco.KEYPOINTS, an.posed(points, {k: m * root for k, m in bind.items()})))
    pm = meta["anatomy"]["points_m"]
    assert (pos["left_hip"] - Gf.Vec3d(*pm["hip_l"])).GetLength() < 1e-4
    assert (pos["neck"] - (Gf.Vec3d(*pm["glenohumeral_l"]) + Gf.Vec3d(*pm["glenohumeral_r"])) * 0.5).GetLength() < 1e-4
    z = {k: v[2] for k, v in pos.items()}
    assert z["left_ankle"] < z["left_knee"] < z["left_hip"] < z["left_shoulder"] < z["left_ear"] < z["left_eye"] + 0.01
    assert pos["left_eye"][0] > 0 > pos["right_eye"][0]                 # subject's left = +X
    block = coco.frame_block(points, list(pos.values()), {})
    assert block["keypoints_3d"]["neck"]["height_cm"] == pytest.approx(z["neck"] * 100, abs=0.06)
    json.dumps(block)


def test_coco_projection_visibility_and_files():
    pytest.importorskip("pxr")
    pytest.importorskip("PIL")
    from PIL import Image
    from pxr import Gf

    from sdg_xray import annotations as an
    from sdg_xray import coco
    view, proj = _pinhole()                                            # camera at (0, -2, 1) looking along +Y
    pts = [Gf.Vec3d(0, 0, 1)] * len(coco.KEYPOINTS)
    pts[1] = Gf.Vec3d(0, -3, 1)                                         # behind the camera
    pts[2] = Gf.Vec3d(5, 0, 1)                                          # outside the image
    cam = coco.camera_points(pts, view, proj, 200, 100)
    assert cam[0][:2] == pytest.approx(an.project(pts[:1], view, proj, 200, 100)[0][:2])
    assert cam[0][2] == pytest.approx(2.0) and cam[1] is None
    depth = [[2.0] * 200 for _ in range(100)]                           # the keypoint's own surface: visible
    kps = coco.keypoints(cam, (200, 100), cam, depth, {"nose": 0.02})
    assert kps[0][2] == 2 and kps[1] == [0.0, 0.0, 0] and kps[2][2] == 0
    depth = [[1.5] * 200 for _ in range(100)]                           # something 50 cm in front of it
    kps = coco.keypoints(cam, (200, 100), cam, depth, {"nose": 0.02, "left_hip": 0.6})
    assert kps[0][2] == 1 and kps[11][2] == 2                           # within the hip's tolerance
    assert coco.keypoints(cam, (200, 100))[0][2] == 2                   # no depth: in the image = visible
    rows = [(3, 10, 20, 50, 80, 0.0), (4, 0, 0, 5, 5, 0.0)]
    data = {"data": [dict(zip(("semanticId", "x_min", "y_min", "x_max", "y_max", "occlusionRatio"), r)) for r in rows],
            "info": {"idToLabels": {"3": {"class": "person"}, "4": {"class": "table"}}}}
    assert coco.bbox_from_replicator(data, "person") == [10.0, 20.0, 41.0, 61.0]
    assert coco.bbox_from_replicator({"data": []}, "person") is None
    box = coco.bbox_from_keypoints(kps, (200, 100))
    assert box[0] < 100 < box[0] + box[2]
    f = coco.CocoFile()
    f.add(1, "RGB/000001.png", (200, 100), kps, box)
    f.add(2, "RGB/000002.png", (200, 100), kps, None)                   # no person in view: image without annotation
    out = json.loads(json.dumps(f.content()))
    assert len(out["images"]) == 2 and len(out["annotations"]) == 1
    ann0 = out["annotations"][0]
    assert len(ann0["keypoints"]) == 3 * len(coco.KEYPOINTS) and ann0["num_keypoints"] == sum(k[2] > 0 for k in kps)
    assert out["categories"][0]["keypoints"][-1] == "neck"
    img = coco.draw(Image.new("RGB", (200, 100)), kps, box)
    assert img.getpixel((100, 50)) != (0, 0, 0)


def test_overlay_output_option():
    from sdg_xray import annotations as an
    for out in ("separate", "rgb"):
        assert not [e for e in an.validate_annotations({"overlay": {"output": out}}) if "output" in e]
    assert any("output" in e for e in an.validate_annotations({"overlay": {"output": "both"}}))


def test_camera_sets_give_each_sd_its_cameras():
    from sdg_xray.capture import cameras_of_set, validate_capture
    cfg = load_config(CONFIG_DIR, {"capture.camera_sets": [["FAR_LEFT", "LEFT"], ["FAR_RIGHT", "RIGHT"]]})["capture"]
    names = [[c["name"] for c in cameras_of_set(cfg, i)] for i in range(3)]
    assert names == [["FAR_LEFT", "LEFT"], ["FAR_RIGHT", "RIGHT"], ["FAR_LEFT", "LEFT"]]
    assert all("enabled" not in c for c in cameras_of_set(cfg, 0))
    assert any("NOPE" in e for e in validate_capture(dict(cfg, camera_sets=[["NOPE"]])))


def test_annotation_rate_must_divide_the_capture_rate():
    assert load_config(CONFIG_DIR, {"capture.fps": 30, "annotations.fps": 1})["annotations"]["fps"] == 1
    with pytest.raises(ConfigError, match="annotations.fps"):
        load_config(CONFIG_DIR, {"capture.fps": 2, "annotations.fps": 30})
