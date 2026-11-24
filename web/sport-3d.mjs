// Cinematic dashboard scenes for basketball, tennis, volleyball, rugby and table tennis.
// Like the NHL arena, each scene is a dark photographic venue (web/sport-art/<sport>-stadium-v1.png,
// athlete-free) with one hero player. The 3D camera is calibrated to the photo's horizon and height, the
// photo's own hoop/net/table/posts are used as targets, and only the player and ball are rendered on top.
// Motion is procedural: keyframed full-body poses solved by the CC0 Quaternius rig's two-bone IK.
// The player is generic: no real name, likeness, number or logo. Football's files are only imported.
import * as THREE from './vendor/three.module.min.js';
import {loadHumanAssets,createPlayer} from './football-human.mjs?v=turf-human-3';

export const DURATION = 14;
const clamp = (v, a = 0, b = 1) => Math.max(a, Math.min(b, v));
const smooth = p => p * p * (3 - 2 * p);
const ease = (a, b, t) => smooth(clamp((t - a) / (b - a)));
const mix = (a, b, p) => a + (b - a) * p;
const mixV = (a, b, p) => a.map((n, i) => mix(n, b[i], p));
const PHOTO = [1672, 941];

// ---------------------------------------------------------------- keyframes (player-local frame)
// Feet: [x, height above floor, z]; hands: local to the pelvis pivot; z is forward toward the action.
const BASE = {x: 0, z: 0, y: 0, rx: 0, ry: 0, lean: 0, twist: 0, roll: 0, head: 0, spd: 0, legW: 1, armW: 1,
  fL: [-.14, 0, 0], fR: [.14, 0, 0], hL: [-.3, .02, .12], hR: [.3, .02, .12]};
function track(keys) {
  const full = []; let prev = BASE;
  for (const k of keys) { prev = {...prev, ...k}; full.push(prev); }
  return t => {
    if (t <= full[0].t) return full[0];
    for (let i = 1; i < full.length; i++) if (t <= full[i].t) {
      const a = full[i - 1], b = full[i], p = smooth((t - a.t) / Math.max(1e-6, b.t - a.t)), out = {t};
      for (const key of Object.keys(BASE)) out[key] = Array.isArray(a[key]) ? mixV(a[key], b[key], p) : mix(a[key], b[key], p);
      return out;
    }
    return full[full.length - 1];
  };
}
const crouch = (d, extra = {}) => ({y: -d, lean: d * 1.3, fL: [-.16, 0, -.04], fR: [.16, 0, .04], ...extra});

