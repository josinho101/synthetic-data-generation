"""Blender (headless) preview: import human USDs side by side and render front views with Cycles.

  blender -b -P preview_render.py -- --out <png> [--pose] <a.usd> <b.usd> ...

--head renders a head-and-shoulders close-up. Skin materials (*skin*) get Principled subsurface scattering, so the
preview approximates the OmniSurface skin that Isaac renders (UsdPreviewSurface has no subsurface input).

--pose raises the arms (upperarm about 70 deg, lowerarm bent) on every armature that has the joints, to check that
head, body, clothes and hair follow the skeleton together. Joint names: MetaHuman upperarm_l / lowerarm_l, MPFB
upperarm01.L / lowerarm01.L (whichever exist).
"""

import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

argv = sys.argv[sys.argv.index("--") + 1:]
out = Path(argv[argv.index("--out") + 1])
pose = "--pose" in argv
head = "--head" in argv
usds = [a for i, a in enumerate(argv) if a.endswith((".usd", ".usda", ".usdc")) and argv[i - 1] != "--out"]

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
spacing = 0.36 if "--head" in argv else 0.9
ARM_BONES = {"upper": ("upperarm_l", "upperarm_r", "upperarm01.L", "upperarm01.R", "upper_arm_L", "upper_arm_R"),
             "lower": ("lowerarm_l", "lowerarm_r", "lowerarm01.L", "lowerarm01.R", "forearm_L", "forearm_R")}

for k, usd in enumerate(usds):
    before = set(bpy.data.objects)
    bpy.ops.wm.usd_import(filepath=usd, import_guide=False, import_proxy=False, import_render=True)
    new = [o for o in bpy.data.objects if o not in before]
    roots = [o for o in new if o.parent is None]
    x = (k - (len(usds) - 1) / 2) * spacing
    for o in roots:
        o.location.x += x
    if pose:
        for arm in (o for o in new if o.type == "ARMATURE"):
            for name in ARM_BONES["upper"] + ARM_BONES["lower"]:
                pb = arm.pose.bones.get(name)
                if pb is None:
                    continue
                pb.rotation_mode = "XYZ"
                upper = name in ARM_BONES["upper"]
                side = 1 if name.lower().endswith(("_l", ".l")) else -1
                # rotate about the world forward axis (Y) in the bone's local frame
                axis_world = Vector((0, 1, 0))
                axis_local = (arm.matrix_world @ pb.bone.matrix_local).to_3x3().inverted() @ axis_world
                from mathutils import Quaternion
                angle = math.radians(70 if upper else 35) * side
                pb.rotation_mode = "QUATERNION"
                pb.rotation_quaternion = Quaternion(axis_local.normalized(), angle)

# skin: subsurface scattering in the preview (the USD's MDL shader carries it for Isaac)
for m in bpy.data.materials:
    if "skin" in m.name.lower() and m.use_nodes:
        for n in m.node_tree.nodes:
            if n.type == "BSDF_PRINCIPLED":
                n.inputs["Subsurface Weight"].default_value = 0.35
                n.inputs["Subsurface Radius"].default_value = (1.0, 0.35, 0.2)
                n.inputs["Subsurface Scale"].default_value = 0.004

# camera in front (humans face -Y)
cam_data = bpy.data.cameras.new("cam")
cam_data.lens = 50
cam = bpy.data.objects.new("cam", cam_data)
scene.collection.objects.link(cam)
width = max(1.2, spacing * len(usds))
cam.location = (0, -3.2 - 1.2 * width, 0.95)
if head:                                     # head-and-shoulders: tallest head top among the humans
    top = max((o.matrix_world @ Vector(c)).z for o in bpy.data.objects if o.type == "MESH" for c in o.bound_box)
    cam_data.lens = 85
    cam.location = (0, -0.9 - 0.75 * width, top - 0.17)
cam.rotation_euler = (math.radians(90), 0, 0)
scene.camera = cam
for name, loc, energy, size in (("key", (-2.0, -3.0, 2.8), 900, 2.0), ("fill", (2.5, -2.5, 1.6), 400, 3.0),
                                 ("rim", (0, 2.5, 2.5), 500, 2.0)):
    ld = bpy.data.lights.new(name, "AREA")
    ld.energy, ld.size = energy, size
    lo = bpy.data.objects.new(name, ld)
    lo.location = loc
    lo.rotation_euler = (Vector((0, 0, 1.0)) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(lo)
world = bpy.data.worlds.new("w")
world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.55, 0.57, 0.6, 1)
world.node_tree.nodes["Background"].inputs[1].default_value = 0.6
scene.world = world
floor = bpy.data.meshes.new("floor")
floor.from_pydata([(-5, -5, 0), (5, -5, 0), (5, 5, 0), (-5, 5, 0)], [], [(0, 1, 2, 3)])
fo = bpy.data.objects.new("floor", floor)
scene.collection.objects.link(fo)

scene.render.engine = "CYCLES"
prefs = bpy.context.preferences.addons["cycles"].preferences
for backend in ("OPTIX", "CUDA"):
    try:
        prefs.compute_device_type = backend
        prefs.get_devices()
        if any(d.type == backend for d in prefs.devices):
            for d in prefs.devices:
                d.use = d.type == backend
            scene.cycles.device = "GPU"
            break
    except TypeError:
        continue
scene.cycles.samples = 96
scene.cycles.use_denoising = True
scene.render.resolution_x = int(700 * len(usds))
scene.render.resolution_y = 900 if head else 1400
scene.render.film_transparent = False
scene.view_settings.view_transform = "AgX"
scene.render.filepath = str(out)
out.parent.mkdir(parents=True, exist_ok=True)
bpy.ops.render.render(write_still=True)
print(f"[preview] wrote {out}")
