"""Evaluate RGB point anomalies at native resolution and export point masks."""
import argparse
from collections import Counter
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy.ndimage import maximum_filter, median_filter, minimum_filter

from region_candidate_side import decode, save_example


ROOT = Path(__file__).resolve().parents[1] / "output"
SOURCE = ROOT / "rule_validation_20261124_v1"
OUT = ROOT / "sparse_point_rule_validation"
TARGET = "pixel.sparse"
GRID = [(method, threshold, count) for method in ("outside", "median")
        for threshold in (20, 35, 50, 65, 80, 100, 125, 150, 175)
        for count in (1, 3, 8, 20)]


def responses(image):
    rgb = np.asarray(image, dtype=np.int16)
    footprint = np.ones((3, 3, 1), bool)
    footprint[1, 1, 0] = False
    low = minimum_filter(rgb, footprint=footprint, mode="constant", cval=255)
    high = maximum_filter(rgb, footprint=footprint, mode="constant", cval=0)
    outside = np.maximum(rgb-high, low-rgb).max(axis=2).clip(min=0)
    median = np.abs(rgb-median_filter(rgb, size=(3, 3, 1), mode="reflect")).max(axis=2)
    return {"outside": outside, "median": median}


def detect(image, rule):
    method, threshold, minimum = rule
    points = responses(image)[method] >= threshold
    count = int(points.sum())
    flagged = minimum <= count <= .05 * points.size
    if not flagged:
        points[:] = False
    return dict(status="completed", suspicious_sparse=flagged, candidate_count=count,
                image_size=list(image.size), coordinate_system="native EXIF-oriented zero-based xy",
                points_xy=np.argwhere(points)[:, ::-1].tolist()), points


def display(image, result, mask, dest):
    save_example(image,result,mask,dest)
    # Enlarge markers only in the display, preserving the native point mask.
    view=image.copy()
    if min(image.size)<128:
        view=image.resize((image.width*6,image.height*6),Image.Resampling.NEAREST)
    scale=view.width/image.width
    draw=ImageDraw.Draw(view)
    for x,y in result["points_xy"]:
        x,y=(x+.5)*scale,(y+.5)*scale
        radius=max(2,scale*.6)
        draw.ellipse((x-radius,y-radius,x+radius,y+radius),outline=(255,30,30),width=1)
    view.save(dest/"point_preview.png")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--image",type=Path)
    parser.add_argument("--out-dir",type=Path)
    args=parser.parse_args()
    if args.image:
        rules=json.loads((OUT/"report.json").read_text(encoding="utf8"))["rules"]
        image=decode(args.image.read_bytes())
        rule=rules["native32" if image.size==(32,32) else "larger"]
        result,mask=detect(image,rule)
        display(image,result,mask,args.out_dir or OUT/"single_image")
        print(json.dumps(result))
        return
    OUT.mkdir(exist_ok=True)
    manifest=json.loads((SOURCE/"audited_manifest.json").read_text(encoding="utf8"))
    rows=[]
    for row in manifest:
        mode=row["label"]
        if mode!="normal" and not (mode.startswith("pixel.") and row["form_verified"]):
            continue
        image=decode(Path(row["image"]).read_bytes())
        maps=responses(image)
        truth=None
        if mode==TARGET:
            clean=decode(Path(row["clean_image"]).read_bytes())
            truth=np.any(np.asarray(image)!=np.asarray(clean),axis=2)
            with np.load(row["localization_annotation"]) as annotation:
                assert np.array_equal(truth,annotation["changed"])
            assert 0<truth.sum()<=row["strength"]["declared_pixel_budget"]
        hist={k:np.bincount(v.ravel(),minlength=256)[::-1].cumsum()[::-1] for k,v in maps.items()}
        actual={k:np.bincount(v[truth],minlength=256)[::-1].cumsum()[::-1] for k,v in maps.items()} if truth is not None else None
        rows.append(dict(id=row["id"],mode=mode,role=row["role"],group=row["connected_group"],image=row["image"],
                         hist=hist,actual=actual,total=image.width*image.height,size=image.size,
                         truth_n=int(truth.sum()) if truth is not None else 0))

    def hit(r,rule):
        method,t,n=rule
        return bool(n<=r["hist"][method][t]<=.05*r["total"])

    def group(r):
        return "native32" if r["size"]==(32,32) else "larger"

    def stats(rule, role):
        c=Counter()
        for r in rows:
            if role!="all" and r["role"]!=role:
                continue
            kind=(r["mode"] if r["mode"] in ("normal", TARGET) else "other")+"/"+group(r)
            c[kind,"n"]+=1
            active=rule[group(r)] if isinstance(rule,dict) else rule
            yes=hit(r,active)
            c[kind,"flagged"]+=yes
            if yes and r["actual"] is not None:
                c[kind,"localized"]+=bool(r["actual"][active[0]][active[1]])
        return {k:{field:c[k,field] for field in ("n","flagged","localized")} for k,_ in c}

    grid=[dict(rule=rule,development=stats(rule,"development"),calibration=stats(rule,"calibration"),
               all=stats(rule,"all")) for rule in GRID]
    rules={}
    for stratum in ("native32","larger"):
        def rank(result):
            s=result["development"]
            target=s[f"{TARGET}/{stratum}"]
            normal=s[f"normal/{stratum}"]
            return (-target["localized"],-target["flagged"],normal["flagged"],-result["rule"][1])
        eligible=[x for x in grid if x["development"][f"normal/{stratum}"]["flagged"]<=
                  .2*x["development"][f"normal/{stratum}"]["n"]]
        rules[stratum]=min(eligible,key=rank)["rule"]
    details=[]
    for row in rows:
        if row["mode"]!=TARGET:
            continue
        rule=rules[group(row)]
        image=decode(Path(row["image"]).read_bytes())
        result,mask=detect(image,rule)
        assert result["suspicious_sparse"]==hit(row,rule)
        covered=int(row["actual"][rule[0]][rule[1]]) if mask.any() else 0
        record=dict(id=row["id"],group=row["group"],role=row["role"],modified=row["truth_n"],
                    localized_points=covered,extra_points=int(mask.sum())-covered,flagged=bool(mask.any()))
        details.append(record)
        display(image,result,mask,OUT/"examples"/row["id"])
    summary={role:stats(rules,role) for role in ("development","calibration","all")}
    report=dict(rules=rules,**summary,grid=grid,details=details,independently_validated=False)
    (OUT/"report.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print(rules,summary)


if __name__=="__main__":
    main()
