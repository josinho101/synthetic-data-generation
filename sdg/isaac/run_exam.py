"""Runs inside Isaac Sim (python.sh): play X-ray exam visits of synthetic patients in generated rooms, live.

Started by scripts/run_pipeline.py with a job file:   <isaac>/python.sh isaac/run_exam.py --job job.json

Per visit (one human, one room, one exam) a new in-memory stage is built (nothing is saved):
  /World/Room                   room reference; detector + tube parked, then moved to the patient's T7 height
                                (sequence.yaml detector, room/isaac/compose_scene.py)
  /World/HumanMotionLibrary     NVIDIA human motion library (omni.anim.behavior)
  /World/Patients/<id>          the synthetic human (payload) at the start point, an identity joint "SkelOrigin" at the
                                top of its skeleton, BehaviorAgentAPI + retarget tags and axes of its rig
                                (isaac.retarget_maps: configs/retarget_zanatomy.yaml, retarget_mpfb.yaml)
  /World/NavMeshVolume          NavMesh over room, check-in room and the area outside the entrance (patient-sized agent,
                                5 cm sampling; set as this stage's navmeshSettings, Isaac preferences are not changed)
  .../TubeHead/FOVLight         collimator field light (RectLight + ShapingAPI along the beam)
The patient then performs the planned steps (sdg_xray/visit.py) through the behavior agent API: move_to per route point
(natural walking with NavMesh path finding), idle(facing) (turns in place), custom_action (the X-ray arm poses, as pose
clips added to the motion library, see sdg_xray/pose_clips.py), and the FOV light is switched. Every step is printed ("[xray] ...") and written to timeline.txt.
While capturing, every frame also gets annotations/<frame>.json (vertebra, hip and shoulder heights read from the
animated skeleton, sdg_xray/annotations.py), and the points are drawn into the RGB images (annotations.overlay).
Any error prints "[xray] [ERROR] ...", marks the visit failed in sd_info.json and ends Isaac Sim with exit code 1.
"""

import argparse
import json
import shutil
import tempfile
import math
import os
import sys
import time
import traceback
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

from sdg_xray import sd as sdmod  # noqa: E402  (no third-party imports)


class ExamError(RuntimeError):
    pass


def say(msg: str) -> None:
    print(f"[xray] {msg}", flush=True)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--job", required=True, help="job JSON written by scripts/run_pipeline.py")
    return parser.parse_args()


ARGS = parse_args()
JOB = json.loads(Path(ARGS.job).read_text())
ISAAC = JOB["isaac"]
HEADLESS = bool(ISAAC.get("headless"))

from isaacsim import SimulationApp  # noqa: E402

say(f"Starting Isaac Sim ({'headless' if HEADLESS else 'GUI'})")
APP = SimulationApp({"headless": HEADLESS, "width": 1600, "height": 900, "anti_aliasing": 0})

import carb  # noqa: E402
import numpy as np  # noqa: E402
import omni.kit.app  # noqa: E402

if (JOB.get("capture") or {}).get("enabled") or ISAAC.get("debug_capture_dir"):
    for _key in ("/app/asyncRendering", "/app/asyncRenderingLowLatency", "/omni/replicator/asyncRendering"):
        carb.settings.get_settings().set(_key, False)     # each captured image belongs to the frame it is labelled with
if ISAAC.get("idle_animation_tags"):      # before the behavior extension starts
    carb.settings.get_settings().set("/exts/omni.anim.behavior.core/idleAnimationTags",
                                     [str(t) for t in ISAAC["idle_animation_tags"]])
_ext_manager = omni.kit.app.get_app().get_extension_manager()
for _ext in ISAAC.get("extensions") or []:
    if not _ext_manager.set_extension_enabled_immediate(_ext, True):
        say(f"[ERROR] extension {_ext} could not be enabled")
        APP.close()
        sys.exit(1)
# NavMesh: bake once on demand. Auto re-bake on every stage change (default on) re-bakes over the high-poly human
# while it loads and stalls the app for many minutes.
_settings = carb.settings.get_settings()
for _key in ("autoRebakeOnChanges", "vizGeomEnable", "vizSurfaceEnable", "vizOutlineEnable", "viewNavMesh"):
    _settings.set(f"/exts/omni.anim.navigation.core/navMesh/config/{_key}", False)     # session only, not saved
APP.update()

import omni.anim.behavior.core as bh  # noqa: E402
import omni.anim.behavior.schema as behavior_schema  # noqa: E402
import omni.anim.navigation.core as nav  # noqa: E402
import omni.kit.commands  # noqa: E402
import omni.timeline  # noqa: E402
import omni.usd  # noqa: E402
from omni.anim.navigation.core.scripts.command import NAVMESH_VOLUME_INCLUDE, CreateNavMeshVolumeCommand  # noqa: E402
from omni.anim.navigation.schema import NAV_MESH_EXCLUDE_API  # noqa: E402
from omni.anim.retarget.core.scripts.rig import RetargetRig  # noqa: E402
from omni.anim.retarget.core.scripts.utils import set_forward_axis, set_up_axis  # noqa: E402
from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdPhysics, UsdShade, UsdSkel, Vt  # noqa: E402

from sdg_xray import annotations, clothing, coco, fov_ies, fov_target, pose_clips  # noqa: E402
from sdg_xray.rig import TPOSE_SEGMENTS, check_tag_chains  # noqa: E402

sys.path.insert(0, str(Path(JOB["compose_scene"]).parent))
import compose_scene  # noqa: E402  (room/isaac/compose_scene.py)

FPS = float(ISAAC.get("fps", 30))
REALTIME = bool(ISAAC.get("realtime", True)) and not HEADLESS
SEQ = JOB["sequence"]
TASK_TIMEOUT_S = float(SEQ.get("task_timeout_s", 90))
DEBUG_HANDS = bool(JOB.get("debug_hands"))
TUBE_HEAD = "/World/Room/Equipment/TubeStand/Carriage/Arm/TubeHead"
MOTION_LIB_PATH = "/World/HumanMotionLibrary"
POSE_CLIPS = {}       # arm pose name -> {action, file, anchor, wrist_offsets}; built once per run
LIB_TO_TAG = {"Pelvis": "Hips", "Head": "Head", "Chest": "Chest", "Neck1": "Neck1", "Spine1": "Spine1"}
LIB_HEAD_M = 1.65     # library rig Head joint height (m), updated when the clips are built
CLIP_DIR = Path(tempfile.mkdtemp(prefix="sdg_pose_clips_"))
UP = Gf.Vec3d(0, 0, 1)

timeline = omni.timeline.get_timeline_interface()
behavior = bh.acquire_interface()
TASK_ERRORS = {}      # task id -> BehaviorTaskError code from the task-ended event


def _on_task_ended(event):
    try:
        payload = event.payload if hasattr(event, "payload") else event
        error = payload["task_error"]
        try:
            error = bh.BehaviorTaskError(error).name
        except Exception:
            pass
        TASK_ERRORS[payload["task_id"]] = error
    except Exception:
        pass


import carb.eventdispatcher  # noqa: E402

_task_sub = carb.eventdispatcher.get_eventdispatcher().observe_event(
    observer_name="sdg", event_name=bh.GLOBAL_EVENT_BEHAVIOR_TASK_ENDED, on_event=_on_task_ended)
navmesh = nav.acquire_interface()
_last_tick = [time.perf_counter()]
FRAME_HOOKS = []      # called after every simulated frame (debug capture)


# ----------------------------------------------------------------------------------------------------------------- utils
def tick(frames: int = 1) -> None:
    """Advance the app (and the playing timeline) by `frames` frames; at wall-clock speed in GUI real-time mode."""
    for _ in range(frames):
        APP.update()
        if REALTIME:
            wait = 1.0 / FPS - (time.perf_counter() - _last_tick[0])
            if wait > 0:
                time.sleep(wait)
        _last_tick[0] = time.perf_counter()
        if FRAME_HOOKS:
            for hook in FRAME_HOOKS:
                hook()
        if not APP.is_running():
            raise ExamError("Isaac Sim window was closed")


def sim_time() -> float:
    return float(timeline.get_current_time())


def f3(v):
    return carb.Float3(float(v[0]), float(v[1]), float(v[2]))


def v3(c):
    return Gf.Vec3d(c.x, c.y, c.z)


def wait_loaded(check, what: str, timeout_s: float) -> None:
    start = time.time()
    while not check():
        if time.time() - start > timeout_s:
            raise ExamError(f"{what}: not loaded after {timeout_s:.0f} s")
        APP.update()


# ----------------------------------------------------------------------------------------------------------------- stage
def build_stage(visit: dict):
    """New stage with room, motion library, patient agent, navmesh and FOV light. Returns (stage, skelroot path)."""
    human, room = visit["human"], visit["room"]
    ctx = omni.usd.get_context()
    if not ctx.new_stage():
        raise ExamError("could not create a new stage")
    APP.update()
    stage = ctx.get_stage()
    say(f"  stage: room {room['id']} ({room['usd']})")
    park = (SEQ.get("detector") or {}).get("park_height_m", 1.55) if (SEQ.get("detector") or {}).get("move") else None
    info = compose_scene.compose_into(stage, room["usd"], None, human["chest_height_m"] if park is None else park)
    wait_loaded(lambda: stage.GetPrimAtPath("/World/Room/Markers/PatientStand").IsValid(), "room", 120)
    say(f"  stage: detector and tube at {info.get('detector_height_m')} m ({'patient T7' if park is None else 'parked'})")
    if human.get("baked"):             # Unreal-baked clip library: no motion library, agent or retarget
        holder = add_baked_patient(stage, human, visit["steps"][0])
        say(f"  stage: collision shapes added to {add_room_colliders(stage)} more room parts")
        add_navmesh(stage)
        add_fov_light(stage)
        add_outside_light(stage, visit["steps"][0])
        return stage, holder

    omni.kit.commands.execute("CreatePayloadCommand", usd_context=ctx, path_to=Sdf.Path(MOTION_LIB_PATH),
                              asset_path=ISAAC["motion_library"], prim_path=None, instanceable=False, select_prim=False)

    def motion_lib_ready():
        prim = stage.GetPrimAtPath(MOTION_LIB_PATH)
        return prim.IsValid() and prim.IsA(behavior_schema.BEHAVIOR_MOTION_LIBRARY) and bool(prim.GetChildren())

    wait_loaded(motion_lib_ready, f"motion library {ISAAC['motion_library']}", float(ISAAC.get("startup_timeout_s", 600)))
    say("  stage: motion library loaded")
    register_pose_clips(stage)

    skelroot = add_patient(stage, human, visit["steps"][0])
    add_navmesh(stage)
    add_fov_light(stage)
    add_outside_light(stage, visit["steps"][0])
    return stage, skelroot


def build_pose_clips(stage) -> None:
    """Once per run: one custom-action clip per arm pose of poses.yaml, built from the library's Idle clip."""
    global LIB_HEAD_M
    idle_prim = stage.GetPrimAtPath(f"{MOTION_LIB_PATH}/BuiltinActions/Idle/Idle")
    wait_loaded(lambda: idle_prim.IsValid() and idle_prim.IsA(UsdSkel.Animation), "motion library Idle clip", 120)
    joints, frames = pose_clips.read_idle(UsdSkel.Animation(idle_prim))
    timing = JOB["timing"]
    # the clip's hold (ActionLoop) section covers the whole time in the pose (settle + FOV light + hold after): with a
    # shorter loop than the custom action's duration the action did not finish its blend-out in time
    hold_clip_s = max(2.0, float(timing.get("settle_s", 0)) + float(timing.get("fov_on_s", 1.0))
                      + float(timing.get("hold_after_s", 0)) + 0.5)
    for name, pose in JOB["arm_poses"].items():
        action = "Xray" + "".join(part.capitalize() for part in name.split("_"))
        path = CLIP_DIR / f"{action}.usda"
        try:
            info = pose_clips.write_pose_clip(str(path), action, joints, frames, pose, fps=FPS,
                                              blend_in_s=float(timing.get("arms_up_s", 2.0)), hold_s=hold_clip_s,
                                              blend_out_s=float(timing.get("arms_down_s", 1.2)))
        except pose_clips.ClipError as exc:
            raise ExamError(f"arm pose {name}: {exc}")
        posed = info["posed"]
        anchor = posed["Head"] if pose.get("anchor", "Head") == "Head" else posed["Pelvis"]
        offsets = {side: [posed[w][i] - anchor[i] for i in range(3)] for side, w in (("left", "L_Wrist"), ("right", "R_Wrist"))}
        POSE_CLIPS[name] = {"action": action, "file": str(path), "anchor": pose.get("anchor", "Head"), "wrist_offsets": offsets}
        LIB_HEAD_M = posed["Head"][1] / 100.0
        say(f"  pose clip {action}: {info['frames']} frames, hold {info['loop']}, wrists "
            f"L {tuple(round(v) for v in offsets['left'])} R {tuple(round(v) for v in offsets['right'])} cm from "
            f"{pose.get('anchor', 'Head')}")


def register_pose_clips(stage) -> None:
    """Add the pose clips as custom actions to this stage's motion library (before Play: agents read it then)."""
    if not POSE_CLIPS:
        build_pose_clips(stage)
    scope = f"{MOTION_LIB_PATH}/CustomActions"
    stage.DefinePrim(scope, "Scope")
    stage.DefinePrim(f"{scope}/Xray", "Scope")
    for clip in POSE_CLIPS.values():
        prim = stage.DefinePrim(f"{scope}/Xray/{clip['action']}")
        prim.GetPayloads().AddPayload(clip["file"])
        prim.CreateRelationship("animationSkelBinding:sourceSkeleton").SetTargets([Sdf.Path(f"{MOTION_LIB_PATH}/Skeleton")])
    APP.update()
    say(f"  stage: pose actions {', '.join(c['action'] for c in POSE_CLIPS.values())} added to the motion library")


def add_patient(stage, human: dict, spawn: dict) -> Sdf.Path:
    """The human, placed at the spawn step's position and facing before Play (the agent is created there)."""
    holder = stage.DefinePrim(f"/World/Patients/{human['id']}", "Xform")
    holder.GetPayloads().AddPayload(human["usd"])
    if spawn.get("op") == "spawn":
        xf = UsdGeom.Xformable(holder)
        xf.AddTranslateOp().Set(Gf.Vec3d(*spawn["position"]))
        f = spawn["facing"]
        xf.AddRotateZOp().Set(math.degrees(math.atan2(f[1], f[0])) + 90.0)   # human front (-Y) onto `facing`
    wait_loaded(lambda: any(p.IsA(UsdSkel.Skeleton) for p in Usd.PrimRange(holder)), f"human {human['id']}", 120)
    skelroots = [p for p in Usd.PrimRange(holder) if p.IsA(UsdSkel.Root)]
    skeletons = [p for p in Usd.PrimRange(holder) if p.IsA(UsdSkel.Skeleton)]
    if len(skelroots) != 1 or len(skeletons) != 1:
        raise ExamError(f"human {human['id']}: expected 1 SkelRoot and 1 Skeleton, found {len(skelroots)} / {len(skeletons)}")
    skelroot, skel = skelroots[0], UsdSkel.Skeleton(skeletons[0])
    add_identity_root(skelroot, skel, human["retarget"]["root_joint_name"])
    if ISAAC.get("hide_anatomy", True):
        hidden = 0
        for prim in Usd.PrimRange(skelroot):
            if prim.GetName().startswith(("bone_", "teeth_")) and prim.IsA(UsdGeom.Imageable):
                UsdGeom.Imageable(prim).MakeInvisible()
                hidden += 1
        say(f"  stage: {hidden} anatomical bone meshes hidden (isaac.hide_anatomy)")
    body = next((p for p in Usd.PrimRange(skelroot) if p.IsA(UsdGeom.Mesh) and p.GetName() == "base"), None)
    if body is not None and ISAAC.get("debug_clear_body_holes"):          # debugging: render the full body
        UsdGeom.Mesh(body).GetHoleIndicesAttr().Set([])
    body_holes = UsdGeom.Mesh(body).GetHoleIndicesAttr().Get() if body is not None else None
    if body_holes is not None and len(body_holes):
        say(f"  stage: the human model already hides {len(body_holes)} body faces under its clothing")
    elif ISAAC.get("hide_body_under_clothes", True) and human.get("clothing"):
        info = clothing.hide_body_under_clothes(skelroot, human["clothing"],
                                                max_dist_m=float(ISAAC.get("clothing_reach_m", 0.07)))
        say(f"  stage: {info['removed']}/{info['faces']} body faces under clothing hidden "
            f"({', '.join(info['garments']) or 'no garments found'})")
    APP.update()

    skelroot.ApplyAPI(behavior_schema.BEHAVIOR_AGENT_API)
    skelroot.GetRelationship("behavior:motionLibrary").SetTargets([Sdf.Path(MOTION_LIB_PATH)])
    retarget(skel, human)
    omni.kit.commands.execute("ApplyNavMeshAPICommand", prim_path=skelroot.GetPath(), api=NAV_MESH_EXCLUDE_API)
    APP.update()
    say(f"  stage: patient {human['id']} ({human.get('height_cm')} cm, rig {human.get('rig')}) is a behavior agent")
    return skelroot.GetPath()


