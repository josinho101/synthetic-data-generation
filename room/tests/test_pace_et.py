"""GE PACE ET: sizes and clearances of the pre-installation manual 5650146-8EN, measured on the built USD."""

import pytest
from pxr import Gf, Usd, UsdGeom, UsdLux

from sdg_room.config import apply_overrides
from sdg_room.photometry import room_lighting
from sdg_room.sampling.manifest import build_room_spec
from sdg_room.usd.build import build_room_usd

EQ = "/Room/Equipment"


@pytest.fixture(scope="module", params=["chest", "spine"])
def room(request, cfg, tmp_path_factory):
    c = apply_overrides(cfg, {"equipment.exam": request.param})
    spec = build_room_spec(c, 0)
    build = build_room_usd(c, spec, tmp_path_factory.mktemp(request.param), "test")
    return c, spec, Usd.Stage.Open(build["usd"])


def _box(stage, path):
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default"])
    r = cache.ComputeRelativeBound(stage.GetPrimAtPath(path), stage.GetPrimAtPath("/Room")).ComputeAlignedRange()
    assert not r.IsEmpty(), path
    return r.GetMin(), r.GetMax(), r.GetSize()


def test_component_sizes(room):
    _, _, stage = room                                   # room frame: x along the room, y along the beam
    for path, size in ((f"{EQ}/TubeStand/Rail", (0.368, 2.726, 0.095)), (f"{EQ}/Table/Top", (0.854, 2.350, None)),
                       (f"{EQ}/WallStand/Carriage/Detector/Housing", (0.620, None, None)),
                       (f"{EQ}/SystemCabinet", (0.970, 0.620, 0.932))):
        for got, want in zip(_box(stage, path)[2], size):
            assert want is None or got == pytest.approx(want, abs=0.004), path
    assert _box(stage, f"{EQ}/TubeStand")[1][2] == pytest.approx(2.291, abs=0.002)
    assert _box(stage, f"{EQ}/WallStand")[1][2] == pytest.approx(2.138, abs=0.002)
    assert 0.585 <= _box(stage, f"{EQ}/Table/Top")[1][2] <= 0.900


def test_clearances(room):
    _, spec, stage = room
    L, W = spec["footprint_m"]
    beam_x, face_y = spec["layout"]["equipment"]["detector"]["center"][:2]
    rail_lo, rail_hi, _ = _box(stage, f"{EQ}/TubeStand/Rail")
    assert rail_hi[0] - beam_x == pytest.approx(1.028, abs=0.002)         # rear of the rail to the centre line
    assert L - rail_hi[0] >= 0.420 and rail_lo[1] >= 0.204
    assert W - _box(stage, f"{EQ}/WallStand/Base")[1][1] >= 0.204 - 1e-6
    lo, hi, _ = _box(stage, f"{EQ}/Table/Top")
    assert lo[1] >= 0.076 and 2.140 - 0.002 <= face_y - hi[1] <= 2.285 + 0.002
    assert (lo[0] + hi[0]) / 2 == pytest.approx(beam_x, abs=1e-3)         # table on the beam line
    lo, hi, _ = _box(stage, f"{EQ}/SystemCabinet")
    assert L - hi[0] >= 0.203 and W - hi[1] >= 0.203


def test_source_position_and_travel(room):
    """Focal spot at the SID on the detector axis, beam towards the detector, every SID inside the rail travel."""
    c, spec, stage = room
    eq = spec["layout"]["equipment"]
    head = stage.GetPrimAtPath(f"{EQ}/TubeStand/Carriage/Arm/TubeHead")
    to_room = UsdGeom.Xformable(stage.GetPrimAtPath("/Room")).ComputeLocalToWorldTransform(0).GetInverse()
    m = UsdGeom.Xformable(head).ComputeLocalToWorldTransform(0) * to_room
    assert list(m.ExtractTranslation()) == pytest.approx(eq["focal_spot"], abs=1e-4)
    assert list(m.TransformDir(Gf.Vec3d(0, 1, 0))) == pytest.approx(eq["beam_axis"], abs=1e-6)
    face = _box(stage, f"{EQ}/WallStand/Carriage/Detector/Housing")[0][1]
    assert face + c["equipment"]["detector"]["plane_depth_m"] - m.ExtractTranslation()[1] == pytest.approx(eq["sid_m"], abs=1e-3)
    carriage = stage.GetPrimAtPath(f"{EQ}/TubeStand/Carriage")
    lo, hi = (carriage.GetAttribute(f"sdg:travel_{k}").Get() for k in ("min", "max"))
    assert hi - lo == pytest.approx(2.09)
    for sid in c["equipment"]["sid_m"].values():
        assert lo - 1e-6 <= eq["tube_stand"]["carriage_x_m"] + eq["sid_m"] - sid <= hi + 1e-6


