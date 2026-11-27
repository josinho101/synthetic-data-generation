"""Garment fixes: baked-shading flattening (compose.flatten_broad) and spatial push smoothing (garment_weights)."""

import numpy as np

from mh_humans.compose import flatten_broad
from mh_humans.garment_weights import _smooth_spatial


def test_flatten_removes_broad_band_keeps_seam():
    y = np.full((256, 256), 0.8, np.float32)
    y[150:190, :] *= 0.6                      # broad baked band (40 px)
    y[:, 100] *= 0.5                          # thin seam (1 px)
    mask = np.ones_like(y, bool)
    mask[:, 230:] = False                     # outside the UV island
    out = flatten_broad(y, mask, sigma_px=12, strength=1.0)
    band_before = y[170, 50] / y[60, 50]
    band_after = out[170, 50] / out[60, 50]
    assert band_before < 0.65 and band_after > 0.9
    assert out[60, 100] / out[60, 50] < 0.7    # seam kept
    assert np.array_equal(out[:, 230:], y[:, 230:])


def test_flatten_disabled_is_identity():
    y = np.random.default_rng(0).random((32, 32)).astype(np.float32)
    assert flatten_broad(y, y > 0, sigma_px=4, strength=0.0) is y


def test_spatial_smoothing_gives_stacked_layers_the_same_push():
    # two layers 3 mm apart (a folded-in hem): push only on the inner layer -> both end up nearly equal
    x = np.linspace(0, 0.2, 41)
    outer = np.c_[x, np.zeros_like(x), np.zeros_like(x)]
    inner = outer + [0, 0.003, 0]
    P = np.r_[outer, inner]
    f = np.r_[np.zeros(len(x)), np.full(len(x), 0.01)]
    s = _smooth_spatial(f, P, 0.025)
    mid = slice(10, 30)
    assert np.allclose(s[:len(x)][mid], s[len(x):][mid], atol=1e-3)
    assert 0.004 < s[mid].mean() < 0.006


def test_back_bridge_fills_a_lumbar_hollow():
    from mh_humans.garment_weights import back_bridge
    # back of a top as a grid (x, z); depth y has a 30 mm hollow between a hem bulge (z=0) and shoulder blades (z=0.3)
    x, z = np.meshgrid(np.linspace(-0.1, 0.1, 21), np.linspace(0, 0.3, 31), indexing="ij")
    y = 0.09 - 0.03 * np.sin(np.pi * z / 0.3)
    P = np.c_[x.ravel(), y.ravel(), z.ravel()]
    push = back_bridge(P, np.ones(len(P)), {"fill": 0.8, "cell_m": 0.01, "smooth_m": 0.02})
    mid = np.abs(P[:, 2] - 0.15) < 0.006
    assert 0.018 < push[mid].mean() < 0.026            # ~0.8 x 30 mm at the deepest point
    ends = (P[:, 2] < 0.004) | (P[:, 2] > 0.296)
    assert push[ends].max() < 0.008                    # the envelope's contact points barely move
    assert (push >= 0).all()


def test_axial_chain_order():
    from mh_humans.garment_weights import _axial_chain
    za = ["root", "pelvis", "vertebra_T1", "vertebra_L5", "vertebra_L1", "vertebra_T12", "vertebra_C7", "humerus_L"]
    assert [za[i] for i in _axial_chain(za)] == ["pelvis", "vertebra_L5", "vertebra_L1", "vertebra_T12",
                                                 "vertebra_T1", "vertebra_C7"]
    mh = ["root", "neck_01", "spine_02", "pelvis", "spine_01", "clavicle_l"]
    assert [mh[i] for i in _axial_chain(mh)] == ["pelvis", "spine_01", "spine_02", "neck_01"]
