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
   "ref_pass": true,                                         # skeleton stage, pass A: rest pose only (see below)
   "ref_joints": [...], "ref_meshes": true,                  # pass A: joints / meshes recorded in the rest pose
   "clips": [{"name", "anim" | "author", "start_s", "end_s"}],                       # bake stage
   "author": {"<clip>": {"base": "<anim path>", "dest": "/Game/...", "tracks": {bone: [[x, y, z, w], ...]},
                         "positions": {bone: [x, y, z]}}}}    # bake + skeleton pass B (the stand clip)

skeleton stage, pass A (ref_pass) -> <out>/skeleton_ref.json: world transforms of ref_joints in the rest pose and
  the idle's local rotations of local_tracks; <out>/ref_mesh/<comp>.f32 (rest pose surface, cm, Unreal world).
skeleton stage, pass B -> <out>/skeleton.json: world transforms of ik_joints at idle t = 0 (posed in the editor), their
  parents, the idle's local rotations of the arm joints for every anim frame and its frame rate; <out>/stand_body.f32.
  walk_src (optional): {"anim", "joints"} -> <out>/walk_src.json, the clip's local transforms per key.
bake stage -> <out>/meta.json (+ fatal), <out>/ref/<comp>_ref.f32 / <comp>_tris.json (rest pose, cm, Unreal world),
  <out>/<clip>/<comp>_frames.f32 (frames x vertices x 3), <out>/<clip>/joints.json (world [x y z qx qy qz qw] per
  recorded joint and frame). clips[].fps overrides fps.
  face (optional): {"base", "shapes": {name: {curve: value}}} -> <out>/face/<neutral|name>.f32: the Face component posed
  by its own control curves (RigLogic) after the rest capture, head at rest.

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
META_FILE = os.path.join(OUT, SPEC.get("meta_file") or ("meta.json" if SPEC["stage"] == "bake" else "skeleton_meta.json"))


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


def write_tracks(name, seq, spec, bones=None):
    """Write spec's bone tracks (all, or `bones`) into an anim sequence: rotations per anim frame; translations from the
    sequence itself unless `positions` gives them (constant [x, y, z] or one per key); scale 1."""
    ctrl = seq.get_editor_property("controller")
    n = int(seq.get_editor_property("number_of_sampled_keys"))
    rate = float(spec.get("anim_fps", 30.0))
    fixed = spec.get("positions") or {}
    for bone, quats in spec["tracks"].items():
        if bones is not None and bone not in bones:
            continue
        if len(quats) != n:
            raise RuntimeError(f"{name}: track {bone} has {len(quats)} keys, the base has {n}")
        pos, rot, scl = [], [], []
        for k, (x, y, z, w) in enumerate(quats):
            if bone in fixed:                                     # constant [x, y, z] or one per key
                v = fixed[bone][k] if isinstance(fixed[bone][0], (list, tuple)) else fixed[bone]
                pos.append(unreal.Vector(*v))
            else:
                pos.append(unreal.AnimationLibrary.get_bone_pose_for_time(seq, bone, k / rate, False).translation)
            rot.append(unreal.Quat(x, y, z, w))
            scl.append(unreal.Vector(1.0, 1.0, 1.0))
        if not ctrl.set_bone_track_keys(bone, pos, rot, scl, True):
            raise RuntimeError(f"{name}: set_bone_track_keys({bone}) failed")
    unreal.EditorAssetLibrary.save_loaded_asset(seq)


def hold_bones(seq, bones):
    """Bones that keep the base clip's first pose for the whole clip (fingers: the base is a long idle, so a short loop
    would jump at its seam)."""
    ctrl = seq.get_editor_property("controller")
    n = int(seq.get_editor_property("number_of_sampled_keys"))
    for b in bones:
        t = unreal.AnimationLibrary.get_bone_pose_for_time(seq, b, 0.0, False)
        ctrl.set_bone_track_keys(b, [t.translation] * n, [t.rotation] * n, [unreal.Vector(1.0, 1.0, 1.0)] * n, True)


def author_face(spec):
    """Duplicate a face clip and replace its curves: key 0 neutral, then one key per shape."""
    eal, lib = unreal.EditorAssetLibrary, unreal.AnimationLibrary
    dest = f"{PACKAGE}/Bake/{NAME}/AS_face_shapes"
    if eal.does_asset_exist(dest):
        eal.delete_asset(dest)
    seq = eal.duplicate_asset(spec["base"], dest)
    lib.remove_all_curve_data(seq)
    shapes = [("neutral", {})] + list(spec["shapes"].items())
    times = [i / 10.0 for i in range(len(shapes))]
    if times[-1] > seq.get_play_length():
        raise RuntimeError(f"face: {len(shapes)} shapes do not fit into {spec['base']}")
    for curve in sorted({c for _, s in shapes for c in s}):
        lib.add_curve(seq, curve, unreal.RawCurveTrackTypes.RCT_FLOAT, False)
        lib.add_float_curve_keys(seq, curve, times, [float(s.get(curve, 0.0)) for _, s in shapes])
    eal.save_loaded_asset(seq)
    return seq, [(n, t) for (n, _), t in zip(shapes, times)]


