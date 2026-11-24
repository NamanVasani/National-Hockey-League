"""Checks of the per-competition accuracy search and its production training interface."""
from datetime import datetime, timedelta, timezone
import json
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

import numpy as np
from sklearn.dummy import DummyClassifier
from sklearn.linear_model import LogisticRegression

from model_selection import fitting_data, predicted
from research_sports import select_accuracy_models
from sports import SportsHub
from test_sports import match


class AccuracySearchChecks(TestCase):
    def test_later_labels_cannot_choose_finalists_or_deployment_eligibility(self):
        rng=np.random.default_rng(17)
        x=rng.normal(size=(180,10));y=np.where(x[:,0]>0,'home','away')
        dates=[(datetime(2024,1,1,tzinfo=timezone.utc)+timedelta(days=i//3)).isoformat() for i in range(len(y))]
        templates=[('lr',LogisticRegression()),('prior_copy',DummyClassifier(strategy='prior'))]
        with patch('research_sports.accuracy_candidates',return_value=templates):
            _,a=select_accuracy_models(x,y,dates,symmetric=True,incumbent=LogisticRegression(),incumbent_x=x)
            changed=y.copy();cut=next(i for i,d in enumerate(dates) if d==a['test_start'])
            changed[cut:]=np.where(y[cut:]=='home','away','home')
            _,b=select_accuracy_models(x,changed,dates,symmetric=True,incumbent=LogisticRegression(),incumbent_x=x)
        self.assertEqual(a['selected_members'],b['selected_members'])
        self.assertEqual(a['selected_validation_accuracy'],b['selected_validation_accuracy'])
        self.assertEqual(a['calibration'],b['calibration'])
        for key in ('highest_validation_model','highest_validation','deployment_eligible'):
            self.assertEqual(a['accuracy_search'][key],b['accuracy_search'][key])
        self.assertNotEqual(a['selected_test']['accuracy'],b['selected_test']['accuracy'])
        self.assertEqual(len(a['validation_folds']),3)
        for fold in a['validation_folds']:
            self.assertLess(dates[fold['training_games']-1][:10],fold['validation_start'][:10])
        self.assertTrue(any(row['test'] is None for row in a['configurations']))
        json.dumps(a,allow_nan=False)

    def test_exported_player_model_retains_symmetry_and_valid_probabilities(self):
        rng=np.random.default_rng(4);x=rng.normal(size=(150,10));y=np.where(x[:,0]>0,'home','away')
        dates=[match(i)['start_time_utc'] for i in range(len(y))]
        with patch('research_sports.accuracy_candidates',return_value=[('lr',LogisticRegression())]):
            model,_=select_accuracy_models(x,y,dates,symmetric=True)
        model.fit(*fitting_data(x,y,True))
        p=predicted(model,x[:5]);q=predicted(model,-x[:5])
        np.testing.assert_allclose(p,q[:,::-1],atol=1e-12)
        np.testing.assert_allclose(p.sum(axis=1),1.)

    def test_model_search_writes_compatible_immutable_release_in_isolation(self):
        with TemporaryDirectory() as td,patch('sports_validation.candidates',return_value=[('lr',LogisticRegression())]):
            hub=SportsHub(td);games=[match(i,'tennis') for i in range(150)]
            hub.fit('tennis','atp',games)
            with patch('research_sports.accuracy_candidates',return_value=[('lr',LogisticRegression())]),patch(
                    'sports.select_sport_models',side_effect=select_accuracy_models):
                candidate=hub.fit('tennis','atp',games)
            self.assertIn('accuracy_search',candidate['comparison'])
            self.assertFalse(candidate['promotion']['test_used_for_promotion'])
            active=hub.model('tennis','atp')
            self.assertEqual(len(hub.input_history('tennis','atp',active)),len(games))

    def test_search_rejects_unsorted_or_nonfinite_history(self):
        x=np.zeros((150,10));y=np.array(['home','away']*75)
        dates=[match(i)['start_time_utc'] for i in range(len(y))]
        with self.assertRaisesRegex(ValueError,'chronological'):
            select_accuracy_models(x,y,dates[::-1])
        x[0,0]=np.nan
        with self.assertRaisesRegex(ValueError,'Finite'):
            select_accuracy_models(x,y,dates)


if __name__=='__main__':
    main()
