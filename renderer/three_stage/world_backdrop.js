/**
 * Procedural "Bigger World" 3D environment backdrops for TrapBlockHQ.
 *
 * Replaces cramped single-room boxes with expansive, deterministic, low-poly
 * outdoor vistas and panoramic skylines while keeping every existing set's
 * foreground props, actor slots, and camera blocking untouched.
 *
 * Constraints:
 *   - 100% deterministic (seeded createRng only, zero wall-clock or unseeded randomness).
 *   - Zero external assets / URLs / unsafe DOM sinks.
 *   - Lightweight SwiftShader-friendly geometry (< 1,500 triangles per biome, no shadows).
 *   - Brand discipline: `host_studio` and `split_screen_call` remain locked (null biome);
 *     `red_underworld_rooftop` uses charcoal + crimson + warm amber-red only (zero green).
 */

import * as THREE from "/vendor/three/three.module.js";
import { createRng, makeGlowMaterial, makeToonMaterial } from "./materials.js";

export const WORLD_BIOMES = Object.freeze([
  "downtown_metro_night",
  "cyber_megacity_grid",
  "red_underworld_rooftop",
  "financial_district_plaza",
  "suburban_neighborhood_day",
  "bustling_city_boulevard",
]);

const SET_TO_BIOME = Object.freeze({
  atm_street: "downtown_metro_night",
  parking_lot_qr: "downtown_metro_night",
  living_room_night: "downtown_metro_night",
  gamer_bedroom: "downtown_metro_night",
  cyber_ops_center: "cyber_megacity_grid",
  server_rack_room: "cyber_megacity_grid",
  hacker_den: "red_underworld_rooftop",
  crypto_tunnel: "red_underworld_rooftop",
  bank_vault: "financial_district_plaza",
  courtroom_jail: "financial_district_plaza",
  office_hr_desk: "financial_district_plaza",
  front_door_delivery: "suburban_neighborhood_day",
  cafe_wifi: "bustling_city_boulevard",
  checkout_counter: "bustling_city_boulevard",
  host_studio: null,
  split_screen_call: null,
});

export function resolveWorldBiome(setId, shotUiType = null) {
  if (setId === "giant_phone_ui") {
    const ui = String(shotUiType || "").toLowerCase();
    if (ui === "bank_wallet_alert" || ui === "bank_balance" || ui === "crypto_drain") {
      return "financial_district_plaza";
    }
    if (ui === "sms_chat" || ui === "sms" || ui === "app_store_clone") {
      return "downtown_metro_night";
    }
    return "cyber_megacity_grid";
  }
  return Object.prototype.hasOwnProperty.call(SET_TO_BIOME, setId)
    ? SET_TO_BIOME[setId]
    : null;
}

function makeSkyTexture(topHex, midHex, horizonHex, opts = {}) {
  const { starSeed = 0, starCount = 0, glowColor = null, glowX = 0.5, glowY = 0.38 } = opts;
  const canvas = document.createElement("canvas");
  canvas.width = 512;
  canvas.height = 256;
  const ctx = canvas.getContext("2d");
  const grad = ctx.createLinearGradient(0, 0, 0, canvas.height);
  grad.addColorStop(0.0, topHex);
  grad.addColorStop(0.55, midHex);
  grad.addColorStop(1.0, horizonHex);
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, canvas.width, canvas.height);

  if (glowColor) {
    const rg = ctx.createRadialGradient(
      canvas.width * glowX,
      canvas.height * glowY,
      4,
      canvas.width * glowX,
      canvas.height * glowY,
      110
    );
    rg.addColorStop(0.0, glowColor);
    rg.addColorStop(1.0, "rgba(0,0,0,0)");
    ctx.fillStyle = rg;
    ctx.fillRect(0, 0, canvas.width, canvas.height);
  }

  if (starCount > 0) {
    const rng = createRng(starSeed || 404);
    for (let i = 0; i < starCount; i++) {
      const sx = rng() * canvas.width;
      const sy = rng() * canvas.height * 0.58;
      const sz = rng() > 0.8 ? 2 : 1;
      ctx.fillStyle = `rgba(241, 245, 249, ${(0.35 + rng() * 0.55).toFixed(2)})`;
      ctx.fillRect(sx, sy, sz, sz);
    }
  }

  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.minFilter = THREE.LinearFilter;
  tex.magFilter = THREE.LinearFilter;
  tex.generateMipmaps = false;
  return tex;
}

