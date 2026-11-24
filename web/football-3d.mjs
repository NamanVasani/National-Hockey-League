import * as THREE from './vendor/three.module.min.js';
import {loadHumanAssets,createPlayer} from './football-human.mjs?v=turf-human-3';
export {createPlayer} from './football-human.mjs?v=turf-human-3';
import {FOOTBALL as C,footballSceneAt,footballTrailAt,worldToLocal,ease,mix,clamp} from './football-state.mjs?v=turf-human-3';

const up=new THREE.Vector3(0,1,0),sphere=new THREE.SphereGeometry(1,16,12);
const material=(color,extra={})=>new THREE.MeshStandardMaterial({color,roughness:.86,...extra});
const v=point=>new THREE.Vector3(...point);
function mesh(parent,geometry,mat,position=[0,0,0],scale=[1,1,1]){
  const object=new THREE.Mesh(geometry,mat);object.position.set(...position);object.scale.set(...scale);object.castShadow=true;object.receiveShadow=true;parent.add(object);return object;
}
function textTexture(lines,{color='#fff6d8',background=null,width=512,height=512}={}){
  if(typeof document==='undefined')return null;
  const canvas=document.createElement('canvas');canvas.width=width;canvas.height=height;const context=canvas.getContext('2d');
  if(background){context.fillStyle=background;context.fillRect(0,0,width,height);}
  context.fillStyle=color;context.textAlign='center';context.textBaseline='middle';
  for(const line of lines){context.font=`${line.weight||800} ${line.size}px system-ui`;context.fillText(line.text,width/2,line.y);}
  const texture=new THREE.CanvasTexture(canvas);texture.colorSpace=THREE.SRGBColorSpace;return texture;
}
export function poseHero(player,hero){
  const root=[hero.root[0],C.hipHeight+hero.lift+hero.bob-hero.hipDrop,hero.root[2]];
  player.group.position.set(...root);player.group.rotation.set(0,hero.yaw,0);
  player.animate({distance:hero.run/(Math.PI*2)*C.stride,speed:hero.speed,time:hero.time});
  const feet={};for(const key of ['left','right']){const p=[...hero[key].position];p[1]+=C.ankleHeight+hero.lift;feet[key]=worldToLocal(p,root,hero.yaw);}
  const hands={};for(const [key,side] of [['left',-1],['right',1]]){
    const balance=ease(6.1,6.65,hero.time)*(1-ease(7.6,8.5,hero.time)),swing=ease(side<0?6.85:6.98,side<0?7.4:7.55,hero.time);
    const relaxed=[side*.29,.025+.012*Math.sin(hero.time*2.4),.07],strike=side<0?[-.50,mix(.23,.32,swing),mix(.20,-.18,swing)]:[mix(.37,.43,swing),mix(.12,.03,swing),mix(-.25,.32,swing)];
    const running=relaxed.map((n,i)=>mix(n,strike[i],balance));
    const finish=[side*.48,-.02,.06],raised=[side*.32,.86,.04];
    const target=finish.map((n,i)=>mix(n,raised[i],hero.jump));
    hands[key]=running.map((n,i)=>mix(n,target[i],hero.siuuu));
  }
  player.pose({feet,footYaw:{left:hero.left.yaw-hero.yaw,right:hero.right.yaw-hero.yaw},hands,lean:hero.lean,twist:hero.twist,roll:-.06*ease(6.2,6.7,hero.time)*(1-ease(7.5,8.3,hero.time)),headTilt:hero.siuuu*.06,weight:ease(5.85,6.4,hero.time),armWeight:ease(6.1,6.65,hero.time)});
}
export function poseRunner(player,state,t){
  player.group.position.set(state.root[0],C.hipHeight,state.root[2]);player.group.rotation.set(0,state.yaw,0);
  player.animate({distance:state.travel,speed:state.speed,time:t});
  const feet={},hands={};
  for(const [key,side] of [['left',-1],['right',1]]){
    const p=((state.travel/C.stride+(side<0?.5:0))%1+1)%1,swing=Math.sin(state.run+(side<0?0:Math.PI));
    const forward=p<.5?C.stride*(.25-p):mix(-C.stride/4,C.stride/4,ease(.5,1,p)),lift=p<.5?0:.20*Math.sin((p-.5)/.5*Math.PI);
    feet[key]=[side*.13,-.80+lift,forward];
    feet[key][2]+=state.lunge*(side>0?.38:-.14);feet[key][1]+=state.lunge*(side>0?.16:0);
    hands[key]=[side*.32,.22+Math.abs(swing)*.05,-swing*.20];
    feet[key]=feet[key].map((n,i)=>mix(n,[side*.16,-.80,.025][i],state.stop));
    hands[key]=hands[key].map((n,i)=>mix(n,[side*.31,.04,.06][i],state.stop));
    if(state.cheer&&side<0)hands[key]=hands[key].map((n,i)=>mix(n,[-.32,.92,.02][i],state.cheer));
  }
  player.pose({feet,hands,lean:-.08-state.lunge*.1,weight:state.lunge,armWeight:state.cheer||state.lunge});
}
export function poseKeeper(player,state){
  player.group.position.set(...state.root);
  const yaw=new THREE.Quaternion().setFromAxisAngle(up,Math.PI),roll=new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(0,0,1),state.roll);
  player.group.quaternion.copy(roll.multiply(yaw));
  player.animate({time:state.time,crouch:.3*(1-state.dive)});
  player.pose({feet:{left:[mix(-.23,-.38,state.dive),mix(-.80+state.crouch,-.48,state.dive),mix(.12,.30,state.dive)],right:[mix(.23,.10,state.dive),-.80+state.crouch,mix(-.10,-.28,state.dive)]},hands:{left:[mix(-.36,-.40,state.dive),mix(.13,.89,state.dive),mix(.28,.18,state.dive)],right:[mix(.36,.10,state.dive),mix(.13,.90,state.dive),mix(.28,.26,state.dive)]},lean:state.crouch*.8,twist:.12*state.dive});
  // Keep the complete skinned body above the grass throughout the dive landing.
  const floor=new THREE.Box3().setFromObject(player.group,true).min.y;if(floor<0){player.group.position.y-=floor;player.group.updateMatrixWorld(true);}
}
function line(parent,points,color='#f1efd5',opacity=1){const geo=new THREE.BufferGeometry().setFromPoints(points.map(v));const object=new THREE.LineSegments(geo,new THREE.LineBasicMaterial({color,transparent:opacity<1,opacity}));parent.add(object);return object;}
export function createTurfMaterial([map,normalMap,roughnessMap]){
  for(const texture of [map,normalMap,roughnessMap]){texture.wrapS=texture.wrapT=THREE.RepeatWrapping;texture.repeat.set(34,52.5);texture.anisotropy=8;}
  map.colorSpace=THREE.SRGBColorSpace;
  return new THREE.MeshPhysicalMaterial({color:'#a8b89c',map,normalMap,normalScale:new THREE.Vector2(.4,.4),roughnessMap,roughness:1,specularIntensity:.2});
}
function makePitch(){
  const canvas=document.createElement('canvas');canvas.width=2048;canvas.height=4096;
  const ctx=canvas.getContext('2d'),W=canvas.width,H=canvas.height;
  let seed=43;const random=()=>{seed=seed*16807%2147483647;return (seed-1)/2147483646;};
  // Transparent mowing and paint overlay above the two-metre turf tiles.
  for(let row=0;row<20;row++){
    ctx.fillStyle=row%2?'#15311818':'#cdd8a514';ctx.fillRect(0,row*H/20,W,H/20+1);
  }
  for(let i=0;i<750;i++){
    const x=random()*W,y=random()*H,radius=8+random()*45,patch=ctx.createRadialGradient(x,y,0,x,y,radius);
    patch.addColorStop(0,i%2?'#64754118':'#19382414');patch.addColorStop(1,'#64754100');ctx.fillStyle=patch;ctx.fillRect(x-radius,y-radius,radius*2,radius*2);
  }
  // Subtle wear at each goalmouth and penalty spot, as on a maintained grass pitch.
  for(const z of [-51,51]){
    const y=(z+52.5)/105*H;ctx.save();ctx.translate(W/2,y);ctx.scale(1,.5);
    const worn=ctx.createRadialGradient(0,0,0,0,0,W*.065);worn.addColorStop(0,'#b0a46b32');worn.addColorStop(1,'#b0a46b00');ctx.fillStyle=worn;ctx.fillRect(-W*.07,-W*.07,W*.14,W*.14);ctx.restore();
  }
  ctx.save();ctx.scale(W/68,H/105);ctx.strokeStyle='#e7e9d4';ctx.fillStyle='#e7e9d4';ctx.lineWidth=.12;ctx.lineJoin='round';
  const circle=(x,y,r,start=0,end=Math.PI*2)=>{ctx.beginPath();ctx.arc(x,y,r,start,end);ctx.stroke();};
  const spot=(x,y)=>{ctx.beginPath();ctx.arc(x,y,.14,0,Math.PI*2);ctx.fill();};
  ctx.strokeRect(.06,.06,67.88,104.88);ctx.beginPath();ctx.moveTo(0,52.5);ctx.lineTo(68,52.5);ctx.stroke();circle(34,52.5,9.15);spot(34,52.5);
  for(const end of [0,1]){
    ctx.save();if(end){ctx.translate(0,105);ctx.scale(1,-1);}
    for(const [width,depth] of [[40.32,16.5],[18.32,5.5]])ctx.strokeRect((68-width)/2,0,width,depth);
    spot(34,11);const angle=Math.asin(5.5/9.15);circle(34,11,9.15,angle,Math.PI-angle);
    circle(0,0,1,0,Math.PI/2);circle(68,0,1,Math.PI/2,Math.PI);ctx.restore();
  }
  ctx.restore();const tex=new THREE.CanvasTexture(canvas);tex.colorSpace=THREE.SRGBColorSpace;tex.anisotropy=8;return tex;
}
function buildStadium(scene,turf){
  const ground=mesh(scene,new THREE.PlaneGeometry(88,132),material('#172326'),[0,-.035,0]);ground.rotation.x=-Math.PI/2;ground.castShadow=false;
  const pitch=mesh(scene,new THREE.PlaneGeometry(68,105),turf,[0,0,0]);pitch.rotation.x=-Math.PI/2;pitch.castShadow=false;
  const paint=mesh(scene,pitch.geometry,new THREE.MeshPhysicalMaterial({color:'#ffffff',map:makePitch(),transparent:true,depthWrite:false,roughness:1,specularIntensity:.15}),[0,.001,0]);paint.rotation.x=-Math.PI/2;paint.castShadow=false;
  const tierMaterial=material('#28313a'),tierGeo=new THREE.BoxGeometry(1,1,1),tier=new THREE.InstancedMesh(tierGeo,tierMaterial,48),dummy=new THREE.Object3D();let index=0;
  for(let row=0;row<12;row++)for(const side of [-1,1]){
    dummy.position.set(0,row*.72+.7,side*(58+row*.9));dummy.scale.set(84,.7,.95);dummy.updateMatrix();tier.setMatrixAt(index++,dummy.matrix);
    dummy.position.set(side*(39+row*.9),row*.72+.7,0);dummy.scale.set(.95,.7,112);dummy.updateMatrix();tier.setMatrixAt(index++,dummy.matrix);
  }scene.add(tier);tier.receiveShadow=true;
  const fanData=[];
  for(let row=0;row<10;row++)for(let col=0;col<112;col++){
    const x=-40+col*.72,z=58.4+row*.9,y=1.25+row*.72;
    fanData.push([x,y,z]);if(col%2===0)fanData.push([-39-row*.9,y,-38+col*.69],[39+row*.9,y,-38+col*.69]);
  }
  const heads=new THREE.InstancedMesh(new THREE.SphereGeometry(.09,6,5),material('#b48c71'),fanData.length);
  const bodies=new THREE.InstancedMesh(new THREE.CapsuleGeometry(.105,.21,2,5),material('#ffffff'),fanData.length);
  const colors=['#9c2940','#e4e4d7','#1b624a','#b0a187','#273d6a','#d6aa5f'];
  fanData.forEach((p,i)=>{dummy.position.set(...p);dummy.scale.set(1,1,1);dummy.updateMatrix();heads.setMatrixAt(i,dummy.matrix);dummy.position.y-=.23;dummy.updateMatrix();bodies.setMatrixAt(i,dummy.matrix);bodies.setColorAt(i,new THREE.Color(colors[i%colors.length]));});scene.add(heads,bodies);
  for(const x of [-26,26]){
    mesh(scene,new THREE.CylinderGeometry(.12,.18,17,8),material('#737c83'),[x,8.5,57]);
    mesh(scene,new THREE.BoxGeometry(4,.8,.5),material('#f8f4da',{emissive:'#fff4c4',emissiveIntensity:3}),[x,17,57]);
  }
  const boardTexture=textTexture([{text:'I C E E D G E',size:95,y:125},{text:'THE BEAUTIFUL GAME',size:32,y:218}],{background:'#10281e',width:1024,height:300});
  for(const x of [-23,-11,0,11,23])mesh(scene,new THREE.PlaneGeometry(9,2.64),new THREE.MeshBasicMaterial({map:boardTexture}),[x,1.5,56.9]).rotation.y=Math.PI;
  return {heads,bodies,fanData,dummy};
}
function buildGoal(scene){
  const group=new THREE.Group();scene.add(group);const post=material('#f4f1e5',{roughness:.45});
  for(const x of [-3.66,3.66]){const object=mesh(group,new THREE.CylinderGeometry(.06,.06,2.44,12),post,[x,1.22,C.goalZ]);}
  const bar=mesh(group,new THREE.CylinderGeometry(.06,.06,7.44,12),post,[0,2.44,C.goalZ]);bar.rotation.z=Math.PI/2;
  const points=[];
  for(let x=-3.66;x<=3.67;x+=.24)points.push([x,0,C.netZ],[x,2.44,C.netZ],[x,2.44,C.goalZ],[x,2.44,C.netZ]);
  for(let y=0;y<=2.45;y+=.20){points.push([-3.66,y,C.netZ],[3.66,y,C.netZ]);for(const x of [-3.66,3.66])points.push([x,y,C.goalZ],[x,y,C.netZ]);}
  for(const x of [-3.66,3.66])for(let z=C.goalZ;z<=C.netZ;z+=.25)points.push([x,0,z],[x,2.44,z]);
  const net=line(group,points,'#e1e5dd',.44);net.userData.rest=new Float32Array(net.geometry.attributes.position.array);return net;
}
function makeBall(scene){
  const canvas=document.createElement('canvas');canvas.width=512;canvas.height=256;const ctx=canvas.getContext('2d');ctx.fillStyle='#f4f1df';ctx.fillRect(0,0,512,256);ctx.strokeStyle='#48564e';ctx.lineWidth=2;
  for(let row=0;row<4;row++)for(let col=0;col<8;col++){const x=(col+(row%2)*.5)*64,y=row*72+20;ctx.beginPath();for(let n=0;n<6;n++){const a=n*Math.PI/3;n?ctx.lineTo(x+31*Math.cos(a),y+31*Math.sin(a)):ctx.moveTo(x+31*Math.cos(a),y+31*Math.sin(a));}ctx.closePath();ctx.fillStyle=(row+col)%3===0?'#17291d':'#f4f1df';ctx.fill();ctx.stroke();}
  const texture=new THREE.CanvasTexture(canvas);texture.colorSpace=THREE.SRGBColorSpace;
  return mesh(scene,new THREE.SphereGeometry(C.ballRadius,24,18),material('#ffffff',{map:texture,roughness:.66}));
}
export function cameraPose(state,aspect){
  const follow=ease(7.15,7.85,state.actionTime)*(1-ease(8.5,9.4,state.actionTime));
  const target=[mix(state.hero.root[0],state.ball[0],follow),mix(1.1,state.ball[1],follow),mix(state.hero.root[2]+4,state.ball[2]+.8,follow)];
  const portrait=aspect<.9,back=portrait?16:12,side=portrait?-2.8:-10;
  if(portrait)target[0]=mix(state.hero.root[0],0,follow);
  const position=[target[0]+side,portrait?5.8:4.6,target[2]-back],close=ease(9.3,10.7,state.actionTime);
  const endTarget=[state.hero.root[0],1.0,state.hero.root[2]],endPosition=[state.hero.root[0]+(portrait?-3:-4),portrait?2.5:2.7,state.hero.root[2]-(portrait?6.5:6)];
  const base=portrait?58:46,reference=portrait?.557:1.65,fov=Math.min(84,2*Math.atan(Math.tan(base*Math.PI/360)*Math.max(1,reference/aspect)/1.12)*180/Math.PI);
  return {position:position.map((n,i)=>mix(n,endPosition[i],close)),target:target.map((n,i)=>mix(n,endTarget[i],close)),fov};
}
export async function startFootball3D(canvas){
  const loader=new THREE.TextureLoader();
  const [, ...turf]=await Promise.all([loadHumanAssets(),...['color','normal','roughness'].map(kind=>loader.loadAsync(`/football-assets/turf-${kind}.jpg?v=1`))]);
  const renderer=new THREE.WebGLRenderer({canvas,antialias:true,alpha:false,powerPreference:'high-performance'});
  renderer.setPixelRatio(Math.min(devicePixelRatio||1,1.5));renderer.shadowMap.enabled=true;renderer.shadowMap.type=THREE.PCFSoftShadowMap;
  renderer.outputColorSpace=THREE.SRGBColorSpace;renderer.toneMapping=THREE.ACESFilmicToneMapping;renderer.toneMappingExposure=1.05;
  const scene=new THREE.Scene();scene.background=new THREE.Color('#101a2a');scene.fog=new THREE.Fog('#101a2a',45,125);
  scene.add(new THREE.HemisphereLight('#dae3ef','#4d5143',1.35));
  const key=new THREE.DirectionalLight('#ffebc9',2.6);key.position.set(-12,26,36);key.target.position.set(0,0,43);key.castShadow=true;key.shadow.mapSize.set(2048,2048);key.shadow.camera.left=-19;key.shadow.camera.right=19;key.shadow.camera.top=20;key.shadow.camera.bottom=-20;key.shadow.camera.near=1;key.shadow.camera.far=75;key.shadow.bias=-.0003;key.shadow.normalBias=.025;scene.add(key,key.target);
  key.shadow.normalBias=.006;key.shadow.camera.updateProjectionMatrix();
  const fill=new THREE.DirectionalLight('#d2deee',.85);fill.position.set(20,12,50);scene.add(fill);
  const crowd=buildStadium(scene,createTurfMaterial(turf)),net=buildGoal(scene),ball=makeBall(scene);
  const trail=new THREE.Line(new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(),new THREE.Vector3(),new THREE.Vector3()]),new THREE.LineBasicMaterial({color:'#edf5d8',transparent:true,opacity:.28}));trail.frustumCulled=false;scene.add(trail);
  const hero=createPlayer(),defender=createPlayer({shirt:'#e9eced',shorts:'#17344e',socks:'#f1f2e6',gait:'Walk_Loop',number:'4',name:'VISITORS',skin:'#c59170',hairColor:'#39261b'}),defender2=createPlayer({shirt:'#e9eced',shorts:'#17344e',socks:'#f1f2e6',gait:'Walk_Loop',number:'5',name:'VISITORS',skin:'#724d36',hairColor:'#171413'}),teammate=createPlayer({number:'10',name:'HOME',skin:'#a47153',hairColor:'#30221b'}),keeper=createPlayer({shirt:'#4f9fda',shorts:'#2f81b8',socks:'#2f81b8',number:'1',name:'KEEPER',hairColor:'#4a3524',keeper:true});
  for(const player of [hero,defender,defender2,teammate,keeper])scene.add(player.group);
  for(const player of [hero,defender,defender2,teammate,keeper])player.group.traverse(object=>{if(object.isMesh)for(const mat of [].concat(object.material)){mat.transparent=true;mat.needsUpdate=true;}});
  const camera=new THREE.PerspectiveCamera(46,1,.1,200);
  const preference=matchMedia('(prefers-reduced-motion: reduce)'),buttons=['#arena-toggle','#motion-toggle'].map(id=>document.querySelector(id)).filter(Boolean),phase=document.querySelector('#arena-phase'),progress=document.querySelector('.arena-progress i'),outro=document.querySelector('.football-outro');
  let elapsed=preference.matches?C.poster:0,paused=preference.matches,last=null,frame=null,lost=false,crowdTick=0,crowdActive=false;
  function draw(){
    const state=footballSceneAt(elapsed);
    for(const player of [hero,defender,defender2,teammate]){player.group.visible=state.players>0;player.group.traverse(object=>{if(object.isMesh)for(const mat of [].concat(object.material))mat.opacity=state.players;});}
    keeper.group.visible=state.keeperAlpha>0;keeper.group.traverse(object=>{if(object.isMesh)for(const mat of [].concat(object.material))mat.opacity=state.keeperAlpha;});
    if(outro){outro.style.opacity=String(state.brand);outro.style.transform=`translateY(${(1-state.brand)*12}px)`;}
    poseHero(hero,state.hero);poseRunner(defender,state.defender,state.actionTime);poseRunner(defender2,state.defender2,state.actionTime);poseRunner(teammate,state.teammate,state.actionTime);poseKeeper(keeper,state.keeper);
    ball.position.set(...state.ball);const spin=Math.max(0,state.actionTime-7.15)*20;ball.rotation.set(spin,spin*.2,0);
    const streak=footballTrailAt(elapsed);trail.visible=Boolean(streak);if(streak){streak.forEach((p,i)=>trail.geometry.attributes.position.setXYZ(i,...p));trail.geometry.attributes.position.needsUpdate=true;}
    const vertices=net.geometry.attributes.position,rest=net.userData.rest;
    for(let i=0;i<vertices.count;i++){const x=rest[i*3],y=rest[i*3+1],z=rest[i*3+2],anchor=clamp((z-C.goalZ)/(C.netZ-C.goalZ)),weight=Math.exp(-((x-2.8)**2+(y-1.6)**2)/2.8);vertices.setZ(i,z+state.net*.13*anchor*weight);}vertices.needsUpdate=true;
    if(state.celebration&&crowdTick++%3===0||!state.celebration&&crowdActive){crowd.fanData.forEach(([x,y,z],i)=>{const jump=Math.max(0,Math.sin(state.t*6+i*1.7))*.17*state.celebration;crowd.dummy.position.set(x,y+jump,z);crowd.dummy.updateMatrix();crowd.heads.setMatrixAt(i,crowd.dummy.matrix);crowd.dummy.position.y-=.23;crowd.dummy.updateMatrix();crowd.bodies.setMatrixAt(i,crowd.dummy.matrix);});crowd.heads.instanceMatrix.needsUpdate=true;crowd.bodies.instanceMatrix.needsUpdate=true;}crowdActive=state.celebration>0;
    const view=cameraPose(state,camera.aspect);camera.position.set(...view.position);camera.fov=view.fov;camera.lookAt(...view.target);camera.updateProjectionMatrix();renderer.render(scene,camera);
    if(phase)phase.textContent=lost?'3D graphics paused · reload to retry':state.phase;if(progress)progress.style.transform=`scaleX(${state.t/C.duration})`;
    document.body.classList.toggle('intro-finished',state.t>=5);
    canvas.style.opacity=String(state.fade*ease(0,.35,state.t));
  }
  function tick(now){frame=null;if(paused||document.hidden||lost){last=null;return;}if(last!==null)elapsed+=Math.min(.1,(now-last)/1000);last=now;draw();frame=requestAnimationFrame(tick);}
  function sync(){if(frame!==null)cancelAnimationFrame(frame);frame=null;last=null;for(const button of buttons){button.textContent=paused?'Play animation':'Pause animation';button.setAttribute('aria-pressed',String(paused));}document.body.classList.toggle('motion-paused',paused);draw();if(!paused&&!document.hidden&&!lost)frame=requestAnimationFrame(tick);}
  function resize(){const width=Math.max(1,canvas.clientWidth),height=Math.max(1,canvas.clientHeight);renderer.setSize(width,height,false);camera.aspect=width/height;draw();}
  for(const button of buttons)button.addEventListener('click',()=>{paused=!paused;sync();});
  preference.addEventListener('change',()=>{paused=preference.matches;if(paused)elapsed=C.poster;sync();});document.addEventListener('visibilitychange',sync);window.addEventListener('resize',resize);
  canvas.addEventListener('webglcontextlost',event=>{event.preventDefault();lost=true;paused=true;if(frame!==null)cancelAnimationFrame(frame);frame=null;if(phase)phase.textContent='3D graphics unavailable · reload to retry';});
  canvas.addEventListener('webglcontextrestored',()=>{lost=false;resize();sync();});
  resize();sync();return {renderer,scene,camera,players:{hero,keeper,defender,defender2,teammate},renderAt(seconds){elapsed=seconds;draw();},dispose(){paused=true;if(frame!==null)cancelAnimationFrame(frame);renderer.dispose();}};
}
