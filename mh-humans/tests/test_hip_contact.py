"""Hands on the hips (mh_humans/hip_contact.py) on synthetic shapes (no Unreal)."""

import numpy as np
import pytest

from mh_humans import head_contact as hc
from mh_humans import hip_contact as hip
from test_head_contact import _hand_skel, _skin

C = np.array([0.0, 2.0, 90.0])


def _tube(a=17.0, b=12.0, arms=True):
    """Elliptic trunk around C, with a sleeve hanging 35 cm out that must not count."""
    t, z = np.meshgrid(np.linspace(0, 2 * np.pi, 120, False), np.arange(-28, 28, 1.0))
    x = np.stack([a * np.cos(t), b * np.sin(t), z], -1).reshape(-1, 3)
    if arms:
        x = np.concatenate([x, np.stack([35 + 4 * np.cos(t), 4 * np.sin(t), z], -1).reshape(-1, 3)])
    return x + C


def test_trunk_surface_ignores_the_sleeve_and_adds_thickness():
    t = hip.Trunk(_tube(), C)
    assert t.point(0, 0) == pytest.approx(C + [17, 0, 0], abs=0.2)
    assert t.point(90, 5) == pytest.approx(C + [0, 12, 5], abs=0.2)
    assert t.normal(0, 0) == pytest.approx([1, 0, 0], abs=0.03)
    assert t.normal(180, 0) == pytest.approx([-1, 0, 0], abs=0.03)
    assert t.gap(C + np.array([[19.0, 0, 0], [15.0, 0, 0]])) == pytest.approx([2.0, -2.0], abs=0.2)
    assert hip.Trunk(_tube(), C, 0.8).gap(C + np.array([[19.0, 0, 0]])) == pytest.approx([1.2], abs=0.2)


@pytest.mark.parametrize("s", ["l", "r"])
def test_back_of_the_hand_touches_and_fingers_curl_away(s):
    skel = _hand_skel(s)
    hand = hc.Hand(skel, _skin(skel, s), s, step=1)
    trunk = hip.Trunk(_tube(), C)
    ang = 0.0 if s == "l" else 180.0
    n = trunk.normal(ang, 3)
    cfg = {"clearance_cm": 0.2, "curl_deg": [12, 16, 8], "curl_by_finger": {"pinky": 1.4}}
    out = hip.rest_back(hand, trunk, np.eye(3), trunk.point(ang, 3), n, cfg)
    assert out["min_gap_cm"] == pytest.approx(0.2, abs=0.05)
    assert out["back_gap_cm"] < 0.8
    w = hand.world(np.eye(3), out["wrist"], out["turn"])
    flat = hand.world(np.eye(3), out["wrist"], {})
    away = {f: (w[f"{f}_03_{s}"][1] - flat[f"{f}_03_{s}"][1]) @ n for f in ("index", "pinky")}
    assert away["index"] > 1.0 and away["pinky"] > away["index"]


def test_wrist_angles_straight_and_bent():
    skel = _hand_skel()
    hand = hc.Hand(skel, _skin(skel), "l", step=1)
    h = hand.p0["hand_l"]
    along = hand.p0["middle_01_l"] - h
    along /= np.linalg.norm(along)
    assert hip.wrist_angles(np.eye(3), h, h - 25 * along, hand)["bend"] == pytest.approx(0, abs=0.1)
    a = np.radians(40)
    f = np.cos(a) * along + np.sin(a) * np.array([1.0, 0, 0])
    out = hip.wrist_angles(np.eye(3), h, h - 25 * f, hand)
    assert out["bend"] == pytest.approx(40, abs=0.5) and abs(out["flexion"]) == pytest.approx(40, abs=1)
