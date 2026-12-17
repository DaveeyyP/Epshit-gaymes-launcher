// Background scenes painted on the graphics card (WebGL2 shaders): light, fog, depth and glow.
// Used for the library's background and the startup animation, so both show the same scene.
// Every scene takes the theme's colors (uA accent, uC second, uP third, uP2 light).
"use strict";

const SceneGL = (() => {
  const VERT = `#version 300 es
in vec2 pos;
void main() { gl_Position = vec4(pos, 0.0, 1.0); }`;

  const COMMON = `#version 300 es
precision highp float;
uniform vec2 uRes;
uniform float uTime, uReveal;
uniform vec3 uA, uC, uP, uP2;
out vec4 fragColor;

float h11(float p) { p = fract(p * .1031); p *= p + 33.33; p *= p + p; return fract(p); }
float h21(vec2 p) { vec3 p3 = fract(vec3(p.xyx) * .1031); p3 += dot(p3, p3.yzx + 33.33); return fract((p3.x + p3.y) * p3.z); }
vec2 h22(vec2 p) { vec3 p3 = fract(vec3(p.xyx) * vec3(.1031, .1030, .0973)); p3 += dot(p3, p3.yzx + 33.33); return fract((p3.xx + p3.yz) * p3.zy); }
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p), u = f * f * (3. - 2. * f);
  return mix(mix(h21(i), h21(i + vec2(1, 0)), u.x), mix(h21(i + vec2(0, 1)), h21(i + vec2(1, 1)), u.x), u.y);
}
const mat2 ROT = mat2(1.6, 1.2, -1.2, 1.6);
float fbm(vec2 p) { float v = 0., a = .5; for (int i = 0; i < 5; i++) { v += a * noise(p); p = ROT * p; a *= .5; } return v; }
float fbm3(vec2 p) { float v = 0., a = .5; for (int i = 0; i < 3; i++) { v += a * noise(p); p = ROT * p; a *= .5; } return v; }
float ridged3(vec2 p) { float v = 0., a = .5; for (int i = 0; i < 3; i++) { v += a * (1. - abs(noise(p) * 2. - 1.)); p = ROT * p; a *= .5; } return v; }
float ridged(vec2 p) { float v = 0., a = .5; for (int i = 0; i < 5; i++) { v += a * (1. - abs(noise(p) * 2. - 1.)); p = ROT * p; a *= .5; } return v; }
// twinkling stars: one per grid cell at most (p in "cells")
float starField(vec2 p, float dens, float size) {
  vec2 g = floor(p), f = fract(p);
  float on = step(1. - dens, h21(g));
  vec2 c = .15 + .7 * h22(g + 3.1);
  float d = length(f - c), b = h21(g + 1.7);
  float tw = .55 + .45 * sin(uTime * (.8 + 2. * h21(g + 9.)) + 6.28 * h21(g + 5.));
  return on * tw * (smoothstep(size * (.4 + b), 0., d) + .25 * b * exp(-d * 30. / (.5 + b)));
}
vec3 scene(vec2 uv, vec2 p);
void main() {
  vec2 uv = gl_FragCoord.xy / uRes, p = (gl_FragCoord.xy - .5 * uRes) / uRes.y;
  vec3 col = scene(uv, p);
  col = col / (1. + col * .18);                       // soft highlights
  vec2 v = uv - .5; col *= 1. - dot(v, v) * .55;      // vignette
  col *= uReveal;
  col += (h21(gl_FragCoord.xy + fract(uTime * 7.) * 91.) - .5) * (2. / 255.);  // dither: no color banding
  fragColor = vec4(max(col, 0.), 1.);
}
`;

  const SCENES = {
    // ---------------------------------------------------------------- synthwave: sun, ridges, glowing grid
    synthwave: `
vec3 scene(vec2 uv, vec2 p) {
  float hz = -.08, x = p.x, t = uTime;
  vec3 low = uP * .42 + uA * .14, col;
  if (p.y >= hz) {
    float k = clamp((p.y - hz) / (.5 - hz), 0., 1.);
    col = mix(low, uA * .2, smoothstep(0., .35, k));
    col = mix(col, vec3(.012, .006, .03), smoothstep(.3, 1., k));
    col += vec3(.95, .9, 1.) * starField(p * uRes.y / 6., .07, .22) * smoothstep(.25, .7, k) * .9;
    // the sun, cut by scanlines toward the bottom
    float r = .24; vec2 sc = vec2(0., hz + .13 - (1. - uReveal) * .15);
    float d = length(p - sc), gy = (p.y - sc.y) / r;
    vec3 sunC = mix(uP * 1.1, mix(vec3(1., .86, .4), uP2, .15), smoothstep(-.7, .9, gy));
    float lines = 1.;
    if (gy < .25) { float f = fract((p.y - sc.y) * 34. + t * .25); float w = mix(.08, .62, clamp((.25 - gy) / 1.2, 0., 1.)); lines = smoothstep(w - .04, w + .04, f); }
    col = mix(col, sunC * 1.35, smoothstep(r, r - .003, d) * lines);
    float od = max(d - r, 0.);
    col += uP * exp(-od * 14.) * .55 + uA * exp(-od * 4.) * .22;
    // two mountain ranges with neon rim light, open in the middle for the sun
    float far = hz + .015 + (fbm(vec2(x * 2.4 + 1.3, .5)) * .3 + ridged(vec2(x * 5., 2.)) * .06) * smoothstep(.05, .55, abs(x));
    if (p.y < far) {
      float dep = far - p.y;
      col = mix(uA * .1, vec3(.02, .01, .04), smoothstep(0., .12, dep)) + uA * exp(-dep * 90.) * .9;
      col = mix(col, low * .6, smoothstep(.12, 0., p.y - hz) * .35);
    }
    float near = hz + .005 + (fbm(vec2(x * 3.1 + 7.7, 1.9)) * .22 + ridged(vec2(x * 8., 4.)) * .035) * smoothstep(.15, .75, abs(x));
    if (p.y < near) {
      float dep = near - p.y;
      col = mix(uC * .06, vec3(.008, .005, .015), smoothstep(0., .06, dep)) + uC * exp(-dep * 110.) * .9;
    }
  } else {
    // the floor: a perspective grid running toward you
    float dy = hz - p.y, z = .12 / dy;
    vec2 g = vec2(p.x * z, z + t * .9);
    vec2 dist = abs(fract(g - .5) - .5), w = fwidth(g) * 1.3;
    float line = max(1. - smoothstep(0., w.x, dist.x), 1. - smoothstep(0., w.y, dist.y));
    float fade = exp(-z * .06);
    col = mix(vec3(.01, .004, .02), low * .55, exp(-dy * 9.));
    col += uA * line * fade * 1.1 + uA * .08 * fade;
    col += uP * exp(-abs(p.x) * 9.) * exp(-dy * 5.) * .55 * (.75 + .25 * sin(dy * 140. - t * 2.));
  }
  return col;
}`,

    // ---------------------------------------------------------------- night garden: moonlit meadow, fireflies
    garden: `
vec3 scene(vec2 uv, vec2 p) {
  float x = p.x, t = uTime, aspect = uRes.x / uRes.y;
  float k = clamp(p.y + .5, 0., 1.);
  vec3 hor = mix(vec3(.04, .07, .11), uC * .18, .4);
  vec3 col = mix(hor, vec3(.006, .01, .03), smoothstep(.35, 1., k));
  col += vec3(.85, .9, 1.) * starField(p * uRes.y / 6., .06, .2) * smoothstep(.45, .85, k);
  // moon with a soft halo, and thin clouds lit by it
  vec2 mc = vec2(aspect * .27, .27 - (1. - uReveal) * .1);
  float md = length(p - mc), mr = .055;
  col += vec3(.9, .95, 1.) * exp(-max(md - mr, 0.) * 18.) * .35 + uC * exp(-max(md - mr, 0.) * 5.) * .08;
  float cl = fbm(vec2(x * 1.4 + t * .01, p.y * 5.) + 3.);
  float cm = smoothstep(.55, .8, cl) * smoothstep(.05, .3, p.y) * smoothstep(.5, .2, p.y);
  col = mix(col, mix(vec3(.05, .07, .1), vec3(.5, .55, .6), exp(-md * 3.)), cm * .5);
  col = mix(col, vec3(1., .97, .9) * (.85 + .15 * fbm3((p - mc) * 40.)), smoothstep(mr, mr - .003, md) * (1. - cm * .5));
  // far hills with a tree line, mist, middle hills, then dark grass in front
  float h1 = -.02 + fbm(vec2(x * 1.3 + 2., .3)) * .22, tree1 = h1 + fbm(vec2(x * 28., 1.)) * .025;
  if (p.y < tree1) {
    float dep = tree1 - p.y;
    col = mix(mix(hor * 1.1, uC * .08 + vec3(.02, .05, .06), .5), vec3(.015, .03, .035), smoothstep(0., .25, dep));
    col += vec3(.6, .7, .8) * exp(-dep * 120.) * .14;
  }
  float mist = fbm(vec2(x * 2. + t * .02, p.y * 6.)) * smoothstep(.12, -.05, p.y - h1 + .05);
  col = mix(col, hor * 1.4 + .03, mist * .35 * smoothstep(-.2, 0., p.y));
  float h2 = -.17 + fbm(vec2(x * 1.8 + 9., 1.)) * .17 + fbm(vec2(x * 22., 3.)) * .018;   // with a bushy edge
  if (p.y < h2) {
    float dep = h2 - p.y;
    col = mix(vec3(.025, .055, .042) + uC * .035, vec3(.008, .02, .014), smoothstep(0., .2, dep));
    col += vec3(.75, .85, .95) * exp(-dep * 140.) * .12;   // moonlight on the edge
  }
  float g0 = -.36 + fbm(vec2(x * 2.5 + 4., 2.)) * .07, sway = sin(t * .9 + x * 3.) * .004;
  float gt = g0 + pow(noise(vec2((x + sway) * 210., .5)), 2.) * .07 + pow(noise(vec2((x + sway * .7) * 90., 1.5)), 3.) * .09;
  if (p.y < gt) {
    float dep = gt - p.y;
    col = mix(vec3(.01, .03, .018), vec3(.004, .01, .006), smoothstep(0., .1, dep));
    col += vec3(.6, .7, .8) * exp(-dep * 220.) * .1;
  }
  // flowers out of focus in front (soft bokeh discs in the theme's colors); only near the bottom
  if (p.y < -.36) for (int i = 0; i < 16; i++) {
    float fi = float(i);
    vec2 c = vec2((h11(fi * 3.1) - .5) * aspect, -.5 + h11(fi * 7.7) * .1);
    float r = .007 + h11(fi * 5.3) * .013;
    int m = i - (i / 5) * 5;
    vec3 fc = m == 0 ? uA : m == 1 ? uP : m == 2 ? uP2 : m == 3 ? uC : vec3(1., .85, .5);
    float d = length(p - c + vec2(sin(t * .5 + fi) * .004, 0.));
    col += fc * smoothstep(r, r * .75, d) * (.6 + .4 * smoothstep(r * .4, r, d)) * .3 + fc * exp(-d / r * 2.) * .06;
  }
  // fireflies drifting and pulsing (they stay in the lower part, so the sky skips this)
  if (p.y < .2) for (int i = 0; i < 22; i++) {
    float fi = float(i);
    vec2 c = vec2((h11(fi * 1.3) - .5) * aspect * 1.05, -.38 + h11(fi * 2.9) * .42);
    c += vec2(sin(t * .23 + fi * 1.7) * .05 + sin(t * .51 + fi) * .02, cos(t * .31 + fi * 2.3) * .03);
    float d = length(p - c), pulse = pow(.5 + .5 * sin(t * (1.1 + h11(fi) * 1.3) + fi * 4.), 3.);
    col += mix(vec3(.85, 1., .45), uP2, .15) * (exp(-d * 260.) * 1.2 + exp(-d * 45.) * .18) * pulse;
  }
  return col;
}`,

    // ---------------------------------------------------------------- deep space: nebula, stars, a lit planet
    space: `
vec3 scene(vec2 uv, vec2 p) {
  float t = uTime * .02, aspect = uRes.x / uRes.y;
  vec2 q = vec2(fbm3(p * 1.6 + vec2(t, 0.)), fbm3(p * 1.6 + vec2(5.2, 1.3) - t));
  vec2 r = vec2(fbm3(p * 1.7 + q * 2. + vec2(1.7, 9.2) + t * .6), fbm3(p * 1.7 + q * 2. + vec2(8.3, 2.8)));
  float n = fbm(p * 1.9 + r * 1.6);
  vec3 neb = mix(uA, uC, clamp(q.x * 1.4 - .2, 0., 1.));
  neb = mix(neb, uP, clamp(r.y * r.y * 1.3, 0., 1.));
  vec3 col = neb * pow(n, 2.6) * 1.5;
  col *= mix(1., .35, smoothstep(.45, .7, fbm(p * 3. + r * 3.)));   // dark dust lanes
  col += vec3(.004, .004, .012);
  col += vec3(.9, .92, 1.) * starField(p * uRes.y / 5., .09, .2);
  col += mix(vec3(1.), uP2, .3) * starField(p * uRes.y / 14. + 11., .03, .16) * 1.3;
  for (int i = 0; i < 4; i++) {   // a few bright stars with a cross flare
    float fi = float(i);
    vec2 c = vec2((h11(fi * 9.1) - .5) * aspect * .9, (h11(fi * 4.7) - .2) * .6), d = abs(p - c);
    float s = exp(-length(p - c) * 90.) + (exp(-d.x * 900.) * exp(-d.y * 25.) + exp(-d.y * 900.) * exp(-d.x * 25.)) * .6;
    col += s * mix(vec3(1.), uC, .25) * (.7 + .3 * sin(uTime * 2. + fi));
  }
  // the planet: lit sphere with turning cloud bands and an atmosphere
  vec2 pc = vec2(-aspect * .22, -.72 - (1. - uReveal) * .15);
  float pr = .55; vec2 d = (p - pc) / pr; float l = length(d);
  if (l < 1.) {
    vec3 nrm = vec3(d, sqrt(1. - l * l));
    float dif = max(dot(nrm, normalize(vec3(.6, .5, .45))), 0.);
    float lat = asin(nrm.y), lon = atan(nrm.x, nrm.z) + uTime * .02;
    float bands = fbm(vec2(lon * 2., lat * 9.)) * .6 + .4 * sin(lat * 14. + fbm(vec2(lon * 3., lat * 4.)) * 4.);
    col = mix(uA * .6, mix(uP, uC, .5) * .8, bands * .5 + .5) * (dif * .9 + .03);
    col += uC * pow(1. - nrm.z, 3.) * .6 * (.3 + dif);
  } else {
    col += uC * exp(-(l - 1.) * pr * 28.) * .45 * smoothstep(-.2, .6, dot(normalize(d), vec2(.7, .6)));
  }
  return col;
}`,

    // ---------------------------------------------------------------- moonlit beach: clouds, glittering waves, foam
    beach: `
vec3 scene(vec2 uv, vec2 p) {
  float aspect = uRes.x / uRes.y, hz = -.04, t = uTime;
  vec2 mc = vec2(-aspect * .18, .22 - (1. - uReveal) * .12); float mr = .06;
  vec3 hor = mix(vec3(.05, .08, .12), uC * .25, .35), col;
  if (p.y >= hz) {
    float k = (p.y - hz) / (.5 - hz);
    col = mix(hor, vec3(.005, .008, .02), smoothstep(0., .9, k));
    col += vec3(.9, .95, 1.) * starField(p * uRes.y / 6., .05, .2) * smoothstep(.2, .8, k);
    float md = length(p - mc);
    col += vec3(.85, .9, 1.) * exp(-max(md - mr, 0.) * 14.) * .3 + uC * exp(-max(md - mr, 0.) * 3.) * .1;
    float c = fbm(vec2(p.x * 1.2 + t * .008, p.y * 4.5) + 2.);
    float cm = smoothstep(.5, .78, c) * smoothstep(-.02, .12, p.y - hz) * smoothstep(.45, .15, p.y);
    col = mix(col, mix(vec3(.03, .04, .06), vec3(.55, .6, .68), exp(-md * 4.) * .9 + .05), cm * .65);
    col = mix(col, vec3(1., .98, .92) * (.9 + .1 * fbm3((p - mc) * 35.)), smoothstep(mr, mr - .003, md) * (1. - cm * .6));
  } else {
    float dy = hz - p.y, z = .1 / dy;
    vec2 w = vec2(p.x * z, z);
    float wv = fbm(w * vec2(1.2, 3.) + vec2(t * .05, t * .12)) + fbm(w * vec2(3., 7.) - vec2(t * .07, t * .18)) * .5;
    float fres = exp(-dy * 7.);   // toward the horizon the water reflects the sky
    col = mix(vec3(.004, .012, .022) + uC * .025, hor * .9, fres) + uC * .05 * wv * (1. - fres);
    float path = exp(-abs(p.x - mc.x) / (.02 + dy * .5) * 1.3);   // the moon's glittering path
    // glitter: fine at every distance (screen-space), stretched sideways like light on ripples
    vec2 sq = vec2(p.x * 14., p.y * 230. / (1. + dy * 3.) + t * 1.5);   // stretched sideways: thin ripple streaks
    sq.x += sin(sq.y * .7) * .8;
    float sparkle = smoothstep(.35, .8, noise(sq) * noise(sq * vec2(1.9, 1.3) + 7.) * 1.8 + wv * .2);
    col += vec3(.9, .92, 1.) * path * (sparkle * 1.4 + .1) * (.3 + .7 * exp(-dy * 3.));
    float shore = -.4 + sin(t * .35) * .015 + fbm(vec2(p.x * 4., t * .1)) * .03;
    col += vec3(.6, .7, .75) * smoothstep(.02, 0., abs(p.y - shore)) * smoothstep(.35, .75, fbm(vec2(p.x * 12. + t * .2, p.y * 40.))) * .35;
    if (p.y < shore) {
      col = mix(vec3(.05, .045, .04), vec3(.02, .018, .016), smoothstep(shore, -.5, p.y)) * (.8 + .4 * fbm(p * 20.));
      col += vec3(.5, .55, .6) * exp(-(shore - p.y) * 90.) * .12;
    }
  }
  return col;
}`,

    // ---------------------------------------------------------------- rainy city: out-of-focus lights behind wet glass
    city: `
vec3 bokeh(vec2 p, float scale, float seed, float rmax, float speed) {
  vec2 q = p * scale + vec2(seed, uTime * speed), g = floor(q), f = fract(q);
  vec3 acc = vec3(0.);
  for (int j = -1; j <= 1; j++) for (int i = -1; i <= 1; i++) {
    vec2 o = vec2(i, j), cell = g + o;
    float on = step(.55, h21(cell + seed));
    vec2 c = o + .2 + .6 * h22(cell + seed * 1.3);
    float r = rmax * (.45 + .55 * h21(cell + 2.1)), d = length(f - c);
    float disk = smoothstep(r, r * .82, d) * (.6 + .4 * smoothstep(r * .3, r, d));
    float pick = h21(cell + 5.5);
    vec3 col = pick < .2 ? uA : pick < .32 ? uC : pick < .42 ? uP : pick < .75 ? vec3(1., .68, .32) : vec3(1., .92, .78);
    acc += col * disk * on * (.75 + .25 * sin(uTime * (.5 + h21(cell) * 2.) + pick * 20.));
  }
  return acc;
}
vec3 scene(vec2 uv, vec2 p) {
  float t = uTime;
  vec3 col = mix(vec3(.01, .008, .02), uA * .06 + vec3(.02, .02, .03), smoothstep(.5, -.4, p.y));
  col += (uA * .12 + uC * .06) * smoothstep(.2, -.5, p.y);
  col += bokeh(p, 6., 1., .3, .02) * .38 * smoothstep(.35, -.15, p.y);
  col += bokeh(p, 2.8, 7., .36, .015) * .32 * smoothstep(.5, -.3, p.y);
  col += bokeh(p, 1.4, 13., .42, .01) * .2;
  // rain on the glass: still droplets with a highlight, and drops running down
  vec2 q = p * 26., g = floor(q), f = fract(q) - .5;
  if (h21(g) > .62) {
    vec2 c = (h22(g) - .5) * .5; float r = .08 + .13 * h21(g + 4.), d = length(f - c);
    float m = smoothstep(r, r * .7, d);
    col = mix(col, col * 1.35 + .02, m * .7);
    col += vec3(.9) * smoothstep(.4, 0., length((f - c) / r - vec2(-.35, .4))) * m * .45;
  }
  float cx = floor(p.x * 11.), fx = fract(p.x * 11.) - .5 - (h11(cx * 5.1) - .5) * .5;
  float y = .7 - fract(t * (.05 + .07 * h11(cx * 1.9)) + h11(cx * 3.7)) * 1.6;
  float dy = p.y - y;
  float drop = smoothstep(.09, .04, length(vec2(fx, dy * 6.))) * step(.45, h11(cx * 7.3));
  float trail = smoothstep(.04, 0., abs(fx)) * smoothstep(0., .02, dy) * exp(-dy * 6.) * step(.45, h11(cx * 7.3));
  col += vec3(.55, .6, .7) * (drop * .5 + trail * .12);
  return col;
}`,

    // ---------------------------------------------------------------- snowy peaks: aurora, lit snow, pines, snowfall
    snow: `
vec3 scene(vec2 uv, vec2 p) {
  float x = p.x, t = uTime, aspect = uRes.x / uRes.y;
  float k = clamp(p.y + .5, 0., 1.);
  vec3 col = mix(vec3(.02, .035, .06) + uC * .05, vec3(.004, .006, .015), smoothstep(.3, 1., k));
  col += vec3(.9, .95, 1.) * starField(p * uRes.y / 6., .06, .2) * smoothstep(.4, .8, k);
  for (int i = 0; i < 3; i++) {   // aurora curtains
    float fi = float(i);
    float base = .1 + fi * .06 + .07 * sin(x * 1.3 + t * .05 + fi * 2.) + .04 * fbm3(vec2(x * 2. + t * .03, fi));
    float hgt = p.y - base;
    float rays = .55 + .45 * noise(vec2(x * 24. + fi * 10., t * .15));
    float a = smoothstep(-.01, .015, hgt) * exp(-max(hgt, 0.) * (5. + fi * 2.)) * rays;
    col += mix(mix(uC, vec3(.2, 1., .6), .35), uP2, clamp(smoothstep(0., .25, hgt) + fi * .2, 0., 1.)) * a * .35 * (1. - fi * .25) * uReveal;
  }
  // two mountain ranges: a few big peaks, the side facing the light lit, snow on the upper slopes
  vec3 hor = mix(vec3(.05, .07, .1), uC * .12, .4);
  for (int r = 0; r < 2; r++) {
    float fr = float(r);
    float fq = mix(.75, 1.25, fr), sd = mix(3., 11., fr), amp = mix(.42, .26, fr), base = mix(-.14, -.28, fr);
    float h = base + ridged3(vec2(x * fq + sd, sd * .37)) * amp + fbm3(vec2(x * 9. + sd, 2.)) * .012;
    if (p.y < h) {
      float e = .003;
      float sl = (ridged3(vec2((x + e) * fq + sd, sd * .37)) - ridged3(vec2((x - e) * fq + sd, sd * .37))) * amp / (2. * e);
      float dep = h - p.y;
      // the slope's surface: a 2D ridged field gives gullies and spurs running down the mountain
      vec2 q = vec2(x * fq * 4., p.y * fq * 5.) + sd;
      float hh = ridged3(q), hx = ridged3(q + vec2(.02, 0.)), hy = ridged3(q + vec2(0., .02));
      vec3 nrm = normalize(vec3((hh - hx) / .02, (hh - hy) / .02 * .7 + .4, 1.3));
      float dif = clamp(dot(nrm, normalize(vec3(-.65, .45, .55))) * 1.25, 0., 1.);
      float face = mix(smoothstep(-.12, .12, sl), dif, smoothstep(0., .06, dep));   // near the ridge: which side faces the light
      float snowDepth = mix(.12, .07, fr) + .06 * fbm3(vec2(x * 4. + sd, 1.)) + (hh - .5) * .08;
      float snow = clamp(smoothstep(.012, 0., dep - snowDepth) + smoothstep(.62, .8, nrm.y * .5 + .5) * smoothstep(.3, .05, dep), 0., 1.);
      vec3 rock = mix(vec3(.022, .027, .038), vec3(.07, .08, .095), face);
      vec3 snowC = mix(vec3(.24, .29, .38) + uC * .08, vec3(.82, .87, .94), face);
      col = mix(rock, snowC, snow) * mix(1., .6, fr);
      col = mix(col, hor, (1. - fr) * .3 + smoothstep(.05, .3, dep) * .3);   // haze: far range paler, low parts fade
    }
  }
  // pine forest in front: two rows of triangle trees
  for (int r = 0; r < 2; r++) {
    float fr = float(r), cw = 22. + fr * 9.;
    float cx = floor(x * cw + fr * .5), fx = fract(x * cw + fr * .5) - .5;
    float ht = (.09 + h11(cx * 1.7 + fr) * .09) * (1. - fr * .25);
    float top = -.38 - fr * .03 + h11(cx * 2.3 + fr) * .03 + ht;
    float hw = clamp((top - p.y) / ht, 0., 1.) * .44;
    if (abs(fx) < hw && p.y < top) col = mix(vec3(.008, .016, .02), vec3(.004, .008, .01), fr) + vec3(.1, .12, .15) * smoothstep(.02, 0., top - p.y) * .3;
  }
  if (p.y < -.44) col = mix(vec3(.05, .06, .075), vec3(.02, .025, .03), smoothstep(-.44, -.5, p.y));
  // snowfall, three layers (the near one bigger and softer)
  for (int l = 0; l < 3; l++) {
    float fl = float(l), sc = 34. - fl * 9.;
    vec2 q = p * sc; q.y += t * (.7 + fl * .25); q.x += sin(q.y * .45 + t * .4 + fl) * .35;
    vec2 g = floor(q), f = fract(q) - .5;
    float on = step(.8, h21(g + fl * 7.)), r = (.04 + .04 * h21(g + 3.)) * (1. + fl * .35);
    col += vec3(.9, .95, 1.) * smoothstep(r, r * (.5 - fl * .12), length(f - (h22(g) - .5) * .6)) * on * (.35 + fl * .15);
  }
  return col;
}`,
  };

  function compile(gl, type, src) {
    const s = gl.createShader(type);
    gl.shaderSource(s, src);
    gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  }

  function colors() {
    const css = getComputedStyle(document.documentElement);
    const v = (name) => css.getPropertyValue(name).split(",").map((n) => Number(n) / 255);
    return { uA: v("--a"), uC: v("--c"), uP: v("--p"), uP2: v("--p2") };
  }

  // A running scene in a canvas. scale = resolution (0.5 = half; it's upscaled smoothly), fps = frame cap.
  function create(canvas, name, { scale = 0.5, fps = 30, maxPixels = 1100000, reveal = null, skip = null, onLost = null } = {}) {
    if (!SCENES[name]) return null;
    let gl;
    try {
      gl = canvas.getContext("webgl2", { antialias: false, alpha: false, depth: false, powerPreference: "low-power" });
    } catch (e) { gl = null; }
    if (!gl) return null;
    let prog;
    try {
      prog = gl.createProgram();
      gl.attachShader(prog, compile(gl, gl.VERTEX_SHADER, VERT));
      gl.attachShader(prog, compile(gl, gl.FRAGMENT_SHADER, COMMON + SCENES[name]));
      gl.linkProgram(prog);
      if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(prog));
    } catch (e) {
      console.warn("scene shader failed:", e);
      return null;
    }
    gl.useProgram(prog);
    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);  // one big triangle
    const loc = gl.getAttribLocation(prog, "pos");
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    const u = {};
    for (const n of ["uRes", "uTime", "uReveal", "uA", "uC", "uP", "uP2"]) u[n] = gl.getUniformLocation(prog, n);

    const r = { stopped: false, lost: false, colors: colors() };
    // the graphics card was reset (e.g. by a game): stop drawing, and let the owner rebuild the scene
    canvas.addEventListener("webglcontextlost", (e) => {
      e.preventDefault();
      if (r.stopped || r.lost) return;
      r.lost = true;
      if (onLost) onLost();
    });
    const size = () => {
      const w = canvas.clientWidth, h = canvas.clientHeight;
      let s = scale;
      if (w * h * s * s > maxPixels) s = Math.sqrt(maxPixels / (w * h));
      const W = Math.max(1, Math.round(w * s)), H = Math.max(1, Math.round(h * s));
      if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
    };
    const start = performance.now();
    let last = 0;
    const frame = (now) => {
      if (r.stopped || !canvas.isConnected) return r.stop();
      requestAnimationFrame(frame);
      const f = typeof fps === "function" ? fps() : fps;  // (can change: slower when nobody is using it)
      if (r.lost || document.hidden || (skip && skip()) || now - last < 1000 / f - 2) return;
      last = now;
      size();
      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.uniform2f(u.uRes, canvas.width, canvas.height);
      gl.uniform1f(u.uTime, (now - start) / 1000 + 20);
      gl.uniform1f(u.uReveal, reveal ? reveal((now - start) / 1000) : 1);
      for (const k of ["uA", "uC", "uP", "uP2"]) gl.uniform3fv(u[k], r.colors[k]);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };
    r.recolor = () => { r.colors = colors(); last = 0; };
    r.stop = () => {
      if (r.stopped === "done") return;
      r.stopped = "done";
      try { gl.getExtension("WEBGL_lose_context")?.loseContext(); } catch (e) {}
    };
    requestAnimationFrame(frame);
    return r;
  }

  return { create, names: Object.keys(SCENES) };
})();
