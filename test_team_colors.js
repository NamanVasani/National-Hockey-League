'use strict';
// Win-chance bars: every matchup must show two clearly different colours, readable on both themes.
const assert = require('assert');
const colors = require('./web/team-colors.js');
const codes = Object.keys(colors.TEAMS);
assert.strictEqual(codes.length, 32, 'all 32 clubs, UTA included');
assert.ok(codes.includes('UTA'));
for (const code of codes) for (const value of colors.TEAMS[code]) assert.match(value, /^#[0-9A-F]{6}$/);
let worst = Infinity;
for (const theme of ['light', 'dark']) {
  const surface = theme === 'dark' ? '#25292F' : '#FFFDF8';
  for (const away of codes) for (const home of codes) {
    if (away === home) continue;
    const pair = colors.pair(away, home, theme);
    const gap = colors.distance(pair.away, pair.home);
    worst = Math.min(worst, gap);
    assert.ok(gap >= colors.SIMILAR - 0.5, `${away}@${home} ${theme}: colours too alike (${gap.toFixed(1)})`);
    assert.ok(colors.contrast(pair.away, pair.awayText) >= 4.5, `${away}@${home} ${theme}: away text contrast`);
    assert.ok(colors.contrast(pair.home, pair.homeText) >= 4.5, `${away}@${home} ${theme}: home text contrast`);
    assert.ok(colors.contrast(pair.away, surface) >= 1.4 && colors.contrast(pair.home, surface) >= 1.4, `${away}@${home} ${theme}: bar invisible on card`);
  }
}
// Same-colour clubs switch the home side away from the shared primary.
assert.notStrictEqual(colors.pair('CAR', 'NJD', 'light').home, colors.pair('CAR', 'NJD', 'light').away);
assert.strictEqual(colors.pair('BOS', 'TOR', 'light').away, '#FFB81C');
console.log(`team colours ok · smallest gap ${worst.toFixed(1)} · e.g. CAR@NJD`, colors.pair('CAR', 'NJD', 'light'), 'TOR@VAN', colors.pair('TOR', 'VAN', 'dark'));