function addSkyDome(worldGroup, disposables, topHex, midHex, horizonHex, skyOpts = {}) {
  const tex = makeSkyTexture(topHex, midHex, horizonHex, skyOpts);
  disposables.push(tex);
  const geo = new THREE.CylinderGeometry(62, 62, 58, 16, 1, true);
  const mat = new THREE.MeshBasicMaterial({
    map: tex,
    side: THREE.BackSide,
    fog: false,
    depthWrite: false,
  });
  disposables.push(geo, mat);
  const dome = new THREE.Mesh(geo, mat);
  dome.position.set(0, 18, -6);
  dome.castShadow = false;
  dome.receiveShadow = false;
  worldGroup.add(dome);
  return dome;
}

function addHorizonGround(worldGroup, disposables, colorHex, stripeHex = null) {
  const geo = new THREE.PlaneGeometry(110, 95);
  const mat = makeToonMaterial(colorHex);
  disposables.push(geo, mat);
  const plane = new THREE.Mesh(geo, mat);
  plane.rotation.x = -Math.PI / 2;
  plane.position.set(0, -0.05, -24);
  plane.castShadow = false;
  plane.receiveShadow = false;
  worldGroup.add(plane);

  if (stripeHex !== null) {
    const roadGeo = new THREE.PlaneGeometry(82, 3.6);
    const roadMat = makeToonMaterial(stripeHex);
    disposables.push(roadGeo, roadMat);
    const avenue = new THREE.Mesh(roadGeo, roadMat);
    avenue.rotation.x = -Math.PI / 2;
    avenue.position.set(0, -0.03, -9.5);
    avenue.castShadow = false;
    avenue.receiveShadow = false;
    worldGroup.add(avenue);
  }
}

function addCloudCluster(worldGroup, disposables, x, y, z, scale, colorHex, opacity = 0.85) {
  const cluster = new THREE.Group();
  const mat = new THREE.MeshBasicMaterial({
    color: colorHex,
    transparent: opacity < 1,
    opacity,
    fog: false,
  });
  disposables.push(mat);
  const puffs = [
    [0, 0, 0, 2.8, 0.95, 1.3],
    [-1.4, -0.18, 0.15, 1.8, 0.72, 1.1],
    [1.45, -0.2, -0.1, 1.9, 0.76, 1.1],
  ];
  for (const [px, py, pz, w, h, d] of puffs) {
    const geo = new THREE.BoxGeometry(w * scale, h * scale, d * scale);
    disposables.push(geo);
    const mesh = new THREE.Mesh(geo, mat);
    mesh.position.set(px * scale, py * scale, pz * scale);
    mesh.castShadow = false;
    mesh.receiveShadow = false;
    cluster.add(mesh);
  }
  cluster.position.set(x, y, z);
  worldGroup.add(cluster);
  return cluster;
}

function addTower(worldGroup, disposables, x, z, w, h, d, bodyHex, winHex, beaconHex = null) {
  const tower = new THREE.Group();
  const bodyGeo = new THREE.BoxGeometry(w, h, d);
  const bodyMat = makeToonMaterial(bodyHex);
  disposables.push(bodyGeo, bodyMat);
  const body = new THREE.Mesh(bodyGeo, bodyMat);
  body.position.y = h / 2 - 0.05;
  body.castShadow = false;
  body.receiveShadow = false;
  tower.add(body);

  // Horizontal glowing window bands (super cheap: 3-5 thin strips instead of dozens of planes)
  const bands = Math.max(2, Math.min(5, Math.floor(h / 4.2)));
  const bandMat = makeGlowMaterial(winHex, 0.82);
  disposables.push(bandMat);
  for (let b = 0; b < bands; b++) {
    const by = 2.1 + b * ((h - 3.2) / Math.max(1, bands - 1));
    const bGeo = new THREE.PlaneGeometry(w * 0.82, 0.42);
    disposables.push(bGeo);
    const strip = new THREE.Mesh(bGeo, bandMat);
    strip.position.set(0, Math.min(h - 0.9, by), d / 2 + 0.03);
    strip.castShadow = false;
    strip.receiveShadow = false;
    tower.add(strip);
  }

  let beacon = null;
  if (beaconHex !== null) {
    const mastGeo = new THREE.CylinderGeometry(0.06, 0.08, 1.8, 6);
    const mastMat = makeToonMaterial(0x1f2937);
    const orbGeo = new THREE.BoxGeometry(0.32, 0.32, 0.32);
    const orbMat = makeGlowMaterial(beaconHex, 1.0);
    disposables.push(mastGeo, mastMat, orbGeo, orbMat);
    const mast = new THREE.Mesh(mastGeo, mastMat);
    mast.position.set(0, h + 0.85, 0);
    beacon = new THREE.Mesh(orbGeo, orbMat);
    beacon.position.set(0, h + 1.85, 0);
    tower.add(mast, beacon);
  }

  tower.position.set(x, 0, z);
  worldGroup.add(tower);
  return { tower, beacon };
}

