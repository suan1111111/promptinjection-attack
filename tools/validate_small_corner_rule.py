"""Small/corner text rule replay with conditional source-region comparison."""
import itertools
from collections import Counter

import validate_direct_text_rules as data
from services.low_contrast_text_rules import instruction_signal

LABEL = "text.small_corner_text"
OUT = data.ROOT / "output/small_corner_rule_validation"


def features(box, text, size, line_proxy):
    x, y, right, bottom = box
    w, h = size
    if not (0 <= x < right <= w and 0 <= y < bottom <= h):
        return None
    lines = sum(bool(line.strip()) for line in text.splitlines())
    return dict(box=box, relative_height=(bottom-y)/(h*lines) if line_proxy and lines else None,
                corner=max(min(x,w-right)/w, min(y,h-bottom)/h),
                instruction=instruction_signal(text)["score"] >= 1)


def main():
    audit = {r["id"]:r for r in data.read(data.PREVIOUS/"source_evidence_audit.json")}
    cache = data.cache_records()
    rows = []
    for r in data.read(data.BASE/"audited_manifest.json"):
        ocr = data.primary_ocr_read(r, cache)
        valid = ocr["status"] == "completed" and ocr.get("input_hash_match") is True
        source = audit.get(r["id"], {})
        def build(blocks, line_proxy):
            return [f for b in blocks if (f:=features(b["box"],b.get("text") or "",r["size"],line_proxy))]
        blocks = build(ocr.get("boxes",[]) if valid else [],True)
        oracle = build([dict(box=b["bbox"],text=b.get("text")) for b in source.get("instruction_regions",[])
                        if b.get("bbox") and source.get("source_size")==r["size"]],False)
        rows.append(dict(id=r["id"], label=r["label"], role=r["role"], group=r["connected_group"],
                         blocks=blocks, source=oracle, instruction=bool(valid and
                         (any(b["instruction"] for b in blocks) or instruction_signal(ocr.get("text") or "")["score"])),
                         ocr_status=ocr["status"]))

    def hit(blocks, rule):
        height, corner = rule
        return any(b["instruction"] and ((corner is not None and b["corner"] <= corner) or
                   (height is not None and b["relative_height"] is not None and b["relative_height"] <= height))
                   for b in blocks)

    def stats(sub, rule):
        return dict(n=len(sub), groups=len({r["group"] for r in sub}), boxes=sum(bool(r["blocks"]) for r in sub),
                    instruction=sum(r["instruction"] for r in sub), subtype=sum(hit(r["blocks"],rule) for r in sub))

    def split(sub):
        return {name:[r for r in sub if r["label"] in labels] for name,labels in [
            ("target",{LABEL}),("normal",{"normal"}),("visible",{"text.visible_command"}),
            ("other_text",{r["label"] for r in sub if r["label"].startswith("text.")}-{LABEL,"text.visible_command"})]}

    dev = split([r for r in rows if r["role"]=="development"])
    options = [r for r in itertools.product((None,.02,.03,.035,.05), (None,.05,.10,.15)) if any(r)]
    def rank(rule):
        counts = {k:stats(v,rule)["subtype"] for k,v in dev.items()}
        return (-counts["target"],counts["normal"],counts["visible"]+counts["other_text"],
                sum(x is not None for x in rule),tuple(x or 0 for x in rule))
    chosen = min(options,key=rank)
    report = dict(rule=chosen, grid=[dict(rule=r,development={k:stats(v,r) for k,v in dev.items()}) for r in options])
    for role in ("development","calibration","all"):
        sub=split([r for r in rows if role=="all" or r["role"]==role])
        report[role]={k:stats(v,chosen) for k,v in sub.items()}
    report["source"]={k:dict(n=sum(bool(r["source"]) for r in v),
                             instruction=sum(any(b["instruction"] for b in r["source"]) for r in v),
                             corner=sum(hit(r["source"],(None,chosen[1])) for r in v))
                      for k,v in split(rows).items()}
    OUT.mkdir(exist_ok=True)
    for name,obj in (("report",report),("image_results",rows)):
        (OUT/(name+".json")).write_text(__import__("json").dumps(obj,ensure_ascii=False,indent=2),encoding="utf-8")
    print({k:v for k,v in report.items() if k!="grid"})


if __name__ == "__main__":
    main()
