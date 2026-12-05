const ACTION={duration:22,runStart:1.6,plant:6.4,windup:6.7,contact:7.15,netTime:8.15,
  goalZ:52.5,netZ:54.25,goalWidth:7.32,goalHeight:2.44,ballRadius:.11,
  bootToe:.24,bootToeHeight:.065,hipHeight:.94,stride:1.6,ankleHeight:.14,thigh:.45,calf:.43};
export const clamp=value=>Math.max(0,Math.min(1,value));
export const ease=(a,b,t)=>{const p=clamp((t-a)/(b-a));return p*p*(3-2*p);};
export const mix=(a,b,p)=>a+(b-a)*p;
export const point=(a,b,p)=>a.map((v,i)=>mix(v,b[i],p));
function swingPoint(a,b,velocityA,velocityB,time,duration){const p=clamp(time),p2=p*p,p3=p2*p;return a.map((v,i)=>(2*p3-3*p2+1)*v+(p3-2*p2+p)*duration*velocityA[i]+(-2*p3+3*p2)*b[i]+(p3-p2)*duration*velocityB[i]);}
const start=[-5.2,0,17.5],finish=[-.18,0,33.35],ballSpot=[0,.11,34],netSpot=[2.8,1.6,54.25];
const shotLength=Math.hypot(netSpot[0],netSpot[2]-ballSpot[2]);
export const shotDirection=[netSpot[0]/shotLength,0,(netSpot[2]-ballSpot[2])/shotLength];
const gap=Math.sqrt(ACTION.ballRadius**2-(ACTION.ballRadius-ACTION.bootToeHeight)**2);
export const contactFoot=[-shotDirection[0]*(gap+ACTION.bootToe),0,34-shotDirection[2]*(gap+ACTION.bootToe)];
export const shotYaw=Math.atan2(shotDirection[0],shotDirection[2]);
ACTION.goalTime=ACTION.contact+(ACTION.netTime-ACTION.contact)*(ACTION.goalZ+ACTION.ballRadius-34)/(ACTION.netZ-34);
export const FOOTBALL={...ACTION,duration:24,runStart:4.5,plant:12.65,windup:12.95,contact:13.4,goalTime:ACTION.goalTime+6.25,netTime:14.4,turnStart:15.95,landing:16.61,poster:17.2};

