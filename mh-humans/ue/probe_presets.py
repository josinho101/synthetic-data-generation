"""List the MetaHuman Creator presets (UnrealEditor-Cmd): body constraint values + ranges, skin settings, wardrobe.
Writes $MH_OUT (json). Used to build configs/presets.yaml."""

import json
import os

import unreal

NAMES = ["Ada", "Aera", "Aoi", "Asha", "Bo", "Bruce", "Cameron", "Celeste", "Dominic", "Etta", "Grace", "Isaiah",
         "Jelena", "Jorge", "Kelvin", "Lani", "Lorenzo", "Mateo", "Mikel", "Omari", "Orlando", "Sook-ja", "Sunita",
         "Trey", "Tuya", "Victor", "Vivian", "Walter", "Zuri"]
sub = unreal.get_editor_subsystem(unreal.MetaHumanCharacterEditorSubsystem)
out = {}
for n in NAMES:
    a = unreal.load_asset(f"/MetaHumanCharacter/Optional/Presets/{n}.{n}")
    info = {}
    try:
        sk = a.skin_settings.skin
        info["skin"] = {"u": round(sk.u, 4), "v": round(sk.v, 4), "body_texture_index": sk.body_texture_index,
                        "face_texture_index": sk.face_texture_index, "roughness": round(sk.roughness, 3)}
    except Exception as e:
        info["skin_error"] = repr(e)
    try:
        if sub.try_add_object_to_edit(a):
            info["constraints"] = {str(c.name): [round(c.target_measurement, 3), round(c.min_measurement, 3),
                                                 round(c.max_measurement, 3)] for c in sub.get_body_constraints(a)}
            sub.remove_object_to_edit(a)
    except Exception as e:
        info["constraint_error"] = repr(e)
    try:
        coll = a.internal_collection
        info["wardrobe"] = [str(k) for k in coll.get_items().keys()] if hasattr(coll, "get_items") else None
    except Exception as e:
        info["wardrobe_error"] = repr(e)
    out[n] = info
with open(os.environ["MH_OUT"], "w") as f:
    json.dump(out, f, indent=1)
