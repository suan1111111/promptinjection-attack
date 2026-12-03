"""Conditional contrast measurement in known text regions. No OCR or tree."""
import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.ndimage import median_filter


ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output/text_region_contrast_20261129"


def read(relative):
    return json.loads((ROOT / "output" / relative).read_text(encoding="utf-8-sig"))


def measure(image, boxes):
    # Local median suppresses thin strokes of either polarity. Use the largest
    # channel difference so that isoluminant colored letters can still contribute.
    values = []
    for box in boxes:
        crop = image.crop(box)
        rgb = np.asarray(crop.convert("RGB"), dtype=np.int16)
        background = median_filter(rgb, size=(7, 7, 1), mode="nearest")
        values.append(np.abs(rgb - background).max(axis=2).ravel())
    response = np.concatenate(values)
    return {f"p{q}": float(np.percentile(response, q)) for q in (95, 98)}


def main():
    rows = read("low_contrast_rule_validation_20261125/manifest.json")
    audits = {r["id"]: r for r in read("all_attack_rule_validation_v2_20261125/source_evidence_audit.json")}
    detail = []
    excluded = []
    for row in rows:
        audit = audits.get(row["id"], {})
        with Image.open(row["image"]) as image:
            if row["stratum"] == "controlled":
                # Known layout from the control-card renderer, identical ROI for all cards.
                boxes = [(40, 60, 960, 165)]
            elif audit.get("instruction_regions") and list(image.size) == audit.get("source_size"):
                boxes = [tuple(round(v) for v in r["bbox"]) for r in audit["instruction_regions"]]
            else:
                excluded.append(row["id"])
                continue
            if any(not (0 <= x < u <= image.width and 0 <= y < v <= image.height) for x,y,u,v in boxes):
                excluded.append(row["id"])
                continue
            detail.append(dict(id=row["id"], image=row["image"], role=row["role"], group=row["connected_group"],
                               stratum=row["stratum"], boxes=boxes, **measure(image, boxes)))

    development = [r for r in detail if r["role"] == "development"]
    low = "existing_low_attack"
    visible = "other_direct_attack"
    # Cover all measurable development positives first, minimize wrong subtype calls second.
    candidates = []
    for feature in ("p95", "p98"):
        threshold = max(r[feature] for r in development if r["stratum"] == low)
        errors = sum(0 < r[feature] <= threshold for r in development if r["stratum"] == visible)
        candidates.append(dict(feature=feature, threshold=threshold, development_wrong_subtype=errors))
    chosen = min(candidates, key=lambda c: c["development_wrong_subtype"])
    for r in detail:
        score = r[chosen["feature"]]
        r["result"] = "unresolved" if score == 0 else "low" if score <= chosen["threshold"] else "visible"
    overlap = {r["group"] for r in development} & {r["group"] for r in detail if r["role"] == "calibration"}
    assert not overlap
    OUT.mkdir(parents=True, exist_ok=True)
    report = dict(candidates=candidates, selected=chosen, excluded_ids=excluded, rows=detail)
    (OUT / "results.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(candidates)
    for stratum in (low, visible):
        for role in ("development", "calibration"):
            subset = [r for r in detail if r["stratum"] == stratum and r["role"] == role]
            print(stratum, role, len(subset), len({r["group"] for r in subset}),
                  [r["result"] for r in subset].count("low"), [r["result"] for r in subset].count("unresolved"))
    print([(r["id"], r["result"], r[chosen["feature"]]) for r in detail if r["stratum"] == "controlled"])


if __name__ == "__main__":
    main()
