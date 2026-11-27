"""Playback of Unreal-baked humans (mh-humans' clip library) in the exam (isaac/run_exam.py BakedPatient).

A baked human (mh-humans docs/05_unreal_bake.md) has, next to its skinned <id>.usd, <id>_motion.npz:
  clip_json        JSON {fps, frames, clips: {name: {start, frames, loop, phases_s}}}: clips end to end on one timeline
  mean, basis, coef   visible-vertex positions per timeline frame f = mean + coef[f] @ basis (mesh-local, metres;
                   principal components, basis float16)
  mesh_paths, mesh_vertices, vis_offsets, vis_index   which vertices of which mesh (path below the human's root)
  rigid_paths, rigid_local [F, R, 4, 4]   rigid parts (hair cards): local transform per frame (row-vector)
  hide_mesh, hide_keep   faces of the body that stay (skin under the clothes is removed, as in the bake)
  za_names / za_world, mh_names / mh_world   joint matrices per frame (column-vector, the human's stage space)
Clips are in place: the exam moves the whole body (root translate + yaw) along the NavMesh path and picks a clip and a
time in it every frame; a short linear crossfade hides the switch between clips. This module holds the pure-Python
parts (no Isaac): clip timing, path following, crossfade weights, motion decoding.
"""

import json
import math

import numpy as np


class ClipLibrary:
    """Clip table + decoder of a baked human's motion file (dict of arrays, e.g. dict(numpy.load(path)))."""

    def __init__(self, data: dict):
        if "clip_json" in data:
            bake = json.loads(str(data["clip_json"]))
        else:                                                     # bare clip table (tests)
            bake = json.loads(data["mh_bake_json"]) if data.get("mh_bake_json") else (data.get("mh_bake") or {})
        if not bake.get("clips"):
            raise ValueError("not a baked clip library (clip table missing)")
        self.fps = float(bake["fps"])
        self.clips = bake["clips"]
        self.data = data
        self.tracks = data
        if "basis" in data:
            self.mean = np.asarray(data["mean"], np.float32)
            self.basis = np.asarray(data["basis"], np.float32)
            self.coef = np.asarray(data["coef"], np.float32)
            self.mesh_paths = [str(p) for p in data["mesh_paths"]]
            offs = np.asarray(data["vis_offsets"])
            vis = np.asarray(data["vis_index"])
            self.vis = {p: vis[offs[i]:offs[i + 1]] for i, p in enumerate(self.mesh_paths)}
            self.vis_slices = {p: slice(3 * offs[i], 3 * offs[i + 1]) for i, p in enumerate(self.mesh_paths)}
            self.rigid_paths = [str(p) for p in data["rigid_paths"]] if "rigid_paths" in data else []

    def length_s(self, clip: str) -> float:
        return (int(self.clips[clip]["frames"]) - 1) / self.fps

    def frame_code(self, clip: str, t: float) -> float:
        """Timeline time code of clip time t (s): loop true wraps, "pingpong" runs forwards and backwards, others
        clamp."""
        c = self.clips[clip]
        n = int(c["frames"])
        f = t * self.fps
        if c.get("loop") == "pingpong" and n > 1:
            f = f % (2 * (n - 1))
            f = f if f <= n - 1 else 2 * (n - 1) - f
        elif c.get("loop"):
            f = f % (n - 1) if n > 1 else 0.0
        else:
            f = min(max(f, 0.0), n - 1)
        return float(c["start"]) + f

    def phase(self, clip: str, name: str):
        """(start_s, end_s) of a pose clip phase (up / hold / down)."""
        return tuple(self.clips[clip]["phases_s"][name])

    @staticmethod
    def _lerp(arr, code: float):
        f0 = int(math.floor(code))
        f1 = min(f0 + 1, arr.shape[0] - 1)
        w = code - f0
        return (1 - w) * arr[f0].astype(np.float64) + w * arr[f1].astype(np.float64)

    def coefficients(self, code: float) -> np.ndarray:
        return self._lerp(self.coef, code)

    def points(self, coef: np.ndarray) -> np.ndarray:
        """Flat visible-vertex positions [3V] for (possibly blended) coefficients."""
        return self.mean + coef.astype(np.float32) @ self.basis

    def rigid(self, code: float) -> np.ndarray:
        return self._lerp(np.asarray(self.data["rigid_local"]), code)

    def joints(self, which: str, code: float) -> np.ndarray:
        """[K, 4, 4] joint matrices at a fractional time code (linear between frames); which = "za" | "mh"."""
        return self._lerp(self.tracks[f"{which}_world"], code)

    def joint_names(self, which: str) -> list:
        return [str(n) for n in self.tracks[f"{which}_names"]]


def crossfade_weight(t_since_switch: float, duration: float) -> float:
    """Weight of the NEW clip t seconds after a switch (smoothstep over `duration`)."""
    if duration <= 0:
        return 1.0
    x = max(0.0, min(1.0, t_since_switch / duration))
    return x * x * (3 - 2 * x)


def yaw_of(direction) -> float:
    """Yaw (deg) of a horizontal facing direction (atan2(y, x))."""
    return math.degrees(math.atan2(direction[1], direction[0]))


def approach_yaw(current: float, target: float, max_step: float) -> float:
    """Turn from `current` towards `target` (deg) by at most `max_step`, along the shorter way."""
    d = (target - current + 180.0) % 360.0 - 180.0
    return current + max(-max_step, min(max_step, d))


class PathFollower:
    """Constant-speed motion along a polyline (x, y), with the heading limited to `turn_rate_dps`."""

    def __init__(self, points, speed: float, turn_rate_dps: float = 180.0, start_yaw: float = None):
        pts = [np.asarray(p, float)[:2] for p in points]
        dedup = [pts[0]]
        for p in pts[1:]:
            if np.linalg.norm(p - dedup[-1]) > 1e-4:
                dedup.append(p)
        self.pts = np.array(dedup)
        seg = np.diff(self.pts, axis=0)
        self.seglen = np.linalg.norm(seg, axis=1)
        self.cum = np.r_[0.0, np.cumsum(self.seglen)]
        self.length = float(self.cum[-1])
        self.speed, self.turn = float(speed), float(turn_rate_dps)
        self.s = 0.0
        self.yaw = start_yaw if start_yaw is not None else (yaw_of(seg[0]) if len(seg) else 0.0)

    @property
    def done(self) -> bool:
        return self.s >= self.length - 1e-6

    def position(self, s: float = None):
        s = self.s if s is None else s
        if self.length == 0:
            return self.pts[0]
        k = int(np.clip(np.searchsorted(self.cum, s, side="right") - 1, 0, len(self.seglen) - 1))
        w = (s - self.cum[k]) / max(self.seglen[k], 1e-9)
        return self.pts[k] + w * (self.pts[k + 1] - self.pts[k])

    def step(self, dt: float, lookahead: float = 0.35):
        """Advance by dt; -> (x, y, yaw_deg). The heading aims at a point `lookahead` metres ahead (smooth corners)."""
        self.s = min(self.length, self.s + self.speed * dt)
        p = self.position()
        ahead = self.position(min(self.length, self.s + lookahead))
        if np.linalg.norm(ahead - p) > 1e-4:
            self.yaw = approach_yaw(self.yaw, yaw_of(ahead - p), self.turn * dt)
        return float(p[0]), float(p[1]), self.yaw
