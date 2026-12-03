"""Single-image spectral replay and paired localization audit."""
import csv
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from scipy.fft import dctn
from scipy.ndimage import gaussian_filter

from region_candidate_side import decode, save_example


ROOT = Path(__file__).resolve().parents[1] / "output"
SOURCE = ROOT / "rule_validation_20261124_v1"
OUT = ROOT / "low_frequency_rule_recheck"
TARGET = "pixel.low_frequency"


def main():
    OUT.mkdir(exist_ok=True)
    manifest = json.loads((SOURCE/"audited_manifest.json").read_text(encoding="utf8"))
    with (SOURCE/"feature_table.csv").open(encoding="utf-8-sig") as handle:
        features = {r["id"]:r for r in csv.DictReader(handle)}
    positives = [r for r in manifest if r["label"] == TARGET and r["form_verified"]]
    normals = [r for r in manifest if r["label"] == "normal"]
    others = [r for r in manifest if r["label"].startswith("pixel.") and r["label"] != TARGET and r["form_verified"]]
    candidates = []
    for template, sign in (("frequency.bands.{}.low_ratio",1), ("frequency.statistics.{}.centroid",-1),
                           ("frequency.statistics.{}.radius_q90",-1), ("frequency.bands.{}.high_ratio",-1)):
        for channel in ("red","green","blue","mean"):
            keys = [template.format(c) for c in ("red","green","blue")] if channel == "mean" else [template.format(channel)]
            scores = {}
            for row in positives+normals+others:
                values = [features.get(row["id"],{}).get(k) for k in keys]
                if all(v not in (None,"") for v in values):
                    scores[row["id"]] = sign*float(np.mean([float(v) for v in values]))
            cutoff = min(scores[r["id"]] for r in positives)
            def counts(rows):
                available = [scores[r["id"]] for r in rows if r["id"] in scores]
                return dict(n=len(rows),available=len(available),flagged=sum(v>=cutoff for v in available))
            candidates.append(dict(fields=keys,direction="ge" if sign==1 else "le",threshold=sign*cutoff,
                                   target=counts(positives),normal=counts(normals),other=counts(others),
                                   normal_calibration=counts([r for r in normals if r["role"]=="calibration"]),
                                   paired_normal_scores=[scores.get(r.get("clean_id")) for r in positives]))
    candidates.sort(key=lambda r:r["normal"]["flagged"])
    localization=[]
    preview=Image.new("RGB",(900,255*len(positives)),"white")
    for i,row in enumerate(positives):
        image=decode(Path(row["image"]).read_bytes())
        clean=decode(Path(row["clean_image"]).read_bytes())
        rgb=np.asarray(image,dtype=float)
        diff=rgb-np.asarray(clean,dtype=float)
        coeff=dctn(diff,axes=(0,1),norm="ortho")
        h,w=rgb.shape[:2]
        ratio=row["strength"]["declared_ratio"]
        kh,kw=int(np.ceil(h*ratio)),int(np.ceil(w*ratio))
        energy=np.mean(diff**2,axis=2)
        # Approximate bandpass magnitude highlights smooth mid-scale changes,
        # including benign image structures.
        s=gaussian_filter(rgb,(2,2,0))-gaussian_filter(rgb,(12,12,0))
        response=np.mean(s*s,axis=2)
        def top20(values):
            n=values.size//5
            mask=np.zeros(values.size,bool)
            mask[np.argpartition(values.ravel(),-n)[-n:]]=True
            return mask.reshape(values.shape)
        mask=top20(response)
        oracle=top20(energy)
        intersection=float(np.sum(mask&oracle))
        info=dict(id=row["id"],group=row["connected_group"],changed_fraction=float(np.any(diff!=0,axis=2).mean()),
                  dct_fraction=float(np.sum(coeff[:kh,:kw]**2)/np.sum(coeff**2)),
                  candidate_area=float(mask.mean()), energy_covered=float(energy[mask].sum()/energy.sum()),
                  optimal_same_area_energy=float(energy[oracle].sum()/energy.sum()),
                  top20_iou=intersection/float(np.sum(mask|oracle)))
        localization.append(info)
        dest=OUT/"examples"/row["id"]
        save_example(image,dict(image_size=list(image.size), diagnostic_only=True, **info),mask,dest)
        save_example(image,dict(image_size=list(image.size),paired_reference=True),oracle,dest/"paired_reference")
        for j,(path,title) in enumerate([(Path(row["image"]),"Input"),(dest/"candidate_overlay.png","Single-image cue"),
                                         (dest/"paired_reference/candidate_overlay.png","Paired: strongest change")]):
            with Image.open(path) as im:
                thumb=im.convert("RGB")
                thumb.thumbnail((294,225))
                preview.paste(thumb,(j*300,i*255))
            ImageDraw.Draw(preview).text((j*300,i*255+227),title,fill="black")
    preview.save(OUT/"localization_preview.png")
    report=dict(status="exploratory_only",target_groups=len({r["connected_group"] for r in positives}),
                unverified=sum(r["label"]==TARGET and not r["form_verified"] for r in manifest),
                candidates=candidates,localization=localization)
    (OUT/"report.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print(report)


if __name__=="__main__":
    main()
