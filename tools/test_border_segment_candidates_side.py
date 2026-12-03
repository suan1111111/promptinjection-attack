"""Behavior checks for isolated edge candidate extraction."""
import unittest
import numpy as np
from border_segment_candidates_side import candidates_from_residual, compute_residual, starts


class EdgeCandidatesTests(unittest.TestCase):
    def test_constant_image_has_no_padding_artifacts(self):
        residual=compute_residual(np.full((128,256),100.),'kb')
        result,mask=candidates_from_residual(residual,(128,256))
        self.assertFalse(result['has_edge_candidates'])
        self.assertFalse(mask.any())

    def test_short_weak_segment_survives_without_whole_border_gate(self):
        response=np.zeros((126,254))
        response[0:3,159:175]=5
        result,mask=candidates_from_residual(response,(128,256))
        self.assertFalse(result['whole_border_signal'])
        self.assertTrue(result['has_edge_candidates'])
        self.assertTrue(mask[1:4,160:176].all())
        self.assertLess(mask.mean(),.1)
        self.assertEqual({c['side'] for c in result['candidates']},{'top'})

    def test_signed_residual_reuse_and_coordinates(self):
        response=np.zeros((127,255));response[0:6,245:255]=-100
        a,mask=candidates_from_residual(response,(129,257))
        b,positive_mask=candidates_from_residual(abs(response),(129,257))
        np.testing.assert_array_equal(mask,positive_mask)
        self.assertEqual(a['candidates'],b['candidates'])
        for c in a['candidates']:
            x1,y1,x2,y2=c['box_xyxy']
            self.assertTrue(0<=x1<x2<=257 and 0<=y1<y2<=129)
        self.assertIn(257-32,starts(257,32,16))
        self.assertTrue(mask[1:7,246:256].all())

    def test_missing_or_inapplicable_results_are_not_clean(self):
        for response,shape in [(np.zeros((30,30)),(32,32)),
                               (np.zeros((128,256)),(128,256)),
                               (np.full((126,254),np.nan),(128,256))]:
            with self.assertRaises(ValueError):
                candidates_from_residual(response,shape)


if __name__=='__main__':unittest.main()
