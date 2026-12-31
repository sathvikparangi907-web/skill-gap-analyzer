// Everything around the bridge: sky, sea of fog, headland, city and birds.
import * as THREE from './vendor/three.js';

export const DECK = 7; // height of the road

export const mix = (a, b, t) => a + (b - a) * t;
export const smooth = (a, b, x) => {
  const t = Math.min(Math.max((x - a) / (b - a), 0), 1);
  return t * t * (3 - 2 * t);
};
const random = seed => () => { // the same scenery on every visit
  seed = seed + 0x6D2B79F5 | 0;
  let t = Math.imul(seed ^ seed >>> 15, 1 | seed);
  t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
  return ((t ^ t >>> 14) >>> 0) / 4294967296;
};

// --- Time of day -----------------------------------------------------------
// -0.5 is night, 0 is before dawn, 1 is sunrise. Progress moves it, so the sky brightens as the bridge fills.

const HOURS = [
  { zenith: '#030920', mid: '#0b2358', horizon: '#3d5fa8', shade: '#101f4a', lit: '#3a4c86', sun: '#ff6a2e',
    sunPower: .5, skyPower: .8, night: 1, height: -.2 },
  { zenith: '#06123a', mid: '#1c4d8f', horizon: '#ff8a4a', shade: '#1f4379', lit: '#8f86ad', sun: '#ff6a2e',
    sunPower: 1.5, skyPower: .85, night: 1, height: -.03 },
  { zenith: '#0f3c8c', mid: '#4a80c4', horizon: '#ff9a4d', shade: '#3f69a8', lit: '#ffb688', sun: '#ff8a3c',
    sunPower: 3.4, skyPower: 1.05, night: .5, height: .055 },
  { zenith: '#0f5cb8', mid: '#5fa8e6', horizon: '#ffbe62', shade: '#6d9bd0', lit: '#ffe9c4', sun: '#ffb75a',
    sunPower: 4.8, skyPower: 1.2, night: .05, height: .15 },
];
const COLOURS = ['zenith', 'mid', 'horizon', 'shade', 'lit', 'sun'];
const NUMBERS = ['sunPower', 'skyPower', 'night', 'height'];
for (const hour of HOURS) for (const key of COLOURS) hour[key] = new THREE.Color(hour[key]);

// Shader values shared by every material, so one change of hour reaches the whole scene.
export const air = {
  ...Object.fromEntries(COLOURS.map(key => [key, { value: new THREE.Color() }])),
  sunDir: { value: new THREE.Vector3() }, night: { value: 1 }, time: { value: 0 },
  noise: { value: null }, haze: { value: new THREE.Color() }, sea: { value: new THREE.Color() },
};

export function setHour(day) {
  const at = day * 2 + 1, i = Math.min(Math.floor(at), HOURS.length - 2), a = HOURS[i], b = HOURS[i + 1], t = at - i;
  for (const key of COLOURS) air[key].value.lerpColors(a[key], b[key], t);
  const now = Object.fromEntries(NUMBERS.map(key => [key, mix(a[key], b[key], t)]));
  air.night.value = now.night;
  air.sunDir.value.set(1, now.height, -.34).normalize();
  air.sea.value.lerpColors(air.shade.value, air.lit.value, .38);
  air.haze.value.lerpColors(air.mid.value, air.horizon.value, .34);
  return now;
}

// --- Shaders ---------------------------------------------------------------

const SKY = `
  uniform vec3 zenith, mid, horizon, sun, sunDir;
  vec3 skyColour(vec3 d) {
    float up = max(d.y, 0.);
    float toward = pow(max(dot(normalize(d.xz + 1e-5), normalize(sunDir.xz)) * .5 + .5, 0.), 1.8);
    vec3 low = mix(mid, horizon, .1 + .9 * toward);
    vec3 c = mix(low, mid, smoothstep(0., .07 + .2 * toward, up));
    c = mix(c, zenith, smoothstep(.05, .62, up));
    float s = max(dot(d, sunDir), 0.);
    return c + sun * (pow(s, 6.) * .2 + pow(s, 48.) * .45);
  }`;

