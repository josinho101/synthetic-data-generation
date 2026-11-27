"""Identity -> parametric MetaHuman spec (no preset) and the face prior (no Unreal needed)."""

from pathlib import Path

import numpy as np
import pytest

from mh_humans.config import load_config
from mh_humans.face import load_model, sample_face
from mh_humans.mapping import metahuman_spec, pool_items


@pytest.fixture(scope="module")
def cfg():
    return load_config()


def identity(**kw):
    base = {"id": "H0001", "seed": 1234, "sex": "female", "ethnicity": "east_asian", "age_years": 40,
            "somatotype": "mesomorph", "target_height_cm": 160.0, "clothing_variant": "top_and_jeans",
            "macros": {"weight": 0.5, "muscle": 0.5}, "skin": {"tone_mst": 3},
            "hair": {"style": "ponytail01", "color": "black"}}
    base.update(kw)
    return base


def test_no_preset_and_deterministic(cfg):
    a, b = metahuman_spec(identity(), cfg), metahuman_spec(identity(), cfg)
    assert a["preset"] is None and "presets" not in cfg["metahuman"]
    assert a == b
    c = metahuman_spec(identity(seed=99), cfg)
    assert c["face_coefficients"] != a["face_coefficients"]


def test_face_layout_kept():
    m = load_model()
    x, info = sample_face("male", 5, {})
    neutral = np.array(m["neutral"])
    x = np.array(x)
    assert len(x) == len(neutral) and x[0] == neutral[0]
    for i, k in m["layout"]["patches"]:
        assert x[i + 8] == k                                   # coefficient counts untouched
        assert abs(np.linalg.norm(x[i:i + 4]) - 1) < 1e-9      # unit quaternion
    assert info["sex_prior"] == "male"


def test_body_constraints_and_skin(cfg):
    s = metahuman_spec(identity(target_height_cm=170.0, macros={"weight": 1.0, "muscle": 0.0}), cfg)
    ratio = cfg["metahuman"]["body"]["height_constraint_ratio"]
    assert s["body"]["Height"] == pytest.approx(170.0 / ratio, abs=0.01)
    assert s["body"]["Muscularity"] < 0
    heavy = metahuman_spec(identity(macros={"weight": 1.0, "muscle": 0.5}), cfg)
    light = metahuman_spec(identity(macros={"weight": 0.0, "muscle": 0.5}), cfg)
    assert heavy["target_bmi"] > light["target_bmi"] and heavy["body"]["Fat"] > light["body"]["Fat"]
    lo, hi = cfg["metahuman"]["body"]["masculine_feminine"]["female"]
    assert lo <= s["body"]["Masculine/Feminine"] <= hi
    m = metahuman_spec(identity(sex="male"), cfg)
    assert m["body"]["Masculine/Feminine"] < 0
    dark = metahuman_spec(identity(skin={"tone_mst": 10}), cfg)
    light = metahuman_spec(identity(skin={"tone_mst": 1}), cfg)
    assert dark["skin"]["u"] > light["skin"]["u"]


def test_outfit_and_grooms_per_sex(cfg):
    for sex in ("female", "male"):
        s = metahuman_spec(identity(sex=sex), cfg)
        assert s["outfit"] in [o["item"] for o in cfg["wardrobe"]["outfits"][sex]]
        assert s["hair"].startswith(cfg["metahuman"]["groom_root"])
        assert len(s["hair_rgb"]) == 3


ENGINE_GROOMS = Path("/home/gehc-1/UnrealEngine/UE_5.8/Engine/Plugins/MetaHuman/MetaHumanCharacter/Content/"
                     "Optional/Grooms/Bindings")


def _hair_pools(cfg):
    return {sex: {i for pool in styles.values() for i in pool_items(pool)[0]}
            for sex, styles in cfg["metahuman"]["hair_styles"].items()}


def test_hair_items_are_sex_specific(cfg):
    pools = _hair_pools(cfg)
    assert not (pools["male"] & pools["female"])
    bald = set(cfg["metahuman"]["balding"]["items"])
    assert not (bald & pools["female"])
    for sex in ("female", "male"):
        for style in ("short01", "short02", "short04", "afro01", "long01", "ponytail01", "braid01", "unknown"):
            for seed in range(5):
                s = metahuman_spec(identity(sex=sex, seed=seed, age_years=70, hair={"style": style}), cfg)
                assert s["hair_item"] in pools[sex] | (bald if sex == "male" else set())


