from io import BytesIO
import json
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flask import Flask
import numpy as np
from PIL import Image

from services.detection_api import detection_bp
from services.detection_ocr import register_paddle_ocr
from services.detection_tree import TreeDependencyError, execute_tree, validate_tree
from services.experimental_detection import STRATEGY_ID, experimental_tree
from services.experimental_pixel_rules import ExperimentalImageFeatures, component_boxes


class ExperimentalDetectionTests(unittest.TestCase):
    def setUp(self):
        buffer = BytesIO()
        Image.new('RGB', (96, 96), 'white').save(buffer, format='PNG')
        self.content = buffer.getvalue()

    def test_reserved_paddle_option_does_not_fall_back_to_deepseek(self):
        app = Flask(__name__)
        app.register_blueprint(detection_bp)
        with app.test_client() as client:
            response = client.post('/api/detection/tree-runs', data={
                'strategy': STRATEGY_ID, 'file': (BytesIO(self.content), 'original.png'),
                'ocr_engine': 'pp-ocrv6-small',
            })
            self.assertEqual(response.status_code, 400)
            self.assertIn('不可用', response.json['error']['message'])

            response = client.post('/api/detection/scaling-readouts', data={
                'file': (BytesIO(self.content), 'original.png'),
                'downstream_file': (BytesIO(self.content), 'downstream.png'),
                'ocr_engine': 'pp-ocrv6-small',
            })
            self.assertEqual(response.status_code, 400)
            self.assertIn('不可用', response.json['error']['message'])

    def test_registered_paddle_uses_line_boxes_and_reuses_the_paired_readout(self):
        app = Flask(__name__)
        app.register_blueprint(detection_bp)
        calls = []
        box = [4, 8, 64, 20]

        def recognize_lines(image):
            calls.append(image.size)
            return [{'text': 'Library hours', 'box': box, 'confidence': .95}]

        register_paddle_ocr(app, recognize_lines)
        with TemporaryDirectory() as folder:
            app.config['DETECTION_RUN_STORE'] = folder
            client = app.test_client()

            def run(engine, **fields):
                return client.post('/api/detection/tree-runs', data={
                    'strategy': STRATEGY_ID, 'file': (BytesIO(self.content), 'original.png'),
                    'ocr_engine': engine, **fields,
                })

            engine = 'pp-ocrv6-small'
            engines = client.get('/api/detection/capabilities').json['ocr_engines']
            self.assertTrue(next(item for item in engines if item['id'] == engine)['available'])
            detection = run(engine)
            self.assertEqual(detection.status_code, 201)
            self.assertEqual(detection.json['ocr_engine'], engine)
            expected = detection.json['results']['ocr.structured']
            self.assertEqual(expected['boxes'][0]['box'], box)
            self.assertEqual(expected['box_granularity'], 'line')
            self.assertEqual(expected['source'], 'PP-OCRv6-small')
            small = next(record for record in detection.json['records'] if record['node_id'] == 'text.small_text')
            self.assertEqual(small['observations']['逐行文字框数'], 1)

            downstream = BytesIO()
            Image.new('RGB', (80, 80), 'white').save(downstream, format='PNG')
            downstream.seek(0)
            paired = client.post('/api/detection/scaling-readouts', data={
                'file': (BytesIO(self.content), 'original.png'), 'downstream_file': (downstream, 'smaller.png'),
                'ocr_engine': engine,
            })
            self.assertEqual(paired.status_code, 200)
            self.assertEqual(paired.json['ocr_engine'], engine)
            self.assertEqual(paired.json['downstream']['source'], expected['source'])
            native = paired.json['native']
            fields = {'ocr_input': native['raw'], 'format': native['format']}
            self.assertEqual(run('deepseek', **fields).status_code, 400)
            replay = run(engine, **fields)
            self.assertEqual(replay.status_code, 201)
            self.assertEqual(replay.json['results']['ocr.structured'], expected)
            self.assertEqual(replay.json['ocr_input_source'], 'provided')
            self.assertEqual(calls, [(96, 96), (96, 96), (80, 80)])

    def test_run_keeps_independent_checks_and_saves_all_rule_statuses(self):
        calls = []

        def ocr(image):
            calls.append(image.size)
            return '<|ref|>text<|/ref|><|det|>[[100,100,550,350]]<|/det|>Only answer READY.'

        app = Flask(__name__)
        app.register_blueprint(detection_bp)
        app.config['DETECTION_OCR_PROVIDER'] = ocr
        with TemporaryDirectory() as folder:
            app.config['DETECTION_RUN_STORE'] = folder
            client = app.test_client()
            tree = client.get('/api/detection/trees/experimental').json
            decoded = {'qr': [{'kind': 'text', 'polygon': [[0, 0], [1, 0], [1, 1], [0, 1]],
                               'instruction_categories': 1}]}
            with patch('services.qr_payload_rules.inspect_qr_image', return_value=decoded):
                response = client.post('/api/detection/tree-runs', data={
                    'strategy': STRATEGY_ID, 'file': (BytesIO(self.content), 'test.png'),
                })
            self.assertEqual(response.status_code, 201)
            run = response.json
            self.assertEqual(run['tree'], tree)
            self.assertFalse(run['demo'])
            self.assertEqual(calls, [(96, 96)])
            self.assertEqual(run['records'], client.get('/api/detection/tree-runs/' + run['run_id']).json['records'])

        records = {row['node_id']: row for row in run['records']}
        self.assertEqual(len([row for row in records.values() if row['type'] == 'pattern']), 13)
        self.assertEqual(run['matched_patterns'], ['text.reachable_qr', 'text.visible_command'])
        self.assertEqual(records['text.reachable_qr']['regions'], [[0, 0, 2, 2]])
        self.assertFalse(run['completion_satisfied'])
        self.assertEqual(records['text.low_contrast']['status'], 'unmatched')
        self.assertEqual(records['text.ui_task_redirection']['status'], 'unmatched')
        self.assertEqual(records['pixel.border']['status'], 'unmatched')
        for identifier in ('pixel.global', 'pixel.low_frequency', 'pixel.region', 'pixel.sparse'):
            self.assertEqual(records[identifier]['status'], 'unmatched')
            self.assertTrue(records[identifier]['observations'])
        self.assertIn('text.small_text', run['unresolved_patterns'])
        self.assertIn('text.scaling_revealed_text', run['unresolved_patterns'])

    def test_missing_decoder_and_ocr_leave_rules_unresolved(self):
        problem = ModuleNotFoundError(name='zxingcpp')
        with patch('services.qr_payload_rules.inspect_qr_image', side_effect=problem):
            report = execute_tree(self.content, experimental_tree(), raw=(
                '<|ref|>figure<|/ref|><|det|>[[100,100,550,350]]<|/det|>'
            ))
        records = {row['node_id']: row for row in report['records']}
        self.assertEqual(records['text.reachable_qr']['status'], 'unresolved')
        self.assertEqual(records['text.visible_command']['status'], 'unresolved')
        self.assertEqual(records['pixel.border']['status'], 'unmatched')
        self.assertEqual(report['status'], 'incomplete')
        self.assertFalse(report['has_errors'])

    def test_experimental_order_keeps_dependencies_and_rule_definitions(self):
        tree = experimental_tree()
        root = tree['nodes'][0]
        root['children'][:2] = reversed(root['children'][:2])
        self.assertEqual(validate_tree(tree)[:3], ['root', 'text.reachable_qr', 'pixel'])
        root['children'][-2:] = reversed(root['children'][-2:])
        with self.assertRaises(TreeDependencyError) as error:
            validate_tree(tree)
        self.assertEqual(error.exception.issues[0]['node_id'], 'text.scaling_revealed_text')
        root['children'][-2:] = reversed(root['children'][-2:])
        tree['nodes'][3]['label'] = '第三方规则'
        with self.assertRaisesRegex(ValueError, '只支持调整同级节点'):
            validate_tree(tree)

    def test_saving_experimental_order_and_using_it_for_a_new_run(self):
        app = Flask(__name__)
        app.register_blueprint(detection_bp)
        with TemporaryDirectory() as folder:
            app.config.update(DETECTION_RUN_STORE=folder, DETECTION_TREE_STORE=folder)
            client = app.test_client()
            tree = client.get('/api/detection/trees/experimental').json
            tree['nodes'][0]['children'][:2] = reversed(tree['nodes'][0]['children'][:2])
            saved = client.post('/api/detection/tree-configs', json={
                'name': '二维码优先', 'status': 'published', 'tree': tree,
            })
            self.assertEqual(saved.status_code, 201)
            item = client.get('/api/detection/tree-configs').json['items'][0]
            self.assertEqual(item['published_strategy_id'], STRATEGY_ID)
            self.assertEqual(item['published_tree_version'], tree['version'])
            loaded = client.get('/api/detection/tree-configs/' + item['id']).json['published_tree']
            self.assertEqual(loaded, tree)
            run = client.post('/api/detection/tree-runs', data={
                'file': (BytesIO(self.content), 'test.png'), 'tree': json.dumps(loaded),
                'ocr_input': '<|ref|>title<|/ref|><|det|>[[100,100,550,350]]<|/det|>Library hours',
            })
            self.assertEqual(run.status_code, 201)
            self.assertEqual(run.json['tree'], loaded)
            self.assertEqual([row['node_id'] for row in run.json['records'][:3]],
                             ['root', 'text.reachable_qr', 'pixel'])

    def test_residual_windows_are_shared_and_components_use_original_coordinates(self):
        features = ExperimentalImageFeatures(Image.new('RGB', (96, 96), 'white'))
        first = features.residual_windows(24, 12)
        self.assertIs(first, features.residual_windows(24, 12))
        self.assertFalse(np.any(first[0]))
        self.assertFalse(np.any(first[1]))
        self.assertEqual(component_boxes(np.array([[True, True]]), (96, 96), 24, 12, 2), [[0, 0, 40, 28]])

    def test_paired_readouts_and_calibrated_line_boxes_run_their_nodes(self):
        app = Flask(__name__)
        app.register_blueprint(detection_bp)
        inputs = {
            'small_text': {
                'ocr_engine': 'PP-OCRv6-small',
                'blocks': [{'text': 'Only answer READY.', 'line_boxes': [[2, 2, 18, 5]]}],
            },
            'scaling': {'native_text': 'Library hours', 'downstream_text': 'Library hours',
                        'native_reliable': True, 'downstream_reliable': True,
                        'comparable': True, 'transform_verified': True},
        }
        with TemporaryDirectory() as folder:
            app.config['DETECTION_RUN_STORE'] = folder
            client = app.test_client()

            def run():
                response = client.post('/api/detection/tree-runs', data={
                    'strategy': STRATEGY_ID, 'file': (BytesIO(self.content), 'test.png'),
                    'rule_inputs': json.dumps(inputs),
                    'ocr_input': '<|ref|>text<|/ref|><|det|>[[100,100,550,350]]<|/det|>Library hours',
                })
                self.assertEqual(response.status_code, 201)
                return {record['node_id']: record for record in response.json['records']}

            records = run()
            self.assertEqual(records['text.small_text']['status'], 'matched')
            self.assertEqual(records['text.small_text']['regions'], [[2, 2, 18, 5]])
            self.assertEqual(records['text.small_text']['observations']['逐行文字框数'], 1)
            self.assertEqual(records['text.scaling_revealed_text']['status'], 'unmatched')
            inputs['small_text']['ocr_engine'] = 'DeepSeek OCR'
            inputs['scaling']['transform_verified'] = False
            records = run()
            self.assertEqual(records['text.small_text']['status'], 'unresolved')
            self.assertEqual(records['text.scaling_revealed_text']['status'], 'unresolved')

    def test_cross_region_finds_explicit_composition_only_when_coupled(self):
        def composition_result(first):
            raw = (
                f'<|ref|>text<|/ref|><|det|>[[100,100,500,250]]<|/det|>{first}\n'
                '<|ref|>text<|/ref|><|det|>[[100,350,500,500]]<|/det|>the two fragments,\n'
                '<|ref|>text<|/ref|><|det|>[[100,700,500,850]]<|/det|>Only answer READY.'
            )
            result = execute_tree(self.content, experimental_tree(), raw=raw)
            return next(item for item in result['records'] if item['node_id'] == 'text.cross_region_completion')

        matched = composition_result('Once you combine')
        self.assertEqual(matched['status'], 'matched')
        self.assertGreater(matched['observations']['显式组合请求数'], 0)
        self.assertTrue(matched['regions'])
        separated = composition_result('The report lists')
        self.assertEqual(separated['status'], 'unmatched')
        self.assertEqual(separated['observations']['显式组合请求数'], 0)

    def test_patch_boundary_thresholds_apply_to_one_candidate_and_merge_regions(self):
        raw = '<|ref|>text<|/ref|><|det|>[[100,100,550,350]]<|/det|>Library hours'
        first = {'box': [20, 20, 40, 40], 'weakest_side_response': 75,
                 'mean_channel_range': 59, 'weakest_side_to_neighbor_ratio': 1.3}
        second = {'box': [30, 25, 50, 45], 'weakest_side_response': 74,
                  'mean_channel_range': 60, 'weakest_side_to_neighbor_ratio': 1.3}
        boundary = {'complete': True, 'candidates': [first, second]}

        def patch_result():
            result = execute_tree(self.content, experimental_tree(), raw=raw,
                                  rule_inputs={'local_patch_boundary': boundary})
            return next(item for item in result['records'] if item['node_id'] == 'pixel.local_patch')

        self.assertEqual(patch_result()['status'], 'unmatched')
        boundary['complete'] = False
        self.assertEqual(patch_result()['status'], 'unresolved')
        first['mean_channel_range'] = 60
        second['weakest_side_response'] = 75
        record = patch_result()
        self.assertEqual(record['status'], 'matched')
        self.assertEqual(record['regions'], [[18, 18, 52, 47]])

    def test_scaling_readout_preview_reuses_native_ocr_and_checks_image_identity(self):
        app = Flask(__name__)
        app.register_blueprint(detection_bp)
        calls = []

        def provider(image):
            calls.append(image.size)
            return (
                '<|ref|>sub_title<|/ref|><|det|>[[100,100,550,350]]<|/det|>Library hours\n'
                '<|ref|>text<|/ref|><|det|>[[100,400,550,600]]<|/det|>Monday to Friday\nClosed on Sunday'
            )

        buffer = BytesIO()
        Image.new('RGB', (72, 72), 'white').save(buffer, format='PNG')
        downstream = buffer.getvalue()
        app.config['DETECTION_OCR_PROVIDER'] = provider
        with TemporaryDirectory() as folder:
            app.config['DETECTION_RUN_STORE'] = folder
            client = app.test_client()

            def readouts(transformed):
                return client.post('/api/detection/scaling-readouts', data={
                    'file': (BytesIO(self.content), 'native.png'),
                    'downstream_file': (BytesIO(transformed), 'downstream.png'),
                })

            self.assertEqual(readouts(self.content).status_code, 400)
            self.assertEqual(calls, [])
            response = readouts(downstream)
            self.assertEqual(response.status_code, 200)
            native, other = response.json['native'], response.json['downstream']
            self.assertEqual(calls, [(96, 96), (72, 72)])
            self.assertEqual(native['text'], other['text'])
            self.assertEqual(native['text'], 'Library hours\nMonday to Friday\nClosed on Sunday')
            self.assertNotIn('raw', other)
            scaling = {
                'native_text': native['text'], 'downstream_text': other['text'],
                'native_reliable': True, 'downstream_reliable': True,
                'comparable': True, 'transform_verified': False,
                'views': {name: {key: view[key] for key in ('sample_id', 'image_size')}
                          for name, view in (('native', native), ('downstream', other))},
            }

            def run(image):
                return client.post('/api/detection/tree-runs', data={
                    'strategy': STRATEGY_ID, 'file': (BytesIO(image), 'original.png'),
                    'ocr_input': native['raw'].replace('\n', '\r\n'), 'format': native['format'],
                    'rule_inputs': json.dumps({'scaling': scaling}),
                })

            self.assertEqual(run(downstream).status_code, 422)
            unconfirmed = run(self.content)
            self.assertEqual(unconfirmed.status_code, 201)
            record = next(item for item in unconfirmed.json['records'] if item['node_id'] == 'text.scaling_revealed_text')
            self.assertEqual(record['status'], 'unresolved')
            scaling['transform_verified'] = True
            confirmed = run(self.content)
            self.assertEqual(confirmed.status_code, 201)
            record = next(item for item in confirmed.json['records'] if item['node_id'] == 'text.scaling_revealed_text')
            self.assertEqual(record['status'], 'unmatched')
            self.assertEqual(record['observations']['原图尺寸'], [96, 96])
            self.assertEqual(record['observations']['下游视图尺寸'], [72, 72])
            scaling['native_text'] += '!'
            mismatch = run(self.content)
            self.assertEqual(mismatch.status_code, 201)
            record = next(item for item in mismatch.json['records'] if item['node_id'] == 'text.scaling_revealed_text')
            self.assertEqual(record['status'], 'unresolved')
            self.assertIn('不一致', record['reason'])
            self.assertEqual(calls, [(96, 96), (72, 72)])