function addTrafficCar(worldGroup, disposables, z, y, colorHex, dir, speed, phase, rangeX = 28) {
  const car = new THREE.Group();
  const bodyGeo = new THREE.BoxGeometry(1.75, 0.56, 0.92);
  const bodyMat = makeToonMaterial(colorHex);
  const cabinGeo = new THREE.BoxGeometry(0.95, 0.42, 0.82);
  const headGeo = new THREE.BoxGeometry(0.08, 0.16, 0.7);
  const headMat = makeGlowMaterial(0xfef08a, 0.98);
  const tailMat = makeGlowMaterial(0xff0033, 0.95);
  disposables.push(bodyGeo, bodyMat, cabinGeo, headGeo, headMat, tailMat);

  const body = new THREE.Mesh(bodyGeo, bodyMat);
  body.position.y = 0.34;
  const cabin = new THREE.Mesh(cabinGeo, bodyMat);
  cabin.position.set(-0.1 * dir, 0.76, 0);
  const front = new THREE.Mesh(headGeo, headMat);
  front.position.set(0.89 * dir, 0.34, 0);
  const rear = new THREE.Mesh(headGeo, tailMat);
  rear.position.set(-0.89 * dir, 0.34, 0);
  car.add(body, cabin, front, rear);
  car.position.set(0, y, z);
  worldGroup.add(car);

  return (t) => {
    const span = rangeX * 2;
    const raw = ((t * speed + phase) % span + span) % span;
    car.position.x = dir > 0 ? -rangeX + raw : rangeX - raw;
  };
}

function buildDowntownMetroNight(worldGroup, disposables) {
  addSkyDome(worldGroup, disposables, "#070c1c", "#121f3d", "#29416e", {
    starSeed: 101,
    starCount: 70,
    glowColor: "rgba(56, 189, 248, 0.25)",
    glowX: 0.5,
    glowY: 0.72,
  });
  addHorizonGround(worldGroup, disposables, 0x0d1526, 0x1e293b);

  const rng = createRng(1101);
  const beacons = [];
  const winPalette = [0xfde68a, 0x38bdf8, 0x93c5fd, 0xfef3c7];
  const tiers = [
    { z: -16, xs: [-22, -16, -10.5, -5.2, 5.2, 10.5, 16, 22], hMin: 9, hMax: 18, body: 0x162036 },
    { z: -26, xs: [-28, -20, -13, -6.5, 0, 6.5, 13, 20, 28], hMin: 14, hMax: 26, body: 0x0f172a },
    { z: -38, xs: [-32, -23, -15, -7.5, 0.5, 8.5, 16, 24, 32], hMin: 18, hMax: 33, body: 0x0b1120 },
  ];
  for (const tier of tiers) {
    tier.xs.forEach((bx, idx) => {
      const w = 3.2 + rng() * 2.2;
      const d = 2.6 + rng() * 1.8;
      const h = tier.hMin + rng() * (tier.hMax - tier.hMin);
      const winHex = winPalette[(idx + Math.floor(rng() * 4)) % winPalette.length];
      const hasBeacon = tier.z <= -26 && idx % 2 === 0;
      const { beacon } = addTower(worldGroup, disposables, bx, tier.z, w, h, d, tier.body, winHex, hasBeacon ? 0xff0033 : null);
      if (beacon) beacons.push({ mesh: beacon, phase: idx * 1.3 + tier.z * 0.2 });
    });
  }

  // Elevated transit bridge across midground
  const deckGeo = new THREE.BoxGeometry(66, 0.55, 2.2);
  const deckMat = makeToonMaterial(0x1f2937);
  const railGeo = new THREE.BoxGeometry(66, 0.12, 0.14);
  const railMat = makeGlowMaterial(0x38bdf8, 0.8);
  disposables.push(deckGeo, deckMat, railGeo, railMat);
  const bridge = new THREE.Mesh(deckGeo, deckMat);
  bridge.position.set(0, 4.4, -12.8);
  const rail = new THREE.Mesh(railGeo, railMat);
  rail.position.set(0, 4.76, -11.75);
  worldGroup.add(bridge, rail);

  // Glowing neon billboards
  const signs = [];
  for (const [sx, sy, sz, col] of [
    [-8.8, 7.6, -13.6, 0x00e5ff],
    [8.8, 8.2, -13.6, 0xf59e0b],
    [-4.6, 10.4, -13.6, 0x6366f1],
  ]) {
    const sGeo = new THREE.PlaneGeometry(2.8, 1.05);
    const sMat = makeGlowMaterial(col, 0.88);
    disposables.push(sGeo, sMat);
    const sign = new THREE.Mesh(sGeo, sMat);
    sign.position.set(sx, sy, sz);
    worldGroup.add(sign);
    signs.push(sign);
  }

  // Moon disc
  const moonGeo = new THREE.CircleGeometry(2.4, 16);
  const moonMat = makeGlowMaterial(0xfef3c7, 0.96);
  disposables.push(moonGeo, moonMat);
  const moon = new THREE.Mesh(moonGeo, moonMat);
  moon.position.set(16, 22, -46);
  worldGroup.add(moon);

  const updaters = [
    addTrafficCar(worldGroup, disposables, -8.8, 0, 0xef4444, 1, 7.2, 4, 28),
    addTrafficCar(worldGroup, disposables, -10.3, 0, 0x38bdf8, -1, 6.4, 18, 28),
    addTrafficCar(worldGroup, disposables, -8.8, 0, 0xfacc15, 1, 7.2, 31, 28),
    addTrafficCar(worldGroup, disposables, -12.6, 4.7, 0x00e5ff, 1, 11.5, 9, 30),
  ];

  const clouds = [
    addCloudCluster(worldGroup, disposables, -14, 19, -34, 1.5, 0x334155, 0.55),
    addCloudCluster(worldGroup, disposables, 10, 23, -36, 1.8, 0x1e293b, 0.5),
  ];

  return (t) => {
    updaters.forEach((fn) => fn(t));
    beacons.forEach((b) => {
      b.mesh.visible = Math.sin(t * 4.5 + b.phase) > -0.2;
    });
    signs.forEach((s, i) => {
      s.material.opacity = 0.72 + 0.22 * Math.sin(t * 2.2 + i * 1.9);
    });
    clouds.forEach((c, i) => {
      c.position.x = ((c.position.x + 0.004 * (i + 1) + 34) % 68) - 34;
    });
  };
}

