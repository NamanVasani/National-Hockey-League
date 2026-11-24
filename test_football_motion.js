'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
(async()=>{
  const THREE=await import('./web/vendor/three.module.min.js');
  const {FOOTBALL:C,footballSceneAt,footballTrailAt,bootContact}=await import('./web/football-state.mjs');
  const {createPlayer,poseHero,poseKeeper,poseRunner,cameraPose,createTurfMaterial}=await import('./web/football-3d.mjs');
  assert.equal(THREE.REVISION,'180');
  const turfTextures=Array.from({length:3},()=>new THREE.Texture()),turf=createTurfMaterial(turfTextures);
  assert.equal(turf.normalMap,turfTextures[1]);assert.equal(turf.roughnessMap,turfTextures[2]);
  assert.equal(turf.specularIntensity,.2,'Dry turf must not have a plastic sheen');
  assert.equal(turf.map.colorSpace,THREE.SRGBColorSpace);assert.equal(turf.normalMap.colorSpace,THREE.NoColorSpace);
  for(const texture of turfTextures){assert.deepEqual(texture.repeat.toArray(),[34,52.5]);assert.equal(texture.wrapS,THREE.RepeatWrapping);assert.equal(texture.wrapT,THREE.RepeatWrapping);}
  const provenance=JSON.parse(fs.readFileSync('web/football-assets/source.json','utf8')).turf;
  for(const [name,digest] of Object.entries(provenance.files)){const bytes=fs.readFileSync('web/football-assets/'+name);assert.equal(bytes.subarray(0,2).toString('hex'),'ffd8');assert.equal(require('node:crypto').createHash('sha256').update(bytes).digest('hex'),digest);}
  assert.ok(cameraPose(footballSceneAt(10),1.7).fov<42,'The football camera must give the requested modest zoom');
  const {loadForNode}=await import('./test_football_asset_loader.mjs');
  const loaded={athlete:await loadForNode('./web/football-assets/athlete.glb'),hair:await loadForNode('./web/football-assets/hair.glb')};
  const hero=createPlayer({},loaded),keeper=createPlayer({keeper:true},loaded),runner=createPlayer({number:'4'},loaded),ballVector=new THREE.Vector3();
  assert.ok(Object.keys(hero.bones).length>=60, 'Characters must have a real human skeleton');
  assert.notEqual(hero.bones.pelvis,runner.bones.pelvis,'Each player must have an independent skeleton');
  const kit=hero.body.getObjectByName('SuperHero_Male').material,shader={uniforms:{},vertexShader:THREE.ShaderLib.standard.vertexShader,fragmentShader:THREE.ShaderLib.standard.fragmentShader};kit.onBeforeCompile(shader);
  assert.equal(shader.uniforms.kitShirt.value.getHexString(),'c5263e');
  assert.ok(shader.fragmentShader.indexOf('float kit =')<shader.fragmentShader.indexOf('if (kit > .5) normal'),'Cloth shading must be defined before the normal override');
  assert.match(shader.vertexShader,/kitPosition = position;/,'Kit edges must use the undeformed human mesh');
  for(const name of ['Walk_Loop','Jog_Fwd_Loop','Idle_Loop'])assert.ok(loaded.athlete.animations.some(c=>c.name===name));
  hero.animate({distance:0,speed:2,time:1});const shoulder=hero.bones.upperarm_l.quaternion.clone(),hip=hero.bones.pelvis.quaternion.clone();
  hero.animate({distance:.6,speed:2,time:1.3});assert.ok(shoulder.angleTo(hero.bones.upperarm_l.quaternion)>.1,'Arms use the authored running cycle');assert.ok(hip.angleTo(hero.bones.pelvis.quaternion)>.01,'Pelvis participates in locomotion');
  const contact=footballSceneAt(C.contact);poseHero(hero,contact.hero);hero.group.updateMatrixWorld(true);
  const toe=hero.limbs.right.boot.localToWorld(new THREE.Vector3(0,C.bootToeHeight,C.bootToe));
  assert.ok(Math.abs(toe.distanceTo(new THREE.Vector3(...contact.ball))-C.ballRadius)<1e-5,'Rendered boot surface must touch the rendered ball sphere');
  assert.ok(toe.distanceTo(new THREE.Vector3(...bootContact(contact.hero.right)))<1e-5);
  let previous=null,previousJoints=null,minKeeperClearance=Infinity,frames=0;
  const planted=[];
  for(let t=0;t<C.duration;t+=1/120){
    const s=footballSceneAt(t);poseHero(hero,s.hero);hero.group.updateMatrixWorld(true);poseKeeper(keeper,s.keeper);keeper.group.updateMatrixWorld(true);
    for(const key of ['left','right']){
      const boot=hero.limbs[key].boot,box=new THREE.Box3().setFromObject(boot);
      if(t>=C.plant&&s.hero[key].position[1]===0&&s.hero.lift===0)assert.ok(Math.abs(box.min.y)<1e-5,'Shoe soles must touch the pitch');
      const leg=hero.limbs[key],hip=leg.thigh.getWorldPosition(new THREE.Vector3()),knee=leg.calf.getWorldPosition(new THREE.Vector3()),ankle=leg.foot.getWorldPosition(new THREE.Vector3());
      assert.ok(hip.distanceTo(ankle)<=hip.distanceTo(knee)+knee.distanceTo(ankle)+1e-6,'Skinned leg stays within its skeletal reach');
      if(t>=C.plant&&s.actionTime<7.95&&key==='left')planted.push(boot.getWorldPosition(new THREE.Vector3()));
      if(t>=C.plant)assert.ok(boot.getWorldPosition(new THREE.Vector3()).distanceTo(new THREE.Vector3(...s.hero[key].position).add(new THREE.Vector3(0,s.hero.lift,0)))<1e-5,'Rendered feet must follow the grounded, airborne and recovery steps');
    }
    const joints=['pelvis','spine_03','Head','hand_l','hand_r','foot_l','foot_r'].map(name=>hero.bones[name].getWorldPosition(new THREE.Vector3()));
    if(t>=C.plant&&previousJoints)for(let i=0;i<joints.length;i++)assert.ok(joints[i].distanceTo(previousJoints[i])<.11,'Human joints must move continuously through the kick, recovery and landing');
    previousJoints=joints;
    if(t<=C.contact)assert.deepEqual(s.ball,[0,.11,34],'Ball cannot leave before the boot strikes');
    if(t<C.goalTime)assert.equal(s.goal,false,'Goal reaction must wait until the whole ball crosses the line');
    if(t>C.contact&&t<C.goalTime){
      ballVector.set(...s.ball);
      for(const key of ['left','right'])minKeeperClearance=Math.min(minKeeperClearance,keeper.limbs[key].hand.getWorldPosition(new THREE.Vector3()).distanceTo(ballVector));
      if(previous&&previous.t>C.contact){assert.ok(s.ball[2]>previous.ball[2]);assert.ok(ballVector.distanceTo(new THREE.Vector3(...previous.ball))<.2,'Flight must not teleport');}
    }
    if(s.actionTime>=8.8)assert.ok(new THREE.Box3().setFromObject(keeper.group,true).min.y>=-.001,'Keeper cannot land through the grass');
    for(const actor of [s.defender,s.defender2,s.teammate]){poseRunner(runner,actor,t);runner.group.updateMatrixWorld(true);assert.ok(Number.isFinite(runner.bones.pelvis.position.y));}

    assert.ok(s.ball[1]>=C.ballRadius-1e-9,'Ball cannot pass under the grass');
    previous=s;frames++;
  }
  assert.ok(planted.every(p=>p.distanceTo(planted[0])<1e-5),'Supporting boot must not slide during the kick');
  poseHero(hero,footballSceneAt(C.windup).hero);const windupChest=hero.bones.spine_03.getWorldQuaternion(new THREE.Quaternion()),windupHand=hero.limbs.left.hand.getWorldPosition(new THREE.Vector3());
  poseHero(hero,contact.hero);assert.ok(windupChest.angleTo(hero.bones.spine_03.getWorldQuaternion(new THREE.Quaternion()))>.10,'Chest must unwind into the strike');
  assert.ok(windupHand.distanceTo(hero.limbs.left.hand.getWorldPosition(new THREE.Vector3()))>.10,'Balance arm must counter the kicking leg');
  poseHero(hero,footballSceneAt(14.75).hero);assert.ok(hero.limbs.left.boot.getWorldPosition(new THREE.Vector3()).distanceTo(planted[0])>.4,'Player must step through after striking instead of freezing');
  assert.ok(footballSceneAt(C.landing).hero.hipDrop>.1,'Knees must absorb the celebration landing');
  assert.ok(minKeeperClearance>C.ballRadius+.10,'The goal shot must pass clear of the goalkeeper’s gloves');
  const goal=footballSceneAt(C.goalTime+1e-6);assert.ok(goal.ball[2]-C.ballRadius>C.goalZ);assert.ok(Math.abs(goal.ball[0])+C.ballRadius<C.goalWidth/2);assert.ok(goal.ball[1]+C.ballRadius<C.goalHeight);assert.equal(goal.goal,true);
  const before=footballSceneAt(C.contact-1e-5),after=footballSceneAt(C.contact+1e-5);
  const speedBefore=(contact.hero.right.position[2]-before.hero.right.position[2])/1e-5,speedAfter=(after.hero.right.position[2]-contact.hero.right.position[2])/1e-5;
  assert.ok(speedBefore>4&&Math.abs(speedBefore-speedAfter)<.005,'The boot must continue through the ball with matching velocity');
  for(const aspect of [2,1.7,1.1,.7,.557,.4])for(let t=0;t<C.netTime;t+=.05){
    const s=footballSceneAt(t),view=cameraPose(s,aspect),cam=new THREE.PerspectiveCamera(view.fov,aspect,.1,200);cam.position.set(...view.position);cam.lookAt(...view.target);cam.updateMatrixWorld(true);
    for(const p of [[-3.66,0,C.goalZ],[3.66,C.goalHeight,C.goalZ],s.ball]){const projected=new THREE.Vector3(...p).project(cam);assert.ok(Math.abs(projected.x)<.95&&Math.abs(projected.y)<.95,`Ball and goal must keep a framing margin after zoom: aspect ${aspect}, time ${t}`);}
  }
  assert.deepEqual(footballSceneAt(0),footballSceneAt(C.duration));
  assert.equal(C.duration,24);assert.equal(footballSceneAt(0).players,0);assert.equal(footballSceneAt(4.49).players,0);assert.ok(footballSceneAt(5).players>0);assert.equal(footballSceneAt(20).players,0);assert.equal(footballSceneAt(19.5).brand,0);assert.equal(footballSceneAt(22).brand,1);
  assert.equal(footballSceneAt(0).keeper.dive,0);assert.ok(footballSceneAt(C.contact+.5).keeper.dive>0);assert.match(footballSceneAt(23).phase,/IceEdge/);
  assert.equal(footballSceneAt(0).keeperAlpha,1);assert.equal(footballSceneAt(20).keeperAlpha,0);
  assert.ok(footballSceneAt(C.contact).keeper.crouch>0,'Keeper must prepare before the shot');
  poseKeeper(keeper,footballSceneAt(C.contact).keeper);keeper.group.updateMatrixWorld(true);assert.ok(Math.abs(new THREE.Box3().setFromObject(keeper.group).min.y)<1e-5,'Keeper must crouch with boots on the pitch');
  assert.ok(keeper.bones.pelvis.getWorldPosition(new THREE.Vector3()).y>.65,'Keeper must use an athletic ready stance rather than a deep squat');
  assert.ok(keeper.limbs.left.hand.getWorldPosition(new THREE.Vector3()).y<keeper.limbs.left.upperArm.getWorldPosition(new THREE.Vector3()).y,'Ready gloves must stay below the shoulders');
  assert.equal(footballTrailAt(C.contact),null);assert.equal(footballTrailAt(C.netTime),null);const streak=footballTrailAt(C.contact+.5);assert.deepEqual(streak[2],footballSceneAt(C.contact+.5).ball);assert.ok(streak[0][2]<streak[2][2]);
  const bootstrap=fs.readFileSync('web/football-motion.js','utf8').replace("import('/football-3d.mjs?v=turf-human-3')",'loadScene()');
  async function boot({sport='football',dashboard=true,fail=false}={}){
    let imported=0,started=0;const nodes={'#arena-phase':{},'#arena-toggle':{},'#motion-toggle':{}};
    const canvas={};const document={body:{dataset:{sport},classList:{remove(){}}},querySelector:s=>s==='#arena-canvas'?(dashboard?canvas:null):nodes[s]||null};
    const context={document,console:{error(){}},loadScene:()=>{imported++;return fail?Promise.reject(new Error('No WebGL')):Promise.resolve({startFootball3D:c=>{assert.equal(c,canvas);started++;}});}};
    vm.runInNewContext(bootstrap,context);await new Promise(resolve=>setImmediate(resolve));return {imported,started,nodes};
  }
  assert.equal((await boot()).started,1);assert.equal((await boot({sport:'nhl'})).imported,0);assert.equal((await boot({dashboard:false})).imported,0);
  const failed=await boot({fail:true});assert.match(failed.nodes['#arena-phase'].textContent,/unavailable/);assert.equal(failed.nodes['#arena-toggle'].disabled,true);
  assert.doesNotMatch(fs.readFileSync('web/football-3d.mjs','utf8'),/sport-art|new Image\(|fetch\(/,'3D scene must not load photo cutouts or make sports API requests');
  console.log(`Football 3D: ${frames} geometry frames, human torso/arm motion, continuous joints, recovery step, landing, kit shader, boot contact, grounded feet, keeper clearance, goal timing, six viewport shapes and loading failure passed.`);
})().catch(error=>{console.error(error);process.exitCode=1;});
