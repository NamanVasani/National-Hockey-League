'use strict';

(() => {
  const $ = selector => document.querySelector(selector);
  const {sport, competition, page} = document.body.dataset;
  const individual = ['tennis', 'table-tennis'].includes(sport);
  const endpoint = `/api/sports/${sport}/${competition}/`;
  // Calendar date in the viewer's own time zone (e.g. Asia/Kolkata), not UTC.
  const today = () => new Date().toLocaleDateString('en-CA');
  let status, participants = new Map(), requestNumber = 0, busy = false;
  let selectedDate = new URLSearchParams(location.search).get('day') || today();
  const make = (tag, text, className) => {
    const item = document.createElement(tag); if (text !== undefined) item.textContent = text;
    if (className) item.className = className; return item;
  };
  const text = (selector, value) => { if ($(selector)) $(selector).textContent = value; };
  const pct = value => Number.isFinite(value) ? `${(value * 100).toFixed(1)}%` : 'Unavailable';
  class FriendlyError extends Error {}
  // Only messages written for people are shown; programming errors become a calm retry message.
  const friendly = error => error instanceof FriendlyError ? error.message
    : 'This section could not load right now. Please wait a moment and refresh the page.';
  async function api(action, query = {}, options) {
    let response, payload = {};
    try {
      response = await fetch(endpoint + action + (Object.keys(query).length ? '?' + new URLSearchParams(query) : ''), options);
    } catch (_error) { throw new FriendlyError('Connection problem · check your internet and try again.'); }
    try { payload = await response.json(); } catch (_error) { payload = {}; }
    if (response.status === 401) { location.assign('/login'); throw new FriendlyError('Sign in to continue.'); }
    if (response.status === 429) throw new FriendlyError('You are browsing quickly · please wait a minute, then refresh.');
    if (!response.ok) throw new FriendlyError(payload.error || 'The sports feed is unavailable. Try again shortly.');
    return payload;
  }
  function clock() {
    text('#utc-clock', 'Your time · ' + new Date().toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'}));
    text('#dashboard-date', new Date().toLocaleDateString([], {weekday: 'short', month: 'short', day: 'numeric'}));
  }
  clock(); setInterval(clock, 1000);
  function badgeFallback(name) {
    return make('span', String(name || '?').split(' ').map(word => word[0]).slice(0, 3).join(''), 'team-shield badge-fallback');
  }
  function badge(id, name) {
    // Placeholder entrants ("TBD", negative ids) have no image: skip the request so the console stays clean (deep QA 4).
    if (String(id).startsWith('-') || participants.get(id)?.logo === null) return badgeFallback(name);
    const image = make('img', undefined, 'team-shield');
    image.src = endpoint + 'badge?' + new URLSearchParams({id}); image.alt = name; image.loading = 'lazy';
    image.addEventListener('error', () => image.replaceWith(badgeFallback(name)), {once: true});
    return image;
  }
  function remember(games) {
    for (const game of games) for (const side of ['home', 'away']) if (game[side + '_participant']) participants.set(game[side], game[side + '_participant']);
  }
  function predictionBlock(prediction, label) {
    const block = make('div', undefined, 'sport-prediction');
    block.append(make('p', label, 'probability-label'));
    const values = make('div', undefined, 'sport-prob-values');
    const meter = make('div', undefined, 'sport-prob-meter');
    const options = [['away', prediction.away_name], ...(sport === 'football' || prediction.draw_probability > 0 ? [['draw', 'Draw']] : []), ['home', prediction.home_name]];
    for (const [side, name] of options) {
      const value = prediction[side + '_probability'];
      const item = make('span', undefined, 'prob-' + side); item.append(make('small', name), make('strong', pct(value))); values.append(item);
      const segment = make('i', undefined, 'prob-' + side); segment.style.width = pct(value); meter.append(segment);
    }
    block.append(values, meter, make('p', 'Estimated outcome · ' + prediction.winner_name, 'sport-pick'),
      make('small', `${prediction.target} · estimate, not a guarantee`));
    if (prediction.limited_history) block.append(make('p', 'Limited participant history · new participants use the model’s initial ratings. Treat this estimate with extra uncertainty.', 'forecast-caution'));
    return block;
  }
  const formChips = results => { const row = make('div', undefined, 'form-chart mini-form'); row.append(...results.map(r => make('span', r, r === 'L' ? 'loss' : r === 'D' ? 'ot' : ''))); return row; };
  // [new] Lineups, injuries and team stats from ESPN's public match summary (team sports only).
  const lineupSports = ['football', 'basketball', 'volleyball', 'rugby'];
  async function lineups(host, game) {
    host.replaceChildren(make('p', 'Loading lineups & injuries…', 'sport-empty'));
    try {
      const data = await api('summary', {event: game.game_id});
      const heading = make('strong', 'Lineups, injuries & team stats '); heading.append(make('span', 'new', 'new-tag'));
      const parts = [heading];
      const columns = make('div', undefined, 'centre-goalies');
      for (const team of data.teams) {
        const column = make('div', undefined, 'centre-goalie');
        column.append(make('strong', team.name + (team.formation ? ` · ${team.formation}` : '')));
        if (team.starters.length) column.append(...team.starters.map(p => make('span', `${p.jersey ? p.jersey + ' · ' : ''}${p.name}${p.position ? ' (' + p.position + ')' : ''}`)), make('small', `${team.bench} on the bench`));
        else column.append(make('small', 'Lineup not published yet'));
        if (team.injuries === null) column.append(make('small', 'No injury list from the source'));
        else if (!team.injuries.length) column.append(make('small', 'No listed injuries'));
        else column.append(make('small', 'Injuries:'), ...team.injuries.map(p => make('span', `${p.name}${p.position ? ' (' + p.position + ')' : ''} · ${p.status}`, 'injury-line')));
        columns.append(column);
      }
      parts.push(columns);
      if (data.team_stats.length && data.teams.length === 2) {
        const table = make('table', undefined, 'centre-table'), head = make('tr');
        head.append(make('th', data.teams[0].name), make('th', ''), make('th', data.teams[1].name)); table.append(head);
        for (const row of data.team_stats) { const line = make('tr'); line.append(make('td', row.away), make('th', row.label), make('td', row.home)); table.append(line); }
        parts.push(table);
      }
      parts.push(make('p', `${data.note} Source: ${data.source}.`, 'model-note'));
      host.replaceChildren(...parts);
    } catch (error) { host.replaceChildren(make('p', friendly(error), 'forecast-caution')); }
  }
  function matchCentre(game) {
    const details = make('details', undefined, 'match-centre'); let loaded = false;
    details.append(make('summary', 'Match centre · form & head-to-head' + (lineupSports.includes(sport) ? ' · lineups' : '')));
    const body = make('div', undefined, 'match-centre-body'); details.append(body);
    const load = async () => {
      if (loaded) return; loaded = true; body.replaceChildren(make('p', 'Loading collected results…', 'sport-empty'));
      try {
        const data = await api('matchup', {home: game.home, away: game.away, before: game.game_date});
        const column = (side, name) => {
          const block = make('div', undefined, 'match-centre-side'), form = data[side];
          block.append(make('strong', name), formChips(form.last.map(line => line.result).reverse()),
            make('small', form.last.length ? `${form.wins}W ${form.draws}D ${form.losses}L · last ${form.last.length}` : 'No collected results yet'));
          return block;
        };
        const sides = make('div', undefined, 'match-centre-sides'); sides.append(column('away', game.away_name), column('home', game.home_name));
        const total = data.head_to_head_total;
        const h2h = make('div', undefined, 'match-centre-h2h');
        h2h.append(make('strong', total.meetings ? `Head-to-head · ${total.meetings} collected meetings` : 'Head-to-head · no collected meetings'));
        if (total.meetings) {
          h2h.append(make('small', `${game.home_name} ${total.home_wins} · Draws ${total.draws} · ${game.away_name} ${total.away_wins}`));
          const list = make('ul'); list.append(...data.head_to_head.map(line => make('li', `${line.game_date} · ${game.home_name} ${line.score} ${line.opponent} (${line.result})`))); h2h.append(list);
        }
        const lineupHost = make('div', undefined, 'match-lineups');
        body.replaceChildren(sides, h2h, make('p', data.note, 'model-note'), lineupHost);
        if (lineupSports.includes(sport)) lineups(lineupHost, game);
      } catch (error) { loaded = false; body.replaceChildren(make('p', friendly(error), 'forecast-caution')); }
    };
    details.addEventListener('toggle', () => details.open ? load() : undefined);
    return details;
  }
  // Free prediction slip: stored only in this browser, no money, no odds, no payments.
  // The slip is stored per signed-in account, so a second person on the same device never sees it (deep QA 2026-12-11).
  let slipKey = null;
  const slipReady = fetch('/api/account').then(response => response.ok ? response.json() : null)
    .then(account => { if (account?.id) slipKey = 'iceedge.slip.v2:' + account.id; }).catch(() => {});
  try { globalThis.localStorage?.removeItem('iceedge.slip.v1'); } catch (_e) { /* storage unavailable */ }
  const readSlip = () => { if (!slipKey) return []; try { const v = JSON.parse(globalThis.localStorage?.getItem(slipKey) || '[]'); return Array.isArray(v) ? v : []; } catch (_e) { return []; } };
  const writeSlip = items => { if (!slipKey) return; try { globalThis.localStorage?.setItem(slipKey, JSON.stringify(items.slice(-50))); } catch (_e) { /* storage unavailable */ } };
  function slipButtons(game) {
    const wrap = make('div', undefined, 'slip-choices');
    wrap.append(make('small', 'Your call (free, no money):'));
    const options = [['away', game.away_name], ...(sport === 'football' || game.pregame?.draw_probability > 0 ? [['draw', 'Draw']] : []), ['home', game.home_name]];
    for (const [side, name] of options) {
      const button = make('button', name, 'slip-choice'); button.type = 'button';
      const chosen = readSlip().find(item => item.sport === sport && item.game_id === game.game_id)?.pick === side;
      button.classList.toggle('is-picked', chosen); button.setAttribute('aria-pressed', String(chosen));
      button.addEventListener('click', () => {
        if (Date.parse(game.start_time_utc) <= Date.now()) {  // the page may have been open since before kickoff
          wrap.replaceChildren(make('small', 'This match has started · new calls are closed.')); return;
        }
        for (const other of wrap.querySelectorAll('.slip-choice')) { other.classList.toggle('is-picked', other === button); other.setAttribute('aria-pressed', String(other === button)); }
        const items = readSlip().filter(item => !(item.sport === sport && item.game_id === game.game_id));
        items.push({sport, competition, game_id: game.game_id, game_date: game.game_date, label: `${game.away_name} vs ${game.home_name}`, pick: side, pick_name: name,
          model_pick: game.pregame?.winner_name || null, model_probability: game.pregame ? game.pregame[side + '_probability'] : null});
        writeSlip(items); renderSlip();
      });
      wrap.append(button);
    }
    return wrap;
  }
  let slipResults = new Map();
  const slipDaysChecked = new Set();
  // Picks from other days are graded from that day's results board (one request per date, at most once per visit).
  async function gradeSlipDays(items) {
    const days = [...new Set(items.filter(item => !slipResults.has(item.game_id) && item.game_date && item.game_date <= today()
      && !slipDaysChecked.has(item.game_date)).map(item => item.game_date))].slice(0, 7);
    if (!days.length) return;
    for (const day of days) {
      slipDaysChecked.add(day);
      try {
        const payload = await api('live', {date: day});
        for (const game of payload.games || []) if (game.state === 'OFF' && game.model_eligible !== false && game.winner) slipResults.set(game.game_id, game.winner);
      } catch (_error) { slipDaysChecked.delete(day); return; }
    }
    renderSlip();
  }
  function renderSlip() {
    const host = $('#prediction-slip'); if (!host) return;
    const items = readSlip().filter(item => item.sport === sport && item.competition === competition);
    host.hidden = false;
    const list = make('ul', undefined, 'slip-list');
    let right = 0, settled = 0;
    for (const item of items) {
      const result = slipResults.get(item.game_id);
      const outcome = result ? (result === item.pick ? 'Correct' : 'Missed') : 'Pending';
      if (result) { settled += 1; if (result === item.pick) right += 1; }
      const row = make('li', `${item.game_date} · ${item.label} · you: ${item.pick_name}` + (Number.isFinite(item.model_probability) ? ` (model gives ${pct(item.model_probability)})` : '') + ` · ${outcome}`);
      const remove = make('button', 'Remove', 'slip-remove'); remove.type = 'button';
      remove.addEventListener('click', () => { writeSlip(readSlip().filter(other => !(other.sport === sport && other.game_id === item.game_id))); renderSlip(); });
      row.append(remove); list.append(row);
    }
    gradeSlipDays(items);
    host.replaceChildren(make('h3', 'My prediction slip'),
      make('p', items.length ? `${items.length} ${items.length === 1 ? 'pick' : 'picks'} · ${settled ? `${right} / ${settled} settled correct · 10 points each = ${right * 10} pts` : 'none settled yet'}` : 'Tap a side on any upcoming match to add your own call. Free game: points only, no money, no odds, stored on this device.', 'model-note'),
      list);
  }
  function card(game, predictions = false) {
    const article = make('article', undefined, 'live-game sport-game' + (game.state === 'LIVE' ? ' is-live' : ''));
    const heading = make('div', undefined, 'live-game-top');
    const label = game.state === 'OFF' ? 'Final' : game.state === 'FUT' ? 'Upcoming' : game.state === 'LIVE' ? 'Live' : game.state === 'CANCELLED' ? 'Cancelled' : 'Delayed';
    const start = new Date(game.start_time_utc);
    // Boards follow the feed's UTC day; when kickoff falls on another local day (e.g. late UTC games in Asia/Kolkata), show the day too.
    const time = start.toLocaleDateString('en-CA') === game.game_date || page === 'archive'
      ? start.toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'})
      : start.toLocaleString([], {weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit'});
    heading.append(make('span', label, 'state-tag ' + label.toLowerCase()), make('strong', game.state === 'FUT' ? time : game.status_detail || game.clock || label));
    if (page === 'archive') heading.append(make('span', game.game_date));
    const board = make('div', undefined, 'scoreboard');
    for (const [index, side] of ['away', 'home'].entries()) {
      if (index) board.append(make('span', game.state === 'FUT' ? 'vs' : '—', 'score-divider'));
      const item = make('div', undefined, 'score-team ' + side);
      item.append(badge(game[side], game[side + '_name']), make('b', game[side + '_name']));
      if (game.state !== 'FUT') item.append(make('strong', String(game[side + '_score'])));
      board.append(item);
    }
    article.append(heading, board, make('p', `${game.game_type}${game.venue ? ' · ' + game.venue : ''}`, 'sport-fixture-meta'));
    if (game.season_phase && game.season_phase !== 'unknown') article.append(make('p', game.season_phase.replaceAll('-', ' '), 'sport-fixture-meta'));
    if (game.exclusion_reason) article.append(make('p', game.exclusion_reason, 'forecast-caution'));
    if (game.source_url) {
      const source = new URL(game.source_url);
      if (source.protocol === 'https:' && ['www.espn.com', 'www.espn.in', 'www.espn.co.uk', 'worldtabletennis.com'].includes(source.hostname)) {
        const link = make('a', 'View source schedule / match ↗', 'module-inline-link');
        link.href = source.href; link.target = '_blank'; link.rel = 'noopener noreferrer'; article.append(link);
      }
    }
    if (predictions) {
      if (game.pregame) {
        article.append(predictionBlock(game.pregame, 'Frozen pregame prediction'));
        article.append(make('p', game.pregame_result === 'pending' ? 'Result pending' : game.pregame_result === 'true' ? 'Pregame pick · correct' : game.pregame_result === 'not_scored' ? 'Pregame pick · excluded from scoring' : 'Pregame pick · missed', 'sport-verdict ' + game.pregame_result));
      } else {
        article.append(make('p', game.prediction_error || (game.state === 'FUT' ? 'No verified forecast is available for this matchup yet.' : 'Not scored · no prediction was recorded before play.'), 'forecast-caution'));
      }
      if (page === 'predictions' && game.state !== 'CANCELLED') article.append(matchCentre(game));
      if (page === 'predictions' && game.state === 'FUT') article.append(slipButtons(game));
      if (game.state === 'LIVE') article.append(make('small', 'Live score updates are available. An in-game probability model has not been activated for this competition.'));
      if (page === 'archive' && game.pregame) {
        const link = make('a', 'View daily prediction performance ↗', 'module-inline-link');
        link.href = '/performance?' + new URLSearchParams({sport, competition, day: game.game_date});
        article.append(link);
      }
    }
    return article;
  }
  function empty(host, message) { host?.replaceChildren(make('p', message, 'sport-empty')); }
  function showGames(host, games, predictions = false) {
    remember(games);
    for (const game of games) if (game.state === 'OFF' && game.model_eligible !== false && game.winner) slipResults.set(game.game_id, game.winner);
    if (page === 'predictions') renderSlip();
    if (!games.length) empty(host, 'No matches were returned for this date and competition. Try another date or competition.');
    else host?.replaceChildren(...games.map(game => card(game, predictions)));
  }
  async function loadBoard(silent = false) {
    if (silent && (busy || document.hidden)) return;
    const current = ++requestNumber; busy = true;
    const message = $('#live-message') || $('#schedule-message') || $('#page-message');
    if (!silent) {
      message.textContent = 'Loading this competition’s match board…';
      ($('#live-games') || $('#prediction-games') || $('#schedule-list'))?.replaceChildren();
    }
    try {
      const action = page === 'schedule' ? 'schedule' : ['predictions', 'performance', 'dashboard'].includes(page) ? 'estimates' : 'live';
      const payload = await api(action, {date: selectedDate});
      if (current !== requestNumber) return;
      showGames($('#live-games') || $('#prediction-games') || $('#schedule-list'), payload.games, page === 'predictions' || page === 'dashboard');
      message.textContent = payload.feed_stale ? 'Feed delayed · showing recently cached scores.' : `${status?.competition_name || 'Matches'} · ${selectedDate} · match times shown locally`;
      text('#live-updated', 'Updated ' + new Date(payload.polled_at).toLocaleTimeString() + ' · every 30s');
      if (status) text('#refresh-status', status.source + ' · ' + selectedDate);
      if (payload.coverage && $('#prediction-coverage')) {
        const coverage = payload.coverage, host = $('#prediction-coverage');
        host.replaceChildren(make('strong', `${coverage.predicted} / ${coverage.scheduled} observed fixtures have saved pregame predictions`));
        if (coverage.missing.length) {
          const details = make('details'), list = make('ul');
          details.append(make('summary', `${coverage.missing.length} missing · view reasons`));
          list.append(...coverage.missing.map(item => make('li', `${item.away_name} vs ${item.home_name} · ${item.reason || 'Waiting for a verified pregame forecast.'}`)));
          details.append(list); host.append(details);
        } else host.append(make('span', ' · no missing picks on this board.'));
      }
      if (page === 'performance') await performance(payload.games, current);
    } catch (error) { if (current === requestNumber) message.textContent = friendly(error); }
    finally { if (current === requestNumber) busy = false; }
  }
  async function performance(games, current) {
    const evidence = await api('predictions');
    const {days} = evidence;
    if (current !== requestNumber) return;
    const day = days.find(item => item.date === selectedDate);
    text('#success-points', day?.success_points ?? 0); text('#failure-points', day?.failure_points ?? 0);
    text('#pending-points', day?.pending ?? 0); text('#daily-accuracy', day && day.accuracy !== null ? pct(day.accuracy) : '—');
    text('#daily-score-date', selectedDate + ' · recorded pregame picks');
    const correct = days.reduce((sum, item) => sum + item.success_points, 0);
    const total = days.reduce((sum, item) => sum + item.success_points + item.failure_points, 0);
    text('#trend-value', total ? pct(correct / total) : '—');
    empty($('#accuracy-chart'), total ? `${correct} / ${total} recorded picks correct` : 'Performance begins when genuine pregame picks settle.');
    const host = $('#sport-performance-evidence');
    if (host && evidence.summary) {
      const summary = evidence.summary;
      host.replaceChildren(make('h3', 'Prediction evidence'));
      host.append(make('p', `${summary.correct} / ${summary.scored} eligible settled picks · ${evidence.excluded || 0} excluded · all model versions included`));
      if (summary.accuracy_interval95) host.append(make('p', `Approximate 95% accuracy interval: ${summary.accuracy_interval95.map(pct).join(' – ')}. ${summary.scored < 30 ? 'Small sample: accuracy is not established.' : 'Results remain subject to match and competition differences.'}`));
      const confident = evidence.confident;
      if (confident) host.append(make('p', confident.scored ? `Confident picks (${Math.round(confident.threshold * 100)}%+ before the match): ${confident.correct} / ${confident.scored} correct · ${pct(confident.accuracy)}. Part of the record above, not a separate model.` : 'Confident picks (60%+): none settled yet.'));
      if (Number.isFinite(summary.log_loss)) host.append(make('p', `Probability error: ${summary.log_loss.toFixed(3)} · lower is better · ${summary.probability_scored} scored probability records`));
      if (summary.draws?.actual) host.append(make('p', `Draw outcomes: ${summary.draws.correct} / ${summary.draws.actual} correctly selected · ${summary.draws.predicted} total draw selections`));
      const table = (title, headers, rows) => {
        if (!rows.length) return;
        const section = make('details'), body = make('tbody'), head = make('thead'), line = make('tr');
        section.append(make('summary', title));
        line.append(...headers.map(value => make('th', value))); head.append(line);
        for (const cells of rows) { const row = make('tr'); row.append(...cells.map(value => make('td', value))); body.append(row); }
        const grid = make('table'); grid.append(head, body); const wrap = make('div', undefined, 'history-table-wrap'); wrap.append(grid); section.append(wrap); host.append(section);
      };
      table('Results by model version', ['Version', 'Correct / settled', 'Accuracy'], (evidence.versions || []).filter(row => row.scored).map(row => [row.model_version.slice(0, 12), `${row.correct} / ${row.scored}`, pct(row.accuracy)]));
      table('Results by season phase', ['Phase', 'Correct / settled', 'Accuracy'], (evidence.phases || []).filter(row => row.scored).map(row => [row.phase, `${row.correct} / ${row.scored}`, pct(row.accuracy)]));
      table('Confidence and observed accuracy', ['Predicted confidence', 'Matches', 'Mean confidence', 'Observed accuracy'], (summary.confidence_bins || []).map(row => [`${pct(row.low)} – ${pct(row.high)}`, row.scored, pct(row.mean_confidence), pct(row.accuracy)]));
      table('Frozen baseline comparisons', ['Baseline', 'Matched picks', 'Baseline accuracy', 'Baseline error', 'Model error on same picks'], Object.entries(summary.baselines || {}).map(([name, row]) => [name, row.scored, pct(row.accuracy), row.log_loss.toFixed(3), row.paired_model_log_loss.toFixed(3)]));
      host.append(make('p', evidence.note, 'model-note'));
    }
    text('#goals-value', games.reduce((sum, game) => sum + game.home_score + game.away_score, 0));
    text('#goals-caption', selectedDate + ' · recorded scores');
    empty($('#goals-chart'), games.length ? `${games.length} matches on the selected board` : 'No matches on this board.');
    $('#score-history')?.replaceChildren(...days.map(item => {
      const button = make('button', `${item.date} · ${item.success_points} correct · ${item.failure_points} missed`, 'score-day');
      button.type = 'button'; button.addEventListener('click', () => { selectedDate = item.date; $('#live-date').value = selectedDate; loadBoard(); }); return button;
    }));
    $('#prediction-ledger-body')?.replaceChildren(...games.map(game => {
      const row = make('tr');
      for (const value of [`${game.away_name} vs ${game.home_name}`, game.pregame?.winner_name || 'No pregame record',
        game.state === 'FUT' ? 'Upcoming' : `${game.away_score} — ${game.home_score}`, (r => r.charAt(0).toLocaleUpperCase() + r.slice(1))(game.pregame_result.replaceAll('_', ' '))]) row.append(make('td', value));
      return row;
    }));
  }
  const ARCHIVE_PAGE = 60;
  // Large archives (thousands of matches) render one page at a time; "Show more" appends the next page.
  function showArchive(games, current) {
    const host = $('#archive-games'); remember(games);
    if (!games.length) { empty(host, 'No completed matches were collected for this season.'); return; }
    host.replaceChildren();
    let shown = 0;
    const more = make('button', '', 'secondary-button archive-more'); more.type = 'button';
    const next = () => {
      if (current !== requestNumber) return;
      more.remove();
      host.append(...games.slice(shown, shown + ARCHIVE_PAGE).map(game => card(game, true)));
      shown = Math.min(shown + ARCHIVE_PAGE, games.length);
      if (shown < games.length) { more.textContent = `Show more · ${shown} of ${games.length} shown`; host.append(more); }
    };
    more.addEventListener('click', next); next();
  }
  async function archive(year) {
    const current = ++requestNumber;
    text('#archive-message', 'Loading recorded competition history…');
    $('#archive-games').replaceChildren();
    try {
      const payload = await api('archive', {season: year});
      if (current !== requestNumber) return;
      showArchive(payload.games.slice().reverse(), current);
      text('#archive-message', `${year} · ${payload.games.length} completed matches in the collected history`);
      $('#archive-summary').hidden = true;
    } catch (error) { if (current === requestNumber) text('#archive-message', friendly(error)); }
  }
  async function history(id) {
    const current = ++requestNumber;
    text('#history-message', 'Loading recorded results…'); $('#history-games').replaceChildren();
    try {
      const payload = await api('history', {team: id});
      if (current !== requestNumber) return;
      const games = payload.games.slice().reverse();
      const result = game => game.model_eligible === false || !game.winner ? '—' : game.winner === 'draw' ? 'D' : game[game.winner] === id ? 'W' : 'L';
      text('#form-value', `${games.slice(0, 10).filter(game => result(game) === 'W').length} wins`);
      text('#form-caption', `${participants.get(id)?.name || 'Participant'} · last 10 recorded matches`);
      $('#club-form').replaceChildren(...games.slice(0, 10).reverse().map(game => make('span', result(game), result(game) === 'L' ? 'loss' : result(game) === 'D' ? 'ot' : '')));
      const stats = $('#history-stats'); stats.hidden = false;
      stats.replaceChildren(...[['Recorded matches', games.length], ['Wins', games.filter(game => result(game) === 'W').length],
        ['Losses', games.filter(game => result(game) === 'L').length], ['Draws', games.filter(game => result(game) === 'D').length], ['Excluded results', games.filter(game => result(game) === '—').length]].map(([label, value]) => {
        const item = make('article'); item.append(make('span', label), make('strong', String(value))); return item;
      }));
      $('#history-games').replaceChildren(...games.map(game => {
        const side = game.home === id ? 'home' : 'away', opponent = side === 'home' ? 'away' : 'home';
        const row = make('tr');
        for (const value of [game.game_date, String(game.season), individual ? 'Neutral' : side, game[opponent + '_name'],
          `${game[side + '_score']} — ${game[opponent + '_score']}`, result(game),
          game.pregame?.winner_name || 'No recorded pregame prediction',
          ({true: 'Correct', false: 'Missed', pending: 'Pending', not_scored: 'Not scored'})[game.pregame_result] || 'Not scored']) row.append(make('td', value));
        return row;
      }));
      text('#history-message', `${participants.get(id)?.name || 'Participant'} · collected results, not an official league standings table`);
    } catch (error) { if (current === requestNumber) text('#history-message', friendly(error)); }
  }
  async function standings(season) {
    const host = $('#standings'); if (!host) return;
    try {
      const data = await api('standings', {season: String(season)});
      if (!data.rows.length) return;
      const points = data.rows[0].points !== null;
      const head = make('thead'), line = make('tr'), body = make('tbody');
      line.append(...['#', individual ? 'Player' : 'Team', 'P', 'W', ...(points ? ['D'] : []), 'L', 'Diff', points ? 'Pts' : 'Win %', 'Last 5'].map(value => make('th', value))); head.append(line);
      for (const row of data.rows) {
        const tr = make('tr');
        tr.append(...[row.rank, row.name, row.played, row.wins, ...(points ? [row.draws] : []), row.losses, row.difference > 0 ? '+' + row.difference : row.difference, points ? row.points : pct(row.win_rate)].map(value => make('td', String(value))));
        const form = make('td'); form.append(formChips(row.form)); tr.append(form); body.append(tr);
      }
      const table = make('table'); table.append(head, body);
      const wrap = make('div', undefined, 'history-table-wrap'); wrap.append(table);
      host.replaceChildren(make('h3', `${data.season} table · ${data.points_rule}`), wrap, make('p', data.note, 'model-note')); host.hidden = false;
    } catch (error) { host.replaceChildren(make('p', friendly(error), 'forecast-caution')); host.hidden = false; }
  }
  // Honest label when settled live picks trail a simple rule (always-home or Elo favourite) in this league.
  async function showBaselineCheck() {
    try {
      const check = (await api('predictions')).baseline_check;
      if (!check || check.verdict === 'ok') return;
      const anchor = $('#prediction-coverage') || $('#sport-performance-evidence') || $('#prediction-result') || $('#page-message');
      if (!anchor || $('#baseline-check')) return;
      const note = make('p', check.message, check.verdict === 'below_baseline' ? 'forecast-caution baseline-warning' : 'model-note');
      note.id = 'baseline-check'; note.setAttribute('role', 'note'); anchor.before(note);
    } catch (_error) { /* The evidence panel shows its own error. */ }
  }
  async function initialize() {
    await slipReady;
    try {
      status = await api('status');
      if (status.connected === false) text('#page-message', status.history_connected
        ? 'Official WTT historical results are connected. Live scores and upcoming match schedules are unavailable; no live matches are invented.'
        : 'Table tennis is not connected: live scores, history and predictions require a verified match-data source.');
      participants = new Map(status.participants.map(person => [person.id, person]));
      text('#page-kicker', status.name + ' · ' + status.competition_name);
      text('#refresh-status', status.data_cutoff ? `Historical data through ${status.data_cutoff} · ${status.source}` : status.source);
      if (!status.model && ['predictions', 'my-team', 'performance'].includes(page)) text('#page-message',
        sport === 'table-tennis' ? (status.history_connected
          ? 'Official WTT history is connected; the historical prediction model is collecting data or awaiting validation. Live schedules remain unavailable.'
          : 'A table-tennis provider is required. Live results and trained predictions are not connected yet.')
          : status.training ? 'Collecting historical results and training this competition’s model. This page updates when it is ready.'
          : 'A trained prediction model is not available for this competition yet. No probabilities or past successes are invented.');
      for (const id of ['away-team', 'home-team', 'history-team']) {
        const select = $('#' + id); if (!select) continue;
        select.replaceChildren(...status.participants.map(person => { const option = make('option', person.name); option.value = person.id; return option; }));
        if (id === 'home-team' && select.options.length > 1) select.selectedIndex = 1;
        if (id === 'history-team') {
          const requested = new URLSearchParams(location.search).get('team');
          if (participants.has(requested)) select.value = requested;
        }
      }
      $('#club-options').replaceChildren(...status.participants.map(person => { const option = make('option'); option.value = person.name; return option; }));
      for (const id of ['live-date', 'schedule-date', 'game-date']) {
        const input = $('#' + id); if (!input) continue;
        input.value = selectedDate; input.min = id === 'game-date' ? today() : '2000-01-01';
        input.max = id === 'live-date' ? today() : new Date(Date.now() + 365 * 86400000).toISOString().slice(0, 10);
      }
      if (['live', 'predictions', 'performance', 'schedule', 'dashboard'].includes(page)) await loadBoard();
      if (['predictions', 'performance', 'my-team'].includes(page) && status.model) showBaselineCheck();
      if (page === 'archive') {
        $('#archive-seasons').replaceChildren(...status.seasons.map(year => {
          const button = make('button', String(year), 'season-button'); button.type = 'button'; button.addEventListener('click', () => archive(year)); return button;
        }));
        if (status.seasons.length) await archive(status.seasons[0]);
        else text('#archive-message', 'Historical match data has not been collected for this competition yet.');
      }
      if (page === 'teams' && status.seasons?.length) standings(status.seasons[0]);
      if (page === 'teams') {
        if (participants.size) await history($('#history-team').value);
        else text('#history-message', 'Participant records will appear when this competition’s historical feed is connected.');
      }
    } catch (error) { text('#page-message', friendly(error)); }
  }
  $('#prediction-form')?.addEventListener('submit', async event => {
    event.preventDefault(); const button = event.currentTarget.querySelector('button'); button.disabled = true;
    const host = $('#prediction-result'); host.hidden = true;
    try {
      const prediction = await api('predict', {}, {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({home: $('#home-team').value, away: $('#away-team').value, game_date: $('#game-date').value})});
      host.replaceChildren(predictionBlock(prediction, 'Custom matchup · pregame estimate')); host.hidden = false;
      text('#prediction-message', prediction.model_name + ' · data through ' + prediction.trained_through.slice(0, 10));
    } catch (error) { text('#prediction-message', friendly(error)); }
    finally { button.disabled = false; }
  });
  $('#history-form')?.addEventListener('submit', event => { event.preventDefault(); history($('#history-team').value); });
  $('#schedule-form')?.addEventListener('submit', event => { event.preventDefault(); selectedDate = $('#schedule-date').value || today(); $('#schedule-date').value = selectedDate; loadBoard(); });
  $('#live-date')?.addEventListener('change', event => { if (event.target.value) { selectedDate = event.target.value; loadBoard(); } });
  for (const [id, offset] of [['schedule-prev', -1], ['schedule-next', 1], ['schedule-today', 0]]) {
    $('#' + id)?.addEventListener('click', () => {
      selectedDate = offset === 0 ? today() : new Date(Date.parse(($('#schedule-date').value || today()) + 'T12:00:00Z') + offset * 86400000).toISOString().slice(0, 10);
      $('#schedule-date').value = selectedDate; loadBoard();
    });
  }
  $('#club-search').addEventListener('submit', event => {
    event.preventDefault(); const query = $('#club-query').value.trim().toLowerCase();
    if (!query) { text('#page-message', 'Type a team or player name to search this competition.'); return; }
    const people = [...participants.values()].filter(item => typeof item?.name === 'string');
    const person = people.find(item => item.name.toLowerCase() === query) || people.find(item => item.name.toLowerCase().includes(query)) || null;
    if (!person) { text('#page-message', 'Choose a participant from this competition’s search list.'); return; }
    location.assign('/teams?' + new URLSearchParams({sport, competition: document.body.dataset.autoCompetition === 'true' ? 'auto' : competition, team: person.id}));
  });
  $('#signout').addEventListener('click', async () => { await fetch('/api/auth/logout', {method: 'POST'}); location.assign('/login'); });
  setInterval(() => { if (['live', 'predictions', 'performance', 'schedule', 'dashboard'].includes(page)) loadBoard(true); }, 30000);
  setInterval(async () => {
    if (!document.hidden && status?.training && !status.model) {
      try { const next = await api('status'); if (next.model) location.reload(); } catch (_error) { /* Retry on the next poll. */ }
    }
  }, 60000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden && ['live', 'predictions', 'performance', 'dashboard'].includes(page)) loadBoard(true); });
  initialize();
})();
