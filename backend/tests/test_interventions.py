import io
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from flask import Flask
from PIL import Image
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


if __name__ == '__main__':
    unittest.main()
