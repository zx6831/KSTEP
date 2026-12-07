/* Adapted from Duoasa/antigravity-quantum-pixel-picker (1cb2b011e7f53b6dda5a743e04615784bb2a5d48).
 * https://github.com/Duoasa/antigravity-quantum-pixel-picker
 * MIT License
 * 
 * Copyright (c) 2026 Duoasa
 * 
 * Permission is hereby granted, free of charge, to any person obtaining a copy
 * of this software and associated documentation files (the "Software"), to deal
 * in the Software without restriction, including without limitation the rights
 * to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
 * copies of the Software, and to permit persons to whom the Software is
 * furnished to do so, subject to the following conditions:
 * 
 * The above copyright notice and this permission notice shall be included in all
 * copies or substantial portions of the Software.
 * 
 * THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
 * IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
 * FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
 * AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
 * LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
 * OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
 * SOFTWARE.
 */
/**
 * Quantum Noise Background Renderer (WebGL2 + Canvas2D fallback)
 * Adapts QuotaView's quantum starlight lattice & FBM cloud shaders to Antigravity's
 * reasoning effort tiers (ascending spectral energy: White -> Cyan -> Blue -> Violet):
 *  - Off / Minimal / Low: Neutral silver-white compression-context mist & coherent grains
 *  - Medium: Balanced cyan (~485nm) quantum coherence & gentle drift
 *  - High: Accelerated electric cobalt-blue (~455nm) starlight transport flow
 *  - Extra / Ultra / Max: Linear quantum pulse bursts (zero snake-wave) with adjacent
 *    indigo -> blue-violet -> violet -> orchid -> magenta (~400nm) spectrum & boosted star-flash glints
 */
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module && typeof module.exports === 'object') {
    module.exports = api;
  }
  if (root && typeof root === 'object') {
    root.__agQuantumNoise = api;
  }
  if (typeof globalThis === 'object' && globalThis) {
    globalThis.__agQuantumNoise = api;
  }
})(typeof globalThis !== 'undefined' ? globalThis : typeof window !== 'undefined' ? window : this, function () {
  'use strict';

  // Exact lattice period matching shader's 4096-cell wrap at 2.35px spacing
  const DISPLACEMENT_PERIOD = 4096 * 2.35;

  // Effort-tier motion, cloud, pulse, sparkle & spectral color presets
  // weights: [exploration(unused/0 for non-snake), transport, compression, waiting]
  const EFFORT_PRESETS = Object.freeze({
    off: Object.freeze({
      weights: [0.0, 0.0, 0.35, 0.0],
      velocity: [-0.3, 0.0],
      rate: 0.28,
      visibility: 0.42,
      energy: 0.72,
      cloudAmount: 0.45,
      pulseStrength: 0.0,
      sparkleBoost: 0.0,
      spectralSpread: 0.0,
      deep: [0.44, 0.47, 0.52],
      mid: [0.72, 0.75, 0.80],
      highlight: [0.92, 0.94, 0.97],
      accentDark: '#9ca3af',
      accentLight: '#64748b',
    }),
    minimal: Object.freeze({
      weights: [0.0, 0.0, 0.82, 0.0],
      velocity: [-0.6, 0.0],
      rate: 0.72,
      visibility: 0.80,
      energy: 0.88,
      cloudAmount: 0.72,
      pulseStrength: 0.0,
      sparkleBoost: 0.04,
      spectralSpread: 0.0,
      deep: [0.54, 0.58, 0.64],
      mid: [0.84, 0.87, 0.92],
      highlight: [0.98, 0.99, 1.0],
      accentDark: '#d1d5db',
      accentLight: '#475569',
    }),
    // Low: Pure white + QuotaView compactingContext-style drifting cloud & compression grains
    low: Object.freeze({
      weights: [0.0, 0.0, 1.0, 0.0],
      velocity: [-0.85, 0.0],
      rate: 1.0,
      visibility: 0.96,
      energy: 0.98,
      cloudAmount: 0.90,
      pulseStrength: 0.0,
      sparkleBoost: 0.08,
      spectralSpread: 0.0,
      deep: [0.62, 0.65, 0.71],
      mid: [0.90, 0.92, 0.96],
      highlight: [1.0, 1.0, 1.0],
      accentDark: '#f3f4f6',
      accentLight: '#334155',
    }),
    // Medium: Preserved balanced cyan-teal quantum field
    medium: Object.freeze({
      weights: [0.16, 0.62, 0.68, 0.0],
      velocity: [-11.5, 0.0],
      rate: 1.18,
      visibility: 0.94,
      energy: 1.0,
      cloudAmount: 0.0,
      pulseStrength: 0.08,
      sparkleBoost: 0.14,
      spectralSpread: 0.0,
      deep: [0.06, 0.48, 0.46],
      mid: [0.16, 0.80, 0.72],
      highlight: [0.64, 0.97, 0.91],
      accentDark: '#2dd4bf',
      accentLight: '#0d9488',
    }),
    // High: Faster linear drift + crisp electric blue (~455nm) transport stream
    high: Object.freeze({
      weights: [0.0, 1.0, 0.36, 0.0],
      velocity: [-34.0, 0.0],
      rate: 1.95,
      visibility: 1.0,
      energy: 1.12,
      cloudAmount: 0.0,
      pulseStrength: 0.34,
      sparkleBoost: 0.32,
      spectralSpread: 0.0,
      deep: [0.09, 0.24, 0.74],
      mid: [0.22, 0.52, 0.99],
      highlight: [0.72, 0.88, 1.0],
      accentDark: '#60a5fa',
      accentLight: '#2563eb',
    }),
    // Extra / Ultra: Zero snake motion, strong quantum pulses, adjacent purple spectrum, intense star-flashes
    xhigh: Object.freeze({
      weights: [0.0, 0.95, 0.28, 0.0],
      velocity: [-40.0, 0.0],
      rate: 2.25,
      visibility: 1.0,
      energy: 1.18,
      cloudAmount: 0.0,
      pulseStrength: 0.92,
      sparkleBoost: 0.95,
      spectralSpread: 1.0,
      deep: [0.34, 0.18, 0.84],
      mid: [0.68, 0.34, 0.98],
      highlight: [0.95, 0.84, 1.0],
      accentDark: '#c084fc',
      accentLight: '#7c3aed',
    }),
    max: Object.freeze({
      weights: [0.0, 1.0, 0.34, 0.0],
      velocity: [-48.0, 0.0],
      rate: 2.55,
      visibility: 1.0,
      energy: 1.24,
      cloudAmount: 0.0,
      pulseStrength: 1.0,
      sparkleBoost: 1.15,
      spectralSpread: 1.0,
      deep: [0.42, 0.14, 0.86],
      mid: [0.80, 0.30, 0.98],
      highlight: [1.0, 0.86, 1.0],
      accentDark: '#e879f9',
      accentLight: '#9333ea',
    }),
  });

  function resolveEffortPreset(effortKey) {
    const key = String(effortKey || 'off').toLowerCase();
    if (key === 'ultra' || key === 'extra') return EFFORT_PRESETS.xhigh;
    return EFFORT_PRESETS[key] || EFFORT_PRESETS.low;
  }

  function getEffortAccentColor(effortKey, isDark) {
    const preset = resolveEffortPreset(effortKey);
    return isDark ? preset.accentDark : preset.accentLight;
  }

  const POSITION_PRESETS = ['low', 'medium', 'high', 'xhigh', 'max'].map(resolveEffortPreset);

  function samplePosition(position) {
    const offset = Math.max(0, Math.min(1, position)) * (POSITION_PRESETS.length - 1);
    const index = Math.min(Math.floor(offset), POSITION_PRESETS.length - 2);
    const t = offset - index;
    const mix = (a, b) => a + (b - a) * t;
    const from = POSITION_PRESETS[index], to = POSITION_PRESETS[index + 1];
    return Object.fromEntries(Object.keys(from).map(key => {
      const a = from[key], b = to[key];
      if (Array.isArray(a)) return [key, a.map((v, i) => mix(v, b[i]))];
      if (typeof a === 'number') return [key, mix(a, b)];
      const rgb = [1, 3, 5].map(i => Math.round(mix(parseInt(a.slice(i, i + 2), 16), parseInt(b.slice(i, i + 2), 16))));
      return [key, 'rgb(' + rgb.join(',') + ')'];
    }));
  }

  const KNOB_TAIL_PX = 60.0;

  function computeFrontFraction(index, count, effortKey, trackWidth, insetPx) {
    const w = typeof trackWidth === 'number' && trackWidth > 0 ? trackWidth : 272;
    const inset = typeof insetPx === 'number' && insetPx >= 0 ? insetPx : 14;
    const key = String(effortKey || '').toLowerCase();
    if (key === 'off' && count <= 1) return 0.16;
    if (count <= 1) return 0.5;
    const clampedIdx = Math.max(0, Math.min(count - 1, Number(index) || 0));
    const pct = clampedIdx / Math.max(1, count - 1);
    return computeFrontFromPct(pct, w, inset);
  }

  function computeFrontFromPct(pct, trackWidth, insetPx) {
    const w = typeof trackWidth === 'number' && trackWidth > 0 ? trackWidth : 272;
    const inset = typeof insetPx === 'number' && insetPx >= 0 ? insetPx : 14;
    const clamped = Math.max(0, Math.min(1, Number(pct) || 0));
    const knobCenterPx = inset + clamped * Math.max(1, w - inset * 2);
    return Math.max(0.02, Math.min(1.0, knobCenterPx / w));
  }

  /* ── WebGL2 Shaders (GLSL ES 3.00) ──────────────────────────────────────── */

  const VERT_SRC = `#version 300 es
precision highp float;
out vec2 vUv;
void main() {
  vec2 pos = gl_VertexID == 0 ? vec2(-1.0, -1.0) : (gl_VertexID == 1 ? vec2(3.0, -1.0) : vec2(-1.0, 3.0));
  vUv = pos * 0.5 + 0.5;
  gl_Position = vec4(pos, 0.0, 1.0);
}`;

  const FRAG_SRC = `#version 300 es
precision highp float;
precision highp int;

in vec2 vUv;
out vec4 fragColor;

uniform vec2 uResolution;
uniform float uFront;
uniform float uEnergy;
uniform float uCloudAmount;
uniform float uPulseStrength;
uniform float uSparkleBoost;
uniform float uSpectralSpread;
uniform float uIsLight;
uniform vec4 uWeights;   // exploration, transport, compression, waiting
uniform vec4 uClock;     // disp.x, disp.y, phase, visibility
uniform vec3 uBg;
uniform vec3 uDeep;
uniform vec3 uMid;
uniform vec3 uHighlight;

float qHash(vec2 p0) {
  uvec2 p = uvec2(ivec2(floor(p0 * 16.0)));
  uint h = p.x * 0x9e3779b9u ^ p.y * 0x85ebca6bu;
  h ^= h >> 16u;
  h *= 0x7feb352du;
  h ^= h >> 15u;
  h *= 0x846ca68bu;
  h ^= h >> 16u;
  return float(h >> 8u) * (1.0 / 16777216.0);
}

float qValueNoise(vec2 p) {
  vec2 cell = floor(p);
  vec2 f = fract(p);
  vec2 w = f * f * (3.0 - 2.0 * f);
  return mix(
    mix(qHash(cell), qHash(cell + vec2(1.0, 0.0)), w.x),
    mix(qHash(cell + vec2(0.0, 1.0)), qHash(cell + vec2(1.0, 1.0)), w.x),
    w.y
  );
}

// 4-octave FBM cloud mist (matching QuotaView's compactingContext smoke cloud)
float qFBM(vec2 p0) {
  float value = 0.0;
  float amp = 0.5;
  vec2 p = p0;
  for (int i = 0; i < 4; ++i) {
    value += amp * qValueNoise(p);
    p = p * 2.03 + 11.7;
    amp *= 0.5;
  }
  return value;
}

float qPulseCenter(float phase, float speed, float offset) {
  float cycle = fract(phase * speed + offset);
  float eased = cycle * cycle * cycle * (cycle * (cycle * 6.0 - 15.0) + 10.0);
  return mix(-0.24, 1.24, eased);
}

float qTransportPulse(vec2 pixel, vec2 resolution, float front, float phase) {
  float pos = pixel.x / max(resolution.x * front, 1.0);
  float h = pixel.y / max(resolution.y, 1.0);
  float bend = 0.060 * sin(h * 7.0 + phase * 0.6) + 0.030 * sin(h * 19.0 - phase * 0.35);
  float width = 0.085 + 0.025 * sin(h * 11.0 + phase * 0.4);
  float cycle = fract(phase * 0.24);
  float gate = smoothstep(0.04, 0.16, cycle) * (1.0 - smoothstep(0.84, 0.96, cycle));
  return exp(-0.5 * pow((pos - qPulseCenter(phase, 0.24, 0.0) - bend) / width, 2.0)) * gate;
}

// Linear, non-snaking quantum energy pulse wavefronts + localized quantum bursts for Ultra/Max
float qQuantumPulseField(vec2 pixel, vec2 resolution, float front, float phase, vec2 cell) {
  float pos = pixel.x / max(resolution.x * front, 1.0);
  float y = pixel.y / max(resolution.y, 1.0);

  // Two staggered sharp linear pulse fronts sweeping across the quantum lattice
  float c1 = qPulseCenter(phase, 0.31, 0.0);
  float c2 = qPulseCenter(phase, 0.31, 0.52);
  float jitter1 = (qHash(vec2(floor(y * 14.0), floor(phase * 0.31))) - 0.5) * 0.035;
  float jitter2 = (qHash(vec2(floor(y * 18.0) + 41.0, floor(phase * 0.31 + 0.52))) - 0.5) * 0.035;

  float w1 = exp(-0.5 * pow((pos - c1 - jitter1) / 0.058, 2.0));
  float w2 = exp(-0.5 * pow((pos - c2 - jitter2) / 0.046, 2.0)) * 0.85;

  // Standing quantum-beat resonance across cell neighborhoods (pulsing in place, not snaking)
  float nodeSeed = qHash(floor(cell / 5.0) + 509.0);
  float beat = pow(0.5 + 0.5 * sin(phase * 4.4 + nodeSeed * 6.2831853), 4.0);
  return clamp(max(w1, w2) + beat * 0.42, 0.0, 1.45);
}

// Adjacent spectral palette around purple: Cobalt-Indigo -> Blue-Violet -> Violet -> Amethyst -> Orchid -> Rose-Magenta
vec3 qPurpleSpectrum(float t) {
  float s = fract(t);
  vec3 c0 = vec3(0.32, 0.34, 0.96); // Indigo-blue
  vec3 c1 = vec3(0.49, 0.32, 0.98); // Electric blue-violet
  vec3 c2 = vec3(0.66, 0.30, 0.98); // Core violet
  vec3 c3 = vec3(0.84, 0.28, 0.95); // Orchid purple
  vec3 c4 = vec3(0.95, 0.30, 0.68); // Magenta-rose edge
  if (s < 0.25) return mix(c0, c1, s * 4.0);
  if (s < 0.50) return mix(c1, c2, (s - 0.25) * 4.0);
  if (s < 0.75) return mix(c2, c3, (s - 0.50) * 4.0);
  return mix(c3, c4, (s - 0.75) * 4.0);
}

float qFrontCoverage(vec2 pixel, vec2 resolution, float front) {
  if (front <= 0.0) return 0.0;
  float y = pixel.y / max(resolution.y, 1.0);
  // front is the normalized knob center X; keep a constant pixel tail past the knob across Low / Med / High
  float knobX = front * resolution.x;
  float tailPx = 60.0;
  float wavePx = 8.0 * (0.5 + 0.35 * sin(y * 7.0) + 0.15 * sin(y * 19.0));
  float startPx = max(0.0, knobX - 8.0);
  float edgePx = knobX + tailPx - wavePx;
  float cov = 1.0 - smoothstep(startPx, edgePx, pixel.x);
  return mix(cov, 1.0, smoothstep(resolution.x - 20.0, resolution.x - 10.0, knobX));
}

float qCompressionCoherence(vec2 pixel, float phase) {
  vec2 grid = pixel / 33.6;
  vec2 cell = floor(grid);
  vec2 f = fract(grid);
  vec2 blend = f * f * (3.0 - 2.0 * f);
  float val = 0.0;
  for (int row = 0; row < 2; ++row) {
    for (int col = 0; col < 2; ++col) {
      vec2 nb = cell + vec2(float(col), float(row));
      float seed = qHash(nb + 263.0);
      float org = 0.5 + 0.5 * sin(phase * 3.2 + seed * 6.2831853);
      float w = (col == 0 ? 1.0 - blend.x : blend.x) * (row == 0 ? 1.0 - blend.y : blend.y);
      val += org * w;
    }
  }
  return val;
}

vec3 qCompressionClusters(vec2 pixel, float phase) {
  float org = qCompressionCoherence(pixel, phase);
  vec2 cell = floor(pixel / 2.35);
  vec2 jitter = vec2(qHash(cell + 47.0), qHash(cell + 83.0)) - 0.5;
  vec2 flow = jitter * (0.22 * 2.35 * 0.49) * org;
  return vec3(flow, smoothstep(0.30, 0.88, org));
}

float qGrain(vec2 point, out vec2 cell, out float seed) {
  vec2 coord = point / 2.35;
  cell = floor(coord);
  cell -= floor(cell / 4096.0) * 4096.0;
  seed = qHash(cell + 31.0);
  vec2 jitter = vec2(qHash(cell + 47.0), qHash(cell + 83.0)) - 0.5;
  vec2 local = fract(coord) - 0.5 - jitter * 0.22;
  float radius = mix(0.17, 0.31, seed);
  float dist = length(local);
  float microDrop = 1.0 - smoothstep(radius, radius + 0.10, dist);
  float microBloom = exp(-max(dist - radius, 0.0) * 12.0);
  float occ = step(1.0 - 0.88, qHash(cell + 151.0));
  return (microDrop + microBloom * 0.08) * occ;
}

vec4 sampleQuantum(vec2 pixel, float phase) {
  vec4 mode = uWeights;
  vec3 clusters = qCompressionClusters(pixel, phase);
  vec2 point = pixel + uClock.xy + mode.z * clusters.xy;
  // Only apply gentle wave when exploration > 0 (Medium); Ultra/High keep pure linear motion (mode.x == 0)
  point.x += mode.x * sin(pixel.y * 0.044 + phase * 1.2) * 3.2 + mode.z * sin(pixel.y * 0.037 + phase * 1.6) * 0.28;
  point.y += mode.x * sin(pixel.x * 0.023 + phase * 1.5) * 2.6 + mode.z * sin(pixel.x * 0.028 - phase * 1.8) * 0.28;

  vec2 cell;
  float seed;
  float particle = qGrain(point, cell, seed);
  float activation = qFrontCoverage(pixel, uResolution, uFront);
  float activeSpan = min(1.0, uFront + 60.0 / max(uResolution.x, 1.0));
  float packet = qTransportPulse(pixel, uResolution, activeSpan, phase);
  float qPulse = qQuantumPulseField(pixel, uResolution, activeSpan, phase, cell);
  float resting = max(0.0, 1.0 - dot(mode, vec4(1.0)));

  // Base twinkle + enhanced pinpoint star-flash scintillation
  float twinkleRate = mix(2.4, 4.2, qHash(cell + 197.0));
  float wave = 0.5 + 0.5 * sin(phase * twinkleRate + seed * 6.2831853);
  float sparkle = min((0.22 + wave * 0.62 + pow(wave, 5.0) * 0.16) * 1.10, 1.0);

  // High-order crisp star flash (星闪) for Ultra/Max (and subtly on High)
  float flashSeed = qHash(cell + 613.0);
  float flashRate = mix(3.8, 7.6, flashSeed);
  float flashWave = 0.5 + 0.5 * sin(phase * flashRate + flashSeed * 6.2831853 + seed * 3.14159);
  float flashGate = step(0.58, qHash(cell + 733.0));
  float starFlash = pow(flashWave, 9.0) * flashGate * (0.75 + 0.95 * qPulse) * uSparkleBoost;

  float threshold = qHash(cell + 347.0) * 0.60;
  float dissolve = smoothstep(threshold, threshold + 0.40, activation);

  float thinking = sparkle;
  float working = sparkle * (0.82 + 0.48 * packet + 0.90 * qPulse * uPulseStrength);
  float compacting = sparkle * (0.62 + 1.85 * pow(clusters.z, 2.0));
  float waiting = sparkle;

  float intensity = resting * 0.70 + mode.x * thinking + mode.y * working + mode.z * compacting + mode.w * waiting;
  float density = clamp((particle * intensity + particle * starFlash * 1.35) * dissolve * pow(max(activation, 0.0), 0.55) * uClock.w, 0.0, 1.0);

  // QuotaView FBM white compression cloud/mist layer (active on Low / Minimal / Off)
  float cloudDensity = 0.0;
  if (uCloudAmount > 0.01) {
    vec2 uv = pixel / max(uResolution, vec2(1.0));
    float aspect = uResolution.x / max(uResolution.y, 1.0);
    vec2 sp = vec2(uv.x * aspect * 1.35 - phase * 0.16, uv.y * 2.1 + phase * 0.045);
    float warp = qFBM(sp * 1.65);
    float fbm = qFBM(sp + vec2(warp * 1.15, -warp * 0.55));
    float wisps = smoothstep(0.28, 0.76, fbm * 0.72 + warp * 0.28);
    float cloudPulse = 0.86 + 0.14 * sin(phase * 1.7 + warp * 6.2831853);
    cloudDensity = wisps * cloudPulse * activation * uCloudAmount;
  }

  // Base chromatic transfer curve
  vec3 tint = mix(uMid, uHighlight, 0.26);
  // Inject adjacent purple spectral colors per particle & pulse phase for Ultra/Max
  if (uSpectralSpread > 0.01) {
    float xRatio = pixel.x / max(uResolution.x, 1.0);
    float specCoord = xRatio * 0.55 + seed * 0.34 + qPulse * 0.24 - phase * 0.045;
    vec3 specCol = qPurpleSpectrum(specCoord);
    tint = mix(tint, specCol, uSpectralSpread * 0.88);
  }

  tint /= max(max(tint.r, max(tint.g, tint.b)), 0.001);
  float minC = min(tint.r, min(tint.g, tint.b));
  float chromatic = smoothstep(0.12, 0.45, 1.0 - minC);
  float neutral = minC * 0.85 * chromatic;
  tint = max((tint - neutral) / max(1.0 - neutral, 0.001), vec3(0.0));
  float luma = dot(tint, vec3(0.2126, 0.7152, 0.0722));
  float targetLuma = mix(0.57, 0.44, uIsLight);
  tint = luma < targetLuma
    ? mix(tint, vec3(1.0), (targetLuma - luma) / max(1.0 - luma, 0.001))
    : tint * targetLuma / max(luma, 0.001);
  tint = pow(tint, vec3(mix(1.0, 1.42, chromatic)));

  float light = pow(max(density, 0.0), 0.78) * smoothstep(0.03, 0.18, density);
  float exposure = mix(1.48, 1.76, chromatic) * uEnergy;

  // Star-flash core color (crisp bright white-tinted spectral core)
  vec3 flashColor = mix(tint, vec3(1.0), 0.72);
  float flashGlow = particle * starFlash * dissolve * activation * uClock.w;

  float washCov = activation * uClock.w;
  vec3 outColor;
  if (uIsLight > 0.5) {
    vec3 cloudTint = mix(uDeep, uMid, 0.35);
    vec3 wash = mix(uBg, mix(uDeep, uMid, 0.5), washCov * 0.12 + cloudDensity * 0.22);
    vec3 starTint = mix(uDeep, tint, 0.58);
    outColor = mix(wash, starTint, clamp(light * 0.84 * uEnergy, 0.0, 0.88));
    outColor = mix(outColor, cloudTint, cloudDensity * 0.12);
    outColor += flashColor * flashGlow * 0.45;
  } else {
    vec3 cloudGlow = mix(uDeep, uHighlight, 0.48) * cloudDensity * 0.28;
    vec3 pulseAmbient = tint * qPulse * uPulseStrength * activation * 0.11;
    vec3 wash = uBg + uDeep * washCov * 0.20 + cloudGlow + pulseAmbient;
    outColor = wash + tint * light * exposure + flashColor * flashGlow * 1.45;
  }

  outColor += (qHash(pixel) - 0.5) * 0.011;
  return vec4(clamp(outColor, 0.0, 1.0), 1.0);
}

void main() {
  vec2 res = max(uResolution, vec2(1.0));
  vec2 pixel = floor(vec2(vUv.x, 1.0 - vUv.y) * res) + 0.5;
  float phase = uClock.z;
  vec4 cur = sampleQuantum(pixel, phase);
  if (phase > 248.0) {
    float blend = smoothstep(248.0, 256.0, phase);
    cur = mix(cur, sampleQuantum(pixel, phase - 256.0), blend);
  }
  fragColor = cur;
}`;

  function compileShader(gl, type, src) {
    const sh = gl.createShader(type);
    if (!sh) return null;
    gl.shaderSource(sh, src);
    gl.compileShader(sh);
    if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) {
      gl.deleteShader(sh);
      return null;
    }
    return sh;
  }

  function createWebGLRenderer(canvas) {
    let gl = null;
    try {
      gl = canvas.getContext('webgl2', {
        alpha: true,
        antialias: false,
        depth: false,
        stencil: false,
        premultipliedAlpha: true,
        powerPreference: 'low-power',
      });
    } catch {
      return null;
    }
    if (!gl) return null;

    const vs = compileShader(gl, gl.VERTEX_SHADER, VERT_SRC);
    const fs = compileShader(gl, gl.FRAGMENT_SHADER, FRAG_SRC);
    if (!vs || !fs) {
      if (vs) gl.deleteShader(vs);
      if (fs) gl.deleteShader(fs);
      return null;
    }

    const prog = gl.createProgram();
    gl.attachShader(prog, vs);
    gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) {
      gl.deleteProgram(prog);
      return null;
    }

    const loc = {
      uResolution: gl.getUniformLocation(prog, 'uResolution'),
      uFront: gl.getUniformLocation(prog, 'uFront'),
      uEnergy: gl.getUniformLocation(prog, 'uEnergy'),
      uCloudAmount: gl.getUniformLocation(prog, 'uCloudAmount'),
      uPulseStrength: gl.getUniformLocation(prog, 'uPulseStrength'),
      uSparkleBoost: gl.getUniformLocation(prog, 'uSparkleBoost'),
      uSpectralSpread: gl.getUniformLocation(prog, 'uSpectralSpread'),
      uIsLight: gl.getUniformLocation(prog, 'uIsLight'),
      uWeights: gl.getUniformLocation(prog, 'uWeights'),
      uClock: gl.getUniformLocation(prog, 'uClock'),
      uBg: gl.getUniformLocation(prog, 'uBg'),
      uDeep: gl.getUniformLocation(prog, 'uDeep'),
      uMid: gl.getUniformLocation(prog, 'uMid'),
      uHighlight: gl.getUniformLocation(prog, 'uHighlight'),
    };

    const vao = gl.createVertexArray();

    return {
      kind: 'webgl2',
      render(cssW, cssH, dpr, state) {
        const bw = Math.max(1, Math.round(cssW * dpr));
        const bh = Math.max(1, Math.round(cssH * dpr));
        if (canvas.width !== bw || canvas.height !== bh) {
          canvas.width = bw;
          canvas.height = bh;
        }
        gl.viewport(0, 0, bw, bh);
        gl.useProgram(prog);
        gl.bindVertexArray(vao);
        gl.uniform2f(loc.uResolution, Math.max(1, cssW), Math.max(1, cssH));
        gl.uniform1f(loc.uFront, state.front);
        gl.uniform1f(loc.uEnergy, state.energy);
        gl.uniform1f(loc.uCloudAmount, state.cloudAmount);
        gl.uniform1f(loc.uPulseStrength, state.pulseStrength);
        gl.uniform1f(loc.uSparkleBoost, state.sparkleBoost);
        gl.uniform1f(loc.uSpectralSpread, state.spectralSpread);
        gl.uniform1f(loc.uIsLight, state.isLight ? 1.0 : 0.0);
        gl.uniform4f(loc.uWeights, state.weights[0], state.weights[1], state.weights[2], state.weights[3]);
        gl.uniform4f(loc.uClock, state.dispX, state.dispY, state.phase, state.visibility);
        gl.uniform3f(loc.uBg, state.bg[0], state.bg[1], state.bg[2]);
        gl.uniform3f(loc.uDeep, state.deep[0], state.deep[1], state.deep[2]);
        gl.uniform3f(loc.uMid, state.mid[0], state.mid[1], state.mid[2]);
        gl.uniform3f(loc.uHighlight, state.highlight[0], state.highlight[1], state.highlight[2]);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
      },
      destroy() {
        try {
          if (vao) gl.deleteVertexArray(vao);
          gl.deleteProgram(prog);
          canvas.width = 0;
          canvas.height = 0;
        } catch {}
      },
    };
  }

  /* ── Canvas 2D port of sampleQuantum for software-only workbenches ─────── */

  function hash2D(x, y) {
    let h = (Math.imul(Math.floor(x * 16), 0x9e3779b9) ^ Math.imul(Math.floor(y * 16), 0x85ebca6b)) >>> 0;
    h = Math.imul(h ^ (h >>> 16), 0x7feb352d) >>> 0;
    h = Math.imul(h ^ (h >>> 15), 0x846ca68b) >>> 0;
    h = (h ^ (h >>> 16)) >>> 0;
    return (h >>> 8) / 16777216;
  }

  const mix = (from, to, t) => from + (to - from) * t;
  const fract = value => value - Math.floor(value);
  const clamp = value => Math.max(0, Math.min(1, value));
  const ease = t => t * t * (3 - 2 * t);
  const smoothstep = (start, end, value) => ease(clamp((value - start) / (end - start)));
  const bell = t => Math.exp(-0.5 * t * t);
  const tau = 2 * Math.PI;

  function fogNoise(x, y) {
    let result = 0, amplitude = 0.5;
    for (let octave = 0; octave < 4; octave++) {
      const col = Math.floor(x), row = Math.floor(y), u = ease(x - col), v = ease(y - row);
      const top = mix(hash2D(col, row), hash2D(col + 1, row), u);
      const bottom = mix(hash2D(col, row + 1), hash2D(col + 1, row + 1), u);
      result += amplitude * mix(top, bottom, v);
      x = x * 2.03 + 11.7;
      y = y * 2.03 + 11.7;
      amplitude *= 0.5;
    }
    return result;
  }

  function pulseCenter(cycle) {
    return mix(-0.24, 1.24, cycle**3 * (cycle * (cycle * 6 - 15) + 10));
  }

  const purpleSpectrum = [[0.32, 0.34, 0.96], [0.49, 0.32, 0.98], [0.66, 0.30, 0.98],
    [0.84, 0.28, 0.95], [0.95, 0.30, 0.68]];

  function particleTint(red, green, blue, target, tint) {
    const peak = Math.max(red, green, blue, 0.001);
    const min = Math.min(red, green, blue) / peak;
    const chromatic = smoothstep(0.12, 0.45, 1 - min);
    const neutral = min * 0.85 * chromatic;
    const divisor = Math.max(0.001, 1 - neutral);
    const r = Math.max(0, (red / peak - neutral) / divisor);
    const g = Math.max(0, (green / peak - neutral) / divisor);
    const b = Math.max(0, (blue / peak - neutral) / divisor);
    const luma = 0.2126 * r + 0.7152 * g + 0.0722 * b, exponent = mix(1, 1.42, chromatic);
    if (luma < target) {
      const amount = (target - luma) / Math.max(0.001, 1 - luma);
      tint[0] = mix(r, 1, amount)**exponent;
      tint[1] = mix(g, 1, amount)**exponent;
      tint[2] = mix(b, 1, amount)**exponent;
    } else {
      const divisor = Math.max(0.001, luma);
      tint[0] = (r * target / divisor)**exponent;
      tint[1] = (g * target / divisor)**exponent;
      tint[2] = (b * target / divisor)**exponent;
    }
    tint[3] = mix(1.48, 1.76, chromatic);
  }

  function drawSoftwarePixels(data, width, height, s, phase, blend = 1) {
    const [explore, transport, compression, waiting] = s.weights;
    const rest = Math.max(0, 1 - explore - transport - compression - waiting) * 0.70;
    const knob = s.front * width, tail = Math.min(width, knob + KNOB_TAIL_PX);
    const fadeStart = Math.max(0, knob - 8), fillToEnd = smoothstep(width - 20, width - 10, knob);
    const hasMist = s.cloudAmount > 0.01, spectral = s.spectralSpread > 0.01;
    const baseR = mix(s.mid[0], s.highlight[0], 0.26);
    const baseG = mix(s.mid[1], s.highlight[1], 0.26);
    const baseB = mix(s.mid[2], s.highlight[2], 0.26);
    const tint = [], target = s.isLight ? 0.44 : 0.57, spectralMix = s.spectralSpread * 0.88;
    if (!spectral) particleTint(baseR, baseG, baseB, target, tint);
    const cloudTint = s.deep.map((channel, i) => mix(channel, s.mid[i], 0.35));
    const cycle = fract(phase * 0.24), transportAxis = pulseCenter(cycle);
    const gate = smoothstep(0.04, 0.16, cycle) * (1 - smoothstep(0.84, 0.96, cycle));
    const pulse = phase * 0.31, first = pulseCenter(fract(pulse)), second = pulseCenter(fract(pulse + 0.52));
    const clusterAt = (x, y) => 0.5 + 0.5 * Math.sin(phase * 3.2 + hash2D(x + 263, y + 263) * tau);
    const mistPulse = phase * 1.7;
    let index = 0;

    for (let row = 0; row < height; row++) {
      const y = row + 0.5, h = y / height;
      const fadeEnd = knob + KNOB_TAIL_PX - 8 * (0.5 + 0.35 * Math.sin(h * 7) + 0.15 * Math.sin(h * 19));
      const bend = 0.060 * Math.sin(h * 7 + phase * 0.6) + 0.030 * Math.sin(h * 19 - phase * 0.35);
      const spread = 0.085 + 0.025 * Math.sin(h * 11 + phase * 0.4);
      const pulse1 = first + (hash2D(Math.floor(h * 14), Math.floor(pulse)) - 0.5) * 0.035;
      const pulse2 = second + (hash2D(Math.floor(h * 18) + 41, Math.floor(pulse + 0.52)) - 0.5) * 0.035;
      const shiftX = s.dispX + explore * Math.sin(y * 0.044 + phase * 1.2) * 3.2
        + compression * Math.sin(y * 0.037 + phase * 1.6) * 0.28;
      const gridY = y / 33.6, gridRow = Math.floor(gridY), v = ease(fract(gridY));

      for (let col = 0; col < width; col++, index += 4) {
        const x = col + 0.5;
        const activation = mix(1 - smoothstep(fadeStart, fadeEnd, x), 1, fillToEnd);
        const dither = (hash2D(x, y) - 0.5) * 0.011;
        if (activation === 0) {
          for (let i = 0; i < 3; i++) data[index + i] = mix(data[index + i], (s.bg[i] + dither) * 255, blend);
          data[index + 3] = 255;
          continue;
        }

        const gridX = x / 33.6, gridCol = Math.floor(gridX), u = ease(fract(gridX));
        const org = mix(mix(clusterAt(gridCol, gridRow), clusterAt(gridCol + 1, gridRow), u),
          mix(clusterAt(gridCol, gridRow + 1), clusterAt(gridCol + 1, gridRow + 1), u), v);
        const latticeX = Math.floor(x / 2.35), latticeY = Math.floor(y / 2.35);
        const flow = compression * 0.22 * 2.35 * 0.49 * org;
        const gx = (x + shiftX + (hash2D(latticeX + 47, latticeY + 47) - 0.5) * flow) / 2.35;
        const gy = (y + s.dispY + (hash2D(latticeX + 83, latticeY + 83) - 0.5) * flow
          + explore * Math.sin(x * 0.023 + phase * 1.5) * 2.6
          + compression * Math.sin(x * 0.028 - phase * 1.8) * 0.28) / 2.35;
        const cellX = Math.floor(gx) & 4095, cellY = Math.floor(gy) & 4095;
        const seedAt = offset => hash2D(cellX + offset, cellY + offset);
        const seed = seedAt(31), radius = mix(0.17, 0.31, seed);
        const dx = fract(gx) - 0.5 - (seedAt(47) - 0.5) * 0.22;
        const dy = fract(gy) - 0.5 - (seedAt(83) - 0.5) * 0.22;
        const distance = Math.sqrt(dx * dx + dy * dy);
        const grain = seedAt(151) >= 0.12 ? 1 - smoothstep(radius, radius + 0.10, distance)
          + Math.exp(-Math.max(distance - radius, 0) * 12) * 0.08 : 0;

        const pos = x / Math.max(tail, 1);
        const packet = bell((pos - transportAxis - bend) / spread) * gate;
        const node = hash2D(Math.floor(cellX / 5) + 509, Math.floor(cellY / 5) + 509);
        const beat = (0.5 + 0.5 * Math.sin(phase * 4.4 + node * tau))**4;
        const pulses = Math.max(bell((pos - pulse1) / 0.058), bell((pos - pulse2) / 0.046) * 0.85) + beat * 0.42;
        const wave = 0.5 + 0.5 * Math.sin(phase * mix(2.4, 4.2, seedAt(197)) + seed * tau);
        const twinkle = Math.min((0.22 + wave * 0.62 + wave**5 * 0.16) * 1.1, 1);
        const flashSeed = seedAt(613), flashWave = 0.5 + 0.5 * Math.sin(phase * mix(3.8, 7.6, flashSeed) + flashSeed * tau + seed * Math.PI);
        const flash = seedAt(733) >= 0.58 ? flashWave**9 * (0.75 + 0.95 * pulses) * s.sparkleBoost : 0;
        const threshold = seedAt(347) * 0.60, dissolve = smoothstep(threshold, threshold + 0.40, activation);
        const intensity = rest + twinkle * (explore + waiting + transport * (0.82 + 0.48 * packet + 0.90 * pulses * s.pulseStrength)
          + compression * (0.62 + 1.85 * smoothstep(0.30, 0.88, org)**2));
        const density = clamp(grain * (intensity + flash * 1.35) * dissolve * activation**0.55 * s.visibility);
        const light = density**0.78 * smoothstep(0.03, 0.18, density);
        const glow = grain * flash * dissolve * activation * s.visibility;
        const wash = activation * s.visibility;

        let cloud = 0;
        if (hasMist) {
          const sx = x / height * 1.35 - phase * 0.16, sy = h * 2.1 + phase * 0.045;
          const warp = fogNoise(sx * 1.65, sy * 1.65), fog = fogNoise(sx + warp * 1.15, sy - warp * 0.55);
          cloud = smoothstep(0.28, 0.76, fog * 0.72 + warp * 0.28)
            * (0.86 + 0.14 * Math.sin(mistPulse + warp * tau)) * activation * s.cloudAmount;
        }

        if (spectral) {
          const spectrum = 4 * fract(x / width * 0.55 + seed * 0.34 + pulses * 0.24 - phase * 0.045);
          const band = Math.floor(spectrum), from = purpleSpectrum[band], to = purpleSpectrum[band + 1];
          const fraction = spectrum - band;
          particleTint(mix(baseR, mix(from[0], to[0], fraction), spectralMix),
            mix(baseG, mix(from[1], to[1], fraction), spectralMix),
            mix(baseB, mix(from[2], to[2], fraction), spectralMix), target, tint);
        }
        for (let i = 0; i < 3; i++) {
          const flashColor = mix(tint[i], 1, 0.72);
          let color;
          if (s.isLight) {
            const base = mix(s.bg[i], mix(s.deep[i], s.mid[i], 0.5), wash * 0.12 + cloud * 0.22);
            const star = mix(s.deep[i], tint[i], 0.58);
            color = mix(mix(base, star, Math.min(0.88, light * 0.84 * s.energy)), cloudTint[i], cloud * 0.12)
              + flashColor * glow * 0.45;
          } else {
            color = s.bg[i] + s.deep[i] * wash * 0.20 + mix(s.deep[i], s.highlight[i], 0.48) * cloud * 0.28
              + tint[i] * (pulses * s.pulseStrength * activation * 0.11 + light * tint[3] * s.energy)
              + flashColor * glow * 1.45;
          }
          data[index + i] = mix(data[index + i], clamp(color + dither) * 255, blend);
        }
        data[index + 3] = 255;
      }
    }
  }

  function createCanvas2DRenderer(canvas) {
    let ctx = null;
    try {
      ctx = canvas.getContext('2d');
    } catch {
      return null;
    }
    if (!ctx) return null;
    let frame;

    return {
      kind: '2d',
      render(cssW, cssH, _dpr, state) {
        // The fragment shader also quantizes to one sample per CSS pixel.
        const width = Math.max(1, Math.round(cssW)), height = Math.max(1, Math.round(cssH));
        if (frame?.width !== width || frame?.height !== height) {
          canvas.width = width;
          canvas.height = height;
          frame = ctx.createImageData(width, height);
        }
        drawSoftwarePixels(frame.data, width, height, state, state.phase);
        if (state.phase > 248) {
          drawSoftwarePixels(frame.data, width, height, state, state.phase - 256, smoothstep(248, 256, state.phase));
        }
        ctx.putImageData(frame, 0, 0);
      },
      destroy() {
        try {
          canvas.width = 0;
          canvas.height = 0;
        } catch {}
      },
    };
  }

  /* ── Continuous Quantum Motion Controller ───────────────────────────────── */

  function parseCssBgToRgb01(raw, isLight) {
    const fallback = isLight ? [0.945, 0.955, 0.975] : [0.088, 0.092, 0.112];
    if (typeof raw !== 'string' || !raw) return fallback;
    const m = raw.match(/[\d.]+/g);
    if (!m || m.length < 3) return fallback;
    if (m.length > 3 && Number(m[3]) < 0.2) return fallback;
    return [
      Math.max(0, Math.min(1, Number(m[0]) / 255)),
      Math.max(0, Math.min(1, Number(m[1]) / 255)),
      Math.max(0, Math.min(1, Number(m[2]) / 255)),
    ];
  }

  function createQuantumNoiseSurface(options) {
    const opts = options || {};
    const canvas = opts.canvas;
    const win = opts.window || (typeof window !== 'undefined' ? window : globalThis);
    if (!canvas) return null;

    const renderer = createWebGLRenderer(canvas) || createCanvas2DRenderer(canvas);
    if (!renderer) return null;
    const doc = win?.document;
    let motionPreference;
    try {
      motionPreference = win?.matchMedia?.('(prefers-reduced-motion: reduce)');
    } catch {}

    let targetPreset = Number.isFinite(opts.position) ? samplePosition(opts.position) : resolveEffortPreset(opts.effort || 'low');
    let targetFront = typeof opts.front === 'number' ? opts.front : 0.5;
    let isLight = Boolean(opts.isLight);
    let targetBg = parseCssBgToRgb01(opts.backgroundColor, isLight);

    const cur = {
      weights: [...targetPreset.weights],
      velX: targetPreset.velocity[0],
      velY: targetPreset.velocity[1],
      rate: targetPreset.rate,
      visibility: targetPreset.visibility,
      energy: targetPreset.energy,
      cloudAmount: targetPreset.cloudAmount,
      pulseStrength: targetPreset.pulseStrength,
      sparkleBoost: targetPreset.sparkleBoost,
      spectralSpread: targetPreset.spectralSpread,
      front: targetFront,
      deep: [...targetPreset.deep],
      mid: [...targetPreset.mid],
      highlight: [...targetPreset.highlight],
      bg: [...targetBg],
      dispX: 0,
      dispY: 0,
      phase: 1.8,
      isLight,
    };

    let rafId = null;
    let lastTs = null;
    let nextDrawTs = -Infinity;
    const frameInterval = renderer.kind === '2d' ? 1000 / 30 : 0;
    let cssW, cssH;
    let destroyed = false;
    let inViewport = typeof win?.IntersectionObserver !== 'function';

    function lerp(a, b, t) {
      return a + (b - a) * t;
    }

    function stepSimulation(dt) {
      const clamped = Math.min(Math.max(dt, 0), 0.12);
      const substeps = Math.max(1, Math.ceil(clamped / (1 / 120)));
      const h = clamped / substeps;

      for (let s = 0; s < substeps; s += 1) {
        const k = 1 - Math.exp(-6.5 * h);
        const kFront = 1 - Math.exp(-16.0 * h);
        for (let i = 0; i < 4; i += 1) {
          cur.weights[i] = lerp(cur.weights[i], targetPreset.weights[i], k);
        }
        for (let c = 0; c < 3; c += 1) {
          cur.deep[c] = lerp(cur.deep[c], targetPreset.deep[c], k);
          cur.mid[c] = lerp(cur.mid[c], targetPreset.mid[c], k);
          cur.highlight[c] = lerp(cur.highlight[c], targetPreset.highlight[c], k);
          cur.bg[c] = lerp(cur.bg[c], targetBg[c], k);
        }
        cur.velX = lerp(cur.velX, targetPreset.velocity[0], k);
        cur.velY = lerp(cur.velY, targetPreset.velocity[1], k);
        cur.rate = lerp(cur.rate, targetPreset.rate, k);
        cur.visibility = lerp(cur.visibility, targetPreset.visibility, k);
        cur.energy = lerp(cur.energy, targetPreset.energy, k);
        cur.cloudAmount = lerp(cur.cloudAmount, targetPreset.cloudAmount, k);
        cur.pulseStrength = lerp(cur.pulseStrength, targetPreset.pulseStrength, k);
        cur.sparkleBoost = lerp(cur.sparkleBoost, targetPreset.sparkleBoost, k);
        cur.spectralSpread = lerp(cur.spectralSpread, targetPreset.spectralSpread, k);
        cur.front = lerp(cur.front, targetFront, kFront);
        cur.isLight = isLight;

        cur.dispX = (cur.dispX + cur.velX * h) % DISPLACEMENT_PERIOD;
        cur.dispY = (cur.dispY + cur.velY * h) % DISPLACEMENT_PERIOD;
        cur.phase += cur.rate * h;
        if (cur.phase >= 256.0) cur.phase -= 256.0;
      }
    }

    function snapToTarget() {
      cur.weights = [...targetPreset.weights];
      cur.deep = [...targetPreset.deep];
      cur.mid = [...targetPreset.mid];
      cur.highlight = [...targetPreset.highlight];
      cur.bg = [...targetBg];
      cur.velX = targetPreset.velocity[0];
      cur.velY = targetPreset.velocity[1];
      cur.rate = targetPreset.rate;
      cur.visibility = targetPreset.visibility;
      cur.energy = targetPreset.energy;
      cur.cloudAmount = targetPreset.cloudAmount;
      cur.pulseStrength = targetPreset.pulseStrength;
      cur.sparkleBoost = targetPreset.sparkleBoost;
      cur.spectralSpread = targetPreset.spectralSpread;
      cur.front = targetFront;
      cur.isLight = isLight;
    }

    function measureCanvas() {
      const rect = canvas.getBoundingClientRect?.();
      cssW = Math.max(1, rect?.width || canvas.clientWidth || 260);
      cssH = Math.max(1, rect?.height || canvas.clientHeight || 30);
    }

    function canRender() {
      return !destroyed && !doc?.hidden && inViewport && !canvas.hidden
        && !canvas.closest?.('[hidden]') && canvas.offsetWidth !== 0 && canvas.offsetHeight !== 0;
    }

    function renderFrame() {
      if (cssW === undefined) measureCanvas();
      const dpr = Math.min(2, Math.max(1, Number(win?.devicePixelRatio) || 1));
      renderer.render(cssW, cssH, dpr, cur);
    }

    function drawFrame() {
      if (canRender()) renderFrame();
    }

    function tick(ts) {
      rafId = null;
      if (!canRender() || motionPreference?.matches) {
        syncAnimation();
        return;
      }

      // Keep the Canvas cadence aligned to refreshes instead of rounding each interval up.
      if (ts + 1 >= nextDrawTs) {
        stepSimulation(lastTs === null ? 1 / 60 : (ts - lastTs) / 1000);
        renderFrame();
        lastTs = ts;
        const deadline = nextDrawTs + frameInterval;
        nextDrawTs = deadline > ts ? deadline : ts + frameInterval;
      }
      rafId = win.requestAnimationFrame(tick);
    }

    function stopAnimation() {
      if (rafId !== null) win.cancelAnimationFrame?.(rafId);
      rafId = null;
      lastTs = null;
      nextDrawTs = -Infinity;
    }

    function syncAnimation(redraw = false) {
      if (!canRender()) {
        stopAnimation();
        return;
      }
      if (motionPreference?.matches || typeof win?.requestAnimationFrame !== 'function') {
        stopAnimation();
        snapToTarget();
        renderFrame();
        return;
      }
      if (redraw) renderFrame();
      if (rafId === null) rafId = win.requestAnimationFrame(tick);
    }

    function setState(next) {
      if (!next || typeof next !== 'object') return;
      cssW = undefined;
      if (typeof next.effort === 'string') targetPreset = resolveEffortPreset(next.effort);
      if (Number.isFinite(next.position)) targetPreset = next.preset || samplePosition(next.position);
      if (typeof next.front === 'number' && Number.isFinite(next.front)) {
        targetFront = Math.max(0.02, Math.min(1.0, next.front));
      }
      if (typeof next.isLight === 'boolean') isLight = next.isLight;
      if (typeof next.backgroundColor === 'string' || typeof next.isLight === 'boolean') {
        targetBg = parseCssBgToRgb01(next.backgroundColor, isLight);
      }
      if (next.immediate) {
        cur.deep = [...targetPreset.deep];
        cur.mid = [...targetPreset.mid];
        cur.highlight = [...targetPreset.highlight];
        cur.front = targetFront;
        cur.bg = [...targetBg];
        cur.isLight = isLight;
      }
      syncAnimation(next.immediate);
    }

    const onVisibilityChange = () => syncAnimation();
    const sizeObserver = typeof win?.ResizeObserver === 'function' ? new win.ResizeObserver(() => {
      cssW = undefined;
      syncAnimation();
    }) : null;
    const viewportObserver = typeof win?.IntersectionObserver === 'function' ? new win.IntersectionObserver(([entry]) => {
      inViewport = entry.isIntersecting;
      syncAnimation();
    }) : null;
    sizeObserver?.observe(canvas);
    viewportObserver?.observe(canvas);
    doc?.addEventListener?.('visibilitychange', onVisibilityChange);
    motionPreference?.addEventListener?.('change', onVisibilityChange);
    syncAnimation();

    return {
      rendererKind: renderer.kind,
      setState,
      // The terminal signals interaction and visibility changes with both methods.
      start: onVisibilityChange,
      pause: onVisibilityChange,
      drawFrame,
      destroy() {
        destroyed = true;
        stopAnimation();
        sizeObserver?.disconnect();
        viewportObserver?.disconnect();
        doc?.removeEventListener?.('visibilitychange', onVisibilityChange);
        motionPreference?.removeEventListener?.('change', onVisibilityChange);
        renderer.destroy();
      },
    };
  }

  return {
    DISPLACEMENT_PERIOD,
    KNOB_TAIL_PX,
    EFFORT_PRESETS,
    resolveEffortPreset,
    getEffortAccentColor,
    samplePosition,
    computeFrontFraction,
    computeFrontFromPct,
    createQuantumNoiseSurface,
  };
});
