#!/usr/bin/env python3
"""mh-humans pipeline CLI (identities sampled like mpfb-humans, mapped onto MetaHuman, built in Unreal, composed).

  python scripts/run_pipeline.py --count 10                       # sample 10 identities (configs/population.yaml)
  python scripts/run_pipeline.py --from-mpfb-run ../output/humans/run-20261102-153830   # same identities as an
                                                                  # mpfb run (MPFB vs MetaHuman comparison)
  python scripts/run_pipeline.py ... --only H0002 --only H0004    # a subset
  python scripts/run_pipeline.py --run-dir ../output/humans/run-... --resume       # finish an interrupted run
  python scripts/run_pipeline.py --run-dir ... --recompose        # reuse the Unreal exports, compose again
  python scripts/run_pipeline.py --run-dir ... --rebake-poses hands_on_head   # record only these arm poses again
                                                                  # (needs the kept raw/<id>/bake; ~10 min per human)
The Unreal editor must be closed while the pipeline runs (it opens the same project).
"""

import argparse
import json
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mh_humans.config import load_config                                    # noqa: E402
from mh_humans.orchestrator import new_run_dir, rebake_poses, run_batch                   # noqa: E402
from mh_humans.sampling import sample_specs, specs_from_mpfb_run            # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="config directory (default mh-humans/configs)")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE", help="config override")
    ap.add_argument("--count", type=int, help="override population.count")
    ap.add_argument("--seed", type=int, help="override population.seed")
    ap.add_argument("--from-mpfb-run", help="take the identities of this mpfb-humans run (its manifest.json)")
    ap.add_argument("--run-dir", help="existing run directory (with --resume / --recompose / --only)")
    ap.add_argument("--only", action="append", metavar="ID", help="build only this human id (repeatable)")
    ap.add_argument("--resume", action="store_true", help="build only humans not finished yet")
    ap.add_argument("--recompose", action="store_true", help="reuse the Unreal exports (no Unreal), compose again")
    ap.add_argument("--rebake-poses", metavar="NAMES", help="comma-separated arm poses to solve and record again (--run-dir)")
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    cfg = load_config(a.config, a.set)
    if a.rebake_poses:
        if not a.run_dir:
            ap.error("--rebake-poses needs --run-dir")
        return rebake_poses(cfg, Path(a.run_dir).resolve(), [n.strip() for n in a.rebake_poses.split(",")], a.only)
    run = Path(a.run_dir).resolve() if a.run_dir else new_run_dir(cfg)
    (run / "humans").mkdir(parents=True, exist_ok=True)
    if a.run_dir and (run / "manifest.json").exists() and not a.from_mpfb_run and a.count is None:
        identities = json.loads((run / "manifest.json").read_text())["identities"]
    elif a.from_mpfb_run:
        identities = specs_from_mpfb_run(a.from_mpfb_run)
    else:
        identities = sample_specs(cfg, a.count, a.seed)
    logging.info("run %s: %d identities", run, len(identities))
    return run_batch(cfg, identities, run, only=a.only, resume=a.resume, recompose=a.recompose)


if __name__ == "__main__":
    sys.exit(main())