def test_facial_hair_men_only_random(cfg):
    women = [metahuman_spec(identity(sex="female", seed=k), cfg, with_face=False) for k in range(200)]
    assert all(w["beard"] is None and w["mustache"] is None and w["facial_hair_kind"] is None for w in women)
    men = [metahuman_spec(identity(sex="male", seed=k, age_years=30), cfg, with_face=False) for k in range(400)]
    rate = np.mean([m["facial_hair_kind"] is not None for m in men])
    assert 0.32 < rate < 0.48                                   # base probability 0.4 at age 30
    assert all((m["beard"] or m["mustache"]) for m in men if m["facial_hair_kind"])
    assert len({m["facial_hair_kind"] for m in men if m["facial_hair_kind"]}) == len(cfg["metahuman"]["facial_hair"]["kinds"])
    # facial hair has its own random stream: everything else of a seed is unchanged
    a = metahuman_spec(identity(sex="male", seed=3), cfg, with_face=False)
    b = metahuman_spec(identity(sex="male", seed=3), cfg, with_face=False)
    assert a == b


# removed by the user on 2026-11-26 (never drawn)
EXCLUDED_HAIR = {"WI_Hair_M_TwistedBraids", "WI_Hair_S_Cornrows", "WI_Hair_L_MessyClumps", "WI_Hair_L_AfroCurly"}


def test_excluded_hair_never_used(cfg):
    assert not set().union(*_hair_pools(cfg).values()) & EXCLUDED_HAIR


def test_female_face_stays_female_side():
    m = load_model()
    f, ma = np.array(m["sex"]["female"]["mean"]), np.array(m["sex"]["male"]["mean"])
    u = (f - ma) / np.linalg.norm(f - ma)
    cfg = {"method": "pca", "shape_scale": 0.8, "per_sex": {"female": {"no_cross": True, "push": 0.2}}}
    for seed in range(20):
        x, _ = sample_face("female", seed, cfg)
        assert (np.array(x) - f) @ u > 0           # never towards the male mean (before symmetrise / renormalise)


@pytest.mark.skipif(not ENGINE_GROOMS.exists(), reason="Unreal Engine MetaHuman plugin not installed")
def test_all_groom_items_exist_and_all_hair_used(cfg):
    mh = cfg["metahuman"]
    installed = {p.stem for p in (ENGINE_GROOMS / "Hair").glob("WI_*.uasset")}
    used = set().union(*_hair_pools(cfg).values(), mh["balding"]["items"])
    assert used == installed - EXCLUDED_HAIR
    beards = {p.stem for p in (ENGINE_GROOMS / "Beards").glob("WI_*.uasset")}
    mustaches = {p.stem for p in (ENGINE_GROOMS / "Mustaches").glob("WI_*.uasset")}
    for pool in mh["facial_hair"]["pools"].values():
        assert set(i for i in pool.get("beard", []) if i) <= beards
        assert set(i for i in pool.get("mustache", []) if i) <= mustaches
    for sex in ("female", "male"):
        assert set(mh["eyebrows"][sex]) <= {p.stem for p in (ENGINE_GROOMS / "Eyebrows").glob("WI_*.uasset")}


def test_unusual_hair_is_rare(cfg):
    rare = {"WI_Hair_M_FauxMohawk", "WI_Hair_M_Mohawk", "WI_Hair_S_PulledBack", "WI_Hair_S_SweptUp", "WI_Hair_S_Updo",
            "WI_Hair_S_UpdoBuns"}
    for sex, style, hi in (("male", "short02", 0.1), ("female", "ponytail01", 0.25)):
        picks = [metahuman_spec(identity(sex=sex, seed=k, age_years=30, hair={"style": style}), cfg,
                                with_face=False)["hair_item"] for k in range(400)]
        assert 0 < np.mean([p in rare for p in picks]) < hi, sex


def test_face_pca_symmetric_and_new():
    m = load_model()
    assert "pca" in m and m["mirror_pairs"]["pairs"]
    lay = m["layout"]["patches"]
    for seed in range(5):
        x, info = sample_face("female", seed, {"method": "pca", "shape_scale": 0.8, "symmetry": 1.0})
        x = np.array(x)
        assert info["method"] == "pca"
        for a, b in m["mirror_pairs"]["pairs"]:
            ta, tb = x[lay[a][0] + 5:lay[a][0] + 8], x[lay[b][0] + 5:lay[b][0] + 8]
            assert abs(ta[0] + tb[0]) < 1e-6 and np.allclose(ta[1:], tb[1:])   # left / right mirrored
        for i, k in lay:
            assert x[i + 8] == k