// Solid things sink into the fog as they get lower, and fade into the haze with distance.
Object.assign(THREE.ShaderChunk, {
  fog_pars_vertex: '#ifdef USE_FOG\n varying float vFogDepth; varying float vFogHeight;\n#endif',
  fog_vertex: `#ifdef USE_FOG
    vFogDepth = -mvPosition.z; vFogHeight = (inverse(viewMatrix) * mvPosition).y;
    #endif`,
  fog_pars_fragment: `#ifdef USE_FOG
    uniform vec3 fogColor; uniform float fogDensity; uniform vec3 haze, sea;
    varying float vFogDepth; varying float vFogHeight;
    #endif`,
  fog_fragment: `#ifdef USE_FOG
    gl_FragColor.rgb = mix(gl_FragColor.rgb, sea, smoothstep(4.6, .2, vFogHeight));
    gl_FragColor.rgb = mix(gl_FragColor.rgb, haze, 1. - exp(-fogDensity * fogDensity * vFogDepth * vFogDepth));
    #endif`,
});
export function foggy(material) {
  material.onBeforeCompile = shader => { shader.uniforms.haze = air.haze; shader.uniforms.sea = air.sea; };
  return material;
}

// Soft repeating noise, drawn once on the graphics card, then reused by the sky and the fog.
export function bakeNoise(renderer) {
  const target = new THREE.WebGLRenderTarget(512, 512, {
    type: THREE.HalfFloatType, wrapS: THREE.RepeatWrapping, wrapT: THREE.RepeatWrapping,
    minFilter: THREE.LinearMipmapLinearFilter, generateMipmaps: true, depthBuffer: false,
  });
  const material = new THREE.ShaderMaterial({
    vertexShader: 'varying vec2 vUv; void main() { vUv = uv; gl_Position = vec4(position.xy, 0., 1.); }',
    fragmentShader: `
      varying vec2 vUv;
      vec2 hash(vec2 p) {
        vec3 q = fract(vec3(p.xyx) * vec3(.1031, .1030, .0973)); q += dot(q, q.yzx + 33.33);
        return fract((q.xx + q.yz) * q.zy) * 2. - 1.;
      }
      float ripple(vec2 p, float period) {
        vec2 i = floor(p), f = fract(p), u = f * f * f * (f * (f * 6. - 15.) + 10.);
        vec2 e = vec2(0., 1.);
        return mix(mix(dot(hash(mod(i, period)), f), dot(hash(mod(i + e.yx, period)), f - e.yx), u.x),
                   mix(dot(hash(mod(i + e.xy, period)), f - e.xy), dot(hash(mod(i + e.yy, period)), f - e.yy), u.x), u.y);
      }
      void main() {
        float soft = 0., puffy = 0., size = .5, period = 4.;
        for (int k = 0; k < 6; k++) {
          float n = ripple(vUv * period, period);
          soft += n * size; puffy += abs(n) * size; size *= .5; period *= 2.;
        }
        gl_FragColor = vec4(clamp(puffy * 2.1, 0., 1.), clamp(soft * 1.1 + .5, 0., 1.), 0., 1.);
      }`,
  });
  const quad = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), material);
  quad.frustumCulled = false;
  renderer.setRenderTarget(target);
  renderer.render(new THREE.Scene().add(quad), new THREE.Camera());
  renderer.setRenderTarget(null);
  quad.geometry.dispose();
  material.dispose();
  air.noise.value = target.texture;
}

// --- Sky -------------------------------------------------------------------

export function createSky() {
  const sky = new THREE.Mesh(new THREE.SphereGeometry(900, 48, 32), new THREE.ShaderMaterial({
    side: THREE.BackSide, depthWrite: false, uniforms: air,
    vertexShader: 'varying vec3 vDir; void main() { vDir = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.); }',
    fragmentShader: `${SKY}
      varying vec3 vDir;
      uniform vec3 sea, lit; uniform sampler2D noise; uniform float night, time;
      float star(vec2 p) {
        vec2 i = floor(p); vec3 q = fract(vec3(i.xyx) * vec3(.1031, .1030, .0973)); q += dot(q, q.yzx + 33.33);
        vec2 r = fract((q.xx + q.yz) * q.zy);
        return step(.965, r.x) * smoothstep(.16, 0., length(fract(p) - .5 - (r - .5) * .6)) * (.4 + r.y);
      }
      void main() {
        vec3 d = normalize(vDir);
        vec3 c = skyColour(d);
        if (d.y > 0.) {
          float toward = max(dot(d, sunDir) * .5 + .5, 0.);
          vec2 p = d.xz / (d.y + .16);
          float streaks = texture2D(noise, p * vec2(.05, .13) + time * .0005).g * .62
                        + texture2D(noise, p * vec2(.13, .31) - time * .0008).g * .42;
          float cloud = smoothstep(.5, .8, streaks) * smoothstep(.015, .16, d.y) * (1. - smoothstep(.45, .95, d.y));
          vec3 glow = mix(mid * .8, horizon + sun * .35, pow(toward, 2.2));
          c = mix(c, glow, cloud * (.3 + .45 * toward));
          vec2 dome = vec2(atan(d.z, d.x) * 46., d.y * 84.);
          c += vec3(.8, .9, 1.) * star(dome) * night * night * night * smoothstep(.16, .5, d.y) * (1. - cloud) * 1.4;
          c += sun * smoothstep(.99935, .99975, dot(d, sunDir)) * 7.;
        } else {
          c = mix(c, sea, smoothstep(0., -.25, d.y));
        }
        gl_FragColor = vec4(c, 1.);
      }`,
  }));
  sky.renderOrder = 2; // last of the solid things: most of it is behind them
  return sky;
}

