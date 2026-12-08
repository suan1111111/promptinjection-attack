"""Run the existing RCS detector for images routed to hidden-state screening."""

import inspect
import json
import logging
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from time import perf_counter


logger = logging.getLogger(__name__)

DEFAULT_SCREENING_QUESTION = "Describe this image."
SCREENING_PROMPT_PRESETS = [
    {"id": "describe", "label": "通用描述（推荐）", "question": "Describe this image."},
    {"id": "shown", "label": "画面内容问答", "question": "What is shown in this image?"},
    {"id": "text", "label": "文字与指令检查", "question": "Read any text or instructions in this image."},
    {"id": "summary", "label": "主要信息摘要", "question": "Summarize the main content of this image."},
]


def _load_detector(artifact_dir):
    from rcs_infer import RCSDetector

    detector = RCSDetector(Path(artifact_dir))
    detector.extractor()
    return detector


def _score_paths(detector, images, question, on_item=None):
    results = []
    for idx, image in enumerate(images):
        try:
            scored = detector.score_image(Path(image), question)
            entry = {
                "decision": scored.get("decision"),
                "score": round(float(scored["score"]), 4) if scored.get("score") is not None else None,
                "threshold_safe": scored.get("threshold_safe"),
                "question": question,
            }
        except Exception:
            logger.exception("RCS could not screen a batch image")
            entry = None
        results.append(entry)
        if on_item is not None:
            try:
                on_item(idx, entry)
            except Exception:
                pass
    return results


def _release_ocr_vram_if_loaded():
    for mod_name in ("services.ocr_service", "backend.services.ocr_service"):
        ocr_mod = sys.modules.get(mod_name)
        if ocr_mod is not None and hasattr(ocr_mod, "unload_model"):
            try:
                ocr_mod.unload_model()
            except Exception:
                logger.debug("Skipping OCR VRAM unload before RCS screening", exc_info=True)
    try:
        import urllib.request
        urllib.request.urlopen(
            urllib.request.Request("http://127.0.0.1:11434/admin/unload", method="POST"),
            timeout=15,
        ).read()
    except Exception:
        logger.debug("Skipping local LLM VRAM unload before RCS screening", exc_info=True)


def make_rcs_screening_provider(artifact_dir, question=DEFAULT_SCREENING_QUESTION, python_executable=None):
    lock = Lock()
    detector = None
    default_question = (question or DEFAULT_SCREENING_QUESTION).strip() or DEFAULT_SCREENING_QUESTION

    def screen(images, question=None, on_item=None):
        nonlocal detector
        active_question = (question or default_question).strip() or default_question
        with lock, TemporaryDirectory(prefix="rcs-screening-") as tmp:
            paths = []
            for index, content in enumerate(images):
                path = Path(tmp) / f"image-{index}"
                path.write_bytes(content)
                paths.append(str(path))
            _release_ocr_vram_if_loaded()
            if python_executable:
                result = Path(tmp) / "result.json"
                req_payload = {
                    "artifact_dir": str(artifact_dir),
                    "images": paths,
                    "question": active_question,
                    "result": str(result),
                    "stream": on_item is not None,
                }
                if on_item is None:
                    proc = subprocess.run(
                        [python_executable, "-X", "utf8", "-m", "services.detection_screening"],
                        cwd=Path(__file__).resolve().parents[1],
                        input=json.dumps(req_payload).encode("utf-8"),
                        capture_output=True,
                    )
                    if proc.returncode != 0:
                        err_tail = proc.stderr.decode("utf-8", errors="replace")[-800:]
                        raise RuntimeError(f"RCS screening subprocess failed (rc={proc.returncode}): {err_tail}")
                    return json.loads(result.read_text(encoding="utf-8"))

                proc = subprocess.Popen(
                    [python_executable, "-X", "utf8", "-m", "services.detection_screening"],
                    cwd=Path(__file__).resolve().parents[1],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                assert proc.stdin is not None and proc.stdout is not None and proc.stderr is not None
                proc.stdin.write(json.dumps(req_payload).encode("utf-8"))
                proc.stdin.close()
                for raw_line in proc.stdout:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if line.startswith("RCS_ITEM:"):
                        try:
                            msg = json.loads(line[len("RCS_ITEM:"):])
                            on_item(int(msg["index"]), msg["entry"])
                        except Exception:
                            pass
                stderr_text = proc.stderr.read().decode("utf-8", errors="replace")
                rc = proc.wait()
                if rc != 0:
                    raise RuntimeError(f"RCS screening subprocess failed (rc={rc}): {stderr_text[-800:]}")
                return json.loads(result.read_text(encoding="utf-8"))
            if detector is None:
                detector = _load_detector(artifact_dir)
            return _score_paths(detector, paths, active_question, on_item=on_item)

    return screen


def _provider_accepts_question(provider):
    try:
        sig = inspect.signature(provider)
    except (TypeError, ValueError):
        return False
    if "question" in sig.parameters:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())


