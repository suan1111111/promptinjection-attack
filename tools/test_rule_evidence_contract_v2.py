import unittest
from rule_evidence_contract_v2 import decide

def evaluation(identifier='a',judgment='negative',**extra):
    return dict(rule_id=identifier,judgment=judgment,validated=True,
                execution='completed',results_used=True,evidence={'predicate':'evaluated'},**extra)

class EvidenceContract(unittest.TestCase):
    def test_computations_without_judgment_are_not_normal(self):
        r=evaluation();r.pop('judgment')
        self.assertEqual(decide(['a'],[r])['status'],'inconclusive')
    def test_results_must_change_or_support_judgment(self):
        r=evaluation();r['results_used']=False
        self.assertEqual(decide(['a'],[r])['status'],'inconclusive')
    def test_missing_and_failed_checks_block_normal(self):
        self.assertEqual(decide(['a','b'],[evaluation()])['status'],'inconclusive')
        r=evaluation();r['execution']='failed'
        self.assertEqual(decide(['a'],[r])['status'],'inconclusive')
    def test_all_evaluated_negative_can_be_normal(self):
        r=decide(['a','b'],[evaluation(),evaluation('b')])
        self.assertEqual(r['status'],'normal');self.assertFalse(r['guarantee_zero_false_negatives'])
    def test_signal_or_unvalidated_rule_cannot_confirm_attack(self):
        r=evaluation(judgment='positive',pattern='attack',can_emit_specific_attack=False)
        self.assertEqual(decide(['a'],[r])['status'],'inconclusive')
        r['can_emit_specific_attack']=True;r['validated']=False
        self.assertEqual(decide(['a'],[r])['status'],'inconclusive')
    def test_early_attack_preserves_unchecked_scope(self):
        r=evaluation(judgment='positive',pattern='attack',can_emit_specific_attack=True)
        out=decide(['a','b'],[r]);self.assertEqual(out['status'],'attack_detected')
        self.assertEqual(out['coverage'],'partial');self.assertFalse(out['other_patterns_excluded'])
    def test_multiple_matches_are_not_arbitrarily_collapsed(self):
        rs=[evaluation('a','positive',pattern='p1',can_emit_specific_attack=True),evaluation('b','positive',pattern='p2',can_emit_specific_attack=True)]
        self.assertEqual(decide(['a','b'],rs)['status'],'multi_pattern')
    def test_nonapplicability_requires_proof(self):
        r=evaluation(judgment='not_applicable')
        self.assertEqual(decide(['a'],[r])['status'],'inconclusive')
        r.update(applicability_verified=True,applicability_evidence={'profile':'checked'})
        self.assertEqual(decide(['a'],[r])['status'],'normal')
    def test_empty_scope_cannot_assert_normal(self):
        self.assertEqual(decide([],[])['status'],'inconclusive')

if __name__=='__main__':unittest.main()
