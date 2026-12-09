"""Cloth repair and simulation inputs (mh_humans/cloth_sim.py), without Unreal and Isaac."""

import numpy as np
import pytest

from mh_humans import bake, cloth_sim as cs


def _sheet(n=21, cell=1.0):
    y, x = np.mgrid[0:n, 0:n]
    P = np.stack([x.ravel() * cell, y.ravel() * cell, np.zeros(n * n)], 1).astype(float)
    i = (np.arange(n - 1)[:, None] * n + np.arange(n - 1)).ravel()
    return P, np.concatenate([np.c_[i, i + 1, i + n + 1], np.c_[i, i + n + 1, i + n]])


def test_torn_cloth_is_pulled_together_and_the_rest_stays():
    P, T = _sheet()
    X = np.repeat(P[None], 2, 0)
    X[1, (P[:, 0] == 10) & (np.abs(P[:, 1] - 10) < 2), 0] += 4.0          # a row of points torn away
    out, moved = cs.repair_stretch(X, T, P, rings=6)
    E = cs.edges_of(T)
    L = lambda A: np.linalg.norm(A[E[:, 0]] - A[E[:, 1]], axis=1) / np.linalg.norm(P[E[:, 0]] - P[E[:, 1]], axis=1)   # noqa: E731
    assert L(X[1]).max() > 3 and L(out[1]).max() < 1.5 and moved > 0
    assert out[0] == pytest.approx(P, abs=1e-5)
    assert out[1][P[:, 0] == 0] == pytest.approx(P[P[:, 0] == 0], abs=1e-5)


def test_sound_cloth_is_not_touched():
    P, T = _sheet()
    out, moved = cs.repair_stretch(P[None] * 1.1, T, P)
    assert moved == 0 and np.array_equal(out, P[None] * 1.1)


def test_limits_in_front_and_behind():
    P, T = _sheet()
    N = np.tile([0.0, 0, 1], (len(P), 1))
    k = int(np.where((P[:, 0] == 10) & (P[:, 1] == 10))[0][0])
    assert cs.front_limit(P, N, np.array([[10, 10, 1.5]]))[k] == pytest.approx(1.2)
    assert cs.back_limit(P, N, np.array([[10, 10, -0.7]]))[k] == pytest.approx(0.7)
    assert cs.back_limit(P, N, np.array([[10, 10, 0.5]]))[k] == pytest.approx(-0.5)
    assert cs.room_behind(P, N, P - [0, 0, 2.0])[k] == pytest.approx(2.0)


def test_skin_stays_in_openings_only_where_unreal_has_it():
    P, T = _sheet(cell=0.01)
    keep = P[T].mean(1)[:, 0] > 0.15                                       # visible beyond 15 cm, covered before
    own = P[:, 0] > 0.10                                                   # Unreal's skin reaches 5 cm into the sleeve
    n = bake.keep_at_openings(keep, np.full(len(T), 3), T.ravel(), P, own, 0.03)
    x = P[T].mean(1)[:, 0]
    assert n > 0 and keep[x > 0.13].all() and not keep[x < 0.11].any()
