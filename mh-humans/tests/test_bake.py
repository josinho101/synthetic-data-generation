"""Unreal bake (mh_humans/bake.py, pose_solve.py): mapping helpers, joint rules, clip plan, quaternions (no Unreal)."""

import numpy as np
import pytest

from mh_humans import bake, pose_solve


def test_surface_follow_moves_with_the_triangle_and_rotates_offsets():
    U = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0]], float)            # rest triangle in the XY plane
    off = np.array([[0.0, 0.0, 0.1]])                                  # a point 10 cm above it
    tv, bary = np.array([[0, 1, 2]]), np.array([[1 / 3, 1 / 3, 1 / 3]])
    R = np.array([[1, 0, 0], [0, 0, -1], [0, 1, 0]], float)            # posed: rotated 90 deg about X, moved +2 in X
    F = np.stack([U, U @ R.T + [2, 0, 0]])
    X = bake.surface_follow(F, U, tv, bary, off)
    centre = U.mean(0)
    assert X[0, 0] == pytest.approx(centre + off[0], abs=1e-6)
    assert X[1, 0] == pytest.approx(R @ centre + [2, 0, 0] + R @ off[0], abs=1e-6)   # offset turned with the surface


def test_weld_averages_co_located_vertices():
    P = np.array([[0, 0, 0], [0, 0, 0], [1, 0, 0]], float)            # vertices 0 and 1 share a rest position
    X = np.array([[[0, 0, 0], [0.2, 0, 0], [1, 0, 0]]], float)
    Y, n = bake.weld(P, X)
    assert n == 2
    assert Y[0, 0] == pytest.approx([0.1, 0, 0]) and Y[0, 1] == pytest.approx([0.1, 0, 0])
    assert Y[0, 2] == pytest.approx([1, 0, 0])


@pytest.mark.parametrize("za,mh", [("femur_L", "thigh_l"), ("patella_R", "thigh_r"), ("humerus_L", "upperarm_l"),
                                    ("radius_R", "lowerarm_r"), ("scapula_L", "clavicle_l"), ("carpus_R", "hand_r"),
                                    ("metacarpal3_L", "hand_l"), ("distal_phalanx2_hand_R", "hand_r"),
                                    ("talus_L", "foot_l"), ("metatarsal1_R", "ball_r"), ("skull", "head"),
                                    ("sacrum", "pelvis"), ("vertebra_T7", "SPINE"), ("rib4_L", "SPINE"),
                                    ("SkelOrigin", None)])
def test_za_driver_rules(za, mh):
    assert bake.za_driver(za) == mh


def test_clip_plan_from_config():
    cfg = {"clips": [{"name": "idle", "anim": "/x/idle", "loop": True}], "poses": ["hands_on_hip"], "pose_hold_s": 4.0}
    poses = {"timing": {"arms_up_s": 2.5, "arms_down_s": 2.2}, "arm_poses": {"hands_on_hip": {}}}
    plan = bake.clip_plan(cfg, poses)
    assert [c["name"] for c in plan] == ["idle", "hands_on_hip"]
    assert plan[0]["loop"] and plan[0]["end_s"] is None
    assert plan[1]["author"] and plan[1]["end_s"] == pytest.approx(8.7)


def test_quaternion_helpers_round_trip_and_local_convention():
    rng = np.random.default_rng(1)
    for _ in range(20):
        q = rng.normal(size=4)
        q /= np.linalg.norm(q)
        q = q if q[3] >= 0 else -q
        assert pose_solve.m_to_q(pose_solve.q_to_m(q)) == pytest.approx(q, abs=1e-9)
    parent, local = rng.normal(size=4), rng.normal(size=4)
    parent, local = parent / np.linalg.norm(parent), local / np.linalg.norm(local)
    child = pose_solve.qmul(parent, local)                            # Unreal: child world = parent world * local
    got = pose_solve.qmul(pose_solve.qinv(parent), child)
    assert abs(abs(float(np.dot(got, local))) - 1.0) < 1e-9