def add_identity_root(skelroot, skel, name: str) -> None:
    """The retargeter needs Hips below a root joint and the behavior system needs the skeleton root at the origin.
    Humans built before the humans pipeline added it (MPFB's top joint "root" sits at the pelvis) get an identity
    joint above it here (skeleton, per-joint primvars and every skinned mesh's skel:joints; in the in-memory stage
    only). `name` must not be "root" in any case."""
    joints = list(skel.GetJointsAttr().Get())
    if joints[0] == name:
        return
    skel.GetJointsAttr().Set([name] + [f"{name}/{j}" for j in joints])
    for attr in (skel.GetBindTransformsAttr(), skel.GetRestTransformsAttr()):
        attr.Set([Gf.Matrix4d(1.0)] + list(attr.Get()))
    lengths = skel.GetPrim().GetAttribute("primvars:blender:bone_lengths")
    if lengths and lengths.Get() is not None and len(lengths.Get()) == len(joints):
        lengths.Set([0.1] + list(lengths.Get()))
    for prim in Usd.PrimRange(skelroot):
        if prim.IsA(UsdGeom.Mesh) and prim.HasAPI(UsdSkel.BindingAPI):
            binding = UsdSkel.BindingAPI(prim)
            own = binding.GetJointsAttr()
            source = list(own.Get()) if own and own.HasAuthoredValue() else joints
            binding.CreateJointsAttr().Set([f"{name}/{j}" for j in source])


def retarget(skel, human: dict) -> None:
    """Tag map, axes and retarget pose of the human's rig (human["retarget"]: isaac.retarget_maps -> retarget_*.yaml)."""
    human_id, block = human["id"], human["retarget"]
    tags = block["tags"]
    leafs = {j.split("/")[-1] for j in skel.GetJointsAttr().Get()}
    missing = sorted(j for j in tags.values() if j not in leafs)
    if missing:
        raise ExamError(f"human {human_id}: retarget joints of {block['config']}.yaml missing in the skeleton "
                        f"(rig {human.get('rig')}): {', '.join(missing)}")
    chain_errors = check_tag_chains(skel.GetJointsAttr().Get(), tags)
    if chain_errors:
        raise ExamError(f"human {human_id}: tagged joints do not form chains ({'; '.join(chain_errors)}). A forearm "
                        f"bone outside the arm chain means the human was built before mpfb-humans "
                        f"skeleton.zanatomy.rig_parent_overrides: rebuild the humans")
    rig = RetargetRig(ISAAC.get("motion_library_rig", "Human"))
    rig.set_skeleton(skel)
    rig.set_joint_mappings(tags)
    set_up_axis(skel, block.get("up_axis", "Z"))
    set_forward_axis(skel, block.get("forward_axis", "MINUS Y"))
    if not rig.auto_setup(use_mapping=False, auto_facing=False, auto_tagging=False, auto_posing=True):
        raise ExamError(f"human {human_id}: retarget set-up (retarget pose) failed")
    mapped = rig.get_tag_joint_mapping()
    if len(mapped) < len(tags):
        raise ExamError(f"human {human_id}: only {len(mapped)}/{len(tags)} retarget tags applied")
    success, _, template = rig.get_reference_skeleton()
    if not success:
        raise ExamError("reference skeleton of the retarget rig not found")
    set_tpose_retarget_pose(skel, tags, str(template), human_id)


def _skel_fk(local, parents):
    world = [None] * len(local)
    for i, parent in enumerate(parents):
        world[i] = Gf.Matrix4d(local[i]) * world[parent] if parent >= 0 else Gf.Matrix4d(local[i])
    return world


def _reference_tag_positions(template: str) -> dict:
    """Tag -> rest position of the retarget rig's reference skeleton (a T-pose), in the human frame (Z up, -Y front)."""
    ref_stage = Usd.Stage.Open(template)
    ref = next(UsdSkel.Skeleton(p) for p in ref_stage.Traverse() if p.IsA(UsdSkel.Skeleton))
    joints = list(ref.GetJointsAttr().Get())
    pose_attr = ref.GetPrim().GetAttribute("controlRig:retargetTransforms")
    pose = list(pose_attr.Get()) if pose_attr and pose_attr.Get() else list(ref.GetRestTransformsAttr().Get())
    world = _skel_fk(pose, list(UsdSkel.Topology(joints).GetParentIndices()))
    # the reference rig's joints are named as in its "Default" automap: [tag, joint] pairs
    automap = Path(template).parent.parent / "automap" / "Default.automap.json"
    if not automap.exists():
        raise ExamError(f"reference automap not found: {automap}")
    tag_to_joint = {tag: joint for tag, joint in json.loads(automap.read_text())["mappings"] if tag and joint}
    leaf_index = {j.split("/")[-1]: i for i, j in enumerate(joints)}
    pos = {tag: world[leaf_index[j]].ExtractTranslation() for tag, j in tag_to_joint.items() if j in leaf_index}
    y_up = UsdGeom.GetStageUpAxis(ref_stage) == UsdGeom.Tokens.y
    to_human = (lambda v: Gf.Vec3d(v[0], -v[2], v[1])) if y_up else (lambda v: Gf.Vec3d(v))
    out = {tag: to_human(v) for tag, v in pos.items()}
    if out["LeftToeBase"][1] > out["LeftFoot"][1]:      # toes must point to the front (-Y); flip if the rig faces -Z
        out = {tag: Gf.Vec3d(v[0], -v[1], v[2]) for tag, v in out.items()} if y_up else out
    if out["LeftArm"][0] < out["RightArm"][0]:           # patient's left = +X
        raise ExamError("reference skeleton: unexpected left/right orientation")
    return out


def set_tpose_retarget_pose(skel, tags: dict, template: str, human_id: str) -> None:
    """The humans rest in an A-pose (arms ~45-50 deg down, forearms angled forward; MPFB and Z-Anatomy rigs alike); the
    motion library's reference rig is a T-pose, and the retargeter's auto-posing leaves the human unchanged, so every
    motion would be transferred relative to the wrong posture (raised, bent forearms). Author the retarget pose
    (controlRig:retargetTransforms) ourselves: rotate each tagged segment onto the reference T-pose direction and roll
    the hands to the same palm orientation. Works on tags only, so it serves every rig."""
    ref = _reference_tag_positions(template)
    joints = list(skel.GetJointsAttr().Get())
    parents = list(UsdSkel.Topology(joints).GetParentIndices())
    index = {j.split("/")[-1]: i for i, j in enumerate(joints)}
    tag_index = {tag: index[leaf] for tag, leaf in tags.items() if leaf in index}
    local = [Gf.Matrix4d(m) for m in skel.GetRestTransformsAttr().Get()]

    def rotate_joint(i, rotation, world):
        p = world[i].ExtractTranslation()
        moved = world[i] * Gf.Matrix4d(1.0).SetTranslate(-p) * Gf.Matrix4d(1.0).SetRotate(rotation) * \
            Gf.Matrix4d(1.0).SetTranslate(p)
        local[i] = moved * world[parents[i]].GetInverse() if parents[i] >= 0 else moved

    for a, b in TPOSE_SEGMENTS:
        if a not in tag_index or b not in tag_index or a not in ref or b not in ref:
            continue
        world = _skel_fk(local, parents)
        cur = world[tag_index[b]].ExtractTranslation() - world[tag_index[a]].ExtractTranslation()
        want = ref[b] - ref[a]
        if cur.GetLength() < 1e-6 or want.GetLength() < 1e-6:
            continue
        rotate_joint(tag_index[a], Gf.Rotation(cur, want), world)
        if a.endswith("Hand"):                       # palm: index -> pinky knuckles like the reference
            side = a[:-4]
            i2, p2 = f"{side}HandIndex2", f"{side}HandPinky2"
            if all(t in tag_index and t in ref for t in (i2, p2)):
                world = _skel_fk(local, parents)
                axis = want.GetNormalized()
                cur2 = world[tag_index[p2]].ExtractTranslation() - world[tag_index[i2]].ExtractTranslation()
                want2 = ref[p2] - ref[i2]
                cur2, want2 = cur2 - axis * Gf.Dot(cur2, axis), want2 - axis * Gf.Dot(want2, axis)
                if cur2.GetLength() > 1e-6 and want2.GetLength() > 1e-6:
                    rotate_joint(tag_index[a], Gf.Rotation(cur2, want2), world)
    world = _skel_fk(local, parents)
    worst = 0.0
    for a, b in TPOSE_SEGMENTS:
        if a in tag_index and b in tag_index and a in ref and b in ref:
            cur = (world[tag_index[b]].ExtractTranslation() - world[tag_index[a]].ExtractTranslation()).GetNormalized()
            worst = max(worst, math.degrees(math.acos(max(-1.0, min(1.0, Gf.Dot(cur, (ref[b] - ref[a]).GetNormalized()))))))
    skel.GetPrim().GetAttribute("controlRig:retargetTransforms").Set(Vt.Matrix4dArray(local))
    say(f"  stage: retarget pose = reference T-pose (largest segment deviation {worst:.1f} deg)")


NAVMESH_AGENT = {   # isaac.yaml navmesh key -> navigation setting (cm)
    "agent_min_radius_m": "agentMinRadius", "agent_max_radius_m": "agentMaxRadius", "agent_min_height_m": "agentMinHeight",
    "agent_max_step_height_m": "agentMaxStepHeight", "agent_min_island_radius_m": "agentMinIslandRadius",
    "sampling_distance_m": "agentSamplingDistance",
}


