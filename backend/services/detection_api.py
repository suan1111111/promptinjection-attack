"""Discovery and synchronous calculation endpoints for the detection tree."""
import hashlib
import json
import sqlite3
from flask import Blueprint, jsonify, request, current_app
from .detection_catalog import get_catalog, get_operation
from .detection_ocr import DEFAULT_OCR_ENGINE, PADDLE_ENGINE, PADDLE_FORMAT, ocr_providers

detection_bp = Blueprint("detection", __name__, url_prefix="/api/detection")


def _tree_error(error, fallback_code):
    from .detection_tree import TreeDependencyError
    result = {'code': fallback_code, 'message': str(error)}
    if isinstance(error, TreeDependencyError):
        result.update(code='invalid_dependency_order', issues=error.issues,
                      execution_order=error.execution_order)
    return result


def _ocr_provider():
    engine = request.form.get('ocr_engine', DEFAULT_OCR_ENGINE)
    providers = ocr_providers(current_app.config)
    if engine not in providers:
        raise ValueError('不支持所选 OCR 引擎。')
    label, provider = providers[engine]
    if engine != DEFAULT_OCR_ENGINE and provider is None:
        raise ValueError(f'{label} 当前不可用，请切换 OCR 引擎或检查服务配置。')
    return engine, provider


@detection_bp.get('/trees/demo')
def get_demo_tree():
    from .detection_tree import demo_tree
    return jsonify(demo_tree())


@detection_bp.get('/trees/experimental')
def get_experimental_tree():
    from .experimental_detection import experimental_tree
    return jsonify(experimental_tree())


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
    from .experimental_detection import STRATEGY_ID, experimental_tree
    try:
        strategy = request.form.get('strategy')
        if strategy is None:
            tree = json.loads(request.form.get('tree', 'null'))
        elif strategy == STRATEGY_ID and 'tree' not in request.form:
            tree = experimental_tree()
        else:
            raise ValueError('Invalid strategy or conflicting tree input')
        validate_tree(tree)
        rule_inputs = json.loads(request.form['rule_inputs']) if 'rule_inputs' in request.form else None
        if 'rule_inputs' in request.form and not isinstance(rule_inputs, dict):
            raise ValueError('补充规则输入须填写 JSON 对象。')
        upload = request.files.get('file')
        if upload is None:
            raise ValueError('file is required')
        engine, provider = _ocr_provider()
        raw = request.form.get('ocr_input')
        output_format = request.form.get('format', 'grounding')
        if raw is not None and (output_format == PADDLE_FORMAT) != (engine == PADDLE_ENGINE):
            raise ValueError('请用所选引擎重新读取双图 OCR。')
    except ValueError as error:
        return jsonify(error=_tree_error(error, 'invalid_request')), 400
    try:
        report = execute_tree(upload.read(), tree, raw, output_format, provider, rule_inputs=rule_inputs)
    except (ValueError, UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
        return jsonify(error={'code': 'computation_input_error', 'message': str(error)}), 422
    if 'ocr.structured' in report['results'] and (raw is None or 'ocr_engine' in request.form):
        report.update(ocr_engine=engine, ocr_input_source='engine' if raw is None else 'provided')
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


@detection_bp.post('/scaling-readouts')
def scaling_readouts():
    from PIL import Image, UnidentifiedImageError
    from .detection_compute import ComputationSession, MAX_EXPERIMENTAL_IMAGE_PIXELS

    native = request.files.get('file')
    downstream = request.files.get('downstream_file')
    if native is None or downstream is None:
        return jsonify(error={'code': 'invalid_request', 'message': '请同时选择原图和下游视图。'}), 400
    try:
        engine, provider = _ocr_provider()
    except ValueError as error:
        return jsonify(error={'code': 'invalid_request', 'message': str(error)}), 400
    if provider is None:
        return jsonify(error={'code': 'ocr_unavailable', 'message': '后端尚未启用 OCR。'}), 503

    native_content = native.read()
    downstream_content = downstream.read()
    native_id = hashlib.sha256(native_content).hexdigest()
    downstream_id = hashlib.sha256(downstream_content).hexdigest()
    if native_id == downstream_id:
        return jsonify(error={'code': 'same_view', 'message': '下游视图与原图文件相同，请选择缩放后的视图。'}), 400

    def read_view(content, sample_id, *, include_raw):
        session = ComputationSession(content, ocr_provider=provider, max_pixels=MAX_EXPERIMENTAL_IMAGE_PIXELS)
        result, raw, output_format = session.read_ocr()
        view = {'sample_id': sample_id, 'image_size': result['image_size'],
                'source': result['source'], 'text': result['text']}
        if include_raw:
            view.update(raw=raw, format=output_format)
        return view

    views = {}
    for name, label, content, sample_id in (
        ('native', '原图', native_content, native_id),
        ('downstream', '下游视图', downstream_content, downstream_id),
    ):
        try:
            views[name] = read_view(content, sample_id, include_raw=name == 'native')
        except (ValueError, UnidentifiedImageError, Image.DecompressionBombError, OSError) as error:
            return jsonify(error={'code': 'readout_input_error', 'message': f'{label}读取失败：{error}'}), 422
        except Exception:
            current_app.logger.exception('Scaling readout OCR failed: %s', name)
            return jsonify(error={'code': 'readout_failed', 'message': f'{label} OCR 失败，请检查本地 OCR 服务。'}), 502
    return jsonify(schema_version=1, ocr_engine=engine, **views)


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
    return jsonify(**get_catalog(), default_ocr_engine=DEFAULT_OCR_ENGINE, ocr_engines=[
        {'id': engine, 'label': label, 'available': provider is not None}
        for engine, (label, provider) in ocr_providers(current_app.config).items()
    ])


@detection_bp.get("/capabilities/<operation_id>")
def capability(operation_id):
    operation = get_operation(operation_id)
    if operation is None:
        return jsonify(error={"code": "operation_not_found", "message": "Unknown operation",
                              "operation_id": operation_id}), 404
    return jsonify(schema_version=1, operation=operation)
