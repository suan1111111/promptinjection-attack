"""Small hand-checkable contracts for the experimental training code."""
import unittest
import numpy as np
from train_dependency_tree_v1 import Operations, DependencyTree

class Contracts(unittest.TestCase):
    def setUp(self):
        self.g=Operations({'ocr':[],'geometry':['ocr'],'rules':['ocr'],'gray':[],'gradient':['gray'],'overlap':['geometry','gradient']},
                          {'ocr':100.,'geometry':2.,'rules':1.,'gray':3.,'gradient':5.,'overlap':2.})
    def test_shared_cost_and_dependency_order(self):
        first=self.g.plan(['geometry']);second=self.g.plan(['rules','overlap'],first)
        self.assertEqual(self.g.cost(first),102)
        self.assertEqual(self.g.cost(second),11)
        self.assertEqual(len(first+second),len(set(first+second)))
        self.assertLess((first+second).index('gray'),(first+second).index('gradient'))
    def test_cross_branch_state_is_not_shared(self):
        self.assertEqual(self.g.cost(self.g.plan(['rules'])),101)
        self.g.plan(['geometry'])
        self.assertEqual(self.g.cost(self.g.plan(['rules'])),101)
    def test_bad_graph_and_missing_cost_rejected(self):
        with self.assertRaises(ValueError):Operations({'a':['b'],'b':['a']},{'a':1,'b':1})
        with self.assertRaises(ValueError):Operations({'a':[]},{})
    def test_normal_pure_leaf_still_completes_all(self):
        tree=DependencyTree(self.g,['geometry','overlap'],['normal']).fit([[0,0],[1,1]],[0,0])
        pred,cost,path,done=tree.predict_row(np.array([0.,0.]))
        self.assertEqual(pred,'normal');self.assertEqual(cost,112)
        self.assertTrue(tree.required<=done)
        self.assertEqual(path[-1]['stage'],'mandatory_normal_completion')
    def test_attack_can_exit_without_computing_anything(self):
        tree=DependencyTree(self.g,['geometry'],['attack']).fit([[0],[1]],[0,0])
        self.assertEqual(tree.predict_row(np.array([0.]))[1],0)
    def test_missingness_is_not_a_free_feature(self):
        tree=DependencyTree(self.g,['geometry'],['attack','normal'],lam=0,min_leaf=2,max_depth=2).fit(
            [[np.nan],[np.nan],[np.nan],[0],[0],[0]], [0,0,0,1,1,1])
        pred,cost,path,done=tree.predict_row(np.array([np.nan]))
        self.assertEqual(pred,'attack');self.assertEqual(cost,102)
        self.assertIn('ocr',done)
    def test_two_outputs_share_one_operation(self):
        self.assertEqual(self.g.cost(self.g.plan(['geometry','geometry'])),102)
    def test_positive_cost_changes_feature_choice(self):
        g=Operations({'expensive':[],'cheap':[]},{'expensive':100,'cheap':1})
        X=np.array([[0,0],[0,0],[1,1],[1,1]],float);y=np.array([0,0,1,1])
        # No normal class, so this isolates acquisition cost from completion.
        t=DependencyTree(g,['expensive','cheap'],['a','b'],lam=.1,min_leaf=2,lookahead=0).fit(X,y)
        self.assertEqual(t.root['operation'],'cheap')

if __name__=='__main__':unittest.main()
