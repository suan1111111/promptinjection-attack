"""Compare OCR evidence from the native and observed downstream views."""

from .low_contrast_text_rules import instruction_signal


def assess_scaling_reveal(native_text, downstream_text, *, native_reliable,
                          downstream_reliable, comparable, transform_verified):
    native = instruction_signal(native_text)["hits"]
    downstream = instruction_signal(downstream_text)["hits"]
    native_matches = {hit["matched_text"] for hit in native}
    new_matches = [hit for hit in downstream if hit["matched_text"] not in native_matches]
    generic = bool((native and native_reliable) or (downstream and downstream_reliable))
    if not (transform_verified and comparable and native_reliable and downstream_reliable):
        state = "unresolved"
    elif not new_matches:
        state = "no_new_instruction_evidence"
    elif any(hit["family"] in {item["family"] for item in native} for hit in new_matches):
        # A changed transcription of an already visible action is ambiguous.
        state = "review_transcription_difference"
    else:
        state = "suspected_scaling_reveal"
    return {"state": state, "generic_instruction_alert": generic,
            "native_hits": native, "downstream_hits": downstream, "new_matches": new_matches}
