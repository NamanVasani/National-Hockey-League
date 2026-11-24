"""Pooled score-model history for competitions too small to train on their own.

Tournaments (World Cup, EURO, Copa América, Club World Cup), the Nations League, the Conference League and the
Rugby World Cup / Rugby Championship never reach the score engine's minimum of 100 matches with 30 prior matches
per participant. Their teams play most of their matches in related competitions, so the score engine trains these
competitions on the union of the related histories (deduplicated by game id). Only the score engine sees the pooled
history; match-winner models, the NHL and every other competition read their own history unchanged.
"""

NATIONAL_FOOTBALL = ('fifa.world', 'fifa.friendly', 'uefa.nations', 'uefa.euro', 'uefa.euroq', 'fifa.worldq.uefa',
                     'fifa.worldq.conmebol', 'fifa.worldq.afc', 'conmebol.america')
CLUB_FOOTBALL = ('fifa.cwc', 'uefa.champions', 'uefa.europa', 'uefa.europa.conf', 'eng.1', 'esp.1', 'ger.1', 'ita.1', 'fra.1')
NATIONAL_RUGBY = ('164205', '244293', '180659', '289234')

POOLS = {
    ('football', 'fifa.world'): NATIONAL_FOOTBALL,
    ('football', 'uefa.euro'): NATIONAL_FOOTBALL,
    ('football', 'uefa.nations'): NATIONAL_FOOTBALL,
    ('football', 'conmebol.america'): NATIONAL_FOOTBALL,
    ('football', 'fifa.cwc'): CLUB_FOOTBALL,
    ('football', 'uefa.europa.conf'): ('uefa.europa.conf', 'uefa.europa', 'uefa.champions'),
}


def pooled_history(hub, sport, competition):
    """The competition's own history first, then related competitions' matches it does not already contain."""
    pool = POOLS.get((sport, competition))
    games = hub.history(sport, competition)
    if not pool:
        return games
    seen = {str(game['game_id']) for game in games}
    merged = list(games)
    for other in pool:
        if other == competition:
            continue
        for game in hub.history(sport, other):
            key = str(game['game_id'])
            if key not in seen:
                seen.add(key)
                merged.append(game)
    return merged


class ScoreHistoryHub:
    """SportsHub view for the score engine: pooled history for POOLS, everything else delegated unchanged."""

    def __init__(self, hub):
        self._hub = hub

    def history(self, sport, competition):
        return pooled_history(self._hub, sport, competition)

    def __getattr__(self, name):
        return getattr(self._hub, name)