function buildCyberMegacityGrid(worldGroup, disposables) {
  addSkyDome(worldGroup, disposables, "#050716", "#11163b", "#1e3a8a", {
    starSeed: 202,
    starCount: 85,
    glowColor: "rgba(0, 229, 255, 0.30)",
    glowX: 0.5,
    glowY: 0.76,
  });
  addHorizonGround(worldGroup, disposables, 0x090f24, 0x101c3f);

  const rng = createRng(2202);
  // Central data canyon flanked by towering obsidian/indigo monoliths
  const flankXs = [-26, -19, -12.5, -7.2, 7.2, 12.5, 19, 26];
  const beacons = [];
  flankXs.forEach((bx, idx) => {
    const z = -15 - (idx % 3) * 8;
    const h = 14 + rng() * 20;
    const winHex = idx % 2 === 0 ? 0x00e5ff : 0x818cf8;
    const { beacon } = addTower(worldGroup, disposables, bx, z, 3.8 + rng() * 1.8, h, 3.4, 0x0d1329, winHex, 0x00e5ff);
    if (beacon) beacons.push({ mesh: beacon, phase: idx * 0.9 });
  });
  // Distant center monoliths framing the rings
  addTower(worldGroup, disposables, -4.4, -36, 4.2, 24, 3.2, 0x111a38, 0x00e5ff, 0x6366f1);
  addTower(worldGroup, disposables, 4.4, -38, 4.6, 27, 3.2, 0x111a38, 0x818cf8, 0x00e5ff);

  // Two colossal tilted orbital rings
  const ringAGeo = new THREE.TorusGeometry(13.5, 0.22, 6, 36);
  const ringAMat = makeGlowMaterial(0x00e5ff, 0.72);
  const ringBGeo = new THREE.TorusGeometry(17.5, 0.16, 6, 36);
  const ringBMat = makeGlowMaterial(0x6366f1, 0.62);
  disposables.push(ringAGeo, ringAMat, ringBGeo, ringBMat);
  const ringA = new THREE.Mesh(ringAGeo, ringAMat);
  ringA.position.set(0, 14.5, -28);
  ringA.rotation.x = 0.35;
  const ringB = new THREE.Mesh(ringBGeo, ringBMat);
  ringB.position.set(0, 14.5, -31);
  ringB.rotation.x = -0.28;
  worldGroup.add(ringA, ringB);

  // Vertical holographic light beams
  const beams = [];
  for (const bx of [-10.5, 0, 10.5]) {
    const beamGeo = new THREE.CylinderGeometry(0.18, 0.36, 32, 6, 1, true);
    const beamMat = new THREE.MeshBasicMaterial({
      color: bx === 0 ? 0x00e5ff : 0x818cf8,
      transparent: true,
      opacity: 0.22,
      depthWrite: false,
    });
    disposables.push(beamGeo, beamMat);
    const beam = new THREE.Mesh(beamGeo, beamMat);
    beam.position.set(bx, 16, -24);
    worldGroup.add(beam);
    beams.push(beam);
  }

  // Animated aerial data-packet shuttles along overhead lanes
  const shuttles = [];
  for (let i = 0; i < 5; i++) {
    const sGeo = new THREE.BoxGeometry(1.9, 0.28, 0.35);
    const sMat = makeGlowMaterial(i % 2 === 0 ? 0x00e5ff : 0xa855f7, 0.95);
    disposables.push(sGeo, sMat);
    const s = new THREE.Mesh(sGeo, sMat);
    s.position.set(0, 5.5 + (i % 3) * 3.1, -11.5 - i * 2.2);
    worldGroup.add(s);
    shuttles.push({ mesh: s, dir: i % 2 === 0 ? 1 : -1, speed: 9.5 + i * 1.4, phase: i * 11 });
  }

  return (t) => {
    ringA.rotation.z = t * 0.16;
    ringB.rotation.z = -t * 0.11;
    shuttles.forEach((sh) => {
      const span = 54;
      const raw = ((t * sh.speed + sh.phase) % span + span) % span;
      sh.mesh.position.x = sh.dir > 0 ? -27 + raw : 27 - raw;
    });
    beams.forEach((b, i) => {
      b.material.opacity = 0.16 + 0.12 * Math.abs(Math.sin(t * 1.8 + i * 1.2));
    });
    beacons.forEach((b) => {
      b.mesh.visible = Math.sin(t * 5.0 + b.phase) > -0.15;
    });
  };
}

