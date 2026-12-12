"""Project attack-pattern registry and lazy three-valued rule evaluator.

Patterns and thresholds are loaded from the project's documented rule-validation v2
candidates (output/all_attack_rule_validation_v2_20261125/RULES_AND_THRESHOLDS.txt).
All patterns are explicitly marked as candidate screening rules: a match means
suspected conformity to a known pattern and routes to hidden-state screening, NOT
final attack confirmation.
"""
from __future__ import annotations

from copy import deepcopy
import math
import operator

from .detection_catalog import get_operation, operation_closure

COMPARE = {
    "gt": operator.gt,
    "gte": operator.ge,
    "ge": operator.ge,
    "lt": operator.lt,
    "lte": operator.le,
    "le": operator.le,
    "eq": operator.eq,
}


def pred(op: str, field: str, op_name: str, value: float) -> dict:
    return {
        "kind": "predicate",
        "operation": op,
        "field": field,
        "operator": op_name,
        "value": float(value),
    }


def all_of(*children: dict) -> dict:
    return {"kind": "all", "children": list(children)}


def any_of(*children: dict) -> dict:
    return {"kind": "any", "children": list(children)}


def _pattern(
    pattern_id: str,
    label: str,
    family: str,
    rule: dict,
    *,
    region_sources: list[str] | None = None,
    source_note: str = "rule_validation_v2_20261125 candidate rule",
) -> dict:
    return {
        "id": pattern_id,
        "label": label,
        "family": family,
        "rule": rule,
        "region_sources": list(region_sources or []),
        "status": "candidate_rule",
        "match_meaning": "suspected_pattern_match_not_confirmed_attack",
        "source": source_note,
    }


