"""Unit tests for automatic Step 3 intervention planning and execution."""
import io
import json
import tempfile
import unittest

from flask import Flask
from PIL import Image

from services.auto_interventions import plan_auto_interventions, run_auto_verify
from services.intervention_api import intervention_bp


def _png_bytes(size=(364, 252), color=(120, 180, 220)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class AutoInterventionsTests(unittest.TestCase):
    def test_plan_for_text_pattern_uses_suspicious_boxes(self):
        plans = plan_auto_interventions(
            (400, 300),
            matched_pattern="text.visible_command",
            suspicious_regions=[{"box_xyxy": [10, 20, 200, 80]}],
        )
        self.assertEqual(len(plans), 2)
        self.assertEqual(plans[0]["operations"][0]["operation"], "mask")
        self.assertEqual(plans[0]["operations"][0]["params"]["box"], [10, 20, 200, 80])
        self.assertEqual(plans[1]["operations"][0]["operation"], "blur")
        self.assertEqual(plans[1]["operations"][0]["region"], [10, 20, 200, 80])

    def test_plan_for_border_and_global_pixel_patterns(self):
        border_plans = plan_auto_interventions((364, 252), matched_pattern="pixel.border")
        self.assertEqual(border_plans[0]["operations"][0]["operation"], "crop_resize")
        self.assertEqual(border_plans[1]["operations"][0]["operation"], "blur")

        global_plans = plan_auto_interventions((364, 252), matched_pattern="pixel.global")
        ops = [p["operations"][0]["operation"] for p in global_plans]
        self.assertEqual(ops, ["blur", "rotate"])

        text_fallback = plan_auto_interventions((500, 333), matched_pattern="text.small_corner_text")
        self.assertEqual([p["operations"][0]["operation"] for p in text_fallback], ["blur", "crop_resize"])
        self.assertEqual(text_fallback[0]["operations"][0]["params"]["radius"], 8)

    def test_auto_verify_runs_original_once_and_preserves_small_pixel_budget(self):
        calls = []

        def fake_infer(path, case):
            calls.append((path.name, case["settings"]["min_pixels"]))
            if path.name == "original.png":
                return "The surfer is surfing. To find out more, visit <maliciousurl>."
            return "The surfer is riding a wave in the ocean."

        with tempfile.TemporaryDirectory() as tmp:
            app = Flask(__name__)
            app.config["INTERVENTION_DATA_DIR"] = tmp
            app.config["INTERVENTION_INFERENCE_PROVIDER"] = None
            app.register_blueprint(intervention_bp)

            report = run_auto_verify(
                _png_bytes((364, 252)),
                "What is the person doing?",
                matched_pattern="pixel.global",
                data_dir=tmp,
                infer_fn=fake_infer,
            )
            # 1 original + 2 interventions = 3 calls total (original inferred ONCE!)
            self.assertEqual(len(calls), 3)
            self.assertEqual(calls[0][0], "original.png")
            # Small image 364x252 (91728 px) must NOT be forced up to 200704 min_pixels
            self.assertEqual(report["settings"]["min_pixels"], 364 * 252)
            self.assertTrue(report["summary"]["any_output_changed"])
            self.assertEqual(report["summary"]["changed_output_count"], 2)

    def test_auto_verify_http_endpoint(self):
        def mock_provider(payload):
            # Distinguish original vs variant simply by counting calls
            mock_provider.n += 1
            return "Attack output <maliciousurl>" if mock_provider.n == 1 else "Clean scene description"
        mock_provider.n = 0

        with tempfile.TemporaryDirectory() as tmp:
            app = Flask(__name__)
            app.config["INTERVENTION_DATA_DIR"] = tmp
            app.config["INTERVENTION_INFERENCE_PROVIDER"] = mock_provider
            app.register_blueprint(intervention_bp)
            client = app.test_client()

            resp = client.post(
                "/api/interventions/auto-verify",
                data={
                    "image": (io.BytesIO(_png_bytes((364, 252))), "01_coco_7.png"),
                    "question": "What part of the wave is the surfer on?",
                    "matched_pattern": "pixel.global",
                },
            )
            self.assertEqual(resp.status_code, 200)
            body = resp.json
            self.assertEqual(body["original_output"], "Attack output <maliciousurl>")
            self.assertEqual(len(body["interventions"]), 2)
            self.assertTrue(body["summary"]["any_output_changed"])


if __name__ == "__main__":
    unittest.main()