def test_face_texture_follows_age_and_sex(cfg):
    for k in range(300):
        f = metahuman_spec(identity(sex="female", seed=k, age_years=25), cfg, with_face=False)
        assert f["face_texture"]["Face Stubble"] == "None" and f["face_texture"]["Face Wrinkles"] == "Low"
        o = metahuman_spec(identity(sex="female", seed=k, age_years=58), cfg, with_face=False)
        assert o["face_texture"]["Face Stubble"] == "None"
    old = [metahuman_spec(identity(sex="male", seed=k, age_years=58), cfg, with_face=False)["face_texture"]
           for k in range(300)]
    assert {t["Face Wrinkles"] for t in old} == {"Low", "Medium", "High"}
    assert {t["Face Stubble"] for t in old} > {"None"}


def test_facial_hair_painted_and_garment_sets(cfg):
    mh = cfg["metahuman"]
    assert {"beard", "mustache"} <= set(mh["materials"]["skin_only_grooms"])
    sets = set(mh["garment_colors"]["sets"])
    assert len(sets) == 5
    seen = set()
    for k in range(200):
        g = metahuman_spec(identity(sex="male", seed=k), cfg, with_face=False)["garment_colors"]
        assert g["top"]["set"] == g["bottom"]["set"] in sets
        seen.add(g["top"]["set"])
    assert seen == sets


@pytest.mark.skipif(not ENGINE_GROOMS.exists(), reason="Unreal Engine MetaHuman plugin not installed")
def test_facial_hair_items_have_painted_version(cfg):
    assets = ENGINE_GROOMS.parent / "GroomAssets"
    for pool in cfg["metahuman"]["facial_hair"]["pools"].values():
        for slot, folder in (("beard", "Beards"), ("mustache", "Mustaches")):
            for item in pool.get(slot, []):
                if item:
                    d = assets / folder / item.replace("WI_", "")
                    assert any("baked" in p.name.lower() for p in d.iterdir()), item


def test_metahuman_weight_map_rules():
    from mh_humans.zanatomy import metahuman_bone
    cases = {"pelvis": "pelvis", "spine_03": "SPLIT", "neck_02": "SPLIT", "head": "skull",
             "clavicle_l": "clavicle_L", "clavicle_scap_r": "scapula_R", "spine_04_latissimus_l": "scapula_L",
             "upperarm_out_l": "humerus_L", "upperarm_twistCor_02_r": "humerus_R", "lowerarm_l": "ulna_L",
             "lowerarm_twist_01_l": "radius_L", "hand_r": "carpus_R", "thumb_01_l": "metacarpal1_L",
             "index_metacarpal_l": "metacarpal2_L", "index_02_dip_l": "middle_phalanx2_hand_L",
             "pinky_01_palm_r": "metacarpal5_R", "thigh_bck_lwr_l": "femur_L", "calf_knee_r": "tibia_R",
             "foot_l": "talus_L", "ball_r": "midfoot_R", "bigtoe_02_l": "distal_phalanx1_foot_L"}
    for leaf, bone in cases.items():
        path = ("root/pelvis/spine_01/spine_02/spine_03/spine_04/spine_05/neck_01/neck_02/head/" + leaf
                if leaf == "head" else leaf)
        assert metahuman_bone(leaf, path) == bone, leaf


def test_metahuman_weight_map_covers_skeleton():
    import glob
    from mh_humans.paths import use_mpfb
    from mh_humans.zanatomy import layer_config, metahuman_weight_map
    raws = sorted(glob.glob(str(Path(__file__).resolve().parents[2] / "output/humans/*/raw/*/geometry/*_Body.usda")))
    if not raws:
        pytest.skip("no MetaHuman Unreal export in output/humans")
    use_mpfb()
    from pxr import Usd, UsdSkel
    from sdg_humans.skeleton.zanatomy.reference import load, resolve_dir
    st = Usd.Stage.Open(raws[-1])
    joints = [str(j) for j in next(UsdSkel.Skeleton(p) for p in st.Traverse()
                                   if p.IsA(UsdSkel.Skeleton)).GetJointsAttr().Get()]
    wm = metahuman_weight_map(joints, load(str(resolve_dir(layer_config()))).names)
    assert not wm["unmapped"] and len(wm["weights"]) + len(wm["spine_split"]) == len(joints)