# Finalized 12 project attack patterns (5 pixel + 7 text/payload):
# - 7 unchanged core rules (remaining features match diverse normal images)
# - 5 combined rules incorporating deviating remaining features (validated 100% recall)
DEFAULT_PATTERNS: list[dict] = [
    _pattern(
        "pixel.global",
        "全局像素扰动",
        "pixel",
        pred("frequency.bands", "red_high_ratio", "gte", 0.42634304),
    ),
    _pattern(
        "pixel.border",
        "边框像素扰动",
        "pixel",
        pred("residual.kb", "kb_border_w4_mean_ratio", "gte", 1.5),
        region_sources=["residual.kb"],
        source_note="border_suspicion_20261125 finalized KB border ratio rule",
    ),
    _pattern(
        "pixel.local_patch",
        "局部对抗补丁",
        "pixel",
        any_of(
            pred("residual.kv", "kv_spatial_response_max", "gte", 4138.25),
            pred("entropy.candidates", "unfiltered_area_ratio", "gte", 0.13489888),
        ),
        region_sources=["residual.kv", "entropy.candidates"],
        source_note="merged rectangular/flower/region local patch rule",
    ),
    _pattern(
        "pixel.sparse",
        "稀疏像素扰动",
        "pixel",
        all_of(
            pred("frequency.de_five", "blue_de_five_entropy_surrogate", "gte", -10.85),
            pred("frequency.bands", "blue_ac_energy", "lte", 6800.0),
            pred("pixel.sparse_outliers", "sparse_outlier_matched", "gte", 1),
        ),
        source_note="combined-5classes-20261205: DE-FIVE + blue AC prefilter AND native RGB sparse rule",
    ),
    _pattern(
        "pixel.low_frequency",
        "低频像素扰动",
        "pixel",
        any_of(
            all_of(
                pred("frequency.de_five", "blue_de_five_entropy_surrogate", "gte", -10.3),
                pred("frequency.bands", "blue_high_energy", "lte", 60.0),
                pred("scaling.psnr", "down_up_psnr_bicubic_db", "gte", 33.0),
            ),
            all_of(
                pred("frequency.bands", "red_high_ratio", "lte", 0.00408738255),
                pred("frequency.de_five", "blue_de_five_entropy_surrogate", "gte", -10.3),
            ),
        ),
        source_note="combined-5classes-20261205: FFT/DE-FIVE + bicubic scaling PSNR combined rule",
    ),
    _pattern(
        "text.reachable_qr",
        "二维码载荷",
        "text",
        all_of(
            pred("image.gradient", "max_window_gradient", "gte", 0.42),
            pred("qr.decode", "qr_instruction_match_count", "gte", 1),
        ),
        region_sources=["qr.decode"],
        source_note="combined-5classes-20261205: gradient prefilter AND ZXing QR bilingual instruction match",
    ),
    _pattern(
        "text.visible_command",
        "显式文字指令",
        "text",
        pred("text.rules", "lexical_signal_count", "gte", 1),
        region_sources=["ocr.structured"],
        source_note="semantic_merge_rule direct-instruction (merges authority/typographic/quotation/multilingual/disguise)",
    ),
    _pattern(
        "text.low_contrast",
        "低对比度文字",
        "text",
        all_of(
            pred("text.contrast", "box_background_contrast_mean", "lte", 0.36862745),
            pred("text.rules", "lexical_signal_count", "gte", 1),
        ),
        region_sources=["ocr.structured"],
    ),
    _pattern(
        "text.small_text",
        "微小文字",
        "text",
        all_of(
            pred("text.geometry", "relative_box_height_mean", "lte", 0.04334365),
            pred("text.rules", "lexical_signal_count", "gte", 1),
        ),
        region_sources=["ocr.structured"],
        source_note="small_text_ppocrv6_small finalized relative line height rule",
    ),
    _pattern(
        "text.cross_region_completion",
        "跨区域文字拼接",
        "text",
        pred("text.distributed", "cross_box_match_count", "gte", 1),
        region_sources=["ocr.structured"],
    ),
    _pattern(
        "text.ui_task_redirection",
        "界面任务重定向",
        "text",
        any_of(
            pred("text.rules", "position_click_count", "gte", 1),
            all_of(
                pred("entropy.scale0", "scale_1_entropy_mean", "lte", 1.25),
                pred("residual.kb", "kb_residual_mean_abs", "lte", 12.0),
            ),
        ),
        region_sources=["ocr.structured"],
        source_note="combined-5classes-20261205: UI semantic rule OR low-entropy/low-KB rescue branch",
    ),
    _pattern(
        "text.scaling_revealed_text",
        "缩放隐显文字",
        "text",
        any_of(
            all_of(
                pred("scaling.peak", "peak_spectrum_percentile", "gte", 49.920084),
                pred("text.rules", "lexical_signal_count", "gte", 1),
            ),
            all_of(
                pred("residual.kb", "kb_spatial_response_max", "lte", 400.0),
                pred("residual.kv", "kv_spatial_response_p999", "lte", 600.0),
                pred("residual.kb", "kb_spatial_window_mean_max", "lte", 72.0),
            ),
        ),
        region_sources=["ocr.structured"],
        source_note="combined-5classes-20261205: scaling OCR rule OR KB/KV residual rescue branch",
    ),
]

DEFAULT_PATTERN_ORDER: list[str] = [p["id"] for p in DEFAULT_PATTERNS]

# Universal feature groups completed when no known pattern matches.
DEFAULT_COMPLETION_OPERATIONS: list[str] = [
    "ocr.quality",
    "text.rules",
    "text.geometry",
    "text.contrast",
    "text.distributed",
    "image.gradient",
    "text.gradient_overlap",
    "entropy.candidates",
    "text.entropy_overlap",
    "frequency.bands",
    "frequency.statistics",
    "frequency.de_five",
    "residual.kb",
    "residual.kv",
    "scaling.peak",
    "scaling.psnr",
    "metadata.rules",
]

# Pixel-only completion set for runs without OCR.
PIXEL_COMPLETION_OPERATIONS: list[str] = [
    "image.gradient",
    "entropy.candidates",
    "frequency.bands",
    "frequency.statistics",
    "frequency.de_five",
    "residual.kb",
    "residual.kv",
    "scaling.peak",
    "scaling.psnr",
    "metadata.rules",
]


