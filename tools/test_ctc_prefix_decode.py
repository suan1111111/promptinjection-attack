import itertools,math,unittest
import numpy as np
from ctc_prefix_decode import prefix_search

class CTCPrefixTests(unittest.TestCase):
    def test_matches_exhaustive_ctc_path_sum_on_small_example(self):
        p=np.array([[.5,.3,.2],[.1,.6,.3],[.2,.3,.5]])
        scores={}
        for path in itertools.product(range(3),repeat=3):
            prefix=tuple(c for i,c in enumerate(path) if c!=0 and (i==0 or path[i-1]!=c))
            score=float(np.prod([p[t,c] for t,c in enumerate(path)]));scores[prefix]=scores.get(prefix,0)+score
        result,score=prefix_search(p,100,3)
        self.assertEqual(result,max(scores,key=scores.get));self.assertAlmostEqual(math.exp(score),scores[result])
    def test_blank_separates_repeated_letters(self):
        result,_=prefix_search(np.array([[0,1.],[1.,0],[0,1.]]))
        self.assertEqual(result,(1,1))
    def test_blank_does_not_create_text(self):
        result,_=prefix_search(np.array([[1.,0],[1.,0]]));self.assertEqual(result,())
    def test_invalid_input_is_not_benign(self):
        with self.assertRaises(ValueError):prefix_search(np.array([[float('nan'),1.]]))

if __name__=='__main__':unittest.main()