// Camera calibration per photo: eye height (m), horizon row (photo px) and vertical field of view.
// Points are photo pixels (1672×941) projected onto a known height to place the action in the photo.
export const SPORTS_3D = {
  basketball: {kit: ['#d9532b', '#d9532b', '#f2efe6'], ball: {color: '#d9692a', radius: .12},
    cam: {h: 1.25, horizon: 455, fov: 48}, focus: 1120, rim: [1406, 228], contact: 6.05,
    light: {key: '#ffd9a8', rim: '#ffb35c', ambient: '#3a2a1a', dir: [-.4, 1, -1]},
    phases: [[1, 'Generic animated player'], [5, 'Drive to the basket'], [6.4, 'Rise for the jump shot'], [7.6, 'Through the net'], [11.5, 'SCORE · Two points']],
    keys: [
      {t: 0, z: -7.6, spd: 0, legW: 0, hR: [.32, -.05, .3]}, {t: 1, z: -7.6, spd: 0, legW: 0},
      {t: 4.9, z: -.2, spd: 4, legW: 0, hR: [.32, -.05, .32]},
      {t: 5.25, z: 0, spd: 0, legW: 1, ...crouch(.24), hL: [-.13, .3, .32], hR: [.13, .3, .32]},
      {t: 5.55, ...crouch(.3), hL: [-.12, .45, .3], hR: [.12, .45, .3]},
      {t: 5.75, y: .45, lean: -.05, fL: [-.14, .45, -.08], fR: [.14, .45, -.05], hL: [-.12, .95, .2], hR: [.12, .98, .2]},
      {t: 6.05, y: .78, lean: -.08, fL: [-.13, .9, -.18], fR: [.14, .92, -.12], hL: [-.08, 1.02, .22], hR: [.12, 1.05, .3]},
      {t: 6.3, y: .62, fL: [-.14, .7, -.12], fR: [.14, .7, -.1], hL: [-.25, .7, .2], hR: [.14, 1.0, .5]},
      {t: 6.65, y: 0, lean: 0, fL: [-.15, 0, 0], fR: [.15, 0, .05], hL: [-.3, .45, .25], hR: [.2, .85, .5]},
      {t: 6.9, ...crouch(.16), hL: [-.32, .1, .15], hR: [.32, .15, .2]},
      {t: 7.6, y: 0, lean: 0, hL: [-.3, .02, .12], hR: [.3, .02, .12]},
      {t: 8.0, y: .18, fL: [-.14, .18, 0], fR: [.14, .18, 0], hL: [-.35, 1.0, .1], hR: [.35, 1.0, .1], twist: .2},
      {t: 8.3, y: 0, fL: [-.14, 0, 0], fR: [.14, 0, 0], hL: [-.3, .7, .15], hR: [.32, .55, .2], twist: -.2},
      {t: 8.6, y: .2, fL: [-.14, .2, 0], fR: [.14, .2, 0], hL: [-.35, 1.0, .1], hR: [.3, 1.02, .15], twist: .25},
      {t: 8.9, y: 0, fL: [-.14, 0, 0], fR: [.14, 0, 0], hR: [.3, .45, .3], twist: 0},
      {t: 9.3, hR: [.28, .95, .1], hL: [-.3, .05, .12]}, {t: 9.6, hR: [.32, .35, .3]}, {t: 9.9, hR: [.28, .95, .1]},
      {t: 10.4, hR: [.3, .02, .12], hL: [-.3, .02, .12]}, {t: 14}]},
  tennis: {kit: ['#f4f4ef', '#f4f4ef', '#f4f4ef'], racket: 'racket', ball: {color: '#d8f04a', radius: .05},
    cam: {h: 3.0, horizon: 330, fov: 48}, focus: 880, net: [985, 539], player: [880, 860], land: [700, 520], contact: 5.2,
    light: {key: '#eef3ff', rim: '#ffffff', ambient: '#1a2620', dir: [.5, 1, -1]},
    phases: [[1, 'Generic animated player'], [4.3, 'Ready · split step'], [5.6, 'Forehand · full swing'], [6.6, 'Down the line'], [11.5, 'WINNER · Clean winner']],
    keys: [
      {t: 0, x: -.4, ...crouch(.12), hL: [-.15, .25, .38], hR: [.15, .22, .4]},
      {t: 1.2, x: -.4}, {t: 2.2, x: .1, ...crouch(.16)}, {t: 3.2, x: -.2, ...crouch(.12)}, {t: 4.0, x: -.1, ...crouch(.14)},
      {t: 4.3, y: .12, fL: [-.22, .12, 0], fR: [.22, .12, 0], lean: .1},
      {t: 4.45, ...crouch(.2), fL: [-.28, 0, .05], fR: [.26, 0, -.05]},
      {t: 4.85, ...crouch(.18), twist: -1.15, fL: [-.26, 0, .25], fR: [.28, 0, -.18], hL: [-.05, .35, .45], hR: [.62, .22, -.5]},
      {t: 5.05, ...crouch(.16), twist: -.5, hL: [-.25, .3, .4], hR: [.65, .2, .05]},
      {t: 5.2, ...crouch(.12), twist: .1, lean: .2, hL: [-.35, .25, .25], hR: [.5, .35, .55]},
      {t: 5.5, y: -.05, twist: .95, lean: .12, fL: [-.25, 0, .25], fR: [.22, .05, -.1], hL: [-.4, .3, .1], hR: [-.3, .85, .32]},
      {t: 5.9, y: 0, twist: .6, hR: [-.25, .7, .2]},
      {t: 6.6, twist: 0, lean: 0, fL: [-.14, 0, 0], fR: [.14, 0, 0], hL: [-.3, .02, .12], hR: [.3, .1, .2]},
      {t: 7.4, hR: [.32, .95, .1]}, {t: 7.75, hL: [-.32, .3, .3], hR: [.3, .55, .2], twist: -.25},
      {t: 8.1, hL: [-.3, .95, .1], hR: [.32, .98, .1], twist: 0, y: .15, fL: [-.14, .15, 0], fR: [.14, .15, 0]},
      {t: 8.4, y: 0, fL: [-.14, 0, 0], fR: [.14, 0, 0]}, {t: 9.6, hL: [-.3, .02, .12], hR: [.3, .1, .2]}, {t: 14}]},
  volleyball: {kit: ['#2f6fd0', '#1a3c78', '#f2efe6'], ball: {color: '#f1efe6', radius: .105},
    cam: {h: 1.5, horizon: 443, fov: 48}, focus: 1000, postL: [818, 591], postR: [1580, 734], along: .42, contact: 5.32,
    light: {key: '#dfe9ff', rim: '#9cc2ff', ambient: '#16203a', dir: [.3, 1, -1]},
    phases: [[1, 'Generic animated player'], [4.6, 'The approach'], [5.65, 'Jump · spike above the net'], [6.2, 'Kill'], [11.5, 'KILL · Point won']],
    keys: [
      {t: 0, z: -5.2, spd: 0, legW: 0}, {t: 1.5, z: -5.2, spd: 0, legW: 0},
      {t: 4.3, z: -1.15, spd: 3.2, legW: 0},
      {t: 4.6, z: -.55, spd: 0, legW: 1, ...crouch(.18), hL: [-.32, .0, -.2], hR: [.32, .0, -.2]},
      {t: 4.95, z: -.3, ...crouch(.34), lean: .55, hL: [-.3, -.15, -.45], hR: [.3, -.15, -.45]},
      {t: 5.12, z: -.15, y: .45, lean: -.1, fL: [-.14, .45, -.1], fR: [.14, .45, -.1], hL: [-.25, .95, .25], hR: [.35, .98, -.25]},
      {t: 5.32, z: 0, y: .9, lean: .05, twist: .35, fL: [-.12, 1.05, -.25], fR: [.15, 1.0, -.15], hL: [-.3, .6, .35], hR: [.22, 1.0, .42]},
      {t: 5.55, z: .1, y: .62, lean: .25, twist: .5, fL: [-.13, .75, -.15], fR: [.14, .7, -.1], hL: [-.32, .3, .3], hR: [.1, .35, .55]},
      {t: 5.85, z: .15, y: 0, lean: .1, twist: .1, fL: [-.16, 0, .05], fR: [.16, 0, -.05], hL: [-.32, .1, .2], hR: [.25, .05, .3]},
      {t: 6.1, ...crouch(.2)},
      {t: 6.5, y: 0, lean: 0, twist: 0, fL: [-.14, 0, 0], fR: [.14, 0, 0], hL: [-.3, .02, .12], hR: [.3, .02, .12]},
      {t: 6.9, y: .25, fL: [-.14, .25, 0], fR: [.14, .25, 0], hL: [-.38, 1.02, .1], hR: [.38, 1.02, .1]},
      {t: 7.2, y: 0, fL: [-.14, 0, 0], fR: [.14, 0, 0], hL: [-.3, .6, .2], hR: [.3, .6, .2]},
      {t: 7.5, y: .25, fL: [-.14, .25, 0], fR: [.14, .25, 0], hL: [-.38, 1.02, .1], hR: [.38, 1.02, .1]},
      {t: 7.8, y: 0, fL: [-.14, 0, 0], fR: [.14, 0, 0]}, {t: 9.5, hL: [-.3, .02, .12], hR: [.3, .02, .12]}, {t: 14}]},
  rugby: {kit: ['#1c2a4a', '#f2efe6', '#1c2a4a'], ball: {color: '#e8dcc0', radius: .14, oval: true},
    cam: {h: 1.15, horizon: 520, fov: 48}, focus: 1230, lineFar: [1449, 604], lineNear: [1600, 900], along: .55,
    light: {key: '#ffcf9c', rim: '#ff9a4a', ambient: '#2a1c22', dir: [.2, .7, -1]},
    phases: [[1, 'Generic animated player'], [3.6, 'Break the line · sidestep'], [6.35, 'Over the line'], [7.2, 'Try grounded'], [11.5, 'TRY · Five points']],
    keys: [
      {t: 0, z: -15, x: 0, spd: 0, legW: 0, hR: [.27, .18, .14], hL: [-.3, .05, .15]}, {t: 1, z: -15, spd: 0, legW: 0},
      {t: 2.8, z: -9, spd: 4.4, legW: 0},
      {t: 3.3, z: -7, x: -.9, ry: -.35, roll: -.15},
      {t: 3.8, z: -5, x: .7, ry: .35, roll: .15, hL: [-.55, .35, .25]},
      {t: 4.3, z: -3.4, x: .3, ry: 0, roll: 0, hL: [-.3, .05, .15]},
      {t: 5.35, z: -1.1, x: 0, spd: 4.4, legW: 0},
      {t: 5.6, z: -.7, spd: 0, legW: 1, y: -.15, lean: .5, rx: .25, hL: [-.15, .25, .45], hR: [.15, .25, .45]},
      {t: 6.0, z: -.1, y: -.48, rx: 1.15, lean: .2, fL: [-.16, .1, -.45], fR: [.16, .12, -.4], hL: [-.14, .5, .5], hR: [.14, .5, .5]},
      {t: 6.3, z: .25, y: -.68, rx: 1.42, lean: 0, fL: [-.16, .05, -.75], fR: [.18, .08, -.7], hL: [-.13, .62, .4], hR: [.13, .62, .4]},
      {t: 7.2}, {t: 7.8, y: -.35, rx: .6, lean: .3, fL: [-.16, 0, .1], fR: [.16, 0, -.2], hL: [-.25, .2, .3], hR: [.28, .4, .25]},
      {t: 8.3, y: 0, rx: 0, lean: 0, fL: [-.14, 0, 0], fR: [.14, 0, 0], hL: [-.3, .05, .15], hR: [.3, .4, .2]},
      {t: 8.7, y: .3, fL: [-.14, .3, -.05], fR: [.14, .3, 0], hL: [-.35, 1.0, .1], hR: [.34, 1.02, .1]},
      {t: 9.0, y: 0, fL: [-.14, 0, 0], fR: [.14, 0, 0]}, {t: 9.4, hL: [-.38, .7, .2]}, {t: 10.2, hL: [-.3, .05, .15], hR: [.3, .1, .2]}, {t: 14}]},
  'table-tennis': {kit: ['#c8343c', '#1d1d22', '#f2efe6'], racket: 'paddle', ball: {color: '#ff9f43', radius: .03},
    cam: {h: 1.45, horizon: 360, fov: 48}, focus: 1080, tableNear: [901, 665], tableNet: [1236, 530], contact: 5.0,
    light: {key: '#ffe2c0', rim: '#ff9a40', ambient: '#20161a', dir: [-.3, 1, -1]},
    phases: [[1, 'Generic animated player'], [4.3, 'Read the spin'], [5.35, 'Forehand loop'], [5.7, 'Over the net'], [11.5, 'POINT · Clean forehand winner']],
    keys: [
      {t: 0, x: .1, ...crouch(.16), hL: [-.18, .3, .4], hR: [.22, .25, .42]},
      {t: 2, x: -.1}, {t: 3.2, x: .15}, {t: 4.0, x: .05, ...crouch(.18)},
      {t: 4.75, ...crouch(.24), twist: -1.0, fL: [-.24, 0, .2], fR: [.26, 0, -.16], hL: [-.1, .3, .45], hR: [.55, -.05, -.25]},
      {t: 5.0, ...crouch(.18), twist: -.2, lean: .25, hL: [-.3, .3, .35], hR: [.42, .35, .38]},
      {t: 5.25, y: -.08, twist: .6, lean: .1, hL: [-.35, .25, .2], hR: [.05, .78, .38]},
      {t: 5.55, y: -.05, twist: .75, hR: [-.18, .9, .25]},
      {t: 6.2, ...crouch(.12), twist: 0, fL: [-.14, 0, 0], fR: [.14, 0, 0], hL: [-.25, .2, .3], hR: [.25, .2, .3]},
      {t: 6.8, y: -.05, lean: .1, hR: [.3, .62, .25], hL: [-.32, .05, .12], twist: -.2},
      {t: 7.05, hR: [.22, .15, .22], twist: .2}, {t: 7.3, hR: [.3, .62, .25], twist: -.2}, {t: 7.55, hR: [.22, .15, .22], twist: .1},
      {t: 8.2, y: 0, lean: 0, twist: 0, hL: [-.3, .02, .12], hR: [.3, .1, .2]}, {t: 14}]},
};
for (const s of Object.values(SPORTS_3D)) s.sample = track(s.keys);

