"""Cross-fitted residual targets, chronological boundaries and missing-input fallback."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main
from unittest.mock import patch

import numpy as np
from sklearn.dummy import DummyRegressor

from research_nhl_residual import earlier_baseline, corrected_rates, evaluate


class ResidualChecks(TestCase):
    def setUp(self):
        seasons=np.repeat([20182019,20192020,20202021],120)
        self.data={'seasons':seasons,'days':np.array([f'{season//10000}-10-01' for season in seasons],dtype='datetime64[D]'),
            'supported':np.ones(len(seasons),dtype=bool),'known':np.ones(len(seasons),dtype=bool),
            'blocks':{'base':np.arange(len(seasons)).reshape(-1,1)},
            'actual':np.column_stack((3+np.arange(len(seasons))%3,2+np.arange(len(seasons))%2))}

    def test_baseline_for_each_residual_target_excludes_its_own_season(self):
        with patch('research_nhl_residual.estimator',side_effect=lambda *_:DummyRegressor()):
            original=earlier_baseline(self.data,[20192020,20202021])
            changed=deepcopy(self.data); changed['actual'][changed['seasons']==20192020]=[10,0]
            altered=earlier_baseline(changed,[20192020,20202021])
        np.testing.assert_equal(original[120:240],altered[120:240])
        self.assertFalse(np.array_equal(original[240:],altered[240:]))
        self.assertTrue(np.isnan(original[:120]).all())

    def test_future_labels_cannot_change_a_correction_and_unavailable_inputs_keep_ridge(self):
        data=self.data; baseline=np.tile([3.,2.],(360,1)); features=data['blocks']['base'].astype(float)
        training=data['seasons']==20192020; testing=data['seasons']==20202021
        original,count=corrected_rates(data,baseline,features,training,testing,100,.5)
        self.assertEqual(count,120)
        changed=deepcopy(data); changed['actual'][testing]=[20,0]
        altered,_=corrected_rates(changed,baseline,features,training,testing,100,.5)
        np.testing.assert_equal(original,altered)
        missing=features.copy(); missing[240:]=np.nan
        fallback,_=corrected_rates(data,baseline,missing,training,testing,100,.5)
        np.testing.assert_equal(fallback,baseline[testing])
        short=training.copy(); short[130:]=False
        fallback,_=corrected_rates(data,baseline,features,short,testing,100,.5)
        np.testing.assert_equal(fallback,baseline[testing])
        zero,_=corrected_rates(data,baseline,features,training,testing,100,0)
        np.testing.assert_equal(zero,baseline[testing])
        with self.assertRaisesRegex(ValueError,'strictly precede'):
            corrected_rates(data,baseline,features,testing,training,100,.5)

    def test_season_metadata_and_decision_are_json_serializable_before_later_scoring(self):
        seasons=np.repeat([year*10001+1 for year in range(2018,2024)],120)
        data={'seasons':seasons,'days':np.array([f'{season//10000}-10-01' for season in seasons],dtype='datetime64[D]'),
            'supported':np.ones(len(seasons),dtype=bool),'known':np.ones(len(seasons),dtype=bool),
            'actual':np.tile([3,2],(len(seasons),1))}
        baseline=np.tile([3.,2.],(len(seasons),1)); block=np.ones((len(seasons),1))
        def unchanged(data,rates,features,training,testing,*_args):return rates[testing],int(training.sum())
        with TemporaryDirectory() as temporary, patch('research_nhl_residual.corrected_rates',side_effect=unchanged):
            result,_,_=evaluate(data,baseline,{'starter_residual':block},[np.int64(20222023)],np.int64(20232024),Path(temporary))
            self.assertEqual(json.loads((Path(temporary)/'validation-decision.json').read_text())['selected'],'incumbent')
            json.dumps(result)
            self.assertFalse(result['activated']); self.assertFalse(result['test_used_for_selection'])


if __name__=='__main__':main()
