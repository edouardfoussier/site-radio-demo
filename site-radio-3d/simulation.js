'use strict';
const el = id => document.getElementById(id);
const view = el('viewport');
const T = window.THREE;
let renderer;
try {
  renderer = new T.WebGLRenderer({antialias:true, powerPreference:'high-performance'});
} catch (error) {
  view.append('La vue 3D nécessite WebGL. Ouvrez la simulation dans un navigateur avec accélération graphique.');
  throw error;
}
view.prepend(renderer.domElement);
renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
renderer.shadowMap.enabled = true;
renderer.shadowMap.type = T.PCFSoftShadowMap;
const scene = new T.Scene();
scene.background = new T.Color(0xdce7e3);
const camera = new T.OrthographicCamera(-12,12,8,-8,0.1,100);
const sun = new T.DirectionalLight(0xfff0d7,2.1);
sun.position.set(-7,16,10); sun.castShadow = true;
Object.assign(sun.shadow.camera,{left:-14,right:14,top:12,bottom:-12,far:50});
sun.shadow.mapSize.set(2048,2048); sun.shadow.normalBias = 0.015;
scene.add(sun,new T.HemisphereLight(0xf4ffff,0xc0c8b6,1.9));

const palette = new Map(), cube = new T.BoxGeometry(1,1,1);
function material(color) {
  if (!palette.has(color)) palette.set(color,new T.MeshStandardMaterial({color,roughness:.72}));
  return palette.get(color);
}
function box(parent,x,y,z,w,h,d,color) {
  const mesh = new T.Mesh(cube,material(color));
  mesh.position.set(x,y,z); mesh.scale.set(w,h,d);
  mesh.castShadow = mesh.receiveShadow = true; parent.add(mesh); return mesh;
}
function group(parent=scene) {const g = new T.Group(); parent.add(g); return g;}
function cylinder(parent,x,y,z,rad,height,color,axis='y',segments=12) {
  const m = new T.Mesh(new T.CylinderGeometry(rad,rad,height,segments),material(color));
  if(axis==='x') m.rotation.z=Math.PI/2;
  if(axis==='z') m.rotation.x=Math.PI/2;
  m.position.set(x,y,z); m.castShadow=true; parent.add(m); return m;
}
const floor=group(), racks=group();
const navy=0x20343d, black=0x16262c, silver=0x9caab0, steel=0x52646b, mint=0x37bb9a, yellow=0xf2a525;
box(floor,0,-.55,0,180,.2,180,0xdce7e3);
box(floor,0,-.23,-.1,17.4,.45,10.2,0xa9b8b4);
box(floor,0,-.035,-.1,17.25,.07,10.06,0xe3e9e4);
// Raised floor joints and cutaway wall at the back of the data hall.
for(let x=-8;x<=8;x++) box(floor,x,.005,-.1,.014,.009,10,0xc6d2cc);
for(let z=-5;z<=4;z++) box(floor,0,.005,z,17.25,.009,.014,0xc6d2cc);
box(floor,0,.63,-5.08,17.35,1.26,.15,0xc0ccc9);
for(let x=-8;x<9;x+=4) box(floor,x,1.46,-5,.18,2.92,.2,steel);
for(let y of [2.4,2.66]) cylinder(floor,0,y,-4.95,.072,16.4,0x829e9d,'x');
for(const x of [-7.95,-4,0,4,7.95]) box(floor,x,2.57,-4.95,.09,.46,.24,navy);
for(let i=0;i<5;i++){
  const x=-6.4+i*3.2;
  box(floor,x,1.02,-4.51,2.7,1.94,.7,0xaebfba);
  for(const off of [-.68,.68]){
    cylinder(floor,x+off,1.04,-4.13,.53,.06,steel,'z',16);
    cylinder(floor,x+off,1.04,-4.08,.17,.07,0x879594,'z');
    for(let k=0;k<4;k++){
      const blade=box(floor,x+off,1.04,-4.075,.07,.87,.035,0x829390);
      blade.rotation.z=k*Math.PI/4;
    }
  }
}
function makeServer(parent) {
  const s=group(parent);
  box(s,0,0,0,1.21,.20,.98,0xacb9bc);
  box(s,0,0,.50,1.22,.19,.055,navy);
  for(const x of [-.43,-.14,.15])box(s,x,0,.535,.21,.096,.018,steel);
  box(s,.49,.005,.54,.055,.048,.02,mint);
  return s;
}
const bayData=[{name:'A07',x:0,levels:0},{name:'B12',x:4,levels:0}];
const slotY=i=>.52+i*.34;
function rack(x,active) {
  const z=-2.15;
  box(racks,x,1.53,z-.52,1.46,3.04,.16,black);
  for(const side of [-.72,.72]) {
    box(racks,x+side,1.54,z,.075,3.06,1.22,steel);
    box(racks,x+side,1.54,z+.62,.09,3.02,.08,navy);
  }
  box(racks,x,.15,z,1.55,.28,1.31,navy);
  box(racks,x,3.10,z,1.55,.15,1.31,navy);
  for(let i=0;i<8;i++){
    box(racks,x,slotY(i)-.12,z,1.39,.04,1.13,silver);
    if(!active || i===0 || i>=6) {
      const s=makeServer(racks);s.position.set(x,slotY(i),z+.06);
    }
  }
}
for(const x of [-4,-2,0,2,4,6])rack(x,bayData.some(b=>b.x===x));
// Dispatch bench, incoming chassis and aisle markings.
// The supervisor stands outside the robot lane with a handheld radio.
const human=group(floor);
human.position.set(6.7,0,3.8);
for(const x of [-.12,.12]){
  box(human,x,.37,0,.16,.61,.18,navy);
  box(human,x,.07,.045,.19,.14,.29,black);
}
box(human,0,.87,0,.47,.54,.27,0xd4e141);
box(human,0,.83,0,.48,.067,.28,silver);
box(human,0,1.29,0,.26,.28,.24,0xbf8467);
cylinder(human,0,1.46,0,.197,.095,yellow);
box(human,-.27,.91,.04,.12,.43,.15,navy);
box(human,.24,1.06,.10,.11,.31,.14,navy);
box(human,.24,1.24,.14,.11,.17,.08,black);
box(human,.26,1.36,.14,.024,.10,.024,black);
const depotX=-6.9, dockZ=2.15, liftZ=.63, rackZ=-2.09;
box(floor,depotX,.54,3.95,2.65,.16,1.15,steel);
for(const x of [-.98,.98])for(const z of [-.38,.38])box(floor,depotX+x,.29,3.95+z,.09,.55,.09,navy);
for(let i=0;i<3;i++){const s=makeServer(floor);s.position.set(depotX-.23,.74+i*.22,3.96);}
for(const x of [-8.08,-5.72])box(floor,x,.024,2.72,.055,.025,2.20,yellow);
for(let x=-5.3;x<7.7;x+=.87)box(floor,x,.018,3.22,.47,.018,.052,0xe5b44b);
function wheels(g,w,d,r){
  for(const x of [-w,w]) for(const z of [-d,d]){
    cylinder(g,x,r,z,r,.14,navy,'x');
    cylinder(g,x+Math.sign(x)*.082,r,z,r*.49,.025,0xa2b4b1,'x');
  }
}
const rover=group(), lift=group();
wheels(rover,.75,.41,.235);
box(rover,0,.37,0,1.55,.34,1.28,yellow);
box(rover,0,.57,0,1.48,.10,1.20,navy);
for(const x of [-.57,.57]) box(rover,x,.36,.65,.22,.07,.026,0xf6ffe8);
wheels(lift,.78,.42,.19);
box(lift,0,.27,0,1.62,.25,1.1,0x238f80);
for(const x of [-.72,.72]){
  box(lift,x,1.56,.35,.095,2.72,.14,navy);
  box(lift,x,1.56,.45,.041,2.68,.045,silver);
}
box(lift,0,2.89,.35,1.54,.12,.17,0x238f80);
const carriage=group(lift);
for(const x of [-.47,.47]) box(carriage,x,0,-.26,.11,.08,1.14,steel);
box(carriage,0,0,.30,1.51,.14,.18,0x2d9d89);
// Travelling fork extensions support the chassis throughout the handoff.
const tines=[-.43,.43].map(x=>box(carriage,x,.016,0,.085,.065,1,0x899c9e));
const cargo=makeServer(scene);
const installed=group();
const labelLayer=el('markers');
function marker(text,position,color){
  const node=document.createElement('span');node.className='pin';node.textContent=text;
  if(color) node.style.color=color;labelLayer.append(node);return {node,position};
}
const markers=[...bayData.map(b=>marker(b.name,()=>new T.Vector3(b.x,3.28,-2.16))),
  marker('R1',()=>rover.localToWorld(new T.Vector3(-.72,.93,.58)),'#ffcb71'),
  marker('R2',()=>lift.localToWorld(new T.Vector3(.65,3,.36)),'#75ebc3')];

