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
const vec3 LIFT = vec3(0.0732, 0.0630, 0.1444);
float pfbm3(vec2 p, float per) { float v = 0.0, a = 0.5; for (int i = 0; i < 3; i++) { v += a * pn(p, vec2(per, 4096.0)); p *= 2.0; per *= 2.0; a *= 0.5; } return v + 0.058; }
float pfbm(vec2 p, float per) { float v = 0.0, a = 0.5; for (int i = 0; i < 5; i++) { v += a * pn(p, vec2(per, 4096.0)); p *= 2.0; per *= 2.0; a *= 0.5; } return v; }
// one bank of cloud: x = how much cloud is here, y = how much of the low sun its underside catches
vec2 bank(vec2 sp, float t, float sc, float loops, float y0, float thick, float seed) {
  vec2 q = vec2(sp.x * sc + t * loops * 16.0 / 3600.0 + seed, (sp.y - y0) * sc * 1.7 + seed * 0.37);
  float fall = abs(sp.y - y0) / thick;
  float m = pfbm(q, 16.0) - 0.46 - 0.20 * fall * fall;
  float mb = pfbm3(q - vec2(0.03, 0.16), 16.0) - 0.46 - 0.20 * fall * fall;
  return vec2(smoothstep(0.0, 0.06, m), clamp((m - mb) * 6.5 + 0.18, 0.0, 1.0));
}
vec3 scene(vec2 sp, vec2 uv, float t) {
  float hy = 0.64 * iResolution.y / sqrt(iResolution.x * iResolution.y);
  float h = uv.y;
  vec3 sky = mix(vec3(0.52, 0.10, 0.34), vec3(0.24, 0.10, 0.48), smoothstep(0.0, 0.42, h));
  sky = mix(sky, vec3(0.030, 0.035, 0.150), smoothstep(0.30, 0.95, h));
  sky += vec3(0.02, 0.16, 0.20) * exp(-pow((h - 0.50) / 0.16, 2.0));            // a sea-green band between the rose and the night
  vec3 col = sky + vec3(0.85, 0.90, 1.0) * stars(sp * 46.0, 0.2) * smoothstep(0.55, 0.95, h) * 0.6;
  vec3 rose = vec3(1.00, 0.30, 0.58), shade = vec3(0.10, 0.06, 0.22);
  vec2 b;
  b = bank(sp, t, 2.6, 3.0, 0.55 * hy, 0.50 * hy, 3.0);  col = mix(col, mix(mix(shade, sky, 0.55), mix(rose, sky, 0.35), b.y), b.x * 0.80);
  b = bank(sp, t, 1.9, 5.0, 0.10 * hy, 0.55 * hy, 11.0); col = mix(col, mix(mix(shade, sky, 0.30), rose * 0.95, b.y), b.x * 0.90);
  b = bank(sp, t, 1.4, 8.0, -0.40 * hy, 0.50 * hy, 23.0); col = mix(col, mix(shade * 1.1, vec3(1.00, 0.36, 0.66), b.y), b.x * 0.95);
  b = bank(sp, t, 1.0, 12.0, -0.90 * hy, 0.55 * hy, 37.0); col = mix(col, mix(shade * 0.7, vec3(0.80, 0.26, 0.72), b.y * 0.7), min(b.x * 1.15, 1.0));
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
