"""Blender side of scripts/preview_clip.py: blender -b -P preview_clip_blender.py -- <spec.json>

Lit like the X-ray room: ceiling panels above, pale walls (world light), so folds shade as they do in Isaac."""

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

spec = json.loads(Path(sys.argv[sys.argv.index("--") + 1]).read_text())
for job in spec["jobs"]:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.wm.usd_import(filepath=job["usd"], import_guide=False, import_proxy=False, import_render=True)
    sc = bpy.context.scene
    for o in bpy.data.objects:
        if o.type == "MESH":
            o.data.shade_smooth()
    sc.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = kind
            prefs.get_devices()
            if any(d.type == kind for d in prefs.devices):
                for d in prefs.devices:
                    d.use = d.type == kind
                sc.cycles.device = "GPU"
                break
        except TypeError:
            pass
    sc.cycles.samples, sc.cycles.use_denoising = spec["samples"], True
    sc.view_settings.view_transform = "Standard"
    sc.render.resolution_x = sc.render.resolution_y = spec["px"]
    world = bpy.data.worlds.new("w")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[0].default_value = (0.80, 0.78, 0.74, 1)
    world.node_tree.nodes["Background"].inputs[1].default_value = 0.45
    sc.world = world
    for x, y in ((-1.2, -1.0), (1.2, -1.0), (-1.2, 1.2), (1.2, 1.2)):
        light = bpy.data.lights.new("panel", "AREA")
        light.shape, light.size, light.size_y, light.energy = "RECTANGLE", 0.6, 1.2, 28
        lo = bpy.data.objects.new("panel", light)
        lo.location = (x, y, 2.7)
        sc.collection.objects.link(lo)
    cam = bpy.data.cameras.new("cam")
    co = bpy.data.objects.new("cam", cam)
    sc.collection.objects.link(co)
    sc.camera = co
    dist = 3.0
    cam.angle = 2 * math.atan(0.5 * spec["h"] / dist)
    for s in job["shots"]:                                        # the human faces -Y; its left is +X
        d = math.radians(s["deg"])
        co.location = Vector((dist * math.sin(d), -dist * math.cos(d), spec["z"]))
        co.rotation_euler = (Vector((0, 0, spec["z"])) - co.location).to_track_quat("-Z", "Y").to_euler()
        sc.render.filepath = s["png"]
        bpy.ops.render.render(write_still=True)
