"""Empty-net attribution and prior-only player/strength features."""
from copy import deepcopy
from datetime import date, timedelta
from unittest import TestCase, main

import numpy as np
import pandas as pd

from research_nhl_goalie_quality import labelled_shots, prior_quality


class GoalieQualityChecks(TestCase):
    def test_empty_nets_never_credit_a_goalie_and_strength_labels_align_after_deduplication(self):
        registry = {'id':2023020001,'season':20232024,'homeScore':2,'visitingScore':0,'homeTeamId':1,'visitingTeamId':2}
        shot = {'eventId':1,'typeDescKey':'goal','homeTeamDefendingSide':'left','situationCode':'1551',
            'periodDescriptor':{'number':1,'periodType':'REG'},
            'details':{'eventOwnerTeamId':1,'goalieInNetId':99,'xCoord':80,'yCoord':0,'shotType':'wrist'}}
        empty = deepcopy(shot); empty.update(eventId=2,situationCode='0651'); empty['details'].pop('goalieInNetId')
        payload = {'id':registry['id'],'season':registry['season'],'gameType':2,'gameState':'OFF',
            'homeTeam':{'id':1,'score':2,'sog':2},'awayTeam':{'id':2,'score':0,'sog':0},
            'rosterSpots':[{'playerId':99,'teamId':2,'positionCode':'G'}],
            'plays':[shot,deepcopy(shot),empty]}
        rows = labelled_shots(payload,registry)
        self.assertEqual(rows.empty_net.tolist(),[False,True])
        self.assertEqual(rows.five_on_five.tolist(),[True,False])
        self.assertEqual(rows.loc[~rows.empty_net,'goalie_id'].tolist(),[99])
        single = deepcopy(payload); single['plays'] = [deepcopy(shot),deepcopy(empty)]
        single['plays'][0]['situationCode'] = '1010'
        self.assertEqual(labelled_shots(single,registry).five_on_five.tolist(),[False,False])
        self.assertEqual(labelled_shots(single,registry).empty_net.tolist(),[False,True])
        for altered in ('wrong_team','missing_goalie','unknown_code','empty_with_goalie'):
            bad = deepcopy(payload); bad['plays'] = [deepcopy(shot),deepcopy(empty)]
            if altered=='wrong_team':bad['rosterSpots'][0]['teamId']=1
            elif altered=='missing_goalie':bad['plays'][0]['details'].pop('goalieInNetId')
            elif altered=='unknown_code':bad['plays'][0]['situationCode']='unknown'
            else:bad['plays'][1]['details']['goalieInNetId']=99
            with self.assertRaises(ValueError):labelled_shots(bad,registry)

    def test_current_day_and_future_events_cannot_change_prior_quality(self):
        games=[]; appearances=[]; teams=[]; goalies=[]; starters={}
        for index in range(45):
            day=(date(2023,1,1)+timedelta(days=index)).isoformat(); identity=str(index)
            games.append({'game_id':identity,'game_date':day,'home':'A','away':'B'})
            starters[identity]=[1,2]
            for player,side in ((1,'home'),(2,'away')):
                appearances.append({'gameId':index,'gameDate':day,'playerId':player})
                teams.append({'game_id':identity,'side':side,'xg_for':2.,'xg_against':1.,'attempts_for':30,'attempts_against':25})
                goalies.append({'game_id':identity,'player_id':player,'xg':3.,'goals':2,'attempts':40})
        original=prior_quality(games,appearances,starters,pd.DataFrame(teams),pd.DataFrame(goalies))
        self.assertEqual(original.shape,(45,16)); self.assertTrue(np.isfinite(original[39]).all())
        for row in teams:
            if int(row['game_id'])>=39:row.update(xg_for=20.,attempts_for=70)
        for row in goalies:
            if int(row['game_id'])>=39:row.update(xg=40.,goals=0)
        altered=prior_quality(games,appearances,starters,pd.DataFrame(teams),pd.DataFrame(goalies))
        np.testing.assert_equal(original[39],altered[39])
        self.assertFalse(np.array_equal(original[40],altered[40],equal_nan=True))
        self.assertTrue(np.isnan(original[29,4:8]).all())
        missing=[row for row in goalies if row['game_id'] not in {str(i) for i in range(10,16)}]
        values=prior_quality(games,appearances,starters,pd.DataFrame(teams),pd.DataFrame(missing))
        self.assertEqual(values[40,3],6)
        self.assertLess(values[40,2],original[40,2])


if __name__=='__main__':main()