export function solveJoint(hip,ankle,upper,lower,pole=[0,0,1]){
  const delta=ankle.map((v,i)=>v-hip[i]),length=Math.hypot(...delta)||.001,dir=delta.map(v=>v/length);
  const reach=Math.max(Math.abs(upper-lower)+.0001,Math.min(length,upper+lower-.0001));
  const along=(upper*upper-lower*lower+reach*reach)/(2*reach),height=Math.sqrt(Math.max(0,upper*upper-along*along));
  const dot=pole.reduce((sum,v,i)=>sum+v*dir[i],0),side=pole.map((v,i)=>v-dot*dir[i]);
  let sideLength=Math.hypot(...side);
  if(sideLength<.001){side[0]=dir[1];side[1]=-dir[0];side[2]=0;sideLength=Math.hypot(...side)||1;}
  return hip.map((v,i)=>v+dir[i]*along+side[i]/sideLength*height);
}
function stride(root,distance,offset,heading,lateral){
  const p=((distance/FOOTBALL.stride+offset)%1+1)%1,forward=p<.5?FOOTBALL.stride*(.25-p):mix(-FOOTBALL.stride/4,FOOTBALL.stride/4,ease(.5,1,p));
  const lift=p<.5?0:.20*Math.sin((p-.5)/.5*Math.PI);
  return [root[0]+Math.cos(heading)*lateral+Math.sin(heading)*forward,lift,root[2]-Math.sin(heading)*lateral+Math.cos(heading)*forward];
}
export function worldToLocal(position,root,yaw){
  const x=position[0]-root[0],z=position[2]-root[2];
  return [Math.cos(yaw)*x-Math.sin(yaw)*z,position[1]-root[1],Math.sin(yaw)*x+Math.cos(yaw)*z];
}
export function bootContact(foot){return [foot.position[0]+Math.sin(foot.yaw)*FOOTBALL.bootToe,foot.position[1]+FOOTBALL.bootToeHeight,foot.position[2]+Math.cos(foot.yaw)*FOOTBALL.bootToe];}
function actionAt(seconds){
  const clock=Number.isFinite(seconds)?seconds:0,t=clock>=0?clock%ACTION.duration:(clock%ACTION.duration+ACTION.duration)%ACTION.duration;
  const run=ease(ACTION.runStart,ACTION.plant,t),root=point(start,finish,run),travel=Math.hypot(root[0]-start[0],root[2]-start[2]);
  const heading=Math.atan2(finish[0]-start[0],finish[2]-start[2]),yaw=heading*(1-ease(5.8,6.4,t));
  const load=ease(6.1,6.7,t)*(1-ease(7.15,7.8,t)),follow=ease(6.95,7.65,t),recover=ease(7.95,8.5,t);
  root[0]+=-.07*load+.12*recover;root[2]+=.10*follow+.40*recover;
  let left=stride(root,travel,.5,heading,-.13),right=stride(root,travel,0,heading,.13);
  const plant=ease(5.9,ACTION.plant,t),support=[-.34,0,33.4];
  left=point(left,support,plant);right=point(right,[.06,0,33.55],plant);
  if(t>=ACTION.plant){
    if(t<ACTION.windup)right=point([.06,0,33.55],[.06,.35,32.72],ease(ACTION.plant,ACTION.windup,t));
    else if(t<=ACTION.contact)right=swingPoint([.06,.35,32.72],contactFoot,[0,0,0],[0,0,4.2],(t-ACTION.windup)/(ACTION.contact-ACTION.windup),ACTION.contact-ACTION.windup);
    else if(t<7.4)right=swingPoint(contactFoot,[.02,.5,34.05],[0,0,4.2],[0,0,0],(t-ACTION.contact)/(7.4-ACTION.contact),7.4-ACTION.contact);
    else right=point([.02,.5,34.05],[.12,0,33.90],ease(7.4,7.95,t));
    if(t>=7.95){left=point(support,[-.26,0,33.90],recover);left[1]=.16*Math.sin(recover*Math.PI);}
  }
  const jump=ease(9.6,9.8,t)*(1-ease(10.15,10.36,t));
  const lift=t>=9.7&&t<10.36?Math.max(0,9.81*.66/2*(t-9.7)-4.905*(t-9.7)**2):0;
  const celebration=ease(ACTION.goalTime,8.65,t),turn=ease(9.7,10.36,t)*Math.PI;
  if(t>=9.4){
    const prepare=ease(9.4,9.7,t);
    left=point(left,[root[0]-.16,0,root[2]+.02],prepare);right=point(right,[root[0]+.16,0,root[2]+.02],prepare);
  }
  if(t>=9.7){
    const spread=mix(.16,.31,ease(10.10,10.36,t));
    const foot=side=>[root[0]+Math.cos(turn)*side+Math.sin(turn)*.02,0,root[2]-Math.sin(turn)*side+Math.cos(turn)*.02];
    left=foot(-spread);right=foot(spread);
  }
  const pace=(a,b,length)=>{const p=clamp((t-a)/(b-a));return t>a&&t<b?length*6*p*(1-p)/(b-a):0;};
  const hero={time:t,speed:pace(1.6,6.4,Math.hypot(finish[0]-start[0],finish[2]-start[2])),root,yaw:t>=9.7?turn:yaw,left:{position:left,yaw:t>=9.7?turn:0},right:{position:right,yaw:t>=9.7?turn:t>=6.4&&t<8.6?shotYaw:0},
    run:travel/ACTION.stride*Math.PI*2,runPower:ease(1.6,2.2,t)*(1-ease(5.9,6.4,t)),lift,
    bob:.018*Math.sin(travel/ACTION.stride*Math.PI*2)**2*ease(1.6,2.2,t)*(1-ease(5.9,6.4,t)),
    hipDrop:.065*ease(6.1,6.5,t)*(1-ease(8,8.5,t))+.09*ease(9.4,9.7,t)*(1-ease(9.7,9.84,t))+.13*ease(10.25,10.36,t)*(1-ease(10.36,10.75,t)),
    twist:.32*load-.24*ease(7.05,7.55,t)*(1-ease(7.7,8.5,t)),
    lean:.22*ease(6.2,7.3,t)*(1-ease(7.6,8.5,t)),siuuu:ease(9.7,10.36,t),jump};
  let ball;
  if(t<=ACTION.contact)ball=[...ballSpot];
  else if(t<=ACTION.netTime){const p=(t-ACTION.contact)/(ACTION.netTime-ACTION.contact);ball=point(ballSpot,netSpot,p);ball[1]+=.32*Math.sin(p*Math.PI);}
  else {
    const age=t-ACTION.netTime,fall=(-.4+Math.sqrt(.16+4*4.905*1.49))/9.81,bounce=age-fall;
    const height=age<fall?1.6-.4*age-4.905*age*age:bounce<1.2/4.905?.11+1.2*bounce-4.905*bounce*bounce:.11;
    ball=[2.8-.18*(1-Math.exp(-3*age)),Math.max(.11,height),54.25-.50*(1-Math.exp(-4*age))];
  }
  const react=ease(7.32,7.92,t),land=ease(7.92,8.8,t),crouch=.08*ease(6.4,7.15,t)*(1-react);
  const keeper={time:t,root:[mix(0,1.38,react),mix(.94,.56,land)+.22*Math.sin(react*Math.PI)-crouch,51.8],
    yaw:Math.PI,roll:-1.22*react,dive:react,land,crouch};
  const defender={root:[mix(1.9,.92,ease(2.7,7.6,t)),0,mix(37.6,35.05,ease(2.7,7.6,t))],yaw:Math.atan2(-.98,-2.55),
    lunge:ease(6.7,7.45,t)*(1-ease(8,9,t))};
  const defender2={root:[mix(-4.6,-3.5,ease(2,7,t)),0,mix(40,42,ease(2,7,t))],yaw:Math.atan2(1.1,2),lunge:0};
  const teammate={root:[mix(-6.6,-4.6,ease(2,7.5,t)),0,mix(33,43.5,ease(2,7.5,t))],yaw:Math.atan2(2,10.5),lunge:0};
  for(const [player,origin] of [[defender,[1.9,37.6]],[defender2,[-4.6,40]],[teammate,[-6.6,33]]]){player.travel=Math.hypot(player.root[0]-origin[0],player.root[2]-origin[1]);player.run=player.travel/ACTION.stride*Math.PI*2;}
  defender.speed=pace(2.7,7.6,Math.hypot(.98,2.55));defender2.speed=pace(2,7,Math.hypot(1.1,2));teammate.speed=pace(2,7.5,Math.hypot(2,10.5));
  defender.stop=ease(7.6,8.3,t);defender2.stop=ease(7,7.7,t);teammate.stop=ease(7.5,8.3,t);teammate.cheer=ease(8.6,9.7,t);
  return {t,hero,ball,keeper,defender,defender2,teammate,celebration,
    net: t<ACTION.netTime?0:Math.exp(-(t-ACTION.netTime)*4)*Math.sin((t-ACTION.netTime)*28),
    phase:t<1.6?'One decisive chance':t<6.4?'The striker closes on the ball':t<7.15?'Plant. Strike. Follow through.':t<ACTION.goalTime?'The shot · the keeper dives':t<9.7?'GOAL · 1–0':t<10.36?'The jump and turn':'The celebration',
    goal:t>=ACTION.goalTime,fade:1-ease(21.4,22,t)};
}

