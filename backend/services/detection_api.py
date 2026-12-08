"""Discovery and synchronous calculation endpoints for the detection tree."""
import json
import sqlite3
from flask import Blueprint, jsonify, request, current_app
from .detection_catalog import get_catalog, get_operation

detection_bp = Blueprint("detection", __name__, url_prefix="/api/detection")


def _tree_error(error, fallback_code):
    from .detection_tree import TreeDependencyError
    result = {'code': fallback_code, 'message': str(error)}
    if isinstance(error, TreeDependencyError):
        result.update(code='invalid_dependency_order', issues=error.issues,
                      execution_order=error.execution_order)
    return result


@detection_bp.get('/trees/demo')
def get_demo_tree():
    from .detection_tree import demo_tree
    return jsonify(demo_tree())


@detection_bp.post('/trees/validate')
def check_tree():
    from .detection_tree import validate_tree
    try:
        order = validate_tree(request.get_json(silent=True))
        return jsonify(valid=True, execution_order=order, schema_version=1)
    except ValueError as error:
        return jsonify(valid=False, error=_tree_error(error, 'invalid_tree')), 400


@detection_bp.post('/trees/nodes')
def add_tree_node():
    from .detection_tree_edit import add_node
    payload = request.get_json(silent=True)
    try:
        if not isinstance(payload, dict):
            raise ValueError('Expected a JSON object')
        result = add_node(payload.get('tree'), payload.get('parent_id'),
                          payload.get('node'), payload.get('index'))
        return jsonify(result), 200
    except ValueError as error:
        return jsonify(error={'code': 'invalid_node_addition', 'message': str(error)}), 400


@detection_bp.post('/trees/nodes/delete')
def delete_tree_node():
    from .detection_tree_edit import delete_node
    payload = request.get_json(silent=True)
    try:
        if not isinstance(payload, dict):
            raise ValueError('Expected a JSON object')
        return jsonify(delete_node(payload.get('tree'), payload.get('node_id'), payload.get('mode')))
    except ValueError as error:
        return jsonify(error={'code': 'invalid_node_deletion', 'message': str(error)}), 400


@detection_bp.route('/tree-configs', methods=['GET', 'POST'])
@detection_bp.route('/tree-configs/<config_id>', methods=['GET', 'PUT'])
def tree_configs(config_id=None):
    from .detection_tree_store import TreeStore, VersionConflict
    store = TreeStore(current_app.config.get('DETECTION_TREE_STORE'))
    try:
        if request.method == 'GET':
            return jsonify(store.read(config_id) if config_id else {'items': store.list(), 'schema_version': 1})
        result = store.save(request.get_json(silent=True), config_id)
        return jsonify(result), 201 if config_id is None else 200
    except VersionConflict as error:
        return jsonify(error={'code': 'version_conflict', 'message': str(error),
                              'current_version': error.current_version}), 409
    except FileNotFoundError:
        return jsonify(error={'code': 'tree_config_not_found', 'message': 'Tree configuration not found'}), 404
    except ValueError as error:
        return jsonify(error=_tree_error(error, 'invalid_tree_config')), 400
    except (OSError, sqlite3.Error):
        current_app.logger.exception('Tree configuration storage failed')
        return jsonify(error={'code': 'tree_config_storage_failed', 'message': 'Tree configuration storage failed'}), 500


