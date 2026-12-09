"""Generated fabric surface (mh_humans/fabric.py)."""

import numpy as np
import pytest

from mh_humans import fabric


def test_mm_per_uv_of_a_square():
    P = np.array([[0, 0, 0], [50, 0, 0], [50, 50, 0], [0, 50, 0]], float)          # 50 cm on half the texture width
    uv = P[:, :2] / 100.0
    assert fabric.mm_per_uv(P, [3, 3], [0, 1, 2, 0, 2, 3], uv) == pytest.approx(1000.0)


@pytest.mark.parametrize("kind", ["jersey", "twill"])
def test_fabric_keeps_the_mean_and_tiles(kind):
    n = 256
    flat = np.zeros((n, n, 3), np.float32) + [0.5, 0.5, 1.0]
    nrm, col, r = fabric.apply(flat, np.full((n, n, 3), 0.4, np.float32), None, 0.5, {"kind": kind, "roughness": 0.8}, 1)
    v = nrm * 2 - 1
    assert np.linalg.norm(v, axis=-1) == pytest.approx(np.ones((n, n)), abs=1e-5)
    assert abs(v[..., :2].mean()) < 0.01 and 0.02 < v[..., 0].std() < 0.5
    assert col.mean() == pytest.approx(0.4, abs=0.01) and r.mean() == pytest.approx(0.8, abs=0.02)
    edge = np.abs(r[:, 0] - r[:, -1]).mean()
    assert edge < 2.0 * np.abs(np.diff(r, axis=1)).mean()


def test_same_seed_same_fabric():
    a, b = (fabric.weave_height(64, 0.5, "twill", 2.4, np.random.default_rng(3)) for _ in range(2))
    assert np.array_equal(a, b)
