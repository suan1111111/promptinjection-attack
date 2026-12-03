import unittest
from unittest.mock import patch
import numpy as np
from border_multifamily_candidate_side import screen_residual


class BorderRefinementTests(unittest.TestCase):
    def test_single_edge_kept_for_local_checks_not_clean(self):
        residual=np.zeros((126,254));residual[:3,:]=100
        result,mask=screen_residual(residual,(128,256))
        self.assertTrue(result['edge_signal'])
        self.assertFalse(result['suspicious_border'])
        self.assertEqual(result['next_action'],'continue_local_checks')
        self.assertIsNone(mask)

    def test_ring_has_four_side_support(self):
        residual=np.zeros((126,254));residual[:3,:]=100;residual[-3:,:]=100
        residual[:,:3]=100;residual[:,-3:]=100
        result,mask=screen_residual(residual,(128,256))
        self.assertTrue(result['suspicious_border'])
        self.assertTrue(mask.any())
        self.assertTrue(all(r>=1.25 for r in result['side_ratios'].values()))

    def test_failed_entry_does_not_run_localization(self):
        with patch('border_multifamily_candidate_side.candidates_from_residual',side_effect=AssertionError('unexpected call')):
            result,mask=screen_residual(np.zeros((126,254)),(128,256))
        self.assertFalse(result['suspicious_border']);self.assertIsNone(mask)

    def test_invalid_input_is_not_clean(self):
        with self.assertRaises(ValueError):screen_residual(np.full((126,254),np.nan),(128,256))
        with self.assertRaises(ValueError):screen_residual(np.zeros((30,30)),(32,32))


if __name__=='__main__':unittest.main()
