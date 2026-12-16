'use strict';

(() => {
  const body = document.body;
  // Only offer "Connect Google/Apple" when the server is set up for it; otherwise the link just bounces to an error (deep QA 4).
  const connect = document.querySelector('#connect-providers');
  if (connect) {
    fetch('/api/auth/providers').then(response => response.ok ? response.json() : {}).then(providers => {
      let any = false;
      for (const name of ['google', 'apple']) {
        const link = document.querySelector('#connect-' + name);
        if (link && providers[name] === true) { link.hidden = false; any = true; }
      }
      connect.hidden = !any;
    }).catch(() => {});
  }
  if (body.dataset.page !== 'model') return;
  const host = document.querySelector('#model-content');
  const element = (tag, text, className) => {
    const node = document.createElement(tag); node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  fetch('/api/model-info').then(async response => {
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Model information is unavailable.');
    const model = data.model;
    host.replaceChildren(element('p', data.source, 'model-source'));
    if (!model) {
      host.append(element('h3', 'Training data required'), element('p', 'The model is still being trained. Match schedules and scores remain available.'));
      return;
    }
    renderNhlModel(host, data, model, element);
  }).catch(error => host.replaceChildren(element('p', error.message)));
})();

const NHL_INPUT_NAMES = {goals: 'Goals scored', shots: 'Shots', hits: 'Hits', pim: 'Penalty minutes',
  powerPlayOpportunities: 'Power plays won', powerPlayGoals: 'Power-play goals', faceOffWinPercentage: 'Faceoffs won',
  giveaways: 'Giveaways', takeaways: 'Takeaways', blocked: 'Blocked shots', won: 'Recent wins',
  season_win_pct: 'Season win rate', save_pct: 'Goalie save rate', even_save_pct: 'Even-strength save rate',
  days_rest: 'Days of rest', elo: 'Overall team strength rating'};

function renderNhlModel(host, data, model, element) {
  const pct = (value) => Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : 'Not yet';
  const date = (value) => value ? new Date(`${String(value).slice(0, 10)}T12:00:00Z`).toLocaleDateString([], {day: 'numeric', month: 'short', year: 'numeric'}) : 'Not recorded';
  const report = model.report || {};
  const live = data.live_record || {};
  host.replaceChildren(
    element('h3', 'How the winner pick works'),
    element('p', 'For each game the model compares the two teams’ recent form — goals, shots, power plays, goalie save rate, rest days and an overall strength rating — and gives each team a chance of winning (overtime and shootouts included). The team with the higher chance is the pick.'),
    element('p', 'How to read it: 50–55% is close to a coin flip. 55–62% is a lean. Above 62% is a confident pick — but even confident picks lose about one game in four.', 'model-note'));
  const grid = element('div', '', 'model-stats');
  for (const [label, value] of [
    ['Real picks this season', live.scored ? `${pct(live.accuracy)} right (${live.success_points} of ${live.scored})` : 'Waiting for results'],
    ['Test on a past season', !Number.isFinite(report.test_accuracy) ? 'Not recorded' : `${pct(report.test_accuracy)} right${report.test_games ? ` (${report.test_games.toLocaleString()} games)` : ''}`],
    ['Always picking the home team', pct(report.baseline_accuracy)],
    ['Games learned from', (data.completed_games || model.trained_games)?.toLocaleString() || 'Not recorded'],
    ['Latest results included', date(data.data_cutoff)],
  ]) {
    const item = element('article', ''); item.append(element('span', label), element('strong', String(value))); grid.append(item);
  }
  host.append(grid, element('p', 'Real picks are saved before each game starts and never changed afterwards, so that number is the honest one. Top public hockey models usually get about 58–62% right over a season.', 'model-note'));

  const learning = data.learning || {};
  host.append(element('h3', 'It keeps learning every day'),
    element('p', 'After each game day finishes, the app downloads the official results, checks the data, and retrains the model. The new version is tested on the latest 150 games (it never saw them while learning) and is only switched on if it is at least as good as the current one. Otherwise the current model stays.'),
    element('p', learning.message || 'Waiting for the next finished game day.', 'model-note'));
  const history = learning.history || [];
  if (history.length) {
    const wrapper = element('div', '', 'history-table-wrap');
    const table = element('table'); const head = element('tr');
    for (const label of ['Date', 'New games', 'Result on latest games', 'Decision']) head.append(element('th', label));
    const thead = element('thead'); thead.append(head); const body = element('tbody');
    for (const row of history) {
      const tr = element('tr');
      for (const value of [date(row.at), String(row.new_games),
        row.recent_checked ? `${pct(row.recent_accuracy)} right on ${row.recent_games} games (always-home: ${pct(row.recent_always_home_accuracy)})` : 'Too few games this season to check',
        row.accepted ? 'Switched on' : 'Kept the old model']) tr.append(element('td', value));
      body.append(tr);
    }
    table.append(thead, body); wrapper.append(table); host.append(wrapper);
  } else {
    host.append(element('p', 'The daily learning log starts with the next update.', 'model-note'));
  }

  const list = element('ul', '', 'model-features');
  for (const feature of model.features || []) {
    const key = feature.replace(/^diff_/, '');
    list.append(element('li', NHL_INPUT_NAMES[key] || key.replaceAll('_', ' ')));
  }
  host.append(element('h3', 'What the model looks at'), element('p', 'Each item is compared between the two teams over their recent games.', 'model-note'), list);
  if (data.selected_goal_model) {
    host.append(element('h3', 'Goal predictions'), element('p', 'Final scores are predicted from each team’s recent attack and defence. This is still experimental: a prediction counts as a success when both scores are exact, or one is exact and the other is off by one goal. Both off by one fails.', 'model-note'));
  }
  host.append(element('p', `Data from the official NHL feed. Model check code: ${model.version?.slice(0, 8) || 'unknown'}`, 'model-source'));
}
