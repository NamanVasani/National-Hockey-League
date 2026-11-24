'use strict';

// AI-created athlete tributes for the basketball, tennis, volleyball, rugby and table-tennis dashboards.
// Names and likenesses were restored at the user's request on 2026-11-18 (see web/sport-art/README.md).
// Each scene composites one transparent sheet (web/sport-art/<sport>-athlete-v1.png, a 4×4 grid: rows 1–2 are the
// legend's eight poses, rows 3–4 eight poses of generic team-mates / opponents) on the athlete-free stadium photo.
// Coordinates are photo pixels (1672×941). Every figure's size follows the photo's perspective:
// height = metres × (floorRow − horizon) / eye height. One shared timeline drives every figure, the ball and the camera.
const SPORTS_DURATION = 14, PHOTO_W = 1672, PHOTO_H = 941, CELL = 443.5, FADE = .08, ROWS = 4;
const clampSport = value => Math.max(0, Math.min(1, value));
const easeSport = (a, b, time) => { const p = clampSport((time - a) / (b - a)); return p * p * (3 - 2 * p); };
const mixSport = (a, b, p) => a + (b - a) * p;

// [feet centre x, figure top, figure bottom] as cell fractions. 0–7: the legend; 8–15: the supporting cast.
const POSE_BOUNDS = {
  basketball: [[0.519, 0.259, 0.882], [0.506, 0.25, 0.897], [0.472, 0.262, 0.904], [0.435, 0.092, 0.837], [0.422, 0.059, 0.789], [0.517, 0.264, 0.911], [0.505, 0.176, 0.902], [0.496, 0.097, 0.895],
    [0.506, 0.023, 0.968], [0.494, 0.002, 0.973], [0.431, 0.029, 0.959], [0.533, 0.018, 0.971], [0.493, 0.205, 0.955], [0.464, 0.007, 0.941], [0.428, 0.138, 0.971], [0.539, 0.038, 0.98],
    [0.499, 0.196, 0.963], [0.399, 0.126, 0.963], [0.401, 0.131, 0.963], [0.5, 0.063, 0.963],
    [0.503, 0.009, 0.963], [0.5, 0.063, 0.963], [0.513, 0.023, 0.963], [0.498, 0.032, 0.963]],
  tennis: [[0.492, 0.032, 0.909], [0.347, 0.038, 0.922], [0.425, 0.041, 0.922], [0.37, 0.027, 0.918], [0.452, 0.005, 0.961], [0.505, 0.018, 0.958], [0.41, 0.034, 0.963], [0.51, 0.005, 0.97],
    [0.541, 0.155, 0.935], [0.515, 0.018, 0.898], [0.445, 0.086, 0.95], [0.431, 0.043, 0.939], [0.51, 0.027, 0.968], [0.334, 0.273, 0.923], [0.495, 0.023, 0.959], [0.509, 0.077, 0.946]],
  volleyball: [[0.516, 0.23, 0.855], [0.539, 0.178, 0.882], [0.526, 0.214, 0.884], [0.451, 0.059, 0.814], [0.39, 0.002, 0.841], [0.493, 0.286, 0.929], [0.49, 0.068, 0.927], [0.496, 0.047, 0.929],
    [0.503, 0.09, 0.937], [0.497, 0.025, 0.944], [0.493, 0.237, 0.923], [0.473, 0.034, 0.849], [0.506, 0.149, 0.966], [0.475, 0.002, 0.944], [0.5, 0.165, 0.963], [0.512, 0.165, 0.963]],
  rugby: [[0.445, 0.016, 0.988], [0.386, 0.02, 0.979], [0.241, 0.029, 0.92], [0.34, 0.313, 0.654], [0.388, 0.185, 0.927], [0.508, 0.014, 0.931], [0.358, 0.0, 0.961], [0.476, 0.0, 0.961],
    [0.414, 0.061, 0.957], [0.48, 0.023, 0.977], [0.343, 0.081, 0.98], [0.461, 0.02, 0.986], [0.33, 0.029, 0.989], [0.45, 0.226, 0.837], [0.372, 0.025, 0.964], [0.5, 0.491, 0.709],
    [0.554, 0.744, 0.963], [0.593, 0.483, 0.963], [0.505, 0.275, 0.963], [0.491, 0.036, 0.963],
    [0.554, 0.386, 0.963], [0.591, 0.194, 0.963], [0.501, 0.009, 0.963], [0.518, 0.014, 0.963]],
  'table-tennis': [[0.574, 0.063, 0.886], [0.385, 0.038, 0.877], [0.49, 0.056, 0.911], [0.54, 0.079, 0.904], [0.578, 0.016, 0.918], [0.523, 0.0, 0.929], [0.589, 0.005, 0.954], [0.577, 0.0, 0.954],
    [0.498, 0.128, 0.946], [0.479, 0.038, 0.957], [0.441, 0.113, 0.946], [0.457, 0.081, 0.941], [0.536, 0.011, 0.968], [0.383, 0.196, 0.923], [0.484, 0.043, 0.966], [0.475, 0.032, 0.971]],
};
// Body width per pose: [left, right] cell fractions (10th–90th percentile of the opaque pixels).
const POSE_SPAN = {
  basketball: [[0.383, 0.661], [0.433, 0.595], [0.415, 0.566], [0.41, 0.534], [0.419, 0.57], [0.404, 0.625], [0.388, 0.602], [0.392, 0.584], [0.43, 0.601], [0.366, 0.616], [0.422, 0.6], [0.405, 0.592], [0.245, 0.725], [0.406, 0.558], [0.316, 0.623], [0.412, 0.628], [0.239, 0.744], [0.271, 0.649], [0.327, 0.647], [0.413, 0.593], [0.374, 0.629], [0.388, 0.611], [0.413, 0.6], [0.417, 0.595]],
  tennis: [[0.322, 0.676], [0.365, 0.67], [0.32, 0.654], [0.248, 0.758], [0.334, 0.589], [0.386, 0.616], [0.352, 0.577], [0.341, 0.613], [0.365, 0.734], [0.375, 0.646], [0.305, 0.679], [0.315, 0.617], [0.399, 0.59], [0.174, 0.747], [0.386, 0.628], [0.417, 0.619]],
  volleyball: [[0.392, 0.661], [0.368, 0.568], [0.437, 0.613], [0.39, 0.564], [0.404, 0.564], [0.392, 0.586], [0.379, 0.57], [0.381, 0.584], [0.333, 0.664], [0.363, 0.634], [0.321, 0.691], [0.369, 0.615], [0.354, 0.669], [0.422, 0.562], [0.401, 0.598], [0.419, 0.591]],
  rugby: [[0.264, 0.682], [0.172, 0.641], [0.163, 0.625], [0.135, 0.824], [0.275, 0.748], [0.23, 0.6], [0.246, 0.652], [0.268, 0.682], [0.318, 0.662], [0.339, 0.587], [0.305, 0.664], [0.338, 0.552], [0.288, 0.635], [0.104, 0.779], [0.257, 0.619], [0.135, 0.831], [0.223, 0.812], [0.309, 0.818], [0.392, 0.672], [0.406, 0.593], [0.293, 0.787], [0.401, 0.746], [0.395, 0.604], [0.356, 0.616]],
  'table-tennis': [[0.336, 0.77], [0.361, 0.682], [0.325, 0.727], [0.34, 0.811], [0.423, 0.811], [0.449, 0.643], [0.359, 0.758], [0.412, 0.703], [0.331, 0.707], [0.368, 0.609], [0.262, 0.682], [0.291, 0.709], [0.318, 0.682], [0.223, 0.713], [0.372, 0.607], [0.378, 0.577]],
};
// What each pose may do on the floor: s = static stance (feet must not slide), R / L = moving right / left,
// C = toward the camera (+v), A = away, * = stepping in any direction, J = airborne pose (only inside a jump).
const POSE_MOTION = {
  basketball: 'sR*JJsss' + 'CsCs*J*s' + 'sR*A' + 'sssA',
  tennis: 's*****ss' + 'ss***Rs*',
  volleyball: 'sR*JJsss' + 'sssJsJss',
  rugby: 'sRRJ*sss' + 'RsRsRJRs' + 'ssss' + 'sssR',
  'table-tennis': 's****sss' + 'ss***Rs*',
};
// Hand / racket / paddle / held-ball points per pose (cell fractions), read from the sheets.
const CONTACTS = {
  basketball: {0: [0.74, 0.6], 1: [0.33, 0.69], 2: [0.55, 0.45], 3: [0.425, 0.08], 4: [0.45, 0.05], 13: [.61, .03]},
  tennis: {2: [0.21, 0.15], 3: [0.825, 0.15], 4: [0.54, 0.05], 8: [.6, .45], 10: [.25, .37], 11: [.79, .29], 13: [.91, .34]},
  volleyball: {3: [0.33, 0.09], 4: [0.71, 0.02], 9: [.5, .07], 10: [.49, .73]},
  rugby: {1: [.6, .35], 2: [.63, .32], 3: [.89, .5], 4: [.235, .88]},
  'table-tennis': {2: [.38, .11], 3: [.1, .37], 4: [.82, .11], 8: [.42, .45], 9: [.67, .06], 11: [.86, .27], 13: [.96, .46]},
};

