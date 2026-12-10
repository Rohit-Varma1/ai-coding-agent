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
const vec3 LIFT = vec3(0.0418, 0.0713, 0.1501);
// one shooting star of a slot that fires once every C seconds: a white head, a long coloured trail that lingers
vec3 meteor(vec2 sp, float t, float C, float seed, vec2 hv) {
  float idx = floor(t / C); vec2 h = hash22(vec2(idx, seed)); float h3 = hash(vec2(idx + 0.5, seed * 1.7));
  float ph = fract(t / C) * C - h.y * (C - 4.5);
  if (ph < 0.0 || ph > 4.5) return vec3(0.0);
  vec2 start = vec2((h.x * 2.2 - 0.7) * hv.x, (0.30 + 0.70 * h3) * hv.y);
  vec2 dir = normalize(vec2(-0.50 - 0.35 * h.y, -0.82));
  float life = 1.0 + 0.5 * h3, len = (0.75 + 0.60 * h.x) * hv.y;
  float u = ph / life, s = 1.0 - pow(1.0 - min(u, 1.0), 2.0);
  vec2 r = sp - start; float al = dot(r, dir), ac = dot(r, vec2(-dir.y, dir.x));
  float back = s * len - al;                                           // how far behind the head
  if (back < -0.02 || al < -0.02) return vec3(0.0);
  float fade = u < 1.0 ? 1.0 : exp(-(u - 1.0) * 2.2);
  float wd = 0.0050 + 0.008 * clamp(back / len, 0.0, 1.0);
  float trail = exp(-ac * ac / (wd * wd)) * exp(-max(back, 0.0) / (0.55 * len)) * smoothstep(-0.01, 0.01, al) * step(0.0, back);
  float halo = exp(-ac * ac / (wd * wd * 30.0)) * exp(-max(back, 0.0) / (0.40 * len)) * step(0.0, back) * 0.34;
  float head = exp(-(back * back + ac * ac) / 0.00012) * step(u, 1.0);
  vec3 tint = jewel(h3 * 0.999 + seed * 0.13);
  return (mix(vec3(1.0), tint, smoothstep(0.0, 0.25 * len, back)) * trail + tint * halo) * fade * 1.5 + vec3(1.0) * head * 1.4;
}
vec3 scene(vec2 sp, vec2 uv, float t) {
  vec2 hv = 0.64 * iResolution.xy / sqrt(iResolution.x * iResolution.y);
  float h = uv.y;
  vec3 col = mix(vec3(0.06, 0.34, 0.38), vec3(0.025, 0.030, 0.120), smoothstep(0.08, 0.55, h));
  col += vec3(0.34, 0.08, 0.34) * exp(-pow((h - 0.32) / 0.15, 2.0));
  float glowb = pn(vec2(sp.x * 2.0 + t * (10.0 * 16.0 / 3600.0), h * 9.0), vec2(16.0, 4096.0));          // airglow drifting low in the sky
  col += (vec3(0.05, 0.30, 0.26) * smoothstep(0.35, 0.8, glowb) + vec3(0.26, 0.06, 0.24) * smoothstep(0.65, 0.2, glowb)) * exp(-pow((h - 0.20) / 0.16, 2.0)) * 0.8;
  // the band of the galaxy, slanting across
  float a = t * W(0.0035); float ca = cos(a), sa = sin(a);
  vec2 sq = vec2(ca * sp.x - sa * sp.y, sa * sp.x + ca * sp.y);
  float bd = dot(sq, vec2(0.80, 0.60)) - 0.10;
  float lanes = fbm(sq * 3.0 + 7.0), cloud = fbm(sq * 1.6 + 21.0);
  float band = exp(-bd * bd / 0.085) * (0.35 + 0.9 * cloud) * smoothstep(0.30, 0.62, lanes + 0.25 * cloud);
  col += mix(vec3(0.60, 0.22, 0.80), vec3(0.20, 0.55, 1.00), smoothstep(0.35, 0.65, cloud)) * band * 0.72 + vec3(1.0, 0.40, 0.72) * band * band * 0.40;
  col += vec3(0.80, 0.88, 1.0) * stars(sq * 46.0, 0.24 + 0.3 * band) * 0.70 + vec3(1.0, 0.80, 0.95) * stars(sq * 22.0 + 9.0, 0.10) * 0.95 + vec3(0.6, 0.9, 1.0) * stars(sq * 90.0 + 3.0, 0.3) * 0.35 * (0.4 + band);
  col += meteor(sp, t, 6.0, 1.0, hv) + meteor(sp, t, 8.0, 2.0, hv) + meteor(sp, t, 9.0, 3.0, hv) + meteor(sp, t, 10.0, 4.0, hv) + meteor(sp, t, 12.0, 5.0, hv) + meteor(sp, t, 15.0, 6.0, hv);
  // dark hills along the bottom, mist glowing sea green at their feet
  float ridge = (0.055 + 0.06 * fbm(vec2(sp.x * 2.2 + 3.0, 1.0)) + 0.03 * fbm(vec2(sp.x * 7.0, 5.0)));
  float hill = smoothstep(ridge + 0.004, ridge - 0.004, h);
  col = mix(col, vec3(0.012, 0.030, 0.050) + vec3(0.03, 0.20, 0.20) * exp(-h * 16.0), hill);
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
