"""Unreal bake of a built MetaHuman: record its own deformation (skinning + RigLogic body correctives in
ABP_Body_PostProcess, garments on the body's leader pose) for a library of motion clips (mh_humans/bake.py).

Runs in the GUI editor binary `UnrealEditor` (not UnrealEditor-Cmd: the engine loop must keep ticking) with
`-ExecCmds="py <this file>" -RenderOffscreen`; a Slate post-tick callback drives a state machine and the editor quits
at the end. The character must have been built and saved by make_character.py (/Game/MHChars/Build/<id>/BP_<id>).

Spec: JSON file in MH_BAKE_SPEC
  {"name": "H0001", "package": "/Game/MHChars", "out": "<raw>/<id>/bake", "stage": "skeleton" | "bake",
   "fps": 15, "wait_ticks": 2, "ref_wait": 30, "joints": [MetaHuman joints to record],
   "idle": "<anim path>",                                    # skeleton stage: the pose base
   "ik_joints": [...],                                       # skeleton stage: joints for the arm IK
   "clips": [{"name", "anim" | "author", "start_s", "end_s"}],                       # bake stage
   "author": {"<clip>": {"base": "<anim path>", "dest": "/Game/...", "tracks": {bone: [[x, y, z, w], ...]}}}}

skeleton stage -> <out>/skeleton.json: world transforms of ik_joints at idle t = 0 (posed in the editor), their
  parents, the idle's local rotations of the arm joints for every anim frame and its frame rate.
bake stage -> <out>/meta.json (+ fatal), <out>/ref/<comp>_ref.f32 / <comp>_tris.json (rest pose, cm, Unreal world),
  <out>/<clip>/<comp>_frames.f32 (frames x vertices x 3), <out>/<clip>/joints.json (world [x y z qx qy qz qw] per
  recorded joint and frame).

Unreal quirks handled (2026-11-27 spike):
  * the Blueprint's LOD sync component pins all meshes to one LOD (seen: LOD3) and would override set_forced_lod:
    forced_lod 0 is set with PropertyAccessChangeNotifyMode.NEVER (a notifying set re-runs the construction script
    and leaves TRASH_ components); set_forced_lod(1) is re-applied before every frame (followers fall back);
  * the posed mesh is read at the LOD the component is skinned at (a mismatch asserts inside GeometryScript);
  * the rest capture waits ~30 ticks (the follower outfit's vertex order is not final before);
  * the face has its own skeleton (leader pose to the body crashes CPU skinning): it is not recorded per frame;
    bake.py moves it with the recorded neck / head joints.
"""
import array
import json
import os
import traceback

import unreal

SPEC = json.load(open(os.environ["MH_BAKE_SPEC"]))
NAME = SPEC["name"]
PACKAGE = SPEC.get("package", "/Game/MHChars")
OUT = SPEC["out"]
FPS = float(SPEC.get("fps", 15))
WAIT_TICKS = int(SPEC.get("wait_ticks", 2))
os.makedirs(OUT, exist_ok=True)
meta = {"name": NAME, "stage": SPEC["stage"], "fps": FPS, "log": []}
META_FILE = os.path.join(OUT, "meta.json" if SPEC["stage"] == "bake" else "skeleton_meta.json")


def log(msg):
    meta["log"].append(msg)
    unreal.log(f"[bake] {msg}")


def save_meta():
    with open(META_FILE, "w") as f:
        json.dump(meta, f, indent=1, default=str)


def safe_load(path):
    """load_asset, tolerating errors Unreal logs while loading unrelated dependencies (raised in Python)."""
    try:
        return unreal.EditorAssetLibrary.load_asset(path)
    except Exception as e:  # noqa: BLE001
        log(f"load_asset {path} raised (retrying via find_object): {str(e)[:160]}")
        name = path.rsplit("/", 1)[-1].split(".")[0]
        obj = unreal.find_object(None, path if "." in path.rsplit("/", 1)[-1] else f"{path}.{name}")
        if obj is None:
            raise
        return obj


def read_mesh(comp, with_tris=False):
    """Posed (CPU-skinned) render vertices of a skeletal mesh component, cm, world space; optional triangles."""
    m = unreal.DynamicMesh()
    opts = unreal.GeometryScriptCopyMeshFromComponentOptions()
    lod = max(int(comp.get_editor_property("forced_lod_model")) - 1, 0)     # 0 = auto, n = LOD n-1
    if lod:
        log(f"{comp.get_name()}: reading LOD{lod} (LOD0 not applied)")
    opts.requested_lod = unreal.GeometryScriptMeshReadLOD(lod_type=unreal.GeometryScriptLODType.RENDER_DATA,
                                                          lod_index=lod)
    res = unreal.GeometryScript_SceneUtils.copy_mesh_from_component(comp, m, opts, True)
    m = res[0] if isinstance(res, tuple) else res
    q = unreal.GeometryScript_MeshQueries.get_all_vertex_positions(m, False)
    pos = q[1] if isinstance(q, tuple) else q
    lu = unreal.GeometryScript_List
    flat = array.array("f")
    for v in lu.convert_vector_list_to_array(pos):
        flat.extend((v.x, v.y, v.z))
    tris = None
    if with_tris:
        t = unreal.GeometryScript_MeshQueries.get_all_triangle_indices(m, False)
        tl = t[1] if isinstance(t, tuple) else t
        tris = [(x.x, x.y, x.z) for x in lu.convert_triangle_list_to_array(tl)]
    return flat, tris


