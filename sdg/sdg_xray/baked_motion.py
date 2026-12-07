"""Playback of Unreal-baked humans (mh-humans' clip library) in the exam (isaac/run_exam.py BakedPatient).

A baked human (mh-humans docs/05_unreal_bake.md) has, next to its skinned <id>.usd, <id>_motion.npz:
  clip_json        JSON {fps, frames, clips: {name: {start, frames, loop, phases_s}}}: clips end to end on one timeline
  mean, basis, coef   visible-vertex positions per timeline frame f = mean + coef[f] @ basis (mesh-local, metres;
                   principal components, basis float16)
  mesh_paths, mesh_vertices, vis_offsets, vis_index   which vertices of which mesh (path below the human's root)
  rigid_paths, rigid_local [F, R, 4, 4]   rigid parts (hair cards): local transform per frame (row-vector)
  hide_mesh, hide_keep   faces of the body that stay (skin under the clothes is removed, as in the bake)
  za_names / za_world, mh_names / mh_world   joint matrices per frame (column-vector, the human's stage space)
  face_*           optional: blink / gaze shapes as vertex offsets relative to the head (FaceLayer)
Clips are in place: the exam moves the whole body (root translate + yaw) along the NavMesh path and picks a clip and a
time in it every frame. Walks are planned in whole steps (WalkPlan): a planted foot stays where it is. This module holds
the pure-Python parts (no Isaac): clip timing, walk planning, crossfade weights, motion decoding, blinking and gestures.
"""

import json
import math
import random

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
        return (int(self.clips[clip]["frames"]) - 1) / self.rate(clip)

    def rate(self, clip: str) -> float:
        """Recorded frames per second of a clip (walk clips have their own)."""
        return float(self.clips[clip].get("fps") or self.fps)

    def frame_code(self, clip: str, t: float) -> float:
        """Timeline time code of clip time t (s): loop true wraps, "pingpong" runs forwards and backwards, others
        clamp."""
        c = self.clips[clip]
        n = int(c["frames"])
        f = t * self.rate(clip)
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


# ----------------------------------------------------------------------------------------------------------------- walk
def walk_loop_speed(lib: ClipLibrary, clip: str = "walk_loop") -> float:
    """Ground speed (m/s) of an in-place walk cycle, from the ball of the planted foot (older humans: their single walk
    clip carries no step data)."""
    names, c = lib.joint_names("mh"), lib.clips[clip]
    speeds = []
    for s in "lr":
        p = np.asarray(lib.tracks["mh_world"])[c["start"]:c["start"] + c["frames"], names.index(f"ball_{s}"), :3, 3]
        down = p[:, 2] < p[:, 2].min() + 0.012
        v = np.linalg.norm(np.diff(p[:, :2], axis=0), axis=1) * lib.rate(clip)
        speeds += list(v[down[:-1] & down[1:]])
    return float(np.median(speeds))


def resample(points, spacing: float = 0.05) -> np.ndarray:
    pts = [np.asarray(points[0], float)[:2]]
    for p in points[1:]:
        p = np.asarray(p, float)[:2]
        if np.linalg.norm(p - pts[-1]) > 1e-4:
            pts.append(p)
    pts = np.array(pts)
    if len(pts) == 1:
        return pts
    cum = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(pts, axis=0), axis=1))]
    s = np.linspace(0.0, cum[-1], max(2, int(round(cum[-1] / spacing)) + 1))
    return np.stack([np.interp(s, cum, pts[:, i]) for i in range(2)], 1)


def smooth_path(points, walkable=None, windows=(1.2, 0.9, 0.6, 0.3), spacing: float = 0.05) -> np.ndarray:
    """The polyline as a dense path with rounded corners: a moving average over the widest window whose points are all
    walkable(x, y); the ends stay where they are."""
    path = resample(points, spacing)
    for w in windows:
        h = int(round(w / 2 / spacing))
        n = len(path)
        if h < 1 or n < 3:
            continue
        out = path.copy()
        for i in range(1, n - 1):
            k = min(h, i, n - 1 - i)                              # shorter near the ends: they are kept
            out[i] = path[i - k:i + k + 1].mean(0)
        if walkable is None or all(walkable(x, y) for x, y in out):
            return resample(out, spacing)
    return path


