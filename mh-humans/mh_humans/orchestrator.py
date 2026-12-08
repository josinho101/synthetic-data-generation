"""Build humans: spec -> Unreal (make_character) -> compose USD -> [anatomy, landmarks: later steps] -> validate
-> metadata -> results.json (mpfb-humans run layout, read by sdg via --humans-root)."""

import json
import logging
import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
import time
from datetime import datetime
from pathlib import Path

from . import __version__
from .compose import compose
from .paths import PROJECT_ROOT, resolve, use_mpfb
from .unreal_runner import editor_running, make_character

_LOG = logging.getLogger("mh_humans")
_RESULTS_LOCK = threading.RLock()     # results.json: written by the Unreal and the CPU thread
SCHEMA_VERSION = "mh-1"
T7_STATURE_RATIO = 0.761     # stand-in until the landmark stage exists: mean T7 height / stature of mpfb humans


def new_run_dir(cfg: dict) -> Path:
    root = resolve(cfg["export"].get("output_root", "../output/humans"))
    run = root / f"run-{datetime.now():%Y%m%d-%H%M%S}"
    (run / "humans").mkdir(parents=True)
    return run


def render_preview(usd: Path, cfg: dict):
    """<id>.png next to the USD: Blender orthographic front + left views (as mpfb-humans). -> (path, None) or
    (None, error); a failed preview never fails the human."""
    pcfg = cfg["export"].get("preview") or {}
    if not pcfg.get("enabled", True):
        return None, "disabled"
    out = usd.with_suffix(".png")
    cmd = [pcfg.get("blender", "blender"), "-b", "-P", str(PROJECT_ROOT / "scripts" / "blender_preview.py"), "--",
           str(usd), str(out), json.dumps(pcfg)]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=int(pcfg.get("timeout_s", 300)))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return None, str(exc)[:200]
    if p.returncode != 0 or not out.exists():
        return None, (p.stderr or p.stdout)[-300:]
    return out, None


def write_contact_sheet(run_dir: Path, cfg: dict) -> bool:
    use_mpfb()
    from sdg_humans.metadata.report import write_contact_sheet as mpfb_sheet
    ids = sorted(p.name for p in (run_dir / "humans").iterdir() if p.is_dir())
    return mpfb_sheet(run_dir / "contact_sheet.png", run_dir / "humans", ids,
                      int((cfg["export"].get("preview") or {}).get("contact_sheet_columns", 8)))


def raw_dir_for(cfg: dict, run_dir: Path, hid: str) -> Path:
    """Unreal exports of one human: <run>/raw/<id> (default), or <raw_root>/<run name>/<id> when raw_root is set."""
    raw_root = cfg["export"].get("raw_root")
    return (resolve(raw_root) / run_dir.name if raw_root else run_dir / "raw") / hid


def _results(run_dir: Path) -> dict:
    p = run_dir / "results.json"
    return json.loads(p.read_text()) if p.exists() else {}


def _save_results(run_dir: Path, results: dict) -> None:
    (run_dir / "results.json").write_text(json.dumps(results, indent=2))


def _set_result(run_dir: Path, hid: str, result: dict) -> None:
    with _RESULTS_LOCK:
        res = _results(run_dir)
        res[hid] = result
        _save_results(run_dir, res)


def unreal_phase(spec: dict, cfg: dict, run_dir: Path, reuse_raw: bool = False) -> dict:
    """The Unreal part of one human (one Unreal process at a time): the make (or its reused exports) and, with the
    bake on, the bake recording. -> the make report (+ "bake_recorded")."""
    hid = spec["id"]
    raw_dir = raw_dir_for(cfg, run_dir, hid)
    t = time.time()
    if reuse_raw and (raw_dir / "make_report.json").exists():
        _LOG.info("%s: reusing Unreal exports in %s", hid, raw_dir)
        report = json.loads((raw_dir / "make_report.json").read_text())
    else:
        if editor_running():
            raise RuntimeError("an Unreal editor is running: close it (the pipeline opens the same project)")
        report = make_character({**spec, "name": hid}, raw_dir, cfg["unreal"])
    report["unreal_s"] = round(time.time() - t, 1)
    bake_cfg = cfg.get("bake") or {}
    if bake_cfg.get("enabled"):
        from .bake import record_bake, recording_complete
        if not (reuse_raw and recording_complete(raw_dir)):
            try:
                record_bake(hid, raw_dir, bake_cfg, cfg["unreal"])
            except Exception as e:  # noqa: BLE001  (the skinned human is still built; the warning is in <id>.json)
                _LOG.error("%s: bake recording failed: %s", hid, e)
                report["bake_error"] = str(e)[:300]
    return report


