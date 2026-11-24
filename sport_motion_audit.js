'use strict';
// Frame-by-frame audit of the five AI tribute scenes (web/sport-motion.js): every figure, the ball and their
// relation to the photo's floor, sampled every 0.05 s over the 14 s loop. Used by test_sport_motion.js;
// `node sport_motion_audit.js` prints the numbers and every issue found.
const M = require('./web/sport-motion.js');
const {sportsSceneAt, contactPoint, figureOf, figureScale, groundShadow, perMetre, lineV,
  SPORT_PROFILES, POSE_BOUNDS, POSE_SPAN, POSE_MOTION, CONTACTS, SPORTS_DURATION, FADE} = M;
const STEP = .05, VIEW = [1048, 822]; // desktop dashboard canvas (CSS px)

function view(profile, scene) { // visible photo rectangle for the desktop canvas
  const [cx, cy, zoom] = scene.camera, push = 1 + .03 * Math.sin(Math.PI * scene.t / SPORTS_DURATION);
  const cover = Math.max(VIEW[0] / 1672, VIEW[1] / 941) * zoom * push, w = VIEW[0] / cover, h = VIEW[1] / cover;
  const x0 = Math.max(0, Math.min(1672 - w, cx - w / 2)), y0 = Math.max(0, Math.min(941 - h, cy - h / 2));
  return [x0, y0, x0 + w, y0 + h];
}
function box(sport, actor, state) { // body box in photo px: [x0, y0, x1, y1]
  const s = figureScale(sport, actor, state.v), b = POSE_BOUNDS[sport][state.pose], span = POSE_SPAN[sport][state.pose], m = perMetre(SPORT_PROFILES[sport], state.v);
  const feet = state.v - state.lift * m;
  return [state.x + (span[0] - b[0]) * 443.5 * s, feet - (b[2] - b[1]) * 443.5 * s, state.x + (span[1] - b[0]) * 443.5 * s, feet];
}
const area = r => Math.max(0, r[2] - r[0]) * Math.max(0, r[3] - r[1]);
const meet = (a, b) => [Math.max(a[0], b[0]), Math.max(a[1], b[1]), Math.min(a[2], b[2]), Math.min(a[3], b[3])];
const inside = (r, x, y, pad = 0) => x > r[0] - pad && x < r[2] + pad && y > r[1] - pad && y < r[3] + pad;

