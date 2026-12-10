"""Serve the existing routes through Waitress, without duplicating route logic."""

import atexit
import os
import sys
from email.message import Message
from http import HTTPStatus
from urllib.parse import quote

from app import (AppHandler, LocalServer, configured_predictor, configure_environment)

SERVER_OPTIONS = {'host': '127.0.0.1', 'port': 8000, 'threads': 8,
    'trusted_proxy': '127.0.0.1', 'trusted_proxy_headers': {'x-forwarded-for'},
    'max_request_body_size': 8192, 'channel_timeout': 30,
    'connection_limit': 1024, 'asyncore_use_poll': sys.platform != 'darwin'}


class WSGIHandler(AppHandler):
    def __init__(self, environ, service):
        self.server = service
        self.command = environ['REQUEST_METHOD']
        self.path = quote(environ.get('SCRIPT_NAME', '') + environ.get('PATH_INFO', '/'))
        if environ.get('QUERY_STRING'):
            self.path += '?' + environ['QUERY_STRING']
        self.client_address = (environ.get('REMOTE_ADDR', '127.0.0.1'), 0)
        self.headers = Message()
        for key, value in environ.items():
            if key.startswith('HTTP_'):
                self.headers[key[5:].replace('_', '-')] = value
        for key in ('CONTENT_TYPE', 'CONTENT_LENGTH'):
            if environ.get(key):
                self.headers[key.replace('_', '-')] = environ[key]
        self.rfile = environ['wsgi.input']
        self.response_headers = []
        method = getattr(self, f'do_{self.command}', self._method_not_allowed)
        method()

    def send_header(self, name, value):
        self.response_headers.append((name, value))

    def _send_bytes(self, status, body, content_type, headers=None, cache='no-store'):
        self.status = f'{status} {HTTPStatus(status).phrase}'
        self.body = body
        self._security_headers(content_type, cache)
        self.response_headers.extend(headers or [])
        self.send_header('Content-Length', str(len(body)))


def create_application(start_worker=True, data_dir=None, model_path=None, port=8000):
    configure_environment()
    service = LocalServer(('127.0.0.1', port), AppHandler, configured_predictor(data_dir, model_path),
                          bind_and_activate=False)
    service.server_port = port
    atexit.register(service.server_close)
    if start_worker:
        service.start_worker()

    def application(environ, start_response):
        response = WSGIHandler(environ, service)
        start_response(response.status, response.response_headers)
        return [response.body]
    return application


def hosted_options(environ=None):
    """Container settings: listen on $PORT on all interfaces, trust one platform proxy hop for client IPs.

    Only used when ICEEDGE_HOST is set (the Dockerfile sets 0.0.0.0); localhost keeps SERVER_OPTIONS unchanged.
    """
    environ = os.environ if environ is None else environ
    host = environ.get('ICEEDGE_HOST', '').strip()
    if not host:
        return dict(SERVER_OPTIONS)
    port = int(environ.get('PORT') or 7860)
    if not 1024 <= port <= 65535:
        raise ValueError('PORT must be between 1024 and 65535.')
    options = {**SERVER_OPTIONS, 'host': host, 'port': port}
    if environ.get('ICEEDGE_TRUST_PLATFORM_PROXY', '1') == '1':
        # HF Spaces / Render put exactly one proxy in front; it sets X-Forwarded-For/-Proto.
        options.update(trusted_proxy='*', trusted_proxy_count=1,
                       trusted_proxy_headers={'x-forwarded-for', 'x-forwarded-proto'})
    return options


if __name__ == '__main__':
    import logging
    from waitress import serve
    logging.basicConfig(level=logging.INFO)
    options = hosted_options()
    serve(create_application(port=options['port']), **options)