// keys: from time t the pose is shown with feet at (x, v). Feet move on a monotone cubic through the keys (no
// stop-start at intermediate keys). Jumps: a `takeoff` key starts a parabolic flight that ends at the next `land`
// key (apex in metres, or solved from a `hit` key inside it so the contact point reaches that photo point).
// cast: supporting figures (sheet poses 8–15); ref = the pose whose height is `gain` × the standing height.
// front: drawn in front of the photo's net / table. camera: [t, focus x, focus y, zoom] keys.
// shadow: [length (+ toward camera), skew, opacity]; reflect: mirror opacity on polished floors.
// ball: one continuous list of segments covering every moment the ball exists:
//   ['hold', t0, t1, actor, {hidden}]         held at that figure's hand / racket (follows the pose crossfade)
//   ['dribble', t0, t1, actor, period]          hand → floor beside the feet → hand
//   ['fly', t0, t1, from, to, apex, {...}]      arc; ends are [x, floor row, height of the ball's bottom in m],
//                                               {actor, at} (contact at that moment) or {at: [x, y], v} (photo point)
//   ['rest', t0, t1, [x, floor row]]            lying on the floor
// Table tennis uses photo-space arcs (`screen`) with table-top points; `shade` gives the shadow path on the table.
const SPORT_PROFILES = {
  basketball: {name: 'The guard', headline: ['Rise', 'to the rim.'], action: 'The drive. The rise. The finish at the rim.',
    finish: 'THE FINISH', celebration: 'The arena erupts', color: '#ffae69', metres: 1.822, eye: 1.25, horizon: 455,
    contact: 4.95, poster: 4.95, score: 5.25, tint: [1, .93, .84, .92], ballColor: 'basketball', ballMetres: .24,
    rim: [1406, 236], rimFloor: [1406, 613], shadow: [-.16, -.25, .4], reflect: .12,
    camera: [[0, 820, 560, 1.0], [2.4, 840, 560, 1.0], [3.8, 1020, 520, 1.04], [5.0, 1150, 470, 1.1], [6.6, 1060, 520, 1.02], [12.6, 960, 540, 1.0], [14, 820, 560, 1.0]],
    keys: [{t: 0, pose: 0, x: 760, v: 720}, {t: 2.4, pose: 1, x: 760, v: 720}, {t: 3.2, pose: 1, x: 1040, v: 820}, {t: 3.8, pose: 2, x: 1110, v: 652},
      {t: 4.25, pose: 3, x: 1160, v: 644, rot: 4, takeoff: true}, {t: 4.85, pose: 4, v: 640, hit: [1398, 236], rot: 6},
      {t: 5.55, pose: 5, x: 1330, v: 650, land: true}, {t: 6.3, pose: 6, x: 1330, v: 650}, {t: 9, pose: 7, x: 1330, v: 650}, {t: 14, pose: 7, x: 1330, v: 650}],
    cast: [
      {id: 'wing', ref: 8, gain: .97, metres: 1.98, keys: [{t: 0, pose: 8, x: 1615, v: 590}, {t: 1.0, pose: 8, x: 1615, v: 590}, {t: 5.4, pose: 9, x: 1610, v: 665}, {t: 14, pose: 9, x: 1610, v: 665}]},
      {id: 'trailer', ref: 10, gain: .97, metres: 1.93, keys: [{t: 0, pose: 10, x: 560, v: 585}, {t: 1.0, pose: 10, x: 560, v: 585}, {t: 5.6, pose: 11, x: 575, v: 640}, {t: 14, pose: 11, x: 575, v: 640}]},
      {id: 'help', ref: 12, gain: .78, metres: 2.03, keys: [{t: 0, pose: 12, x: 1480, v: 612}, {t: 4.45, pose: 13, x: 1480, v: 612, takeoff: true, apex: .55},
        {t: 5.2, pose: 20, x: 1488, v: 612, land: true}, {t: 6.1, pose: 22, x: 1488, v: 612}, {t: 7.9, pose: 21, x: 1488, v: 612}, {t: 10.4, pose: 23, x: 1488, v: 612},
        {t: 13.2, pose: 23, x: 1470, v: 592}, {t: 14, pose: 21, x: 1470, v: 592}]},
      {id: 'beaten', ref: 15, gain: .97, metres: 1.98, keys: [{t: 0, pose: 16, x: 975, v: 740}, {t: 2.4, pose: 16, x: 975, v: 740}, {t: 2.55, pose: 17, x: 975, v: 740},
        {t: 2.95, pose: 18, x: 1005, v: 734}, {t: 3.5, pose: 19, x: 965, v: 728}, {t: 5.2, pose: 19, x: 1120, v: 690}, {t: 5.7, pose: 15, x: 1125, v: 688}, {t: 14, pose: 15, x: 1125, v: 688}]},
    ],
    ball: [['hold', 0, 1.0, 'hero'], ['dribble', 1.0, 3.8, 'hero', .4], ['hold', 3.8, 4.95, 'hero'],
      ['fly', 4.95, 5.2, {actor: 'hero', at: 4.95}, {at: [1406, 238], v: 613}, 0], ['fly', 5.2, 5.5, {at: [1406, 238], v: 613}, {at: [1404, 300], v: 613}, 0],
      ['fly', 5.5, 5.85, {at: [1404, 300], v: 613}, [1400, 613, 0], 0], ['fly', 5.85, 6.4, [1400, 613, 0], [1375, 613, 0], 1.0],
      ['fly', 6.4, 6.8, [1375, 613, 0], [1355, 613, 0], .45], ['fly', 6.8, 7.1, [1355, 613, 0], [1342, 613, 0], .18],
      ['fly', 7.1, 8.5, [1342, 613, 0], [1300, 640, 0], 0], ['rest', 8.5, 14, [1300, 640]]],
    reacts: [['wing', 5.4, 5.25], ['trailer', 5.6, 5.25], ['beaten', 2.55, 2.4], ['beaten', 5.7, 5.25], ['help', 4.45, 3.8], ['help', 6.1, 5.25]], passBy: [['beaten', 2.6, 3.75]],
    phases: [[2.4, 'The guard · ready'], [3.8, 'The drive · past the defence'], [4.88, 'Rise over the contest'], [5.55, 'The finish'], [6.3, 'Through the net'], [14, 'The arena erupts']]},
  tennis: {name: 'The champion', headline: ['One swing.', 'Down the line.'], action: 'The split step. The backhand. The winner.',
    finish: 'THE WINNER', celebration: 'The signature fist pump', color: '#d7ef75', metres: 1.746, eye: 3.0, horizon: 330,
    contact: 5.32, poster: 5.32, score: 6.45, tint: [.96, .98, 1, .9], ballColor: 'tennis', ballMetres: .067,
    net: [[607, 532], [1426, 543], [1426, 607], [607, 581]], netShade: .3, tape: [[603, 513], [1430, 523], [1430, 546], [603, 536]],
    netLine: [[607, 581], [1426, 607]], shadow: [-.22, -.3, .5],
    camera: [[0, 800, 610, 1.15], [3.4, 760, 640, 1.18], [4.4, 880, 580, 1.42], [5.35, 920, 545, 1.6], [5.95, 860, 650, 1.18], [6.7, 860, 650, 1.18], [8.0, 930, 525, 1.9], [12.6, 930, 525, 1.9], [14, 800, 610, 1.15]],
    keys: [{t: 0, pose: 0, x: 960, v: 552}, {t: 3.9, pose: 1, x: 960, v: 552}, {t: 4.5, pose: 2, x: 905, v: 552}, {t: 5.15, pose: 3, x: 900, v: 552},
      {t: 5.55, pose: 4, x: 905, v: 552}, {t: 6.4, pose: 5, x: 930, v: 552}, {t: 7.4, pose: 6, x: 950, v: 552}, {t: 9.6, pose: 7, x: 950, v: 552}, {t: 14, pose: 7, x: 950, v: 552}],
    cast: [{id: 'opponent', ref: 14, gain: 1, metres: 1.88, front: true, keys: [{t: 0, pose: 8, x: 640, v: 815}, {t: 3.35, pose: 10, x: 640, v: 815},
      {t: 3.92, pose: 11, x: 646, v: 815}, {t: 4.22, pose: 12, x: 652, v: 815}, {t: 4.75, pose: 8, x: 652, v: 815}, {t: 5.2, pose: 9, x: 652, v: 815},
      {t: 5.6, pose: 13, x: 652, v: 815}, {t: 5.9, pose: 13, x: 720, v: 812}, {t: 7.2, pose: 14, x: 720, v: 812}, {t: 9.4, pose: 15, x: 720, v: 812}, {t: 14, pose: 15, x: 560, v: 800}]}],
    ball: [['hold', 0, 3.35, 'opponent', {hidden: true}], ['hold', 3.35, 3.62, 'opponent'], ['fly', 3.62, 4.02, {actor: 'opponent', at: 3.62}, {actor: 'opponent', at: 4.02}, .25],
      ['fly', 4.02, 4.78, {actor: 'opponent', at: 4.02}, [1010, 562, 0], 1.75], ['fly', 4.78, 5.32, [1010, 562, 0], {actor: 'hero', at: 5.32}, .45],
      ['fly', 5.32, 5.86, {actor: 'hero', at: 5.32}, [1030, 742, 0], 1.25], ['fly', 5.86, 6.45, [1030, 742, 0], [1330, 900, 0], .8],
      ['fly', 6.45, 6.8, [1330, 900, 0], [1480, 1010, .3], .35]],
    reacts: [['opponent', 5.6, 5.32], ['opponent', 7.2, 6.45]],
    phases: [[3.4, 'The champion · ready'], [4.1, 'The opponent attacks'], [5.15, 'Split step · the backhand coils'], [5.6, 'The backhand'], [6.6, 'Down the line · past the lunge'], [14, 'The signature fist pump']]},
  volleyball: {name: 'The spiker', headline: ['Above', 'the net.'], action: 'The approach. The leap. The spike.',
    finish: 'MATCH POINT', celebration: 'The winning-point celebration', color: '#8bd1ff', metres: 1.617, eye: 1.5, horizon: 443,
    contact: 4.66, poster: 4.66, score: 4.95, tint: [.92, .96, 1.04, .9], ballColor: 'volleyball', ballMetres: .21,
    net: [[827, 392], [1470, 266], [1470, 452], [827, 488]], netMask: true, netLine: [[820, 590], [1580, 730]], shadow: [-.12, -.2, .3], reflect: .08,
    camera: [[0, 1000, 480, 1.12], [1.7, 1000, 480, 1.12], [2.55, 900, 470, 1.14], [3.5, 1060, 450, 1.16], [4.62, 1040, 400, 1.3], [5.4, 960, 520, 1.16], [7.0, 1020, 480, 1.22], [12.6, 1020, 480, 1.22], [14, 1000, 480, 1.12]],
    keys: [{t: 0, pose: 0, x: 880, v: 550}, {t: 2.75, pose: 0, x: 880, v: 550}, {t: 2.9, pose: 1, x: 880, v: 550},
      {t: 3.7, pose: 2, x: 905, v: 576}, {t: 4.05, pose: 3, x: 918, v: 584, rot: -3, takeoff: true}, {t: 4.56, pose: 4, v: 586, hit: [1052, 296]},
      {t: 4.98, pose: 5, x: 945, v: 588, land: true}, {t: 5.75, pose: 6, x: 945, v: 588}, {t: 8.2, pose: 7, x: 945, v: 588}, {t: 14, pose: 7, x: 945, v: 588}],
    cast: [
      {id: 'setter', ref: 8, gain: .88, metres: 1.9, keys: [{t: 0, pose: 8, x: 1375, v: 622}, {t: 3.2, pose: 9, x: 1375, v: 622}, {t: 3.75, pose: 8, x: 1375, v: 622},
        {t: 5.45, pose: 11, x: 1375, v: 622, takeoff: true, apex: .35}, {t: 5.9, pose: 8, x: 1375, v: 622, land: true}, {t: 14, pose: 8, x: 1375, v: 622}]},
      {id: 'libero', ref: 10, gain: .74, metres: 1.86, keys: [{t: 0, pose: 10, x: 760, v: 572}, {t: 5.3, pose: 11, x: 760, v: 572, takeoff: true, apex: .35},
        {t: 5.75, pose: 10, x: 760, v: 572, land: true}, {t: 6.25, pose: 11, x: 760, v: 572, takeoff: true, apex: .3}, {t: 6.7, pose: 10, x: 760, v: 572, land: true}, {t: 14, pose: 10, x: 760, v: 572}]},
      {id: 'block-a', ref: 12, gain: .9, metres: 1.98, front: true, keys: [{t: 0, pose: 12, x: 1140, v: 670}, {t: 4.28, pose: 13, x: 1140, v: 670, takeoff: true, apex: .62},
        {t: 5.0, pose: 12, x: 1140, v: 670, land: true}, {t: 5.55, pose: 14, x: 1140, v: 670}, {t: 14, pose: 14, x: 1140, v: 670}]},
      {id: 'block-b', ref: 12, gain: .9, metres: 2.0, front: true, flip: true, keys: [{t: 0, pose: 12, x: 1258, v: 692}, {t: 4.32, pose: 13, x: 1258, v: 692, takeoff: true, apex: .6},
        {t: 5.04, pose: 12, x: 1258, v: 692, land: true}, {t: 5.7, pose: 15, x: 1258, v: 692}, {t: 14, pose: 15, x: 1258, v: 692}]},
    ],
    ball: [['fly', 1.75, 2.55, [1760, 780, 3.2], {actor: 'libero', at: 2.55}, 2.5], ['fly', 2.55, 3.5, {actor: 'libero', at: 2.55}, {actor: 'setter', at: 3.5}, 2.2],
      ['fly', 3.5, 4.66, {actor: 'setter', at: 3.5}, {actor: 'hero', at: 4.66}, 1.6], ['fly', 4.66, 4.95, {actor: 'hero', at: 4.66}, [880, 790, 0], 0],
      ['fly', 4.95, 5.55, [880, 790, 0], [690, 880, 0], .9], ['fly', 5.55, 6.0, [690, 880, 0], [470, 1250, .2], .3]],
    reacts: [['block-a', 4.28, 3.5], ['block-b', 4.32, 3.5], ['libero', 5.3, 4.95], ['setter', 5.45, 4.95], ['hero', 5.75, 4.95], ['block-a', 5.55, 4.95], ['block-b', 5.7, 4.95]],
    phases: [[2.55, 'The spiker · ready'], [3.5, 'The dig'], [4.05, 'The set · the approach'], [4.66, 'The leap · the block rises'], [5.2, 'The spike · past the block'], [14, 'The winning-point celebration']]},
  rugby: {name: 'The winger', headline: ['Over', 'the line.'], action: 'Power through. Ground the try. Raise the roof.',
    finish: 'TRY', celebration: 'Across the line', color: '#d9b58f', metres: 1.96, eye: 1.15, horizon: 520,
    contact: 4.95, poster: 4.75, score: 4.95, tint: [1.02, .9, .8, .82], ballColor: 'rugby', ballMetres: .19, shadow: [.3, .28, .42],
    tryLine: [[1400, 610], [1672, 941]],
    camera: [[0, 720, 560, 1.0], [2.0, 760, 560, 1.0], [3.3, 960, 560, 1.0], [4.95, 1220, 560, 1.04], [7.0, 1220, 545, 1.04], [12.6, 1040, 550, 1.0], [14, 720, 560, 1.0]],
    keys: [{t: 0, pose: 0, x: 560, v: 700}, {t: 1.9, pose: 1, x: 560, v: 700}, {t: 3.3, pose: 2, x: 880, v: 694},
      {t: 4.3, pose: 3, x: 1240, v: 688, rot: 3, takeoff: true, apex: .3}, {t: 4.95, pose: 4, x: 1530, v: 690, land: true}, {t: 5.25, pose: 4, x: 1545, v: 690},
      {t: 6.0, pose: 5, x: 1545, v: 690}, {t: 7.0, pose: 6, x: 1545, v: 690}, {t: 9.6, pose: 7, x: 1545, v: 690}, {t: 14, pose: 7, x: 1545, v: 690}],
    cast: [
      {id: 'support-far', ref: 8, gain: .95, metres: 1.88, keys: [{t: 0, pose: 8, x: -160, v: 640}, {t: 1.7, pose: 8, x: -160, v: 640}, {t: 5.4, pose: 9, x: 1100, v: 630}, {t: 14, pose: 9, x: 1100, v: 630}]},
      {id: 'support-near', ref: 10, gain: .95, metres: 1.9, keys: [{t: 0, pose: 10, x: -260, v: 760}, {t: 2.0, pose: 10, x: -260, v: 760}, {t: 5.6, pose: 11, x: 500, v: 748}, {t: 14, pose: 11, x: 500, v: 748}]},
      {id: 'chaser-dive', ref: 12, gain: .95, metres: 1.9, keys: [{t: 0, pose: 12, x: -220, v: 795}, {t: 2.0, pose: 12, x: -220, v: 795}, {t: 4.05, pose: 12, x: 1000, v: 790},
        {t: 4.15, pose: 13, x: 1050, v: 789, takeoff: true, apex: .3, rot: 2}, {t: 4.7, pose: 13, x: 1190, v: 786, land: true}, {t: 4.86, pose: 16, x: 1205, v: 786},
        {t: 7.2, pose: 17, x: 1205, v: 786}, {t: 8.4, pose: 18, x: 1205, v: 786}, {t: 9.8, pose: 19, x: 1205, v: 786}, {t: 14, pose: 19, x: 1205, v: 786}]},
      {id: 'chaser-fall', ref: 14, gain: .95, metres: 1.86, keys: [{t: 0, pose: 14, x: -200, v: 655}, {t: 2.0, pose: 14, x: -200, v: 655}, {t: 4.55, pose: 15, x: 720, v: 660, land: true}, {t: 7.6, pose: 20, x: 720, v: 660},
        {t: 8.8, pose: 21, x: 720, v: 660}, {t: 10.2, pose: 22, x: 720, v: 660}, {t: 11.9, pose: 23, x: 720, v: 660}, {t: 13.9, pose: 23, x: 820, v: 662}, {t: 14, pose: 22, x: 820, v: 662}]},
    ],
    ball: [['fly', 1.35, 2.0, [1460, 640, 1.1], {actor: 'hero', at: 2.0}, .5], ['hold', 2.0, 5.95, 'hero', {hidden: true}],
      ['rest', 5.95, 14, 'grounded']],
    reacts: [['support-far', 5.4, 4.95], ['support-near', 5.6, 4.95], ['chaser-fall', 4.55, 4.3], ['chaser-dive', 7.2, 4.95], ['chaser-fall', 7.6, 4.95]],
    phases: [[2.0, 'The winger · ready'], [3.3, 'The carry · support on the wing'], [4.3, 'Breaking the tackle'], [4.95, 'The dive'], [6.0, 'Try grounded'], [14, 'Across the line']]},
  'table-tennis': {name: 'The paddler', headline: ['Over', 'the net.'], action: 'The forehand. The finish. The fist pump.',
    finish: 'MATCH POINT', celebration: 'The fist pump', color: '#ffb377', metres: 1.75, eye: 1.45, horizon: 360,
    contact: 4.15, poster: 4.15, score: 4.6, tint: [1, .92, .85, .9], ballColor: 'table-tennis', ballPx: 6.5, screen: true,
    table: [[598, 596], [951, 497], [1535, 503], [1617, 534], [1617, 941], [598, 941]], tableTop: [[606, 598], [951, 497], [1540, 520], [1190, 694]],
    net: [[950, 498], [1505, 513], [1505, 578], [950, 547]], netShade: .3, tape: [[948, 495], [1508, 510], [1508, 522], [948, 507]],
    shadow: [-.12, -.2, .35], reflect: .07,
    camera: [[0, 960, 560, 1.06], [2.4, 930, 585, 1.08], [4.0, 1000, 540, 1.12], [4.8, 950, 585, 1.08], [6.6, 1180, 480, 1.4], [12.6, 1180, 480, 1.4], [14, 960, 560, 1.06]],
    keys: [{t: 0, pose: 0, x: 1250, v: 640}, {t: 2.4, pose: 1, x: 1250, v: 640}, {t: 3.4, pose: 2, x: 1300, v: 640}, {t: 4.0, pose: 3, x: 1300, v: 640},
      {t: 4.35, pose: 4, x: 1295, v: 640}, {t: 5.2, pose: 5, x: 1280, v: 640}, {t: 6.2, pose: 6, x: 1280, v: 640}, {t: 9, pose: 7, x: 1280, v: 640}, {t: 14, pose: 7, x: 1280, v: 640}],
    cast: [{id: 'opponent', ref: 14, gain: .7, metres: 1.78, front: true, keys: [{t: 0, pose: 8, x: 640, v: 880}, {t: 2.4, pose: 9, x: 640, v: 880},
      {t: 2.8, pose: 10, x: 640, v: 880}, {t: 3.0, pose: 11, x: 646, v: 880}, {t: 3.3, pose: 12, x: 650, v: 880}, {t: 3.8, pose: 8, x: 650, v: 880},
      {t: 4.5, pose: 13, x: 650, v: 880}, {t: 4.8, pose: 13, x: 710, v: 878}, {t: 6.0, pose: 14, x: 710, v: 878}, {t: 8.6, pose: 15, x: 710, v: 878}, {t: 14, pose: 15, x: 560, v: 870}]}],
    ball: [['hold', 0, 2.4, 'opponent', {hidden: true}], ['hold', 2.4, 2.5, 'opponent'], ['fly', 2.5, 3.1, {actor: 'opponent', at: 2.5}, {actor: 'opponent', at: 3.1}, 90],
      ['fly', 3.1, 3.36, {actor: 'opponent', at: 3.1}, [860, 626], 18, {shade: [[800, 640], [860, 626]]}],
      ['fly', 3.36, 3.76, [860, 626], [1290, 516], 115, {shade: [[860, 626], [1290, 516]], behindFrom: .55}],
      ['fly', 3.76, 4.15, [1290, 516], {actor: 'hero', at: 4.15}, 55, {behindFrom: 0}],
      ['fly', 4.15, 4.6, {actor: 'hero', at: 4.15}, [1060, 668], 125, {shade: [[1200, 540], [1060, 668]], behindUntil: .35}],
      ['fly', 4.6, 5.15, [1060, 668], [1240, 905], 70], ['fly', 5.15, 5.5, [1240, 905], [1420, 1010], 60]],
    reacts: [['opponent', 4.5, 4.15], ['opponent', 6.0, 4.6]],
    phases: [[2.4, 'The paddler · ready'], [3.76, 'The serve'], [4.35, 'The forehand'], [5.15, 'Over the net · past the reach'], [14, 'The fist pump']]},
};