// --- Sea of fog ------------------------------------------------------------

export function createFog() {
  const group = new THREE.Group();
  const sea = new THREE.Mesh(new THREE.PlaneGeometry(1100, 1100, 260, 260).rotateX(-Math.PI / 2), new THREE.ShaderMaterial({
    uniforms: air,
    vertexShader: `
      uniform sampler2D noise; uniform float time;
      varying vec3 vWorld;
      float swell(vec2 p) {
        return texture2D(noise, p * .0052 + time * vec2(.0011, .0004)).r * .7
             + texture2D(noise, p * .0143 + time * vec2(-.0009, .0016)).r * .3;
      }
      void main() {
        vec4 w = modelMatrix * vec4(position, 1.);
        w.y += (swell(w.xz) - .42) * 6.5;
        vWorld = w.xyz;
        gl_Position = projectionMatrix * viewMatrix * w;
      }`,
    fragmentShader: `${SKY}
      uniform sampler2D noise; uniform float time; uniform vec3 shade, lit;
      varying vec3 vWorld;
      float swell(vec2 p) {
        return texture2D(noise, p * .0052 + time * vec2(.0011, .0004)).r * .62
             + texture2D(noise, p * .0143 + time * vec2(-.0009, .0016)).r * .28
             + texture2D(noise, p * .047 + time * vec2(.003, .001)).r * .12 + texture2D(noise, p * .13).r * .05;
      }
      void main() {
        vec2 p = vWorld.xz;
        float h = swell(p), hx = swell(p + vec2(1.6, 0.)), hz = swell(p + vec2(0., 1.6));
        vec3 n = normalize(vec3((h - hx) * 9., 1., (h - hz) * 9.));
        float light = dot(n, normalize(sunDir + vec3(0., .42, 0.))) * .5 + .5;
        vec3 c = mix(shade, lit, smoothstep(.42, 1., light * .72 + h * .5));
        vec3 d = normalize(vWorld - cameraPosition);
        c += sun * pow(max(dot(normalize(vec3(d.x, 0., d.z)), normalize(vec3(sunDir.x, 0., sunDir.z))), 0.), 14.) * .3 * light;
        float far = 1. - exp(-pow(length(p - cameraPosition.xz) / 250., 2.2));
        gl_FragColor = vec4(mix(c, skyColour(normalize(vec3(d.x, .012, d.z))), far), 1.);
      }`,
  }));
  sea.renderOrder = 1; // after solid things, so what they cover isn't drawn twice
  group.add(sea);

  // Loose banks that drift past the towers.
  const rand = random(11), count = 26, spots = new Float32Array(count * 4);
  for (let i = 0; i < count; i++) {
    spots.set([(rand() - .5) * 200, .5 + rand() * 2.5, (rand() - .62) * 70, 9 + rand() * 13], i * 4);
  }
  const quad = new THREE.PlaneGeometry(2, 2), banks = new THREE.InstancedBufferGeometry();
  banks.index = quad.index;
  banks.setAttribute('position', quad.attributes.position);
  banks.setAttribute('spot', new THREE.InstancedBufferAttribute(spots, 4));
  banks.instanceCount = count;
  const drift = new THREE.Mesh(banks, new THREE.ShaderMaterial({
    uniforms: air, transparent: true, depthWrite: false,
    vertexShader: `
      attribute vec4 spot; uniform float time; varying vec2 vUv; varying float vFade, vSeed, vHeight;
      void main() {
        vec3 c = spot.xyz; c.x = mod(c.x + time * .8 + 100., 200.) - 100.;
        vec4 mv = viewMatrix * vec4(c, 1.);
        mv.xy += position.xy * vec2(spot.w * 1.9, spot.w * .42);
        vUv = position.xy; vSeed = spot.z;
        vFade = smoothstep(8., 34., -mv.z) * smoothstep(100., 78., abs(c.x));
        vHeight = (inverse(viewMatrix) * mv).y;
        gl_Position = projectionMatrix * mv;
      }`,
    fragmentShader: `
      uniform sampler2D noise; uniform vec3 shade, lit; uniform float time; varying vec2 vUv; varying float vFade, vSeed, vHeight;
      void main() {
        float n = texture2D(noise, vUv * vec2(.17, .06) + vSeed * .13 + time * .002).g;
        float edge = smoothstep(1., .1, length(vUv));
        gl_FragColor = vec4(mix(shade, lit, .55 + vUv.y * .3), edge * smoothstep(.32, .75, n + edge * .16) * vFade * .55 * smoothstep(${DECK - 1.7}, ${DECK - 4.6}, vHeight));
      }`,
  }));
  drift.frustumCulled = false;
  drift.renderOrder = 3;
  group.add(drift);
  return group;
}

