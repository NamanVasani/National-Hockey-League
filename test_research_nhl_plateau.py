"""Nested temporal boundaries, legal moneylines and prior-only NHL context."""
from copy import deepcopy
from datetime import datetime,timedelta,timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,main
from unittest.mock import patch

import numpy as np
import pandas as pd
from sklearn.dummy import DummyRegressor

from nhl_distribution import probability_grid
from research_nhl_plateau import (home_win_probability,win_metrics,season_masks,feature_data,benchmark,market_comparison,
                                  validate_forward_xg)


class PlateauChecks(TestCase):
    def test_full_game_win_probability_matches_normalized_legal_score_distribution(self):
        for rates in ([3.2,2.9],[0.,0.],[8.,2.],[2.,8.]):
            home,away,mass,_=probability_grid(rates)
            probability=home_win_probability([rates])[0]
            self.assertAlmostEqual(probability,float(mass[home[:,None]>away[None,:]].sum()),places=7)
        self.assertAlmostEqual(home_win_probability([[0,0]])[0],.5,places=7)
        metrics=win_metrics([[3,2],[2,3]],[.75,.25])
        self.assertAlmostEqual(metrics['win_brier'],.0625)
        self.assertAlmostEqual(metrics['win_log_loss'],-np.log(.75))
        self.assertEqual(metrics['win_auc'],1.)
        self.assertFalse(metrics['calibration_verified'])
        for scores,probability in (([[3,3]],[.5]),([[3.5,2]],[.5]),([[3,2]],[1.1])):
            with self.assertRaises(ValueError):win_metrics(scores,probability)

    def test_season_windows_are_exactly_three_prior_seasons(self):
        seasons=np.repeat([year*10001+1 for year in range(2015,2021)],120)
        days=np.array([f'{season//10000}-10-01' for season in seasons],dtype='datetime64[D]')
        training,testing=season_masks(seasons,days,np.ones(len(seasons),dtype=bool),20202021)
        self.assertEqual(set(seasons[training]),{20172018,20182019,20192020})
        self.assertEqual(set(seasons[testing]),{20202021})
        with self.assertRaises(ValueError):season_masks(seasons,days,np.ones(len(seasons),dtype=bool),20162017)

    def test_shot_model_versions_and_counts_are_verified_before_feature_use(self):
        frame=pd.DataFrame([{'season':20222023,'shot_model_sha256':'a'*64,'attempts':40}])
        provenance={'forward_trained':True,'model_versions':{'20222023':{
            'trained_through_season':20212022,'artifact_sha256':'a'*64}}}
        validate_forward_xg(frame,provenance)
        for change in ({'shot_model_sha256':'b'*64},{'attempts':-1},{'attempts':3.5}):
            altered=frame.copy()
            for key,value in change.items():altered[key]=pd.Series([value])
            with self.assertRaises(ValueError):validate_forward_xg(altered,provenance)
        changed=deepcopy(provenance);changed['model_versions']['20222023']['trained_through_season']=20222023
        with self.assertRaises(ValueError):validate_forward_xg(frame,changed)

    def test_current_or_future_performance_cannot_change_pregame_context(self):
        games=[];rows=[];quality=[]
        for index in range(45):
            day=(datetime(2021,9,1,tzinfo=timezone.utc)+timedelta(days=index)).date().isoformat()
            game_id=str(2021020001+index)
            games.append({'game_id':game_id,'game_date':day,'start_time_utc':day+'T12:00:00Z',
                'state':'OFF','home':'A','away':'B','home_score':3,'away_score':2,'season':20212022,
                'home_stats':{'saves':28,'goalie_shots':30},'away_stats':{'saves':27,'goalie_shots':30}})
            for side,player,own,other,road,goals in (('home',1,'A','B','H',2),('away',2,'B','A','R',3)):
                rows.append({'gameId':int(game_id),'gameDate':day,'playerId':player,'gamesStarted':1,
                    'goalieFullName':own,'homeRoad':road,'teamAbbrev':own,'opponentTeamAbbrev':other,
                    'saves':30-goals,'shotsAgainst':30,'goalsAgainst':goals,'timeOnIce':3600,'stats_verified':True})
                quality.append({'game_id':game_id,'side':side,'xg_for':3 if side=='home' else 2,
                    'xg_against':2 if side=='home' else 3,'regulation_goals_for':3 if side=='home' else 2,
                    'regulation_goals_against':2 if side=='home' else 3,'attempts':40})
        original=feature_data(games,rows,pd.DataFrame(quality));changed=deepcopy(rows);later=deepcopy(quality)
        for row in changed:
            if row['gameId']>=2021020040:row.update(saves=100,shotsAgainst=100+row['goalsAgainst'])
        for row in later:
            if int(row['game_id'])>=2021020040:row.update(xg_for=80,xg_against=70,attempts=100)
        altered=feature_data(games,changed,pd.DataFrame(later))
        np.testing.assert_equal(original['blocks']['context'][39],altered['blocks']['context'][39])
        self.assertTrue(np.isfinite(original['blocks']['context'][39]).any())
        self.assertFalse(np.array_equal(original['blocks']['context'][40],altered['blocks']['context'][40],equal_nan=True))

    def test_outer_test_labels_cannot_change_tuning_or_validation_decision(self):
        seasons=np.repeat([year*10001+1 for year in range(2012,2022)],120)
        days=np.array([f'{season//10000}-10-{index%28+1:02}' for index,season in enumerate(seasons)],dtype='datetime64[D]')
        actual=np.asarray([[3,2] if index%2 else [2,3] for index in range(len(seasons))])
        blocks={name:np.column_stack((seasons//10000,np.arange(len(seasons))%28)) for name in ('base','context')}
        data={'blocks':blocks,'actual':actual,'seasons':seasons,'days':days,'supported':np.ones(len(seasons),dtype=bool),
              'known':np.ones(len(seasons),dtype=bool),'games':[{'game_id':str(i),'home':'A','away':'B'} for i in range(len(seasons))]}
        specs={'incumbent':{'kind':'ridge','block':'base','window':None,'grid':[{'alpha':10}]},
               'ridge_context':{'kind':'ridge','block':'context','window':3,'grid':[{'alpha':10},{'alpha':100}]}}
        with patch('research_nhl_plateau.estimator',side_effect=lambda *_:DummyRegressor()),TemporaryDirectory() as directory:
            original=benchmark(data,specs,[20182019,20192020,20202021],20212022,Path(directory))[0]
            changed=deepcopy(data);changed['actual'][seasons==20212022]=[8,1]
            altered=benchmark(changed,specs,[20182019,20192020,20202021],20212022)[0]
        self.assertEqual(original['validation'],altered['validation'])
        self.assertEqual(original['selected_before_later_test'],altered['selected_before_later_test'])
        self.assertEqual(original['folds'],altered['folds'])
        for fold in original['folds']:
            year=fold['season']//10000
            self.assertEqual(fold['inner_training_seasons'],[[year-3],[year-3,year-2]])
        self.assertNotEqual(original['later_historical_test']['metrics'],altered['later_historical_test']['metrics'])
        self.assertFalse(original['activated']);self.assertFalse(original['test_used_for_selection'])

    def test_odds_are_paired_de_vigged_timestamped_and_scored_on_the_same_games(self):
        records=[{'game_id':'1','home':'A','away':'B','actual':[3,2]},
                 {'game_id':'2','home':'C','away':'D','actual':[2,3]}]
        row={'game_id':'1','home':'A','away':'B','bookmaker':'one','quoted_at':'2026-11-02T19:40:00Z',
             'captured_at':'2026-11-02T19:41:00Z','home_decimal':1.8,'away_decimal':2.2,
             'market':'full_game_moneyline_including_ot_so'}
        quotes=pd.DataFrame([row,{**row,'game_id':'2','home':'C','away':'D','quoted_at':'2026-11-02T19:46:00Z',
                                 'captured_at':'2026-11-02T19:47:00Z'}])
        fixtures={'1':'2026-11-02T20:00:00Z','2':'2026-11-02T20:00:00Z'}
        rates={'incumbent':np.array([[3.,2.],[2.,3.]])}
        result=market_comparison(records,rates,quotes,fixtures)
        self.assertEqual(result['games'],1);self.assertAlmostEqual(result['market']['win_brier'],.45**2)
        self.assertEqual(sum(bin['games'] for bin in result['models_on_identical_games']['incumbent']['reliability_bins']),1)
        for change in ({'market':'regulation_three_way'},{'home':'X'},{'home_decimal':1.}):
            with self.assertRaises(ValueError):market_comparison(records,rates,pd.DataFrame([{**row,**change}]),fixtures)
        unavailable=market_comparison(records,rates,pd.DataFrame([{**row,'captured_at':'2026-11-03T01:00:00Z'}]),fixtures)
        self.assertFalse(unavailable['available'])
        stale=market_comparison(records,rates,pd.DataFrame([{**row,'quoted_at':'2026-11-02T18:40:00Z',
                            'captured_at':'2026-11-02T18:41:00Z'}]),fixtures)
        self.assertFalse(stale['available'])
        with self.assertRaises(ValueError):
            market_comparison(records,rates,pd.DataFrame([row,{**row,'bookmaker':'two'}]),fixtures)
        with self.assertRaises(ValueError):market_comparison(records,rates,pd.DataFrame([row,row]),fixtures)


if __name__=='__main__':main()