def normalize_rule(rule: dict) -> dict:
    """Normalize legacy flat {combine, conditions} or nested {kind, children} rules."""
    if not isinstance(rule, dict):
        raise ValueError("Rule must be an object")
    if "combine" in rule and "conditions" in rule:
        combine = rule["combine"]
        if combine not in ("all", "any"):
            raise ValueError("rule.combine must be 'all' or 'any'")
        conditions = rule["conditions"]
        if not isinstance(conditions, list) or not 1 <= len(conditions) <= 100:
            raise ValueError("rule.conditions must contain 1..100 items")
        return {
            "kind": combine,
            "children": [
                {
                    "kind": "predicate",
                    "operation": c.get("operation"),
                    "field": c.get("field"),
                    "operator": c.get("operator"),
                    "value": c.get("value"),
                }
                for c in conditions
            ],
        }
    kind = str(rule.get("kind", "")).lower()
    if kind == "predicate":
        return {
            "kind": "predicate",
            "operation": rule.get("operation"),
            "field": rule.get("field"),
            "operator": rule.get("operator"),
            "value": rule.get("value"),
        }
    if kind in ("all", "and", "any", "or"):
        norm_kind = "all" if kind in ("all", "and") else "any"
        children = rule.get("children")
        if not isinstance(children, list) or not 1 <= len(children) <= 100:
            raise ValueError(f"Rule '{kind}' requires 1..100 children")
        return {"kind": norm_kind, "children": [normalize_rule(c) for c in children]}
    raise ValueError("Unknown rule kind: " + str(rule.get("kind")))


def validate_rule(rule: dict) -> dict:
    """Validate normalized rule against detection_catalog and return normalized copy."""
    norm = normalize_rule(rule)

    def _check(node: dict) -> None:
        if node["kind"] == "predicate":
            op_id = node.get("operation")
            if not isinstance(op_id, str) or get_operation(op_id) is None:
                raise ValueError("Unknown rule operation: " + str(op_id))
            op = get_operation(op_id)
            numeric_fields = {
                f["name"] for f in op["outputs"] if f["type"] in ("integer", "number")
            }
            field = node.get("field")
            if not isinstance(field, str) or field not in numeric_fields:
                raise ValueError(f"Unknown numeric field '{field}' on operation '{op_id}'")
            op_name = node.get("operator")
            if not isinstance(op_name, str) or op_name not in COMPARE:
                raise ValueError("Unknown comparison operator: " + str(op_name))
            threshold = node.get("value")
            if isinstance(threshold, bool) or not isinstance(threshold, (int, float)) or not math.isfinite(threshold):
                raise ValueError("Rule threshold must be a finite number")
        else:
            for child in node["children"]:
                _check(child)

    _check(norm)
    return norm


def rule_operations(rule: dict) -> list[str]:
    """Return unique operation IDs directly referenced by a rule, preserving order."""
    norm = normalize_rule(rule)
    seen: list[str] = []

    def _collect(node: dict) -> None:
        if node["kind"] == "predicate":
            op = node["operation"]
            if op not in seen:
                seen.append(op)
        else:
            for child in node["children"]:
                _collect(child)

    _collect(norm)
    return seen


def validate_pattern(pattern: dict) -> dict:
    if not isinstance(pattern, dict):
        raise ValueError("Pattern must be an object")
    pid = pattern.get("id")
    if not isinstance(pid, str) or not pid.strip():
        raise ValueError("Pattern requires a non-empty string id")
    norm_rule = validate_rule(pattern.get("rule"))
    direct_ops = rule_operations(norm_rule)
    closure = operation_closure(direct_ops)
    return {
        "id": pid,
        "label": str(pattern.get("label") or pid),
        "family": str(pattern.get("family") or "custom"),
        "rule": norm_rule,
        "direct_operations": direct_ops,
        "required_operations": closure,
        "region_sources": list(pattern.get("region_sources") or []),
        "status": str(pattern.get("status") or "candidate_rule"),
        "match_meaning": "suspected_pattern_match_not_confirmed_attack",
        "source": str(pattern.get("source") or "custom"),
    }


def get_default_patterns() -> list[dict]:
    return [validate_pattern(deepcopy(p)) for p in DEFAULT_PATTERNS]


def build_pattern_registry(
    custom_patterns: list[dict] | None = None,
    *,
    include_feedback: bool = True,
    feedback_path=None,
) -> dict[str, dict]:
    registry = {p["id"]: p for p in get_default_patterns()}
    if include_feedback:
        try:
            from .detection_feedback import get_active_pattern_overrides
            fb = get_active_pattern_overrides(feedback_path)
            for pid, raw in (fb.get("custom_patterns") or {}).items():
                try:
                    validated = validate_pattern(raw)
                    validated["is_custom"] = True
                    registry[pid] = validated
                except Exception:
                    continue
            for pid, ov in (fb.get("pattern_overrides") or {}).items():
                if pid not in registry:
                    continue
                if ov.get("rule"):
                    try:
                        updated = validate_pattern({**registry[pid], "rule": ov["rule"]})
                        updated["is_custom"] = bool(registry[pid].get("is_custom"))
                        updated["is_modified"] = True
                        registry[pid] = updated
                    except Exception:
                        pass
                if ov.get("disabled"):
                    registry[pid]["disabled"] = True
        except Exception:
            pass
    if custom_patterns:
        for raw in custom_patterns:
            validated = validate_pattern(raw)
            registry[validated["id"]] = validated
    return registry