// Static geometry is instanced by shape and material to limit draw calls.
function batchStatic(root){
  root.updateMatrixWorld(true);
  const batches=new Map();
  root.traverse(o=>{
    if(!o.isMesh)return;
    const key=o.geometry.uuid+o.material.uuid;
    if(!batches.has(key))batches.set(key,[]);
    batches.get(key).push(o);
  });
  for(const meshes of batches.values()){
    const m=new T.InstancedMesh(meshes[0].geometry,meshes[0].material,meshes.length);
    meshes.forEach((o,i)=>m.setMatrixAt(i,o.matrixWorld));
    m.castShadow=true;m.receiveShadow=true;scene.add(m);
  }
  scene.remove(root);
}
batchStatic(floor);batchStatic(racks);

const stages=[
  ['Prise en charge','R1 récupère un serveur au dépôt.',1.8],
  ['Livraison','R1 transporte le serveur. R2 se positionne devant la baie.',5],
  ['Transfert','Le plateau fait passer le serveur de R1 aux fourches de R2.',2.2],
  ['Mise à hauteur','R2 aligne le serveur avec les rails du logement libre.',2.4],
  ['Insertion','R2 avance le serveur sur les rails jusqu’au connecteur de la baie.',2.5],
  ['Serveur installé','Le serveur reste dans la baie. Les robots préparent la livraison suivante.',2.4]
];
const lerp=T.MathUtils.lerp, ease=x=>x*x*(3-2*x);
let phase=0, elapsed=0, total=0, target=0, paused=false, speed=1, queued=false;
let startRover=depotX,startLift=0, slot=1, loadHeight=.73, orbit=0.46, tilt=.64, zoom=1;
function message(s){el('msg').textContent=s;}
function jobReset(){
  if(bayData.every(b=>b.levels>=5)){
    installed.clear();bayData.forEach(b=>b.levels=0);
  }
  target=total%2;
  if(bayData[target].levels>=5)target=1-target;
  slot=5-bayData[target].levels;phase=0;elapsed=0;
  startRover=depotX;startLift=lift.position.x;
  message('Livrer le prochain serveur en '+bayData[target].name+'.');
  if(queued){queued=false;redirect();}
}
function redirect(){
  if(bayData[1-target].levels>=5){message('La baie de repli est pleine. La mission en cours est maintenue.');return;}
  const old=bayData[target].name;
  startRover=rover.position.x;startLift=lift.position.x;
  target=1-target;slot=5-bayData[target].levels;
  if(phase===1)elapsed=0;
  message('« '+old+' indisponible. Utilisez '+bayData[target].name+'. » Trajet modifié.');
}
function deliver(){
  const s=makeServer(installed);
  s.position.set(bayData[target].x,slotY(slot),rackZ);
  bayData[target].levels++;total++;
}
function nextPhase(){
  if(phase===4)deliver();
  if(phase===5){jobReset();return;}
  phase++;elapsed=0;
}
function animateMachines(p){
  const x=bayData[target].x, h=slotY(slot), u=ease(p);
  let rx=x, lx=x, cx=x, cy=loadHeight, cz=dockZ, fork=loadHeight-.16;
  if(phase===0){
    rx=depotX;lx=startLift;cx=depotX;
    cz=lerp(3.92,dockZ,u);cy=lerp(.8,loadHeight,u);
  } else if(phase===1){
    rx=lerp(startRover,x,u);lx=lerp(startLift,x,u);cx=rx;
  } else if(phase===2){
    cz=lerp(dockZ,liftZ-.20,u);
  } else if(phase===3){
    rx=lerp(x,depotX,u);cy=lerp(loadHeight,h,u);cz=liftZ-.20;fork=cy-.16;
  } else if(phase===4){
    rx=depotX;cy=h;cz=lerp(liftZ-.20,rackZ,u);fork=h-.16;
  } else {
    rx=depotX;cy=h;cz=rackZ;fork=lerp(h-.16,loadHeight-.16,u);
  }
  rover.position.set(rx,0,dockZ);lift.position.set(lx,0,liftZ);carriage.position.y=fork;
  let tip=-.70, base=-.15;
  if(phase===2)tip=lerp(dockZ-liftZ+.32,-.70,u);
  if(phase===4)tip=lerp(-.70,rackZ-liftZ-.35,u);
  if(phase===5)tip=lerp(rackZ-liftZ-.35,-.70,Math.min(1,p*2));
  if(phase===5)carriage.position.y=lerp(h-.16,loadHeight-.16,ease(Math.max(0,p*2-1)));
  for(const tine of tines){
    tine.scale.z=Math.max(.15,Math.abs(tip-base));tine.position.z=(tip+base)/2;
  }
  cargo.visible=phase!==5;cargo.position.set(cx,cy,cz);
}
const route=new T.Line(new T.BufferGeometry(),new T.LineDashedMaterial({color:0x159e83,dashSize:.22,gapSize:.14}));
scene.add(route);
let lastRoute='',lastHud='';
function updateHud(){
  const routeKey=phase+'-'+target;
  if(routeKey!==lastRoute){
    lastRoute=routeKey;const x=bayData[target].x;
    route.geometry.dispose();route.geometry=new T.BufferGeometry().setFromPoints([
      new T.Vector3(depotX,.038,dockZ),new T.Vector3(x,.038,dockZ),new T.Vector3(x,.038,-1.45)]);
    route.computeLineDistances();
  }
  const id=phase+'-'+total+'-'+target+'-'+queued;
  if(id!==lastHud){
    lastHud=id;
    el('phase').textContent=stages[phase][0];el('desc').textContent=stages[phase][1];
    el('job').textContent='SRV–'+String(phase===5?total:total+1).padStart(3,'0');
    el('bay').textContent=bayData[target].name;el('count').textContent=String(total);
    el('incident').disabled=queued;
    el('incident').textContent=queued?'Signalement enregistré':phase>1?'Signaler un incident pour le trajet suivant':'Signaler une baie indisponible';
  }
  el('fill').style.width=((phase+elapsed/stages[phase][2])/stages.length*100)+'%';
}
el('incident').onclick=()=>{
  if(phase<2)redirect();
  else{queued=true;message('Signalement reçu pour la prochaine mission.');}
  updateHud();
};
el('play').onclick=()=>{paused=!paused;el('play').textContent=paused?'▶  Reprendre':'Ⅱ  Pause';};
el('speed').onclick=()=>{speed=speed===4?1:speed*2;el('speed').textContent='×'+speed;};
el('restart').onclick=()=>{
  total=0;queued=false;installed.clear();bayData.forEach(b=>b.levels=0);
  lift.position.x=0;rover.position.x=depotX;paused=false;el('play').textContent='Ⅱ  Pause';jobReset();animateMachines(0);updateHud();
};
function setCamera(){
  const w=view.clientWidth,h=view.clientHeight,aspect=w/h;
  const half=Math.max(5.65,10.55/aspect)/zoom;
  camera.left=-half*aspect;camera.right=half*aspect;camera.top=half;camera.bottom=-half;
  camera.position.set(24*Math.sin(orbit)*Math.cos(tilt),.6+24*Math.sin(tilt),24*Math.cos(orbit)*Math.cos(tilt));
  camera.lookAt(0,.60,0);camera.updateProjectionMatrix();camera.updateMatrixWorld();
}
const surface=renderer.domElement;
let pointer=null;
surface.onpointerdown=e=>{surface.setPointerCapture(e.pointerId);pointer={id:e.pointerId,x:e.clientX,y:e.clientY};};
surface.onpointermove=e=>{if(pointer?.id!==e.pointerId)return;orbit-=(e.clientX-pointer.x)*.007;tilt=T.MathUtils.clamp(tilt+(e.clientY-pointer.y)*.006,.25,1.20);pointer.x=e.clientX;pointer.y=e.clientY;setCamera();};
surface.onpointerup=surface.onpointercancel=()=>{pointer=null;};
surface.addEventListener('wheel',e=>{e.preventDefault();zoom=T.MathUtils.clamp(zoom*Math.exp(-e.deltaY*.0012),.68,1.95);setCamera();},{passive:false});
el('resetView').onclick=()=>{orbit=.46;tilt=.64;zoom=1;setCamera();};
new ResizeObserver(()=>{renderer.setSize(view.clientWidth,view.clientHeight,false);setCamera();}).observe(view);
rover.position.x=depotX;jobReset();let last=performance.now();
function frame(now){
  const dt=Math.min(.12,(now-last)/1000);last=now;
  if(!paused){elapsed+=dt*speed;if(elapsed>=stages[phase][2])nextPhase();}
  animateMachines(elapsed/stages[phase][2]);updateHud();
  renderer.render(scene,camera);
  for(const m of markers){
    const v=m.position().project(camera);
    m.node.style.left=(v.x+1)*50+'%';m.node.style.top=(1-v.y)*50+'%';
  }
  requestAnimationFrame(frame);
}
setCamera();requestAnimationFrame(frame);
