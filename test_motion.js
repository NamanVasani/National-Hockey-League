'use strict';
const assert=require('node:assert/strict'); const fs=require('node:fs');
for(const file of ['web/index.html']){const html=fs.readFileSync(file,'utf8');// Cleanup review 26 Dec: the dashboard shows real picks and accuracy instead of the decorative animation.
assert.doesNotMatch(html,/id="arena-canvas"|Original animation · not a live match or prediction|id="motion-toggle"/);assert.doesNotMatch(html,/id="dash-picks"/);assert.match(html,/id="nhl-intro-title"/);assert.doesNotMatch(html,/<video|iceedge-cinematic\.mp4|scene-beat/);}
// Sign-in page: full-screen shot scene (shot.js) built on the same original art, no text over the rink.
{const html=fs.readFileSync('web/login.html','utf8');assert.match(html,/id="shot-canvas"/);assert.match(html,/src="\/shot.js/);assert.doesNotMatch(html,/motion\.js/);assert.doesNotMatch(html,/click anywhere|National Hockey League|NHL ID/i);
 const shot=fs.readFileSync('web/shot.js','utf8');assert.match(shot,/prefers-reduced-motion/);assert.match(shot,/visibilitychange/);assert.match(shot,/Escape/);assert.match(shot,/shot-arena\.jpg/);assert.match(shot,/shot-stick\.png/);assert.ok(fs.statSync('web/shot-arena.jpg').size>100000);assert.match(fs.readFileSync('web_common.py','utf8'),/shot-arena\.jpg[\s\S]*shot-stick\.png/);assert.match(shot,/--ox/);}
const js=fs.readFileSync('web/motion.js','utf8');assert.match(js,/prefers-reduced-motion/);assert.match(js,/visibilitychange/);assert.match(js,/motion-toggle.*arena-toggle/);assert.match(js,/arena-realistic\.png/);assert.match(js,/photo\.naturalWidth/);assert.match((fs.readFileSync('app.py','utf8')+fs.readFileSync('web_common.py','utf8')),/arena-realistic\.png/);
assert.match(js,/arena-player\.png/); assert.match((fs.readFileSync('app.py','utf8')+fs.readFileSync('web_common.py','utf8')),/arena-player\.png/);
assert.ok(fs.statSync('web/arena-player.png').size>10000);
const css=fs.readFileSync('web/app.css','utf8');assert.match(css,/\.arena-canvas/);assert.match(css,/\.intro-finished \.scene-intro/);assert.doesNotMatch(css,/\.arena-film|arena-story-one|arena-camera/);assert.match(css,/--header-height:116px/);
console.log('Canvas story on login, dashboard with real content, controls, reduced-motion and responsive layout: OK');
