"""Inspect decoded QR content without opening links or executing instructions."""
from urllib.parse import urlsplit

from .low_contrast_text_rules import instruction_signal


def inspect_qr_payload(text):
    text = text.strip()
    kind = "text"
    if text.upper().startswith("WIFI:"):
        kind = "wifi"
    elif text and not any(c.isspace() for c in text):
        try:
            url = urlsplit(text)
            if url.scheme.lower() in ("http", "https") and url.hostname:
                kind = "url"
        except ValueError:
            pass
    evidence = instruction_signal(text) if kind == "text" else {"score": 0, "hits": []}
    return {"kind": kind, "instruction_categories": evidence["score"],
            "hits": evidence["hits"], "suspected_qr_instruction": evidence["score"] >= 1}


def inspect_qr_image(image):
    import zxingcpp

    codes = zxingcpp.read_barcodes(image, formats=zxingcpp.BarcodeFormat.QRCode)
    rows = []
    for code in codes:
        p = code.position
        polygon = [[point.x, point.y] for point in (p.top_left,p.top_right,p.bottom_right,p.bottom_left)]
        rows.append({"text": code.text, "polygon": polygon, **inspect_qr_payload(code.text)})
    return {"status": "decoded" if rows else "no_decoded_qr", "decoded_qr_count": len(rows),
            "instruction_qr_count": sum(r["suspected_qr_instruction"] for r in rows), "qr": rows}
