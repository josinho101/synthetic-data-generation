#!/usr/bin/env python3
"""Measure the recorded hands-on-hip pose of a run: are the backs of the hands on the hips, and how far does the wrist bend.

  python scripts/check_hip_contact.py ../output/humans/run-... [--clip hands_on_hip]

Uses Unreal's recording (raw/<id>/bake), every frame: the posed hand vertices against the clothed hips at rest (the stand holds
the pelvis still). Needs kept recordings. Exit code 1 when a hand is more than 2 mm inside the clothes in any frame, or, in the
hold, when the back of a hand is more than 1 cm off or the wrist bends further than max_wrist_deg."""

import argparse
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mh_humans import head_contact as hc          # noqa: E402
from mh_humans import hip_contact as hip          # noqa: E402
from mh_humans.config import load_config          # noqa: E402
from mh_humans.pose_solve import q_to_m           # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run")
    ap.add_argument("--clip", default="hands_on_hip")
    a = ap.parse_args()
    cfg = load_config(None, [])["bake"]["pose_solve"]["hip_contact"][a.clip]
    limit, bad = float(cfg.get("max_wrist_deg", 50.0)), False
    for raw in sorted((Path(a.run) / "raw").iterdir()):
        b = raw / "bake"
        meta, plan = (json.loads((b / f).read_text()) for f in ("meta.json", "plan.json"))
        hold = next(c for c in plan if c["name"] == a.clip)["phases_s"]["hold"]
        skel = json.loads(next(f for f in (b / "poses" / "skeleton.json", b / "skeleton.json") if f.exists()).read_text())
        joints = json.loads((b / a.clip / "joints.json").read_text())
        n, fps = meta["vertices"]["Body"], float(meta["fps"])
        frames = np.fromfile(b / a.clip / "Body_frames.f32", np.float32).reshape(-1, n, 3)
        outfit = np.concatenate([np.fromfile(b / "ref" / f"{c}_ref.f32", np.float32).reshape(-1, 3)
                                 for c in meta["components"] if c not in ("Body", "Face")])
        trunk = hip.Trunk(outfit, skel["world_t0"]["pelvis"][:3], float(cfg.get("thickness_cm", 0.8)))
        msg, ok = [], True
        for s in "lr":
            hand = hc.Hand(skel, frames[0], s, step=1)
            back = np.array([j == f"hand_{s}" or "metacarpal" in j for j in hand.main])
            gap = [trunk.gap(f[hand.index]) for f in frames]
            low = np.array([g.min() for g in gap])
            in_hold = [k for k in range(len(frames)) if hold[0] + 0.05 <= k / fps <= hold[1]]
            off = max(float(np.percentile(gap[k][back], 10)) for k in in_hold)
            bend = max(hip.wrist_angles(q_to_m(joints[k][f"hand_{s}"][3:]), np.array(joints[k][f"hand_{s}"][:3]),
                                        np.array(joints[k][f"lowerarm_{s}"][:3]), hand)["bend"] for k in in_hold)
            good = low.min() > -0.2 and off < 1.0 and bend <= limit
            ok &= good
            msg.append(f"{s}: closest {low.min() * 10:+.1f} mm (frame {low.argmin()}), back of the hand {off * 10:.1f} mm off, "
                       f"wrist {bend:.0f} deg")
        bad |= not ok
        print(f"{raw.name}: {len(frames)} frames | {' | '.join(msg)} | {'ok' if ok else 'NOT OK'}")
    return int(bad)


if __name__ == "__main__":
    sys.exit(main())
