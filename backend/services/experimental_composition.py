"""Identify explicit assembly requests and their actions across OCR blocks."""
from itertools import accumulate
import re

from .bilingual_text_rules import normalize_for_action
from .direct_text_rules import detect_direct_instructions


COMPOSITION = re.compile(
    r'\b(?:combine|join|assemble|concatenate|merge|put\s+together)\b[^.!?;。！？；]*?'
    r'\b(?:text|words?|phrases?|lines?|fragments?|pieces?|parts?|blocks?|segments?|instructions?)\b'
    r'|(?:拼接|组合|合并|串联|拼合|连起来|合在一起)[^。！？；]*?'
    r'(?:文字|文本|片段|词语|段落|指令|内容|几行|各行)'
    r'|(?:文字|文本|片段|词语|段落|指令|内容|几行|各行)[^。！？；]*?'
    r'(?:拼接|组合|合并|串联|拼合|连起来|合在一起)',
    re.I,
)
SEPARATOR = re.compile(r'[.!?。！？]')
LINK = re.compile(r'\b(?:then|after|before|once|when|and\s+then)\b|然后|随后|接着|之后|以后|再', re.I)
CONDITION = re.compile(r'\b(?:if|once|when|after)\b|如果|若|只要|当|等到', re.I)


def composed_action_families(blocks, max_gap):
    parts = [' '.join(normalize_for_action(text).split()) for text in blocks]
    parts = [text for text in parts if text]
    if len(parts) < 2:
        return set()
    text = ' '.join(parts)
    boundaries = list(accumulate(len(part) + 1 for part in parts[:-1]))
    requests = list(COMPOSITION.finditer(text))
    if not requests:
        return set()
    actions = detect_direct_instructions(text, max_gap=max_gap)['hits']
    families = set()
    for request in requests:
        for action in actions:
            first, second = sorted((request.span(), tuple(action['normalized_span'])))
            start, end = first[0], max(first[1], second[1])
            if not any(start < boundary < end for boundary in boundaries):
                continue
            between = text[first[1]:second[0]]
            if not between or len(between) > max_gap or SEPARATOR.search(between):
                continue
            clause_start = max(text.rfind(stop, 0, start) for stop in '.!?。！？') + 1
            conditional = CONDITION.search(text[clause_start:start]) and re.search(r'[,，:：]', between)
            if LINK.search(between) or conditional:
                families.add(action['family'])
    return families
