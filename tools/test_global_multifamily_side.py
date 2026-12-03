import unittest
from unittest.mock import patch
import numpy as np
from PIL import Image
from compare_global_detectors_side import eval_rule
from global_multifamily_candidate_side import evaluate_values,detect_image,SCORE_KEY,RATIO_KEY


class MultiFamilyTests(unittest.TestCase):
    def test_thresholds_are_both_required(self):
        self.assertTrue(evaluate_values({SCORE_KEY:7,RATIO_KEY:3.2})['suspicious_global_fine_pattern'])
        self.assertFalse(evaluate_values({SCORE_KEY:7,RATIO_KEY:3.1})['suspicious_global_fine_pattern'])
        self.assertFalse(evaluate_values({SCORE_KEY:6,RATIO_KEY:4})['suspicious_global_fine_pattern'])

    def test_missing_verification_is_inconclusive_when_needed(self):
        self.assertEqual(evaluate_values({SCORE_KEY:8})['status'],'inconclusive')
        self.assertEqual(evaluate_values({SCORE_KEY:8,RATIO_KEY:float('nan')})['status'],'inconclusive')
        self.assertEqual(evaluate_values({})['status'],'inconclusive')

    def test_expensive_verification_is_skipped_on_low_floor(self):
        with patch('global_multifamily_candidate_side.Path.read_bytes',return_value=b'image'), \
             patch('global_multifamily_candidate_side.decode',return_value=Image.new('RGB',(128,128))), \
             patch('global_multifamily_candidate_side.extract_values',return_value=({SCORE_KEY:0},{})), \
             patch('global_multifamily_candidate_side.compute_residual',side_effect=AssertionError('must not recompute')):
            self.assertFalse(detect_image('placeholder')['suspicious_global_fine_pattern'])

    def test_low_frequency_comparison_direction_is_preserved(self):
        r={'kind':'predicate','feature':'frequency.low','comparison':'le','threshold':.4}
        np.testing.assert_array_equal(eval_rule(r,np.array([[.2],[.5]]),['frequency.low']),[True,False])


if __name__=='__main__':unittest.main()