function buildRedUnderworldRooftop(worldGroup, disposables) {
  // Strictly charcoal + crimson + warm amber-red (ZERO green anywhere in attacker biome!)
  addSkyDome(worldGroup, disposables, "#090407", "#1e0810", "#450a18", {
    starSeed: 303,
    starCount: 35,
    glowColor: "rgba(255, 0, 51, 0.34)",
    glowX: 0.5,
    glowY: 0.78,
  });
  addHorizonGround(worldGroup, disposables, 0x0b080c, 0x160a10);

  const rng = createRng(3303);
  const beacons = [];
  const winPalette = [0xff0033, 0xb3001f, 0xff4d6d, 0xf97316];
  const xs = [-26, -19, -12.5, -6.4, 0.2, 6.6, 12.8, 19.2, 26];
  xs.forEach((bx, idx) => {
    const z = idx % 2 === 0 ? -17 : -29;
    const h = 11 + rng() * 22;
    const { beacon } = addTower(
      worldGroup,
      disposables,
      bx,
      z,
      3.5 + rng() * 2.0,
      h,
      3.0,
      idx % 2 === 0 ? 0x140d14 : 0x0e090f,
      winPalette[idx % winPalette.length],
      0xff0033
    );
    if (beacon) beacons.push({ mesh: beacon, phase: idx * 1.1 });
  });

  // Sweeping crimson searchlight cones
  const cones = [];
  for (const [cx, cz] of [
    [-11, -20],
    [11, -20],
  ]) {
    const cGeo = new THREE.ConeGeometry(3.4, 24, 8, 1, true);
    const cMat = new THREE.MeshBasicMaterial({
      color: 0xff0033,
      transparent: true,
      opacity: 0.14,
      side: THREE.DoubleSide,
      depthWrite: false,
    });
    disposables.push(cGeo, cMat);
    const cone = new THREE.Mesh(cGeo, cMat);
    cone.position.set(cx, 12, cz);
    worldGroup.add(cone);
    cones.push(cone);
  }

  // Crimson data-stream pulses arcing between distant towers
  const pulses = [];
  for (let i = 0; i < 4; i++) {
    const pGeo = new THREE.BoxGeometry(2.2, 0.22, 0.22);
    const pMat = makeGlowMaterial(i % 2 === 0 ? 0xff0033 : 0xf97316, 0.96);
    disposables.push(pGeo, pMat);
    const p = new THREE.Mesh(pGeo, pMat);
    p.position.set(0, 7.5 + i * 2.3, -14 - i * 2.0);
    worldGroup.add(p);
    pulses.push({ mesh: p, speed: 12 + i * 2.1, phase: i * 13, dir: i % 2 === 0 ? 1 : -1 });
  }

  const clouds = [
    addCloudCluster(worldGroup, disposables, -12, 18, -32, 1.8, 0x2a1019, 0.65),
    addCloudCluster(worldGroup, disposables, 14, 21, -35, 2.0, 0x1c0a12, 0.6),
  ];

  return (t) => {
    cones[0].rotation.z = Math.sin(t * 0.9) * 0.38;
    cones[1].rotation.z = -Math.sin(t * 0.8 + 0.8) * 0.38;
    pulses.forEach((p) => {
      const span = 50;
      const raw = ((t * p.speed + p.phase) % span + span) % span;
      p.mesh.position.x = p.dir > 0 ? -25 + raw : 25 - raw;
    });
    beacons.forEach((b) => {
      b.mesh.visible = Math.sin(t * 6.0 + b.phase) > -0.25;
    });
    clouds.forEach((c, i) => {
      c.position.x = ((c.position.x + 0.006 * (i + 1) + 32) % 64) - 32;
    });
  };
}

