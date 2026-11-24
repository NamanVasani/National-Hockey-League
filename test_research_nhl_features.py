"""Chronological feature construction and matchup missingness boundaries."""
from datetime import date,timedelta
from tempfile import TemporaryDirectory
from unittest import TestCase,main

import numpy as np

from research_nhl_features import SHORT_NAMES,prior_features,matchup_interactions


class FeatureChecks(TestCase):
    def test_same_day_outcomes_and_future_matches_cannot_enter_features(self):
        games=[]
        for i in range(25):
            games.append({'game_id':str(i),'game_date':(date(2026,1,1)+timedelta(days=i)).isoformat(),
                'home':'A','away':'B','home_score':2,'away_score':3,'home_stats':{'shots':25},'away_stats':{'shots':30}})
        current={**games[-1],'game_id':'same-day','home_score':99,'away_score':98}
        with TemporaryDirectory() as root:
            features=prior_features([*games,current],root)
            index=SHORT_NAMES.index('short_home_gf_5')
            self.assertEqual(features[-1,index],2)
            np.testing.assert_equal(features[-1],features[-2])
            changed=[{**g,'home_score':1000} if g['game_date']>=games[-1]['game_date'] else g for g in games]
            np.testing.assert_equal(prior_features([*changed,current],root)[-1],features[-1])

    def test_unobserved_quality_and_zero_power_play_exposure_stay_missing(self):
        games=[{'game_id':str(i),'game_date':(date(2026,1,1)+timedelta(days=i)).isoformat(),
            'home':'A','away':'B','home_score':2,'away_score':3,
            'home_stats':{'pp_goals':0,'pp_chances':0},'away_stats':{}} for i in range(25)]
        with TemporaryDirectory() as root:
            result=prior_features(games,root)
        self.assertTrue(np.isnan(result[-1,SHORT_NAMES.index('short_home_xgf_10')]))
        self.assertTrue(np.isnan(result[-1,SHORT_NAMES.index('short_home_power_play_10')]))
        self.assertEqual(result.shape,(25,len(SHORT_NAMES)))

    def test_matchups_combine_opponents_and_preserve_unknowns(self):
        names=[side+'_'+key for side in ('home','away') for key in
            ('xgf_per_60_regulation','xga_per_60_regulation','active_skater_xg_per_game',
             'save_above_league_35','power_play_rate','opponent_power_play_rate')]
        values=np.asarray([[3,2,3,.01,.2,.25,4,5,4,-.02,.3,.15]])
        result,labels=matchup_interactions(values,names)
        self.assertEqual(result[0,0],15);self.assertAlmostEqual(result[0,1],-.06)
        self.assertAlmostEqual(result[0,2],.03);self.assertEqual(len(labels),6)
        values[0,7]=np.nan
        self.assertTrue(np.isnan(matchup_interactions(values,names)[0][0,0]))

if __name__=='__main__':main()
