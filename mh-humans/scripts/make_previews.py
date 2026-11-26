#!/usr/bin/env python3
"""(Re)render the per-human preview PNGs (<id>.png) and the contact sheet of an mh-humans run.

  python scripts/make_previews.py ../output/humans/run-...-metahuman [--force]
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from mh_humans.config import load_config  # noqa: E402
from mh_humans.orchestrator import render_preview, write_contact_sheet  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir")
    ap.add_argument("--force", action="store_true", help="re-render existing previews")
    a = ap.parse_args()
    cfg = load_config()
    run = Path(a.run_dir).resolve()
    for d in sorted(p for p in (run / "humans").iterdir() if p.is_dir()):
        usd, js = d / f"{d.name}.usd", d / f"{d.name}.json"
        if not usd.exists() or ((d / f"{d.name}.png").exists() and not a.force):
            continue
        png, err = render_preview(usd, cfg)
        print(f"{d.name}: {png or err}")
        if png and js.exists():
            meta = json.loads(js.read_text())
            meta.setdefault("files", {})["preview"] = png.name
            js.write_text(json.dumps(meta, indent=2))
    ok = write_contact_sheet(run, cfg)
    print(f"contact sheet -> {run / 'contact_sheet.png'}" if ok else "no previews")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
