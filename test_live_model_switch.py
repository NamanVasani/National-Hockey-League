"""24 Dec 2026 live switches: goal model v2 in the pipeline state, and the NEW winner model (adaptive_v1)."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'deploy'))
import adopt_adaptive_win_model as adopt  # noqa: E402
import enable_goal_model_v2 as goal_switch  # noqa: E402
import nhl_goal_model  # noqa: E402
import nhl_goal_model_v2  # noqa: E402
import nhl_win_adaptive as wa  # noqa: E402
from nhl_context_features import base_version, uses_context  # noqa: E402
from nhl_fixed_pair import fingerprints  # noqa: E402
from nhl_fixed_pair_repin import repin  # noqa: E402


def write_config(path, config):
    data = json.dumps(config, indent=1).encode()
    path.write_bytes(data)
    path.with_name(path.name + '.sha256').write_text(hashlib.sha256(data).hexdigest())


class GoalModelSwitch(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / 'fixed-pair.json'
        self.v1 = {'release': goal_switch.REVIEWED_RELEASE, 'goal_model': nhl_goal_model.POLICY,
                   'code_sha256': fingerprints(), 'model_sha256': 'x'}
        write_config(self.path, self.v1)

    def tearDown(self):
        self.folder.cleanup()

    def config(self):
        return json.loads(self.path.read_bytes())

    def test_enable_is_pinned_deterministic_and_keeps_a_rollback_copy(self):
        self.assertEqual(goal_switch.enable(self.path), 'enabled')
        config = self.config()
        self.assertEqual(config['goal_model'], nhl_goal_model_v2.POLICY)
        self.assertEqual(config['goal_half_life_days'], 90.0)
        self.assertEqual(config['previous_release'], goal_switch.REVIEWED_RELEASE)
        self.assertEqual(config['release'], goal_switch.v2_release(goal_switch.REVIEWED_RELEASE))
        self.assertNotEqual(config['release'], goal_switch.REVIEWED_RELEASE)
        # Pinned to today's code: the re-pin step in actions_job never withholds a goal pick after the switch.
        self.assertEqual(repin(self.path), 'current')
        backup = self.path.with_name(goal_switch.BACKUP)
        self.assertEqual(json.loads(backup.read_bytes()), self.v1)
        self.assertEqual(backup.with_name(backup.name + '.sha256').read_text(),
                         hashlib.sha256(backup.read_bytes()).hexdigest())
        # Kept inside the pipeline state (deploy/slim_rules.json includes goals/*.json and goals/*.json.sha256).
        self.assertTrue(backup.name.endswith('.json'))
        self.assertEqual(goal_switch.enable(self.path), 'already_v2')

    def test_old_config_pushed_back_by_a_concurrent_run_lands_on_the_same_release(self):
        goal_switch.enable(self.path)
        first = self.config()['release']
        write_config(self.path, self.v1)  # an older run pushed the v1 state back
        self.assertEqual(goal_switch.enable(self.path), 'enabled')
        self.assertEqual(self.config()['release'], first)

    def test_unreviewed_or_tampered_configs_are_left_alone(self):
        write_config(self.path, {**self.v1, 'release': 'something-else'})
        before = self.path.read_bytes()
        self.assertEqual(goal_switch.enable(self.path), 'not_reviewed')
        self.assertEqual(self.path.read_bytes(), before)
        self.path.write_bytes(before + b' ')
        self.assertEqual(goal_switch.enable(self.path), 'checksum_mismatch')
        self.assertEqual(goal_switch.enable(Path(self.folder.name) / 'missing.json'), 'absent')

    def test_rollback_restores_the_old_release_without_withholding(self):
        self.assertEqual(goal_switch.rollback(self.path), 'not_v2')
        goal_switch.enable(self.path)
        self.assertEqual(goal_switch.rollback(self.path), 'rolled_back')
        config = self.config()
        self.assertEqual(config['release'], goal_switch.REVIEWED_RELEASE)
        self.assertEqual(config['goal_model'], nhl_goal_model.POLICY)
        self.assertEqual(repin(self.path), 'current')

    def test_pipeline_step_uses_the_rollback_variable(self):
        import actions_job
        with mock.patch.object(goal_switch, 'enable', return_value='enabled') as on, \
                mock.patch.object(goal_switch, 'rollback', return_value='rolled_back') as off:
            with mock.patch.dict(os.environ, {'ICEEDGE_GOAL_MODEL': ''}):
                self.assertEqual(actions_job.goal_model_switch(), 'enabled')
            with mock.patch.dict(os.environ, {'ICEEDGE_GOAL_MODEL': 'v1'}):
                self.assertEqual(actions_job.goal_model_switch(), 'rolled_back')
        self.assertEqual((on.call_count, off.call_count), (1, 1))

    def test_pipeline_order(self):
        source = (ROOT / 'deploy' / 'actions_job.py').read_text()
        self.assertLess(source.index("step('goal_model_switch'"), source.index("step('fixed_pair_repin'"))
        self.assertLess(source.index("step('winner_model_switch'"), source.index('service = build_service()'))
        self.assertLess(source.index("actions_state.pull"), source.index("step('winner_model_switch'"))


def synthetic(n_games=240, seed=3):
    """Three short seasons, 6 teams, with every column the adaptive inputs read."""
    rng = np.random.default_rng(seed)
    games, teams = [], []
    for i in range(n_games):
        if i % 3 == 0:  # three games a day, each team at most once a day (as in the NHL)
            order = [int(x) for x in rng.permutation(range(1, 7))]
        home, away = order[2 * (i % 3)], order[2 * (i % 3) + 1]
        hg, ag = (int(x) for x in rng.integers(0, 6, 2))
        if hg == ag:
            hg += 1
        season = 20192020 + 10001 * (i // 80)
        when = pd.Timestamp(f'{season // 10000}-10-05 23:00', tz='UTC') + pd.Timedelta(days=(i % 80) // 3, hours=i % 3)
        games.append({'game_id': 5000 + i, 'season': season, 'date_time_GMT': when, 'home_team_id': home,
                      'away_team_id': away, 'home_goals': hg, 'away_goals': ag})
        for team, side, g, ga in ((home, 'home', hg, ag), (away, 'away', ag, hg)):
            teams.append({'game_id': 5000 + i, 'team_id': team, 'HoA': side, 'won': g > ga, 'goals': g,
                          'shots': int(rng.integers(20, 40)), 'powerPlayGoals': int(rng.integers(0, 2)),
                          'powerPlayOpportunities': int(rng.integers(0, 5)), 'date_time_GMT': when})
    return pd.DataFrame(games), pd.DataFrame(teams)


def training(game, teams):
    rows = game[['game_id', 'date_time_GMT', 'home_team_id', 'away_team_id', 'season']].copy()
    rows.attrs['feature_version'] = 'tie_aware_elo_v2+context_v1'
    return wa.add_adaptive_inputs(rows, game, teams).set_index('game_id')


class WinnerAdaptiveInputs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.game, cls.teams = synthetic()
        cls.full = training(cls.game, cls.teams)

    def test_versions(self):
        version = self.full.attrs['feature_version']
        self.assertEqual(version, 'tie_aware_elo_v2+context_v1+adaptive_v1')
        self.assertTrue(wa.uses_adaptive(version) and uses_context(version))
        self.assertEqual(base_version(version), 'tie_aware_elo_v2')
        self.assertFalse(wa.uses_adaptive('tie_aware_elo_v2+context_v1'))
        self.assertEqual(wa.with_adaptive(version), version)

    def test_serving_equals_training_from_earlier_days_only(self):
        checked = 0
        days = pd.to_datetime(self.game.date_time_GMT).dt.tz_convert('America/New_York').dt.date
        for row, day in zip(self.game.itertuples(), days):
            if row.Index < 20 or row.Index % 3:
                continue
            history = self.game[days < day]
            serving = wa.AdaptiveServing(history, self.teams[self.teams.game_id.isin(set(history.game_id))])
            served = serving.row(row.home_team_id, row.away_team_id, row.date_time_GMT, season=row.season)
            for column in wa.ALL_COLUMNS + [wa.SEASON_KEY]:
                self.assertAlmostEqual(served[column], float(self.full.loc[row.game_id, column]), places=9,
                                       msg=f'{row.game_id} {column}')
            checked += 1
        self.assertGreater(checked, 60)

    def test_full_history_serves_a_past_date_without_later_games(self):
        serving = wa.AdaptiveServing(self.game, self.teams)
        row = self.game.iloc[130]
        served = serving.row(row.home_team_id, row.away_team_id, row.date_time_GMT, season=row.season)
        for column in wa.ALL_COLUMNS:
            self.assertAlmostEqual(served[column], float(self.full.loc[row.game_id, column]), places=9, msg=column)

    def test_a_result_never_changes_that_game_or_earlier_inputs(self):
        target = 5150
        game, teams = self.game.copy(), self.teams.copy()
        game.loc[game.game_id == target, ['home_goals', 'away_goals']] = [9, 0]
        teams.loc[teams.game_id == target, ['goals', 'shots', 'powerPlayGoals']] = [[9, 60, 4], [0, 5, 0]]
        teams.loc[teams.game_id == target, 'won'] = [True, False]
        changed = training(game, teams)
        upto = self.full.index[self.full.index <= target]
        pd.testing.assert_frame_equal(self.full.loc[upto, wa.ALL_COLUMNS], changed.loc[upto, wa.ALL_COLUMNS])
        self.assertFalse(np.allclose(self.full[wa.ALL_COLUMNS].to_numpy(), changed[wa.ALL_COLUMNS].to_numpy()))

    def test_future_game_and_new_season(self):
        serving = wa.AdaptiveServing(self.game, self.teams)
        values = serving.row(1, 2, pd.Timestamp('2030-10-10 23:00', tz='UTC'))
        self.assertEqual(values[wa.SEASON_KEY], 2030.0)
        self.assertEqual(values['diff_gd_ewm_season'], 0.0)  # no game yet in that season
        self.assertTrue(all(np.isfinite(v) for v in values.values()))


class SeasonWeights(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(0)
        self.X = pd.DataFrame({'a': rng.normal(size=400), 'b': rng.normal(size=400),
                               wa.SEASON_KEY: np.repeat([2020., 2021., 2022., 2023.], 100)})
        self.y = (self.X.a + rng.normal(size=400) > 0).astype(int)

    def test_matches_research_weighting_and_season_is_not_an_input(self):
        model = wa.SeasonWeightedLogistic().fit(self.X, self.y)
        weight = np.power(.5, (2023 - self.X[wa.SEASON_KEY].to_numpy()) / 4.0)
        reference = make_pipeline(StandardScaler(), LogisticRegression(C=0.03, max_iter=3000)).fit(
            self.X[['a', 'b']], self.y, logisticregression__sample_weight=weight)
        np.testing.assert_allclose(model.predict_proba(self.X)[:, 1], reference.predict_proba(self.X[['a', 'b']])[:, 1])
        shifted = self.X.assign(**{wa.SEASON_KEY: self.X[wa.SEASON_KEY] + 5})
        np.testing.assert_allclose(model.predict_proba(shifted), model.predict_proba(self.X))

    def test_season_key_must_be_last(self):
        with self.assertRaises(ValueError):
            wa.SeasonWeightedLogistic().fit(self.X[[wa.SEASON_KEY, 'a', 'b']], self.y)

    def test_model_inputs_put_the_key_last(self):
        import NHL
        frame = pd.DataFrame({c: [0.1, 0.2] for c in ['home_roll_' + s for s in NHL.BASE_STATS] +
                              ['away_roll_' + s for s in NHL.BASE_STATS] +
                              [f'{side}_{c}' for side in ('home', 'away') for c in
                               ('season_win_pct', 'roll_save_pct', 'roll_even_save_pct', 'days_rest', 'pregame_elo')]
                              + wa.ALL_COLUMNS + [wa.SEASON_KEY]})
        frame.attrs['feature_version'] = 'tie_aware_elo_v2+adaptive_v1'
        _, columns = NHL.model_inputs(frame)
        self.assertEqual(columns[-len(wa.ALL_COLUMNS) - 1:], wa.ALL_COLUMNS + [wa.SEASON_KEY])


class WinnerSwitchGuards(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.project = Path(self.folder.name)
        (self.project / 'data/releases/new').mkdir(parents=True)
        (self.project / 'data/releases/rollback-pre-adaptive').mkdir(parents=True)
        (self.project / 'data/releases/rollback-pre-adaptive/nhl_model_final.joblib').write_bytes(b'x')
        self.pointer = self.project / 'data/active_model.json'
        self.pointer.write_text(json.dumps({'data_dir': 'data/releases/new', 'model': 'data/releases/new/m.joblib',
                                            'previous_data_dir': 'data/releases/new',
                                            'previous_model': 'data/releases/new/m.joblib'}))
        (self.project / 'data/winner_rollback.json').write_text(json.dumps({
            'data_dir': 'data/releases/rollback-pre-adaptive',
            'model': 'data/releases/rollback-pre-adaptive/nhl_model_final.joblib'}))

    def tearDown(self):
        self.folder.cleanup()

    def test_rollback_then_never_readopted(self):
        self.assertEqual(adopt.rollback(self.project), 'rolled_back')
        pointer = json.loads(self.pointer.read_text())
        self.assertEqual(pointer['data_dir'], 'data/releases/rollback-pre-adaptive')
        self.assertEqual(pointer['previous_data_dir'], 'data/releases/new')
        self.assertEqual(adopt.rollback(self.project), 'already_previous')
        self.assertEqual(adopt.switch(self.project), 'already_decided')

    def test_rollback_copy_ships_in_state_and_is_never_pruned(self):
        import slim
        from app import prune_releases
        self.assertIn('releases/rollback-pre-adaptive', slim.release_folders(self.project / 'data'))
        rules = json.loads(slim.RULES.read_text())
        self.assertIn('winner_rollback.json', rules['include'])
        self.assertIn('winner_switch.json', rules['include'])
        prune_releases(self.project / 'data/releases', keep=set(), limit=0)
        self.assertTrue((self.project / 'data/releases/rollback-pre-adaptive').is_dir())

    def test_pipeline_step_uses_the_rollback_variable(self):
        import actions_job
        with mock.patch.object(adopt, 'switch', return_value='adopted') as on, \
                mock.patch.object(adopt, 'rollback', return_value='rolled_back') as off:
            with mock.patch.dict(os.environ, {'ICEEDGE_WINNER_MODEL': ''}):
                self.assertEqual(actions_job.winner_model_switch(), 'adopted')
            with mock.patch.dict(os.environ, {'ICEEDGE_WINNER_MODEL': 'previous'}):
                self.assertEqual(actions_job.winner_model_switch(), 'rolled_back')
        self.assertEqual((on.call_count, off.call_count), (1, 1))


if __name__ == '__main__':
    unittest.main()