/** Pure state for a given time; usable without WebGL. */
export function sport3DSceneAt(sport, seconds) {
  const s = SPORTS_3D[sport];
  const t = ((Number.isFinite(seconds) ? seconds : 0) % DURATION + DURATION) % DURATION;
  let phase = 'IceEdge';
  for (const [end, label] of s.phases) if (t < end) { phase = label; break; }
  return {t, k: s.sample(t), phase, fade: ease(0, .5, t) * (1 - ease(13.5, 14, t)), celebrate: ease(7.4, 8, t) * (1 - ease(10.5, 11.5, t))};
}

// ---------------------------------------------------------------- photo calibration
function calibrationCamera(cam) {
  const c = new THREE.PerspectiveCamera(cam.fov, PHOTO[0] / PHOTO[1], .05, 400);
  const f = (PHOTO[1] / 2) / Math.tan(cam.fov * Math.PI / 360);
  c.position.set(0, cam.h, 0); c.rotation.set(-Math.atan((PHOTO[1] / 2 - cam.horizon) / f), 0, 0);
  c.updateMatrixWorld(true); c.updateProjectionMatrix(); return c;
}
/** World point where the photo pixel's ray meets the horizontal plane at height y. */
function photoPoint(calib, [u, v], y) {
  const p = new THREE.Vector3(u / PHOTO[0] * 2 - 1, 1 - v / PHOTO[1] * 2, .5).unproject(calib);
  const dir = p.sub(calib.position).normalize(), d = (y - calib.position.y) / dir.y;
  return calib.position.clone().addScaledVector(dir, d);
}
const yawTo = (from, to) => Math.atan2(to.x - from.x, to.z - from.z);