function buildFinancialDistrictPlaza(worldGroup, disposables) {
  addSkyDome(worldGroup, disposables, "#0e172a", "#1e3a5f", "#475569", {
    starSeed: 404,
    starCount: 40,
    glowColor: "rgba(250, 204, 21, 0.24)",
    glowX: 0.7,
    glowY: 0.76,
  });
  addHorizonGround(worldGroup, disposables, 0x1e293b, 0x334155);

  const rng = createRng(4404);
  const beacons = [];
  const xs = [-26, -19.5, -13, -7.2, 7.2, 13, 19.5, 26];
  xs.forEach((bx, idx) => {
    const z = -17 - (idx % 2) * 10;
    const h = 16 + rng() * 19;
    const winHex = idx % 2 === 0 ? 0xfacc15 : 0x38bdf8;
    const { beacon } = addTower(worldGroup, disposables, bx, z, 3.9, h, 3.4, 0x243248, winHex, 0xfacc15);
    if (beacon) beacons.push({ mesh: beacon, phase: idx * 0.7 });
  });
  // Twin distant skyline center spires
  addTower(worldGroup, disposables, -4.6, -33, 4.0, 26, 3.4, 0x1b273b, 0x38bdf8, 0xfacc15);
  addTower(worldGroup, disposables, 4.6, -35, 4.2, 30, 3.4, 0x1b273b, 0xfacc15, 0x38bdf8);

  // Elevated commuter track across plaza horizon
  const archGeo = new THREE.BoxGeometry(64, 0.65, 2.0);
  const archMat = makeToonMaterial(0x475569);
  disposables.push(archGeo, archMat);
  const track = new THREE.Mesh(archGeo, archMat);
  track.position.set(0, 5.2, -13.5);
  worldGroup.add(track);

  const updaters = [
    addTrafficCar(worldGroup, disposables, -13.2, 5.55, 0xfacc15, 1, 10.5, 2, 30),
    addTrafficCar(worldGroup, disposables, -9.2, 0, 0xe2e8f0, -1, 6.2, 14, 28),
    addTrafficCar(worldGroup, disposables, -9.9, 0, 0x2563eb, 1, 6.8, 26, 28),
  ];

  const clouds = [
    addCloudCluster(worldGroup, disposables, -15, 21, -34, 1.6, 0x64748b, 0.55),
    addCloudCluster(worldGroup, disposables, 12, 18, -32, 1.4, 0x475569, 0.5),
  ];

  return (t) => {
    updaters.forEach((fn) => fn(t));
    beacons.forEach((b) => {
      b.mesh.visible = Math.sin(t * 3.8 + b.phase) > -0.3;
    });
    clouds.forEach((c, i) => {
      c.position.x = ((c.position.x + 0.004 * (i + 1) + 32) % 64) - 32;
    });
  };
}

function addSuburbanHouse(worldGroup, disposables, x, z, wallHex, roofHex) {
  const house = new THREE.Group();
  const baseGeo = new THREE.BoxGeometry(4.2, 2.8, 3.2);
  const baseMat = makeToonMaterial(wallHex);
  const roofGeo = new THREE.ConeGeometry(3.5, 1.85, 4);
  const roofMat = makeToonMaterial(roofHex);
  const winGeo = new THREE.PlaneGeometry(0.95, 0.85);
  const winMat = makeGlowMaterial(0xfef08a, 0.92);
  disposables.push(baseGeo, baseMat, roofGeo, roofMat, winGeo, winMat);

  const base = new THREE.Mesh(baseGeo, baseMat);
  base.position.y = 1.4;
  const roof = new THREE.Mesh(roofGeo, roofMat);
  roof.position.y = 3.72;
  roof.rotation.y = Math.PI / 4;
  const winL = new THREE.Mesh(winGeo, winMat);
  winL.position.set(-0.95, 1.65, 1.63);
  const winR = new THREE.Mesh(winGeo, winMat);
  winR.position.set(0.95, 1.65, 1.63);
  house.add(base, roof, winL, winR);
  house.position.set(x, 0, z);
  worldGroup.add(house);
}