const perMetre = (profile, v) => (v - profile.horizon) / profile.eye;
const heroCache = {};
const heroOf = sport => heroCache[sport] || (heroCache[sport] = {id: 'hero', ref: 0, gain: 1, metres: SPORT_PROFILES[sport].metres, keys: SPORT_PROFILES[sport].keys});
const actorOf = (sport, id) => id === 'hero' ? heroOf(sport) : SPORT_PROFILES[sport].cast.find(a => a.id === id);
const actorsOf = sport => [heroOf(sport), ...SPORT_PROFILES[sport].cast];
/** Sheet pixels → photo pixels for this figure standing at floor row v. */
function figureScale(sport, actor, v) {
  const b = POSE_BOUNDS[sport][actor.ref];
  return actor.metres * perMetre(SPORT_PROFILES[sport], v) * actor.gain / ((b[2] - b[1]) * CELL);
}
function contactOffset(sport, pose, v, actor) {
  const c = CONTACTS[sport][pose], b = POSE_BOUNDS[sport][pose], s = figureScale(sport, actor || heroOf(sport), v);
  return c ? [(c[0] - b[0]) * CELL * s, (c[1] - b[2]) * CELL * s] : null;
}
/** Floor row of the line [[x1, v1], [x2, v2]] at x (net base, try line). */
const lineV = (line, x) => line[0][1] + (x - line[0][0]) * (line[1][1] - line[0][1]) / (line[1][0] - line[0][0]);