function audit(sport) {
  const pr = SPORT_PROFILES[sport], issues = [], n = Math.round(SPORTS_DURATION / STEP);
  const actors = [figureOf(sport, 'hero'), ...pr.cast], motion = POSE_MOTION[sport];
  const worst = {footFloat: 0, liftStep: 0, teleport: 0, speed: 0, accel: 0, slide: 0, ballStep: 0, ballContact: 0, bounce: 0, heroCovered: 0, castCovered: 0};
  const seen = new Map(); // one line per kind of problem, with the time range it covers
  const add = msg => { const at = msg.match(/at ([\d.]+)$/), key = msg.replace(/ at [\d.]+$/, '').replace(/\d+(\.\d+)?(px|%| h\/s²?)/g, '#');
    const time = at ? +at[1] : null, entry = seen.get(key);
    if (!entry) { seen.set(key, {msg, from: time, to: time}); return; }
    if (time !== null) { entry.to = time; } };
  const states = []; for (let k = 0; k <= n; k++) states.push(sportsSceneAt(sport, Math.min(k * STEP, SPORTS_DURATION - 1e-6)));
  const figures = scene => [scene.player, ...scene.cast];
  for (let k = 0; k <= n; k++) {
    const scene = states[k], t = scene.t, rect = view(pr, scene), visibleScene = scene.player.alpha > .05;
    figures(scene).forEach((st, i) => {
      const actor = actors[i], id = actor.id, m = perMetre(pr, st.v), height = actor.metres * m * actor.gain, code = motion[st.pose];
      const onFrame = box(sport, actor, st)[2] > 0 && box(sport, actor, st)[0] < 1672;
      // Feet on the floor unless inside a deliberate jump.
      if (!st.airborne && st.lift !== 0) { worst.footFloat = Math.max(worst.footFloat, st.lift * m); add(`${id} floats ${(st.lift * m).toFixed(1)}px at ${t.toFixed(2)}`); }
      if (code === 'J' && !st.airborne && onFrame) {
        const landed = actor.keys.some(key => key.land && key.t <= t && key.pose === st.pose);
        if (!landed && st.blend >= 1) add(`${id} shows airborne pose ${st.pose} on the floor at ${t.toFixed(2)}`);
      }
      if (st.airborne && code !== 'J' && st.blend >= 1) add(`${id} is in the air in floor pose ${st.pose} at ${t.toFixed(2)}`);
      const shadow = groundShadow(sport, actor, st);
      if (Math.abs(shadow.x - st.x) > .01 || Math.abs(shadow.y - st.v) > .01) add(`${id} shadow not under the feet at ${t.toFixed(2)}`);
      if (k === 0 || !visibleScene || states[k - 1].player.alpha <= .05) return;
      const before = figures(states[k - 1])[i], dx = st.x - before.x, dv = st.v - before.v, step = Math.hypot(dx, dv);
      worst.teleport = Math.max(worst.teleport, step);
      worst.liftStep = Math.max(worst.liftStep, Math.abs(st.lift - before.lift) * m);
      if (step > .25 * height) add(`${id} teleports ${step.toFixed(0)}px at ${t.toFixed(2)}`);
      if (Math.abs(st.lift - before.lift) * m > .2 * height) add(`${id} lift jumps at ${t.toFixed(2)}`);
      const speed = step / STEP / height; // body heights per second
      if (onFrame) worst.speed = Math.max(worst.speed, speed);
      if (k > 1 && states[k - 2].player.alpha > .05) {
        const b2 = figures(states[k - 2])[i], accel = Math.hypot(dx - (before.x - b2.x), dv - (before.v - b2.v)) / STEP / STEP / height;
        worst.accel = Math.max(worst.accel, accel);
        if (accel > 40) add(`${id} jerks (${accel.toFixed(0)} h/s²) at ${t.toFixed(2)}`);
      }
      if (!onFrame || st.airborne || before.airborne) return;
      const pose = before.pose === st.pose ? st.pose : null; if (pose === null) return;
      const c = motion[pose];
      const sinceLand = Math.min(...actor.keys.filter(key => key.land && key.t <= t).map(key => t - key.t), 9);
      if ((c === 's' || (c === 'J' && sinceLand > .4)) && step > .5) { worst.slide = Math.max(worst.slide, step); add(`${id} slides ${step.toFixed(1)}px in static pose ${pose} at ${t.toFixed(2)}`); }
      if (step > .5) {
        if (c === 'R' && dx < -.2) add(`${id} moves left in a right-facing run (pose ${pose}) at ${t.toFixed(2)}`);
        if (c === 'L' && dx > .2) add(`${id} moves right in a left-facing pose ${pose} at ${t.toFixed(2)}`);
        if (c === 'C' && (dv < 0 || Math.abs(dx) > 1.5 * dv + .5)) add(`${id} runs toward the camera in pose ${pose} but moves (${dx.toFixed(1)}, ${dv.toFixed(1)}) at ${t.toFixed(2)}`);
        if (c === '*' && speed > 1.3) add(`${id} steps too fast (${speed.toFixed(2)} h/s) in pose ${pose} at ${t.toFixed(2)}`);
      }
    });
    // Depth / net / table side: front figures stand on the camera side of the net (and the ball's side follows its floor point).
    figures(scene).forEach((st, i) => {
      const actor = actors[i];
      if (pr.netLine && st.x > pr.netLine[0][0] && st.x < pr.netLine[1][0]) {
        const near = st.v > lineV(pr.netLine, st.x);
        if (near !== !!actor.front) add(`${actor.id} is drawn on the wrong side of the net at ${t.toFixed(2)}`);
      }
      if (pr.table && (actor.front ? st.v < 700 : st.v > 700)) add(`${actor.id} is on the wrong side of the table at ${t.toFixed(2)}`);
    });
    // Overlap: the legend's torso must stay visible; team-mates / opponents must not hide each other.
    if (visibleScene) {
      const all = figures(scene).map((st, i) => ({st, actor: actors[i], r: box(sport, actors[i], st)})).filter(f => area(meet(f.r, rect)) > .3 * area(f.r));
      const torso = r => [r[0] + (r[2] - r[0]) * .15, r[1] + (r[3] - r[1]) * .12, r[2] - (r[2] - r[0]) * .15, r[1] + (r[3] - r[1]) * .62];
      for (const a of all) for (const b of all) {
        if (a === b || a.st.v <= b.st.v) continue; // a is nearer and hides b
        const covered = area(meet(a.r, torso(b.r))) / (area(torso(b.r)) || 1);
        // A declared drive past a defender (profile.passBy: [id, from, to]) may briefly put the legend behind him.
        const during = id => (pr.passBy || []).some(([who, from, to]) => who === id && t >= from && t <= to);
        // During a declared drive the legend may run in front of the beaten defender (the legend stays fully visible).
        if (a.actor.id === 'hero' && during(b.actor.id)) continue;
        const passing = during(a.actor.id) && b.actor.id === 'hero';
        if (passing && covered <= .8) continue;
        if (b.actor.id === 'hero') worst.heroCovered = Math.max(worst.heroCovered, covered);
        else worst.castCovered = Math.max(worst.castCovered, covered);
        if (covered > (b.actor.id === 'hero' ? .3 : .6)) add(`${a.actor.id} hides ${Math.round(covered * 100)}% of ${b.actor.id} at ${t.toFixed(2)}`);
      }
    }
  }
  // Jumps: takeoff → apex → landing with a landing squash; the contact shadow shrinks and fades in the air.
  for (const actor of actors) for (const jump of actor.jumps) {
    const st = q => M.figureAt(actor, jump.from + (jump.to - jump.from) * q), top = st(.5), start = st(.001), end = st(.999);
    if (!(top.lift > start.lift && top.lift > end.lift && start.lift < .02 && end.lift < .02)) add(`${actor.id} jump at ${jump.from} has no clean takeoff/apex/landing`);
    const after = M.figureAt(actor, jump.to + .15); if (!(after.squash > 0)) add(`${actor.id} lands at ${jump.to} without a squash`);
    const s0 = groundShadow(sport, actor, start), s1 = groundShadow(sport, actor, top);
    if (!(s1.radius < s0.radius && s1.alpha < s0.alpha)) add(`${actor.id} shadow does not shrink/fade in the air at ${jump.from}`);
  }
  // Ball: always held, dribbled, flying on an arc or on the floor; contacts exact; bounces touch the floor.
  let last = null;
  for (let k = 0; k <= n; k++) {
    const scene = states[k], t = scene.t, ball = scene.ball, rect = view(pr, scene);
    const fading = scene.player.alpha <= .05;
    if (!ball) { if (last && !last.hidden && !fading && inside(rect, last.x, last.y, 10) && last.y < 941) add(`ball vanishes in view at ${t.toFixed(2)}`); last = null; continue; }
    if (!last && k > 0 && !fading && !ball.hidden && inside(rect, ball.x, ball.y, 10) && ball.y < 941 && ball.kind !== 'hold') add(`ball appears in view at ${t.toFixed(2)}`);
    if (ball.kind === 'hold') {
      const seg = pr.ball.find(s => t >= s[1] && t < s[2]), c = contactPoint(sport, t, seg[3]);
      worst.ballContact = Math.max(worst.ballContact, Math.hypot(ball.x - c[0], ball.y - c[1]));
    } else if (last && !fading) {
      const step = Math.hypot(ball.x - last.x, ball.y - last.y); worst.ballStep = Math.max(worst.ballStep, step);
      if (step > 140) add(`ball jumps ${step.toFixed(0)}px at ${t.toFixed(2)}`);
    }
    if (ball.floor && !pr.screen && ball.y + ball.r > ball.floor[1] + 1) add(`ball sinks into the floor at ${t.toFixed(2)}`);
    last = ball;
  }
  // Segment joins: the ball never jumps when it changes from held → dribbled → flying → resting.
  worst.ballJoin = 0;
  for (let i = 1; i < pr.ball.length; i++) {
    const at = pr.ball[i][1]; if (Math.abs(pr.ball[i - 1][2] - at) > 1e-9) continue;
    const a = sportsSceneAt(sport, at - 1e-6).ball, b = sportsSceneAt(sport, at + 1e-6).ball, e = Math.hypot(a.x - b.x, a.y - b.y);
    worst.ballJoin = Math.max(worst.ballJoin, e); if (e > 3) add(`ball jumps ${e.toFixed(0)}px where ${pr.ball[i - 1][0]} becomes ${pr.ball[i][0]} at ${at}`);
  }
  for (const seg of pr.ball) {
    if (seg[0] !== 'fly') continue;
    for (const [end, time, side] of [[seg[3], seg[1], 1], [seg[4], seg[2], -1]]) {
      const ball = sportsSceneAt(sport, time + side * 1e-6).ball;
      if (Array.isArray(end)) {
        if (!pr.screen && end[2] === 0) { const e = Math.abs(ball.y + ball.r - end[1]); worst.bounce = Math.max(worst.bounce, e); if (e > 1) add(`bounce at ${time} misses the floor by ${e.toFixed(1)}px`);
          if (Math.abs(ball.floor[0] - ball.x) > .5) add(`ball shadow not under the bounce at ${time}`); }
        if (pr.screen) { const e = Math.hypot(ball.x - end[0], ball.y - end[1]); worst.bounce = Math.max(worst.bounce, e); }
        continue;
      }
      if (!end.actor) continue;
      const hand = contactPoint(sport, time, end.actor), e = Math.hypot(ball.x - hand[0], ball.y - hand[1]), fig = M.figureAt(figureOf(sport, end.actor), time);
      worst.ballContact = Math.max(worst.ballContact, e);
      if (e > 2) add(`ball misses ${end.actor} by ${e.toFixed(1)}px at ${time}`);
      if (fig.blend < 1) add(`${end.actor} is mid-crossfade at the contact ${time}`);
      if (!CONTACTS[sport][fig.pose]) add(`${end.actor} pose ${fig.pose} has no hand/racket at ${time}`);
    }
  }
  // Reactions follow the event they answer.
  for (const [id, at, event] of pr.reacts || []) {
    if (!(at > event)) add(`${id} reacts at ${at} before the event at ${event}`);
    if (!figureOf(sport, id).keys.some(key => Math.abs(key.t - at) < 1e-9)) add(`${id} has no key at its reaction ${at}`);
  }
  for (const {msg, from, to} of seen.values()) issues.push(from !== null && to !== from ? `${msg.replace(/ at [\d.]+$/, '')} (${from.toFixed(2)}–${to.toFixed(2)} s)` : msg);
  return {sport, worst, issues};
}
if (require.main === module) for (const sport of Object.keys(SPORT_PROFILES)) {
  const {worst, issues} = audit(sport);
  console.log(`\n== ${sport}`, Object.fromEntries(Object.entries(worst).map(([k, v]) => [k, +v.toFixed(2)])));
  for (const issue of issues) console.log('  -', issue);
}
module.exports = {audit, view, box};
