from unittest import TestCase
from research_nhl_combined_models import select


class SelectionChecks(TestCase):
    def test_combined_winner_never_bypasses_the_five_guards(self):
        baseline = {'mae': 1.4, 'poisson_deviance': 1., 'five_plus_brier': .15,
                    'joint_log_loss': 3.7, 'exact_match_accuracy': .07, 'combined_accuracy': .16}
        reports = {'incumbent:mode': baseline,
                   'higher_success:combined': {**baseline, 'mae': 1.5, 'combined_accuracy': .3},
                   'safe:mode': {**baseline, 'combined_accuracy': .18}}
        best, eligible, guards = select(reports)
        self.assertEqual(best, 'higher_success:combined')
        self.assertEqual(eligible, 'safe:mode')
        self.assertFalse(guards[best]['accepted'])
        self.assertEqual(len(guards[best]['checks']), 5)
