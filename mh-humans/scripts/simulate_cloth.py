#!/usr/bin/env python3
"""Cloth simulation of recorded garments. Runs in Isaac Sim's python (Newton, Warp), started by mh_humans/cloth_sim.py:

  <isaac-sim>/python.sh scripts/simulate_cloth.py <bake>/cloth/in.npz <isaac-sim>  -> <bake>/cloth/<clip>.npy, report.json

Newton's VBD solver moves the cloth (stretch, bending, gravity); after every substep each point is brought back to what the
recording allows (hold): not behind the skin, not into a hand, not further from its recorded place than its reach."""

import json
import sys
import time
from pathlib import Path

import numpy as np

ISAAC = Path(sys.argv[2])
sys.path[:0] = [str(ISAAC / "exts/isaacsim.pip.newton/pip_prebundle"),
                *[str(p) for p in sorted((ISAAC / "extscache").glob("omni.warp.core-*"))]]
import newton  # noqa: E402
import warp as wp  # noqa: E402


@wp.kernel
def hold(x0: wp.array(dtype=wp.vec3), x: wp.array(dtype=wp.vec3), v: wp.array(dtype=wp.vec3), a: wp.array(dtype=wp.vec3),
         b: wp.array(dtype=wp.vec3), na: wp.array(dtype=wp.vec3), nb: wp.array(dtype=wp.vec3), ka: wp.array(dtype=float),
         kb: wp.array(dtype=float), fa: wp.array(dtype=float), fb: wp.array(dtype=float), ra: wp.array(dtype=float), rb: wp.array(dtype=float),
         w: float, dt: float, frame_dt: float, damp: float, grip: float, vmax: float):
    i = wp.tid()
    t = a[i] * (1.0 - w) + b[i] * w
    n = wp.normalize(na[i] * (1.0 - w) + nb[i] * w)
    front = fa[i] * (1.0 - w) + fb[i] * w
    reach = ra[i] * (1.0 - w) + rb[i] * w
    back = ka[i] * (1.0 - w) + kb[i] * w
    tv = (b[i] - a[i]) / frame_dt
    d = x[i] - t
    if not wp.isfinite(d):
        d = wp.vec3(0.0, 0.0, 0.0)
    out = wp.dot(d, n)
    touch = 0.0
    if out > front:
        d = d + n * (front - out)
        out = front
    if out < -back:
        d = d + n * (-back - out)
        touch = 1.0
    l = wp.length(d)
    if l > reach:
        d = d * (reach / l)
    out = wp.dot(d, n)
    if out < -back:
        d = d + n * (-back - out)
    p = t + d
    u = (p - x0[i]) / dt - tv                       # velocity relative to the body
    k = wp.exp(-damp * dt)
    if touch > 0.0:                                 # lying on the skin: the body takes it along
        k = k * wp.exp(-grip * dt)
    u = u * k
    s = wp.length(u)
    if s > vmax:
        u = u * (vmax / s)
    x[i] = p
    v[i] = u + tv


