import numpy as np

from sdg_humans import landmark_rules as rules


def _check_axes(axes):
    assert np.allclose(axes.T @ axes, np.eye(3), atol=1e-9)
    assert np.isclose(np.linalg.det(axes), 1.0)


def test_frames_axis_directions():
    lm = {"asis_L": (0.12, -0.10, 1.0), "asis_R": (-0.12, -0.10, 1.0), "psis_L": (0.045, 0.08, 1.0),
          "psis_R": (-0.045, 0.08, 1.0), "jugular_notch": (0, -0.08, 1.45), "xiphoid": (0, -0.12, 1.28),
          "C7_surf": (0, 0.06, 1.50), "T8_surf": (0, 0.10, 1.30),
          "acromion_L": (0.19, 0.0, 1.47), "scapula_spine_root_L": (0.08, 0.09, 1.42),
          "scapula_inferior_angle_L": (0.09, 0.10, 1.30),
          "acromion_R": (-0.19, 0.0, 1.47), "scapula_spine_root_R": (-0.08, 0.09, 1.42),
          "scapula_inferior_angle_R": (-0.09, 0.10, 1.30),
          "tragus_L": (0.07, -0.05, 1.62), "tragus_R": (-0.07, -0.05, 1.62),
          "infraorbital_L": (0.03, -0.12, 1.62), "infraorbital_R": (-0.03, -0.12, 1.62)}
    frames = rules.anatomical_frames(lm)
    assert set(frames) == {"pelvis", "thorax", "scapula_L", "scapula_R", "skull"}
    for name, (origin, axes) in frames.items():
        _check_axes(axes)
        assert axes[:, 0] @ rules.ANTERIOR > 0.5, name       # X anterior
        assert axes[:, 1] @ rules.SUPERIOR > 0.5, name       # Y superior
        assert axes[:, 2] @ rules.RIGHT > 0.5, name          # Z subject right
    assert np.allclose(frames["pelvis"][0], (0, -0.10, 1.0))


def test_spine_axes_follow_curve():
    centres = [(0, 0.0, 1.5), (0, 0.01, 1.4), (0, 0.03, 1.3)]
    for axes in rules.spine_axes(centres):
        _check_axes(axes)
        assert axes[:, 1][2] > 0.9 and axes[:, 2] @ rules.RIGHT > 0.99


def test_sphere_centre_ignores_a_bulge_vertically():
    rng = np.random.default_rng(0)
    d = rng.normal(size=(400, 3))
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    pts = np.array([0.03, -0.12, 1.6]) + 0.012 * d
    pts[d[:, 1] < -0.9, 1] -= 0.002                            # cornea bulge to the front (-Y)
    c = rules.sphere_centre(pts)
    assert abs(c[2] - 1.6) < 2e-4 and abs(c[0] - 0.03) < 2e-4


def test_ear_finds_concha_floor_and_tragus():
    """Side of the head (x = 0.075 m, left side) with a bowl (concha) 2 cm behind / 1.5 cm below the seed and a
    tragus bump in front of it."""
    seed = np.array([0.072, -0.06, 1.65])
    ys, zs = np.meshgrid(np.arange(-0.07, -0.02, 0.001), np.arange(1.61, 1.67, 0.001))
    ys, zs = ys.ravel(), zs.ravel()
    bowl = np.array([-0.045, 1.635])
    r = np.hypot(ys - bowl[0], zs - bowl[1])
    x = 0.075 - 0.008 * np.clip(1 - (r / 0.008) ** 2, 0, None)            # 8 mm deep concha
    tr = np.hypot(ys - (bowl[0] - 0.007), zs - bowl[1])
    x += 0.006 * np.clip(1 - (tr / 0.003) ** 2, 0, None)                    # tragus in front of it
    pts = np.c_[x, ys, zs]
    b = rules._Body(np.r_[pts, [[0, 0, 0.0], [0, 0, 1.70]]], {"hip_L": (0.09, 0, 0.9), "hip_R": (-0.09, 0, 0.9)})
    canal, tragus = rules._ear(b, seed, 1.0)
    assert np.allclose(b.p[canal][1:], bowl, atol=0.0025)
    assert abs(b.p[tragus][1] - (bowl[0] - 0.007)) < 0.002 and abs(b.p[tragus][2] - bowl[1]) < 0.003


def test_new_head_names_registered():
    assert "ear_canal" in rules.NAMES_BILATERAL and "pronasale" in rules.NAMES_MIDLINE
