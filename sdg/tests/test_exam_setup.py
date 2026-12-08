"""Continuous walk through the door, detector height per patient and the target of the light field."""

import sys
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")

REPO = Path(__file__).resolve().parents[2]
for path in (REPO / "sdg", Path(__file__).parent):
    sys.path.insert(0, str(path))

from sdg_xray import fov_target as ft  # noqa: E402
from sdg_xray.config import load_config  # noqa: E402
from sdg_xray.paths import CONFIG_DIR  # noqa: E402
from sdg_xray.visit import plan_visit  # noqa: E402

from test_pipeline import ROOM_JSON as ROOM_META  # noqa: E402

AXES = np.eye(3)                                        # right = x, up = y, beam = z


@pytest.fixture
def cfg():
    return load_config(CONFIG_DIR)


def _plate(z, half=2.0, dx=0.0):
    p = np.array([[-half + dx, -half, z], [half + dx, -half, z], [half + dx, half, z], [-half + dx, half, z]], float)
    return ft.triangles(p, [4], [0, 1, 2, 3])


def test_no_stop_between_the_corridor_and_the_detector(cfg):
    steps = plan_visit(ROOM_META, ["PA"], cfg)
    ops = [s["op"] for s in steps]
    first = ops.index("walk")
    assert ops[first:first + 4] == ["walk", "walk", "walk", "turn"]       # one chain: played as a single walk
    assert steps[first + 2]["target"] == "patient_stand"
    assert ops[-3:] == ["walk", "walk", "idle"]                           # and the same on the way out
    cfg["sequence"]["idle_s"]["entrance_marker"] = 2.0                    # the stop is still available
    steps = plan_visit(ROOM_META, ["PA"], cfg)
    assert any(s.get("say") == "Model idle on the entrance marker" for s in steps)


def test_detector_moves_once_the_patient_faces_it(cfg):
    steps = plan_visit(ROOM_META, ["PA", "LLAT"], cfg)
    k = [i for i, s in enumerate(steps) if s["op"] == "detector"]
    assert len(k) == 1 and steps[k[0] - 1]["op"] == "turn" and steps[k[0]]["duration"] == cfg["sequence"]["detector"]["move_s"]
    assert k[0] < next(i for i, s in enumerate(steps) if s["op"] == "arms")
    cfg["sequence"]["detector"]["move"] = False
    assert not any(s["op"] == "detector" for s in plan_visit(ROOM_META, ["PA"], cfg))


@pytest.mark.parametrize("chest,want", [(0.95, 0.95), (1.30, 1.30), (1.62, 1.62), (2.5, 1.81)])
def test_detector_and_tube_follow_the_patients_height(chest, want):
    """Short, average and tall patients; beyond the travel the detector stops at its limit. The front camera follows."""
    pytest.importorskip("pxr")
    from pxr import Usd, UsdGeom
    rooms = sorted((REPO / "output/rooms").glob("run-*/rooms/R0001/R0001.usd"))
    if not rooms:
        pytest.skip("no generated room")
    sys.path.insert(0, str(REPO / "room/isaac"))
    import compose_scene as cs
    stage = Usd.Stage.CreateInMemory()
    cs.compose_into(stage, rooms[-1], None, 1.55)
    cam = stage.GetPrimAtPath("/World/Room/Cameras/RealSense_D455_Front")
    z = lambda p: UsdGeom.Xformable(p).ComputeLocalToWorldTransform(0).ExtractTranslation()[2]     # noqa: E731
    above = z(cam) - z(stage.GetPrimAtPath(f"/World/Room/{cs.ARM}/TubeHead"))
    if not stage.GetPrimAtPath(f"/World/Room/{cs.CARRIAGE}").GetAttribute("sdg:travel_max").Get() == pytest.approx(1.81):
        pytest.skip("room without the PACE ET")
    h, moved = cs.set_detector_height(stage, chest)
    head = stage.GetPrimAtPath(f"/World/Room/{cs.ARM}/TubeHead")
    assert h == pytest.approx(want) and cs.detector_height(stage) == pytest.approx(want)
    assert z(head) == pytest.approx(want, abs=1e-4) and z(cam) - z(head) == pytest.approx(above, abs=1e-4)
    assert moved == ["RealSense_D455_Front"]


def test_target_pattern_has_the_size_of_the_field():
    p = ft.pattern([35, 43], 1.8, {"laser_width_share": 1.25})
    at = np.concatenate(p["lines"]) * 1.8 * 100
    assert np.abs(at).max(0) == pytest.approx([17.5, 21.5], abs=1e-6)
    assert np.linalg.norm(p["lines"][2], axis=1) * 180 == pytest.approx(np.full(len(p["lines"][2]), 5.0))
    assert np.abs(p["laser"][0][:, 0]).max() * 180 == pytest.approx(17.5 * 1.25)
    assert ft.pattern([35, 43], 1.8, {"laser": False, "ring_cm": 0})["laser"] == []


def test_rays_stop_at_the_first_surface():
    tris = np.concatenate([_plate(1.8), _plate(1.2, half=0.1)])           # a small body in front of the detector
    d = ft.cast([[0.0, 0.0], [0.2, 0.0], [5.0, 0.0]], tris, np.zeros(3), AXES)
    assert d[:2] == pytest.approx([1.2, 1.8]) and np.isinf(d[2])
    tilted = ft.triangles([[-1, -1, 1.0], [1, -1, 2.0], [1, 1, 2.0], [-1, 1, 1.0]], [4], [0, 1, 2, 3])     # z = 1.5 + x / 2
    u = 0.2
    assert ft.cast([[u, 0.0]], tilted, np.zeros(3), AXES)[0] == pytest.approx(1.5 / (1 - u / 2))


def test_ribbon_lies_on_the_surface_and_breaks_at_an_edge():
    line = np.stack([np.linspace(-0.15, 0.15, 61), np.zeros(61)], 1)
    tris = np.concatenate([_plate(1.8), _plate(1.2, half=0.1)])
    r = ft.ribbon(line, ft.cast(line, tris, np.zeros(3), AXES), 0.004, 0.0015, np.zeros(3), AXES)
    quads = r.reshape(-1, 4, 3)
    size = np.linalg.norm(quads[:, 1] - quads[:, 0], axis=1)
    assert len(quads) == 60 and (size < 1e-9).sum() == 2                 # both edges of the body: no line through the air
    z = quads[size > 1e-9][..., 2]
    assert np.all((np.abs(z - 1.1985) < 1e-4) | (np.abs(z - 1.7985) < 1e-4))
    width = np.linalg.norm(quads[:, 3] - quads[:, 0], axis=1)[size > 1e-9]
    assert width == pytest.approx(np.full(len(width), 0.004))
