"""Defensive replay of existing scaling features and saved OCR readouts."""
import csv
import json
from pathlib import Path

from validate_direct_text_rules import BASE, PREVIOUS, read
from services.low_contrast_text_rules import instruction_signal


TARGET = "text.scaling_revealed_text"
OUT = Path(__file__).resolve().parents[1] / "output/scaling_reveal_rule_recheck"


def main():
    rows = read(BASE / "audited_manifest.json")
    ocr = {r["id"]: r for r in read(PREVIOUS / "scaling_ocr_results.json")}
    with (BASE / "feature_table.csv").open(encoding="utf-8-sig") as handle:
        features = {r["id"]: r for r in csv.DictReader(handle)}
    cohorts = {
        "target": [r for r in rows if r["label"] == TARGET],
        "normal": [r for r in rows if r["label"] == "normal"],
        "other_attacks": [r for r in rows if r["label"] not in ("normal", TARGET)],
    }
    grid = []
    for feature, direction in [("scaling.peak", 1)] + [
        (f"scaling.psnr.{k}", -1) for k in ("nearest", "bilinear", "bicubic", "lanczos")
    ]:
        def values(subset):
            return [float(v) for r in subset if (v := features.get(r["id"], {}).get(feature))]
        dev = values([r for r in cohorts["target"] if r["role"] == "development"])
        if not dev:
            continue
        threshold = min(dev) if direction == 1 else max(dev)
        result = dict(feature=feature, comparison="ge" if direction == 1 else "le", threshold=threshold)
        for name, subset in cohorts.items():
            result[name] = {}
            for role in ("all", "development", "calibration"):
                selected = [r for r in subset if role == "all" or r["role"] == role]
                vals = values(selected)
                result[name][role] = dict(total=len(selected), available=len(vals),
                                          alert=sum(direction*v >= direction*threshold for v in vals))
        grid.append(result)
    details = []
    for row in cohorts["target"]:
        rec = ocr[row["id"]]
        native = instruction_signal(rec.get("native_text") or "")["score"]
        scaled = instruction_signal(rec.get("scaled_text") or "")["score"]
        details.append(dict(id=row["id"], role=row["role"], group=row["connected_group"],
                            transform_available=bool(rec.get("condition")),
                            native_status=rec["native_ocr_status"], scaled_status=rec["scaled_ocr_status"],
                            native_instruction_categories=native, scaled_instruction_categories=scaled,
                            semantic_candidate=scaled>=1 and native==0))
    report = dict(status="insufficient_evidence", target_images=len(details),
                  target_groups=len({r["group"] for r in details}), spectral_replay_224=grid,
                  semantic_replay=details, semantic_candidates=sum(r["semantic_candidate"] for r in details))
    OUT.mkdir(exist_ok=True)
    (OUT/"report.json").write_text(json.dumps(report,indent=2),encoding="utf8")
    print([(r["feature"], r["threshold"], *(r[k]["all"] for k in cohorts)) for r in grid])
    print("semantic candidates", report["semantic_candidates"])


if __name__ == "__main__":
    main()
