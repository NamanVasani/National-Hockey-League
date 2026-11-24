"""Compare legal point decisions for one unchanged NHL score distribution."""
import hashlib
import json
from pathlib import Path

import numpy as np

from goal_performance import metrics
from nhl_goal_decisions import goal_decisions
from update_data import PROJECT_DIR, atomic_json


def main():
    source = PROJECT_DIR/'data/research/nhl_plateau_final/validation-predictions.json'
    saved = json.loads(source.read_text()); output = PROJECT_DIR/'data/research/nhl_decisions'
    output.mkdir(parents=True,exist_ok=True,mode=0o700)
    if (output/'results.json').exists():raise ValueError('Do not overwrite an evaluated decision study.')
    atomic_json({'choices':['exact_mode','minimum_absolute_error','minimum_squared_error'],
        'model_changes':False,'probability_changes':False,'activation':False,
        'purpose':'Descriptive comparison of standard Bayes decisions on previously inspected historical periods.'},output/'experiment-spec.json')
    result = {}
    for period,games,rates in (('validation',saved['games'],saved['rates']['incumbent']),
                                ('later_historical_test',saved['later_games'],saved['later_rates']['incumbent'])):
        actual = np.asarray([game['actual'] for game in games]); predictions = [goal_decisions(rate) for rate in rates]
        result[period] = {}
        for name in predictions[0]:
            points = np.asarray([row[name] for row in predictions])
            result[period][name] = {**metrics(actual,points,1),
                'three_two_pair_rate':float(np.isin(points,[2,3]).all(axis=1).mean()),
                'four_plus_team_prediction_rate':float((points>=4).mean()),
                'different_from_mode_games':int((points!=np.asarray([row['exact_mode'] for row in predictions])).any(axis=1).sum())}
    result.update({'activated':False,'probabilities_unchanged':True,
        'source_sha256':hashlib.sha256(source.read_bytes()).hexdigest(),
        'code_sha256':hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        'decision_code_sha256':hashlib.sha256(Path(__file__).with_name('nhl_goal_decisions.py').read_bytes()).hexdigest(),
        'limits':['All decisions use the same uncalibrated independent-Poisson distribution.',
            'Expected-error optimality is under that model, not a guarantee of smaller actual errors.',
            'Historical periods have been inspected; no new blind trial or change to frozen picks.']})
    atomic_json(result,output/'results.json'); print(json.dumps(result,indent=2))


if __name__=='__main__':main()