// Monotone cubic (Fritsch–Carlson) slopes: feet keep their speed through keys, never overshoot, and stop on holds.
function slopes(ts, ys) {
  const n = ts.length, d = [], m = new Array(n).fill(0);
  for (let i = 0; i < n - 1; i++) d.push((ys[i + 1] - ys[i]) / (ts[i + 1] - ts[i] || 1));
  for (let i = 1; i < n - 1; i++) if (d[i - 1] * d[i] > 0) m[i] = 3 * (ts[i + 1] - ts[i - 1]) / ((2 * ts[i + 1] - ts[i] - ts[i - 1]) / d[i - 1] + (ts[i + 1] + ts[i] - 2 * ts[i - 1]) / d[i]);
  return m;
}
function hermite(ts, ys, m, i, t) {
  const h = ts[i + 1] - ts[i], p = clampSport((t - ts[i]) / h), p2 = p * p, p3 = p2 * p;
  return (2 * p3 - 3 * p2 + 1) * ys[i] + (p3 - 2 * p2 + p) * h * m[i] + (-2 * p3 + 3 * p2) * ys[i + 1] + (p3 - p2) * h * m[i + 1];
}
// Prepare every figure once: resolve hit keys, cubic slopes and jump windows.
for (const [sport, profile] of Object.entries(SPORT_PROFILES)) for (const actor of actorsOf(sport)) {
  const keys = actor.keys;
  for (const key of keys) { key.rot = key.rot || 0;
    if (key.hit) { const [dx, dy] = contactOffset(sport, key.pose, key.v, actor), m = perMetre(profile, key.v);
      key.x = key.hit[0] - dx; key.hitLift = (key.v + dy - key.hit[1]) / m; } }
  const ts = keys.map(k => k.t);
  actor.track = {ts, xs: keys.map(k => k.x), vs: keys.map(k => k.v)};
  actor.track.mx = slopes(ts, actor.track.xs); actor.track.mv = slopes(ts, actor.track.vs);
  actor.jumps = [];
  keys.forEach((key, i) => { if (!key.takeoff) return;
    const land = keys.slice(i + 1).find(k => k.land), hit = keys.slice(i + 1).find(k => k.hit && k.t < land.t), q = hit ? (hit.t - key.t) / (land.t - key.t) : .5;
    actor.jumps.push({from: key.t, to: land.t, apex: hit ? hit.hitLift / (4 * q * (1 - q)) : key.apex}); });
}
const figureOf = actorOf;