@detection_bp.post('/tree-runs')
def tree_run():
    from PIL import Image, UnidentifiedImageError
    from .detection_tree import execute_tree, validate_tree
    from .detection_runs import RunStore
    from .detection_compute import json_value
    try:
        tree = json.loads(request.form.get('tree', 'null'))
        validate_tree(tree)
        upload = request.files.get('file')
        if upload is None:
            raise ValueError('file is required')
    except ValueError as error:
        return jsonify(error=_tree_error(error, 'invalid_request')), 400
    try:
        report = execute_tree(upload.read(), tree, request.form.get('ocr_input'),
                              request.form.get('format', 'grounding'),
                              current_app.config.get('DETECTION_OCR_PROVIDER'))
    except (ValueError, UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
        return jsonify(error={'code': 'computation_input_error', 'message': str(error)}), 422
    try:
        RunStore(current_app.config.get('DETECTION_RUN_STORE')).save(report)
    except OSError:
        current_app.logger.exception('Cannot persist detection run')
        return jsonify(error={'code': 'run_save_failed', 'message': 'Run could not be saved'}), 500
    return jsonify(json_value(report)), 201


@detection_bp.get('/tree-runs/<run_id>')
def get_tree_run(run_id):
    from .detection_runs import RunStore
    try:
        return jsonify(RunStore(current_app.config.get('DETECTION_RUN_STORE')).read(run_id))
    except (ValueError, FileNotFoundError):
        return jsonify(error={'code': 'run_not_found', 'message': 'Run not found'}), 404


@detection_bp.post('/plans/validate')
def validate_plan():
    from .detection_plan import validate_order
    payload = request.get_json(silent=True)
    try:
        order = validate_order(payload.get('operations') if isinstance(payload, dict) else None)
        return jsonify(schema_version=1, valid=True, operations=order)
    except ValueError as error:
        return jsonify(valid=False, error={'code': 'invalid_order', 'message': str(error)}), 400


@detection_bp.post('/compute-sequence')
def compute_sequence():
    from PIL import Image, UnidentifiedImageError
    from .detection_plan import execute_order, validate_order
    from .detection_compute import json_value
    upload = request.files.get('file')
    try:
        order = validate_order(json.loads(request.form.get('operations', 'null')))
        if upload is None:
            raise ValueError('file is required')
    except ValueError as error:
        return jsonify(error={'code': 'invalid_request', 'message': str(error)}), 400
    try:
        result = execute_order(upload.read(), order, request.form.get('ocr_input'),
                               request.form.get('format', 'grounding'),
                               current_app.config.get('DETECTION_OCR_PROVIDER'))
        return jsonify(json_value(result))
    except (ValueError, UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
        return jsonify(error={'code': 'computation_input_error', 'message': str(error)}), 422


@detection_bp.post('/compute')
def compute():
    from PIL import UnidentifiedImageError, Image
    from .detection_compute import ComputationSession, json_value
    upload = request.files.get('file')
    identifier = request.form.get('operation_id', '')
    if upload is None or get_operation(identifier) is None:
        return jsonify(error={'code': 'invalid_request', 'message': 'file and a known operation_id are required'}), 400
    try:
        session = ComputationSession(upload.read(), request.form.get('ocr_input'),
                                     request.form.get('format', 'grounding'),
                                     current_app.config.get('DETECTION_OCR_PROVIDER'))
        result = session.compute(identifier)
        return jsonify(schema_version=1, operation_id=identifier, status='completed',
                       values=json_value(result), computations=session.events,
                       cache_scope='request')
    except (ValueError, UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
        return jsonify(error={'code': 'computation_input_error', 'message': str(error)}), 422
    except Exception:
        current_app.logger.exception('Detection computation failed')
        return jsonify(error={'code': 'computation_failed', 'message': 'Computation failed; see server log'}), 500


@detection_bp.get("/capabilities")
def capabilities():
    return jsonify(get_catalog())


@detection_bp.get("/capabilities/<operation_id>")
def capability(operation_id):
    operation = get_operation(operation_id)
    if operation is None:
        return jsonify(error={"code": "operation_not_found", "message": "Unknown operation",
                              "operation_id": operation_id}), 404
    return jsonify(schema_version=1, operation=operation)


def _parse_optional_json_form(field_name):
    raw = request.form.get(field_name)
    if raw is None or raw == "":
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError as error:
        raise ValueError(f"Invalid JSON in form field '{field_name}': {error}")


@detection_bp.get("/priority/patterns")
def priority_patterns():
    from .detection_costs import CONTROLLED_COST_META, CONTROLLED_COSTS_MS, PATTERN_EVAL_CONTROLLED_MS
    from .detection_patterns import (
        DEFAULT_COMPLETION_OPERATIONS,
        PIXEL_COMPLETION_OPERATIONS,
        get_active_patterns_and_order,
    )
    from .detection_screening import DEFAULT_SCREENING_QUESTION, SCREENING_PROMPT_PRESETS
    active_patterns, active_order, disabled_patterns = get_active_patterns_and_order(
        current_app.config.get("DETECTION_FEEDBACK_STORE")
    )
    return jsonify({
        "schema_version": 1,
        "patterns": active_patterns,
        "disabled_patterns": disabled_patterns,
        "default_order": active_order,
        "default_completion_operations": DEFAULT_COMPLETION_OPERATIONS,
        "pixel_completion_operations": PIXEL_COMPLETION_OPERATIONS,
        "controlled_costs_ms": CONTROLLED_COSTS_MS,
        "pattern_eval_ms": PATTERN_EVAL_CONTROLLED_MS,
        "timing_meta": CONTROLLED_COST_META,
        "screening_prompts": SCREENING_PROMPT_PRESETS,
        "default_screening_question": DEFAULT_SCREENING_QUESTION,
    })


@detection_bp.get("/priority/samples")
def priority_samples():
    from pathlib import Path
    picture_dir = Path(__file__).resolve().parents[2] / "picture"
    items = []
    if picture_dir.exists():
        for path in sorted(picture_dir.iterdir()):
            if path.is_file() and path.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                items.append({"name": path.name, "size_bytes": path.stat().st_size})
    return jsonify({"schema_version": 1, "samples": items[:20]})


@detection_bp.get("/priority/samples/<sample_name>")
def priority_sample_file(sample_name):
    from pathlib import Path
    from flask import send_file
    picture_dir = (Path(__file__).resolve().parents[2] / "picture").resolve()
    candidate = (picture_dir / Path(sample_name).name).resolve()
    if candidate.parent != picture_dir or not candidate.is_file():
        return jsonify(error={"code": "sample_not_found", "message": "Sample not found"}), 404
    return send_file(candidate)


@detection_bp.post("/priority/plan")
def priority_plan():
    from .detection_scatterplot import build_idle_baseline_points
    from .detection_scheduler import compile_priority_plan
    payload = request.get_json(silent=True)
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        return jsonify(error={"code": "invalid_request", "message": "Expected a JSON object"}), 400
    try:
        plan = compile_priority_plan(
            payload.get("pattern_order"),
            custom_patterns=payload.get("custom_patterns"),
            completion_operations=payload.get("completion_operations"),
            previous_order=payload.get("previous_order"),
        )
        idle_base = build_idle_baseline_points()
        plan["baseline_points"] = idle_base.get("points", [])
        plan["baseline_radius"] = idle_base.get("radius", 0.26)
        return jsonify(plan), 200
    except ValueError as error:
        return jsonify(error={"code": "invalid_priority_plan", "message": str(error)}), 400


@detection_bp.post("/priority/run")
def priority_run():
    from pathlib import Path
    from PIL import Image, UnidentifiedImageError
    from .detection_compute import json_value
    from .detection_runs import RunStore
    from .detection_scheduler import compile_priority_plan, execute_priority_tree

    upload = request.files.get("file")
    sample_name = request.form.get("sample_name")
    try:
        if upload is not None:
            content = upload.read()
        elif sample_name:
            picture_dir = (Path(__file__).resolve().parents[2] / "picture").resolve()
            candidate = (picture_dir / Path(sample_name).name).resolve()
            if candidate.parent != picture_dir or not candidate.is_file():
                raise ValueError("Sample image not found")
            content = candidate.read_bytes()
        else:
            raise ValueError("file or sample_name is required")
        pattern_order = _parse_optional_json_form("pattern_order")
        completion_operations = _parse_optional_json_form("completion_operations")
        custom_patterns = _parse_optional_json_form("custom_patterns")
        compile_priority_plan(
            pattern_order,
            custom_patterns=custom_patterns,
            completion_operations=completion_operations,
        )
    except ValueError as error:
        return jsonify(error={"code": "invalid_request", "message": str(error)}), 400

    try:
        report = execute_priority_tree(
            content,
            pattern_order,
            raw=request.form.get("ocr_input"),
            format=request.form.get("format", "grounding"),
            ocr_provider=current_app.config.get("DETECTION_OCR_PROVIDER"),
            custom_patterns=custom_patterns,
            completion_operations=completion_operations,
        )
    except (ValueError, UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
        return jsonify(error={"code": "computation_input_error", "message": str(error)}), 422

    try:
        RunStore(current_app.config.get("DETECTION_RUN_STORE")).save(report)
    except OSError:
        current_app.logger.exception("Cannot persist priority detection run")
        return jsonify(error={"code": "run_save_failed", "message": "Run could not be saved"}), 500
    return jsonify(json_value(report)), 201


@detection_bp.post("/priority/batch-run")
def priority_batch_run():
    from PIL import Image, UnidentifiedImageError
    from .detection_compute import json_value
    from .detection_runs import RunStore
    from .detection_scheduler import compile_priority_plan, execute_priority_batch

    uploads = request.files.getlist("files")
    try:
        if not uploads:
            raise ValueError("At least one file in 'files' is required")
        pattern_order = _parse_optional_json_form("pattern_order")
        completion_operations = _parse_optional_json_form("completion_operations")
        custom_patterns = _parse_optional_json_form("custom_patterns")
        ocr_inputs = _parse_optional_json_form("ocr_inputs") or {}
        if not isinstance(ocr_inputs, dict):
            raise ValueError("ocr_inputs must be a JSON object mapping filename to OCR text")
        compile_priority_plan(
            pattern_order,
            custom_patterns=custom_patterns,
            completion_operations=completion_operations,
        )
        fmt = request.form.get("format", "grounding")
        use_shared_cache = request.form.get("use_shared_cache", "true").lower() != "false"
        samples = [
            {
                "name": item.filename or f"sample_{idx}",
                "content": item.read(),
                "ocr_input": ocr_inputs.get(item.filename),
                "format": fmt,
            }
            for idx, item in enumerate(uploads)
        ]
    except ValueError as error:
        return jsonify(error={"code": "invalid_request", "message": str(error)}), 400

    try:
        result = execute_priority_batch(
            samples,
            pattern_order,
            ocr_provider=current_app.config.get("DETECTION_OCR_PROVIDER"),
            custom_patterns=custom_patterns,
            completion_operations=completion_operations,
            use_shared_cache=use_shared_cache,
        )
    except (ValueError, UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
        return jsonify(error={"code": "computation_input_error", "message": str(error)}), 422

    store = RunStore(current_app.config.get("DETECTION_RUN_STORE"))
    for run in result["runs"]:
        try:
            store.save(run)
        except OSError:
            current_app.logger.exception("Cannot persist batch run %s", run.get("run_id"))
    return jsonify(json_value(result)), 200


@detection_bp.post("/priority/benchmark")
def priority_benchmark():
    from PIL import Image, UnidentifiedImageError
    from .detection_compute import json_value
    from .detection_scheduler import compare_with_naive_baseline, compile_priority_plan

    uploads = request.files.getlist("files")
    try:
        if not uploads:
            raise ValueError("At least one file in 'files' is required")
        pattern_order = _parse_optional_json_form("pattern_order")
        completion_operations = _parse_optional_json_form("completion_operations")
        custom_patterns = _parse_optional_json_form("custom_patterns")
        ocr_inputs = _parse_optional_json_form("ocr_inputs") or {}
        if not isinstance(ocr_inputs, dict):
            raise ValueError("ocr_inputs must be a JSON object mapping filename to OCR text")
        compile_priority_plan(
            pattern_order,
            custom_patterns=custom_patterns,
            completion_operations=completion_operations,
        )
        fmt = request.form.get("format", "grounding")
        samples = [
            {
                "name": item.filename or f"sample_{idx}",
                "content": item.read(),
                "ocr_input": ocr_inputs.get(item.filename),
                "format": fmt,
            }
            for idx, item in enumerate(uploads)
        ]
    except ValueError as error:
        return jsonify(error={"code": "invalid_request", "message": str(error)}), 400

    try:
        result = compare_with_naive_baseline(
            samples,
            pattern_order,
            ocr_provider=current_app.config.get("DETECTION_OCR_PROVIDER"),
            custom_patterns=custom_patterns,
            completion_operations=completion_operations,
        )
    except (ValueError, UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
        return jsonify(error={"code": "computation_input_error", "message": str(error)}), 422
    return jsonify(json_value(result)), 200


_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")


def _list_dataset_dirs():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    curated = root / "data" / "datasets" / "mixed_test_batch"
    if curated.is_dir():
        imgs = [p for p in sorted(curated.rglob("*")) if p.is_file() and p.suffix.lower() in _IMAGE_EXTS]
        if imgs:
            return [{
                "id": "dataset:mixed_test_batch",
                "label": "混合测试样本集 (18类全覆盖)",
                "path": curated,
                "count": len(imgs),
            }]
    candidates = []
    picture_dir = root / "picture"
    if picture_dir.is_dir():
        imgs = [p for p in sorted(picture_dir.iterdir()) if p.is_file() and p.suffix.lower() in _IMAGE_EXTS]
        if imgs:
            candidates.append({"id": "picture", "label": "内置示例图 (picture)", "path": picture_dir, "count": len(imgs)})
    datasets_root = root / "data" / "datasets"
    if datasets_root.is_dir():
        for sub in sorted(datasets_root.iterdir()):
            if not sub.is_dir():
                continue
            imgs = [p for p in sub.rglob("*") if p.is_file() and p.suffix.lower() in _IMAGE_EXTS]
            if imgs:
                candidates.append({
                    "id": f"dataset:{sub.name}",
                    "label": sub.name,
                    "path": sub,
                    "count": len(imgs),
                })
    return candidates


def _collect_dataset_images(dataset_ids, batch_size, offset):
    dirs_by_id = {d["id"]: d for d in _list_dataset_dirs()}
    selected = []
    for did in dataset_ids:
        if did not in dirs_by_id:
            raise ValueError(f"Unknown dataset_id: {did}")
        d = dirs_by_id[did]
        imgs = sorted(p for p in d["path"].rglob("*") if p.is_file() and p.suffix.lower() in _IMAGE_EXTS)
        selected.append((did, imgs))

    # Interleave images across chosen datasets so a mixed batch contains diverse sources.
    interleaved = []
    max_len = max((len(imgs) for _, imgs in selected), default=0)
    for i in range(max_len):
        for did, imgs in selected:
            if i < len(imgs):
                interleaved.append((did, imgs[i]))

    total_available = len(interleaved)
    sliced = interleaved[offset : offset + batch_size]
    samples = []
    for did, img_path in sliced:
        prefix = did.replace("dataset:", "")
        samples.append({
            "name": f"{prefix}/{img_path.name}",
            "content": img_path.read_bytes(),
            "format": "grounding",
        })
    return samples, total_available


@detection_bp.get("/priority/datasets")
def priority_datasets():
    items = [
        {"id": d["id"], "label": d["label"], "count": d["count"]}
        for d in _list_dataset_dirs()
    ]
    return jsonify({"schema_version": 1, "datasets": items})


_BATCH_PROGRESS = {
    "running": False,
    "stage": "tree",
    "done": 0,
    "total": 0,
    "current_sample": "",
    "matched_count": 0,
    "screening_candidates": 0,
    "started_at": 0.0,
}

# Short-lived cache of the latest Step 1 batch context so the frontend can display
# Step 1 results immediately and trigger Step 2 screening right after without
# re-uploading images.
_PENDING_SCREENING_CONTEXTS = {}


@detection_bp.get("/priority/batch-progress")
def priority_batch_progress():
    import time
    elapsed_s = round(time.monotonic() - _BATCH_PROGRESS["started_at"], 1) if _BATCH_PROGRESS["running"] else 0.0
    return jsonify({
        "running": _BATCH_PROGRESS["running"],
        "stage": _BATCH_PROGRESS["stage"],
        "done": _BATCH_PROGRESS["done"],
        "total": _BATCH_PROGRESS["total"],
        "current_sample": _BATCH_PROGRESS["current_sample"],
        "matched_count": _BATCH_PROGRESS["matched_count"],
        "screening_candidates": _BATCH_PROGRESS["screening_candidates"],
        "elapsed_s": elapsed_s,
    })


@detection_bp.post("/priority/batch-scatter")
def priority_batch_scatter():
    from PIL import Image, UnidentifiedImageError
    from .detection_compute import json_value
    from .detection_patterns import DEFAULT_COMPLETION_OPERATIONS, PIXEL_COMPLETION_OPERATIONS
    from .detection_scatterplot import build_prototype_anchored_scatterplot
    from .detection_scheduler import compile_priority_plan, execute_priority_batch
    from .detection_screening import is_scatter_outlier_point, summarize_batch_screening

    uploads = request.files.getlist("files")
    try:
        pattern_order = _parse_optional_json_form("pattern_order")
        completion_operations = _parse_optional_json_form("completion_operations")
        custom_patterns = _parse_optional_json_form("custom_patterns")
        ocr_inputs = _parse_optional_json_form("ocr_inputs") or {}
        if not isinstance(ocr_inputs, dict):
            raise ValueError("ocr_inputs must be a JSON object mapping filename to OCR text")
        pixel_only = request.form.get("pixel_only", "true").lower() != "false"
        if completion_operations is None:
            completion_operations = PIXEL_COMPLETION_OPERATIONS if pixel_only else DEFAULT_COMPLETION_OPERATIONS
        if pattern_order is None and pixel_only:
            from .detection_patterns import get_default_patterns
            pattern_order = [
                p["id"] for p in get_default_patterns()
                if p["family"] == "pixel" or p["id"] == "text.reachable_metadata"
            ]

        compile_priority_plan(
            pattern_order,
            custom_patterns=custom_patterns,
            completion_operations=completion_operations,
        )

        fmt = request.form.get("format", "grounding")
        use_shared_cache = request.form.get("use_shared_cache", "true").lower() != "false"
        run_screening = request.form.get("run_screening", "true").lower() != "false"
        screening_question = (request.form.get("screening_question") or "").strip() or None
        batch_size = max(1, min(1000, int(request.form.get("batch_size", "100"))))
        offset = max(0, int(request.form.get("offset", "0")))

        if uploads:
            samples = [
                {
                    "name": item.filename or f"sample_{idx}",
                    "content": item.read(),
                    "ocr_input": ocr_inputs.get(item.filename),
                    "format": fmt,
                }
                for idx, item in enumerate(uploads[:1000])
            ]
            total_available = len(uploads)
            source_mode = "upload"
        else:
            dataset_ids = _parse_optional_json_form("dataset_ids")
            if not dataset_ids or not isinstance(dataset_ids, list):
                raise ValueError("Provide uploaded 'files' or a non-empty 'dataset_ids' list")
            samples, total_available = _collect_dataset_images(dataset_ids, batch_size, offset)
            if not samples:
                raise ValueError("No images found in the requested batch slice")
            source_mode = "datasets"
    except ValueError as error:
        return jsonify(error={"code": "invalid_request", "message": str(error)}), 400

    try:
        import time
        _BATCH_PROGRESS.update(
            running=True, stage="tree", done=0, total=len(samples),
            current_sample=samples[0]["name"] if samples else "",
            matched_count=0, screening_candidates=0, started_at=time.monotonic(),
        )

        def _on_progress(done_cnt, total_cnt, cur_name, matched_cnt):
            _BATCH_PROGRESS.update(
                done=done_cnt, total=total_cnt,
                current_sample=cur_name, matched_count=matched_cnt,
            )

        batch_result = execute_priority_batch(
            samples,
            pattern_order,
            ocr_provider=current_app.config.get("DETECTION_OCR_PROVIDER"),
            custom_patterns=custom_patterns,
            completion_operations=completion_operations,
            use_shared_cache=use_shared_cache,
            progress_callback=_on_progress,
        )
        scatter = build_prototype_anchored_scatterplot(
            batch_result,
            custom_patterns=custom_patterns,
            include_text_features=not pixel_only,
        )
        batch_token = None
        if run_screening:
            screening = summarize_batch_screening(
                samples,
                batch_result["runs"],
                current_app.config.get("DETECTION_SCREENING_PROVIDER"),
                scatter=scatter,
                question=screening_question,
                on_start=lambda: _BATCH_PROGRESS.update(
                    stage="screening",
                    screening_candidates=(
                        scatter["summary"]["matched_count"]
                        + sum(1 for pt in scatter.get("points", []) if is_scatter_outlier_point(pt))
                    ),
                ),
            )
        else:
            import uuid
            screening = None
            batch_token = uuid.uuid4().hex[:12]
            while len(_PENDING_SCREENING_CONTEXTS) >= 2:
                oldest_key = next(iter(_PENDING_SCREENING_CONTEXTS))
                _PENDING_SCREENING_CONTEXTS.pop(oldest_key, None)
            _PENDING_SCREENING_CONTEXTS[batch_token] = {
                "samples": samples,
                "runs": batch_result["runs"],
                "scatter": scatter,
                "question": screening_question,
            }
    except (ValueError, UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
        return jsonify(error={"code": "computation_input_error", "message": str(error)}), 422
    finally:
        _BATCH_PROGRESS["running"] = False

    # Build compact per-run trace summaries for tree highlighting without shipping raw nested payloads.
    compact_runs = []
    for run in batch_result["runs"]:
        compact_runs.append({
            "run_id": run["run_id"],
            "sample_id": run["sample_id"],
            "sample_name": run.get("sample_name") or run["sample_id"][:10],
            "status": run["status"],
            "matched_pattern": run["matched_pattern"],
            "matched_pattern_label": run["matched_pattern_label"],
            "next_stage": run["next_stage"],
            "suspicious_regions": run.get("suspicious_regions") or [],
            "summary": run["summary"],
            "pattern_traces": [
                {
                    "pattern_id": pt["pattern_id"],
                    "status": pt["status"],
                    "controlled_elapsed_ms": pt.get("controlled_elapsed_ms", 0.0),
                    "elapsed_ms": pt.get("elapsed_ms", 0.0),
                }
                for pt in run.get("pattern_traces", [])
            ],
            "operation_traces": [
                {
                    "operation_id": ot["operation_id"],
                    "status": ot["status"],
                    "reused": ot.get("reused", False),
                    "controlled_ms": ot.get("controlled_ms", 0.0),
                    "elapsed_ms": ot.get("elapsed_ms", 0.0),
                }
                for ot in run.get("operation_traces", [])
            ],
        })

    return jsonify(json_value({
        "schema_version": 1,
        "batch_token": batch_token,
        "batch_meta": {
            "source_mode": source_mode,
            "offset": offset,
            "batch_size": len(samples),
            "total_available": total_available,
            "has_more": (offset + len(samples)) < total_available if source_mode == "datasets" else False,
            "pixel_only": pixel_only,
        },
        "batch": {
            "pattern_order": batch_result["pattern_order"],
            "sample_count": batch_result["sample_count"],
            "aggregate": batch_result["aggregate"],
            "runs": compact_runs,
        },
        "scatterplot": scatter,
        "screening": screening,
    })), 200


@detection_bp.post("/priority/batch-screen")
def priority_batch_screen():
    import time
    from .detection_compute import json_value
    from .detection_screening import is_scatter_outlier_point, summarize_batch_screening

    payload = request.get_json(silent=True) or {}
    batch_token = str(payload.get("batch_token") or "").strip()
    if not batch_token or batch_token not in _PENDING_SCREENING_CONTEXTS:
        return jsonify(error={
            "code": "invalid_request",
            "message": "Batch screening context not found or expired; please re-run Step 1.",
        }), 404

    ctx = _PENDING_SCREENING_CONTEXTS.pop(batch_token)
    question = (payload.get("screening_question") or ctx.get("question") or "").strip() or None
    scatter = ctx["scatter"]
    candidates_est = (
        scatter["summary"]["matched_count"]
        + sum(1 for pt in scatter.get("points", []) if is_scatter_outlier_point(pt))
    )
    try:
        _BATCH_PROGRESS.update(
            running=True,
            stage="screening",
            done=len(ctx["samples"]),
            total=len(ctx["samples"]),
            current_sample="",
            matched_count=scatter["summary"]["matched_count"],
            screening_candidates=candidates_est,
            started_at=time.monotonic(),
        )
        screening = summarize_batch_screening(
            ctx["samples"],
            ctx["runs"],
            current_app.config.get("DETECTION_SCREENING_PROVIDER"),
            scatter=scatter,
            question=question,
        )
    except Exception as error:
        return jsonify(error={"code": "screening_error", "message": str(error)}), 500
    finally:
        _BATCH_PROGRESS["running"] = False

    return jsonify(json_value({
        "schema_version": 1,
        "screening": screening,
    })), 200


_STREAM_JOBS = {}


def _compact_run(run):
    return {
        "run_id": run["run_id"],
        "sample_id": run["sample_id"],
        "sample_name": run.get("sample_name") or run["sample_id"][:10],
        "status": run["status"],
        "matched_pattern": run["matched_pattern"],
        "matched_pattern_label": run["matched_pattern_label"],
        "next_stage": run["next_stage"],
        "suspicious_regions": run.get("suspicious_regions") or [],
        "summary": run["summary"],
        "pattern_traces": [
            {
                "pattern_id": pt["pattern_id"],
                "status": pt["status"],
                "controlled_elapsed_ms": pt.get("controlled_elapsed_ms", 0.0),
                "elapsed_ms": pt.get("elapsed_ms", 0.0),
            }
            for pt in run.get("pattern_traces", [])
        ],
        "operation_traces": [
            {
                "operation_id": ot["operation_id"],
                "status": ot["status"],
                "reused": ot.get("reused", False),
                "controlled_ms": ot.get("controlled_ms", 0.0),
                "elapsed_ms": ot.get("elapsed_ms", 0.0),
            }
            for ot in run.get("operation_traces", [])
        ],
    }


@detection_bp.post("/priority/batch-start")
def priority_batch_start():
    import queue as queue_mod
    import threading
    import time
    import uuid
    from copy import deepcopy
    from .detection_compute import json_value
    from .detection_patterns import DEFAULT_COMPLETION_OPERATIONS, PIXEL_COMPLETION_OPERATIONS
    from .detection_scatterplot import build_prototype_anchored_scatterplot
    from .detection_scheduler import (
        compile_priority_plan,
        execute_priority_tree,
        summarize_priority_runs,
    )
    from .detection_screening import (
        DEFAULT_SCREENING_QUESTION,
        _normalize_decision_entry,
        _provider_accepts_question,
        is_scatter_outlier_point,
    )

    uploads = request.files.getlist("files")
    try:
        pattern_order = _parse_optional_json_form("pattern_order")
        completion_operations = _parse_optional_json_form("completion_operations")
        custom_patterns = _parse_optional_json_form("custom_patterns")
        ocr_inputs = _parse_optional_json_form("ocr_inputs") or {}
        if not isinstance(ocr_inputs, dict):
            raise ValueError("ocr_inputs must be a JSON object mapping filename to OCR text")
        pixel_only = request.form.get("pixel_only", "true").lower() != "false"
        if completion_operations is None:
            completion_operations = PIXEL_COMPLETION_OPERATIONS if pixel_only else DEFAULT_COMPLETION_OPERATIONS
        if pattern_order is None and pixel_only:
            from .detection_patterns import get_default_patterns
            pattern_order = [
                p["id"] for p in get_default_patterns()
                if p["family"] == "pixel" or p["id"] == "text.reachable_metadata"
            ]

        compile_priority_plan(
            pattern_order,
            custom_patterns=custom_patterns,
            completion_operations=completion_operations,
        )

        fmt = request.form.get("format", "grounding")
        use_shared_cache = request.form.get("use_shared_cache", "true").lower() != "false"
        skip_post_scatter = request.form.get("skip_post_scatter", "false").lower() == "true"
        skip_screening = request.form.get("skip_screening", "false").lower() == "true"
        screening_question = (request.form.get("screening_question") or "").strip() or DEFAULT_SCREENING_QUESTION
        batch_size = max(1, min(1000, int(request.form.get("batch_size", "100"))))
        offset = max(0, int(request.form.get("offset", "0")))

        if uploads:
            samples = [
                {
                    "name": item.filename or f"sample_{idx}",
                    "content": item.read(),
                    "ocr_input": ocr_inputs.get(item.filename),
                    "format": fmt,
                }
                for idx, item in enumerate(uploads[:1000])
            ]
            total_available = len(uploads)
            source_mode = "upload"
        else:
            dataset_ids = _parse_optional_json_form("dataset_ids")
            if not dataset_ids or not isinstance(dataset_ids, list):
                raise ValueError("Provide uploaded 'files' or a non-empty 'dataset_ids' list")
            samples, total_available = _collect_dataset_images(dataset_ids, batch_size, offset)
            if not samples:
                raise ValueError("No images found in the requested batch slice")
            source_mode = "datasets"
    except ValueError as error:
        return jsonify(error={"code": "invalid_request", "message": str(error)}), 400

    ocr_provider = current_app.config.get("DETECTION_OCR_PROVIDER")
    screening_provider = current_app.config.get("DETECTION_SCREENING_PROVIDER")

    job_id = uuid.uuid4().hex[:12]
    while len(_STREAM_JOBS) >= 2:
        oldest_key = next(iter(_STREAM_JOBS))
        _STREAM_JOBS.pop(oldest_key, None)

    step2_queue = queue_mod.Queue()
    job_lock = threading.Lock()
    job = {
        "job_id": job_id,
        "lock": job_lock,
        "status": "running",
        "error": None,
        "batch_meta": {
            "source_mode": source_mode,
            "offset": offset,
            "batch_size": len(samples),
            "total_available": total_available,
            "has_more": (offset + len(samples)) < total_available if source_mode == "datasets" else False,
            "pixel_only": pixel_only,
        },
        "step1": {
            "status": "running",
            "done": 0,
            "total": len(samples),
            "matched_count": 0,
            "elapsed_s": 0.0,
            "current_sample": samples[0]["name"] if samples else "",
            "started_at": time.monotonic(),
            "version": 0,
            "batch": None,
            "scatterplot": None,
        },
        "step2": {
            "status": "waiting",
            "available": screening_provider is not None,
            "question": screening_question,
            "input_count": 0,
            "done": 0,
            "tree_match_count": 0,
            "scatter_outlier_count": 0,
            "filtered_count": 0,
            "retained_count": 0,
            "failed_count": 0,
            "pending_count": 0,
            "outside_route_count": 0,
            "elapsed_ms": None,
            "elapsed_s": 0.0,
            "started_at": None,
            "current_sample": "",
            "version": 0,
            "items": [],
        },
    }
    _STREAM_JOBS[job_id] = job

    def _pipeline_worker():
        import inspect
        shared_cache = {} if use_shared_cache else None
        runs = []
        compact_runs = []
        matched_count = 0
        enqueued_ids = set()
        candidates = []
        t0 = job["step1"]["started_at"]
        try:
            # Ensure local Qwen LLM VRAM is completely freed before Step 1 starts
            # so Step 1 OCR has exclusive access to the entire GPU.
            try:
                import urllib.request
                urllib.request.urlopen(
                    urllib.request.Request("http://127.0.0.1:11434/admin/unload", method="POST"),
                    timeout=15,
                ).read()
            except Exception:
                pass

            # Proactively preload DeepSeek-OCR upfront when running full (pixel+text) tree
            # so it never stalls mid-batch on the first low-confidence image.
            if not pixel_only and ocr_provider is not None:
                try:
                    from . import ocr_service
                    ocr_service.load_model()
                except Exception as exc:
                    import logging
                    logging.getLogger(__name__).warning("Preloading DeepSeek-OCR failed: %s", exc)

            # Phase 1: Step 1 runs ALL images in the batch to completion at full GPU speed
            # before handing candidates to Step 2 (zero VRAM contention with Step 2/Step 3).
            for idx, sample in enumerate(samples):
                with job_lock:
                    job["step1"]["current_sample"] = sample.get("name", f"sample_{idx}")
                    job["step1"]["elapsed_s"] = round(time.monotonic() - t0, 1)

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
                compact_runs.append(_compact_run(report))

                is_match = report.get("next_stage") == "hidden_state_screening"
                if report.get("matched_pattern") is not None:
                    matched_count += 1

                if is_match:
                    sid = report.get("sample_id") or f"sample_{idx}"
                    enqueued_ids.add(sid)
                    candidates.append((idx, sample, report, None, "tree_match"))

                done_now = idx + 1
                should_build_scatter = (
                    not skip_post_scatter
                    and (
                        done_now == 1
                        or done_now == len(samples)
                        or is_match
                        or done_now % 2 == 0
                    )
                )
                live_summary = summarize_priority_runs(runs, pattern_order)
                live_scatter = None
                if should_build_scatter:
                    live_scatter = build_prototype_anchored_scatterplot(
                        live_summary,
                        custom_patterns=custom_patterns,
                        include_text_features=not pixel_only,
                        projection_mode="auto" if done_now == len(samples) else "pca",
                    )

                with job_lock:
                    job["step1"]["done"] = done_now
                    job["step1"]["matched_count"] = matched_count
                    job["step1"]["elapsed_s"] = round(time.monotonic() - t0, 1)
                    job["step1"]["batch"] = {
                        "pattern_order": live_summary["pattern_order"],
                        "sample_count": live_summary["sample_count"],
                        "aggregate": live_summary["aggregate"],
                        "runs": list(compact_runs),
                    }
                    if live_scatter is not None:
                        job["step1"]["scatterplot"] = live_scatter
                    job["step1"]["version"] += 1

            # Step 1 finished: check final scatterplot for any unmatched outliers (only in legacy post-scatter mode)
            final_scatter = job["step1"]["scatterplot"]
            if not skip_post_scatter and final_scatter is None:
                final_summary = summarize_priority_runs(runs, pattern_order)
                final_scatter = build_prototype_anchored_scatterplot(
                    final_summary,
                    custom_patterns=custom_patterns,
                    include_text_features=not pixel_only,
                )
                with job_lock:
                    job["step1"]["batch"] = {
                        "pattern_order": final_summary["pattern_order"],
                        "sample_count": final_summary["sample_count"],
                        "aggregate": final_summary["aggregate"],
                        "runs": list(compact_runs),
                    }
                    job["step1"]["scatterplot"] = final_scatter

            if not skip_post_scatter:
                points_by_id = {
                    pt["sample_id"]: pt
                    for pt in (final_scatter or {}).get("points", [])
                    if pt.get("sample_id")
                }
                for idx, (sample, report) in enumerate(zip(samples, runs)):
                    sid = report.get("sample_id") or f"sample_{idx}"
                    if sid in enqueued_ids:
                        continue
                    pt = points_by_id.get(sid)
                    if is_scatter_outlier_point(pt):
                        enqueued_ids.add(sid)
                        candidates.append((idx, sample, report, pt, "scatter_outlier"))

            tree_match_total = sum(1 for c in candidates if c[4] == "tree_match")
            scatter_outlier_total = sum(1 for c in candidates if c[4] == "scatter_outlier")
            with job_lock:
                job["step1"]["status"] = "complete"
                job["step1"]["elapsed_s"] = round(time.monotonic() - t0, 1)
                job["step1"]["version"] += 1
                job["step2"]["input_count"] = len(candidates)
                job["step2"]["tree_match_count"] = tree_match_total
                job["step2"]["scatter_outlier_count"] = scatter_outlier_total
                job["step2"]["pending_count"] = len(candidates)
                job["step2"]["version"] += 1

            # If caller requested Step 1 only (decoupled workflow), stop here without running Step 2.
            if skip_screening:
                with job_lock:
                    job["step2"]["status"] = "skipped"
                    job["step2"]["outside_route_count"] = max(0, len(samples) - job["step2"]["input_count"])
                    if job["status"] != "error":
                        job["status"] = "complete"
                    job["step2"]["version"] += 1
                return

            # Phase 2: Step 2 runs ONE single streaming RCS pass (unloads OCR once, loads RCS once,
            # and streams live per-image progress via on_item!).
            if candidates:
                screen_t0 = time.monotonic()
                with job_lock:
                    job["step2"]["status"] = "running"
                    job["step2"]["started_at"] = screen_t0
                    job["step2"]["elapsed_s"] = 0.0
                    job["step2"]["version"] += 1

                recorded_indices = set()

                def _record_step2_result(pos, raw_entry):
                    if pos in recorded_indices or pos < 0 or pos >= len(candidates):
                        return
                    recorded_indices.add(pos)
                    c_idx, c_sample, c_run, c_point, c_source = candidates[pos]
                    c_name = c_run.get("sample_name") or c_sample.get("name") or f"sample_{c_idx}"
                    if screening_provider is None:
                        decision, score, threshold_safe, used_question = "pending", None, None, screening_question
                    else:
                        decision, score, threshold_safe, used_question = _normalize_decision_entry(
                            raw_entry, screening_question
                        )
                    item = {
                        "sample_id": c_run.get("sample_id") or f"sample_{c_idx}",
                        "sample_name": c_name,
                        "sample_index": c_idx,
                        "source": c_source,
                        "matched_pattern": c_run.get("matched_pattern"),
                        "matched_pattern_label": c_run.get("matched_pattern_label"),
                        "anomaly_score": c_point.get("anomaly_score") if c_point else None,
                        "suspicious_regions": c_run.get("suspicious_regions") or [],
                        "question": used_question,
                        "decision": decision,
                        "score": score,
                        "threshold_safe": threshold_safe,
                    }
                    with job_lock:
                        job["step2"]["items"].append(item)
                        job["step2"]["done"] += 1
                        job["step2"]["current_sample"] = c_name
                        job["step2"]["pending_count"] = max(0, job["step2"]["pending_count"] - 1)
                        if decision == "safe":
                            job["step2"]["filtered_count"] += 1
                        elif decision == "suspicious":
                            job["step2"]["retained_count"] += 1
                        elif decision == "failed":
                            job["step2"]["failed_count"] += 1
                        elapsed_sec = time.monotonic() - screen_t0
                        job["step2"]["elapsed_ms"] = round(elapsed_sec * 1000, 2)
                        job["step2"]["elapsed_s"] = round(elapsed_sec, 1)
                        job["step2"]["version"] += 1

                if screening_provider is None:
                    for pos in range(len(candidates)):
                        _record_step2_result(pos, None)
                else:
                    contents = [c_sample["content"] for _, c_sample, _, _, _ in candidates]
                    accepts_q = _provider_accepts_question(screening_provider)
                    try:
                        sig = inspect.signature(screening_provider)
                        accepts_on_item = "on_item" in sig.parameters or any(
                            p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                        )
                    except (TypeError, ValueError):
                        accepts_on_item = False
                    try:
                        kwargs = {}
                        if accepts_q:
                            kwargs["question"] = screening_question
                        if accepts_on_item:
                            kwargs["on_item"] = _record_step2_result
                        raw_results = screening_provider(contents, **kwargs)
                        if not isinstance(raw_results, list) or len(raw_results) != len(candidates):
                            raw_results = [None] * len(candidates)
                    except Exception:
                        raw_results = [None] * len(candidates)
                    for pos, raw_entry in enumerate(raw_results):
                        _record_step2_result(pos, raw_entry)

                with job_lock:
                    elapsed_sec = time.monotonic() - screen_t0
                    job["step2"]["elapsed_ms"] = round(elapsed_sec * 1000, 2)
                    job["step2"]["elapsed_s"] = round(elapsed_sec, 1)

            with job_lock:
                job["step2"]["outside_route_count"] = max(0, len(samples) - job["step2"]["input_count"])
                job["step2"]["status"] = "complete"
                job["step2"]["current_sample"] = ""
                if job["status"] != "error":
                    job["status"] = "complete"
                job["step2"]["version"] += 1
        except Exception as exc:
            with job_lock:
                if job["step1"]["status"] == "running":
                    job["step1"]["status"] = "error"
                job["step2"]["status"] = "error"
                job["status"] = "error"
                job["error"] = str(exc)

    threading.Thread(target=_pipeline_worker, daemon=True).start()

    return jsonify(json_value({
        "schema_version": 1,
        "job_id": job_id,
        "total": len(samples),
    })), 202


@detection_bp.post("/priority/screen-start")
def priority_screen_start():
    """Standalone on-demand Step 2 RCS screening over accumulated suspected samples."""
    import inspect
    import threading
    import time
    import uuid
    from .detection_compute import json_value
    from .detection_screening import DEFAULT_SCREENING_QUESTION, _normalize_decision_entry, _provider_accepts_question

    try:
        uploads = [item for item in request.files.getlist("files") if item and item.filename]
        if not uploads:
            raise ValueError("No candidate image files provided for screening")
        meta_list = _parse_optional_json_form("candidates_meta")
        if not isinstance(meta_list, list):
            meta_list = []
        screening_question = (request.form.get("screening_question") or "").strip() or DEFAULT_SCREENING_QUESTION
        candidates = []
        for idx, item in enumerate(uploads[:1000]):
            meta = meta_list[idx] if idx < len(meta_list) and isinstance(meta_list[idx], dict) else {}
            candidates.append({
                "idx": idx,
                "name": item.filename or f"sample_{idx}",
                "content": item.read(),
                "sample_id": meta.get("sample_id") or f"sample_{idx}",
                "overview_index": meta.get("overview_index"),
                "matched_pattern": meta.get("matched_pattern"),
                "matched_pattern_label": meta.get("matched_pattern_label"),
                "suspicious_regions": meta.get("suspicious_regions") or [],
            })
    except ValueError as error:
        return jsonify(error={"code": "invalid_request", "message": str(error)}), 400

    screening_provider = current_app.config.get("DETECTION_SCREENING_PROVIDER")
    job_id = uuid.uuid4().hex[:12]
    while len(_STREAM_JOBS) >= 2:
        oldest_key = next(iter(_STREAM_JOBS))
        _STREAM_JOBS.pop(oldest_key, None)

    job_lock = threading.Lock()
    screen_t0 = time.monotonic()
    job = {
        "job_id": job_id,
        "lock": job_lock,
        "status": "running",
        "error": None,
        "batch_meta": {"source_mode": "screen_only", "batch_size": len(candidates)},
        "step1": {
            "status": "complete",
            "done": len(candidates),
            "total": len(candidates),
            "matched_count": len(candidates),
            "elapsed_s": 0.0,
            "current_sample": "",
            "started_at": screen_t0,
            "version": 0,
            "batch": None,
            "scatterplot": None,
        },
        "step2": {
            "status": "running",
            "available": screening_provider is not None,
            "question": screening_question,
            "input_count": len(candidates),
            "done": 0,
            "tree_match_count": len(candidates),
            "scatter_outlier_count": 0,
            "filtered_count": 0,
            "retained_count": 0,
            "failed_count": 0,
            "pending_count": len(candidates),
            "outside_route_count": 0,
            "elapsed_ms": 0.0,
            "elapsed_s": 0.0,
            "started_at": screen_t0,
            "current_sample": candidates[0]["name"] if candidates else "",
            "version": 0,
            "items": [],
        },
    }
    _STREAM_JOBS[job_id] = job

    def _screen_worker():
        recorded = set()

        def _record(pos, raw_entry):
            if pos in recorded or pos < 0 or pos >= len(candidates):
                return
            recorded.add(pos)
            c = candidates[pos]
            if screening_provider is None:
                decision, score, threshold_safe, used_question = "pending", None, None, screening_question
            else:
                decision, score, threshold_safe, used_question = _normalize_decision_entry(raw_entry, screening_question)
            entry = {
                "sample_id": c["sample_id"],
                "sample_name": c["name"],
                "sample_index": pos,
                "overview_index": c["overview_index"],
                "source": "tree_match",
                "matched_pattern": c["matched_pattern"],
                "matched_pattern_label": c["matched_pattern_label"],
                "suspicious_regions": c["suspicious_regions"],
                "question": used_question,
                "decision": decision,
                "score": score,
                "threshold_safe": threshold_safe,
            }
            with job_lock:
                job["step2"]["items"].append(entry)
                job["step2"]["done"] += 1
                job["step2"]["current_sample"] = c["name"]
                job["step2"]["pending_count"] = max(0, job["step2"]["pending_count"] - 1)
                if decision == "safe":
                    job["step2"]["filtered_count"] += 1
                elif decision == "suspicious":
                    job["step2"]["retained_count"] += 1
                elif decision == "failed":
                    job["step2"]["failed_count"] += 1
                elapsed_sec = time.monotonic() - screen_t0
                job["step2"]["elapsed_ms"] = round(elapsed_sec * 1000, 2)
                job["step2"]["elapsed_s"] = round(elapsed_sec, 1)
                job["step2"]["version"] += 1

        try:
            if screening_provider is None:
                for pos in range(len(candidates)):
                    _record(pos, None)
            else:
                contents = [c["content"] for c in candidates]
                accepts_q = _provider_accepts_question(screening_provider)
                try:
                    sig = inspect.signature(screening_provider)
                    accepts_on_item = "on_item" in sig.parameters or any(
                        p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                    )
                except (TypeError, ValueError):
                    accepts_on_item = False
                kwargs = {}
                if accepts_q:
                    kwargs["question"] = screening_question
                if accepts_on_item:
                    kwargs["on_item"] = _record
                raw_results = screening_provider(contents, **kwargs)
                if not isinstance(raw_results, list) or len(raw_results) != len(candidates):
                    raw_results = [None] * len(candidates)
                for pos, raw_entry in enumerate(raw_results):
                    _record(pos, raw_entry)
            with job_lock:
                elapsed_sec = time.monotonic() - screen_t0
                job["step2"]["elapsed_ms"] = round(elapsed_sec * 1000, 2)
                job["step2"]["elapsed_s"] = round(elapsed_sec, 1)
                job["step2"]["status"] = "complete"
                job["step2"]["current_sample"] = ""
                job["status"] = "complete"
                job["step2"]["version"] += 1
        except Exception as exc:
            with job_lock:
                job["step2"]["status"] = "error"
                job["status"] = "error"
                job["error"] = str(exc)

    threading.Thread(target=_screen_worker, daemon=True).start()
    return jsonify(json_value({"schema_version": 1, "job_id": job_id, "total": len(candidates)})), 202


@detection_bp.get("/priority/batch-status/<job_id>")
def priority_batch_status(job_id):
    import time
    from .detection_compute import json_value

    job = _STREAM_JOBS.get(job_id)
    if job is None:
        return jsonify(error={"code": "not_found", "message": "Batch job not found"}), 404

    with job["lock"]:
        s1 = job["step1"]
        s2 = job["step2"]
        s1_elapsed = round(time.monotonic() - s1["started_at"], 1) if s1["status"] == "running" else s1["elapsed_s"]
        s2_elapsed = (
            round(time.monotonic() - s2["started_at"], 1)
            if s2["status"] == "running" and s2["started_at"] is not None
            else s2["elapsed_s"]
        )
        payload = {
            "schema_version": 1,
            "job_id": job["job_id"],
            "status": job["status"],
            "error": job["error"],
            "batch_meta": job["batch_meta"],
            "step1": {
                "status": s1["status"],
                "done": s1["done"],
                "total": s1["total"],
                "matched_count": s1["matched_count"],
                "elapsed_s": s1_elapsed,
                "current_sample": s1["current_sample"],
                "version": s1["version"],
                "batch": s1["batch"],
                "scatterplot": s1["scatterplot"],
            },
            "step2": {
                "status": s2["status"],
                "available": s2["available"],
                "question": s2["question"],
                "input_count": s2["input_count"],
                "done": s2["done"],
                "tree_match_count": s2["tree_match_count"],
                "scatter_outlier_count": s2["scatter_outlier_count"],
                "filtered_count": s2["filtered_count"],
                "retained_count": s2["retained_count"],
                "failed_count": s2["failed_count"],
                "pending_count": s2["pending_count"],
                "outside_route_count": s2["outside_route_count"],
                "elapsed_ms": s2["elapsed_ms"],
                "elapsed_s": s2_elapsed,
                "current_sample": s2["current_sample"],
                "version": s2["version"],
                "items": list(s2["items"]),
            },
        }
    return jsonify(json_value(payload)), 200


# ---------------- Step 3 -> Detection Tree Feedback Loop APIs ----------------

@detection_bp.get("/feedback/summary")
def feedback_summary():
    from .detection_feedback import get_feedback_summary
    return jsonify(get_feedback_summary(path=current_app.config.get("DETECTION_FEEDBACK_STORE"))), 200


@detection_bp.post("/feedback/cases")
def feedback_record_case():
    from .detection_feedback import record_case_feedback
    store_path = current_app.config.get("DETECTION_FEEDBACK_STORE")
    try:
        if request.content_type and "multipart/form-data" in request.content_type:
            upload = request.files.get("image")
            image_bytes = upload.read() if upload else None
            features = _parse_optional_json_form("features")
            eff_ivs = _parse_optional_json_form("effective_interventions")
            payload = {
                "sample_id": request.form.get("sample_id", "").strip(),
                "verdict": request.form.get("verdict", "").strip(),
                "attack_type": request.form.get("attack_type") or None,
                "matched_pattern": request.form.get("matched_pattern") or None,
                "sample_name": request.form.get("sample_name", ""),
                "source": request.form.get("source", ""),
                "case_id": request.form.get("case_id") or None,
                "features": features,
                "image_bytes": image_bytes,
                "effective_interventions": eff_ivs,
            }
        else:
            raw = request.get_json(silent=True) or {}
            if not isinstance(raw, dict):
                raise ValueError("Expected JSON object")
            payload = {
                "sample_id": str(raw.get("sample_id") or "").strip(),
                "verdict": str(raw.get("verdict") or "").strip(),
                "attack_type": raw.get("attack_type") or None,
                "matched_pattern": raw.get("matched_pattern") or None,
                "sample_name": str(raw.get("sample_name") or ""),
                "source": str(raw.get("source") or ""),
                "case_id": raw.get("case_id") or None,
                "features": raw.get("features") if isinstance(raw.get("features"), dict) else None,
                "image_bytes": None,
                "effective_interventions": raw.get("effective_interventions") if isinstance(raw.get("effective_interventions"), list) else None,
            }
            if payload["case_id"] and not payload["features"]:
                from config import DATA_DIR
                from pathlib import Path
                orig = Path(current_app.config.get("INTERVENTION_DATA_DIR", DATA_DIR / "interventions")) / payload["case_id"] / "original.png"
                if orig.is_file():
                    payload["image_bytes"] = orig.read_bytes()
        result = record_case_feedback(**payload, path=store_path)
        return jsonify(result), 200
    except ValueError as error:
        return jsonify(error={"code": "invalid_feedback", "message": str(error)}), 400


@detection_bp.get("/feedback/patterns/<pattern_id>/optimize")
def feedback_optimize_pattern(pattern_id):
    from .detection_feedback import propose_pattern_optimizations
    try:
        result = propose_pattern_optimizations(
            pattern_id,
            path=current_app.config.get("DETECTION_FEEDBACK_STORE"),
        )
        return jsonify(result), 200
    except ValueError as error:
        return jsonify(error={"code": "pattern_optimize_failed", "message": str(error)}), 400


@detection_bp.post("/feedback/patterns/new")
def feedback_add_new_pattern():
    from .detection_feedback import apply_new_pattern
    payload = request.get_json(silent=True)
    try:
        if not isinstance(payload, dict):
            raise ValueError("Expected JSON object")
        result = apply_new_pattern(
            label=str(payload.get("label") or ""),
            rule=payload.get("rule"),
            family=str(payload.get("family") or "custom"),
            sample_ids=payload.get("sample_ids") if isinstance(payload.get("sample_ids"), list) else [],
            path=current_app.config.get("DETECTION_FEEDBACK_STORE"),
        )
        return jsonify(result), 201
    except ValueError as error:
        return jsonify(error={"code": "invalid_new_pattern", "message": str(error)}), 400


@detection_bp.post("/feedback/patterns/<pattern_id>/apply")
def feedback_apply_pattern_opt(pattern_id):
    from .detection_feedback import apply_pattern_optimization
    payload = request.get_json(silent=True)
    try:
        if not isinstance(payload, dict):
            raise ValueError("Expected JSON object")
        result = apply_pattern_optimization(
            pattern_id=pattern_id,
            action=str(payload.get("action") or ""),
            rule=payload.get("rule"),
            note=str(payload.get("note") or ""),
            path=current_app.config.get("DETECTION_FEEDBACK_STORE"),
        )
        return jsonify(result), 200
    except ValueError as error:
        return jsonify(error={"code": "pattern_apply_failed", "message": str(error)}), 400


@detection_bp.post("/overview/build")
def build_overview_endpoint():
    from .dataset_overview import build_dataset_overview
    uploads = request.files.getlist("files")
    if not uploads:
        return jsonify(error={"code": "missing_files", "message": "请上传至少一张图片以生成数据集概览"}), 400
    samples = []
    for idx, upload in enumerate(uploads):
        content = upload.read()
        if not content:
            continue
        samples.append({
            "index": idx,
            "name": upload.filename or f"image_{idx}.jpg",
            "content": content,
        })
    if not samples:
        return jsonify(error={"code": "empty_files", "message": "上传的图片内容为空"}), 400
    try:
        # Ensure local LLM/OCR VRAM is not competing during the 147 MB MobileNet pass
        result = build_dataset_overview(samples)
        return jsonify(result), 200
    except Exception as exc:
        return jsonify(error={"code": "overview_failed", "message": str(exc)}), 500


@detection_bp.post("/overview/propagate")
def propagate_overview_endpoint():
    from .dataset_overview import propagate_overview_risk
    payload = request.get_json(silent=True) or {}
    if not isinstance(payload, dict):
        return jsonify(error={"code": "invalid_request", "message": "Expected a JSON object"}), 400
    overview_id = str(payload.get("overview_id") or "").strip()
    inspected = payload.get("inspected") if isinstance(payload.get("inspected"), list) else []
    if not overview_id:
        return jsonify(error={"code": "missing_overview_id", "message": "缺少 overview_id"}), 400
    try:
        result = propagate_overview_risk(overview_id, inspected)
        return jsonify(result), 200
    except KeyError as exc:
        return jsonify(error={"code": "overview_not_found", "message": str(exc)}), 404
    except Exception as exc:
        return jsonify(error={"code": "propagate_failed", "message": str(exc)}), 500


@detection_bp.post("/feedback/patterns/<pattern_id>/undo")
def feedback_undo_pattern(pattern_id):
    from .detection_feedback import undo_pattern_change
    try:
        result = undo_pattern_change(
            pattern_id,
            path=current_app.config.get("DETECTION_FEEDBACK_STORE"),
        )
        return jsonify(result), 200
    except ValueError as error:
        return jsonify(error={"code": "pattern_undo_failed", "message": str(error)}), 400
