"""Blender (headless): render a human USD's skin with coloured marker spheres; clothes / hair / teeth hidden.

  blender -b -P qa_points_render.py -- --usd <usd> --points <json> --out <prefix>
points json: [{"name", "p": [x, y, z] world m, "color": [r, g, b], "r": radius m}]
Views: front, back, left, head_front, head_left  -> <prefix>_<view>.png
"""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
arg = lambda k: argv[argv.index(k) + 1]                                       # noqa: E731
usd, pts, prefix = arg("--usd"), json.loads(Path(arg("--points")).read_text()), arg("--out")

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
bpy.ops.wm.usd_import(filepath=usd, import_guide=False, import_proxy=False, import_render=True)
for o in list(bpy.data.objects):
    if o.type == "MESH" and not any(k in o.name for k in ("base", "eye_L", "eye_R")):
        bpy.data.objects.remove(o, do_unlink=True)
mats = {}
for p in pts:
    key = tuple(p["color"])
    if key not in mats:
        m = bpy.data.materials.new(f"m{len(mats)}")
        m.use_nodes = True
        bsdf = m.node_tree.nodes["Principled BSDF"]
        bsdf.inputs["Base Color"].default_value = (*p["color"], 1)
        bsdf.inputs["Emission Color"].default_value = (*p["color"], 1)
        bsdf.inputs["Emission Strength"].default_value = 0.4
        mats[key] = m
    bpy.ops.mesh.primitive_uv_sphere_add(radius=p["r"], location=p["p"], segments=12, ring_count=8)
    bpy.context.object.data.materials.append(mats[key])

world = bpy.data.worlds.new("w")
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.8, 0.8, 0.82, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.45
scene.world = world
for name, loc, energy in (("k1", (-2, -3, 3), 250), ("k2", (2.5, 3, 2.5), 250)):
    ld = bpy.data.lights.new(name, "AREA")
    ld.energy, ld.size = energy, 3
    lo = bpy.data.objects.new(name, ld)
    lo.location = loc
    lo.rotation_euler = (Vector((0, 0, 1)) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(lo)
scene.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in [e.identifier for e in
    bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items] else "BLENDER_EEVEE"
scene.view_settings.view_transform = "Standard"
cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
scene.collection.objects.link(cam)
scene.camera = cam
top = max(p["p"][2] for p in pts)
views = {"front": ((0, -4.2, 0.9), (0, 0, 0.88), 1.9), "back": ((0, 4.2, 0.9), (0, 0, 0.88), 1.9),
         "left": ((4.2, 0, 0.9), (0, 0, 0.88), 1.9),
         "torso_back": ((0, 3.0, top * 0.72), (0, 0, top * 0.72), 0.75),
         "pelvis_front": ((0, -3.0, top * 0.5), (0, 0, top * 0.5), 0.75),
         "arm_left": ((0.15, -3.0, top * 0.62), (0.15, 0, top * 0.62), 0.75),
         "legs_front": ((0, -3.0, top * 0.2), (0, 0, top * 0.2), 0.8),
         "head_front": ((0, -0.9, top - 0.1), (0, 0, top - 0.1), 0.32),
         "head_left": ((0.9, 0, top - 0.1), (0, 0, top - 0.1), 0.32)}
for view, (loc, target, ortho) in views.items():
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = ortho
    cam.location = loc
    cam.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    scene.render.resolution_x, scene.render.resolution_y = (700, 1000) if ortho > 1.5 else (700, 700)
    scene.render.filepath = f"{prefix}_{view}.png"
    bpy.ops.render.render(write_still=True)
print("[qa] done", prefix)