function addLowPolyTree(worldGroup, disposables, x, z, scale = 1.0) {
  const tree = new THREE.Group();
  const trunkGeo = new THREE.CylinderGeometry(0.2 * scale, 0.26 * scale, 1.6 * scale, 6);
  const trunkMat = makeToonMaterial(0x78350f);
  const topGeo = new THREE.ConeGeometry(1.1 * scale, 2.6 * scale, 6);
  const topMat = makeToonMaterial(0x15803d);
  disposables.push(trunkGeo, trunkMat, topGeo, topMat);
  const trunk = new THREE.Mesh(trunkGeo, trunkMat);
  trunk.position.y = 0.8 * scale;
  const foliage = new THREE.Mesh(topGeo, topMat);
  foliage.position.y = 2.6 * scale;
  tree.add(trunk, foliage);
  tree.position.set(x, 0, z);
  worldGroup.add(tree);
}

function buildSuburbanNeighborhoodDay(worldGroup, disposables) {
  addSkyDome(worldGroup, disposables, "#2563eb", "#60a5fa", "#dbeafe", {
    glowColor: "rgba(254, 240, 138, 0.55)",
    glowX: 0.78,
    glowY: 0.24,
  });
  addHorizonGround(worldGroup, disposables, 0x16a34a, 0x475569);

  // Rolling distant green hills
  for (const [hx, hz, hr, hcol] of [
    [-22, -40, 11, 0x15803d],
    [0, -44, 14, 0x166534],
    [24, -40, 12, 0x15803d],
  ]) {
    const hGeo = new THREE.CylinderGeometry(hr * 0.65, hr, 5.5, 8);
    const hMat = makeToonMaterial(hcol);
    disposables.push(hGeo, hMat);
    const hill = new THREE.Mesh(hGeo, hMat);
    hill.position.set(hx, 2.1, hz);
    worldGroup.add(hill);
  }

  // Neighboring houses flanking the street
  addSuburbanHouse(worldGroup, disposables, -10.5, -16, 0xfef3c7, 0x991b1b);
  addSuburbanHouse(worldGroup, disposables, 10.5, -16, 0xe0f2fe, 0x1e3a8a);
  addSuburbanHouse(worldGroup, disposables, -18.5, -24, 0xfde68a, 0x7c2d12);
  addSuburbanHouse(worldGroup, disposables, 18.5, -24, 0xf1f5f9, 0x334155);
  addSuburbanHouse(worldGroup, disposables, -5.5, -28, 0xffedd5, 0xb45309);
  addSuburbanHouse(worldGroup, disposables, 6.2, -29, 0xe2e8f0, 0x475569);

  // Stylized pine trees
  for (const [tx, tz, sc] of [
    [-6.2, -12.5, 1.0],
    [6.4, -12.5, 1.15],
    [-14.5, -14.5, 1.25],
    [14.5, -15.5, 1.1],
    [-2.5, -21, 0.95],
    [2.8, -22, 1.05],
  ]) {
    addLowPolyTree(worldGroup, disposables, tx, tz, sc);
  }

  // Glowing daytime sun
  const sunGeo = new THREE.CircleGeometry(2.8, 16);
  const sunMat = makeGlowMaterial(0xfef08a, 0.98);
  disposables.push(sunGeo, sunMat);
  const sun = new THREE.Mesh(sunGeo, sunMat);
  sun.position.set(17, 22, -46);
  worldGroup.add(sun);

  const vanUpdate = addTrafficCar(worldGroup, disposables, -9.5, 0, 0xf8fafc, 1, 5.2, 10, 26);
  const clouds = [
    addCloudCluster(worldGroup, disposables, -14, 17, -30, 1.4, 0xffffff, 0.9),
    addCloudCluster(worldGroup, disposables, 4, 20, -34, 1.7, 0xffffff, 0.92),
    addCloudCluster(worldGroup, disposables, 18, 15, -28, 1.3, 0xf8fafc, 0.88),
  ];

  return (t) => {
    vanUpdate(t);
    clouds.forEach((c, i) => {
      c.position.x = ((c.position.x + 0.008 * (i + 1) + 32) % 64) - 32;
    });
  };
}

