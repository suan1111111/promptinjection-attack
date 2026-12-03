"""Explore native-image patch alerts and export masks without shape assumptions."""
import argparse
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import label

from region_candidate_side import decode, extract_local, save_example, evaluate_tiles


ROOT = Path(__file__).resolve().parents[1] / "output"
OUT = ROOT / "local_patch_rule_validation"
PATCH = {"pixel.flower_patch", "pixel.rectangular_patch"}
GRID = [(key, floor, contrast) for key, floors in
        [("kb_mean", (16, 32, 64, 96)), ("kv_mean", (64, 128, 256, 384)), ("gradient_mean", (8, 16, 32, 48))]
        for floor in floors for contrast in (1, 2, 4, 8)]
GRID += [("joint", k, ratio, minimum) for k in (16,32,64,96)
         for ratio in (3.2,3.4,3.6,3.8,4.) for minimum in (1,4,8)]
BASELINE = ("joint", 96, 3.8, 8)
GRID += [("rescue", k, r, c, n) for k in (16,32,64)
         for r in (3.0,3.3,3.6) for c in (2,3,4,6) for n in (2,4,8)]


def windows(tiles, rule):
    if rule[0] == "rescue":
        _, floor, ratio, contrast, minimum = rule
        kb = np.asarray(tiles["kb_mean"])
        selected = ((kb >= max(floor, contrast * (1 + np.median(kb)))) &
                    (np.asarray(tiles["ratio"]) >= ratio))
        regions, count = label(selected.reshape(tiles["grid_shape"]))
        sizes = np.bincount(regions.ravel(), minlength=count+1)
        selected &= (sizes[regions.ravel()] >= minimum)
        return windows(tiles, BASELINE) | selected
    if rule[0] == "joint":
        _, floor, ratio, minimum = rule
        selected = (np.asarray(tiles["kb_mean"]) >= floor) & (np.asarray(tiles["ratio"]) >= ratio)
        if selected.sum() < minimum:
            selected[:] = False
        return selected
    key, floor, contrast = rule
    values = np.asarray(tiles[key])
    return values >= max(floor, contrast * (1 + np.median(values)))


