#!/usr/bin/env python3
"""Side-by-side comparison of the same identities built by mpfb-humans and mh-humans (Blender Cycles renders).

  python scripts/compare_humans.py --mpfb-run ../output/humans/run-20261102-153830 \
      --mh-run ../output/humans/run-compare-mpfb --out ../output/humans/run-compare-mpfb/compare
Per id: <out>/<id>.png (MPFB left, MetaHuman right, labelled); all ids: <out>/compare_sheet.png
"""

import argparse
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

RENDER = Path(__file__).with_name("preview_render.py")


def label(meta: dict, who: str) -> str:
    ident, body = meta.get("identity", {}), meta.get("body", {})
    bmi = body.get("bmi")
    return (f"{who}: {ident.get('sex')}, {ident.get('age_years')} y, {ident.get('ethnicity')}  |  "
            f"{body.get('height_cm')} cm, BMI {bmi if bmi is not None else '-'}"
            )


def font(size):
    for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/TTF/DejaVuSans.ttf"):
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mpfb-run", required=True)
    ap.add_argument("--mh-run", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--only", action="append")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    mh_res = json.loads((Path(a.mh_run) / "results.json").read_text())
    ids = [i for i, r in sorted(mh_res.items()) if r.get("status") in ("ok", "warn") and (not a.only or i in a.only)]
    tiles = []
    for hid in ids:
        mp_dir, mh_dir = Path(a.mpfb_run) / "humans" / hid, Path(a.mh_run) / "humans" / hid
        if not (mp_dir / f"{hid}.usd").exists():
            continue
        png = out / f"{hid}.png"
        subprocess.run(["blender", "-b", "-P", str(RENDER), "--", "--out", str(png.resolve()),
                        str((mp_dir / f"{hid}.usd").resolve()), str((mh_dir / f"{hid}.usd").resolve())],
                       stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT, check=True)
        im = Image.open(png).convert("RGB")
        w, h = im.size
        im = im.crop((int(w * 0.12), int(h * 0.22), int(w * 0.88), int(h * 0.80)))
        d = ImageDraw.Draw(im)
        f = font(22)
        mp_meta = json.loads((mp_dir / f"{hid}.json").read_text())
        mh_meta = json.loads((mh_dir / f"{hid}.json").read_text())
        d.rectangle((0, 0, im.width, 64), fill=(30, 30, 34))
        d.text((10, 6), f"{hid}   " + label(mp_meta, "MPFB"), fill=(255, 255, 255), font=f)
        d.text((10, 34), " " * 9 + label(mh_meta, "MetaHuman"), fill=(255, 220, 120), font=f)
        im.save(png)
        tiles.append(im)
        print(png)
    if tiles:
        cols = 2
        tw, th = tiles[0].size
        sheet = Image.new("RGB", (cols * tw, ((len(tiles) + cols - 1) // cols) * th), "white")
        for k, t in enumerate(tiles):
            sheet.paste(t.resize((tw, th)), ((k % cols) * tw, (k // cols) * th))
        sheet.save(out / "compare_sheet.png")
        print(out / "compare_sheet.png")


if __name__ == "__main__":
    main()
