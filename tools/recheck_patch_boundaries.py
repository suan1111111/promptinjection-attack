"""Explore inexpensive RGB boundary cues for the existing local patch detector."""
import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np
from scipy.ndimage import maximum_filter1d, label, find_objects

from region_candidate_side import decode, extract_local, save_example
from validate_local_patch_rule import BASELINE, ROOT, OUT, locate


DEST = OUT / "rgb_boundary_recheck"
PREVIOUS = (75, 90, 1.5)
GRID = [(edge, color, contrast) for edge in (65, 70, 75)
        for color in (50, 60, 65, 70, 75, 80, 85, 90)
        for contrast in (1, 1.1, 1.2, 1.3, 1.5)]


def scan(image):
    rgb = np.asarray(image, dtype=np.float32)
    h, w = rgb.shape[:2]
    dx = np.max(np.abs(np.diff(rgb, axis=1, prepend=rgb[:, :1])), axis=2)
    dy = np.max(np.abs(np.diff(rgb, axis=0, prepend=rgb[:1])), axis=2)
    # Tolerate a small coordinate error without letting one sharp side
    # compensate for a missing edge on the opposite side.
    xs = np.pad(maximum_filter1d(dx, 3, axis=1).cumsum(0), ((1, 0), (0, 0)))
    ys = np.pad(maximum_filter1d(dy, 3, axis=0).cumsum(1), ((0, 0), (1, 0)))
    chroma = np.pad(np.ptp(rgb, axis=2).cumsum(0).cumsum(1), 1)
    candidates = []
    for side in range(16, min(129, min(h, w)//2+1), 4):
        y, x = np.ogrid[1:h-side:2, 1:w-side:2]
        sides = [
            xs[y+side,x]-xs[y,x], xs[y+side,x+side]-xs[y,x+side],
            ys[y,x+side]-ys[y,x], ys[y+side,x+side]-ys[y+side,x],
        ]
        edge = np.minimum.reduce(sides)/side
        left, right = np.maximum(0,x-4),np.minimum(w-1,x+side+4)
        top, bottom = np.maximum(0,y-4),np.minimum(h-1,y+side+4)
        neighborhood = [
            (xs[y+side,left]-xs[y,left]+xs[y+side,x+4]-xs[y,x+4])/2,
            (xs[y+side,right]-xs[y,right]+xs[y+side,x+side-4]-xs[y,x+side-4])/2,
            (ys[top,x+side]-ys[top,x]+ys[y+4,x+side]-ys[y+4,x])/2,
            (ys[bottom,x+side]-ys[bottom,x]+ys[y+side-4,x+side]-ys[y+side-4,x])/2,
        ]
        contrast = np.minimum.reduce([a/(b+side) for a,b in zip(sides,neighborhood)])
        color = (chroma[y+side,x+side]-chroma[y,x+side]-chroma[y+side,x]+chroma[y,x])/(side*side)
        keep = (edge >= GRID[0][0]) & (contrast >= 1)
        yy, xx = np.nonzero(keep)
        if len(yy):
            candidates.append(np.column_stack((xx*2+1,yy*2+1,np.full(len(yy),side),edge[keep],color[keep],contrast[keep])))
    return np.concatenate(candidates) if candidates else np.empty((0,6))


def candidate_mask(candidates, rule, mask):
    edge, color, contrast = rule
    selected = candidates[(candidates[:,3]>=edge)&(candidates[:,4]>=color)&(candidates[:,5]>=contrast)]
    for x,y,side in selected[:,:3].astype(int):
        mask[max(0,y-2):y+side+2,max(0,x-2):x+side+2] = True
    return mask


def output(image, mask, path):
    regions,_ = label(mask)
    boxes = [{"box_xyxy":[x.start,y.start,x.stop,y.stop]} for y,x in find_objects(regions)]
    result = dict(status="completed",suspicious_local_patch=bool(boxes),candidates=boxes,
                  candidate_area_ratio=float(mask.mean()), image_size=list(image.size))
    save_example(image,result,mask,path)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--image", type=Path)
    parser.add_argument("--out-dir", type=Path)
    args = parser.parse_args()
    DEST.mkdir(exist_ok=True)
    if args.image:
        image = decode(args.image.read_bytes())
        rule = json.loads((DEST/"report.json").read_text())["rule"]
        _, mask = locate(extract_local(image)[1], BASELINE)
        if rule is not None:
            candidate_mask(scan(image),rule,mask)
        print(output(image,mask,args.out_dir or DEST/"single_image"))
        return
    base = json.loads((OUT/"image_results.json").read_text())
    manifest = {r["id"]:r for r in json.loads((ROOT/"rule_validation_20261124_v1/audited_manifest.json").read_text(encoding="utf8"))}
    rows = []
    for saved in base:
        row = manifest[saved["id"]]
        image = decode(Path(row["image"]).read_bytes())
        cand = scan(image)
        flags = [bool(((cand[:,3]>=e)&(cand[:,4]>=c)&(cand[:,5]>=q)).any()) for e,c,q in GRID]
        rows.append((saved, flags, cand if "coverage" in saved else None))
    def stats(index, role):
        counts = Counter()
        for row, flags, _ in rows:
            if role != "all" and row["role"] != role:
                continue
            key = row["label"]
            counts[key,"n"] += 1
            counts[key,"hit"] += bool(row["baseline"] or flags[index])
        return {k:dict(n=counts[k,"n"],hit=counts[k,"hit"]) for k,_ in counts}
    dev = [stats(i,"development") for i in range(len(GRID))]
    eligible = [i for i,s in enumerate(dev) if s["normal"]["hit"] <= .20*s["normal"]["n"]]
    selected = min(eligible,key=lambda i:(-dev[i]["pixel.rectangular_patch"]["hit"],dev[i]["normal"]["hit"])) if eligible else None
    report = dict(rule=GRID[selected] if selected is not None else None, deployed=False, development_normal_flag_cap=.20,
                  grid=[dict(rule=r,development=dev[i],all=stats(i,"all")) for i,r in enumerate(GRID)])
    if selected is not None:
        report.update({role:stats(selected,role) for role in ("development","calibration","all")})
        for saved,flags,cand in rows:
            if cand is None:
                continue
            row = manifest[saved["id"]]
            image = decode(Path(row["image"]).read_bytes())
            _, mask = locate(extract_local(image)[1],BASELINE)
            previous_mask = candidate_mask(cand,PREVIOUS,mask.copy())
            candidate_mask(cand,GRID[selected],mask)
            with np.load(row["localization_annotation"]) as data:
                truth = data["changed"].astype(bool)
            saved["new_coverage"] = float(mask[truth].mean())
            saved["new_area"] = float(mask.mean())
            saved["new_hit"] = bool(mask.any())
            saved["previous_hit"] = bool(previous_mask.any())
            output(image,mask,DEST/"examples"/saved["id"])
        (DEST/"image_results.json").write_text(json.dumps(base,indent=2),encoding="utf8")
    (DEST/"report.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print({k:v for k,v in report.items() if k!="grid"})


if __name__ == "__main__":
    main()