def add_navmesh(stage) -> None:
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
    box = cache.ComputeWorldBound(stage.GetPrimAtPath("/World/Room")).ComputeAlignedRange()
    cfg = ISAAC.get("navmesh") or {}
    # Agent size / sampling as stage navmesh settings (this in-memory stage only; Isaac's saved preferences are
    # untouched). The navigation extension reads them from the root layer's customLayerData, in cm.
    nav_settings = {setting: float(cfg[key]) * 100.0 for key, setting in NAVMESH_AGENT.items() if cfg.get(key) is not None}
    nav_settings["autoRebakeOnChanges"] = False
    layer = stage.GetRootLayer()
    data = dict(layer.customLayerData)
    data["navmeshSettings"] = dict(data.get("navmeshSettings", {}), **nav_settings)
    layer.customLayerData = data
    for setting, value in nav_settings.items():
        _settings.set(f"/exts/omni.anim.navigation.core/navMesh/config/{setting}", value)
    margin, height = float(cfg.get("margin_m", 3.0)), float(cfg.get("height_m", 2.4))
    lo, hi = box.GetMin(), box.GetMax()
    CreateNavMeshVolumeCommand(parent_prim_path=Sdf.Path("/World"), volume_type=NAVMESH_VOLUME_INCLUDE).do()
    volume = UsdGeom.Xformable(stage.GetPrimAtPath("/World/NavMeshVolume"))
    volume.ClearXformOpOrder()
    volume.AddTranslateOp().Set(Gf.Vec3d((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, height / 2 - 0.1))
    volume.AddScaleOp().Set(Gf.Vec3d(hi[0] - lo[0] + 2 * margin, hi[1] - lo[1] + 2 * margin, height))
    if stage.GetPrimAtPath("/World/Room/Corridor"):            # the room has its own corridor floor
        return
    floor = UsdGeom.Mesh.Define(stage, "/World/OutsideFloor")   # walkable ground outside the suite
    x0, y0, x1, y1 = lo[0] - margin, lo[1] - margin, hi[0] + margin, hi[1] + margin
    floor.CreatePointsAttr([(x0, y0, -0.002), (x1, y0, -0.002), (x1, y1, -0.002), (x0, y1, -0.002)])
    floor.CreateFaceVertexCountsAttr([4])
    floor.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    floor.CreateDisplayColorAttr([(0.55, 0.56, 0.58)])
    UsdPhysics.CollisionAPI.Apply(floor.GetPrim())               # the NavMesh is baked from collision geometry


FOV_LIGHT = f"{TUBE_HEAD}/Collimator/FOVLight"


def field_geometry(stage):
    """(distance from the field light to the image plane (m), field size at the image plane [w, h] (cm))."""
    light = stage.GetPrimAtPath(FOV_LIGHT)
    sid = float(stage.GetPrimAtPath(f"{TUBE_HEAD}/FocalSpot").GetAttribute("sdg:sid_m").Get() or 1.5)
    xf = UsdGeom.XformCache()
    d = np.array(xf.GetLocalToWorldTransform(light).ExtractTranslation() -
                 xf.GetLocalToWorldTransform(stage.GetPrimAtPath(TUBE_HEAD)).ExtractTranslation())
    field = light.GetAttribute("sdg:field_cm").Get() if light.HasAttribute("sdg:field_cm") else None
    return sid - float(np.linalg.norm(d)), list(field) if field else (SEQ.get("fov_light") or {}).get("field_cm", [35, 43])


def add_fov_light(stage) -> None:
    """The room's collimator field light (Collimator/FOVLight, IES rectangle, invisible until an exposure). Rooms built
    before the room pipeline had it get the same light here, from sequence.yaml -> fov_light."""
    light_cfg = SEQ.get("fov_light") or {}
    if not light_cfg.get("enabled", True):
        return
    existing = stage.GetPrimAtPath(FOV_LIGHT)
    if existing and existing.GetTypeName().endswith("Light"):
        if light_cfg.get("intensity_override"):
            existing.GetAttribute("inputs:intensity").Set(float(light_cfg["intensity_override"]))
        sid, (w_cm, h_cm) = field_geometry(stage)                 # older rooms: the field was too small at the detector
        ies = CLIP_DIR / f"fov_field_{sid:.3f}.ies"
        fov_ies.write_rect_ies(ies, math.degrees(math.atan(w_cm / 200.0 / sid)), math.degrees(math.atan(h_cm / 200.0 / sid)),
                               v_step=0.2, h_step=1.0)
        UsdLux.ShapingAPI(existing).CreateShapingIesFileAttr().Set(Sdf.AssetPath(str(ies)))
        UsdGeom.Imageable(existing).MakeInvisible()
        say(f"  stage: collimator FOV light from the room, {w_cm:.0f} x {h_cm:.0f} cm at the detector")
        return
    head = stage.GetPrimAtPath(TUBE_HEAD)
    window = stage.GetPrimAtPath(f"{TUBE_HEAD}/Collimator/LightWindow")
    if not head or not window:
        raise ExamError(f"room has no {TUBE_HEAD}/Collimator/LightWindow (FOV light)")
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
    centre = cache.ComputeRelativeBound(window, head).ComputeAlignedRange().GetMidpoint()
    sid = (stage.GetPrimAtPath(f"{TUBE_HEAD}/FocalSpot").GetAttribute("sdg:sid_m").Get() or 1.5) - centre[1] - 0.03
    w_cm, h_cm = light_cfg.get("field_cm", [35, 43])
    ies = CLIP_DIR / "fov_field.ies"
    fov_ies.write_rect_ies(ies, math.degrees(math.atan(w_cm / 200.0 / sid)), math.degrees(math.atan(h_cm / 200.0 / sid)))
    light = UsdLux.DiskLight.Define(stage, FOV_LIGHT)
    xf = UsdGeom.Xformable(light)
    xf.AddTranslateOp().Set(Gf.Vec3d(centre[0], centre[1] + 0.03, centre[2]))
    xf.AddRotateXOp().Set(90.0)                                   # emits along -Z -> along TubeHead +Y (the beam)
    light.CreateRadiusAttr(0.01)
    light.CreateColorAttr(Gf.Vec3f(*light_cfg.get("color", [1.0, 0.96, 0.82])))
    light.CreateIntensityAttr(float(light_cfg.get("intensity", 150000)))
    shaping = UsdLux.ShapingAPI.Apply(light.GetPrim())
    shaping.CreateShapingIesFileAttr(Sdf.AssetPath(str(ies)))
    shaping.CreateShapingIesNormalizeAttr(False)
    UsdGeom.Imageable(light).MakeInvisible()
    say("  stage: collimator FOV light added (room has none)")


def add_outside_light(stage, spawn: dict) -> None:
    """The room pipeline lights only the suite; light the area outside the entrance where the patient arrives and
    leaves with a copy of one of the room's own ceiling panels (same size, intensity, colour temperature)."""
    cfg = SEQ.get("outside_light") or {}
    if not cfg.get("enabled", True) or spawn.get("op") != "spawn":
        return
    if stage.GetPrimAtPath("/World/Room/Corridor/Light"):      # the room lights its corridor itself
        say("  stage: corridor light from the room")
        return
    panel = next((UsdLux.RectLight(p) for p in Usd.PrimRange(stage.GetPrimAtPath("/World/Room/Lights"))
                  if p.IsA(UsdLux.RectLight)), None)
    light = UsdLux.RectLight.Define(stage, "/World/OutsideLight")
    pos, facing = spawn["position"], spawn["facing"]
    ahead = float(cfg.get("towards_door_m", 0.6))
    UsdGeom.Xformable(light).AddTranslateOp().Set(
        Gf.Vec3d(pos[0] + facing[0] * ahead, pos[1] + facing[1] * ahead, float(cfg.get("height_m", 2.6))))
    if panel is not None:
        for name in ("Intensity", "Width", "Height", "ColorTemperature", "EnableColorTemperature", "Exposure", "Normalize"):
            value = getattr(panel, f"Get{name}Attr")().Get()
            if value is not None:
                getattr(light, f"Create{name}Attr")(value)
    else:
        light.CreateIntensityAttr(3000.0)
        light.CreateWidthAttr(1.2)
        light.CreateHeightAttr(0.6)
    if cfg.get("intensity_scale", 1.0) != 1.0:
        light.GetIntensityAttr().Set(light.GetIntensityAttr().Get() * float(cfg["intensity_scale"]))
    say("  stage: corridor light outside the entrance (copy of a room ceiling panel)")


def set_fov_light(stage, on: bool) -> None:
    prim = stage.GetPrimAtPath(FOV_LIGHT)
    if prim:
        (UsdGeom.Imageable(prim).MakeVisible if on else UsdGeom.Imageable(prim).MakeInvisible)()


class Detector:
    """Moves detector and tube (and the cameras on them) to the patient's chest height."""

    def __init__(self, stage, human: dict):
        self.stage, self.human = stage, human
        self.now = self.park = compose_scene.detector_height(stage)
        self.target = self.now

    def aim(self, patient) -> float:
        """Target height: T7 of the standing patient (the annotated point), or of the rest pose."""
        t7 = [p for p in self.human.get("annotation_points") or [] if p["group"] == "vertebrae" and p["name"] == "T7"]
        z = float(self.human["chest_height_m"])
        if t7 and isinstance(patient, BakedPatient):
            world = BakedPoseReader(patient, annotations.joints_needed(t7)).read()
            z = float(annotations.posed(t7, world)[0][2])
        self.target, _ = self.at(z)
        self.set(self.park)
        return self.target

    def at(self, height: float):
        return compose_scene.set_detector_height(self.stage, height)

    def set(self, height: float):
        if self.now is not None:
            self.now, _ = self.at(height)

    def step(self, x: float):
        """x: 0 (parked) .. 1 (at the patient's height), eased."""
        if self.now is not None:
            self.set(self.park + (self.target - self.park) * x * x * x * (10 - 15 * x + 6 * x * x))


class FovTarget:
    """Crosshair, ring and laser line of the light field on the patient (sdg_xray/fov_target.py), shown with the light."""

    def __init__(self, stage, patient):
        self.cfg = {**fov_target.DEFAULTS, **((SEQ.get("fov_light") or {}).get("target") or {})}
        self.stage, self.p, self.on = stage, patient, False
        self.head = stage.GetPrimAtPath(TUBE_HEAD)
        self.light = stage.GetPrimAtPath(FOV_LIGHT)               # lines and light come from the same point: they match
        reach, field = field_geometry(stage)                      # on every surface
        self.lines = fov_target.pattern(field, reach, self.cfg)
        self.topology = []                                        # (counts, indices) of the patient's meshes as shown now
        for attr, *_ in patient.meshes:
            m = UsdGeom.Mesh(attr.GetPrim())
            self.topology.append((np.asarray(m.GetFaceVertexCountsAttr().Get()), np.asarray(m.GetFaceVertexIndicesAttr().Get())))
        self.meshes = {}
        for name, colour, glow in (("lines", self.cfg["color"], 0.0), ("laser", self.cfg["laser_color"], self.cfg["laser_glow"])):
            n = sum(len(x) - 1 for x in self.lines[name])
            if not n:
                continue
            mesh = UsdGeom.Mesh.Define(stage, f"/World/FOVTarget/{name}")
            mesh.CreateFaceVertexCountsAttr([4] * n)
            mesh.CreateFaceVertexIndicesAttr(list(range(4 * n)))
            mesh.CreatePointsAttr(Vt.Vec3fArray([Gf.Vec3f(0, 0, -5)] * (4 * n)))
            mesh.CreateSubdivisionSchemeAttr("none")
            mesh.CreateDoubleSidedAttr(True)
            mat = UsdShade.Material.Define(stage, f"/World/FOVTarget/Looks/{name}")
            sh = UsdShade.Shader.Define(stage, f"/World/FOVTarget/Looks/{name}/Surface")
            sh.CreateIdAttr("UsdPreviewSurface")
            sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*colour))
            sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(1.0)
            if glow:
                sh.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*[c * glow for c in colour]))
            mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
            UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)
            self.meshes[name] = mesh
        self.show(False)

    def show(self, on: bool):
        self.on = on
        if on:
            xf, still = UsdGeom.XformCache(), []                  # what stands behind the patient
            for prim in Usd.PrimRange(self.stage.GetPrimAtPath("/World/Room/Equipment/WallStand")):
                if prim.IsA(UsdGeom.Mesh):
                    m, w = UsdGeom.Mesh(prim), np.array(xf.GetLocalToWorldTransform(prim))
                    pts = np.asarray(m.GetPointsAttr().Get(), float) @ w[:3, :3] + w[3, :3]
                    still.append(fov_target.triangles(pts, m.GetFaceVertexCountsAttr().Get(), m.GetFaceVertexIndicesAttr().Get()))
            self.still = np.concatenate(still)
            self.update()
        for mesh in self.meshes.values():
            (UsdGeom.Imageable(mesh).MakeVisible if on else UsdGeom.Imageable(mesh).MakeInvisible)()

    def update(self):
        if not self.on or not self.meshes:
            return
        xf = UsdGeom.XformCache()
        h = np.array(xf.GetLocalToWorldTransform(self.head))
        origin = np.array(xf.GetLocalToWorldTransform(self.light).ExtractTranslation())
        axes = h[[0, 2, 1], :3]                                   # tube head: +X right, +Z up, +Y beam
        tris = [self.still]
        for (attr, *_), (counts, indices) in zip(self.p.meshes, self.topology):
            w = np.array(xf.GetLocalToWorldTransform(attr.GetPrim()))
            tris.append(fov_target.triangles(np.asarray(attr.Get(), float) @ w[:3, :3] + w[3, :3], counts, indices))
        tris = np.concatenate(tris)
        for name, mesh in self.meshes.items():
            uv = np.concatenate(self.lines[name])
            depth = fov_target.cast(uv, tris, origin, axes)
            width = float(self.cfg["line_cm" if name == "lines" else "laser_line_cm"]) / 100.0
            out, k = [], 0
            for line in self.lines[name]:
                out.append(fov_target.ribbon(line, depth[k:k + len(line)], width, float(self.cfg["lift_cm"]) / 100.0, origin, axes))
                k += len(line)
            mesh.GetPointsAttr().Set(Vt.Vec3fArray.FromNumpy(np.concatenate(out).astype(np.float32)))


def check_route(steps) -> None:
    """Every walk segment must have a NavMesh path; name the first blocked one (e.g. a door too narrow)."""
    mesh = navmesh.get_navmesh()
    if mesh is None:
        raise ExamError("no NavMesh after baking")
    points = [("start", steps[0]["position"])] if steps and steps[0]["op"] == "spawn" else []
    for step in steps:
        if step["op"] == "walk":
            points += [(step["target"], p) for p in step["waypoints"]]
    for (name_a, a), (name_b, b) in zip(points, points[1:]):
        pa, island_a = mesh.query_closest_point(target=f3(a))
        pb, island_b = mesh.query_closest_point(target=f3(b))
        for name, want, got in ((name_a, a, pa), (name_b, b, pb)):
            if got is not None and math.hypot(got.x - want[0], got.y - want[1]) > 0.25:
                raise ExamError(f"route point {name} {tuple(round(v, 2) for v in want[:2])} is not on the NavMesh "
                                f"(nearest walkable {got.x:.2f}, {got.y:.2f}); room too tight for the agent radius?")
        path = mesh.query_shortest_path(start_pos=pa, end_pos=pb) if pa is not None and pb is not None else None
        points_on_path = path.get_points() if path is not None and hasattr(path, "get_points") else path
        if not points_on_path:
            raise ExamError(f"no NavMesh path from {name_a} {tuple(round(v, 2) for v in a[:2])} to {name_b} "
                            f"{tuple(round(v, 2) for v in b[:2])} (door too narrow / blocked?)")
        end = v3(points_on_path[-1]) if not isinstance(points_on_path[-1], Gf.Vec3d) else points_on_path[-1]
        if math.hypot(end[0] - b[0], end[1] - b[1]) > 0.3:
            raise ExamError(f"NavMesh path from {name_a} ends {math.hypot(end[0] - b[0], end[1] - b[1]):.2f} m short of "
                            f"{name_b} {tuple(round(v, 2) for v in b[:2])} (door too narrow / blocked?)")
    say(f"  stage: NavMesh route checked ({len(points) - 1} segments)")


