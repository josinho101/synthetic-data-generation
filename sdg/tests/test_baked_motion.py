"""Baked-human playback helpers (sdg_xray/baked_motion.py): clip timing, crossfade, path following, joint tracks."""

import math

import pytest

np = pytest.importorskip("numpy")     # baked playback runs in Isaac; the sdg venv has no numpy

from sdg_xray.baked_motion import (Behavior, ClipLibrary, FaceLayer, PathFollower, WalkPlan, approach_yaw, crossfade_weight,
                                   smooth_path)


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


# ------------------------------------------------------------------------------------------------------- planned walk
def _walk_library(short=0.35, long=0.65, fps=30.0, step_s=0.6):
    """Step clips of a walker whose feet jump: exact footprints, so any slip comes from the planner."""
    clips, rows = {}, []
    names = ["ball_l", "ball_r", "head"]

    def add(part, size, L):
        n = {"start": 48, "loop": 36, "stop_l": 51, "stop_r": 51}[part] + 1
        t = np.arange(n) / fps
        T1 = 1.0
        if part == "start":
            way = np.where(t < T1, 0.5 * L * (t / T1) ** (2 * T1 / step_s), 0.5 * L + L / step_s * (t - T1))
            at = {"r": np.where(t < T1 + 0.3, 0.0, 2 * L), "l": np.where(t < 0.5, 0.0, L)}
        elif part == "loop":                                      # from a right strike; root half a step behind it
            way = L / step_s * t
            at = {"r": np.where(t < step_s + 0.3, 0.5 * L, 2.5 * L), "l": np.where(t < 0.3, -0.5 * L, 1.5 * L)}
        else:
            x = np.clip((t - step_s) / 1.0, 0, 1)
            way = np.where(t < step_s, L / step_s * t, 1.5 * L - 0.5 * L * (1 - x) ** (2 / step_s))
            a, b = part[-1], "l" if part[-1] == "r" else "r"
            at = {a: np.where(t < step_s + 0.3, 0.5 * L, 1.5 * L), b: np.where(t < 0.3, -0.5 * L, 1.5 * L)}
        M = np.tile(np.eye(4), (n, 3, 1, 1))
        M[:, 0, :3, 3] = np.c_[np.full(n, 0.1), -(at["l"] - way), np.zeros(n)]
        M[:, 1, :3, 3] = np.c_[np.full(n, -0.1), -(at["r"] - way), np.zeros(n)]
        clips[f"walk_{part}_{size}"] = {"start": sum(len(r) for r in rows), "frames": n, "loop": part == "loop",
                                        "fps": fps, "step_m": L, "travel_m": list(way)}
        rows.append(M)
    for size, L in (("short", short), ("long", long)):
        for part in ("start", "loop", "stop_l", "stop_r"):
            add(part, size, L)
    return ClipLibrary({"mh_bake": {"fps": 15, "clips": clips}, "mh_names": names, "mh_world": np.concatenate(rows)})


def _planted_slip(lib, plan):
    """Largest way of the ball of the foot stood on while it carries the body."""
    worst, last, first = 0.0, None, None
    for f in plan.frames:
        ball = (1 - f["weight"]) * plan._ball(f["clip"], f["side"], f["t"]) + \
            f["weight"] * plan._ball(f["mix"], f["side"], f["t"])
        a = math.radians(f["yaw"] + 90)
        p = np.array([f["x"] + math.cos(a) * ball[0] - math.sin(a) * ball[1],
                      f["y"] + math.sin(a) * ball[0] + math.cos(a) * ball[1]])
        if f["side"] != last:
            first, last = p, f["side"]
        worst = max(worst, float(np.linalg.norm(p - first)))
    return worst


@pytest.mark.parametrize("length", [1.3, 1.9, 2.6, 3.17, 5.0])
def test_walk_plan_ends_on_the_target_with_planted_feet(length):
    lib = _walk_library()
    plan = WalkPlan(lib, smooth_path([(0, 0), (length, 0)]), 0.0, 0.9, 1 / 30)
    end = plan.frames[-1]
    assert math.hypot(end["x"] - length, end["y"]) < 1e-3 and abs(end["yaw"]) < 1e-6
    assert _planted_slip(lib, plan) < 1e-3
    assert 0.3 < plan.step_length < 0.67
    assert len(plan.frames) == pytest.approx((1.0 + (plan.steps - 1) * 0.6 + 1.1) * 30, abs=1)


