"""Z-Anatomy fit: FK keeps joints connected under scaling, and fitting into the reference skin itself recovers the
reference skeleton. Needs torch + scipy and the reference package (scripts/build_zanatomy_reference.py)."""

import numpy as np
import pytest

from sdg_humans.skeleton.zanatomy.reference import check, load, resolve_dir

pytest.importorskip("torch")
pytest.importorskip("scipy")
REF_DIR = resolve_dir({})
pytestmark = pytest.mark.skipif(not check(REF_DIR)[0], reason="Z-Anatomy reference package not built")


@pytest.fixture(scope="module")
def ref():
    return load(str(REF_DIR))


def _ref_body(ref):
    V = ref.data["ref_skin"].astype(np.float64)
    F = ref.data["ref_skin_faces"]
    tris = np.concatenate([F[:, [0, 1, 2]], F[F[:, 3] >= 0][:, [0, 2, 3]]])
    return V, tris


def test_fit_into_reference_recovers_reference(ref):
    from sdg_humans.skeleton.zanatomy.fit import fit
    V, tris = _ref_body(ref)
    out = fit(ref, V, tris, bmi=23.5, cfg={"iters": 200})
    m = out["metrics"]
    # the reference skin meets the tissue depths only approximately (S4 fit), so ~9 mm is the floor here
    assert m["landmark_residual_mm"]["median"] < 12.0
    assert 0.9 < m["scale_rel_to_stature"]["length"][1] < 1.1
    assert m["lr_scale_diff_max"] < 0.05
    # joints connected: every child's head lies on its parent's scaled frame (FK attaches children there)
    W, S, parent = out["W"], out["S"], ref.parent
    M, Minv = ref.frames, np.linalg.inv(ref.frames)
    for i in range(1, len(parent)):
        p = parent[i]
        if p < 0:
            continue
        local = (Minv[p] @ M[i])[:3, 3] * S[p]
        assert np.allclose(W[p][:3, :3] @ local + W[p][:3, 3], W[i][:3, 3], atol=1e-6)


def test_tissue_depth_by_sex():
    from sdg_humans.skeleton.zanatomy.fit import tissue_depth_mm
    cfg = {"normal_bmi": 23.5, "tissue_by_sex": {
        "greater_trochanter": {"type": "bmi_linear", "female": [3.4795, -38.015], "male": [2.3415, -33.444],
                               "min_mm": 8.0},
        "iliac_crest": {"type": "offset", "female_mm": 13.0, "male_mm": 0.0, "min_age": 36}}}
    f = tissue_depth_mm("greater_trochanter_l", 30, 23.5, cfg, {"sex": "female"})
    m = tissue_depth_mm("greater_trochanter_r", 30, 23.5, cfg, {"sex": "male"})
    assert abs(f - 43.75) < 0.01 and abs(m - 21.58) < 0.01
    assert tissue_depth_mm("greater_trochanter_l", 30, 15.0, cfg, {"sex": "male"}) == 8.0      # floor
    assert tissue_depth_mm("greater_trochanter_l", 30, 23.5, cfg, None) == 30.0                # no sex: BMI scaling
    young = tissue_depth_mm("iliac_crest_l", 20, 23.5, cfg, {"sex": "female", "age_years": 25})
    older = tissue_depth_mm("iliac_crest_l", 20, 23.5, cfg, {"sex": "female", "age_years": 50})
    assert young == 20.0 and older == 33.0
    assert tissue_depth_mm("acromion_l", 6, 23.5, cfg, {"sex": "female"}) == 6.0


def test_fit_by_sex_reports_pelvis_qa(ref):
    from sdg_humans.skeleton.zanatomy.fit import fit
    V, tris = _ref_body(ref)
    cfg = {"iters": 160, "depth_bones": ["pelvis", "sacrum"], "tissue_by_sex": {
        "greater_trochanter": {"type": "bmi_linear", "female": [3.4795, -38.015], "male": [2.3415, -33.444]}}}
    out = fit(ref, V, tris, bmi=23.5, cfg=cfg, subject={"sex": "female", "age_years": 40})
    qa = out["metrics"]["qa"]
    assert set(qa["trochanter_tissue_mm"]) == {"l", "r"} and qa["trochanter_tissue_mm"]["l"]["target"] == 43.8
    assert "hip_width_vs_body_mm" in qa and "greater_trochanter_l" in qa["pelvic_landmark_residual_mm"]
    assert out["metrics"]["tissue_by_sex"] == "female"


def test_harrington_width_pulls_the_hip_joints(ref):
    from sdg_humans.skeleton.zanatomy.fit import fit, harrington_width
    mid, off = harrington_width((0.12, -0.1, 1.0), (-0.12, -0.1, 1.0))
    assert mid == 0.0 and abs(off - (0.33 * 0.24 + 0.0073)) < 1e-12
    V, tris = _ref_body(ref)
    names = [str(n) for n in ref.data["point_names"]]
    base = fit(ref, V, tris, bmi=23.5, cfg={"iters": 160})
    width0 = base["points"]["hip_l"][0] - base["points"]["hip_r"][0]
    # ASIS placed so that Harrington asks for hip joints 2 cm wider than the unconstrained fit
    pw = ((width0 + 0.02) / 2 - 0.0073) / 0.33
    subject = {"asis_l": (pw / 2, -0.1, 1.0), "asis_r": (-pw / 2, -0.1, 1.0)}
    out = fit(ref, V, tris, bmi=23.5, cfg={"iters": 160, "hip_centre": {"weight": 5.0}}, subject=subject)
    width1 = out["points"]["hip_l"][0] - out["points"]["hip_r"][0]
    assert width1 - width0 > 0.01                                       # moved most of the way to the target
    assert abs(out["metrics"]["qa"]["hip_width_vs_harrington_mm"]) < abs(width0 - (width0 + 0.02)) * 1e3
    assert "hip_l" in names