function layout(sport, s, calib) {
  const L = {};
  if (sport === 'basketball') {
    L.rim = photoPoint(calib, s.rim, 3.05); const rimFloor = L.rim.clone().setY(0);
    const away = new THREE.Vector3(-2.6, 0, 2.2).normalize();
    L.anchor = rimFloor.clone().addScaledVector(away, 4.3); L.ry = yawTo(L.anchor, rimFloor);
  }
  if (sport === 'tennis') {
    const netFloor = photoPoint(calib, s.net, .914).setY(0);
    L.anchor = photoPoint(calib, s.player, 0); L.ry = yawTo(L.anchor, netFloor); L.net = netFloor;
    L.land = photoPoint(calib, s.land, 0);
  }
  if (sport === 'volleyball') {
    const a = photoPoint(calib, s.postL, 0), b = photoPoint(calib, s.postR, 0), netPoint = a.clone().lerp(b, s.along);
    const along = b.clone().sub(a).normalize(), toward = new THREE.Vector3(-along.z, 0, along.x); // perpendicular to the net
    if (toward.dot(new THREE.Vector3().sub(netPoint)) < 0) toward.negate(); // point toward the camera side
    L.anchor = netPoint.clone().addScaledVector(toward, .75); L.ry = yawTo(L.anchor, netPoint); L.net = netPoint;
    L.land = netPoint.clone().addScaledVector(toward, -3.2).addScaledVector(along, -.6);
  }
  if (sport === 'rugby') {
    const far = photoPoint(calib, s.lineFar, 0), near = photoPoint(calib, s.lineNear, 0);
    const point = far.clone().lerp(near, s.along), along = near.clone().sub(far).normalize();
    let across = new THREE.Vector3(along.z, 0, -along.x); if (across.x < 0) across.negate(); // run left → right over the line
    L.anchor = point.clone().addScaledVector(across, -.25); L.ry = Math.atan2(across.x, across.z); L.line = point;
  }
  if (sport === 'table-tennis') {
    L.tableY = .762; const near = photoPoint(calib, s.tableNear, L.tableY), net = photoPoint(calib, s.tableNet, L.tableY);
    const axis = net.clone().sub(near).setY(0).normalize();
    L.anchor = net.clone().setY(0).addScaledVector(axis, 1.05).addScaledVector(new THREE.Vector3(axis.z, 0, -axis.x), .25);
    L.ry = Math.atan2(-axis.x, -axis.z); L.near = near; L.net = net; L.axis = axis;
  }
  return L;
}

