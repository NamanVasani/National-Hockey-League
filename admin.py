"""Owner-only admin tools: who is an admin, account management, and a read-only site health summary.

Admins are the signed-in accounts whose email is listed in ICEEDGE_ADMIN_EMAILS (comma separated). There is no
admin flag in the database, so a stolen database row cannot grant admin, and removing an email removes access.
"""
from datetime import datetime, timedelta, timezone
import json
import os
import sqlite3

import auth
from operations import PROJECT


def admin_emails():
    # ICEEDGE_ADMIN_EMAIL is the first-boot owner account (see auth.bootstrap_admin); it is always an admin.
    listed = os.getenv('ICEEDGE_ADMIN_EMAILS', '') + ',' + os.getenv('ICEEDGE_ADMIN_EMAIL', '')
    return {item.strip().lower() for item in listed.split(',') if item.strip()}


def is_admin(user):
    return bool(user) and user['email'].lower() in admin_emails()


def list_users():
    now = auth._now()
    with auth._db() as db:
        rows = db.execute('''SELECT users.id, users.email, users.created_at, users.email_verified_at,
                (SELECT count(*) FROM sessions WHERE sessions.user_id = users.id AND sessions.expires_at > ?) AS sessions,
                (SELECT group_concat(provider) FROM social_identities WHERE social_identities.user_id = users.id) AS providers
            FROM users ORDER BY users.created_at''', (now,)).fetchall()
    admins = admin_emails()
    return [{**dict(row), 'admin': row['email'].lower() in admins,
             'test_account': row['email'].endswith('.test') or row['email'].endswith('.local')} for row in rows]


def _require_other(actor, user_id):
    if not isinstance(user_id, str) or not user_id:
        raise ValueError('Choose an account.')
    if user_id == actor['id']:
        raise ValueError('You cannot change your own admin account here.')
    with auth._db() as db:
        row = db.execute('SELECT email FROM users WHERE id = ?', (user_id,)).fetchone()
    if row is None:
        raise ValueError('Account not found.')
    if row['email'].lower() in admin_emails():
        raise ValueError('Admin accounts cannot be changed here.')


def sign_out_user(actor, user_id):
    _require_other(actor, user_id)
    with auth._db() as db:
        count = db.execute('DELETE FROM sessions WHERE user_id = ?', (user_id,)).rowcount
    return {'signed_out_sessions': count}


def delete_user(actor, user_id):
    _require_other(actor, user_id)
    with auth._db() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM sessions WHERE user_id = ?', (user_id,))
        db.execute('DELETE FROM social_identities WHERE user_id = ?', (user_id,))
        db.execute('DELETE FROM email_verifications WHERE user_id = ?', (user_id,))
        db.execute('DELETE FROM password_resets WHERE user_id = ?', (user_id,))
        db.execute('DELETE FROM users WHERE id = ?', (user_id,))
        db.commit()
    return {'deleted': user_id}


def _read_only(path):
    return sqlite3.connect('file:' + str(path) + '?mode=ro', uri=True)


def coverage(days=2):
    """Upcoming games in the next `days` days and whether each has a saved goal pick."""
    today = datetime.now(timezone.utc).date()
    until = (today + timedelta(days=days)).isoformat()
    result = {}
    path = PROJECT / 'data/goals/predictions.sqlite3'
    if not path.exists():
        return result
    with _read_only(path) as db:
        for sport, total, open_picks, voided in db.execute(
                '''SELECT sport, count(*), sum(actual IS NULL), sum(actual LIKE '%excluded%')
                   FROM score_picks WHERE substr(start_time, 1, 10) BETWEEN ? AND ? GROUP BY sport''',
                (today.isoformat(), until)):
            result[sport] = {'picks': total, 'open': open_picks or 0, 'voided': voided or 0}
        nhl = db.execute('''SELECT count(*), sum(status = 'captured'), sum(status = 'excluded') FROM fixed_pair_picks
                            WHERE game_date BETWEEN ? AND ?''', (today.isoformat(), until)).fetchone()
        result['nhl'] = {'picks': nhl[0], 'captured': nhl[1] or 0, 'excluded': nhl[2] or 0}
    return result


def missing_picks(days=2):
    """Every non-NHL fixture from yesterday to `days` ahead that lacks a winner pick or a goal pick, with the reason."""
    today = datetime.now(timezone.utc).date()
    low, high = (today - timedelta(days=1)).isoformat(), (today + timedelta(days=days)).isoformat()
    sports_path, goals_path = PROJECT / 'data/sports/predictions.sqlite3', PROJECT / 'data/goals/predictions.sqlite3'
    if not sports_path.exists() or not goals_path.exists():
        return {'checked': 0, 'missing': []}
    with _read_only(sports_path) as db:
        fixtures = db.execute('SELECT sport, competition, game_id, game_date, fixture, capture_error FROM fixtures '
                              'WHERE game_date BETWEEN ? AND ?', (low, high)).fetchall()
        winners = {row for row in db.execute('SELECT sport, competition, game_id FROM picks WHERE game_date BETWEEN ? AND ?',
                                             (low, high))}
    with _read_only(goals_path) as db:
        goals = {row for row in db.execute('SELECT sport, competition, game_id FROM score_picks')}
    missing = []
    for sport, competition, game_id, day, fixture, error in fixtures:
        key = (sport, competition, game_id)
        if key in winners and key in goals:
            continue
        fixture = json.loads(fixture)
        missing.append({'sport': sport, 'competition': competition, 'date': day, 'start': fixture.get('start_time_utc'),
                        'match': f"{fixture.get('home_name') or fixture.get('home')} v {fixture.get('away_name') or fixture.get('away')}",
                        'winner_pick': key in winners, 'goal_pick': key in goals, 'reason': (error or '')[:160]})
    return {'checked': len(fixtures), 'missing': missing}


def summary(server):
    audit_path = PROJECT / 'data/operations/nhl-remaining-20261118/capture-and-results-audit.json'
    audit = None
    if audit_path.exists():
        data = json.loads(audit_path.read_text())
        audit = {key: data.get(key) for key in ('status', 'checked_at', 'captured', 'captures_due', 'captures_missing',
                                                'official_finals_verified', 'results_pending', 'captures_missed_unrecoverable')}
        audit['recent_errors'] = (data.get('errors') or [])[-5:]
        audit['missed_unrecoverable'] = [item.split(':')[0] for item in data.get('missed_unrecoverable') or []]
    try:
        board = auth.prediction_scoreboard()
        winner = {**board['total'], 'last_days': [{key: day.get(key) for key in ('date', 'success_points', 'failure_points', 'pending')}
                                                   for day in board['days'][:7]]}
    except Exception as error:  # the summary must still load when one part fails
        winner = {'error': str(error)}
    return {'checked_at': datetime.now(timezone.utc).isoformat(), 'service': server.operational_status(),
            'coverage': coverage(), 'missing_picks': missing_picks(), 'nhl_capture_audit': audit, 'nhl_winner': winner, 'users': len(list_users())}
