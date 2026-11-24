"""Research-only dispersion experiment; keep the checksum-pinned inference module unchanged."""
from datetime import datetime, timezone
import json

import numpy as np
from scipy.optimize import minimize
from scipy.special import logsumexp
from scipy.stats import poisson
from threadpoolctl import threadpool_limits

from goal_features import MIN_SAMPLES, score_day, score_features
from goal_performance import metrics, nhl_rate_metrics
from goal_prediction import GoalPrediction, eligible
from research_goal_prediction import candidates, fit_predict
from update_data import PROJECT_DIR, atomic_json, current_season

PATTERNS = ['one_goal_margin', 'two_goal_margin', 'shutout', 'total_at_most_four', 'total_at_least_seven', 'home_win']


def patterns(scores):
    home, away = np.asarray(scores).T
    return np.column_stack((abs(home-away) == 1, abs(home-away) == 2, (home == 0) | (away == 0),
                            home+away <= 4, home+away >= 7, home > away)).astype(float)


def context(rates):
    difference = np.tanh((rates[:, 0]-rates[:, 1])/2)
    return np.column_stack((difference, abs(difference), np.tanh((rates.sum(axis=1)-6)/3)))


class JointCalibration:
    def __init__(self, alpha=.01, dispersion_strength=0.):
        if not np.isfinite(dispersion_strength) or dispersion_strength < 0:
            raise ValueError('Dispersion strength must be finite and non-negative.')
        self.alpha = alpha
        self.dispersion_strength = dispersion_strength
        self.coefficients = np.zeros(9)

    def grid(self, rates):
        rates = np.asarray(rates, dtype=float)
        if (rates.ndim != 2 or rates.shape[1] != 2 or not len(rates) or not np.isfinite(rates).all()
                or (rates < 0).any() or rates.max() > 100):
            raise ValueError('Joint calibration requires finite, supported non-negative rates.')
        rates = np.maximum(rates, 1e-8)
        limit = max(15, int(poisson.ppf(1-1e-12, rates.max())))
        while True:
            if limit > 250:
                raise ValueError('Joint grid is too large; no score ceiling is applied to the underlying distribution.')
            home, away = np.meshgrid(np.arange(limit+1), np.arange(limit+1), indexing='ij')
            scores = np.column_stack((home[home != away], away[home != away]))
            base = poisson.logpmf(scores[None, :, :], rates[:, None, :]).sum(axis=2)
            legal_mass = np.exp(logsumexp(base, axis=1))
            bound = poisson.sf(limit, rates).sum(axis=1) / legal_mass
            # Every adjustment feature is bounded by one, so tail mass stays controlled.
            omitted = bound * np.exp(2*abs(self.coefficients).sum())
            if omitted.max() <= 1e-8:
                return rates, scores, base, float(omitted.max())
            limit += 5

    def fit(self, rates, actual):
        rates, actual = np.asarray(rates, dtype=float), np.asarray(actual, dtype=float)
        nhl_rate_metrics(actual, rates)
        if (actual[:, 0] == actual[:, 1]).any():
            raise ValueError('Modern NHL final scores cannot be tied.')
        for _ in range(3):
            rates, scores, base, _ = self.grid(rates)
            features, observed, covariates = patterns(scores), patterns(actual), context(rates)
            selected = [5, 1, 4]
            actual_base = poisson.logpmf(actual, rates).sum(axis=1)
            def objective(coefficients):
                adjustment = features @ coefficients[:6] + (covariates * coefficients[6:]) @ features[:, selected].T
                logits = base + adjustment
                normalizer = logsumexp(logits, axis=1)
                probabilities = np.exp(logits-normalizer[:, None])
                expected = probabilities @ features
                actual_adjustment = observed @ coefficients[:6] + (covariates * observed[:, selected]) @ coefficients[6:]
                loss = np.mean(normalizer-actual_base-actual_adjustment) + .5*self.alpha*np.square(coefficients).sum()
                gradient = np.r_[(expected-observed).mean(axis=0),
                                  ((expected[:, selected]-observed[:, selected])*covariates).mean(axis=0)]
                if self.dispersion_strength:
                    # Match training margin frequencies, never a uniform or test-derived target.
                    mismatch=expected[:, :2].mean(axis=0)-observed[:, :2].mean(axis=0)
                    loss += self.dispersion_strength*np.square(mismatch).sum()
                    weighted=probabilities*(features[:, :2]@mismatch)[None, :]
                    center=expected[:, :2]@mismatch
                    correction=np.r_[(weighted@features-center[:, None]*expected).mean(axis=0),
                        ((weighted@features[:, selected]-center[:, None]*expected[:, selected])*covariates).mean(axis=0)]
                    gradient += 2*self.dispersion_strength*correction
                return float(loss), gradient + self.alpha*coefficients
            result = minimize(objective, self.coefficients, jac=True, method='L-BFGS-B',
                              bounds=[(-3., 3.)]*9, options={'maxiter': 200, 'ftol': 1e-10})
            if not result.success or not np.isfinite(result.x).all():
                raise ValueError('Joint calibration did not converge.')
            self.coefficients = result.x
            if self.grid(rates)[1].max() == scores.max():
                return self
        raise ValueError('Joint calibration needs a larger integration grid.')

    def details(self, rates, actual):
        rates, actual = np.asarray(rates, dtype=float), np.asarray(actual, dtype=float)
        nhl_rate_metrics(actual, rates)
        if (actual[:, 0] == actual[:, 1]).any():
            raise ValueError('Modern NHL final scores cannot be tied.')
        rates, scores, base, omitted = self.grid(rates)
        features, covariates = patterns(scores), context(rates)
        adjustment = features @ self.coefficients[:6] + (covariates*self.coefficients[6:]) @ features[:, [5, 1, 4]].T
        logits = base + adjustment
        normalizer = logsumexp(logits, axis=1)
        mass = np.exp(logits-normalizer[:, None])
        observed = patterns(actual)
        actual_adjustment = observed @ self.coefficients[:6] + (covariates*observed[:, [5, 1, 4]]) @ self.coefficients[6:]
        probability = np.exp(poisson.logpmf(actual, rates).sum(axis=1) + actual_adjustment-normalizer)
        return {'point': scores[mass.argmax(axis=1)], 'mean': mass @ scores,
                'five_plus': mass @ (scores >= 5).astype(float), 'actual_probability': probability,
                'point_probability': mass.max(axis=1), 'omitted_probability_bound': omitted}


