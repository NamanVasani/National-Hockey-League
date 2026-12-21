'use strict';
// "Tested on past games": held-out backtest results for the goal model (Goal performance page) and the
// winner model (Performance page). Shown even when today's picks are not captured yet.
(() => {
  const page = document.body.dataset.page;
  if (page !== 'goal-performance' && page !== 'performance') return;
  const make = (tag, value, className) => {
    const item = document.createElement(tag);
    if (value !== undefined) item.textContent = value;
    if (className) item.className = className;
    return item;
  };
  const pct = v => (v === null || v === undefined) ? '—' : (Math.round(v * 1000) / 10).toFixed(1) + '%';
  const season = s => String(s).slice(0, 4) + '-' + String(s).slice(6, 8);
  const local = v => window.IceDates ? window.IceDates.dateTime(v) : new Date(v).toLocaleString([], {weekday: 'short', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', timeZoneName: 'short'});
  const box = (title, value) => { const a = make('article'); a.append(make('span', title), make('strong', value)); return a; };

  async function nextCapture(section) {
    // Today's (New York) board: the earliest game still waiting for its five-hour capture.
    const note = make('p', 'Today’s picks are saved 5 hours before each game.', 'backtest-next');
    note.id = 'backtest-next';
    section.append(note);
    try {
      const day = new Intl.DateTimeFormat('en-CA', {timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit'}).format(new Date());
      const response = await fetch('/api/goals?' + new URLSearchParams({sport: 'nhl', competition: 'nhl', action: 'board', date: day}));
      if (!response.ok) return;
      const records = (await response.json()).fixed_pair?.records || [];
      const waiting = records.filter(r => r.result === 'scheduled').map(r => new Date(r.start_time_utc).valueOf() - 5 * 3600000).sort((a, b) => a - b);
      const saved = records.filter(r => r.prediction).length;
      if (waiting.length) note.textContent = `Today’s picks are saved 5 hours before each game; next capture at ${local(Math.max(waiting[0], Date.now()))}. ${saved} of ${records.length} games saved so far.`;
      else if (records.length) note.textContent = `Today’s picks are saved 5 hours before each game. All ${records.length} games today have passed their capture time.`;
      else note.textContent = 'Today’s picks are saved 5 hours before each game. There are no NHL games today.';
    } catch (error) { /* keep the general note */ }
  }

  function goalSection(goal) {
    const section = make('section', undefined, 'backtest'); section.id = 'goal-backtest';
    section.setAttribute('aria-labelledby', 'goal-backtest-title');
    const h = make('h2', 'Tested on past games'); h.id = 'goal-backtest-title';
    section.append(h);
    if (!goal?.held_out) { section.append(make('p', 'The past-game test results are not available on this server.')); return section; }
    const g = goal.held_out, seasons = (goal.held_out_seasons || []).map(season).join(', ');
    section.append(make('p', `The goal model was tested on ${g.games.toLocaleString()} past NHL games it never saw while learning (seasons ${seasons}). Each game was predicted only from games played before it.`));
    const grid = make('div', undefined, 'backtest-grid');
    grid.append(box('Games tested', g.games.toLocaleString()), box('Exact score right', pct(g.exact_score)),
      box('Winner right', pct(g.winner)), box('Average goals off (per team)', g.goals_off_per_team.toFixed(2)));
    section.append(grid);
    const t = goal.this_season;
    if (t) section.append(make('p', `This season so far, same test: ${t.games} games, exact score ${pct(t.exact_score)}, winner ${pct(t.winner)}, ${t.goals_off_per_team.toFixed(2)} goals off per team.`));
    if (goal.examples?.length) {
      const table = make('table'), head = make('tr');
      for (const label of ['Date', 'Game', 'Predicted', 'Real score', 'Result']) head.append(make('th', label));
      const thead = make('thead'); thead.append(head); const body = make('tbody');
      for (const e of goal.examples) {
        const row = make('tr');
        row.append(make('td', new Date(e.date + 'T12:00:00Z').toLocaleDateString([], {month: 'short', day: 'numeric', year: 'numeric'})), make('td', `${e.away} @ ${e.home}`),
          make('td', `${e.away} ${e.predicted[1]} – ${e.predicted[0]} ${e.home}`),
          make('td', `${e.away} ${e.actual[1]} – ${e.actual[0]} ${e.home}`),
          make('td', e.exact ? 'Exact score' : `${e.winner_right ? 'Winner right' : 'Winner wrong'} · ${e.goals_off} ${Number(e.goals_off) === 1 ? 'goal' : 'goals'} off`));
        body.append(row);
      }
      table.append(thead, body);
      section.append(make('h3', 'Example past games'), table);
    }
    nextCapture(section);
    return section;
  }

  function winSection(win) {
    const section = make('section', undefined, 'backtest panel'); section.id = 'win-backtest';
    section.setAttribute('aria-labelledby', 'win-backtest-title');
    const h = make('h2', 'Tested on past games'); h.id = 'win-backtest-title';
    section.append(h);
    if (!win?.model) { section.append(make('p', 'The past-game test results are not available on this server.')); return section; }
    const m = win.model, seasons = (win.seasons || []).map(season).join(', ');
    section.append(make('p', `The winner model was tested on ${m.games.toLocaleString()} past NHL games it never saw while learning (seasons ${seasons}), each predicted only from earlier games.`));
    const grid = make('div', undefined, 'backtest-grid');
    grid.append(box('Games tested', m.games.toLocaleString()), box('Winner right', pct(m.accuracy)),
      box('Picks at 60%+ right', pct(m.confident_60.accuracy)), box('Share of games at 60%+', pct(m.confident_60.coverage)));
    section.append(grid);
    const lines = [];
    if (win.home_win_rate) lines.push(`Always picking the home team would have been right ${pct(win.home_win_rate)} of the time.`);
    if (win.previous) lines.push(`The previous model scored ${pct(win.previous.accuracy)} on the same games.`);
    lines.push(`Picks at 65%+ were right ${pct(m.confident_65.accuracy)} of the time on ${pct(m.confident_65.coverage)} of games.`);
    section.append(make('p', lines.join(' ')));
    if (win.this_season) section.append(make('small', `This season so far, same test: ${win.this_season.games} games, ${pct(win.this_season.accuracy)} right.`));
    return section;
  }

  async function start() {
    let data = {};
    try {
      const response = await fetch('/api/backtest');
      if (response.status === 401) return;
      data = await response.json();
    } catch (error) { data = {}; }
    if (page === 'goal-performance') {
      const sections = document.querySelectorAll('main section');
      const anchor = sections[sections.length - 1];
      if (anchor) anchor.after(goalSection(data.goal)); else document.querySelector('main')?.append(goalSection(data.goal));
    } else {
      const anchor = document.querySelector('#performance');
      anchor?.after(winSection(data.win));
    }
  }
  start();
})();