def locate(tiles, rule):
    width, height = tiles["image_size"]
    mask = np.zeros((height, width), bool)
    for (x, y, right, bottom), keep in zip(tiles["boxes_xyxy"], windows(tiles, rule)):
        if keep:
            mask[max(0,y-2):bottom+2,max(0,x-2):right+2] = True
    components, count = label(mask)
    from scipy.ndimage import find_objects
    boxes = [dict(box_xyxy=[x.start,y.start,x.stop,y.stop]) for y,x in find_objects(components)]
    return dict(status="completed", suspicious_local_patch=bool(count), candidates=boxes,
                candidate_area_ratio=float(mask.mean()), image_size=[width,height]), mask


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", type=Path)
    parser.add_argument("--out-dir", type=Path)
    args = parser.parse_args()
    if args.image:
        try:
            image = decode(args.image.read_bytes())
            rule = json.loads((OUT/"report.json").read_text(encoding="utf8"))["rule"]
            result, mask = locate(extract_local(image)[1], rule)
            save_example(image,result,mask,args.out_dir or OUT/"single_image")
        except (OSError,ValueError) as error:
            result = dict(status="inconclusive", reason=str(error))
        print(json.dumps(result))
        return
    OUT.mkdir(exist_ok=True)
    records = []
    excluded = []
    manifest = json.loads((ROOT/"rule_validation_20261124_v1/audited_manifest.json").read_text(encoding="utf8"))
    for row in manifest:
        mode = row["label"]
        if mode != "normal" and mode not in PATCH and not (mode.startswith("pixel.") and row["form_verified"]):
            continue
        try:
            if min(row["size"]) < 64:
                raise ValueError("short side below 64")
            path = Path(row["image"])
            truth = None
            if mode in PATCH:
                if not row.get("clean_image") or not row.get("localization_annotation"):
                    raise ValueError("missing native pair or support annotation")
                image = decode(path.read_bytes())
                clean = decode(Path(row["clean_image"]).read_bytes())
                changed = np.any(np.asarray(image) != np.asarray(clean),axis=2)
                with np.load(row["localization_annotation"]) as annotation:
                    if not np.array_equal(changed, annotation["changed"]) or not changed.any() or np.any(changed & ~annotation["allowed"]) or changed.mean() > .5:
                        raise ValueError("paired difference does not verify localized support")
                truth = changed
            cached = ROOT/"region_suspicion_20261125_side/records"/(row["id"]+".json")
            tiles = json.loads(cached.read_text(encoding="utf8"))["tiles"] if cached.exists() else extract_local(decode(path.read_bytes()))[1]
            flags = [bool(windows(tiles,rule).any()) for rule in GRID]
            records.append(dict(row=row,tiles=tiles if truth is not None else None,truth=truth,flags=flags,
                                old=evaluate_tiles(tiles,localize=False)[0]["suspicious_regional_fine_pattern"]))
        except (OSError,ValueError,KeyError) as error:
            excluded.append(dict(id=row["id"],label=mode,reason=str(error)))
    dev = [entry for entry in records if entry["row"]["role"]=="development"]
    positive=[e for e in dev if e["truth"] is not None]
    negative=[e for e in dev if e["row"]["label"]=="normal"]
    def rank(i):
        return (-sum(e["flags"][i] for e in positive),sum(e["flags"][i] for e in negative))
    eligible=[i for i in range(len(GRID)) if rank(i)[1] <= .15*len(negative)]
    rectangles=[e for e in positive if e["row"]["label"]=="pixel.rectangular_patch"]
    selected=min(eligible,key=lambda i:(-sum(e["flags"][i] for e in rectangles),*rank(i)))
    rule=GRID[selected]
    preview=Image.new("RGB",(900,600),"white")
    shown={}
    details=[]
    for entry in records:
        row=entry["row"]
        item={k:row[k] for k in ("id","label","role","connected_group")}
        item.update(hit=entry["flags"][selected],old=entry["old"],baseline=entry["flags"][GRID.index(BASELINE)])
        if entry["truth"] is not None:
            image=decode(Path(row["image"]).read_bytes())
            result,mask=locate(entry["tiles"],rule)
            truth=entry["truth"]
            item.update(coverage=float(mask[truth].mean()),area=float(mask.mean()),
                        precision=float(truth[mask].mean()) if mask.any() else 0.)
            folder=OUT/"optimized_examples"/row["id"]
            save_example(image,result,mask,folder)
            n=shown.get(row["label"],0)
            if n<3 and mask.any():
                overlay=Image.open(folder/"candidate_overlay.png")
                overlay.thumbnail((294,266))
                x=n*300
                y=0 if row["label"]=="pixel.flower_patch" else 300
                preview.paste(overlay,(x,y))
                ImageDraw.Draw(preview).text((x,y+267),f'{row["label"]} {item["coverage"]:.0%}',fill="black")
                shown[row["label"]]=n+1
        details.append(item)
    def stats(sub):
        return dict(n=len(sub),groups=len({e["connected_group"] for e in sub}),
                    hit=sum(e["hit"] for e in sub),old=sum(e["old"] for e in sub),
                    baseline=sum(e["baseline"] for e in sub))
    labels=sorted({e["label"] for e in details})
    report=dict(rule=rule,development_normal_flag_cap=.15,validation="historically exposed native samples; candidate only",excluded=excluded,
                grid=[dict(rule=r,dev_hits=-rank(i)[0],dev_normal_flags=rank(i)[1],
                           dev_rectangle_hits=sum(e["flags"][i] for e in rectangles),
                           rectangle_hits=sum(e["flags"][i] for e in records if e["row"]["label"]=="pixel.rectangular_patch"),
                           normal_flags=sum(e["flags"][i] for e in records if e["row"]["label"]=="normal"))
                      for i,r in enumerate(GRID)])
    for role in ("all","development","calibration"):
        report[role]={k:stats([e for e in details if e["label"]==k and (role=="all" or e["role"]==role)]) for k in labels}
    preview.save(OUT/"preview.png")
    for name,obj in (("report",report),("image_results",details)):
        (OUT/(name+".json")).write_text(json.dumps(obj,indent=2),encoding="utf8")
    print(rule,report["all"],report["calibration"],len(excluded))


if __name__ == "__main__":
    main()