// ---------------------------------------------------------------- props
const std = (color, extra = {}) => new THREE.MeshStandardMaterial({color, roughness: .6, ...extra});
function addRacket(player, kind) {
  const hand = player.limbs.right.hand, g = new THREE.Group(), head = new THREE.Object3D(), part = (geo, mat, pos, rot) => { const m = new THREE.Mesh(geo, mat); m.position.set(...pos); if (rot) m.rotation.set(...rot); m.castShadow = true; g.add(m); };
  if (kind === 'paddle') {
    part(new THREE.CylinderGeometry(.014, .016, .1, 8), std('#8a6a44'), [0, .05, 0]);
    part(new THREE.CylinderGeometry(.078, .078, .012, 28), std('#c8343c', {roughness: .7}), [0, .17, 0], [Math.PI / 2, 0, 0]);
    head.position.set(0, .17, .02);
  } else {
    part(new THREE.CylinderGeometry(.015, .017, .3, 8), std('#1d1d1f'), [0, .15, 0]);
    part(new THREE.TorusGeometry(.13, .012, 8, 28), std('#d8d8d0', {metalness: .5, roughness: .3}), [0, .45, 0]);
    const strings = new THREE.Mesh(new THREE.CircleGeometry(.12, 20), new THREE.MeshBasicMaterial({color: '#e8f0c0', wireframe: true, transparent: true, opacity: .7})); strings.position.set(0, .45, 0); g.add(strings);
    head.position.set(0, .45, .03);
  }
  g.add(head); hand.add(g); return head;
}
function makeBall(scene, s) {
  const mat = std(s.ball.color, {roughness: .55});
  if (s.ball.color === '#d9692a') {
    const c = document.createElement('canvas'); c.width = 256; c.height = 128; const g = c.getContext('2d'); g.fillStyle = s.ball.color; g.fillRect(0, 0, 256, 128);
    g.strokeStyle = '#2a140a'; g.lineWidth = 4; for (const x of [64, 128, 192]) { g.beginPath(); g.moveTo(x, 0); g.lineTo(x, 128); g.stroke(); } g.beginPath(); g.moveTo(0, 64); g.lineTo(256, 64); g.stroke();
    mat.map = new THREE.CanvasTexture(c); mat.map.colorSpace = THREE.SRGBColorSpace; mat.color.set('#ffffff');
  }
  const m = new THREE.Mesh(new THREE.SphereGeometry(s.ball.radius, 24, 16), mat); m.castShadow = true; scene.add(m);
  if (s.ball.oval) m.scale.set(.68, .68, 1.25);
  return m;
}
function blobTexture() {
  const c = document.createElement('canvas'); c.width = c.height = 128; const g = c.getContext('2d');
  const r = g.createRadialGradient(64, 64, 2, 64, 64, 62); r.addColorStop(0, 'rgba(0,0,0,.75)'); r.addColorStop(.55, 'rgba(0,0,0,.35)'); r.addColorStop(1, 'rgba(0,0,0,0)');
  g.fillStyle = r; g.fillRect(0, 0, 128, 128); return new THREE.CanvasTexture(c);
}

// ---------------------------------------------------------------- ball choreography (world space)
const arcPoint = (a, b, p, h) => { const v = mixV(a, b, p); v[1] += h * Math.sin(Math.PI * p); return v; };
function bounceAfter(from, vel, t, floor, r) {
  let [x, y, z] = from, [vx, vy, vz] = vel, left = t;
  for (let i = 0; i < 6 && left > 0; i++) {
    const tHit = (vy + Math.sqrt(vy * vy + 2 * 9.8 * Math.max(0, y - floor - r))) / 9.8;
    if (left < tHit) return [x + vx * left, y + vy * left - 4.9 * left * left, z + vz * left];
    x += vx * tHit; z += vz * tHit; y = floor + r; vy = -(vy - 9.8 * tHit) * .55; vx *= .8; vz *= .8; left -= tHit;
  }
  return [x, floor + r, z];
}

// ---------------------------------------------------------------- cinematic overlay (grade, vignette, grain)
function addOverlay(canvas) {
  const stage = canvas.parentElement; if (!stage || stage.querySelector('.sport-grade')) return;
  const grade = document.createElement('div'); grade.className = 'sport-grade'; grade.setAttribute('aria-hidden', 'true');
  const noise = document.createElement('canvas'); noise.width = noise.height = 160;
  const g = noise.getContext('2d'), img = g.createImageData(160, 160);
  for (let i = 0; i < img.data.length; i += 4) { const v = Math.random() * 255; img.data[i] = img.data[i + 1] = img.data[i + 2] = v; img.data[i + 3] = 40; }
  g.putImageData(img, 0, 0);
  const grain = document.createElement('div'); grain.className = 'sport-grain'; grain.setAttribute('aria-hidden', 'true'); grain.style.backgroundImage = `url(${noise.toDataURL()})`;
  canvas.style.filter = 'contrast(1.07) saturate(.86) brightness(.9)'; // dark cinematic grade over photo and player alike
  canvas.after(grade, grain);
}

