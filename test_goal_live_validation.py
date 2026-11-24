"""Conditional live likelihood, overtime legality and validation-only release checks."""
from datetime import datetime, timedelta, timezone
from io import StringIO
from unittest import TestCase, main
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd

from goal_live import live_score, train_remaining
from goal_performance import nhl_live_metrics
from nhl_distribution import probability_grid


class LiveValidationChecks(TestCase):
    def test_conditional_likelihood_matches_full_grid_in_regulation_and_overtime(self):
        for current, rates, actual, overtime in [([5,4],[1.2,.8],[6,4],0),
                ([2,2],[.4,.7],[2,3],1),([0,0],[0,0],[0,1],0)]:
            h,a,mass,_=probability_grid(rates,current,sudden_death=bool(overtime))
            i,j=np.unravel_index(mass.argmax(),mass.shape)
            expected=mass[h==actual[0]][:,a==actual[1]].item()
            metrics=nhl_live_metrics([actual],[rates],[current],[overtime])
            self.assertAlmostEqual(metrics['joint_log_loss'],-np.log(expected),places=7)
            self.assertEqual(metrics['exact_match_accuracy'],float(actual==[int(h[i]),int(a[j])]))
        with self.assertRaises(ValueError):nhl_live_metrics([[4,2]],[[2.,1.]],[[2,2]],[1])
        with self.assertRaises(ValueError):nhl_live_metrics([[3,2]],[[1.,1.]],[[4,1]],[0])
        with self.assertRaises(ValueError):nhl_live_metrics([[3,2]],[[1.,1.]],[[1,1]],[0],[-1])

    def test_overtime_decoder_never_adds_multiple_deciding_goals(self):
        game={'home_score':2,'away_score':2,'period':4,'clock':'04:00','period_type':'OT'}
        for rates in ([4.,2.],[0.,0.],[.2,3.]):
            learned=Mock(); learned.predict.return_value=[rates]
            result=live_score(game,'nhl','nhl',{'expected':[3.,3.],'prior_rate':[3.,3.]},[],learned,'live-test')
            self.assertIn(result['score'],[[3,2],[2,3]])
            self.assertAlmostEqual(sum(result['remaining_expected']),1.)

    def history(self):
        days=[(datetime(2020+i//30,10,1,tzinfo=timezone.utc)+timedelta(days=i%30)).isoformat() for i in range(120)]
        games=[{'game_id':str(i),'start_time_utc':day,'game_date':day[:10]} for i,day in enumerate(days)]
        states=pd.DataFrame({'game_id':range(120),'total_goals':0,'score_diff':0,'seconds_left':1800,'overtime':0})
        return games,np.ones((120,70)),np.tile([2,1],(120,1)),np.ones(120,dtype=bool),states

    def test_live_model_cannot_pass_on_remaining_mae_with_worse_joint_likelihood(self):
        games,x,y,supported,states=self.history()
        model=Mock();model.fit.return_value=model;model.predict.side_effect=lambda x:np.tile([2.2,1.2],(len(x),1))
        candidate={'mae':0.,'joint_log_loss':4.,'exact_match_accuracy':.1}
        reference={'mae':1.,'joint_log_loss':3.,'exact_match_accuracy':.1}
        with patch('sklearn.multioutput.MultiOutputRegressor',return_value=model), \
                patch('goal_performance.nhl_live_metrics',side_effect=[candidate,reference,candidate,reference]):
            selected,report=train_remaining(games,x,y,supported,StringIO(states.to_csv(index=False)))
        self.assertIsNone(selected)
        self.assertTrue(report['quality_guard']['checks']['remaining_mae'])
        self.assertFalse(report['quality_guard']['checks']['joint_log_loss'])
        self.assertFalse(report['quality_guard']['test_used_for_selection'])

    def test_final_states_are_excluded_and_later_labels_do_not_choose_the_model(self):
        games,x,y,supported,states=self.history()
        final=states.copy();final['seconds_left']=0
        selected,report=train_remaining(games,x,y,supported,StringIO(final.to_csv(index=False)))
        self.assertIsNone(selected);self.assertFalse(report['available'])
        def model():
            value=Mock();value.fit.return_value=value;value.predict.side_effect=lambda x:np.tile([2.2,1.2],(len(x),1))
            return value
        with patch('sklearn.multioutput.MultiOutputRegressor',side_effect=lambda *_:model()):
            _,original=train_remaining(games,x,y,supported,StringIO(states.to_csv(index=False)))
            changed=y.copy();changed[90:]=[20,10]
            _,after=train_remaining(games,x,changed,supported,StringIO(states.to_csv(index=False)))
        self.assertEqual(original['quality_guard'],after['quality_guard'])
        self.assertNotEqual(original['test_score_metrics'],after['test_score_metrics'])

    def test_overtime_baseline_likelihood_matches_serving_rate_ratio(self):
        games,x,y,supported,states=self.history()
        x[:,0]=x[:,5]=8.; x[:,4]=x[:,1]=2.
        states['overtime']=1;states['seconds_left']=0;states['total_goals']=2
        model=Mock();model.fit.return_value=model
        model.predict.side_effect=lambda inputs:np.tile([.8,.2],(len(inputs),1))
        with patch('sklearn.multioutput.MultiOutputRegressor',return_value=model):
            _,report=train_remaining(games,x,y,supported,StringIO(states.to_csv(index=False)))
        reference=report['quality_guard']['reference_validation']
        self.assertAlmostEqual(reference['joint_log_loss'],-np.log(.8))


if __name__=='__main__':main()