def test_ue_to_usd_matrix_is_the_same_motion_in_usd():
    t = np.array([0.0, 0.0, 0.02])
    to_usd = lambda p: 0.01 * (bake.UE_TO_USD @ p) + t                  # noqa: E731
    m = np.eye(4)
    m[:3, :3] = pose_solve.q_to_m([0, 0, np.sin(0.4), np.cos(0.4)])     # rotation about Z + a shift (Unreal cm)
    m[:3, 3] = [10.0, 20.0, 30.0]
    p_ue = np.array([5.0, -3.0, 100.0])
    u = bake.ue_to_usd_mat(m, t)
    moved = (u @ np.r_[to_usd(p_ue), 1.0])[:3]
    assert moved == pytest.approx(to_usd((m @ np.r_[p_ue, 1.0])[:3]), abs=1e-9)


def test_surface_offset_stops_at_the_gap_before_the_arm():
    rng = np.random.default_rng(0)
    torso = np.c_[rng.uniform(-15, 15, 4000), rng.uniform(-3, 3, 4000), rng.uniform(-4, 4, 4000)]   # lib: x, y, z
    arm = np.c_[rng.uniform(25, 30, 300), rng.uniform(-3, 3, 300), rng.uniform(-4, 4, 300)]           # left arm out
    pts = np.vstack([torso, arm])
    a = np.zeros(3)
    left = pose_solve.surface_offset(pts, a, np.array([20.0, 0, 0]), "left", 2.0, 4.0, 2.0)
    right = pose_solve.surface_offset(pts, a, np.array([-20.0, 0, 0]), "right", 2.0, 4.0, 2.0)
    assert left == pytest.approx(15.0, abs=0.2)
    assert right == pytest.approx(-15.0, abs=0.2)


def _qaxis(axis, deg):
    axis = np.asarray(axis, float) / np.linalg.norm(axis)
    h = np.radians(deg) / 2
    return np.r_[axis * np.sin(h), np.cos(h)]


def test_stand_holds_the_legs_and_removes_the_torso_turn():
    ident = [0, 0, 0, 0, 0, 0, 1]
    ref = {"ref_world": {"root": ident, "pelvis": [0, 0, 90, 0, 0, 0, 1], "spine_01": [0, 0, 100, 0, 0, 0, 1],
                         "thigh_l": [10, 0, 85, 0, 0, 0, 1]},
           "parents": {"root": "None", "pelvis": "root", "spine_01": "pelvis", "thigh_l": "pelvis"},
           "idle_keys": 2,
           "idle_local": {"pelvis": [list(_qaxis([0, 0, 1], -15))] * 2,                    # idle: pelvis turned
                          "spine_01": [list(pose_solve.qmul(_qaxis([0, 0, 1], -10), _qaxis([1, 0, 0], 8)))] * 2}}
    st = pose_solve.stand_tracks(ref, {"ref_joints": ["pelvis", "thigh_l"], "detwist": ["spine_01"]})
    assert st["positions"]["pelvis"] == pytest.approx([0, 0, 90])
    assert st["tracks"]["pelvis"][0] == pytest.approx([0, 0, 0, 1])                    # rest pelvis, no turn
    assert st["tracks"]["thigh_l"][1] == pytest.approx([0, 0, 0, 1])
    q = np.array(st["tracks"]["spine_01"][0])                                # tilt kept, turn removed
    fwd = pose_solve.q_to_m(q) @ [0, 1, 0]
    assert abs(np.degrees(np.arctan2(fwd[0], fwd[1]))) < 1e-6
    up = pose_solve.q_to_m(q) @ [0, 0, 1]
    assert np.degrees(np.arccos(up[2])) == pytest.approx(8.0, abs=1e-4)