class Cloth:
    def __init__(self, z, cfg):
        self.cfg = cfg
        self.rest = z["rest"] * 0.01
        self.T = z["tris"]
        self.room = z["room"] * 0.01
        self.skin = skin = float(cfg.get("skin_gap_cm", 0.4)) * 0.01
        self.back = np.clip(self.room - skin, 0.0, 0.04)
        self.reach = np.clip(float(cfg.get("reach_min_cm", 0.6)) * 0.01 + float(cfg.get("reach_room", 1.0)) * self.back, 0.0,
                             float(cfg.get("reach_max_cm", 3.5)) * 0.01)
        self.reach = np.where(z["covered"], np.minimum(self.reach, 0.002), self.reach)      # trousers below the top
        e = np.unique(np.sort(np.concatenate([self.T[:, [0, 1]], self.T[:, [1, 2]], self.T[:, [2, 0]]]), 1), axis=0)
        self.E, self.L = e, np.linalg.norm(self.rest[e[:, 0]] - self.rest[e[:, 1]], axis=1)
        b = newton.ModelBuilder()
        b.add_cloth_mesh(pos=wp.vec3(0, 0, 0), rot=wp.quat_identity(), scale=1.0, vel=wp.vec3(0, 0, 0),
                         vertices=[wp.vec3(*p) for p in self.rest.tolist()], indices=self.T.astype(int).ravel().tolist(),
                         density=float(cfg.get("density", 0.25)), tri_ke=float(cfg.get("stretch_ke", 4e2)),
                         tri_ka=float(cfg.get("area_ka", 4e2)), tri_kd=float(cfg.get("stretch_kd", 1e-3)),
                         edge_ke=float(cfg.get("bend_ke", 2e-4)), edge_kd=float(cfg.get("bend_kd", 1e-3)), particle_radius=0.003)
        b.color()
        self.model = b.finalize()
        self.solver = newton.solvers.SolverVBD(self.model, iterations=int(cfg.get("iterations", 12)))
        self.s0, self.s1, self.ctl = self.model.state(), self.model.state(), self.model.control()
        self.sub = int(cfg.get("substeps_per_s", 360))

    def normals(self, X):
        fn = np.cross(X[self.T[:, 1]] - X[self.T[:, 0]], X[self.T[:, 2]] - X[self.T[:, 0]])
        N = np.zeros_like(X)
        for k in range(3):
            np.add.at(N, self.T[:, k], fn)
        return N / np.maximum(np.linalg.norm(N, axis=1, keepdims=True), 1e-12)

    def reach_at(self, X):
        """Reach grows where the recording is stretched: the cloth must be free to leave an impossible place."""
        s = np.linalg.norm(X[self.E[:, 0]] - X[self.E[:, 1]], axis=1) / np.maximum(self.L, 1e-4)
        over = np.zeros(len(X))
        ex = np.clip(s - 1.1, 0, 2) * self.L
        np.maximum.at(over, self.E[:, 0], ex)
        np.maximum.at(over, self.E[:, 1], ex)
        for _ in range(6):                                        # spread over ~6 cm
            m = over.copy()
            np.maximum.at(m, self.E[:, 0], 0.85 * over[self.E[:, 1]])
            np.maximum.at(m, self.E[:, 1], 0.85 * over[self.E[:, 0]])
            over = m
        return np.minimum(self.reach + 2.0 * over, np.maximum(self.reach, 0.04))

    def run(self, X, front, behind, fps, start=None, way=None):
        """Simulate targets X [F, n, 3] (m) -> positions. start: offsets from X[0]; way: travel of the root (m, +Y)."""
        F = len(X)
        arr = lambda v, t: wp.array(np.asarray(v, np.float32), dtype=t)     # noqa: E731
        shift = np.zeros((F, 3)) if way is None else np.stack([np.zeros(F), way, np.zeros(F)], 1)
        tgt = [arr(X[f] + shift[f], wp.vec3) for f in range(F)]
        nrm = [arr(self.normals(X[f]), wp.vec3) for f in range(F)]
        fr = [arr(np.minimum(front[f], 1.0), float) for f in range(F)]
        rc = [arr(self.reach_at(X[f]), float) for f in range(F)]
        bk = [arr(np.minimum(self.back, behind[f] - self.skin), float) for f in range(F)]
        x = X[0] + (start if start is not None else 0.0)
        self.s0.particle_q.assign(x.astype(np.float32))
        v0 = (X[1] + shift[1] - X[0] - shift[0]) * fps if F > 1 else np.zeros_like(x)
        self.s0.particle_qd.assign(v0.astype(np.float32))
        n = max(1, int(round(self.sub / fps)))
        dt = 1.0 / fps / n
        out = [x]
        c = self.cfg
        for f in range(F - 1):
            for k in range(n):
                self.s0.clear_forces()
                self.solver.step(self.s0, self.s1, self.ctl, None, dt)
                wp.launch(hold, dim=len(x), inputs=[self.s0.particle_q, self.s1.particle_q, self.s1.particle_qd, tgt[f], tgt[f + 1],
                                                    nrm[f], nrm[f + 1], bk[f], bk[f + 1], fr[f], fr[f + 1], rc[f], rc[f + 1], (k + 1) / n, dt,
                                                    1.0 / fps, float(c.get("damping", 3.0)), float(c.get("grip", 25.0)), 3.0])
                self.s0, self.s1 = self.s1, self.s0
            out.append(self.s0.particle_q.numpy().astype(np.float64) - shift[f + 1])
        out = np.array(out)
        if not np.isfinite(out).all():
            raise RuntimeError("cloth simulation diverged")
        return out

    def stretch(self, X):
        s = np.linalg.norm(X[:, self.E[:, 0]] - X[:, self.E[:, 1]], axis=2) / np.maximum(self.L, 1e-4)
        s = s[:, self.L > 3e-3]
        return {"p99": round(float(np.percentile(s, 99)), 3), "max": round(float(s.max()), 2),
                "over15pct": round(100 * float((s > 1.15).mean()), 2)}


def soften(cloth, Y, X, rounds):
    """Single points that stick out: average the way from the recording with the neighbours."""
    e, n = cloth.E, Y.shape[1]
    count = np.maximum(np.bincount(e.ravel(), minlength=n), 1)[:, None]
    for f in range(len(Y)):
        d = Y[f] - X[f]
        for _ in range(rounds):
            m = np.stack([np.bincount(e[:, 0], d[e[:, 1], k], n) + np.bincount(e[:, 1], d[e[:, 0], k], n) for k in range(3)], 1)
            d = 0.5 * d + 0.5 * m / count
        Y[f] = X[f] + d
    return Y