def summarize(actual, details):
    point, mean = np.concatenate([item['point'] for item in details]), np.concatenate([item['mean'] for item in details])
    five = np.concatenate([item['five_plus'] for item in details])
    probability = np.concatenate([item['actual_probability'] for item in details])
    result = metrics(actual, point, 1)
    result.update(nhl_rate_metrics(actual, mean))
    result['five_plus_brier'] = float(np.mean((five-(actual >= 5))**2))
    result['joint_log_loss'] = float(-np.log(np.maximum(probability, np.finfo(float).tiny)).mean())
    result['three_two_pair_rate'] = float(np.isin(point, [2, 3]).all(axis=1).mean())
    return result


def evaluate(games, incumbent, dispersion_strength=0.):
    values, actual, games, _ = score_features(eligible(games), 'nhl')
    seasons = np.array([game['season'] for game in games])
    days = np.array([score_day(game, 'nhl').isoformat() for game in games], dtype='datetime64[D]')
    supported = (values[:, 3] >= MIN_SAMPLES) & (values[:, 7] >= MIN_SAMPLES)
    complete = sorted(season for season in set(seasons[supported]) if season < current_season())
    if len(complete) < 7:
        raise ValueError('Need seven completed seasons for prior out-of-fold calibration and later evaluation.')
    validation_seasons, test_season = complete[-4:-1], complete[-1]
    spec = candidates(incumbent)['incumbent']
    cache = {}
    def forecast(season):
        if season not in cache:
            mask = supported & (seasons == season)
            cache[season] = fit_predict(spec, values, actual, days, supported & (seasons < season), mask)
        return cache[season]
    reference, corrected, targets, validation_days, folds = [], [], [], [], []
    with threadpool_limits(limits=1):
        for season in validation_seasons:
            earlier = [item for item in complete if item < season][-3:]
            calibration = JointCalibration(dispersion_strength=dispersion_strength).fit(np.concatenate([forecast(item) for item in earlier]),
                np.concatenate([actual[supported & (seasons == item)] for item in earlier]))
            mask = supported & (seasons == season)
            reference.append(JointCalibration().details(forecast(season), actual[mask]))
            corrected.append(calibration.details(forecast(season), actual[mask]))
            targets.append(actual[mask]); validation_days.append(days[mask])
            folds.append({'season': int(season), 'calibration_seasons': [int(item) for item in earlier],
                          'coefficients': calibration.coefficients.tolist()})
        outcomes = np.concatenate(targets)
        validation = {'incumbent_joint': summarize(outcomes, reference), 'learned_joint': summarize(outcomes, corrected)}
        checks = {key: validation['learned_joint'][key] <= validation['incumbent_joint'][key]
                  for key in ('mae', 'poisson_deviance', 'five_plus_brier', 'joint_log_loss')}
        checks['exact_match_accuracy'] = validation['learned_joint']['exact_match_accuracy'] >= validation['incumbent_joint']['exact_match_accuracy']
        # Decision precedes evaluation of the later historical test.
        selected = 'learned_joint' if all(checks.values()) else 'incumbent_joint'
        earlier = [item for item in complete if item < test_season][-3:]
        calibration = JointCalibration(dispersion_strength=dispersion_strength).fit(np.concatenate([forecast(item) for item in earlier]),
            np.concatenate([actual[supported & (seasons == item)] for item in earlier]))
        mask = supported & (seasons == test_season)
        test = {'incumbent_joint': summarize(actual[mask], [JointCalibration().details(forecast(test_season), actual[mask])]),
                'learned_joint': summarize(actual[mask], [calibration.details(forecast(test_season), actual[mask])])}
    return {'created_at': datetime.now(timezone.utc).isoformat(), 'alpha': .01, 'patterns': PATTERNS,
            'folds': folds, 'validation': validation, 'checks': checks, 'selected': selected,
            'test_season': int(test_season), 'test': test, 'test_used_for_selection': False, 'activated': False,
            'note': 'Each correction uses predictions generated out of fold on three earlier seasons. '
                    'These historical periods have been revisited. No empirical calibration or future accuracy '
                    'claim is made for the live website. Score support remains unbounded; integration tails are controlled.'}


if __name__ == '__main__':
    service = GoalPrediction(); manifest = service.directory('nhl', 'nhl') / 'active.json'; before = manifest.read_bytes()
    model, metadata, history, _ = service.load('nhl', 'nhl')
    result = evaluate(history, model['pregame'])
    result['source_release'] = metadata['version']
    if manifest.read_bytes() != before:
        raise RuntimeError('Source model changed during joint calibration research.')
    atomic_json(result, PROJECT_DIR / 'data/evaluations/nhl_dispersion_calibration.json')
    print(json.dumps(result, indent=2))