def read_joints(comp, names):
    out = {}
    for j in names:
        t = comp.get_socket_transform(j, unreal.RelativeTransformSpace.RTS_WORLD)
        q, v = t.rotation, t.translation
        out[j] = [v.x, v.y, v.z, q.x, q.y, q.z, q.w]
    return out


def author_clip(name, spec):
    """Duplicate the base anim and overwrite the given bone tracks (rotations per anim frame; the base's own
    translations and scales are kept)."""
    eal = unreal.EditorAssetLibrary
    dest = spec["dest"]
    if eal.does_asset_exist(dest):
        eal.delete_asset(dest)
    seq = eal.duplicate_asset(spec["base"], dest)
    ctrl = seq.get_editor_property("controller")
    n = int(seq.get_editor_property("number_of_sampled_keys"))
    rate = float(spec.get("anim_fps", 30.0))
    for bone, quats in spec["tracks"].items():
        if len(quats) != n:
            raise RuntimeError(f"{name}: track {bone} has {len(quats)} keys, the base has {n}")
        pos, rot, scl = [], [], []
        for k, (x, y, z, w) in enumerate(quats):
            tr = unreal.AnimationLibrary.get_bone_pose_for_time(seq, bone, k / rate, False)
            pos.append(tr.translation)
            rot.append(unreal.Quat(x, y, z, w))
            scl.append(unreal.Vector(1.0, 1.0, 1.0))
        if not ctrl.set_bone_track_keys(bone, pos, rot, scl, True):
            raise RuntimeError(f"{name}: set_bone_track_keys({bone}) failed")
    eal.save_asset(dest)
    log(f"authored {dest} ({len(spec['tracks'])} tracks, {n} keys)")
    return seq