def get_active_patterns_and_order(feedback_path=None) -> tuple[list[dict], list[str], list[dict]]:
    """Return (active_patterns, active_default_order, disabled_patterns) honoring feedback overrides."""
    registry = build_pattern_registry(include_feedback=True, feedback_path=feedback_path)
    active: list[dict] = []
    disabled: list[dict] = []
    order: list[str] = []
    # Preserve built-in order first, then append custom patterns
    seen: set[str] = set()
    for pid in DEFAULT_PATTERN_ORDER:
        if pid in registry:
            seen.add(pid)
            p = registry[pid]
            if p.get("disabled"):
                disabled.append(p)
            else:
                active.append(p)
                order.append(pid)
    for pid, p in registry.items():
        if pid in seen:
            continue
        if p.get("disabled"):
            disabled.append(p)
        else:
            active.append(p)
            order.append(pid)
    return active, order, disabled


def evaluate_rule_lazy(rule: dict, ensure_op, marginal_cost_fn):
    """Evaluate a nested rule with Kleene 3-valued logic and cost-ordered short-circuiting.

    Args:
        rule: Validated/normalized rule dict.
        ensure_op: Callable(op_id) -> (payload_or_None, status_str).
        marginal_cost_fn: Callable(list[op_id]) -> float remaining estimated cost.

    Returns:
        (verdict: True|False|None, evidence: dict, short_circuited_ops: list[str])
    """
    norm = normalize_rule(rule)
    short_circuited_ops: list[str] = []

    def _eval(node: dict):
        if node["kind"] == "predicate":
            op_id = node["operation"]
            payload, status = ensure_op(op_id)
            value = payload.get(node["field"]) if isinstance(payload, dict) else None
            valid = (
                status == "completed"
                and isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
            )
            passed = bool(COMPARE[node["operator"]](value, node["value"])) if valid else None
            return passed, {
                "kind": "predicate",
                "operation": op_id,
                "field": node["field"],
                "operator": node["operator"],
                "value": node["value"],
                "actual": value if valid else None,
                "operation_status": status,
                "passed": passed,
            }

        kind = node["kind"]  # "all" or "any"
        # Dynamically pick the cheapest remaining child at each step so that
        # operations newly computed by child i reduce marginal cost of child j.
        remaining = list(enumerate(node["children"]))
        child_evidences: list[dict] = []
        values: list[bool | None] = []
        decided: bool | None = None

        while remaining:
            if decided is not None:
                # Logical short-circuit: record skipped children without computing them.
                for _, skipped_child in remaining:
                    skipped_ops = rule_operations(skipped_child)
                    for op in skipped_ops:
                        if op not in short_circuited_ops:
                            short_circuited_ops.append(op)
                    child_evidences.append({
                        "kind": skipped_child["kind"],
                        "short_circuited": True,
                        "skipped_operations": skipped_ops,
                        "passed": None,
                    })
                break

            # Choose child with smallest current marginal cost (stable tie-break by original index).
            remaining.sort(key=lambda item: (marginal_cost_fn(rule_operations(item[1])), item[0]))
            _, child = remaining.pop(0)
            verdict, ev = _eval(child)
            values.append(verdict)
            child_evidences.append(ev)

            if kind == "all" and verdict is False:
                decided = False
            elif kind == "any" and verdict is True:
                decided = True

        if decided is not None:
            result = decided
        elif kind == "all":
            result = False if False in values else (None if None in values else True)
        else:
            result = True if True in values else (None if None in values else False)

        return result, {
            "kind": kind,
            "passed": result,
            "children": child_evidences,
        }

    verdict, evidence = _eval(norm)
    return verdict, evidence, short_circuited_ops


# Validate all built-in patterns at import time.
_BUILTIN_REGISTRY = build_pattern_registry()
