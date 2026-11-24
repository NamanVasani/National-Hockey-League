"""Capture callers must await a shared NHL refresh, retaining genuine failures."""
from copy import deepcopy
import threading
from unittest import TestCase
from unittest.mock import patch

import app


class FreshFeedChecks(TestCase):
    def test_inflight_refresh_is_coalesced_before_capture_freshness_check(self):
        for failed in (False, True):
            with self.subTest(provider_failed=failed):
                predictor = object.__new__(app.Predictor)
                predictor._cache_lock = threading.Lock()
                predictor._feed_lock = app.defaultdict(threading.RLock)
                predictor._feed_retry, predictor._fixture_cache, predictor.names = {}, {}, {}
                day = app.current_game_day().isoformat()
                raw = {'id':123,'gameType':2,'gameState':'FUT','gameDate':day,
                       'startTimeUTC':day+'T23:59:00Z','homeTeam':{'abbrev':'BOS'},
                       'awayTeam':{'abbrev':'LAK'},'venue':{'default':'Old venue'}}
                with patch.object(app,'fetch_scores',return_value=[raw]):
                    predictor.fixtures(day,live=True)
                key = (day,True)
                stamp,games = predictor._fixture_cache[key]
                predictor._fixture_cache[key] = (stamp-app.LIVE_CACHE_SECONDS-1,games)
                started,release,reading = threading.Event(),threading.Event(),threading.Event()
                results,errors = [],[]
                def download(*args,**kwargs):
                    started.set()
                    if not release.wait(2): raise RuntimeError('Test download timed out')
                    if failed: raise RuntimeError('Official provider download interrupted')
                    fresh=deepcopy(raw);fresh['venue']['default']='Fresh venue'
                    return [fresh]
                def refresh():
                    try: predictor.fixtures(day,live=True)
                    except Exception as error: errors.append(error)
                def capture_read():
                    reading.set()
                    try: results.append(predictor.fixtures_with_freshness(day))
                    except Exception as error: errors.append(error)
                with patch.object(app,'fetch_scores',side_effect=download) as provider:
                    updater=threading.Thread(target=refresh);updater.start()
                    self.assertTrue(started.wait(1))
                    reader=threading.Thread(target=capture_read);reader.start()
                    self.assertTrue(reading.wait(1))
                    try:
                        reader.join(.05)
                        self.assertTrue(reader.is_alive(),'Capture saw stale UI fallback while official refresh was still running')
                    finally:
                        release.set();updater.join(3);reader.join(3)
                    self.assertFalse(updater.is_alive());self.assertFalse(reader.is_alive())
                    self.assertEqual(errors,[])
                    self.assertEqual(provider.call_count,1)
                fixtures,stale=results[0]
                self.assertEqual(stale,failed)
                self.assertEqual(fixtures[0]['venue'],'Old venue' if failed else 'Fresh venue')
                if failed:
                    self.assertIn('interrupted',predictor._feed_retry[('_fixture_cache',key)][1])
