"""Joint-score correction math and strict earlier-season fitting boundaries."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from unittest import TestCase, main
import numpy as np
from sklearn.dummy import DummyRegressor

from goal_performance import nhl_joint_probabilities
from nhl_joint_calibration import JointCalibration, evaluate
from nhl_test_fixtures import match


class JointCalibrationChecks(TestCase):
    def test_zero_adjustment_matches_existing_probabilities_and_keeps_unbounded_support(self):
        rates = np.array([[3.2, 2.9], [4., 2.], [3., 3.]])
        actual = np.array([[3, 2], [4, 2], [50, 49]])
        details = JointCalibration().details(rates, actual)
        np.testing.assert_allclose(details['actual_probability'], nhl_joint_probabilities(rates, actual), rtol=1e-7)
        self.assertGreater(details['actual_probability'][-1], 0)
        self.assertLessEqual(details['omitted_probability_bound'], 1e-8)
        self.assertTrue((details['point'][:, 0] != details['point'][:, 1]).all())

    def test_fit_learns_patterns_without_changing_input_rates(self):
        rates = np.tile([3., 3.], (120, 1)); before = rates.copy()
        actual = np.tile([3, 2], (120, 1))
        baseline = JointCalibration().details(rates, actual)['actual_probability'].mean()
        fitted = JointCalibration().fit(rates, actual)
        self.assertGreater(fitted.details(rates, actual)['actual_probability'].mean(), baseline)
        np.testing.assert_equal(rates, before)
        self.assertTrue(np.isfinite(fitted.coefficients).all())
        with self.assertRaises(ValueError):
            fitted.fit(rates, np.tile([3, 3], (120, 1)))

    def test_later_test_outcomes_cannot_select_the_joint_model(self):
        games = []
        for year in range(2013, 2022):
            for i in range(160):
                day = datetime(year, 9, 1, 12, tzinfo=timezone.utc) + timedelta(days=i)
                games.append({**match(), 'game_id': str(len(games)), 'home': 'a', 'away': 'b',
                    'season': year*10001+1, 'start_time_utc': day.isoformat(), 'game_date': day.date().isoformat(),
                    'home_score': 3+i%2, 'away_score': 2})
        original = evaluate(games, DummyRegressor())
        changed = deepcopy(games)
        for game in changed:
            if game['season'] == original['test_season']:
                game.update(home_score=20, away_score=10)
        later = evaluate(changed, DummyRegressor())
        self.assertEqual(original['validation'], later['validation'])
        self.assertEqual(original['checks'], later['checks'])
        self.assertEqual(original['selected'], later['selected'])
        self.assertNotEqual(original['test'], later['test'])
        self.assertFalse(original['activated'])


class DispersionTests(TestCase):
    def test_penalty_gradient_matches_independent_finite_differences(self):
        from research_nhl_dispersion import JointCalibration
        from unittest.mock import patch
        from scipy.optimize import check_grad, minimize as original
        def checked(objective, initial, **kwargs):
            point=np.full(9,.1)
            self.assertLess(check_grad(lambda x:objective(x)[0],lambda x:objective(x)[1],point),1e-5)
            return original(objective,initial,**kwargs)
        with patch('research_nhl_dispersion.minimize',side_effect=checked):
            fitted=JointCalibration(dispersion_strength=2.).fit(np.array([[3.,2.],[2.,4.],[4.,2.]]),np.array([[5.,1.],[2.,5.],[4.,2.]]))
        self.assertTrue(np.isfinite(fitted.coefficients).all())

    def test_dispersion_is_opt_in_and_rejects_invalid_strength(self):
        from research_nhl_dispersion import JointCalibration
        self.assertEqual(JointCalibration().dispersion_strength,0.)
        for value in (-1.,float('nan'),float('inf')):
            with self.assertRaises(ValueError):JointCalibration(dispersion_strength=value)

    def test_research_zero_strength_matches_frozen_inference(self):
        from research_nhl_dispersion import JointCalibration as ResearchCalibration
        rates = np.array([[3., 2.], [2., 4.], [4., 2.]])
        actual = np.array([[5., 1.], [2., 5.], [4., 2.]])
        frozen, research = JointCalibration().fit(rates, actual), ResearchCalibration().fit(rates, actual)
        np.testing.assert_allclose(frozen.coefficients, research.coefficients, atol=1e-12)
        for key, value in frozen.details(rates, actual).items():
            np.testing.assert_allclose(value, research.details(rates, actual)[key], atol=1e-12)


if __name__ == '__main__':
    main()
