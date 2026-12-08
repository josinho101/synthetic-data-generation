#!/usr/bin/env python3
"""Measure the recorded hands-on-head pose of a run: how far the hands are from (or inside) the head and each other.

  python scripts/check_head_contact.py ../output/humans/run-... [--clip hands_on_head]

Uses Unreal's recording (raw/<id>/bake), every frame: the posed hand vertices against the head moved with its joint. Needs
bake.keep_raw recordings. Exit code 1 when a hand is more than 2 mm inside the head or the other hand."""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mh_humans import head_contact as hc          # noqa: E402
from mh_humans.pose_solve import q_to_m           # noqa: E402


def main() -> int:
    from scipy.spatial import cKDTree
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run")
    ap.add_argument("--clip", default="hands_on_head")
    a = ap.parse_args()
    bad = False
    for raw in sorted((Path(a.run) / "raw").iterdir()):
        b = raw / "bake"
        meta, plan = (json.loads((b / f).read_text()) for f in ("meta.json", "plan.json"))
        phases = next(c for c in plan if c["name"] == a.clip)["phases_s"]
        rest = json.loads((b / "ref" / "joints.json").read_text())
        joints = json.loads((b / a.clip / "joints.json").read_text())
        n = meta["vertices"]["Body"]
        body0 = np.fromfile(b / "ref" / "Body_ref.f32", np.float32).reshape(-1, 3)
        frames = np.fromfile(b / a.clip / "Body_frames.f32", np.float32).reshape(-1, n, 3)
        face = np.fromfile(b / "ref" / "Face_ref.f32", np.float32).reshape(-1, 3)
        surf = hc.head_surface({"world_t0": {"head": rest["head"]}}, face, rest["head"], hc.hair_points(raw, face),
                               {"hair_max_cm": 0.0})                # the skin itself
        R0, p0 = q_to_m(rest["head"][3:]), np.array(rest["head"][:3])
        hand = {}
        for s in "lr":
            w, e = np.array(rest[f"hand_{s}"][:3]), np.array(rest[f"lowerarm_{s}"][:3])
            ax = (w - e) / np.linalg.norm(w - e)
            hand[s] = np.flatnonzero(((body0 - w) @ ax > 0.0) & (np.linalg.norm(body0 - w, axis=1) < 24.0))[::2]
        depth, between, hold = [], [], []
        fps = float(meta["fps"])
        for k, fr in enumerate(frames):
            R, p = q_to_m(joints[k]["head"][3:]), np.array(joints[k]["head"][:3])
            x = {s: (fr[i] - p) @ R @ R0.T + p0 for s, i in hand.items()}      # into the head's rest place
            near = {s: v[np.linalg.norm(v - surf.c, axis=1) < 22.0] for s, v in x.items()}
            g = np.concatenate([surf.gap(v[v[:, 2] > p0[2]]) for v in near.values()] + [np.array([9.0])])
            depth.append(g.min())
            d = cKDTree(x["l"]).query(x["r"])[0].min()
            between.append(d)
            if phases["hold"][0] <= k / fps <= phases["hold"][1]:
                hold.append(g.min())
        depth, between = np.array(depth), np.array(between)
        ok = depth.min() > -0.2 and between.min() > 0.05
        bad |= not ok
        print(f"{raw.name}: {len(frames)} frames | closest to the head {depth.min() * 10:+.1f} mm (frame {depth.argmin()}), "
              f"in the pose {min(hold) * 10:+.1f} .. {max(hold) * 10:+.1f} mm | hands at least {between.min() * 10:.1f} mm apart "
              f"| {'ok' if ok else 'TOO CLOSE'}")
    return int(bad)


if __name__ == "__main__":
    sys.exit(main())
