"use strict";

// The layout and the endpoints come from Grid2Op. The equipment is a scale model of that schematic.
window.Case14Scene = (() => {
  const HOME = {yaw: .19, pitch: .63};
  const COLORS = {normal: 0x9caeab, requested: 0x55d1ff, safe: 0xa2e1c0,
    danger: 0xff663e, caution: 0xffc15c, observed: 0xaddaca, disconnected: 0x74828a};

  function create(container, topology, {onUnavailable, frame} = {}) {
    const T = window.THREE;
    let renderer;
    try {
      if (!T || !topology?.substations?.length) throw new Error("Missing scene data");
      renderer = new T.WebGLRenderer({antialias: true, powerPreference: "low-power"});
    } catch {
      onUnavailable?.();
      return null;
    }
    const canvas = renderer.domElement;
    canvas.style.cssText = "position:absolute;inset:0;width:100%;height:100%;display:block;touch-action:none;cursor:grab";
    canvas.setAttribute("aria-hidden", "true");
    const labels = document.createElement("div");
    labels.className = "grid3d-labels";
    labels.style.cssText = "position:absolute;inset:0;pointer-events:none;overflow:hidden";
    labels.setAttribute("aria-hidden", "true");
    container.append(canvas, labels);

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setClearColor(0x3a4e53);
    renderer.toneMapping = T.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.12;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = T.PCFSoftShadowMap;
    renderer.shadowMap.autoUpdate = false;
    renderer.shadowMap.needsUpdate = true;

    const scene = new T.Scene();
    scene.fog = new T.FogExp2(0x3a4e53, 0.006);
    const camera = new T.OrthographicCamera(-12, 12, 8, -8, .1, 160);
    scene.add(new T.HemisphereLight(0xeafffa, 0x629194, 1.7));
    const key = new T.DirectionalLight(0xffedcd, 2.4);
    key.position.set(-12, 20, 6);
    key.castShadow = true;
    Object.assign(key.shadow.camera, {left: -18, right: 18, top: 16, bottom: -16, near: .5, far: 55});
    key.shadow.camera.updateProjectionMatrix();
    key.shadow.mapSize.set(1024, 1024);
    key.shadow.normalBias = .018;
    key.shadow.bias = -.00035;
    scene.add(key);
    const rim = new T.DirectionalLight(0x9adbea, 1.0);
    rim.position.set(6, 9, -9);
    scene.add(rim);

    const V = (x, y, z) => new T.Vector3(x, y, z);
    const cube = new T.BoxGeometry(1, 1, 1);
    const cylinder = new T.CylinderGeometry(.5, .5, 1, 8);
    const up = V(0, 1, 0);
    const neutralRotation = new T.Quaternion();
    const batches = new Map();
    function part(geometry, color, position, size, rotation = neutralRotation) {
      const key = geometry.uuid + color;
      if (!batches.has(key)) batches.set(key, {geometry, color, transforms: []});
      batches.get(key).transforms.push(new T.Matrix4().compose(position, rotation, size));
    }
    function box(color, x, y, z, w, h, d) {
      part(cube, color, V(x, y, z), V(w, h, d));
    }
    function rod(color, a, b, diameter) {
      const direction = b.clone().sub(a);
      const length = direction.length();
      const rotation = new T.Quaternion().setFromUnitVectors(up, direction.normalize());
      part(cylinder, color, a.clone().lerp(b, .5), V(diameter, length, diameter), rotation);
    }
    const stations = new Map();
    const xs = topology.substations.map(s => s.x), ys = topology.substations.map(s => s.y);
    const xmin = Math.min(...xs), xmax = Math.max(...xs), ymin = Math.min(...ys), ymax = Math.max(...ys);
    const scale = 21 / Math.max(xmax - xmin, ymax - ymin, 1);
    const boardWidth = (xmax - xmin) * scale + 2.45;
    const boardDepth = (ymax - ymin) * scale + 2.1;
    const stationPins = [];
    function pin(text, className) {
      const elem = document.createElement("span");
      elem.textContent = text;
      elem.className = className;
      labels.append(elem);
      return elem;
    }

    // A cut-edge instrument base and fine construction grid keep the schematic readable while orbiting.
    function slab(width, depth, y, height, color) {
      const a = width / 2, b = depth / 2, cut = .46;
      const shape = new T.Shape();
      const contour = [[-a+cut,-b],[a-cut,-b],[a,-b+cut],[a,b-cut],[a-cut,b],[-a+cut,b],[-a,b-cut],[-a,-b+cut]];
      contour.forEach(([x, z], i) => i ? shape.lineTo(x, z) : shape.moveTo(x, z));
      shape.closePath();
      const geometry = new T.ExtrudeGeometry(shape, {depth:height, bevelEnabled:false});
      geometry.rotateX(-Math.PI / 2);
      const mesh = new T.Mesh(geometry, new T.MeshStandardMaterial({color, roughness:.88}));
      mesh.position.y = y;
      mesh.receiveShadow = true;
      scene.add(mesh);
    }
    slab(boardWidth, boardDepth, -.46, .29, 0x283b40);
    slab(boardWidth-.05, boardDepth-.05, -.17, .055, 0x497075);
    slab(boardWidth-.08, boardDepth-.08, -.115, .115, 0x304647);
    const lattice = [];
    const halfW = boardWidth/2-.4, halfD = boardDepth/2-.4;
    for (let x = -Math.floor(halfW); x <= halfW; x++) lattice.push(x,.009,-halfD,x,.009,halfD);
    for (let z = -Math.floor(halfD); z <= halfD; z++) lattice.push(-halfW,.009,z,halfW,.009,z);
    const gridGeo = new T.BufferGeometry();
    gridGeo.setAttribute("position", new T.Float32BufferAttribute(lattice, 3));
    scene.add(new T.LineSegments(gridGeo, new T.LineBasicMaterial({color:0x6b8983,transparent:true,opacity:.22})));

    // Four tapered legs, cross braces and a transverse insulator arm on each lattice tower.
    function tower(x, z, yaw, height) {
      const c = Math.cos(yaw), s = Math.sin(yaw);
      const p = (dx, y, dz) => V(x+dx*c-dz*s, y, z+dx*s+dz*c);
      const foot = .235, waist = .085, head = height-.18;
      for (const [dx,dz] of [[-1,-1],[-1,1],[1,-1],[1,1]]) {
        rod(0xb5c6c1,p(dx*foot,.1,dz*foot),p(dx*waist,head,dz*waist),.068);
      }
      for (const side of [-1,1]) {
        rod(0x96afa9,p(-foot,.2,side*foot),p(.135,height*.65,side*.135),.038);
        rod(0x96afa9,p(foot,.2,side*foot),p(-.135,height*.65,side*.135),.038);
        rod(0x90a7a1,p(side*foot,.2,-foot),p(side*.135,height*.65,.135),.038);
        rod(0x90a7a1,p(side*foot,.2,foot),p(side*.135,height*.65,-.135),.038);
      }
      rod(0xa6b8ae,p(-.49,head,0),p(.49,head,0),.073);
      for (const side of [-1,1]) rod(0x839d98,p(0,head-.22,0),p(side*.46,head,0),.033);
      for (const dx of [-.39,0,.39]) rod(0xbdd8c9,p(dx,head,0),p(dx,height,0),.065);
    }
    function station(s) {
      const x = (s.x-(xmin+xmax)/2)*scale, z = ((ymin+ymax)/2-s.y)*scale;
      const position = V(x,0,z);
      stations.set(s.id,position);
      const group = new T.Group();
      group.name = "station-"+s.id;
      group.userData.stationId = s.id;
      group.position.copy(position);
      scene.add(group);
      box(0x76877c,x,.055,z,1.38,.11,1.08);
      box(0x495954,x,.127,z,1.25,.04,.96);
      // Transformer tank, cooling fins and porcelain bushings, next to the aerial connection.
      box(0x9ba9a1,x-.31,.31,z+.19,.49,.34,.53);
      box(0xb9c4b7,x-.31,.49,z+.19,.54,.055,.59);
      for (let i=0;i<5;i++) box(0x677e78,x-.52+i*.102,.295,z+.47,.042,.27,.12);
      for (const dx of [-.47,-.30,-.13]) {
        rod(0xab9480,V(x+dx,.51,z+.2),V(x+dx,.71,z+.2),.052);
        part(cylinder,0x676f61,V(x+dx,.625,z+.2),V(.106,.06,.106));
      }
      box(0xc0ad81,x+.38,.25,z+.22,.28,.21,.33);
      tower(x,z,0,1.38);
      const elem = pin(String(s.id),"grid3d-station-id");
      elem.style.cssText = "position:absolute;color:#cee4d9;font:600 10px/1 ui-monospace,monospace;text-shadow:0 1px 3px #071819,0 0 3px #071819;transform:translate(-50%,0)";
      stationPins.push({elem,point:V(x,.13,z+.58)});
    }
    topology.substations.forEach(station);

    const circuits = new Map(), parallel = new Map();
    for (const edge of topology.lines) {
      const pair = [edge.from_substation,edge.to_substation].sort((a,b)=>a-b).join(":");
      if (!parallel.has(pair)) parallel.set(pair,[]);
      parallel.get(pair).push(edge);
    }
    for (const edges of parallel.values()) {
      edges.forEach((edge, index) => {
        const a = stations.get(Math.min(edge.from_substation,edge.to_substation));
        const b = stations.get(Math.max(edge.from_substation,edge.to_substation));
        const length = a.distanceTo(b);
        const normal = V(-(b.z-a.z)/length,0,(b.x-a.x)/length);
        const lane = (index-(edges.length-1)/2)*1.25;
        const spans = Math.max(edges.length>1 ? 2 : 1,Math.ceil(length/5.1));
        const sites = [];
        for (let n=0;n<=spans;n++) {
          const t=n/spans;
          const site=a.clone().lerp(b,t).addScaledVector(normal,lane*Math.sin(Math.PI*t));
          const end = n===0 || n===spans;
          site.y = end ? 1.38 : 1.64;
          sites.push(site);
          if (!end) tower(site.x,site.z,Math.atan2(normal.z,normal.x),site.y);
        }
        const group=new T.Group();
        group.name="line-"+edge.id;
        Object.assign(group.userData,{lineId:edge.id,from:edge.from_substation,to:edge.to_substation});
        const material=new T.MeshBasicMaterial({color:COLORS.normal});
        const glowMaterial=new T.MeshBasicMaterial({color:COLORS.danger,transparent:true,opacity:.2,
          depthWrite:false,blending:T.AdditiveBlending});
        // End conductors attach to the station crossarm. Interior conductors follow each circuit's own towers.
        const curves = [];
        for (const strand of [-1,0,1]) {
          const path = new T.CurvePath();
          for (let n=0;n<spans;n++) {
            const start=sites[n].clone(), end=sites[n+1].clone();
            start.addScaledVector(n===0 ? V(1,0,0) : normal,strand*.39);
            end.addScaledVector(n+1===spans ? V(1,0,0) : normal,strand*.39);
            const middle=start.clone().lerp(end,.5);
            middle.y-=Math.min(.86,start.distanceTo(end)*.13);
            path.add(new T.QuadraticBezierCurve3(start,middle,end));
          }
          curves.push(path);
          const wire=new T.Mesh(new T.TubeGeometry(path,spans*12,.029,5,false),material);
          group.add(wire);
        }
        const corona = new T.Mesh(new T.TubeGeometry(curves[1],spans*12,.136,7,false),glowMaterial);
        corona.visible=false;
        group.add(corona);
        // Project a translucent warning corridor onto the schematic beneath this circuit.
        const bandVertices=[], bandIndices=[];
        const groundNormal=normal.clone().multiplyScalar(.29);
        for (let n=0;n<=spans*8;n++) {
          const point=curves[1].getPointAt(n/(spans*8));
          bandVertices.push(point.x-groundNormal.x,.023,point.z-groundNormal.z,
            point.x+groundNormal.x,.023,point.z+groundNormal.z);
          if(n) {const i=n*2;bandIndices.push(i-2,i-1,i,i,i-1,i+1);}
        }
        const bandGeometry=new T.BufferGeometry();
        bandGeometry.setAttribute("position",new T.Float32BufferAttribute(bandVertices,3));
        bandGeometry.setIndex(bandIndices);
        const band=new T.Mesh(bandGeometry,new T.MeshBasicMaterial({color:COLORS.danger,
          transparent:true,opacity:.27,depthWrite:false,side:T.DoubleSide}));
        band.visible=false;
        group.add(band);
        scene.add(group);
        const anchor=curves[1].getPointAt(.52);
        anchor.y+=.14;
        circuits.set(edge.id,{group,material,glowMaterial,corona,band,anchor});
      });
    }
    for (const {geometry,color,transforms} of batches.values()) {
      const material=new T.MeshStandardMaterial({color,roughness:.72,metalness:.15});
      const mesh=new T.InstancedMesh(geometry,material,transforms.length);
      transforms.forEach((matrix,index)=>mesh.setMatrixAt(index,matrix));
      mesh.castShadow=true;
      mesh.receiveShadow=true;
      scene.add(mesh);
    }

    const activePins = [pin("","grid3d-tag"),pin("","grid3d-tag")];
    const pinStyle = "position:absolute;transform:translate(-50%,-100%);white-space:nowrap;letter-spacing:.025em;font:700 11px/1.2 ui-monospace,monospace;padding:3px 6px;border-radius:4px;color:#0c2022;box-shadow:0 2px 6px #001312a0";
    activePins.forEach(elem=>{ elem.style.cssText=pinStyle;elem.hidden=true; });
    const pinAnchors = new Map();
    const corners = [];
    for (const x of [-boardWidth/2,boardWidth/2]) for (const z of [-boardDepth/2,boardDepth/2]) {
      corners.push(V(x,-.46,z),V(x,1.72,z));
    }
    const target=V(0,.35,0), projected=V(0,0,0);
    let yaw=HOME.yaw, pitch=HOME.pitch, zoomLevel=1, width=0, height=0;
    let active=true, disposed=false, frameId=0, pulseUntil=0, pulseLine=null, lastPulseKey="";
    const reduced=window.matchMedia("(prefers-reduced-motion: reduce)");
    const baseColor=new T.Color(), flare=new T.Color(0xffa34f);
    function sizeCamera() {
      width=container.clientWidth;
      height=container.clientHeight;
      if (!width || !height) return;
      renderer.setSize(width,height,false);
      const compact=T.MathUtils.clamp((1.7-width/height)/.65,0,1);
      const elevation=T.MathUtils.clamp(pitch+.22*compact,.30,1.42);
      const azimuth=yaw+.49*compact;
      const cp=Math.cos(elevation);
      camera.position.set(42*cp*Math.sin(azimuth),42*Math.sin(elevation),42*cp*Math.cos(azimuth)).add(target);
      camera.up.set(0,1,0);
      camera.lookAt(target);
      camera.updateMatrixWorld();
      let halfX=0,halfY=0;
      for (const corner of corners) {
        projected.copy(corner).applyMatrix4(camera.matrixWorldInverse);
        halfX=Math.max(halfX,Math.abs(projected.x));
        halfY=Math.max(halfY,Math.abs(projected.y));
      }
      const aspect=width/height;
      const bounds=frame?.() ?? {left:0,top:0,right:width,bottom:height};
      const frameWidth=Math.max(120,bounds.right-bounds.left);
      const frameHeight=Math.max(120,bounds.bottom-bounds.top);
      const scale=1.12*Math.max(2*halfX/frameWidth,2*halfY/frameHeight)/zoomLevel;
      const extent=height*scale/2;
      const offsetX=scale*(width-bounds.left-bounds.right)/2;
      const offsetY=scale*(bounds.top+bounds.bottom-height)/2;
      Object.assign(camera,{left:offsetX-extent*aspect,right:offsetX+extent*aspect,
        top:offsetY+extent,bottom:offsetY-extent});
      camera.updateProjectionMatrix();
    }
    function screen(point) {
      projected.copy(point).project(camera);
      return {x:(projected.x+1)*width/2,y:(1-projected.y)*height/2};
    }
    function placeLabels() {
      const occupied=[];
      for (const [elem, anchor] of pinAnchors) {
        const {x,y}=screen(anchor);
        const w=elem.offsetWidth/2, h=elem.offsetHeight;
        const px=Math.min(width-w-4,Math.max(w+4,x));
        let py=y-4;
        if (occupied.some(r => Math.abs(r.x-px)<r.w+w+3 && Math.abs(r.y-py)<h+4)) py+=h+10;
        py=Math.min(height-3,Math.max(h+3,py));
        elem.style.left=px+"px";elem.style.top=py+"px";
        occupied.push({x:px,y:py-h/2,w,h:h/2});
      }
      for (const {elem,point} of stationPins) {
        const {x,y}=screen(point);
        const blocked=occupied.some(r=>Math.abs(r.x-x)<r.w+7 && Math.abs(r.y-(y+5))<r.h+6);
        elem.hidden=blocked || x<5 || x>width-5 || y<0 || y>height-12;
        if (!elem.hidden) {
          elem.style.left=x+"px";elem.style.top=y+"px";
          occupied.push({x,y:y+5,w:6,h:5});
        }
      }
    }
    function render(now) {
      frameId=0;
      if (!active || disposed || !width || !height) return;
      const circuit=circuits.get(pulseLine);
      if (circuit) {
        const remaining=Math.max(0,pulseUntil-now);
        const wave=remaining && !reduced.matches ? Math.pow(Math.sin(Math.PI*remaining/1100),2) : 0;
        circuit.material.color.copy(baseColor).lerp(flare,wave*.8);
        circuit.glowMaterial.opacity=.40+wave*.46;
        circuit.band.material.opacity=.27+wave*.22;
        circuit.group.userData.pulsing=Boolean(remaining && !reduced.matches);
        if (!circuit.group.userData.pulsing) pulseLine=null;
      }
      renderer.render(scene,camera);
      if (pulseLine!==null) schedule();
    }
    function schedule() {
      if (active && !disposed && !frameId) frameId=requestAnimationFrame(render);
    }
    function refresh() { sizeCamera();placeLabels();schedule(); }
    function update(view) {
      if (disposed || !view) return;
      pinAnchors.clear();
      activePins.forEach(elem=>{elem.hidden=true;});
      const completed=view.stage==="completed";
      const risk=completed ? null : view.risk;
      const riskKey=risk && Number.isInteger(view.highlightLine) ? [view.runId,view.highlightLine,risk].join(":") : "";
      const freshRisk=riskKey && riskKey!==lastPulseKey;
      lastPulseKey=riskKey;
      let nextPin=0;
      for (const [id,circuit] of circuits) {
        const isRequest=id===view.requestLine;
        const isPeak=id===view.highlightLine;
        let role="normal";
        if (isRequest) role=completed && view.choice==="proceed" ? "disconnected" : "requested";
        if (isPeak) role=risk || (completed ? "observed" : "peak");
        const observedHot=role==="observed" && Number.isFinite(view.peakPct) && view.peakPct>100;
        const color=COLORS[observedHot ? "danger" : role==="peak" ? "safe" : role];
        circuit.group.userData.role=role;
        circuit.group.userData.pulsing=false;
        circuit.material.color.setHex(color);
        circuit.glowMaterial.color.setHex(color);
        circuit.glowMaterial.opacity=(risk && isPeak) ? .40 : .095;
        circuit.band.visible=Boolean(risk && isPeak);
        circuit.band.material.color.setHex(color);
        circuit.band.material.opacity=.27;
        circuit.corona.visible=role!=="normal" && role!=="disconnected";
        if (role==="normal") continue;
        const elem=activePins[nextPin++];
        elem.hidden=false;
        elem.dataset.lineId=String(id);
        elem.dataset.role=role;
        elem.style.backgroundColor=circuit.material.color.getStyle();
        const value=isPeak && Number.isFinite(view.peakPct) ? " · "+view.peakPct.toLocaleString("en-US",{maximumFractionDigits:1})+"%" : "";
        elem.textContent="L"+id+(role==="disconnected" ? " · open" : value);
        pinAnchors.set(elem,circuit.anchor);
      }
      if (!riskKey || reduced.matches) {
        pulseLine=null;
      } else if (freshRisk) {
        pulseLine=view.highlightLine;
        pulseUntil=performance.now()+3300;
        baseColor.setHex(COLORS[risk]);
      }
      placeLabels();schedule();
    }
    function reset() {yaw=HOME.yaw;pitch=HOME.pitch;zoomLevel=1;refresh();}
    function zoom(factor) {
      if (!Number.isFinite(factor) || factor<=0) return;
      zoomLevel=T.MathUtils.clamp(zoomLevel*factor,.75,2.4);refresh();
    }
    function setActive(value) {
      active=Boolean(value);
      if(active) refresh();
      else if(frameId) {cancelAnimationFrame(frameId);frameId=0;}
    }
    let drag;
    function press(event) {
      if(event.button!==0 || !event.isPrimary) return;
      drag={x:event.clientX,y:event.clientY,yaw,pitch};
      canvas.setPointerCapture(event.pointerId);
      canvas.style.cursor="grabbing";
    }
    function move(event) {
      if(!drag || !event.isPrimary) return;
      yaw=drag.yaw-(event.clientX-drag.x)*.008;
      pitch=T.MathUtils.clamp(drag.pitch+(event.clientY-drag.y)*.006,.30,1.34);
      refresh();
    }
    function release() {drag=null;canvas.style.cursor="grab";}
    function keyboard(event) {
      if (event.target!==container) return;
      switch(event.key) {
        case "ArrowLeft": yaw-=.13;break;
        case "ArrowRight": yaw+=.13;break;
        case "ArrowUp": pitch=Math.min(1.34,pitch+.10);break;
        case "ArrowDown": pitch=Math.max(.30,pitch-.10);break;
        default: return;
      }
      event.preventDefault();refresh();
    }
    const resize=new ResizeObserver(refresh);
    resize.observe(container);
    function handleReduced() {
      if(reduced.matches && pulseLine!==null) pulseUntil=0;
      schedule();
    }
    function lost(event) {
      event.preventDefault();
      dispose();
      onUnavailable?.();
    }
    function dispose() {
      if(disposed) return;
      disposed=true;
      cancelAnimationFrame(frameId);
      resize.disconnect();reduced.removeEventListener("change",handleReduced);
      container.removeEventListener("keydown",keyboard);
      canvas.removeEventListener("webglcontextlost",lost);
      canvas.removeEventListener("pointerdown",press);
      canvas.removeEventListener("pointermove",move);
      canvas.removeEventListener("pointerup",release);
      canvas.removeEventListener("pointercancel",release);
      canvas.removeEventListener("lostpointercapture",release);
      canvas.removeEventListener("wheel",wheel);
      const resources=new Set();
      scene.traverse(object=>{
        if(object.geometry) resources.add(object.geometry);
        if(object.material) resources.add(object.material);
        if(object.isInstancedMesh) object.dispose();
      });
      resources.forEach(resource=>resource.dispose());
      key.shadow.dispose();
      renderer.dispose();
      canvas.remove();labels.remove();
    }
    function wheel(event) {
      event.preventDefault();
      zoom(Math.exp(-event.deltaY * 0.001));
    }
    canvas.addEventListener("webglcontextlost",lost);
    canvas.addEventListener("pointerdown",press);
    canvas.addEventListener("pointermove",move);
    canvas.addEventListener("pointerup",release);
    canvas.addEventListener("pointercancel",release);
    canvas.addEventListener("lostpointercapture",release);
    canvas.addEventListener("wheel",wheel,{passive:false});
    container.addEventListener("keydown",keyboard);
    reduced.addEventListener("change",handleReduced);
    refresh();
    return {update,reset,zoom,refresh,setActive,dispose};
  }
  return {create};
})();