def _body_volume(usd_path, cfg: dict) -> dict:
    """Volume / weight / BMI from the closed MakeHuman-layout proxy (needs the correspondence asset)."""
    from .paths import ASSETS
    corr = ASSETS / "correspondence/metahuman_to_makehuman.npz"
    if not corr.exists():
        return {}
    import numpy as np
    from .correspondence import proxy, read_metahuman
    z = np.load(corr)
    mh = read_metahuman(usd_path)
    P = proxy(mh, z["uv"])
    F = z["triangles"]
    vol = abs(float(np.einsum("ij,ij->i", P[F[:, 0]], np.cross(P[F[:, 1]], P[F[:, 2]])).sum()) / 6.0)
    density = float((cfg.get("population") or {}).get("body_density_kg_m3", 1010))
    h = float(P[:, 2].max() - P[:, 2].min())
    w = vol * density
    return {"volume_l": round(vol * 1000, 2), "weight_kg": round(w, 1), "bmi": round(w / h ** 2, 2)}


def run_batch(cfg: dict, identities: list, run_dir: Path, only=None, resume=False, recompose=False) -> int:
    """identities: mpfb-style specs (sampled or from an mpfb manifest). Writes manifest.json, population.csv,
    results.json, summary.json. Returns an exit code (0 all ok/warn, 1 some failed)."""
    import csv

    from .mapping import metahuman_spec
    specs = [metahuman_spec(s, cfg) for s in identities]
    slim = [{k: v for k, v in sp.items() if k != "face_coefficients"} for sp in specs]   # re-sampled from the seed
    (run_dir / "manifest.json").write_text(json.dumps({"run_id": run_dir.name, "created": datetime.now().isoformat(),
                                                      "count": len(specs), "identities": identities,
                                                      "metahuman": slim}, indent=1))
    cols = ["id", "sex", "age_years", "ethnicity", "somatotype", "target_height_cm", "skin_tone_mst", "hair_item",
            "hair_color", "facial_hair_kind", "beard_item", "mustache_item", "outfit", "face_texture_index",
            "face_wrinkles", "face_stubble", "face_marks", "garment_set"]
    with open(run_dir / "population.csv", "w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        wr.writeheader()
        for sp in specs:
            item = lambda p: p.split("/")[-1].split(".")[0] if p else ""   # noqa: E731
            wr.writerow({**sp, "outfit": item(sp["outfit"]), "beard_item": item(sp.get("beard")),
                         "mustache_item": item(sp.get("mustache")),
                         "face_texture_index": (sp.get("skin") or {}).get("face_texture_index"),
                         "garment_set": next(iter((sp.get("garment_colors") or {"": {"set": ""}}).values()))["set"],
                         **{f"face_{k.split()[-1].lower()}": v for k, v in (sp.get("face_texture") or {}).items()}})
    if only:
        specs = [s for s in specs if s["id"] in set(only)]
    done = _results(run_dir)
    failed = 0
    t0 = time.time()
    overlap = bool(cfg["unreal"].get("overlap", True))
    pool = ThreadPoolExecutor(max_workers=1) if overlap else None
    futures = []

    def fail(hid, exc):
        _LOG.error("%s: failed: %s", hid, exc)
        _set_result(run_dir, hid, {"status": "failed", "id": hid, "errors": [str(exc)]})

    def cpu_part(sp, report):
        try:
            build_one(sp, cfg, run_dir, reuse_raw=recompose, report=report)
            return True
        except Exception as exc:                         # one failed human must not stop the batch
            _LOG.exception("%s: CPU part failed", sp["id"])
            fail(sp["id"], exc)
            return False

    for k, sp in enumerate(specs, 1):
        if resume and done.get(sp["id"], {}).get("status") in ("ok", "warn"):
            continue
        _LOG.info("[%d/%d] %s: %s %s, %s y, %.0f cm, MST %s, %s", k, len(specs), sp["id"], sp["sex"],
                  sp["ethnicity"], sp["age_years"], sp["target_height_cm"], sp["skin_tone_mst"], sp["hair_item"])
        if overlap:
            # Unreal (make + bake recording) here, one at a time; the CPU part (compose, rig, conversion, validation)
            # of this human runs on the worker while Unreal builds the next one
            try:
                report = unreal_phase(sp, cfg, run_dir, reuse_raw=recompose)
            except Exception as exc:                     # one failed human must not stop the batch
                failed += 1
                fail(sp["id"], exc)
                continue
            futures.append(pool.submit(cpu_part, sp, report))
            continue
        try:
            build_one(sp, cfg, run_dir, reuse_raw=recompose)
        except Exception as exc:                         # one failed human must not stop the batch
            failed += 1
            fail(sp["id"], exc)
    if pool:
        failed += sum(0 if f.result() else 1 for f in futures)
        pool.shutdown()
    res = _results(run_dir)
    summary = {"run_id": run_dir.name, "humans": len(res), "seconds": round(time.time() - t0, 1),
               "status": {s: sum(1 for r in res.values() if r.get("status") == s) for s in ("ok", "warn", "failed")}}
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    if write_contact_sheet(run_dir, cfg):
        _LOG.info("contact sheet -> %s", run_dir / "contact_sheet.png")
    _LOG.info("run %s: %s", run_dir.name, summary["status"])
    return 1 if failed else 0


def build_one(spec: dict, cfg: dict, run_dir: Path, raw_dir: Path = None, reuse_raw: bool = False,
              report: dict = None) -> dict:
    """One human. spec: {id, sex, age_years, preset, body {...}, outfit, hair, eyebrows, outfit_colors, seed}.
    `report`: the result of unreal_phase() when the Unreal part already ran (overlapped batches): only the CPU part
    (compose, rig, garments, bake conversion, validation) runs here."""
    hid = spec["id"]
    raw_dir = raw_dir or raw_dir_for(cfg, run_dir, hid)
    human_dir = run_dir / "humans" / hid
    timings, warnings, notes = {}, [], []
    t = time.time()
    prepared = report is not None
    if prepared:
        timings["unreal"] = report.get("unreal_s", 0.0)
        if report.get("bake_error"):
            warnings.append(f"bake failed: {report['bake_error'][:200]}")
    elif reuse_raw and (raw_dir / "make_report.json").exists():
        _LOG.info("%s: reusing Unreal exports in %s", hid, raw_dir)
        report = json.loads((raw_dir / "make_report.json").read_text())
    else:
        if editor_running():
            raise RuntimeError("an Unreal editor is running: close it (the pipeline opens the same project)")
        report = make_character({**spec, "name": hid}, raw_dir, cfg["unreal"])
    if not prepared:
        timings["unreal"] = round(time.time() - t, 1)
    for k, v in (report.get("steps") or {}).items():
        if v.get("ok"):
            continue
        if k == "build_meta_human" and "Cannot break link" in v.get("error", ""):
            notes.append("unreal build: Control Rig 'Cannot break link' errors (face animation rigs, not used)")
        else:
            warnings.append(f"unreal {k}: {v.get('error', '')[:160]}")

    t = time.time()
    if human_dir.exists():
        shutil.rmtree(human_dir)
    human_dir.mkdir(parents=True)
    comp = compose(raw_dir, hid, human_dir, hair_rgb=tuple(spec.get("hair_rgb") or (0.1, 0.07, 0.05)),
                   eyebrow_rgb=spec.get("eyebrow_rgb"), mat_cfg=cfg["metahuman"].get("materials"),
                   garment_colors=spec.get("garment_colors"),
                   garment_detail=float((cfg["metahuman"].get("garment_colors") or {}).get("detail", 0.8)),
                   skin_cfg=(cfg["metahuman"].get("skinning") or {}).get("shoulder_blend"))
    timings["compose"] = round(time.time() - t, 1)
    bake_cfg = cfg.get("bake") or {}
    if bake_cfg.get("enabled"):
        # the Unreal bake maps onto the composed geometry as Unreal fitted it: keep a copy from before Z-Anatomy and
        # the garment relax (mh_humans/bake.py)
        (raw_dir / "bake").mkdir(parents=True, exist_ok=True)
        shutil.copy(comp["usd"], raw_dir / "bake" / f"{hid}_bake_source.usd")
    body_extra = _body_volume(comp["usd"], cfg)

    lift = comp["footwear_lift_m"]
    stature = comp["stature_m"]
    meta = {
        "schema_version": SCHEMA_VERSION, "id": hid, "run_id": run_dir.name, "created": datetime.now().isoformat(),
        "seed": spec.get("seed"),
        "source": {"generator": "MetaHuman Creator (UE 5.8)", "character": report.get("name"), "raw": str(raw_dir),
                   "pipeline": f"mh-humans {__version__}"},
        "identity": {"sex": spec.get("sex"), "age_years": spec.get("age_years"), "ethnicity": spec.get("ethnicity"),
                     "somatotype": spec.get("somatotype"), "skin_tone_mst": spec.get("skin_tone_mst")},
        "metahuman": {"generation": "parametric (new character, sampled face)" if not spec.get("preset")
                      else f"preset {spec.get('preset')}", "face": spec.get("face"),
                      "face_set_max_abs_diff": report.get("face_set_max_abs_diff"),
                      "body_constraints": spec.get("body"), "skin": spec.get("skin"), "face_texture": spec.get("face_texture"),
                      "garment_colors": {g: {k: e[k] for k in ("name", "hex")}
                                         for g, e in (spec.get("garment_colors") or {}).items()} or None,
                      "eyes": spec.get("eyes"),
                      "eyes_result": report.get("eyes_result"),
                      "skin_result": report.get("skin_result"), "hair_item": spec.get("hair_item"),
                      "hair_style_mpfb": spec.get("hair_style_mpfb"), "hair_color": spec.get("hair_color"),
                      "facial_hair_kind": spec.get("facial_hair_kind"), "beard": spec.get("beard"),
                      "mustache": spec.get("mustache"), "peachfuzz": spec.get("peachfuzz"),
                      "texture_resolution": report.get("texture_res", 2048),
                      "outfit": spec.get("outfit"), "clothing_variant": spec.get("clothing_variant")},
        "body": {"height_cm": round(stature * 100, 2), "target_height_cm": spec.get("target_height_cm"),
                 "target_bmi": spec.get("target_bmi"),
                 "footwear_lift_cm": round(lift * 100, 2), **body_extra,
                 "measurements_unreal_cm": report.get("final_measurements")},
        "measurements_cm": {"stature_cm": round(stature * 100, 2)},
        "clothing": {"variant": "metahuman_outfit", "items": comp["clothing_items"]},
        "grooms": {**comp["grooms"], "representation": "cards LOD0 + baked head-skin layers"},
        "skeleton": {"rig": "metahuman", "bone_count": len(comp["joints"]), "usd_root_prim": f"/{hid}",
                     "usd_skeleton_prim": comp["skeleton_prim"]},
        "landmarks": {"T7": {"rest_position_m": [0.0, 0.0, round(T7_STATURE_RATIO * stature + lift, 4)],
                              "approximate": f"stand-in {T7_STATURE_RATIO} x stature"},
                      **{name: {"rest_position_m": [round(float(v), 5) for v in comp["base_points_m"][i] + [0, 0, lift]],
                                "vertex": int(i), "mesh": "base"}
                         for name, i in (cfg["metahuman"].get("landmark_vertices") or {}).items()}},
        "files": {"usd": f"{hid}.usd", "textures": "textures/", "preview": None},
        "timings": timings, "warnings": warnings, "notes": notes,
    }

    sk_cfg = cfg["metahuman"].get("skeleton") or {}
    if sk_cfg.get("layer", "zanatomy") == "zanatomy":
        # Z-Anatomy anatomical rig (mh_humans/zanatomy.py): same rig, bone meshes, anatomy points and landmarks as
        # mpfb-humans' zanatomy layer, so sdg's annotations / retarget_zanatomy apply
        t = time.time()
        from .zanatomy import apply as zanatomy_apply
        z = zanatomy_apply(comp["usd"], meta, sk_cfg.get("overrides"))
        timings["skeleton"] = round(time.time() - t, 1)
        meta["anatomy"] = z["anatomy"]
        meta["skeleton"] = dict(meta["skeleton"], **z["skeleton"])
        meta["landmarks"] = {**meta["landmarks"], **z["landmarks"]}      # T7 stand-in -> fitted T7
        meta["skeleton_layer"] = z["info"]
        warnings += z["warnings"]

    gw = (cfg["metahuman"].get("skinning") or {}).get("garment_weights") or {}
    if gw.get("source", "body") in ("body", "outfit"):
        # clothes take the body's skin weights (mh_humans/garment_weights.py): they move with the skin beneath them
        t = time.time()
        from .garment_weights import transfer
        meta["garment_weights"] = {"source": gw.get("source", "body"), "meshes": transfer(comp["usd"], gw)}
        timings["garment_weights"] = round(time.time() - t, 1)

    if bake_cfg.get("enabled") and not (prepared and report.get("bake_error")):
        # Unreal bake: clip library with Unreal's own deformation (humans/<id>/<id>_motion.npz)
        t = time.time()
        from .bake import run_bake
        try:
            meta["bake"] = run_bake(hid, raw_dir, human_dir, meta, bake_cfg, cfg["unreal"],
                                    reuse=reuse_raw or prepared)
            meta["files"]["motion"] = meta["bake"]["motion"]
            warnings += [f"bake: {w}" for w in meta["bake"].get("warnings") or []]
        except Exception as e:  # noqa: BLE001  (the skinned human is still delivered)
            _LOG.exception("%s: bake failed", hid)
            warnings.append(f"bake failed: {str(e)[:200]}")
        timings["bake"] = round(time.time() - t, 1)

    t = time.time()
    use_mpfb()
    from sdg_humans.pipeline.validate import validate_usd
    val = validate_usd(comp["usd"], max_influences=int(cfg["export"].get("validate", {}).get("max_influences", 4)))
    timings["validate"] = round(time.time() - t, 1)
    # MetaHuman heads are part of "base": the validator's head height is exact here; its stature check uses the
    # body Xform only, so keep only real errors / warnings
    val_warn = [w for w in val.get("warnings", []) if "differs from stature" not in w]
    warnings += val_warn
    meta["validation"] = {"errors": val.get("errors", []), "warnings": val_warn}
    t = time.time()
    png, err = render_preview(Path(comp["usd"]), cfg)
    timings["preview"] = round(time.time() - t, 1)
    if png:
        meta["files"]["preview"] = png.name
    else:
        warnings.append(f"preview: {err}")
    (human_dir / f"{hid}.json").write_text(json.dumps(meta, indent=2))

    status = "failed" if val.get("errors") else ("warn" if warnings else "ok")
    result = {"status": status, "id": hid, "height_cm": meta["body"]["height_cm"], "usd": comp["usd"],
              "json": str(human_dir / f"{hid}.json"), "warnings": warnings, "errors": val.get("errors", []),
              "timings": timings}
    _set_result(run_dir, hid, result)
    _LOG.info("%s: %s (%.1f cm, %s)", hid, status, meta["body"]["height_cm"],
              ", ".join(f"{k} {v}s" for k, v in timings.items()))
    if status != "failed" and not cfg["unreal"].get("keep_raw", True) and raw_dir.exists():
        # Unreal exports + bake recording are only needed to recompose / re-convert without Unreal (~0.7 GB / human)
        shutil.rmtree(raw_dir, ignore_errors=True)
    return result


def rebake_poses(cfg: dict, run_dir: Path, names: list, only=None) -> int:
    """Solve, record and convert only some arm poses of finished humans (their raw/<id>/bake recording must have been kept);
    body, clothes and the other clips stay. Updates <id>_motion.npz, <id>.json and results.json. -> exit code."""
    from .bake import rerecord_poses, run_bake
    if editor_running():
        raise RuntimeError("an Unreal editor is running: close it (the pipeline opens the same project)")
    failed = 0
    for human_dir in sorted((run_dir / "humans").iterdir()):
        hid = human_dir.name
        if not (human_dir / f"{hid}.json").exists() or (only and hid not in set(only)):
            continue
        raw_dir = raw_dir_for(cfg, run_dir, hid)
        try:
            rec = rerecord_poses(hid, raw_dir, cfg["bake"], cfg["unreal"], names)
            meta = json.loads((human_dir / f"{hid}.json").read_text())
            old = [f"bake: {w}" for w in (meta.get("bake") or {}).get("warnings") or []]
            meta["bake"] = run_bake(hid, raw_dir, human_dir, meta, cfg["bake"], cfg["unreal"], reuse=True)
            meta["bake"]["rerecorded"] = {"poses": names, "at": datetime.now().isoformat(), "solve": rec["solve"]}
            meta["run_id"] = run_dir.name
            new = [f"bake: {w}" for w in meta["bake"].get("warnings") or []]
            meta["warnings"] = [w for w in meta.get("warnings") or [] if w not in old] + new
            (human_dir / f"{hid}.json").write_text(json.dumps(meta, indent=2))
            res = _results(run_dir).get(hid, {"id": hid})
            res["warnings"] = [w for w in res.get("warnings") or [] if w not in old] + new
            res.update(status="warn" if res["warnings"] else "ok", usd=str(human_dir / f"{hid}.usd"),
                       json=str(human_dir / f"{hid}.json"))
            _set_result(run_dir, hid, res)
            _LOG.info("%s: %s recorded again (%.0f s) and converted (%.0f s)", hid, ", ".join(names), rec["seconds"],
                      meta["bake"]["seconds"])
        except Exception as exc:  # noqa: BLE001  (one failed human must not stop the others)
            failed += 1
            _LOG.exception("%s: poses not recorded: %s", hid, exc)
    return 1 if failed else 0
