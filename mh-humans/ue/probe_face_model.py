"""Probe the MetaHuman face model (UnrealEditor-Cmd): coefficient layout of a NEW character (factory default, no
preset) and the spread of the coefficients over the engine's characters (scale of the model only). -> $MH_OUT json"""

import json
import os

import unreal

sub = unreal.get_editor_subsystem(unreal.MetaHumanCharacterEditorSubsystem)
tools = unreal.AssetToolsHelpers.get_asset_tools()
eal = unreal.EditorAssetLibrary
path = "/Game/MHProbe/ProbeNew"
if eal.does_asset_exist(path):
    eal.delete_asset(path)
new = tools.create_asset(asset_name="ProbeNew", package_path="/Game/MHProbe", asset_class=unreal.MetaHumanCharacter,
                         factory=unreal.new_object(type=unreal.MetaHumanCharacterFactoryNew))
out = {}
sub.try_add_object_to_edit(new)
c = list(sub.get_face_model_coefficients(new))
out["new"] = {"coefficients": c,
              "constraints": {str(k.name): [round(k.target_measurement, 3), round(k.min_measurement, 3),
                                            round(k.max_measurement, 3)] for k in sub.get_body_constraints(new)},
              "skin": {f: getattr(new.skin_settings.skin, f) for f in ("u", "v", "body_texture_index",
                                                                         "face_texture_index", "roughness")},
              "n_landmarks": len(sub.get_face_landmarks(new))}
try:
    eyes = new.eyes_settings
    out["new"]["eyes_fields"] = [f for f in dir(eyes) if not f.startswith("_")][:40]
except Exception as e:
    out["new"]["eyes_error"] = repr(e)
sub.remove_object_to_edit(new)
names = ["Ada", "Aera", "Aoi", "Asha", "Bo", "Bruce", "Cameron", "Celeste", "Dominic", "Etta", "Grace", "Isaiah",
         "Jelena", "Jorge", "Kelvin", "Lani", "Lorenzo", "Mateo", "Mikel", "Omari", "Orlando", "Sook-ja", "Sunita",
         "Trey", "Tuya", "Victor", "Vivian", "Walter", "Zuri"]
out["population"] = {}
for n in names:
    a = unreal.load_asset(f"/MetaHumanCharacter/Optional/Presets/{n}.{n}")
    if sub.try_add_object_to_edit(a):
        out["population"][n] = list(sub.get_face_model_coefficients(a))
        sub.remove_object_to_edit(a)
eal.delete_asset(path)
json.dump(out, open(os.environ["MH_OUT"], "w"))
