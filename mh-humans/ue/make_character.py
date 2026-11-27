"""Make one MetaHuman in a single windowless editor session (UnrealEditor-Cmd -EnablePlugins=USDImporter).

new character (MH_PRESET=none, parametric) or a preset copy -> face coefficients -> body constraints -> skin -> auto-rig (cloud, joints only) -> texture sources (cloud) -> wardrobe
(outfit / hair / eyebrows) -> Optimized assembly -> exports:
  <MH_OUT>/dcc/<name>/Maps/*.png         skin / eye / teeth / lash maps (DCC export)
  <MH_OUT>/geometry/<name>_{Body,Head}.usda
  <MH_OUT>/assembly/<mesh>.usda          outfit skeletal mesh(es), groom card LOD0 meshes
  <MH_OUT>/textures/<texture>.png        every texture used by the outfit / groom materials
  <MH_OUT>/make_report.json              steps, timings, wardrobe, material slots -> textures + parameters

Environment (all optional except MH_OUT):
  MH_OUT        output folder
  MH_NAME       character asset name (default MH_Test)          MH_PACKAGE  project folder (default /Game/MHChars)
  MH_PRESET     "none" (default): a NEW default character; or a preset in /MetaHumanCharacter/Optional/Presets
  MH_FACE_FILE  JSON list: face model coefficients (mh_humans/face.py) set before rigging
  MH_BODY       JSON {constraint name: target cm}, e.g. {"Height": 165}
  MH_OUTFIT     wardrobe item path (default the engine's WI_DefaultGarment) or "none"
  MH_HAIR       wardrobe item path or "none"                     MH_EYEBROWS wardrobe item path or "none"
  MH_BEARD / MH_MUSTACHE / MH_PEACHFUZZ  facial hair wardrobe item paths (slots Beard / Mustache / Peachfuzz)
  MH_TEXTURE_RES  skin texture source resolution requested from the cloud: 2048 (default) / 4096 / 8192
  MH_OUTFIT_COLORS  JSON {parameter name: [r, g, b]} applied to the outfit instance parameters
  MH_SKIN       JSON {"u": 0..1, "v": 0..1, ...} skin settings (set before rigging: a rig locks the materials)
  MH_EYES       JSON {"tint": [r, g, b] linear, "saturation": s} iris colour of both eyes
"""

import json
import re
import os
import time
import traceback

import unreal

OUT = os.environ["MH_OUT"]
NAME = os.environ.get("MH_NAME", "MH_Test")
PACKAGE = os.environ.get("MH_PACKAGE", "/Game/MHChars")
PRESET = os.environ.get("MH_PRESET", "none")
FACE_FILE = os.environ.get("MH_FACE_FILE", "")
BODY = json.loads(os.environ.get("MH_BODY", "{}"))
OPT = "/MetaHumanCharacter/Optional"
WARDROBE = {
    "Outfits": os.environ.get("MH_OUTFIT", f"{OPT}/Clothing/WI_DefaultGarment.WI_DefaultGarment"),
    "Hair": os.environ.get("MH_HAIR", f"{OPT}/Grooms/Bindings/Hair/WI_Hair_S_LowPonytail.WI_Hair_S_LowPonytail"),
    "Eyebrows": os.environ.get("MH_EYEBROWS",
                               f"{OPT}/Grooms/Bindings/Eyebrows/WI_Eyebrows_M_Natural.WI_Eyebrows_M_Natural"),
    "Beard": os.environ.get("MH_BEARD", "none"),
    "Mustache": os.environ.get("MH_MUSTACHE", "none"),
    "Peachfuzz": os.environ.get("MH_PEACHFUZZ", "none"),
}
GROOM_FOLDERS = {"Hair": "Hair", "Eyebrows": "Eyebrows", "Beard": "Beards", "Mustache": "Mustaches",
                 "Peachfuzz": "Peachfuzz"}   # GroomAssets/<folder>/<groom>
TEXTURE_RES = int(os.environ.get("MH_TEXTURE_RES", "2048"))
OUTFIT_COLORS = json.loads(os.environ.get("MH_OUTFIT_COLORS", "{}"))
SKIN = json.loads(os.environ.get("MH_SKIN", "{}"))
EYES = json.loads(os.environ.get("MH_EYES", "{}"))
BUILD = f"{PACKAGE}/Build"
report = {"name": NAME, "preset": PRESET, "body_targets": BODY, "skin_targets": SKIN, "wardrobe": WARDROBE,
          "steps": {}, "ok": False}


