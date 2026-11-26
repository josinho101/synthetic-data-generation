"""Identities: sampled with the mpfb sampler (sdg_humans.sampling.build_specs) on mh-humans/configs population /
appearance / clothing, or taken from an existing mpfb run's manifest (same identities -> MPFB vs MetaHuman)."""

import json
from pathlib import Path

from .paths import MPFB_ROOT, use_mpfb


def sample_specs(cfg: dict, count=None, seed=None) -> list:
    use_mpfb()
    from sdg_humans.config import load_config as mpfb_load
    from sdg_humans.mpfb_locate import resolve_mpfb_data_dir
    from sdg_humans.sampling.face import load_target_catalogue
    from sdg_humans.sampling.manifest import build_specs
    mcfg = mpfb_load(MPFB_ROOT / "configs", validate_config=False)
    for key in ("population", "appearance", "clothing"):
        mcfg[key] = cfg[key]
    if count is not None:
        mcfg["population"]["count"] = int(count)
    if seed is not None:
        mcfg["population"]["seed"] = int(seed)
    catalogue = load_target_catalogue(resolve_mpfb_data_dir(mcfg["export"].get("mpfb_data_dir", "auto")))
    return build_specs(mcfg, catalogue)


def specs_from_mpfb_run(run_dir) -> list:
    m = json.loads((Path(run_dir) / "manifest.json").read_text())
    return m["humans"]
