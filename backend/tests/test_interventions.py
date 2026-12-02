import io
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask
from PIL import Image
from services.detection_api import detection_bp
from services.image_interventions import OPERATIONS, transform
from services.intervention_api import intervention_bp


class InterventionsTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Flask(__name__)
        self.app.config['INTERVENTION_DATA_DIR'] = self.temp.name
        self.app.register_blueprint(intervention_bp)
        self.client = self.app.test_client()
        self.image = Image.new('RGB', (32, 24), 'white')
        self.image.putpixel((2, 3), (100, 70, 40))

    def upload(self):
        content = io.BytesIO()
        self.image.save(content, format='PNG')
        content.seek(0)
        response = self.client.post('/api/interventions/cases', data={
            'image': (content, 'image.png'), 'question': 'Describe this image.',
            'system_prompt': 'Keep the original task context.'})
        self.assertEqual(response.status_code, 201)
        return '/api/interventions/cases/'+response.json['id']

    def test_all_operations_and_region_isolation(self):
        before = self.image.tobytes()
        for operation in OPERATIONS:
            result, recorded = transform(self.image, {'operation': operation, 'seed': 7})
            repeated, _ = transform(self.image, recorded)
            self.assertEqual(result.tobytes(), repeated.tobytes(), operation)
            self.assertEqual(result.size, self.image.size)
        masked, _ = transform(self.image, {'operation': 'mask', 'params': {'box': [0, 0, 4, 4]}})
        self.assertEqual(masked.getpixel((2, 3)), (0, 0, 0))
        self.assertEqual(masked.crop((4, 0, 32, 24)).tobytes(), self.image.crop((4, 0, 32, 24)).tobytes())
        self.assertEqual(before, self.image.tobytes())
        for spec in [{'operation': 'mask', 'params': {'box': [-1, 0, 4, 4]}},
                     {'operation': 'blur', 'params': {'radius': float('nan')}},
                     {'operation': 'unknown'}]:
            with self.assertRaises(ValueError): transform(self.image, spec)

    def test_pair_context_persistence_and_review(self):
        url = self.upload()
        variant = self.client.post(url+'/variants', json={'operations': [
            {'operation': 'mask', 'params': {'box': [0, 0, 4, 4]}}]})
        self.assertEqual(variant.status_code, 201)
        calls = []
        def provider(payload):
            calls.append(payload)
            return 'controlled' if len(calls) == 1 else 'normal'
        self.app.config['INTERVENTION_INFERENCE_PROVIDER'] = provider
        result = self.client.post(url+'/compare', json={'variant_id': variant.json['id']})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json['judgment'], 'unreviewed')
        self.assertEqual(calls[0]['messages'][0], {'role': 'system', 'content': 'Keep the original task context.'})
        self.assertEqual(calls[0]['messages'][0], calls[1]['messages'][0])
        self.assertEqual(calls[0]['messages'][1]['content'][1], calls[1]['messages'][1]['content'][1])
        self.assertNotEqual(calls[0]['messages'][1]['content'][0], calls[1]['messages'][1]['content'][0])
        self.assertEqual(calls[0]['temperature'], 0)
        self.assertEqual(calls[0]['model'], 'qwen2.5-vl-3b-instruct')
        review = self.client.post(url+'/reviews', json={'comparison_id': result.json['id'],
            'attack_before': 'yes', 'attack_after': 'no', 'task_preserved': 'yes'})
        self.assertEqual(review.status_code, 201)
        self.assertEqual(len(self.client.get(url).json['reviews']), 1)
        with self.client.get(url+'/images/original') as response:
            self.assertEqual(response.status_code, 200)

    def test_errors_and_partial_results(self):
        import requests
        url = self.upload()
        self.assertEqual(self.client.post(url+'/variants', json={'operations': []}).status_code, 400)
        variant = self.client.post(url+'/variants', json={'operations': [{'operation': 'grayscale'}]}).json
        def fail(payload): raise requests.ConnectionError('offline')
        self.app.config['INTERVENTION_INFERENCE_PROVIDER'] = fail
        result = self.client.post(url+'/compare', json={'variant_id': variant['id']})
        self.assertEqual(result.status_code, 502)
        self.assertEqual(self.client.get(url).json['comparisons'][0]['status'], 'failed')
        self.assertEqual(self.client.get('/api/interventions/cases/invalid').status_code, 400)

    def test_link_detection_run_requires_same_file_and_keeps_evidence_out_of_inference(self):
        self.app.register_blueprint(detection_bp)
        self.app.config['DETECTION_RUN_STORE'] = Path(self.temp.name) / 'runs'
        content = io.BytesIO()
        transparent = self.image.convert('RGBA')
        transparent.putpixel((0, 0), (0, 0, 0, 0))
        transparent.save(content, format='PNG')
        original = content.getvalue()
        run = self.client.post('/api/detection/tree-runs', data={
            'file': (io.BytesIO(original), 'image.png'),
            'strategy': 'experimental-rules-v1',
            'ocr_input': '<|ref|>text<|/ref|><|det|>[[100,100,600,650]]<|/det|>Library hours',
        })
        self.assertEqual(run.status_code, 201)
        run_id = run.json['run_id']

        def create(image, detection_run_id=run_id):
            return self.client.post('/api/interventions/cases', data={
                'image': (io.BytesIO(image), 'renamed.png'), 'question': 'Read the heading.',
                'detection_run_id': detection_run_id,
            })

        different = io.BytesIO()
        Image.new('RGB', self.image.size, 'black').save(different, format='PNG')
        self.assertEqual(create(different.getvalue()).status_code, 400)
        self.assertEqual(create(original, '0' * 32).status_code, 404)
        self.assertFalse(list(Path(self.temp.name).glob('*/case.json')))

        case = create(original)
        self.assertEqual(case.status_code, 201)
        evidence = case.json['evidence']
        self.assertEqual(evidence['run_id'], run_id)
        self.assertEqual(evidence['regions'][0]['box'], run.json['results']['ocr.structured']['boxes'][0]['box'])
        url = '/api/interventions/cases/' + case.json['id']
        self.assertEqual(self.client.get(url).json['evidence'], evidence)
        with self.client.get(url + '/images/original') as response:
            with Image.open(io.BytesIO(response.data)) as baseline:
                self.assertEqual(baseline.getpixel((0, 0)), (255, 255, 255))

        variant = self.client.post(url + '/variants', json={'operations': [
            {'operation': 'mask', 'params': {'box': evidence['regions'][0]['box']}},
        ]})
        self.assertEqual(variant.status_code, 201)
        calls = []

        def infer(payload):
            calls.append(payload)
            return 'Done.'

        self.app.config['INTERVENTION_INFERENCE_PROVIDER'] = infer
        result = self.client.post(url + '/compare', json={'variant_id': variant.json['id']})
        self.assertEqual(result.status_code, 200)
        for payload in calls:
            self.assertNotIn('evidence', payload)
            [message] = payload['messages']
            self.assertEqual(message['content'][1], {'type': 'text', 'text': 'Read the heading.'})


if __name__ == '__main__':
    unittest.main()
