"""Builds the HTML of every signed-in page from web/index.html.

Shared by the full app (app.py) and the slim web server (deploy/render_web.py), so page text and layout go live
with a normal website deploy instead of waiting for the data pipeline. No models, pandas or data files here.
"""
import re

import auth
from web_common import PAGE_ROUTES, WEB_DIR

# Copies of goal_prediction.NHL_GOAL_PERFORMANCE_START and nhl_fixed_pair.page_html(): those modules load the model
# libraries (and are checksum-pinned), so they cannot be imported or edited. test_page_render.py keeps them equal.
NHL_GOAL_PERFORMANCE_START = '2026-11-02'
FIXED_GOALS_HTML = '''<section class="panel goal-center">
      <p id="fixed-model" class="goal-fixture-meta"></p>
      <div class="goal-performance-controls">
        <label><span>NHL game day · New York</span><input id="fixed-date" type="date" required></label>
        <button id="fixed-prev" class="secondary-button">← Previous day</button>
        <button id="fixed-today" class="secondary-button">Today</button>
        <button id="fixed-next" class="secondary-button">Next day →</button>
      </div>
      <p id="fixed-status" class="message" role="status"></p>
      <div id="fixed-summary" class="goal-count-strip"></div>
      <div id="fixed-games" class="live-games" aria-live="polite"></div>
      <details><summary>Previous frozen trial</summary><div id="fixed-history"></div></details>
    </section>'''


def render_page(path, fixed_goals=False):
    """Render one NHL page from web/index.html (IceEdge is NHL-only since 2026-12-16)."""
    key, title, heading, description = PAGE_ROUTES[path]
    html = (WEB_DIR / 'index.html').read_text(encoding='utf-8')
    fixed_goals = fixed_goals and key in ('goal-prediction', 'goal-performance')
    if fixed_goals:
        html = re.sub(r'<!-- page:' + key + r' -->(.*?)<!-- /page -->',
                      lambda match: '<!-- page:' + key + ' -->' + FIXED_GOALS_HTML + '<!-- /page -->', html, flags=re.S)
        heading, description = ('Goal predictions' if key == 'goal-prediction' else 'Goal prediction performance'), (
            'Predicted final scores from each team’s recent attack and defence.' if key == 'goal-prediction'
            else 'How the saved final-score predictions turned out.')
        # The date card (theme.js) replaces the old day buttons; the retired model's results are no longer shown.
        html = re.sub(r'\s*<button id="fixed-(?:prev|today|next)"[^>]*>.*?</button>', '', html)
        html = re.sub(r'\s*<details><summary>Previous frozen trial</summary><div id="fixed-history"></div></details>', '', html)
        html = html.replace('<span>NHL game day · New York</span>', '<span>Game day</span>')
    html = re.sub(r'<!-- page:([a-z-]+) -->(.*?)<!-- /page -->',
                  lambda match: match[2] if match[1] == key else '', html, flags=re.S)
    for placeholder, value in {'PAGE_KEY': key, 'PAGE_TITLE': title,
                               'PAGE_HEADING': heading, 'PAGE_DESCRIPTION': description,
                               'PERFORMANCE_START_DATE': auth.PERFORMANCE_START_DATE}.items():
        html = html.replace('{{' + placeholder + '}}', value)
    html = html.replace(f'href="{path}" data-nav',
                        f'href="{path}" data-nav class="active" aria-current="page"')
    html = html.replace('{{SPORT}}', 'nhl').replace('{{COMPETITION}}', 'nhl')
    if key == 'account':
        html = html.replace('<a href="/account">', '<a href="/account" aria-current="page">', 1)
    if key in ('schedule', 'live', 'account'):
        # No probabilities on these pages, so no probability disclaimer and no model-update line (review 26 Dec).
        html = html.replace('<span id="refresh-status">Awaiting data sync</span>', '<span id="refresh-status" hidden></span>')
        html = html.replace('<span>Probabilities are estimates, not betting advice.</span>', '')
    html = html.replace('/app.js?v=multisport-2', '/app.js?v=cleanup-1')  # NHL game centre
    if key in ('goal-prediction', 'goal-performance'):
        if key == 'goal-performance':
            html = html.replace('<option value="pregame">Before the match</option><option value="live">First live forecast</option>',
                '<option value="goal-count" selected>Archived whole-goal estimates</option>')
            html = html.replace('data-page="goal-performance"',
                f'data-page="goal-performance" data-goal-tracking-start="{NHL_GOAL_PERFORMANCE_START}"')
            html = html.replace('aria-label="Goal performance match day" required',
                f'aria-label="Goal performance match day" min="{NHL_GOAL_PERFORMANCE_START}" required')
            html = html.replace('Historical model check', 'Exact-score policy and archived results')
            html = html.replace('Exact-score results for pregame and genuinely observed live forecasts.',
                'Strict exact-score model status and preserved earlier goal-count results.')
        html = html.replace('Live goal & point predictions', 'Live goal predictions')
        html = html.replace('<p class="archive-intro">',
            '<section id="goal-trial" class="daily-score-wrap" aria-label="Experimental five-hour trial" aria-live="polite"></section><p class="archive-intro">', 1)
        html = html.replace('Your teams. One predicted final score. Follow live matches as the score changes.',
            'Exact-score forecasts require verified player inputs and a validated model.')
        html = html.replace('Integer final-score predictions for actual fixtures, updated with the live game.',
            'Verified player inputs, exact-score probability and expected goal error.')
        html = re.sub(r'<script src="/app\.js[^"\s]*" defer></script>',
                      '<script src="/goal-app.js?v=19" defer></script>', html)
        html = html.replace('/sports.css?v=1', '/sports.css?v=7').replace('/sports.css?v=5', '/sports.css?v=7').replace('/sports.css?v=6', '/sports.css?v=7')
        html = html.replace('<span>Match day</span>', '<span>Your date</span>')  # theme.js adds the zone, e.g. India time
    if fixed_goals:
        html = html.replace('/goal-app.js?v=19', '/fixed-goals.js?v=3')
    # 'Tested on past games' removed from every page (owner request, 26 Dec 2026).
    if key == 'performance' or (key == 'goal-prediction' and not fixed_goals):
        html = re.sub(r'<p class="page-intro">.*?</p>', '', html, flags=re.S)
    return html
