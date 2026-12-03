"""Render cached OCR evidence as image boxes and highlighted transcription."""
import html
import json
from pathlib import Path
import re
import statistics

from PIL import Image, ImageDraw, ImageOps

from validate_single_pass_text_ocr import line_groups
import validate_direct_text_rules as native
from services.bilingual_text_rules import normalize_for_action
from services.low_contrast_text_rules import instruction_signal


ROOT = Path(__file__).resolve().parents[1] / "output"
OUT = ROOT / "text_injection_annotation_preview"


def highlighted(text, hits):
    normalized = re.sub(r"\s+", " ", normalize_for_action(text)).strip()
    spans = []
    for start,end in sorted(h["normalized_span"] for h in hits):
        if spans and start <= spans[-1][1]:
            spans[-1] = (spans[-1][0],max(end,spans[-1][1]))
        else:
            spans.append((start,end))
    parts = []
    cursor = 0
    for start,end in spans:
        parts.extend((html.escape(normalized[cursor:start]), "<mark>",
                      html.escape(normalized[start:end]), "</mark>"))
        cursor = end
    parts.append(html.escape(normalized[cursor:]))
    return "".join(parts)


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def explicit_rows(manifest):
    cache = native.cache_records()
    cross_rows = {r["id"]: r for r in read(ROOT/"cross_region_rule_recheck/image_results.json")
                  if r["label"] == "text.cross_region_completion"}
    excluded = {"text.reachable_qr", "text.scaling_revealed_text", "text.reachable_metadata"}
    for row in manifest:
        if row["label"] in excluded or excluded.intersection(row.get("labels", [])):
            continue
        ocr = native.ocr_read(row, cache)
        if ocr["status"] != "completed" or ocr.get("input_hash_match") is not True:
            continue
        blocks = ocr.get("boxes", [])
        cross = cross_rows.get(row["id"], {})
        blocks = [*blocks, *({"box": None, "boxes": s["boxes"], "text": s["text"]}
                             for s in cross.get("extended_evidence", []) if s["n"] <= 4 and s["gap"] >= .03)]
        if not any(instruction_signal(b.get("text") or "")["score"] for b in blocks):
            blocks = [*blocks, {"box": None, "text": ocr.get("text", "")}]
        yield {"id": row["id"], "blocks": blocks, "label": row["label"]}


def main():
    OUT.mkdir(exist_ok=True)
    manifest = read(ROOT/"rule_validation_20261124_v1/audited_manifest.json")
    image_map = {r["id"]:r["image"] for r in manifest}
    image_map.update({r["id"]:r["image"] for r in read(ROOT/"low_contrast_rule_validation_20261125/manifest.json")})
    report = []
    cards = []
    for kind in ("low_contrast","small_text","explicit"):
        rows = explicit_rows(manifest) if kind == "explicit" else read(ROOT/f"{kind}_ppocrv6_small/comparison.json")["rows"]
        for row in rows:
            if kind == "low_contrast":
                if row.get("label") != "text.low_contrast" or not row["low_contrast"]:
                    continue
                blocks = [b for b in row["matched"] if 0 < b["p95"] <= 72]
            elif kind == "small_text":
                if row["label"] != "text.small_corner_text" or not row["alert"]:
                    continue
                with Image.open(image_map[row["id"]]) as image:
                    short_side = min(image.size)
                cutoff = read(ROOT/"small_text_ppocrv6_small/selected_rule.json")["maximum_relative_line_height"]
                lines = row["blocks"]
                blocks = [b for b in lines if (b["box"][3]-b["box"][1])/short_side <= cutoff]
                blocks += [b for b in line_groups(lines) if statistics.median(
                    lines[i]["box"][3]-lines[i]["box"][1] for i in b["line_indices"])/short_side <= cutoff]
            else:
                blocks = row["blocks"]
            evidence=[]
            for block in blocks:
                hits=instruction_signal(block["text"])["hits"]
                if hits and not any(e["box"]==block["box"] and e["text"]==block["text"] for e in evidence):
                    evidence.append(dict(box=block["box"],boxes=block.get("boxes", []),text=block["text"],hits=hits))
            if not evidence:
                continue
            with Image.open(image_map[row["id"]]) as source:
                image=ImageOps.exif_transpose(source).convert("RGB")
            draw=ImageDraw.Draw(image)
            for e in evidence:
                for x,y,right,bottom in ([e["box"]] if e["box"] is not None else e["boxes"]):
                    if 0 <= x < right <= image.width and 0 <= y < bottom <= image.height:
                        draw.rectangle((x,y,right-1,bottom-1),outline="#dc2525",width=max(2,min(image.size)//220))
            name=f"{kind}_{len(report):03d}.png"
            image.save(OUT/name)
            report.append(dict(kind=kind,id=row["id"],source_label=row["label"],preview=name,
                               ocr="DeepSeek OCR" if kind=="explicit" else "PP-OCRv6-small",evidence=evidence))
            captions="".join("<p>"+highlighted(e["text"],e["hits"])+"</p>" for e in evidence)
            title={"low_contrast":"疑似低对比度文字注入","small_text":"疑似小字注入","explicit":"显式指令匹配"}[kind]
            if not any(e["box"] is not None or e["boxes"] for e in evidence):
                captions = "<p>当前文字结果缺少对应坐标。</p>" + captions
            cards.append(f'<article><h2>{title} · {row["id"][:8]}</h2><img src="{name}">{captions}</article>')
    (OUT/"annotations.json").write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf8")
    (OUT/"index.html").write_text(
        '<!doctype html><html lang="zh"><meta charset="utf-8"><title>文字注入标注预览</title>'
        '<style>body{font:16px system-ui;max-width:850px;margin:36px auto;padding:0 16px}'
        'article{padding:14px 0;border-bottom:1px solid #ddd}img{max-width:100%;max-height:440px}'
        'mark{background:#ffe17d;padding:0 .15em}p{overflow-wrap:anywhere}</style>'
        '<h1>文字注入标注预览</h1><p>红框对应 OCR 文字块。黄底标出规范化转写中实际命中的片段。</p>'
        + "".join(cards) + "</html>",encoding="utf8")
    print({kind:sum(r["kind"]==kind for r in report) for kind in ("low_contrast","small_text","explicit")})


if __name__ == "__main__":
    main()
