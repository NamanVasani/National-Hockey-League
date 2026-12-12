'use strict';
// Generic animated sport scenes (basketball, tennis, volleyball, rugby, table tennis).
// Names and likenesses were restored at the user's request on 2026-11-18 (see web/sport-art/README.md).
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const {sportsSceneAt,contactPoint,figureScale,SPORT_PROFILES,POSE_BOUNDS,CONTACTS,SPORTS_DURATION}=require('./web/sport-motion.js');
const {audit}=require('./sport_motion_audit.js');
const source=fs.readFileSync('web/sport-motion.js','utf8');
const NAMES={basketball:'The guard',tennis:'The champion',volleyball:'The spiker',rugby:'The winger','table-tennis':'The paddler'}; // generic players, no real athletes
assert.deepEqual(Object.keys(SPORT_PROFILES).sort(),Object.keys(NAMES).sort(),'Football and NHL keep their own renderers');
for(const [sport,profile] of Object.entries(SPORT_PROFILES)) {
  assert.equal(profile.name,NAMES[sport]);
  assert.ok(POSE_BOUNDS[sport].length>=16&&POSE_BOUNDS[sport].length%4===0,'8 legend poses + at least 8 supporting-cast poses, full rows of 4');
  const poses=new Set();let previous=null,previousCast=null;
  for(let t=0;t<SPORTS_DURATION;t+=.02) {
    const scene=sportsSceneAt(sport,t);poses.add(scene.player.pose);
    const p=scene.player;
    assert.ok(p.alpha>=0&&p.alpha<=1&&p.blend>=0&&p.blend<=1,'Alpha and crossfade stay in range');
    assert.ok(p.x>0&&p.x<1672&&p.v>profile.horizon&&p.v<941,'Feet stay on the photo floor');
    assert.ok(p.lift>=0&&p.lift<1.5,'Jumps stay plausible');
    if(previous) assert.ok(Math.abs(p.x-previous.x)<40,'Position moves smoothly, not as a slideshow jump');
    if(scene.ball) assert.ok(scene.ball.x>-200&&scene.ball.x<1800&&scene.ball.y>-300&&scene.ball.y<1300);
    assert.equal(scene.cast.length,profile.cast.length);
    scene.cast.forEach((c,i)=>{
      assert.ok(c.pose>=8&&c.pose<POSE_BOUNDS[sport].length&&c.previous>=8,'Supporting figures use the cast rows of the sheet');
      assert.ok(c.x>-300&&c.x<1700&&c.v>profile.horizon&&c.v<941,`${sport} ${c.id} stands on the photo floor`);
      assert.ok(c.lift>=0&&c.lift<1,'Cast jumps stay plausible');
      assert.ok(c.alpha===p.alpha,'Every figure shares one timeline');
      if(previousCast) assert.ok(Math.abs(c.x-previousCast[i].x)<40,'Cast moves smoothly');
    });
    previous=p;previousCast=scene.cast;
  }
  assert.equal(poses.size,8,'All eight poses are used');
  // Two-player sports show the opponent from behind on the near side; team sports show team-mates and defenders.
  if(sport==='tennis'||sport==='table-tennis'){
    assert.equal(profile.cast.length,1);const opp=sportsSceneAt(sport,4).cast[0];
    assert.ok(opp.front&&opp.v>profile.keys[0].v+150,'Opponent is on the near side, in front of the net / table');
    const tall=(actor,v)=>figureScale(sport,actor,v)*(POSE_BOUNDS[sport][actor.ref][2]-POSE_BOUNDS[sport][actor.ref][1]);
    assert.ok(tall(profile.cast[0],opp.v)>1.25*tall({ref:0,gain:1,metres:profile.metres},profile.keys[0].v),'The near opponent is drawn larger by perspective');
  } else assert.ok(profile.cast.length>=4,`${sport} shows team-mates and opponents`);
  // Frame-by-frame audit (every 0.05 s, every figure and the ball): see sport_motion_audit.js.
  const {worst,issues}=audit(sport);
  assert.deepEqual(issues,[],`${sport} frame audit found problems`);
  assert.equal(worst.footFloat,0,'Feet stay on the floor outside deliberate jumps');
  assert.equal(worst.slide,0,'No sliding feet in a standing pose');
  assert.ok(worst.teleport<45,`${sport} figures never teleport (${worst.teleport.toFixed(1)}px per 0.05 s)`);
  assert.ok(worst.speed<=3.2,`${sport} running speed stays human (${worst.speed.toFixed(2)} heights/s)`);
  assert.ok(worst.accel<40,'No jerky starts or stops');
  assert.ok(worst.ballContact<=2&&worst.bounce<=1&&worst.ballJoin<=3,`${sport} ball meets every hand, racket, paddle and floor bounce`);
  assert.ok(worst.ballStep<=140,'The ball never jumps between frames');
  assert.ok(worst.heroCovered<=.3&&worst.castCovered<=.6,`${sport} figures do not hide each other`);
  assert.deepEqual(sportsSceneAt(sport,0),sportsSceneAt(sport,SPORTS_DURATION),'The loop is seamless');
  // The ball meets the hand / racket / paddle at the contact moment.
  if(sport!=='rugby') {
    const ball=sportsSceneAt(sport,profile.contact+1e-6).ball||sportsSceneAt(sport,profile.contact-1e-3).ball,hand=contactPoint(sport,profile.contact);
    assert.ok(ball&&Math.hypot(ball.x-hand[0],ball.y-hand[1])<30,`${sport} ball meets the contact point`);
  }
  if(sport==='basketball'){const top=sportsSceneAt(sport,5.2).ball;assert.ok(Math.hypot(top.x-profile.rim[0],top.y-profile.rim[1])<12,'Shot reaches the photo rim');}
  assert.ok(sportsSceneAt(sport,profile.contact+2).celebration>0);
  for(const kind of ['stadium','athlete']) {
    const bytes=fs.readFileSync(`web/sport-art/${sport}-${kind}-v1.png`);
    assert.equal(bytes.subarray(1,4).toString(),'PNG');
    if(kind==='athlete'){assert.equal(bytes[25],6,'Athlete sheet keeps RGBA transparency');assert.ok(Math.abs(bytes.readUInt32BE(20)*4-bytes.readUInt32BE(16)*Math.ceil(POSE_BOUNDS[sport].length/4))<=4,'Sheet rows: legend rows + cast rows (4 cells per row)');}
  }
  for(const pose of Object.keys(CONTACTS[sport])) assert.ok(+pose>=0&&+pose<POSE_BOUNDS[sport].length);
}
function mount(sport,{reduced=false,dashboard=true}={}) {
  const events={},bodyClasses=new Set(),images=[],frames=new Map(),draws=[],texts={};
  let counter=0;
  const gradient={addColorStop(){}};
  const context=new Proxy({drawImage(...args){draws.push(args);},createImageData:(w,h)=>({data:new Uint8ClampedArray(w*h*4)}),getImageData:(x,y,w,h)=>({data:new Uint8ClampedArray(w*h*4)}),createRadialGradient:()=>gradient,createLinearGradient:()=>gradient},{get:(o,k)=>o[k]||(()=>{})});
  const canvas={clientWidth:390,clientHeight:700,style:{},getContext:()=>context,parentElement:{querySelector:()=>null},after(){}};
  const button=()=>({events:{},addEventListener(k,fn){this.events[k]=fn;},setAttribute(k,v){this[k]=v;}});
  const node=s=>texts[s]||(texts[s]={});
  const controls={'#arena-toggle':button(),'#motion-toggle':button(),'#arena-phase':{},'.arena-progress i':{style:{}}};
  const preference={matches:reduced,addEventListener:(k,fn)=>events.preference=fn};
  const document={hidden:false,body:{dataset:{sport},classList:{toggle(k,on){on?bodyClasses.add(k):bodyClasses.delete(k);}}},
    querySelector:s=>s==='#arena-canvas'?(dashboard?canvas:null):controls[s]||(s.startsWith('.arena-badge')||s.startsWith('.arena-caption')?node(s):null),
    createElement:()=>({getContext:()=>context,style:{},setAttribute(){},toDataURL:()=>'data:,'}),addEventListener:(k,fn)=>events[k]=fn};
  class Image {constructor(){this.events={};this.complete=false;this.naturalWidth=0;images.push(this);}addEventListener(k,fn){this.events[k]=fn;} }
  const scope={document,window:{addEventListener:(k,fn)=>events[k]=fn},console:{error(){}},matchMedia:()=>preference,Image,devicePixelRatio:2,
    location:{search:''},URLSearchParams,requestAnimationFrame(fn){const id=++counter;frames.set(id,fn);return id;},cancelAnimationFrame:id=>frames.delete(id)};
  vm.runInNewContext(source,scope);
  return {events,images,frames,controls,document,bodyClasses,draws,preference,texts};
}
for(const sport of Object.keys(SPORT_PROFILES)) {
  const live=mount(sport);
  assert.deepEqual(live.images.map(i=>i.src),[`/sport-art/${sport}-stadium-v1.webp`,`/sport-art/${sport}-athlete-v1.webp`]);
  assert.equal(live.texts['.arena-badge>span'].textContent,'Animated scene · '+NAMES[sport],'Generic scene badge, no real athlete');
  assert.equal(live.texts['.arena-caption small'].textContent,'Animated scene · generic players · not match footage or a prediction');
  for(const img of live.images){img.complete=true;img.naturalWidth=16;img.naturalHeight=8;img.events.load();}
  assert.ok(live.draws.length>0,'Loaded artwork must be drawn');
  assert.equal(live.frames.size,1);
  live.controls['#arena-toggle'].events.click();assert.equal(live.frames.size,0);
  assert.equal(live.controls['#motion-toggle']['aria-pressed'],'true');
  live.controls['#motion-toggle'].events.click();assert.equal(live.frames.size,1);
  live.document.hidden=true;live.events.visibilitychange();assert.equal(live.frames.size,0);
  live.document.hidden=false;live.events.visibilitychange();assert.equal(live.frames.size,1);
  live.images[1].events.error();assert.ok(live.images[1].src.endsWith('-athlete-v1.png'),'WebP failure falls back to the PNG sheet');
  live.images[1].events.error();assert.doesNotMatch(live.controls['#arena-phase'].textContent,/unavailable/,'Athlete failure keeps the backdrop scene');
  live.images[0].events.error();assert.ok(live.images[0].src.endsWith('-stadium-v1.png'),'WebP failure falls back to the PNG stadium');
  live.images[0].events.error();assert.match(live.controls['#arena-phase'].textContent,/artwork unavailable/);
  live.preference.matches=true;live.events.preference();assert.equal(live.frames.size,0);
  assert.equal(mount(sport,{reduced:true}).frames.size,0,'Reduced motion shows a still frame');
  assert.equal(mount(sport,{dashboard:false}).images.length,0,'Other modules must not load scene images');
}
assert.equal(mount('nhl').images.length,0,'NHL keeps its original renderer');
assert.equal(mount('football').images.length,0,'Football keeps its own renderer');
assert.ok(!source.includes('sport-3d.mjs'),'The 3D scene is no longer loaded');
console.log('Generic animated scenes: legend + team-mates/opponents, synced ball contacts, 8-pose crossfades, smooth motion, ball-to-contact, photo rim, labels, pause, reduced motion, visibility and fallback checks passed.');