/** Pose, feet, lift (m), tilt and landing squash of one figure at time t. */
function figureAt(actor, t) {
  const keys = actor.keys, {ts, xs, vs, mx, mv} = actor.track;
  let i = 0; while (i < keys.length - 2 && t >= keys[i + 1].t) i++;
  const a = keys[i], b = keys[i + 1], prev = keys[Math.max(0, i - 1)], blend = i > 0 ? clampSport((t - a.t) / FADE) : 1;
  const jump = actor.jumps.find(j => t > j.from && t < j.to), q = jump ? (t - jump.from) / (jump.to - jump.from) : 0;
  const landKey = keys.slice(0, i + 1).reverse().find(k => k.land), landAge = landKey ? t - landKey.t : 9;
  return {pose: a.pose, previous: prev.pose, blend, x: hermite(ts, xs, mx, i, t), v: hermite(ts, vs, mv, i, t),
    lift: jump ? 4 * jump.apex * q * (1 - q) : 0, rot: mixSport(a.rot, b.rot, easeSport(a.t, b.t, t)),
    squash: landAge >= 0 && landAge < .35 ? Math.sin(landAge / .35 * Math.PI) : 0, airborne: !!jump};
}
const playerAt = (sport, t) => figureAt(figureOf(sport, 'hero'), t);
/** Photo point of a figure's hand / racket / paddle at time t, following the pose crossfade; .v = its floor row. */
function contactPoint(sport, t, id = 'hero') {
  const actor = figureOf(sport, id), pl = figureAt(actor, t), m = perMetre(SPORT_PROFILES[sport], pl.v);
  const at = pose => { const off = contactOffset(sport, pose, pl.v, actor); return off && [pl.x + off[0], pl.v - pl.lift * m + off[1]]; };
  const now = at(pl.pose), before = pl.blend < 1 && at(pl.previous);
  if (!now) return null;
  const point = before ? [mixSport(before[0], now[0], pl.blend), mixSport(before[1], now[1], pl.blend)] : now;
  point.v = pl.v; return point;
}
/** Contact shadow under a figure: it stays on the floor under the feet, shrinking and fading with height. */
function groundShadow(sport, actor, state) {
  const h = actor.metres * perMetre(SPORT_PROFILES[sport], state.v) * actor.gain, air = clampSport(state.lift / 1.2);
  return {x: state.x, y: state.v, radius: h * .22 * (1 - air * .35), alpha: .6 * (1 - air * .7), air};
}
const arc = (a, b, p, h) => ({x: mixSport(a[0], b[0], p), y: mixSport(a[1], b[1], p) - h * Math.sin(Math.PI * p)});

// ---- the ball ----
function groundBall(pr, x, v, h) { // ball whose bottom is h metres above floor row v
  const m = perMetre(pr, v), r = pr.ballMetres / 2 * m;
  return {x, y: v - h * m - r, r, floor: [x, v], h};
}
function groundEnd(sport, spec) { // → [x, floor row, bottom height]
  const pr = SPORT_PROFILES[sport];
  if (Array.isArray(spec)) return spec;
  const point = spec.actor ? contactPoint(sport, spec.at, spec.actor) : Object.assign(spec.at.slice(), {v: spec.v});
  const m = perMetre(pr, point.v);
  return [point[0], point.v, (point.v - point[1]) / m - pr.ballMetres / 2];
}
function ballAt(sport, t) {
  const pr = SPORT_PROFILES[sport], seg = pr.ball.find(s => t >= s[1] && t < s[2]);
  if (!seg) return null;
  const [kind, t0, t1] = seg, p = clampSport((t - t0) / (t1 - t0));
  const behindNet = ball => { if (pr.netLine && ball.floor) ball.behind = ball.floor[0] > pr.netLine[0][0] && ball.floor[0] < pr.netLine[1][0] && ball.floor[1] < lineV(pr.netLine, ball.floor[0]); return ball; };
  if (kind === 'hold') {
    const c = contactPoint(sport, t, seg[3]), opts = seg[4] || {};
    if (pr.screen) return {x: c[0], y: c[1], r: pr.ballPx, kind, holder: seg[3], hidden: !!opts.hidden && t < (opts.from || t1)};
    const m = perMetre(pr, c.v), ball = {x: c[0], y: c[1], r: pr.ballMetres / 2 * m, floor: null, kind, holder: seg[3], hidden: !!opts.hidden && t < (opts.from || t1)};
    return ball;
  }
  if (kind === 'dribble') { // each bounce: hand at the start of the bounce → floor beside the feet → hand at its end
    const period = seg[4], k = Math.floor((t - t0) / period), ts = t0 + k * period, te = Math.min(t1, ts + period), q = (t - ts) / (te - ts);
    const A = groundEnd(sport, {actor: seg[3], at: ts}), B = groundEnd(sport, {actor: seg[3], at: te}), mid = [(A[0] + B[0]) / 2, (A[1] + B[1]) / 2];
    const down = q < .5, u = down ? q * 2 : q * 2 - 1, from = down ? A : mid, to = down ? mid : B;
    const h = down ? A[2] * (1 - u * u) : B[2] * (1 - (1 - u) * (1 - u));
    return Object.assign(groundBall(pr, mixSport(from[0], to[0], u), mixSport(from[1], to[1], u), Math.max(0, h)), {kind, holder: seg[3]});
  }
  if (kind === 'rest') {
    let at = seg[3];
    if (at === 'grounded') { const c = contactPoint(sport, t0, 'hero'); at = [c[0], c.v]; }
    return Object.assign(groundBall(pr, at[0], at[1], 0), {kind});
  }
  const [, , , from, to, apex, opts = {}] = seg;
  if (pr.screen) { // table tennis: photo-space arc, table-top bounce points, optional shadow path on the table
    const resolve = q => Array.isArray(q) ? q : contactPoint(sport, q.at, q.actor), a = resolve(from), b = resolve(to), ball = arc(a, b, p, apex);
    ball.r = pr.ballPx; ball.kind = kind;
    if (opts.shade) ball.floor = [mixSport(opts.shade[0][0], opts.shade[1][0], p), mixSport(opts.shade[0][1], opts.shade[1][1], p)];
    ball.behind = opts.behindFrom !== undefined ? p >= opts.behindFrom : opts.behindUntil !== undefined ? p < opts.behindUntil : false;
    return ball;
  }
  const a = groundEnd(sport, from), b = groundEnd(sport, to), x = mixSport(a[0], b[0], p), v = mixSport(a[1], b[1], p);
  return Object.assign(behindNet(groundBall(pr, x, v, mixSport(a[2], b[2], p) + apex * 4 * p * (1 - p))), {kind});
}
function cameraAt(profile, t) {
  const keys = profile.camera;
  let i = 0; while (i < keys.length - 2 && t >= keys[i + 1][0]) i++;
  const a = keys[i], b = keys[i + 1], p = easeSport(a[0], b[0], t);
  return [mixSport(a[1], b[1], p), mixSport(a[2], b[2], p), mixSport(a[3], b[3], p)];
}

