"""Orchestrate a run: resolve inputs -> plan visits -> SD folders -> Isaac Sim -> summary."""

import json
import shutil
import logging
import tempfile
import time
from pathlib import Path

from . import coco
from . import sd as sdmod
from .capture import cameras_for_sd, cameras_of_set, capture_disk_estimate, choose_group_options, every_n_frames
from .config import ConfigError
from .launcher import isaac_python, isaac_version, run_isaac
from .paths import COMPOSE_SCENE, DEFAULT_HUMANS_ROOT, DEFAULT_OUTPUT_ROOT, DEFAULT_ROOMS_ROOT
from .sources import resolve_run, select_items
from .rig import retarget_for, rig_id
from .visit import chest_height, describe, load_json, plan_visit

log = logging.getLogger(__name__)


def build_jobs(cfg: dict) -> dict:
    """Resolve humans and rooms and plan every visit. Raises ConfigError on bad inputs."""
    run = cfg["run"]
    humans_run = resolve_run(run["humans"].get("root"), "humans", DEFAULT_HUMANS_ROOT)
    rooms_run = resolve_run(run["rooms"].get("root"), "rooms", DEFAULT_ROOMS_ROOT)
    humans = select_items(humans_run, "humans", run["humans"].get("count"), run["humans"].get("ids"))
    rooms = select_items(rooms_run, "rooms", run["rooms"].get("count"), run["rooms"].get("ids"))
    log.info("Humans: %s from %s", ", ".join(h["id"] for h in humans), humans_run)
    log.info("Rooms:  %s from %s", ", ".join(r["id"] for r in rooms), rooms_run)

    room_meta = {r["id"]: load_json(r["json"]) for r in rooms}
    plans = {}
    for room in rooms:
        for exam, projections in run["exams"].items():
            plans[(room["id"], exam)] = plan_visit(room_meta[room["id"]], projections, cfg)

    ann = cfg["annotations"]
    annotate = bool(ann.get("enabled", True)) and bool(cfg["capture"].get("enabled"))
    subjects = []
    for human in humans:
        meta = load_json(human["json"])
        height = chest_height(meta)
        if height is None:
            raise ConfigError(f"human {human['id']}: no T7 / chest landmarks in {human['json']}")
        garments = [i.get("asset") for i in (meta.get("clothing") or {}).get("items", []) if i.get("asset")]
        rig = rig_id(meta)
        retarget = retarget_for(cfg, rig)
        log.info("Human %s: rig %s -> %s.yaml", human["id"], rig, retarget["config"])
        baked = _baked(human, meta, cfg)
        if baked:
            log.info("Human %s: Unreal-baked clip library (%s)", human["id"], ", ".join(baked["clips"]))
        points = _annotation_points(human, meta, ann) if annotate else []
        coco_points = _coco_points(human, meta, ann) if annotate and coco.enabled(ann) else []
        subjects.append(dict(human, chest_height_m=round(height, 4), height_cm=(meta.get("body") or {}).get("height_cm"),
                             clothing=garments, rig=rig, retarget=retarget, annotation_points=points,
                             coco_points=coco_points, baked=baked))
    return {"humans_run": str(humans_run), "rooms_run": str(rooms_run), "humans": subjects, "rooms": rooms, "plans": plans}


def _baked(human: dict, meta: dict, cfg: dict):
    """Unreal-baked clip library of a human (mh-humans <id>.json -> bake, <id>_motion.npz) when isaac.human_mode
    allows it: {motion (absolute path), clips, fps, walk_speed_mps} or None (skinned, behavior agent)."""
    mode = (cfg["isaac"].get("human_mode") or "auto").lower()
    if mode not in ("auto", "skinned", "baked"):
        raise ConfigError(f"isaac.human_mode must be auto, skinned or baked (got {mode!r})")
    bake = meta.get("bake") or {}
    motion = Path(human["json"]).parent / bake["motion"] if bake.get("motion") else None
    available = motion is not None and motion.exists()
    if mode == "baked" and not available:
        raise ConfigError(f"human {human['id']}: isaac.human_mode is baked but it has no Unreal bake "
                          f"(<id>_motion.npz; build with mh-humans bake.enabled)")
    if mode == "skinned" or not available:
        return None
    return {"motion": str(motion), "clips": list(bake.get("clips") or {}), "fps": bake.get("fps"),
            "walk_speed_mps": bake.get("walk_speed_mps")}


def _coco_points(human: dict, meta: dict, ann: dict) -> list:
    """COCO-17 + neck keypoints of one human (coco.py)."""
    try:
        points = coco.build_points(human["usd"], meta, ann)
    except ConfigError as exc:          # e.g. an MPFB rig without fitted bony points, or a human built before its
        log.warning("Human %s: no COCO keypoints (rig %s): %s", human["id"], rig_id(meta), exc)   # landmarks existed
        return []
    log.info("Human %s: COCO keypoints (%d) from %s", human["id"], len(points),
             ", ".join(f"{p['name']}={len(p['influences'])}j" for p in points[:5]) + ", ...")
    return points