def test_walk_plan_turns_about_the_standing_foot():
    lib = _walk_library()
    path = smooth_path([(0, 0), (2.5, 0), (4.5, 1.6)])
    plan = WalkPlan(lib, path, 12.0, 0.9, 1 / 30)
    end = plan.frames[-1]
    assert math.hypot(end["x"] - 4.5, end["y"] - 1.6) < 1e-3
    assert _planted_slip(lib, plan) < 0.01
    yaws = np.array([f["yaw"] for f in plan.frames])
    assert np.abs(np.diff(yaws)).max() < 70 / 30 + 1e-6
    off = [np.linalg.norm(path - [f["x"], f["y"]], axis=1).min() for f in plan.frames]
    assert max(off) < 0.12


def test_walk_plan_ends_on_the_target_after_a_late_bend():
    plan = WalkPlan(_walk_library(), smooth_path([(0, 0), (3.1, 0), (3.5, 0.33)]), 10.0, 0.9, 1 / 30)
    assert plan.residual < 0.02                                                # by its own steps, not by sliding


def test_smooth_path_keeps_the_ends_and_the_walkable_floor():
    pts = [(0, 0), (2, 0), (2, 2)]
    p = smooth_path(pts)
    assert np.allclose(p[0], pts[0]) and np.allclose(p[-1], pts[-1])
    assert np.linalg.norm(p - [2, 0], axis=1).min() > 0.1                       # the corner is cut ...
    tight = smooth_path(pts, lambda x, y: abs(y) < 1e-6 or abs(x - 2) < 1e-6)   # ... only over walkable floor
    assert np.linalg.norm(tight - [2, 0], axis=1).min() < 0.03


# ------------------------------------------------------------------------------------------------------- behaviour
def test_blinks_are_regular_short_and_repeatable():
    def run(seed):
        b = Behavior({}, seed)
        return [b.step(1 / 30)["blink"] for _ in range(30 * 120)]
    a = np.array(run("SD.00001/H0001"))
    assert a.max() == 1.0 and a.min() == 0.0
    starts = np.where((a[1:] > 0) & (a[:-1] == 0))[0]
    assert 18 <= len(starts) <= 60                                              # 2 - 6 s apart, some double
    assert (a > 0).mean() < 0.15
    assert run("SD.00001/H0001") == list(a) and run("SD.00002/H0002") != list(a)


def test_eyes_stay_in_front_in_a_pose_and_lead_a_turn():
    b = Behavior({}, "x")
    for _ in range(300):
        still = b.step(1 / 30, still=True)
    assert abs(still["left"]) < 1e-6 and abs(still["up"]) < 1e-6
    for _ in range(6):
        look = b.step(1 / 30, lead=1.0)
    assert look["left"] > 0.9


def test_gestures_only_where_they_fit():
    b = Behavior({"gestures": {"probability": 1.0}}, "x")
    clips = {"glance_left": 1.8, "weight_shift": 1.8, "nod": 1.1}
    assert b.gesture(clips, 1.0, ("glance_left", "weight_shift")) is None
    assert b.gesture(clips, 1.4, ("nod",)) == "nod"
    assert b.gesture(clips, 5.0, ()) is None
    assert Behavior({"gestures": {"enabled": False}}, "x").gesture(clips, 9.0, ("nod",)) is None


def test_face_layer_turns_with_the_head():
    lib = ClipLibrary({"mh_bake": {"fps": 15, "clips": {"idle": {"start": 0, "frames": 1}}}})
    lib.vis = {"/head": np.array([2, 5, 7])}
    lib.vis_slices = {"/head": slice(0, 9)}
    face = FaceLayer({"face_names": ["blink_50", "blink_100"], "face_paths": ["/head"], "face_axes": [np.eye(3)],
                      "face_mesh": [0, 0], "face_index": [5, 6],                # vertex 6 is not visible
                      "face_offsets": [[[0, -0.5, 0], [0, 0, 0]], [[0, -1.0, 0], [0, 0, 0]]]}, lib)
    flat = np.zeros(9, np.float32)
    head = np.eye(4)
    head[:3, :3] = [[0, -1, 0], [1, 0, 0], [0, 0, 1]]                          # 90 deg to the left
    face.add(flat, {"blink": 0.75}, head)
    assert np.allclose(flat.reshape(3, 3), [[0, 0, 0], [0.75, 0, 0], [0, 0, 0]])