function sportsSceneAt(sport, seconds) {
  const profile = SPORT_PROFILES[sport];
  const t = ((Number.isFinite(seconds) ? seconds : 0) % SPORTS_DURATION + SPORTS_DURATION) % SPORTS_DURATION;
  if (!profile) return {t, phase: 'IceEdge', player: null, cast: [], ball: null, celebration: 0};
  let phase = 'IceEdge · in motion';
  for (const [end, label] of profile.phases) if (t < end) { phase = label; break; }
  const alpha = easeSport(0, .35, t) * (1 - easeSport(13.6, 14, t));
  const player = {...playerAt(sport, t), alpha};
  const cast = profile.cast.map(actor => ({...figureAt(actor, t), id: actor.id, front: !!actor.front, alpha}));
  const ball = ballAt(sport, t);
  if (ball) ball.alpha = alpha;
  return {t, phase, player, cast, ball, camera: cameraAt(profile, t),
    celebration: easeSport(profile.score + .3, profile.score + 1.1, t) * (1 - easeSport(12, 13.3, t))};
}
if (typeof module !== 'undefined') module.exports = {sportsSceneAt, contactPoint, playerAt, figureAt, figureOf, figureScale, groundShadow, perMetre, lineV,
  SPORT_PROFILES, POSE_BOUNDS, POSE_SPAN, POSE_MOTION, CONTACTS, SPORTS_DURATION, FADE};