def _overlay_on(cfg: dict) -> bool:
    return bool((cfg["annotations"].get("overlay") or {}).get("enabled", True))


def _overlay_output(cfg: dict) -> str:
    return (cfg["annotations"].get("overlay") or {}).get("output", "separate")


def _annotation_points(human: dict, meta: dict, ann: dict) -> list:
    """Annotation points of one human (annotations.py); logs its rest heights. [] with a warning for other rigs."""
    try:
        from .annotations import build_points, heights, posed
        from pxr import Gf, Usd, UsdSkel
    except ImportError as exc:
        raise ConfigError(f"annotations need usd-core on the host (pip install -r requirements.txt): {exc}")
    points = build_points(human["usd"], meta, ann)
    if not points:
        log.warning("Human %s: no vertebra bones (rig %s): no annotations for this human", human["id"], rig_id(meta))
        return []
    stage = Usd.Stage.Open(human["usd"])
    skel = next(UsdSkel.Skeleton(p) for p in stage.Traverse() if p.IsA(UsdSkel.Skeleton))
    bind = {str(j).split("/")[-1]: Gf.Matrix4d(m) for j, m in zip(skel.GetJointsAttr().Get(),
                                                                  skel.GetBindTransformsAttr().Get())}
    rest = heights(points, posed(points, bind), ndigits=int(ann.get("ndigits", 1)))
    v = rest.get("vertebrae", {})
    log.info("Human %s: %d annotation points; rest heights cm: C7 %s, T7 %s, L5 %s, hip %s / %s, shoulder %s / %s, "
             "eye %s / %s, ear %s / %s", human["id"], len(points), v.get("C7"), v.get("T7"), v.get("L5"),
             *(rest.get(g, {}).get(s) for g in ("hip", "shoulder", "eye", "ear") for s in ("left", "right")))
    return points


def _visits(cfg, jobs, sd_names, output_root):
    multi_room = len(jobs["rooms"]) > 1
    visits = []
    for human, sd_name in zip(jobs["humans"], sd_names):
        sd_dir = output_root / sd_name
        for exam, projections in cfg["run"]["exams"].items():
            for room in jobs["rooms"]:
                timeline = sdmod.timeline_path(sd_dir, exam, room["id"], multi_room)
                visits.append({
                    "sd": sd_name, "sd_dir": str(sd_dir), "exam": exam, "projections": projections,
                    "human": human, "room": room, "timeline": str(timeline),
                    "steps": jobs["plans"][(room["id"], exam)],
                    "header": {"sd": sd_name, "human": f"{human['id']} ({Path(human['run']).name})",
                               "room": f"{room['id']} ({Path(room['run']).name})", "exam": exam,
                               "projections": ", ".join(projections), "started": sdmod.now_iso()},
                })
    return visits


