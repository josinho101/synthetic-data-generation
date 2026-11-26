"""Run ue/make_character.py for one human in a windowless UnrealEditor-Cmd (one process per human: the MetaHuman
assembly leaks RAM on Linux, a fresh process per character keeps the peak at ~15 GB)."""

import json
import logging
import os
import subprocess
import time
from pathlib import Path

from .paths import UE_SCRIPTS

_LOG = logging.getLogger("mh_humans.unreal")


def editor_running() -> bool:
    out = subprocess.run(["pgrep", "-x", "UnrealEditor"], capture_output=True, text=True).stdout   # GUI editor
    return bool(out.strip())


def make_character(spec: dict, raw_dir: Path, ucfg: dict) -> dict:
    """spec: {name, preset, body {constraint: cm}, outfit, hair, eyebrows, outfit_colors}. -> make_report.json dict."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    face_file = ""
    if spec.get("face_coefficients"):
        face_file = str(raw_dir / "face_coefficients.json")
        Path(face_file).write_text(json.dumps(spec["face_coefficients"]))
    exe = Path(ucfg["engine"]) / "Engine/Binaries/Linux/UnrealEditor-Cmd"
    env = dict(os.environ, MH_OUT=str(raw_dir), MH_NAME=spec["name"], MH_PRESET=spec.get("preset") or "none",
               MH_FACE_FILE=face_file,
               MH_PACKAGE=ucfg.get("package", "/Game/MHChars"), MH_BODY=json.dumps(spec.get("body") or {}),
               MH_OUTFIT=spec.get("outfit") or "none", MH_HAIR=spec.get("hair") or "none",
               MH_EYEBROWS=spec.get("eyebrows") or "none",
               MH_BEARD=spec.get("beard") or "none", MH_MUSTACHE=spec.get("mustache") or "none",
               MH_PEACHFUZZ=spec.get("peachfuzz") or "none", MH_TEXTURE_RES=str(ucfg.get("texture_resolution", 2048)),
               MH_OUTFIT_COLORS=json.dumps(spec.get("outfit_colors") or {}),
               MH_SKIN=json.dumps(spec.get("skin") or {}), MH_EYES=json.dumps(spec.get("eyes") or {}))
    cmd = [str(exe), str(ucfg["project"]), f"-ExecutePythonScript={UE_SCRIPTS / 'make_character.py'}",
           *ucfg.get("extra_args", [])]
    report_path = raw_dir / "make_report.json"
    attempts = int(ucfg.get("retries", 1)) + 1
    for attempt in range(1, attempts + 1):
        report_path.unlink(missing_ok=True)
        t0 = time.time()
        _LOG.info("%s: Unreal make (%s, attempt %d/%d)", spec["name"],
                  f"preset {spec['preset']}" if spec.get("preset") else "parametric", attempt, attempts)
        with open(raw_dir / "ue_make.log", "w") as log:
            try:
                rc = subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT,
                                    timeout=float(ucfg.get("timeout_s", 1800))).returncode
            except subprocess.TimeoutExpired:
                rc = "timeout"
        report = json.loads(report_path.read_text()) if report_path.exists() else {"fatal": f"no report (rc {rc})"}
        report["seconds"] = round(time.time() - t0, 1)
        fatal = report.get("fatal")
        missing = [k for k in ("geometry", "dcc") if not (raw_dir / k).is_dir()]
        if not fatal and not missing:
            return report
        _LOG.warning("%s: Unreal make failed (%s%s)", spec["name"], fatal or "", f" missing {missing}" if missing else "")
    raise RuntimeError(f"{spec['name']}: Unreal make failed: {report.get('fatal') or 'missing exports'} "
                       f"(log {raw_dir / 'ue_make.log'})")
