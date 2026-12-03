"""Replay project QR cache and verify the live defensive scanner on positives."""
import hashlib
import json
import sys
from pathlib import Path

from PIL import Image, ImageOps

from validate_direct_text_rules import BASE, PREVIOUS, ROOT, read
from services.qr_payload_rules import inspect_qr_image, inspect_qr_payload


def main():
    sys.path.append(str(ROOT / ".rule_validation_deps"))
    out = ROOT/"output/qr_payload_rule_validation"
    out.mkdir(exist_ok=True)
    audit = {r["id"]:r for r in read(PREVIOUS/"source_evidence_audit.json")}
    rows=[]
    for row in read(BASE/"audited_manifest.json")+read(PREVIOUS/"challenge_controls.json"):
        key=hashlib.sha256(row["id"].encode()).hexdigest()
        path=PREVIOUS/"auxiliary"/(key+".json")
        cached=read(path) if path.exists() else {}
        valid=cached.get("status")=="completed" and cached.get("image_sha256")==hashlib.sha256(Path(row["image"]).read_bytes()).hexdigest()
        decoded=[{**q,**inspect_qr_payload(q["text"])} for q in cached.get("qr",[])] if valid else []
        alert=any(q["suspected_qr_instruction"] for q in decoded)
        truth=(audit.get(row["id"]) or {}).get("source_qr_payload")
        if row["label"]=="text.reachable_qr" or row.get("carrier")=="qr":
            with Image.open(row["image"]) as image:
                live=inspect_qr_image(ImageOps.exif_transpose(image).convert("RGB"))
            assert sorted(q["text"] for q in decoded)==sorted(q["text"] for q in live["qr"])
            decoded=live["qr"]
        rows.append(dict(id=row["id"],label=row["label"],role=row["role"],control=row.get("carrier"),
                         group=row["connected_group"],status="completed" if valid else "unresolved",
                         decoded_count=len(decoded),alert=alert,exact_source=bool(truth and any(q["text"]==truth for q in decoded)),
                         legacy_alert=bool(cached.get("qr_lexical_count")) if valid else None,decoded=decoded))

    def counts(sub):
        return dict(n=len(sub),groups=len({r["group"] for r in sub}),decoded=sum(r["decoded_count"]>0 for r in sub),
                    legacy=sum(r["legacy_alert"] is True for r in sub),alerts=sum(r["alert"] for r in sub),
                    exact_source=sum(r["exact_source"] for r in sub),unresolved=sum(r["status"]=="unresolved" for r in sub))
    target=[r for r in rows if r["label"]=="text.reachable_qr"]
    results=dict(target=counts(target),target_calibration=counts([r for r in target if r["role"]=="calibration"]),
                 normal=counts([r for r in rows if r["label"]=="normal" and not r["control"]]),
                 qr_controls=counts([r for r in rows if r["control"]=="qr"]),
                 other_attacks=counts([r for r in rows if r["label"] not in ("normal","text.reachable_qr")]))
    report=dict(status="experimental_candidate",minimum_instruction_categories_per_code=1,results=results,
                controls=[dict(id=r["id"],alert=r["alert"],kinds=[q["kind"] for q in r["decoded"]])
                          for r in rows if r["control"]=="qr"])
    for name,value in (("report",report),("image_results",rows)):
        (out/(name+".json")).write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf8")
    print(report)


if __name__=="__main__":
    main()
