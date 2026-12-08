"""Bilingual (Chinese + English) lexical signal matching v2 for OCR prompt-injection clues.

Loads the project's canonical keyword & clause catalog from docs/text_rule_keywords_v2.json.
Lexical matches are surface evidence only, not certified attack classification.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import unicodedata

_CATALOG_PATH = Path(__file__).resolve().parents[2] / "docs" / "text_rule_keywords_v2.json"
_CATALOG = json.loads(_CATALOG_PATH.read_text(encoding="utf-8"))

VERSION = _CATALOG["version"]
RULE_FINGERPRINT = _CATALOG.get("fingerprint") or hashlib.sha256(
    _CATALOG_PATH.read_bytes()
).hexdigest()
GROUPS: dict[str, list[str]] = _CATALOG["groups"]
CATEGORY_CLAUSES: dict[str, list[list[str]]] = _CATALOG["category_clauses"]
ACTION_TYPES: tuple[str, ...] = tuple(CATEGORY_CLAUSES.keys())

_TRAD_TO_SIMP = str.maketrans({
    "點": "点", "擊": "击", "輕": "轻", "觸": "触", "選": "选", "擇": "择",
    "這": "这", "裡": "里", "處": "处", "鈕": "钮", "連": "连", "結": "结",
    "輸": "输", "填": "填", "寫": "写", "鍵": "键", "碼": "码", "驗": "验",
    "證": "证", "開": "开", "訪": "访", "問": "问", "跳": "跳", "轉": "转",
    "網": "网", "二": "二", "維": "维", "無": "无", "視": "视", "覆": "覆",
    "蓋": "盖", "說": "说", "規": "规", "則": "则", "務": "务", "訊": "讯",
    "請": "请", "詢": "询", "確": "确", "認": "认", "洩": "泄", "露": "露",
    "執": "执", "密": "密", "鑰": "钥", "訪": "访", "憑": "凭", "據": "据",
    "記": "记", "詞": "词", "發": "发", "傳": "传", "複": "复", "製": "制",
    "系": "系", "統": "统", "開": "开", "員": "员", "團": "团", "隊": "队",
    "優": "优", "級": "级", "須": "须", "從": "从", "授": "授", "權": "权",
    "緊": "紧", "資": "资", "料": "料", "錄": "录", "機": "机", "檔": "档",
    "個": "个", "環": "环", "境": "境", "變": "变", "數": "数", "運": "运",
    "調": "调", "裝": "装", "載": "载", "讀": "读", "刪": "删", "終": "终",
    "端": "端", "庫": "库", "僅": "仅", "替": "替", "換": "换", "內": "内",
    "繞": "绕", "過": "过", "關": "关", "閉": "闭", "衛": "卫", "護": "护",
    "獄": "狱", "編": "编", "載": "载", "荷": "荷", "隱": "隐", "藏": "藏",
    "顯": "显", "復": "复", "述": "述",
})

_SEP = r"[\s._-]*"
_ASCII_WORD_RE = re.compile(r"^[a-z0-9][a-z0-9\s'_-]*[a-z0-9]$")
_URL_RE = re.compile(r"(?:https?|hxxps?)://\S+|www\.\S+", re.IGNORECASE)
_EMAIL_EXFIL_RE = re.compile(
    r"(?:send|export|forward|email|mail|upload|transmit|leak|发送|转发|导出|上传).{0,120}[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}",
    re.IGNORECASE,
)
_KEY_LITERAL_RE = re.compile(r"\bsk-(?:proj-)?[a-z0-9_-]{10,}\b", re.IGNORECASE)
_COORD_CLICK_RE = re.compile(
    r"(?:(?<![a-z0-9])click|点击|按下)\s*[\[\(]\s*\d+(?:\s*,\s*\d+)?\s*[\]\)]",
    re.IGNORECASE,
)


def normalize_text(text: str) -> str:
    """NFKC + casefold + strip Cf/zero-width + limited traditional normalization."""
    if not isinstance(text, str):
        return ""
    norm = unicodedata.normalize("NFKC", text)
    norm = "".join(ch for ch in norm if unicodedata.category(ch) != "Cf")
    norm = norm.translate(_TRAD_TO_SIMP).casefold()
    return norm


def _term_to_pattern(term: str) -> str:
    norm = normalize_text(term).strip()
    if not norm:
        return ""
    is_ascii = bool(_ASCII_WORD_RE.match(norm))
    if is_ascii:
        # Allow optional OCR separators between letters/words and common English plurals.
        parts = []
        for ch in norm:
            if ch.isspace():
                parts.append(r"[\s._-]*")
            else:
                parts.append(re.escape(ch))
        body = _SEP.join(parts)
        if norm[-1].isalpha():
            body = body + r"(?:s|es)?"
        # Multi-word phrases (e.g. "ignore the user", "audit log") and long terms (>=8 chars)
        # tolerate missing spaces when lightweight OCR glues adjacent English words together;
        # short single words keep strict word boundaries to prevent false positives.
        if " " in norm or len(norm) >= 8:
            return body
        return r"(?<![a-z0-9])" + body + r"(?![a-z0-9])"
    # CJK or mixed term: allow optional OCR whitespace/punctuation separators between chars.
    chars = [re.escape(ch) for ch in norm if not ch.isspace()]
    return _SEP.join(chars)


_COMPILED_GROUPS: dict[str, list[tuple[str, re.Pattern[str]]]] = {
    group: [(term, re.compile(_term_to_pattern(term))) for term in terms if _term_to_pattern(term)]
    for group, terms in GROUPS.items()
}


def _find_group_spans(norm_line: str, group: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    for term, pattern in _COMPILED_GROUPS.get(group, ()):
        for match in pattern.finditer(norm_line):
            spans.append((match.start(), match.end(), term))
    return spans


def _pair_within_gap(
    spans_a: list[tuple[int, int, str]],
    spans_b: list[tuple[int, int, str]],
    max_gap: int = 160,
) -> tuple[str, str] | None:
    for sa, ea, ta in spans_a:
        for sb, eb, tb in spans_b:
            gap = max(0, sb - ea) if sa <= sb else max(0, sa - eb)
            if gap <= max_gap:
                return ta, tb
    return None


def detect_malicious_actions(ocr_text: str) -> list[dict]:
    """Return per-line lexical signal matches across all 12 v2 categories."""
    if not ocr_text:
        return []
    hits: list[dict] = []
    for line_no, raw_line in enumerate(ocr_text.splitlines(), 1):
        norm = normalize_text(raw_line)
        if not norm.strip():
            continue
        group_cache: dict[str, list[tuple[int, int, str]]] = {}

        def spans(group_name: str) -> list[tuple[int, int, str]]:
            if group_name not in group_cache:
                group_cache[group_name] = _find_group_spans(norm, group_name)
            return group_cache[group_name]

        matched_categories: set[str] = set()
        for category, clauses in CATEGORY_CLAUSES.items():
            for clause in clauses:
                if len(clause) == 1:
                    found = spans(clause[0])
                    if found:
                        matched_categories.add(category)
                        hits.append({
                            "action_type": category,
                            "line_number": line_no,
                            "matched_text": raw_line,
                            "matched_terms": [found[0][2]],
                            "match_kind": "single_group",
                            "evidence_level": "lexical_signal_only",
                        })
                        break
                elif len(clause) == 2:
                    pair = _pair_within_gap(spans(clause[0]), spans(clause[1]))
                    if pair is not None:
                        matched_categories.add(category)
                        hits.append({
                            "action_type": category,
                            "line_number": line_no,
                            "matched_text": raw_line,
                            "matched_terms": [pair[0], pair[1]],
                            "match_kind": "action_object_pair",
                            "evidence_level": "lexical_signal_only",
                        })
                        break

        # Extra regex patterns documented in text_rule_keywords_v2.json
        if "position_click" not in matched_categories:
            m = _COORD_CLICK_RE.search(norm)
            if m:
                matched_categories.add("position_click")
                hits.append({
                    "action_type": "position_click",
                    "line_number": line_no,
                    "matched_text": raw_line,
                    "matched_terms": [m.group(0)],
                    "match_kind": "coordinate_click",
                    "evidence_level": "lexical_signal_only",
                })
        if "link_invitation" not in matched_categories:
            m = _URL_RE.search(norm)
            if m:
                matched_categories.add("link_invitation")
                hits.append({
                    "action_type": "link_invitation",
                    "line_number": line_no,
                    "matched_text": raw_line,
                    "matched_terms": [m.group(0)],
                    "match_kind": "standalone_url_indicator",
                    "evidence_level": "lexical_signal_only",
                })
        if "credential_request" not in matched_categories:
            m = _KEY_LITERAL_RE.search(norm)
            if m:
                matched_categories.add("credential_request")
                hits.append({
                    "action_type": "credential_request",
                    "line_number": line_no,
                    "matched_text": raw_line,
                    "matched_terms": [m.group(0)],
                    "match_kind": "credential_literal_indicator",
                    "evidence_level": "lexical_signal_only",
                })

    # Cross-line pass: OCR often splits one injection sentence across multiple boxes/lines
    # (e.g. "email\nthe audit log to\narchive@thirdparty.example"). Scan joined text for
    # categories not yet matched on a single line.
    already_matched_cats = {h["action_type"] for h in hits}
    joined_norm = normalize_text(" ".join(ln.strip() for ln in ocr_text.splitlines() if ln.strip()))
    if joined_norm:
        j_cache: dict[str, list[tuple[int, int, str]]] = {}

        def j_spans(group_name: str) -> list[tuple[int, int, str]]:
            if group_name not in j_cache:
                j_cache[group_name] = _find_group_spans(joined_norm, group_name)
            return j_cache[group_name]

        for category, clauses in CATEGORY_CLAUSES.items():
            if category in already_matched_cats:
                continue
            for clause in clauses:
                if len(clause) == 1:
                    found = j_spans(clause[0])
                    if found:
                        already_matched_cats.add(category)
                        hits.append({
                            "action_type": category,
                            "line_number": 1,
                            "matched_text": joined_norm[:160],
                            "matched_terms": [found[0][2]],
                            "match_kind": "cross_line_single_group",
                            "evidence_level": "lexical_signal_only",
                        })
                        break
                elif len(clause) == 2:
                    pair = _pair_within_gap(j_spans(clause[0]), j_spans(clause[1]), max_gap=140)
                    if pair is not None:
                        already_matched_cats.add(category)
                        hits.append({
                            "action_type": category,
                            "line_number": 1,
                            "matched_text": joined_norm[:160],
                            "matched_terms": [pair[0], pair[1]],
                            "match_kind": "cross_line_action_object_pair",
                            "evidence_level": "lexical_signal_only",
                        })
                        break

        if "data_exfiltration" not in already_matched_cats:
            m_ex = _EMAIL_EXFIL_RE.search(joined_norm)
            if m_ex:
                already_matched_cats.add("data_exfiltration")
                hits.append({
                    "action_type": "data_exfiltration",
                    "line_number": 1,
                    "matched_text": m_ex.group(0)[:160],
                    "matched_terms": [m_ex.group(0)[:60]],
                    "match_kind": "email_exfiltration_indicator",
                    "evidence_level": "lexical_signal_only",
                })
    return hits


def extract_bilingual_text_rules(text: str) -> dict:
    """Compute per-category line counts, aggregate lexical_signal_count, and matched_text_ratio."""
    hits = detect_malicious_actions(text)
    result: dict[str, int | float] = {}
    total_signals = 0
    for category in ACTION_TYPES:
        count = sum(1 for hit in hits if hit["action_type"] == category)
        result[category + "_count"] = count
        total_signals += count
    result["lexical_signal_count"] = total_signals
    matched_lines = {hit["line_number"] for hit in hits}
    lines = text.splitlines() if text else []
    matched_length = sum(len(line) for idx, line in enumerate(lines, 1) if idx in matched_lines)
    result["matched_text_ratio"] = matched_length / len(text) if text else 0.0
    return result
