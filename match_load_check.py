"""Twenty thousand isolated sessions polling the production routes with a mock NHL feed."""
import argparse
import asyncio
from collections import Counter
from datetime import datetime, timedelta, timezone
import hashlib
from io import BytesIO
import json
import logging
from pathlib import Path
import resource
import secrets
import sys
from tempfile import TemporaryDirectory
import threading
import time
from unittest.mock import patch

from waitress import create_server
import app
import auth
from production import SERVER_OPTIONS, WSGIHandler


def check(users=20000):
    if not 100 <= users <= 20000:
        raise ValueError('Use between 100 and 20000 test users.')
    logging.getLogger('waitress.queue').setLevel(logging.ERROR)
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (min(max(soft, 4096), hard), hard))
    day = app.current_game_day()
    predictor = app.configured_predictor()
    # Synthetic live matches have complete prior history; no real NHL requests or learning run.
    predictor.data_cutoff = day
    teams = predictor.active_teams
    fixture = [{'id': 9000000000+i, 'gameDate': day.isoformat(), 'gameType': 2, 'gameState': 'LIVE',
        'startTimeUTC': day.isoformat()+'T12:00:00Z', 'period': 2,
        'periodDescriptor': {'periodType':'REG'}, 'clock': {'secondsRemaining':600,'timeRemaining':'10:00'},
        'awayTeam': {'id':teams[i*2]['team_id'],'abbrev':teams[i*2]['abbreviation'],'score':2},
        'homeTeam': {'id':teams[i*2+1]['team_id'],'abbrev':teams[i*2+1]['abbreviation'],'score':1}}
        for i in range(16)]
    elapsed_start = [None]
    fetches = []
    def feed(_day, **_kwargs):
        elapsed = 0 if elapsed_start[0] is None else time.perf_counter()-elapsed_start[0]
        fetches.append(round(elapsed,3))
        if len(fetches) > 1:
            raise RuntimeError('Simulated NHL outage during second polling window')
        time.sleep(.05)
        return fixture
    with TemporaryDirectory(prefix='nhl-match-load-') as temporary, \
            patch.object(auth,'DB_PATH',Path(temporary)/'accounts.sqlite3'), \
            patch.object(app,'fetch_scores',side_effect=feed), \
            patch.dict('os.environ',{'ICEEDGE_PUBLIC_ORIGIN':'','ICEEDGE_AUTO_LEARN':'0'}):
        tokens = [secrets.token_urlsafe(32) for _ in range(users)]
        expires = (datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
        with auth._db() as connection:
            connection.executemany('INSERT INTO users (id,email,salt,password_hash,created_at) VALUES (?,?,?,?,?)',
                [(str(i),f'load-{i}@example.test','synthetic-no-login','synthetic-no-login',auth._now()) for i in range(users)])
            connection.executemany('INSERT INTO sessions VALUES (?,?,?)',
                [(hashlib.sha256(token.encode()).hexdigest(),str(i),expires) for i,token in enumerate(tokens)])
        service = app.LocalServer(('127.0.0.1',0),app.AppHandler,predictor,False)
        channels = {}
        def application(environ,start_response):
            response = WSGIHandler(environ,service)
            start_response(response.status,response.response_headers)
            return [response.body]
        server = create_server(application,map=channels,**{**SERVER_OPTIONS,'port':0,'asyncore_loop_timeout':.01})
        service.server_port = int(server.effective_port)
        worker = threading.Thread(target=server.run,daemon=True)
        worker.start()
        url = '/api/estimates?date='+day.isoformat()
        # Exercise the real predictor and ledger once before measuring warm match traffic.
        response = WSGIHandler({'REQUEST_METHOD':'GET','PATH_INFO':'/api/estimates',
            'QUERY_STRING':'date='+day.isoformat(),'REMOTE_ADDR':'198.19.0.1',
            'HTTP_HOST':f'127.0.0.1:{service.server_port}','HTTP_COOKIE':'ie_session='+tokens[0],
            'wsgi.input':BytesIO(b'')},service)
        assert response.status.startswith('200') and len(json.loads(response.body)['games'])==16
        statuses, times, errors = Counter(), [], Counter()
        stale, finished = [0], [0]
        async def run():
            slots = asyncio.Semaphore(256)
            started = time.perf_counter(); elapsed_start[0] = started
            async def viewer(index):
                for poll in range(2):
                    due = started+poll*15+index*15/users
                    await asyncio.sleep(max(0,due-time.perf_counter()))
                    scheduled_at = due
                    writer = None
                    try:
                        async with slots:
                            reader,writer = await asyncio.wait_for(asyncio.open_connection('127.0.0.1',service.server_port),10)
                            request = (f'GET {url} HTTP/1.1\r\nHost: 127.0.0.1:{service.server_port}\r\n'
                                f'Cookie: ie_session={tokens[index]}\r\nX-Forwarded-For: 198.18.{index//256}.{index%256}\r\n'
                                'Connection: close\r\n\r\n').encode('ascii')
                            writer.write(request); await writer.drain()
                            header = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'),10)
                            lines = header.decode('latin1').split('\r\n')
                            status = lines[0].split()[1]
                            headers = dict(line.lower().split(': ',1) for line in lines[1:] if ': ' in line)
                            body = await asyncio.wait_for(reader.readexactly(int(headers['content-length'])),10)
                            payload = json.loads(body)
                            statuses[status] += 1
                            if status=='200':
                                assert len(payload['games'])==16 and 'prediction_scores' in payload
                                assert headers['cache-control']=='no-store'
                                stale[0] += bool(payload['feed_stale'])
                            times.append(time.perf_counter()-scheduled_at)
                    except (Exception,asyncio.CancelledError) as error:
                        errors[type(error).__name__] += 1
                        if isinstance(error,asyncio.CancelledError):
                            raise
                    finally:
                        if writer is not None:
                            writer.close()
                            await writer.wait_closed()
                        reader = writer = payload = body = header = headers = lines = request = None
                    finished[0] += 1
                    if finished[0] % 5000 == 0:
                        print(f'Completed {finished[0]} requests; statuses {dict(statuses)}', flush=True)
            tasks = [asyncio.create_task(viewer(index)) for index in range(users)]
            try:
                await asyncio.wait_for(asyncio.gather(*tasks),60)
            except asyncio.TimeoutError:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
            return time.perf_counter()-started
        try:
            elapsed = asyncio.run(run())
            ordered = sorted(times)
            p95 = ordered[int(len(ordered)*.95)]*1000 if ordered else None
            result = {'virtual_users':users,'sessions':users,'polls_per_user':2,'poll_interval_seconds':15,
                'target_requests_per_second':round(users/15,1),'max_inflight_origin_requests':256,
                'completed_requests':finished[0],'statuses':dict(statuses),'errors':dict(errors),
                'elapsed_seconds':round(elapsed,3),'p95_including_queue_ms':round(p95,1) if p95 is not None else None,
                'peak_process_rss_bytes':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * (1 if sys.platform=='darwin' else 1024),
                'upstream_fetch_times_seconds':fetches,'responses_marked_delayed':stale[0],
                'production_threads':SERVER_OPTIONS['threads'],
                'meets_local_polling_target':statuses['200']==users*2 and not errors and p95 is not None and p95<2000 and stale[0]>=users,
                'scope':f'Actual localhost HTTP, production WSGI routes, real predictor/checkpoint and {users} isolated authenticated sessions. Synthetic 16-game NHL feed; every upstream refresh after warmup fails. RSS includes the load generator and origin in one process. Excludes public TLS/CDN, initial page/media loads, separate clients and retraining.'}
            output = Path(__file__).resolve().parent/'data/evaluations/match_load_report.json'
            output.parent.mkdir(parents=True,exist_ok=True)
            output.write_text(json.dumps(result,indent=2))
            print(json.dumps(result),flush=True)
            return result
        finally:
            server.task_dispatcher.shutdown(timeout=2)
            server.close()
            for channel in list(channels.values()):
                channel.close()
            worker.join(timeout=2)
            service.server_close()


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--users',type=int,default=20000)
    result = check(parser.parse_args().users)
    raise SystemExit(0 if result['meets_local_polling_target'] else 1)
