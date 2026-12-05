"use strict";

// The layout and the endpoints come from Grid2Op. The equipment is a scale model of that schematic.
window.Case14Scene = (() => {
  const HOME = {yaw: .23, pitch: .45};
  const MIN_PITCH = .23;
  const MAX_PITCH = 1.26;
  const HORIZON = 0x34494e;
  const LIGHT = [
    [0, 0x111d34, 0x91abed, .08, .68],
    [5, 0x222942, 0xb7bcec, .28, .85],
    [7, 0xb47c64, 0xffc190, 1.65, 1.45],
    [12, 0x577987, 0xfff3dd, 2.8, 1.72],
    [17, 0x696b6b, 0xffd6a5, 2.0, 1.45],
    [19, 0xa26252, 0xffa36e, .82, 1.12],
    [21, 0x18263f, 0x91abed, .14, .72],
    [24, 0x111d34, 0x91abed, .08, .68],
  ];
  // Illustrative demand profile for the animation. Grid2Op determines which circuits are energized.
  const DAILY_LOAD = [
    [0, .20], [4, .12], [7, .55], [9, .88], [12, .68],
    [15, .77], [18, 1], [20, .87], [23, .28], [24, .20],
  ];
  const MIN_PULSES = 2;
  const MAX_PULSES = 12;
  const COLORS = {normal: 0x9caeab, requested: 0x55d1ff, safe: 0xa2e1c0,
    danger: 0xff663e, caution: 0xffc15c, observed: 0xaddaca, disconnected: 0x74828a};
  const PREVIEW_GREEN = 0x64f59d;

  function lineFlow(hour, lineId, risk) {
    const next = DAILY_LOAD.findIndex(([time]) => time > hour);
    const [fromHour, fromLoad] = DAILY_LOAD[next - 1];
    const [toHour, toLoad] = DAILY_LOAD[next];
    const demand = fromLoad + (toLoad - fromLoad) * (hour - fromHour) / (toHour - fromHour);
    const lineFactor = .38 + ((lineId * 7 + 3) % 13) / 12 * .62;
    const load = Math.max(demand * lineFactor, risk ? .80 + .16 * lineFactor : 0);
    return {
      load,
      count: Math.round(MIN_PULSES + (MAX_PULSES - MIN_PULSES) * load),
      speed: .85 + (7.4 - .85) * load,
      strength: .53 + (.98 - .53) * load,
    };
  }

  function create(container, topology, {onUnavailable, onCrew} = {}) {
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
    renderer.setClearColor(HORIZON);
    renderer.toneMapping = T.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.12;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = T.PCFSoftShadowMap;
    renderer.shadowMap.autoUpdate = false;
    renderer.shadowMap.needsUpdate = true;

    const scene = new T.Scene();
    scene.fog = new T.Fog(HORIZON, 32, 180);
    const camera = new T.PerspectiveCamera(49, 1, .1, 600);
    const fill = new T.HemisphereLight(0xeafffa, 0x629194, 1.7);
    scene.add(fill);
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
    const siteWidth = (xmax - xmin) * scale + 2.45;
    const siteDepth = (ymax - ymin) * scale + 2.1;
    const stationPins = [];
    function pin(text, className) {
      const elem = document.createElement("span");
      elem.textContent = text;
      elem.className = className;
      labels.append(elem);
      return elem;
    }

    // The ground extends past the camera's fog and clipping distances in every direction.
    const groundGeometry = new T.PlaneGeometry(1600, 1600).rotateX(-Math.PI / 2);
    const groundMaterial = new T.MeshStandardMaterial({color: 0x263936, roughness: 1});
    groundMaterial.onBeforeCompile = (shader) => {
      shader.vertexShader = shader.vertexShader
        .replace("#include <common>", "#include <common>\nvarying vec2 groundXZ;")
        .replace("#include <begin_vertex>", "#include <begin_vertex>\ngroundXZ = position.xz;");
      shader.fragmentShader = shader.fragmentShader
        .replace("#include <common>", `#include <common>
          varying vec2 groundXZ;
          float gridStroke(float spacing) {
            vec2 cells = groundXZ / spacing;
            vec2 pixel = max(fwidth(cells), vec2(0.0001));
            vec2 edge = abs(fract(cells + 0.5) - 0.5);
            vec2 line = 1.0 - smoothstep(pixel * 0.12, pixel * 1.05, edge);
            line *= 1.0 - smoothstep(vec2(0.16), vec2(0.52), pixel);
            return max(line.x, line.y);
          }`)
        .replace("#include <color_fragment>", `#include <color_fragment>
          float grid = max(gridStroke(1.0) * 0.35, gridStroke(5.0) * 0.62);
          diffuseColor.rgb *= 1.0 + grid;
        `);
    };
    const ground = new T.Mesh(groundGeometry, groundMaterial);
    ground.receiveShadow = true;
    scene.add(ground);

    // Four tapered legs, cross braces and a transverse insulator arm on each lattice tower.
    function tower(x, z, yaw, height) {
      const c = Math.cos(yaw), s = Math.sin(yaw);
      const p = (dx, y, dz) => V(x+dx*c-dz*s, y, z+dx*s+dz*c);
      const foot = .235, waist = .085, head = height-.18;
      box(0x526862, x, .026, z, .72, .052, .72);
      for (const [dx,dz] of [[-1,-1],[-1,1],[1,-1],[1,1]]) {
        rod(0xb5c6c1,p(dx*foot,.055,dz*foot),p(dx*waist,head,dz*waist),.068);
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
        const stop = anchor.clone().addScaledVector(normal, .86).setY(0);
        circuits.set(edge.id,{group,material,glowMaterial,corona,band,anchor,stop,
          samples: curves[1].getSpacedPoints(48), length: curves[1].getLength(), energized: true, risk: null,
          phase: 0});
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

    const truck = new T.Group();
    truck.name = "maintenance-truck";
    const depot = V(siteWidth / 2 - 1.5, 0, siteDepth / 2 - .3);
    truck.position.copy(depot);
    scene.add(truck);
    const truckMaterials = new Map();
    function truckPart(geometry, color, x, y, z, w, h, d) {
      if (!truckMaterials.has(color)) truckMaterials.set(color, new T.MeshStandardMaterial({color, roughness: .62}));
      const mesh = new T.Mesh(geometry, truckMaterials.get(color));
      mesh.position.set(x, y, z);
      mesh.scale.set(w, h, d);
      mesh.castShadow = true;
      truck.add(mesh);
      return mesh;
    }
    truckPart(cube, 0x282e36, 0, .22, 0, .7, .19, 1.48);
    truckPart(cube, 0xffb33e, 0, .42, -.24, .69, .37, .82);
    truckPart(cube, 0xffe6a8, 0, .43, .43, .67, .42, .55);
    truckPart(cube, 0x2d5663, 0, .52, .715, .52, .16, .025);
    truckPart(cube, 0x26373e, 0, .24, .727, .68, .09, .11);
    for (const x of [-.36, .36]) for (const z of [-.48, .47]) {
      truckPart(cylinder, 0x181e24, x, .14, z, .29, .145, .29).rotation.z = Math.PI / 2;
      truckPart(cylinder, 0xa9b8bd, x * 1.22, .14, z, .12, .025, .12).rotation.z = Math.PI / 2;
    }
    const beacon = truckPart(cube, 0xff9a29, 0, .67, .42, .28, .075, .14);
    beacon.material.emissive.setHex(0xf77916);
    const route = new T.Line(new T.BufferGeometry(), new T.LineDashedMaterial({
      color: 0xf3cb7e, transparent: true, opacity: .7, dashSize: .22, gapSize: .13,
    }));
    route.visible = false;
    scene.add(route);
    const truckPin = pin("", "grid3d-truck-tag");
    truckPin.hidden = true;
    const truckPinPoint = V(0, 0, 0);
    const travelDirection = V(0, 0, 0);
    const travelPoint = V(0, 0, 0);
    let delivery = null, crewTarget = null, lightingHour = null;

    const flowGeometry = new T.BufferGeometry();
    const capacity = circuits.size * MAX_PULSES;
    const flowPositions = new T.BufferAttribute(new Float32Array(capacity * 3), 3).setUsage(T.DynamicDrawUsage);
    const flowColors = new T.BufferAttribute(new Float32Array(capacity * 3), 3).setUsage(T.DynamicDrawUsage);
    const flowStyles = new T.BufferAttribute(new Float32Array(capacity * 2), 2).setUsage(T.DynamicDrawUsage);
    flowGeometry.setAttribute("position", flowPositions);
    flowGeometry.setAttribute("tint", flowColors);
    flowGeometry.setAttribute("style", flowStyles);
    const flow = new T.Points(flowGeometry, new T.ShaderMaterial({
      uniforms: {pixels: {value: renderer.getPixelRatio()}},
      vertexShader: `attribute vec3 tint; attribute vec2 style; uniform float pixels;
        varying vec3 beam; varying float strength;
        void main() { beam = tint; strength = style.y; gl_PointSize = style.x * pixels;
          gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }`,
      fragmentShader: `varying vec3 beam; varying float strength;
        void main() { float radius = length(gl_PointCoord - 0.5) * 2.0;
          float core = 1.0 - smoothstep(0.06, 0.42, radius);
          float halo = pow(max(1.0 - radius, 0.0), 1.7);
          gl_FragColor = vec4(mix(beam, vec3(1.0), 0.38 * core), max(core, 0.8 * halo) * strength); }`,
      transparent: true, depthWrite: false, blending: T.AdditiveBlending,
    }));
    flow.frustumCulled = false;
    scene.add(flow);
    const flowPoint = V(0, 0, 0);
    const flowColorsByRisk = {
      normal: new T.Color(0x65f4d2), danger: new T.Color(0xff5634), caution: new T.Color(0xffc35d),
    };
    const quietWire = new T.Color(0x627b85);
    const busyWire = new T.Color(0xb9ded0);
    let activeFlows = 0;

    function renderFlow(elapsed) {
      flow.visible = !reduced.matches && activeFlows > 0;
      if (!flow.visible) return;
      let particle = 0;
      for (const [id, circuit] of circuits) {
        if (!circuit.energized) continue;
        const color = flowColorsByRisk[circuit.risk ?? "normal"];
        const {load, count, speed, strength} = circuit.flow;
        circuit.phase = (circuit.phase + elapsed * speed / Math.max(circuit.length, 2)) % 1;
        const size = T.MathUtils.lerp(11, 19, load) + (circuit.risk ? 4 : 0);
        for (let i = 0; i < count; i++) {
          const progress = (circuit.phase + id * .13 + i / count) % 1;
          const span = (i % 2 ? 1 - progress : progress) * (circuit.samples.length - 1);
          const index = Math.min(Math.floor(span), circuit.samples.length - 2);
          flowPoint.lerpVectors(circuit.samples[index], circuit.samples[index + 1], span - index);
          flowPositions.setXYZ(particle, flowPoint.x, flowPoint.y + .055, flowPoint.z);
          flowColors.setXYZ(particle, color.r, color.g, color.b);
          flowStyles.setXY(particle, size, strength);
          particle++;
        }
      }
      flowGeometry.setDrawRange(0, particle);
      flowPositions.needsUpdate = flowColors.needsUpdate = flowStyles.needsUpdate = true;
    }

    function moveCrew(lineId, returning) {
      const stop = circuits.get(lineId)?.stop;
      if (!stop) return;
      const targetKey = returning ? "depot" : lineId;
      if (targetKey === crewTarget) return;
      crewTarget = targetKey;
      const start = truck.position.clone();
      const end = returning ? depot : stop;
      const distance = start.distanceTo(end);
      const mid = start.clone().lerp(end, .5);
      mid.z += Math.min(1.7, distance * .22);
      const path = new T.CatmullRomCurve3([start, mid, end.clone()]);
      delivery = {path, started: performance.now(), duration: T.MathUtils.clamp(distance * 175, 850, 2850), lineId, returning};
      route.geometry.setFromPoints(path.getPoints(48).map(point => point.setY(.035)));
      route.computeLineDistances();
      route.visible = !reduced.matches && distance > .05;
      onCrew?.(returning ? "returning" : "driving", lineId);
    }

    function animateCrew(now) {
      if (!delivery) return;
      const {path, started, duration, lineId, returning} = delivery;
      const t = reduced.matches ? 1 : T.MathUtils.clamp((now - started) / duration, 0, 1);
      const progress = t * t * (3 - 2 * t);
      path.getPointAt(progress, truck.position);
      path.getTangentAt(progress, travelDirection);
      truck.rotation.y = Math.atan2(travelDirection.x, travelDirection.z);
      renderer.shadowMap.needsUpdate = true;
      if (t === 1) {
        delivery = null;
        route.visible = false;
        onCrew?.(returning ? "depot" : "waiting", lineId);
      }
      truckPin.textContent = returning ? "TRUCK · RETURNING" : `TRUCK · L${lineId}`;
      truckPin.hidden = returning && !delivery;
      placeTruckLabel();
    }

    function setLighting(hour) {
      if (!Number.isInteger(hour) || hour < 0 || hour > 23 || hour === lightingHour) return;
      lightingHour = hour;
      const end = LIGHT.findIndex(([time]) => time > hour);
      const [fromTime, fromSky, fromSun, fromKey, fromFill] = LIGHT[end - 1];
      const [toTime, toSky, toSun, toKey, toFill] = LIGHT[end];
      const t = (hour - fromTime) / (toTime - fromTime);
      const sky = new T.Color(fromSky).lerp(new T.Color(toSky), t);
      renderer.setClearColor(sky);
      scene.fog.color.copy(sky);
      key.color.setHex(fromSun).lerp(new T.Color(toSun), t);
      key.intensity = T.MathUtils.lerp(fromKey, toKey, t);
      fill.intensity = T.MathUtils.lerp(fromFill, toFill, t);
      const sun = Math.PI * (hour - 6) / 12;
      key.position.set(-25 * Math.cos(sun), Math.max(4, 25 * Math.sin(sun)), -10);
      rim.intensity = hour < 6 || hour >= 21 ? .42 : .86;
      renderer.shadowMap.needsUpdate = true;
      container.dataset.lightingHour = String(hour);
    }

    const activePins = Array.from({length: 3}, () => pin("","grid3d-tag"));
    const pinStyle = "position:absolute;transform:translate(-50%,-100%);white-space:nowrap;letter-spacing:.025em;font:700 11px/1.2 ui-monospace,monospace;padding:3px 6px;border-radius:4px;color:#0c2022;box-shadow:0 2px 6px #001312a0";
    activePins.forEach(elem=>{ elem.style.cssText=pinStyle;elem.hidden=true; });
    const pinAnchors = new Map();
    const corners = [];
    for (const x of [-siteWidth/2,siteWidth/2]) for (const z of [-siteDepth/2,siteDepth/2]) {
      corners.push(V(x,0,z),V(x,1.72,z));
    }
    const target=V(0,.65,0), projected=V(0,0,0), orbit=V(0,0,0);
    let yaw=HOME.yaw, pitch=HOME.pitch, zoomLevel=1, width=0, height=0;
    let active=true, disposed=false, frameId=0, pulseUntil=0, pulseLine=null, lastPulseKey="", renderedAt=0;
    const reduced=window.matchMedia("(prefers-reduced-motion: reduce)");
    const baseColor=new T.Color(), flare=new T.Color(0xffa34f);
    function sizeCamera() {
      width=container.clientWidth;
      height=container.clientHeight;
      if (!width || !height) return;
      renderer.setSize(width,height,false);
      const aspect=width/height;
      const compact=T.MathUtils.clamp((1.25-aspect)/.6,0,1);
      const elevation=T.MathUtils.clamp(pitch+.14*compact,MIN_PITCH,MAX_PITCH);
      const azimuth=yaw+.34*compact;
      const cp=Math.cos(elevation);
      orbit.set(cp*Math.sin(azimuth),Math.sin(elevation),cp*Math.cos(azimuth));
      camera.position.copy(target).add(orbit);
      camera.lookAt(target);
      camera.updateMatrixWorld();
      // Fit to viewport proportions so overlay contents and visibility cannot move the camera.
      const verticalSlope=Math.tan(T.MathUtils.degToRad(camera.fov/2));
      const fitX=verticalSlope*aspect*T.MathUtils.lerp(.84,.96,compact);
      const fitY=verticalSlope*T.MathUtils.lerp(.9,.64,compact);
      let distance=0;
      let closestDepth=0;
      for (const corner of corners) {
        projected.copy(corner).applyMatrix4(camera.matrixWorldInverse);
        const depth=projected.z+1;
        distance=Math.max(distance,depth+Math.max(Math.abs(projected.x)/fitX,Math.abs(projected.y)/fitY));
        closestDepth=Math.max(closestDepth,depth);
      }
      camera.position.copy(target).addScaledVector(orbit,Math.max(closestDepth+2,distance/zoomLevel));
      camera.aspect=aspect;
      camera.updateProjectionMatrix();
      camera.updateMatrixWorld();
    }
    function screen(point) {
      projected.copy(point).project(camera);
      return {x:(projected.x+1)*width/2,y:(1-projected.y)*height/2};
    }
    function placeTruckLabel() {
      if (truckPin.hidden) return;
      truckPinPoint.copy(truck.position).add(travelPoint.set(0, .78, 0));
      const {x, y} = screen(truckPinPoint);
      truckPin.style.left = `${x}px`;
      truckPin.style.top = `${y}px`;
    }
    function placeLabels() {
      placeTruckLabel();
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
      if (!reduced.matches && activeFlows && now - renderedAt < 30) {
        schedule();
        return;
      }
      const elapsed = Math.min((now - renderedAt) / 1000, .1);
      renderedAt = now;
      animateCrew(now);
      renderFlow(elapsed);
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
      if (pulseLine!==null || delivery || (!reduced.matches && activeFlows)) schedule();
    }
    function schedule() {
      if (active && !disposed && !frameId) frameId=requestAnimationFrame(render);
    }
    function refresh() { sizeCamera();placeLabels();schedule(); }
    function update(view) {
      if (disposed || !view) return;
      setLighting(view.hour);
      const currentHour = lightingHour ?? 18;
      pinAnchors.clear();
      activePins.forEach(elem=>{elem.hidden=true;});
      const completed=view.stage==="completed";
      moveCrew(view.requestLine, completed && view.choice === "postpone");
      const risk=completed ? null : view.risk;
      const riskKey=risk && Number.isInteger(view.highlightLine) ? [view.runId,view.highlightLine,risk].join(":") : "";
      const freshRisk=riskKey && riskKey!==lastPulseKey;
      lastPulseKey=riskKey;
      let nextPin=0;
      activeFlows = 0;
      for (const [id,circuit] of circuits) {
        const isRequest=id===view.requestLine;
        const isPeak=id===view.highlightLine;
        const previewOpen = id === view.previewOpenLine;
        circuit.risk = view.risks?.get(id) ?? null;
        circuit.flow = lineFlow(currentHour, id, circuit.risk);
        circuit.energized = (view.inService?.has(id) ?? true) && !previewOpen
          && !(isRequest && completed && view.choice === "proceed");
        if (circuit.energized) activeFlows++;
        let role="normal";
        if (isRequest) role="requested";
        if (isPeak) role=risk || (completed ? "observed" : "peak");
        if (circuit.risk) role=circuit.risk;
        if (!circuit.energized) role="disconnected";
        const observedHot=role==="observed" && Number.isFinite(view.peakPct) && view.peakPct>100;
        const color=COLORS[observedHot ? "danger" : role==="peak" ? "safe" : role];
        circuit.group.userData.role=role;
        circuit.group.userData.pulsing=false;
        if (role === "normal") circuit.material.color.copy(quietWire).lerp(busyWire, circuit.flow.load);
        else circuit.material.color.setHex(color);
        circuit.glowMaterial.color.setHex(color);
        circuit.glowMaterial.opacity=circuit.risk ? .32 : .095;
        circuit.band.visible=Boolean(circuit.risk && circuit.energized);
        circuit.band.material.color.setHex(color);
        circuit.band.material.opacity=.27;
        circuit.corona.visible=role!=="normal" && role!=="disconnected";
        const focused = id === view.focusedLine;
        if (focused || previewOpen) {
          const accent = previewOpen ? PREVIEW_GREEN : 0x20ddff;
          circuit.band.visible = true;
          circuit.band.material.color.setHex(accent);
          circuit.band.material.opacity = .85;
          circuit.corona.visible = true;
          circuit.glowMaterial.color.setHex(accent);
          circuit.glowMaterial.opacity = .85;
        }
        if (!isRequest && !isPeak && !focused) continue;
        const elem=activePins[nextPin++];
        elem.hidden=false;
        elem.dataset.lineId=String(id);
        elem.dataset.role=role;
        elem.style.backgroundColor=previewOpen ? "#64f59d" : circuit.material.color.getStyle();
        elem.style.whiteSpace = previewOpen ? "pre" : "nowrap";
        const value=isPeak && Number.isFinite(view.peakPct) ? " · "+view.peakPct.toLocaleString("en-US",{maximumFractionDigits:1})+"%" : "";
        elem.textContent = previewOpen ? view.previewCaption
          : (focused ? "Voice focus · " : "") + "L" + id + (role === "disconnected" ? " · open" : value);
        pinAnchors.set(elem,circuit.anchor);
      }
      container.dataset.focusedLine = view.focusedLine ?? "";
      container.dataset.previewOpenLine = view.previewOpenLine ?? "";
      container.dataset.energizedLines = String(activeFlows);
      if (!riskKey || reduced.matches || !circuits.get(view.highlightLine)?.energized) {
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
      pitch=T.MathUtils.clamp(drag.pitch+(event.clientY-drag.y)*.006,MIN_PITCH,MAX_PITCH);
      refresh();
    }
    function release() {drag=null;canvas.style.cursor="grab";}
    function keyboard(event) {
      if (event.target!==container) return;
      switch(event.key) {
        case "ArrowLeft": yaw-=.13;break;
        case "ArrowRight": yaw+=.13;break;
        case "ArrowUp": pitch=Math.min(MAX_PITCH,pitch+.10);break;
        case "ArrowDown": pitch=Math.max(MIN_PITCH,pitch-.10);break;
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
    return {update,reset,zoom,setActive,dispose};
  }
  return {create, lineFlow};
})();