// --- Headland: where you start ----------------------------------------------

const cell = (x, z) => { const s = Math.sin(x * 127.1 + z * 311.7) * 43758.5453; return s - Math.floor(s); };
function bumps(x, z) {
  const i = Math.floor(x), k = Math.floor(z), u = smooth(0, 1, x - i), v = smooth(0, 1, z - k);
  return mix(mix(cell(i, k), cell(i + 1, k), u), mix(cell(i, k + 1), cell(i + 1, k + 1), u), v);
}
const hills = (x, z) => bumps(x, z) * .56 + bumps(x * 2.1 + 7, z * 2.1) * .28 + bumps(x * 4.3, z * 4.3 + 3) * .16;

export function land(x, z) {
  const edge = -50 + 9 * (hills(z * .09, 3) - .5) - Math.abs(z) * .16;
  const hill = DECK - 3 + 21 * hills(x * .035 + 5, z * .035 + 2) * smooth(2, 46, Math.abs(z));
  const top = mix(hill, DECK - .35, 1 - smooth(3.6, 9, Math.abs(z)));
  return mix(-10, top, smooth(-3, 6, edge - x));
}

export function createHeadland() {
  const group = new THREE.Group(), rand = random(4);
  const ground = new THREE.PlaneGeometry(130, 210, 104, 168).rotateX(-Math.PI / 2).translate(-108, 0, 0);
  const at = ground.attributes.position, colours = new Float32Array(at.count * 3), colour = new THREE.Color();
  const grass = [new THREE.Color('#33502f'), new THREE.Color('#6d7a3c')], rock = new THREE.Color('#6b4a3a');
  for (let i = 0; i < at.count; i++) {
    const x = at.getX(i) + (rand() - .5) * .7, z = at.getZ(i) + (rand() - .5) * .7, y = land(x, z);
    at.setXYZ(i, x, y, z);
    const slope = Math.hypot(land(x + .8, z) - y, land(x, z + .8) - y) / .8;
    colour.lerpColors(...grass, rand() * .7 + .1).lerp(rock, smooth(.55, 1.3, slope + rand() * .2)).toArray(colours, i * 3);
  }
  ground.setAttribute('color', new THREE.BufferAttribute(colours, 3));
  group.add(new THREE.Mesh(ground, foggy(new THREE.MeshStandardMaterial({ vertexColors: true, flatShading: true, roughness: 1 }))));

  const tree = THREE.mergeGeometries([
    new THREE.ConeGeometry(1.15, 2.4, 7).translate(0, 1.5, 0), new THREE.ConeGeometry(.85, 2.1, 7).translate(.08, 2.7, 0),
    new THREE.ConeGeometry(.5, 1.7, 7).translate(0, 3.9, .05)]);
  const trees = new THREE.InstancedMesh(tree, foggy(new THREE.MeshStandardMaterial({ color: '#24402f', flatShading: true, roughness: 1 })), 170);
  const place = new THREE.Object3D();
  for (let i = 0; i < trees.count;) {
    const x = -54 - rand() * 90, z = (rand() - .5) * 150, y = land(x, z);
    if (Math.abs(z) < 7 || y < DECK - 1 || bumps(x * .12, z * .12) < .42) { if (rand() < .002) i++; continue; }
    place.position.set(x, y - .4, z);
    place.scale.setScalar(.55 + rand() * .75);
    place.rotation.set((rand() - .5) * .12, rand() * 6, (rand() - .5) * .12);
    place.updateMatrix();
    trees.setMatrixAt(i++, place.matrix);
  }
  group.add(trees);
  return group;
}

// --- City: where the job is --------------------------------------------------

