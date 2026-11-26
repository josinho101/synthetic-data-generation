"""UV look-up of the MakeHuman-layout proxy (synthetic mesh; no assets needed)."""

import numpy as np

from mh_humans.correspondence import closest_on_triangles, project_to_surface, proxy


def grid_mesh(n=6):
    xs = np.linspace(0, 1, n)
    X, Y = np.meshgrid(xs, xs)
    pts = np.c_[X.ravel(), Y.ravel(), np.sin(X.ravel() * 3) * 0.1]
    uv = np.c_[X.ravel() + 1.0, Y.ravel()]                       # body UDIM tile like MetaHuman
    tris = []
    for i in range(n - 1):
        for j in range(n - 1):
            a, b, c, d = i * n + j, i * n + j + 1, (i + 1) * n + j, (i + 1) * n + j + 1
            tris += [[a, b, d], [a, d, c]]
    return {"points": pts, "uv": uv, "tris": np.array(tris)}


def test_proxy_roundtrip():
    mh = grid_mesh()
    rng = np.random.default_rng(0)
    P = rng.random((200, 3)) * [1, 1, 0] + [0, 0, 0.05]
    tri, bary, on = project_to_surface(P, mh["points"], mh["tris"])
    uv = (bary[:, :, None] * mh["uv"][mh["tris"][tri]]).sum(1)
    back = proxy(mh, uv)
    assert np.abs(back - on).max() < 1e-9


def test_closest_point_inside_and_outside():
    A, B, C = np.array([[0, 0, 0.]]), np.array([[1, 0, 0.]]), np.array([[0, 1, 0.]])
    p, b = closest_on_triangles(np.array([[0.2, 0.2, 1.0]]), A, B, C)
    assert np.allclose(p, [[0.2, 0.2, 0]]) and np.allclose(b.sum(1), 1)
    p, _ = closest_on_triangles(np.array([[2.0, -1.0, 0.0]]), A, B, C)
    assert np.allclose(p, [[1, 0, 0]])