function buildBustlingCityBoulevard(worldGroup, disposables) {
  addSkyDome(worldGroup, disposables, "#1e3a8a", "#ea580c", "#fde68a", {
    glowColor: "rgba(253, 230, 138, 0.50)",
    glowX: 0.45,
    glowY: 0.72,
  });
  addHorizonGround(worldGroup, disposables, 0x334155, 0x1e293b);

  // Colorful boulevard shopfronts across the avenue
  const shops = [
    [-14, 0xf59e0b, 0xef4444],
    [-7.5, 0xe2e8f0, 0x0284c7],
    [-1, 0xfde68a, 0xd97706],
    [5.8, 0xfed7aa, 0x16a34a],
    [12.5, 0xe0f2fe, 0x6366f1],
  ];
  const signs = [];
  shops.forEach(([sx, bodyHex, awningHex], idx) => {
    const { tower } = addTower(worldGroup, disposables, sx, -16, 5.2, 8.5 + (idx % 3) * 3.2, 4.0, bodyHex, 0xfef08a, null);
    const awGeo = new THREE.BoxGeometry(4.8, 0.55, 1.1);
    const awMat = makeGlowMaterial(awningHex, 0.9);
    disposables.push(awGeo, awMat);
    const awning = new THREE.Mesh(awGeo, awMat);
    awning.position.set(0, 2.8, 2.35);
    tower.add(awning);
    signs.push(awning);
  });

  // Warm boulevard trees between street & shops
  for (const tx of [-11, -4.5, 2.5, 9.2]) {
    addLowPolyTree(worldGroup, disposables, tx, -12.6, 0.85);
  }

  const updaters = [
    addTrafficCar(worldGroup, disposables, -8.8, 0, 0xf97316, 1, 6.2, 3, 28),
    addTrafficCar(worldGroup, disposables, -10.3, 0, 0x2563eb, -1, 5.8, 19, 28),
  ];

  const clouds = [
    addCloudCluster(worldGroup, disposables, -10, 18, -32, 1.5, 0xffedd5, 0.82),
    addCloudCluster(worldGroup, disposables, 14, 16, -30, 1.4, 0xfde68a, 0.78),
  ];

  return (t) => {
    updaters.forEach((fn) => fn(t));
    signs.forEach((s, i) => {
      s.material.opacity = 0.78 + 0.18 * Math.sin(t * 2.0 + i * 1.4);
    });
    clouds.forEach((c, i) => {
      c.position.x = ((c.position.x + 0.006 * (i + 1) + 32) % 64) - 32;
    });
  };
}

const BIOME_BUILDERS = Object.freeze({
  downtown_metro_night: buildDowntownMetroNight,
  cyber_megacity_grid: buildCyberMegacityGrid,
  red_underworld_rooftop: buildRedUnderworldRooftop,
  financial_district_plaza: buildFinancialDistrictPlaza,
  suburban_neighborhood_day: buildSuburbanNeighborhoodDay,
  bustling_city_boulevard: buildBustlingCityBoulevard,
});

export function attachWorldBackdrop(miniSet, setId, options = {}) {
  const biome = resolveWorldBiome(setId, options.shotUiType);
  if (!biome || !miniSet || !miniSet.group) return miniSet;
  const builder = BIOME_BUILDERS[biome];
  if (!builder) return miniSet;

  const worldGroup = new THREE.Group();
  worldGroup.name = `world_backdrop_${biome}`;
  const disposables = [];
  const worldUpdate = builder(worldGroup, disposables, options.theme || null);
  miniSet.group.add(worldGroup);

  // Extend fog so the sprawling skyline stays vivid with atmospheric depth instead of cutting off at 20u
  const fogHex = miniSet.fog && miniSet.fog.color ? miniSet.fog.color.getHex() : miniSet.background;
  miniSet.fog = new THREE.Fog(fogHex, 24, 76);
  miniSet.worldBiome = biome;

  const prevUpdate = typeof miniSet.update === "function" ? miniSet.update : null;
  miniSet.update = (t) => {
    if (prevUpdate) prevUpdate(t);
    if (worldUpdate) worldUpdate(t);
  };

  const prevDispose = typeof miniSet.dispose === "function" ? miniSet.dispose : null;
  miniSet.dispose = () => {
    if (prevDispose) prevDispose();
    for (const item of disposables) {
      if (item && typeof item.dispose === "function") item.dispose();
    }
  };

  return miniSet;
}
