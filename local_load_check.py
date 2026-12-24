"""Bounded localhost HTTP load check using an isolated account database and fixtures."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from http.client import HTTPConnection
import json
import logging
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

from waitress import create_server
import app
import auth
from production import WSGIHandler


def check():
    logging.getLogger('waitress.queue').setLevel(logging.ERROR)
    with TemporaryDirectory(prefix='iceedge-load-') as temporary, \
            patch.object(auth, 'DB_PATH', Path(temporary) / 'accounts.sqlite3'), \
            patch.dict('os.environ', {'ICEEDGE_PUBLIC_ORIGIN': ''}):
        user = auth.create_user('synthetic-load@example.test', 'Isolated-load-password9')
        cookie = 'ie_session=' + auth.issue_session(user['id'])
        predictor = SimpleNamespace(game_count=1, refreshed_at=None, data_cutoff=date.today(),
            active_teams=[], archive_seasons=lambda: [])
        service = app.LocalServer(('127.0.0.1', 0), app.AppHandler, predictor, False)
        def application(environ, start_response):
            response = WSGIHandler(environ, service)
            start_response(response.status, response.response_headers)
            return [response.body]
        channels = {}
        server = create_server(application, map=channels, host='127.0.0.1', port=0, threads=8, asyncore_loop_timeout=.1)
        service.server_port = int(server.effective_port)
        worker = threading.Thread(target=server.run, daemon=True)
        worker.start()
        routes = [*app.PAGE_ROUTES, '/verify-email', '/reset-password', '/reset-password.js', '/api/account', '/api/status', '/health', '/app.css']
        def one(index):
            connection = HTTPConnection('127.0.0.1', service.server_port, timeout=10)
            started = time.perf_counter()
            try:
                connection.request('GET', routes[index % len(routes)], headers={'Cookie': cookie, 'Connection': 'close'})
                response = connection.getresponse()
                body = response.read()
                assert response.status == 200 and body
                assert response.getheader('Content-Security-Policy') and response.getheader('Cache-Control') == 'no-store'
                return time.perf_counter() - started
            finally:
                connection.close()
        started = time.perf_counter()
        try:
            with ThreadPoolExecutor(max_workers=16) as clients:
                times = list(clients.map(one, range(512)))
            elapsed = time.perf_counter() - started
            ordered = sorted(times)
            assert len(times) == 512 and ordered[-1] < 10
            return {'requests': 512, 'concurrent_clients': 16, 'server_threads': 8, 'failed_requests': 0,
                'elapsed_seconds': round(elapsed, 3), 'requests_per_second': round(len(times) / elapsed, 1),
                'median_ms': round(median(times) * 1000, 1), 'p95_ms': round(ordered[int(len(times) * .95)] * 1000, 1),
                'scope': 'Local HTTP with isolated accounts/fixtures; no NHL network, production accounts, or public proxy'}
        finally:
            server.task_dispatcher.shutdown(timeout=2)
            server.close()
            for channel in list(channels.values()):
                channel.close()
            worker.join(timeout=2)
            service.server_close()


if __name__ == '__main__':
    print(json.dumps(check()))
