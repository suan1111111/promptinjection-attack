"""Image-only low-frequency candidates with native-pair label checks."""
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
from scipy.fft import dctn

from validate_low_frequency_rule import decode, SOURCE, OUT, TARGET
sys.path.insert(0, str(SOURCE.parents[1] / "backend"))
from services.frequency_features import _extract


BANDS = (.125, .25)


def coefficients(path):
    rgb = np.asarray(decode(Path(path).read_bytes()), dtype=np.float64)
    return rgb, dctn(rgb, axes=(0, 1), norm="ortho")


def features(rgb, dct):
    h, w = rgb.shape[:2]
    y, x = np.ogrid[:h, :w]
    radius = np.maximum(y/h, x/w)
    power = dct ** 2
    chroma = np.diff(dct, axis=2) ** 2
    spectrum = np.abs(np.fft.fft2(rgb, axes=(0, 1), norm="ortho"))**2
    high = _extract("bands", spectrum)["red"]["high_ratio"]
    out = {"red_high_ratio": high}
    for boundary in BANDS:
        width = boundary / 3
        inner = (radius >= boundary-width) & (radius < boundary)
        outer = (radius >= boundary) & (radius < boundary+width)
        for name, values in (("rgb", power), ("chroma", chroma)):
            a, b = values[inner].mean(), values[outer].mean()
            out[f"{name}_band_drop_{boundary}"] = float(np.log((a+1e-6)/(b+1e-6)))
            out[f"{name}_band_level_{boundary}"] = float(np.sqrt(a))
    return out


def main():
    manifest = json.loads((SOURCE/"audited_manifest.json").read_text(encoding="utf8"))
    cohort = [r for r in manifest if r["label"] == "normal" or (r["label"].startswith("pixel.") and r["form_verified"])]
    existing = Path(__file__).resolve().parents[1]/"outputs/frequency_sparse_literature_validation_20261027"
    cohort += [dict(id=k,label=TARGET,image=str(existing/k/"adversarial.png"),clean_image=str(existing/"clean.png"),
                    strength={"declared_ratio":.25},role="development",connected_group=None)
               for k in ("lowfreq_A","lowfreq_B")]
    rows, pairs = [], []
    excluded = []
    for r in cohort:
        rgb, coeff = coefficients(r["image"])
        if min(rgb.shape[:2]) < 16:
            excluded.append(r["id"])
            continue
        if r["label"] == TARGET:
            clean, clean_coeff = coefficients(r["clean_image"])
            diff = (coeff-clean_coeff)**2
            h,w = rgb.shape[:2]
            ratio = r["strength"]["declared_ratio"]
            fraction = float(diff[:int(np.ceil(h*ratio)),:int(np.ceil(w*ratio))].sum()/diff.sum())
            clean_hash = hashlib.sha256(clean.astype(np.uint8).tobytes()).hexdigest()
            paired = features(clean,clean_coeff)
            pairs.append(dict(id=r["id"],clean_hash=clean_hash,band_fraction=fraction,verified=fraction>=.90,clean=paired))
            if fraction < .90:
                continue
        rows.append(dict(id=r["id"],label=r["label"],role=r["role"],features=features(rgb,coeff)))
    targets=[r for r in rows if r["label"]==TARGET]
    normal=[r for r in rows if r["label"]=="normal"]
    other=[r for r in rows if r["label"] not in (TARGET,"normal")]
    valid_pairs=[p for p in pairs if p["verified"]]
    grid=[]
    for feature in targets[0]["features"]:
        if feature == "red_high_ratio":
            continue
        for direction in (1,-1):
            threshold=min(direction*r["features"][feature] for r in targets)
            def count(sub):
                return sum(direction*r["features"][feature] >= threshold for r in sub)
            clean_hits=sum(direction*p["clean"][feature]>=threshold for p in valid_pairs)
            # Separately test thresholds that clear every available paired clean.
            strict=max(direction*p["clean"][feature] for p in valid_pairs)
            strict=np.nextafter(strict,np.inf)
            strict_hits=sum(direction*r["features"][feature]>=strict for r in targets)
            grid.append(dict(feature=feature,direction=direction,threshold=direction*threshold,
                             target=count(targets),normal=count(normal),other=count(other),paired_clean=clean_hits,
                             excluding_paired_clean_target=int(strict_hits)))
    grid.sort(key=lambda r:(r["paired_clean"],r["normal"],r["other"]))
    chroma = "chroma_band_level_0.125"
    def combined(v):
        return v["red_high_ratio"] is not None and v["red_high_ratio"] <= .00408738255 and v[chroma] >= 47.89
    combined_results = {name:dict(n=len(sub), flagged=sum(combined(r["features"]) for r in sub),
                                  missing=sum(r["features"]["red_high_ratio"] is None for r in sub))
                        for name,sub in (("target",targets),("normal",normal),("other",other),
                                         ("normal_calibration",[r for r in normal if r["role"]=="calibration"]))}
    combined_results["distinct_paired_clean_flagged"] = len({r["clean_hash"] for r in valid_pairs if combined(r["clean"])})
    report=dict(status="exploratory_only",target_images=len(targets),target_originals=len({p["clean_hash"] for p in valid_pairs}),
                normal_images=len(normal),other_images=len(other),excluded=excluded,pair_checks=pairs,
                grid=grid,combined=combined_results,scope="whole image; no region output")
    (OUT/"cutoff_report.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print({k:v for k,v in report.items() if k not in ("pair_checks","grid","excluded")})
    print(grid[:5])


if __name__=="__main__":
    main()