def test_meshes_are_closed_and_face_outwards(room):
    """Signed volume of the rounded boxes and bars is positive (a flipped face would render dark)."""
    _, _, stage = room
    for path in (f"{EQ}/WallStand/Carriage/Detector/Housing", f"{EQ}/Table/Top", f"{EQ}/TubeStand/Carriage/CableLoop",
                 f"{EQ}/TubeStand/Carriage/Arm/TubeHead/Console/HandleLoop",
                 f"{EQ}/WallStand/Carriage/Detector/Handles/Handle_L"):
        mesh = UsdGeom.Mesh(stage.GetPrimAtPath(path))
        p, idx, k, vol = mesh.GetPointsAttr().Get(), mesh.GetFaceVertexIndicesAttr().Get(), 0, 0.0
        for n in mesh.GetFaceVertexCountsAttr().Get():
            for j in range(1, n - 1):
                vol += Gf.Dot(p[idx[k]], Gf.Cross(p[idx[k + j]], p[idx[k + j + 1]])) / 6
            k += n
        assert vol > 0, path


def test_only_objects_of_the_doc(room):
    _, spec, stage = room
    assert {p["kind"] for p in spec["layout"]["props"]} == {"chair", "apron_rack", "lead_screen"}
    assert not spec["layout"]["dropped"]
    # spine (SID 1.0 m): the source camera is ~0.2 m from a patient on the floor marker and sees only part of the body
    assert len(spec["layout"]["warnings"]) == (1 if spec["layout"]["equipment"]["exam"] == "spine" else 0)
    assert stage.GetPrimAtPath("/Room/CheckIn/CheckInMonitor") and not stage.GetPrimAtPath("/Room/CheckIn/Bench")


def test_checkin_furniture_switch(cfg, tmp_path):
    c = apply_overrides(cfg, {"room.changing_room.furniture": True})
    spec = build_room_spec(c, 0)
    stage = Usd.Stage.Open(build_room_usd(c, spec, tmp_path, "test")["usd"])
    assert stage.GetPrimAtPath("/Room/CheckIn/Bench") and stage.GetPrimAtPath("/Room/CheckIn/GownShelf")


@pytest.mark.parametrize("kind", ["diffuse", "directional"])
def test_lighting_types_keep_the_lux_target(cfg, tmp_path, kind):
    uniformity = []
    for level in ("low", "medium", "high"):
        c = apply_overrides(cfg, {"variations.lighting_type": {kind: 1}, "variations.contrast": {level: 1}})
        spec = build_room_spec(c, 0)
        exam = room_lighting(spec, c)["exam"]
        assert exam["estimated_lux_mean"] == pytest.approx(spec["lux_target"])
        assert bool(exam["lamps"]) == (kind == "directional")
        uniformity.append(exam["uniformity_min_over_mean"])
        stage = Usd.Stage.Open(build_room_usd(c, spec, tmp_path / level, "test")["usd"])
        on = [p for p in stage.Traverse() if p.IsA(UsdLux.RectLight) and "/Lights/" in str(p.GetPath())]
        assert len(on) == len(exam["panels_on"]) + len(exam["lamps"]) + 1            # + the check-in panel
    assert uniformity == sorted(uniformity, reverse=True)        # more contrast = less even light


def test_light_field_has_its_full_size_at_the_detector(room):
    import math
    c, spec, stage = room
    light = stage.GetPrimAtPath(f"{EQ}/TubeStand/Carriage/Arm/TubeHead/Collimator/FOVLight")
    reach = spec["layout"]["equipment"]["sid_m"] - UsdGeom.Xformable(light).GetOrderedXformOps()[0].Get()[1]
    ies = stage.GetRootLayer().ComputeAbsolutePath(UsdLux.ShapingAPI(light).GetShapingIesFileAttr().Get().path)
    rows = open(ies).read().split("\n")
    v, along_w = ([float(x) for x in rows[k].split()] for k in (5, 7))        # vertical angles; candela across the width
    edge = max(a for a, cd in zip(v, along_w) if cd >= 500)
    assert 2 * reach * math.tan(math.radians(edge)) * 100 == pytest.approx(c["equipment"]["tube_stand"]["fov_light"]["field_cm"][0], abs=2.0)