if (typeof document !== 'undefined') (function startSportScene() {
  const canvas = document.querySelector('#arena-canvas'); if (!canvas) return;
  const sport = document.body.dataset.sport, profile = SPORT_PROFILES[sport]; if (!profile) return;
  const SHEET_ROWS = Math.ceil(POSE_BOUNDS[sport].length / 4); // 4 rows; basketball has a fifth (extra defender poses)
  const ctx = canvas.getContext('2d'); if (!ctx) return;
  const preference = matchMedia('(prefers-reduced-motion: reduce)');
  const buttons = ['#arena-toggle', '#motion-toggle'].map(id => document.querySelector(id)).filter(Boolean);
  const phase = document.querySelector('#arena-phase'), progress = document.querySelector('.arena-progress i');
  const intro = document.querySelector('.scene-intro h2');
  if (intro) { const first = document.createElement('span'), second = document.createElement('em'); first.textContent = profile.headline[0]; second.textContent = profile.headline[1]; intro.replaceChildren(first, document.createElement('br'), second); }
  for (const [selector, text] of [['.scene-intro .overline', 'IN MOTION'], ['.scene-intro>p:last-child', profile.action],
    ['.arena-badge>span', 'ANIMATED SCENE · ' + profile.name], ['.arena-badge>b', profile.finish],
    ['.arena-caption small', 'Animated scene · generic players · not match footage or a prediction']]) { const node = document.querySelector(selector); if (node) node.textContent = text; }
  // Cinematic finish shared with the NHL look: vignette + film grain overlays and a dark grade on the canvas.
  if (canvas.parentElement && canvas.parentElement.querySelector && !canvas.parentElement.querySelector('.sport-grade') && document.createElement) {
    const grade = document.createElement('div'), grain = document.createElement('div');
    if (grade.setAttribute) {
      grade.className = 'sport-grade'; grade.setAttribute('aria-hidden', 'true'); grain.setAttribute('aria-hidden', 'true');
      canvas.after && canvas.after(grade);
    }
  }
  if (canvas.style) canvas.style.filter = 'contrast(1.07) saturate(.88) brightness(.9)';
  const venue = new Image(), athlete = new Image(); venue.decoding = 'async'; athlete.decoding = 'async';
  let backdrop = null, netLayer = null, sprites = null, silhouettes = null, glossy = null, venueReady = false, athleteReady = false, venueFailed = false;
  const POSTER = profile.poster, seek = typeof location !== 'undefined' ? Number(new URLSearchParams(location.search).get('scene_t')) : 0;
  let elapsed = seek > 0 ? seek : preference.matches ? POSTER : 0, last = null, frame = null, paused = preference.matches || seek > 0;
  const actors = [heroOf(sport), ...profile.cast];

  function prepareBackdrop() { // softened copy: a depth-of-field cue so the athletes stay the sharpest thing
    const c = document.createElement('canvas'); c.width = PHOTO_W; c.height = PHOTO_H; const g = c.getContext('2d');
    if (!g) return venue; g.filter = 'blur(1.4px)'; g.drawImage(venue, 0, 0, PHOTO_W, PHOTO_H); return c;
  }
  function polygon(g, points) { g.beginPath(); points.forEach(([x, y], i) => i ? g.lineTo(x, y) : g.moveTo(x, y)); g.closePath(); }
  function prepareNet() { // only the net's own bright tape and mesh, so a figure behind it is not washed out
    const area = profile.tape || (profile.netMask && profile.net); if (!area) return null;
    const c = document.createElement('canvas'); c.width = PHOTO_W; c.height = PHOTO_H; const g = c.getContext('2d', {willReadFrequently: true});
    if (!g || !g.getImageData) return null;
    polygon(g, area); g.clip(); g.drawImage(venue, 0, 0, PHOTO_W, PHOTO_H);
    const img = g.getImageData(0, 0, PHOTO_W, PHOTO_H), d = img.data;
    for (let o = 0; o < d.length; o += 4) {
      if (!d[o + 3]) continue;
      const r = d[o], gg = d[o + 1], b = d[o + 2], hi = Math.max(r, gg, b), lo = Math.min(r, gg, b), lum = .3 * r + .59 * gg + .11 * b;
      d[o + 3] = Math.round(255 * clampSport((lum - 150) / 60) * clampSport(1 - (hi - lo) / 70));
    }
    g.putImageData(img, 0, 0); return c;
  }
  /** Mean colour of the photo in a box (photo coordinates), read from a 1/10-size copy. */
  function venueSampler() {
    const c = document.createElement('canvas'), w = Math.round(PHOTO_W / 10), h = Math.round(PHOTO_H / 10); c.width = w; c.height = h;
    const g = c.getContext('2d', {willReadFrequently: true}); if (!g || !g.getImageData) return () => null;
    g.drawImage(venue, 0, 0, w, h); const d = g.getImageData(0, 0, w, h).data;
    return (x0, y0, x1, y1) => {
      let r = 0, gg = 0, b = 0, n = 0;
      for (let y = Math.max(0, Math.floor(y0 / 10)); y < Math.min(h, Math.ceil(y1 / 10)); y++) for (let x = Math.max(0, Math.floor(x0 / 10)); x < Math.min(w, Math.ceil(x1 / 10)); x++) {
        const o = (y * w + x) * 4; r += d[o]; gg += d[o + 1]; b += d[o + 2]; n++;
      }
      return n && r + gg + b > 0 ? [r / n, gg / n, b / n] : null;
    };
  }
  function prepareSprites() {
    // Defringe: erode alpha by one pixel, then desaturate and darken semi-transparent edge pixels (removes the
    // coloured halos left by matting). Then grade each half of the sheet (legend / cast) toward the photo's light
    // where those figures stand, so every figure picks up the venue's colour and brightness.
    const w = athlete.naturalWidth, h = athlete.naturalHeight, c = document.createElement('canvas'); c.width = w; c.height = h;
    const g = c.getContext('2d', {willReadFrequently: true}); if (!g || !g.getImageData) return athlete;
    g.drawImage(athlete, 0, 0); const img = g.getImageData(0, 0, w, h), d = img.data, alpha = new Uint8ClampedArray(w * h);
    for (let i = 0; i < w * h; i++) alpha[i] = d[i * 4 + 3];
    // Remove stray matting fragments: per cell keep 4-connected parts (alpha > 40) of at least 3% of the largest,
    // except smaller parts touching the cell edge (limbs spilling over from a neighbouring pose).
    const label = new Int32Array(w * h), stack = new Int32Array(w * h), cellW = w / 4, cellH = h / SHEET_ROWS;
    for (let cell = 0; cell < 4 * SHEET_ROWS; cell++) {
      const x0 = Math.round(cell % 4 * cellW), y0 = Math.round(Math.floor(cell / 4) * cellH), x1 = Math.round((cell % 4 + 1) * cellW), y1 = Math.round((Math.floor(cell / 4) + 1) * cellH);
      const sizes = [0], edge = [false];
      for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) {
        const start = y * w + x; if (alpha[start] <= 40 || label[start]) continue;
        const id = sizes.length; let top = 0, size = 0, touches = false; stack[top++] = start; label[start] = id;
        while (top) { const i = stack[--top], px = i % w, py = (i - px) / w; size++;
          if (px === x0 || px === x1 - 1 || py === y0 || py === y1 - 1) touches = true;
          for (const n of [px > x0 ? i - 1 : -1, px < x1 - 1 ? i + 1 : -1, py > y0 ? i - w : -1, py < y1 - 1 ? i + w : -1])
            if (n >= 0 && !label[n] && alpha[n] > 40) { label[n] = id; stack[top++] = n; } }
        sizes.push(size); edge.push(touches);
      }
      const largest = Math.max(...sizes), keep = largest * .03, drop = id => !id || sizes[id] < keep || (edge[id] && sizes[id] < largest);
      for (let y = y0; y < y1; y++) for (let x = x0; x < x1; x++) { const i = y * w + x; if (alpha[i] && drop(label[i])) alpha[i] = 0; }
    }
    // Venue light around each half's figures (feet to head height at their opening positions).
    const sample = venueSampler(), halves = [actors.slice(0, 1), actors.slice(1)].map(group => {
      const tones = group.map(a => { const k = a.keys.find(q => q.x > 0) || a.keys[0], hh = a.metres * perMetre(profile, k.v); return sample(k.x - hh * .4, k.v - hh, k.x + hh * .4, k.v); }).filter(Boolean);
      return tones.length ? tones.reduce((s, q) => s.map((v, i) => v + q[i] / tones.length), [0, 0, 0]) : null;
    });
    const spriteMean = [[0, 0, 0, 0], [0, 0, 0, 0]];
    for (let i = 0; i < w * h; i++) if (alpha[i] > 200) { const m = spriteMean[i < w * h / 2 ? 0 : 1]; m[0] += d[i * 4]; m[1] += d[i * 4 + 1]; m[2] += d[i * 4 + 2]; m[3]++; }
    const [tr, tg, tb, light] = profile.tint;
    const gains = [0, 1].map(half => {
      const bg = halves[half], m = spriteMean[half];
      if (!bg || !m[3]) return [tr * light, tg * light, tb * light];
      const bgLum = (bg[0] + bg[1] + bg[2]) / 3 || 1, spLum = (m[0] + m[1] + m[2]) / 3 / m[3] || 1;
      const level = Math.max(.8, Math.min(1.12, Math.pow(bgLum / spLum, .2)));
      return [tr, tg, tb].map((k, i) => k * light * level * Math.pow(Math.max(.2, bg[i] / bgLum), .22));
    });
    for (let y = 0; y < h; y++) { const gain = gains[y < h / 2 ? 0 : 1]; for (let x = 0; x < w; x++) {
      const i = y * w + x, o = i * 4; let a = alpha[i]; if (!a) { d[o + 3] = 0; continue; }
      const n = Math.min(x ? alpha[i - 1] : 0, x < w - 1 ? alpha[i + 1] : 0, y ? alpha[i - w] : 0, y < h - 1 ? alpha[i + w] : 0);
      if (n < a) a = Math.round((a + n) / 2);
      let r = d[o], gg = d[o + 1], b = d[o + 2];
      if (a < 235) { const lum = .3 * r + .59 * gg + .11 * b, k = 1 - a / 235; r = mixSport(r, lum * .8, k); gg = mixSport(gg, lum * .8, k); b = mixSport(b, lum * .8, k); }
      d[o] = r * gain[0]; d[o + 1] = gg * gain[1]; d[o + 2] = b * gain[2]; d[o + 3] = a;
    } }
    g.putImageData(img, 0, 0);
    // Soft black silhouettes at 1/6 size: stretched across the floor they become blurred cast shadows.
    const s = document.createElement('canvas'); s.width = Math.max(1, Math.round(w / 6)); s.height = Math.max(1, Math.round(h / 6));
    // A blurred colour copy at 1/4 size for soft reflections on polished floors.
    const r = document.createElement('canvas'); r.width = Math.max(1, Math.round(w / 4)); r.height = Math.max(1, Math.round(h / 4));
    const rg = r.getContext('2d'); if (rg) { rg.drawImage(c, 0, 0, r.width, r.height); glossy = r; }
    const sg = s.getContext('2d'); if (sg) { sg.drawImage(c, 0, 0, s.width, s.height); sg.globalCompositeOperation = 'source-in'; sg.fillStyle = '#000'; sg.fillRect(0, 0, s.width, s.height); silhouettes = s; }
    return c;
  }
  function prepareAll() {
    if (venueReady && !backdrop) { netLayer = prepareNet(); backdrop = prepareBackdrop(); }
    if (venueReady && athleteReady && !sprites) sprites = prepareSprites();
    render();
  }
  function drawBall(ball, t) {
    if (!ball || ball.hidden) return;
    const r = ball.r, kind = profile.ballColor, fade = ball.alpha === undefined ? 1 : ball.alpha;
    if (ball.floor) { // soft shadow on the floor (or table top) right under the ball; it meets the ball on a bounce
      const [fx, fv] = ball.floor, height = Math.max(0, fv - ball.y - r), g = ctx.createRadialGradient(fx, fv, 0, fx, fv, r * 1.5);
      g.addColorStop(0, `rgba(0,0,0,${.5 * fade * clampSport(1 - height / (r * 30))})`); g.addColorStop(1, 'rgba(0,0,0,0)');
      ctx.save(); ctx.fillStyle = g; ctx.translate(fx, fv); ctx.scale(1, .35); ctx.beginPath(); ctx.arc(0, 0, r * 1.5, 0, Math.PI * 2); ctx.fill(); ctx.restore();
    }
    ctx.save(); ctx.globalAlpha = fade; ctx.translate(ball.x, ball.y);
    const shade = ctx.createRadialGradient(-r * .35, -r * .4, 1, 0, 0, r);
    const base = kind === 'basketball' ? '#d9772c' : kind === 'tennis' ? '#d6ef63' : kind === 'table-tennis' ? '#ffb070' : kind === 'rugby' ? '#b9aa8c' : '#f3efe2';
    shade.addColorStop(0, kind === 'rugby' ? '#ddd2bd' : '#ffffff'); shade.addColorStop(.35, base); shade.addColorStop(1, kind === 'basketball' ? '#6d2f10' : kind === 'rugby' ? '#4f4838' : '#8c8f86');
    ctx.rotate(kind === 'rugby' ? -.18 : t * 4); ctx.beginPath(); ctx.ellipse(0, 0, r * (kind === 'rugby' ? 1.55 : 1), r * (kind === 'rugby' ? .82 : 1), 0, 0, Math.PI * 2);
    // Rugby: matte leather, no glow, with a centre seam so it reads as a ball rather than a light.
    if (kind !== 'rugby') { ctx.shadowColor = 'rgba(255,240,210,.22)'; ctx.shadowBlur = r * .5; }
    ctx.fillStyle = shade; ctx.fill(); ctx.shadowBlur = 0;
    if (kind === 'rugby') { ctx.strokeStyle = 'rgba(70,60,45,.8)'; ctx.lineWidth = Math.max(1, r * .1); ctx.beginPath(); ctx.moveTo(-r * 1.2, 0); ctx.quadraticCurveTo(0, -r * .25, r * 1.2, 0); ctx.stroke(); }
    ctx.strokeStyle = kind === 'basketball' ? '#3d1d0c' : kind === 'volleyball' ? '#2a66a3' : '#6c7262'; ctx.lineWidth = Math.max(1, r * .12);
    if (kind === 'basketball' || kind === 'volleyball') { ctx.beginPath(); ctx.moveTo(-r, 0); ctx.quadraticCurveTo(0, r * .5, r, 0); ctx.stroke(); ctx.beginPath(); ctx.moveTo(0, -r); ctx.lineTo(0, r); ctx.stroke(); }
    ctx.restore();
  }
  // Draws one pose cell with its feet at the origin; `sheet` is the graded sprites or the shadow silhouettes.
  function cell(sheet, pose) {
    const b = POSE_BOUNDS[sport][pose], kx = sheet.width / (CELL * 4), ky = sheet.height / (CELL * SHEET_ROWS);
    ctx.drawImage(sheet, (pose % 4) * CELL * kx, Math.floor(pose / 4) * CELL * ky, CELL * kx, CELL * ky, -b[0] * CELL, -b[2] * CELL, CELL, CELL);
  }
  // One crisp pose at a time: a clean cut halfway through the switch (no see-through double image, 2026-11-24).
  const blendOf = state => [[state.blend < .5 ? state.previous : state.pose, 1]];
  function drawGround(state, actor) { // glossy-floor reflection, soft cast shadow and contact shadow under the feet
    const scale = figureScale(sport, actor, state.v), m = perMetre(profile, state.v), contact = groundShadow(sport, actor, state);
    const air = contact.air, [length, skew, opacity] = profile.shadow;
    if (profile.reflect && glossy) for (const [pose, w] of blendOf(state)) {
      ctx.save(); ctx.globalAlpha = profile.reflect * w * state.alpha * (1 - air * .7); ctx.translate(state.x, state.v + state.lift * m); ctx.scale(scale * (actor.flip ? -1 : 1), -scale * .7); cell(glossy, pose); ctx.restore();
    }
    if (silhouettes) for (const [pose, w] of blendOf(state)) {
      ctx.save(); ctx.globalAlpha = opacity * w * state.alpha * (1 - air * .8); ctx.translate(state.x, state.v);
      ctx.transform(1, 0, skew, 1, 0, 0); ctx.scale(scale * (1 + air * .3) * (actor.flip ? -1 : 1), -scale * length); cell(silhouettes, pose); ctx.restore();
    }
    const ao = ctx.createRadialGradient(contact.x, contact.y, 1, contact.x, contact.y, contact.radius);
    ao.addColorStop(0, `rgba(0,0,0,${contact.alpha * state.alpha})`); ao.addColorStop(1, 'rgba(0,0,0,0)');
    ctx.save(); ctx.fillStyle = ao; ctx.translate(contact.x, contact.y); ctx.scale(1, .2);
    ctx.beginPath(); ctx.arc(0, 0, contact.radius, 0, Math.PI * 2); ctx.fill(); ctx.restore();
  }
  function drawFigure(state, actor) {
    if (!sprites) return;
    const scale = figureScale(sport, actor, state.v), feetY = state.v - state.lift * perMetre(profile, state.v);
    for (const [pose, w] of blendOf(state)) {
      ctx.save(); ctx.globalAlpha = w * state.alpha; ctx.translate(state.x, feetY); ctx.rotate(state.rot * Math.PI / 180);
      ctx.scale(scale * (1 + .05 * state.squash) * (actor.flip ? -1 : 1), scale * (1 - .07 * state.squash)); cell(sprites, pose); ctx.restore();
    }
  }
  function drawGroup(states) { // floor effects first, then figures far → near
    const sorted = states.slice().sort((a, b) => a[0].v - b[0].v);
    for (const [state, actor] of sorted) drawGround(state, actor);
    for (const [state, actor] of sorted) drawFigure(state, actor);
  }
  function redrawSolid() { // the photo's own table in front of the player behind it
    if (backdrop && profile.table) { ctx.save(); polygon(ctx, profile.table); ctx.clip(); ctx.drawImage(backdrop, 0, 0, PHOTO_W, PHOTO_H); ctx.restore(); }
  }
  function redrawNet() { // see-through net: darkened mesh and the photo's own bright tape / cords on top
    if (!backdrop) return;
    if (profile.net && profile.netShade) { ctx.save(); polygon(ctx, profile.net); ctx.fillStyle = `rgba(0,0,0,${profile.netShade})`; ctx.fill(); ctx.restore(); }
    if (netLayer) ctx.drawImage(netLayer, 0, 0, PHOTO_W, PHOTO_H);
  }
  function flashes(scene) {
    if (!scene.celebration) return;
    for (let i = 0; i < 14; i++) {
      const glint = Math.pow(Math.max(0, Math.sin(scene.t * 4.6 + i * 2.3)), 22) * scene.celebration;
      if (glint < .05) continue;
      const x = 120 + ((i * 397) % 1440), y = 120 + ((i * 131) % 260);
      const g = ctx.createRadialGradient(x, y, 0, x, y, 16); g.addColorStop(0, `rgba(255,250,235,${glint})`); g.addColorStop(1, 'rgba(255,250,235,0)');
      ctx.fillStyle = g; ctx.fillRect(x - 16, y - 16, 32, 32);
    }
  }
  function draw(scene) {
    const ratio = Math.min(devicePixelRatio || 1, 1.5), width = canvas.clientWidth || 1, height = canvas.clientHeight || 1;
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.fillStyle = '#07090c'; ctx.fillRect(0, 0, canvas.width, canvas.height);
    // Cover-fit, slow breathing push, gentle drift; the camera keys frame the action on the shared timeline.
    const [cx, cy, zoom] = scene.camera, push = 1 + .03 * Math.sin(Math.PI * scene.t / SPORTS_DURATION);
    const cover = Math.max(width / PHOTO_W, height / PHOTO_H) * zoom * push;
    // Narrow (phone) frames show less width, so they lean toward the legend and the ball.
    const narrow = clampSport((1.3 - width / height) / .8), hero = scene.player, heroY = hero.v - profile.metres * perMetre(profile, hero.v) * .5;
    const action = scene.ball && scene.ball.y < PHOTO_H ? [(hero.x + scene.ball.x) / 2, (heroY + scene.ball.y) / 2] : [hero.x, heroY];
    const fx = mixSport(cx, action[0], narrow * .85) + Math.sin(scene.t * .22) * 8, fy = mixSport(cy, action[1], narrow * .5) + Math.sin(scene.t * .17) * 4;
    const ox = Math.max(0, Math.min(PHOTO_W * cover - width, fx * cover - width / 2)), oy = Math.max(0, Math.min(PHOTO_H * cover - height, fy * cover - height / 2));
    ctx.setTransform(ratio * cover, 0, 0, ratio * cover, -ox * ratio, -oy * ratio);
    if (backdrop) ctx.drawImage(backdrop, 0, 0, PHOTO_W, PHOTO_H);
    else { const fill = ctx.createLinearGradient(0, 0, PHOTO_W, PHOTO_H); fill.addColorStop(0, '#0b1013'); fill.addColorStop(1, '#1a1410'); ctx.fillStyle = fill; ctx.fillRect(0, 0, PHOTO_W, PHOTO_H); }
    flashes(scene);
    const states = [[scene.player, actors[0]], ...scene.cast.map((state, i) => [state, actors[i + 1]])];
    const ball = scene.ball, behind = ball && ball.behind;
    drawGroup(states.filter(([state]) => !state.front));
    redrawSolid();
    if (behind) drawBall(ball, scene.t); // the far side: the photo's net is drawn over it
    redrawNet();
    drawGroup(states.filter(([state]) => state.front));
    if (ball && !behind) drawBall(ball, scene.t);
    if (phase) phase.textContent = venueFailed ? 'Scene artwork unavailable · try reloading' : backdrop ? scene.phase : 'Loading the arena…';
    document.body.classList.toggle('intro-finished', scene.t >= 3);
    if (progress) progress.style.transform = `scaleX(${scene.t / SPORTS_DURATION})`;
  }
  function render() { draw(sportsSceneAt(sport, elapsed)); }
  function resize() { const ratio = Math.min(devicePixelRatio || 1, 1.5); canvas.width = Math.round((canvas.clientWidth || 1) * ratio); canvas.height = Math.round((canvas.clientHeight || 1) * ratio); render(); }
  // The action plays in real time; the long closing celebration (after 7.5 s) plays 2.2× faster so each loop
  // is about 10.5 s instead of 14 s (user request 2026-11-24). Poses and positions are unchanged.
  const pace = t => (t % SPORTS_DURATION) < 7.5 ? 1 : 2.2;
  function tick(now) { frame = null; if (paused || document.hidden) { last = null; return; } if (last !== null && backdrop) elapsed += Math.min(.1, (now - last) / 1000) * pace(elapsed); last = now; render(); frame = requestAnimationFrame(tick); }
  function sync() {
    if (frame !== null) cancelAnimationFrame(frame); frame = null; last = null;
    document.body.classList.toggle('motion-paused', paused);
    for (const button of buttons) { button.textContent = paused ? 'Play animation' : 'Pause animation'; button.setAttribute('aria-pressed', String(paused)); }
    render(); if (!paused && !document.hidden) frame = requestAnimationFrame(tick);
  }
  for (const button of buttons) button.addEventListener('click', () => { paused = !paused; sync(); });
  preference.addEventListener('change', () => { paused = preference.matches; if (paused) elapsed = POSTER; sync(); });
  document.addEventListener('visibilitychange', sync); window.addEventListener('resize', resize);
  venue.addEventListener('load', () => { venueReady = true; prepareAll(); });
  // Compressed WebP art first (about 5× smaller); the original PNG is the fallback if WebP cannot load.
  const art = kind => `/sport-art/${sport}-${kind}-v1`;
  venue.addEventListener('error', () => { if (venue.src.endsWith('.webp')) { venue.src = art('stadium') + '.png'; return; } venueFailed = true; render(); });
  // If the athlete sheet fails, the backdrop still plays on its own (no figures are drawn).
  athlete.addEventListener('load', () => { athleteReady = true; prepareAll(); });
  athlete.addEventListener('error', () => { if (athlete.src.endsWith('.webp')) { athlete.src = art('athlete') + '.png'; return; } athleteReady = false; sprites = null; silhouettes = null; glossy = null; render(); });
  venue.src = art('stadium') + '.webp'; athlete.src = art('athlete') + '.webp';
  resize(); sync();
})();