class Baker:
    def __init__(self):
        self.handle, self.state, self.wait = None, "init", 0
        self.files = {}

    # ------------------------------------------------------------------------------------------------- set-up
    def start(self):
        bp_path = f"{PACKAGE}/Build/{NAME}/BP_{NAME}"
        if not unreal.EditorAssetLibrary.does_asset_exist(bp_path):
            raise RuntimeError(f"{bp_path} not found: build and save the character first (make_character.py)")
        bp = safe_load(bp_path)
        self.actor = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).spawn_actor_from_object(
            bp, unreal.Vector(0, 0, 0))
        for c in self.actor.get_components_by_class(unreal.ActorComponent):
            if "LODSync" in c.get_class().get_name() and not c.get_name().startswith("TRASH_"):
                c.set_editor_property("forced_lod", 0, unreal.PropertyAccessChangeNotifyMode.NEVER)
                meta["lod_sync"] = c.get_name()
        self.comps = [c for c in self.actor.get_components_by_class(unreal.SkeletalMeshComponent)
                      if not c.get_name().startswith("TRASH_")]
        for c in self.comps:
            c.set_update_animation_in_editor(True)
            c.set_forced_lod(1)
        self.body = next(c for c in self.comps if c.get_name() == "Body")
        self.recorded = [c for c in self.comps if c.get_name() != "Face"]
        meta["components"] = [c.get_name() for c in self.comps]
        if SPEC["stage"] == "skeleton":
            self.idle = safe_load(SPEC["idle"])
            self.plan = [("skeleton", self.idle, [0.0])]
        else:
            authored = {n: author_clip(n, s) for n, s in (SPEC.get("author") or {}).items()}
            self.plan = []
            for clip in SPEC["clips"]:
                anim = authored[clip["name"]] if clip.get("author") else safe_load(clip["anim"])
                length = anim.get_play_length()
                end = clip.get("end_s")
                s0, s1 = float(clip.get("start_s") or 0.0), min(length if end is None else float(end), length)
                n = int(round((s1 - s0) * FPS)) + 1
                self.plan.append((clip["name"], anim, [s0 + i / FPS for i in range(n)]))
            meta["clips"] = {name: {"frames": len(times), "times": times} for name, _, times in self.plan}
        save_meta()
        self.ci, self.k = 0, 0
        self.state, self.wait, self.ref_tries = "ref", int(SPEC.get("ref_wait", 30)), 0

    # ------------------------------------------------------------------------------------------------- ticks
    def tick(self, dt):
        try:
            self._tick()
        except Exception as e:  # noqa: BLE001
            meta["fatal"] = f"{type(e).__name__}: {e}"
            meta["trace"] = traceback.format_exc()
            self.finish()

    def _lod0(self):
        for c in self.comps:
            if int(c.get_editor_property("forced_lod_model")) != 1:
                c.set_forced_lod(1)

    def _tick(self):
        if self.wait > 0:
            self.wait -= 1
            return
        if self.state == "ref":
            if any(int(c.get_editor_property("forced_lod_model")) != 1 for c in self.comps) and self.ref_tries < 5:
                self._lod0()
                self.ref_tries += 1
                self.wait = 5
                return
            if SPEC["stage"] == "bake":                           # rest pose for the mapping (bake.py)
                ref = os.path.join(OUT, "ref")
                os.makedirs(ref, exist_ok=True)
                meta["vertices"] = {}
                for c in self.comps:
                    flat, tris = read_mesh(c, with_tris=True)
                    flat.tofile(open(os.path.join(ref, f"{c.get_name()}_ref.f32"), "wb"))
                    json.dump(tris, open(os.path.join(ref, f"{c.get_name()}_tris.json"), "w"))
                    meta["vertices"][c.get_name()] = len(flat) // 3
                json.dump(read_joints(self.body, SPEC["joints"]), open(os.path.join(ref, "joints.json"), "w"))
                log(f"rest captured {meta['vertices']}")
                save_meta()
            self.state = "clip"
            return
        if self.state == "clip":                                  # start the next clip
            if self.ci >= len(self.plan):
                self.finish()
                return
            name, anim, times = self.plan[self.ci]
            self.body.set_animation_mode(unreal.AnimationMode.ANIMATION_SINGLE_NODE)
            self.body.set_animation(anim)
            self.body.set_play_rate(0.0)
            self.k, self.joints = 0, []
            if SPEC["stage"] == "bake":
                d = os.path.join(OUT, name)
                os.makedirs(d, exist_ok=True)
                self.files = {c.get_name(): open(os.path.join(d, f"{c.get_name()}_frames.f32"), "wb")
                              for c in self.recorded}
            self.state, self.wait = "set", WAIT_TICKS
            return
        name, anim, times = self.plan[self.ci]
        if self.state == "set":
            self._lod0()
            self.body.set_position(times[self.k], False)
            self.state, self.wait = "read", WAIT_TICKS
            return
        if self.state == "read":
            if SPEC["stage"] == "skeleton":
                read_mesh(self.body)                              # forces the pose evaluation
                self.write_skeleton(anim)
                self.finish()
                return
            for c in self.recorded:
                flat, tris = read_mesh(c, with_tris=(self.k == 0))
                flat.tofile(self.files[c.get_name()])
                if self.k == 0:                                   # vertex order must match the rest capture
                    ref_tris = json.load(open(os.path.join(OUT, "ref", f"{c.get_name()}_tris.json")))
                    if [list(t) for t in tris] != [list(t) for t in ref_tris]:
                        raise RuntimeError(f"{name}: {c.get_name()} topology differs from the rest capture")
            self.joints.append(read_joints(self.body, SPEC["joints"]))
            self.k += 1
            if self.k >= len(times):
                for f in self.files.values():
                    f.close()
                self.files = {}
                json.dump(self.joints, open(os.path.join(OUT, name, "joints.json"), "w"))
                meta["clips"][name]["done"] = self.k
                log(f"clip {name}: {self.k} frames")
                save_meta()
                self.ci += 1
                self.state = "clip"
                return
            self.state = "set"

    def write_skeleton(self, idle):
        names = SPEC["ik_joints"]
        rate = float(SPEC.get("anim_fps", 30.0))
        n = int(idle.get_editor_property("number_of_sampled_keys"))
        world = read_joints(self.body, names)
        parents = {j: str(self.body.get_parent_bone(j)) for j in names}
        idle_local = {}
        for j in SPEC.get("local_tracks", []):
            rows = []
            for k in range(n):
                tr = unreal.AnimationLibrary.get_bone_pose_for_time(idle, j, k / rate, False)
                q = tr.rotation
                rows.append([q.x, q.y, q.z, q.w])
            idle_local[j] = rows
        json.dump({"world_t0": world, "parents": parents, "idle_local": idle_local, "idle_keys": n,
                   "anim_fps": rate, "idle": SPEC["idle"]}, open(os.path.join(OUT, "skeleton.json"), "w"))
        log(f"skeleton: {len(names)} joints, idle {n} keys")

    def finish(self):
        for f in self.files.values():
            f.close()
        meta["done"] = "fatal" not in meta
        save_meta()
        if self.handle is not None:
            unreal.unregister_slate_post_tick_callback(self.handle)
            self.handle = None
        unreal.SystemLibrary.quit_editor()


baker = Baker()
try:
    baker.start()
    baker.handle = unreal.register_slate_post_tick_callback(baker.tick)
except Exception as e:  # noqa: BLE001
    meta["fatal"] = f"{type(e).__name__}: {e}"
    meta["trace"] = traceback.format_exc()
    save_meta()
    unreal.SystemLibrary.quit_editor()