# ----------------------------------------------------------------------------------------------------------------- agent
class Patient:
    def __init__(self, stage, skelroot: Sdf.Path, human: dict):
        self.stage, self.human = stage, human
        self.agent = None
        for _ in range(int(5 * FPS)):
            self.agent = behavior.get_agent(str(skelroot))
            if self.agent is not None:
                break
            tick()
        if self.agent is None:
            raise ExamError(f"behavior agent for {skelroot} was not created (motion library / retarget / navmesh)")
        height = self.agent.get_height() * UsdGeom.GetStageMetersPerUnit(stage)
        if not 0.5 < height < 2.5:
            raise ExamError(f"behavior agent height {height:.2f} m is implausible (retarget up/forward axes wrong?)")
        mpu = UsdGeom.GetStageMetersPerUnit(stage)
        radius = self.agent.get_radius() * mpu
        say(f"  agent ready: height {height:.2f} m, radius {radius:.2f} m, arm length {self.agent.get_arm_length() * mpu:.2f} m")
        max_radius = (ISAAC.get("navmesh") or {}).get("agent_max_radius_m")
        if max_radius and radius > float(max_radius):
            raise ExamError(f"agent radius {radius:.2f} m exceeds isaac.navmesh.agent_max_radius_m = {max_radius}")
        speed = SEQ.get("walk_speed_mps")
        if speed:
            self.agent.set_speed(float(speed) / UsdGeom.GetStageMetersPerUnit(stage))   # stage units per second
        self.action_task = None

    def position(self) -> Gf.Vec3d:
        return v3(self.agent.get_world_translation())

    def facing(self) -> Gf.Vec3d:
        f = v3(self.agent.get_facing_direction())
        f[2] = 0.0
        return f.GetNormalized()

    def run_task(self, task_id, what: str, max_s: float = None):
        if task_id == bh.BEHAVIOR_TASK_ID_INVALID:
            raise ExamError(f"{what}: the behavior system rejected the task")
        limit = int((max_s or TASK_TIMEOUT_S) * FPS)
        for _ in range(limit):
            tick()
            status = self.agent.get_task_status(task_id)
            if status != bh.BehaviorTaskStatus.RUNNING:
                if status != bh.BehaviorTaskStatus.SUCCEEDED:
                    error = TASK_ERRORS.get(task_id)
                    raise ExamError(f"{what}: task ended with {status}"
                                    f"{f' (error {error})' if error not in (None, 0) else ''} at {self._where()}")
                return
        self.agent.cancel_task(task_id)
        raise ExamError(f"{what}: not finished after {limit / FPS:.0f} s (patient stuck at {self._where()})")

    def _where(self) -> str:
        p = self.position()
        return f"({p[0]:.2f}, {p[1]:.2f})"

    def body_to_world(self, v, point: bool):
        """Body frame (+X left, -Y front, +Z up) -> stage."""
        front = self.facing()
        left = Gf.Vec3d(-front[1], front[0], 0.0)
        out = left * v[0] + front * (-v[1]) + UP * v[2]
        return out + self.position() if point else out

    # ---------------------------------------------------------------- ops
    def spawn(self, step):
        """The patient prim was placed at the spawn point before Play; teleport only if the agent is elsewhere."""
        target = step["position"]
        if math.hypot(self.position()[0] - target[0], self.position()[1] - target[1]) > 0.3:
            task = self.agent.teleport(target=f3(target), facing=f3(step["facing"]))
            if task == bh.BEHAVIOR_TASK_ID_INVALID:
                raise ExamError("teleport to the start position was rejected")
        tick(int(0.5 * FPS))
        dist = math.hypot(self.position()[0] - target[0], self.position()[1] - target[1])
        if dist > 0.3:
            raise ExamError(f"patient is {dist:.2f} m from the start point outside the entrance at {self._where()} "
                            "(start point off the NavMesh?)")

    def start_idle(self, facing=None):
        """idle() has no duration: it runs until the next locomotion task replaces it."""
        task = self.agent.idle(facing=f3(facing)) if facing else self.agent.idle()
        if task == bh.BEHAVIOR_TASK_ID_INVALID:
            raise ExamError("idle was rejected by the behavior system")
        return task

    def idle(self, step):
        if not step.get("keep_arms"):          # holding a pose: no new task, the pose action keeps running
            self.start_idle(step.get("facing"))
        tick(max(1, int(round(step["duration"] * FPS))))

    def walk(self, step):
        """NavMesh path finding to each waypoint in turn (around door leaves and furniture); brake only at the end."""
        target = step["waypoints"][-1]
        last = len(step["waypoints"]) - 1
        for k, point in enumerate(step["waypoints"]):
            self.run_task(self.agent.move_to(target=f3(point), auto_brake=(k == last)),
                          f"walk to {step['target']} (point {k + 1}/{last + 1} at {point[0]:.2f}, {point[1]:.2f})")
        dist = math.hypot(self.position()[0] - target[0], self.position()[1] - target[1])
        if dist > float(SEQ.get("arrive_tolerance_m", 0.25)):
            raise ExamError(f"walk to {step['target']}: ended {dist:.2f} m from the target at {self._where()}")

    def detector(self, step, mover):
        n = max(1, int(round(step["duration"] * FPS)))
        for k in range(1, n + 1):
            mover.step(k / n)
            tick()

    def facing_error_deg(self, facing) -> float:
        want = Gf.Vec3d(*facing).GetNormalized()
        return math.degrees(math.acos(max(-1.0, min(1.0, Gf.Dot(self.facing(), want)))))

    def turn(self, step):
        """Idle with a facing direction: the agent turns in place; wait until it faces it (at least `duration`)."""
        self.start_idle(step["facing"])
        frames, min_frames, limit = 0, int(step["duration"] * FPS), int((step["duration"] + 10.0) * FPS)
        while frames < min_frames or self.facing_error_deg(step["facing"]) > 8.0:
            tick()
            frames += 1
            if frames > limit:
                raise ExamError(f"turn: still {self.facing_error_deg(step['facing']):.0f} deg off after "
                                f"{limit / FPS:.0f} s at {self._where()}")
        tick(int(float(step.get("settle", 0.0)) * FPS))

    def arms(self, step):
        """Arm poses are custom actions (pose clips, see sdg_xray/pose_clips.py). "arms up" plays the clip for the
        whole time in the pose (blend in + hold through the FOV light); "down" waits for its blend-out to finish."""
        if step["pose"] == "down":
            frames, limit = 0, int((step["duration"] + 5.0) * FPS)
            while self.action_task is not None and self.agent.is_task_running(self.action_task):
                tick()
                frames += 1
                if frames > limit:
                    self.agent.cancel_task(self.action_task)
                    raise ExamError(f"arms down: pose action still running after {limit / FPS:.0f} s")
            self.action_task = None
            tick(max(0, int(round(step["duration"] * FPS)) - frames))
            return
        clip = POSE_CLIPS.get(step["pose"])
        if clip is None:
            raise ExamError(f"no pose clip for arm pose {step['pose']!r}")
        # custom_action's duration is the time in the pose AFTER the clip's blend-in (ActionStart)
        hold = float(step.get("hold_s", 0.0))
        task = self.agent.custom_action(action=clip["action"], duration=hold)
        if task == bh.BEHAVIOR_TASK_ID_INVALID:
            raise ExamError(f"{step['pose']}: custom action {clip['action']} was rejected "
                            f"(known actions: {list(self.agent.get_custom_action_names())})")
        self.action_task = task
        tick(max(1, int(round(step["duration"] * FPS))))
        status = self.agent.get_task_status(task)
        if status not in (bh.BehaviorTaskStatus.RUNNING, bh.BehaviorTaskStatus.SUCCEEDED):
            raise ExamError(f"{step['pose']}: custom action ended with {status} ({TASK_ERRORS.get(task)})")
        self.check_pose(step["pose"])

    def joint_world(self, tag):
        index = self.agent.get_joint_index(tag)
        pos, rot = carb.Float3(0, 0, 0), carb.Float4(0, 0, 0, 1)
        if index < 0 or not self.agent.get_joint_world_transform(index, pos, rot):
            return None
        return v3(pos)

    def to_body(self, v: Gf.Vec3d) -> Gf.Vec3d:
        """Stage vector -> body frame (+X left, -Y front, +Z up)."""
        front = self.facing()
        left = Gf.Vec3d(-front[1], front[0], 0.0)
        return Gf.Vec3d(Gf.Dot(v, left), -Gf.Dot(v, front), v[2])

    def check_pose(self, pose, when=""):
        """Compare each wrist with the clip's wrist offset from its anchor (library cm -> body m, scaled to this
        patient's head height); more than 12 cm off is a warning (e.g. a body much smaller/larger than the library rig)."""
        clip = POSE_CLIPS.get(pose)
        if not clip:
            return {}
        anchor_tag = LIB_TO_TAG.get(clip["anchor"], clip["anchor"])
        anchor = self.joint_world(anchor_tag)
        head = self.joint_world("Head")
        scale = (head[2] - self.position()[2]) / LIB_HEAD_M if head is not None else 1.0
        misses = {}
        for side, tag in (("left", "LeftHand"), ("right", "RightHand")):
            hand = self.joint_world(tag)
            want = clip["wrist_offsets"][side]                       # library frame cm: +X left, +Y up, +Z front
            if hand is None or anchor is None:
                continue
            want_body = Gf.Vec3d(want[0], -want[2], want[1]) * (0.01 * scale)
            got_body = self.to_body(hand - anchor)
            misses[side] = (got_body - want_body).GetLength()
            if DEBUG_HANDS:
                say(f"  debug {pose}{when} {side}: wrist - {anchor_tag} = {tuple(round(v, 3) for v in got_body)} m, "
                    f"clip {tuple(round(v, 3) for v in want_body)} m")
        if any(m > 0.12 for m in misses.values()):
            say(f"  warning: {pose}{when}: wrists {', '.join(f'{k} {v:.2f} m' for k, v in misses.items())} from the pose")
        return misses

    def release_arms(self):
        if self.action_task is not None and self.agent.is_task_running(self.action_task):
            self.agent.cancel_task(self.action_task)
        self.action_task = None


# ----------------------------------------------------------------------------------------------------------------- baked
def add_baked_patient(stage, human: dict, spawn: dict) -> Sdf.Path:
    """An Unreal-baked human (mh-humans clip library, sdg_xray/baked_motion.py): its own <id>.usd as a payload under a
    holder whose translate / rotateZ the exam drives, with the skinning switched off on this stage (Skeleton
    inactive, SkelRoot typed Xform, rest normals blocked) and the body faces under the clothes removed exactly as in
    the bake (motion file hide_keep). BakedPatient writes the points (and the hair transform) every frame."""
    baked = human["baked"]
    holder = stage.DefinePrim(f"/World/Patients/{human['id']}", "Xform")
    holder.GetPayloads().AddPayload(human["usd"])
    xf = UsdGeom.Xformable(holder)
    xf.AddTranslateOp().Set(Gf.Vec3d(*spawn["position"]) if spawn.get("op") == "spawn" else Gf.Vec3d(0, 0, 0))
    yaw = math.degrees(math.atan2(spawn["facing"][1], spawn["facing"][0])) if spawn.get("op") == "spawn" else 0.0
    xf.AddRotateZOp().Set(yaw + 90.0)                              # human front (-Y) onto `facing`
    wait_loaded(lambda: any(p.IsA(UsdGeom.Mesh) for p in Usd.PrimRange(holder)), f"human {human['id']}", 120)
    for prim in list(Usd.PrimRange(holder)):
        if prim.IsA(UsdSkel.Skeleton):
            prim.SetActive(False)
    for prim in list(Usd.PrimRange(holder)):
        if prim.IsA(UsdSkel.Root):
            prim.SetTypeName("Xform")                              # no UsdSkel skinning on top of the written points
        # unbind completely (a binding to the inactive skeleton crashes the RTX skinning: "Skel data ... is empty")
        if prim.HasAPI(UsdSkel.BindingAPI):
            prim.RemoveAPI(UsdSkel.BindingAPI)
        for rel in prim.GetRelationships():
            if rel.GetName().startswith("skel:"):
                rel.SetTargets([])
        for attr in prim.GetAttributes():
            if attr.GetName().startswith(("primvars:skel:", "skel:")):
                attr.Block()
        if prim.IsA(UsdGeom.Mesh):
            m = UsdGeom.Mesh(prim)
            if m.GetNormalsAttr().HasAuthoredValue():
                m.GetNormalsAttr().Block()                       # rest normals would shade the moving surface wrongly
            pv = UsdGeom.PrimvarsAPI(prim)
            if pv.HasPrimvar("normals"):
                pv.GetPrimvar("normals").GetAttr().Block()
        if prim.GetName().startswith(("bone_", "teeth_")) and prim.IsA(UsdGeom.Imageable):
            UsdGeom.Imageable(prim).MakeInvisible()
    data = np.load(baked["motion"])
    body = stage.GetPrimAtPath(f"{holder.GetPath()}{str(data['hide_mesh'])}")
    if not body:
        raise ExamError(f"baked human {human['id']}: body mesh {data['hide_mesh']} not found")
    removed = clothing.remove_faces(body, np.asarray(data["hide_keep"], bool))
    omni.kit.commands.execute("ApplyNavMeshAPICommand", prim_path=holder.GetPath(), api=NAV_MESH_EXCLUDE_API)
    APP.update()
    say(f"  stage: patient {human['id']} ({human.get('height_cm')} cm) is Unreal-baked "
        f"({', '.join(baked['clips'])}); {removed} body faces under clothing removed")
    return holder.GetPath()


def add_room_colliders(stage) -> int:
    """Collision shape (convex hull) for every solid room mesh that has none (camera mounts, gowns, trims, ...). Floor
    markings stay without: they are paint. -> meshes added."""
    cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
    added = 0
    for prim in Usd.PrimRange(stage.GetPrimAtPath("/World/Room")):
        if not prim.IsA(UsdGeom.Mesh) or prim.HasAPI(UsdPhysics.CollisionAPI) or "/Markers/" in str(prim.GetPath()):
            continue
        if cache.ComputeWorldBound(prim).ComputeAlignedRange().GetMax()[2] < 0.01:
            continue
        UsdPhysics.CollisionAPI.Apply(prim)
        UsdPhysics.MeshCollisionAPI.Apply(prim).CreateApproximationAttr("convexHull")
        added += 1
    return added


def room_collision(stage):
    """The room's colliders as convex pieces in world space (sdg_xray/collision.py); floors are left out (the feet stand on
    them)."""
    from sdg_xray.collision import Convex, Room
    xf = UsdGeom.XformCache()
    pieces = []
    for prim in Usd.PrimRange(stage.GetPrimAtPath("/World/Room")):
        if not prim.IsA(UsdGeom.Mesh) or not prim.HasAPI(UsdPhysics.CollisionAPI):
            continue
        pts = np.asarray(UsdGeom.Mesh(prim).GetPointsAttr().Get(), float)
        m = np.array(xf.GetLocalToWorldTransform(prim))
        pts = pts @ m[:3, :3] + m[3, :3]
        if pts[:, 2].max() < 0.025:
            continue
        pieces.append(Convex(str(prim.GetPath())[len("/World/Room/"):], pts))
    return Room(pieces)


def walk_groups(steps) -> list:
    """The steps as lists: walks that follow each other without a stop are one group, every other step its own."""
    groups = []
    for step in steps:
        if step["op"] == "walk" and groups and groups[-1][0]["op"] == "walk":
            groups[-1].append(step)
        else:
            groups.append([step])
    return groups