def test_turn_steps_the_lead_foot_and_ends_on_the_turned_stand():
    I = [0, 0, 0, 1]
    W = {"root": [0, 0, 0] + I, "pelvis": [0, 0, 95] + I}
    for s, x in (("l", 10), ("r", -10)):                              # +X = left, +Y = front (Unreal)
        W.update({f"thigh_{s}": [x, 0, 90] + I, f"calf_{s}": [x, 1, 50] + I, f"foot_{s}": [x, 0, 8] + I,
                  f"ball_{s}": [x, 12, 2] + I})
    par = {"root": "None", "pelvis": "root"}
    for s in "lr":
        par.update({f"thigh_{s}": "pelvis", f"calf_{s}": f"thigh_{s}", f"foot_{s}": f"calf_{s}",
                    f"ball_{s}": f"foot_{s}"})
    ref = {"ref_world": W, "parents": par, "idle_keys": 90, "anim_fps": 30.0, "idle_local": {"pelvis": [I] * 90}}
    st = pose_solve.stand_tracks(ref, {"ref_joints": ["pelvis"] + [j for j in W if j[:2] in ("th", "ca", "fo", "ba")]})
    tt = pose_solve.turn_tracks(ref, st, 90.0, "left", {}, [0, 0, 0])
    k_end = len(tt["tracks"]["pelvis"]) - 1
    fwd_end = pose_solve.q_to_m(tt["tracks"]["pelvis"][k_end]) @ [0, 1, 0]
    # the body faces its left (+X) at the end: a left turn
    assert fwd_end @ [1, 0, 0] == pytest.approx(1.0, abs=1e-6)
    p_end = np.array(tt["positions"]["pelvis"][k_end])
    assert np.linalg.norm(p_end[:2]) == pytest.approx(0.0, abs=1e-3)   # turned about the root, no drop left
    assert p_end[2] == pytest.approx(95.0, abs=1e-3)
    assert tt["tracks"]["calf_l"][k_end] == pytest.approx(tt["tracks"]["calf_l"][0], abs=2e-3)   # straight again
    # the lead (left) foot swings first: its local rotation changes before the right one's
    k = int(0.4 * 30)
    assert tt["tracks"]["foot_l"][k] != pytest.approx(tt["tracks"]["foot_l"][0], abs=1e-3)
    assert tt["tracks"]["thigh_r"][k] != pytest.approx(tt["tracks"]["thigh_r"][0], abs=1e-6)       # weight shift only
    assert 1.2 < tt["duration_s"] < 1.6


def test_turn_degrees_accumulates_past_180():
    def rz(deg):
        m = np.eye(4)
        c, s = np.cos(np.radians(deg)), np.sin(np.radians(deg))
        m[:2, :2] = [[c, -s], [s, c]]
        return m
    assert bake.turn_degrees(np.stack([rz(-a) for a in np.linspace(0, 180, 30)])) == pytest.approx(-180.0, abs=0.01)
    assert bake.turn_degrees(np.stack([rz(a) for a in np.linspace(0, 180, 30)])) == pytest.approx(180.0, abs=0.01)


# ------------------------------------------------------------------------------------------------------- walk, gestures
def _standing_body():
    """A simple body (rest rotations identity, +X = left, +Y = front) with a synthetic source walk."""
    I = [0, 0, 0, 1]
    W = {"root": [0, 0, 0] + I, "pelvis": [0, 0, 95] + I}
    par = {"root": "None", "pelvis": "root"}
    for s, x in (("l", 10), ("r", -10)):
        W.update({f"thigh_{s}": [x, 0, 90] + I, f"calf_{s}": [x, 1.5, 50] + I, f"foot_{s}": [x, 0, 8] + I,
                  f"ball_{s}": [x, 12, 2] + I})
        par.update({f"thigh_{s}": "pelvis", f"calf_{s}": f"thigh_{s}", f"foot_{s}": f"calf_{s}", f"ball_{s}": f"foot_{s}"})
    n, keys = 150, 121
    ref = {"ref_world": W, "parents": par, "idle_keys": n, "anim_fps": 30.0, "idle_local": {"pelvis": [I] * n}}
    st = pose_solve.stand_tracks(ref, {"ref_joints": ["pelvis"] + [j for j in W if j[:2] in ("th", "ca", "fo", "ba")]})
    ph = 2 * np.pi * np.arange(keys) / 30.0                          # 4 cycles of 1 s; left leg in front at phase 0
    rot = lambda a: np.c_[np.zeros((keys, 3)), np.sin(a / 2), 0 * a, 0 * a, np.cos(a / 2)]       # noqa: E731  (about X)
    still = np.zeros(keys)
    local = {"pelvis": rot(still)}
    for s, sign in (("l", 1), ("r", -1)):
        local.update({f"thigh_{s}": rot(sign * 0.5 * np.cos(ph)), f"calf_{s}": rot(still), f"foot_{s}": rot(still),
                      f"ball_{s}": rot(still), f"upperarm_{s}": rot(-sign * (0.4 if s == "l" else 0.1) * np.cos(ph))})
    arms = {f"upperarm_{s}": I for s in "lr"}
    return ref, st, arms, {"keys": keys, "length": 4.0, "local": {j: v.tolist() for j, v in local.items()}}