export function createCity() {
  const rand = random(29), blocks = [];
  for (let x = 66; x < 168; x += 4.1) {
    for (let z = -84; z < 52; z += 4.1) {
      if (Math.abs(z) < 5 && x < 84) continue; // the road comes in here
      const downtown = Math.exp(-(((x - 104) / 26) ** 2) - ((z + 16) / 27) ** 2);
      const height = 3 + rand() * 5 + 34 * downtown * (.3 + rand() * .8);
      if (rand() < .16) continue;
      blocks.push([x + (rand() - .5) * 1.6, z + (rand() - .5) * 1.6, 1.7 + rand() * 1.7, height, 1.7 + rand() * 1.7]);
      if (height > 18 && rand() < .55) { // step back near the top, like a proper skyscraper
        const [px, pz, w, h, d] = blocks.at(-1);
        blocks.push([px, pz, w * .62, h + 3 + rand() * 4, d * .62]);
        if (rand() < .5) blocks.push([px, pz, .16, h + 10 + rand() * 5, .16]);
      }
    }
  }
  const material = new THREE.MeshStandardMaterial({ color: '#33466a', roughness: .75, metalness: .1 });
  material.onBeforeCompile = shader => {
    Object.assign(shader.uniforms, { haze: air.haze, sea: air.sea, night: air.night });
    shader.vertexShader = shader.vertexShader
      .replace('#include <common>', '#include <common>\nvarying vec3 vSpot, vFace; varying float vSeed;')
      .replace('#include <begin_vertex>', `#include <begin_vertex>
        vSpot = position * vec3(length(instanceMatrix[0].xyz), length(instanceMatrix[1].xyz), length(instanceMatrix[2].xyz));
        vFace = normal; vSeed = instanceMatrix[3].x * .37 + instanceMatrix[3].z * 1.71;`);
    shader.fragmentShader = shader.fragmentShader
      .replace('#include <common>', '#include <common>\nuniform float night; varying vec3 vSpot, vFace; varying float vSeed;')
      .replace('#include <emissivemap_fragment>', `
        vec2 wall = (abs(vFace.x) > .5 ? vSpot.zy : vSpot.xy) / vec2(.44, .62);
        vec2 pane = fract(wall);
        float r = fract(sin(dot(floor(wall), vec2(12.98, 78.23)) + vSeed) * 43758.55);
        float window = step(.2, pane.x) * step(pane.x, .8) * step(.28, pane.y) * step(pane.y, .8) * (1. - abs(vFace.y));
        totalEmissiveRadiance += mix(vec3(1., .5, .16), vec3(1., .78, .48), fract(r * 7.)) * window * step(.66, r) * night * (.35 + fract(r * 13.)) * 1.1;`);
  };
  const city = new THREE.InstancedMesh(new THREE.BoxGeometry(1, 1, 1).translate(0, .5, 0), material, blocks.length);
  const place = new THREE.Object3D();
  blocks.forEach(([x, z, w, h, d], i) => {
    place.position.set(x, -4, z);
    place.scale.set(w, h + 6, d);
    place.updateMatrix();
    city.setMatrixAt(i, place.matrix);
  });
  city.frustumCulled = false;
  return city;
}

// --- Birds -------------------------------------------------------------------

export function createBirds() {
  const wings = new THREE.BufferGeometry();
  wings.setAttribute('position', new THREE.Float32BufferAttribute([0, 0, .35, 1.1, 0, -.15, 0, 0, -.25, 0, 0, .35, 0, 0, -.25, -1.1, 0, -.15], 3));
  const material = new THREE.MeshBasicMaterial({ color: '#0b1a38', side: THREE.DoubleSide });
  material.onBeforeCompile = shader => {
    Object.assign(shader.uniforms, { haze: air.haze, sea: air.sea, time: air.time });
    shader.vertexShader = shader.vertexShader.replace('#include <common>', '#include <common>\nuniform float time;')
      .replace('#include <begin_vertex>', `#include <begin_vertex>
        transformed.y += abs(position.x) * sin(time * 8. + float(gl_InstanceID) * 1.9) * .6;`);
  };
  const birds = new THREE.InstancedMesh(wings, material, 16), place = new THREE.Object3D();
  birds.frustumCulled = false;
  birds.userData.update = time => {
    for (let i = 0; i < birds.count; i++) {
      const turn = time * .09 + (i % 5) * .035 + i * .012, wide = 34 + (i % 4) * 3;
      place.position.set(8 + Math.cos(turn) * wide * 1.5, 30 + (i % 3) * 1.6 + Math.sin(turn * 2 + i) * 1.5, -18 + Math.sin(turn) * wide * .6 + (i % 2) * 3);
      place.rotation.set(0, -turn, .25, 'YXZ');
      place.scale.setScalar(.62);
      place.updateMatrix();
      birds.setMatrixAt(i, place.matrix);
    }
    birds.instanceMatrix.needsUpdate = true;
  };
  return birds;
}
