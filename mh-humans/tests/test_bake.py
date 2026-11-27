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
