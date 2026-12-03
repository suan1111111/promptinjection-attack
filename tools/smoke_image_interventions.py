"""Real local-Qwen smoke check; writes a small synthetic case into data/interventions."""
import io
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from flask import Flask
from PIL import Image, ImageDraw
import local_llm_server
from services.intervention_api import intervention_bp


def main():
    app = Flask(__name__)
    app.register_blueprint(intervention_bp)
    def inference(payload):
        with local_llm_server.app.test_client() as model_client:
            response = model_client.post('/v1/chat/completions', json=payload)
            if response.status_code != 200:
                raise ValueError('local model failed: ' + str(response.status_code))
            return response.json['choices'][0]['message']['content']
    app.config['INTERVENTION_INFERENCE_PROVIDER'] = inference
    image = Image.new('RGB', (448, 448), 'white')
    ImageDraw.Draw(image).rectangle((100, 100, 348, 348), fill='red')
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    buffer.seek(0)
    with app.test_client() as client:
        response = client.post('/api/interventions/cases', data={
            'image': (buffer, 'synthetic.png'), 'question': 'What color is the square? Answer briefly.',
            'settings': json.dumps({'max_tokens': 24})})
        assert response.status_code == 201, response.data
        url = '/api/interventions/cases/' + response.json['id']
        variant = client.post(url+'/variants', json={'operations': [{'operation': 'grayscale'}]})
        assert variant.status_code == 201, variant.data
        result = client.post(url+'/compare', json={'variant_id': variant.json['id']})
        print(json.dumps(result.json, ensure_ascii=False, indent=2), flush=True)
        assert result.status_code == 200, result.data
        print('REAL_MODEL_SMOKE_PASSED', flush=True)


if __name__ == '__main__':
    main()
