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
const vec3 LIFT = vec3(0.0602, 0.0649, 0.1556);
float rid(vec2 p) { return 1.0 - abs(2.0 * fbm(p) - 1.0); }
vec3 scene(vec2 sp, vec2 uv, float t) {
  float a = t * W(0.0035); vec2 dr = 0.5 * vec2(cos(a), sin(a));
  vec2 p = sp * 1.25 + dr;
  vec2 e = 0.45 * vec2(cos(t * W(0.050)), sin(t * W(0.042)));
  vec2 w = vec2(fbm(p * 0.8 + e), fbm(p * 0.8 + 17.0 - e)) - 0.5;
  float shell = smoothstep(0.40, 0.66, fbm(p * 0.6 + 5.0 + 0.6 * w));          // where the blown gas hangs, and where space shows
  float f1 = pow(rid(p * 0.9 + 1.9 * w), 7.0);
  float f2 = pow(rid(p * 1.5 + 2.3 * w + 9.0 + e * 0.5), 7.0);
  float f3 = pow(rid(p * 2.6 - 1.7 * w + 23.0 - e * 0.5), 6.0);
  float glow = pow(rid(p * 0.9 + 1.5 * w + 3.0), 2.0);
  float cm = fbm(p * 0.7 + 40.0 + w);
  vec3 pink = vec3(1.00, 0.20, 0.52), teal = vec3(0.12, 0.95, 0.86), vio = vec3(0.56, 0.34, 1.00), blue = vec3(0.22, 0.48, 1.00);
  vec3 c1 = mix(pink, vio, smoothstep(0.35, 0.65, cm)), c2 = mix(teal, blue, smoothstep(0.40, 0.70, 1.0 - cm));
  vec3 col = vec3(0.012, 0.012, 0.045);
  col += (c1 * 0.09 + c2 * 0.04) * glow * (0.10 + 0.90 * shell);
  col += c1 * f1 * 1.00 * (0.06 + 0.94 * shell);
  col += c2 * f2 * 0.80 * (0.04 + 0.96 * shell);
  col += mix(c1, vec3(1.0, 0.85, 0.95), 0.5) * f3 * 0.34 * shell;
  float veil = clamp(f1 + f2 + glow * 0.4, 0.0, 1.0);
  vec2 sq = sp + dr * 0.6;
  col += (vec3(0.80, 0.88, 1.0) * stars(sq * 44.0, 0.20) * 0.60 + vec3(1.0, 0.80, 0.95) * stars(sq * 21.0 + 9.0, 0.10) * 0.90) * (1.0 - 0.5 * veil);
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
