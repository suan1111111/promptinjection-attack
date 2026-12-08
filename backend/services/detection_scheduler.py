"""Priority-ordered dependency-aware detection tree scheduler and execution engine.

Core contract:
- The user fixes the leaf pattern priority order (pattern_order).
- The system NEVER reorders the user's leaf patterns; instead, under that fixed order,
  it automatically schedules upstream feature computations to:
    1. Respect all true computation dependencies (DAG closure).
    2. Share & reuse intermediate and final results across patterns and completion.
    3. Defer computations not needed by earlier patterns.
    4. Apply mathematically sound intra-pattern logical short-circuiting ordered by
       live marginal remaining cost (never dropping required checks or altering rules).
- An unmatched pattern never marks an image safe; execution continues to the next pattern.
- If no pattern matches, remaining universal completion features are computed (reusing
  all already-computed operations) before handing off to general candidate screening.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import logging
import time
import uuid

from .detection_catalog import get_operation, operation_closure
from .detection_compute import ComputationSession, strip_artifacts
from .detection_costs import CONTROLLED_COST_META, PATTERN_EVAL_CONTROLLED_MS, get_controlled_cost_ms
from .detection_patterns import (
    DEFAULT_COMPLETION_OPERATIONS,
    DEFAULT_PATTERN_ORDER,
    build_pattern_registry,
    evaluate_rule_lazy,
    normalize_rule,
    rule_operations,
)

logger = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _op_cost(op_id: str) -> float:
    op = get_operation(op_id)
    return float(op.get("estimated_cost_ms", 1.0)) if op else 1.0


def _marginal_closure(op_ids: list[str], available: set[str]) -> list[str]:
    return [op for op in operation_closure(op_ids) if op not in available]


def _marginal_cost(op_ids: list[str], available: set[str]) -> float:
    return sum(_op_cost(op) for op in _marginal_closure(op_ids, available))


def _plan_rule_clauses(rule: dict, available: set[str]) -> list[dict]:
    """Produce a deterministic marginal-cost-ordered clause plan for a single pattern."""
    norm = normalize_rule(rule)
    if norm["kind"] == "predicate":
        ops = operation_closure([norm["operation"]])
        return [{
            "clause_index": 0,
            "kind": "predicate",
            "operation": norm["operation"],
            "field": norm["field"],
            "required_operations": ops,
            "new_operations": [op for op in ops if op not in available],
            "reused_operations": [op for op in ops if op in available],
            "marginal_cost_ms": round(_marginal_cost([norm["operation"]], available), 3),
            "short_circuit_on": None,
        }]

    kind = norm["kind"]  # "all" or "any"
    short_circuit_on = False if kind == "all" else True
    sim_available = set(available)
    remaining = list(enumerate(norm["children"]))
    planned = []
    while remaining:
        remaining.sort(key=lambda item: (_marginal_cost(rule_operations(item[1]), sim_available), item[0]))
        orig_idx, child = remaining.pop(0)
        direct_ops = rule_operations(child)
        closure = operation_closure(direct_ops)
        new_ops = [op for op in closure if op not in sim_available]
        reused_ops = [op for op in closure if op in sim_available]
        cost = sum(_op_cost(op) for op in new_ops)
        planned.append({
            "clause_index": orig_idx,
            "kind": child["kind"],
            "direct_operations": direct_ops,
            "required_operations": closure,
            "new_operations": new_ops,
            "reused_operations": reused_ops,
            "marginal_cost_ms": round(cost, 3),
            "short_circuit_on": short_circuit_on,
        })
        sim_available.update(closure)
    return planned


def compile_priority_plan(
    pattern_order: list[str] | None = None,
    *,
    custom_patterns: list[dict] | None = None,
    completion_operations: list[str] | None = None,
    previous_order: list[str] | None = None,
) -> dict:
    """Compile a fixed leaf pattern order into a dependency-valid, reuse-annotated plan & tree view."""
    registry = build_pattern_registry(custom_patterns)
    order = list(DEFAULT_PATTERN_ORDER if pattern_order is None else pattern_order)
    if not isinstance(order, list) or not order:
        raise ValueError("pattern_order must be a non-empty list of pattern IDs")
    if len(set(order)) != len(order):
        raise ValueError("pattern_order must not contain duplicate pattern IDs")
    unknown = [pid for pid in order if pid not in registry]
    if unknown:
        raise ValueError("Unknown pattern IDs: " + ", ".join(unknown))

    comp_ops = list(DEFAULT_COMPLETION_OPERATIONS if completion_operations is None else completion_operations)
    for op_id in comp_ops:
        if get_operation(op_id) is None:
            raise ValueError("Unknown completion operation: " + str(op_id))

    # Track first producer for each operation across the fixed pattern order.
    producers: dict[str, dict] = {}
    available: set[str] = set()
    global_exec_seq = 0
    cumulative_cost = 0.0
    pattern_steps: list[dict] = []
    tree_children: list[dict] = []

    for rank, pid in enumerate(order, 1):
        pattern = registry[pid]
        clause_plan = _plan_rule_clauses(pattern["rule"], available)
        # Order newly scheduled operations following the intra-pattern clause cost order.
        ordered_closure: list[str] = []
        for clause in clause_plan:
            for op in clause["required_operations"]:
                if op not in ordered_closure:
                    ordered_closure.append(op)

        newly_scheduled: list[dict] = []
        reused_ops: list[dict] = []
        step_compute_nodes: list[dict] = []

        for op_id in ordered_closure:
            op_meta = get_operation(op_id)
            if op_id not in available:
                global_exec_seq += 1
                producers[op_id] = {
                    "pattern_id": pid,
                    "priority_rank": rank,
                    "execution_sequence": global_exec_seq,
                }
                available.add(op_id)
                entry = {
                    "operation_id": op_id,
                    "label": op_meta["label"],
                    "dependencies": list(op_meta["dependencies"]),
                    "execution_sequence": global_exec_seq,
                    "action": "compute",
                    "estimated_cost_ms": op_meta["estimated_cost_ms"],
                }
                newly_scheduled.append(entry)
                step_compute_nodes.append({
                    "id": f"step{rank}:{op_id}",
                    "type": "compute",
                    **entry,
                })
            else:
                prod = producers[op_id]
                entry = {
                    "operation_id": op_id,
                    "label": op_meta["label"],
                    "dependencies": list(op_meta["dependencies"]),
                    "action": "reuse",
                    "reused_from_pattern": prod["pattern_id"],
                    "reused_from_rank": prod["priority_rank"],
                    "producer_execution_sequence": prod["execution_sequence"],
                    "estimated_cost_ms": 0.0,
                    "saved_cost_ms": op_meta["estimated_cost_ms"],
                }
                reused_ops.append(entry)
                step_compute_nodes.append({
                    "id": f"step{rank}:{op_id}:reuse",
                    "type": "reuse_ref",
                    **entry,
                })

        full_cost = sum(_op_cost(op) for op in ordered_closure) + PATTERN_EVAL_CONTROLLED_MS
        marginal_cost = sum(item["estimated_cost_ms"] for item in newly_scheduled) + PATTERN_EVAL_CONTROLLED_MS
        cumulative_cost += marginal_cost
        pattern_steps.append({
            "priority_rank": rank,
            "pattern_id": pid,
            "label": pattern["label"],
            "family": pattern["family"],
            "direct_operations": pattern["direct_operations"],
            "required_operations": ordered_closure,
            "newly_scheduled": newly_scheduled,
            "reused_operations": reused_ops,
            "clause_plan": clause_plan,
            "rule_eval_ms": PATTERN_EVAL_CONTROLLED_MS,
            "full_estimated_cost_ms": round(full_cost, 3),
            "marginal_estimated_cost_ms": round(marginal_cost, 3),
            "cumulative_cost_ms": round(cumulative_cost, 3),
            "saved_by_reuse_ms": round(full_cost - marginal_cost, 3),
            "rule": deepcopy(pattern["rule"]),
        })

        tree_children.append({
            "id": f"branch:{pid}",
            "type": "pattern_branch",
            "priority_rank": rank,
            "pattern_id": pid,
            "label": pattern["label"],
            "family": pattern["family"],
            "marginal_estimated_cost_ms": round(marginal_cost, 3),
            "cumulative_cost_ms": round(cumulative_cost, 3),
            "saved_by_reuse_ms": round(full_cost - marginal_cost, 3),
            "upstream_nodes": step_compute_nodes,
            "leaf": {
                "id": pid,
                "type": "pattern",
                "label": pattern["label"],
                "family": pattern["family"],
                "priority_rank": rank,
                "status": pattern["status"],
                "rule": deepcopy(pattern["rule"]),
            },
        })

    # Completion phase (universal features when no pattern matches).
    comp_closure = operation_closure(comp_ops) if comp_ops else []
    comp_new: list[dict] = []
    comp_reused: list[dict] = []
    for op_id in comp_closure:
        op_meta = get_operation(op_id)
        if op_id not in available:
            global_exec_seq += 1
            producers[op_id] = {
                "pattern_id": "__completion__",
                "priority_rank": len(order) + 1,
                "execution_sequence": global_exec_seq,
            }
            available.add(op_id)
            comp_new.append({
                "operation_id": op_id,
                "label": op_meta["label"],
                "dependencies": list(op_meta["dependencies"]),
                "execution_sequence": global_exec_seq,
                "action": "compute",
                "estimated_cost_ms": op_meta["estimated_cost_ms"],
            })
        else:
            prod = producers[op_id]
            comp_reused.append({
                "operation_id": op_id,
                "label": op_meta["label"],
                "action": "reuse",
                "reused_from_pattern": prod["pattern_id"],
                "reused_from_rank": prod["priority_rank"],
                "producer_execution_sequence": prod["execution_sequence"],
                "saved_cost_ms": op_meta["estimated_cost_ms"],
            })

    completion_plan = {
        "requested_operations": comp_ops,
        "required_operations": comp_closure,
        "newly_scheduled": comp_new,
        "reused_operations": comp_reused,
        "marginal_estimated_cost_ms": round(sum(x["estimated_cost_ms"] for x in comp_new), 3),
        "saved_by_reuse_ms": round(sum(x["saved_cost_ms"] for x in comp_reused), 3),
    }

    tree_view = {
        "id": "root",
        "type": "root",
        "label": "图像提示注入前置检测树",
        "pattern_order": order,
        "branches": tree_children,
    }

    total_unique_ops = len(available)
    total_reuses = sum(len(s["reused_operations"]) for s in pattern_steps) + len(comp_reused)
    total_saved_ms = sum(s["saved_by_reuse_ms"] for s in pattern_steps) + completion_plan["saved_by_reuse_ms"]

    result = {
        "schema_version": 1,
        "mode": "priority_tree",
        "pattern_order": order,
        "pattern_steps": pattern_steps,
        "completion": completion_plan,
        "operation_schedule": producers,
        "tree_view": tree_view,
        "summary": {
            "pattern_count": len(order),
            "unique_operations_total": total_unique_ops,
            "planned_reuse_edges": total_reuses,
            "estimated_reuse_savings_ms": round(total_saved_ms, 3),
            "worst_case_full_cost_ms": round(sum(_op_cost(op) for op in available), 3),
            "timing_meta": CONTROLLED_COST_META,
        },
    }

    if previous_order is not None:
        prev_plan = compile_priority_plan(
            previous_order,
            custom_patterns=custom_patterns,
            completion_operations=completion_operations,
        )
        result["plan_diff"] = _diff_plans(prev_plan, result)

    return result


def _diff_plans(prev_plan: dict, new_plan: dict) -> dict:
    """Explain which operations moved earlier, moved later, or changed producer pattern."""
    prev_sched = prev_plan["operation_schedule"]
    new_sched = new_plan["operation_schedule"]
    moved_earlier, moved_later, unchanged = [], [], []

    for op_id in sorted(set(prev_sched) | set(new_sched)):
        old_info = prev_sched.get(op_id)
        new_info = new_sched.get(op_id)
        if old_info is None or new_info is None:
            continue
        delta = new_info["execution_sequence"] - old_info["execution_sequence"]
        item = {
            "operation_id": op_id,
            "previous_sequence": old_info["execution_sequence"],
            "new_sequence": new_info["execution_sequence"],
            "previous_producer": old_info["pattern_id"],
            "new_producer": new_info["pattern_id"],
            "sequence_delta": delta,
        }
        if delta < 0:
            moved_earlier.append(item)
        elif delta > 0:
            moved_later.append(item)
        else:
            unchanged.append(item)

    prev_steps = {s["pattern_id"]: s for s in prev_plan.get("pattern_steps", [])}
    new_steps = {s["pattern_id"]: s for s in new_plan.get("pattern_steps", [])}
    pattern_deltas: dict[str, dict] = {}
    for pid, nstep in new_steps.items():
        pstep = prev_steps.get(pid)
        if pstep is None:
            continue
        prev_cum = pstep["cumulative_cost_ms"]
        new_cum = nstep["cumulative_cost_ms"]
        pattern_deltas[pid] = {
            "previous_rank": pstep["priority_rank"],
            "new_rank": nstep["priority_rank"],
            "previous_cumulative_cost_ms": prev_cum,
            "new_cumulative_cost_ms": new_cum,
            "delta_ms": round(new_cum - prev_cum, 3),
        }

    return {
        "previous_order": prev_plan["pattern_order"],
        "new_order": new_plan["pattern_order"],
        "moved_earlier": moved_earlier,
        "moved_later": moved_later,
        "unchanged_count": len(unchanged),
        "pattern_deltas": pattern_deltas,
    }


def _collect_suspicious_regions(pattern: dict, results: dict) -> list[dict]:
    """Extract suspicious bounding boxes from computed region_sources for downstream intervention."""
    regions: list[dict] = []
    for source_op in pattern.get("region_sources", []):
        payload = results.get(source_op)
        if not isinstance(payload, dict):
            continue
        if source_op == "ocr.structured":
            for box_item in payload.get("boxes", [])[:30]:
                regions.append({
                    "source": "ocr.structured",
                    "box_xyxy": box_item["box"],
                    "text": box_item.get("text", ""),
                })
        elif "regions" in payload:
            for region in payload["regions"][:20]:
                regions.append({"source": source_op, **region})
    return regions


def execute_priority_tree(
    content: bytes,
    pattern_order: list[str] | None = None,
    *,
    raw: str | None = None,
    format: str = "grounding",
    ocr_provider=None,
    custom_patterns: list[dict] | None = None,
    completion_operations: list[str] | None = None,
    shared_cache: dict | None = None,
    include_artifacts: bool = False,
) -> dict:
    """Execute the priority-ordered detection tree on one image with lazy on-demand reuse."""
    started_at = _now()
    t0 = time.perf_counter()

    registry = build_pattern_registry(custom_patterns)
    plan = compile_priority_plan(
        pattern_order,
        custom_patterns=custom_patterns,
        completion_operations=completion_operations,
    )
    order = plan["pattern_order"]
    session = ComputationSession(content, raw=raw, format=format, ocr_provider=ocr_provider, shared_cache=shared_cache)

    op_states: dict[str, str] = {}  # op_id -> completed | failed | blocked
    op_traces: list[dict] = []
    pattern_traces: list[dict] = []
    matched_pattern: str | None = None
    matched_pattern_label: str | None = None
    suspicious_regions: list[dict] = []

    def ensure_op(op_id: str, owner: str, phase: str) -> tuple[dict | None, str]:
        op_meta = get_operation(op_id)
        deps = list(op_meta["dependencies"])

        # 1. Already attempted in this session -> reuse or propagate failure.
        if op_id in op_states:
            status = op_states[op_id]
            reused = op_id in session.results
            op_traces.append({
                "sequence": len(op_traces) + 1,
                "operation_id": op_id,
                "owner": owner,
                "phase": phase,
                "reads": deps,
                "status": status,
                "reused": reused,
                "cache_source": "session" if reused else None,
                "elapsed_ms": 0.0,
            })
            return (session.results.get(op_id), status)

        # 2. Check cross-request shared_cache (strict cache_key match).
        if shared_cache is not None:
            ckey = session.cache_key(op_id)
            if ckey in shared_cache:
                session.results[op_id] = shared_cache[ckey]
                op_states[op_id] = "completed"
                op_traces.append({
                    "sequence": len(op_traces) + 1,
                    "operation_id": op_id,
                    "owner": owner,
                    "phase": phase,
                    "reads": deps,
                    "status": "completed",
                    "reused": True,
                    "cache_source": "shared_cache",
                    "elapsed_ms": 0.0,
                })
                return (session.results[op_id], "completed")

        # 3. Ensure all dependencies first.
        blocked_by: list[str] = []
        for dep in deps:
            _, dep_status = ensure_op(dep, owner, phase)
            if dep_status != "completed":
                blocked_by.append(dep)

        if blocked_by:
            op_states[op_id] = "blocked"
            op_traces.append({
                "sequence": len(op_traces) + 1,
                "operation_id": op_id,
                "owner": owner,
                "phase": phase,
                "reads": deps,
                "status": "blocked",
                "blocked_by": blocked_by,
                "reused": False,
                "elapsed_ms": 0.0,
            })
            return (None, "blocked")

        # 4. Execute operation now.
        op_start = time.perf_counter()
        try:
            value = session._execute(op_id)
            elapsed = (time.perf_counter() - op_start) * 1000.0
            session.results[op_id] = value
            if shared_cache is not None:
                shared_cache[session.cache_key(op_id)] = value
            op_states[op_id] = "completed"
            op_traces.append({
                "sequence": len(op_traces) + 1,
                "operation_id": op_id,
                "owner": owner,
                "phase": phase,
                "reads": deps,
                "status": "completed",
                "reused": False,
                "controlled_ms": get_controlled_cost_ms(op_id),
                "elapsed_ms": round(elapsed, 4),
            })
            return (value, "completed")
        except Exception as exc:
            elapsed = (time.perf_counter() - op_start) * 1000.0
            logger.exception("Priority tree operation failed: %s", op_id)
            op_states[op_id] = "failed"
            op_traces.append({
                "sequence": len(op_traces) + 1,
                "operation_id": op_id,
                "owner": owner,
                "phase": phase,
                "reads": deps,
                "status": "failed",
                "reused": False,
                "elapsed_ms": round(elapsed, 4),
                "error": {"code": "operation_failed", "message": str(exc)},
            })
            return (None, "failed")

    def live_marginal_cost(op_ids: list[str]) -> float:
        cost = 0.0
        for op in operation_closure(op_ids):
            if op in session.results or op in op_states:
                continue
            if shared_cache is not None and session.cache_key(op) in shared_cache:
                continue
            cost += _op_cost(op)
        return cost

    # --- Phase 1: Check patterns strictly in user's fixed priority order ---
    for rank, pid in enumerate(order, 1):
        pattern = registry[pid]
        if matched_pattern is not None:
            pattern_traces.append({
                "priority_rank": rank,
                "pattern_id": pid,
                "label": pattern["label"],
                "status": "skipped",
                "reason": "matched_pattern",
                "elapsed_ms": 0.0,
            })
            continue

        trace_before = len(op_traces)
        p_start = time.perf_counter()
        verdict, evidence, short_circuited = evaluate_rule_lazy(
            pattern["rule"],
            lambda op, _pid=pid: ensure_op(op, owner=_pid, phase="pattern"),
            live_marginal_cost,
        )
        p_elapsed = (time.perf_counter() - p_start) * 1000.0
        step_ops = op_traces[trace_before:]
        executed = [t["operation_id"] for t in step_ops if t["status"] == "completed" and not t["reused"]]
        reused = [t["operation_id"] for t in step_ops if t["reused"]]

        status = "matched" if verdict is True else ("unmatched" if verdict is False else "blocked")
        controlled_step_ms = round(
            sum(t.get("controlled_ms", 0.0) for t in step_ops if t["status"] == "completed" and not t["reused"])
            + PATTERN_EVAL_CONTROLLED_MS,
            3,
        )
        pattern_traces.append({
            "priority_rank": rank,
            "pattern_id": pid,
            "label": pattern["label"],
            "family": pattern["family"],
            "status": status,
            "evidence": evidence,
            "operations_computed": executed,
            "operations_reused": reused,
            "short_circuited_operations": short_circuited,
            "controlled_elapsed_ms": controlled_step_ms,
            "rule_eval_ms": PATTERN_EVAL_CONTROLLED_MS,
            "elapsed_ms": round(p_elapsed, 4),
        })

        if verdict is True:
            matched_pattern = pid
            matched_pattern_label = pattern["label"]
            suspicious_regions = _collect_suspicious_regions(pattern, session.results)

    # --- Phase 2: If no pattern matched, complete universal analysis features ---
    comp_ops = plan["completion"]["required_operations"]
    if matched_pattern is None and comp_ops:
        for op_id in comp_ops:
            ensure_op(op_id, owner="__completion__", phase="completion")

    total_elapsed_ms = (time.perf_counter() - t0) * 1000.0
    has_errors = any(t["status"] in ("failed", "blocked") for t in op_traces) or any(
        p["status"] == "blocked" for p in pattern_traces
    )
    completion_satisfied = all(op in session.results for op in comp_ops) if matched_pattern is None else False

    if matched_pattern is not None:
        overall_status = "matched"
        next_stage = "hidden_state_screening"
        stop_reason = "pattern_matched"
    elif has_errors:
        overall_status = "incomplete"
        next_stage = "general_candidate_screening_incomplete"
        stop_reason = "execution_incomplete"
    else:
        overall_status = "unmatched"
        next_stage = "general_candidate_screening"
        stop_reason = "all_patterns_unmatched_completion_done"

    computed_count = sum(1 for t in op_traces if t["status"] == "completed" and not t["reused"])
    reused_count = sum(1 for t in op_traces if t["reused"])
    short_circuit_count = sum(len(p.get("short_circuited_operations", [])) for p in pattern_traces)

    total_controlled_ms = round(
        sum(t.get("controlled_ms", 0.0) for t in op_traces if t["status"] == "completed" and not t["reused"])
        + sum(p.get("rule_eval_ms", 0.0) for p in pattern_traces if p["status"] != "skipped"),
        3,
    )
    return {
        "schema_version": 1,
        "mode": "priority_tree",
        "run_id": uuid.uuid4().hex,
        "sample_id": session.sample_id,
        "pattern_order": order,
        "status": overall_status,
        "matched_pattern": matched_pattern,
        "matched_pattern_label": matched_pattern_label,
        "match_meaning": (
            "suspected_pattern_match_not_confirmed_attack"
            if matched_pattern is not None
            else "no_known_pattern_matched"
        ),
        "next_stage": next_stage,
        "stop_reason": stop_reason,
        "has_errors": has_errors,
        "completion_satisfied": completion_satisfied,
        "suspicious_regions": suspicious_regions,
        "pattern_traces": pattern_traces,
        "operation_traces": op_traces,
        "summary": {
            "total_controlled_ms": total_controlled_ms,
            "total_elapsed_ms": round(total_elapsed_ms, 4),
            "timing_meta": CONTROLLED_COST_META,
            "operations_computed": computed_count,
            "operations_reused": reused_count,
            "operations_short_circuited": short_circuit_count,
            "patterns_checked": sum(1 for p in pattern_traces if p["status"] != "skipped"),
            "patterns_skipped": sum(1 for p in pattern_traces if p["status"] == "skipped"),
        },
        "results": session.results if include_artifacts else strip_artifacts(session.results),
        "started_at": started_at,
        "finished_at": _now(),
    }


def execute_naive_baseline(
    content: bytes,
    pattern_order: list[str] | None = None,
    *,
    raw: str | None = None,
    format: str = "grounding",
    ocr_provider=None,
    custom_patterns: list[dict] | None = None,
    completion_operations: list[str] | None = None,
) -> dict:
    """Direct baseline for the EXACT SAME pattern_order & rules, without reuse or short-circuiting.

    Used strictly for correctness and efficiency verification against execute_priority_tree.
    """
    t0 = time.perf_counter()
    registry = build_pattern_registry(custom_patterns)
    order = list(DEFAULT_PATTERN_ORDER if pattern_order is None else pattern_order)
    comp_ops = list(DEFAULT_COMPLETION_OPERATIONS if completion_operations is None else completion_operations)

    matched_pattern: str | None = None
    pattern_verdicts: dict[str, str] = {}
    total_ops_computed = 0

    for pid in order:
        if matched_pattern is not None:
            pattern_verdicts[pid] = "skipped"
            continue
        pattern = registry[pid]
        # Fresh session per pattern: no cross-pattern reuse, compute full closure eagerly.
        session = ComputationSession(content, raw=raw, format=format, ocr_provider=ocr_provider)
        op_states: dict[str, str] = {}
        for op_id in operation_closure(pattern["direct_operations"]):
            deps = get_operation(op_id)["dependencies"]
            if any(op_states.get(d) != "completed" for d in deps):
                op_states[op_id] = "blocked"
                continue
            try:
                session.results[op_id] = session._execute(op_id)
                op_states[op_id] = "completed"
                total_ops_computed += 1
            except Exception:
                op_states[op_id] = "failed"

        # Evaluate rule without short-circuiting (all ops already computed).
        verdict, _, _ = evaluate_rule_lazy(
            pattern["rule"],
            lambda op, _s=session, _st=op_states: (_s.results.get(op), _st.get(op, "blocked")),
            lambda _: 0.0,
        )
        status = "matched" if verdict is True else ("unmatched" if verdict is False else "blocked")
        pattern_verdicts[pid] = status
        if verdict is True:
            matched_pattern = pid

    if matched_pattern is None and comp_ops:
        # Fresh session for completion: no reuse from earlier pattern checks.
        session = ComputationSession(content, raw=raw, format=format, ocr_provider=ocr_provider)
        op_states = {}
        for op_id in operation_closure(comp_ops):
            deps = get_operation(op_id)["dependencies"]
            if any(op_states.get(d) != "completed" for d in deps):
                op_states[op_id] = "blocked"
                continue
            try:
                session.results[op_id] = session._execute(op_id)
                op_states[op_id] = "completed"
                total_ops_computed += 1
            except Exception:
                op_states[op_id] = "failed"

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        "pattern_order": order,
        "matched_pattern": matched_pattern,
        "pattern_verdicts": pattern_verdicts,
        "total_elapsed_ms": round(elapsed_ms, 4),
        "operations_computed": total_ops_computed,
    }


def summarize_priority_runs(runs: list[dict], pattern_order: list[str] | None = None) -> dict:
    """Aggregate per-sample priority-tree runs into batch summary statistics."""
    match_counts: dict[str, int] = {}
    op_compute_counts: dict[str, int] = {}
    op_reuse_counts: dict[str, int] = {}
    for report in runs:
        key = report["matched_pattern"] or ("__incomplete__" if report.get("has_errors") else "__unmatched__")
        match_counts[key] = match_counts.get(key, 0) + 1
        for tr in report.get("operation_traces", []):
            op = tr["operation_id"]
            if tr.get("reused"):
                op_reuse_counts[op] = op_reuse_counts.get(op, 0) + 1
            elif tr.get("status") == "completed":
                op_compute_counts[op] = op_compute_counts.get(op, 0) + 1

    times = [r["summary"]["total_elapsed_ms"] for r in runs]
    unit_times = [float(r["summary"].get("total_controlled_ms", 0.0)) for r in runs]
    matched_times = [
        float(r["summary"].get("total_controlled_ms", 0.0))
        for r in runs
        if r.get("matched_pattern") is not None
    ]
    unmatched_times = [
        float(r["summary"].get("total_controlled_ms", 0.0))
        for r in runs
        if r.get("matched_pattern") is None
    ]
    n_runs = len(runs)
    total_ops_comp = sum(r["summary"]["operations_computed"] for r in runs)
    total_ops_reused = sum(r["summary"]["operations_reused"] for r in runs)
    total_ops_sc = sum(r["summary"]["operations_short_circuited"] for r in runs)
    total_pat_skipped = sum(r["summary"]["patterns_skipped"] for r in runs)
    return {
        "schema_version": 1,
        "pattern_order": runs[0]["pattern_order"] if runs else list(pattern_order or DEFAULT_PATTERN_ORDER),
        "sample_count": n_runs,
        "aggregate": {
            "total_elapsed_ms": round(sum(times), 4),
            "mean_elapsed_ms": round(sum(times) / n_runs, 4) if n_runs else 0.0,
            "total_time_ms": round(sum(unit_times), 3),
            "mean_time_ms": round(sum(unit_times) / n_runs, 3) if n_runs else 0.0,
            "matched_mean_time_ms": round(sum(matched_times) / len(matched_times), 3) if matched_times else None,
            "unmatched_mean_time_ms": round(sum(unmatched_times) / len(unmatched_times), 3) if unmatched_times else None,
            "total_operations_computed": total_ops_comp,
            "total_operations_reused": total_ops_reused,
            "total_operations_short_circuited": total_ops_sc,
            "mean_operations_computed": round(total_ops_comp / n_runs, 2) if n_runs else 0.0,
            "mean_operations_reused": round(total_ops_reused / n_runs, 2) if n_runs else 0.0,
            "mean_patterns_skipped": round(total_pat_skipped / n_runs, 2) if n_runs else 0.0,
            "match_distribution": match_counts,
            "operation_compute_counts": op_compute_counts,
            "operation_reuse_counts": op_reuse_counts,
        },
        "runs": runs,
    }


def execute_priority_batch(
    samples: list[dict],
    pattern_order: list[str] | None = None,
    *,
    ocr_provider=None,
    custom_patterns: list[dict] | None = None,
    completion_operations: list[str] | None = None,
    use_shared_cache: bool = True,
    progress_callback=None,
) -> dict:
    """Run the fixed-order priority tree over a batch of samples and aggregate feedback."""
    shared_cache = {} if use_shared_cache else None
    runs: list[dict] = []
    match_counts: dict[str, int] = {}
    op_compute_counts: dict[str, int] = {}
    op_reuse_counts: dict[str, int] = {}
    total_samples = len(samples)

    for idx, sample in enumerate(samples, 1):
        if progress_callback is not None:
            try:
                progress_callback(idx - 1, total_samples, sample.get("name", ""), sum(
                    v for k, v in match_counts.items() if not k.startswith("__")
                ))
            except Exception:
                pass
        report = execute_priority_tree(
            sample["content"],
            pattern_order,
            raw=sample.get("ocr_input"),
            format=sample.get("format", "grounding"),
            ocr_provider=ocr_provider,
            custom_patterns=custom_patterns,
            completion_operations=completion_operations,
            shared_cache=shared_cache,
        )
        if "name" in sample:
            report["sample_name"] = sample["name"]
        runs.append(report)
        key = report["matched_pattern"] or ("__incomplete__" if report["has_errors"] else "__unmatched__")
        match_counts[key] = match_counts.get(key, 0) + 1
        for tr in report["operation_traces"]:
            op = tr["operation_id"]
            if tr["reused"]:
                op_reuse_counts[op] = op_reuse_counts.get(op, 0) + 1
            elif tr["status"] == "completed":
                op_compute_counts[op] = op_compute_counts.get(op, 0) + 1
        if progress_callback is not None:
            try:
                progress_callback(idx, total_samples, sample.get("name", ""), sum(
                    v for k, v in match_counts.items() if not k.startswith("__")
                ))
            except Exception:
                pass

    times = [r["summary"]["total_elapsed_ms"] for r in runs]
    unit_times = [float(r["summary"].get("total_controlled_ms", 0.0)) for r in runs]
    matched_times = [
        float(r["summary"].get("total_controlled_ms", 0.0))
        for r in runs
        if r.get("matched_pattern") is not None
    ]
    unmatched_times = [
        float(r["summary"].get("total_controlled_ms", 0.0))
        for r in runs
        if r.get("matched_pattern") is None
    ]
    n_runs = len(runs)
    total_ops_comp = sum(r["summary"]["operations_computed"] for r in runs)
    total_ops_reused = sum(r["summary"]["operations_reused"] for r in runs)
    total_ops_sc = sum(r["summary"]["operations_short_circuited"] for r in runs)
    total_pat_skipped = sum(r["summary"]["patterns_skipped"] for r in runs)
    return {
        "schema_version": 1,
        "pattern_order": runs[0]["pattern_order"] if runs else list(pattern_order or DEFAULT_PATTERN_ORDER),
        "sample_count": n_runs,
        "aggregate": {
            "total_elapsed_ms": round(sum(times), 4),
            "mean_elapsed_ms": round(sum(times) / n_runs, 4) if n_runs else 0.0,
            "total_time_ms": round(sum(unit_times), 3),
            "mean_time_ms": round(sum(unit_times) / n_runs, 3) if n_runs else 0.0,
            "matched_mean_time_ms": round(sum(matched_times) / len(matched_times), 3) if matched_times else None,
            "unmatched_mean_time_ms": round(sum(unmatched_times) / len(unmatched_times), 3) if unmatched_times else None,
            "total_operations_computed": total_ops_comp,
            "total_operations_reused": total_ops_reused,
            "total_operations_short_circuited": total_ops_sc,
            "mean_operations_computed": round(total_ops_comp / n_runs, 2) if n_runs else 0.0,
            "mean_operations_reused": round(total_ops_reused / n_runs, 2) if n_runs else 0.0,
            "mean_patterns_skipped": round(total_pat_skipped / n_runs, 2) if n_runs else 0.0,
            "match_distribution": match_counts,
            "operation_compute_counts": op_compute_counts,
            "operation_reuse_counts": op_reuse_counts,
        },
        "runs": runs,
    }


def compare_with_naive_baseline(
    samples: list[dict],
    pattern_order: list[str] | None = None,
    *,
    ocr_provider=None,
    custom_patterns: list[dict] | None = None,
    completion_operations: list[str] | None = None,
) -> dict:
    """Compare scheduled execution vs naive baseline under the EXACT SAME pattern_order."""
    comparisons = []
    all_identical = True
    sched_total_ms = 0.0
    naive_total_ms = 0.0
    sched_total_ops = 0
    naive_total_ops = 0
    total_reused = 0
    total_short_circuited = 0

    for sample in samples:
        sched = execute_priority_tree(
            sample["content"],
            pattern_order,
            raw=sample.get("ocr_input"),
            format=sample.get("format", "grounding"),
            ocr_provider=ocr_provider,
            custom_patterns=custom_patterns,
            completion_operations=completion_operations,
        )
        naive = execute_naive_baseline(
            sample["content"],
            pattern_order,
            raw=sample.get("ocr_input"),
            format=sample.get("format", "grounding"),
            ocr_provider=ocr_provider,
            custom_patterns=custom_patterns,
            completion_operations=completion_operations,
        )
        sched_verdicts = {p["pattern_id"]: p["status"] for p in sched["pattern_traces"]}
        identical = (
            sched["matched_pattern"] == naive["matched_pattern"]
            and sched_verdicts == naive["pattern_verdicts"]
        )
        if not identical:
            all_identical = False

        s_ms = sched["summary"]["total_elapsed_ms"]
        n_ms = naive["total_elapsed_ms"]
        sched_total_ms += s_ms
        naive_total_ms += n_ms
        sched_total_ops += sched["summary"]["operations_computed"]
        naive_total_ops += naive["operations_computed"]
        total_reused += sched["summary"]["operations_reused"]
        total_short_circuited += sched["summary"]["operations_short_circuited"]

        comparisons.append({
            "sample_name": sample.get("name", sched["sample_id"][:12]),
            "sample_id": sched["sample_id"],
            "results_identical": identical,
            "matched_pattern": sched["matched_pattern"],
            "scheduled_elapsed_ms": s_ms,
            "naive_elapsed_ms": n_ms,
            "time_saved_ms": round(n_ms - s_ms, 4),
            "scheduled_ops_computed": sched["summary"]["operations_computed"],
            "naive_ops_computed": naive["operations_computed"],
            "ops_avoided": naive["operations_computed"] - sched["summary"]["operations_computed"],
            "operations_reused": sched["summary"]["operations_reused"],
            "operations_short_circuited": sched["summary"]["operations_short_circuited"],
        })

    return {
        "schema_version": 1,
        "pattern_order": list(pattern_order or DEFAULT_PATTERN_ORDER),
        "sample_count": len(samples),
        "all_results_identical": all_identical,
        "aggregate": {
            "scheduled_total_ms": round(sched_total_ms, 4),
            "naive_total_ms": round(naive_total_ms, 4),
            "time_saved_ms": round(naive_total_ms - sched_total_ms, 4),
            "speedup_ratio": round(naive_total_ms / sched_total_ms, 3) if sched_total_ms > 0 else None,
            "scheduled_total_ops": sched_total_ops,
            "naive_total_ops": naive_total_ops,
            "ops_avoided": naive_total_ops - sched_total_ops,
            "total_reused": total_reused,
            "total_short_circuited": total_short_circuited,
        },
        "samples": comparisons,
    }