def step(name, fn):
    t0 = time.time()
    try:
        result = fn()
        report["steps"][name] = {"ok": True, "s": round(time.time() - t0, 1)}
        unreal.log(f"[mh-make] {name}: ok ({time.time() - t0:.1f}s)")
        return result
    except Exception as exc:
        report["steps"][name] = {"ok": False, "s": round(time.time() - t0, 1), "error": repr(exc),
                                 "trace": traceback.format_exc()}
        unreal.log_error(f"[mh-make] {name}: {exc!r}")
        return None


def export_task(obj, filename):
    os.makedirs(os.path.dirname(filename), exist_ok=True)
    task = unreal.AssetExportTask()
    task.object, task.filename = obj, filename
    task.automated, task.prompt, task.replace_identical = True, False, True
    return bool(unreal.Exporter.run_asset_export_task(task)) and os.path.exists(filename)


def constraints_map(sub, character):
    return {str(c.name): c for c in sub.get_body_constraints(character)}


def material_info(mat):
    """Textures used by a material (exported as PNG) + its vector / scalar parameters."""
    info = {"material": mat.get_path_name() if mat else None, "textures": {}, "vectors": {}, "scalars": {}}
    if mat is None:
        return info
    lib = unreal.MaterialEditingLibrary

    def add_texture(tex, param=None):
        if not isinstance(tex, unreal.Texture2D):
            return
        fn = os.path.join(OUT, "textures", f"{tex.get_name()}.png")
        if not os.path.exists(fn):
            export_task(tex, fn)
        info["textures"][tex.get_name()] = {"file": f"textures/{tex.get_name()}.png", "srgb": bool(tex.srgb),
                                            "parameter": param}

    if isinstance(mat, unreal.MaterialInstance):
        # instance texture parameters first (the per-garment maps), then the parent material's own textures
        for p in lib.get_texture_parameter_names(mat):
            add_texture(lib.get_material_instance_texture_parameter_value(mat, p), str(p))
        base = mat.get_base_material()
    else:
        base = mat
    if isinstance(base, unreal.Material):
        for tex in lib.get_used_textures(base):
            if tex.get_name() not in info["textures"]:
                add_texture(tex)
    if isinstance(mat, unreal.MaterialInstance):
        for p in lib.get_vector_parameter_names(mat):
            c = lib.get_material_instance_vector_parameter_value(mat, p)
            info["vectors"][str(p)] = [round(c.r, 4), round(c.g, 4), round(c.b, 4), round(c.a, 4)]
        for p in lib.get_scalar_parameter_names(mat):
            info["scalars"][str(p)] = round(lib.get_material_instance_scalar_parameter_value(mat, p), 4)
    return info


