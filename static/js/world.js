// The 3D scene. An unfinished suspension bridge runs from you to the job. Each skill the job needs is a
// stretch of road, split into one piece per level: pieces you have are in place, and the rest are outlines.
// The city at the far end has a tower for every job, where you search for one.
import * as THREE from './vendor/three.js';
import { DECK, air, bakeNoise, createBirds, createCity, createFog, createHeadland, createSky, foggy, mix, setHour, smooth } from './scenery.js';

const TOWER = 30, TOP = 27, ANCHOR = 55; // tower position and height, and where the cables meet the ground
const SPAN = 28.4;                       // skills fill the road from -SPAN to SPAN
const CABLE = 2.9;                       // cables run this far either side of the middle of the road
const LEVELS = ['Beginner', 'Intermediate', 'Advanced'];
const PLAN = [new THREE.Color('#b5d3ff'), new THREE.Color('#0b4bc4')]; // outlines of missing pieces, by night and by day
const PAINT = '#ff5a1c', ROAD = '#262f3f', LINE = '#ffd9a0';

// --- Building parts ----------------------------------------------------------

function box(sx, sy, sz, x, y, z, colour = PAINT, turn = null) {
  const shape = new THREE.BoxGeometry(sx, sy, sz);
  if (turn) shape.applyMatrix4(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(...turn)));
  shape.translate(x, y, z);
  const { r, g, b } = new THREE.Color(colour), paint = new Float32Array(shape.attributes.position.count * 3);
  for (let i = 0; i < paint.length; i += 3) paint.set([r, g, b], i);
  shape.setAttribute('color', new THREE.BufferAttribute(paint, 3));
  return shape;
}

function roadShape(width) {
  const parts = [box(width, .24, 4.7, 0, -.12, 0, ROAD), box(width * .55, .02, .12, 0, .012, 0, LINE)];
  const bays = Math.max(1, Math.round(width / 1.35)), bay = width / bays, brace = Math.hypot(bay, 1.2), lean = Math.atan2(1.2, bay);
  for (const z of [-2.55, 2.55]) {
    parts.push(box(width, .2, .22, 0, -.1, z), box(width, .16, .2, 0, -1.4, z), box(width, .06, .06, 0, .66, z));
    for (let i = 0; i <= bays; i++) {
      const x = -width / 2 + i * bay, inside = x - Math.sign(x) * .06;
      parts.push(box(.11, 1.3, .13, inside, -.75, z), box(.06, .7, .06, inside, .32, z));
      if (i < bays) parts.push(box(brace, .1, .1, x + bay / 2, -.75, z, PAINT, [0, 0, i % 2 ? lean : -lean]));
    }
  }
  for (let i = 0; i < bays; i++) parts.push(box(.14, .16, 5.1, -width / 2 + (i + .5) * bay, -1.4, 0));
  return THREE.mergeGeometries(parts);
}

function frameShape(width) { // the outline of a piece that isn't there yet
  const bar = .13, parts = [];
  for (const y of [0, -1.45]) {
    for (const z of [-2.6, 2.6]) parts.push(box(width, bar, bar, 0, y, z));
    for (const x of [-1, 1]) parts.push(box(bar, bar, 5.2, x * (width - bar) / 2, y, 0));
  }
  for (const x of [-1, 1]) for (const z of [-2.6, 2.6]) parts.push(box(bar, 1.45, bar, x * (width - bar) / 2, -.725, z));
  return THREE.mergeGeometries(parts);
}

function towerShape() {
  const parts = [], leg = 3.75;
  for (const z of [-leg, leg]) {
    for (const [from, to, along, across] of [[-8, 9, 2.3, 1.9], [9, 15, 1.95, 1.65], [15, 21, 1.6, 1.4], [21, TOP, 1.3, 1.2]]) {
      const tall = to - from, y = (from + to) / 2;
      parts.push(box(along, tall, across, 0, y, z));
      for (const side of [-1, 1]) {
        parts.push(box(along * .5, tall - .5, .14, 0, y, z + side * across / 2));
        parts.push(box(.14, tall - .5, across * .5, side * along / 2, y, z));
      }
    }
    parts.push(box(1.6, .5, 1.5, 0, TOP + .15, z), box(1.1, .5, 1, 0, TOP + .6, z));
  }
  for (const [y, tall, along] of [[12.4, 1.7, 1.2], [17.2, 1.5, 1.05], [21.9, 1.35, .9], [26, 1.4, .8]]) {
    parts.push(box(along, tall, leg * 2 - 1.2, 0, y, 0));
    for (let z = -2.6; z < 2.7; z += .65) parts.push(box(along + .22, tall * .72, .16, 0, y, z));
  }
  for (const turn of [.86, -.86]) parts.push(box(.7, 9, .55, 0, 1.6, 0, PAINT, [turn, 0, 0]));
  return THREE.mergeGeometries(parts);
}

function cableHeight(x) {
  const a = Math.abs(x);
  if (a <= TOWER) return DECK + 2 + (TOP + .7 - DECK - 2) * (a / TOWER) ** 2;
  const t = (a - TOWER) / (ANCHOR - TOWER);
  return mix(TOP + .7, DECK + .2, t) - 6 * t * (1 - t);
}

// --- The world ---------------------------------------------------------------