def author_clip(name, spec):
    """Duplicate the base anim (spec["base"]) to spec["dest"] and write the spec's tracks into it."""
    eal = unreal.EditorAssetLibrary
    dest = spec["dest"]
    if eal.does_asset_exist(dest):
        eal.delete_asset(dest)
    seq = eal.duplicate_asset(spec["base"], dest)
    write_tracks(name, seq, spec)
    if spec.get("hold"):
        hold_bones(seq, spec["hold"])
    log(f"authored {dest} ({len(spec['tracks'])} tracks, "
        f"{int(seq.get_editor_property('number_of_sampled_keys'))} keys)")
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
            authored = {n: author_clip(n, s) for n, s in (SPEC.get("author") or {}).items()}   # pass B: the stand
            self.idle = authored[SPEC["idle_author"]] if SPEC.get("idle_author") else safe_load(SPEC["idle"])
            self.plan = [("skeleton", self.idle, [0.0])]
        else:
            authored = {n: author_clip(n, s) for n, s in (SPEC.get("author") or {}).items()}
            self.plan = []
            for clip in SPEC["clips"]:
                anim = authored[clip["name"]] if clip.get("author") else safe_load(clip["anim"])
                length = anim.get_play_length()
                end = clip.get("end_s")
                s0, s1 = float(clip.get("start_s") or 0.0), min(length if end is None else float(end), length)
                rate = float(clip.get("fps") or FPS)
                n = int(round((s1 - s0) * rate)) + 1
                self.plan.append((clip["name"], anim, [s0 + i / rate for i in range(n)]))
            self.face_plan = []
            if SPEC.get("face"):
                self.face = next(c for c in self.comps if c.get_name() == "Face")
                self.face_seq, self.face_plan = author_face(SPEC["face"])
            meta["clips"] = {name: {"frames": len(times), "times": times} for name, _, times in self.plan}
        save_meta()
        self.ci, self.k = 0, 0
        self.stand_positions = None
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
            if SPEC.get("ref_pass"):                              # skeleton pass A: the rest pose, then done
                read_mesh(self.body)                              # forces the pose evaluation
                self.write_ref()
                self.finish()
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
                if self.face_plan:
                    self.face.set_animation_mode(unreal.AnimationMode.ANIMATION_SINGLE_NODE)
                    self.face.set_animation(self.face_seq)
                    self.face.set_play_rate(0.0)
                    self.fi, self.state, self.wait = 0, "face_set", 5
                    return
            self.state = "clip"
            return
        if self.state == "face_set":
            self._lod0()
            self.face.set_position(self.face_plan[self.fi][1], False)
            self.state, self.wait = "face_read", 6
            return
        if self.state == "face_read":
            d = os.path.join(OUT, "face")
            os.makedirs(d, exist_ok=True)
            flat, _ = read_mesh(self.face)
            if len(flat) // 3 != meta["vertices"]["Face"]:
                raise RuntimeError("face shapes: vertex count differs from the rest capture")
            flat.tofile(open(os.path.join(d, f"{self.face_plan[self.fi][0]}.f32"), "wb"))
            self.fi += 1
            self.state = "face_set"
            if self.fi >= len(self.face_plan):
                self.face.set_position(0.0, False)
                meta["face_shapes"] = [n for n, _ in self.face_plan]
                log(f"face shapes {meta['face_shapes']}")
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
                if self.fix_stand():                              # pelvis re-authored: pose and read again
                    self.plan[self.ci] = ("skeleton", self.idle, times)
                    self.state, self.wait = "clip", WAIT_TICKS
                    return
                self.write_skeleton(self.idle)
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

    def write_ref(self):
        """Pass A: rest-pose world transforms of ref_joints (+ parents), the idle's local rotations of local_tracks
        (every anim key) and, optionally, the rest-pose surfaces (body and outfit, for body-aware pose targets)."""
        idle = safe_load(SPEC["idle"])
        names = SPEC["ref_joints"]
        rate = float(SPEC.get("anim_fps", 30.0))
        n = int(idle.get_editor_property("number_of_sampled_keys"))
        idle_local = {}
        for j in SPEC.get("local_tracks", []):
            rows = []
            for k in range(n):
                q = unreal.AnimationLibrary.get_bone_pose_for_time(idle, j, k / rate, False).rotation
                rows.append([q.x, q.y, q.z, q.w])
            idle_local[j] = rows
        out = {"ref_world": read_joints(self.body, names),
               "parents": {j: str(self.body.get_parent_bone(j)) for j in names},
               "idle_local": idle_local, "idle_keys": n, "anim_fps": rate, "idle": SPEC["idle"], "meshes": {}}
        if SPEC.get("ref_meshes"):
            d = os.path.join(OUT, "ref_mesh")
            os.makedirs(d, exist_ok=True)
            for c in self.recorded:
                flat, _ = read_mesh(c)
                flat.tofile(open(os.path.join(d, f"{c.get_name()}.f32"), "wb"))
                out["meshes"][c.get_name()] = len(flat) // 3
            face = next((c for c in self.comps if c.get_name() == "Face"), None)
            if face is not None:                                  # head surface for hands on the head (head_contact.py)
                read_mesh(face)[0].tofile(open(os.path.join(d, "Face.f32"), "wb"))
        json.dump(out, open(os.path.join(OUT, "skeleton_ref.json"), "w"))
        if SPEC.get("walk_src"):
            anim = safe_load(SPEC["walk_src"]["anim"])
            m = int(anim.get_editor_property("number_of_sampled_keys"))
            local = {}
            for j in SPEC["walk_src"]["joints"]:
                ts = [unreal.AnimationLibrary.get_bone_pose_for_time(anim, j, k / rate, False) for k in range(m)]
                local[j] = [[t.translation.x, t.translation.y, t.translation.z,
                             t.rotation.x, t.rotation.y, t.rotation.z, t.rotation.w] for t in ts]
            json.dump({"keys": m, "length": anim.get_play_length(), "local": local},
                      open(os.path.join(OUT, "walk_src.json"), "w"))
        log(f"rest pose: {len(names)} joints, idle {n} keys, meshes {out['meshes']}")

    def fix_stand(self):
        """Pass B: the stand's pelvis translation is retargeted by Unreal (scaled to this body), so the authored rest
        value lands too high or low. Measure the pelvis in root space and re-author with the value scaled per axis
        until it is within 0.2 cm of `pelvis_rel` (the rest pose). -> True when re-authored."""
        fix = SPEC.get("stand_fix")
        if not fix:
            return False
        w = read_joints(self.body, ["root", "pelvis"])
        rq = unreal.Quat(*w["root"][3:])
        d = unreal.Vector(*[w["pelvis"][i] - w["root"][i] for i in range(3)])
        got = rq.unrotate_vector(d)
        got = [got.x, got.y, got.z]
        want = fix["pelvis_rel"]
        spec = SPEC["author"][SPEC["idle_author"]]
        pos = spec["positions"]["pelvis"]
        err = max(abs(g - t) for g, t in zip(got, want))
        rounds = meta.setdefault("stand_fix", [])                 # every measurement (also the loop guard)
        rounds.append({"got": got, "authored": list(pos), "error_cm": round(err, 3)})
        log(f"stand pelvis round {len(rounds) - 1}: root-space {[round(v, 2) for v in got]} want "
            f"{[round(v, 2) for v in want]} (authored {[round(v, 2) for v in pos]}, error {err:.2f} cm)")
        self.stand_positions = {"pelvis": pos}
        if err < 0.2 or len(rounds) > 3:
            meta["stand_pelvis_error_cm"] = round(err, 3)
            return False
        new = [p * t / g if abs(g) > 1.0 and abs(p) > 1.0 else p + (t - g) for p, g, t in zip(pos, got, want)]
        spec["positions"]["pelvis"] = [round(v, 4) for v in new]
        write_tracks(SPEC["idle_author"], self.idle, spec, bones=["pelvis"])    # in place (the body plays it)
        return True

    def write_skeleton(self, idle):
        names = SPEC["ik_joints"]
        rate = float(SPEC.get("anim_fps", 30.0))
        n = int(idle.get_editor_property("number_of_sampled_keys"))
        world = read_joints(self.body, names)
        read_mesh(self.body)[0].tofile(open(os.path.join(OUT, "stand_body.f32"), "wb"))      # the hands' vertices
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
                   "anim_fps": rate, "idle": SPEC.get("idle_dest") or SPEC["idle"],
                   "stand_positions": self.stand_positions}, open(os.path.join(OUT, "skeleton.json"), "w"))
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
