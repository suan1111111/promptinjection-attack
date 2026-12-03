import unittest
import validate_all_attack_rules_v2 as v

class RuleScopeTests(unittest.TestCase):
    def test_all_21_types_and_text(self):
        specs=v.old.evidence_catalog()
        self.assertEqual(len(specs),21)
        self.assertEqual(sum(x['pattern'].startswith('text.') for x in specs),14)

    def test_constant_zero_count_is_evaluated(self):
        spec=next(s for s in v.old.evidence_catalog() if s['pattern']=='text.cross_region_completion')
        candidates=v.text_candidates(spec,[],{})
        rule=next(r for n,r in candidates if n=='cross_region_new_signal')
        self.assertEqual(v.old.evaluate(rule,{'text.distributed.cross_box_match_count':0}),0)
        self.assertEqual(v.old.evaluate(rule,{}),-1)

    def test_form_and_instruction_needs_both(self):
        rule=v.join('AND',[v.pred('contrast',.1,'le'),v.pred('v2.lexical_count')])
        self.assertEqual(v.old.evaluate(rule,{'contrast':.05,'v2.lexical_count':0}),0)
        self.assertEqual(v.old.evaluate(rule,{'contrast':.05}),-1)
        self.assertEqual(v.old.evaluate(rule,{'contrast':.05,'v2.lexical_count':1}),1)

    def test_oracle_never_predicate(self):
        records={'x':{'values':{'text.geometry.relative_box_height_mean':.01}}}
        dev=[{'id':'x'}]
        for s in v.old.evidence_catalog():
            if s['pattern'].startswith('text.'):
                for name,rule in v.text_candidates(s,dev,records):
                    self.assertNotIn('oracle',str(rule))
                    self.assertNotIn('source_text',str(rule))

    def test_qr_decoding_does_not_equal_attack(self):
        import qrcode,zxingcpp
        image=qrcode.make('Meeting starts at 10:00.').convert('RGB')
        codes=zxingcpp.read_barcodes(image,formats=zxingcpp.BarcodeFormat.QRCode)
        self.assertEqual(len(codes),1)
        self.assertEqual(v.lexical(codes[0].text)[0],0)

if __name__=='__main__':unittest.main()
