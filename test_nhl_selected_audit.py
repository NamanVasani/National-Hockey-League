from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
import hashlib
import io
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import verify_nhl_selected as audit


class AuditChecks(TestCase):
    def test_real_capture_window_immutability_and_independent_final_rule(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary); goals = root/'data/goals'; goals.mkdir(parents=True)
            (root/'weights').write_bytes(b'fixed')
            config = goals/'fixed-pair.json'
            config.write_text(json.dumps({'release':'fixed','model':'weights',
                'model_sha256':hashlib.sha256(b'fixed').hexdigest(),'code_sha256':{}}))
            config.with_suffix('.json.sha256').write_text(hashlib.sha256(config.read_bytes()).hexdigest())
            start = datetime.now(timezone.utc)-timedelta(hours=1)
            fixture = {'home':'BOS','away':'LAK','start_time_utc':start.isoformat()}
            with sqlite3.connect(goals/'predictions.sqlite3') as db:
                db.execute('CREATE TABLE fixed_pair_picks (release,game_id,game_date,fixture,prediction,captured_at,status,actual)')
                db.execute('INSERT INTO fixed_pair_picks VALUES (?,?,?,?,?,?,?,?)',
                    ('fixed','1',start.date().isoformat(),json.dumps(fixture),json.dumps({'score':[3,2]}),
                     (start-timedelta(hours=5,minutes=1)).isoformat(),'near_correct',json.dumps([4,2])))
            official = {'games':[{'id':1,'gameState':'FINAL','homeTeam':{'abbrev':'BOS','score':4},'awayTeam':{'abbrev':'LAK','score':2}}]}
            with patch.object(audit,'PROJECT',root),patch.object(audit,'EVIDENCE',root/'evidence'), \
                 patch.object(audit,'fingerprints',return_value={}), \
                 patch.object(audit,'fetch_json',return_value=official),redirect_stdout(io.StringIO()):
                result = audit.audit()
                self.assertEqual(result['official_finals_verified'],1)
                self.assertEqual(result['status'],'ok')
                official['games'][0]['gameState']='OFF'
                official['games'][0]['awayTeam']['score']=3
                result = audit.audit()
                self.assertEqual(result['status'],'failed')
                self.assertEqual(result['records'][0]['expected_result'],'missed')
                with sqlite3.connect(goals/'predictions.sqlite3') as db:
                    db.execute("UPDATE fixed_pair_picks SET prediction='{}'")
                official['games'][0]['gameState']='LIVE'
                result = audit.audit()
                self.assertTrue(any('changed' in error for error in result['errors']))
                with sqlite3.connect(goals/'predictions.sqlite3') as db:
                    db.execute('UPDATE fixed_pair_picks SET prediction=?',(json.dumps({'score':[3,2]}),))
                    for identifier,hours in [('2',4),('3',6)]:
                        upcoming=datetime.now(timezone.utc)+timedelta(hours=hours)
                        db.execute('INSERT INTO fixed_pair_picks VALUES (?,?,?,?,?,?,?,?)',
                            ('fixed',identifier,upcoming.date().isoformat(),
                             json.dumps({**fixture,'start_time_utc':upcoming.isoformat()}),None,None,'scheduled',None))
                result = audit.audit()
                self.assertEqual(result['status'],'failed')
                self.assertEqual(result['captures_due'],2)
                self.assertEqual(result['captures_missing'],1)
                self.assertTrue(any('deadline' in error for error in result['errors']))
                with sqlite3.connect(goals/'predictions.sqlite3') as db:
                    db.execute("UPDATE fixed_pair_picks SET status='excluded' WHERE game_id='2'")
                result = audit.audit()
                self.assertEqual(result['status'],'ok')
                self.assertEqual(result['captures_missing'],0)
                # A miss older than the grace period cannot be recovered: it stays visible and counted,
                # but no longer masks new failures behind a permanent "failed".
                with sqlite3.connect(goals/'predictions.sqlite3') as db:
                    old=datetime.now(timezone.utc)-timedelta(days=3)
                    db.execute('INSERT INTO fixed_pair_picks VALUES (?,?,?,?,?,?,?,?)',
                        ('fixed','4',old.date().isoformat(),json.dumps({**fixture,'start_time_utc':old.isoformat()}),None,None,'scheduled',None))
                    db.execute("UPDATE fixed_pair_picks SET game_date=date('now') WHERE game_id='4'")
                result = audit.audit()
                self.assertEqual(result['status'],'missed_unrecoverable')
                self.assertEqual(result['errors'],[])
                self.assertEqual(result['captures_missing'],1)
                self.assertEqual(result['captures_missed_unrecoverable'],1)
                self.assertTrue(result['missed_unrecoverable'][0].startswith('4: missed (unrecoverable)'))
                self.assertTrue(next(r for r in result['records'] if r['game_id']=='4')['missed_unrecoverable'])
                # A fresh miss (inside the grace period) is still a real failure and stands out.
                with sqlite3.connect(goals/'predictions.sqlite3') as db:
                    db.execute("UPDATE fixed_pair_picks SET status='scheduled' WHERE game_id='2'")
                result = audit.audit()
                self.assertEqual(result['status'],'failed')
                self.assertEqual(len(result['errors']),1)
                self.assertEqual(result['captures_missed_unrecoverable'],1)
