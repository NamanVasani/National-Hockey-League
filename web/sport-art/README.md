# Athlete tribute scenes

Six local dashboard scenes use original AI-generated transparent athlete sheets and
stadium backgrounds produced with the built-in `image_gen` tool. Exact prompts and
the selected asset filenames are recorded in `prompts.json`.

Football features Cristiano Ronaldo in Portugal 7 with a goal and Siuuu pose;
basketball Michael Jordan in Chicago 23 with a rim finish; volleyball Giba in Brazil
7 with a spike; rugby Jonah Lomu in New Zealand 11 with a try; tennis Roger Federer
in classic whites with a backhand; and table tennis Ma Long in China colours with
a forehand. These are creative tributes, not athlete endorsements, real match
footage or match predictions. The caption remains visible on small screens.

Each scene runs for 24 seconds using eight photographic poses, animated ball
trajectories, camera movement, celebration confetti and stadium camera flashes.
This is a photographic pose animation, not continuous filmed or generated video.
Pause, reduced-motion, hidden-tab suspension and artwork-error states are supported.
Only the dashboard loads its selected sport's two PNG files; other modules load
neither. Existing NHL rendering, model training, predictions and accounts are
unchanged. Table tennis artwork does not imply a live data provider is available.

Run `node test_sport_motion.js` and `node test_sport_pages.js` from the project root.
Browser visual verification must be recorded separately; mocked renderer checks
do not replace inspection of the actual running page.

## Update — 2026-11-18: real-athlete imagery retired

Basketball, tennis, volleyball, rugby and table tennis dashboards now use generic coded 3D
scenes (`web/sport-3d.mjs`, CC0 Quaternius rig from `web/football-assets/`). If WebGL or the
3D assets fail, `web/sport-motion.js` falls back to the 2D scene with the **stadium background
only**. The `*-athlete-v1.png` sheets are kept on disk for provenance but are no longer loaded or
referenced, and no real athlete name or likeness appears in dashboard text or captions. The
football dashboard is unchanged (it plays its film, `web/sport-films/football.mp4`).

## AI athlete tributes restored (2026-11-18, at the user's request)

On 2026-11-18 the user explicitly asked for the GOAT of each sport to appear again, facing the camera, in
place of the generic 3D player: basketball Michael Jordan, tennis Roger Federer, volleyball Giba, rugby
Jonah Lomu, table tennis Ma Long. Names and likenesses are shown under the honest label "AI TRIBUTE · <Name>"
with the caption "AI-created athlete tribute · not match footage or a prediction".
**Publicity, personality and trademark rights (names, likenesses, team marks such as "Bulls", the New Zealand
fern and kit sponsor marks visible in the AI sheets) must be reviewed before any public or commercial launch.**

`web/sport-motion.js` composites the 8-pose sheets on the athlete-free stadium photos in a 2D canvas: poses
crossfade (0.1 s), the athlete moves, scales with the photo's perspective, jumps with lift, tilts and squashes
on landing, and has a soft contact shadow. Balls are drawn to meet each pose's hand, racket or paddle and the
photo's rim, nets or table. At load time, stray matting fragments are removed, the alpha edge is eroded one
pixel and semi-transparent edge pixels are desaturated (the red fringe), and each sheet is tinted to its venue.
The photo's net or table is redrawn over the athlete where needed. The dark grade, vignette, grain and slow
push match the NHL arena. `web/sport-3d.mjs` stays in the repo but is no longer loaded.
`?scene_t=<seconds>` freezes a moment for review.

## Photographic 3D scenes (2026-11-18 revision)

Basketball, tennis, volleyball, rugby and table tennis dashboards now follow the NHL/football look:
the athlete-free `<sport>-stadium-v1.png` photo is the full-bleed backdrop (slightly softened as a
depth-of-field cue), with a slow push and drift, and `web/sport-3d.mjs` renders only one generic hero
player and the ball over it. The 3D camera is calibrated per photo (eye height, horizon row, field of
view); photo pixels for the rim, nets, try line and table are projected into the scene so shots land in the
photo's own hoop or cross its net. A depth-only stand-in hides the player's legs behind the photo's table.
Lighting is matched per photo (key colour, warm/cool rim from the floodlights), with a soft contact shadow,
plus a dark grade, vignette and film grain (`.sport-grade`, `.sport-grain` in sports.css).
Motion is procedural (rig IK keyframes); the CC0 Quaternius animation archive could not be downloaded here.
Crowds in the photos are AI-generated and too small to identify anyone; the table-tennis net post shows a
small garbled brand-like word ("Ezzy"/"ELTT"), not a recognised logo, kept under the vignette.
`?scene_t=<seconds>` freezes a moment and `?scene_debug=1` shows the calibration grid and markers.

## Team-mates, opponents and grounding (2026-11-18, at the user's request)

