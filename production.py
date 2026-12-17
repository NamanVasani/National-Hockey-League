"""Serve the existing routes through Waitress, without duplicating route logic."""

import atexit

from app import (AppHandler, LocalServer, configured_predictor, configure_environment)
from web_common import SERVER_OPTIONS, WSGIAdapter, hosted_options  # noqa: F401  (re-exported)


class WSGIHandler(WSGIAdapter, AppHandler):
    """Runs AppHandler's routes for one WSGI request (adapter shared with deploy/render_web.py)."""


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
    import logging
    from waitress import serve
    logging.basicConfig(level=logging.INFO)
    options = hosted_options()
    serve(create_application(port=options['port']), **options)