def run_pipeline(cfg: dict, dry_run: bool = False, verbose: bool = False) -> int:
    t0 = time.time()
    try:
        jobs = build_jobs(cfg)
        if not dry_run:
            isaac_python(cfg["isaac"])
    except ConfigError as exc:
        log.error("[ERROR] %s", exc)
        return 2

    for (room_id, exam), steps in jobs["plans"].items():
        log.info("Visit plan %s / %s (%d steps):", room_id, exam, len(steps))
        for line in describe(steps):
            log.info(line)
    if dry_run:
        log.info("Dry run: %d human(s) x %d room(s) x %d exam(s); Isaac Sim not started",
                 len(jobs["humans"]), len(jobs["rooms"]), len(cfg["run"]["exams"]))
        return 0

    output_root = Path(cfg["run"].get("output_root") or DEFAULT_OUTPUT_ROOT)
    output_root.mkdir(parents=True, exist_ok=True)
    run_dir = sdmod.create_run_dir(output_root, cfg["run"].get("run_dir_format", "run-%Y%m%d-%H%M%S"))
    log.info("Output: %s", run_dir)
    sd_names = sdmod.next_sd_numbers(run_dir, len(jobs["humans"]), cfg["run"].get("sd_id_format", "SD.{:05d}"))
    visits = _visits(cfg, jobs, sd_names, run_dir)
    cap = cfg["capture"]
    capture_by_sd = {}
    if cap.get("enabled"):
        picks = [{} for _ in sd_names] if cap.get("camera_sets") else \
            choose_group_options(output_root, cap.get("groups") or {}, len(sd_names))
        for i, (sd_name, pick) in enumerate(zip(sd_names, picks)):
            capture_by_sd[sd_name] = {"groups": pick, "cameras": cameras_of_set(cap, i) if cap.get("camera_sets")
                                      else cameras_for_sd(cap, pick)}
            log.info("%s records %s", sd_name, ", ".join(c["name"] for c in capture_by_sd[sd_name]["cameras"]))
        for v in visits:
            v["capture"] = dict(capture_by_sd[v["sd"]], dir=str(Path(v["timeline"]).parent))
        need, free = capture_disk_estimate(cfg, visits), shutil.disk_usage(output_root).free
        log.info("Capture: about %.1f GB for %d visit(s), %.1f GB free on %s", need / 1e9, len(visits), free / 1e9, output_root)
        log.info("Capture: annotations/<frame>.json %s; annotation overlay: %s; COCO keypoints: %s",
                 "on" if cfg["annotations"].get("enabled", True) else "off",
                 ("<CAMERA>/Annotated/ (RGB clean)" if _overlay_output(cfg) == "separate" else "drawn into RGB")
                 if _overlay_on(cfg) else "off",
                 ("on, images in <CAMERA>/COCO/" if (cfg["annotations"].get("coco") or {}).get("image", True) else "on")
                 if coco.enabled(cfg["annotations"]) else "off")
        if need * 1.15 > free:
            log.error("[ERROR] not enough disk space for the capture: need about %.1f GB, %.1f GB free. Lower "
                      "capture.fps, use fewer cameras / streams, or free space", need / 1e9, free / 1e9)
            return 2
    for human, sd_name in zip(jobs["humans"], sd_names):
        sdmod.write_json(run_dir / sd_name / "sd_info.json", {
            "sd": sd_name, "run": run_dir.name, "status": "pending", "created": sdmod.now_iso(),
            "human": dict({k: human[k] for k in ("id", "usd", "json", "run", "height_cm", "chest_height_m", "rig")},
                          retarget=human["retarget"]["config"]),
            "rooms": [{k: r[k] for k in ("id", "usd", "run")} for r in jobs["rooms"]],
            "exams": cfg["run"]["exams"], "isaac_version": isaac_version(cfg["isaac"]),
            "capture": ({"groups": capture_by_sd[sd_name]["groups"],
                         "cameras": [c["name"] for c in capture_by_sd[sd_name]["cameras"]],
                         "fps": cfg["isaac"].get("fps", 30) / every_n_frames(cfg),
                         "sim_fps": cfg["isaac"].get("fps", 30), "every_n_frames": every_n_frames(cfg),
                         # annotations/<frame>.json written; overlay: annotated images (overlay_output separate:
                         # <CAMERA>/Annotated/, RGB clean; rgb: drawn into the RGB images)
                         "annotations": bool(human["annotation_points"]),
                         "annotations_fps": cfg["annotations"].get("fps") or cfg["isaac"].get("fps", 30) / every_n_frames(cfg),
                         "overlay": bool(human["annotation_points"]) and _overlay_on(cfg),
                         "overlay_output": _overlay_output(cfg),
                         # COCO keypoints in annotations/<frame>.json and <CAMERA>/coco_keypoints.json
                         "coco": bool(human["coco_points"]),
                         "coco_images": bool(human["coco_points"])
                         and bool((cfg["annotations"].get("coco") or {}).get("image", True))}
                        if sd_name in capture_by_sd else None),
            "visits": {f"{v['exam']}/{v['room']['id']}": {"status": "pending", "timeline": v["timeline"]}
                       for v in visits if v["sd"] == sd_name},
        })
        log.info("%s <- human %s", sd_name, human["id"])

    job = {"isaac": cfg["isaac"], "sequence": cfg["sequence"], "annotations": cfg["annotations"],
           "compose_scene": str(COMPOSE_SCENE), "visits": visits,
           "capture": cfg["capture"], "arm_poses": cfg["poses"]["arm_poses"], "timing": cfg["poses"].get("timing") or {},
           "debug_hands": bool(cfg["isaac"].get("debug_hands", False))}
    with tempfile.NamedTemporaryFile("w", prefix="xray_job_", suffix=".json", delete=False) as handle:
        json.dump(job, handle, indent=1)
        job_file = Path(handle.name)
    try:
        code = run_isaac(job_file, cfg["isaac"], verbose=verbose)
    finally:
        job_file.unlink(missing_ok=True)

    failed = 0
    for sd_name in sd_names:
        info_path = run_dir / sd_name / "sd_info.json"
        info = json.loads(info_path.read_text())
        states = [v["status"] for v in info["visits"].values()]
        info["status"] = "ok" if states and all(s == "ok" for s in states) else "failed"
        failed += info["status"] != "ok"
        sdmod.write_json(info_path, info)
        log.info("%s: %s (%s)", sd_name, info["status"], ", ".join(f"{k} {v['status']}" for k, v in info["visits"].items()))
    log.info("Done in %.0f s: %d SD ok, %d failed -> %s", time.time() - t0, len(sd_names) - failed, failed, run_dir)
    if code != 0:
        log.error("[ERROR] Isaac Sim ended with exit code %s", code)
        return 1
    return 1 if failed else 0
