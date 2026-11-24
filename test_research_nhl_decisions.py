"""Legal Bayes decisions minimize the declared risk on the unchanged distribution."""
from unittest import TestCase, main

import numpy as np

from nhl_distribution import probability_grid
from research_nhl_decisions import goal_decisions


class DecisionChecks(TestCase):
    def test_decisions_are_legal_and_minimize_their_own_declared_loss(self):
        for rates in ([3.87,2.63],[3.2,3.1],[7.5,1.2],[0.,0.]):
            decisions=goal_decisions(rates); home,away,mass,_=probability_grid(rates)
            for name,pair in decisions.items():
                self.assertNotEqual(pair[0],pair[1]); self.assertGreaterEqual(min(pair),0)
                if name=='exact_mode':
                    self.assertAlmostEqual(mass[home==pair[0]][:,away==pair[1]].item(),mass.max())
                else:
                    power=1 if name=='minimum_absolute_error' else 2
                    def risk(point):return float((((abs(home[:,None]-point[0])**power)+(abs(away[None,:]-point[1])**power))*mass).sum())
                    actual_risk=risk(pair)
                    for h in home:
                        for a in away:
                            if h!=a:self.assertLessEqual(actual_risk,risk([h,a])+1e-10)
        self.assertEqual(goal_decisions([3.87,2.63])['exact_mode'],[3,2])
        self.assertEqual(goal_decisions([3.87,2.63])['minimum_absolute_error'],[4,2])


if __name__=='__main__':main()
