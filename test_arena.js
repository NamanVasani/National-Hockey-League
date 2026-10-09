'use strict';
const assert=require('node:assert/strict');
const {sceneAt,DURATION,PLAYER_FRAMES,SHOT_TIME,GOAL_TIME}=require('./web/motion.js');
assert.equal(DURATION,24); assert.equal(sceneAt(0).phase,'The rink wakes');
assert.equal(sceneAt(4.49).puck,null); assert.equal(sceneAt(4.49).player,null);
assert.equal(sceneAt(5).phase,'The player takes the ice');
assert.ok(sceneAt(5).player.x<0 && sceneAt(11).player.x>0);
for(let t=5;t<SHOT_TIME;t+=.1) {
  const s=sceneAt(t), sprite=PLAYER_FRAMES[s.player.pose];
  assert.ok(s.player.pose<=2);
  assert.ok(Math.abs(s.puck.x-(s.player.x+(sprite.blade[0]-sprite.anchor[0])*s.player.scale))<1e-9);
  assert.ok(Math.abs(s.puck.y-(s.player.y+(sprite.blade[1]-sprite.anchor[1])*s.player.scale))<1e-9);
}
const contact=sceneAt(SHOT_TIME-1e-7), release=sceneAt(SHOT_TIME);
assert.ok(Math.abs(contact.puck.x-release.puck.x)<1e-5 && Math.abs(contact.puck.y-release.puck.y)<1e-5);
assert.ok(release.player.pose===3 && sceneAt(SHOT_TIME+.7).puck.x>release.puck.x);
assert.equal(sceneAt(GOAL_TIME).puck.x,1260); assert.equal(sceneAt(GOAL_TIME).puck.y,488);
assert.ok(sceneAt(16).goal>0); assert.equal(sceneAt(16).puck,null);
assert.equal(sceneAt(21).phase,'IceEdge · read the moment'); assert.equal(sceneAt(24).t,sceneAt(0).t);
assert.deepEqual(sceneAt(NaN),sceneAt(0)); assert.equal(sceneAt(-1).t,23);
for(let t=0;t<48;t+=.1){const s=sceneAt(t);assert.ok(s.travel>=0&&s.travel<=1);assert.ok(s.goal>=0&&s.goal<=1);if(s.puck)assert.ok(Number.isFinite(s.puck.x)&&Number.isFinite(s.puck.y));if(s.player)assert.ok(s.player.alpha>=0&&s.player.alpha<=1);}
console.log('Photographic skater, stick contact, shot release continuity, net entry and loop: OK');