def turned(A, B):
    """Rotation about the vertical that takes the points A onto B best (a turn clip ends on the stand, turned)."""
    a, b = A[:, :2] - A[:, :2].mean(0), B[:, :2] - B[:, :2].mean(0)
    t = np.arctan2((a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum(), (a * b).sum())
    return np.array([[np.cos(t), -np.sin(t), 0], [np.sin(t), np.cos(t), 0], [0, 0, 1.0]])


def smooth(n):
    t = np.linspace(0, 1, n)
    return (t * t * (3 - 2 * t))[:, None, None]


def main():
    path = Path(sys.argv[1])
    z = dict(np.load(path))
    info = json.loads(str(z["info"]))
    cfg, clips = info["cfg"], {c["name"]: c for c in info["clips"]}
    wp.init()
    cloth = Cloth(z, cfg)
    X = {n: z[f"cloth_{n}"].astype(np.float64) * 0.01 for n in clips}
    fr = {n: z[f"front_{n}"].astype(np.float64) * 0.01 for n in clips}
    bk = {n: z[f"back_{n}"].astype(np.float64) * 0.01 for n in clips}
    out, times = {}, {}

    def settle(x, front, behind, fps=30.0, s=2.5):
        """The recorded pose x held still until the cloth hangs, coming from the rest shape."""
        ramp = int(fps)
        way = [cloth.rest * (1 - w) + x * w for w in smooth(ramp)[:, 0]]
        seq = np.array(way + [x] * int(s * fps))
        return cloth.run(seq, np.repeat(front[None], len(seq), 0), np.repeat(behind[None], len(seq), 0), fps)[-1] - x
    t = time.time()
    stand = settle(X["idle"][0], fr["idle"][0], bk["idle"][0])
    print(f"settled: offset mean {1000 * np.linalg.norm(stand, axis=1).mean():.1f} mm ({time.time() - t:.0f} s)", flush=True)

    def back_to(Y, rec, offset, seconds, fps):
        k = min(len(Y), max(2, int(round(seconds * fps))))
        w = smooth(k)
        Y[-k:] = rec[-k:] + (1 - w) * (Y[-k:] - rec[-k:]) + w * offset
        return Y
    for name, c in clips.items():
        if c["walk"]:
            continue
        t = time.time()
        Y = cloth.run(X[name], fr[name], bk[name], c["fps"], stand)
        out[name] = Y if name == "idle" else back_to(Y, X[name], stand @ turned(X["idle"][0], X[name][-1]).T if c["turn"]
                                                           else stand, 0.5, c["fps"])
        times[name] = round(time.time() - t, 1)
        print(name, times[name], "s", flush=True)
    for size in ("short", "long"):
        part = {c["walk"]: n for n, c in clips.items() if c["walk"] and c["size"] == size}
        if "loop" not in part or "start" not in part:
            continue
        t = time.time()
        fps = clips[part["loop"]]["fps"]
        L, S = X[part["loop"]], X[part["start"]]
        way = {p: np.array(clips[n]["travel_cm"]) * 0.01 for p, n in part.items()}
        loops = 3
        seq = [S] + [L[1:]] * loops
        ways = [way["start"]] + [way["start"][-1] + i * way["loop"][-1] + way["loop"][1:] for i in range(loops)]
        fro = [fr[part["start"]]] + [fr[part["loop"]][1:]] * loops
        bak = [bk[part["start"]]] + [bk[part["loop"]][1:]] * loops
        Y = cloth.run(np.concatenate(seq), np.concatenate(fro), np.concatenate(bak), fps, stand, np.concatenate(ways))
        n, m = len(S), len(L) - 1
        cyc = Y[n - 1 + (loops - 1) * m: n + loops * m] - L           # the last cycle's offsets; closed below
        k = max(2, m // 4)
        cyc[-k:] += smooth(k) * (cyc[0] - cyc[-1])
        out[part["loop"]] = L + cyc
        out[part["start"]] = back_to(Y[:n], S, cyc[0], 0.25, fps)
        for p in ("stop_l", "stop_r"):
            if p not in part:
                continue
            Z = X[part[p]]
            at = int(np.linalg.norm(L - Z[0], axis=2).mean(1).argmin())     # the loop's frame this stop goes on from
            Y = cloth.run(Z, fr[part[p]], bk[part[p]], fps, cyc[at], way[p])
            out[part[p]] = back_to(Y, Z, stand, 0.4, fps)
        times[f"walk_{size}"] = round(time.time() - t, 1)
        print("walk", size, times[f"walk_{size}"], "s", flush=True)
    rep = {"points": len(cloth.rest), "seconds_per_clip": times, "clips": {}}
    for name, Y in out.items():
        Y = soften(cloth, Y, X[name], int(cfg.get("soften", 2)))
        np.save(path.parent / f"{name}.npy", (Y * 100.0).astype(np.float32))
        rep["clips"][name] = {"before": cloth.stretch(X[name]), "after": cloth.stretch(Y),
                              "moved_mm": round(1000 * float(np.linalg.norm(Y - X[name], axis=2).mean()), 1)}
    (path.parent / "report.json").write_text(json.dumps(rep, indent=1))
    print("done", flush=True)


if __name__ == "__main__":
    main()
