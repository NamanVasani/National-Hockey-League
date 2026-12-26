"""Pages are built from the deployed code on the slim server and match the full app byte for byte."""
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'deploy'))

import app
import goal_prediction
import nhl_fixed_pair
import page_render
import render_web


def check_copies_match():
    assert page_render.NHL_GOAL_PERFORMANCE_START == goal_prediction.NHL_GOAL_PERFORMANCE_START
    assert page_render.FIXED_GOALS_HTML == nhl_fixed_pair.page_html()


def slim_page(path, published, user={'id': 1}):
    """GET one page from the slim handler; `published` is the stored /goal-prediction copy (or an error)."""
    handler = object.__new__(render_web.SlimHandler)
    sent = {}

    def snapshot(key):
        assert key == 'GET /goal-prediction', key
        if isinstance(published, Exception):
            raise published
        return published
    handler._snapshot = snapshot
    handler._user = lambda: user
    handler._redirect = lambda target: sent.update(redirect=target)
    handler._send_bytes = lambda status, body, content_type: sent.update(status=status, body=body, type=content_type)
    assert handler._app_get(render_web_url(path)) is True
    return sent


def render_web_url(path):
    from urllib.parse import urlparse
    return urlparse(path)


def check_slim_matches_full_app():
    for fixed in (True, False):
        with patch.object(app.Path, 'is_file', lambda self: fixed):
            full = {path: app.render_page(path).encode() for path in app.PAGE_ROUTES}
        published = (200, 'text/html; charset=utf-8', full['/goal-prediction'], 'now')
        for path in app.PAGE_ROUTES:
            sent = slim_page(path, published)
            assert sent == {'status': 200, 'body': full[path], 'type': 'text/html; charset=utf-8'}, (path, fixed)
            assert b'{{' not in sent['body'], path


def check_missing_copy_and_sign_in():
    with patch.object(app.Path, 'is_file', lambda self: True):
        expected = app.render_page('/goal-prediction').encode()
    for published in (None, (503, 'application/json', b'{}', 'now'), RuntimeError('database down')):
        assert slim_page('/goal-prediction', published)['body'] == expected
        assert slim_page('/guide', published)['status'] == 200  # a new page needs no pipeline run
    assert slim_page('/guide', None, user=None) == {'redirect': '/login'}


if __name__ == '__main__':
    check_copies_match()
    check_slim_matches_full_app()
    check_missing_copy_and_sign_in()
    print('page render checks passed')