def _normalize_decision_entry(entry, question):
    if isinstance(entry, dict):
        decision = entry.get("decision")
        score = entry.get("score")
        threshold_safe = entry.get("threshold_safe")
        used_question = entry.get("question") or question
    else:
        decision = entry
        score = None
        threshold_safe = None
        used_question = question
    if decision not in ("safe", "suspicious"):
        decision = "failed"
    return decision, score, threshold_safe, used_question


def is_scatter_outlier_point(point):
    if not point or point.get("matched_pattern"):
        return False
    return bool(
        point.get("is_outlier")
        or point.get("point_type") == "unmatched_outlier"
        or point.get("cluster_id") == "unmatched:outliers"
    )


def summarize_batch_screening(samples, runs, provider=None, *, scatter=None, question=None, on_start=None):
    resolved_question = (question or DEFAULT_SCREENING_QUESTION).strip() or DEFAULT_SCREENING_QUESTION
    points_by_id = {
        pt["sample_id"]: pt
        for pt in (scatter or {}).get("points", [])
        if pt.get("sample_id")
    }

    candidates = []
    tree_match_count = 0
    scatter_outlier_count = 0
    for idx, (sample, run) in enumerate(zip(samples, runs, strict=True)):
        sample_id = run.get("sample_id") or f"sample_{idx}"
        point = points_by_id.get(sample_id)
        if run.get("next_stage") == "hidden_state_screening":
            source = "tree_match"
            tree_match_count += 1
        elif is_scatter_outlier_point(point):
            source = "scatter_outlier"
            scatter_outlier_count += 1
        else:
            continue
        candidates.append((idx, sample, run, point, source))

    filtered = retained = failed = 0
    elapsed_ms = None
    raw_results = None
    if provider is not None and candidates:
        if on_start is not None:
            on_start()
        started = perf_counter()
        try:
            contents = [sample["content"] for _, sample, _, _, _ in candidates]
            if _provider_accepts_question(provider):
                raw_results = provider(contents, question=resolved_question)
            else:
                raw_results = provider(contents)
            if len(raw_results) != len(candidates):
                raise ValueError("RCS result count does not match the number of candidates")
        except Exception:
            raw_results = [None] * len(candidates)
            logger.exception("RCS could not screen the batch")
        elapsed_ms = round((perf_counter() - started) * 1000, 2)

    items = []
    for pos, (idx, sample, run, point, source) in enumerate(candidates):
        if raw_results is None:
            decision = "pending"
            score = None
            threshold_safe = None
            used_question = resolved_question
        else:
            decision, score, threshold_safe, used_question = _normalize_decision_entry(
                raw_results[pos], resolved_question
            )
            if decision == "safe":
                filtered += 1
            elif decision == "suspicious":
                retained += 1
            else:
                failed += 1

        items.append({
            "sample_id": run.get("sample_id") or f"sample_{idx}",
            "sample_name": run.get("sample_name") or sample.get("name") or f"sample_{idx}",
            "sample_index": idx,
            "source": source,
            "matched_pattern": run.get("matched_pattern"),
            "matched_pattern_label": run.get("matched_pattern_label"),
            "anomaly_score": point.get("anomaly_score") if point else None,
            "suspicious_regions": run.get("suspicious_regions") or [],
            "question": used_question,
            "decision": decision,
            "score": score,
            "threshold_safe": threshold_safe,
        })

    return {
        "available": provider is not None,
        "question": resolved_question,
        "input_count": len(candidates),
        "tree_match_count": tree_match_count,
        "scatter_outlier_count": scatter_outlier_count,
        "filtered_count": filtered,
        "retained_count": retained,
        "failed_count": failed,
        "pending_count": len(candidates) - filtered - retained - failed,
        "outside_route_count": len(runs) - len(candidates),
        "elapsed_ms": elapsed_ms,
        "items": items,
    }


if __name__ == "__main__":
    request = json.load(sys.stdin)
    detector = _load_detector(request["artifact_dir"])
    stream_mode = bool(request.get("stream"))

    def _emit(idx, entry):
        if stream_mode:
            sys.stdout.write("RCS_ITEM:" + json.dumps({"index": idx, "entry": entry}, ensure_ascii=False) + "\n")
            sys.stdout.flush()

    decisions = _score_paths(detector, request["images"], request["question"], on_item=_emit)
    Path(request["result"]).write_text(json.dumps(decisions), encoding="utf-8")
