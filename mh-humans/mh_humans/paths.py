"""Project paths; makes ../mpfb-humans importable (its sdg_humans package is reused: Z-Anatomy fit, landmark rules,
sampling, USD post-processing, validation)."""

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]           # mh-humans/
REPO_ROOT = PROJECT_ROOT.parent                              # synthetic-data-generation/
MPFB_ROOT = REPO_ROOT / "mpfb-humans"
CONFIG_DIR = PROJECT_ROOT / "configs"
UE_SCRIPTS = PROJECT_ROOT / "ue"
ASSETS = PROJECT_ROOT / "assets"


def use_mpfb() -> None:
    """Put mpfb-humans on sys.path (import sdg_humans ...)."""
    p = str(MPFB_ROOT)
    if p not in sys.path:
        sys.path.insert(0, p)


def resolve(path, base: Path = PROJECT_ROOT) -> Path:
    path = Path(path).expanduser()
    return path if path.is_absolute() else (base / path).resolve()
