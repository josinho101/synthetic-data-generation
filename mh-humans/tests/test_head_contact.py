"""Hands on the head (mh_humans/head_contact.py): surface distance and the resting hand, on synthetic shapes (no Unreal)."""

import numpy as np
import pytest

from mh_humans import head_contact as hc


def _ball(r=9.0, n=4000, centre=(0.0, 0.0, 160.0)):
    k = np.arange(n) + 0.5
    ph, th = np.arccos(1 - 2 * k / n), np.pi * (1 + 5 ** 0.5) * k
    return np.stack([np.cos(th) * np.sin(ph), np.sin(th) * np.sin(ph), np.cos(ph)], 1) * r + centre


def _hand_skel(s="l"):
    """A flat hand pointing down at x = 30: wrist, metacarpals, three finger joints each (identity rotations)."""
    sg = 1.0 if s == "l" else -1.0
    W = {f"lowerarm_{s}": [30 * sg, 0, 108, 0, 0, 0, 1], f"hand_{s}": [30 * sg, 0, 83, 0, 0, 0, 1]}
    par = {f"hand_{s}": f"lowerarm_{s}"}
    for i, f in enumerate(hc.DIGITS):
        y = 3.0 - 2.0 * i
        chain = [(f"{f}_metacarpal_{s}", 80.0), (f"{f}_01_{s}", 74.0), (f"{f}_02_{s}", 70.0), (f"{f}_03_{s}", 67.5)]
        for (j, z), q in zip(chain, [f"hand_{s}"] + [c[0] for c in chain]):
            W[j], par[j] = [30 * sg, y, z, 0, 0, 0, 1], q
    for (n, y, z), q in zip((("01", 4, 81), ("02", 6, 78), ("03", 7.5, 75)), (f"hand_{s}", f"thumb_01_{s}", f"thumb_02_{s}")):
        W[f"thumb_{n}_{s}"], par[f"thumb_{n}_{s}"] = [30 * sg, y, z, 0, 0, 0, 1], q
    return {"world_t0": W, "parents": par}


def _skin(skel, s="l", r=0.8):
    """Tubes of points around the bones."""
    W, out = skel["world_t0"], []
    for j, q in skel["parents"].items():
        a, b = np.array(W[q][:3], float), np.array(W[j][:3], float)
        if q.startswith("lowerarm"):
            continue
        ends = [(a, b)] + ([(b, b + 1.1 * (b - a))] if "_03_" in j else [])
        for p0, p1 in ends:
            for t in np.linspace(0, 1, 8):
                for k in np.linspace(0, 2 * np.pi, 8, False):
                    out.append(p0 + t * (p1 - p0) + [r * np.cos(k), r * np.sin(k), 0])
    return np.array(out)


def test_surface_gap_and_hair():
    bare = hc.Surface([0, 0, 160], _ball())
    assert bare.gap(np.array([[0, 0, 171.0], [5.0, 0, 160.0]])) == pytest.approx([2.0, -4.0], abs=0.05)
    assert bare.normal([0, 0, 1]) == pytest.approx([0, 0, 1], abs=0.02)
    hair = _ball(10.5)
    hair = hair[hair[:, 2] > 160]                                         # only on the upper half, 1.5 cm high
    s = hc.Surface([0, 0, 160], _ball(), hair)
    assert s.gap(np.array([[0, 0, 171.0], [0.0, 0, 149.0]])) == pytest.approx([0.5, 2.0], abs=0.1)


def test_hand_rests_on_the_ball_with_curved_fingers():
    skel = _hand_skel()
    hand = hc.Hand(skel, _skin(skel), "l", step=1)
    surf = hc.Surface([0, 0, 160], _ball())
    # palm down on the top of the ball: fingers (-z at rest) point to -x, the palm side (-x at rest) down
    R = np.array([[0, 0, 1.0], [0, 1.0, 0], [1.0, 0, 0]])
    R = R if np.linalg.det(R) > 0 else R @ np.diag([1, -1, 1])
    out = hc.rest_on(hand, surf, R, np.array([0, 0, 1.0]), np.array([0, 0, 1.0]), {"clearance_cm": 0.25})
    assert out["min_gap_cm"] > 0.2                                        # nothing inside ...
    assert all(out["tip_gap_cm"][f] < 0.8 for f in hc.DIGITS)             # ... and the fingertips lie on it
    assert all(sum(out["deg"][f]) > 15 for f in hc.DIGITS)                # bent around it


def test_second_hand_lies_over_the_first():
    surf = hc.Surface([0, 0, 160], _ball())
    finger = np.array([[x, y, 169.0 + 1.6] for x in np.linspace(-2, 2, 30) for y in np.linspace(-0.6, 0.6, 8)])
    both = surf.plus(finger)
    assert both.gap(np.array([[0, 0, 172.0]])) == pytest.approx([1.4], abs=0.1)        # on top of the finger
    assert both.gap(np.array([[0, 8.0, 168.0]])) == pytest.approx(surf.gap(np.array([[0, 8.0, 168.0]])), abs=0.1)


def test_skeleton_at_a_key_follows_the_spine():
    c, s = np.cos(np.radians(5) / 2), np.sin(np.radians(5) / 2)           # spine leans 5 deg about x at key 1
    skel = {"world_t0": {"root": [0, 0, 0, 0, 0, 0, 1], "spine": [0, 0, 100, 0, 0, 0, 1], "head": [0, 0, 150, 0, 0, 0, 1]},
            "parents": {"root": "None", "spine": "root", "head": "spine"}, "idle_local": {"spine": [[0, 0, 0, 1], [s, 0, 0, c]]}}
    same, moved = hc.at_key(skel, 0)["world_t0"], hc.at_key(skel, 1)["world_t0"]
    assert same["head"][:3] == pytest.approx([0, 0, 150]) and moved["spine"][:3] == pytest.approx([0, 0, 100])
    assert moved["head"][:3] == pytest.approx([0, -50 * np.sin(np.radians(5)), 100 + 50 * np.cos(np.radians(5))])
