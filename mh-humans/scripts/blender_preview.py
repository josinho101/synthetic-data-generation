"""Blender (headless) per-human preview, same look as mpfb-humans: orthographic front + left-side views next to
each other (mpfb sdg_humans.blender.preview.render_preview, its export.yaml `preview` settings).

  blender -b -P scripts/blender_preview.py -- <human.usd> <out.png> '<preview cfg json>'
"""

import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
usd, out = Path(argv[0]), Path(argv[1])
cfg = json.loads(argv[2]) if len(argv) > 2 else {}
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mpfb-humans"))
from sdg_humans.blender.preview import render_preview  # noqa: E402

bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.usd_import(filepath=str(usd), import_guide=False, import_proxy=False, import_render=True)
top = max((o.matrix_world @ Vector(c)).z for o in bpy.data.objects if o.type == "MESH" for c in o.bound_box)
render_preview(out, top, cfg)
print(f"[mh-preview] wrote {out}")