export function createWorld(canvas, labels, onPick) {
  let still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const renderer = new THREE.WebGLRenderer({ canvas, powerPreference: 'high-performance' }); // throws without WebGL
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  bakeNoise(renderer);

  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(34, 1, .5, 2400);
  scene.fog = new THREE.FogExp2('#fff', .0042);
  const sky = createSky(), birds = createBirds();
  const sun = new THREE.DirectionalLight(), fill = new THREE.DirectionalLight('#9dc0ff', 1), dome = new THREE.HemisphereLight();
  fill.position.set(-.35, .5, 1);
  const city = createCity();
  scene.add(sky, createFog(), createHeadland(), city, birds, sun, fill, dome);

  const paint = foggy(new THREE.MeshStandardMaterial({ vertexColors: true, roughness: .46, metalness: .12 }));
  const glow = (colour, power) => new THREE.MeshBasicMaterial({ color: new THREE.Color(colour).multiplyScalar(power) });

  // Towers, side roads, cables and hangers: always there, like the job itself.
  const fixed = [];
  for (const x of [-TOWER, TOWER]) fixed.push(towerShape().translate(x, 0, 0));
  for (const x of [-ANCHOR + 11.3, ANCHOR - 11.3]) fixed.push(roadShape(25.6).translate(x, DECK, 0));
  for (let x = 66; x < 100; x += 11) fixed.push(roadShape(11).translate(x - 4.5, DECK, 0), box(1.6, 14, 3.4, x - 4.5, -1.2, 0));
  fixed.push(box(64, .24, 4.7, -87, DECK - .12, 0, ROAD));
  for (let x = -ANCHOR + 2; x < ANCHOR; x += 1.72) {
    if (Math.abs(Math.abs(x) - TOWER) < 1.4) continue;
    const tall = cableHeight(x) - DECK;
    if (tall > .4) for (const z of [-CABLE, CABLE]) fixed.push(box(.07, tall, .07, x, DECK + tall / 2, z));
  }
  const line = Array.from({ length: 141 }, (_, i) => mix(-ANCHOR, ANCHOR, i / 140));
  for (const z of [-CABLE, CABLE]) {
    const cable = new THREE.TubeGeometry(new THREE.CatmullRomCurve3(line.map(x => new THREE.Vector3(x, cableHeight(x), z))), 280, .21, 8);
    const colour = new THREE.Color(PAINT), all = new Float32Array(cable.attributes.position.count * 3);
    for (let i = 0; i < all.length; i += 3) colour.toArray(all, i);
    fixed.push(cable.setAttribute('color', new THREE.BufferAttribute(all, 3)));
  }
  scene.add(new THREE.Mesh(THREE.mergeGeometries(fixed), paint));

  const beacons = new THREE.InstancedMesh(new THREE.SphereGeometry(.24, 12, 8), glow('#ff2a12', 5), 4);
  [[-1, -1], [-1, 1], [1, -1], [1, 1]].forEach(([x, z], i) =>
    beacons.setMatrixAt(i, new THREE.Matrix4().makeTranslation(x * TOWER, TOP + 1.15, z * 3.75)));
  scene.add(beacons);

  // Lights strung along the cables. A pulse runs through them when a piece locks in.
  const pulse = { x: { value: 0 }, age: { value: 9 } }, zoom = { value: 1 };
  const bulbs = new THREE.BufferGeometry(), spots = [], seeds = [];
  for (let x = -ANCHOR + 1; x < ANCHOR; x += .8) for (const z of [-CABLE, CABLE]) { spots.push(x, cableHeight(x) + .3, z); seeds.push((x * 7.31 + z) % 1); }
  bulbs.setAttribute('position', new THREE.Float32BufferAttribute(spots, 3));
  bulbs.setAttribute('seed', new THREE.Float32BufferAttribute(seeds, 1));
  scene.add(new THREE.Points(bulbs, new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, blending: THREE.AdditiveBlending,
    uniforms: { night: air.night, time: air.time, zoom, pulseX: pulse.x, pulseAge: pulse.age },
    vertexShader: `
      attribute float seed; uniform float night, time, zoom, pulseX, pulseAge; varying float vPower;
      void main() {
        vec4 mv = modelViewMatrix * vec4(position, 1.);
        float wave = exp(-pow((abs(position.x - pulseX) - pulseAge * 30.) / 3., 2.)) * exp(-pulseAge * .9);
        vPower = night * (.55 + .45 * sin(time * (1.2 + seed) + seed * 50.)) + wave * 5.;
        gl_PointSize = max(zoom * (.42 + wave * .7) / -mv.z, 1.5);
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: `
      varying float vPower;
      void main() {
        float a = smoothstep(.5, 0., length(gl_PointCoord - .5));
        gl_FragColor = vec4(vec3(1., .74, .42) * vPower * a * a * 2.2, a);
      }`,
  })));

  // You: a small light that waits at the first gap.
  const you = new THREE.Mesh(new THREE.SphereGeometry(.42, 24, 16), glow('#ffd28a', 4)), lamp = new THREE.PointLight('#ffb35c', 90, 22);
  const halo = document.createElement('canvas');
  halo.width = halo.height = 128;
  const ink = halo.getContext('2d'), fade = ink.createRadialGradient(64, 64, 0, 64, 64, 64);
  [[0, 'rgb(255 226 170)'], [.12, 'rgb(255 190 104 / .75)'], [.4, 'rgb(255 140 50 / .2)'], [1, 'rgb(255 120 30 / 0)']].forEach(stop => fade.addColorStop(...stop));
  ink.fillStyle = fade;
  ink.fillRect(0, 0, 128, 128);
  const shine = new THREE.Sprite(new THREE.SpriteMaterial({ map: new THREE.CanvasTexture(halo), blending: THREE.AdditiveBlending, depthWrite: false, fog: false }));
  shine.scale.setScalar(7);
  you.add(lamp, shine);
  you.position.set(-ANCHOR, DECK + 1.5, 0);
  const flash = new THREE.PointLight('#ffc070', 0, 26);
  scene.add(you, flash);

  // Lanterns that rise from the fog when the whole bridge is built.
  const lanterns = new THREE.BufferGeometry(), party = { value: 99 };
  lanterns.setAttribute('position', new THREE.Float32BufferAttribute(Array.from({ length: 480 }, (_, i) =>
    [(Math.sin(i * 12.99) * .5) * 120, -Math.abs(Math.sin(i * 4.1)) * 26, Math.sin(i * 78.2) * 34][i % 3]), 3));
  const lights = new THREE.Points(lanterns, new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, uniforms: { age: party, zoom },
    vertexShader: `
      uniform float age, zoom; varying float vPower;
      void main() {
        vec3 p = position; p.y += age * (3.2 + fract(position.x) * 1.8); p.x += sin(age * .5 + position.z) * 1.6;
        vec4 mv = modelViewMatrix * vec4(p, 1.);
        vPower = smoothstep(1., 5., p.y) * smoothstep(15., 9., age);
        gl_PointSize = zoom * min(2.4 / -mv.z, .03); gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: `
      varying float vPower;
      void main() {
        float r = length(gl_PointCoord - .5) * 2., core = smoothstep(.55, .4, r);
        gl_FragColor = vec4(mix(vec3(1., .3, .04), vec3(1.9, .62, .12), core), max(core, pow(max(1. - r, 0.), 2.) * .7) * vPower);
      }`,
  }));
  lights.frustumCulled = false;
  scene.add(lights);

  // --- Pieces of road

  const outline = foggy(new THREE.MeshBasicMaterial()); // solid, so bars that cross don't look brighter where they overlap
  const pane = foggy(new THREE.MeshBasicMaterial({ color: '#8fb8ff', transparent: true, opacity: .16, depthWrite: false }));
  const hotOutline = glow('#ffb040', 2.6);
  const hotPane = new THREE.MeshBasicMaterial({ color: '#ff9a3c', transparent: true, opacity: .4, depthWrite: false });
  const strip = glow('#ff9a3c', 2.2);
  const rope = foggy(new THREE.MeshBasicMaterial({ color: '#ffd9a0' }));
  const shapes = new Map();
  const shapesFor = width => {
    const key = width.toFixed(3);
    if (!shapes.has(key)) {
      shapes.set(key, {
        road: roadShape(width), frame: frameShape(width),
        strip: THREE.mergeGeometries([-1, 1].map(z => box(width, .09, .09, 0, .1, z * 2.68))),
        pane: new THREE.BoxGeometry(width, 1.45, 5.2).translate(0, -.725, 0),
        ropes: THREE.mergeGeometries([-1, 1].flatMap(x => [-1, 1].map(z => box(.05, 1, .05, x * width * .38, .5, z * 2.4)))),
        hit: new THREE.BoxGeometry(width, 3.4, 6).translate(0, -.4, 0),
      });
    }
    return shapes.get(key);
  };

  const FLOOR = -17; // out of sight, under the fog
  let pieces = [], falling = [], tags = new Map(), plan = '', hovered = null, focused = null;

  function addPiece(skill, level, x, width) {
    const shape = shapesFor(width), group = new THREE.Group();
    const road = new THREE.Mesh(shape.road, paint).add(new THREE.Mesh(shape.strip, strip)), ropes = new THREE.Mesh(shape.ropes, rope);
    const frame = new THREE.Mesh(shape.frame, outline), glass = new THREE.Mesh(shape.pane, pane), hit = new THREE.Mesh(shape.hit);
    hit.visible = false; // still found by the raycaster
    group.position.set(x, DECK, 0);
    group.add(road, ropes, frame, glass, hit);
    scene.add(group);
    const piece = { skill, level, x, width, group, road, ropes, frame, glass, hit, state: 'gap', y: FLOOR, speed: 0, wait: 0, seed: x * 3.7, set: false };
    hit.userData = piece;
    pieces.push(piece);
  }

  function lay(skills) {
    const next = skills.map(s => `${s.skill}:${s.need}`).join('|');
    if (next === plan) return;
    plan = next;
    for (const p of pieces) { p.state = 'gap'; p.wait = Math.random() * .25; p.group.remove(p.frame, p.glass, p.hit); }
    falling.push(...pieces);
    pieces = [];
    hovered = null;
    for (const tag of tags.values()) tag.remove();
    tags = new Map();
    const joint = .8, slim = .16, each = (2 * SPAN - joint * (skills.length - 1)) / skills.length;
    skills.forEach((s, i) => {
      const width = (each - slim * (s.need - 1)) / s.need, start = -SPAN + i * (each + joint);
      for (let level = 1; level <= s.need; level++) addPiece(s.skill, level, start + (level - 1) * (width + slim) + width / 2, width);
      const tag = document.createElement('div');
      tag.className = 'tag';
      tag.textContent = s.skill;
      labels.append(tag);
      tags.set(s.skill, Object.assign(tag, { from: start, to: start + each }));
    });
  }

  function want(piece, state, wait = 0) {
    if (piece.state === state) return;
    piece.wait = piece.y <= FLOOR || state === 'gap' ? wait : 0;
    piece.state = state;
    piece.set = false;
  }

  const sway = piece => Math.min(Math.abs(piece.y) / 5, 1);
  function movePiece(p, dt, time) {
    if ((p.wait -= dt) > 0) return;
    if (p.state === 'gap') {
      if (p.y > FLOOR) { p.speed -= 30 * dt; p.y = Math.max(p.y + p.speed * dt, FLOOR); }
      if (p.y <= FLOOR) p.speed = 0;
    } else {
      const goal = p.state === 'built' ? 0 : -3.3 + Math.sin(time * .9 + p.seed) * .25;
      p.speed += ((goal - p.y) * 17 - p.speed * 6.4) * dt;
      p.y += p.speed * dt;
      if (p.state === 'built' && !p.set && Math.abs(p.y) < .12) {
        p.set = true;
        pulse.x.value = p.x; pulse.age.value = 0;
        flash.position.set(p.x, DECK + 1.6, 0); flash.intensity = 260;
      }
    }
    p.road.position.y = p.y;
    p.road.rotation.set(Math.sin(time * 1.3 + p.seed) * .05 * sway(p), 0, Math.sin(time * 1.7 + p.seed) * .035 * sway(p));
    p.road.visible = p.y > FLOOR + .5;
    p.ropes.visible = p.road.visible && p.state !== 'gap' && p.y < -.3;
    p.ropes.position.y = p.y;
    p.ropes.scale.y = Math.max(-p.y, .01);
    p.frame.visible = p.glass.visible = p.state !== 'built' || p.y < -.6;
    const hot = p === hovered || (focused && p.skill === focused.skill && p.level <= focused.level && p.state !== 'built');
    p.frame.material = hot ? hotOutline : outline;
    p.glass.material = hot ? hotPane : pane;
  }

  // --- Jobs: a tower in the city for each. A beam of light stands over the ones a search finds.

  const HUB = new THREE.Vector3(84, 31, -15), AHEAD = new THREE.Vector3(.9, 0, -.436); // the jobs view looks along AHEAD at HUB
  const beamShape = new THREE.CylinderGeometry(5.5, .9, 130, 32, 1, true).translate(0, 65, 0);
  const beamLight = new THREE.ShaderMaterial({
    transparent: true, depthWrite: false, side: THREE.DoubleSide, blending: THREE.AdditiveBlending, uniforms: { power: { value: 0 } },
    vertexShader: `
      varying float vUp; varying vec3 vFace, vEye;
      void main() { vec4 mv = modelViewMatrix * vec4(position, 1.); vUp = uv.y; vFace = normalMatrix * normal; vEye = -mv.xyz; gl_Position = projectionMatrix * mv; }`,
    fragmentShader: `
      uniform float power; varying float vUp; varying vec3 vFace, vEye;
      void main() { gl_FragColor = vec4(vec3(1., .7, .34) * pow(abs(dot(normalize(vFace), normalize(vEye))), 2.) * pow(1. - vUp, 1.8) * power, 1.); }`,
  });
  const cap = new THREE.MeshBasicMaterial(), CAPS = [new THREE.Color('#9cc4ff'), new THREE.Color('#ffc46e').multiplyScalar(3.2)];
  const part = new THREE.Object3D(), tint = new THREE.Color();
  let places = [], blocks = null, tops = new THREE.InstancedMesh(city.geometry, cap, 1), pointed = '';
  tops.setColorAt(0, CAPS[0]);
  for (const part of [tops, new THREE.Mesh(beamShape, beamLight)]) scene.add(Object.assign(part, { visible: false })); // prepared at the start, so the flight here is smooth
  const BLOCKS = 3; // a body, a narrower top and a mast that carries the name

  function raise(jobs) {
    if (jobs.map(j => j.name).join('|') !== places.map(p => p.name).join('|')) {
      for (const p of places) { p.tag.remove(); scene.remove(p.beam); }
      scene.remove(blocks, tops);
      blocks = new THREE.InstancedMesh(city.geometry, city.material, jobs.length * BLOCKS);
      tops = new THREE.InstancedMesh(city.geometry, cap, jobs.length);
      blocks.frustumCulled = tops.frustumCulled = false;
      blocks.boundingSphere = new THREE.Sphere(HUB, 200); // for the raycaster, as the towers grow
      scene.add(blocks, tops);
      places = jobs.map(({ name }, i) => {
        const row = i % 3, dx = row * 9 - 14, slope = mix(-.52, .52, (i + .5) / jobs.length); // how far left or right it appears
        const z = HUB.z + (slope * (110 + AHEAD.x * dx) + AHEAD.z * dx) / (AHEAD.x - AHEAD.z * slope);
        const tag = Object.assign(document.createElement('div'), { className: 'tag place', textContent: name });
        tag.dataset.job = name;
        const beam = new THREE.Mesh(beamShape, beamLight.clone());
        labels.append(tag);
        scene.add(beam);
        return { name, tag, beam, x: Math.abs(z) < 7 ? 90 : HUB.x + dx, z, // the road runs in at z = 0
          tall: 28 + row * 9, up: 0, wait: .5 + i * .07, power: 0, half: 0 };
      });
    }
    places.forEach((p, i) => { p.lit = jobs[i].lit; });
  }

  function block(mesh, i, x, y, z, w, h) {
    part.position.set(x, y, z);
    part.scale.set(w, Math.max(h, .01), w);
    part.updateMatrix();
    mesh.setMatrixAt(i, part.matrix);
  }

  function moveJobs(dt, time) {
    const open = state?.view === 'jobs', found = places.some(p => p.lit), crowd = [];
    places.forEach((p, i) => {
      if (open && (p.wait -= dt) < 0) p.up += (1 - p.up) * (1 - Math.exp(-dt * 3.2));
      p.want = !open ? 0 : p.name === pointed ? 1 : p.lit;
      p.power += (p.want - p.power) * (1 - Math.exp(-dt * 4));
      p.top = -4 + (p.tall + 4) * p.up;
      block(blocks, i * BLOCKS, p.x, -4, p.z, 6, p.top - 1);
      block(blocks, i * BLOCKS + 1, p.x, -4, p.z, 3.8, p.top + 4);
      block(blocks, i * BLOCKS + 2, p.x, p.top, p.z, .28, 2.6 * p.up);
      block(tops, i, p.x, p.top - .1, p.z, 4, .5 * p.up);
      tops.setColorAt(i, tint.lerpColors(...CAPS, p.power));
      p.beam.visible = p.power > .01;
      p.beam.material.uniforms.power.value = p.power * .9;
      p.beam.position.set(p.x, p.top, p.z);
      p.beam.rotation.set(Math.sin(time * .5 + i * 2) * .07, 0, Math.cos(time * .4 + i) * .07);
    });
    if (places.length) blocks.instanceMatrix.needsUpdate = tops.instanceMatrix.needsUpdate = tops.instanceColor.needsUpdate = true;
    for (const p of [...places].sort((a, b) => b.want - a.want)) { // where labels would overlap, the best match keeps its place
      pin(p.tag, p.x, p.top + 2.5, p.z, open && p.up > .5, p.half, crowd);
      p.tag.classList.toggle('hot', p.want > 0);
      p.tag.classList.toggle('dim', found && !p.want);
    }
  }

  // --- Camera

  const eye = new THREE.Vector3(-108, 40, 62), look = new THREE.Vector3(0, 12, 0), eyeSpeed = new THREE.Vector3(), lookSpeed = new THREE.Vector3();
  const goalEye = new THREE.Vector3(), goalLook = new THREE.Vector3(), spot = new THREE.Vector3();
  const swing = { yaw: 0, pitch: 0, goalYaw: 0, goalPitch: 0 }, pointer = { x: 0, y: 0, dx: 0, dy: 0 }, pad = { x: 0, y: 0, goalX: 0, goalY: 0, scale: 14 };
  let width = 1, height = 1, wide = true, state = null, progress = 0, day = .05, goalDay = .05, hour = setHour(day), litAt = -1, covered = [];

  const path = (...points) => new THREE.CatmullRomCurve3(points.map(p => new THREE.Vector3(...p)));
  const STORY = { // the home page's flight along the bridge as you scroll
    eye: path([-74, 19.5, 30], [-29, 12.5, 25], [3, 12.5, 25], [22, 4.6, 19], [-58, 21, 24]),
    look: path([-4, 12.5, -6], [-9, 7, 0], [7, 7.5, 0], [2, 9.5, 0], [22, 13.5, -5]),
  };
  const VIEWS = {
    courses: [[-30, 14, 34], [-4, 8.5, 0]], skills: [[-60, 15, 27], [-24, 13, 0]], progress: [[47, 18, 38], [-3, 8.5, 0]],
    account: [[-52, 11.5, 17], [-24, 17, -4]], error: [[-20, 34, 60], [10, 8, 0]],
  };

  function aim() {
    if (!state) return;
    const back = height / (2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)) * pad.scale); // for the views that fit a space
    covered = [...document.querySelectorAll('main .panel:not([hidden]), .pitch > *, .jobs')].map(p => p.getBoundingClientRect());
    if (state.view === 'home') {
      STORY.eye.getPoint(progress, goalEye); STORY.look.getPoint(progress, goalLook);
      if (!wide) pad.goalY = height * mix(-.09, .12, smooth(0, .15, progress)); // below the headline, then above each story
      if (!wide) goalEye.sub(goalLook).multiplyScalar(1.35).add(goalLook);
    } else if (state.view === 'bridge') {
      const near = focused && tags.get(focused.skill), x = near ? (near.from + near.to) / 2 : 0;
      if (wide) {
        goalEye.set(-back * .2, 13 + back * .07, back * .98); goalLook.set(0, 10.5, 0);
      } else if (near) { goalEye.set(x - 19, 17, 37); goalLook.set(x, 7.5, 0); } // a small screen follows the skill being set
      else { goalEye.set(-84, 31, 34); goalLook.set(-4, 9, 0); }
    } else if (state.view === 'jobs') {
      const best = places.find(p => p.lit === 1);
      goalLook.copy(HUB);
      if (best) goalLook.lerp(spot.set(best.x, HUB.y, best.z), wide ? .4 : .9); // turn towards what was searched for
      goalEye.copy(goalLook).addScaledVector(AHEAD, -back).y += back * .15;
      for (const p of places) p.half = p.tag.offsetWidth / 2;
    } else {
      const [from, to] = VIEWS[state.view] ?? VIEWS.error;
      goalEye.set(...from); goalLook.set(...to);
      const target = focused && pieces.find(p => p.skill === focused.skill && p.level === focused.level);
      if (target && state.view === 'courses') { goalEye.x += target.x * .8 + 8; goalLook.x = target.x * .85; }
      if (!wide) goalEye.sub(goalLook).multiplyScalar(1.5).add(goalLook);
    }
  }

  function resize() {
    width = innerWidth; height = innerHeight; wide = width > 900;
    camera.aspect = width / height;
    camera.fov = wide ? 34 : 50;
    renderer.setSize(width, height, false);
    composer.setSize(width, height);
    zoom.value = height * renderer.getPixelRatio() / (2 * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2)));
    fit();
  }
  function fit() { // centre the scene in the space the page's panels leave clear
    const main = document.querySelector('main'), panel = main.querySelector('[data-panel]'), next = main.querySelector('.next:not([hidden])');
    const left = panel ? panel.offsetLeft + panel.offsetWidth : 0, home = state?.view === 'home', head = document.querySelector('header').offsetHeight;
    const jobs = main.querySelector('.jobs'), floor = main.offsetTop + (jobs?.offsetTop ?? 0);
    pad.goalX = !wide ? 0 : home ? width * .13 : left / 2;
    const roof = head + (jobs ? 30 : 0); // room for the names over the tallest towers
    if (jobs) pad.scale = Math.min(width / (wide ? 124 : 62), Math.max(floor - roof, 90) / 42); // pixels per metre
    if (jobs || !wide) pad.goalY = (height - roof - floor) / 2;
    else if (next) { // the road and its labels sit above the panel in the corner
      pad.scale = Math.min((width - left) / 66, (next.offsetTop - 93) / 24); // pixels per metre
      pad.goalY = Math.max(height / 2 + pad.scale * 5.1 + 53 - next.offsetTop, 0);
    } else pad.goalY = 0;
    aim();
    wake();
  }

  // Critically damped spring: eases out of one view and into the next, however often it is redirected.
  function glide(at, speed, goal, time, dt) {
    const w = 2 / time, x = w * dt, k = 1 / (1 + x + .48 * x * x + .235 * x * x * x);
    for (const axis of ['x', 'y', 'z']) {
      const change = at[axis] - goal[axis], pull = (speed[axis] + w * change) * dt;
      speed[axis] = (speed[axis] - w * pull) * k;
      at[axis] = goal[axis] + (change + pull) * k;
    }
  }

  // --- Drawing

  const composer = new THREE.EffectComposer(renderer, new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType, samples: 2 }));
  const bloom = new THREE.UnrealBloomPass(new THREE.Vector2(256, 256), .42, .75, 1);
  const glowSize = bloom.setSize.bind(bloom);
  bloom.setSize = (w, h) => glowSize(w / 2, h / 2); // a glow is soft, so half the detail looks the same
  composer.addPass(new THREE.RenderPass(scene, camera));
  composer.addPass(bloom);
  composer.addPass(new THREE.OutputPass());
  const detail = ratio => { renderer.setPixelRatio(ratio); composer.setPixelRatio(ratio); };
  detail(Math.min(devicePixelRatio, 1.5));

  function light(dt) {
    day += (goalDay - day) * (1 - Math.exp(-dt * 1.1));
    if (Math.abs(day - litAt) < .004) return;
    hour = setHour(day);
    sun.position.copy(air.sunDir.value).setY(Math.max(air.sunDir.value.y, .1));
    sun.color.copy(air.sun.value); sun.intensity = hour.sunPower;
    fill.intensity = mix(1.5, 2.4, day);
    const light = smooth(.14, .36, day);
    outline.color.lerpColors(PLAN[0], PLAN[1], light); pane.color.copy(outline.color); pane.opacity = mix(.14, .24, light);
    outline.color.lerp(air.mid.value, .25);
    dome.color.copy(air.mid.value); dome.groundColor.copy(air.sea.value); dome.intensity = hour.skyPower * mix(2.3, 3.6, day);
    litAt = day;
  }

  const v = new THREE.Vector3();
  function pin(el, x, y, z, show, room = 24, crowd = null) { // room: half the label's width. crowd: labels it can't overlap
    v.set(x, y, z).project(camera);
    let px = (v.x + 1) / 2 * width;
    const py = (1 - v.y) / 2 * height;
    if (crowd && px > 0 && px < width) px = THREE.MathUtils.clamp(px, room + 9, width - room - 9); // slide in from the edge
    const on = show && v.z < 1 && px > room && px < width - room && Math.abs(v.y) < 1
      && !covered.some(r => px > r.left - 40 && px < r.right + 24 && py > r.top - 12 && py < r.bottom + 12)
      && !crowd?.some(c => Math.abs(px - c.px) < room + c.room + 6 && Math.abs(py - c.py) < 40);
    el.classList.toggle('on', on);
    if (on) crowd?.push({ px, py, room });
    if (on) el.style.transform = `translate(${px.toFixed(1)}px, ${py.toFixed(1)}px)`;
    return v.x;
  }

  const youTag = Object.assign(document.createElement('div'), { className: 'tag you' });
  const jobTag = Object.assign(document.createElement('div'), { className: 'tag job' });
  labels.append(youTag, jobTag);

  function step(dt, time) {
    light(dt);
    pulse.age.value += dt; party.value += dt;
    flash.intensity *= Math.exp(-dt * 5);
    pieces.forEach(p => movePiece(p, dt, time));
    falling = falling.filter(p => { movePiece(p, dt, time); if (p.y <= FLOOR && p.wait <= 0) scene.remove(p.group); else return true; });

    // Walk to the edge of the last piece with no gap before it, or right across if there are none.
    const first = pieces.find(p => !p.set);
    const reach = first ? Math.max(first.x - first.width / 2 - 1, -SPAN - 5.5) : 62;
    you.position.x += (reach - you.position.x) * (1 - Math.exp(-dt * (first ? 1.5 : .55)));
    you.position.y = DECK + 1.5 + Math.sin(time * 1.6) * .14;

    scene.fog.density += ((state?.view === 'bridge' ? .0014 : .0032) - scene.fog.density) * (1 - Math.exp(-dt * 2));
    glide(eye, eyeSpeed, goalEye, state?.view === 'home' && progress > 0 ? .32 : .62, dt);
    glide(look, lookSpeed, goalLook, state?.view === 'home' && progress > 0 ? .32 : .55, dt);
    const ease = 1 - Math.exp(-dt * 4);
    pointer.dx += (pointer.x - pointer.dx) * ease; pointer.dy += (pointer.y - pointer.dy) * ease;
    swing.yaw += (swing.goalYaw - swing.yaw) * ease; swing.pitch += (swing.goalPitch - swing.pitch) * ease;
    pad.x += (pad.goalX - pad.x) * ease; pad.y += (pad.goalY - pad.y) * ease;
    const arm = spot.copy(eye).sub(look), reachOut = arm.length();
    const yaw = Math.atan2(arm.x, arm.z) + swing.yaw + pointer.dx * .045;
    const pitch = THREE.MathUtils.clamp(Math.asin(arm.y / reachOut) + swing.pitch + pointer.dy * .02, -.12, 1.25);
    camera.position.set(Math.sin(yaw) * Math.cos(pitch), Math.sin(pitch), Math.cos(yaw) * Math.cos(pitch)).multiplyScalar(reachOut).add(look);
    camera.position.y = Math.max(camera.position.y, 3.6);
    camera.lookAt(look);
    camera.setViewOffset(width, height, -pad.x, pad.y, width, height);
    camera.updateMatrixWorld();
    sky.position.copy(camera.position);
    birds.userData.update(time);
    moveJobs(dt, time);

    const view = state?.view, named = wide && (view === 'bridge' || view === 'courses' || (view === 'home' && progress > .32 && progress < .66));
    for (const [skill, tag] of tags) {
      const middle = pin(tag, (tag.from + tag.to) / 2, DECK - 1.6, 2.6, named || (view === 'bridge' && focused?.skill === skill));
      const right = v.set(tag.to, DECK - 1.6, 2.6).project(camera).x;
      tag.style.maxWidth = `${Math.max(Math.abs(right - middle) * width - 6, 40).toFixed(0)}px`;
      const mine = pieces.filter(p => p.skill === skill);
      tag.classList.toggle('done', mine.every(p => p.set));
      tag.classList.toggle('hot', hovered?.skill === skill || (view === 'courses' && focused?.skill === skill));
    }
    pin(youTag, you.position.x, DECK + 2.7, 0, !['account', 'error', 'jobs'].includes(view));
    pin(jobTag, 88, 40, -14, view === 'home' ? progress < .25 || progress > .85 : !['progress', 'account', 'jobs'].includes(view), 95);
  }

  let clock = 0, before = 0, busy = true, started = false, frames = 0, spent = 0, slow = 0;
  function draw(now) {
    busy = false;
    if (state?.view === 'admin' || document.hidden) return;
    if (still) { // no motion: jump to the finished picture
      for (let i = 0; i < 400; i++) step(1 / 60, 12);
      composer.render();
      return;
    }
    const dt = Math.min((now - before) / 1000, .05);
    frames++; spent += Math.min(now - before, 1000); // a pause, such as another tab, counts as one slow frame
    before = now;
    clock += dt;
    air.time.value = clock;
    step(dt, clock);
    composer.render(dt);
    if (spent > 1500) {
      const average = spent / frames;
      slow = average > 21 ? slow + 1 : 0; // under 48 frames a second
      frames = spent = 0;
      if (slow === 2 || average > 150) { slow = 0; lighten(average); }
    }
    wake();
  }
  function lighten(average) { // too slow for this computer: draw fewer pixels, then only when something changes
    const ratio = renderer.getPixelRatio();
    if (ratio > 1 || (ratio > .7 && average > 24)) {
      detail(ratio > 1 && average < 60 ? 1 : .7);
      bloom.enabled = renderer.getPixelRatio() === 1;
      resize();
    } else if (average > 60) still = true;
  }
  function wake() { if (!busy) { busy = true; requestAnimationFrame(draw); } }
  function start() { // the graphics card prepares its programs in the background, so the page never waits for it
    started = true;
    light(0);
    renderer.setRenderTarget(composer.readBuffer); // where the scene is drawn, which the programs depend on
    const ready = renderer.compileAsync(scene, camera);
    renderer.setRenderTarget(null);
    ready.then(() => { busy = false; canvas.classList.add('on'); wake(); });
  }
  document.addEventListener('visibilitychange', wake);
  canvas.addEventListener('webglcontextrestored', () => { bakeNoise(renderer); wake(); }); // after a graphics driver reset
  addEventListener('resize', resize);

  // --- Pointer: look around, drag to turn, tap a piece

  const ray = new THREE.Raycaster(), at = new THREE.Vector2();
  let drag = null;
  function under(event, objects) {
    camera.updateMatrixWorld();
    at.set(event.clientX / width * 2 - 1, 1 - event.clientY / height * 2);
    ray.setFromCamera(at, camera);
    return ray.intersectObjects(objects)[0];
  }
  const pieceAt = event => state?.view === 'bridge' ? under(event, pieces.map(p => p.hit))?.object.userData ?? null : null;
  function jobAt(event) {
    const hit = state?.view === 'jobs' && blocks && under(event, [blocks]);
    return hit ? places[Math.floor(hit.instanceId / BLOCKS)] : null;
  }
  const tip = Object.assign(document.createElement('div'), { className: 'tip' });
  labels.append(tip);
  function hover(piece, event) {
    hovered = piece;
    canvas.style.cursor = piece ? 'pointer' : '';
    tip.classList.toggle('on', !!piece);
    if (piece) {
      tip.textContent = piece.state === 'built' ? `${piece.skill}, ${LEVELS[piece.level - 1]}. Tap to remove it.` : `Tap if you know ${piece.skill} at ${LEVELS[piece.level - 1]} level.`;
      tip.style.transform = `translate(${event.clientX}px, ${event.clientY}px)`;
    }
    if (still) wake();
  }
  addEventListener('pointermove', event => {
    pointer.x = event.clientX / width * 2 - 1; pointer.y = event.clientY / height * 2 - 1;
    if (drag) {
      drag.moved ||= Math.hypot(event.clientX - drag.x, event.clientY - drag.y) > 6;
      swing.goalYaw = THREE.MathUtils.clamp(drag.yaw - (event.clientX - drag.x) / width * 2.6, -1, 1);
      swing.goalPitch = THREE.MathUtils.clamp(drag.pitch + (event.clientY - drag.y) / height * 1.4, -.2, .75);
      if (drag.moved) hover(null);
      if (still) wake();
    } else {
      const free = event.target === canvas && event.pointerType !== 'touch', place = free && jobAt(event);
      hover(free ? pieceAt(event) : null, event);
      if (free && state?.view === 'jobs') { pointed = place?.name; canvas.style.cursor = place ? 'pointer' : ''; }
    }
  });
  canvas.addEventListener('pointerdown', event => {
    drag = { x: event.clientX, y: event.clientY, yaw: swing.goalYaw, pitch: swing.goalPitch, moved: false };
  });
  addEventListener('pointerup', event => {
    const tap = drag && !drag.moved && event.target === canvas, piece = tap && pieceAt(event), place = tap && jobAt(event);
    drag = null;
    if (place && place.tag.classList.contains('on')) place.tag.click();
    else if (tap) { pointed = place?.name; wake(); } // a tower whose name was hidden says it first, so nobody picks blindly
    if (piece) onPick(piece.skill, piece.state === 'built' ? piece.level - 1 : piece.level);
  });
  addEventListener('pointercancel', () => { drag = null; });

  // --- What the pages call

  // Build from both ends towards the middle, the way real ones go up.
  const fromEnds = () => [...pieces].sort((a, b) => Math.abs(b.x) - Math.abs(a.x) || a.x - b.x);
  const has = (piece, skill) => piece.level <= skill.have ? 'built' : piece.level <= skill.lifting ? 'lifting' : 'gap';

  function story(share) {
    progress = Math.min(Math.max(share, 0), 1);
    const order = fromEnds(), mine = Object.fromEntries(state.skills.map(s => [s.skill, s]));
    const start = state.mine ? order.filter(p => has(p, mine[p.skill]) === 'built') : order.slice(0, Math.round(order.length * .5));
    const rest = order.filter(p => !start.includes(p)), more = Math.round(rest.length * smooth(.12, .9, progress));
    start.forEach((p, i) => want(p, 'built', .5 + i * .13));
    rest.forEach((p, i) => want(p, i < more ? 'built' : 'gap'));
    goalDay = mix(state.mine ? .1 + state.score / 200 : .1, 1, progress ** 1.6);
    aim();
    wake();
  }

  return {
    story,
    focus(skill, level) { focused = skill ? { skill, level } : null; fit(); },
    destination(name) { pointed = name; wake(); },
    show(next) {
      const moved = state?.view !== next.view, wasDone = state?.mine && state.score === 100;
      state = next;
      if (moved) { focused = null; pointed = ''; swing.goalYaw = swing.goalPitch = 0; hover(null); }
      lay(state.skills);
      if (state.places?.length) raise(state.places);
      youTag.textContent = state.you || 'You';
      jobTag.textContent = state.role || 'The job you want';
      if (state.view === 'home') story(progress);
      else {
        progress = 0;
        const mine = Object.fromEntries(state.skills.map(s => [s.skill, s]));
        pieces.forEach((p, i) => want(p, has(p, mine[p.skill]), .3 + i * .09));
        goalDay = state.view === 'jobs' ? -.42 : .06 + .94 * state.score / 100; // searchlights need the dark
        if (state.mine && state.score === 100 && !wasDone) party.value = -1.2;
      }
      resize();
      if (!started) start();
    },
  };
}