def main():
    os.makedirs(OUT, exist_ok=True)
    eal = unreal.EditorAssetLibrary
    dest = f"{PACKAGE}/{NAME}"
    if eal.does_asset_exist(dest):
        eal.delete_asset(dest)
    if PRESET and PRESET.lower() != "none":
        character = step("duplicate_preset", lambda: eal.duplicate_asset(f"{OPT}/Presets/{PRESET}", dest))
    else:
        tools = unreal.AssetToolsHelpers.get_asset_tools()
        character = step("create_character", lambda: tools.create_asset(
            asset_name=NAME, package_path=PACKAGE, asset_class=unreal.MetaHumanCharacter,
            factory=unreal.new_object(type=unreal.MetaHumanCharacterFactoryNew)))
    if character is None:
        raise RuntimeError(f"cannot create the character ({PRESET})")
    sub = unreal.get_editor_subsystem(unreal.MetaHumanCharacterEditorSubsystem)
    if not sub.try_add_object_to_edit(character):
        raise RuntimeError("try_add_object_to_edit failed")
    try:
        if FACE_FILE:
            def face():
                coeffs = json.loads(open(FACE_FILE).read())
                current = list(sub.get_face_model_coefficients(character))
                if len(current) != len(coeffs):
                    raise RuntimeError(f"face model has {len(current)} coefficients, file {len(coeffs)}")
                sub.set_face_model_coefficients(character=character, coefficients=[float(c) for c in coeffs])
                sub.commit_face_state(character=character)
                after = list(sub.get_face_model_coefficients(character))
                return max(abs(a - b) for a, b in zip(after, coeffs))
            report["face_set_max_abs_diff"] = step("face_coefficients", face)

        cmap = constraints_map(sub, character)
        report["preset_measurements"] = {k: round(c.target_measurement, 2) for k, c in cmap.items()}
        if BODY:
            def body():
                for k, v in BODY.items():
                    cmap[k].is_active = True
                    cmap[k].target_measurement = float(v)
                sub.set_body_constraints(character, list(cmap.values()))
                sub.commit_body_state(character)
            step("body_constraints", body)
            report["final_measurements"] = {k: round(c.target_measurement, 2)
                                            for k, c in constraints_map(sub, character).items()}

        if SKIN or TEXTURE_RES != 2048:
            def skin():
                settings = character.skin_settings
                for k, v in SKIN.items():
                    setattr(settings.skin, k, int(v) if k.endswith("_index") else float(v))
                if TEXTURE_RES != 2048:
                    enum = unreal.RequestTextureResolution
                    val = next(getattr(enum, n) for n in (f"RES{TEXTURE_RES // 1024}K", f"RES_{TEXTURE_RES // 1024}K")
                               if hasattr(enum, n))
                    res = settings.desired_texture_sources_resolutions
                    for f in ("face_albedo", "face_normal", "face_cavity", "body_albedo",
                              "body_normal", "body_cavity", "body_masks"):
                        setattr(res, f, val)
                    # animated wrinkle maps (CM / WM1-3) are only used by facial expressions, which the pipeline
                    # does not export: keep them at the engine minimum (2K) to save download / compression time
                    res.face_animated_maps = next(getattr(enum, n) for n in ("RES2K", "RES_2K") if hasattr(enum, n))
                    settings.desired_texture_sources_resolutions = res
                    report["texture_res"] = TEXTURE_RES
                sub.commit_skin_settings(character, settings)
                return {k: getattr(character.skin_settings.skin, k) for k in SKIN}
            report["skin_result"] = step("skin", skin)

        if EYES:
            def eyes():
                settings = character.eyes_settings
                for side in ("eye_left", "eye_right"):
                    eye = getattr(settings, side)
                    iris = eye.iris
                    r, g, b = EYES["tint"]
                    iris.global_tint = unreal.LinearColor(r, g, b, 1.0)
                    if "saturation" in EYES:
                        iris.global_saturation = float(EYES["saturation"])
                    eye.iris = iris
                    setattr(settings, side, eye)
                sub.commit_eyes_settings(character, settings)
                t = character.eyes_settings.eye_left.iris.global_tint
                return [round(t.r, 4), round(t.g, 4), round(t.b, 4)]
            report["eyes_result"] = step("eyes", eyes)

        def rig():
            p = unreal.MetaHumanCharacterAutoRiggingRequestParams()
            p.blocking, p.report_progress = True, False
            p.rig_type = unreal.MetaHumanRigType.JOINTS_ONLY
            sub.request_auto_rigging(character, p)

        def textures():
            p = unreal.MetaHumanCharacterTextureRequestParams()
            p.blocking, p.report_progress = True, False
            sub.request_texture_sources(character, p)

        step("auto_rig", rig)
        step("texture_sources", textures)

        coll = character.internal_collection
        keys = {}
        for slot, path in WARDROBE.items():
            if not path or path.lower() == "none":
                continue
            def add(slot=slot, path=path):
                item = unreal.load_asset(path)
                if item is None:
                    raise RuntimeError(f"wardrobe item not found: {path}")
                key = coll.try_add_item_from_wardrobe_item(slot, item)
                coll.default_instance.try_add_slot_selection(
                    unreal.MetaHumanPipelineSlotSelection(slot_name=slot, selected_item=key))
                return key
            keys[slot] = step(f"wardrobe:{slot}", add)

        step("assemble_for_preview", lambda: sub.assemble_for_preview(character=character))
        if keys.get("Outfits") is not None:
            def outfit_params():
                ps = coll.default_instance.get_instance_parameters(
                    item_path=unreal.MetaHumanPaletteItemPath(item_key=keys["Outfits"]))
                names = [str(p.name) for p in ps]
                for p in ps:
                    if str(p.name) in OUTFIT_COLORS:
                        r, g, b = OUTFIT_COLORS[str(p.name)]
                        p.set_color(value=unreal.LinearColor(r, g, b, 1.0))
                return names
            report["outfit_parameters"] = step("outfit_parameters", outfit_params)

        def build():
            p = unreal.MetaHumanCharacterEditorBuildParameters()
            p.pipeline_type = unreal.MetaHumanDefaultPipelineType.OPTIMIZED
            p.pipeline_quality = unreal.MetaHumanQualityLevel.HIGH
            p.absolute_build_path = BUILD
            p.common_folder_path = BUILD + "/Common"
            p.enable_wardrobe_item_validation = False
            sub.build_meta_human(character=character, params=p)

        step("build_meta_human", build)
        # the build (Blueprint, meshes, AnimBPs) is saved so the Unreal bake (ue/bake_clips.py) can spawn it later
        # without rebuilding (~4 min); it is overwritten by the next build of the same name
        step("save_build", lambda: [eal.save_directory(f"{BUILD}/{d}", only_if_is_dirty=False, recursive=True)
                                    for d in (NAME, "Common")])

        lib = unreal.MetaHumanCharacterExportBlueprintLibrary

        def dcc():
            p = unreal.MetaHumanDCCExportParams()
            p.external_path = os.path.join(OUT, "dcc")
            p.bake_make_up, p.compress_in_zip_file = True, False
            lib.export_dcc(character, p)

        def geo():
            p = unreal.MetaHumanGeometryExportParams()
            p.project_path = f"{PACKAGE}/Geometry/{NAME}"
            p.head_skeletal_mesh = p.body_skeletal_mesh = True
            p.full_body_skeletal_mesh = False
            p.overwrite_existing_assets = True
            lib.export_geometry(character, p)

        step("export_dcc", dcc)
        step("export_geometry", geo)
    finally:
        if sub.is_object_added_for_editing(character):
            sub.remove_object_to_edit(character)
    step("save", lambda: eal.save_loaded_asset(character, only_if_is_dirty=False))

    reg = unreal.AssetRegistryHelpers.get_asset_registry()
    meshes = {}
    for a in reg.get_assets_by_path(f"{PACKAGE}/Geometry/{NAME}", recursive=True):
        if str(a.asset_class_path.asset_name) == "SkeletalMesh":
            obj = a.get_asset()
            suffix = "Head" if obj.get_name().endswith("_Head") else "Body" if obj.get_name().endswith("_Body") else None
            if suffix:
                ok = step(f"usd:geometry_{suffix}",
                          lambda: export_task(obj, os.path.join(OUT, "geometry", f"{NAME}_{suffix}.usda")))
                meshes[f"geometry/{NAME}_{suffix}.usda"] = {"kind": suffix.lower(), "usd": ok}
    for a in reg.get_assets_by_path(f"{BUILD}/{NAME}", recursive=True):
        cls = str(a.asset_class_path.asset_name)
        pkg = str(a.package_name)
        obj = None
        if cls == "SkeletalMesh" and "/Clothing/" in pkg:
            kind = "outfit"
        elif cls == "StaticMesh" and "/Grooms/" in pkg and re.search(r"_Cards?Mesh_Group\d+_LOD0$", pkg):
            # every card group (long hairstyles split front / back into Group0 / Group1)
            kind = "groom_cards"
        else:
            continue
        obj = a.get_asset()
        mname = obj.get_name()
        rel = f"assembly/{mname}.usda"
        ok = step(f"usd:{mname}", lambda: export_task(obj, os.path.join(OUT, rel)))
        if kind == "outfit":
            slots = [{"slot": str(m.material_slot_name), **material_info(m.material_interface)} for m in obj.materials]
        else:
            slots = [{"slot": str(m.material_slot_name), **material_info(m.material_interface)}
                     for m in obj.static_materials]
        meshes[rel] = {"kind": kind, "package": pkg, "usd": ok, "material_slots": slots}
    # groom card atlases: textures of the groom asset folder (cards materials sample them via the groom)
    for slot, gfolder in GROOM_FOLDERS.items():
        path = WARDROBE.get(slot)
        if not path or path.lower() == "none":
            continue
        groom = path.split("/")[-1].split(".")[0].replace("WI_", "")
        folder = f"{OPT}/Grooms/GroomAssets/{gfolder}/{groom}"
        atlases = {}
        for a in reg.get_assets_by_path(folder, recursive=True):
            if str(a.asset_class_path.asset_name) == "Texture2D":
                tex = a.get_asset()
                fn = os.path.join(OUT, "textures", f"{tex.get_name()}.png")
                if step(f"png:{tex.get_name()}", lambda: export_task(tex, fn)):
                    atlases[tex.get_name()] = f"textures/{tex.get_name()}.png"
        report.setdefault("groom_atlases", {})[slot] = {"groom": groom, "textures": atlases}
    report["meshes"] = meshes
    report["ok"] = all(s["ok"] for s in report["steps"].values())


try:
    main()
except Exception as exc:
    report["fatal"] = repr(exc)
    report["trace"] = traceback.format_exc()
    unreal.log_error(f"[mh-make] fatal: {exc!r}")
finally:
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "make_report.json"), "w") as f:
        json.dump(report, f, indent=2)