Each `<sport>-athlete-v1.png` is now a 4×4 sheet: rows 1–2 are the legend's original eight poses (unchanged pixels),
rows 3–4 are eight poses of **generic, non-famous** AI-generated players (prompts appended to `prompts.json`):
tennis and table tennis add the opponent **seen from behind on the near side**; basketball adds two red team-mates and
two white defenders (one contests the dunk); volleyball adds a setter and team-mate in yellow and two blue blockers
jumping at the net (from behind); rugby adds two black support runners and two hooped defenders (diving / falling
tackles that miss). Keeping one file per sport means the server's existing whitelist serves it unchanged.

`web/sport-motion.js` drives every figure, the ball and the camera from one 14 s timeline. Ball segments start and end
on each figure's racket / paddle / hands at the contact moment (`flight`), and tennis uses court coordinates so bounces
touch the court with a ball shadow. Grounding: every figure scales with the photo's perspective, gets a contact
shadow, a blurred cast shadow from its own silhouette (direction per venue), a soft reflection on polished floors, and
is graded toward the photo's light where it stands. Figures sort far → near; the photo's net / table is redrawn
between the far side and the near side (tennis: darkened mesh + bright tape; volleyball: bright net pixels only).

## Frame-by-frame sync audit (2026-11-18)

`sport_motion_audit.js` samples every 0.05 s of each 14 s loop and checks every figure and the ball: feet on the
floor outside deliberate (parabolic takeoff → apex → landing, squash, shrinking/fading shadow) jumps, no sliding in
standing poses, movement direction matching the pose, speed/acceleration limits, the ball always held, dribbled,
flying or resting (bottom touching the floor at bounces, shadow under it, exact contact at each hand / racket /
paddle while that pose is fully shown, no pop-in or vanishing in view), reactions after their events, net/table side
and figure overlap. `test_sport_motion.js` asserts it. Feet move on monotone cubic paths (no stop-start at keys) and
ball size follows depth. Run `node sport_motion_audit.js` for the numbers.

## Volleyball choreography rebuild (2026-11-18)

At the user's request the volleyball rally was re-staged: Giba starts deep in his court and takes a real
approach (run, plant, take-off), the yellow setter sets from the right of the net, and the two blue blockers stand
at the net opposite the attack, take off just after Giba and peak at the hit; the spike goes past the block's
inside hand to the near floor. After the point the blockers land and react (hands on hips / hands on head),
the setter and libero hop and Giba celebrates. Sheet cells 14–15 were replaced with two new back-view
blocker poses (hands on hips, hands on head) generated with Codex image generation in the same blue kit;
the second blocker reuses the block poses mirrored (`flip`). Figures fade in over 0.35 s instead of 0.8 s.

## Basketball defender and rugby tackler fixes (2026-11-19)

- Basketball: the beaten defender is now one consistent player who guards Jordan face to face, slides, is beaten
  by the drive, jogs back toward the rim and ends with hands on head. Four new back-view poses of that same
  defender (guard stance, slide, beaten turn, jog away) were generated with Codex and added as a fifth sheet row
  (cells 16–19). Jordan passes behind him for ~0.4 s during the drive (declared `passBy`, checked by the audit).
- Rugby: the diving tackler no longer stays frozen mid-dive. He lands, lies face down, pushes up, kneels and
  stands with hands on hips. Four new poses of that same player were generated with Codex (fifth row, cells 16–19).
- Sheets may now have more than four rows; the renderer derives the row count from POSE_BOUNDS.

## Two-pass review (2026-11-19)

- Basketball: the help defender (light-skinned, white kit) no longer stays frozen in his stance after the dunk;
  he lands, holds his head, puts hands on hips and walks off. Four new back-view poses of that same player were
  generated with Codex (sixth sheet row, cells 20–23).
- Rugby (done before rugby was dropped from scope): the red-haired tackler gets up, kneels, stands and walks
  (sixth row, cells 20–23); the grounded ball is matte with a seam instead of a glowing ellipse.
- Volleyball, tennis and table tennis: reviewed frame by frame twice; no action-order problems found.

## Generic heroes (2026-11-24, at the user's request)

The user chose generic players instead of real-athlete tributes. Basketball, tennis and volleyball hero poses
(sheet rows 1-2, cells 0-7) were regenerated as fictional athletes (red #5 guard, white-kit tennis player with a
navy headband, yellow #4 outside hitter) with no real team marks. Halos were removed (stray-part filter, 2 px
alpha erosion, edge desaturation). POSE_BOUNDS, POSE_SPAN and CONTACTS for those cells were re-measured, and each
hero's `metres` was scaled so the standing pose keeps its previous on-screen height. The basketball drive now
passes in front of the beaten defender. Dashboard text says "ANIMATED SCENE · <role>" with the caption
"Animated scene · generic players · not match footage or a prediction". The previous sheets are kept privately
in data/operations/art-backup-20261124/. Rugby and table tennis are retired and were not regenerated.
Also on 2026-11-24: no sport film (`SPORT_FILMS = ()`), no progress line, no grain overlay, single-pose cuts
instead of see-through crossfades, and the closing celebration plays 2.2x faster.