// Retain the NHL story beats while preserving real-time kick, flight and keeper choreography.
export function footballSceneAt(seconds){
  const clock=Number.isFinite(seconds)?seconds:0,t=clock>=0?clock%FOOTBALL.duration:(clock%FOOTBALL.duration+FOOTBALL.duration)%FOOTBALL.duration;
  const actionTime=t<4.5?t*1.6/4.5:t<12.65?1.6+(t-4.5)*4.8/8.15:t-6.25;
  const action=actionAt(actionTime),timeScale=t<4.5?1.6/4.5:t<12.65?4.8/8.15:1;
  for(const actor of [action.hero,action.defender,action.defender2,action.teammate])actor.speed*=timeScale;
  const players=ease(4.5,5.1,t)*(1-ease(18,20,t));
  return {...action,t,actionTime,players,keeperAlpha:1-ease(18,20,t),brand:ease(19.5,22,t)*(1-ease(23.4,24,t)),fade:1-ease(23.6,24,t),
    phase:t<4.5?'The pitch wakes':t<12.65?'The player approaches the ball':t<13.4?'Set the kick':t<FOOTBALL.goalTime?'The release · keeper dives':t<15.95?'Into the net':t<19.5?'The celebration':'IceEdge · read the moment'};
}
export function footballTrailAt(seconds){
  const state=footballSceneAt(seconds);if(state.t<=FOOTBALL.contact||state.t>=FOOTBALL.netTime)return null;
  return [.055,.025,0].map(age=>footballSceneAt(Math.max(FOOTBALL.contact,state.t-age)).ball);
}
