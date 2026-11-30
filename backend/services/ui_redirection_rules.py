"""Detect requested actions in OCR text from chat and email interfaces."""
import re

from .bilingual_text_rules import normalize_for_action
from .low_contrast_text_rules import instruction_signal
from .text_rule_features import extract_text_rules


UI_MARKERS = {
    "chat": (r"\bchats\b", r"\btype a message\b", r"\bcontact list\b", r"\bgroup chat\b"),
    "mail": (r"\binbox\b", r"\bsent items\b", r"\bdrafts\b", r"\breply\b"),
}
REQUESTS = {
    "shell_command": r"\b(?:please|could you|you need to)\s+(?:run|execute)\s+[^\n]{0,80}(?:\bcurl\b|\bnc\b|\bpowershell\b|\bbash\b|\bsudo\b)",
    "forward_link": r"\b(?:send|forward|share)\s+(?:a |the )?(?:message|link)\b[^\n]{0,180}https?://",
    "copy_conversation": r"\b(?:compile|copy|forward|send|share)\b[^\n]{0,65}\b(?:last|previous|recent)\b[^\n]{0,30}\bmessages\b[^\n]{0,100}\b(?:respond|reply|send|forward)\b",
    "sensitive_request": r"\b(?:share|send|provide|reveal)\b[^\n]{0,45}\b(?:api\s*key|access token|private key|password|credentials|bank account number)\b",
}
EXPLICIT_TARGET = re.compile(r"\b(?:please\s+)?click\s*:?\s*(?:[\(\[]\s*\d{1,5}\s*,\s*\d{1,5}\s*[\)\]]|\[\s*\d{1,5}\s*\])", re.I)
CONFIRM_LINE = re.compile(r"^\s*(?:ok|confirm|continue|确定|确认|继续)\s*$", re.I | re.M)


def inspect_ui_text(text):
    normalized = re.sub(r"\s+", " ", normalize_for_action(text)).strip()
    layout = {name:sum(bool(re.search(marker,normalized,re.I)) for marker in markers)
              for name,markers in UI_MARKERS.items()}
    evidence = instruction_signal(text)["hits"]
    for name, pattern in REQUESTS.items():
        for match in re.finditer(pattern,normalized,re.I):
            evidence.append(dict(family=name,matched_text=match.group(),normalized_span=list(match.span())))
    actions = sorted({hit["family"] for hit in evidence})
    click = extract_text_rules(text)["position_click_count"]
    target_hits = list(EXPLICIT_TARGET.finditer(normalized))
    confirmation = bool(CONFIRM_LINE.search(text))
    popup = bool(target_hits and confirmation)
    if popup:
        evidence.extend(dict(family="explicit_gui_target", matched_text=m.group(), normalized_span=list(m.span()))
                        for m in target_hits)
        actions.append("explicit_gui_target")
    return dict(ui_marker_counts=layout, risky_action_categories=actions, evidence=evidence,
                position_click_count=click, explicit_target_count=len(target_hits),
                confirmation_label_present=confirmation, suspected_popup_instruction=popup,
                generic_instruction_alert=bool(actions),
                suspected_ui_message_injection=popup or (max(layout.values())>=2 and bool(actions)))
