"""Review video of an SD's capture: clean RGB (left) | annotation overlay (right), frame number on every frame.

    .venv/bin/python scripts/make_video.py <run>/SD.00001 [--exam CHEST] [--camera LEFT] [--fps 30] [--out x.mp4]
    .venv/bin/python scripts/make_video.py <run>/SD.00001 --cameras FAR_LEFT,FAR_RIGHT       # RGB side by side

Frames come from <SD>/<EXAM>/<CAMERA>/RGB and .../Annotated (the Annotated side is left out when there is none). The
frame rate defaults to the capture rate from frames.csv, so the video plays in real time. Encoding uses Blender's
built-in FFmpeg (H.264 MP4; `blender` on PATH), as the machine has no ffmpeg. Default output:
<run>/video/<SD>_<EXAM>_<CAMERA>.mp4 (several cameras: joined with "_").
"""

import argparse
import csv
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ENCODE = r'''
import bpy, glob, os, sys
src, dst, fps, w, h = sys.argv[sys.argv.index("--") + 1:]
files = sorted(glob.glob(os.path.join(src, "*.jpg")))
sc = bpy.context.scene
sc.sequence_editor_create()
ed = sc.sequence_editor
seqs = ed.strips if hasattr(ed, "strips") else ed.sequences
st = seqs.new_image("f", files[0], 1, 1)
for f in files[1:]:
    st.elements.append(os.path.basename(f))
sc.frame_start, sc.frame_end = 1, len(files)
sc.view_settings.view_transform = "Standard"         # no AgX / Filmic tone mapping: the frames' own colours
sc.view_settings.look = "None"
sc.render.fps, sc.render.fps_base = int(fps), 1
sc.render.resolution_x, sc.render.resolution_y, sc.render.resolution_percentage = int(w), int(h), 100
im = sc.render.image_settings
if hasattr(im, "media_type"):
    im.media_type = "VIDEO"
im.file_format = "FFMPEG"
sc.render.ffmpeg.format, sc.render.ffmpeg.codec = "MPEG4", "H264"
sc.render.ffmpeg.constant_rate_factor = "HIGH"
sc.render.filepath = dst
bpy.ops.render.render(animation=True)
'''


def capture_fps(exam_dir: Path) -> int:
    rows = list(csv.DictReader(open(exam_dir / "frames.csv")))
    if len(rows) < 2:
        return 30
    dt = (float(rows[-1]["time_s"]) - float(rows[0]["time_s"])) / (len(rows) - 1)
    return max(1, round(1.0 / dt))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("sd", help="SD directory (<run>/SD.xxxxx)")
    ap.add_argument("--exam", default=None, help="exam folder (default: the only one)")
    ap.add_argument("--camera", default=None, help="camera folder (default: the only one)")
    ap.add_argument("--cameras", default=None, help="comma-separated cameras: their RGB frames side by side")
    ap.add_argument("--fps", type=int, default=None, help="video frame rate (default: the capture rate)")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    sd = Path(a.sd).resolve()
    exam = sd / a.exam if a.exam else next(p for p in sorted(sd.iterdir()) if (p / "frames.csv").exists())
    if a.cameras:
        cams = [exam / c.strip() for c in a.cameras.split(",")]
        for c in cams:
            if not (c / "RGB").is_dir():
                sys.exit(f"no RGB frames in {c}")
    else:
        cams = []
    cam = cams[0] if cams else exam / a.camera if a.camera else next(p for p in sorted(exam.iterdir()) if (p / "RGB").is_dir())
    rgb = sorted((cam / "RGB").glob("*.png")) + sorted((cam / "RGB").glob("*.jpg"))
    if not rgb:
        sys.exit(f"no RGB frames in {cam}")
    ann_dir = cam / "Annotated"
    fps = a.fps or capture_fps(exam)
    rows = {r["frame"].zfill(6): r for r in csv.DictReader(open(exam / "frames.csv"))}
    name = "_".join(c.name for c in cams) if cams else cam.name
    out = Path(a.out) if a.out else sd.parent / "video" / f"{sd.name}_{exam.name}_{name}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 28)
    small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 20)
    tmp = Path(tempfile.mkdtemp(prefix="sdg_video_"))
    try:
        for f in rgb:
            left = Image.open(f).convert("RGB")
            w, h = left.size
            views = [left]
            others = [c / "RGB" / f.name for c in cams[1:]] if cams else [ann_dir / f.name] if ann_dir.is_dir() else []
            for o in others:
                views.append(Image.open(o).convert("RGB") if o.exists() else Image.new("RGB", (w, h)))
            frame = Image.new("RGB", (sum(v.width for v in views), max(v.height for v in views)))
            x = 0
            for v in views:
                frame.paste(v, (x, 0))
                x += v.width
            d = ImageDraw.Draw(frame)
            r = rows.get(f.stem, {})
            label = f"frame {f.stem}"
            info = f"t={float(r['time_s']):6.2f}s  {r.get('op', '')} {r.get('projection', '')}".rstrip() if r else ""
            d.rectangle([0, 0, 330, 70], fill=(0, 0, 0))
            d.text((10, 6), label, font=font, fill=(255, 255, 255))
            d.text((10, 40), info, font=small, fill=(220, 220, 220))
            x = 0
            for v, c in zip(views, cams):                          # several cameras: their names at the top right
                tw = d.textlength(c.name, font=small)
                d.rectangle([x + v.width - tw - 20, 0, x + v.width, 32], fill=(0, 0, 0))
                d.text((x + v.width - tw - 10, 5), c.name, font=small, fill=(255, 255, 255))
                x += v.width
            frame.save(tmp / f"{f.stem}.jpg", quality=92)
        size = Image.open(next(tmp.glob("*.jpg"))).size
        script = tmp / "encode.py"
        script.write_text(ENCODE)
        res = subprocess.run(["blender", "-b", "--factory-startup", "-P", str(script), "--", str(tmp), str(out), str(fps),
                              str(size[0]), str(size[1])], capture_output=True, text=True, errors="replace")
        if res.returncode != 0 or not out.exists():
            sys.exit(f"encoding failed:\n{res.stdout[-2000:]}\n{res.stderr[-2000:]}")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print(f"{out}  ({len(rgb)} frames, {fps} fps, {len(rgb) / fps:.1f} s)")


if __name__ == "__main__":
    main()
