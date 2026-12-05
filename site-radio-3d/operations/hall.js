'use strict';
// Interactive 3D operations hall for Site Radio.
window.hallView = (() => {
  const view = document.querySelector('#hall-scene');
  const T = window.THREE;
  let renderer;
  try {
    renderer = new T.WebGLRenderer({ antialias: true, alpha: false, powerPreference: 'high-performance' });
  } catch {
    view.classList.add('diagram-only');
    return { update() {} };
  }
  view.prepend(renderer.domElement);
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = T.PCFSoftShadowMap;
  renderer.toneMapping = T.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.18;

  const scene = new T.Scene();
  const BG = 0x465b60;
  scene.background = new T.Color(BG);
  scene.fog = new T.FogExp2(BG, 0.0085);

  const camera = new T.OrthographicCamera(-12, 12, 7, -7, 0.1, 150);

  // Bright studio lighting: open sky/floor fill, warm key sun with soft shadows, cool back-rim.
  scene.add(new T.HemisphereLight(0xf6fbfa, 0x5d7679, 1.55));

  const sun = new T.DirectionalLight(0xfff6e8, 2.15);
  sun.position.set(-7, 15, 10);
  sun.castShadow = true;
  Object.assign(sun.shadow.camera, { left: -14, right: 14, top: 12, bottom: -12, near: 1, far: 45 });
  sun.shadow.mapSize.set(2048, 2048);
  sun.shadow.bias = -0.0004;
  sun.shadow.normalBias = 0.018;
  scene.add(sun);

  const rim = new T.DirectionalLight(0x9eeae2, 0.9);
  rim.position.set(9, 8, -11);
  scene.add(rim);

  // Shared geometries & instanced static batching (isolated per rackOwner for clean ghosting).
  const cube = new T.BoxGeometry(1, 1, 1);
  const wheelGeo = new T.CylinderGeometry(1, 1, 1, 16);
  const batches = new Map();
  const dummy = new T.Object3D();
  let rackOwner = -1;
  const rackMeshes = Array.from({ length: 12 }, () => []);

  function shape(geo, color, x, y, z, w, h, d, rx = 0, ry = 0, rz = 0, matOpts = null) {
    const rough = matOpts?.roughness ?? 0.78;
    const metal = matOpts?.metalness ?? 0.12;
    const key = `${geo.uuid}:${color}:${rough}:${metal}:${rackOwner}`;
    if (!batches.has(key)) {
      batches.set(key, { geo, color, roughness: rough, metalness: metal, rackOwner, matrices: [] });
    }
    dummy.position.set(x, y, z);
    dummy.scale.set(w, h, d);
    dummy.rotation.set(rx, ry, rz);
    dummy.updateMatrix();
    batches.get(key).matrices.push(dummy.matrix.clone());
  }

  const box = (color, x, y, z, w, h, d, rx = 0, matOpts = null) =>
    shape(cube, color, x, y, z, w, h, d, rx, 0, 0, matOpts);

  const METAL_DARK = { roughness: 0.48, metalness: 0.52 };
  const METAL_BRUSHED = { roughness: 0.36, metalness: 0.68 };
  const FLOOR_SATIN = { roughness: 0.45, metalness: 0.08 };

  // Subtle architectural grid & raised floor slab.
  const grid = new T.GridHelper(140, 110, 0x62797e, 0x51666b);
  grid.position.y = -0.7;
  scene.add(grid);

  // Raised floor foundation + aluminum edge trim + satin tile surface.
  box(0x7e9595, 0, -0.37, 0, 18.2, 0.64, 12.2, 0, METAL_DARK);
  box(0xa7bcbc, 0, -0.02, 0, 18.08, 0.05, 12.08, 0, METAL_BRUSHED);
  box(0xe7eeea, 0, 0.01, 0, 17.86, 0.06, 11.86, 0, FLOOR_SATIN);

  // Raised floor tile grid seams.
  for (let x = -8; x <= 8; x++) box(0xcdd7d1, x, 0.043, 0, 0.016, 0.01, 11.8);
  for (let z = -5; z <= 5; z++) box(0xcdd7d1, 0, 0.043, z, 17.8, 0.01, 0.016);

  // Cold-aisle perforated floor grilles & safety lane markings along central aisle.
  for (let x = -5.6; x <= 5.6; x += 0.35) {
    box(0x98aaaa, x, 0.046, -0.82, 0.14, 0.01, 0.56, 0, METAL_DARK);
    box(0x98aaaa, x, 0.046, 1.48, 0.14, 0.01, 0.56, 0, METAL_DARK);
  }
  for (let x = -7.6; x < 7.8; x += 1.05) {
    box(0xdfb048, x, 0.046, 0.45, 0.52, 0.008, 0.055);
  }

  // Cutaway back wall, vertical steel columns, chilled-water manifolds & valves.
  box(0xb7c9c6, 0, 0.58, -5.88, 18.1, 1.16, 0.18);
  for (const x of [-8.8, -4.4, 0, 4.4, 8.8]) {
    box(0x5b7378, x, 1.48, -5.82, 0.20, 2.96, 0.24, 0, METAL_DARK);
    box(0x7c9497, x, 0.1, -5.74, 0.32, 0.16, 0.36, 0, METAL_BRUSHED);
  }
  // Chilled water supply & return pipes with collar flanges.
  shape(wheelGeo, 0x5aa0a3, 0, 2.38, -5.62, 0.085, 17.6, 0.085, 0, 0, Math.PI / 2, METAL_BRUSHED);
  shape(wheelGeo, 0x4a8289, 0, 2.66, -5.38, 0.085, 17.6, 0.085, 0, 0, Math.PI / 2, METAL_BRUSHED);
  for (const x of [-6.5, -2.2, 2.2, 6.5]) {
    box(0x3b575c, x, 2.52, -5.50, 0.12, 0.52, 0.42, 0, METAL_DARK);
  }

  // 6 Cooling units (CRAC / CDZ1..CDZ6) along the back wall with spinning rotors.
  const fanRotors = [];
  const fanLeds = [];
  const fanShroudGeo = new T.TorusGeometry(0.41, 0.04, 10, 24);
  const fanHubGeo = new T.CylinderGeometry(0.11, 0.11, 0.08, 12);
  const fanBladeGeo = new T.BoxGeometry(0.09, 0.68, 0.025);
  const fanShroudMat = new T.MeshStandardMaterial({ color: 0x32474c, roughness: 0.42, metalness: 0.62 });
  const fanBladeMat = new T.MeshStandardMaterial({ color: 0x8ea3a3, roughness: 0.35, metalness: 0.68 });

  for (let i = 0; i < 6; i++) {
    const cx = (i - 2.5) * 2.86;
    box(0x93a6a3, cx, 1.02, -5.16, 2.38, 1.94, 0.68, 0, { roughness: 0.56, metalness: 0.22 });
    box(0x52676b, cx, 2.02, -5.16, 2.44, 0.1, 0.74, 0, METAL_DARK);
    // Louvered intake vents above/between fans.
    for (let v = 0; v < 3; v++) {
      box(0x364a4f, cx, 1.66 + v * 0.085, -4.81, 1.9, 0.03, 0.03, 0, METAL_DARK);
    }
    // Dual recessed fan rotors per CRAC unit (group spins smoothly per unit).
    const unitRotors = [];
    for (const off of [-0.56, 0.56]) {
      const shroud = new T.Mesh(fanShroudGeo, fanShroudMat);
      shroud.position.set(cx + off, 0.94, -4.80);
      shroud.castShadow = true;
      scene.add(shroud);

      const rotor = new T.Group();
      rotor.position.set(cx + off, 0.94, -4.82);
      const hub = new T.Mesh(fanHubGeo, fanShroudMat);
      hub.rotation.x = Math.PI / 2;
      rotor.add(hub);
      for (let b = 0; b < 3; b++) {
        const blade = new T.Mesh(fanBladeGeo, fanBladeMat);
        blade.rotation.z = (b * Math.PI) / 3;
        blade.rotation.y = 0.28;
        rotor.add(blade);
      }
      scene.add(rotor);
      unitRotors.push(rotor);
    }
    fanRotors.push(unitRotors);

    const statusBar = new T.Mesh(cube, new T.MeshBasicMaterial({ color: 0x51bd98 }));
    statusBar.scale.set(2.1, 0.05, 0.05);
    statusBar.position.set(cx, 1.96, -4.79);
    scene.add(statusBar);
    fanLeds.push(statusBar);
  }

  // 6 CDZ zones, 12 permanent rack cabinets, and 108 removable server bays/LEDs.
  const ledGeometry = new T.BoxGeometry(0.08, 0.042, 0.028);
  const bladeGeometry = new T.BoxGeometry(1.32, 0.165, 0.96);
  const trimGeometry = new T.BoxGeometry(0.96, 0.085, 0.032);
  const bladeMat = new T.MeshStandardMaterial({ color: 0x5d787e, roughness: 0.38, metalness: 0.62 });
  const trimMat = new T.MeshStandardMaterial({ color: 0x263b40, roughness: 0.55, metalness: 0.35 });
  const ZERO_MATRIX = new T.Matrix4().makeScale(0, 0, 0);

  const rackLeds = [];
  const rackBlades = [];
  const rackBayTrim = [];
  const bladeMatrices = Array.from({ length: 12 }, () => []);
  const trimMatrices = Array.from({ length: 12 }, () => []);
  const ledMatrices = Array.from({ length: 12 }, () => []);
  const rackBounds = [];
  const locations = [];
  const lamps = [];
  const zonePads = [];
  const divertFrames = [];
  const pins = [];
  const labelLayer = document.querySelector('#hall-pins');

  const padGeo = new T.BoxGeometry(3.78, 0.09, 2.18);
  const frameGeo = new T.EdgesGeometry(new T.BoxGeometry(3.88, 0.14, 2.28));

  for (let i = 0; i < 6; i++) {
    const x = ((i % 3) - 1) * 4.65;
    const z = i < 3 ? -2.65 : 2.8;
    locations.push(new T.Vector3(x, 2.86, z));

    // Live thermal floor plinth per CDZ.
    const padMat = new T.MeshStandardMaterial({ color: 0xbac7c0, roughness: 0.6, metalness: 0.12 });
    const pad = new T.Mesh(padGeo, padMat);
    pad.position.set(x, 0.08, z);
    pad.receiveShadow = true;
    pad.castShadow = true;
    scene.add(pad);
    zonePads.push(pad);

    // Subtle glowing floor outline for diverted/faulted zones.
    const frameMat = new T.LineBasicMaterial({ color: 0xe5c552, transparent: true, opacity: 0 });
    const frame = new T.LineSegments(frameGeo, frameMat);
    frame.position.set(x, 0.09, z);
    scene.add(frame);
    divertFrames.push(frame);

    for (const dx of [-0.83, 0.83]) {
      rackOwner = 2 * i + (dx > 0 ? 1 : 0);
      const rx = x + dx;
      rackBounds.push(
        new T.Box3(new T.Vector3(rx - 0.77, 0.08, z - 0.63), new T.Vector3(rx + 0.77, 2.60, z + 0.67))
      );

      // Permanent rack cabinet frame: rear wall, side rails, corner posts, top cap, and interior shelf rails.
      box(0x283e43, rx, 1.26, z - 0.49, 1.46, 2.34, 0.14, 0, METAL_DARK);
      for (const sx of [-0.71, 0.71]) {
        box(0x3a5258, rx + sx, 1.26, z, 0.06, 2.34, 1.12, 0, METAL_DARK);
        box(0x4f6b71, rx + sx, 1.26, z + 0.57, 0.08, 2.36, 0.07, 0, METAL_BRUSHED);
        box(0x4f6b71, rx + sx, 1.26, z - 0.57, 0.08, 2.36, 0.07, 0, METAL_BRUSHED);
      }
      box(0x2b4247, rx, 0.17, z, 1.48, 0.14, 1.18, 0, METAL_DARK);
      box(0x627b80, rx, 2.49, z, 1.54, 0.11, 1.24, 0, METAL_BRUSHED);
      box(0x385157, rx, 2.55, z - 0.12, 1.2, 0.04, 0.82, 0, METAL_DARK);

      // Removable 2U server bays (9 per rack, individually toggleable inside the fixed cabinet).
      const blades = new T.InstancedMesh(bladeGeometry, bladeMat.clone(), 9);
      const trims = new T.InstancedMesh(trimGeometry, trimMat.clone(), 9);
      const leds = new T.InstancedMesh(ledGeometry, new T.MeshBasicMaterial({ color: 0xffffff }), 9);
      blades.castShadow = true;
      blades.receiveShadow = true;
      rackBlades.push(blades);
      rackBayTrim.push(trims);
      rackLeds.push(leds);
      rackMeshes[rackOwner].push(blades, trims, leds);
      scene.add(blades, trims, leds);

      for (let j = 0; j < 9; j++) {
        const sy = 0.36 + j * 0.23;
        // Internal shelf support rails (always visible when a bay slot is empty).
        for (const sx of [-0.63, 0.63]) {
          box(0x41595f, rx + sx, sy - 0.095, z + 0.04, 0.08, 0.02, 0.96, 0, METAL_DARK);
        }
        const bm = new T.Matrix4().makeTranslation(rx, sy, z + 0.13);
        const tm = new T.Matrix4().makeTranslation(rx - 0.12, sy, z + 0.61);
        const lm = new T.Matrix4().makeTranslation(rx + 0.49, sy, z + 0.62);
        bladeMatrices[rackOwner].push(bm);
        trimMatrices[rackOwner].push(tm);
        ledMatrices[rackOwner].push(lm);
        blades.setMatrixAt(j, bm);
        trims.setMatrixAt(j, tm);
        leds.setMatrixAt(j, lm);
        leds.setColorAt(j, new T.Color(0x88daa6));
      }

      // Top status light bar.
      const lamp = new T.Mesh(cube, new T.MeshBasicMaterial({ color: 0x42ae8c }));
      lamp.scale.set(1.44, 0.065, 0.08);
      lamp.position.set(rx, 2.54, z + 0.57);
      scene.add(lamp);
      lamps.push(lamp);
      rackMeshes[rackOwner].push(lamp);
    }
    rackOwner = -1;

    const pin = document.createElement('span');
    pin.className = 'rack-pin';
    pin.dataset.zone = i;
    labelLayer.append(pin);
    pins.push(pin);
  }

  // Instantiate all batched static hall/rack meshes with shadows enabled.
  for (const batch of batches.values()) {
    const mat = new T.MeshStandardMaterial({
      color: batch.color,
      roughness: batch.roughness,
      metalness: batch.metalness,
    });
    const mesh = new T.InstancedMesh(batch.geo, mat, batch.matrices.length);
    batch.matrices.forEach((m, i) => mesh.setMatrixAt(i, m));
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    scene.add(mesh);
    if (batch.rackOwner >= 0) rackMeshes[batch.rackOwner].push(mesh);
  }

  // Animated 3D storage drive tray (slides out during Backblaze drive swap).
  const driveTray = new T.Group();
  const trayBody = new T.Mesh(
    new T.BoxGeometry(0.46, 0.13, 0.54),
    new T.MeshStandardMaterial({ color: 0x2c4246, roughness: 0.4, metalness: 0.6 })
  );
  trayBody.castShadow = true;
  const trayFace = new T.Mesh(
    new T.BoxGeometry(0.48, 0.14, 0.05),
    new T.MeshStandardMaterial({ color: 0xe29248, roughness: 0.35, metalness: 0.3 })
  );
  trayFace.position.z = 0.27;
  const trayLed = new T.Mesh(new T.BoxGeometry(0.12, 0.04, 0.02), new T.MeshBasicMaterial({ color: 0xffaa44 }));
  trayLed.position.set(0.14, 0, 0.30);
  driveTray.add(trayBody, trayFace, trayLed);
  driveTray.visible = false;
  scene.add(driveTray);

  // Detailed Rover R1: suspension, rotating alloy wheels, LiDAR mast, headlights, service arm & detailed cargo.
  const rover = new T.Group();
  scene.add(rover);

  const rMat = (color, roughness = 0.5, metalness = 0.3) =>
    new T.MeshStandardMaterial({ color, roughness, metalness });

  function addPart(parent, geo, mat, x, y, z, w = 1, h = 1, d = 1, rx = 0, ry = 0, rz = 0) {
    const mesh = new T.Mesh(geo, mat);
    mesh.position.set(x, y, z);
    mesh.scale.set(w, h, d);
    mesh.rotation.set(rx, ry, rz);
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    parent.add(mesh);
    return mesh;
  }

  const darkMetal = rMat(0x2b4148, 0.45, 0.62);
  const amberArmor = rMat(0xf4aa2f, 0.34, 0.24);
  const deckSlate = rMat(0x344e57, 0.50, 0.35);
  const alloyMat = rMat(0xb2c5c4, 0.28, 0.78);
  const rubberMat = rMat(0x28363b, 0.86, 0.05);
  const bumperMat = rMat(0x8fa6a8, 0.38, 0.62);

  // 4 rotating wheels with rubber tires, recessed alloy rims, and hub caps.
  const tireGeo = new T.CylinderGeometry(0.245, 0.245, 0.15, 18);
  const rimGeo = new T.CylinderGeometry(0.145, 0.145, 0.16, 12);
  const hubCapGeo = new T.CylinderGeometry(0.06, 0.06, 0.18, 8);
  const spokeGeo = new T.BoxGeometry(0.035, 0.165, 0.24);
  const roverWheels = [];

  for (const x of [-0.74, 0.74]) {
    for (const z of [-0.42, 0.42]) {
      const wGroup = new T.Group();
      wGroup.position.set(x, 0.245, z);
      addPart(wGroup, tireGeo, rubberMat, 0, 0, 0, 1, 1, 1, 0, 0, Math.PI / 2);
      addPart(wGroup, rimGeo, alloyMat, 0, 0, 0, 1, 1, 1, 0, 0, Math.PI / 2);
      addPart(wGroup, hubCapGeo, darkMetal, 0, 0, 0, 1, 1, 1, 0, 0, Math.PI / 2);
      addPart(wGroup, spokeGeo, darkMetal, Math.sign(x) * 0.01, 0, 0, 1, 1, 1, 0, 0, Math.PI / 2);
      rover.add(wGroup);
      roverWheels.push(wGroup);
    }
  }

  // Chassis base, axle struts, armored amber body, side bumpers, top cargo deck.
  addPart(rover, cube, darkMetal, 0, 0.23, 0, 1.32, 0.12, 0.96);
  addPart(rover, cube, amberArmor, 0, 0.39, 0, 1.48, 0.28, 1.24);
  addPart(rover, cube, amberArmor, 0, 0.45, 0.08, 1.24, 0.14, 1.32);
  addPart(rover, cube, deckSlate, 0, 0.56, 0, 1.36, 0.08, 1.14);
  // Side safety rails & corner bumpers.
  for (const sx of [-0.78, 0.78]) {
    addPart(rover, cube, bumperMat, sx, 0.40, 0, 0.06, 0.09, 0.74);
  }
  addPart(rover, cube, darkMetal, 0, 0.34, 0.68, 1.28, 0.10, 0.08);
  // Rear telemetry vent + glowing battery status strip.
  addPart(rover, cube, darkMetal, 0, 0.40, -0.63, 0.96, 0.16, 0.04);
  const batteryLed = new T.Mesh(cube, new T.MeshBasicMaterial({ color: 0x74f0c5 }));
  batteryLed.scale.set(0.68, 0.035, 0.02);
  batteryLed.position.set(0, 0.46, -0.65);
  rover.add(batteryLed);

  // Twin headlights + soft floor light pool.
  const headMat = new T.MeshBasicMaterial({ color: 0xfaffea });
  for (const hx of [-0.46, 0.46]) {
    const hl = new T.Mesh(cube, headMat);
    hl.scale.set(0.18, 0.055, 0.03);
    hl.position.set(hx, 0.39, 0.67);
    rover.add(hl);
  }
  const headCone = new T.Mesh(
    new T.ConeGeometry(0.65, 1.65, 18, 1, true),
    new T.MeshBasicMaterial({ color: 0x9cf4dc, transparent: true, opacity: 0.08, side: T.DoubleSide, depthWrite: false })
  );
  headCone.rotation.x = -Math.PI / 2;
  headCone.position.set(0, 0.12, 1.48);
  rover.add(headCone);

  const roverLight = new T.PointLight(0xffebc8, 0.9, 5.2, 2);
  roverLight.position.set(0, 0.85, 0.7);
  rover.add(roverLight);

  // Sensor mast + spinning LiDAR puck + stereo thermal camera pod.
  addPart(rover, new T.CylinderGeometry(0.04, 0.05, 0.58, 10), darkMetal, -0.48, 0.85, 0.38);
  const sensorHead = new T.Group();
  sensorHead.position.set(-0.48, 1.15, 0.38);
  rover.add(sensorHead);
  addPart(sensorHead, cube, deckSlate, 0, 0, 0.02, 0.22, 0.11, 0.18);
  for (const lx of [-0.055, 0.055]) {
    addPart(sensorHead, new T.CylinderGeometry(0.028, 0.028, 0.04, 10), darkMetal, lx, 0, 0.12, 1, 1, 1, Math.PI / 2);
    const lens = new T.Mesh(new T.CylinderGeometry(0.018, 0.018, 0.045, 10), new T.MeshBasicMaterial({ color: 0x7ae8ff }));
    lens.rotation.x = Math.PI / 2;
    lens.position.set(lx, 0, 0.125);
    sensorHead.add(lens);
  }
  const lidar = new T.Group();
  lidar.position.set(0, 0.10, 0);
  addPart(lidar, new T.CylinderGeometry(0.068, 0.068, 0.075, 14), alloyMat, 0, 0, 0);
  const lidarRing = new T.Mesh(new T.CylinderGeometry(0.071, 0.071, 0.02, 14), new T.MeshBasicMaterial({ color: 0x67f2ca }));
  lidar.add(lidarRing);
  sensorHead.add(lidar);

  // Compact articulated service arm mounted on the top deck.
  const armBase = new T.Group();
  armBase.position.set(0.36, 0.60, 0.24);
  rover.add(armBase);
  addPart(armBase, new T.CylinderGeometry(0.11, 0.13, 0.08, 12), darkMetal, 0, 0.04, 0);
  const armLower = new T.Group();
  armLower.position.set(0, 0.08, 0);
  armBase.add(armLower);
  addPart(armLower, cube, amberArmor, 0, 0.18, 0, 0.085, 0.36, 0.085);
  const armUpper = new T.Group();
  armUpper.position.set(0, 0.34, 0);
  armLower.add(armUpper);
  addPart(armUpper, cube, alloyMat, 0, 0.15, 0.04, 0.065, 0.30, 0.065);
  addPart(armUpper, cube, darkMetal, 0, 0.31, 0.09, 0.15, 0.05, 0.11);

  const marker = document.createElement('span');
  marker.className = 'rack-pin rover-pin';
  marker.textContent = 'R1';
  labelLayer.append(marker);

  const dest = new T.Vector3(-7.3, 0, 0.45);
  rover.position.copy(dest);
  let waypoints = [];

  // Detailed spare chassis cargo carried by R1 (instead of a bare cube).
  function makeServerModule(accentColor = 0x51d6a7) {
    const g = new T.Group();
    const chassis = addPart(g, cube, rMat(0x526a6d, 0.45, 0.55), 0, 0, 0, 0.86, 0.62, 0.72);
    const bezel = addPart(g, cube, darkMetal, 0, 0, 0.365, 0.88, 0.58, 0.04);
    void chassis; void bezel;
    for (let s = 0; s < 3; s++) {
      addPart(g, cube, rMat(0x30454a, 0.5, 0.5), 0, -0.17 + s * 0.17, 0.39, 0.74, 0.11, 0.02);
    }
    const led = new T.Mesh(cube, new T.MeshBasicMaterial({ color: accentColor }));
    led.scale.set(0.10, 0.04, 0.02);
    led.position.set(0.30, 0.21, 0.40);
    g.add(led);
    g.userData.led = led;
    return g;
  }

  const payload = makeServerModule(0x69eab9);
  payload.scale.set(0.92, 0.42, 0.82);
  payload.position.set(0, 0.74, -0.10);
  rover.add(payload);
  payload.visible = false;

  // Depot bay-storage rack holding up to 14 spare server bays on steel shelves.
  const depot = new T.Group();
  depot.position.set(-7.3, 0, -2.5);
  scene.add(depot);
  const depotFloor = new T.Mesh(
    new T.EdgesGeometry(new T.BoxGeometry(1.75, 0.02, 4.4)),
    new T.LineBasicMaterial({ color: 0xd8a33a, transparent: true, opacity: 0.75 })
  );
  depotFloor.position.set(0.15, 0.06, 0);
  depot.add(depotFloor);
  for (const px of [-0.58, 0.88]) {
    for (const pz of [-1.95, 1.95]) {
      addPart(depot, cube, deckSlate, px, 0.90, pz, 0.08, 1.72, 0.08);
    }
  }
  for (const sy of [0.22, 0.74, 1.26]) {
    addPart(depot, cube, bumperMat, 0.15, sy, 0, 1.54, 0.05, 4.0);
  }
  const reserves = [];
  for (let i = 0; i < 14; i++) {
    const shelf = Math.floor(i / 5);
    const slot = i % 5;
    const spare = makeServerModule(0x51bd98);
    spare.scale.set(0.78, 0.42, 0.68);
    spare.rotation.y = Math.PI / 2;
    spare.position.set(0.15, 0.39 + shelf * 0.52, -1.52 + slot * 0.76);
    depot.add(spare);
    reserves.push(spare);
  }
  depot.visible = false;

  // Dashed floor route preview for R1 + active inspection/service floor ring.
  const routeGeo = new T.BufferGeometry().setFromPoints([new T.Vector3(0, 0, 0), new T.Vector3(0, 0, 0)]);
  const routeLine = new T.Line(
    routeGeo,
    new T.LineDashedMaterial({ color: 0x6ce5be, dashSize: 0.26, gapSize: 0.16, transparent: true, opacity: 0.75 })
  );
  routeLine.visible = false;
  scene.add(routeLine);

  const scanRingMat = new T.MeshBasicMaterial({
    color: 0x6ce5be,
    side: T.DoubleSide,
    transparent: true,
    opacity: 0.45,
    depthWrite: false,
  });
  const scanRing = new T.Mesh(new T.RingGeometry(0.95, 1.08, 36), scanRingMat);
  scanRing.rotation.x = -Math.PI / 2;
  scanRing.position.y = 0.068;
  scanRing.visible = false;
  scene.add(scanRing);

  // Smooth damped camera with horizontal orbit + clamped vertical tilt + wheel zoom.
  let angle = 0.38, targetAngle = 0.38;
  let tilt = 0.62, targetTilt = 0.62;
  let zoom = 1.0, targetZoom = 1.0;
  let drag = null;

  function applyCamera() {
    const w = view.clientWidth;
    const h = view.clientHeight;
    if (!w || !h) return;
    const a = w / h;
    const half = Math.max(6.6, (w > 700 ? 13.0 : 10.6) / a) * zoom;
    const shift = w > 700 ? -1.1 : 0;
    camera.left = -half * a + shift;
    camera.right = half * a + shift;
    camera.top = half;
    camera.bottom = -half;
    const r = 24;
    camera.position.set(
      r * Math.sin(angle) * Math.cos(tilt),
      0.6 + r * Math.sin(tilt),
      r * Math.cos(angle) * Math.cos(tilt)
    );
    camera.lookAt(0, 0.42, 0);
    camera.updateProjectionMatrix();
    camera.updateMatrixWorld();
    renderer.setSize(w, h, false);
  }
  new ResizeObserver(applyCamera).observe(view);

  const canvas = renderer.domElement;
  canvas.addEventListener('pointerdown', e => {
    drag = { x: e.clientX, y: e.clientY, id: e.pointerId };
    canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener('pointermove', e => {
    if (!drag || drag.id !== e.pointerId) return;
    targetAngle -= (e.clientX - drag.x) * 0.0065;
    targetTilt = T.MathUtils.clamp(targetTilt + (e.clientY - drag.y) * 0.0055, 0.25, 1.18);
    drag.x = e.clientX;
    drag.y = e.clientY;
  });
  canvas.addEventListener('lostpointercapture', () => (drag = null));
  canvas.addEventListener('pointerup', () => (drag = null));
  canvas.addEventListener(
    'wheel',
    e => {
      e.preventDefault();
      targetZoom = T.MathUtils.clamp(targetZoom * Math.exp(e.deltaY * 0.001), 0.65, 1.75);
    },
    { passive: false }
  );
  document.querySelector('#recenter').onclick = () => {
    targetAngle = 0.38;
    targetTilt = 0.62;
    targetZoom = 1.0;
  };

  let active = true;
  new IntersectionObserver(es => (active = es[0].isIntersecting)).observe(view);

  // Occlusion check: fade racks sitting between R1 and camera so the rover remains legible.
  const sightline = new T.Ray();
  const chassisSamples = [];
  for (const x of [-0.75, 0, 0.75]) {
    for (const z of [-0.58, 0, 0.58]) {
      chassisSamples.push(new T.Vector3(x, 0.24, z), new T.Vector3(x, 0.62, z));
    }
  }
  const cargoSamples = [];
  for (const x of [-0.42, 0.42]) {
    for (const z of [-0.32, 0.32]) {
      cargoSamples.push(new T.Vector3(x, 0.92, z), new T.Vector3(x, 1.38, z));
    }
  }
  const rackOpacities = new Array(rackBounds.length).fill(1);

  function revealRover(dt) {
    camera.getWorldDirection(sightline.direction).negate();
    rover.updateMatrixWorld();
    const intersects = (bounds, points) =>
      points.some(point => {
        sightline.origin.copy(point).applyMatrix4(rover.matrixWorld);
        return sightline.intersectsBox(bounds);
      });
    rackBounds.forEach((bounds, i) => {
      if (!rackLeds[i].visible) return;
      const covered = intersects(bounds, chassisSamples) || (payload.visible && intersects(bounds, cargoSamples));
      const target = covered ? 0.16 : 1;
      const previous = rackOpacities[i];
      if (previous === target) return;
      const next = previous + Math.sign(target - previous) * Math.min(Math.abs(target - previous), dt * 6);
      rackOpacities[i] = next;
      for (const mesh of rackMeshes[i]) {
        mesh.material.opacity = next;
        if (mesh.material.transparent !== (next < 1)) {
          mesh.material.transparent = next < 1;
          mesh.material.needsUpdate = true;
        }
        mesh.material.depthWrite = next === 1;
      }
    });
  }

  // Live animation state updated by update(s).
  let latestState = null;
  let clockPhase = 0;
  let lastFrame = performance.now();

  function planRoute(targetPos) {
    const pts = [];
    const aisleZ = 0.45;
    const curOffAisle = Math.abs(rover.position.z - aisleZ) > 0.25;
    const dstOffAisle = Math.abs(targetPos.z - aisleZ) > 0.25;
    const xDiff = Math.abs(rover.position.x - targetPos.x) > 0.25;
    if (xDiff && (curOffAisle || dstOffAisle)) {
      if (curOffAisle) pts.push(new T.Vector3(rover.position.x, 0, aisleZ));
      pts.push(new T.Vector3(targetPos.x, 0, aisleZ));
    }
    pts.push(targetPos.clone());
    waypoints = pts;
  }

  function updateRouteLine() {
    if (!waypoints.length || rover.position.distanceTo(dest) < 0.08) {
      routeLine.visible = false;
      return;
    }
    const pts = [new T.Vector3(rover.position.x, 0.06, rover.position.z)];
    for (const wp of waypoints) pts.push(new T.Vector3(wp.x, 0.06, wp.z));
    routeLine.geometry.dispose();
    routeLine.geometry = new T.BufferGeometry().setFromPoints(pts);
    routeLine.computeLineDistances();
    routeLine.visible = true;
  }

  function frame() {
    requestAnimationFrame(frame);
    if (!active) return;
    const now = performance.now();
    const dt = Math.min(0.1, (now - lastFrame) / 1000);
    lastFrame = now;
    clockPhase += dt;

    // Smooth camera damping.
    const camStep = Math.min(1, dt * 10);
    if (
      Math.abs(targetAngle - angle) > 0.0004 ||
      Math.abs(targetTilt - tilt) > 0.0004 ||
      Math.abs(targetZoom - zoom) > 0.0004
    ) {
      angle += (targetAngle - angle) * camStep;
      tilt += (targetTilt - tilt) * camStep;
      zoom += (targetZoom - zoom) * camStep;
      applyCamera();
    }

    // Rover locomotion along aisle-safe waypoints + wheel rotation.
    let moving = false;
    while (waypoints.length && rover.position.distanceTo(waypoints[0]) <= 0.03) {
      waypoints.shift();
    }
    const stepTarget = waypoints[0] || dest;
    const dist = rover.position.distanceTo(stepTarget);
    if (dist > 0.01) {
      moving = true;
      const heading = Math.atan2(stepTarget.x - rover.position.x, stepTarget.z - rover.position.z);
      const deltaYaw = Math.atan2(Math.sin(heading - rover.rotation.y), Math.cos(heading - rover.rotation.y));
      rover.rotation.y += deltaYaw * Math.min(1, dt * 12);
      const speed = 4.2;
      const travel = Math.min(dist, dt * speed);
      rover.position.lerp(stepTarget, travel / dist);
      const wheelSpin = travel / 0.245;
      for (const w of roverWheels) w.rotation.x += wheelSpin;
      updateRouteLine();
    } else {
      routeLine.visible = false;
    }

    // Rover LiDAR spin, camera head scan, and service arm articulation.
    lidar.rotation.y += dt * 4.8;
    const isInspecting = Boolean(latestState?.robot);
    const isSwapping = latestState?.storage?.phase === 'swap';
    const armActive = isInspecting || isSwapping;

    sensorHead.rotation.y = armActive ? Math.sin(clockPhase * 2.4) * 0.45 : Math.sin(clockPhase * 0.7) * 0.14;
    headCone.visible = moving || armActive;
    headCone.material.opacity = armActive ? 0.14 + 0.04 * Math.sin(clockPhase * 5) : 0.08;

    const targetLower = isSwapping ? -0.65 : isInspecting ? -0.35 : payload.visible ? -0.25 : 0.15;
    const targetUpper = isSwapping ? 1.2 + Math.sin(clockPhase * 3.2) * 0.25 : isInspecting ? 0.75 : payload.visible ? 0.55 : -0.35;
    armLower.rotation.x += (targetLower - armLower.rotation.x) * Math.min(1, dt * 6);
    armUpper.rotation.x += (targetUpper - armUpper.rotation.x) * Math.min(1, dt * 6);

    // Cooling fan blades rotate smoothly based on zone temperature and manual fan state.
    for (let i = 0; i < 6; i++) {
      const fanOn = latestState?.manual ? latestState.manual.fans[i] : true;
      const temp = latestState?.temperatures?.[i] ?? 26;
      const rpm = fanOn ? 2.4 + Math.max(0, temp - 25) * 0.75 : 0;
      for (const rotor of fanRotors[i]) rotor.rotation.z -= dt * rpm;
    }

    // Subtle scan ring animation pulsing beneath R1 during inspection or drive swap.
    if (scanRing.visible) {
      scanRing.position.set(rover.position.x, 0.068, rover.position.z);
      const pulse = 0.94 + 0.12 * Math.sin(clockPhase * 4.2);
      scanRing.scale.set(pulse, pulse, 1);
      scanRingMat.opacity = 0.24 + 0.22 * (0.5 + 0.5 * Math.sin(clockPhase * 4.2));
    }

    // Animated drive tray extraction when Backblaze swap is active.
    if (driveTray.visible && latestState?.storage) {
      const phase = latestState.storage.phase;
      const pull = phase === 'swap' ? 0.24 + 0.18 * Math.sin(clockPhase * 3) : phase === 'isolated' ? 0.16 : 0.04;
      driveTray.position.z = driveTray.userData.baseZ + pull;
    }

    revealRover(dt);

    // Project 3D pins onto screen.
    const labelPos = rover.position.clone();
    labelPos.y = payload.visible ? 1.75 : 1.48;
    labelPos.project(camera);
    marker.style.left = (labelPos.x + 1) * 50 + '%';
    marker.style.top = (1 - labelPos.y) * 50 + '%';

    locations.forEach((pos, i) => {
      const v = pos.clone().project(camera);
      pins[i].style.left = (v.x + 1) * 50 + '%';
      pins[i].style.top = (1 - v.y) * 50 + '%';
    });

    renderer.render(scene, camera);
  }

  applyCamera();
  frame();

  // Thermal ramp color helper for zone plinths.
  const coolPad = new T.Color(0xb6c7bf);
  const warmPad = new T.Color(0xdcc299);
  const hotPad = new T.Color(0xd99068);
  const scratchColor = new T.Color();

  return {
    update(s) {
      latestState = s;
      const manual = s.manual;
      const hostsPerRack = s.rack_hosts;
      let busyLeft = s.busy;

      for (let rIdx = 0; rIdx < 12; rIdx++) {
        const rack = manual?.racks[rIdx];
        const installed = rack ? (rack.installed ?? (rack.condition === 'empty' ? 0 : 9)) : 9;
        const rackOnline = rack ? rack.online : hostsPerRack ? hostsPerRack[rIdx] : Math.max(0, Math.min(9, s.online - rIdx * 9));
        for (let j = 0; j < 9; j++) {
          const hasBay = j < installed;
          rackBlades[rIdx].setMatrixAt(j, hasBay ? bladeMatrices[rIdx][j] : ZERO_MATRIX);
          rackBayTrim[rIdx].setMatrixAt(j, hasBay ? trimMatrices[rIdx][j] : ZERO_MATRIX);
          rackLeds[rIdx].setMatrixAt(j, hasBay ? ledMatrices[rIdx][j] : ZERO_MATRIX);
          let color = 0x1c2c30;
          if (hasBay) {
            if (rack?.condition === 'failed' && j === installed - 1) {
              color = 0xff9941;
            } else if (j < rackOnline) {
              color = busyLeft-- > 0 ? 0x7effba : 0x628f8d;
            }
          }
          rackLeds[rIdx].setColorAt(j, scratchColor.setHex(color));
        }
        rackBlades[rIdx].instanceMatrix.needsUpdate = true;
        rackBayTrim[rIdx].instanceMatrix.needsUpdate = true;
        rackLeds[rIdx].instanceMatrix.needsUpdate = true;
        rackLeds[rIdx].instanceColor.needsUpdate = true;
      }

      depot.visible = Boolean(manual);
      reserves.forEach((mesh, i) => (mesh.visible = i < (manual?.stock || 0)));
      payload.visible = Boolean(manual?.cargo);
      if (payload.visible) {
        payload.userData.led.material.color.setHex(manual.cargo === 'failed' ? 0xf58b4c : 0x69eab9);
      }

      const disk = s.storage;
      const storageRack = disk ? disk.rack - 1 : -1;

      locations.forEach((p, i) => {
        const temp = s.temperatures[i];
        const hot = temp >= 30;
        const isAway = i === s.away;
        const needsDisk = i === storageRack && disk.phase !== 'healthy';
        const defect = manual?.racks.slice(i * 2, i * 2 + 2).some(r => r.condition === 'failed');
        const fanOff = manual && !manual.fans[i];

        // Smooth thermal floor pad gradient.
        const tWarm = T.MathUtils.clamp((temp - 26) / 4, 0, 1);
        const tHot = T.MathUtils.clamp((temp - 29.5) / 3, 0, 1);
        zonePads[i].material.color.copy(coolPad).lerp(warmPad, tWarm).lerp(hotPad, tHot);

        // Diverted / storage zone highlight outline.
        const frameMat = divertFrames[i].material;
        if (needsDisk) {
          frameMat.color.setHex(0xff9941);
          frameMat.opacity = 0.85;
        } else if (isAway) {
          frameMat.color.setHex(0xe5c552);
          frameMat.opacity = 0.72;
        } else {
          frameMat.opacity = 0;
        }

        // Top rack lamps & back-wall CRAC status strips.
        const lampColor = needsDisk || hot || defect ? 0xff9941 : isAway ? 0xe5c552 : 0x51bd98;
        lamps[2 * i].material.color.setHex(lampColor);
        lamps[2 * i + 1].material.color.setHex(lampColor);
        fanLeds[i].material.color.setHex(fanOff ? 0x536668 : lampColor);

        pins[i].classList.toggle('hot', hot || needsDisk || defect);
        pins[i].classList.toggle('diverted', isAway && !hot && !needsDisk);
        pins[i].textContent =
          i === storageRack
            ? `S${disk.rack} · ${disk.phase}`
            : `CDZ${i + 1} · ${temp.toFixed(1)}°${isAway ? ' · div' : ''}${defect ? ' · fault' : ''}${fanOff ? ' · fan off' : ''}`;
      });

      // Position animated drive tray on the storage rack if active.
      if (disk && storageRack >= 0) {
        const loc = locations[storageRack];
        driveTray.visible = disk.phase !== 'healthy';
        driveTray.position.set(loc.x + 0.83, 1.28, loc.z + 0.42);
        driveTray.userData.baseZ = loc.z + 0.42;
        const okTray = disk.phase === 'installed' || disk.phase === 'rebuild';
        trayFace.material.color.setHex(okTray ? 0x51bd98 : 0xe29248);
        trayLed.material.color.setHex(okTray ? 0x8dffcf : 0xff9941);
      } else {
        driveTray.visible = false;
      }

      // Compute rover target destination + floor scan ring.
      const prevDest = dest.clone();
      if (manual) {
        const x = manual.x === 0 ? -7.3 : (manual.x - 2) * 4.65;
        dest.set(x + (manual.y ? (manual.side ? 0.83 : -0.83) : 0), 0, manual.y === 0 ? 0.45 : manual.y < 0 ? -0.95 : 1.12);
        scanRing.visible = manual.target != null;
        if (scanRing.visible) scanRingMat.color.setHex(0x6ce5be);
      } else {
        const zIdx = disk?.phase === 'swap' ? storageRack : s.robot?.[0];
        dest.set(zIdx == null ? -7.3 : locations[zIdx].x, 0, zIdx == null ? 0.45 : zIdx < 3 ? -0.75 : 1.12);
        scanRing.visible = zIdx != null;
        if (scanRing.visible) scanRingMat.color.setHex(disk?.phase === 'swap' ? 0xffa64d : 0x6ce5be);
      }

      if (prevDest.distanceTo(dest) > 0.05) {
        planRoute(dest);
        updateRouteLine();
      }
    },
  };
})();
