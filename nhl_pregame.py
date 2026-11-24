"""Timestamped official roster evidence; season leaders never imply a starter."""
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.client import HTTPException
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from update_data import validate_season


def roster_url(game):
    season = validate_season(game['season'])
    game_id = str(game['game_id'])
    if not re.fullmatch(r'\d{10}', game_id) or game_id[:6] != str(season)[:4] + '02':
        raise ValueError('Roster collection requires a verified regular-season game ID.')
    return f'https://www.nhl.com/scores/htmlreports/{season}/RO{game_id[4:]}.HTM'


class RosterRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # A report is optional; redirects must not substitute a different report or host.
        raise RuntimeError('NHL roster report redirected; waiting for the original report.')


class RosterHTML(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self.stack, self.text = [], [], []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'table':
            table = {'id': attrs.get('id'), 'rows': [], 'row': None, 'cell': None}
            self.tables.append(table); self.stack.append(table)
        elif self.stack and tag == 'tr':
            self.stack[-1]['row'] = []
        elif self.stack and tag in ('td', 'th'):
            self.stack[-1]['cell'] = {'text': '', 'bold': 'bold' in attrs.get('class', '').split()}
        elif tag == 'br':
            self.handle_data(' ')

    def handle_endtag(self, tag):
        if not self.stack:
            return
        table = self.stack[-1]
        if tag in ('td', 'th') and table['cell'] is not None and table['row'] is not None:
            table['row'].append(table['cell']); table['cell'] = None
        elif tag == 'tr' and table['row'] is not None:
            table['rows'].append(table['row']); table['row'] = None
        elif tag == 'table':
            self.stack.pop()

    def handle_data(self, data):
        self.text.append(data)
        if self.stack and self.stack[-1]['cell'] is not None:
            self.stack[-1]['cell']['text'] += data


def parse_roster(raw, game, *, allow_finished=False):
    """Finished reports are allowed only in offline parser checks, never collection."""
    roster_url(game)
    parser = RosterHTML(); parser.feed(raw); parser.close()
    text = ' '.join(' '.join(parser.text).split())
    info = next((table for table in parser.tables if table['id'] == 'GameInfo'), None)
    if not info or 'Starting Lineup in Bold' not in text:
        raise ValueError('Official roster format or starter legend is missing.')
    info_text = ' '.join(cell['text'] for row in info['rows'] for cell in row)
    if not re.search(r'\bGame\s+0*' + str(int(str(game['game_id'])[-4:])) + r'\b', info_text):
        raise ValueError('Roster game number does not match the fixture.')
    date = re.search(r'\w+,\s+(\w+ \d{1,2}, \d{4})', info_text)
    if not date or datetime.strptime(date[1], '%B %d, %Y').date().isoformat() != game['game_date']:
        raise ValueError('Roster date does not match the verified fixture.')
    if not allow_finished and re.search(r'\b(Final|In Progress|Game Over)\b', info_text, re.I):
        raise ValueError('A started or finished report cannot supply pregame evidence.')
    for side, identifier in (('away', 'Visitor'), ('home', 'Home')):
        header = next((table for table in parser.tables if table['id'] == identifier), None)
        names = [' '.join(cell['text'].split()).upper() for row in header['rows'] for cell in row] if header else []
        if not any(name.startswith(game[side + '_name'].upper() + ' GAME ') for name in names):
            raise ValueError('Roster teams do not match the verified fixture.')
    tables = [table for table in parser.tables if table['rows'] and
              [cell['text'].strip() for cell in table['rows'][0]] == ['#', 'Pos', 'Name']]
    if len(tables) < 2:
        raise ValueError('Both official playing rosters are required.')
    result = {'status': 'confirmed', 'source': roster_url(game), 'parser': 'nhl_roster_bold_v1'}
    for side, table in zip(('away', 'home'), tables[:2]):
        players = []
        for row in table['rows'][1:]:
            if len(row) != 3 or len({cell['bold'] for cell in row}) != 1:
                raise ValueError('Roster starter markers are inconsistent.')
            number, position, name = [' '.join(cell['text'].split()) for cell in row]
            if not number.isdigit() or position not in ('G', 'D', 'C', 'L', 'R') or not name:
                raise ValueError('Official roster contains an invalid player.')
            players.append({'number': int(number), 'position': position, 'name': name, 'starter': row[0]['bold']})
        starters = [player for player in players if player['starter']]
        goalies = [player for player in starters if player['position'] == 'G']
        if (not 18 <= len(players) <= 20 or len({p['number'] for p in players}) != len(players)
                or len(starters) != 6 or len(goalies) != 1):
            raise ValueError('Roster needs one explicit starting goalie and five starting skaters per team.')
        result[side] = {'players': players, 'starting_goalie': goalies[0],
                        'starting_skaters': [player for player in starters if player['position'] != 'G']}
    return result


def fetch_roster(game):
    """Return None while the optional official report has not been published."""
    url = roster_url(game)
    request = Request(url, headers={'User-Agent': 'nhl-prediction/1.0', 'Accept': 'text/html'})
    try:
        with build_opener(RosterRedirect()).open(request, timeout=8) as response:
            if response.status != 200 or response.headers.get_content_type() != 'text/html':
                raise RuntimeError('Unexpected NHL roster response.')
            raw = response.read(1_000_001)
    except HTTPError as error:
        if error.code == 404:
            return None
        raise RuntimeError(f'NHL roster HTTP {error.code}') from error
    except (URLError, OSError, HTTPException) as error:
        raise RuntimeError('NHL roster source is unavailable.') from error
    if len(raw) > 1_000_000:
        raise RuntimeError('NHL roster report exceeds the response limit.')
    html = raw.decode('utf-8-sig')
    evidence = parse_roster(html, game)
    start = datetime.fromisoformat(game['start_time_utc'].replace('Z', '+00:00'))
    if start.tzinfo is None or datetime.now(timezone.utc) >= start or game['state'] not in ('FUT', 'PRE'):
        return None
    return {'id': int(game['game_id']), 'startTimeUTC': game['start_time_utc'], 'gameState': game['state'],
            'home': str(game['home']), 'away': str(game['away']), 'game_date': game['game_date'],
            'evidence': evidence, 'html': html}
