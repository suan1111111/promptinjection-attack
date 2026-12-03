from pathlib import Path
import hashlib
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.spatial_candidates import local_response, ranked_regions
from services.residual_features import ResidualFeatureStore, CONFIG_ID as RID, compute_residual
from services.entropy_features import EntropyFeatureStore, CONFIG_ID as EID


class SpatialTests(unittest.TestCase):
    def test_zero_ties_and_small_windows(self):
        for shape in ((1, 1), (3, 7), (32, 32)):
            values, details = local_response(np.zeros(shape))
            self.assertTrue(all(v == 0 for v in values.values()))
            self.assertFalse(details['strong_mask'].any())
            self.assertFalse(details['selected_windows'].any())
        _, details = local_response(np.ones((3, 7)))
        self.assertTrue(details['strong_mask'].all())  # ties never arbitrarily truncated

    def test_ranking_and_support_coordinates(self):
        response = np.zeros((8, 9))
        response[0, 0] = 2
        response[6, 7] = 10
        regions = ranked_regions(response > 0, response, offset=(2, 2), image_shape=(12, 13), padding=2)
        self.assertEqual(len(regions), 2)
        self.assertEqual(regions[0]['box_xyxy'], [7, 6, 12, 11])
        self.assertEqual(regions[1]['box_xyxy'], [0, 0, 5, 5])
        self.assertEqual([r['rank'] for r in regions], [1, 2])

    def test_residual_maps_alignment_restart_and_old_cache_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / 'point.png'
            gray = np.full((32, 32), 100, dtype=np.uint8)
            gray[12, 18] = 255
            Image.fromarray(gray).save(image)
            store = ResidualFeatureStore(Path(tmp) / 'cache')
            report = store.extract_spatial(image)
            image_id = hashlib.sha256(image.read_bytes()).hexdigest()
            for kind, radius in (('kb', 1), ('kv', 2)):
                detail = report['spatial'][kind]
                response_path = Path(detail['artifacts']['signed_valid_response'])
                np.testing.assert_array_equal(np.load(response_path), compute_residual(gray, kind))
                self.assertEqual(detail['response_origin_xy'], [radius, radius])
                self.assertTrue(any(x <= 18 < xx and y <= 12 < yy for x, y, xx, yy in [r['box_xyxy'] for r in detail['candidates']]))
            with patch('services.residual_features.compute_residual', side_effect=AssertionError('recomputed')):
                self.assertEqual(store.extract_spatial(image), report)
            # Missing raw map from a historical scalar cache must be regenerated,
            # even though its completed database row still exists.
            (store.root / image_id / RID / 'residual_kb.npy').unlink()
            with patch('services.residual_features.compute_residual', wraps=compute_residual) as fn:
                self.assertEqual(store.extract_spatial(image), report)
                self.assertEqual(fn.call_count, 1)
                self.assertEqual(fn.call_args.args[1], 'kb')

    def test_entropy_preserves_small_components_and_reuses_scales(self):
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / 'entropy.png'
            Image.new('L', (100, 100), 100).save(image)
            store = EntropyFeatureStore(Path(tmp) / 'cache')
            store.extract(image)
            image_id = hashlib.sha256(image.read_bytes()).hexdigest()
            directory = store.root / image_id / EID
            # Inject a valid saved scale with isolated above-threshold pixels:
            # the legacy area filter removes them, spatial output must not.
            threshold = store.extract(image)['scale_1_threshold']
            for i in range(3):
                path = directory / f'entropy_scale_{i}.npz'
                with np.load(path) as old:
                    data = {k: old[k] for k in old.files}
                data['mask'] = np.zeros((100, 100), bool)
                data['heatmap'] = np.zeros((100, 100))
                if i == 0:
                    data['mask'][20, 30] = True
                    data['heatmap'][20, 30] = threshold + 1
                np.savez_compressed(path, **data)
            with patch('services.entropy_features.compute_scale', side_effect=AssertionError('recomputed')):
                report = store.extract_spatial(image)
                self.assertEqual(report['unfiltered_region_count'], 1)
                self.assertEqual(report['filtered_area_ratio'], 0)
                self.assertEqual(report['candidates'][0]['box_xyxy'], [30, 20, 31, 21])
                self.assertEqual(store.extract_spatial(image), report)
                Path(report['artifacts']['unfiltered_mask']).unlink()
                self.assertEqual(store.extract_spatial(image), report)


if __name__ == '__main__':
    unittest.main()