export async function startSport3D(canvas, sport) {
  const s = SPORTS_3D[sport]; if (!s) throw new Error('No 3D scene for ' + sport);
  const photo = await new Promise((resolve, reject) => { const img = new Image(); img.onload = () => resolve(img); img.onerror = () => reject(new Error('Stadium photo unavailable')); img.src = `/sport-art/${sport}-stadium-v1.png`; });
  await loadHumanAssets();
  const renderer = new THREE.WebGLRenderer({canvas, antialias: true, powerPreference: 'high-performance'});
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 1.5)); renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.outputColorSpace = THREE.SRGBColorSpace; renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = .95; renderer.autoClear = false;
  addOverlay(canvas);

  // Background: the photo, slightly softened (a depth-of-field cue so the hero player stays the sharpest thing).
  const soft = document.createElement('canvas'); soft.width = PHOTO[0]; soft.height = PHOTO[1]; const sg = soft.getContext('2d');
  sg.filter = 'blur(1.6px)'; sg.drawImage(photo, 0, 0, PHOTO[0], PHOTO[1]);
  const photoTex = new THREE.CanvasTexture(soft); photoTex.colorSpace = THREE.SRGBColorSpace;
  const bgScene = new THREE.Scene(), bgCam = new THREE.OrthographicCamera(0, 1, 0, -1, -1, 1);
  const bgPlane = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), new THREE.MeshBasicMaterial({map: photoTex, toneMapped: false, depthTest: false}));
  bgScene.add(bgPlane);

  // Scene with only the hero player and ball, lit to match the photo.
  const calib = calibrationCamera(s.cam), L = layout(sport, s, calib);
  const scene = new THREE.Scene();
  scene.add(new THREE.HemisphereLight('#c8d2e2', s.light.ambient, .55));
  const key = new THREE.DirectionalLight(s.light.key, 2.1); key.castShadow = true; key.shadow.mapSize.set(2048, 2048);
  Object.assign(key.shadow.camera, {left: -4, right: 4, top: 4, bottom: -4, near: .5, far: 40}); key.shadow.normalBias = .02; key.shadow.radius = 6;
  const rim = new THREE.DirectionalLight(s.light.rim, 2.6), fill = new THREE.DirectionalLight('#9fb2cc', .35);
  scene.add(key, key.target, rim, rim.target, fill, fill.target);
  const catcher = new THREE.Mesh(new THREE.PlaneGeometry(40, 40), new THREE.ShadowMaterial({opacity: .42})); catcher.rotation.x = -Math.PI / 2; catcher.receiveShadow = true; scene.add(catcher);
  const blob = new THREE.Mesh(new THREE.PlaneGeometry(1.3, 1.3), new THREE.MeshBasicMaterial({map: blobTexture(), transparent: true, depthWrite: false})); blob.rotation.x = -Math.PI / 2; scene.add(blob);
  const ball = makeBall(scene, s);
  const ballShadow = new THREE.Mesh(new THREE.PlaneGeometry(.5, .5), new THREE.MeshBasicMaterial({map: blobTexture(), transparent: true, depthWrite: false})); ballShadow.rotation.x = -Math.PI / 2; scene.add(ballShadow);
  const player = createPlayer({shirt: s.kit[0], shorts: s.kit[1], socks: s.kit[2], number: '', name: '', skin: '#9c6e52', hairColor: '#1e1712'});
  player.body.traverse(o => { if (o.isMesh && o.material?.roughness !== undefined) o.material.roughness = Math.max(.75, o.material.roughness); });
  scene.add(player.group);
  const racketHead = s.racket ? addRacket(player, s.racket) : null;
  if (sport === 'table-tennis') { // invisible stand-in for the photo's table: hides what is behind it (depth only)
    // The photo shows the table from its near edge to the net, so the stand-in covers exactly that part.
    const span = L.near.distanceTo(L.net), mid = L.near.clone().lerp(L.net, .5);
    const occluder = new THREE.Mesh(new THREE.BoxGeometry(1.525, L.tableY, span), new THREE.MeshBasicMaterial({colorWrite: false}));
    occluder.position.set(mid.x, L.tableY / 2, mid.z); occluder.rotation.y = Math.atan2(L.axis.x, L.axis.z); occluder.renderOrder = -1; scene.add(occluder);
  }
  if (new URLSearchParams(location.search).get('scene_debug') === '1') { // calibration aid
    const grid = new THREE.GridHelper(30, 30, '#00ffaa', '#00ffaa'); grid.material.transparent = true; grid.material.opacity = .35; scene.add(grid);
    for (const p of Object.values(L)) if (p?.isVector3) { const m = new THREE.Mesh(new THREE.SphereGeometry(.12), new THREE.MeshBasicMaterial({color: '#ff00aa'})); m.position.copy(p); scene.add(m); }
  }

  const camera = new THREE.PerspectiveCamera(s.cam.fov, PHOTO[0] / PHOTO[1], .05, 400);
  camera.position.copy(calib.position); camera.quaternion.copy(calib.quaternion);
  const preference = matchMedia('(prefers-reduced-motion: reduce)');
  const buttons = ['#arena-toggle', '#motion-toggle'].map(id => document.querySelector(id)).filter(Boolean);
  const phaseLabel = document.querySelector('#arena-phase'), progress = document.querySelector('.arena-progress i');
  const POSTER = s.contact || 6.2, seek = Number(new URLSearchParams(location.search).get('scene_t'));
  let elapsed = seek > 0 ? seek : preference.matches ? POSTER : 0, paused = preference.matches || seek > 0, last = null, frame = null, lost = false, W = 1, H = 1;
  const handR = new THREE.Vector3(), handL = new THREE.Vector3(), tmp = new THREE.Vector3();

  function posePlayer(st) {
    const k = st.k, ry = L.ry + k.ry, cos = Math.cos(L.ry), sin = Math.sin(L.ry);
    player.group.position.set(L.anchor.x + k.x * cos + k.z * sin, .94 + k.y, L.anchor.z - k.x * sin + k.z * cos);
    player.group.rotation.set(0, 0, 0); player.group.rotateY(ry); player.group.rotateX(k.rx);
    player.group.updateMatrixWorld(true);
    player.animate({distance: Math.abs(k.z - s.keys[0].z || 0) + Math.abs(k.x) * .5, speed: k.spd, time: st.t});
    const foot = f => [f[0], -.8 + f[1] - k.y, f[2]];
    player.pose({feet: {left: foot(k.fL), right: foot(k.fR)}, hands: {left: k.hL, right: k.hR}, lean: k.lean, twist: k.twist, roll: k.roll, headTilt: k.head, weight: k.legW, armWeight: k.armW});
    player.limbs.right.hand.getWorldPosition(handR); player.limbs.left.hand.getWorldPosition(handL);
  }
  const posedAt = t => { posePlayer(sport3DSceneAt(sport, t)); return (racketHead ? racketHead.getWorldPosition(new THREE.Vector3()) : handR.clone()).toArray(); };
  const contact = s.contact ? posedAt(s.contact) : null;
  const release = sport === 'basketball' ? (posePlayer(sport3DSceneAt(sport, 6.05)), handR.clone().add(handL).multiplyScalar(.5).add(new THREE.Vector3(0, .15, 0)).toArray()) : null;

  function ballAt(st) {
    const t = st.t, r = s.ball.radius;
    if (sport === 'basketball') {
      if (t < 1 || t > 13.2) return null;
      if (t < 5.2) { const p = (t * 2) % 1, tri = 1 - Math.abs(1 - 2 * p), top = handR.clone().add(new THREE.Vector3(0, -.13, 0)); return [top.x, mix(top.y, r, tri), top.z]; }
      if (t < 6.05) return handR.clone().add(handL).multiplyScalar(.5).add(new THREE.Vector3(0, .15, 0)).toArray();
      const rimTop = [L.rim.x, L.rim.y + .08, L.rim.z];
      if (t < 7.25) return arcPoint(release, rimTop, (t - 6.05) / 1.2, 1.3);
      if (t < 7.55) return [L.rim.x, mix(rimTop[1], L.rim.y - .55, (t - 7.25) / .3), L.rim.z];
      return bounceAfter([L.rim.x, L.rim.y - .55, L.rim.z], [.4, -1, .9], t - 7.55, 0, r);
    }
    if (sport === 'tennis') {
      if (t < 2.4 || t > 12.5) return null;
      const far = L.net.clone().addScaledVector(L.net.clone().sub(L.anchor).setY(0).normalize(), 9).setY(1.1).toArray();
      const bounce = L.anchor.clone().lerp(L.net, .28).setY(r).toArray();
      if (t < 4.2) return arcPoint(far, bounce, (t - 2.4) / 1.8, 1.5);
      if (t < s.contact) return arcPoint(bounce, contact, (t - 4.2) / (s.contact - 4.2), .5);
      const land = L.land.clone().setY(r).toArray();
      if (t < 6.35) return arcPoint(contact, land, (t - s.contact) / (6.35 - s.contact), 1.3);
      return bounceAfter(land, [(land[0] - contact[0]) * .3, 3, (land[2] - contact[2]) * .3], t - 6.35, 0, r);
    }
    if (sport === 'volleyball') {
      if (t < 3.6 || t > 12.5) return null;
      const setter = L.net.clone().lerp(L.anchor, .5).add(new THREE.Vector3(2, 2.1, 0)).toArray(), top = [contact[0], contact[1] + 1.4, contact[2]];
      if (t < s.contact) { const p = (t - 3.6) / (s.contact - 3.6); return p < .7 ? arcPoint(setter, top, p / .7, .6) : mixV(top, contact, smooth((p - .7) / .3)); }
      const land = L.land.clone().setY(r).toArray();
      if (t < 5.62) return mixV(contact, land, (t - s.contact) / (5.62 - s.contact));
      return bounceAfter(land, [(land[0] - contact[0]) * .4, 4, (land[2] - contact[2]) * .4], t - 5.62, 0, r);
    }
    if (sport === 'rugby') {
      if (t < 1 || t > 13.2) return null;
      if (t < 5.6) return handR.clone().add(new THREE.Vector3(0, .08, 0)).toArray();
      const both = handR.clone().add(handL).multiplyScalar(.5);
      if (t < 6.3) return both.toArray();
      if (t < 8.0) return [both.x, Math.max(r * .7, Math.min(both.y, .2)), both.z];
      if (t < 8.6) return both.toArray();
      return handR.clone().add(new THREE.Vector3(0, .12, 0)).toArray();
    }
    if (sport === 'table-tennis') {
      if (t < 3.6 || t > 12.5) return null;
      const y = L.tableY, from = L.near.clone().addScaledVector(L.axis, -.3).setY(y + .3).toArray();
      const bounce = L.net.clone().addScaledVector(L.axis, .35).setY(y + r).toArray();
      if (t < 4.65) return arcPoint(from, bounce, (t - 3.6) / 1.05, .25);
      if (t < s.contact) return arcPoint(bounce, contact, (t - 4.65) / (s.contact - 4.65), .12);
      const back = L.near.clone().lerp(L.net, .4).setY(y + r).toArray();
      if (t < 5.55) return arcPoint(contact, back, (t - s.contact) / (5.55 - s.contact), .3);
      return bounceAfter(back, [-L.axis.x * 2.5, 1.8, -L.axis.z * 2.5], t - 5.55, 0, r);
    }
    return null;
  }

  function frameView(t) {
    // Cover-fit the photo, then a slow cinematic push and drift; the 3D camera uses the same window.
    const cover = Math.max(W / PHOTO[0], H / PHOTO[1]), push = 1.02 + .07 * smooth(clamp(t / DURATION));
    const fw = PHOTO[0] * cover * push, fh = PHOTO[1] * cover * push;
    // Centre the crop on the action (s.focus, photo px) where the frame is narrower than the photo.
    // On narrow (phone) frames the crop follows the player, like a camera operator panning with the action.
    const narrow = clamp((1.3 - W / H) / .8), seen = player.group.position.clone();
    if (ball.visible) seen.lerp(ball.position, .5); seen.project(calib);
    const focusU = mix(s.focus, (seen.x + 1) / 2 * PHOTO[0], narrow * .85);
    const ox = clamp(focusU / PHOTO[0] * fw - W / 2 + Math.sin(t * .22) * .012 * fw, 0, fw - W), oy = (fh - H) / 2 + Math.sin(t * .17) * .006 * fh;
    camera.setViewOffset(fw, fh, ox, oy, W, H);
    bgCam.left = 0; bgCam.right = W; bgCam.top = 0; bgCam.bottom = -H; bgCam.updateProjectionMatrix();
    bgPlane.scale.set(fw, fh, 1); bgPlane.position.set(fw / 2 - ox, -(fh / 2 - oy), 0);
  }

  function draw() {
    const st = sport3DSceneAt(sport, elapsed);
    posePlayer(st);
    const b = ballAt(st);
    ball.visible = ballShadow.visible = !!b;
    if (b) { ball.position.set(...b); ballShadow.position.set(b[0], .004, b[2]); const h = clamp(b[1] / 4); ballShadow.material.opacity = .55 * (1 - h); ballShadow.scale.setScalar(.4 + h * 1.6); }
    ball.rotation.set(st.t * 7, st.t * 2.5, 0);
    const p = player.group.position, d = new THREE.Vector3(...s.light.dir).normalize();
    key.position.copy(p).addScaledVector(d, -12).setY(p.y + 10); key.target.position.copy(p);
    rim.position.copy(p).addScaledVector(d, 10).setY(p.y + 6); rim.target.position.copy(p); // back light from the photo's floodlights
    fill.position.copy(camera.position).setY(3); fill.target.position.copy(p);
    blob.position.set(p.x, .003, p.z); blob.material.opacity = .9 - clamp((p.y - .94) * .8, 0, .6); blob.scale.setScalar(1 + clamp(p.y - .94, 0, 1));
    catcher.position.set(p.x, 0, p.z);
    frameView(st.t);
    renderer.clear(); renderer.render(bgScene, bgCam); renderer.render(scene, camera);
    canvas.style.opacity = String(Math.max(.15, st.fade));
    if (phaseLabel) phaseLabel.textContent = lost ? '3D graphics paused · reload to retry' : st.phase;
    if (progress) progress.style.transform = `scaleX(${st.t / DURATION})`;
    document.body.classList.toggle('intro-finished', st.t >= 3);
  }
  function tick(now) { frame = null; if (paused || document.hidden || lost) { last = null; return; } if (last !== null) elapsed += Math.min(.1, (now - last) / 1000); last = now; draw(); frame = requestAnimationFrame(tick); }
  function sync() { if (frame !== null) cancelAnimationFrame(frame); frame = null; last = null; for (const b of buttons) { b.textContent = paused ? 'Play animation' : 'Pause animation'; b.setAttribute('aria-pressed', String(paused)); } document.body.classList.toggle('motion-paused', paused); draw(); if (!paused && !document.hidden && !lost) frame = requestAnimationFrame(tick); }
  function resize() { W = Math.max(1, canvas.clientWidth); H = Math.max(1, canvas.clientHeight); renderer.setSize(W, H, false); draw(); }
  for (const b of buttons) b.addEventListener('click', () => { paused = !paused; sync(); });
  preference.addEventListener('change', () => { paused = preference.matches; if (paused) elapsed = POSTER; sync(); });
  document.addEventListener('visibilitychange', sync); window.addEventListener('resize', resize);
  canvas.addEventListener('webglcontextlost', e => { e.preventDefault(); lost = true; paused = true; if (frame !== null) cancelAnimationFrame(frame); frame = null; if (phaseLabel) phaseLabel.textContent = '3D graphics unavailable · reload to retry'; });
  canvas.addEventListener('webglcontextrestored', () => { lost = false; resize(); sync(); });
  resize(); sync();
  return {renderer, scene, camera, renderAt(seconds) { elapsed = seconds; draw(); }};
}
