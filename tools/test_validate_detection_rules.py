"""Meaningful validation-contract tests; no production data required."""
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
import numpy as np
from PIL import Image
import validate_detection_rules as validation
from validate_detection_rules import evaluate, metric, bounds, choose_rules


class RuleValidationTests(unittest.TestCase):
    def test_missing_is_not_negative_and_or_short_circuit(self):
        p={'kind':'predicate','feature':'x','comparison':'ge','threshold':3}
        q={'kind':'predicate','feature':'y','comparison':'le','threshold':2}
        self.assertEqual(evaluate(p,{}),-1)
        self.assertEqual(evaluate({'kind':'OR','children':[p,q]},{'x':4}),1)
        self.assertEqual(evaluate({'kind':'OR','children':[p,q]},{'x':1}),-1)
        self.assertEqual(evaluate({'kind':'staged_AND','children':[p,q]},{'x':1}),0)
        self.assertEqual(evaluate({'kind':'AND','children':[p,q]},{'x':4}),-1)

    def test_correlated_variants_count_one_group_and_missing_counts_miss(self):
        rows=[{'labels':['a'],'label':'a','connected_group':'same'} for _ in range(10)]
        rows += [{'labels':[],'label':'normal','connected_group':'normal'} for _ in range(5)]
        m=metric(rows,[1]*9+[-1]+[0]*4+[1],'a')
        self.assertEqual(m['attack_groups'],1)
        self.assertEqual(m['normal_groups'],1)
        self.assertEqual(m['recall'],.9)
        self.assertEqual(m['group_recall'],0)
        self.assertEqual(m['group_fpr'],1)
        self.assertEqual(m['missed_or_unresolved_attack_n'],1)

    def test_zero_errors_small_sample_does_not_prove_target(self):
        self.assertLess(bounds(20,20)[0],.95)
        self.assertGreater(bounds(0,20)[1],.05)
        self.assertGreaterEqual(bounds(59,59)[0],.95)
        self.assertLessEqual(bounds(0,59)[1],.05)

    def test_interval_boundary_definition(self):
        rule={'kind':'interval','feature':'x','lower':1,'upper':5}
        self.assertEqual(evaluate(rule,{'x':1}),0)
        self.assertEqual(evaluate(rule,{'x':5}),0)
        self.assertEqual(evaluate(rule,{'x':6}),1)

    def test_threshold_grid_comes_only_from_development(self):
        dev=[{'id':str(i),'label':'normal' if i<3 else 'a',
              'labels':[] if i<3 else ['a'],'connected_group':str(i)} for i in range(6)]
        cal=[{'id':'c'+str(i),'label':'normal' if i<3 else 'a',
              'labels':[] if i<3 else ['a'],'connected_group':'c'+str(i)} for i in range(6)]
        records={r['id']:{'values':{'x':float(i)}} for i,r in enumerate(dev)}
        records.update({r['id']:{'values':{'x':10000.+i}} for i,r in enumerate(cal)})
        spec={'pattern':'a','candidate_predicates':[{'feature':'x','comparison':'ge'}]}
        candidates,_=choose_rules(spec,dev,cal,records)
        self.assertTrue(candidates)
        self.assertTrue(all(0<=c['rule']['threshold']<=5 for c in candidates))

    def test_native_sparse_budget_uses_actual_pixels(self):
        root=validation.ROOT/'tmp';root.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=root) as tmp:
            directory=Path(tmp);(directory/'annotations').mkdir()
            base=np.zeros((8,8,3),np.uint8);Image.fromarray(base).save(directory/'clean.png')
            row={'id':'point','label':'pixel.sparse','provenance':[],
                 'new_evidence':{'clean_file':'clean.png','pixel_budget':1}}
            attacked=base.copy();attacked[3,4]=255
            with patch.object(validation,'NEW',directory),patch.object(validation,'OUT',directory):
                self.assertTrue(validation.audit_pixel(row,attacked)['form_verified'])
                attacked[1,1]=128
                self.assertFalse(validation.audit_pixel(row,attacked)['form_verified'])


if __name__=='__main__': unittest.main()
