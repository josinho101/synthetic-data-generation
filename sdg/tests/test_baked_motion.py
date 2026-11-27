"""Baked-human playback helpers (sdg_xray/baked_motion.py): clip timing, crossfade, path following, joint tracks."""

import math

import pytest

np = pytest.importorskip("numpy")     # baked playback runs in Isaac; the sdg venv has no numpy

from sdg_xray.baked_motion import ClipLibrary, PathFollower, approach_yaw, crossfade_weight


def _lib():
    data = {"mh_bake": {"fps": 15, "frames": 40, "clips": {
        "idle": {"start": 0, "frames": 16, "loop": True},
        "hands_on_hip": {"start": 16, "frames": 24, "loop": False,
                         "phases_s": {"up": [0, 0.5], "hold": [0.5, 1.0], "down": [1.0, 1.5]}}}}}
    za = np.tile(np.eye(4, dtype=np.float32), (40, 1, 1, 1))     # [frames, 1 joint, 4, 4]
    za[:, 0, 0, 3] = np.arange(40)                                  # x translation = frame number
    tracks = {"za_world": za, "za_names": np.array(["pelvis"]), "mh_world": np.zeros((40, 1, 4, 4), np.float32),
              "mh_names": np.array(["pelvis"])}
    return ClipLibrary(dict(data, **tracks))


def test_frame_codes_loop_and_clamp():
    lib = _lib()
    assert lib.frame_code("idle", 0.0) == 0.0
    assert lib.frame_code("idle", 1.0) == pytest.approx(0.0)          # 15 frames = one loop (16 samples, 0 == 15)
    assert lib.frame_code("idle", 0.5) == pytest.approx(7.5)
    assert lib.frame_code("hands_on_hip", 99.0) == 16 + 23           # non-looping clips clamp at the end
    assert lib.phase("hands_on_hip", "hold") == (0.5, 1.0)


def test_joint_tracks_interpolate():
    lib = _lib()
    m = lib.joints("za", 2.5)
    assert m.shape == (1, 4, 4)
    assert m[0, 0, 3] == pytest.approx(2.5)


def test_crossfade_weight():
    assert crossfade_weight(0.0, 0.3) == 0.0
    assert crossfade_weight(0.3, 0.3) == 1.0
    assert 0.4 < crossfade_weight(0.15, 0.3) < 0.6
    assert crossfade_weight(1.0, 0.0) == 1.0


def test_approach_yaw_shorter_way():
    assert approach_yaw(170.0, -170.0, 5.0) == pytest.approx(175.0)   # through 180, not back through 0
    assert approach_yaw(0.0, 30.0, 90.0) == pytest.approx(30.0)


def test_path_follower_speed_and_heading():
    f = PathFollower([(0, 0), (1, 0), (1, 1)], speed=1.0, turn_rate_dps=1000.0, start_yaw=0.0)
    assert f.length == pytest.approx(2.0)
    x = y = yaw = 0.0
    for _ in range(15):                                   # 0.5 s at 30 fps
        x, y, yaw = f.step(1 / 30)
    assert (x, y) == pytest.approx((0.5, 0.0), abs=1e-6)
    for _ in range(60):
        x, y, yaw = f.step(1 / 30)
    assert f.done and (x, y) == pytest.approx((1.0, 1.0), abs=1e-6)
    assert math.isclose(yaw % 360, 90.0, abs_tol=5.0)      # heading north at the end


def test_pingpong_clip():
    data = {"mh_bake": {"fps": 10, "frames": 11, "clips": {"idle": {"start": 0, "frames": 11, "loop": "pingpong"}}}}
    lib = ClipLibrary(data)
    assert lib.frame_code("idle", 0.5) == pytest.approx(5.0)
    assert lib.frame_code("idle", 1.0) == pytest.approx(10.0)
    assert lib.frame_code("idle", 1.3) == pytest.approx(7.0)        # on the way back
    assert lib.frame_code("idle", 2.0) == pytest.approx(0.0)


def test_motion_decoding():
    rng = np.random.default_rng(0)
    basis = rng.normal(size=(3, 6)).astype(np.float16)
    coef = rng.normal(size=(4, 3)).astype(np.float32)
    mean = rng.normal(size=6).astype(np.float32)
    data = {"clip_json": np.array('{"fps": 15, "frames": 4, "clips": {"idle": {"start": 0, "frames": 4, "loop": true}}}'),
            "mean": mean, "basis": basis, "coef": coef, "mesh_paths": np.array(["/a"]), "mesh_vertices": np.array([2]),
            "vis_offsets": np.array([0, 2]), "vis_index": np.array([0, 1])}
    lib = ClipLibrary(data)
    want = mean + 0.5 * (coef[1] + coef[2]) @ basis.astype(np.float32)
    assert lib.points(lib.coefficients(1.5)) == pytest.approx(want, abs=1e-4)
    assert lib.vis_slices["/a"] == slice(0, 6)