def _feet(ref, spec, names=("foot", "ball")):
    """Root-space joint positions per key by forward kinematics, plus the root's way along the front."""
    W, par = ref["ref_world"], ref["parents"]
    out = {}
    for k in range(int(round(spec["duration_s"] * 30)) + 1):
        for s in "lr":
            x, q = np.array(spec["positions"]["pelvis"][k]), np.array(spec["tracks"]["pelvis"][k])
            for a in ("thigh", "calf", "foot", "ball"):
                j = f"{a}_{s}"
                x = x + pose_solve.q_to_m(q) @ (np.array(W[j][:3], float) - np.array(W[par[j]][:3], float))
                q = pose_solve.qmul(q, np.array(spec["tracks"][j][k]))
                if a in names:
                    out.setdefault(j, []).append(x + [0, spec.get("travel_cm", [0] * 999)[k], 0])
    return {j: np.array(v) for j, v in out.items()}


def _walk_cfg():
    import yaml
    return yaml.safe_load((bake.PROJECT_ROOT / "configs" / "bake.yaml").read_text())


def test_walk_keeps_planted_feet_still_and_joins_up():
    ref, st, arms, src = _standing_body()
    clips = pose_solve.walk_clips(ref, st, arms, src, _walk_cfg()["walk"], [0, 0, 0])
    assert set(clips) == {f"walk_{p}_{z}" for p in pose_solve.WALK_PARTS for z in ("short", "long")}
    for size in ("short", "long"):
        loop, start = clips[f"walk_loop_{size}"], clips[f"walk_start_{size}"]
        step = loop["step_cm"]
        for name in ("start", "loop", "stop_l", "stop_r"):
            for j, p in _feet(ref, clips[f"walk_{name}_{size}"], ("ball",)).items():
                assert p[:, 2].min() > 2.0 - 0.1                                    # never below the floor
                down = bake.planted(p / 100.0, 0.0003)                            # not while lifting off / landing
                still = np.linalg.norm(np.diff(p[:, :2], axis=0), axis=1)[down[:-1] & down[1:]]
                assert len(still) > 8 and still.max() < 0.1
        e = int(round(loop["duration_s"] * 30))
        assert loop["travel_cm"][e] == pytest.approx(2 * step, abs=0.01)
        s_end = int(round(start["duration_s"] * 30))
        for j in loop["tracks"]:
            assert loop["tracks"][j][e] == pytest.approx(loop["tracks"][j][0], abs=1e-4)          # closes
            assert start["tracks"][j][s_end] == pytest.approx(loop["tracks"][j][0], abs=1e-3)     # start -> loop
            assert clips[f"walk_stop_r_{size}"]["tracks"][j][0] == pytest.approx(loop["tracks"][j][0], abs=1e-3)
            assert clips[f"walk_stop_l_{size}"]["tracks"][j][0] == pytest.approx(loop["tracks"][j][e // 2], abs=1e-3)
            for part in ("stop_l", "stop_r"):                                         # ends on the stand
                assert clips[f"walk_{part}_{size}"]["tracks"][j][-1] == pytest.approx(
                    (st["tracks"].get(j) or [arms.get(j)])[0], abs=2e-3)


def test_walk_arms_swing_alike():
    ref, st, arms, src = _standing_body()
    loop = pose_solve.walk_clips(ref, st, arms, src, _walk_cfg()["walk"], [0, 0, 0])["walk_loop_long"]
    swing = {s: np.ptp([q[0] for q in loop["tracks"][f"upperarm_{s}"][:37]]) for s in "lr"}
    assert 0.3 < swing["r"] / swing["l"] < 1.5                                       # source: 0.25


def test_gestures_start_and_end_on_the_stand_with_planted_feet():
    ref, st, _, _ = _standing_body()
    cfg = _walk_cfg()["gestures"]
    for kind in cfg["clips"]:
        g = pose_solve.gesture_tracks(ref, st, kind, cfg, [0, 0, 0])
        for j, rows in g["tracks"].items():
            assert rows[0] == pytest.approx(rows[-1], abs=2e-3)
        for j, p in _feet(ref, g).items():
            assert np.abs(p - p[0]).max() < 0.1
    assert max(p[0] for p in g["positions"]["pelvis"]) == pytest.approx(cfg["shift_cm"], abs=0.1)   # weight_shift, left
