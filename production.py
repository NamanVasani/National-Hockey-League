"""Serve the existing routes through Waitress, without duplicating route logic."""

import atexit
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


if __name__ == '__main__':
    from waitress import serve
    serve(create_application(), **SERVER_OPTIONS)