class WalkPlan:
    """A walk from stand to stand in whole steps with the walk_<part>_<short|long> clips (mh-humans walk_clips).

    frames: one dict per rendered frame: {clip, mix, weight, t, x, y, yaw, s}: the pose is (1 - weight) * clip + weight *
    mix (same part, other step length) at clip time t; x, y, yaw (deg) place the body; s is the way along the path.
    The step length (path length / number of steps, so the last step ends on the target) is constant over the walk. When
    the body turns, it turns about the ball of the foot it stands on, so the planted foot only pivots. Turning costs a
    little way and steering cuts corners: the walk is simulated repeatedly, and the step length and the line it steers by are
    corrected with the error made at each point, until it keeps to the path and ends on the target. What is left is spread
    over the whole walk. residual, off_path: the error at the end and the largest distance from the path (m)."""

    def __init__(self, lib: ClipLibrary, path, start_yaw: float, speed: float, dt: float, turn_rate_dps: float = 110.0,
                 lookahead: float = 0.35):
        self.lib, self.dt, self.turn_rate, self.lookahead = lib, dt, turn_rate_dps, lookahead
        self.path = np.asarray(path, float)
        self.cum = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(self.path, axis=0), axis=1))]
        self.length = float(self.cum[-1])
        self.start_yaw = start_yaw
        self.step = {z: float(lib.clips[f"walk_loop_{z}"]["step_m"]) for z in ("short", "long")}
        self.step_s = lib.length_s("walk_loop_long") / 2
        want = min(max(speed * self.step_s, self.step["short"]), self.step["long"])
        self.steps = max(3, int(round(self.length / want)))
        while self.length / self.steps > self.step["long"] * 1.03:
            self.steps += 1
        self._track = {}
        self.parts = ["start"] + ["loop"] * ((self.steps - 3) // 2)
        self.half = (self.steps - 3) % 2 == 1                     # half a cycle more: the stop starts on the left foot
        size = self.length / self.steps
        self.aim = np.zeros_like(self.path)                       # steer this much beside the path, learned below
        best = None
        for _ in range(25):
            frames, end = self._simulate(size)
            d = self.path[-1] - end
            yaw = math.radians(frames[-1]["yaw"])
            along = d[0] * math.cos(yaw) + d[1] * math.sin(yaw)
            at = np.array([[f["x"], f["y"]] for f in frames])
            gap = np.linalg.norm(self.path[:, None] - at[None], axis=2)
            miss, off = float(np.linalg.norm(d)), float(gap.min(1).max())
            if best is None or 2 * miss + off < best[0]:
                best = (2 * miss + off, frames, d, size, miss, off)
            if miss < 2e-3 and off < 0.02:
                break
            size += along / self.steps
            err = self.path - at[gap.argmin(1)]                   # what the walk missed at each point of the path
            err[-1] = d - along * np.array([math.cos(yaw), math.sin(yaw)])
            k = 5
            e = np.concatenate([np.repeat(err[:1], k, 0), err, np.repeat(err[-1:], k, 0)])
            self.aim = self.aim + 0.5 * np.stack([np.convolve(e[:, i], np.ones(2 * k + 1) / (2 * k + 1), "valid")
                                                  for i in range(2)], 1)
            l = np.linalg.norm(self.aim, axis=1, keepdims=True)
            self.aim *= np.minimum(1.0, 0.35 / np.maximum(l, 1e-9))
        _, frames, d, self.step_length, self.residual, self.off_path = best
        n = len(frames)
        for i, f in enumerate(frames):                            # spread what is left
            f["x"] += d[0] * (i + 1) / n
            f["y"] += d[1] * (i + 1) / n
        self.frames = frames

    def at(self, s: float) -> np.ndarray:
        s = min(max(s, 0.0), self.length)
        return np.array([np.interp(s, self.cum, self.path[:, i]) for i in range(2)])

    def _ball(self, clip: str, side: str, t: float) -> np.ndarray:
        """Ball of the foot (x, y) in the body's own axes."""
        if (clip, side) not in self._track:
            c = self.lib.clips[clip]
            i = self.lib.joint_names("mh").index(f"ball_{side}")
            self._track[clip, side] = np.asarray(self.lib.tracks["mh_world"])[c["start"]:c["start"] + c["frames"], i, :2, 3]
        a = self._track[clip, side]
        f = min(max(t * self.lib.rate(clip), 0.0), len(a) - 1)
        k = min(int(f), len(a) - 2)
        return a[k] + (f - k) * (a[k + 1] - a[k])

    def _travel(self, clip: str, t: float) -> float:
        c = self.lib.clips[clip]
        return float(np.interp(t * self.lib.rate(clip), np.arange(len(c["travel_m"])), c["travel_m"]))

    def _schedule(self):
        """(part, clip time, time step, side stood on) per frame, the clips end to end."""
        Ts = self.step_s
        start = self.lib.length_s("walk_start_long")
        stop = "stop_l" if self.half else "stop_r"
        items = [(p, start if p == "start" else 2 * Ts) for p in self.parts]
        if self.half:
            items.append(("loop", Ts))
        items.append((stop, self.lib.length_s(f"walk_{stop}_long")))
        edges = np.r_[0.0, np.cumsum([d for _, d in items])]
        for k in range(1, int(math.ceil(edges[-1] / self.dt - 1e-6)) + 1):
            t = min(k * self.dt, edges[-1])
            i = min(int(np.searchsorted(edges, t - 1e-9, side="left")) - 1, len(items) - 1)
            part, tc = items[i][0], t - edges[i]
            if part == "start":
                side = "r" if tc <= start - Ts + 1e-6 else "l"    # the left foot steps first
            elif part == "loop":
                side = "r" if tc <= Ts + 1e-6 else "l"
            else:
                a, b = ("l", "r") if part == "stop_l" else ("r", "l")
                side = a if tc <= Ts + 1e-6 else b
            yield part, tc, side

    def _simulate(self, size: float):
        w = (size - self.step["short"]) / (self.step["long"] - self.step["short"])
        pos, yaw, s, rate = self.path[0].copy(), self.start_yaw, 0.0, 0.0
        frames, last = [], ("start", 0.0)
        for part, t, side in self._schedule():
            a, b = f"walk_{part}_short", f"walk_{part}_long"
            t0 = last[1] if last[0] == part and last[1] <= t else 0.0
            move = sum(q * (self._travel(c, t) - self._travel(c, t0)) for c, q in ((a, 1 - w), (b, w)))
            if t0 == 0.0 and last[1] > 0.0:                       # over a clip boundary: the end of the previous one
                pa, pb = f"walk_{last[0]}_short", f"walk_{last[0]}_long"
                end = self.lib.length_s(pb) if last[0] != "loop" or last[1] > self.step_s + 1e-6 else self.step_s
                move += sum(q * (self._travel(c, end) - self._travel(c, last[1])) for c, q in ((pa, 1 - w), (pb, w)))
            last = (part, t)
            # heading: towards a point ahead on the path; the turn rate changes smoothly
            k0, k1 = np.searchsorted(self.cum, [s, s + move + 0.12])     # where the body is along the path (never back)
            near = self.path[k0:k1 + 1]
            if len(near):
                s = max(s, float(self.cum[k0 + np.linalg.norm(near - pos, axis=1).argmin()]))
            sa = min(self.length, s + self.lookahead)
            ahead = self.at(sa) + [np.interp(sa, self.cum, self.aim[:, i]) for i in range(2)] - pos
            want = 0.0
            if self.length - s > 0.12 and np.linalg.norm(ahead) > 0.05 and move > 1e-5:
                err = (yaw_of(ahead) - yaw + 180.0) % 360.0 - 180.0
                want = max(-self.turn_rate, min(self.turn_rate, 4.5 * err))
            rate += (want - rate) * min(1.0, self.dt / 0.08)
            dyaw = rate * self.dt
            ry = math.radians(yaw + 90.0)
            ball = (1 - w) * self._ball(a, side, t) + w * self._ball(b, side, t)
            # move along the front, then turn about the ball of the standing foot
            yr = math.radians(yaw)
            pos = pos + move * np.array([math.cos(yr), math.sin(yr)])
            c, sn = math.cos(ry), math.sin(ry)
            pivot = pos + np.array([c * ball[0] - sn * ball[1], sn * ball[0] + c * ball[1]])
            cd, sd = math.cos(math.radians(dyaw)), math.sin(math.radians(dyaw))
            r = pos - pivot
            pos = pivot + np.array([cd * r[0] - sd * r[1], sd * r[0] + cd * r[1]])
            yaw += dyaw
            frames.append({"clip": a, "mix": b, "weight": w, "t": t, "x": float(pos[0]), "y": float(pos[1]),
                           "yaw": yaw, "s": s, "side": side})
        return frames, pos


# ------------------------------------------------------------------------------------------------------------ behaviour
class Behavior:
    """Blinking, gaze and gestures of one visit (configs/isaac.yaml behavior); the same seed gives the same visit."""

    def __init__(self, cfg: dict, seed: str):
        self.cfg = cfg or {}
        self.rng = random.Random(seed)
        self.time, self.blink_at, self.gaze_at = 0.0, 0.0, 0.0
        self.blink_start, self.double = None, False
        self.gaze, self.gaze_to = [0.0, 0.0], [0.0, 0.0]          # left (+) / right (-), up (+) / down (-), -1 .. 1
        self.last_gesture = None
        self._next_blink()
        self._next_gaze()

    def _next_blink(self):
        a, b = (self.cfg.get("blink") or {}).get("interval_s", [2.0, 6.0])
        self.blink_at = self.time + self.rng.uniform(a, b)

    def _next_gaze(self):
        a, b = (self.cfg.get("gaze") or {}).get("interval_s", [1.2, 3.5])
        self.gaze_at = self.time + self.rng.uniform(a, b)

    def blink_now(self, probability: float = 1.0):
        if self.blink_start is None and self.rng.random() < probability:
            self.blink_at = self.time

    def step(self, dt: float, lead: float = 0.0, still: bool = False) -> dict:
        """Advance by dt. lead: where the body is about to turn (-1 right .. 1 left), the eyes go there first; still:
        eyes to the front (X-ray pose). -> {blink 0..1, left, up} (left, up: -1 .. 1)."""
        self.time += dt
        bl, gz = self.cfg.get("blink") or {}, self.cfg.get("gaze") or {}
        blink = 0.0
        if bl.get("enabled", True):
            if self.blink_start is None and self.time >= self.blink_at:
                self.blink_start = self.time - dt
                self.double = self.rng.random() < float(bl.get("double_share", 0.12))
            if self.blink_start is not None:
                close, shut, reopen = (float(bl.get(k, d)) for k, d in (("close_s", 0.1), ("shut_s", 0.04), ("open_s", 0.2)))
                x = self.time - self.blink_start
                if x < close:
                    blink = crossfade_weight(x, close)
                elif x < close + shut:
                    blink = 1.0
                elif x < close + shut + reopen:
                    blink = 1.0 - crossfade_weight(x - close - shut, reopen)
                else:
                    self.blink_start = None
                    self._next_blink()
                    if self.double:
                        self.blink_at = self.time + 0.12
        if gz.get("enabled", True):
            if still:
                self.gaze_to = [0.0, 0.0]
            elif abs(lead) > 0.05:
                self.gaze_to = [max(-1.0, min(1.0, lead)), 0.0]
            elif self.time >= self.gaze_at:
                r = float(gz.get("range", 0.35))
                self.gaze_to = [0.0, 0.0] if self.rng.random() < 0.4 else \
                    [self.rng.uniform(-r, r), self.rng.uniform(-r, 0.5 * r)]
                self._next_gaze()
            k = min(1.0, dt / 0.045)                              # eyes jump, they do not drift
            self.gaze = [g + (t - g) * k for g, t in zip(self.gaze, self.gaze_to)]
        return {"blink": blink, "left": self.gaze[0], "up": self.gaze[1]}

    def gesture(self, clips: dict, room_s: float, kinds) -> str:
        """A gesture clip (of the given kinds) that fits into room_s seconds, or None; not the same twice in a row."""
        g = self.cfg.get("gestures") or {}
        if not g.get("enabled", True):
            return None
        fits = [k for k in kinds if k in clips and clips[k] <= room_s + 1e-6]
        if not fits or self.rng.random() > float(g.get("probability", 0.8)):
            return None
        fits = [k for k in fits if k != self.last_gesture] or fits
        self.last_gesture = self.rng.choice(fits)
        return self.last_gesture


class FaceLayer:
    """Blink / gaze shapes of a motion file: offsets to add to the decoded (mesh-local) points."""

    def __init__(self, data: dict, lib: ClipLibrary):
        self.names = [str(n) for n in data["face_names"]]
        self.offsets = np.asarray(data["face_offsets"], float)     # [S, K, 3] human axes, head at rest
        axes = np.asarray(data["face_axes"], float)
        mesh = np.asarray(data["face_mesh"])
        index = np.asarray(data["face_index"])
        slot, keep = np.empty(len(index), int), np.ones(len(index), bool)
        for m, path in enumerate(str(p) for p in data["face_paths"]):
            vis, sel = lib.vis[path], np.where(mesh == m)[0]
            at = np.searchsorted(vis, index[sel])
            ok = (at < len(vis)) & (vis[np.minimum(at, len(vis) - 1)] == index[sel])
            keep[sel] = ok
            slot[sel] = lib.vis_slices[path].start // 3 + at
        self.slot, self.axes = slot[keep], axes[mesh[keep]]
        self.offsets = self.offsets[:, keep]

    def weights(self, look: dict) -> np.ndarray:
        w = dict.fromkeys(self.names, 0.0)
        b = look.get("blink", 0.0)
        if "blink_50" in w:                                       # the lid follows the eyeball: two shapes
            w["blink_50"], w["blink_100"] = (2 * b, 0.0) if b < 0.5 else (2 - 2 * b, 2 * b - 1)
        else:
            w["blink_100"] = b
        free = 1.0 - b                                            # lids of the gaze shapes do not add to a closed lid
        for pos, neg, v in (("look_left", "look_right", look.get("left", 0.0)), ("look_up", "look_down", look.get("up", 0.0))):
            if pos in w and neg in w:
                w[pos], w[neg] = free * max(v, 0.0), free * max(-v, 0.0)
        return np.array([w[n] for n in self.names])

    def add(self, flat: np.ndarray, look: dict, head: np.ndarray) -> None:
        """Add the shapes to flat [3V] in place; head: the head joint's matrix (rest rotation = identity)."""
        w = self.weights(look)
        if not np.any(w > 1e-4):
            return
        d = np.tensordot(w, self.offsets, 1) @ np.asarray(head)[:3, :3].T
        pts = flat.reshape(-1, 3)
        pts[self.slot] += np.einsum("ki,kij->kj", d, self.axes).astype(flat.dtype)
