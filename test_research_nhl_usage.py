"""Official pagination, scoring/exposure checks, and strictly prior skater features."""
from datetime import date,timedelta
import json
import hashlib
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase,main
from unittest.mock import patch

import numpy as np

from research_nhl_usage import NAMES,fetch_window,joined_rows,usage_features,read_appearances,write_gzip


def score(player=1,day='2024-10-01'):
    return {'gameId':2024020001,'playerId':player,'gameDate':day,'homeRoad':'H','gamesPlayed':1,
        'teamAbbrev':'A','opponentTeamAbbrev':'B','positionCode':'C','goals':1,'assists':1,'shots':3,
        'points':2,'ppGoals':1,'ppPoints':1,'timeOnIcePerGame':720.}


def timing(player=1):
    return {**score(player),'timeOnIce':720,'evTimeOnIce':600,'ppTimeOnIce':60,'shTimeOnIce':60,'otTimeOnIce':0}


class UsageChecks(TestCase):
    def test_pagination_requires_consistent_complete_pages_without_duplicates(self):
        first=[score(i) for i in range(1,1001)];last=[score(1001)]
        with patch('research_nhl_usage.fetch_json',side_effect=[{'data':first,'total':1001},{'data':last,'total':1001}]):
            rows,pages=fetch_window('summary',20242025,date(2024,10,1),date(2024,11,1))
        self.assertEqual(len(rows),1001);self.assertEqual(len(pages),2)
        for bad in ({'data':[score(1)],'total':1001},{'data':last,'total':1002},{'data':[],'total':1001}):
            with patch('research_nhl_usage.fetch_json',side_effect=[{'data':first,'total':1001},bad]):
                with self.assertRaises(ValueError):fetch_window('summary',20242025,date(2024,10,1),date(2024,11,1))

    def test_capped_query_is_split_instead_of_treated_as_complete(self):
        with patch('research_nhl_usage.fetch_json',side_effect=[{'data':[],'total':10000},
                {'data':[],'total':0},{'data':[],'total':0}]) as fetch:
            rows,pages=fetch_window('summary',20242025,date(2024,10,1),date(2024,10,3))
        self.assertEqual(rows,[]);self.assertEqual(fetch.call_count,3)
        with patch('research_nhl_usage.fetch_json',return_value={'data':[],'total':10000}):
            with self.assertRaises(ValueError):fetch_window('summary',20242025,date(2024,10,1),date(2024,10,2))

    def test_source_identity_and_time_units_are_validated(self):
        self.assertTrue(joined_rows([score()],[timing()])[0]['stats_verified'])
        for bad in ({**timing(),'timeOnIce':721},{**timing(),'timeOnIce':0},
                    {**timing(),'ppTimeOnIce':None}):
            self.assertFalse(joined_rows([score()],[bad])[0]['stats_verified'])
        self.assertFalse(joined_rows([score()],[])[0]['stats_verified'])
        with self.assertRaises(ValueError):joined_rows([score()],[{**timing(),'teamAbbrev':'X'}])
        with self.assertRaises(ValueError):joined_rows([score(),score()],[timing()])

    def test_processed_appearances_cannot_be_reused_after_a_partial_or_changed_write(self):
        with TemporaryDirectory() as directory:
            root=Path(directory);path=root/'appearances.json.gz'
            write_gzip({'rows':[{'playerId':1}]},path)
            record={'appearances_sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
            self.assertEqual(read_appearances(root,record),[{'playerId':1}])
            write_gzip({'rows':[{'playerId':2}]},path)
            with self.assertRaisesRegex(ValueError,'checksum'):read_appearances(root,record)

    def test_same_day_scoring_and_minutes_do_not_enter_lineup_forecasts(self):
        games=[];rows=[]
        with TemporaryDirectory() as directory:
            root=Path(directory)
            for i in range(15):
                day=str(date(2024,10,1)+timedelta(days=i));game={'game_id':str(i),'game_date':day,'home':'A','away':'B'};games.append(game)
                players={side:{str(p):{'position':'D' if n<6 else 'C'} for n,p in enumerate(range(start,start+18))}
                         for side,start in (('home',1),('away',101))}
                (root/f'{i}.json').write_text(json.dumps({'teams':{side:{'players':values} for side,values in players.items()}}))
                for side,start in (('home',1),('away',101)):
                    for n,p in enumerate(range(start,start+18)):
                        rows.append({'gameId':i,'playerId':p,'gameDate':day,'homeRoad':'H' if side=='home' else 'R',
                            'teamAbbrev':'A' if side=='home' else 'B','opponentTeamAbbrev':'B' if side=='home' else 'A',
                            'positionCode':'D' if n<6 else 'C','stats_verified':True,'goals':int(n==10),'assists':int(n==11),
                            'shots':2,'ppGoals':0,'ppPoints':0,'timeOnIce':720,'ppTimeOnIce':60})
            result,failures=usage_features(games,rows,root)
            self.assertEqual(failures,[]);self.assertEqual(result.shape,(15,len(NAMES)))
            self.assertTrue(np.isfinite(result[-1]).all())
            self.assertEqual(result[-1,NAMES.index('home_usage_known_player_fraction')],1)
            self.assertAlmostEqual(result[-1,NAMES.index('home_usage_projected_goals')],1)
            self.assertAlmostEqual(result[-1,NAMES.index('home_usage_projected_assists')],1)
            self.assertAlmostEqual(result[-1,NAMES.index('home_usage_projected_shots')],36)
            changed=[{**r,'goals':999,'timeOnIce':3000} if r['gameDate']==games[-1]['game_date'] else r for r in rows]
            np.testing.assert_allclose(usage_features(games,changed,root)[0][-1],result[-1])
            mismatch=[{**r,'teamAbbrev':'X'} if r['gameId']==2 and r['playerId']==1 else r for r in rows]
            self.assertEqual(len(usage_features(games,mismatch,root)[1]),1)

if __name__=='__main__':main()
