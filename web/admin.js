'use strict';
(() => {
  const $ = (id) => document.getElementById(id);
  const say = (text) => { $('admin-message').textContent = text; };

  function el(tag, text, attrs = {}) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = String(text);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    return node;
  }

  function table(headers, rows) {
    const t = el('table', null, { class: 'admin-table' });
    const head = t.createTHead().insertRow();
    headers.forEach((h) => head.appendChild(el('th', h)));
    const body = t.createTBody();
    rows.forEach((cells) => {
      const row = body.insertRow();
      cells.forEach((cell) => {
        const td = row.insertCell();
        if (cell instanceof Node) td.appendChild(cell); else td.textContent = cell == null ? '—' : String(cell);
      });
    });
    return t;
  }

  const pct = (v) => (v == null ? '—' : `${(v * 100).toFixed(1)}%`);
  const when = (v) => (v ? new Date(v).toLocaleString() : '—');

  async function api(path, body) {
    const response = await fetch(path, body ? {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), credentials: 'same-origin',
    } : { credentials: 'same-origin' });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
    return data;
  }

  function renderSummary(s) {
    const service = s.service || {};
    const issues = service.issues || [];
    $('admin-health').replaceChildren(
      el('p', `Status: ${service.status || 'unknown'} · checked ${when(s.checked_at)}`),
      el('p', issues.length ? `Issues: ${issues.join(', ')}` : 'No issues reported by the background workers.'),
    );
    const rows = Object.entries(s.coverage || {}).sort().map(([sport, c]) => (
      sport === 'nhl' ? [sport, c.picks, `${c.captured} captured`, c.excluded]
        : [sport, c.picks, `${c.open} waiting for result`, c.voided]));
    $('admin-coverage').replaceChildren(rows.length
      ? table(['Sport', 'Saved picks', 'State', 'Voided / excluded'], rows) : el('p', 'No upcoming picks saved.'));
    const gaps = s.missing_picks || { checked: 0, missing: [] };
    const gapNodes = [el('p', gaps.missing.length
      ? `${gaps.missing.length} of ${gaps.checked} games (yesterday to 2 days ahead) are missing a pick:`
      : `Daily check passed: all ${gaps.checked} games (yesterday to 2 days ahead) have a winner pick and a goal pick.`)];
    if (gaps.missing.length) {
      gapNodes.push(table(['Sport', 'Match', 'Start', 'Winner', 'Goal', 'Why'], gaps.missing.map((g) => [
        `${g.sport} (${g.competition})`, g.match, when(g.start), g.winner_pick ? 'Yes' : 'No', g.goal_pick ? 'Yes' : 'No', g.reason || 'Waiting'])));
    }
    $('admin-coverage').append(...gapNodes);
    const w = s.nhl_winner || {};
    const a = s.nhl_capture_audit;
    const nhl = [el('p', w.error ? `Winner record unavailable: ${w.error}`
      : `Winner picks: ${w.success_points ?? 0} right, ${w.failure_points ?? 0} wrong (${pct(w.accuracy)}), ${w.pending ?? 0} pending.`)];
    if (w.last_days && w.last_days.length) {
      nhl.push(table(['Day', 'Right', 'Wrong', 'Pending'], w.last_days.map((d) => [d.date, d.success_points, d.failure_points, d.pending])));
    }
    if (a) {
      nhl.push(el('p', `Goal-pick capture audit (${when(a.checked_at)}): ${a.captured} captured, ${a.captures_missing} missed, `
        + `${a.official_finals_verified} results verified, ${a.results_pending} pending.`));
      if (a.missed_unrecoverable && a.missed_unrecoverable.length) {
        nhl.push(el('p', `Missed (unrecoverable, no pick saved in time; excluded from accuracy): ${a.missed_unrecoverable.length} games - ${a.missed_unrecoverable.join(', ')}`));
      }
      if (a.recent_errors && a.recent_errors.length) nhl.push(el('p', `Latest audit notes: ${a.recent_errors.join('; ')}`));
    }
    $('admin-nhl').replaceChildren(...nhl);
  }

  function renderUsers(data) {
    const rows = data.users.map((u) => {
      const actions = el('span');
      if (u.id === data.me || u.admin) {
        actions.textContent = u.id === data.me ? 'You' : 'Admin';
      } else {
        const out = el('button', 'Sign out', { type: 'button' });
        out.addEventListener('click', () => act('/api/admin/sign-out-user', u, `Sign ${u.email} out of every device?`));
        const del = el('button', 'Delete', { type: 'button', class: 'danger' });
        del.addEventListener('click', () => act('/api/admin/delete-user', u, `Permanently delete ${u.email}? This cannot be undone.`));
        actions.append(out, ' ', del);
      }
      return [u.email + (u.test_account ? ' (test)' : ''), when(u.created_at), u.email_verified_at ? 'Yes' : 'No',
        u.providers || 'Password', u.sessions, actions];
    });
    $('admin-users').replaceChildren(table(['Email', 'Created', 'Verified', 'Sign-in', 'Active sessions', ''], rows));
  }

  async function act(path, user, question) {
    if (!window.confirm(question)) return;
    try {
      await api(path, { user_id: user.id });
      say(`Done: ${user.email}`);
      await load();
    } catch (error) { say(error.message); }
  }

  async function load() {
    try {
      const [summary, users] = await Promise.all([api('/api/admin/summary'), api('/api/admin/users')]);
      renderSummary(summary);
      renderUsers(users);
    } catch (error) { say(error.message); }
  }

  $('admin-refresh').addEventListener('click', () => { say(''); load(); });
  load();
})();
