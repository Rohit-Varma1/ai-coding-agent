// a speed rounded so it repeats exactly once an hour: the clock wraps every 3600 s, and nothing may jump then
float W(float w) { return floor(w * 572.9578 + 0.5) / 572.9578; }
// creaseless smooth noise
float sn(vec2 p) {
  vec2 i = floor(p), f = fract(p); f = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  float a = hash(i), b = hash(i + vec2(1.0, 0.0)), c = hash(i + vec2(0.0, 1.0)), d = hash(i + vec2(1.0, 1.0));
  return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
// the jewel colours Rohit likes: pink, cyan, violet, blue, magenta, sea green (never gold or orange)
vec3 jewel(float h) {
  h = fract(h) * 6.0;
  return h < 1.0 ? vec3(1.00, 0.25, 0.62) : h < 2.0 ? vec3(0.20, 0.90, 1.00) : h < 3.0 ? vec3(0.62, 0.36, 1.00) : h < 4.0 ? vec3(0.25, 0.50, 1.00) : h < 5.0 ? vec3(1.00, 0.30, 0.90) : vec3(0.20, 1.00, 0.78);
}
// smooth noise that repeats every `per` cells, so a drift can run all hour and come back where it began
float pn(vec2 p, vec2 per) {
  vec2 i = floor(p), f = fract(p); f = f * f * f * (f * (f * 6.0 - 15.0) + 10.0);
  float a = hash(mod(i, per)), b = hash(mod(i + vec2(1.0, 0.0), per)), c = hash(mod(i + vec2(0.0, 1.0), per)), d = hash(mod(i + vec2(1.0, 1.0), per));
  return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
float stars(vec2 p, float dens) {
  vec2 i = floor(p), f = fract(p); vec2 o = hash22(i);
  float d = length(f - 0.2 - 0.6 * o);
  return step(1.0 - dens, hash(i + 7.3)) * smoothstep(0.15, 0.0, d) * (0.3 + 0.7 * hash(i + 3.1)) * (0.70 + 0.30 * sin(clock() * W(0.9 + 1.6 * o.x) + 6.283 * o.y));
}
const vec3 LIFT = vec3(0.0392, 0.0747, 0.1101);
// one row of tree trunks at some distance: 1 where a trunk stands
vec2 trunks(vec2 sp, float sc, float seed, float sway) {
  float x = (sp.x + sway) * sc + seed; float i = floor(x), f = fract(x);
  float m = 0.0, rim = 0.0;
  for (int k = -1; k <= 1; k++) {
    float id = i + float(k); vec2 h = hash22(vec2(id, seed));
    float on = step(0.30, hash(vec2(id + 0.5, seed)));
    float w = 0.05 + 0.10 * h.y;
    float cx = float(k) + 0.2 + 0.6 * h.x + (h.y - 0.5) * 0.30 * (sp.y * sc * 0.6) + 0.03 * sin(sp.y * sc * 2.3 + 6.283 * h.x);
    float dd = (f - cx) / w, mk = on * smoothstep(1.0, 0.80, abs(dd));
    if (mk > m) { m = mk; rim = pow(clamp(abs(dd), 0.0, 1.0), 3.0) * (0.55 + 0.45 * sign(dd) * sign(0.1 - sp.x)) * (0.7 + 0.5 * noise(vec2(id * 7.0, sp.y * sc * 3.0))); }   // the round bark catches the glow along its edges
  }
  return vec2(m, rim);
}
float spores(vec2 p, float t, float seed) {
  p.y -= t * (48.0 * (5.0 + 2.0 * seed) / 3600.0);                 // rising, a whole number of cells an hour
  vec2 i = floor(p), f = fract(p); vec2 ii = vec2(i.x, mod(i.y, 48.0)) + seed * 13.0; vec2 o = hash22(ii);
  vec2 c = 0.25 + 0.5 * o + 0.10 * vec2(sin(t * W(0.5 + o.x) + 6.283 * o.y), 0.0);
  return step(0.55, hash(ii + 2.2)) * smoothstep(0.10, 0.0, length(f - c)) * (0.5 + 0.5 * sin(t * W(0.7 + o.y) + 6.283 * o.x));
}
vec3 scene(vec2 sp, vec2 uv, float t) {
  float sw = 0.05 * sin(t * W(0.07));
  // the light at the heart of the wood: sea green low in the middle, pink from the upper left, violet between
  vec3 fogc = vec3(0.05, 0.05, 0.16);
  fogc += vec3(0.10, 0.85, 0.72) * exp(-length((sp - vec2(0.06, -0.22)) * vec2(1.3, 1.0)) * 2.4) * 0.80;
  fogc += vec3(1.00, 0.25, 0.60) * exp(-length((sp - vec2(-0.42, 0.50)) * vec2(1.0, 1.2)) * 2.0) * 0.62;
  fogc += vec3(0.50, 0.30, 1.00) * exp(-length((sp - vec2(0.45, 0.25)) * vec2(1.0, 0.8)) * 2.3) * 0.40;
  float drift = t * (14.0 * 16.0 / 3600.0);
  float mist = pn(vec2(sp.x * 1.6 + drift, sp.y * 3.0), vec2(16.0, 4096.0)) * 0.6 + pn(vec2(sp.x * 3.4 + drift * 2.0 + 5.0, sp.y * 6.0), vec2(16.0, 4096.0)) * 0.4;
  // shafts of that light slanting between the trunks
  float sh = pn(vec2((sp.x + sp.y * 0.55) * 5.0 + drift, 3.0), vec2(16.0, 4096.0));
  vec3 col = fogc * (0.55 + 0.55 * mist) * (0.80 + 0.60 * smoothstep(0.40, 0.80, sh));
  vec3 dark = vec3(0.010, 0.016, 0.040);
  vec2 t1 = trunks(sp, 5.0, 3.0, sw * 0.3), t2 = trunks(sp, 3.2, 17.0, sw * 0.6), t3 = trunks(sp, 2.0, 41.0, sw), t4 = trunks(sp, 1.15, 77.0, sw * 1.7);
  col = mix(col, mix(dark, fogc, 0.62), t1.x * 0.85);
  col += fogc * spores(sp * 9.0, t, 1.0) * 0.9;
  col = mix(col, mix(dark, fogc, 0.34 + 0.40 * t2.y) * (0.8 + 0.4 * mist), t2.x * 0.92);
  col += (fogc + 0.15) * spores(sp * 6.0 + 3.0, t, 2.0) * 1.1;
  col = mix(col, mix(dark, fogc * 1.25, 0.10 + 0.62 * t3.y), t3.x);
  // ferns and ground at the foot, mist lying over them
  float hy = 0.64 * iResolution.y / sqrt(iResolution.x * iResolution.y);
  float gr = smoothstep(-0.62 * hy + 0.10 * fbm(vec2(sp.x * 5.0, 2.0)), -0.80 * hy, sp.y);
  col = mix(col, dark * 1.2 + fogc * 0.10, gr);
  col = mix(col, mix(dark, fogc * 1.4, 0.55 * t4.y), t4.x * 0.97);
  col += vec3(0.75, 1.0, 0.95) * spores(sp * 3.6 + 7.0, t, 3.0) * 0.55;
  col += fogc * 0.30 * smoothstep(0.35, 0.8, mist) * smoothstep(-0.30 * hy, -0.95 * hy, sp.y);
  return col;
}
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
  vec2 uv = fragCoord / iResolution.xy;
  vec4 term = texture(iChannel0, uv);
  uv = sceneUV(fragCoord);
  vec2 sp = (uv - 0.5) * iResolution.xy / sqrt(iResolution.x * iResolution.y) * 1.28;
  // scene() gives the colour wanted on the page at Rohit's Brightness (65%): the page shows BG + 2.4 * col + its lift
  vec3 T = scene(sp, uv, clock());
  T += (hash(fragCoord + fract(clock()) * 61.0) - 0.5) * 0.006;
  vec3 col = (T - BG) / 2.4 - LIFT;
  fragColor = vec4(term.rgb + col * behind(term.rgb), term.a);
}