class BakedPatient:
    """The exam steps of Patient, played from an Unreal-baked clip library: the body is moved as a whole (holder
    translate + yaw along the NavMesh path, turns in place), the clip and time in it are chosen per frame and the
    meshes are written before each rendered frame; switches between clips crossfade. Walks are planned in whole steps
    (baked_motion.WalkPlan); blinking, gaze and gestures come from baked_motion.Behavior."""

    def __init__(self, stage, holder: Sdf.Path, human: dict, seed: str = ""):
        from sdg_xray.baked_motion import ClipLibrary, FaceLayer, walk_loop_speed
        self.stage, self.human = stage, human
        baked = human["baked"]
        self.lib = ClipLibrary(dict(np.load(baked["motion"])))
        self.holder = stage.GetPrimAtPath(holder)
        ops = UsdGeom.Xformable(self.holder).GetOrderedXformOps()
        self.op_t, self.op_r = ops[0], ops[1]
        self.meshes = []                                           # (points attr, rest array, visible index, slice)
        for path in self.lib.mesh_paths:
            prim = stage.GetPrimAtPath(f"{holder}{path}")
            if not prim:
                raise ExamError(f"baked human {human['id']}: mesh {path} not found")
            attr = UsdGeom.Mesh(prim).GetPointsAttr()
            self.meshes.append((attr, np.asarray(attr.Get(), np.float32).copy(), self.lib.vis[path],
                                self.lib.vis_slices[path]))
        self.rigid = []
        for path in self.lib.rigid_paths:
            prim = stage.GetPrimAtPath(f"{holder}{path}")
            if not prim:
                raise ExamError(f"baked human {human['id']}: rigid part {path} not found")
            xf = UsdGeom.Xformable(prim)
            xf.ClearXformOpOrder()
            self.rigid.append(xf.AddTransformOp())
        self.pos = Gf.Vec3d(*self.op_t.Get())
        self.yaw = float(self.op_r.Get()) - 90.0                   # facing yaw (deg)
        self.clip, self.t = "idle", 0.0
        self.prev, self.since = None, 1e9                          # (clip, t) faded out, time since the switch
        self.fade_s = float(ISAAC.get("baked_crossfade_s", 0.3))
        self.mix = None                                            # (clip, weight) blended in at the same time
        self.walk_speed = float(SEQ.get("walk_speed_mps") or 0.9)
        self.steps_walk = "walk_start_long" in self.lib.clips      # else: one walk cycle, moved along the path
        self.clip_walk_speed = None if self.steps_walk else walk_loop_speed(self.lib)
        self.gestures = {n: self.lib.length_s(n) for n, c in self.lib.clips.items() if c.get("gesture")}
        self.seed = seed or human["id"]
        self.face = FaceLayer(self.lib.data, self.lib) if "face_names" in self.lib.data else None
        self.rehearsal, self.steps, self.on_apply = None, [], None
        self.room, self.clearance, self.routes, self.turned = None, None, {}, None
        self._load_skin(stage, holder)
        self.reset()
        self.head_index = self.lib.joint_names("mh").index("head")
        self.joints_now = {}
        self.apply()
        say(f"  baked patient ready: {len(self.meshes)} meshes, {len(self.rigid)} rigid parts, "
            f"{self.lib.basis.shape[0]} motion components, walk {self.walk_speed:.2f} m/s "
            + ("in planned steps" if self.steps_walk else f"(one cycle, {self.clip_walk_speed:.2f} m/s)")
            + f", face shapes {len(self.face.names) if self.face else 0}, gestures {len(self.gestures)}")

    # ------------------------------------------------------------- state
    def reset(self):
        from sdg_xray.baked_motion import Behavior
        self.clip, self.t, self.mix = "idle", 0.0, None
        self.prev, self.since = None, 1e9
        self.behavior = Behavior(ISAAC.get("behavior") or {}, self.seed)
        self.look, self.lead = {"blink": 0.0, "left": 0.0, "up": 0.0}, 0.0
        self.arrived = not any(s["op"] == "detector" for s in self.steps)     # detector at the patient's height
        self.count = 0                                             # frames played (index into the rehearsal)

    def _load_skin(self, stage, holder):
        """Skin weights of the arms (from the human's own file: the bindings on this stage are removed) and each mesh's
        place in the human, for moving the arms away from objects."""
        from sdg_xray.collision import ArmSkin
        src = Usd.Stage.Open(self.human["usd"])
        root = str(src.GetDefaultPrim().GetPath())
        skel = next(p for p in src.Traverse() if p.IsA(UsdSkel.Skeleton))
        names = [str(j) for j in UsdSkel.Skeleton(skel).GetJointsAttr().Get()]
        inv = np.linalg.inv(np.array(UsdGeom.Xformable(stage.GetPrimAtPath(holder)).ComputeLocalToWorldTransform(0)))
        idx, wts, self.place = [], [], []
        for path in self.lib.mesh_paths:
            prim, vis = src.GetPrimAtPath(root + path), self.lib.vis[path]
            api = UsdSkel.BindingAPI(prim)
            own = api.GetJointsAttr().Get()
            remap = np.array([names.index(str(j)) for j in own]) if own else None
            size = api.GetJointIndicesPrimvar().GetElementSize()
            i = np.asarray(api.GetJointIndicesPrimvar().Get()).reshape(-1, size)
            w = np.asarray(api.GetJointWeightsPrimvar().Get(), float).reshape(-1, size)
            i, w = (np.repeat(a, 1 + vis.max(), 0) if len(a) == 1 else a for a in (i, w))
            i = remap[i] if remap is not None else i
            pad = 8 - size
            idx.append(np.pad(i[vis], ((0, 0), (0, pad))))
            wts.append(np.pad(w[vis], ((0, 0), (0, pad))))
            world = np.array(UsdGeom.Xformable(stage.GetPrimAtPath(f"{holder}{path}")).ComputeLocalToWorldTransform(0))
            self.place.append(world @ inv)                         # mesh-local -> human (row vectors)
        self.skin = ArmSkin(names, np.concatenate(idx), np.concatenate(wts))

    def to_human(self, flat, back=False):
        """Visible points [V, 3] from mesh-local to human space (or back)."""
        out = np.empty((flat.size // 3, 3))
        for path, m in zip(self.lib.mesh_paths, self.place):
            sl = self.lib.vis_slices[path]
            k = slice(sl.start // 3, sl.stop // 3)
            m = np.linalg.inv(m) if back else m
            out[k] = flat.reshape(-1, 3)[k] @ m[:3, :3] + m[3, :3]
        return out

    def prepare(self, steps, detector=None):
        """Keep the patient out of the room's objects (sdg_xray/collision.py): routes with room for the whole body, then the
        rehearsed visit with the arms turned away from what they would touch. -> ContactMonitor (PhysX) or None."""
        cfg = ISAAC.get("collision") or {}
        if not cfg.get("enabled", True):
            return None
        from sdg_xray import collision
        self.room = self.room_parked = room_collision(self.stage)
        if detector is not None and detector.now is not None and detector.target != detector.park:
            detector.set(0.5 * (detector.park + detector.target))
            between = room_collision(self.stage).pieces           # parked, on its way and in position: until it has arrived
            detector.set(detector.target)
            self.room = room_collision(self.stage)
            detector.set(detector.park)
            self.room_parked = collision.Room(self.room_parked.pieces + [
                q for q in between + self.room.pieces if q.name.startswith(("Equipment/WallStand/Carriage", "Equipment/TubeStand/Carriage/Arm"))])
        if self.steps_walk:
            c = self.lib.clips["walk_loop_long"]
            gait = [self.to_human(self.lib.points(self.lib.coefficients(float(c["start"] + k)))) for k in range(0, c["frames"], 3)]
            self.clearance = collision.Clearance(self.room_parked, collision.body_envelope(np.array(gait)),
                                                 float(cfg.get("route_margin_m", 0.08)))
        frames = self.rehearse(steps)
        self.turned = self._solve_arms(frames, float(cfg.get("arm_margin_m", 0.015)))
        if cfg.get("debug_file"):                                 # the rehearsed visit, to measure contacts offline
            import pickle
            with open(cfg["debug_file"], "wb") as f:
                pickle.dump({"frames": frames, "turned": self.turned, "pieces": [(q.name, q.points) for q in self.room.pieces],
                             "steps": steps}, f)
        big = {s: np.degrees(np.abs(th).max()) for s, th in self.turned.items()}
        say(f"  collision: {len(self.room.pieces)} room parts; {len(frames)} frames rehearsed; arms moved away in "
            f"{int(np.any([np.abs(t).max(1) > 2e-3 for t in self.turned.values()], axis=0).sum())} frames "
            f"(up to {max(big.values()):.0f} deg)")
        return ContactMonitor(self.stage, self)

    def _tracks(self, frames):
        """MetaHuman joint matrices [F, J, 4, 4] and the placement (R [F, 3, 3], t [F, 3]) of rehearsed frames."""
        mh = np.array([sum(q * self.lib.joints("mh", c) for c, q in f["layers"]) for f in frames])
        a = np.radians([f["yaw"] + 90.0 for f in frames])
        R = np.zeros((len(frames), 3, 3))
        R[:, 0, 0] = R[:, 1, 1] = np.cos(a)
        R[:, 1, 0], R[:, 0, 1], R[:, 2, 2] = np.sin(a), -np.sin(a), 1.0
        return mh, (R, np.array([f["pos"] for f in frames], float))

    def _solve_arms(self, frames, margin):
        from sdg_xray.collision import solve_arm
        mh, place = self._tracks(frames)
        at = lambda n: mh[:, self.lib.joint_names("mh").index(n), :3, 3]     # noqa: E731
        coef = np.array([sum(q * self.lib.coefficients(c) for c, q in f["layers"]) for f in frames], np.float32)
        head = at("head")
        up = head - at("neck_01")
        up /= np.linalg.norm(up, axis=1, keepdims=True)
        body = [(at("pelvis"), at("spine_05"), 0.11), (head + 0.02 * up, head + 0.10 * up, 0.085)] + \
            [(at(f"thigh_{s}"), at(f"calf_{s}"), 0.07) for s in "lr"]
        rest = self.to_human(self.lib.mean)
        mesh_of = np.concatenate([np.full(len(self.lib.vis[p]), k) for k, p in enumerate(self.lib.mesh_paths)])
        out = {}
        for s in "lr":
            wu, wf = self.skin.weight[s, "upper"], self.skin.weight[s, "fore"]
            cand = np.flatnonzero(wu + wf > 0.6)
            pick = [int(cand[0])]                                  # evenly spread over the arm (farthest points)
            d = np.linalg.norm(rest[cand] - rest[pick[0]], axis=1)
            for _ in range(219):
                pick.append(int(cand[d.argmax()]))
                d = np.minimum(d, np.linalg.norm(rest[cand] - rest[pick[-1]], axis=1))
            pick = np.array(pick)
            basis = self.lib.basis.reshape(self.lib.basis.shape[0], -1, 3)[:, pick]
            x = self.lib.mean.reshape(-1, 3)[pick] + np.einsum("fk,kni->fni", coef, basis)
            m = np.array(self.place)[mesh_of[pick]]
            x = np.einsum("fni,nij->fnj", x, m[:, :3, :3]) + m[:, 3, :3]
            joints = np.stack([at(f"{j}_{s}") for j in ("upperarm", "lowerarm", "hand")], 1)
            cut = next((i for i, f in enumerate(frames) if f["arrived"]), len(frames))
            parts = []                                            # before and after the detector has arrived
            for room, sl in ((self.room_parked, slice(0, cut)), (self.room, slice(cut, None))):
                if len(frames[sl]):
                    parts.append(solve_arm(room, x[sl], wu[pick], wf[pick], joints[sl], [(a[sl], b[sl], r) for a, b, r in body],
                                           (place[0][sl], place[1][sl]), margin))
            out[s] = np.concatenate(parts)
        return out

    def _turn_arms(self, flat):
        """The arm corrections of the current frame on the decoded points and on the joint tracks."""
        from sdg_xray.collision import arm_part, arm_transforms, bend_axis
        k = min(self.count, len(self.turned["l"]) - 1)
        active = [s for s in "lr" if np.abs(self.turned[s][k]).max() > 1e-4]
        if not active:
            return flat
        names = self.lib.joint_names("mh")
        pts = self.to_human(flat)
        for s in active:
            sh, el, wr = (self.joints_now["mh"][names.index(f"{j}_{s}"), :3, 3].copy() for j in ("upperarm", "lowerarm", "hand"))
            upper, fore = arm_transforms(self.turned[s][k], sh, el, wr, bend_axis(sh, el, wr))
            self.skin.move(pts, s, upper, fore)
            for which in ("za", "mh"):
                for i, n in enumerate(self.lib.joint_names(which)):
                    part = arm_part(n)
                    if part and part[0] == s:
                        self.joints_now[which][i] = (upper if part[1] == "upper" else fore) @ self.joints_now[which][i]
        return self.to_human(pts, back=True).astype(np.float32).ravel()

    def layers(self):
        """[(time code, weight)] of the current pose (two clips while walking)."""
        if self.mix is None:
            return [(self.lib.frame_code(self.clip, self.t), 1.0)]
        other, w = self.mix
        return [(self.lib.frame_code(self.clip, self.t), 1.0 - w), (self.lib.frame_code(other, self.t), w)]

    def play(self, clip: str, t: float = 0.0, fade: bool = True):
        if clip != self.clip or self.mix:
            self.prev, self.since = (self.layers(), 0.0) if fade else (None, 1e9)
            self.clip, self.mix = clip, None
        self.t = t

    def blend_layers(self):
        """[(time code, weight)] incl. the clip that is fading out."""
        from sdg_xray.baked_motion import crossfade_weight
        w = crossfade_weight(self.since, self.fade_s) if self.prev else 1.0
        layers = [(code, w * q) for code, q in self.layers()]
        if self.prev and w < 1.0:                                 # crossfade = blend of the decoded quantities
            layers += [(code, (1 - w) * q) for code, q in self.prev]
        return layers

    def rehearse(self, steps) -> list:
        """The visit's frames without rendering them: [{layers, pos, yaw, clip}]. The behaviour is random but seeded, so
        the visit played afterwards has the same frames."""
        keep = (self.pos, self.yaw)
        self.steps = steps
        self.reset()
        self.rehearsal = []
        for group in walk_groups(steps):
            getattr(self, {"fov": "_no_frames"}.get(group[0]["op"], group[0]["op"]))(
                *((group[0], group[1:]) if group[0]["op"] == "walk" else (group[0],)))
        frames, self.rehearsal = self.rehearsal, None
        self.pos, self.yaw = keep
        self.reset()
        return frames

    def _no_frames(self, step):
        pass

    def apply(self):
        """Write the meshes, the rigid parts and the holder transform for the current state; update joint tracks."""
        layers = self.blend_layers()
        blend = lambda get: sum(q * get(code) for code, q in layers)     # noqa: E731
        coef = blend(self.lib.coefficients)
        rigid = blend(self.lib.rigid) if self.rigid else None
        self.joints_now = {which: blend(lambda code, k=which: self.lib.joints(k, code)) for which in ("za", "mh")}
        flat = self.lib.points(coef)
        if self.turned is not None:
            flat = self._turn_arms(flat)
        if self.face:
            self.face.add(flat, self.look, self.joints_now["mh"][self.head_index])
        with Sdf.ChangeBlock():
            for attr, rest, vis, sl in self.meshes:
                pts = rest.copy()
                pts[vis] = flat[sl].reshape(-1, 3)
                attr.Set(Vt.Vec3fArray.FromNumpy(pts))
            for k, op in enumerate(self.rigid):
                op.Set(Gf.Matrix4d(*[float(v) for v in rigid[k].ravel()]))
            self.op_t.Set(self.pos)
            self.op_r.Set(self.yaw + 90.0)
        if self.on_apply:
            self.on_apply()

    def frame(self, dt: float):
        """Advance the crossfade clock, the eyes and lids, write the state, render one frame."""
        self.since += dt
        if self.prev and self.since >= self.fade_s:
            self.prev = None
        self.look = self.behavior.step(dt, self.lead, still="phases_s" in self.lib.clips[self.clip])
        if self.rehearsal is not None:
            self.rehearsal.append({"layers": self.blend_layers(), "pos": [self.pos[0], self.pos[1], self.pos[2]],
                                   "yaw": self.yaw, "clip": self.clip, "arrived": self.arrived})
            return
        self.apply()
        self.count += 1
        tick()

    def root_matrix(self) -> np.ndarray:
        c, s = math.cos(math.radians(self.yaw + 90.0)), math.sin(math.radians(self.yaw + 90.0))
        m = np.eye(4)
        m[:2, :2] = [[c, -s], [s, c]]
        m[:3, 3] = [self.pos[0], self.pos[1], self.pos[2]]
        return m

    # ------------------------------------------------------------- the interface of Patient
    def position(self) -> Gf.Vec3d:
        return Gf.Vec3d(self.pos)

    def facing(self) -> Gf.Vec3d:
        return Gf.Vec3d(math.cos(math.radians(self.yaw)), math.sin(math.radians(self.yaw)), 0.0)

    def _where(self) -> str:
        return f"({self.pos[0]:.2f}, {self.pos[1]:.2f})"

    def spawn(self, step):
        self.pos = Gf.Vec3d(*step["position"])
        self.yaw = math.degrees(math.atan2(step["facing"][1], step["facing"][0]))
        self.play("idle", 0.0)
        for _ in range(int(0.5 * FPS)):
            self.t += 1.0 / FPS
            self.frame(1.0 / FPS)

    def stand(self, seconds: float, kinds=()):
        """Stand for `seconds`, with one gesture (of `kinds`) when it fits."""
        dt, n = 1.0 / FPS, int(round(seconds * FPS))
        if self.clip != "idle":
            self.play("idle", 0.0)
        name = self.behavior.gesture(self.gestures, n * dt - 0.1, kinds)
        if name:
            length = self.gestures[name]
            m = int(round(length * FPS))
            self.lead = {"glance_left": 1.0, "glance_right": -1.0}.get(name, 0.0)
            self.behavior.blink_now(0.5 if self.lead else 0.0)
            self.play(name, 0.0)
            for k in range(1, m + 1):
                self.t = min(k * dt, length)
                if k > 0.55 * m:                                  # the eyes come back first
                    self.lead = 0.0
                self.frame(dt)
            self.lead = 0.0
            self.play("idle", length)                             # the gesture ran on the stand's own keys
            n -= m
        for _ in range(max(0, n)):
            self.t += dt
            self.frame(dt)

    def idle(self, step):
        """Stand (with a gesture now and then) or, with keep_arms, stay in the current arm pose. An idle facing is
        turned to first, within the step's duration."""
        from sdg_xray.baked_motion import yaw_of
        dt, n = 1.0 / FPS, max(1, int(round(step["duration"] * FPS)))
        if step.get("keep_arms") and "phases_s" in self.lib.clips[self.clip]:
            h0, h1 = self.lib.phase(self.clip, "hold")             # keep within the pose's hold phase
            for _ in range(n):
                self.t = min(self.t + dt, h1 - 1e-3)
                self.frame(dt)
            return
        if step.get("facing"):
            delta = (yaw_of(step["facing"]) - self.yaw + 180.0) % 360.0 - 180.0
            if abs(delta) > 1.0:
                n -= self._turn_by(delta, n)
        g = (self.behavior.cfg.get("gestures") or {}).get("idle", ["glance_left", "glance_right"])
        self.stand(n * dt, tuple(g))

    def detector(self, step, mover=None):
        """Stand still while detector and tube move to the patient's height."""
        dt, n = 1.0 / FPS, max(1, int(round(step["duration"] * FPS)))
        if self.clip != "idle":
            self.play("idle", 0.0)
        for k in range(1, n + 1):
            if mover is not None and self.rehearsal is None:
                mover.step(k / n)
            self.t += dt
            self.frame(dt)
        self.arrived = True

    def _nav_points(self, legs):
        """NavMesh shortest path through the waypoints of the walk steps."""
        mesh = navmesh.get_navmesh()
        pts = [Gf.Vec3d(self.pos)]
        for leg in legs:
            for k, point in enumerate(leg["waypoints"]):
                pa, _ = mesh.query_closest_point(target=f3(pts[-1]))
                pb, _ = mesh.query_closest_point(target=f3(point))
                path = mesh.query_shortest_path(start_pos=pa, end_pos=pb) if pa is not None and pb is not None else None
                seq = path.get_points() if path is not None and hasattr(path, "get_points") else path
                if not seq:
                    raise ExamError(f"walk to {leg['target']}: no NavMesh path to point {k + 1} at {self._where()}")
                # the waypoint itself instead of its nearest NavMesh point (no side step at the end)
                pts += [v3(q) if not isinstance(q, Gf.Vec3d) else q for q in list(seq)[1:-1]] + [Gf.Vec3d(*point)]
        return pts

    def _route(self, legs):
        """Dense floor path of a walk: with room for the whole body (collision.plan_route), or, with collision off or no
        such way, the NavMesh path with rounded corners."""
        from sdg_xray.baked_motion import smooth_path
        from sdg_xray.collision import plan_route
        key = ("path", legs[0]["index"])
        if key in self.routes:
            return self.routes[key]
        path = None
        if self.clearance is not None:
            path = plan_route([(self.pos[0], self.pos[1])] + [w for leg in legs for w in leg["waypoints"]], self.clearance)
            if path is None:
                say(f"    walk to {legs[-1]['target']}: no way with room for the whole body, NavMesh path used")
        if path is None:
            pts, mesh = self._nav_points(legs), navmesh.get_navmesh()

            def walkable(x, y):
                if any(math.hypot(x - e[0], y - e[1]) < 0.3 for e in (pts[0], pts[-1])):
                    return True                                   # the ends may lie just off the NavMesh
                q, _ = mesh.query_closest_point(target=f3((x, y, 0.0)))
                return q is not None and math.hypot(q.x - x, q.y - y) < 0.03
            path = smooth_path([(p[0], p[1]) for p in pts], walkable)
        self.routes[key] = path
        return path

    def walk(self, step, then=(), passed=None):
        """Walk through the waypoints. then: walk steps that follow without a stop,
        walked as one; passed(k) is called when the target of step k (0 = `step`) is passed."""
        from sdg_xray.baked_motion import WalkPlan, yaw_of
        legs = [step, *then]
        marks = [leg["waypoints"][-1] for leg in legs]
        if self.steps_walk:
            path = self._route(legs)
            ahead = path[min(len(path) - 1, 10)] - path[0]
            delta = (yaw_of(ahead) - self.yaw + 180.0) % 360.0 - 180.0
            clip = self._turn_clip(delta)
            if clip:                                              # set off in another direction: step round first; the
                self._play_turn(clip, 0.0)                         # rest of the angle is walked
            key = ("plan", legs[0]["index"])
            if key not in self.routes:                            # planned in the rehearsal, played as planned
                self.routes[key] = WalkPlan(self.lib, path, self.yaw, self.walk_speed, 1.0 / FPS,
                                            float(ISAAC.get("baked_walk_turn_rate_dps", 110.0)))
                plan = self.routes[key]
                say(f"    walk to {legs[-1]['target']}: {plan.length:.2f} m, {plan.steps} steps of {plan.step_length:.2f} m "
                    f"({plan.residual * 100:.1f} cm corrected, {plan.off_path * 100:.0f} cm beside the path at most)")
            plan = self.routes[key]
            at = [float(plan.cum[np.linalg.norm(plan.path - np.array(m[:2]), axis=1).argmin()]) for m in marks[:-1]]
            self._play_walk(plan, at, passed)
        else:
            self._walk_cycle([(p[0], p[1]) for p in self._nav_points(legs)])
            for k in range(len(then)):
                if passed:
                    passed(k)
        target = marks[-1]
        dist = math.hypot(self.pos[0] - target[0], self.pos[1] - target[1])
        if dist > float(SEQ.get("arrive_tolerance_m", 0.25)):
            raise ExamError(f"walk to {legs[-1]['target']}: ended {dist:.2f} m from the target at {self._where()}")

    def _play_walk(self, plan, at, passed):
        first, z, k = True, self.pos[2], 0
        for f in plan.frames:
            if first:
                self.play(f["clip"], f["t"])                       # fades the breathing / arms; the feet are the same
                first = False
            self.clip, self.mix, self.t = f["clip"], (f["mix"], f["weight"]), f["t"]
            self.pos, self.yaw = Gf.Vec3d(f["x"], f["y"], z), f["yaw"]
            self.frame(1.0 / FPS)
            while k < len(at) and f["s"] >= at[k]:
                if passed:
                    passed(k)
                k += 1
        self.play("idle", 0.0, fade=False)                        # the stop ends on the stand's first key

    def _walk_cycle(self, pts):
        """Humans without step clips: the walk cycle along the path, played at the speed its feet really have."""
        from sdg_xray.baked_motion import PathFollower
        follower = PathFollower(pts, self.walk_speed, start_yaw=self.yaw)
        rate = self.walk_speed / self.clip_walk_speed
        self.play("walk_loop", 0.0)
        dt = 1.0 / FPS
        for _ in range(int((follower.length / max(self.walk_speed, 0.1) + 10.0) * FPS)):
            x, y, self.yaw = follower.step(dt)
            self.pos = Gf.Vec3d(x, y, self.pos[2])
            self.t += dt * rate
            self.frame(dt)
            if follower.done:
                break
        self.play("idle", 0.0)

    def _turn_clip(self, delta: float):
        """The baked stepping turn (mh-humans turn_<dir>_<deg>, measured turn_deg in USD) nearest to `delta` (deg)
        in the same direction, or None (no turn clips, or a turn below isaac.baked_turn_min_deg)."""
        if abs(delta) < float(ISAAC.get("baked_turn_min_deg", 20.0)):
            return None
        cands = [(name, float(c["turn_deg"])) for name, c in self.lib.clips.items()
                 if c.get("turn_deg") is not None and float(c["turn_deg"]) * delta > 0]
        return min(cands, key=lambda nc: abs(nc[1] - delta))[0] if cands else None

    def _play_turn(self, clip: str, rest: float) -> int:
        """Play a stepping turn from its start at its own speed; `rest` (deg) is added on the holder during the steps. At
        the clip's end its turn moves onto the holder and the idle continues at the same stand time: the clip ends on
        exactly that pose, so there is no crossfade. -> frames played."""
        dt, start = 1.0 / FPS, self.yaw
        turned = float(self.lib.clips[clip]["turn_deg"])
        length = self.lib.length_s(clip)
        self.behavior.blink_now(0.6 if abs(turned) >= 60 else 0.0)
        self.play(clip, 0.0)
        m = max(1, int(round(length * FPS)))
        for k in range(1, m + 1):
            x = k / m
            self.t = length * x
            self.yaw = start + rest * x * x * (3 - 2 * x)
            self.lead = math.copysign(min(1.0, abs(turned) / 90.0), turned) if x < 0.5 else 0.0
            self.frame(dt)
        self.lead = 0.0
        self.yaw = start + turned + rest
        self.play("idle", length, fade=False)
        return m

    def _turn_by(self, delta: float, n: int) -> int:
        """Turn by delta (deg): a stepping turn, or (small turns, no turn clips) the body on the idle, within n frames.
        -> frames used."""
        clip = self._turn_clip(delta)
        if clip:
            return self._play_turn(clip, delta - float(self.lib.clips[clip]["turn_deg"]))
        if self.clip != "idle":
            self.play("idle", 0.0)
        start, dt = self.yaw, 1.0 / FPS
        m = max(1, min(n, int(round(max(abs(delta) / 60.0, 0.3) * FPS))))
        for k in range(1, m + 1):
            x = k / m
            self.yaw = start + delta * x * x * (3 - 2 * x)
            self.t += dt
            self.frame(dt)
        return m

    def turn(self, step):
        """Turn in place to the facing, stand for the rest of the step's duration, then settle. Before a projection the
        patient may nod."""
        from sdg_xray.baked_motion import yaw_of
        delta = (yaw_of(step["facing"]) - self.yaw + 180.0) % 360.0 - 180.0
        n = max(1, int(round(step["duration"] * FPS)))
        used = self._turn_by(delta, n) if abs(delta) > 0.5 else 0
        rest = max(0, n - used) + int(float(step.get("settle", 0.0)) * FPS)
        self.stand(rest / FPS, ("nod",) if step.get("projection") else ())

    def arms(self, step):
        """Pose clip phases: "arms up" plays the up phase over the step's duration and stays at the start of the hold
        (idle steps with keep_arms run through the hold); "down" plays the down phase, then idle."""
        dt = 1.0 / FPS
        n = max(1, int(round(step["duration"] * FPS)))
        if step["pose"] == "down":
            clip = self.clip
            if "phases_s" not in self.lib.clips[clip]:
                for _ in range(n):
                    self.t += dt
                    self.frame(dt)
                return
            d0, d1 = self.lib.phase(clip, "down")
            for k in range(1, n + 1):
                self.t = d0 + (d1 - d0) * k / n
                self.frame(dt)
            self.play("idle", 0.0)
            return
        if step["pose"] not in self.lib.clips:
            raise ExamError(f"no baked clip for arm pose {step['pose']!r} (clips: {list(self.lib.clips)})")
        self.play(step["pose"], 0.0)
        u0, u1 = self.lib.phase(step["pose"], "up")
        for k in range(1, n + 1):
            self.t = u0 + (u1 - u0) * k / n
            self.frame(dt)

    def check_pose(self, pose, when=""):
        return {}                                                 # solved and checked when baking (mh-humans)

    def release_arms(self):
        pass


class ContactMonitor:
    """PhysX check of the played visit: the patient's limbs, torso and head as kinematic capsules that follow the joints;
    after every frame PhysX reports which room colliders they overlap. The capsules are invisible and a
    little thinner than the body. The hand is a straight capsule, so a contact of a frame or two there can be a near miss of
    the bent fingers."""

    PARTS = [("pelvis", "spine_05"), ("spine_05", "neck_01"), ("neck_01", "head")] + \
        [(a.format(s), b and b.format(s)) for s in "lr" for a, b in (
            ("upperarm_{}", "lowerarm_{}"), ("lowerarm_{}", "hand_{}"), ("hand_{}", None), ("thigh_{}", "calf_{}"),
            ("calf_{}", "foot_{}"), ("foot_{}", "ball_{}"))]
    RADIUS = {"pelvis": 0.11, "spine_05": 0.10, "neck_01": 0.05, "upperarm": 0.04, "lowerarm": 0.032, "hand": 0.025,
              "thigh": 0.065, "calf": 0.045, "foot": 0.03}

    def __init__(self, stage, patient):
        import omni.physx
        from pxr import PhysicsSchemaTools
        self.stage, self.p, self.tools = stage, patient, PhysicsSchemaTools
        self.query = omni.physx.get_physx_scene_query_interface()
        self.root = f"{patient.holder.GetPath().GetParentPath()}/{patient.human['id']}_Colliders"
        UsdGeom.Imageable(UsdGeom.Xform.Define(stage, self.root)).MakeInvisible()
        if not any(p.IsA(UsdPhysics.Scene) for p in stage.Traverse()):
            UsdPhysics.Scene.Define(stage, "/World/PhysicsScene")
        self.names = patient.lib.joint_names("mh")
        self.caps, self.hits, self.frames, self.failed = [], {}, 0, None
        for a, b in self.PARTS:
            cap = UsdGeom.Capsule.Define(stage, f"{self.root}/{a}")
            cap.CreateAxisAttr("Z")
            cap.CreateRadiusAttr(self.RADIUS[a if a in self.RADIUS else a[:-2]])
            length = self._ends(a, b)                              # bone lengths do not change
            cap.CreateHeightAttr(max(0.01, float(np.linalg.norm(length[1] - length[0]))))
            op = UsdGeom.Xformable(cap).AddTransformOp()
            UsdPhysics.CollisionAPI.Apply(cap.GetPrim())
            UsdPhysics.RigidBodyAPI.Apply(cap.GetPrim()).CreateKinematicEnabledAttr(True)
            self.caps.append((a, b, op, PhysicsSchemaTools.encodeSdfPath(cap.GetPath())))
        self.place()

    def _ends(self, a, b):
        j = self.p.joints_now["mh"]
        p = j[self.names.index(a), :3, 3]
        if b:
            return p, j[self.names.index(b), :3, 3]
        s = a[-1]                                                  # hand: on from the wrist along the forearm
        d = p - j[self.names.index(f"lowerarm_{s}"), :3, 3]
        d = d / np.linalg.norm(d)
        return p + 0.02 * d, p + 0.08 * d                        # the fingers bend away from this line

    def place(self):
        root = self.p.root_matrix()
        with Sdf.ChangeBlock():
            for a, b, op, _ in self.caps:
                p, q = (root[:3, :3] @ v + root[:3, 3] for v in self._ends(a, b))
                rot = Gf.Rotation(Gf.Vec3d(0, 0, 1), Gf.Vec3d(*[float(v) for v in q - p]))
                op.Set(Gf.Matrix4d(rot, Gf.Vec3d(*[float(v) for v in 0.5 * (p + q)])))

    def on_frame(self):
        if self.failed:
            return
        try:
            for a, _, _, (p0, p1) in self.caps:                   # poses of the last placement (PhysX has stepped)
                found = []

                def hit(h):
                    found.append(str(h.rigid_body or h.collision))
                    return True
                self.query.overlap_shape(p0, p1, hit, False)
                for path in found:
                    if path.startswith("/World/Room/") and "/Floor" not in path:
                        self.hits.setdefault((a, path[len("/World/Room/"):]), []).append(self.frames)
            self.frames += 1
            self.place()
        except Exception as exc:  # noqa: BLE001  (a check must not stop the exam)
            self.failed = f"{type(exc).__name__}: {exc}"

    def report(self):
        if self.failed:
            say(f"  collision check (PhysX) not available: {self.failed}")
            return
        say(f"  collision check (PhysX): {self.frames} frames, "
            + ("no contact" if not self.hits else f"{len({f for v in self.hits.values() for f in v})} frames with contact"))
        for (part, what), fr in sorted(self.hits.items(), key=lambda kv: kv[1][0]):
            say(f"    {part} - {what}: frames {fr[0]}-{fr[-1]} ({len(fr)})")

    def close(self):
        self.stage.RemovePrim(self.root)


class BakedPoseReader:
    """PoseReader for a baked patient: joint world matrices from the clip library's joint tracks (Z-Anatomy and
    MetaHuman joints, crossfaded like the meshes) times the holder transform."""

    def __init__(self, patient: "BakedPatient", joints_needed):
        self.p = patient
        self.index = {}
        for which in ("za", "mh"):
            for i, n in enumerate(patient.lib.joint_names(which)):
                self.index.setdefault(n, (which, i))
        missing = [j for j in joints_needed if j not in self.index]
        if missing:
            raise ExamError(f"annotations: joints {', '.join(missing)} not in the baked joint tracks")
        self.needed = list(joints_needed)

    def read(self) -> dict:
        root = self.p.root_matrix()
        out = {}
        for j in self.needed:
            which, i = self.index[j]
            m = root @ self.p.joints_now[which][i]                  # column-vector world
            out[j] = Gf.Matrix4d(*[float(v) for v in m.T.ravel()])  # Gf row-vector
        return out


# ----------------------------------------------------------------------------------------------------------------- visits
def update_sd_info(visit: dict, status: str, error: str = None, extra: dict = None) -> None:
    path = Path(visit["sd_dir"]) / "sd_info.json"
    info = json.loads(path.read_text())
    entry = info["visits"].setdefault(f"{visit['exam']}/{visit['room']['id']}", {})
    entry.update({"status": status, "timeline": visit["timeline"], "finished": sdmod.now_iso(), **(extra or {})})
    if error:
        entry["error"] = error
    sdmod.write_json(path, info)


class PoseReader:
    """World matrices of the patient's joints as animated right now (all joints, not only the retarget tags).

    The agent API (get_joint_index / get_joint_world_transform) knows the retarget tags only, so untagged joints
    (vertebrae, scapula) are read like NVIDIA's own behavior tests do (omni.anim.behavior.core
    tests/ragdoll_helpers.py): through usdrt (Fabric), each joint's local transform from the SkelAnimation that drives
    the skeleton (rest transform for joints it does not drive), composed down the joint paths and premultiplied by the
    SkelRoot's Fabric world matrix."""

    def __init__(self, skelroot: Sdf.Path, joints_needed, agent):
        import usdrt
        from usdrt import hierarchy as rt_hierarchy
        self.usdrt, self.rt_hierarchy = usdrt, rt_hierarchy
        self.rt = usdrt.Usd.Stage.Attach(omni.usd.get_context().get_stage_id())
        self.root_path, self.agent = str(skelroot), agent
        root = self.rt.GetPrimAtPath(usdrt.Sdf.Path(self.root_path))
        queue, self.skel_prim = [root], None
        while queue and self.skel_prim is None:
            prim = queue.pop(0)
            if prim.GetTypeName() == "Skeleton":
                self.skel_prim = prim
            queue.extend(prim.GetChildren())
        if self.skel_prim is None:
            raise ExamError(f"annotations: no Skeleton under {self.root_path} in Fabric")
        skel = usdrt.UsdSkel.Skeleton(self.skel_prim)
        self.joints = [str(j) for j in skel.GetJointsAttr().Get()]
        self.rest = list(skel.GetRestTransformsAttr().Get())
        by_leaf = {j.split("/")[-1]: i for i, j in enumerate(self.joints)}
        missing = [j for j in joints_needed if j not in by_leaf]
        if missing:
            raise ExamError(f"annotations: joints {', '.join(missing)} not in the patient skeleton")
        self.needed = {j: by_leaf[j] for j in joints_needed}
        by_path = {j: i for i, j in enumerate(self.joints)}
        self.parent = [by_path.get(j.rsplit("/", 1)[0], -1) if "/" in j else -1 for j in self.joints]
        self.checked = False

    @staticmethod
    def _m(value) -> Gf.Matrix4d:
        return value if isinstance(value, Gf.Matrix4d) else Gf.Matrix4d(*[float(value[r][c]) for r in range(4) for c in range(4)])

    def _anim(self):
        rel = self.usdrt.UsdSkel.BindingAPI(self.skel_prim).GetAnimationSourceRel()
        targets = rel.GetTargets() if rel else []
        if not targets:
            return {}, None, None
        anim = self.usdrt.UsdSkel.Animation(self.rt.GetPrimAtPath(targets[0]))
        by_path = {j: i for i, j in enumerate(self.joints)}
        index = {by_path[str(j)]: a for a, j in enumerate(anim.GetJointsAttr().Get() or []) if str(j) in by_path}
        return index, anim.GetTranslationsAttr().Get(), anim.GetRotationsAttr().Get()

    def read(self) -> dict:
        """{joint leaf name: world Gf.Matrix4d} of the needed joints (stage units, row vectors)."""
        index, tr, rot = self._anim()
        local_cache, world_cache = {}, {}

        def local(i):
            if i not in local_cache:
                a = index.get(i, -1)
                if a >= 0 and tr is not None:
                    q, t = rot[a], tr[a]
                    im = q.GetImaginary()
                    m = Gf.Matrix4d(1.0)
                    m.SetRotateOnly(Gf.Quatd(float(q.GetReal()), Gf.Vec3d(float(im[0]), float(im[1]), float(im[2]))))
                    m.SetTranslateOnly(Gf.Vec3d(float(t[0]), float(t[1]), float(t[2])))
                    local_cache[i] = m
                else:
                    local_cache[i] = self._m(self.rest[i])
            return local_cache[i]

        def skel_space(i):
            if i not in world_cache:
                world_cache[i] = local(i) * skel_space(self.parent[i]) if self.parent[i] >= 0 else local(i)
            return world_cache[i]

        self.rt_hierarchy.IFabricHierarchy().get_fabric_hierarchy(
            self.rt.GetFabricId(), self.rt.GetStageIdAsStageId()).update_world_xforms()
        root_world = self._m(self.usdrt.Rt.Xformable(self.rt.GetPrimAtPath(self.usdrt.Sdf.Path(self.root_path)))
                             .GetFabricHierarchyWorldMatrixAttr().Get())
        out = {leaf: skel_space(i) * root_world for leaf, i in self.needed.items()}
        if not self.checked:
            self.checked = True
            self._cross_check(out, bool(index))
        return out

    def _cross_check(self, world: dict, animated: bool) -> None:
        """First frame: compare with the agent's own joint positions (retarget tags) - a wrong read shows here."""
        if not animated:
            say("  warning: annotations: no SkelAnimation bound to the patient skeleton in Fabric; heights use the "
                "rest pose")
        pairs = [(j, t) for j, t in (("femur_L", "LeftLeg"), ("skull", "Head")) if j in world]
        for joint, tag in pairs:
            i = self.agent.get_joint_index(tag)
            pos, rot = carb.Float3(0, 0, 0), carb.Float4(0, 0, 0, 1)
            if i < 0 or not self.agent.get_joint_world_transform(i, pos, rot):
                continue
            d = (world[joint].ExtractTranslation() - v3(pos)).GetLength()
            say(f"  annotations: {joint} vs agent {tag}: {d * 100:.1f} cm" + (" (warning: > 2 cm)" if d > 0.02 else ""))


STEP_STATE = {"step": 0, "op": "", "projection": "", "fov": 0}     # current step, for frames.csv


class DataCapture:
    """Dataset frames of one visit: <capture dir>/<CAMERA>/RGB/<frame>.png, .../Depth/<frame>.npy|png (metric) and
    .../Depth_Preview/<frame>.png (8-bit, for viewing),
    plus <capture dir>/frames.csv (frame, simulated time, step, op, projection, FOV light on),
    <capture dir>/annotations/<frame>.json (vertebra, hip, shoulder, eye and ear heights, cm; COCO keypoints) and, with
    annotations.overlay, the same points drawn into a copy of each RGB frame: <CAMERA>/Annotated/<frame>.png (output:
    separate, RGB stays clean) or into the RGB frame itself (output: rgb). With annotations.coco: <CAMERA>/coco_keypoints.json
    (COCO person_keypoints) and <CAMERA>/COCO/<frame>.png (the clean frame with the keypoint skeleton)."""

    def __init__(self, stage, visit: dict, cfg: dict, t0: float, skelroot: Sdf.Path = None, agent=None,
                 reader_factory=None):
        import csv
        from concurrent.futures import ThreadPoolExecutor

        import omni.replicator.core as rep
        self.cfg, self.t0 = cfg, t0
        self.every_n = max(1, round(FPS / float(cfg.get("fps", FPS))))      # capture.fps -> every n-th simulated frame
        self.out = Path(visit["capture"]["dir"])
        self.streams, self.frame, self.saved, self.active = [], 0, 0, cfg.get("start", "spawn") == "spawn"
        rgb_on, depth_on = (cfg.get("streams") or {}).get("rgb", True), (cfg.get("streams") or {}).get("depth", True)
        self.depth_preview = depth_on and cfg.get("depth_preview", True)
        self.preview_range = [float(v) for v in cfg.get("depth_preview_range_m", [0.3, 8.0])]
        ann = JOB.get("annotations") or {}
        self.annotate_n = max(1, round(FPS / self.every_n / float(ann["fps"]))) if ann.get("fps") else 1    # every n-th image
        self.points = visit["human"].get("annotation_points") or []
        self.ndigits = int(ann.get("ndigits", 1))
        self.style = ann.get("overlay") or {}
        self.json_on = bool(self.points) and bool(ann.get("enabled", True))
        self.overlay_on = bool(self.points) and bool(self.style.get("enabled", True)) and rgb_on
        self.overlay_separate = self.style.get("output", "separate") == "separate"
        coco_cfg = ann.get("coco") or {}
        self.coco_points = visit["human"].get("coco_points") or []
        self.coco_on = bool(self.coco_points) and rgb_on
        self.coco_image = self.coco_on and bool(coco_cfg.get("image", True))
        self.coco_category = coco_cfg.get("category", "person")
        self.coco_tol = coco_cfg.get("depth_tolerance_m") or {}
        self.coco_files, self.bbox_annots, self.depth_views = {}, {}, {}
        needed = annotations.joints_needed(self.points + self.coco_points)
        self.pose = (reader_factory(needed) if reader_factory else PoseReader(skelroot, needed, agent)) \
            if (self.json_on or self.overlay_on or self.coco_on) else None
        if self.coco_on and coco_cfg.get("bbox", "replicator") == "replicator":
            from pxr import UsdSemantics          # tight person box: the patient carries the class label
            holder = stage.GetPrimAtPath(f"/World/Patients/{visit['human']['id']}")
            UsdSemantics.LabelsAPI.Apply(holder, "class").CreateLabelsAttr().Set([self.coco_category])
        self.cam_views = {}                       # camera name -> (USD camera prim of its RGB stream, resolution)
        products = {}

        def product(path):
            prim = stage.GetPrimAtPath(path)
            if not prim or not prim.IsA(UsdGeom.Camera):
                raise ExamError(f"capture camera {path} not found in the room")
            res = cfg.get("resolution", "native")
            if res == "native":
                attr = prim.GetAttribute("sdg:resolution")
                res = tuple(int(v) for v in attr.Get()) if attr and attr.Get() is not None else (1280, 720)
            if path not in products:
                products[path] = (rep.create.render_product(path, tuple(res)), tuple(res))
            return products[path][0]

        for cam in visit["capture"]["cameras"]:
            base = "/World/Room/Cameras"
            if cam.get("rig"):
                rgb_path, depth_path = f"{base}/{cam['rig']}/{cam['rig']}_RGB", f"{base}/{cam['rig']}/{cam['rig']}_Depth"
            else:
                rgb_path = depth_path = f"{base}/{cam['camera']}"
            for kind, on, path, annot_name in (("RGB", rgb_on, rgb_path, "rgb"),
                                               ("Depth", depth_on, depth_path, "distance_to_image_plane")):
                if not on:
                    continue
                annot = rep.AnnotatorRegistry.get_annotator(annot_name)
                annot.attach([product(path)])
                if kind == "RGB" and (self.overlay_on or self.coco_on):   # view / projection from USD: the
                    self.cam_views[cam["name"]] = stage.GetPrimAtPath(path)     # camera_params annotator crashes
                if kind == "Depth" and self.coco_on:                             # Isaac 6.2 (RTX, GUI)
                    self.depth_views[cam["name"]] = stage.GetPrimAtPath(path)
                if kind == "RGB" and self.coco_on:
                    self.coco_files[cam["name"]] = coco.CocoFile(self.coco_category)
                    if self.coco_image:
                        (self.out / cam["name"] / "COCO").mkdir(parents=True, exist_ok=True)
                    if "replicator" == coco_cfg.get("bbox", "replicator"):
                        try:
                            box = rep.AnnotatorRegistry.get_annotator("bounding_box_2d_tight",
                                                                      init_params={"semanticTypes": ["class"]})
                            box.attach([product(path)])
                            self.bbox_annots[cam["name"]] = box
                        except Exception as exc:  # noqa: BLE001 - fall back to the keypoint box
                            say(f"  warning: capture: no bounding_box_2d_tight for {cam['name']} ({exc}); COCO boxes "
                                "from the keypoints")
                (self.out / cam["name"] / kind).mkdir(parents=True, exist_ok=True)
                if kind == "RGB" and self.overlay_on and self.overlay_separate:
                    (self.out / cam["name"] / "Annotated").mkdir(parents=True, exist_ok=True)
                if kind == "Depth" and self.depth_preview:
                    (self.out / cam["name"] / "Depth_Preview").mkdir(parents=True, exist_ok=True)
                self.streams.append((cam["name"], kind, annot))
        for _ in range(60):                       # renderer warm-up: every stream must deliver before frame 1
            APP.update()
            if all(getattr(a.get_data(), "size", 0) for _, _, a in self.streams):
                break
        else:
            raise ExamError("capture: cameras deliver no images after 60 updates")
        self.pool = ThreadPoolExecutor(max_workers=int(cfg.get("write_threads", 6)))
        self.pending = []
        self.csv_file = open(self.out / "frames.csv", "w", newline="")
        self.csv = csv.writer(self.csv_file)
        self.csv.writerow(["frame", "time_s", "step", "op", "projection", "fov_light"])
        if self.json_on:
            (self.out / "annotations").mkdir(parents=True, exist_ok=True)
        say(f"  capture: {len(self.streams)} streams ({', '.join(f'{n}/{k}' for n, k, _ in self.streams)}) -> {self.out}")
        say(f"  capture: annotations/<frame>.json {'on' if self.json_on else 'off'}; annotation overlay: "
            + (("<CAMERA>/Annotated/ (RGB clean)" if self.overlay_separate else "drawn into RGB") if self.overlay_on
               else "off") + ("" if self.points else " (no annotation points for this human)"))
        if self.coco_on:
            say(f"  capture: COCO keypoints on ({len(self.coco_points)}), boxes "
                f"{'replicator' if self.bbox_annots else 'from keypoints'}, COCO images "
                f"{'on' if self.coco_image else 'off'}")

    def _write_json(self, path, data):
        path.write_text(json.dumps(data, indent=1))

    def _write(self, path, kind, data, overlay=None, coco_kps=None):
        from PIL import Image
        if kind == "RGB":
            img = Image.fromarray(np.asarray(data)[:, :, :3])
            if coco_kps:                          # (keypoints, bbox): drawn into a clean copy, never the overlay
                coco.draw(img.copy(), *coco_kps).save(path.parent.parent / "COCO" / f"{path.name}.png")
            ext = ".jpg" if self.cfg.get("rgb_format", "png") == "jpg" else ".png"
            save = (lambda im, p: im.save(p, quality=int(self.cfg.get("jpg_quality", 95)))) if ext == ".jpg" \
                else (lambda im, p: im.save(p))
            if overlay:                           # (pixels, heights, frame number)
                target = img.copy() if self.overlay_separate else img
                annotations.draw_overlay(target, self.points, overlay[0], overlay[1], self.style, overlay[2])
                if self.overlay_separate:         # annotated copy next to the clean RGB frame
                    save(target, (path.parent.parent / "Annotated" / path.name).with_suffix(ext))
            save(img, path.with_suffix(ext))
        else:
            depth = np.asarray(data, dtype=np.float32)
            depth = np.where(np.isfinite(depth), depth, 0.0)
            if self.cfg.get("depth_format", "npy") == "png16":
                Image.fromarray(np.clip(depth * 1000.0, 0, 65535).astype(np.uint16)).save(path.with_suffix(".png"))
            else:
                np.save(path.with_suffix(".npy"), depth)
            if self.depth_preview:                # viewable 8-bit image: near = white, far = dark grey, no hit = black
                near, far = self.preview_range
                grey = 255.0 - 215.0 * np.clip((depth - near) / (far - near), 0.0, 1.0)
                grey = np.where(depth > 0, grey, 0.0).astype(np.uint8)
                Image.fromarray(grey).save(path.parent.parent / "Depth_Preview" / f"{path.name}.png")

    def on_frame(self):
        if not self.active:
            return
        self.tick_count = getattr(self, "tick_count", 0) + 1
        if (self.tick_count - 1) % self.every_n:
            return
        images = [(cam, kind, annot.get_data()) for cam, kind, annot in self.streams]
        if not all(getattr(d, "size", 0) for _, _, d in images):
            say(f"  warning: capture: a camera delivered no image at t={sim_time() - self.t0:.2f}s; frame skipped")
            return
        self.frame += 1                           # frames are numbered without gaps, identical for every camera
        name = f"{self.frame:06d}"
        values, overlays, coco_draw = None, {}, {}
        if self.pose and (self.frame - 1) % self.annotate_n == 0:
            joint_world = self.pose.read()
            positions = annotations.posed(self.points, joint_world)
            values = annotations.heights(self.points, positions, 0.0, self.ndigits)
            coco_block = self._coco(name, images, joint_world, coco_draw) if self.coco_on else None
            if self.json_on:
                rec = annotations.record(self.frame, sim_time() - self.t0, STEP_STATE, values)
                if coco_block:
                    rec["coco"] = coco_block
                self.pending.append(self.pool.submit(self._write_json, self.out / "annotations" / f"{name}.json", rec))
            for cam, kind, data in images:
                if kind != "RGB" or cam not in self.cam_views:
                    continue
                h, w = np.asarray(data).shape[:2]
                view, proj = _camera_matrices(self.cam_views[cam], w, h)
                pixels = annotations.project(positions, view, proj, w, h)
                overlays[cam] = (pixels, values, self.frame)
        for cam, kind, data in images:
            self.pending.append(self.pool.submit(self._write, self.out / cam / kind / name, kind, np.array(data),
                                                 overlays.get(cam) if kind == "RGB" else None,
                                                 coco_draw.get(cam) if kind == "RGB" else None))
        self.csv.writerow([self.frame, f"{sim_time() - self.t0:.4f}", STEP_STATE["step"], STEP_STATE["op"],
                           STEP_STATE["projection"], STEP_STATE["fov"]])
        self.saved += 1
        if len(self.pending) > 64:                  # bound memory: wait for the oldest writes
            for f in self.pending[:32]:
                f.result()
            self.pending = self.pending[32:]

    def _coco(self, name: str, images, joint_world: dict, coco_draw: dict) -> dict:
        """COCO keypoints of this frame per RGB camera (visibility from the camera's depth image); fills the COCO
        files and `coco_draw` ({camera: (keypoints, bbox)} for the COCO images). -> `coco` block of the frame JSON."""
        positions = annotations.posed(self.coco_points, joint_world)
        depth = {cam: data for cam, kind, data in images if kind == "Depth"}
        ext = "jpg" if self.cfg.get("rgb_format", "png") == "jpg" else "png"
        cameras = {}
        for cam, kind, data in images:
            if kind != "RGB" or cam not in self.coco_files:
                continue
            h, w = np.asarray(data).shape[:2]
            view, proj = _camera_matrices(self.cam_views[cam], w, h)
            rgb_pts = coco.camera_points(positions, view, proj, w, h)
            depth_img, depth_pts = None, None
            if cam in depth and cam in self.depth_views:
                depth_img = np.asarray(depth[cam], dtype=np.float32)
                depth_img = depth_img.reshape(depth_img.shape[:2])
                dh, dw = depth_img.shape
                d_view, d_proj = _camera_matrices(self.depth_views[cam], dw, dh)
                depth_pts = coco.camera_points(positions, d_view, d_proj, dw, dh)
            kps = coco.keypoints(rgb_pts, (w, h), depth_pts, depth_img, self.coco_tol)
            bbox, source = None, "replicator"
            if cam in self.bbox_annots:
                bbox = coco.bbox_from_replicator(self.bbox_annots[cam].get_data(), self.coco_category)
            if bbox is None:
                bbox, source = coco.bbox_from_keypoints(kps, (w, h)), "keypoints"
            cameras[cam] = {"keypoints": kps, "bbox": bbox, "bbox_source": source,
                            "visibility": "depth" if depth_img is not None else "in_image"}
            self.coco_files[cam].add(self.frame, f"RGB/{name}.{ext}", (w, h), kps, bbox)
            if self.coco_image:
                coco_draw[cam] = (kps, bbox)
        return coco.frame_block(self.coco_points, positions, cameras, self.ndigits)

    def close(self):
        for f in self.pending:
            f.result()
        self.pool.shutdown(wait=True)
        self.csv_file.close()
        for cam, data in self.coco_files.items():
            (self.out / cam / "coco_keypoints.json").write_text(json.dumps(data.content(), indent=1))
        return self.saved


def _camera_matrices(prim, width: int, height: int):
    """(view, projection) Gf row-vector matrices of a USD camera rendered at width x height. RTX keeps the
    horizontal aperture and derives the vertical one from the image aspect, so the frustum does the same."""
    cam = UsdGeom.Camera(prim).GetCamera(Usd.TimeCode.Default())
    cam.verticalAperture = cam.horizontalAperture * height / width
    frustum = cam.frustum
    return frustum.ComputeViewMatrix(), frustum.ComputeProjectionMatrix()


class DebugCapture:
    """Optional (isaac.debug_capture_dir): PNG frames of the visit for checking motion, poses and clothing.

    Cameras: the room's CeilingCam_FarLeft and D455 colour cameras (Left / Right / Front) plus "follow", a close camera
    that tracks the patient from the room-centre side (never inside a wall). Frames go to <dir>/<visit>/<camera>/.
    With isaac.debug_capture_every_n_frames > 0 every n-th frame of the whole visit is saved; otherwise one frame
    per pose (and per step with debug_capture_every_step)."""

    ROOM_CAMS = (("CeilingCam_FarLeft", "/World/Room/Cameras/CeilingCam_FarLeft", (640, 480)),
                 ("D455_Left", "/World/Room/Cameras/RealSense_D455_Left/RealSense_D455_Left_RGB", (400, 640)),
                 ("D455_Right", "/World/Room/Cameras/RealSense_D455_Right/RealSense_D455_Right_RGB", (400, 640)),
                 ("D455_Front", "/World/Room/Cameras/RealSense_D455_Front/RealSense_D455_Front_RGB", (400, 640)))

    def __init__(self, stage, patient, out_dir, label):
        import omni.replicator.core as rep
        self.stage, self.patient, self.rep = stage, patient, rep
        self.out = Path(out_dir) / label
        self.count = 0
        self.annotators = []
        self.step_tag = "start"
        self.every_n = int(ISAAC.get("debug_capture_every_n_frames") or 0)
        for name, focal, res in (("follow", 16.0, (640, 800)), ("close_front", 24.0, (800, 640)),
                                 ("close_back", 24.0, (800, 640))):
            cam = UsdGeom.Camera.Define(stage, f"/World/DebugCams/{name}")
            cam.CreateFocalLengthAttr(focal)
            cam.CreateClippingRangeAttr(Gf.Vec2f(0.05, 50.0))
            self._attach(name, cam.GetPath().pathString, res)
        for name, path, res in self.ROOM_CAMS:
            if stage.GetPrimAtPath(path):
                self._attach(name, path, res)
        for name, _ in self.annotators:
            (self.out / name).mkdir(parents=True, exist_ok=True)
        self._frame = 0

    def _attach(self, name, path, res):
        rp = self.rep.create.render_product(path, res)
        annot = self.rep.AnnotatorRegistry.get_annotator("rgb")
        annot.attach([rp])
        self.annotators.append((name, annot))

    def _aim(self):
        """Follow camera 1.7 m from the patient towards the room centre (stage origin), slightly to the side."""
        pos = self.patient.position()
        to_centre = Gf.Vec3d(-pos[0], -pos[1], 0.0)
        if to_centre.GetLength() < 0.3:
            to_centre = self.patient.facing()
        d = to_centre.GetNormalized()
        side = Gf.Vec3d(-d[1], d[0], 0.0)
        eye = pos + d * 1.6 + side * 0.5 + UP * 1.3
        self._place("follow", eye, pos + UP * 1.0)
        # close-ups of the upper body / hands, 1.1 m in front of and behind the patient (head height)
        front = self.patient.facing()
        head = self.patient.joint_world("Head") or (pos + UP * 1.5)
        left = Gf.Vec3d(-front[1], front[0], 0.0)
        self._place("close_front", head + front * 1.1 + left * 0.25 + UP * 0.05, head - UP * 0.15)
        self._place("close_back", head - front * 1.1 - left * 0.25 + UP * 0.05, head - UP * 0.15)

    def _place(self, name, eye, target):
        view = Gf.Matrix4d().SetLookAt(eye, target, UP).GetInverse()
        xf = UsdGeom.Xformable(self.stage.GetPrimAtPath(f"/World/DebugCams/{name}"))
        ops = xf.GetOrderedXformOps()
        (ops[0] if ops else xf.AddTransformOp()).Set(view)

    def _save(self, tag):
        from PIL import Image
        self.count += 1
        t = sim_time()
        for name, annot in self.annotators:
            data = annot.get_data()
            if data is None or getattr(data, "size", 0) == 0:
                continue
            Image.fromarray(data[:, :, :3]).save(self.out / name / f"{self.count:05d}_t{t:07.2f}_{tag}.png")

    def on_frame(self):
        """Called after every simulated frame (tick)."""
        self._frame += 1
        if self.every_n:
            self._aim()
            if self._frame % self.every_n == 0:
                self._save(self.step_tag)

    def snap(self, tag):
        if self.every_n:
            return
        self._aim()
        tick(4)                                  # let the renderer catch up (through tick: dataset frames continue)
        self._save(tag)
        say(f"  capture: {tag} -> {self.out}")


def set_viewport_camera(stage) -> None:
    """GUI: look through isaac.viewport_camera (a room camera name, default CeilingCam_FarLeft)."""
    name = ISAAC.get("viewport_camera")
    if HEADLESS or not name:
        return
    path = f"/World/Room/Cameras/{name}"
    if not stage.GetPrimAtPath(path).IsA(UsdGeom.Camera):
        say(f"  warning: viewport camera {path} not found; keeping the default view")
        return
    try:
        from omni.kit.viewport.utility import get_active_viewport
        viewport = get_active_viewport()
        if viewport is not None:
            viewport.camera_path = path
            say(f"  viewport camera: {name}")
    except Exception as exc:                       # the viewport is a convenience; never fail a visit for it
        say(f"  warning: could not set the viewport camera ({exc})")


def run_visit(visit: dict, number: int, total: int) -> None:
    human, room = visit["human"], visit["room"]
    say(f"=== Visit {number}/{total}: {visit['sd']}  human {human['id']}  room {room['id']}  exam {visit['exam']} "
        f"[{', '.join(visit['projections'])}]")
    stage, skelroot = build_stage(visit)
    for attempt in (1, 2):
        tick_count = 10 * attempt                 # the volume must reach the navigation plugin before baking
        for _ in range(tick_count):
            APP.update()
        if navmesh.start_navmesh_baking_and_wait():
            break
        if attempt == 2:
            raise ExamError("NavMesh baking failed (no walkable floor inside /World/NavMeshVolume?)")
    say("  stage: NavMesh baked")
    check_route(visit["steps"])

    carb.settings.get_settings().set("/app/player/useFixedTimeStepping", True)
    timeline.set_time_codes_per_second(FPS)
    timeline.set_start_time(0.0)
    timeline.set_end_time(1.0e6)
    timeline.set_play_every_frame(True)
    timeline.set_looping(False)
    set_viewport_camera(stage)
    timeline.play()
    tick(2)
    patient = BakedPatient(stage, skelroot, human, f"{visit['sd']}/{human['id']}") if human.get("baked") else Patient(stage, skelroot, human)
    detector = Detector(stage, human) if any(s["op"] == "detector" for s in visit["steps"]) else None
    if detector and detector.now is None:
        say("  detector: the room's wall stand is an external asset without a moving carriage, it stays where it is")
    elif detector:
        say(f"  detector: parked at {detector.park:.3f} m, this patient's chest (T7) at {detector.aim(patient):.3f} m")
    monitor = patient.prepare(visit["steps"], detector) if human.get("baked") else None
    target = None
    if (SEQ.get("fov_light") or {}).get("enabled", True) and ((SEQ.get("fov_light") or {}).get("target") or {}).get("enabled", True):
        if human.get("baked"):
            target = FovTarget(stage, patient)
            patient.on_apply = target.update
        else:
            say("  fov target: only for Unreal-baked humans, left out")
    capture = DebugCapture(stage, patient, ISAAC["debug_capture_dir"], f"{visit['sd']}_{visit['exam']}_{room['id']}") \
        if ISAAC.get("debug_capture_dir") else None
    FRAME_HOOKS.clear()
    if capture:
        FRAME_HOOKS.append(capture.on_frame)
    if monitor:
        FRAME_HOOKS.append(monitor.on_frame)
    log = sdmod.Timeline(visit["timeline"], visit["header"])
    t0 = sim_time()
    data_cap = None
    if (JOB.get("capture") or {}).get("enabled") and visit.get("capture"):
        data_cap = DataCapture(stage, visit, JOB["capture"], t0, skelroot, getattr(patient, "agent", None),
                               reader_factory=(lambda needed: BakedPoseReader(patient, needed))
                               if human.get("baked") else None)
        FRAME_HOOKS.append(data_cap.on_frame)
    cap_start = (JOB.get("capture") or {}).get("start", "spawn")
    event = lambda text: say(f"  {visit['sd']} {log.event(sim_time() - t0, text).split('  ', 1)[1]}")     # noqa: E731
    walked = 0                                                    # walk steps already done as part of the one before
    try:
        for number_, step in enumerate(visit["steps"]):
            if walked:
                walked -= 1
                continue
            STEP_STATE.update(step=step["index"], op=step["op"], projection=step.get("projection") or "")
            if data_cap and cap_start == "detector_marker":
                data_cap.active = bool(step.get("projection")) or step.get("say") == "Model idle on the detector marker"
            if capture:
                capture.step_tag = f"s{step['index']:02d}_{step['op']}" + \
                    (f"_{step.get('projection')}" if step.get("projection") else "") + (f"_{step['pose']}" if step.get("pose") else "")
            if step.get("say"):
                line = log.event(sim_time() - t0, step["say"])
                say(f"  {visit['sd']} {line.split('  ', 1)[1]}")
            op = step["op"]
            if op == "spawn":
                patient.spawn(step)
            elif op == "idle":
                patient.idle(step)
            elif op == "walk" and human.get("baked"):
                then = []                                         # walks without a stop in between are one walk
                for following in visit["steps"][number_ + 1:]:
                    if following["op"] != "walk":
                        break
                    then.append(following)
                chain = [step, *then]

                def passed(k, chain=chain):
                    for text in (chain[k].get("done"), chain[k + 1].get("say")):
                        if text:
                            event(text)
                    STEP_STATE["step"] = chain[k + 1]["index"]
                patient.walk(step, then, passed)
                walked, step = len(then), chain[-1]
            elif op == "walk":
                patient.walk(step)
            elif op == "turn":
                patient.turn(step)
            elif op == "arms":
                patient.arms(step)
            elif op == "detector":
                patient.detector(step, detector)
                if detector.now is not None:
                    event(f"Detector centre at {detector.now:.3f} m (patient T7)")
            elif op == "fov":
                if step["on"]:
                    patient.check_pose(step.get("pose_name", ""), " at FOV on")
                set_fov_light(stage, step["on"])
                if target:
                    target.show(step["on"])
                STEP_STATE["fov"] = int(step["on"])
                tick()
            else:
                raise ExamError(f"unknown step op {op!r}")
            if step.get("done"):
                line = log.event(sim_time() - t0, step["done"])
                say(f"  {visit['sd']} {line.split('  ', 1)[1]}")
            if capture and (ISAAC.get("debug_capture_every_step") or op == "arms" or (op == "fov" and step["on"]) or
                            (op == "idle" and step.get("say") == "Model idle on the detector marker")):
                capture.snap(f"s{step['index']:02d}_{step.get('projection') or step.get('target') or 'visit'}_{step.get('pose') or op}")
    except Exception as exc:
        FRAME_HOOKS.clear()
        if data_cap:
            data_cap.close()
        log.event(sim_time() - t0, f"ERROR: {exc}")
        log.close("failed")
        raise
    patient.release_arms()
    FRAME_HOOKS.clear()
    simulated = sim_time() - t0
    if data_cap:
        saved = data_cap.close()
        say(f"  capture: {saved} frames x {len(data_cap.streams)} streams written to {data_cap.out}")
    log.close("ok")
    if monitor:
        monitor.report()
    timeline.stop()
    if monitor:
        monitor.close()
    APP.update()
    update_sd_info(visit, "ok", extra={"detector_height_m": round(detector.now, 4), "detector_park_height_m": round(detector.park, 4)}
                   if detector and detector.now is not None else None)
    say(f"  {visit['sd']} {visit['exam']} done: {simulated:.1f} s simulated -> {visit['timeline']}")


def main() -> int:
    visits = JOB["visits"]
    for k, visit in enumerate(visits, 1):
        try:
            run_visit(visit, k, len(visits))
        except Exception as exc:
            say(f"[ERROR] {visit['sd']} {visit['exam']} human {visit['human']['id']} room {visit['room']['id']}: {exc}")
            if not isinstance(exc, ExamError):
                traceback.print_exc()
            update_sd_info(visit, "failed", str(exc))
            return 1
    say(f"All {len(visits)} visit(s) done")
    if ISAAC.get("keep_open") and not HEADLESS:
        say("Isaac Sim stays open (keep_open); close the window to finish")
        while APP.is_running():
            APP.update()
    return 0


if __name__ == "__main__":
    code = 1
    try:
        code = main()
    except Exception as exc:     # set-up errors outside a visit
        say(f"[ERROR] {exc}")
        traceback.print_exc()
    finally:
        sys.stdout.flush()
        shutil.rmtree(CLIP_DIR, ignore_errors=True)
        APP.close()
    sys.exit(code)
