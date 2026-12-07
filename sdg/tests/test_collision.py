"""Keeping a baked patient out of the room's objects (sdg_xray/collision.py)."""

import math

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("scipy")

from sdg_xray.collision import (ArmSkin, Clearance, Convex, Room, arm_part, arm_transforms, bend_axis, body_envelope,
                                plan_route, solve_arm)


def _box(name, lo, hi):
    return Convex(name, [[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])


def test_signed_distance_and_way_out():
    box = _box("b", (0, 0, 0), (1, 1, 1))
    s, n = box.distance(np.array([[0.5, 0.5, 1.2], [0.5, 0.9, 0.5]]))
    assert s == pytest.approx([0.2, -0.1]) and n[0] == pytest.approx([0, 0, 1]) and n[1] == pytest.approx([0, 1, 0])
    # a point near two faces leaves towards home
    _, n = box.distance(np.array([[0.96, 0.95, 0.5]]), home=np.array([0.5, 3.0, 0.5]))
    assert n[0] == pytest.approx([0, 1, 0])


def test_arm_parts_of_both_skeletons():
    assert arm_part("a/b/humerus_L") == ("l", "upper") and arm_part("upperarm_r") == ("r", "upper")
    for j in ("radius_R", "ulna_R", "carpus_R", "metacarpal2_R", "distal_phalanx3_hand_R", "lowerarm_r", "hand_r"):
        assert arm_part(j) == ("r", "fore")
    for j in ("scapula_L", "clavicle_l", "distal_phalanx3_foot_L", "spine_05", "skull", "femur_L"):
        assert arm_part(j) is None


def test_route_keeps_room_for_the_hands_but_passes_low_objects():
    envelope = [(0.0, 0.6, 0.18), (0.6, 1.0, 0.38)]
    table = _box("table", (1.5, -0.1, 0.64), (2.5, 1.0, 0.74))
    clear = Clearance(Room([table]), envelope, 0.05)
    path = plan_route([(0, 0), (4, 0)], clear)
    assert np.allclose(path[0], [0, 0]) and np.allclose(path[-1], [4, 0])
    assert clear.lack(path).max() < 0.02
    assert path[:, 1].min() < -0.45                                            # goes round it
    stool = _box("stool", (1.5, 0.25, 0.0), (2.5, 1.0, 0.24))                   # beside the feet: the hands pass above
    assert np.abs(plan_route([(0, 0), (4, 0)], Clearance(Room([stool]), envelope, 0.05))[:, 1]).max() < 0.03


def test_route_in_a_narrow_gap_stays_in_the_middle():
    walls = Room([_box("a", (1, 0.4, 0), (3, 1.5, 2)), _box("b", (1, -1.5, 0), (3, -0.4, 2))])
    path = plan_route([(0, 0.1), (4, 0.1)], Clearance(walls, [(0.0, 2.0, 0.38)], 0.08))
    inside = path[(path[:, 0] > 1.2) & (path[:, 0] < 2.8)]
    assert np.abs(inside[:, 1]).max() < 0.05
    assert np.abs(np.diff(path, 2, axis=0)).max() < 0.02                        # no zigzag


def test_no_route_through_a_wall():
    wall = Room([_box("w", (1, -9, 0), (1.2, 9, 2))])
    assert plan_route([(0, 0), (3, 0)], Clearance(wall, [(0.0, 2.0, 0.3)], 0.05)) is None


def _swinging_arm(frames=90):
    """A hanging left arm whose hand swings forward (-Y) and back."""
    a = 0.6 * np.sin(np.linspace(0, math.pi, frames)) ** 2
    sh = np.tile([0.2, 0.0, 1.4], (frames, 1))
    d = np.stack([0 * a, -np.sin(a), -np.cos(a)], 1)
    el, wr = sh + 0.3 * d, sh + 0.55 * d
    k = np.linspace(0.05, 0.65, 25)
    x = sh[:, None] + k[None, :, None] * d[:, None]
    return np.stack([sh, el, wr], 1), x, (k < 0.3).astype(float), (k >= 0.3).astype(float)


def test_arm_turns_away_smoothly_and_only_where_needed():
    joints, x, wu, wf = _swinging_arm()
    F = len(x)
    room = Room([_box("plate", (-1, -1, 0), (1, -0.28, 2))])
    place = (np.tile(np.eye(3), (F, 1, 1)), np.zeros((F, 3)))
    body = [(np.tile([0, 0, 0.9], (F, 1)), np.tile([0, 0, 1.35], (F, 1)), 0.11)]
    assert room.distance(x.reshape(-1, 3))[0].min() < -0.05                     # it would go in 5 cm
    th = solve_arm(room, x, wu, wf, joints, body, place)
    up, fore = arm_transforms(th, joints[:, 0], joints[:, 1], joints[:, 2], bend_axis(*joints.transpose(1, 0, 2)))
    y = x + wu[None, :, None] * (np.einsum("fij,fkj->fki", up[:, :3, :3], x) + up[:, None, :3, 3] - x) \
        + wf[None, :, None] * (np.einsum("fij,fkj->fki", fore[:, :3, :3], x) + fore[:, None, :3, 3] - x)
    assert room.distance(y.reshape(-1, 3))[0].min() > 0.0
    assert np.degrees(np.abs(np.diff(th, 2, axis=0)).max()) < 1.0                # no jerk
    assert th[:, 3].min() > -1e-6                                              # a straight elbow does not bend backwards
    assert np.abs(th[:3]).max() < 0.01 and np.abs(th[-3:]).max() < 0.01
    far = Room([_box("plate", (-1, -2, 0), (1, -1, 2))])
    assert not solve_arm(far, x, wu, wf, joints, body, place).any()


def test_arm_skin_moves_only_the_arm():
    skin = ArmSkin(["spine", "humerus_L", "radius_L"], [[0, 1], [1, 2], [2, 0]], [[1, 0], [0.5, 0.5], [1, 0]])
    p = np.zeros((3, 3))
    up, fore = np.eye(4), np.eye(4)
    up[0, 3], fore[0, 3] = 1.0, 2.0
    skin.move(p, "l", up, fore)
    assert p[:, 0] == pytest.approx([0.0, 1.5, 2.0])


def test_envelope_is_the_half_width_by_height():
    env = body_envelope(np.array([[0.1, 0, 0.1], [-0.4, 0, 0.8], [0.3, 0, 0.8]]))
    assert env == [(0.02, 0.3, 0.1), (0.6, 1.0, 0.4)]
