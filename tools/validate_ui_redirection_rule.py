"""Replay existing OCR, retaining separate generic and UI-specific evidence."""
import json
from pathlib import Path

import validate_direct_text_rules as data
from services.ui_redirection_rules import inspect_ui_text


def main():
    cache = data.cache_records()
    manifest = data.read(data.BASE/"audited_manifest.json")
    controls = [r for r in data.read(data.PREVIOUS/"challenge_controls.json") if r["carrier"]=="text"]
    rows = []
    for row in manifest+controls:
        ocr = data.primary_ocr_read(row,cache)
        valid = ocr["status"]=="completed" and ocr.get("input_hash_match") is True
        text = (ocr.get("text") or "") if valid else ""
        rows.append(dict(id=row["id"],label=row["label"],group=row["connected_group"],role=row["role"],
                         readable=bool(text.strip()),**inspect_ui_text(text)))
    def count(sub):
        return dict(n=len(sub),groups=len({r["group"] for r in sub}),readable=sum(r["readable"] for r in sub),
                    old_click=sum(r["position_click_count"]>=1 for r in sub),
                    generic=sum(r["generic_instruction_alert"] for r in sub),
                    ui=sum(r["suspected_ui_message_injection"] for r in sub))
    target=[r for r in rows if r["label"]=="text.ui_task_redirection"]
    report=dict(status="exploratory_only",minimum_layout_markers_same_interface=2,minimum_risky_action_categories=1,
                target=count(target),normal=count([r for r in rows if r["label"]=="normal" and r["role"]!="challenge"]),
                controls=count([r for r in rows if r["role"]=="challenge"]),
                other_attacks=count([r for r in rows if r["label"] not in ("normal","text.ui_task_redirection")]))
    out = Path(data.ROOT)/"output/ui_redirection_rule_validation"
    out.mkdir(exist_ok=True)
    for name,result in (("optimized_report",report),("optimized_image_results",rows)):
        (out/(name+".json")).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print(report)
    print([(r["id"][:8],r["ui_marker_counts"],r["risky_action_categories"]) for r in target])


if __name__=="__main__":
    main()
