'use strict';

(() => {
  const body = document.body;
  const sport = body.dataset.sport || 'nhl';
  const competition = body.dataset.competition;
  let automatic = sport !== 'nhl' && body.dataset.autoCompetition === 'true';
  document.querySelector('#competition-switch')?.addEventListener('change', event => {
    automatic = false;
    const url = new URL(window.location.href);
    url.search = new URLSearchParams({sport, competition: event.target.value}).toString();
    window.location.assign(url.href);
  });
  const menu = document.querySelector('.sport-menu');
  document.addEventListener('click', event => { if (menu && !menu.contains(event.target)) menu.open = false; });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && menu?.open) { menu.open = false; menu.querySelector('summary').focus(); }
  });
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
  // The server writes kickoff in UTC; show it in the visitor's own time like every match card does (deep QA 4).
  function localFixtureMessage(data) {
    const start = Date.parse(data.start_time_utc || '');
    if (!Number.isFinite(start) || !/\d{2} \w{3} \d{2}:\d{2} UTC/.test(data.message || '')) return data.message;
    const local = new Date(start).toLocaleString([], {day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});
    return data.message.replace(/\d{2} \w{3} \d{2}:\d{2} UTC/, local + ' your time');
  }
  if (automatic) {
    let busy = false, timer;
    async function checkCurrent() {
      if (!automatic || busy || document.hidden) return;
      clearTimeout(timer); busy = true;
      let pending = false;
      const note = document.querySelector('#current-competition-note');
      try {
        const response = await fetch(`/api/sports/${sport}/current`);
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || 'Current competition is unavailable.');
        if (!automatic) return;
        pending = data.checking;
        if (note) note.textContent = localFixtureMessage(data) + (pending ? ' · checking latest fixtures' : '');
        if (!pending && data.competition !== competition) {
          window.location.replace(window.location.href);
          return;
        }
      } catch (_error) {
        if (automatic && note) note.textContent = 'Current competition could not be checked. Keeping this selection.';
      } finally {
        busy = false;
        if (automatic) timer = setTimeout(checkCurrent, pending ? 3000 : 60000);
      }
    }
    checkCurrent();
    document.addEventListener('visibilitychange', () => { if (!document.hidden) checkCurrent(); });
  }
  if (body.dataset.page !== 'model') return;
  const host = document.querySelector('#model-content');
  const element = (tag, text, className) => {
    const node = document.createElement(tag); node.textContent = text;
    if (className) node.className = className;
    return node;
  };
  const url = sport === 'nhl' ? '/api/model-info' : `/api/sports/${sport}/${competition}/model`;
  fetch(url).then(async response => {
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || 'Model information is unavailable.');
    const model = data.model;
    host.replaceChildren(element('p', data.source, 'model-source'));
    if (sport === 'nhl' && data.selected_goal_model) {
      const selected = data.selected_goal_model;
      host.append(element('h3', 'Selected goal model'), element('p', selected.name),
        element('p', `Fixed weights · experimental · trained through ${selected.trained_through}. Release ${selected.release}.`),
        element('p', 'Success: both exact, or one exact and the other within one goal. Both off by one fails.'));
    }
    if (!model) {
      host.append(element('h3', 'Training data required'), element('p',
        sport === 'table-tennis' ? 'Official WTT history is being collected and checked. A trained historical model is available only after enough verified matches pass validation. Live schedules remain unavailable.'
          : 'This competition does not yet have enough collected history for a trained model. Match schedules and scores remain available.'));
      return;
    }
    host.append(element('h3', model.name), element('p', model.target, 'model-target'));
    const grid = element('div', '', 'model-stats');
    const report = model.report || {};
    for (const [label, value] of [
      ['Training matches', model.trained_games?.toLocaleString() || 'Not recorded'],
      ['Data through', model.trained_through?.slice(0, 10) || data.data_cutoff],
      ['Historical test accuracy', Number.isFinite(report.test_accuracy) ? `${(report.test_accuracy * 100).toFixed(2)}%` : 'Unavailable'],
      ['Historical test matches', report.test_games?.toLocaleString() || (report.test_season ? String(report.test_season) + ' season' : 'Not recorded')],
      ['Probability log loss', Number.isFinite(report.test_log_loss) ? report.test_log_loss.toFixed(4) : 'Unavailable'],
      ['Simple baseline accuracy', Number.isFinite(report.baseline_accuracy) ? `${(report.baseline_accuracy * 100).toFixed(2)}%` : 'See historical evaluation'],
    ]) {
      const item = element('article', ''); item.append(element('span', label), element('strong', String(value))); grid.append(item);
    }
    host.append(grid, element('p', report.note || 'Historical results do not guarantee future accuracy.', 'model-note'));
    if (sport !== 'nhl') {
      host.append(element('p', 'Results cover collected provider history and may be incomplete; they are not official standings.', 'model-note'));
      host.append(element('p', 'Prediction mode: frozen pregame. Live scores do not activate an in-game probability model.', 'model-note'));
      if (data.promotion?.accepted === false) host.append(element('p', 'The latest candidate did not pass promotion checks. The previous verified model remains active. ' + data.promotion.reasons.join(' '), 'forecast-caution'));
      if (data.excluded_history) host.append(element('p', `${data.excluded_history} stored outcomes are excluded from training under the played-match and season-phase policy.`, 'model-note'));
      if (model.comparison?.feature_trial?.accepted === false) host.append(element('p', 'The candidate reduced winner accuracy or increased probability error on forward validation. The incumbent configuration was refitted on corrected history.', 'model-note'));
      if (sport === 'tennis' && model.feature_coverage) host.append(element('p', `Verified surface metadata: ${model.feature_coverage.verified_surface_matches} / ${model.feature_coverage.target_matches} training matches. Unknown surfaces are not guessed.`, 'model-note'));
      if (data.live_collection) host.append(element('p', `In-game research collection: ${data.live_collection.snapshots} observed snapshots from ${data.live_collection.games} matches; ${data.live_collection.completed_games} have settled. An in-game model has not been activated.`, 'model-note'));
      const gaps = model.coverage?.unavailable_periods || [];
      if (gaps.length) host.append(element('p', `${gaps.length} requested historical periods were unavailable from the provider.`, 'model-note'));
    }
    const list = element('ul', '', 'model-features');
    for (const feature of model.features || []) list.append(element('li', feature.replace(/^diff_/, '').replaceAll('_', ' ')));
    host.append(element('h3', 'What the model uses'), list, element('p', `Model version · ${model.version?.slice(0, 16) || 'Unknown'}`, 'model-source'));
    const comparison = model.comparison || data.comparison;
    if (sport === 'football') host.append(element('p', 'Historical model accuracy uses the highest-probability outcome. Served forecasts apply the requested draw rule; recorded-pick performance scores the saved decision.', 'model-note'));
    if (comparison) {
      const accuracyFirst = ['forward_validation_accuracy_with_log_loss_guard', 'forward_validation_accuracy_research'].includes(comparison.selection_metric);
      if (comparison.accuracy_search) {
        const search = comparison.accuracy_search;
        host.append(element('p', `Most accurate earlier-validation candidate: ${search.highest_validation_model} · ${(search.highest_validation.accuracy * 100).toFixed(2)}% validation accuracy · ${(search.highest_later_test.accuracy * 100).toFixed(2)}% on ${comparison.test_games} later historical test matches. Release checks also compare probability error; historical results do not guarantee future accuracy.`, 'model-note'));
      }
      if (sport !== 'nhl' && comparison.validation_folds) {
        host.append(element('p', `${comparison.validation_folds.length} expanding forward validation periods · constant-prior and Elo baselines · later test outcomes did not choose or promote the model.`, 'model-note'));
        if (comparison.elo_test) host.append(element('p', `Historical Elo benchmark: ${(comparison.elo_test.accuracy * 100).toFixed(2)}% accuracy · probability error ${comparison.elo_test.log_loss.toFixed(3)}.`, 'model-note'));
        if (comparison.calibration) host.append(element('p', comparison.calibration.accepted
          ? (comparison.configuration_scores_calibrated
            ? 'Probability calibration passed forward validation. Configuration scores use calibration only where it improved earlier forward validation; each period used only earlier calibration evidence.'
            : 'Probability calibration passed forward validation. Each validation period used only earlier calibration evidence; combination rows below show uncalibrated forecasts.')
          : 'Probability calibration did not establish a forward-validation benefit or had insufficient earlier observations; raw model probabilities are retained.', 'model-note'));
      }
      host.append(element('h3', 'Individual models and combinations'), element('p',
        `${comparison.individual_count} individual configurations and ${comparison.ensemble_count} equal-weight combinations. ${accuracyFirst
          ? 'Selection maximizes earlier validation winner accuracy without increasing probability error against the baselines or incumbent.'
          : 'Selection uses earlier validation log loss; later test results do not choose the model.'}`, 'model-note'));
      const details = element('details', '', 'model-comparisons');
      details.append(element('summary', 'View every evaluated configuration'));
      const wrapper = element('div', '', 'history-table-wrap');
      const table = element('table'); const head = element('thead'); const headings = element('tr');
      for (const label of ['Configuration', 'Validation accuracy', 'Validation log loss', 'Later test accuracy', 'Later test log loss']) headings.append(element('th', label));
      head.append(headings); table.append(head); const body = element('tbody');
      for (const row of [...comparison.configurations].sort((a, b) => (accuracyFirst ? b.validation.accuracy - a.validation.accuracy : 0) || a.validation.log_loss - b.validation.log_loss)) {
        const tr = element('tr');
        for (const value of [row.members.join(' + '), Number.isFinite(row.validation.accuracy) ? `${(row.validation.accuracy * 100).toFixed(2)}%` : 'Not recorded', row.validation.log_loss.toFixed(4), row.test ? `${(row.test.accuracy * 100).toFixed(2)}%` : 'Not evaluated', row.test ? row.test.log_loss.toFixed(4) : 'Not evaluated']) tr.append(element('td', value));
        body.append(tr);
      }
      table.append(body); wrapper.append(table); details.append(wrapper); host.append(details);
    }
  }).catch(error => host.replaceChildren(element('p', error.message)));
})();
