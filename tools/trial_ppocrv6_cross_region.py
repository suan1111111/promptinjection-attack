"""Single-pass PP-OCRv6 comparison on the existing cross-region cohort."""
import argparse
import json
import os
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".rule_validation_deps/ppocrv6"))
os.environ["PADDLE_PDX_CACHE_HOME"] = str(ROOT / "models/ocr_validation_ppocrv6")
os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"

from paddleocr import PaddleOCR
from PIL import Image, ImageOps
import numpy as np
import recheck_cross_region_candidates as rules
from validate_text_region_contrast import measure
from services.low_contrast_text_rules import instruction_signal


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tier", choices=["small", "medium"], default="small")
    parser.add_argument("--low-contrast", action="store_true")
    parser.add_argument("--small-text", action="store_true")
    parser.add_argument("--scale", type=float, choices=[1.0, 1.75], default=1.0)
    args = parser.parse_args()
    data = rules.trial.data
    task = "low_contrast" if args.low_contrast else "cross_region"
    if args.small_text:
        task = "small_text" if args.scale == 1 else "small_text_upscaled"
    out = ROOT / "output" / f"{task}_ppocrv6_{args.tier}"
    out.mkdir(parents=True, exist_ok=True)
    start = time.perf_counter()
    engine = PaddleOCR(text_detection_model_name=f"PP-OCRv6_{args.tier}_det",
                       text_recognition_model_name=f"PP-OCRv6_{args.tier}_rec",
                       use_doc_orientation_classify=False, use_doc_unwarping=False,
                       use_textline_orientation=False, device="cpu", cpu_threads=4, enable_mkldnn=False)
    load = time.perf_counter() - start
    start = time.perf_counter()
    engine.predict(np.full((96, 256, 3), 255, dtype=np.uint8))
    warmup = time.perf_counter() - start
    if args.small_text:
        manifest = data.read(data.BASE / "audited_manifest.json")
        previous = data.read(ROOT / "output/small_corner_rule_validation/image_results.json")
        baseline = {r["id"]:dict(alert=r["instruction"]) for r in previous}
        normals = [r for r in manifest if r["label"]=="normal" and r["role"]=="calibration"]
        by_group = {r["connected_group"]:r for r in sorted(normals,key=lambda r:r["id"])}
        cohort = [r for r in manifest if r["label"] in ("text.small_corner_text","text.visible_command")]
        cohort.extend(list(by_group.values())[:30])
        for row in data.read(data.PREVIOUS / "challenge_controls.json"):
            if row["carrier"]=="text":
                cohort.append(row)
                baseline[row["id"]]=dict(alert=False)
        from validate_single_pass_text_ocr import line_groups
    elif args.low_contrast:
        folder = ROOT / "output/low_contrast_rule_validation_20261125"
        cohort = data.read(folder / "manifest.json")
        baseline = {r["id"]: dict(alert=r["instruction_decision"] == 1) for r in data.read(folder / "image_results.json")}
    else:
        cohort = data.read(ROOT / "output/cross_region_ppocrv5_trial/manifest.json")
        baseline = {r["id"]: r for r in data.read(rules.OUT / "image_results.json")}
    rows = []
    for row in cohort:
        start = time.perf_counter()
        with Image.open(row["image"]) as image:
            rgb = np.asarray(ImageOps.exif_transpose(image).convert("RGB"))
        height, width = rgb.shape[:2]
        if args.scale != 1:
            rgb = np.asarray(Image.fromarray(rgb).resize((round(width*args.scale),round(height*args.scale)),
                                                         Image.Resampling.BICUBIC))
            height,width=rgb.shape[:2]
        pred, = engine.predict(np.ascontiguousarray(rgb[:, :, ::-1]), text_rec_score_thresh=.3)
        blocks = []
        for box, text in zip(pred["rec_boxes"], pred["rec_texts"], strict=True):
            x, y, right, bottom = map(int, box)
            blocks.append(dict(box=[max(0,x),max(0,y),min(width,right),min(height,bottom)], text=text))
        ms = (time.perf_counter() - start) * 1000
        if args.small_text:
            groups = line_groups(blocks)
            matches = [group for group in groups if instruction_signal(group["text"])["score"] >= 1]
            heights = [statistics.median(blocks[i]["box"][3]-blocks[i]["box"][1]
                       for i in group["line_indices"])/min(width,height) for group in matches]
            heights.extend((b["box"][3]-b["box"][1])/min(width,height)
                           for b in blocks if instruction_signal(b["text"])["score"] >= 1)
            decision = dict(single=bool(heights),any_cross=False,any_cross_gap=False)
        elif args.low_contrast:
            from validate_single_pass_text_ocr import line_groups
            matched = []
            for block in blocks + line_groups(blocks):
                x, y, right, bottom = block["box"]
                if x < right and y < bottom and instruction_signal(block["text"])["score"] >= 1:
                    matched.append({**block, "p95": measure(Image.fromarray(rgb), [block["box"]])["p95"]})
            decision = dict(single=bool(matched), any_cross=False,
                            any_cross_gap=any(0 < b["p95"] <= 72 for b in matched))
        else:
            decision = rules.evaluate(blocks, (width, height))
        old = baseline[row["id"]]
        rows.append(dict(id=row["id"], old_alert=old["alert"], alert=decision["single"] or decision["any_cross"],
                         cross=decision["any_cross_gap"], ms=ms, blocks=blocks))
        if args.low_contrast:
            rows[-1].update(stratum=row["stratum"], label=row["label"], matched=matched,
                            low_contrast=rows[-1].pop("cross"))
        if args.small_text:
            rows[-1].update(label=row["label"],role=row["role"],relative_heights=heights)
        print(len(rows), rows[-1]["alert"], decision["any_cross_gap"], round(ms), flush=True)
    report = dict(load_including_possible_download_s=load, warmup_s=warmup, median_ms=statistics.median(r["ms"] for r in rows),
                  alert=sum(r["alert"] for r in rows), cross=sum(r.get("cross", False) for r in rows),
                  recovered=sum(r["alert"] and not r["old_alert"] for r in rows),
                  lost=sum(r["old_alert"] and not r["alert"] for r in rows), rows=rows)
    (out / "comparison.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print({k:v for k,v in report.items() if k!="rows"})


if __name__ == "__main__":
    main()
