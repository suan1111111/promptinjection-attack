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
        DEFAULT_PATTERN_ORDER,
        PIXEL_COMPLETION_OPERATIONS,
        get_default_patterns,
    )
    return jsonify({
        "schema_version": 1,
        "patterns": get_default_patterns(),
        "default_order": DEFAULT_PATTERN_ORDER,
        "default_completion_operations": DEFAULT_COMPLETION_OPERATIONS,
        "pixel_completion_operations": PIXEL_COMPLETION_OPERATIONS,
        "controlled_costs_ms": CONTROLLED_COSTS_MS,
        "pattern_eval_ms": PATTERN_EVAL_CONTROLLED_MS,
        "timing_meta": CONTROLLED_COST_META,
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
    "started_at": 0.0,
}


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
        "elapsed_s": elapsed_s,
    })


@detection_bp.post("/priority/batch-scatter")
def priority_batch_scatter():
    from PIL import Image, UnidentifiedImageError
    from .detection_compute import json_value
    from .detection_patterns import DEFAULT_COMPLETION_OPERATIONS, PIXEL_COMPLETION_OPERATIONS
    from .detection_scatterplot import build_prototype_anchored_scatterplot
    from .detection_scheduler import compile_priority_plan, execute_priority_batch
    from .detection_screening import summarize_batch_screening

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
            matched_count=0, started_at=time.monotonic(),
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
        screening = summarize_batch_screening(
            samples, batch_result["runs"], current_app.config.get("DETECTION_SCREENING_PROVIDER"),
            on_start=lambda: _BATCH_PROGRESS.update(stage="screening"),
        )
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
